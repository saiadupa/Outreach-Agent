"""Verification base — Check / StageReport types."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Check:
    name: str
    passed: bool
    weight: int = 1            # contribution to stage score
    hard_fail: bool = False    # if true and not passed → stage fails outright
    evidence: dict[str, Any] = field(default_factory=dict)
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "weight": self.weight,
            "hard_fail": self.hard_fail,
            "evidence": self.evidence,
            "note": self.note,
        }


@dataclass
class StageReport:
    stage: str
    passed: bool
    score: int          # 0..100
    checks: list[Check]
    reasons: list[str]

    def to_payload(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "passed": self.passed,
            "score": self.score,
            "checks": [c.to_dict() for c in self.checks],
            "reasons": self.reasons,
        }


def score_from_checks(checks: list[Check]) -> tuple[int, bool, list[str]]:
    """Aggregate a list of Check into (score 0..100, passed, reasons[])."""
    reasons: list[str] = []
    hard_failed = False
    total_weight = 0
    got_weight = 0
    for c in checks:
        total_weight += c.weight
        if c.passed:
            got_weight += c.weight
        else:
            if c.hard_fail:
                hard_failed = True
            reasons.append(f"{c.name}: failed{(' — ' + c.note) if c.note else ''}")
    score = int(round((got_weight / total_weight) * 100)) if total_weight else 0
    passed = (not hard_failed) and score >= 60
    if hard_failed:
        reasons.insert(0, "hard_fail")
    return score, passed, reasons
