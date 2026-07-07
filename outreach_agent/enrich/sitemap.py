"""Sitemap parser — finds every page a company publishes.

A site's sitemap.xml is the highest-fidelity map of their content. We use it
to dramatically expand harvest coverage (team pages can live at custom paths
like `/who-we-work-for` that our fixed-probe list misses)."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

import httpx
from selectolax.parser import HTMLParser

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.sitemap")

# Common locations of the sitemap index
CANDIDATES = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
    "/sitemaps.xml",
    "/wp-sitemap.xml",
    "/sitemap1.xml",
]

# Keywords that flag a URL as people-related (vs product/blog/etc.)
PEOPLE_KEYWORDS = re.compile(
    r"(team|leadership|people|staff|management|executives|founders|"
    r"about|leaders|board|directors|biograph|bios?|principals|"
    r"meet-?(?:the-?)?team|who-?we-?(?:are|serve))",
    re.IGNORECASE,
)


def _fetch(url: str, timeout: float = 12.0) -> tuple[int, str] | None:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(url)
        return r.status_code, r.text or ""
    except Exception as e:
        log.debug("sitemap.fetch_error", url=url, error=str(e)[:120])
        return None


def _parse_robots_sitemap(robots_txt: str) -> list[str]:
    return [
        ln.split(":", 1)[1].strip()
        for ln in robots_txt.splitlines()
        if ln.lower().strip().startswith("sitemap:")
    ]


def _parse_sitemap_xml(xml: str) -> tuple[list[str], list[str]]:
    """Returns (page_urls, nested_sitemap_urls)."""
    pages: list[str] = []
    nested: list[str] = []
    if not xml:
        return pages, nested
    try:
        tree = HTMLParser(xml)
    except Exception:
        return pages, nested
    # <sitemapindex> → nested sitemaps; <urlset> → page URLs
    for loc in tree.css("sitemap > loc, sitemapindex > sitemap > loc"):
        nested.append((loc.text() or "").strip())
    for loc in tree.css("url > loc, urlset > url > loc"):
        pages.append((loc.text() or "").strip())
    return pages, nested


def discover(domain: str, *, max_pages: int = 500, max_sitemaps: int = 8) -> dict[str, Any]:
    """Find as many of the company's pages as we can via sitemap.xml.
    Highlights people-related URLs."""
    base = f"https://{domain}"
    all_pages: list[str] = []
    visited_sitemaps: set[str] = set()

    # First check robots.txt for a Sitemap: line
    rb = _fetch(urljoin(base, "/robots.txt"))
    robots_pointers: list[str] = []
    if rb and rb[0] == 200:
        robots_pointers = _parse_robots_sitemap(rb[1])

    queue: list[str] = list(robots_pointers) + [urljoin(base, p) for p in CANDIDATES]

    while queue and len(visited_sitemaps) < max_sitemaps and len(all_pages) < max_pages:
        sm = queue.pop(0)
        if sm in visited_sitemaps:
            continue
        visited_sitemaps.add(sm)
        r = _fetch(sm)
        if not r or r[0] != 200:
            continue
        pages, nested = _parse_sitemap_xml(r[1])
        all_pages.extend(pages)
        queue.extend(nested)

    # Dedupe + classify
    deduped = list(dict.fromkeys(all_pages))[:max_pages]
    people_pages = [u for u in deduped if PEOPLE_KEYWORDS.search(u)]
    return {
        "sitemaps_visited": list(visited_sitemaps),
        "total_pages": len(deduped),
        "pages": deduped[:max_pages],
        "people_pages": people_pages[:50],
    }
