"""Hacker News intent search via Algolia.

HN has a free, no-auth Algolia search endpoint. Technical SMBs and
founders often post hiring/seeking threads here that surface direct
purchase intent for AI/cyber/DevOps services.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.hn")

API = "https://hn.algolia.com/api/v1"


def search(
    query: str,
    *,
    limit: int = 25,
    tags: str = "story",            # 'story' | 'comment' | '(story,comment)'
    numeric_window_days: int | None = 90,
) -> dict[str, Any]:
    """Search HN by relevance for a query. Returns submissions or comments."""
    if not query:
        return {"hits": [], "count": 0}

    params: dict[str, Any] = {"query": query, "tags": tags, "hitsPerPage": min(limit, 50)}
    if numeric_window_days:
        cutoff = int(datetime.now(timezone.utc).timestamp()) - numeric_window_days * 86400
        params["numericFilters"] = f"created_at_i>{cutoff}"

    try:
        with httpx.Client(timeout=12.0,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(f"{API}/search", params=params)
        if r.status_code != 200:
            log.warning("hn.bad_status", status=r.status_code)
            return {"hits": [], "count": 0, "error": f"http {r.status_code}"}
        data = r.json()
    except Exception as e:
        log.debug("hn.error", error=str(e)[:120])
        return {"hits": [], "count": 0, "error": str(e)[:120]}

    hits: list[dict[str, Any]] = []
    for h in data.get("hits", []):
        hits.append({
            "object_id": h.get("objectID"),
            "title": h.get("title"),
            "author": h.get("author"),
            "url": h.get("url"),
            "story_url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
            "points": h.get("points"),
            "num_comments": h.get("num_comments"),
            "created_at": h.get("created_at"),
            "comment_text_preview": (h.get("comment_text") or "")[:400] if h.get("comment_text") else None,
            "story_text_preview": (h.get("story_text") or "")[:400] if h.get("story_text") else None,
        })
    return {
        "query": query,
        "window_days": numeric_window_days,
        "count": len(hits),
        "hits": hits[:limit],
    }


def fetch_user(username: str) -> dict[str, Any]:
    """Pull an HN user's profile (about + karma + submitted count)."""
    if not username:
        return {"user": None}
    try:
        with httpx.Client(timeout=10.0,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(f"{API}/users/{username}")
        if r.status_code != 200:
            return {"user": username, "found": False}
        d = r.json() or {}
    except Exception as e:
        return {"user": username, "found": False, "error": str(e)[:120]}
    return {
        "user": d.get("username"),
        "found": True,
        "karma": d.get("karma"),
        "about": (d.get("about") or "")[:1000],
        "created_at": d.get("created_at"),
        "submission_count": d.get("submission_count"),
        "comment_count": d.get("comment_count"),
    }
