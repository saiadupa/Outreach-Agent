"""Domain backfill — when a discovered company has no website domain
(common for OSM POIs that volunteers didn't tag fully), search the web
for the business and pull the most likely homepage URL.

This dramatically improves SMB yield since ~50% of OSM POIs lack websites.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from outreach_agent.sources.duckduckgo import search
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("enrich.domain_backfill")


# Domains we treat as aggregators / not the company's own site
AGGREGATORS = {
    "yelp.com", "bbb.org", "yellowpages.com", "facebook.com",
    "linkedin.com", "indeed.com", "manta.com", "thumbtack.com",
    "google.com", "maps.google.com", "wikipedia.org",
    "instagram.com", "twitter.com", "x.com", "youtube.com",
    "amazon.com", "ebay.com", "tripadvisor.com", "foursquare.com",
    "mapquest.com", "superpages.com", "mapsofworld.com",
}


def _is_aggregator(domain: str) -> bool:
    return any(domain == agg or domain.endswith("." + agg) for agg in AGGREGATORS)


def find_domain_for_business(name: str, city: str | None = None,
                              state: str | None = None) -> dict[str, Any]:
    """Search the web for a business by name (+ optional city/state).
    Returns the most likely company-owned domain."""
    if not name:
        return {"found": False}

    queries: list[str] = []
    if city and state:
        queries.append(f'"{name}" {city} {state}')
        queries.append(f'{name} {city} {state} official website')
    elif city:
        queries.append(f'"{name}" {city}')
    queries.append(f'"{name}" official website')

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()

    for q in queries:
        results = search(q, limit=8, sleep_s=0.4)
        for r in results:
            url = (r.get("url") or "").split("?")[0].strip()
            domain = normalize_domain(url)
            if not domain:
                continue
            if _is_aggregator(domain):
                continue
            if domain in seen:
                continue
            seen.add(domain)
            # Score candidates: prefer .com, prefer name in domain, prefer top result
            score = 0
            slug = re.sub(r"[^a-z0-9]", "", name.lower())[:20]
            domain_alpha = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
            if slug and slug in domain_alpha:
                score += 50
            if domain.endswith(".com"):
                score += 20
            if domain.endswith((".org", ".net")):
                score += 5
            # Penalize if it looks like a directory ("directory", "list", "review")
            for bad in ("director", "listings", "review", "rating"):
                if bad in domain:
                    score -= 30
            candidates.append({
                "domain": domain,
                "url": r.get("url"),
                "title": (r.get("title") or "")[:120],
                "snippet": (r.get("snippet") or "")[:160],
                "query": q,
                "score": score,
            })
        if candidates and max(c["score"] for c in candidates) >= 50:
            # Found a high-confidence match — no need to keep searching
            break

    if not candidates:
        return {"found": False, "queries_tried": queries}

    candidates.sort(key=lambda c: -c["score"])
    best = candidates[0]
    return {
        "found": True,
        "domain": best["domain"],
        "url": best["url"],
        "confidence": "high" if best["score"] >= 50 else "low",
        "title": best["title"],
        "candidates_considered": len(candidates),
        "top_candidates": candidates[:3],
    }


def backfill_company_domain(company_id: int) -> dict[str, Any]:
    """Look up a Company row in the DB; if it has no domain, find one and save it."""
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope
    from outreach_agent.db.dedupe import register_dedup_key

    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c:
            return {"ok": False, "error": "not_found"}
        if c.domain:
            return {"ok": True, "already_has_domain": c.domain, "company_id": company_id}
        name = c.name
        city = c.city
        state = c.state

    result = find_domain_for_business(name, city=city, state=state)
    if not result.get("found"):
        return {"ok": False, "error": "no_domain_found", **result}

    new_domain = result["domain"]
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        # Dedupe — if another company already has this domain, skip
        existing = (
            s.query(models.Company)
            .filter(models.Company.domain == new_domain,
                    models.Company.id != company_id)
            .first()
        )
        if existing:
            return {"ok": False, "error": "domain_owned_by_other_company",
                    "existing_company_id": existing.id, "domain": new_domain}
        c.domain = new_domain
        c.website_url = result.get("url")
        register_dedup_key(s, kind="domain", key_norm=new_domain, company_id=c.id)
        # Save an enrichment row for audit
        s.add(models.Enrichment(
            company_id=company_id, kind="domain_backfill",
            data=result, success=True,
        ))

    log.info("backfill.found", company_id=company_id,
             name=name, domain=new_domain, confidence=result.get("confidence"))
    return {"ok": True, "company_id": company_id, "domain": new_domain,
            "confidence": result.get("confidence")}


def backfill_all_pending(limit: int = 50) -> dict[str, Any]:
    """Backfill domains for all companies in 'discovered' state without a domain."""
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope

    with session_scope() as s:
        targets = (
            s.query(models.Company)
            .filter(models.Company.status == "discovered",
                    models.Company.domain.is_(None))
            .limit(limit)
            .all()
        )
        target_ids = [c.id for c in targets]

    found, errors = 0, 0
    for cid in target_ids:
        try:
            r = backfill_company_domain(cid)
            if r.get("ok") and r.get("domain"):
                found += 1
            else:
                errors += 1
        except Exception as e:
            errors += 1
            log.warning("backfill.error", company_id=cid, error=str(e)[:80])
    return {"ok": True, "processed": len(target_ids),
            "domains_found": found, "errors": errors}
