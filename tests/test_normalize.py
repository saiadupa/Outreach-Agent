"""Tests for normalization helpers — the foundation of dedup."""
from outreach_agent.util.normalize import (
    normalize_domain,
    normalize_email,
    normalize_phone,
)


def test_normalize_domain_strips_protocol_and_path():
    assert normalize_domain("https://www.Example.COM/about") == "example.com"
    assert normalize_domain("http://sub.example.com") == "example.com"
    assert normalize_domain("example.com") == "example.com"


def test_normalize_domain_returns_none_for_garbage():
    assert normalize_domain("") is None
    assert normalize_domain(None) is None
    assert normalize_domain("   ") is None


def test_normalize_email_lowercases_and_trims():
    assert normalize_email("Foo@Example.COM") == "foo@example.com"
    assert normalize_email("  bar@baz.io  ") == "bar@baz.io"


def test_normalize_email_rejects_invalid():
    assert normalize_email("not-an-email") is None
    assert normalize_email("a b@c.com") is None
    assert normalize_email("") is None


def test_normalize_phone_us():
    assert normalize_phone("248-658-0828") == "+12486580828"
    assert normalize_phone("(248) 658-0828") == "+12486580828"
    assert normalize_phone("+1 248 658 0828") == "+12486580828"


def test_normalize_phone_rejects_invalid():
    assert normalize_phone("123") is None
    assert normalize_phone("not a phone") is None
    assert normalize_phone("") is None
