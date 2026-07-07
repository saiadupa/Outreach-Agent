"""LinkedIn profile discovery — via public search-engine snippets.

LEGAL NOTE: We DO NOT scrape LinkedIn directly. We use general search
engines (which crawl LinkedIn with permission) to find:
  1. Public profile URLs of the form linkedin.com/in/<slug>
  2. The TITLE that the search engine indexed (e.g.
     "Susan Arlin - CEO at Acme - LinkedIn") — this is the search
     engine's index data, NOT LinkedIn site content.

We then parse name + role + company out of the snippet using regex.
This is ToS-safe and the same technique every legitimate
sales-intelligence vendor uses for "publicly available" LinkedIn data.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from outreach_agent.sources.duckduckgo import search
from outreach_agent.util.logging import get_logger

log = get_logger("harvest.linkedin")


# Regex patterns observed in real search-engine titles for LI profiles.
# Examples that match:
#   "Jane Smith - Senior Director, Marketing - Acme Inc | LinkedIn"
#   "Jane Smith - Chief Executive Officer at Acme - LinkedIn"
#   "Jane Smith - LinkedIn"
#   "Jane Smith on LinkedIn: ..."
_TITLE_PATTERNS = [
    # Name - Title - Company - LinkedIn
    re.compile(
        r"^([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*[-|·]\s*"
        r"(.{2,80}?)\s*[-|·]\s*(.{2,60}?)\s*[-|·]\s*LinkedIn",
        re.IGNORECASE,
    ),
    # Name - Title at Company - LinkedIn   (or | instead of -)
    re.compile(
        r"^([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*[-|·]\s*"
        r"(.{2,80}?)\s+at\s+(.{2,60}?)\s*[-|·]\s*LinkedIn",
        re.IGNORECASE,
    ),
    # Name | Title at Company
    re.compile(
        r"^([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*\|\s*"
        r"(.{2,80}?)\s+at\s+(.{2,60})",
        re.IGNORECASE,
    ),
    # Name - LinkedIn      (no title indexed)
    re.compile(
        r"^([A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*[-|]\s*LinkedIn",
        re.IGNORECASE,
    ),
]


def _parse_li_snippet(title: str, snippet: str) -> dict[str, Any] | None:
    if not title:
        return None
    t = title.strip().replace("\xa0", " ")
    for pattern in _TITLE_PATTERNS:
        m = pattern.match(t)
        if not m:
            continue
        groups = m.groups()
        name = groups[0].strip(" -|·").title()
        title_part = (groups[1].strip(" -|·") if len(groups) > 1 else None)
        company_part = (groups[2].strip(" -|·") if len(groups) > 2 else None)
        return {
            "name": name,
            "title": title_part,
            "company_from_snippet": company_part,
        }
    return None


def _is_li_profile_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.netloc.endswith("linkedin.com") and "/in/" in p.path
    except Exception:
        return False


# Match profile slug like /in/patrick-collison or /in/jane-smith-12345
_SLUG_RE = re.compile(r"/in/([A-Za-z][A-Za-z0-9\-]+)/?$")


def _name_from_slug(url: str) -> str | None:
    """Derive a probable name from the profile URL slug.
    /in/patrick-collison       -> 'Patrick Collison'
    /in/william-gaybrick-5730347 -> 'William Gaybrick'  (drops trailing numbers)
    /in/jdoe                   -> None (single short token isn't usable)
    """
    if not url:
        return None
    m = _SLUG_RE.search(url.split("?")[0])
    if not m:
        return None
    slug = m.group(1)
    # Strip trailing numeric suffixes (LinkedIn adds these for disambiguation)
    parts = [p for p in re.split(r"[-_]", slug) if p and not p.isdigit()]
    # Need at least 2 alpha tokens of >=2 chars each to be plausibly a name
    name_parts = [p for p in parts if len(p) >= 2 and p.isalpha()]
    if len(name_parts) < 2:
        return None
    return " ".join(p.title() for p in name_parts[:3])


def find_profiles_for_company(
    company_name: str,
    *,
    extra_terms: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Search for LinkedIn profiles associated with a company.

    Returns a list of {name, title, profile_url, source_snippet}. Up to `limit`
    distinct profiles. We dedupe by profile URL."""
    queries = [
        f'site:linkedin.com/in "{company_name}"',
        f'site:linkedin.com/in "{company_name}" CEO OR CTO OR CISO OR director OR manager',
    ]
    if extra_terms:
        queries.insert(0, f'site:linkedin.com/in "{company_name}" {extra_terms}')

    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for q in queries:
        results = search(q, limit=max(limit, 15))
        for r in results:
            url = r.get("url") or ""
            if not _is_li_profile_url(url):
                continue
            # Canonical URL: drop query string + trailing slash
            canon = url.split("?")[0].rstrip("/").lower()
            if canon in seen:
                continue
            seen.add(canon)
            parsed = _parse_li_snippet(r.get("title", ""), r.get("snippet", ""))
            if not parsed:
                parsed = {"name": None, "title": None, "company_from_snippet": None}
            # Fallback: derive name from URL slug if snippet parse failed
            if not parsed.get("name"):
                slug_name = _name_from_slug(canon)
                if slug_name:
                    parsed["name"] = slug_name
                    parsed["name_source"] = "url_slug"
            out.append({
                **parsed,
                "profile_url": canon,
                "source_snippet": (r.get("title", "") + " - " + r.get("snippet", ""))[:300],
            })
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    return {
        "query_company": company_name,
        "count": len(out),
        "profiles": out,
    }


def find_company_page(company_name: str) -> dict[str, Any]:
    """Find a company's LinkedIn page URL (linkedin.com/company/<slug>)."""
    q = f'site:linkedin.com/company "{company_name}"'
    results = search(q, limit=5)
    for r in results:
        url = (r.get("url") or "").split("?")[0]
        if "linkedin.com/company/" in url:
            return {
                "found": True,
                "url": url,
                "title": r.get("title"),
                "snippet": r.get("snippet"),
            }
    return {"found": False}
