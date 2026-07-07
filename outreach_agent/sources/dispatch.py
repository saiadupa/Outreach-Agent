"""Source dispatch + persistence."""
from __future__ import annotations

from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.db.dedupe import register_dedup_key
from outreach_agent.db.session import session_scope
from outreach_agent.sources.base import DiscoveredCompany, IngestResult
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("source.dispatch")


# Order matters: best-quality structured data first, web-search last.
# Sources without configured keys are auto-skipped.
AUTO_SOURCE_ORDER = ["osm", "google_places", "duckduckgo"]


def _load_source(name: str):
    name = name.lower()
    if name == "osm":
        from outreach_agent.sources.osm import OsmSource
        return OsmSource()
    if name == "google_places":
        from outreach_agent.sources.google_places import GooglePlacesSource
        return GooglePlacesSource()
    if name == "mi_lara":
        from outreach_agent.sources.mi_lara import MiLaraSource
        return MiLaraSource()
    if name == "duckduckgo":
        from outreach_agent.sources.duckduckgo import DuckDuckGoSource
        return DuckDuckGoSource()
    raise ValueError(f"Unknown source: {name}")


def _source_is_usable(name: str) -> bool:
    """Skip sources that won't work because they need a key we don't have."""
    if name == "google_places":
        return bool(settings.google_places_key)
    return True


def persist(records: list[DiscoveredCompany]) -> IngestResult:
    """Persist discovered companies, dedup by source_record_id and domain."""
    result = IngestResult()
    with session_scope() as s:
        for r in records:
            # dedup by (source, source_record_id)
            existing_disc = (
                s.query(models.Discovery)
                .filter_by(source=r.source, source_record_id=r.source_record_id)
                .first()
            )
            if existing_disc:
                result.skipped += 1
                continue

            domain_norm = normalize_domain(r.domain or r.website_url) if (r.domain or r.website_url) else None

            # dedup by domain
            company: models.Company | None = None
            if domain_norm:
                company = (
                    s.query(models.Company)
                    .filter(models.Company.domain == domain_norm)
                    .first()
                )

            if company is None:
                company = models.Company(
                    name=r.name,
                    domain=domain_norm,
                    website_url=r.website_url,
                    phone_main=r.phone,
                    address_line1=r.address_line1,
                    address_line2=r.address_line2,
                    city=r.city,
                    state=r.state,
                    postcode=r.postcode,
                    country=r.country,
                    lat=r.lat,
                    lng=r.lng,
                    naics=r.naics,
                    naics_text=r.naics_text,
                    status="discovered",
                )
                s.add(company)
                s.flush()
                if domain_norm:
                    register_dedup_key(
                        s, kind="domain", key_norm=domain_norm, company_id=company.id
                    )
                result.inserted += 1
                if len(result.sample_ids) < 10:
                    result.sample_ids.append(company.id)
            else:
                # fill in blanks if new record has data we lacked
                changed = False
                for col in ("phone_main", "address_line1", "city", "state",
                            "postcode", "lat", "lng", "naics", "naics_text",
                            "website_url"):
                    cur = getattr(company, col)
                    candidate = (
                        r.phone if col == "phone_main"
                        else getattr(r, col, None)
                    )
                    if not cur and candidate:
                        setattr(company, col, candidate)
                        changed = True
                if changed:
                    result.updated += 1

            disc = models.Discovery(
                company_id=company.id,
                source=r.source,
                source_record_id=r.source_record_id,
                raw=r.raw,
            )
            s.add(disc)

    return result


def run_source(
    source: str,
    *,
    area: str,
    naics: list[str],
    categories: list[str],
    limit: int,
) -> IngestResult:
    """Run one named source. Use 'auto' to chain through available sources
    until one returns real results."""
    if source.lower() == "auto":
        return run_source_auto(area=area, naics=naics,
                               categories=categories, limit=limit)

    src = _load_source(source)
    try:
        records = src.discover(area=area, naics=naics,
                                categories=categories, limit=limit)
    except Exception as e:
        log.warning("source.discover_failed", source=source, error=str(e)[:120])
        records = []
    log.info("source.records", source=source, count=len(records))
    result = persist(records)
    log.info(
        "source.persisted",
        source=source,
        inserted=result.inserted,
        updated=result.updated,
        skipped=result.skipped,
    )
    return result


def run_source_auto(
    *,
    area: str,
    naics: list[str],
    categories: list[str],
    limit: int,
) -> IngestResult:
    """Try every configured source in order until one yields real results.

    Skips sources we know can't work (missing API key, etc.).
    Returns the first IngestResult with inserted > 0, or the last empty one.
    """
    aggregate = IngestResult()
    tried: list[str] = []

    for source_name in AUTO_SOURCE_ORDER:
        if not _source_is_usable(source_name):
            log.info("auto.skip_unusable", source=source_name,
                     reason="missing_config_or_key")
            continue
        tried.append(source_name)
        log.info("auto.trying", source=source_name)
        try:
            result = run_source(source_name, area=area, naics=naics,
                                categories=categories, limit=limit)
        except Exception as e:
            log.warning("auto.source_threw", source=source_name,
                        error=str(e)[:120])
            continue

        aggregate.inserted += result.inserted
        aggregate.updated += result.updated
        aggregate.skipped += result.skipped
        aggregate.errors += result.errors

        if result.inserted > 0:
            log.info("auto.success", source=source_name,
                     inserted=result.inserted)
            aggregate.sample_ids.extend(result.sample_ids[:5])
            return aggregate

        log.info("auto.empty_try_next", source=source_name)

    log.warning("auto.all_sources_empty", tried=tried)
    return aggregate
