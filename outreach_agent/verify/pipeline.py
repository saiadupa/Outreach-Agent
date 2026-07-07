"""Verify pipeline — runs all applicable stages for a company."""
from __future__ import annotations

from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.verify.base import StageReport
from outreach_agent.verify.business import verify_business
from outreach_agent.verify.domain import verify_domain
from outreach_agent.verify.email_infra import verify_email_infra
from outreach_agent.verify.web import verify_web
from outreach_agent.util.logging import get_logger

log = get_logger("verify.pipeline")


# Weights for combining the four company-level stages into an overall company score.
COMPANY_STAGE_WEIGHTS = {
    "domain": 0.30,
    "business": 0.20,
    "web": 0.30,
    "email_infra": 0.20,
}


def _save_verification(s, target_kind: str, target_id: int, report: StageReport) -> None:
    row = models.Verification(
        target_kind=target_kind,
        target_id=target_id,
        stage=report.stage,
        passed=report.passed,
        score=report.score,
        checks=[c.to_dict() for c in report.checks],
        reasons=report.reasons,
    )
    s.add(row)


def verify_company(company_id: int, only_stage: str | None = None) -> dict:
    """Run all company-level stages. Persists verification rows.
    Marks company status='verified' if all hard-fails pass and combined score
    meets the threshold. Otherwise 'rejected' with reasons."""
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c:
            return {"ok": False, "error": "not_found"}
        domain = c.domain
        enrichments = list(c.enrichments)
        discoveries = list(c.discoveries)
        company_snapshot = c  # detached after session; but we only use plain attrs

        reports: dict[str, StageReport] = {}

        if only_stage in (None, "domain"):
            reports["domain"] = verify_domain(domain, enrichments)
        if only_stage in (None, "business"):
            reports["business"] = verify_business(c, discoveries)
        if only_stage in (None, "web"):
            reports["web"] = verify_web(enrichments)
        if only_stage in (None, "email_infra"):
            reports["email_infra"] = verify_email_infra(domain, enrichments)

        for rep in reports.values():
            _save_verification(s, "company", company_id, rep)

        if only_stage is None:
            stages_passed = all(r.passed for r in reports.values())
            overall = sum(
                r.score * COMPANY_STAGE_WEIGHTS.get(r.stage, 0)
                for r in reports.values()
            )
            overall_int = int(round(overall))

            if stages_passed and overall_int >= settings.verified_threshold:
                c.status = "verified"
                c.rejection_reason = None
            else:
                c.status = "rejected"
                failed_stages = [r.stage for r in reports.values() if not r.passed]
                c.rejection_reason = (
                    f"score={overall_int} threshold={settings.verified_threshold} "
                    f"failed_stages={failed_stages}"
                )

            return {
                "ok": True,
                "company_id": company_id,
                "domain": domain,
                "stages": {k: r.to_payload() for k, r in reports.items()},
                "overall_score": overall_int,
                "status": c.status,
            }

        return {
            "ok": True,
            "company_id": company_id,
            "stages": {k: r.to_payload() for k, r in reports.items()},
        }
