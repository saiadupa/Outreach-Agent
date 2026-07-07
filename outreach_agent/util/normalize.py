"""Normalization helpers — single source of truth for dedup keys."""
from __future__ import annotations

import re
from urllib.parse import urlparse

import phonenumbers
import tldextract


_TLD_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())  # offline


def normalize_domain(value: str | None) -> str | None:
    """Lowercase, strip protocol/path/port/www → registrable domain only."""
    if not value:
        return None
    raw = value.strip().lower()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        host = urlparse(raw).hostname or ""
    except Exception:
        return None
    if not host:
        return None
    extracted = _TLD_EXTRACT(host)
    if extracted.suffix and extracted.domain:
        return f"{extracted.domain}.{extracted.suffix}"
    return host


def normalize_email(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if "@" not in v or " " in v:
        return None
    return v


def normalize_phone(value: str | None, region: str = "US") -> str | None:
    """Parse phone to E.164. Returns None if not a valid number."""
    if not value:
        return None
    try:
        parsed = phonenumbers.parse(value, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(parsed):
        return None
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


_NAME_CLEAN = re.compile(r"\s+")


def normalize_name(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = _NAME_CLEAN.sub(" ", value.strip())
    return cleaned or None


def normalize_url(value: str | None) -> str | None:
    """Return scheme+host (drop path/query/fragment), lowercased host."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parsed = urlparse(raw)
    except Exception:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    scheme = parsed.scheme or "http"
    return f"{scheme}://{host}"
