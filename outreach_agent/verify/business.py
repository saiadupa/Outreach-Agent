"""Stage 2 — Business Legitimacy.

Uses available signals (multi-source agreement, address, naics) to score
whether the company actually exists/operates. v1 keeps this lightweight;
Google Places + MI LARA enrichers (Phase 8) will harden it later.
"""
from __future__ import annotations

from outreach_agent.db import models
from outreach_agent.verify.base import Check, StageReport, score_from_checks


def verify_business(company: models.Company, discoveries: list[models.Discovery]) -> StageReport:
    checks: list[Check] = []

    # Multi-source agreement (>=2 sources confirming this entity)
    sources = {d.source for d in discoveries}
    checks.append(Check(
        "multi_source_agreement", passed=len(sources) >= 2,
        weight=2, hard_fail=False,
        evidence={"sources": sorted(sources)},
    ))

    # Physical address present
    addr_ok = bool(company.address_line1 or (company.city and company.state))
    checks.append(Check(
        "address_present", passed=addr_ok, weight=3, hard_fail=False,
        evidence={"address": company.address_line1, "city": company.city, "state": company.state},
    ))

    # NAICS / industry hint
    checks.append(Check(
        "industry_known", passed=bool(company.naics or company.naics_text),
        weight=2, hard_fail=False,
        evidence={"naics": company.naics, "naics_text": company.naics_text},
    ))

    # Geo coords
    checks.append(Check(
        "geo_present", passed=bool(company.lat and company.lng),
        weight=1, hard_fail=False,
    ))

    # Phone present at company level
    checks.append(Check(
        "main_phone_present", passed=bool(company.phone_main),
        weight=1, hard_fail=False,
    ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("business", passed, score, checks, reasons)
