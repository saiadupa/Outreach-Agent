"""WHOIS enrichment."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import whois

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.whois")


def _as_dt(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def query_whois(domain: str) -> dict[str, Any]:
    try:
        rec = whois.whois(domain)
    except Exception as e:
        log.debug("whois.error", domain=domain, error=str(e))
        return {"error": str(e)}

    created = _as_dt(rec.creation_date)
    expires = _as_dt(rec.expiration_date)
    updated = _as_dt(rec.updated_date)

    age_days: int | None = None
    if created:
        age_days = (datetime.now(timezone.utc) - created).days

    status = rec.status if not isinstance(rec.status, list) else rec.status
    if isinstance(status, list):
        status_list = [str(x) for x in status]
    else:
        status_list = [str(status)] if status else []

    return {
        "registrar": str(rec.registrar) if rec.registrar else None,
        "created": created.isoformat() if created else None,
        "expires": expires.isoformat() if expires else None,
        "updated": updated.isoformat() if updated else None,
        "age_days": age_days,
        "status": status_list,
        "name_servers": [str(x) for x in (rec.name_servers or [])][:10] if rec.name_servers else [],
        "country": str(rec.country) if getattr(rec, "country", None) else None,
        "org": str(rec.org) if getattr(rec, "org", None) else None,
    }
