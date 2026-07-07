"""SMTP RCPT TO probing — verify a single email address is deliverable.

Notes:
- Catch-all detection: probe a random local-part; if accepted, the server
  accepts everything → can't truly verify the real address.
- Rate-limited; one probe per address per session. Best-effort only.
- Some MTAs (Gmail, Outlook business tenants) deliberately reject all probes.
  We detect this and return 'inconclusive' rather than guessing.
"""
from __future__ import annotations

import secrets
import smtplib
import socket
from dataclasses import dataclass

import dns.resolver

from outreach_agent.util.logging import get_logger

log = get_logger("verify.smtp")


@dataclass
class SmtpResult:
    email: str
    deliverable: bool | None   # True / False / None=inconclusive
    catch_all: bool | None
    code: int | None
    message: str | None
    note: str | None = None


def _mx_hosts(domain: str) -> list[str]:
    try:
        ans = dns.resolver.resolve(domain, "MX", lifetime=5.0)
        return sorted(
            [str(r.exchange).rstrip(".") for r in ans],
            key=lambda h: 0,  # priority handled below
        )
    except Exception:
        return []


def _mx_hosts_with_pref(domain: str) -> list[str]:
    try:
        ans = dns.resolver.resolve(domain, "MX", lifetime=5.0)
        records = sorted(((int(r.preference), str(r.exchange).rstrip(".")) for r in ans),
                         key=lambda t: t[0])
        return [host for _, host in records]
    except Exception:
        return []


def _smtp_probe(host: str, from_addr: str, recipients: list[str], timeout: float = 8.0) -> list[tuple[int, str]]:
    """Connect to one MX, EHLO, MAIL FROM, then RCPT each recipient.
    Returns list of (code, message) tuples, in order of recipients."""
    results: list[tuple[int, str]] = []
    try:
        with smtplib.SMTP(host, 25, timeout=timeout) as s:
            s.ehlo("outreach_agent.local")
            code, msg = s.mail(from_addr)
            if code >= 400:
                return [(code, msg.decode(errors="replace") if isinstance(msg, bytes) else str(msg)) for _ in recipients]
            for rcpt in recipients:
                try:
                    code, msg = s.rcpt(rcpt)
                    results.append((code, msg.decode(errors="replace") if isinstance(msg, bytes) else str(msg)))
                except Exception as e:
                    results.append((-1, str(e)))
            s.rset()
    except (smtplib.SMTPException, socket.error, OSError) as e:
        return [(-1, str(e)) for _ in recipients]
    return results


def probe_email(email: str, *, from_addr: str = "noreply@example.com", timeout: float = 8.0) -> SmtpResult:
    """Probe a single email + a sibling random local-part to detect catch-all."""
    if "@" not in email:
        return SmtpResult(email=email, deliverable=False, catch_all=None,
                          code=None, message="bad format", note="bad_format")
    local, domain = email.lower().split("@", 1)
    mx_hosts = _mx_hosts_with_pref(domain)
    if not mx_hosts:
        return SmtpResult(email=email, deliverable=False, catch_all=None,
                          code=None, message="no mx", note="no_mx")

    fake_local = f"outreach_agent-{secrets.token_hex(4)}"
    fake_email = f"{fake_local}@{domain}"

    last_err: str | None = None
    for host in mx_hosts[:2]:  # try at most 2 MX hosts
        results = _smtp_probe(host, from_addr, [email, fake_email], timeout=timeout)
        if len(results) < 2 or results[0][0] == -1:
            last_err = results[0][1] if results else "no result"
            continue

        real_code, real_msg = results[0]
        fake_code, fake_msg = results[1]

        # Some MTAs (Gmail Workspace, O365) reject ALL RCPT during open probes
        # ("550 5.7.1" or anti-spoofing policies). Detect via fake also rejected.
        accepted_real = real_code == 250
        accepted_fake = fake_code == 250

        if accepted_real and accepted_fake:
            return SmtpResult(
                email=email, deliverable=True, catch_all=True,
                code=real_code, message=real_msg,
                note="catch_all_domain",
            )
        if accepted_real and not accepted_fake:
            return SmtpResult(
                email=email, deliverable=True, catch_all=False,
                code=real_code, message=real_msg,
            )
        if not accepted_real and not accepted_fake:
            # Could be policy block — inconclusive
            return SmtpResult(
                email=email, deliverable=None, catch_all=None,
                code=real_code, message=real_msg,
                note="server_rejects_probes",
            )
        # accepted_fake but not real → real not deliverable
        return SmtpResult(
            email=email, deliverable=False, catch_all=True,
            code=real_code, message=real_msg,
            note="rejected_specifically",
        )

    return SmtpResult(email=email, deliverable=None, catch_all=None,
                      code=None, message=last_err, note="all_mx_failed")
