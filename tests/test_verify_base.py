"""Tests for the scoring engine."""
from outreach_agent.verify.base import Check, score_from_checks


def test_all_pass():
    checks = [
        Check("a", passed=True, weight=2),
        Check("b", passed=True, weight=3),
    ]
    score, passed, reasons = score_from_checks(checks)
    assert score == 100
    assert passed is True
    assert reasons == []


def test_hard_fail_overrides_score():
    checks = [
        Check("ok", passed=True, weight=10),
        Check("dns_mx", passed=False, weight=1, hard_fail=True),
    ]
    score, passed, reasons = score_from_checks(checks)
    assert passed is False
    assert reasons[0] == "hard_fail"


def test_score_proportional_to_weight():
    checks = [
        Check("a", passed=True, weight=3),
        Check("b", passed=False, weight=1),
    ]
    score, passed, reasons = score_from_checks(checks)
    assert score == 75


def test_low_score_does_not_pass_without_hard_fail():
    checks = [
        Check("a", passed=True, weight=1),
        Check("b", passed=False, weight=4),
    ]
    score, passed, reasons = score_from_checks(checks)
    assert score == 20
    assert passed is False
