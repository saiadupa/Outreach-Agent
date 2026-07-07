"""OpenCorporates API — corporate registry lookups.

Returns: legal name, registered address, status (active/dissolved), officers
(directors, CEO, CFO), incorporation date, jurisdiction. Free tier allows
~500 requests/month without a key, more with a key.
"""
from __future__ import annotations

from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.opencorporates")

API = "https://api.opencorporates.com/v0.4"


def _get(path: str, params: dict, timeout: float = 15.0) -> dict | None:
    try:
        with httpx.Client(timeout=timeout,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(f"{API}{path}", params=params)
        if r.status_code == 429:
            log.warning("opencorp.rate_limited")
            return None
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        log.debug("opencorp.error", error=str(e)[:120])
        return None


def search_company(name: str, *, jurisdiction: str | None = None,
                   limit: int = 5) -> dict[str, Any]:
    """Find companies by name; optionally narrow by jurisdiction (e.g. 'us_mi')."""
    params: dict[str, Any] = {"q": name, "per_page": min(limit, 30)}
    if jurisdiction:
        params["jurisdiction_code"] = jurisdiction
    data = _get("/companies/search", params)
    if not data:
        return {"matches": [], "count": 0}
    companies = ((data.get("results") or {}).get("companies") or [])
    out: list[dict[str, Any]] = []
    for wrapper in companies[:limit]:
        c = wrapper.get("company") or {}
        out.append({
            "name": c.get("name"),
            "jurisdiction": c.get("jurisdiction_code"),
            "company_number": c.get("company_number"),
            "status": c.get("current_status"),
            "company_type": c.get("company_type"),
            "incorporation_date": c.get("incorporation_date"),
            "dissolution_date": c.get("dissolution_date"),
            "registry_url": c.get("opencorporates_url"),
            "registered_address": (c.get("registered_address_in_full") or "").strip(),
        })
    return {"matches": out, "count": len(out)}


def fetch_officers(jurisdiction: str, company_number: str) -> dict[str, Any]:
    """For a specific company, fetch officers (directors, executives)."""
    data = _get(f"/companies/{jurisdiction}/{company_number}/officers", {})
    if not data:
        return {"officers": []}
    officers = ((data.get("results") or {}).get("officers") or [])
    out: list[dict[str, Any]] = []
    for o in officers[:30]:
        ent = o.get("officer") or {}
        out.append({
            "name": ent.get("name"),
            "position": ent.get("position"),
            "start_date": ent.get("start_date"),
            "end_date": ent.get("end_date"),
            "current": not ent.get("end_date"),
        })
    return {"officers": out, "count": len(out)}
