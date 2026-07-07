"""Tools the Claude agent can call. Each is a deterministic wrapper around
an existing pipeline function — the agent never produces data directly."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from outreach_agent.agent.research import (
    find_company_homepages,
    research_company as _research_company,
    web_search as _web_search,
)
from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.enrich import (
    crtsh as _crtsh,
    domain_backfill as _backfill,
    email_apis as _email_apis,
    github_org as _github_org,
    github_users as _gh_users,
    hackernews as _hn,
    hibp as _hibp,
    jobs as _jobs,
    news as _news,
    opencorporates as _opencorp,
    person_everywhere as _person_everywhere,
    reddit as _reddit,
    sec_edgar as _sec,
    sitemap as _sitemap,
    wayback_emails as _wayback_em,
    wikidata as _wikidata,
)
from outreach_agent.harvest import linkedin as _linkedin
from outreach_agent.harvest import linkedin_enrich as _li_enrich
from outreach_agent.enrich.pipeline import enrich_company
from outreach_agent.harvest.pipeline import harvest_company
from outreach_agent.sources.dispatch import run_source
from outreach_agent.verify.intent_signals import score_company as _intent_score
from outreach_agent.verify.pipeline import verify_company
from outreach_agent.util.logging import get_logger

log = get_logger("agent.tools")


# In-memory goal tracker (set by start_goal, read by check_goal)
_GOAL: dict[str, Any] = {"active": False}

# In-memory allow-list of URLs/domains the agent learned about via tool
# results in this session. add_company_from_url rejects anything outside
# this set — preventing the agent from "remembering" companies from training.
_SEARCH_RESULTS: set[str] = set()


def _record_search_result_urls(results: list[dict[str, Any]] | None) -> None:
    if not results:
        return
    from outreach_agent.util.normalize import normalize_domain
    for r in results:
        url = (r.get("url") or "").strip()
        if url:
            _SEARCH_RESULTS.add(url.lower())
        dom = (r.get("domain") or "").strip() or normalize_domain(url) or ""
        if dom:
            _SEARCH_RESULTS.add(dom.lower())


def _url_was_in_search_results(url: str) -> bool:
    from outreach_agent.util.normalize import normalize_domain
    if not url:
        return False
    u = url.strip().lower()
    if u in _SEARCH_RESULTS:
        return True
    dom = (normalize_domain(u) or "").lower()
    return bool(dom and dom in _SEARCH_RESULTS)


def reset_session_allowlist() -> None:
    """Call when a fresh shell session starts so previous URLs don't carry over."""
    _SEARCH_RESULTS.clear()


def set_goal(description: str, target_metric: str | None = None,
             target_value: int | None = None) -> dict[str, Any]:
    global _GOAL
    _GOAL = {
        "active": True,
        "description": description,
        "target_metric": target_metric or "verified_contacts",
        "target_value": int(target_value) if target_value is not None else None,
        "started_at": datetime.utcnow().isoformat(),
        "progress_notes": [],
    }
    log.info("agent.goal_set", description=description,
             metric=target_metric, target=target_value)
    return _GOAL


def get_goal() -> dict[str, Any]:
    return dict(_GOAL)


def clear_goal() -> None:
    global _GOAL
    _GOAL = {"active": False}


# Tool schemas (Anthropic tool-use format) ---------------------------------

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "queue_stats",
        "description": (
            "Read pipeline backlog counts and recent activity. Use this first "
            "to decide where the bottleneck is."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "discover",
        "description": (
            "Pull a batch of companies from a free source. "
            "Source names: 'osm', 'google_places', 'mi_lara', 'duckduckgo'. "
            "For osm, supported areas: 'Oakland County, MI', 'Macomb County, MI', "
            "'Wayne County, MI', 'Washtenaw County, MI', 'Livingston County, MI', "
            "'Genesee County, MI'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "source": {"type": "string"},
                "area":   {"type": "string"},
                "limit":  {"type": "integer", "minimum": 1, "maximum": 200},
                "categories": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional OSM categories like ['office','shop','healthcare']",
                },
            },
            "required": ["source", "area"],
        },
    },
    {
        "name": "enrich_batch",
        "description": "Run enrichment (DNS/WHOIS/website/tech/wayback) on N pending companies.",
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        },
    },
    {
        "name": "verify_batch",
        "description": "Run the 4 company-level verification stages on N enriched companies.",
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        },
    },
    {
        "name": "harvest_batch",
        "description": (
            "Crawl websites of N verified companies for contacts (with auto "
            "per-contact verification + confidence scoring)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 20}},
        },
    },
    {
        "name": "list_recent_contacts",
        "description": "Show recently created contacts and their confidence scores.",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "min_confidence": {"type": "integer", "minimum": 0, "maximum": 100},
                "only_verified": {"type": "boolean"},
            },
        },
    },
    {
        "name": "inspect_company",
        "description": "Drill into one company by id — verifications, contacts, enrichments.",
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}},
            "required": ["company_id"],
        },
    },
    {
        "name": "source_yields",
        "description": (
            "Show recent per-source yield: companies discovered vs. verified vs. contacts "
            "produced over the last N days."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 30}},
        },
    },
    {
        "name": "list_companies",
        "description": (
            "List companies in the DB filtered by status. Use this INSTEAD of "
            "calling inspect_company on every id. status options: "
            "'discovered', 'enriched', 'verified', 'rejected', 'harvested'. "
            "Returns id, name, domain, city, state for each — pick the ones "
            "you want to drill into."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "limit":  {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "required": ["status"],
        },
    },
    {
        "name": "find_companies_missing_dmarc",
        "description": (
            "Find enriched companies whose domain does NOT publish a DMARC "
            "record — a strong indicator of weak email security and a "
            "potential cybersecurity-buyer. Returns id, name, domain."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
        },
    },
    {
        "name": "find_companies_with_pain",
        "description": (
            "Find enriched companies with one or more 'security pain' signals: "
            "missing DMARC, missing SPF, no DKIM detected, expired/missing SSL, "
            "or industry hint matching healthcare/legal/finance (compliance-heavy). "
            "Use this when the user asks for prospects that need security or IT "
            "services. Returns id, name, domain, and which signals triggered."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                "require_any": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Pass a subset to require: ['no_dmarc','no_spf','no_dkim','ssl_problem','high_risk_industry']",
                },
            },
        },
    },
    {
        "name": "log_decision",
        "description": (
            "Write a short reasoning note explaining your current strategy. "
            "Use this whenever you change focus."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"note": {"type": "string"}},
            "required": ["note"],
        },
    },

    # --- Web research tools ---
    {
        "name": "web_search",
        "description": (
            "Free-form web search via DuckDuckGo. Returns a list of "
            "{title, url, snippet}. Use when you need information not in our DB "
            "(e.g., 'IT services companies in Detroit', 'MSPs hiring in MI')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
            },
            "required": ["query"],
        },
    },
    {
        "name": "find_company_homepages",
        "description": (
            "Like web_search but filters out aggregators (Yelp, BBB, Facebook, "
            "LinkedIn, etc.) and returns only what look like real company "
            "homepages. Best for adding companies that OSM didn't have."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
            },
            "required": ["query"],
        },
    },
    {
        "name": "research_company",
        "description": (
            "Deep-crawl a company's site (8 representative pages) and return "
            "extracted text + heuristic signals about what they do. Use this "
            "to learn what a company actually does before deciding to harvest. "
            "Persists results as a 'research' enrichment row for audit."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "domain":     {"type": "string"},
                "max_pages":  {"type": "integer", "minimum": 1, "maximum": 16},
            },
        },
    },
    {
        "name": "add_company_from_url",
        "description": (
            "Add a new company to the pipeline from a homepage URL "
            "(e.g., one you found via find_company_homepages). Inserts a "
            "Company row with status='discovered' so the next pipeline steps "
            "can enrich/verify/harvest it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url":  {"type": "string"},
                "name": {"type": "string"},
                "city": {"type": "string"},
                "state":{"type": "string"},
                "naics_text": {"type": "string"},
            },
            "required": ["url"],
        },
    },

    # --- Goal-driven mode ---
    {
        "name": "start_goal",
        "description": (
            "Register the user's goal so subsequent ticks know what to pursue. "
            "Use when the user asks you to keep going until X (e.g., "
            "'find 50 verified contacts', 'don't stop until you find 20 IT "
            "decision-makers in Macomb County')."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "description":   {"type": "string"},
                "target_metric": {
                    "type": "string",
                    "enum": ["verified_contacts", "verified_companies", "discovered_companies"],
                },
                "target_value":  {"type": "integer", "minimum": 1},
            },
            "required": ["description"],
        },
    },
    {
        "name": "check_goal",
        "description": (
            "Read the current goal and how much progress has been made. "
            "Call this before deciding to continue or stop."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "complete_goal",
        "description": (
            "Mark the active goal as done (or impossible). Provide a short "
            "reason. After this the loop stops."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "achieved": {"type": "boolean"},
            },
            "required": ["reason"],
        },
    },

    # --- Deep enrichment / intel sources ---
    {
        "name": "crtsh_subdomains",
        "description": (
            "Pull every TLS cert ever issued for a domain (via crt.sh certificate "
            "transparency logs). Reveals subdomains the company doesn't advertise: "
            "vpn., mail., jira., grafana., etc. Useful for sizing infra + finding "
            "internal-tool endpoints."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}, "domain": {"type": "string"}},
        },
    },
    {
        "name": "wikidata_lookup",
        "description": (
            "Look up a company on Wikidata by its domain. Returns structured "
            "facts: industry, founded year, employee count, headquarters, "
            "parent org, revenue. Useful for established companies."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}, "domain": {"type": "string"}},
        },
    },
    {
        "name": "sitemap_discover",
        "description": (
            "Parse a company's sitemap.xml to find every page they publish. "
            "Highlights team/leadership/about pages even at unusual URLs. "
            "Use this BEFORE harvest_batch when standard paths fail."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}, "domain": {"type": "string"}},
        },
    },
    {
        "name": "hibp_breaches",
        "description": (
            "List known data breaches that exposed accounts on this domain "
            "(via HaveIBeenPwned global breach DB). A breach in the last 24 "
            "months is a strong security-buying signal."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}, "domain": {"type": "string"}},
        },
    },
    {
        "name": "jobs_lookup",
        "description": (
            "Search a company's Greenhouse/Lever public job board for open roles. "
            "Counts security-specific and IT-specific roles separately. Hiring "
            "for CISO/SecEng/DevOps = active security/IT buying intent."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "company_name": {"type": "string"},
                "domain": {"type": "string"},
            },
        },
    },
    {
        "name": "news_lookup",
        "description": (
            "Search Google News for recent company mentions. Detects breach / "
            "funding / leadership-change headlines. Strong activity + intent "
            "signal."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "company_name": {"type": "string"},
                "when": {"type": "string", "description": "7d | 30d | 90d (default 30d)"},
            },
        },
    },
    {
        "name": "github_lookup",
        "description": (
            "Look up a company's GitHub org: public repos, member count, "
            "committer email addresses from recent commits, tech stack hints. "
            "Returns real people emails from public commit history."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "company_name": {"type": "string"},
                "domain": {"type": "string"},
            },
        },
    },
    {
        "name": "opencorporates_lookup",
        "description": (
            "Search OpenCorporates corporate registry for a company. Returns "
            "legal name, status (active/dissolved), incorporation date, "
            "registered address. Use to verify the company actually exists "
            "and is operating."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_name": {"type": "string"},
                "jurisdiction": {"type": "string",
                                 "description": "e.g. 'us_mi', 'gb', 'us_ca' (optional)"},
            },
            "required": ["company_name"],
        },
    },
    {
        "name": "intent_score",
        "description": (
            "Compute a multi-dimensional buyer-intent score for one company "
            "(security_pain, growth_signals, tech_signals, risk_signals, "
            "hiring_signals, buyer_score). Returns the contributing reasons. "
            "Use this to rank prospects by how likely they are to buy NOW."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_id": {"type": "integer"}},
            "required": ["company_id"],
        },
    },
    {
        "name": "rank_prospects_by_intent",
        "description": (
            "Compute intent_score for all enriched/verified/harvested companies, "
            "return the top N sorted by buyer_score descending. The fastest way "
            "to find the highest-priority leads."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "min_score": {"type": "integer", "minimum": 0, "maximum": 100,
                              "description": "Skip companies below this buyer_score."},
            },
        },
    },

    # --- DEEP LinkedIn enrichment (snippet aggregation, ToS-safe) ---
    {
        "name": "linkedin_enrich_profile",
        "description": (
            "Given a LinkedIn profile URL, do 2-3 follow-up search queries "
            "and aggregate snippets to extract: name, headline, current "
            "title, current company, location. ZERO direct LinkedIn requests "
            "— only reads what search engines have indexed. Use this AFTER "
            "linkedin_find_profiles to get richer data per profile."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "profile_url": {"type": "string"},
                "max_queries": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["profile_url"],
        },
    },
    {
        "name": "linkedin_find_by_role",
        "description": (
            "Find LinkedIn profiles at a SPECIFIC company matching a "
            "SPECIFIC role (e.g. company='Acme Dental', role='Office "
            "Manager'). Returns only profiles whose snippet contains the "
            "role keyword. Far more useful than a general profile search "
            "when you want the right decision-maker."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_name": {"type": "string"},
                "role": {"type": "string",
                         "description": "e.g. 'CEO', 'IT Director', 'Owner'"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25},
            },
            "required": ["company_name", "role"],
        },
    },

    # --- Cross-platform identity bridging ---
    {
        "name": "find_person_everywhere",
        "description": (
            "Given a person's name (and optional company), search every "
            "public platform for their presence: LinkedIn, Twitter/X, "
            "GitHub, personal websites, conference bios, news mentions. "
            "All via search engines — never logs into anything. Returns "
            "URLs + confidence scores per platform. Use to give every "
            "verified contact multiple ways to be reached."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "company": {"type": "string"},
                "limit_per_platform": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["name"],
        },
    },

    # --- Reddit + HN intent (people actively asking) ---
    {
        "name": "reddit_intent_search",
        "description": (
            "Search Reddit for posts where people are publicly ASKING for "
            "services. Returns the username, post URL, title, and body "
            "preview. Use queries like 'looking for MSP Michigan' or "
            "'need IT support small business'. Each result = a person who "
            "literally raised their hand to be helped."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "subreddits": {"type": "array", "items": {"type": "string"},
                               "description": "Optional subreddit names (no r/ prefix). If omitted, searches a curated B2B-buyer set."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "time_filter": {"type": "string",
                                "enum": ["all", "year", "month", "week", "day"]},
            },
            "required": ["query"],
        },
    },
    {
        "name": "reddit_user_recent",
        "description": (
            "Given a Reddit username, fetch their recent posts + comments. "
            "Use to understand what a known username actually cares about "
            "before reaching them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["username"],
        },
    },
    {
        "name": "hackernews_intent_search",
        "description": (
            "Search Hacker News (via Algolia) for stories/comments matching "
            "intent keywords. Most technical SMB founders read HN — they "
            "post about pain, hiring, tooling choices. Returns title, "
            "author, points, URL."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "tags": {"type": "string", "enum": ["story", "comment", "(story,comment)"]},
                "window_days": {"type": "integer", "minimum": 1, "maximum": 730},
            },
            "required": ["query"],
        },
    },

    # --- LinkedIn (via search-engine snippets, ToS-safe) ---
    {
        "name": "linkedin_find_profiles",
        "description": (
            "Find LinkedIn profile URLs for people associated with a company, "
            "via public search-engine results (no LI login). Parses name + role "
            "from indexed snippets. Returns profile URLs you can hand to a human "
            "for outreach."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "company_name": {"type": "string"},
                "extra_terms": {"type": "string",
                                "description": "Optional role filter, e.g. 'CISO' or 'IT director'"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
            },
        },
    },
    {
        "name": "linkedin_find_company_page",
        "description": (
            "Find a company's LinkedIn /company/ page URL via public search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_name": {"type": "string"}},
            "required": ["company_name"],
        },
    },

    # --- SEC EDGAR (public companies) ---
    {
        "name": "sec_edgar_lookup",
        "description": (
            "For US public companies: look up SEC EDGAR. Returns CIK, ticker, "
            "industry (SIC), HQ address, phone, recent filings (10-K, 10-Q, 8-K). "
            "Use only for companies you suspect are publicly traded."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"company_name_or_ticker": {"type": "string"}},
            "required": ["company_name_or_ticker"],
        },
    },

    # --- GitHub user search ---
    {
        "name": "github_user_search",
        "description": (
            "Find GitHub users whose profile lists a company in their bio/company "
            "field. Returns name, email (when public), location, twitter handle. "
            "Strong signal for engineering / DevRel hires."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_or_org": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 30},
            },
            "required": ["company_or_org"],
        },
    },

    # --- Email enrichment APIs (optional keys) ---
    {
        "name": "hunter_domain_search",
        "description": (
            "Look up Hunter.io's known contacts for a domain (requires "
            "HUNTER_API_KEY env var — free 25/mo). Returns confirmed emails "
            "with names + positions + confidence scores."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string"},
                "company_id": {"type": "integer"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "name": "hunter_email_finder",
        "description": (
            "Hunter.io: try to find a specific person's email at a domain. "
            "Requires HUNTER_API_KEY."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "first_name": {"type": "string"},
                "last_name": {"type": "string"},
                "domain": {"type": "string"},
            },
            "required": ["first_name", "last_name", "domain"],
        },
    },
    {
        "name": "email_reputation",
        "description": (
            "EmailRep.io reputation check for one email address — returns "
            "suspicious flag, breach exposure, profile presence on social sites. "
            "Strong signal that an address is a real person (not a guess)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"email": {"type": "string"}},
            "required": ["email"],
        },
    },

    # --- Wayback historical emails ---
    {
        "name": "wayback_historical_emails",
        "description": (
            "Mine historical snapshots of a company's team/about/contact pages "
            "for emails that may no longer be on the live site. Useful when "
            "a company recently removed a public team page."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "domain": {"type": "string"},
                "company_id": {"type": "integer"},
            },
        },
    },

    # --- Mega-tool: find people via every source ---
    {
        "name": "rank_buyers_for_service",
        "description": (
            "Rank all enriched/verified companies by their likelihood of "
            "buying a specific service type. service_type: 'security' "
            "(cybersecurity / MSP-security), 'ai' (AI/ML implementation / "
            "automation), or 'both'. Returns top N companies with scores + "
            "the contributing reasons. The fastest way to qualify a list "
            "of prospects for a specific outreach campaign."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "service_type": {"type": "string", "enum": ["security", "ai", "both"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "min_score": {"type": "integer", "minimum": 0, "maximum": 100},
            },
            "required": ["service_type"],
        },
    },
    {
        "name": "backfill_missing_domains",
        "description": (
            "For companies in 'discovered' state without a website domain "
            "(common with OSM data), web-search for the business and attach "
            "the most likely homepage URL. CRITICAL for SMB pipelines — OSM "
            "leaves ~50% of POIs domain-less. Run this BEFORE enrich_batch "
            "to recover those companies."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
        },
    },
    {
        "name": "find_smb_buyers_in_area",
        "description": (
            "Mega-tool: discover small/local businesses in an area, enrich + "
            "verify them, score buyer intent for a specific service, and "
            "return ranked prospects with contact details. The single "
            "highest-level command for 'find me 10 local companies that need "
            "AI services in Macomb County'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "area":          {"type": "string", "description": "e.g. 'Macomb County, MI'"},
                "service_type":  {"type": "string", "enum": ["security", "ai", "both"]},
                "target_count":  {"type": "integer", "minimum": 1, "maximum": 30},
                "discover_limit":{"type": "integer", "minimum": 5,  "maximum": 100,
                                  "description": "How many companies to source initially"},
            },
            "required": ["area", "service_type"],
        },
    },
    {
        "name": "find_people_everywhere",
        "description": (
            "Run ALL contact-discovery sources in parallel for one company: "
            "LinkedIn (search snippets), GitHub commits + user search, sitemap "
            "team pages, Wayback historical emails, Hunter.io (if keyed), SEC "
            "EDGAR officers (if public). Returns a deduplicated combined list "
            "of {name, title, email, profile_url, source}. The single best tool "
            "for 'find me everyone at this company'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "company_id": {"type": "integer"},
                "company_name": {"type": "string"},
                "domain": {"type": "string"},
            },
        },
    },
]


# Tool implementations -----------------------------------------------------


def tool_queue_stats() -> dict[str, Any]:
    with session_scope() as s:
        counts = {}
        for status in ["discovered", "enriched", "verified", "rejected", "harvested"]:
            counts[status] = s.query(models.Company).filter_by(status=status).count()
        contacts_total = s.query(models.Contact).count()
        contacts_verified = s.query(models.Contact).filter_by(verified=True).count()
        last_run = (
            s.query(models.AgentRun).order_by(models.AgentRun.started_at.desc()).first()
        )
    return {
        "queues": counts,
        "contacts_total": contacts_total,
        "contacts_verified": contacts_verified,
        "last_tick_at": last_run.started_at.isoformat() if last_run else None,
    }


def tool_discover(source: str, area: str, limit: int = 50,
                  categories: list[str] | None = None) -> dict[str, Any]:
    try:
        result = run_source(
            source, area=area, naics=[], categories=categories or [], limit=limit
        )
        return {
            "ok": True, "source": source, "area": area,
            "inserted": result.inserted, "updated": result.updated,
            "skipped": result.skipped, "errors": result.errors,
            "sample_ids": result.sample_ids,
        }
    except Exception as e:
        log.warning("tool.discover_failed", error=str(e))
        return {"ok": False, "error": str(e)}


def tool_enrich_batch(limit: int = 10) -> dict[str, Any]:
    with session_scope() as s:
        ids = [
            r.id for r in s.query(models.Company)
                          .filter_by(status="discovered")
                          .limit(limit).all()
        ]
    processed = 0
    for cid in ids:
        try:
            enrich_company(cid)
            processed += 1
        except Exception as e:
            log.warning("tool.enrich_failed", company_id=cid, error=str(e))
    return {"processed": processed, "ids": ids}


def tool_verify_batch(limit: int = 10) -> dict[str, Any]:
    with session_scope() as s:
        ids = [
            r.id for r in s.query(models.Company)
                          .filter_by(status="enriched")
                          .limit(limit).all()
        ]
    processed = 0
    verified = 0
    for cid in ids:
        try:
            res = verify_company(cid)
            processed += 1
            if res.get("status") == "verified":
                verified += 1
        except Exception as e:
            log.warning("tool.verify_failed", company_id=cid, error=str(e))
    return {"processed": processed, "verified": verified, "ids": ids}


def tool_harvest_batch(limit: int = 5) -> dict[str, Any]:
    with session_scope() as s:
        ids = [
            r.id for r in s.query(models.Company)
                          .filter_by(status="verified")
                          .limit(limit).all()
        ]
    total_contacts = 0
    for cid in ids:
        try:
            total_contacts += harvest_company(cid)
        except Exception as e:
            log.warning("tool.harvest_failed", company_id=cid, error=str(e))
    return {"processed": len(ids), "contacts_added": total_contacts, "ids": ids}


def tool_list_recent_contacts(limit: int = 20, min_confidence: int = 0,
                              only_verified: bool = False) -> dict[str, Any]:
    with session_scope() as s:
        q = s.query(models.Contact).order_by(models.Contact.created_at.desc())
        if min_confidence:
            q = q.filter(models.Contact.confidence_score >= min_confidence)
        if only_verified:
            q = q.filter(models.Contact.verified.is_(True))
        rows = q.limit(limit).all()
        out = []
        for ct in rows:
            comp = ct.company
            out.append({
                "id": ct.id,
                "name": ct.full_name,
                "title": ct.title,
                "email": ct.email,
                "email_status": ct.email_status,
                "phone": ct.phone_e164,
                "linkedin": ct.linkedin_url,
                "confidence": ct.confidence_score,
                "verified": ct.verified,
                "company": comp.name if comp else None,
                "domain": comp.domain if comp else None,
            })
    return {"contacts": out}


def tool_inspect_company(company_id: int) -> dict[str, Any]:
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c:
            return {"ok": False, "error": "not_found"}
        return {
            "ok": True,
            "company": {
                "id": c.id, "name": c.name, "domain": c.domain,
                "status": c.status, "rejection_reason": c.rejection_reason,
                "city": c.city, "state": c.state,
                "phone_main": c.phone_main,
                "naics": c.naics, "naics_text": c.naics_text,
            },
            "verifications": [
                {"stage": v.stage, "passed": v.passed, "score": v.score}
                for v in c.verifications
            ],
            "contacts": [
                {"id": ct.id, "name": ct.full_name, "email": ct.email,
                 "phone": ct.phone_e164, "confidence": ct.confidence_score,
                 "verified": ct.verified}
                for ct in c.contacts
            ],
            "enrichment_kinds": [e.kind for e in c.enrichments],
        }


def tool_source_yields(days: int = 7) -> dict[str, Any]:
    since = datetime.utcnow() - timedelta(days=days)
    with session_scope() as s:
        rows: dict[str, dict[str, int]] = {}
        discoveries = (
            s.query(models.Discovery)
            .filter(models.Discovery.discovered_at >= since)
            .all()
        )
        for d in discoveries:
            rows.setdefault(d.source, {"discovered": 0, "verified": 0, "harvested": 0, "contacts": 0})
            rows[d.source]["discovered"] += 1
            comp = s.get(models.Company, d.company_id)
            if comp and comp.status in ("verified", "harvested"):
                rows[d.source]["verified"] += 1
            if comp and comp.status == "harvested":
                rows[d.source]["harvested"] += 1
                rows[d.source]["contacts"] += len(comp.contacts)
        return {"window_days": days, "by_source": rows}


def tool_log_decision(note: str) -> dict[str, Any]:
    log.info("agent.decision", note=note)
    return {"recorded": True, "note": note}


def tool_list_companies(status: str, limit: int = 50) -> dict[str, Any]:
    with session_scope() as s:
        rows = (
            s.query(models.Company)
            .filter(models.Company.status == status)
            .order_by(models.Company.id.desc())
            .limit(limit)
            .all()
        )
        return {
            "status": status, "count": len(rows),
            "companies": [
                {"id": c.id, "name": c.name, "domain": c.domain,
                 "city": c.city, "state": c.state, "naics": c.naics_text}
                for c in rows
            ],
        }


def _latest_enrichment(s, company_id: int, kind: str) -> dict[str, Any]:
    row = (
        s.query(models.Enrichment)
        .filter_by(company_id=company_id, kind=kind)
        .order_by(models.Enrichment.fetched_at.desc())
        .first()
    )
    return (row.data if row and row.data else {}) or {}


HIGH_RISK_INDUSTRIES = {
    "healthcare", "medical", "clinic", "dental", "veterinary", "pharmacy",
    "legal", "law", "attorney", "finance", "financial", "insurance",
    "accounting", "cpa", "bank", "credit",
}


def tool_find_companies_with_pain(
    limit: int = 30,
    require_any: list[str] | None = None,
) -> dict[str, Any]:
    """Scan enriched companies, score security-pain signals."""
    require = set(require_any or [])
    out: list[dict[str, Any]] = []
    with session_scope() as s:
        candidates = (
            s.query(models.Company)
            .filter(models.Company.status.in_(["enriched", "verified", "harvested"]))
            .order_by(models.Company.id.desc())
            .all()
        )
        for c in candidates:
            dns = _latest_enrichment(s, c.id, "dns")
            signals: list[str] = []
            if not dns.get("has_dmarc"):  signals.append("no_dmarc")
            if not dns.get("has_spf"):    signals.append("no_spf")
            if not dns.get("has_dkim"):   signals.append("no_dkim")

            web = _latest_enrichment(s, c.id, "website")
            if web.get("parked") or not web.get("reachable"):
                signals.append("web_problem")

            naics_txt = (c.naics_text or "").lower()
            if any(k in naics_txt for k in HIGH_RISK_INDUSTRIES):
                signals.append("high_risk_industry")

            if not signals:
                continue
            if require and not (set(signals) & require):
                continue

            out.append({
                "id": c.id, "name": c.name, "domain": c.domain,
                "city": c.city, "state": c.state,
                "naics_text": c.naics_text, "status": c.status,
                "signals": signals,
            })
            if len(out) >= limit:
                break
    return {"count": len(out), "companies": out}


def tool_find_companies_missing_dmarc(limit: int = 30) -> dict[str, Any]:
    res = tool_find_companies_with_pain(limit=limit, require_any=["no_dmarc"])
    return {"count": res["count"], "companies": res["companies"]}


# --- Web research wrappers ---


def tool_web_search(query: str, limit: int = 10) -> dict[str, Any]:
    result = _web_search(query=query, limit=limit)
    _record_search_result_urls(result.get("results"))
    return result


def tool_find_company_homepages(query: str, limit: int = 15) -> dict[str, Any]:
    result = find_company_homepages(query=query, limit=limit)
    _record_search_result_urls(result.get("candidates"))
    return result


def tool_research_company(company_id: int | None = None, domain: str | None = None,
                          max_pages: int = 8) -> dict[str, Any]:
    return _research_company(company_id=company_id, domain=domain, max_pages=max_pages)


def tool_add_company_from_url(url: str, name: str | None = None,
                              city: str | None = None, state: str | None = None,
                              naics_text: str | None = None) -> dict[str, Any]:
    from outreach_agent.db.dedupe import register_dedup_key
    from outreach_agent.util.normalize import normalize_domain

    domain = normalize_domain(url)
    if not domain:
        return {"ok": False, "error": "bad_url"}

    # Anti-fabrication guard: the URL must have come from a tool result
    # in this session (web_search, find_company_homepages). Prevents the
    # agent from "remembering" companies from its training data.
    if not _url_was_in_search_results(url):
        log.warning("agent.url_not_from_search", url=url, domain=domain)
        return {
            "ok": False,
            "error": "url_not_from_search_results",
            "message": (
                "This URL was not returned by web_search or find_company_homepages "
                "in this session. You may only add companies that real searches "
                "have surfaced. If your searches are failing, do NOT type URLs "
                "from memory — tell the user the search backends are unavailable."
            ),
        }

    with session_scope() as s:
        existing = s.query(models.Company).filter(models.Company.domain == domain).first()
        if existing:
            return {"ok": True, "company_id": existing.id, "existing": True, "domain": domain}
        c = models.Company(
            name=name or domain, domain=domain, website_url=url,
            city=city, state=state, naics_text=naics_text,
            status="discovered",
        )
        s.add(c)
        s.flush()
        register_dedup_key(s, kind="domain", key_norm=domain, company_id=c.id)
        s.add(models.Discovery(
            company_id=c.id, source="agent_search",
            source_record_id=domain, raw={"url": url, "name": name},
        ))
        return {"ok": True, "company_id": c.id, "existing": False, "domain": domain}


# --- Goal tools ---


def tool_start_goal(description: str, target_metric: str | None = None,
                    target_value: int | None = None) -> dict[str, Any]:
    g = set_goal(description, target_metric=target_metric, target_value=target_value)
    return {"ok": True, "goal": g}


def tool_check_goal() -> dict[str, Any]:
    g = get_goal()
    if not g.get("active"):
        return {"active": False}

    metric = g.get("target_metric") or "verified_contacts"
    target = g.get("target_value")

    with session_scope() as s:
        if metric == "verified_contacts":
            current = s.query(models.Contact).filter_by(verified=True).count()
        elif metric == "verified_companies":
            current = s.query(models.Company).filter(
                models.Company.status.in_(["verified", "harvested"])
            ).count()
        elif metric == "discovered_companies":
            current = s.query(models.Company).count()
        else:
            current = -1

    pct = None
    achieved = False
    if target:
        pct = round((current / target) * 100, 1) if target > 0 else None
        achieved = current >= target

    return {
        "active": True,
        "description": g.get("description"),
        "target_metric": metric,
        "target_value": target,
        "current_value": current,
        "progress_pct": pct,
        "achieved": achieved,
        "started_at": g.get("started_at"),
    }


def tool_complete_goal(reason: str, achieved: bool = True) -> dict[str, Any]:
    g = get_goal()
    clear_goal()
    return {"ok": True, "achieved": bool(achieved), "reason": reason, "was": g}


# --- Deep enrichment tool wrappers -----------------------------------------


def _resolve_domain(company_id: int | None, domain: str | None) -> tuple[int | None, str | None]:
    if domain:
        return company_id, domain
    if company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            return company_id, (c.domain if c else None)
    return None, None


def _persist_enrichment(company_id: int | None, kind: str, data: dict) -> None:
    if not company_id:
        return
    with session_scope() as s:
        s.add(models.Enrichment(
            company_id=company_id, kind=kind, data=data, success=True,
        ))


def tool_crtsh_subdomains(company_id: int | None = None,
                          domain: str | None = None) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _crtsh.query(dom)
    _persist_enrichment(company_id, "crtsh", data)
    return {"ok": True, "domain": dom, **data}


def tool_wikidata_lookup(company_id: int | None = None,
                         domain: str | None = None) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _wikidata.lookup_by_domain(dom)
    _persist_enrichment(company_id, "wikidata", data)
    return {"ok": True, "domain": dom, **data}


def tool_sitemap_discover(company_id: int | None = None,
                          domain: str | None = None) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _sitemap.discover(dom)
    _persist_enrichment(company_id, "sitemap", data)
    return {"ok": True, "domain": dom, **data}


def tool_hibp_breaches(company_id: int | None = None,
                       domain: str | None = None) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _hibp.list_domain_breaches(dom)
    _persist_enrichment(company_id, "hibp", data)
    return {"ok": True, "domain": dom, **data}


def tool_jobs_lookup(company_id: int | None = None,
                     company_name: str | None = None,
                     domain: str | None = None) -> dict[str, Any]:
    if not (company_name or domain) and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                company_name = company_name or c.name
                domain = domain or c.domain
    if not (company_name or domain):
        return {"ok": False, "error": "need company_name or domain"}
    data = _jobs.search_company_jobs(company_name or "", domain or "")
    _persist_enrichment(company_id, "jobs", data)
    return {"ok": True, **data}


def tool_news_lookup(company_id: int | None = None,
                     company_name: str | None = None,
                     when: str = "30d") -> dict[str, Any]:
    if not company_name and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                company_name = c.name
    if not company_name:
        return {"ok": False, "error": "no_company_name"}
    data = _news.search_company_news(company_name, when=when)
    _persist_enrichment(company_id, "news", data)
    return {"ok": True, **data}


def tool_github_lookup(company_id: int | None = None,
                       company_name: str | None = None,
                       domain: str | None = None) -> dict[str, Any]:
    import os
    if not (company_name or domain) and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                company_name = company_name or c.name
                domain = domain or c.domain
    if not (company_name or domain):
        return {"ok": False, "error": "need company_name or domain"}
    token = os.environ.get("GITHUB_TOKEN") or None
    data = _github_org.find_github_for_company(company_name or "", domain or "",
                                               token=token)
    _persist_enrichment(company_id, "github", data)
    return {"ok": True, **data}


def tool_opencorporates_lookup(company_name: str,
                               jurisdiction: str | None = None) -> dict[str, Any]:
    return {"ok": True, **_opencorp.search_company(company_name,
                                                   jurisdiction=jurisdiction)}


def tool_intent_score(company_id: int) -> dict[str, Any]:
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c:
            return {"ok": False, "error": "not_found"}
        return {"ok": True, **_intent_score(c)}


def tool_backfill_missing_domains(limit: int = 30) -> dict[str, Any]:
    return {"ok": True, **_backfill.backfill_all_pending(limit=limit)}


def tool_rank_buyers_for_service(service_type: str = "both",
                                 limit: int = 10,
                                 min_score: int = 0) -> dict[str, Any]:
    """Rank companies by their fit for a specific service offering."""
    valid = {"security", "ai", "both"}
    if service_type not in valid:
        return {"ok": False, "error": f"service_type must be one of {valid}"}

    with session_scope() as s:
        candidates = (
            s.query(models.Company)
            .filter(models.Company.status.in_(["enriched", "verified", "harvested"]))
            .all()
        )
        scored = [_intent_score(c) for c in candidates]

    def pick_score(row: dict) -> int:
        sc = row["scores"]
        if service_type == "security": return sc["security_buyer_score"]
        if service_type == "ai":       return sc["ai_buyer_score"]
        return max(sc["security_buyer_score"], sc["ai_buyer_score"])

    scored.sort(key=lambda r: -pick_score(r))
    filtered = [r for r in scored if pick_score(r) >= min_score]
    return {
        "ok": True,
        "service_type": service_type,
        "total_scanned": len(scored),
        "count": len(filtered[:limit]),
        "prospects": [
            {
                "company_id": r["company_id"],
                "name": r["name"],
                "domain": r["domain"],
                "fit_score": pick_score(r),
                "security_buyer_score": r["scores"]["security_buyer_score"],
                "ai_buyer_score": r["scores"]["ai_buyer_score"],
                "reasons": (
                    r["reasons"]["security_buyer"] if service_type == "security"
                    else r["reasons"]["ai_buyer"] if service_type == "ai"
                    else r["reasons"]["security_buyer"] + r["reasons"]["ai_buyer"]
                ),
            }
            for r in filtered[:limit]
        ],
    }


def tool_find_smb_buyers_in_area(area: str, service_type: str = "both",
                                  target_count: int = 10,
                                  discover_limit: int = 30) -> dict[str, Any]:
    """One-shot: discover -> backfill domains -> enrich -> intent-score -> harvest."""
    log.info("find_smb.start", area=area, service=service_type,
             target=target_count, discover=discover_limit)

    # 1. Discover
    disc_result = tool_discover(source="osm", area=area, limit=discover_limit)
    if not disc_result.get("ok"):
        return {"ok": False, "error": "discover_failed", "detail": disc_result}

    # 1b. Domain backfill — OSM gives many POIs without a website tag.
    # Web-search the rest to recover ~30-50% more usable companies.
    backfill_result = _backfill.backfill_all_pending(limit=discover_limit)

    # 2. Enrich pending
    enr_result = tool_enrich_batch(limit=discover_limit)

    # 3. Verify
    ver_result = tool_verify_batch(limit=discover_limit)

    # 4. Run jobs + news enrichment on the verified companies (intent feeders)
    with session_scope() as s:
        verified = (
            s.query(models.Company)
            .filter(models.Company.status == "verified")
            .order_by(models.Company.id.desc())
            .limit(target_count * 2)
            .all()
        )
        verified_ids_names = [(c.id, c.name, c.domain) for c in verified]

    for cid, cname, cdom in verified_ids_names:
        try:
            tool_jobs_lookup(company_id=cid, company_name=cname, domain=cdom)
        except Exception:
            pass
        try:
            tool_news_lookup(company_id=cid, company_name=cname, when="90d")
        except Exception:
            pass

    # 5. Rank by service fit
    ranked = tool_rank_buyers_for_service(service_type=service_type,
                                          limit=target_count)

    # 6. Harvest contacts on the top prospects
    top_ids = [p["company_id"] for p in ranked.get("prospects", [])][:target_count]
    contacts_added = 0
    for cid in top_ids:
        try:
            contacts_added += harvest_company(cid)
        except Exception as e:
            log.warning("find_smb.harvest_failed", cid=cid, error=str(e)[:80])

    # 7. Re-read contacts for the prospects to return
    with session_scope() as s:
        people_by_company: dict[int, list[dict[str, Any]]] = {}
        for cid in top_ids:
            ppl = []
            for ct in s.query(models.Contact).filter_by(company_id=cid).all():
                ppl.append({
                    "name": ct.full_name,
                    "title": ct.title,
                    "email": ct.email,
                    "phone": ct.phone_e164,
                    "confidence": ct.confidence_score,
                    "verified": ct.verified,
                })
            people_by_company[cid] = ppl

    return {
        "ok": True,
        "area": area,
        "service_type": service_type,
        "discover_inserted": disc_result.get("inserted"),
        "domains_backfilled": backfill_result.get("domains_found"),
        "enriched": enr_result.get("processed"),
        "verified": ver_result.get("verified"),
        "harvested_contacts": contacts_added,
        "prospects": [
            {**p, "contacts": people_by_company.get(p["company_id"], [])}
            for p in ranked.get("prospects", [])
        ],
    }


def tool_rank_prospects_by_intent(limit: int = 10,
                                  min_score: int = 0) -> dict[str, Any]:
    with session_scope() as s:
        candidates = (
            s.query(models.Company)
            .filter(models.Company.status.in_(["enriched", "verified", "harvested"]))
            .all()
        )
        scored = [_intent_score(c) for c in candidates]
    scored.sort(key=lambda x: -(x["scores"]["buyer_score"]))
    filtered = [r for r in scored if r["scores"]["buyer_score"] >= min_score]
    return {
        "count": len(filtered[:limit]),
        "total_scanned": len(scored),
        "prospects": filtered[:limit],
    }


# --- LinkedIn tools (search-snippet based, ToS-safe) ---


def tool_linkedin_enrich_profile(profile_url: str,
                                 max_queries: int = 3) -> dict[str, Any]:
    return _li_enrich.enrich_profile(profile_url, max_queries=max_queries)


def tool_linkedin_find_by_role(company_name: str, role: str,
                               limit: int = 10) -> dict[str, Any]:
    return _li_enrich.find_by_role(company_name, role, limit=limit)


def tool_find_person_everywhere(name: str, company: str | None = None,
                                limit_per_platform: int = 3) -> dict[str, Any]:
    return _person_everywhere.find_everywhere(name, company,
                                              limit_per_platform=limit_per_platform)


def tool_reddit_intent_search(query: str,
                              subreddits: list[str] | None = None,
                              limit: int = 25,
                              time_filter: str = "month") -> dict[str, Any]:
    if subreddits:
        return _reddit.search_intent(query, subreddits=subreddits, limit=limit,
                                     time_filter=time_filter)
    return _reddit.search_b2b_intent(query, limit=limit)


def tool_reddit_user_recent(username: str, limit: int = 20) -> dict[str, Any]:
    return _reddit.fetch_user_recent(username, limit=limit)


def tool_hackernews_intent_search(query: str, limit: int = 25,
                                  tags: str = "story",
                                  window_days: int = 90) -> dict[str, Any]:
    return _hn.search(query, limit=limit, tags=tags,
                      numeric_window_days=window_days)


def tool_linkedin_find_profiles(company_id: int | None = None,
                                company_name: str | None = None,
                                extra_terms: str | None = None,
                                limit: int = 15) -> dict[str, Any]:
    if not company_name and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                company_name = c.name
    if not company_name:
        return {"ok": False, "error": "no_company_name"}
    data = _linkedin.find_profiles_for_company(company_name, extra_terms=extra_terms,
                                               limit=limit)
    _persist_enrichment(company_id, "linkedin_profiles", data)
    return {"ok": True, **data}


def tool_linkedin_find_company_page(company_name: str) -> dict[str, Any]:
    return {"ok": True, **_linkedin.find_company_page(company_name)}


# --- SEC EDGAR ---


def tool_sec_edgar_lookup(company_name_or_ticker: str) -> dict[str, Any]:
    return {"ok": True, **_sec.lookup_public_company(company_name_or_ticker)}


# --- GitHub user search ---


def tool_github_user_search(company_or_org: str, limit: int = 20) -> dict[str, Any]:
    return {"ok": True, **_gh_users.search_users_at_company(company_or_org, limit=limit)}


# --- Hunter + EmailRep ---


def tool_hunter_domain_search(domain: str | None = None,
                              company_id: int | None = None,
                              limit: int = 25) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _email_apis.hunter_domain_search(dom, limit=limit)
    _persist_enrichment(company_id, "hunter", data)
    return {"ok": True, **data}


def tool_hunter_email_finder(first_name: str, last_name: str,
                             domain: str) -> dict[str, Any]:
    return {"ok": True, **_email_apis.hunter_email_finder(first_name, last_name, domain)}


def tool_email_reputation(email: str) -> dict[str, Any]:
    return {"ok": True, **_email_apis.emailrep(email)}


# --- Wayback historical emails ---


def tool_wayback_historical_emails(domain: str | None = None,
                                   company_id: int | None = None) -> dict[str, Any]:
    company_id, dom = _resolve_domain(company_id, domain)
    if not dom:
        return {"ok": False, "error": "no_domain"}
    data = _wayback_em.mine_historical_emails(dom)
    _persist_enrichment(company_id, "wayback_emails", data)
    return {"ok": True, **data}


# --- Mega-tool: find_people_everywhere ---


def tool_find_people_everywhere(company_id: int | None = None,
                                company_name: str | None = None,
                                domain: str | None = None) -> dict[str, Any]:
    """Run ALL contact-discovery sources, return a deduped combined list."""
    if not (company_name and domain) and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                company_name = company_name or c.name
                domain = domain or c.domain
    if not (company_name or domain):
        return {"ok": False, "error": "need company_name or domain"}

    combined: list[dict[str, Any]] = []

    # 1. LinkedIn (always — search-engine based, no key needed)
    if company_name:
        try:
            li = _linkedin.find_profiles_for_company(company_name, limit=15)
            for p in li.get("profiles", []):
                combined.append({
                    "source": "linkedin",
                    "name": p.get("name"),
                    "title": p.get("title"),
                    "email": None,
                    "linkedin_url": p.get("profile_url"),
                    "evidence": p.get("source_snippet"),
                })
        except Exception as e:
            log.warning("find_people.linkedin_failed", error=str(e)[:80])

    # 2. GitHub user search
    if company_name:
        try:
            gu = _gh_users.search_users_at_company(company_name, limit=15)
            for u in gu.get("users", []):
                combined.append({
                    "source": "github_users",
                    "name": u.get("name") or u.get("github_username"),
                    "title": u.get("bio"),
                    "email": u.get("email"),
                    "linkedin_url": None,
                    "github_url": u.get("profile_url"),
                    "evidence": f"github user @{u.get('github_username')}",
                })
        except Exception as e:
            log.warning("find_people.gh_users_failed", error=str(e)[:80])

    # 3. GitHub org commits (already implemented)
    if company_name or domain:
        try:
            import os
            token = os.environ.get("GITHUB_TOKEN") or None
            gh = _github_org.find_github_for_company(company_name or "",
                                                    domain or "", token=token)
            for em in gh.get("committer_emails_sample", []):
                local = em.split("@", 1)[0]
                # heuristic split — many committer emails use first.last
                guessed_name = local.replace(".", " ").replace("_", " ").title()
                combined.append({
                    "source": "github_commits",
                    "name": guessed_name if "." in local else None,
                    "title": None,
                    "email": em,
                    "linkedin_url": None,
                    "evidence": f"committer in {gh.get('org')} org",
                })
        except Exception as e:
            log.warning("find_people.gh_commits_failed", error=str(e)[:80])

    # 4. Hunter (if keyed)
    if domain:
        try:
            h = _email_apis.hunter_domain_search(domain, limit=25)
            for em in h.get("emails", []):
                first = em.get("first_name") or ""
                last = em.get("last_name") or ""
                full = (first + " " + last).strip() or None
                combined.append({
                    "source": "hunter",
                    "name": full,
                    "title": em.get("position"),
                    "email": em.get("email"),
                    "linkedin_url": em.get("linkedin"),
                    "twitter": em.get("twitter"),
                    "phone": em.get("phone_number"),
                    "confidence": em.get("confidence"),
                    "evidence": f"hunter verification={em.get('verification')}",
                })
        except Exception as e:
            log.warning("find_people.hunter_failed", error=str(e)[:80])

    # 5. Wayback historical emails
    if domain:
        try:
            wb = _wayback_em.mine_historical_emails(domain)
            for em in wb.get("emails", []):
                combined.append({
                    "source": "wayback",
                    "name": None,
                    "title": None,
                    "email": em,
                    "linkedin_url": None,
                    "evidence": "historical site snapshot",
                })
        except Exception as e:
            log.warning("find_people.wayback_failed", error=str(e)[:80])

    # Dedupe — by (lowercase email) then by (linkedin URL) then by (name)
    seen_emails: set[str] = set()
    seen_linkedin: set[str] = set()
    seen_names: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for c in combined:
        em = (c.get("email") or "").lower().strip()
        li = (c.get("linkedin_url") or "").lower().strip()
        nm = (c.get("name") or "").lower().strip()
        if em and em in seen_emails:
            continue
        if li and li in seen_linkedin:
            continue
        # Names alone are too noisy to dedupe with — only dedup if name+source match
        key_name = nm + "|" + c.get("source", "")
        if not em and not li and key_name in seen_names:
            continue
        if em: seen_emails.add(em)
        if li: seen_linkedin.add(li)
        if nm: seen_names.add(key_name)
        deduped.append(c)

    # Persist the combined harvest as an enrichment row for audit
    if company_id:
        _persist_enrichment(company_id, "find_people_everywhere",
                            {"sources_run": ["linkedin", "github_users",
                                             "github_commits", "hunter", "wayback"],
                             "raw_count": len(combined),
                             "deduped_count": len(deduped)})
    return {
        "ok": True,
        "company": company_name,
        "domain": domain,
        "raw_count": len(combined),
        "count": len(deduped),
        "people": deduped,
    }


# Dispatch -----------------------------------------------------------------


def dispatch(name: str, args: dict[str, Any]) -> dict[str, Any]:
    args = args or {}
    if name == "queue_stats":          return tool_queue_stats()
    if name == "discover":             return tool_discover(**args)
    if name == "enrich_batch":         return tool_enrich_batch(**args)
    if name == "verify_batch":         return tool_verify_batch(**args)
    if name == "harvest_batch":        return tool_harvest_batch(**args)
    if name == "list_recent_contacts": return tool_list_recent_contacts(**args)
    if name == "inspect_company":      return tool_inspect_company(**args)
    if name == "source_yields":        return tool_source_yields(**args)
    if name == "log_decision":         return tool_log_decision(**args)
    if name == "list_companies":       return tool_list_companies(**args)
    if name == "find_companies_with_pain":    return tool_find_companies_with_pain(**args)
    if name == "find_companies_missing_dmarc":return tool_find_companies_missing_dmarc(**args)
    # Web research
    if name == "web_search":              return tool_web_search(**args)
    if name == "find_company_homepages":  return tool_find_company_homepages(**args)
    if name == "research_company":        return tool_research_company(**args)
    if name == "add_company_from_url":    return tool_add_company_from_url(**args)
    # Goal
    if name == "start_goal":     return tool_start_goal(**args)
    if name == "check_goal":     return tool_check_goal()
    if name == "complete_goal":  return tool_complete_goal(**args)
    # Deep enrichment
    if name == "crtsh_subdomains":         return tool_crtsh_subdomains(**args)
    if name == "wikidata_lookup":          return tool_wikidata_lookup(**args)
    if name == "sitemap_discover":         return tool_sitemap_discover(**args)
    if name == "hibp_breaches":            return tool_hibp_breaches(**args)
    if name == "jobs_lookup":              return tool_jobs_lookup(**args)
    if name == "news_lookup":              return tool_news_lookup(**args)
    if name == "github_lookup":            return tool_github_lookup(**args)
    if name == "opencorporates_lookup":    return tool_opencorporates_lookup(**args)
    if name == "intent_score":             return tool_intent_score(**args)
    if name == "rank_prospects_by_intent": return tool_rank_prospects_by_intent(**args)
    if name == "rank_buyers_for_service":  return tool_rank_buyers_for_service(**args)
    if name == "find_smb_buyers_in_area":  return tool_find_smb_buyers_in_area(**args)
    if name == "backfill_missing_domains": return tool_backfill_missing_domains(**args)
    # LinkedIn (existing + deep enrichment)
    if name == "linkedin_find_profiles":      return tool_linkedin_find_profiles(**args)
    if name == "linkedin_find_company_page":  return tool_linkedin_find_company_page(**args)
    if name == "linkedin_enrich_profile":     return tool_linkedin_enrich_profile(**args)
    if name == "linkedin_find_by_role":       return tool_linkedin_find_by_role(**args)
    # Cross-platform identity
    if name == "find_person_everywhere":      return tool_find_person_everywhere(**args)
    # Reddit + HN intent
    if name == "reddit_intent_search":        return tool_reddit_intent_search(**args)
    if name == "reddit_user_recent":          return tool_reddit_user_recent(**args)
    if name == "hackernews_intent_search":    return tool_hackernews_intent_search(**args)
    # SEC EDGAR
    if name == "sec_edgar_lookup":            return tool_sec_edgar_lookup(**args)
    # GitHub user search
    if name == "github_user_search":          return tool_github_user_search(**args)
    # Email APIs
    if name == "hunter_domain_search":        return tool_hunter_domain_search(**args)
    if name == "hunter_email_finder":         return tool_hunter_email_finder(**args)
    if name == "email_reputation":            return tool_email_reputation(**args)
    # Wayback emails
    if name == "wayback_historical_emails":   return tool_wayback_historical_emails(**args)
    # Mega
    if name == "find_people_everywhere":      return tool_find_people_everywhere(**args)
    return {"error": f"unknown_tool: {name}"}
