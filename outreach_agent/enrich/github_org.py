"""GitHub org exploration + committer emails.

For companies with a public GitHub org, the GitHub REST API returns:
- public repo list + recent activity
- member count (org employees with public membership)
- top contributors per repo
- recent commit emails (public commits include author email by default)

Useful both for finding contacts AND as an intent signal (active engineering
team = likely buying dev tooling, cloud, security).

Free API (60 req/hr unauthenticated, 5000/hr with token).
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.github")

API = "https://api.github.com"
NOREPLY_RE = re.compile(r"@users\.noreply\.github\.com$")


def _headers(token: str | None = None) -> dict[str, str]:
    h = {"User-Agent": "OutreachAgentBot/0.1", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _get_json(url: str, token: str | None, timeout: float = 15.0):
    try:
        with httpx.Client(timeout=timeout, headers=_headers(token), follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code == 404:
            return None
        if r.status_code == 403:
            log.warning("github.rate_limit_or_forbidden", url=url)
            return None
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        log.debug("github.error", url=url, error=str(e)[:120])
        return None


def guess_org_slug(company_name: str, domain: str) -> list[str]:
    out: list[str] = []
    if domain:
        out.append(domain.split(".")[0])
    if company_name:
        slug = re.sub(r"[^a-zA-Z0-9-]", "", company_name.lower())
        if slug:
            out.append(slug)
    return list(dict.fromkeys(c for c in out if c))


def fetch_org(org: str, *, token: str | None = None) -> dict[str, Any]:
    info = _get_json(f"{API}/orgs/{org}", token)
    if not info:
        return {"found": False, "org": org}
    repos = _get_json(f"{API}/orgs/{org}/repos?per_page=20&sort=pushed", token) or []
    members = _get_json(f"{API}/orgs/{org}/public_members?per_page=30", token) or []

    # Sample commit emails from top recent repos
    commit_emails: set[str] = set()
    for repo in repos[:5]:
        name = repo.get("name")
        if not name:
            continue
        commits = _get_json(
            f"{API}/repos/{org}/{name}/commits?per_page=30", token) or []
        for cm in commits:
            author = (cm.get("commit") or {}).get("author") or {}
            email = (author.get("email") or "").lower().strip()
            if not email or NOREPLY_RE.search(email):
                continue
            commit_emails.add(email)

    return {
        "found": True,
        "org": org,
        "name": info.get("name"),
        "description": info.get("description"),
        "blog": info.get("blog"),
        "location": info.get("location"),
        "twitter": info.get("twitter_username"),
        "public_repos": info.get("public_repos"),
        "followers": info.get("followers"),
        "members_public_count": len(members),
        "top_recent_repos": [
            {"name": r.get("name"), "stars": r.get("stargazers_count"),
             "language": r.get("language"), "pushed_at": r.get("pushed_at"),
             "topics": r.get("topics", [])}
            for r in repos[:10]
        ],
        "committer_emails_sample": sorted(commit_emails)[:50],
        "member_logins": [m.get("login") for m in members][:30],
    }


def find_github_for_company(company_name: str, domain: str,
                            *, token: str | None = None) -> dict[str, Any]:
    """Try common slug guesses against GitHub orgs."""
    for slug in guess_org_slug(company_name, domain):
        info = fetch_org(slug, token=token)
        if info.get("found"):
            return info
    return {"found": False, "tried_slugs": guess_org_slug(company_name, domain)}
