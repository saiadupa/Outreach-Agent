"""Multi-backend web search.

Free no-auth search engines aggressively rate-limit scrapers. We chain
multiple backends and use the first non-empty result:

  1. Brave Search API     (if BRAVE_API_KEY is set — free 2000/mo, the best)
  2. Mojeek HTML          (independent, tolerant of scrapers, no key)
  3. DuckDuckGo Lite      (lite.duckduckgo.com — text-only)
  4. DuckDuckGo HTML      (html.duckduckgo.com — full page)
  5. Bing HTML            (frequently CAPTCHA-blocks but try as last resort)

All results normalized to {title, url, snippet}.
"""
from __future__ import annotations

import random
import re
import time
from urllib.parse import quote_plus, unquote, urlparse

import httpx
from selectolax.parser import HTMLParser

from outreach_agent.config import settings
from outreach_agent.sources.base import DiscoveredCompany
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("source.search")


_UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
]


def _headers() -> dict[str, str]:
    return {
        "User-Agent": random.choice(_UAS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }


def _normalize_redirect(url: str) -> str:
    """DDG sometimes wraps results in /l/?uddg=… — strip the wrapper."""
    m = re.search(r"[?&]uddg=([^&]+)", url)
    if m:
        return unquote(m.group(1))
    if url.startswith("//"):
        return "https:" + url
    return url


def _brave(query: str, limit: int) -> list[dict[str, str]]:
    """Brave Search API — best quality + most generous free tier.
    Requires BRAVE_API_KEY (free: https://api.search.brave.com/)."""
    if not settings.brave_api_key:
        return []
    try:
        with httpx.Client(timeout=15.0) as c:
            r = c.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": query, "count": min(limit, 20)},
                headers={
                    "Accept": "application/json",
                    "X-Subscription-Token": settings.brave_api_key,
                },
            )
        if r.status_code != 200:
            log.warning("brave.bad_status", status=r.status_code, body=r.text[:200])
            return []
        data = r.json() or {}
        results = (data.get("web") or {}).get("results") or []
        out: list[dict[str, str]] = []
        for item in results[:limit]:
            url = item.get("url") or ""
            if not url:
                continue
            out.append({
                "url": url,
                "title": item.get("title") or "",
                "snippet": item.get("description") or "",
            })
        return out
    except Exception as e:
        log.warning("brave.error", error=str(e)[:120])
        return []


def _mojeek(query: str, limit: int) -> list[dict[str, str]]:
    """Mojeek — independent search engine, tolerant of programmatic access."""
    url = f"https://www.mojeek.com/search?q={quote_plus(query)}"
    try:
        with httpx.Client(timeout=15.0, headers=_headers(), follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code != 200:
            log.warning("mojeek.bad_status", status=r.status_code)
            return []
        tree = HTMLParser(r.text or "")
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        # Mojeek result cards are <a class="ob"> or <a class="title"> inside <li>
        for li in tree.css("li.result")[:limit * 2]:
            a = li.css_first("a.ob") or li.css_first("a.title") or li.css_first("h2 a")
            if not a:
                continue
            href = (a.attributes.get("href") or "").strip()
            if not href.startswith("http") or "mojeek.com" in href or href in seen:
                continue
            seen.add(href)
            title = (a.text() or "").strip()
            snip_n = li.css_first("p.s") or li.css_first(".s")
            snip = (snip_n.text() or "").strip() if snip_n else ""
            out.append({"url": href, "title": title, "snippet": snip})
            if len(out) >= limit:
                break
        return out
    except Exception as e:
        log.warning("mojeek.error", error=str(e)[:120])
        return []


def _ddg_lite(query: str, limit: int) -> list[dict[str, str]]:
    """Scrape DuckDuckGo Lite — text-only results page, more reliable."""
    url = f"https://lite.duckduckgo.com/lite/?q={quote_plus(query)}"
    try:
        with httpx.Client(timeout=15.0, headers=_headers(), follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code != 200:
            log.warning("ddg_lite.bad_status", status=r.status_code)
            return []
        tree = HTMLParser(r.text or "")
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        # Lite uses <a class="result-link"> for results
        for a in tree.css("a.result-link"):
            href = _normalize_redirect(a.attributes.get("href") or "")
            title = (a.text() or "").strip()
            if not href or href in seen:
                continue
            seen.add(href)
            out.append({"url": href, "title": title, "snippet": ""})
            if len(out) >= limit:
                break
        # Also try plain <a> tags as a fallback (lite layout varies)
        if not out:
            for a in tree.css("a"):
                href = _normalize_redirect(a.attributes.get("href") or "")
                if not href.startswith("http") or "duckduckgo.com" in href:
                    continue
                if href in seen:
                    continue
                seen.add(href)
                title = (a.text() or "").strip()
                if len(title) < 5:
                    continue
                out.append({"url": href, "title": title, "snippet": ""})
                if len(out) >= limit:
                    break
        return out
    except Exception as e:
        log.warning("ddg_lite.error", error=str(e)[:120])
        return []


def _ddg_html(query: str, limit: int) -> list[dict[str, str]]:
    """Scrape html.duckduckgo.com — the original full-results page."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        with httpx.Client(timeout=15.0, headers=_headers(), follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code != 200:
            log.debug("ddg_html.bad_status", status=r.status_code)
            return []
        tree = HTMLParser(r.text or "")
        out: list[dict[str, str]] = []
        for res in tree.css(".result")[:limit]:
            title_n = res.css_first(".result__title a")
            snip_n = res.css_first(".result__snippet")
            if not title_n:
                continue
            href = _normalize_redirect(title_n.attributes.get("href") or "")
            out.append({
                "title": (title_n.text() or "").strip(),
                "url": href,
                "snippet": (snip_n.text() or "").strip() if snip_n else "",
            })
        return out
    except Exception as e:
        log.warning("ddg_html.error", error=str(e)[:120])
        return []


_BING_RESULT_RE = re.compile(r"^https?://www\.bing\.com/ck/a\?")


def _bing(query: str, limit: int) -> list[dict[str, str]]:
    """Scrape Bing HTML SERP — completely different upstream from DDG."""
    url = f"https://www.bing.com/search?q={quote_plus(query)}&count={limit}"
    try:
        with httpx.Client(timeout=15.0, headers=_headers(), follow_redirects=True) as c:
            r = c.get(url)
        if r.status_code != 200:
            log.warning("bing.bad_status", status=r.status_code)
            return []
        tree = HTMLParser(r.text or "")
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for li in tree.css("li.b_algo")[: limit * 2]:
            title_n = li.css_first("h2 a")
            snip_n = li.css_first(".b_caption p")
            if not title_n:
                continue
            href = (title_n.attributes.get("href") or "").strip()
            # Bing wraps some links via /ck/a?... — skip those (they require
            # decoding); the rest are direct links to results.
            if not href or _BING_RESULT_RE.match(href):
                continue
            if href in seen:
                continue
            seen.add(href)
            out.append({
                "title": (title_n.text() or "").strip(),
                "url": href,
                "snippet": (snip_n.text() or "").strip() if snip_n else "",
            })
            if len(out) >= limit:
                break
        return out
    except Exception as e:
        log.warning("bing.error", error=str(e)[:120])
        return []


def search(query: str, *, limit: int = 20, sleep_s: float = 0.7) -> list[dict[str, str]]:
    """Return up to `limit` results in normalized {title,url,snippet} shape.

    Tries Brave → Mojeek → DDG-lite → DDG-html → Bing in order; first
    non-empty result wins. Small jittered sleep between calls to be polite."""
    for backend, fn in (
        ("brave", _brave),
        ("mojeek", _mojeek),
        ("ddg-lite", _ddg_lite),
        ("ddg-html", _ddg_html),
        ("bing", _bing),
    ):
        results = fn(query, limit)
        if results:
            log.info("search.ok", backend=backend, query=query, count=len(results))
            time.sleep(sleep_s + random.uniform(0, 0.6))
            return results
        time.sleep(sleep_s + random.uniform(0, 0.6))

    log.warning("search.all_backends_empty", query=query)
    return []


class DuckDuckGoSource:
    """Free-form query source. Pass a search query as `area` or `categories[0]`."""
    name = "duckduckgo"

    def discover(self, *, area: str, naics: list[str], categories: list[str],
                 limit: int) -> list[DiscoveredCompany]:
        query = (categories[0] if categories else None) or area or "B2B companies"
        log.info("ddg.search", query=query, limit=limit)
        results = search(query, limit=limit)
        out: list[DiscoveredCompany] = []
        seen: set[str] = set()
        for r in results:
            url = r.get("url", "")
            domain = normalize_domain(url)
            if not domain or domain in seen:
                continue
            seen.add(domain)
            out.append(DiscoveredCompany(
                source="duckduckgo",
                source_record_id=domain,
                name=r.get("title") or domain,
                domain=domain,
                website_url=f"https://{domain}",
                raw={"snippet": r.get("snippet"), "search_query": query},
            ))
        return out


def find_linkedin_people(domain_or_name: str, *, limit: int = 10) -> list[str]:
    """Public linkedin.com/in/* URLs via search."""
    q = f"site:linkedin.com/in {domain_or_name}"
    results = search(q, limit=limit)
    out: list[str] = []
    for r in results:
        url = r.get("url") or ""
        try:
            parsed = urlparse(url)
            if parsed.netloc.endswith("linkedin.com") and "/in/" in parsed.path:
                out.append(url.split("?")[0])
        except Exception:
            continue
    return out
