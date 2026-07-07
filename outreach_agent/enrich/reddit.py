"""Reddit intent-signal search.

Reddit tightened anonymous JSON access in 2024. We support two paths:

  1. OAuth client-credentials (RECOMMENDED) — free, 60 req/min, requires
     a free Reddit app registration at https://www.reddit.com/prefs/apps/
     Set REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET env vars.

  2. Anonymous fallback — tries old.reddit.com which is more lenient,
     but increasingly rate-limited. Will return 403s on bursts.

People asking for IT/security/AI services are explicit purchase-intent
prospects. We collect: username, post URL, what they said.
"""
from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.reddit")

SEARCH_URL = "https://oauth.reddit.com/search"
SUBR_SEARCH_URL = "https://oauth.reddit.com/r/{sub}/search"
ANON_SEARCH_URL = "https://old.reddit.com/search.json"
ANON_SUBR_SEARCH_URL = "https://old.reddit.com/r/{sub}/search.json"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"

# Reddit's policy: UA MUST be specific, includes app name + version + contact.
DEFAULT_UA = "linux:outreach_agent:v0.1 (by /u/anonymous)"


_TOKEN_CACHE: dict[str, Any] = {"token": None, "expires_at": 0}


def _get_oauth_token() -> str | None:
    """Returns a cached or freshly-fetched OAuth access token, or None
    if no client credentials are configured."""
    client_id = os.environ.get("REDDIT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        return None
    now = time.time()
    if _TOKEN_CACHE["token"] and _TOKEN_CACHE["expires_at"] > now + 30:
        return _TOKEN_CACHE["token"]
    try:
        with httpx.Client(timeout=10.0) as c:
            r = c.post(
                TOKEN_URL,
                data={"grant_type": "client_credentials"},
                auth=(client_id, client_secret),
                headers={"User-Agent": DEFAULT_UA},
            )
        if r.status_code != 200:
            log.warning("reddit.oauth_failed", status=r.status_code)
            return None
        data = r.json()
        token = data.get("access_token")
        if not token:
            return None
        _TOKEN_CACHE["token"] = token
        _TOKEN_CACHE["expires_at"] = now + int(data.get("expires_in", 3600))
        log.info("reddit.oauth_ok", expires_in=data.get("expires_in"))
        return token
    except Exception as e:
        log.debug("reddit.oauth_error", error=str(e)[:120])
        return None


def _headers(token: str | None = None) -> dict[str, str]:
    h = {"User-Agent": DEFAULT_UA, "Accept": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h

# Subreddits where B2B purchase intent appears
B2B_SUBREDDITS = [
    "sysadmin", "msp", "smallbusiness", "cybersecurity", "selfhosted",
    "smallbiz", "entrepreneur", "startups", "ITManagers", "ITCareerQuestions",
    "Office365", "AskNetsec", "Compliance", "smbiz", "smallbusinessideas",
]


def _fetch(url: str, params: dict, timeout: float = 12.0,
           anon_url: str | None = None) -> dict | None:
    """Try OAuth path first, fall back to anonymous old.reddit.com on failure."""
    token = _get_oauth_token()
    try:
        with httpx.Client(timeout=timeout, headers=_headers(token),
                          follow_redirects=True) as c:
            r = c.get(url, params=params)
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429:
            log.warning("reddit.rate_limited", url=url)
        elif r.status_code in (401, 403):
            log.debug("reddit.auth_failed_falling_back", status=r.status_code)
        else:
            log.warning("reddit.bad_status", status=r.status_code, url=url)
    except Exception as e:
        log.debug("reddit.error", error=str(e)[:120])

    # Fallback: anonymous old.reddit.com
    if not anon_url:
        return None
    try:
        with httpx.Client(timeout=timeout, headers=_headers(),
                          follow_redirects=True) as c:
            r = c.get(anon_url, params=params)
        if r.status_code != 200:
            log.warning("reddit.anon_bad_status", status=r.status_code)
            return None
        return r.json()
    except Exception as e:
        log.debug("reddit.anon_error", error=str(e)[:120])
        return None


def _slim_post(post: dict) -> dict[str, Any]:
    d = post.get("data") or {}
    return {
        "title": d.get("title"),
        "selftext_preview": (d.get("selftext") or "")[:600],
        "author": d.get("author"),
        "subreddit": d.get("subreddit"),
        "permalink": "https://www.reddit.com" + (d.get("permalink") or ""),
        "url": d.get("url"),
        "score": d.get("score"),
        "num_comments": d.get("num_comments"),
        "created_utc": d.get("created_utc"),
        "created_iso": (
            datetime.fromtimestamp(d["created_utc"], tz=timezone.utc).isoformat()
            if d.get("created_utc") else None
        ),
        "post_id": d.get("id"),
        "flair": d.get("link_flair_text"),
    }


def search_intent(
    query: str,
    *,
    subreddits: list[str] | None = None,
    limit: int = 25,
    sort: str = "relevance",       # 'relevance' | 'new' | 'top'
    time_filter: str = "month",    # 'all' | 'year' | 'month' | 'week'
) -> dict[str, Any]:
    """Search Reddit for posts matching an intent query.

    If `subreddits` is None, searches all of Reddit. Otherwise restricts
    to the listed subreddits (one query each, results merged)."""
    if not query:
        return {"posts": [], "count": 0}

    all_posts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    subs = subreddits if subreddits else [None]

    for sub in subs:
        if sub:
            url = SUBR_SEARCH_URL.format(sub=sub)
            anon_url = ANON_SUBR_SEARCH_URL.format(sub=sub)
            params = {"q": query, "restrict_sr": "on", "limit": min(limit, 25),
                      "sort": sort, "t": time_filter}
        else:
            url = SEARCH_URL
            anon_url = ANON_SEARCH_URL
            params = {"q": query, "limit": min(limit, 25),
                      "sort": sort, "t": time_filter}

        data = _fetch(url, params, anon_url=anon_url)
        if not data:
            continue
        children = ((data.get("data") or {}).get("children") or [])
        for c in children:
            slim = _slim_post(c)
            if not slim.get("post_id") or slim["post_id"] in seen_ids:
                continue
            seen_ids.add(slim["post_id"])
            all_posts.append(slim)
            if len(all_posts) >= limit:
                break
        if len(all_posts) >= limit:
            break

    return {
        "query": query,
        "subreddits_searched": [s for s in subs if s],
        "count": len(all_posts),
        "posts": all_posts[:limit],
    }


def search_b2b_intent(query: str, limit: int = 25) -> dict[str, Any]:
    """Convenience wrapper — search across known B2B-buyer subreddits."""
    return search_intent(query, subreddits=B2B_SUBREDDITS, limit=limit)


def fetch_user_recent(username: str, limit: int = 20) -> dict[str, Any]:
    """Pull a Reddit user's recent submissions + comments. Useful for
    learning what a known username actually cares about."""
    if not username or username.lower() in {"deleted", "automoderator", "[deleted]"}:
        return {"user": username, "posts": [], "comments": []}

    posts_url = f"https://oauth.reddit.com/user/{username}/submitted"
    comments_url = f"https://oauth.reddit.com/user/{username}/comments"
    anon_posts_url = f"https://old.reddit.com/user/{username}/submitted.json"
    anon_comments_url = f"https://old.reddit.com/user/{username}/comments.json"

    posts_data = _fetch(posts_url, {"limit": limit}, anon_url=anon_posts_url) or {}
    comments_data = _fetch(comments_url, {"limit": limit}, anon_url=anon_comments_url) or {}

    posts = [_slim_post(c) for c in ((posts_data.get("data") or {}).get("children") or [])]
    comments = []
    for c in ((comments_data.get("data") or {}).get("children") or []):
        d = c.get("data") or {}
        comments.append({
            "subreddit": d.get("subreddit"),
            "body_preview": (d.get("body") or "")[:300],
            "permalink": "https://www.reddit.com" + (d.get("permalink") or ""),
            "score": d.get("score"),
            "created_utc": d.get("created_utc"),
        })

    return {
        "user": username,
        "post_count": len(posts),
        "comment_count": len(comments),
        "posts": posts,
        "comments": comments,
    }
