"""Email pattern detection and generation.

Given observed `name@domain` pairs OR observed emails alone, infer the
company's most-likely email pattern (e.g. first.last@, flast@) and use it
to predict an address for a known person."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from outreach_agent.util.normalize import normalize_email

# Common patterns (ordered by frequency in B2B world)
PATTERNS: dict[str, str] = {
    "first.last":   "{first}.{last}",
    "flast":        "{f}{last}",
    "firstl":       "{first}{l}",
    "first_last":   "{first}_{last}",
    "first-last":   "{first}-{last}",
    "last.first":   "{last}.{first}",
    "first":        "{first}",
    "last":         "{last}",
    "lastf":        "{last}{f}",
    "f.last":       "{f}.{last}",
}

ROLE_LOCALPARTS = {
    "info", "contact", "hello", "admin", "office", "sales", "support",
    "help", "billing", "accounts", "ar", "ap", "hr", "careers", "jobs",
    "no-reply", "noreply", "donotreply", "do-not-reply", "marketing",
    "press", "media", "legal", "privacy", "security", "abuse", "webmaster",
    "postmaster", "mail", "team", "service", "general",
}


def _strip_diacritics(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", s)
        if not unicodedata.combining(c)
    )


def normalize_for_email(name_part: str) -> str:
    s = _strip_diacritics(name_part or "").lower()
    s = re.sub(r"[^a-z]", "", s)
    return s


@dataclass
class NameComponents:
    first: str
    last: str

    @property
    def f(self) -> str: return self.first[:1] if self.first else ""
    @property
    def l(self) -> str: return self.last[:1] if self.last else ""

    def to_dict(self) -> dict[str, str]:
        return {
            "first": self.first, "last": self.last,
            "f": self.f, "l": self.l,
        }


def split_name(full: str) -> NameComponents | None:
    parts = [p for p in re.split(r"\s+", (full or "").strip()) if p]
    if len(parts) < 2:
        return None
    first = normalize_for_email(parts[0])
    last = normalize_for_email(parts[-1])
    if not first or not last:
        return None
    return NameComponents(first=first, last=last)


def is_role_mailbox(email: str) -> bool:
    local = (email or "").split("@", 1)[0].lower()
    return local in ROLE_LOCALPARTS


def detect_pattern(emails: list[str], known_people: list[str]) -> str | None:
    """Find which pattern best matches the observed emails for the people we know."""
    votes: Counter[str] = Counter()
    for person in known_people:
        nc = split_name(person)
        if not nc:
            continue
        for email in emails:
            nm = normalize_email(email)
            if not nm:
                continue
            local = nm.split("@", 1)[0]
            for pat_name, template in PATTERNS.items():
                candidate = template.format(**nc.to_dict())
                if candidate and candidate == local:
                    votes[pat_name] += 1
                    break
    if not votes:
        return None
    return votes.most_common(1)[0][0]


def generate_email(name: str, domain: str, pattern: str) -> str | None:
    nc = split_name(name)
    if not nc:
        return None
    tmpl = PATTERNS.get(pattern)
    if not tmpl:
        return None
    local = tmpl.format(**nc.to_dict())
    if not local:
        return None
    return f"{local}@{domain}".lower()


def candidate_emails(name: str, domain: str) -> list[str]:
    """Generate plausible candidates for a name when pattern is unknown — ordered by likelihood."""
    nc = split_name(name)
    if not nc:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for pat in PATTERNS.values():
        local = pat.format(**nc.to_dict())
        if local and local not in seen:
            seen.add(local)
            out.append(f"{local}@{domain}".lower())
    return out
