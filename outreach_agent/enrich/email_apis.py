"""Optional paid/freemium email-enrichment APIs.

Hunter.io: 25 free searches/month; requires HUNTER_API_KEY.
EmailRep:  free for low-volume; reputation lookups; no key required for
           limited use, optional EMAILREP_API_KEY for higher quotas.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.email_apis")


# ---- Hunter.io --------------------------------------------------------------

HUNTER_BASE = "https://api.hunter.io/v2"


def hunter_domain_search(domain: str, *, limit: int = 25) -> dict[str, Any]:
    """List the contacts Hunter has for a domain.
    Returns {emails: [{value, first_name, last_name, position, confidence}, ...]}
    """
    key = os.environ.get("HUNTER_API_KEY", "").strip()
    if not key:
        return {"configured": False, "error": "no_HUNTER_API_KEY"}
    try:
        with httpx.Client(timeout=15.0) as c:
            r = c.get(f"{HUNTER_BASE}/domain-search",
                      params={"domain": domain, "limit": limit, "api_key": key})
        if r.status_code != 200:
            return {"error": f"http {r.status_code}", "configured": True}
        data = ((r.json() or {}).get("data") or {})
    except Exception as e:
        return {"error": str(e)[:120], "configured": True}

    emails = data.get("emails") or []
    slim = [
        {
            "email": e.get("value"),
            "first_name": e.get("first_name"),
            "last_name": e.get("last_name"),
            "position": e.get("position"),
            "confidence": e.get("confidence"),
            "department": e.get("department"),
            "seniority": e.get("seniority"),
            "linkedin": e.get("linkedin"),
            "twitter": e.get("twitter"),
            "phone_number": e.get("phone_number"),
            "verification": (e.get("verification") or {}).get("status"),
            "sources_count": len(e.get("sources") or []),
        }
        for e in emails
    ]
    return {
        "domain": domain,
        "organization": data.get("organization"),
        "pattern": data.get("pattern"),
        "count": len(slim),
        "emails": slim,
        "configured": True,
    }


def hunter_email_finder(first_name: str, last_name: str,
                       domain: str) -> dict[str, Any]:
    """Hunter's pattern-based finder for a specific person."""
    key = os.environ.get("HUNTER_API_KEY", "").strip()
    if not key:
        return {"configured": False, "error": "no_HUNTER_API_KEY"}
    try:
        with httpx.Client(timeout=12.0) as c:
            r = c.get(f"{HUNTER_BASE}/email-finder",
                      params={"first_name": first_name, "last_name": last_name,
                              "domain": domain, "api_key": key})
        if r.status_code != 200:
            return {"error": f"http {r.status_code}", "configured": True}
        data = ((r.json() or {}).get("data") or {})
    except Exception as e:
        return {"error": str(e)[:120], "configured": True}
    return {
        "email": data.get("email"),
        "score": data.get("score"),
        "verification": (data.get("verification") or {}).get("status"),
        "sources": len(data.get("sources") or []),
        "configured": True,
    }


# ---- EmailRep ---------------------------------------------------------------

EMAILREP_BASE = "https://emailrep.io"


def emailrep(email: str) -> dict[str, Any]:
    """Look up an email's reputation — sentiment + presence across the web.
    Free for low volume; no key required."""
    headers = {"User-Agent": "OutreachAgentBot/0.1", "Accept": "application/json"}
    key = os.environ.get("EMAILREP_API_KEY", "").strip()
    if key:
        headers["Key"] = key
    try:
        with httpx.Client(timeout=10.0, headers=headers) as c:
            r = c.get(f"{EMAILREP_BASE}/{email}")
        if r.status_code in (401, 429):
            return {"error": f"http {r.status_code}",
                    "note": "rate-limited or needs key"}
        if r.status_code != 200:
            return {"error": f"http {r.status_code}"}
        d = r.json() or {}
    except Exception as e:
        return {"error": str(e)[:120]}

    det = d.get("details") or {}
    return {
        "email": d.get("email"),
        "reputation": d.get("reputation"),       # 'high'/'medium'/'low'/'none'
        "suspicious": d.get("suspicious"),
        "references": d.get("references"),       # public web presence count
        "profiles": det.get("profiles"),         # list of social platforms
        "blacklisted": det.get("blacklisted"),
        "disposable": det.get("disposable"),
        "first_seen": det.get("first_seen"),
        "last_seen": det.get("last_seen"),
        "credentials_leaked": det.get("credentials_leaked"),
        "data_breach": det.get("data_breach"),
        "domain_exists": det.get("domain_exists"),
        "domain_reputation": det.get("domain_reputation"),
    }
