"""Email-pattern dictionary for well-known organizations.

Many large companies have predictable patterns (e.g. amazon.com uses
first.last@, google uses first@firstname.last format, etc.). Having a small
curated dictionary boosts precision when we know the company but haven't
observed any sample emails on their site.

The dictionary is intentionally conservative — we only include patterns
that are documented or have been independently verified.
"""
from __future__ import annotations

# Pattern names match the keys in harvest/patterns.py PATTERNS dict.
KNOWN_PATTERNS: dict[str, str] = {
    # Tech megacaps
    "amazon.com":       "first.last",
    "aws.amazon.com":   "first.last",
    "google.com":       "first.last",   # often, with some firstname-only
    "alphabet.com":     "first.last",
    "microsoft.com":    "first.last",
    "meta.com":         "first.last",
    "facebook.com":     "first.last",
    "apple.com":        "first.last",   # also flast and first
    "netflix.com":      "first.last",
    "salesforce.com":   "first.last",
    "oracle.com":       "first.last",
    "ibm.com":          "first.last",
    "linkedin.com":     "first.last",
    "intel.com":        "first.last",

    # B2B SaaS / Fintech
    "stripe.com":       "first",         # often just first@
    "plaid.com":        "first",
    "snowflake.com":    "first.last",
    "databricks.com":   "first.last",
    "okta.com":         "first.last",
    "hubspot.com":      "first.last",
    "atlassian.com":    "first.last",
    "shopify.com":      "first.last",
    "twilio.com":       "first.last",
    "datadog.com":      "first.last",
    "cloudflare.com":   "first.last",
    "github.com":       "first.last",
    "gitlab.com":       "first.last",
    "figma.com":        "first",
    "notion.so":        "first",
    "airtable.com":     "first",
    "linear.app":       "first",
    "vercel.com":       "first",

    # Retail / consumer
    "walmart.com":      "first.last",
    "target.com":       "first.last",
    "costco.com":       "flast",
    "kroger.com":       "first.last",
    "cvs.com":          "first.last",
    "walgreens.com":    "first.last",

    # Pro services
    "deloitte.com":     "flast",
    "pwc.com":          "first.last",
    "ey.com":           "first.last",
    "kpmg.com":         "first.last",
    "accenture.com":    "first.last",
    "bain.com":         "first.last",
    "mckinsey.com":     "first_last",
    "bcg.com":          "first.last",
}


def lookup(domain: str) -> str | None:
    """Returns a pattern name from PATTERNS dict, or None."""
    if not domain:
        return None
    d = domain.lower().strip()
    if d in KNOWN_PATTERNS:
        return KNOWN_PATTERNS[d]
    # try the registrable suffix (e.g. drop www, drop subdomain)
    parts = d.split(".")
    if len(parts) >= 2:
        base = ".".join(parts[-2:])
        if base in KNOWN_PATTERNS:
            return KNOWN_PATTERNS[base]
    return None
