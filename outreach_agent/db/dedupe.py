"""Dedupe helpers — single source of truth for company/contact uniqueness."""
from __future__ import annotations

from sqlalchemy.orm import Session

from outreach_agent.db import models
from outreach_agent.util.normalize import normalize_domain, normalize_email, normalize_phone


def existing_company_by_domain(s: Session, domain: str | None) -> models.Company | None:
    norm = normalize_domain(domain)
    if not norm:
        return None
    return s.query(models.Company).filter(models.Company.domain == norm).first()


def existing_contact_by_email(s: Session, email: str | None) -> models.Contact | None:
    norm = normalize_email(email)
    if not norm:
        return None
    return s.query(models.Contact).filter(models.Contact.email == norm).first()


def existing_contact_by_phone(s: Session, phone: str | None) -> models.Contact | None:
    norm = normalize_phone(phone)
    if not norm:
        return None
    return s.query(models.Contact).filter(models.Contact.phone_e164 == norm).first()


def register_dedup_key(
    s: Session,
    *,
    kind: str,
    key_norm: str | None,
    company_id: int | None = None,
    contact_id: int | None = None,
) -> models.DedupKey | None:
    if not key_norm:
        return None
    existing = (
        s.query(models.DedupKey)
        .filter_by(kind=kind, key_norm=key_norm)
        .first()
    )
    if existing:
        return existing
    row = models.DedupKey(
        kind=kind, key_norm=key_norm,
        company_id=company_id, contact_id=contact_id,
    )
    s.add(row)
    s.flush()
    return row
