"""Intercity route contract and no-network planning estimates.

Live route providers are intentionally not enabled here. Each estimate carries provenance
and a warning so the UI cannot present a generalized duration as a timetable or booking.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Protocol

from app.schemas import IntercityLeg


def _distance_km(origin: tuple[float, float], destination: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, origin)
    lat2, lon2 = map(math.radians, destination)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


def estimate_intercity_leg(
    from_city: str,
    to_city: str,
    origin: tuple[float, float],
    destination: tuple[float, float],
    transport_mode: str,
    traveler_selected_minutes: int | None = None,
) -> IntercityLeg:
    """Return a labeled, deterministic duration estimate between city centroids."""
    distance = _distance_km(origin, destination)
    if transport_mode == "traveler_selected":
        if not traveler_selected_minutes:
            raise ValueError("Enter the travel time you selected for each city-to-city leg.")
        minutes = traveler_selected_minutes
        note = "Traveler-entered duration; route, departure time, and fare are not verified."
    elif transport_mode == "road":
        minutes = max(30, math.ceil(distance * 1.35 / 65 * 60) + 15)
        note = "Planning estimate from city-centroid distance; excludes live traffic, stops, and exact pickup/drop-off locations."
    elif transport_mode == "rail":
        minutes = max(60, math.ceil(distance * 1.2 / 75 * 60) + 60)
        note = "Generalized rail estimate with station buffer; no verified Egyptian train schedule, station access, or fare is connected."
    elif transport_mode == "air":
        minutes = max(150, math.ceil(distance / 700 * 60) + 180)
        note = "Generalized air estimate including airport buffer; no flight schedule, airport transfer, or fare is connected."
    else:
        raise ValueError(f"Unsupported intercity transport mode: {transport_mode}")

    mode_query = {"road": "driving", "rail": "transit"}.get(transport_mode)
    map_url = None
    if mode_query:
        map_url = (
            "https://www.google.com/maps/dir/?api=1"
            f"&origin={origin[0]}%2C{origin[1]}&destination={destination[0]}%2C{destination[1]}"
            f"&travelmode={mode_query}"
        )
    return IntercityLeg(
        from_city=from_city,
        to_city=to_city,
        transport_mode=transport_mode,
        travel_minutes=minutes,
        distance_km=round(distance, 1),
        source_type="estimate",
        provider="RehlaGuide coordinate fallback",
        retrieved_at=datetime.now(timezone.utc),
        note=note,
        map_url=map_url,
    )


class IntercityRouteProvider(Protocol):
    """Provider contract for a future live route source."""

    def route(
        self,
        from_city: str,
        to_city: str,
        origin: tuple[float, float],
        destination: tuple[float, float],
        transport_mode: str,
        traveler_selected_minutes: int | None = None,
    ) -> IntercityLeg: ...


class CoordinateEstimateProvider:
    """No-network provider used until live provider terms and cost are approved."""

    def route(
        self,
        from_city: str,
        to_city: str,
        origin: tuple[float, float],
        destination: tuple[float, float],
        transport_mode: str,
        traveler_selected_minutes: int | None = None,
    ) -> IntercityLeg:
        return estimate_intercity_leg(
            from_city, to_city, origin, destination, transport_mode, traveler_selected_minutes,
        )


_default_provider: IntercityRouteProvider = CoordinateEstimateProvider()


def get_intercity_leg(
    from_city: str,
    to_city: str,
    origin: tuple[float, float],
    destination: tuple[float, float],
    transport_mode: str,
    traveler_selected_minutes: int | None = None,
) -> IntercityLeg:
    return _default_provider.route(
        from_city, to_city, origin, destination, transport_mode, traveler_selected_minutes,
    )
