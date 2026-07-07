"""OpenStreetMap Overpass API source.

Queries OSM POIs by bounding box for tags that typically represent B2B-relevant
businesses (offices, shops, healthcare, industrial). Free, no API key.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from outreach_agent.sources.base import DiscoveredCompany
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("source.osm")

# Public Overpass endpoints — we rotate if one fails
OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

# Categories we care about for ICP. Each yields businesses with names/addresses.
DEFAULT_OSM_CATEGORIES = [
    "office",        # office=*
    "shop",          # shop=* (retail businesses)
    "healthcare",    # healthcare=* (clinics, dental, etc.)
    "amenity=clinic",
    "amenity=dentist",
    "amenity=veterinary",
    "amenity=pharmacy",
    "craft",         # local trades
    "industrial",
]


@dataclass
class BoundingBox:
    south: float
    west: float
    north: float
    east: float

    def as_overpass(self) -> str:
        return f"{self.south},{self.west},{self.north},{self.east}"


# Hand-curated bounding boxes for common Michigan counties.
# Expandable via Nominatim later; hardcoded for v1 reliability.
MI_COUNTIES: dict[str, BoundingBox] = {
    "oakland county, mi":   BoundingBox(42.45, -83.70, 42.85, -83.00),
    "macomb county, mi":    BoundingBox(42.40, -83.10, 42.95, -82.55),
    "wayne county, mi":     BoundingBox(42.05, -83.55, 42.50, -82.90),
    "washtenaw county, mi": BoundingBox(42.00, -84.10, 42.45, -83.45),
    "livingston county, mi": BoundingBox(42.40, -84.20, 42.85, -83.65),
    "genesee county, mi":   BoundingBox(42.85, -84.10, 43.30, -83.50),
}


def resolve_area(area: str) -> BoundingBox | None:
    """Look up an area name to a bounding box."""
    key = area.strip().lower()
    return MI_COUNTIES.get(key)


def _build_query(bbox: BoundingBox, categories: list[str], limit: int) -> str:
    """Build an Overpass QL query for the given bbox + categories."""
    bb = bbox.as_overpass()
    parts: list[str] = []
    for cat in categories:
        if "=" in cat:
            # specific key=value (e.g. amenity=clinic)
            key, val = cat.split("=", 1)
            parts.append(f'node["{key}"="{val}"]["name"]({bb});')
            parts.append(f'way["{key}"="{val}"]["name"]({bb});')
        else:
            # any value for this key (e.g. office, shop)
            parts.append(f'node["{cat}"]["name"]({bb});')
            parts.append(f'way["{cat}"]["name"]({bb});')
    body = "\n  ".join(parts)
    # Use 'out tags center' to get tags + a representative center point for ways.
    return f"[out:json][timeout:60];\n(\n  {body}\n);\nout tags center {limit};"


def _coalesce(d: dict, *keys: str, default: str | None = None) -> str | None:
    for k in keys:
        v = d.get(k)
        if v:
            return str(v).strip()
    return default


def _tag_get(tags: dict, *keys: str) -> str | None:
    return _coalesce(tags, *keys)


def _build_address(tags: dict) -> tuple[str | None, str | None]:
    """(line1, line2) from addr:* tags."""
    house = tags.get("addr:housenumber") or ""
    street = tags.get("addr:street") or ""
    line1 = (f"{house} {street}".strip()) or None
    unit = tags.get("addr:unit") or tags.get("addr:floor")
    return line1, unit


def _detect_naics(tags: dict) -> tuple[str | None, str | None]:
    """Map OSM tags to (NAICS code, NAICS text). Best-effort, partial coverage."""
    # very small starter map; expand over time
    if tags.get("amenity") == "dentist":
        return ("621210", "Offices of Dentists")
    if tags.get("amenity") == "clinic" or tags.get("healthcare") == "clinic":
        return ("621498", "All Other Outpatient Care Centers")
    if tags.get("amenity") == "pharmacy":
        return ("446110", "Pharmacies and Drug Stores")
    if tags.get("amenity") == "veterinary":
        return ("541940", "Veterinary Services")
    if tags.get("office") in {"lawyer", "attorney"}:
        return ("541110", "Offices of Lawyers")
    if tags.get("office") == "accountant":
        return ("541211", "Offices of Certified Public Accountants")
    if tags.get("office") == "company":
        return ("551114", "Corporate, Subsidiary, and Regional Managing Offices")
    if tags.get("office") == "it":
        return ("541512", "Computer Systems Design Services")
    if tags.get("office") == "engineer":
        return ("541330", "Engineering Services")
    if tags.get("industrial"):
        return ("332710", "Machine Shops")
    if tags.get("shop"):
        return ("45", "Retail Trade")
    return None, tags.get("office") or tags.get("shop") or tags.get("healthcare") or tags.get("amenity")


class OsmSource:
    name = "osm"

    def __init__(self, timeout: float = 30.0) -> None:
        # Shorter per-endpoint timeout — public Overpass instances flake; we
        # want to fall through to the next mirror quickly rather than hang.
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "OutreachAgentBot/0.1"},
            follow_redirects=True,
        )

    def _query(self, ql: str) -> dict | None:
        last_err: Exception | None = None
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                log.info("overpass.try", endpoint=endpoint)
                resp = self._client.post(endpoint, data={"data": ql})
                if resp.status_code == 429:
                    log.warning("overpass.rate_limited", endpoint=endpoint)
                    time.sleep(5)
                    continue
                if resp.status_code in (502, 503, 504):
                    log.warning("overpass.bad_gateway",
                                endpoint=endpoint, status=resp.status_code)
                    continue
                resp.raise_for_status()
                return resp.json()
            except Exception as e:
                last_err = e
                log.warning("overpass.endpoint_failed", endpoint=endpoint, error=str(e)[:120])
                continue
        if last_err:
            log.error("overpass.all_endpoints_failed", error=str(last_err)[:200])
        return None

    def discover(
        self,
        *,
        area: str,
        naics: list[str],
        categories: list[str],
        limit: int,
    ) -> list[DiscoveredCompany]:
        bbox = resolve_area(area)
        if not bbox:
            log.error("osm.unknown_area", area=area, supported=list(MI_COUNTIES))
            return []

        cats = categories or DEFAULT_OSM_CATEGORIES
        ql = _build_query(bbox, cats, limit)
        log.info("osm.query", area=area, categories=cats, limit=limit)
        data = self._query(ql)
        if not data:
            return []

        out: list[DiscoveredCompany] = []
        for el in data.get("elements", []):
            tags = el.get("tags") or {}
            name = (tags.get("name") or "").strip()
            if not name:
                continue

            website = _tag_get(tags, "website", "contact:website", "url")
            domain = normalize_domain(website) if website else None
            phone = _tag_get(tags, "phone", "contact:phone")

            line1, line2 = _build_address(tags)
            city = tags.get("addr:city")
            state = tags.get("addr:state") or "MI"
            postcode = tags.get("addr:postcode")

            naics_code, naics_text = _detect_naics(tags)

            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lng = el.get("lon") or (el.get("center") or {}).get("lon")

            out.append(DiscoveredCompany(
                source="osm",
                source_record_id=f"{el.get('type')}/{el.get('id')}",
                name=name,
                domain=domain,
                website_url=website,
                phone=phone,
                address_line1=line1,
                address_line2=line2,
                city=city,
                state=state,
                postcode=postcode,
                country="US",
                lat=lat,
                lng=lng,
                naics=naics_code,
                naics_text=naics_text,
                raw={"tags": tags, "type": el.get("type"), "id": el.get("id")},
            ))

        log.info("osm.found", area=area, count=len(out))
        return out
