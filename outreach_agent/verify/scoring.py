"""Confidence scoring — blend the 5 stages into a single contact score."""
from __future__ import annotations

from outreach_agent.config import settings
from outreach_agent.db import models

# Default weights (sum=1.0). Email-deliverability dominates because it's
# what makes a contact actionable.
WEIGHTS = {
    "domain":   0.20,
    "business": 0.15,
    "web":      0.10,
    "person":   0.20,
    "contact":  0.35,
}


def latest_score(verifications: list[models.Verification], stage: str, target_kind: str, target_id: int) -> int:
    for v in reversed(verifications):
        if v.target_kind == target_kind and v.target_id == target_id and v.stage == stage:
            return v.score
    return 0


def latest_passed(verifications: list[models.Verification], stage: str, target_kind: str, target_id: int) -> bool:
    for v in reversed(verifications):
        if v.target_kind == target_kind and v.target_id == target_id and v.stage == stage:
            return v.passed
    return False


def compute_confidence(
    contact: models.Contact,
    company_verifications: list[models.Verification],
    contact_verifications: list[models.Verification],
) -> tuple[int, bool]:
    """Compute confidence_score and verified flag for a contact."""
    company_id = contact.company_id

    s_domain = latest_score(company_verifications, "domain", "company", company_id)
    s_business = latest_score(company_verifications, "business", "company", company_id)
    s_web = latest_score(company_verifications, "web", "company", company_id)
    # email_infra is a domain-level proxy for contact stage when contact-level wasn't run
    s_email_infra = latest_score(company_verifications, "email_infra", "company", company_id)

    s_person = latest_score(contact_verifications, "person", "contact", contact.id)
    s_contact = latest_score(contact_verifications, "contact", "contact", contact.id) or s_email_infra

    blend = (
        s_domain   * WEIGHTS["domain"] +
        s_business * WEIGHTS["business"] +
        s_web      * WEIGHTS["web"] +
        s_person   * WEIGHTS["person"] +
        s_contact  * WEIGHTS["contact"]
    )
    score = int(round(blend))

    # Verified gate: requires
    #   1) all company stages passed (incl. domain/web/email_infra)
    #   2) contact stage passed (no hard-fails)
    #   3) score >= threshold
    company_stages_ok = all(
        latest_passed(company_verifications, st, "company", company_id)
        for st in ("domain", "web", "email_infra")
    )
    contact_passed = latest_passed(contact_verifications, "contact", "contact", contact.id)

    verified = company_stages_ok and contact_passed and score >= settings.verified_threshold
    return score, verified
