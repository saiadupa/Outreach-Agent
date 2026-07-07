"""Harvest pipeline — persist contacts from website crawl + pattern-guess for known people."""
from __future__ import annotations

from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.db.dedupe import (
    existing_contact_by_email,
    existing_contact_by_phone,
    register_dedup_key,
)
from outreach_agent.db.session import session_scope
from outreach_agent.harvest.patterns import (
    candidate_emails,
    detect_pattern,
    generate_email,
    is_role_mailbox,
)
from outreach_agent.harvest.website import harvest_site
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_email, normalize_phone

log = get_logger("harvest.pipeline")


def harvest_company(company_id: int) -> int:
    """Run harvesting for one verified company. Returns number of contacts added."""
    with session_scope() as s:
        c = s.get(models.Company, company_id)
        if not c or not c.domain:
            return 0
        domain = c.domain
        website_url = c.website_url

    result = harvest_site(
        domain,
        website_url=website_url,
        region=settings.default_region,
        user_agent=settings.user_agent,
    )
    if not result.get("ok"):
        log.info("harvest.no_pages", company_id=company_id, domain=domain)
        return 0

    raw_contacts = result.get("contacts", [])
    domain_emails = result.get("domain_emails", [])
    personal_emails = result.get("personal_emails", [])

    # Detect email pattern from observed personal emails + the names we found.
    known_names = [c["full_name"] for c in raw_contacts if c.get("full_name")]
    pattern = detect_pattern(personal_emails, known_names) if (personal_emails and known_names) else None

    # If observation failed, check the well-known-companies pattern dictionary
    # (amazon.com → first.last, stripe.com → first, etc.). This is curated and
    # conservative — only documented patterns.
    if not pattern:
        try:
            from outreach_agent.enrich.email_patterns_db import lookup as _known_pattern
            known = _known_pattern(domain)
            if known:
                log.info("harvest.pattern_from_known_db", domain=domain, pattern=known)
                pattern = known
        except Exception:
            pass

    # IMPORTANT: only generate pattern-based emails if we have HARD EVIDENCE
    # of the pattern (at least one observed personal email on the site OR a
    # documented entry in the known-patterns dictionary).
    pattern_for_generation: str | None = pattern  # None means: don't fabricate

    added = 0
    with session_scope() as s:
        # Save harvest evidence as an Enrichment row for audit
        s.add(models.Enrichment(
            company_id=company_id,
            kind="harvest_site",
            data={
                "pages_crawled": result.get("pages_crawled", []),
                "domain_emails": domain_emails,
                "all_emails": result.get("all_emails", []),
                "all_phones": result.get("all_phones", []),
                "detected_pattern": pattern,
                "pattern_used_for_generation": pattern_for_generation,
                "contacts_raw_count": len(raw_contacts),
            },
            success=True,
        ))

        for raw in raw_contacts:
            name = raw.get("full_name")
            if not name:
                continue

            email = raw.get("email")
            if email and email.endswith(f"@{domain}"):
                if is_role_mailbox(email):
                    pass  # Allow, but mark below
            elif not email and pattern_for_generation:
                # We only fabricate when we KNOW the company's email pattern
                # from observed addresses on the site.
                email = generate_email(name, domain, pattern_for_generation)
            # Else: leave email=None. The contact will still be saved with
            # title+phone+linkedin if available, but no guessed email.

            phone_e164 = normalize_phone(raw.get("phone"), settings.default_region)
            email_norm = normalize_email(email)

            # Dedupe — skip if existing contact by email or phone
            if email_norm and existing_contact_by_email(s, email_norm):
                continue
            if phone_e164 and existing_contact_by_phone(s, phone_e164):
                continue

            parts = name.split()
            first = parts[0] if parts else None
            last = parts[-1] if len(parts) > 1 else None

            contact = models.Contact(
                company_id=company_id,
                first_name=first,
                last_name=last,
                full_name=name,
                title=raw.get("title"),
                email=email_norm,
                email_pattern=pattern,
                email_status="format_ok" if email_norm else "unknown",
                email_is_role=is_role_mailbox(email_norm) if email_norm else None,
                phone_e164=phone_e164,
                linkedin_url=raw.get("linkedin_url"),
                source=f"website:{raw.get('source_page', '')}",
                source_evidence=raw.get("evidence"),
            )
            s.add(contact)
            s.flush()
            added += 1

            if email_norm:
                register_dedup_key(s, kind="email", key_norm=email_norm, contact_id=contact.id)
            if phone_e164:
                register_dedup_key(s, kind="phone", key_norm=phone_e164, contact_id=contact.id)

        # Also: when we see a domain email with no associated name (role mailbox),
        # still record it as a generic contact so the company has a touchpoint.
        for email in domain_emails:
            if existing_contact_by_email(s, email):
                continue
            local = email.split("@", 1)[0]
            contact = models.Contact(
                company_id=company_id,
                full_name=None,
                title=None,
                email=email,
                email_status="format_ok",
                email_is_role=is_role_mailbox(email),
                source="website:domain_email",
                source_evidence={"local": local},
            )
            s.add(contact)
            s.flush()
            register_dedup_key(s, kind="email", key_norm=email, contact_id=contact.id)
            added += 1

        # Promote company status
        c = s.get(models.Company, company_id)
        if c and c.status == "verified":
            c.status = "harvested"

        new_contact_ids = [r.id for r in s.query(models.Contact)
                                            .filter_by(company_id=company_id).all()]

    # Verify each contact (writes person + contact stages, computes confidence)
    from outreach_agent.verify.contact_pipeline import verify_one_contact
    for cid in new_contact_ids:
        try:
            verify_one_contact(cid)
        except Exception as e:
            log.warning("harvest.contact_verify_failed", contact_id=cid, error=str(e))

    log.info("harvest.done", company_id=company_id, added=added, pattern=pattern)
    return added
