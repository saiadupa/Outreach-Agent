"""GitHub user search — find people who list a company in their profile.

`https://api.github.com/search/users?q=<company>+in:bio,company` returns
GitHub users whose bio or company field matches. These are public
profiles + emails (when the user has set them as public).
"""
from __future__ import annotations

import os
import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.gh_users")

API = "https://api.github.com"
NOREPLY_RE = re.compile(r"@users\.noreply\.github\.com$", re.IGNORECASE)


def _headers() -> dict[str, str]:
    h = {"User-Agent": "OutreachAgentBot/0.1", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _get_json(url: str, *, params: dict | None = None, timeout: float = 15.0):
    try:
        with httpx.Client(timeout=timeout, headers=_headers(), follow_redirects=True) as c:
            r = c.get(url, params=params)
        if r.status_code in (403, 429):
            log.warning("gh_users.rate_limit", url=url)
            return None
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        log.debug("gh_users.error", error=str(e)[:120])
        return None


def search_users_at_company(company_or_org: str, *, limit: int = 20) -> dict[str, Any]:
    """Find GitHub users whose `company` field on their profile matches."""
    if not company_or_org:
        return {"users": [], "count": 0}
    q = f'"{company_or_org}" in:company'
    data = _get_json(f"{API}/search/users", params={"q": q, "per_page": min(limit, 30)})
    if not data:
        return {"users": [], "count": 0, "error": "rate_limit_or_unavailable"}

    items = data.get("items", [])
    users: list[dict[str, Any]] = []
    for it in items[:limit]:
        username = it.get("login")
        if not username:
            continue
        # Fetch the user's profile for email + name + bio
        profile = _get_json(f"{API}/users/{username}")
        if not profile:
            continue
        email = (profile.get("email") or "").lower().strip()
        if email and NOREPLY_RE.search(email):
            email = ""
        users.append({
            "github_username": username,
            "name": profile.get("name"),
            "email": email or None,
            "company_field": profile.get("company"),
            "location": profile.get("location"),
            "bio": (profile.get("bio") or "")[:200],
            "blog": profile.get("blog"),
            "twitter": profile.get("twitter_username"),
            "public_repos": profile.get("public_repos"),
            "followers": profile.get("followers"),
            "profile_url": profile.get("html_url"),
        })
    return {"users": users, "count": len(users), "company_query": company_or_org}
