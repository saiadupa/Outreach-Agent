"""Stage 5 — Contact Legitimacy.

Per-contact verification: email format/MX/SMTP, phone validity, role/catch-all
flags. Updates contact.email_status, email_is_catchall, phone_carrier, etc.
"""
from __future__ import annotations

import disposable_email_domains
import phonenumbers
from email_validator import EmailNotValidError, validate_email
from phonenumbers import carrier as ph_carrier
from phonenumbers import geocoder as ph_geocoder
from phonenumbers import number_type as ph_number_type

from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.harvest.patterns import is_role_mailbox
from outreach_agent.verify.base import Check, StageReport, score_from_checks
from outreach_agent.verify.smtp_probe import probe_email

LINE_TYPE_NAMES = {
    phonenumbers.PhoneNumberType.FIXED_LINE: "fixed_line",
    phonenumbers.PhoneNumberType.MOBILE: "mobile",
    phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE: "fixed_or_mobile",
    phonenumbers.PhoneNumberType.TOLL_FREE: "toll_free",
    phonenumbers.PhoneNumberType.PREMIUM_RATE: "premium",
    phonenumbers.PhoneNumberType.VOIP: "voip",
    phonenumbers.PhoneNumberType.UAN: "uan",
    phonenumbers.PhoneNumberType.VOICEMAIL: "voicemail",
    phonenumbers.PhoneNumberType.UNKNOWN: "unknown",
}


def verify_contact(contact: models.Contact) -> StageReport:
    checks: list[Check] = []
    email = (contact.email or "").lower().strip() or None

    # Email path -----------------------------------------------------------
    email_format_ok = False
    email_mx_ok = False
    smtp_ok: bool | None = None
    catch_all: bool | None = None

    if email:
        try:
            res = validate_email(email, check_deliverability=False)
            email_format_ok = True
            email_norm = res.normalized.lower()
            contact.email = email_norm
            domain = email_norm.split("@", 1)[1]
        except EmailNotValidError as e:
            email_format_ok = False
            domain = None
            contact.email_status = "invalid"
            checks.append(Check(
                "email_format", passed=False, weight=10, hard_fail=True,
                note=str(e),
            ))

        if email_format_ok:
            checks.append(Check("email_format", passed=True, weight=2, hard_fail=False))

            # Disposable
            disposable = domain in disposable_email_domains.blocklist
            checks.append(Check(
                "email_not_disposable", passed=not disposable, weight=3, hard_fail=True,
            ))

            # Role mailbox
            role = is_role_mailbox(email)
            contact.email_is_role = role
            checks.append(Check(
                "email_not_role", passed=not role, weight=2, hard_fail=False,
                evidence={"role": role},
            ))

            # MX (via SMTP probe MX lookup is what we use)
            from outreach_agent.verify.smtp_probe import _mx_hosts_with_pref
            mx_hosts = _mx_hosts_with_pref(domain)
            email_mx_ok = bool(mx_hosts)
            checks.append(Check(
                "email_mx_ok", passed=email_mx_ok, weight=4, hard_fail=True,
                evidence={"mx": mx_hosts[:3]},
            ))

            if email_mx_ok and settings.smtp_probe_enabled:
                pr = probe_email(email, from_addr=settings.smtp_probe_from, timeout=8.0)
                if pr.deliverable is True:
                    catch_all = bool(pr.catch_all)
                    contact.email_is_catchall = catch_all

                    # KEY GUARD: an email that we *fabricated* via
                    # pattern-generation (contact.email_pattern set) AND the
                    # domain is catch-all → we have ZERO evidence the address
                    # is real. Reject the contact-stage entirely.
                    is_pattern_generated = bool(contact.email_pattern)
                    if catch_all and is_pattern_generated:
                        contact.email_status = "invalid"
                        checks.append(Check(
                            "email_verifiable",
                            passed=False, weight=10, hard_fail=True,
                            note="pattern-generated email on catch-all domain — unverifiable",
                            evidence={"catch_all": True, "pattern": contact.email_pattern},
                        ))
                    else:
                        contact.email_status = "smtp_ok"
                        smtp_ok = True
                        checks.append(Check(
                            "email_smtp_accepted", passed=True, weight=5, hard_fail=False,
                            evidence={"code": pr.code, "catch_all": catch_all, "note": pr.note},
                        ))
                        checks.append(Check(
                            "email_not_catchall", passed=not catch_all, weight=3, hard_fail=False,
                        ))
                elif pr.deliverable is False:
                    contact.email_status = "invalid"
                    smtp_ok = False
                    checks.append(Check(
                        "email_smtp_accepted", passed=False, weight=10, hard_fail=True,
                        evidence={"code": pr.code, "msg": pr.message},
                    ))
                else:
                    contact.email_status = "mx_ok"
                    checks.append(Check(
                        "email_smtp_inconclusive", passed=True, weight=1, hard_fail=False,
                        note=pr.note or "policy_block",
                    ))
            elif email_mx_ok:
                contact.email_status = "mx_ok"
    else:
        checks.append(Check(
            "email_present", passed=False, weight=5, hard_fail=False,
            note="no email captured",
        ))

    # Phone path -----------------------------------------------------------
    phone_ok = False
    if contact.phone_e164:
        try:
            p = phonenumbers.parse(contact.phone_e164, settings.default_region)
            valid = phonenumbers.is_valid_number(p)
            line_type = LINE_TYPE_NAMES.get(ph_number_type(p), "unknown")
            carrier_name = ph_carrier.name_for_number(p, "en") or None
            region = ph_geocoder.description_for_number(p, "en") or None

            contact.phone_carrier = carrier_name
            contact.phone_line_type = line_type

            disallowed_types = {"premium", "voicemail"}
            phone_ok = valid and line_type not in disallowed_types

            checks.append(Check(
                "phone_valid", passed=phone_ok, weight=4, hard_fail=False,
                evidence={"line_type": line_type, "carrier": carrier_name, "region": region},
            ))
        except phonenumbers.NumberParseException as e:
            checks.append(Check(
                "phone_valid", passed=False, weight=4, hard_fail=False,
                note=str(e),
            ))
    else:
        checks.append(Check(
            "phone_present", passed=False, weight=1, hard_fail=False,
        ))

    # Either email-with-format-ok OR a valid phone must be present to keep the contact
    minimal_signal = email_format_ok or phone_ok
    if not minimal_signal:
        checks.append(Check(
            "minimal_signal", passed=False, weight=10, hard_fail=True,
            note="contact has neither valid email nor valid phone",
        ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("contact", passed, score, checks, reasons)
