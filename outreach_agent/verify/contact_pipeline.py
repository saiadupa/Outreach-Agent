"""Orchestrator for per-contact verification: runs person + contact stages,
computes confidence score, marks verified=True if above threshold."""
from __future__ import annotations

from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.verify.base import StageReport
from outreach_agent.verify.contact import verify_contact
from outreach_agent.verify.person import verify_person
from outreach_agent.verify.scoring import compute_confidence
from outreach_agent.util.logging import get_logger

log = get_logger("verify.contact_pipeline")


def _save(s, target_kind: str, target_id: int, report: StageReport) -> None:
    s.add(models.Verification(
        target_kind=target_kind, target_id=target_id,
        stage=report.stage, passed=report.passed, score=report.score,
        checks=[c.to_dict() for c in report.checks],
        reasons=report.reasons,
    ))


def verify_one_contact(contact_id: int) -> dict:
    with session_scope() as s:
        contact = s.get(models.Contact, contact_id)
        if not contact:
            return {"ok": False, "error": "not_found"}
        company = s.get(models.Company, contact.company_id)
        if not company:
            return {"ok": False, "error": "company_missing"}

        person_report = verify_person(contact, company)
        contact_report = verify_contact(contact)

        _save(s, "contact", contact_id, person_report)
        _save(s, "contact", contact_id, contact_report)

        s.flush()

        company_verifs = list(
            s.query(models.Verification)
            .filter(models.Verification.target_kind == "company",
                    models.Verification.target_id == company.id)
            .all()
        )
        contact_verifs = list(
            s.query(models.Verification)
            .filter(models.Verification.target_kind == "contact",
                    models.Verification.target_id == contact_id)
            .all()
        )

        score, verified = compute_confidence(contact, company_verifs, contact_verifs)
        contact.confidence_score = score
        contact.verified = verified

        return {
            "ok": True,
            "contact_id": contact_id,
            "person_score": person_report.score,
            "contact_score": contact_report.score,
            "confidence": score,
            "verified": verified,
        }


def verify_all_contacts_for_company(company_id: int) -> list[dict]:
    with session_scope() as s:
        ids = [c.id for c in s.query(models.Contact).filter_by(company_id=company_id).all()]
    out: list[dict] = []
    for cid in ids:
        out.append(verify_one_contact(cid))
    return out
