"""Enrichment pipeline — orchestrates all enrichers and persists results."""
from __future__ import annotations

from typing import Any

from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.enrich.dns_check import resolve_dns
from outreach_agent.enrich.tech_stack import detect as detect_tech
from outreach_agent.enrich.wayback import first_capture
from outreach_agent.enrich.website import probe_site
from outreach_agent.enrich.whois_check import query_whois
from outreach_agent.util.logging import get_logger

log = get_logger("enrich.pipeline")


ENRICHERS = ["whois", "dns", "website", "tech", "wayback"]


def _save(s, company_id: int, kind: str, data: dict[str, Any], success: bool, error: str | None = None) -> None:
    row = models.Enrichment(
        company_id=company_id, kind=kind, data=data,
        success=success, error=error,
    )
    s.add(row)


def enrich_company(company_id: int) -> dict[str, Any]:
    """Run all enrichers for one company. Persists results, returns summary."""
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c:
            return {"ok": False, "error": "company_not_found"}
        domain = c.domain
        website = c.website_url or (f"https://{domain}" if domain else None)

    if not domain:
        log.info("enrich.skipped_no_domain", company_id=company_id)
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if c:
                c.status = "rejected"
                c.rejection_reason = "no_domain"
        return {"ok": False, "error": "no_domain"}

    log.info("enrich.start", company_id=company_id, domain=domain)
    results: dict[str, Any] = {"company_id": company_id, "domain": domain}

    # WHOIS
    try:
        data = query_whois(domain)
        results["whois"] = data
        with session_scope() as s:
            _save(s, company_id, "whois", data, success="error" not in data, error=data.get("error"))
    except Exception as e:
        log.warning("enrich.whois_failed", domain=domain, error=str(e))
        with session_scope() as s:
            _save(s, company_id, "whois", {}, success=False, error=str(e))

    # DNS
    try:
        data = resolve_dns(domain)
        results["dns"] = data
        with session_scope() as s:
            _save(s, company_id, "dns", data, success=True)
    except Exception as e:
        with session_scope() as s:
            _save(s, company_id, "dns", {}, success=False, error=str(e))

    # Website probe
    try:
        data = probe_site(domain)
        results["website"] = data
        with session_scope() as s:
            _save(s, company_id, "website", data, success=True)
    except Exception as e:
        with session_scope() as s:
            _save(s, company_id, "website", {}, success=False, error=str(e))

    # Tech stack
    try:
        data = detect_tech(website or f"https://{domain}")
        results["tech"] = data
        with session_scope() as s:
            _save(s, company_id, "tech", data, success="error" not in data)
    except Exception as e:
        with session_scope() as s:
            _save(s, company_id, "tech", {}, success=False, error=str(e))

    # Wayback
    try:
        data = first_capture(domain)
        results["wayback"] = data
        with session_scope() as s:
            _save(s, company_id, "wayback", data, success=True)
    except Exception as e:
        with session_scope() as s:
            _save(s, company_id, "wayback", {}, success=False, error=str(e))

    # Promote status
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if c and c.status == "discovered":
            c.status = "enriched"

    log.info("enrich.done", company_id=company_id, kinds=list(results.keys()))
    return results
