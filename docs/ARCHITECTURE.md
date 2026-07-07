# Outreach Agent — Architecture

Standalone Python CLI that runs locally 24/7. Discovers ICP companies from
free sources, deeply enriches them, verifies legitimacy across 5 stages,
harvests + verifies contacts, and stores everything in local SQLite.

## High-level flow

```
DISCOVER → ENRICH → VERIFY (company) → HARVEST → VERIFY (contact) → SCORE
   ↑                                                                  │
   └─────────── feedback loop (source weights ← yield) ───────────────┘
```

## Verification ladder

| Stage | What it checks | Where |
|---|---|---|
| 1. Domain | DNS A/MX, WHOIS age, status, disposable, Wayback first capture, SPF/DMARC | `verify/domain.py` |
| 2. Business | Multi-source agreement, address, NAICS, geo, phone | `verify/business.py` |
| 3. Web | Reachable, not parked, sized, has contact/about, tech stack detected | `verify/web.py` |
| 4. Person | Name found on company site, title plausible, email pattern match | `verify/person.py` |
| 5. Contact | RFC email format, MX, SMTP RCPT (with catch-all detection), not disposable/role, valid phone via libphonenumber | `verify/contact.py` |

Each stage emits a `StageReport(passed, score 0–100, checks[], reasons[])`.

A contact's final `confidence_score` is a weighted blend (see `verify/scoring.py`):

| Stage | Weight |
|---|---|
| domain | 20% |
| business | 15% |
| web | 10% |
| person | 20% |
| contact | 35% |

`verified=True` requires: all hard-failing checks pass at the company level
(domain/web/email_infra), the contact stage passes, AND the blended score
≥ `OUTREACH_AGENT_VERIFIED_THRESHOLD` (default 70).

## Module map

```
outreach_agent/
  cli/             typer commands (init/status/discover/enrich/verify/harvest/run/chat/export/inspect/cost)
  config.py        pydantic-settings, loads .env
  agent/
    loop.py        autonomous Claude tool-use loop
    chat.py        interactive REPL
    tools.py       9 tool schemas + dispatch (queue_stats, discover, enrich_batch,
                   verify_batch, harvest_batch, list_recent_contacts, inspect_company,
                   source_yields, log_decision)
  sources/
    base.py        DiscoveredCompany dataclass, Source protocol
    dispatch.py    persist + dedupe; lazy-imports each source
    osm.py         OpenStreetMap Overpass — free, no key, MI county bboxes
    google_places.py  Places API v1 (optional key — $200 free credit)
    duckduckgo.py  HTML scrape (no key) — useful for LinkedIn discovery
    mi_lara.py     stub (scraper requires hardened viewstate flow)
  enrich/
    pipeline.py    runs all enrichers, persists Enrichment rows
    dns_check.py   A/AAAA/MX/SPF/DMARC/DKIM via dnspython
    whois_check.py registrar/age/status via python-whois
    website.py     fetch root + probe paths, parked detection, email/phone regex
    tech_stack.py  rule-based fingerprinting (WordPress, Cloudflare, etc.)
    wayback.py     first capture date via archive.org
  harvest/
    pipeline.py    crawl, generate emails via pattern, persist Contact + verify
    website.py     extract names+titles+emails+phones from team/about/contact pages
    patterns.py    detect company email pattern; generate candidate addresses
  verify/
    base.py        Check + StageReport types, score_from_checks
    domain.py      Stage 1
    business.py    Stage 2
    web.py         Stage 3
    person.py      Stage 4
    contact.py     Stage 5
    smtp_probe.py  RCPT TO probe with catch-all detection
    scoring.py     weighted blend → confidence + verified gate
    contact_pipeline.py  per-contact orchestrator (person + contact + score)
    email_infra.py company-level email infra (acts as fallback for contact stage)
    pipeline.py    company-level orchestrator (4 stages + overall status)
  db/
    models.py      SQLAlchemy 2.0 ORM
    session.py     engine + session_scope() with SQLite WAL pragmas
    dedupe.py      domain/email/phone normalization → unique keys
  util/
    normalize.py   normalize_domain/email/phone via tldextract + phonenumbers
    http.py        async httpx client with politeness limiters
    logging.py     structlog setup
```

## Data flow per company

```
OSM Overpass → DiscoveredCompany → persist (Company + Discovery rows)
                                       │
              (status = "discovered")  ▼
              ┌────────────────────────────────────┐
              │  enrich_company(id):               │
              │   whois → Enrichment(kind=whois)   │
              │   dns   → Enrichment(kind=dns)     │
              │   website → Enrichment(kind=website)│
              │   tech    → Enrichment(kind=tech)  │
              │   wayback → Enrichment(kind=wayback)│
              └────────────────────────────────────┘
              (status = "enriched")
                                       │
                                       ▼
              ┌────────────────────────────────────┐
              │  verify_company(id):               │
              │   verify_domain     → Verification │
              │   verify_business   → Verification │
              │   verify_web        → Verification │
              │   verify_email_infra→ Verification │
              │   → if all pass + score ≥ thresh:  │
              │       status = "verified"          │
              │     else status = "rejected"       │
              └────────────────────────────────────┘
                                       │
              (status = "verified")    ▼
              ┌────────────────────────────────────┐
              │  harvest_company(id):              │
              │   crawl /team /about /contact /...│
              │   extract names/titles/emails     │
              │   detect email pattern (or fallback│
              │     to first.last)                 │
              │   generate emails for known people │
              │   for each contact:                │
              │     verify_one_contact()           │
              │       person stage  → Verification │
              │       contact stage → Verification │
              │       compute_confidence()         │
              │       set verified= True/False     │
              │   status = "harvested"             │
              └────────────────────────────────────┘
```

## Agent tick

When `outreach_agent run` is active, each tick (default every 15 min):

1. The Claude agent calls `queue_stats` to see backlog.
2. It picks a strategy (e.g., "discover backlog low → pull more").
3. It calls one or more deterministic tools (`discover`, `enrich_batch`, ...).
4. It stops when the tick is "done enough" or hits the iteration cap.
5. Costs + tool calls + decisions are logged to `agent_runs`.
6. Daily budget cap (`OUTREACH_AGENT_DAILY_BUDGET_USD`) pauses the agent if exceeded.

## Deployment (later)

Local now. To move off your Windows machine:

- **Linux VPS**: ship the same repo, `python -m venv .venv && pip install -e .`, run `outreach_agent run` under `systemd`.
- **SQLite stays local-file** by default. Swap to Postgres later via `OUTREACH_AGENT_DB_URL=postgresql+psycopg://...` (no code changes needed; SQLAlchemy is dialect-aware).
- **SMTP probes**: use a VPS IP with good reputation. Some hosts (Gmail, O365) reject probes anyway — we already mark those `inconclusive` rather than guess.

## Hard rules of correctness

1. **No fabrication.** Every number/email/phone on a contact must have a source — either a tool-fetched record or a verified deterministic computation. The LLM is never asked to generate contact data.
2. **Deterministic gates.** ICP scoring, email pattern detection, confidence scoring — all rule-based, not LLM.
3. **Dedup before insert.** Domain (company), email + phone (contact). The same record can't sneak in twice.
4. **Read-only sources.** Every connector is GET-only. No writes to any external system.
