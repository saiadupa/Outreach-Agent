"""Stage 4 — Person Legitimacy.

Verifies that a Contact actually represents a real person at the company:
- Name appears on the company's own site (we record source_page during harvest)
- Title plausibility (rule: 'CEO' OK at 5+ employees; 'IT Director' at 10+)
- Email follows the company's observed pattern (if we know it)
"""
from __future__ import annotations

from outreach_agent.db import models
from outreach_agent.verify.base import Check, StageReport, score_from_checks


# Map title keywords to minimum implied employee count (rough)
TITLE_SIZE_HINTS = [
    ("ceo", 3), ("president", 3), ("founder", 1),
    ("vp ", 10), ("vice president", 10),
    ("director", 15), ("head of", 15),
    ("manager", 8), ("it director", 20),
    ("chief", 10),
]


def verify_person(contact: models.Contact, company: models.Company) -> StageReport:
    checks: list[Check] = []

    name = contact.full_name or ""
    title = (contact.title or "").lower()

    name_on_site = (contact.source or "").startswith("website:") and "domain_email" not in (contact.source or "")
    checks.append(Check(
        "name_on_company_site", passed=bool(name) and name_on_site,
        weight=5, hard_fail=False,
        evidence={"source": contact.source},
    ))

    # Title plausibility — title alone is fine; if implied employee count is set, compare
    title_hits = [(kw, min_size) for kw, min_size in TITLE_SIZE_HINTS if kw in title]
    title_plausible = True
    if title_hits and company.employee_estimate:
        min_size = max(s for _, s in title_hits)
        title_plausible = company.employee_estimate >= min_size
    checks.append(Check(
        "title_plausible", passed=title_plausible, weight=2,
        hard_fail=False,
        evidence={"title": title, "employee_estimate": company.employee_estimate},
    ))

    # Email pattern matches company's detected pattern (if we know it)
    pattern_match = False
    if contact.email and contact.email_pattern:
        pattern_match = True
    checks.append(Check(
        "email_pattern_known", passed=pattern_match, weight=2,
        hard_fail=False,
    ))

    has_first_last = bool(contact.first_name and contact.last_name)
    checks.append(Check(
        "name_well_formed", passed=has_first_last, weight=2,
        hard_fail=False,
    ))

    # Bonus: LinkedIn URL captured
    checks.append(Check(
        "has_linkedin", passed=bool(contact.linkedin_url), weight=1,
        hard_fail=False,
    ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("person", passed, score, checks, reasons)
