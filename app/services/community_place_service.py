"""Refreshable, community-sourced destinations from OpenStreetMap.

These records supplement, but never replace, the verified attraction catalog.
The database keeps a local snapshot with source and fetch time for the destination
page and map; OSM data is refreshed on demand at most once per freshness window.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlmodel import Session, delete, select

from app.db.database import engine, init_db
from app.models import CommunityPlace
from app.schemas import CommunityPlaceSearchResponse, CommunityPlaceSummary

log = logging.getLogger("rehlaguide.community_places")
OVERPASS_URL = "https://ovp.dresel.systems/api-af/interpreter"
USER_AGENT = "RehlaGuide/0.4 (Egypt destination discovery)"
FRESHNESS = timedelta(hours=24)
MAX_RESULTS = 300
RADIUS_METERS = 20_000
CITY_CENTERS = {
    "Cairo": (30.0444, 31.2357),
    "Giza": (29.9870, 31.2118),
    "Alexandria": (31.2001, 29.9187),
    "Luxor": (25.6872, 32.6396),
    "Aswan": (24.0889, 32.8998),
    "Fayoum": (29.3084, 30.8428),
    "Matrouh": (31.3543, 27.2373),
    "Siwa": (29.2032, 25.5195),
    "Memphis": (29.8490, 31.2540),
    "Red Sea": (27.2579, 33.8116),
    "South Sinai": (27.9158, 34.3299),
}
CATEGORIES = {"all", "restaurant", "cafe", "beach", "attraction", "historic_site"}
MEALS = ("breakfast", "lunch", "dinner")


class CommunityPlaceProviderError(RuntimeError):
    """The community map provider could not return usable place data."""


def _overpass_query(city: str) -> str:
    lat, lon = CITY_CENTERS[city]
    tags = (
        'node["amenity"~"^(restaurant|cafe|fast_food|food_court)$"]',
        'way["amenity"~"^(restaurant|cafe|fast_food|food_court)$"]',
        'node["natural"="beach"]', 'way["natural"="beach"]',
        'relation["natural"="beach"]',
        'node["leisure"="beach_resort"]', 'way["leisure"="beach_resort"]',
        'node["leisure"~"^(beach|bathing_place)$"]',
        'way["leisure"~"^(beach|bathing_place)$"]',
        'relation["leisure"~"^(beach|bathing_place)$"]',
        'node["tourism"~"^(attraction|museum|viewpoint|theme_park|zoo|aquarium)$"]',
        'way["tourism"~"^(attraction|museum|viewpoint|theme_park|zoo|aquarium)$"]',
        'node["historic"]', 'way["historic"]',
    )
    clauses = ";".join(f"{tag}(around:{RADIUS_METERS},{lat},{lon})" for tag in tags)
    return f"[out:json][timeout:30];({clauses};);out center tags {MAX_RESULTS};"


def _coordinates(element: dict) -> Optional[tuple[float, float]]:
    if element.get("type") == "node":
        lat, lon = element.get("lat"), element.get("lon")
    else:
        center = element.get("center") or {}
        lat, lon = center.get("lat"), center.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return None
    return float(lat), float(lon)


def _category(tags: dict) -> Optional[str]:
    amenity = tags.get("amenity")
    if amenity == "cafe":
        return "cafe"
    if amenity in {"restaurant", "fast_food", "food_court"}:
        return "restaurant"
    if tags.get("natural") == "beach" or tags.get("leisure") in {"beach_resort", "beach", "bathing_place"}:
        return "beach"
    if tags.get("tourism"):
        return "attraction"
    if tags.get("historic"):
        return "historic_site"
    return None


def _address(tags: dict) -> Optional[str]:
    full = tags.get("addr:full")
    if full:
        return full.strip()
    parts = [tags.get("addr:housenumber"), tags.get("addr:street"), tags.get("addr:suburb")]
    text = ", ".join(str(part).strip() for part in parts if part and str(part).strip())
    return text or None


def _parse(element: dict, city: str, fetched_at: datetime) -> Optional[CommunityPlace]:
    tags = element.get("tags") or {}
    name = tags.get("name:en") or tags.get("name") or tags.get("name:ar")
    coords = _coordinates(element)
    osm_type, osm_id = element.get("type"), element.get("id")
    category = _category(tags)
    if not name or not coords or osm_type not in {"node", "way", "relation"} or osm_id is None or not category:
        return None
    meals = [meal for meal in MEALS if tags.get(meal) in {"yes", "only", "limited"}]
    return CommunityPlace(
        place_id=f"{osm_type}/{osm_id}", name=str(name).strip(), name_ar=tags.get("name:ar"),
        city=city, category=category, latitude=coords[0], longitude=coords[1],
        cuisine=tags.get("cuisine"), opening_hours=tags.get("opening_hours"), meals=meals,
        address=_address(tags), phone=tags.get("contact:phone") or tags.get("phone"),
        website=tags.get("contact:website") or tags.get("website"),
        source_url=f"https://www.openstreetmap.org/{osm_type}/{osm_id}", fetched_at=fetched_at,
    )


def _refresh(city: str) -> list[CommunityPlace]:
    try:
        response = httpx.post(
            OVERPASS_URL, data={"data": _overpass_query(city)},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=httpx.Timeout(35.0, connect=8.0),
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("OSM place refresh failed for %s: %s", city, exc)
        raise CommunityPlaceProviderError("Community place data is temporarily unavailable.") from exc
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        raise CommunityPlaceProviderError("The community map provider returned an unexpected response.")
    fetched_at = datetime.now(timezone.utc)
    places, seen = [], set()
    for element in elements:
        if not isinstance(element, dict):
            continue
        place = _parse(element, city, fetched_at)
        if place and place.place_id not in seen:
            places.append(place)
            seen.add(place.place_id)
    init_db()
    with Session(engine) as session:
        session.exec(delete(CommunityPlace).where(CommunityPlace.city == city))
        for place in places:
            session.merge(place)
        session.commit()
    return places


def search_places(
    city: str, category: str = "all", query: Optional[str] = None, *,
    refresh: bool = False, auto_refresh: bool = False,
) -> CommunityPlaceSearchResponse:
    if city not in CITY_CENTERS:
        raise ValueError(f"Choose a supported destination: {', '.join(CITY_CENTERS)}.")
    category = category.casefold()
    if category not in CATEGORIES:
        raise ValueError(f"Category must be one of: {', '.join(sorted(CATEGORIES))}.")
    init_db()
    with Session(engine) as session:
        rows = session.exec(select(CommunityPlace).where(CommunityPlace.city == city)).all()
        latest = max((row.fetched_at for row in rows), default=None)
    stale = latest is None or datetime.now(timezone.utc) - latest.replace(tzinfo=latest.tzinfo or timezone.utc) > FRESHNESS
    if refresh or (auto_refresh and stale):
        try:
            _refresh(city)
            stale = False
        except CommunityPlaceProviderError:
            if not rows:
                raise
            stale = True
    with Session(engine) as session:
        rows = session.exec(select(CommunityPlace).where(CommunityPlace.city == city)).all()
    latest = max((row.fetched_at for row in rows), default=latest)
    if category != "all":
        rows = [row for row in rows if row.category == category]
    if query and query.strip():
        needle = query.strip().casefold()
        rows = [row for row in rows if needle in " ".join(filter(None, (
            row.name, row.name_ar, row.cuisine, row.address, " ".join(row.meals),
        ))).casefold()]
    rows.sort(key=lambda row: (row.category, row.name.casefold()))
    results = [CommunityPlaceSummary.model_validate(row.model_dump()) for row in rows[:MAX_RESULTS]]
    fetched_at = latest or datetime.now(timezone.utc)
    return CommunityPlaceSearchResponse(city=city, results=results, fetched_at=fetched_at, stale=stale)
