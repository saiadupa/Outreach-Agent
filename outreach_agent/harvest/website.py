"""Harvest contacts from a company's website.

Crawls the team/about/contact/leadership pages and extracts:
- Names (heuristic: heading text near job title; H2/H3/H4 with proper noun pairs)
- Titles (CEO / CTO / Director / etc. — keyword list)
- Emails (regex)
- Phones (regex via phonenumbers)
- Social links (LinkedIn, etc.)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import phonenumbers
from selectolax.parser import HTMLParser, Node

from outreach_agent.harvest.patterns import is_role_mailbox
from outreach_agent.util.logging import get_logger

log = get_logger("harvest.website")


PROBE_PATHS = [
    "/team", "/our-team", "/about", "/about-us", "/contact", "/contact-us",
    "/leadership", "/people", "/staff", "/management", "/founders",
    "/who-we-are", "/our-people", "/meet-the-team",
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
LINKEDIN_RE = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/in/[A-Za-z0-9\-\_%]+/?", re.I)
PHONE_RE = re.compile(r"(?:\+?1[\s.\-]?)?(?:\(?\d{3}\)?[\s.\-]?)?\d{3}[\s.\-]?\d{4}")

NAME_RE = re.compile(
    r"^([A-Z][a-zA-Z'\-]{1,20})(?:\s+[A-Z]\.?)?\s+([A-Z][a-zA-Z'\-]{1,30})$"
)

# Words that, when present in a "name", almost certainly mean it's a section
# label, store-name, role-mailbox label, footer item, or location — NOT a person.
NAME_STOPWORDS = {
    # Pronouns / page chrome
    "meet", "team", "our", "us", "we", "your", "about", "contact",
    "office", "leadership", "company", "involved", "join", "follow",
    "events", "upcoming", "community", "membership",
    "welcome", "home", "page", "menu",
    "skip", "open", "close", "search", "subscribe", "login", "logout",
    "register", "sign", "people", "staff", "board", "members", "member",
    "directors", "directory", "executive", "leaders", "principals",
    "founder", "founders", "owner", "owners",
    "view", "read", "more", "see", "click", "here", "now", "today",
    "the", "and", "for", "with", "from", "all", "main",
    # Sections / functions / departments — these are not first or last names
    "services", "service", "products", "product", "solutions", "support",
    "career", "careers", "jobs", "job", "hiring", "hiring",
    "news", "press", "media", "blog", "story", "stories", "history",
    "mission", "vision", "values", "policy", "policies", "terms",
    "privacy", "overview", "summary", "introduction", "intro",
    "marketing", "sales", "billing", "accounting", "finance",
    "operations", "logistics", "production", "manufacturing",
    "engineering", "design", "research", "development",
    "real", "estate", "franchising", "franchise",
    "ecommerce", "e-commerce", "commerce", "merchandise",
    "consumer", "consumers", "customer", "customers", "guest", "guests",
    "rewards", "loyalty", "program", "programs",
    "fundraising", "donation", "donations", "donor", "donors",
    "catering", "delivery", "shipping", "pickup", "curbside",
    "plant", "factory", "warehouse", "distribution",
    "crew", "team-members", "workforce",
    "links", "link", "quick", "fast",
    "store", "stores", "shop", "shops", "branch", "branches",
    "location", "locations", "site", "sites", "outlet", "outlets",
    "relations", "affairs", "communications", "outreach",
    "general", "main",
    # US cardinal/directional words common in city names
    "west", "north", "south", "east", "central", "downtown",
    "upper", "lower", "old", "new", "great", "greater",
    # Common location qualifiers
    "city", "town", "village", "county", "district", "zone",
    # Email/site management
    "admin", "moderator", "webmaster", "postmaster",
    # Generic adjectives that often headline non-person sections
    "international", "national", "regional", "local", "global",
    "domestic", "worldwide",
    "presence", "awards", "recognition", "achievement", "achievements",
    "recent", "latest", "current", "past", "future", "upcoming",
    "highlights", "spotlight", "feature", "featured",
    "report", "reports", "annual", "quarterly", "monthly",
    # Contact-info labels that often appear in title-case next to numbers
    "phone", "number", "numbers", "fax", "telephone", "tel", "mobile",
    "cell", "extension", "ext", "direct", "toll", "free",
    "address", "addresses", "location", "hours", "open", "closed",
    "appointment", "appointments", "booking",
    # Business-entity suffixes / generic biz nouns
    "group", "groups", "holdings", "ventures",
    "enterprises", "enterprise", "industries", "industry",
    "associates", "partners", "partnership", "associates",
    "incorporated", "limited", "company",
    "inc", "llc", "ltd", "corp", "corporation", "co",
    "studio", "studios", "labs", "lab",
    "agency", "agencies", "firm", "firms",
    "practice", "practices", "clinic", "clinics",
    "center", "centers", "centre",
    "institute", "institutes", "foundation",}

# Page-URL patterns we'll EXTRACT people from. Anything else is treated as a
# section/footer/generic page where headings are NOT people.
PEOPLE_PAGE_PATH_RE = re.compile(
    r"/(team|our-team|leadership|leaders|people|our-people|staff|"
    r"about|about-us|management|executives|directors|board|founders|"
    r"meet-(?:the-)?team|who-we-are|bios?|biography)(?:/|$|\?|#)",
    re.IGNORECASE,
)
PEOPLE_PAGE_TITLE_RE = re.compile(
    r"\b(team|leadership|leaders|our people|staff|management|"
    r"executives|directors|board|founders|meet (?:the )?team|"
    r"who we are|bios?|biograph)\b",
    re.IGNORECASE,
)


def _is_people_page(url: str, title: str | None) -> bool:
    if url and PEOPLE_PAGE_PATH_RE.search(url):
        return True
    if title and PEOPLE_PAGE_TITLE_RE.search(title):
        return True
    return False

TITLE_KEYWORDS = [
    # C-suite
    "ceo", "cfo", "coo", "cto", "cio", "cmo", "cso", "cdo",
    "chief executive", "chief financial", "chief operating",
    "chief technology", "chief information", "chief marketing",
    "chief security", "chief data",
    # Leadership
    "president", "vice president", "vp ", "evp", "svp",
    "founder", "co-founder", "owner", "principal", "managing partner",
    "director", "head of", "lead", "manager", "general manager",
    # IT roles (common B2B targets)
    "it director", "it manager", "it lead", "information technology",
    "systems administrator", "network engineer", "infrastructure",
    "operations manager",
]


@dataclass
class HarvestedContact:
    full_name: str
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    source_page: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


def _fetch(url: str, user_agent: str = "OutreachAgentBot/0.1", timeout: float = 12.0) -> tuple[int, str, str] | None:
    # Real browser UA — many SPA/enterprise sites block obvious bot UAs
    real_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    headers = {
        "User-Agent": real_ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers, verify=True) as c:
            r = c.get(url)
        return r.status_code, str(r.url), r.text or ""
    except Exception as e:
        log.debug("harvest.fetch_error", url=url, error=str(e))
        return None


# Keywords that signal a link points to a people/contact page
_LINK_KEYWORDS = [
    "team", "leadership", "about", "people", "staff", "management",
    "contact", "founders", "company", "who-we-are", "our-team",
    "executives", "officers", "directors", "leaders",
]


def _discover_people_paths(html: str, origin: str, *, max_paths: int = 20) -> list[str]:
    """Parse a homepage, return same-origin URLs whose link text or URL path
    matches team/about/contact/leadership/etc."""
    try:
        tree = HTMLParser(html)
    except Exception:
        return []
    candidates: list[tuple[int, str]] = []  # (rank_score, url)
    seen: set[str] = set()
    origin_host = urlparse(origin).netloc.lower()

    for a in tree.css("a[href]"):
        href = (a.attributes.get("href") or "").strip()
        text = (a.text() or "").strip().lower()
        if not href:
            continue
        # Resolve relative
        full = urljoin(origin, href)
        parsed = urlparse(full)
        if not parsed.scheme.startswith("http"):
            continue
        # Same-origin only (don't follow social / blog / parent company links)
        if parsed.netloc.lower() != origin_host:
            continue
        clean = parsed._replace(fragment="").geturl()
        if clean in seen:
            continue

        path_low = (parsed.path or "").lower()
        score = 0
        for kw in _LINK_KEYWORDS:
            if kw in path_low:
                score += 3
            if kw in text:
                score += 2
        # Anchor text that's exactly "Team" / "About Us" / etc. is the strongest signal
        if text in {"team", "our team", "about", "about us", "contact", "contact us",
                    "leadership", "people", "company", "who we are"}:
            score += 5
        if score >= 3:
            seen.add(clean)
            candidates.append((score, clean))

    candidates.sort(key=lambda t: -t[0])
    return [u for _, u in candidates[:max_paths]]


def _looks_like_name(text: str) -> tuple[str, str] | None:
    text = text.strip()
    if not text or len(text) > 60:
        return None
    # Reject if any token is a common section-label word
    tokens_lower = [t.lower().strip(".,:;") for t in text.split()]
    if any(t in NAME_STOPWORDS for t in tokens_lower):
        return None
    # Reject if contains digits or special chars typical of nav labels
    if any(ch.isdigit() for ch in text) or "/" in text or "|" in text:
        return None
    m = NAME_RE.match(text)
    if m:
        return m.group(1), m.group(2)
    # Two-to-four title-case tokens, all alpha
    parts = text.split()
    if not (2 <= len(parts) <= 4):
        return None
    if not all(p and p[0].isupper() and p[1:].islower() and p.isalpha() for p in parts):
        return None
    return parts[0], parts[-1]


def _find_title_near(node: Node, html_text: str) -> str | None:
    container = node.parent
    if container is None:
        return None
    blob = (container.text(separator=" ", strip=True) or "")[:600].lower()
    for kw in TITLE_KEYWORDS:
        idx = blob.find(kw)
        if idx < 0:
            continue
        # Walk outward to find clean title phrase: stop at sentence boundary or 60 chars
        start = max(0, idx - 24)
        # Backwards: stop at sentence-ending punctuation or known boundaries
        for back_stop in (". ", "! ", "? ", "  ", " — ", " - "):
            i = blob.rfind(back_stop, start, idx)
            if i >= 0:
                start = i + len(back_stop)
                break
        end = min(len(blob), idx + 64)
        for fwd_stop in (".", "!", "?", "  ", " — ", " - ", ","):
            j = blob.find(fwd_stop, idx + len(kw), end)
            if j >= 0:
                end = j
                break
        snippet = blob[start:end].strip(" ,.;:|\t\n\r")
        if 2 <= len(snippet) <= 60:
            return snippet
        # else fall back to a tight slice
        return blob[idx : min(len(blob), idx + 40)].strip(" ,.;:|")
    return None


def _extract_phone(text: str, region: str = "US") -> str | None:
    for m in PHONE_RE.finditer(text):
        try:
            p = phonenumbers.parse(m.group(0), region)
            if phonenumbers.is_valid_number(p):
                return phonenumbers.format_number(p, phonenumbers.PhoneNumberFormat.E164)
        except phonenumbers.NumberParseException:
            continue
    return None


def _extract_from_html(html: str, page_url: str, region: str) -> tuple[list[HarvestedContact], list[str], list[str]]:
    """Returns (contacts, all_emails, all_phones) found on the page."""
    contacts: list[HarvestedContact] = []
    all_emails = {e.lower() for e in EMAIL_RE.findall(html)}
    all_phones = set(PHONE_RE.findall(html))

    try:
        tree = HTMLParser(html)
    except Exception:
        return contacts, sorted(all_emails), sorted(all_phones)

    # Extract page title for the people-page check
    title_node = tree.css_first("title")
    page_title = (title_node.text() or "").strip() if title_node else ""

    # Hard rule: only extract person-candidates from pages that look like
    # team / leadership / about / staff pages. Section headings on generic
    # pages (footers, /privacy, store-location pages, etc.) are NOT people.
    if not _is_people_page(page_url, page_title):
        return contacts, sorted(all_emails), sorted(all_phones)

    # Iterate heading-ish nodes that often label people
    for sel in ("h1", "h2", "h3", "h4", "h5", "strong", ".name", ".team-member", "[itemprop=name]"):
        try:
            nodes = tree.css(sel)
        except Exception:
            continue
        for node in nodes:
            text = (node.text() or "").strip()
            nm = _looks_like_name(text)
            if not nm:
                continue
            first, last = nm
            full = f"{first} {last}"

            title = _find_title_near(node, html)

            # Look for email / linkedin / phone in nearby DOM
            container = node.parent
            ctx_text = (container.text(separator=" ", strip=True) if container else "")[:600]
            ctx_html_node = container.html if container else ""
            ctx_html = ctx_html_node or ""

            em = None
            em_match = EMAIL_RE.search(ctx_html)
            if em_match:
                em = em_match.group(0).lower()

            lk = None
            lk_match = LINKEDIN_RE.search(ctx_html)
            if lk_match:
                lk = lk_match.group(0)

            ph = _extract_phone(ctx_text, region=region) if ctx_text else None

            # REQUIRE at least one of: a detected title (real role keyword found
            # nearby) OR direct evidence of contactability (email/phone/linkedin).
            # Otherwise this is almost certainly a section heading.
            if not (title or em or lk or ph):
                continue

            contacts.append(HarvestedContact(
                full_name=full,
                title=title,
                email=em,
                phone=ph,
                linkedin_url=lk,
                source_page=page_url,
                evidence={"node_tag": sel, "text_snippet": text},
            ))

    # Dedupe by full_name within page (keep first occurrence with most data)
    seen: dict[str, HarvestedContact] = {}
    for c in contacts:
        key = c.full_name.lower()
        if key not in seen:
            seen[key] = c
            continue
        existing = seen[key]
        # Merge missing fields
        for f in ("title", "email", "phone", "linkedin_url"):
            if not getattr(existing, f) and getattr(c, f):
                setattr(existing, f, getattr(c, f))
    return list(seen.values()), sorted(all_emails), sorted(all_phones)


def harvest_site(
    domain: str,
    *,
    website_url: str | None = None,
    region: str = "US",
    user_agent: str = "OutreachAgentBot/0.1",
) -> dict[str, Any]:
    """Crawl the site for contacts. Returns dict with contacts, observed emails, etc."""
    base = website_url or f"https://{domain}"
    base_resp = _fetch(base, user_agent=user_agent)
    if not base_resp:
        return {"ok": False, "contacts": [], "error": "fetch_failed"}

    _, final_url, _ = base_resp
    origin = f"{urlparse(final_url).scheme}://{urlparse(final_url).netloc}"

    all_contacts: list[HarvestedContact] = []
    all_emails: set[str] = set()
    all_phones: set[str] = set()
    pages_crawled: list[str] = []

    # First — extract contacts from the homepage itself
    _, _, base_html = base_resp
    if base_html and len(base_html) > 256:
        pages_crawled.append(final_url)
        contacts, emails, phones = _extract_from_html(base_html, final_url, region)
        all_contacts.extend(contacts)
        all_emails.update(emails)
        all_phones.update(phones)

    # Then — discover real people-page URLs from the homepage navigation
    discovered_urls = _discover_people_paths(base_html or "", origin)

    # Also pull people-page candidates from the company's sitemap (if any).
    # This catches custom paths like /who-we-work-for that no nav links to.
    try:
        from outreach_agent.enrich.sitemap import discover as _sitemap_discover
        sm = _sitemap_discover(domain, max_pages=300)
        for u in sm.get("people_pages") or []:
            if u not in discovered_urls:
                discovered_urls.append(u)
    except Exception as e:
        log.debug("harvest.sitemap_skip", domain=domain, error=str(e)[:80])

    log.info("harvest.discovered_links", domain=domain, count=len(discovered_urls))

    # Strategy:
    # - If link-discovery found ≥ 3 real links, trust them. Fixed-path probes
    #   are wasteful (most return 404 or — worse — 302→homepage loops).
    # - If 0–2 links, fall back to fixed-path probes too.
    if len(discovered_urls) >= 3:
        crawl_targets = list(discovered_urls)
    else:
        crawl_targets: list[str] = []
        seen_targets: set[str] = set()
        for u in discovered_urls:
            if u not in seen_targets:
                seen_targets.add(u)
                crawl_targets.append(u)
        for path in PROBE_PATHS:
            u = urljoin(origin, path)
            if u not in seen_targets:
                seen_targets.add(u)
                crawl_targets.append(u)

    # Detect "every probe redirects back to homepage" — bail to save time.
    homepage_redirect_hits = 0

    for url in crawl_targets[:20]:
        if url == final_url:
            continue
        fetched = _fetch(url, user_agent=user_agent)
        if not fetched:
            continue
        status, real_url, html = fetched
        # Probe redirected back to homepage / root → useless
        if real_url.rstrip("/") == final_url.rstrip("/"):
            homepage_redirect_hits += 1
            if homepage_redirect_hits >= 3:
                log.info("harvest.bail_redirect_loop", domain=domain,
                         note="3+ probes redirected to homepage")
                break
            continue
        if status != 200 or len(html) < 256:
            continue
        if real_url in pages_crawled:
            continue
        pages_crawled.append(real_url)
        contacts, emails, phones = _extract_from_html(html, real_url, region)
        all_contacts.extend(contacts)
        all_emails.update(emails)
        all_phones.update(phones)

    # Filter emails: only those for this domain (or a close match)
    own_emails = sorted(e for e in all_emails if e.endswith(f"@{domain}"))
    role_emails = [e for e in own_emails if is_role_mailbox(e)]
    personal_emails = [e for e in own_emails if not is_role_mailbox(e)]

    # Dedupe contacts by full name across pages
    by_name: dict[str, HarvestedContact] = {}
    for c in all_contacts:
        key = c.full_name.lower()
        if key not in by_name:
            by_name[key] = c
        else:
            existing = by_name[key]
            for f in ("title", "email", "phone", "linkedin_url"):
                if not getattr(existing, f) and getattr(c, f):
                    setattr(existing, f, getattr(c, f))

    return {
        "ok": True,
        "pages_crawled": pages_crawled,
        "contacts": [
            {
                "full_name": c.full_name,
                "title": c.title,
                "email": c.email,
                "phone": c.phone,
                "linkedin_url": c.linkedin_url,
                "source_page": c.source_page,
                "evidence": c.evidence,
            }
            for c in by_name.values()
        ],
        "all_emails": sorted(all_emails),
        "domain_emails": own_emails,
        "role_emails": role_emails,
        "personal_emails": personal_emails,
        "all_phones": sorted(all_phones),
    }
