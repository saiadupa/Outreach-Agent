"""Google Places (New) Text Search source.

Uses the v1 Places API. Free $200/mo credit covers thousands of queries.
Requires GOOGLE_PLACES_KEY env var. If unset, returns empty (no fabrication).
"""
from __future__ import annotations

import httpx

from outreach_agent.config import settings
from outreach_agent.sources.base import DiscoveredCompany
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("source.google_places")

ENDPOINT = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,places.location,"
    "places.nationalPhoneNumber,places.internationalPhoneNumber,places.websiteUri,"
    "places.businessStatus,places.types,places.addressComponents"
)


class GooglePlacesSource:
    name = "google_places"

    def __init__(self) -> None:
        self.api_key = settings.google_places_key

    def _component(self, components: list[dict], target_type: str) -> str | None:
        for c in components or []:
            if target_type in (c.get("types") or []):
                return c.get("shortText") or c.get("longText")
        return None

    def discover(self, *, area: str, naics: list[str], categories: list[str],
                 limit: int) -> list[DiscoveredCompany]:
        if not self.api_key:
            log.warning("google_places.no_key")
            return []
        # Build query: combine categories (or generic) + area
        cats = categories or ["IT services", "manufacturing", "medical office", "dentist", "law firm"]
        out: list[DiscoveredCompany] = []
        per_query_cap = max(1, min(20, limit))

        for cat in cats:
            if len(out) >= limit:
                break
            query = f"{cat} in {area}"
            try:
                with httpx.Client(timeout=20.0) as c:
                    resp = c.post(
                        ENDPOINT,
                        headers={
                            "X-Goog-Api-Key": self.api_key,
                            "X-Goog-FieldMask": FIELD_MASK,
                            "Content-Type": "application/json",
                        },
                        json={"textQuery": query, "pageSize": per_query_cap},
                    )
                    if resp.status_code != 200:
                        log.warning("google_places.bad_status", status=resp.status_code,
                                    body=resp.text[:200])
                        continue
                    data = resp.json()
            except Exception as e:
                log.warning("google_places.error", error=str(e), query=query)
                continue

            for p in data.get("places", []):
                website = p.get("websiteUri")
                domain = normalize_domain(website) if website else None
                comps = p.get("addressComponents") or []
                out.append(DiscoveredCompany(
                    source="google_places",
                    source_record_id=p.get("id") or "",
                    name=(p.get("displayName") or {}).get("text") or "",
                    domain=domain,
                    website_url=website,
                    phone=p.get("nationalPhoneNumber") or p.get("internationalPhoneNumber"),
                    address_line1=p.get("formattedAddress"),
                    city=self._component(comps, "locality"),
                    state=self._component(comps, "administrative_area_level_1"),
                    postcode=self._component(comps, "postal_code"),
                    country=self._component(comps, "country"),
                    lat=(p.get("location") or {}).get("latitude"),
                    lng=(p.get("location") or {}).get("longitude"),
                    naics_text=", ".join(p.get("types") or []) or None,
                    raw=p,
                ))
                if len(out) >= limit:
                    break

        log.info("google_places.found", count=len(out), area=area)
        return out
