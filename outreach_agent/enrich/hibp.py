"""Have I Been Pwned — breach + password compromise lookups.

For breach-by-domain searches, HIBP requires an API key
(https://haveibeenpwned.com/API/Key — $3.95/mo commercial; free for
genuine non-commercial use).

For password-was-breached checks, the public Pwned Passwords endpoint is
free and anonymous (k-anonymity SHA-1 prefix search).
"""
from __future__ import annotations

import hashlib
from typing import Any

import httpx

from outreach_agent.config import settings
from outreach_agent.util.logging import get_logger

log = get_logger("enrich.hibp")

HIBP_BASE = "https://haveibeenpwned.com/api/v3"
PWNED_PASSWORDS = "https://api.pwnedpasswords.com/range"


def _hibp_headers() -> dict[str, str]:
    return {
        "hibp-api-key": settings.hibp_key,
        "user-agent": "OutreachAgentBot/0.1",
        "Accept": "application/json",
    }


def list_domain_breaches(domain: str, *, timeout: float = 20.0) -> dict[str, Any]:
    """List all breaches that exposed accounts on this domain.

    Uses HIBP's `/breaches?domain=...` endpoint, which IS free + anonymous
    (no key required) — it returns global breach metadata filtered by domain.
    """
    url = f"{HIBP_BASE}/breaches"
    try:
        with httpx.Client(timeout=timeout,
                          headers={"User-Agent": "OutreachAgentBot/0.1",
                                   "Accept": "application/json"}) as c:
            r = c.get(url, params={"domain": domain})
        if r.status_code != 200:
            return {"matched": False, "breaches": [], "error": f"http {r.status_code}"}
        rows = r.json() or []
    except Exception as e:
        return {"matched": False, "breaches": [], "error": str(e)[:120]}

    # Slim down — full breach objects are huge
    slim = [
        {
            "name": b.get("Name"),
            "title": b.get("Title"),
            "breach_date": b.get("BreachDate"),
            "pwn_count": b.get("PwnCount"),
            "domain": b.get("Domain"),
            "data_classes": b.get("DataClasses"),
            "verified": b.get("IsVerified"),
            "sensitive": b.get("IsSensitive"),
        }
        for b in rows
    ]
    return {
        "matched": len(slim) > 0,
        "breaches": slim,
        "breach_count": len(slim),
        "total_accounts_exposed": sum((b.get("pwn_count") or 0) for b in slim),
    }


def check_password_breached(password: str, *, timeout: float = 8.0) -> int:
    """Returns the breach count for a password via k-anonymity prefix search.
    Free + anonymous. Returns -1 on lookup failure."""
    sha1 = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    try:
        with httpx.Client(timeout=timeout,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(f"{PWNED_PASSWORDS}/{prefix}")
        if r.status_code != 200:
            return -1
        for line in (r.text or "").splitlines():
            h, _, count = line.partition(":")
            if h.strip() == suffix:
                try:
                    return int(count.strip())
                except ValueError:
                    return 0
        return 0
    except Exception:
        return -1
