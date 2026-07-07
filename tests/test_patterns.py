"""Tests for email pattern detection + generation."""
from outreach_agent.harvest.patterns import (
    candidate_emails,
    detect_pattern,
    generate_email,
    is_role_mailbox,
    split_name,
)


def test_split_name_handles_two_parts():
    nc = split_name("Susan Arlin")
    assert nc is not None
    assert nc.first == "susan"
    assert nc.last == "arlin"
    assert nc.f == "s"
    assert nc.l == "a"


def test_split_name_handles_three_parts():
    nc = split_name("Alex J. Mott")
    assert nc is not None
    assert nc.first == "alex"
    assert nc.last == "mott"


def test_split_name_strips_diacritics():
    nc = split_name("José Martínez")
    assert nc is not None
    assert nc.first == "jose"
    assert nc.last == "martinez"


def test_split_name_rejects_single_token():
    assert split_name("Madonna") is None


def test_is_role_mailbox():
    assert is_role_mailbox("info@x.com")
    assert is_role_mailbox("careers@x.com")
    assert is_role_mailbox("no-reply@x.com")
    assert not is_role_mailbox("susan.arlin@x.com")


def test_detect_pattern_first_last():
    pattern = detect_pattern(
        emails=["susan.arlin@x.com", "alex.mott@x.com"],
        known_people=["Susan Arlin", "Alex Mott"],
    )
    assert pattern == "first.last"


def test_detect_pattern_flast():
    pattern = detect_pattern(
        emails=["sarlin@x.com", "amott@x.com"],
        known_people=["Susan Arlin", "Alex Mott"],
    )
    assert pattern == "flast"


def test_generate_email_uses_pattern():
    assert generate_email("Susan Arlin", "x.com", "first.last") == "susan.arlin@x.com"
    assert generate_email("Susan Arlin", "x.com", "flast") == "sarlin@x.com"
    assert generate_email("Susan Arlin", "x.com", "firstl") == "susana@x.com"


def test_candidate_emails_returns_multiple():
    candidates = candidate_emails("Susan Arlin", "x.com")
    assert "susan.arlin@x.com" in candidates
    assert "sarlin@x.com" in candidates
    assert "susana@x.com" in candidates
