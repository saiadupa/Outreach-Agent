"""Mine historical site snapshots from Wayback Machine for emails that may
no longer be on the live site (e.g. an older team page).

For each domain we:
  1. Query Wayback's CDX API for snapshots of /team, /about, /contact, etc.
  2. Pull a small sample (oldest + most recent) and regex out emails.
  3. Return the union.

Useful when a company removed a public team page recently — Wayback still
has it.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.wayback_emails")

CDX_URL = "http://web.archive.org/cdx/search/cdx"
WAYBACK_SNAPSHOT = "https://web.archive.org/web/{ts}/{url}"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

PROBE_PATHS = ["/about", "/about-us", "/team", "/our-team", "/leadership",
               "/contact", "/contact-us", "/people", "/staff"]


def _cdx_snapshots(url: str, limit: int = 10) -> list[tuple[str, str]]:
    """Return (timestamp, original_url) tuples for snapshots of this URL."""
    try:
        with httpx.Client(timeout=15.0,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(CDX_URL, params={
                "url": url, "output": "json", "limit": limit,
                "filter": "statuscode:200", "collapse": "digest",
            })
        if r.status_code != 200:
            return []
        rows = r.json()
        # First row is the header
        return [(row[1], row[2]) for row in rows[1:limit + 1]]
    except Exception as e:
        log.debug("wayback_cdx.error", url=url, error=str(e)[:120])
        return []


def _fetch_snapshot(timestamp: str, original_url: str,
                    timeout: float = 15.0) -> str:
    snap = WAYBACK_SNAPSHOT.format(ts=timestamp, url=original_url)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(snap)
        return r.text or "" if r.status_code == 200 else ""
    except Exception as e:
        log.debug("wayback_fetch.error", url=snap, error=str(e)[:120])
        return ""


def mine_historical_emails(domain: str, *, max_snapshots: int = 3) -> dict[str, Any]:
    """Returns emails found across historical snapshots of team/contact pages."""
    base = f"https://{domain}"
    found_emails: set[str] = set()
    snapshots_checked: list[dict[str, str]] = []
    for path in PROBE_PATHS:
        url = base + path
        snaps = _cdx_snapshots(url, limit=max_snapshots)
        for ts, orig in snaps:
            body = _fetch_snapshot(ts, orig)
            if not body:
                continue
            found = {e.lower() for e in EMAIL_RE.findall(body)
                     if e.lower().endswith(f"@{domain}")}
            if found:
                snapshots_checked.append({"timestamp": ts, "url": orig,
                                          "emails_found": len(found)})
                found_emails.update(found)
            if len(snapshots_checked) >= max_snapshots * 2:
                break
        if len(snapshots_checked) >= max_snapshots * 2:
            break
    return {
        "domain": domain,
        "emails": sorted(found_emails),
        "email_count": len(found_emails),
        "snapshots_checked": snapshots_checked[:10],
    }
