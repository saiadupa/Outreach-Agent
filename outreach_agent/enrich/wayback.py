"""Wayback Machine — earliest capture date."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.wayback")


def first_capture(domain: str, *, timeout: float = 20.0) -> dict[str, Any]:
    """Return the earliest Wayback capture timestamp for a domain (if any)."""
    url = f"http://archive.org/wayback/available?url={domain}&timestamp=19960101"
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            resp = c.get(url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        log.debug("wayback.error", domain=domain, error=str(e))
        return {"first_capture": None, "error": str(e)}

    snap = (data.get("archived_snapshots") or {}).get("closest") or {}
    ts = snap.get("timestamp")
    if not ts:
        return {"first_capture": None}
    try:
        dt = datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return {"first_capture": ts}
    age_days = (datetime.now(timezone.utc) - dt).days
    return {
        "first_capture": dt.isoformat(),
        "wayback_url": snap.get("url"),
        "age_days": age_days,
    }
