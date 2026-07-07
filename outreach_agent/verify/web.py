"""Stage 3 — Web Legitimacy.

Uses the `website` and `tech` enrichments to verify the site is a real
operating business presence, not parked/under-construction/template default.
"""
from __future__ import annotations

from typing import Any

from outreach_agent.verify.base import Check, StageReport, score_from_checks


def _last(rows: list, kind: str) -> dict[str, Any]:
    for r in reversed(rows):
        if r.kind == kind and r.data:
            return r.data
    return {}


def verify_web(enrichments: list) -> StageReport:
    web = _last(enrichments, "website")
    tech = _last(enrichments, "tech")

    checks: list[Check] = []

    if not web:
        checks.append(Check(
            "site_probed", passed=False, weight=10, hard_fail=True,
            note="no website probe data",
        ))
        score, passed, reasons = score_from_checks(checks)
        return StageReport("web", passed, score, checks, reasons)

    checks.append(Check(
        "reachable", passed=bool(web.get("reachable")), weight=5, hard_fail=True,
        evidence={"status": web.get("primary_status")},
    ))

    checks.append(Check(
        "not_parked", passed=not web.get("parked", False), weight=5, hard_fail=True,
        evidence={"parked": web.get("parked")},
    ))

    checks.append(Check(
        "content_sized", passed=not web.get("tiny", True), weight=3, hard_fail=True,
        evidence={"bytes": web.get("byte_total", 0)},
    ))

    checks.append(Check(
        "has_contact_or_about", passed=bool(web.get("has_contact_or_about")),
        weight=3, hard_fail=False,
        evidence={"paths": list((web.get("paths_found") or {}).keys())},
    ))

    has_emails = bool(web.get("emails_found"))
    checks.append(Check(
        "emails_on_site", passed=has_emails, weight=2, hard_fail=False,
        evidence={"count": len(web.get("emails_found") or [])},
    ))

    has_phones = bool(web.get("phones_found"))
    checks.append(Check(
        "phones_on_site", passed=has_phones, weight=2, hard_fail=False,
        evidence={"count": len(web.get("phones_found") or [])},
    ))

    has_tech = bool((tech or {}).get("technologies"))
    checks.append(Check(
        "tech_detected", passed=has_tech, weight=2, hard_fail=False,
        evidence={"technologies": (tech or {}).get("technologies", [])},
    ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("web", passed, score, checks, reasons)
