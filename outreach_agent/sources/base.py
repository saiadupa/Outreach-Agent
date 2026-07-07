"""Source connector base + common result type."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class DiscoveredCompany:
    """Normalized output of a source connector."""
    source: str
    source_record_id: str
    name: str
    domain: str | None = None
    website_url: str | None = None
    phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postcode: str | None = None
    country: str | None = "US"
    lat: float | None = None
    lng: float | None = None
    naics: str | None = None
    naics_text: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class IngestResult:
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    sample_ids: list[int] = field(default_factory=list)


class Source(Protocol):
    name: str

    def discover(
        self,
        *,
        area: str,
        naics: list[str],
        categories: list[str],
        limit: int,
    ) -> list[DiscoveredCompany]: ...
