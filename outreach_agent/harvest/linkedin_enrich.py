"""Deep LinkedIn profile enrichment via search-engine snippet aggregation.

Given a LinkedIn profile URL, we run 2-3 follow-up search queries on
search engines (Brave / DDG / Mojeek / Bing) and parse the indexed
snippets to extract: name, headline, current title, current company,
location.

LEGAL: We do NOT visit linkedin.com directly. We read search-engine
indexes. Public information that Google/Bing/etc. have already indexed
is fair use — we're not bypassing LinkedIn's robots.txt or auth wall.
"""
from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlparse

from outreach_agent.harvest.linkedin import _name_from_slug
from outreach_agent.sources.duckduckgo import search
from outreach_agent.util.logging import get_logger

log = get_logger("harvest.linkedin_enrich")


# Common LinkedIn title formats search engines index:
#   "Name - Headline - LinkedIn"
#   "Name | Title at Company | LinkedIn"
#   "Name - Title at Company | Location | LinkedIn"
_TITLE_AT_COMPANY = re.compile(
    r"^(?P<name>[A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*[-|·]\s*"
    r"(?P<title>.{2,80}?)\s+(?:at|@)\s+(?P<company>.{2,60}?)\s*[-|·]",
    re.IGNORECASE,
)
_NAME_DASH_HEADLINE = re.compile(
    r"^(?P<name>[A-Z][\w'\-]+(?:\s+[A-Z][\w'\-]+){1,3})\s*[-|·]\s*"
    r"(?P<headline>.{4,120}?)\s*[-|·]\s*LinkedIn",
    re.IGNORECASE,
)
_LOCATION_RE = re.compile(
    r"\b(?:located in|based in|from)\s+([A-Z][\w,\s]{3,40}?)(?:\.|,|$)",
    re.IGNORECASE,
)
_GREATER_AREA_RE = re.compile(
    r"\b(Greater\s+[A-Z][\w]+\s+(?:Area|Region)|"
    r"[A-Z][\w]+,\s+[A-Z]{2}|"
    r"[A-Z][\w]+\s+(?:Bay\s+)?Area)\b"
)


def _profile_slug(url: str) -> str | None:
    try:
        path = urlparse(url).path
        m = re.search(r"/in/([^/?#]+)", path)
        return m.group(1) if m else None
    except Exception:
        return None


def _aggregate_snippets(snippets: list[dict]) -> dict[str, Any]:
    """Merge data from multiple search-engine snippets into one profile."""
    best_name: str | None = None
    best_title: str | None = None
    best_company: str | None = None
    best_headline: str | None = None
    best_location: str | None = None
    sources: list[str] = []

    for s in snippets:
        title = (s.get("title") or "").strip()
        snippet = (s.get("snippet") or "").strip()
        text = title + " - " + snippet
        if not title:
            continue
        sources.append(s.get("_backend") or "unknown")

        # Try "Name - Title at Company" first
        m = _TITLE_AT_COMPANY.search(title)
        if m:
            if not best_name:
                best_name = m.group("name").strip()
            if not best_title:
                best_title = m.group("title").strip()
            if not best_company:
                best_company = m.group("company").strip()

        # Try "Name - Headline - LinkedIn"
        m2 = _NAME_DASH_HEADLINE.search(title)
        if m2:
            if not best_name:
                best_name = m2.group("name").strip()
            if not best_headline:
                hd = m2.group("headline").strip().rstrip(" -|")
                if 4 <= len(hd) <= 140:
                    best_headline = hd

        # Try to find a location string in title+snippet
        loc_m = _LOCATION_RE.search(text)
        if loc_m and not best_location:
            best_location = loc_m.group(1).strip().rstrip(".,")
        gm = _GREATER_AREA_RE.search(text)
        if gm and not best_location:
            best_location = gm.group(1).strip()

    return {
        "name": best_name,
        "headline": best_headline,
        "title": best_title,
        "company": best_company,
        "location": best_location,
        "sources_used": list(dict.fromkeys(sources)),
    }


def enrich_profile(profile_url: str, *, max_queries: int = 3) -> dict[str, Any]:
    """Enrich a LinkedIn profile URL with name/title/company/location
    by reading search-engine indexes."""
    slug = _profile_slug(profile_url)
    if not slug:
        return {"ok": False, "error": "not_a_profile_url", "profile_url": profile_url}

    name_from_slug = _name_from_slug(profile_url)
    queries: list[str] = []

    # Query 1: just the slug — usually pulls the LinkedIn cache snippet
    queries.append(f'"{slug}" site:linkedin.com/in')

    # Query 2: name (from slug) + linkedin
    if name_from_slug:
        queries.append(f'"{name_from_slug}" linkedin')

    # Query 3: name + "at" (catches "Name at Company" snippets)
    if name_from_slug and max_queries >= 3:
        queries.append(f'"{name_from_slug}" "at" site:linkedin.com/in')

    all_snippets: list[dict] = []
    for q in queries[:max_queries]:
        results = search(q, limit=8, sleep_s=0.5)
        for r in results:
            url = (r.get("url") or "")
            if "linkedin.com/in" not in url:
                continue
            r["_backend"] = "search"
            all_snippets.append(r)
        # Polite delay between queries
        time.sleep(0.3)

    aggregated = _aggregate_snippets(all_snippets)
    # Fallback: name from slug if we couldn't find a better one
    if not aggregated.get("name") and name_from_slug:
        aggregated["name"] = name_from_slug

    return {
        "ok": True,
        "profile_url": profile_url,
        "slug": slug,
        "queries_run": queries[:max_queries],
        "snippets_collected": len(all_snippets),
        **aggregated,
    }


def find_by_role(company_name: str, role: str, *, limit: int = 10) -> dict[str, Any]:
    """Find LinkedIn profiles at a specific company matching a specific role.

    Example: find_by_role("Acme Dental", "Office Manager")
    Returns the same shape as linkedin.find_profiles_for_company but with
    role-aware filtering."""
    if not company_name or not role:
        return {"ok": False, "error": "company_name and role are required"}

    queries = [
        f'site:linkedin.com/in "{company_name}" "{role}"',
        f'site:linkedin.com/in "{company_name}" {role}',
    ]
    profiles_seen: set[str] = set()
    profiles: list[dict[str, Any]] = []

    for q in queries:
        results = search(q, limit=limit * 2, sleep_s=0.6)
        for r in results:
            url = (r.get("url") or "").split("?")[0].rstrip("/")
            if "linkedin.com/in" not in url.lower():
                continue
            canon = url.lower()
            if canon in profiles_seen:
                continue
            profiles_seen.add(canon)
            title = r.get("title") or ""
            snippet = r.get("snippet") or ""
            # Only keep if the role keyword appears in title or snippet
            haystack = (title + " " + snippet).lower()
            if role.lower() not in haystack:
                continue
            profiles.append({
                "profile_url": url,
                "title": title,
                "snippet": snippet,
                "name_from_slug": _name_from_slug(url),
            })
            if len(profiles) >= limit:
                break
        if len(profiles) >= limit:
            break

    return {
        "ok": True,
        "company": company_name,
        "role": role,
        "count": len(profiles),
        "profiles": profiles,
    }
