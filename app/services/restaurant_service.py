"""Rate-limited, cached restaurant discovery from community OpenStreetMap data.

Results are not persisted because tags are community-maintained and can change.
The UI must keep the OSM attribution and display the provider fetch time.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from cachetools import TTLCache

from app.schemas import RestaurantSearchResponse, RestaurantSummary

log = logging.getLogger("rehlaguide.restaurants")
OVERPASS_URL = "https://ovp.dresel.systems/api-af/interpreter"
USER_AGENT = "RehlaGuide/0.3 (Egypt restaurant discovery)"
RADIUS_METERS = 7000
MAX_RESULTS = 100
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
    "Red Sea": (27.2579, 33.8116),  # Hurghada city center
    "South Sinai": (27.9158, 34.3299),  # Sharm el-Sheikh city center
}
ALLOWED_CATEGORIES = {"all", "restaurant", "cafe", "fast_food", "food_court"}
_cache: TTLCache = TTLCache(maxsize=32, ttl=20 * 60)


class RestaurantProviderError(RuntimeError):
    """The community data provider did not return a usable response."""


def clear_cache() -> None:
    _cache.clear()


def build_overpass_query(city: str) -> str:
    if city not in CITY_CENTERS:
        raise ValueError(f"Unsupported restaurant destination: {city}")
    lat, lon = CITY_CENTERS[city]
    return (
        "[out:json][timeout:15];("
        f'node["amenity"~"^(restaurant|cafe|fast_food|food_court)$"](around:{RADIUS_METERS},{lat},{lon});'
        f'way["amenity"~"^(restaurant|cafe|fast_food|food_court)$"](around:{RADIUS_METERS},{lat},{lon});'
        f'relation["amenity"~"^(restaurant|cafe|fast_food|food_court)$"](around:{RADIUS_METERS},{lat},{lon});'
        f");out center tags {MAX_RESULTS};"
    )


def _coordinates(element: dict[str, Any]) -> Optional[tuple[float, float]]:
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


def _address(tags: dict[str, str]) -> Optional[str]:
    full = tags.get("addr:full") or tags.get("address")
    if full:
        return full.strip()
    parts = [tags.get("addr:housenumber"), tags.get("addr:street"), tags.get("addr:suburb")]
    value = ", ".join(part.strip() for part in parts if part and part.strip())
    return value or None


def parse_element(element: dict[str, Any], city: str, fetched_at: Optional[datetime] = None) -> Optional[RestaurantSummary]:
    tags = element.get("tags") or {}
    category = tags.get("amenity")
    name = tags.get("name") or tags.get("name:en") or tags.get("name:ar")
    coords = _coordinates(element)
    if category not in {"restaurant", "cafe", "fast_food", "food_court"} or not name or not coords:
        return None
    osm_type = element.get("type")
    osm_id = element.get("id")
    if osm_type not in {"node", "way", "relation"} or not isinstance(osm_id, (str, int)):
        return None
    website = tags.get("contact:website") or tags.get("website")
    if website and not website.startswith(("https://", "http://")):
        website = "https://" + website
    return RestaurantSummary(
        osm_id=f"{osm_type}/{osm_id}", name=name.strip(), city=city, category=category,
        cuisine=tags.get("cuisine"), latitude=coords[0], longitude=coords[1],
        address=_address(tags), opening_hours=tags.get("opening_hours"),
        phone=tags.get("contact:phone") or tags.get("phone"), website=website,
        source_url=f"https://www.openstreetmap.org/{osm_type}/{osm_id}",
        fetched_at=fetched_at or datetime.now(timezone.utc),
    )


def _fetch_city(city: str) -> list[RestaurantSummary]:
    query = build_overpass_query(city)
    try:
        response = httpx.post(
            OVERPASS_URL,
            data={"data": query},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=httpx.Timeout(15.0, connect=5.0),
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("OpenStreetMap restaurant lookup failed for %s: %s", city, exc)
        raise RestaurantProviderError("Restaurant discovery is temporarily unavailable. Try again later.") from exc
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        raise RestaurantProviderError("The restaurant data provider returned an unexpected response.")
    fetched_at = datetime.now(timezone.utc)
    restaurants = []
    seen = set()
    for element in elements:
        if not isinstance(element, dict):
            continue
        restaurant = parse_element(element, city, fetched_at)
        if restaurant and restaurant.osm_id not in seen:
            restaurants.append(restaurant)
            seen.add(restaurant.osm_id)
    return restaurants


def search_restaurants(
    city: str, category: str = "all", query: Optional[str] = None, limit: int = 40,
) -> RestaurantSearchResponse:
    if city not in CITY_CENTERS:
        raise ValueError(f"Choose a supported destination: {', '.join(CITY_CENTERS)}.")
    category = category.casefold()
    if category not in ALLOWED_CATEGORIES:
        raise ValueError("Category must be all, restaurant, cafe, fast_food, or food_court.")
    if not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"Result limit must be between 1 and {MAX_RESULTS}.")
    if city not in _cache:
        _cache[city] = _fetch_city(city)
    results = list(_cache[city])
    if category != "all":
        results = [item for item in results if item.category == category]
    if query:
        normalized = query.strip().casefold()
        if normalized:
            results = [item for item in results if normalized in " ".join(filter(None, (
                item.name, item.cuisine, item.address,
            ))).casefold()]
    results = results[:limit]
    fetched_at = results[0].fetched_at if results else datetime.now(timezone.utc)
    return RestaurantSearchResponse(city=city, results=results, fetched_at=fetched_at)
