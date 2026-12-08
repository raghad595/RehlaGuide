"""Deterministic, SQLite-grounded itinerary generation and replanning."""
from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from time import perf_counter
from types import SimpleNamespace
from typing import Iterable, Optional

from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from app.models import (
    ActiveItinerary, Attraction, CommunityPlace, ConversationSession,
    SavedCommunityTripPlace, SavedTripPlace, TravelerProfile,
)
from app.schemas import (
    BudgetBreakdown, BudgetLineItem, DayItinerary, ItineraryGenerateRequest,
    ItineraryProgressUpdate, ItineraryReplanRequest, ItineraryResponse,
    SavedTripPlaceResponse, ScheduledStop, TravelerCounts, TripCostInput,
)
from app.services import analytics_service
from app.services.routing_service import get_intercity_leg

PACE_MINUTES = {"relaxed": 330, "moderate": 450, "packed": 570}
COMMUNITY_ID_PREFIX = "OSM-"
COMMUNITY_VISIT_MINUTES = {"restaurant": 60, "cafe": 60, "beach": 120, "attraction": 60, "historic_site": 60}
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
PRICE_RE = re.compile(r"(?:EGP\s*)?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)


def _ensure_session(db: Session, session_id: str) -> None:
    if db.get(ConversationSession, session_id) is None:
        db.add(ConversationSession(session_id=session_id))
        db.flush()


def list_saved_places(db: Session, session_id: str) -> list[str]:
    verified_rows = db.exec(select(SavedTripPlace).where(SavedTripPlace.session_id == session_id)
                            .order_by(SavedTripPlace.created_at, SavedTripPlace.attraction_id)).all()
    community_rows = db.exec(select(SavedCommunityTripPlace).where(SavedCommunityTripPlace.session_id == session_id)
                             .order_by(SavedCommunityTripPlace.created_at, SavedCommunityTripPlace.place_id)).all()
    ordered = [(row.created_at, row.attraction_id) for row in verified_rows]
    ordered.extend((row.created_at, community_trip_id(row.place_id)) for row in community_rows)
    return [value for _, value in sorted(ordered, key=lambda item: (item[0], item[1]))]


def community_trip_id(place_id: str) -> str:
    """Encode OSM type/id without a slash so it is safe in API path segments."""
    osm_type, separator, osm_id = place_id.partition("/")
    return f"{COMMUNITY_ID_PREFIX}{osm_type.upper()}-{osm_id}" if separator else f"{COMMUNITY_ID_PREFIX}{place_id.upper()}"


def _community_place_id(trip_id: str) -> Optional[str]:
    if not trip_id.upper().startswith(COMMUNITY_ID_PREFIX):
        return None
    parts = trip_id[len(COMMUNITY_ID_PREFIX):].split("-", 1)
    if len(parts) != 2 or parts[0].lower() not in {"node", "way", "relation"} or not parts[1].isdigit():
        return None
    return f"{parts[0].lower()}/{parts[1]}"


def community_place_id_from_trip_id(trip_id: str) -> Optional[str]:
    return _community_place_id(trip_id)


def saved_place_records(db: Session, session_id: str) -> list:
    """Return saved verified and community places in the common scheduler shape."""
    ids = list_saved_places(db, session_id)
    verified_ids = [value for value in ids if not _community_place_id(value)]
    community_by_trip = {value: _community_place_id(value) for value in ids if _community_place_id(value)}
    records = []
    if verified_ids:
        records.extend(db.exec(
            select(Attraction).where(col(Attraction.attraction_id).in_(verified_ids))
            .options(selectinload(Attraction.opening_hours), selectinload(Attraction.ticket_prices))
        ).all())
    if community_by_trip:
        by_id = {
            row.place_id: row for row in db.exec(
                select(CommunityPlace).where(col(CommunityPlace.place_id).in_(list(community_by_trip.values())))
            ).all()
        }
        for trip_id, place_id in community_by_trip.items():
            place = by_id.get(place_id)
            if place is None:
                continue
            records.append(SimpleNamespace(
                attraction_id=trip_id, name_en=place.name, name_ar=place.name_ar or place.name,
                city=place.city, category=place.category,
                visit_duration_minutes=COMMUNITY_VISIT_MINUTES.get(place.category, 60),
                latitude=place.latitude, longitude=place.longitude, official_url=place.source_url,
                is_open=True, closure_reason=None, opening_hours=[], ticket_prices=[], is_community=True,
            ))
    by_id = {row.attraction_id: row for row in records}
    return [by_id[value] for value in ids if value in by_id]


def save_place(db: Session, session_id: str, attraction_id: str) -> SavedTripPlaceResponse:
    community_id = _community_place_id(attraction_id)
    if community_id:
        community = db.get(CommunityPlace, community_id)
        if community is None:
            raise ValueError(f"Community place '{community_id}' is not in the local catalog.")
        _ensure_session(db, session_id)
        row = db.get(SavedCommunityTripPlace, (session_id, community_id))
        if row is None:
            row = SavedCommunityTripPlace(session_id=session_id, place_id=community_id)
            db.add(row)
            db.commit()
            db.refresh(row)
        return SavedTripPlaceResponse(session_id=session_id, attraction_id=community_trip_id(community_id), created_at=row.created_at)
    attraction_id = attraction_id.upper()
    if db.get(Attraction, attraction_id) is None:
        raise ValueError(f"Attraction '{attraction_id}' is not in the verified catalog.")
    _ensure_session(db, session_id)
    row = db.get(SavedTripPlace, (session_id, attraction_id))
    if row is None:
        row = SavedTripPlace(session_id=session_id, attraction_id=attraction_id)
        db.add(row)
        db.commit()
        db.refresh(row)
    return SavedTripPlaceResponse(session_id=session_id, attraction_id=attraction_id, created_at=row.created_at)


def remove_place(db: Session, session_id: str, attraction_id: str) -> None:
    community_id = _community_place_id(attraction_id)
    if community_id:
        row = db.get(SavedCommunityTripPlace, (session_id, community_id))
        if row is not None:
            db.delete(row)
            db.commit()
        return
    row = db.get(SavedTripPlace, (session_id, attraction_id.upper()))
    if row is not None:
        db.delete(row)
        db.commit()


def _minutes(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    match = TIME_RE.search(value)
    if match:
        hour, minute = map(int, match.groups())
        if "pm" in value.lower() and hour < 12:
            hour += 12
        if "am" in value.lower() and hour == 12:
            hour = 0
        return hour * 60 + minute
    return None


def _day_matches(days: Iterable[str], day: date) -> bool:
    values = [str(value).strip().lower() for value in days]
    if not values:
        return False
    if any(value in {"every day", "daily", "all days"} for value in values):
        return True
    target = day.strftime("%A").lower()
    return any(value.startswith(target) or value.startswith(target[:3]) for value in values)


def _opening_row_matches(hours, day: date) -> bool:
    if hours.open_days_list:
        return _day_matches(hours.open_days_list, day)
    raw = (hours.opening_days_raw or "").strip().lower()
    if raw in {"every day", "daily", "all days"}:
        return True
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    indexes = [index for index, name in enumerate(names) if re.search(rf"\b{name}\b", raw)]
    current = day.weekday()
    if "-" in raw and len(indexes) >= 2:
        start, end = indexes[0], indexes[1]
        allowed = {start}
        while start != end:
            start = (start + 1) % 7
            allowed.add(start)
        return current in allowed
    return current in indexes


def _opening_window(attraction: Attraction, visit_date: date) -> tuple[list[tuple[int, int, Optional[int]]], bool]:
    matching = [hours for hours in attraction.opening_hours if _opening_row_matches(hours, visit_date)]
    windows: list[tuple[int, int, Optional[int]]] = []
    for hours in matching:
        if (hours.opening_hour_raw or "").strip().lower() == "closed":
            continue
        opens, closes = _minutes(hours.open_time_24h), _minutes(hours.close_time_24h)
        if opens is not None and closes is not None and closes > opens:
            windows.append((opens, closes, _minutes(hours.last_entry_24h)))
    if windows:
        return sorted(windows), False
    if matching and all((hours.opening_hour_raw or "").strip().lower() == "closed" for hours in matching):
        return [], False
    if not matching and any(hours.open_days_list for hours in attraction.opening_hours):
        return [], False
    # Missing machine-readable hours are surfaced as an assumption in the itinerary.
    return [(9 * 60, 17 * 60, None)], True


def _entry_ticket(attraction: Attraction):
    rows = list(attraction.ticket_prices)
    if not rows:
        return None
    add_on = re.compile(r"photo|camera|video|photography|donation", re.IGNORECASE)
    base_rows = [row for row in rows if not add_on.search(getattr(row, "ticket_type", "") or "")]
    return (base_rows or rows)[0]


def _amount(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    match = re.search(r"\bEGP\s*(\d[\d,]*(?:\.\d+)?)", text, re.IGNORECASE)
    if not match and "$" not in text:
        match = PRICE_RE.search(text)
    return float(match.group(1).replace(",", "")) if match else None


def _class_price(ticket, visitor_group: str, traveler_class: str) -> tuple[Optional[float], str]:
    if ticket is None:
        return None, "No verified entry ticket record"
    raw = ticket.price_for_locals_raw if visitor_group == "locals" else ticket.price_for_foreigners_raw
    raw = raw or ""
    child_raw = getattr(ticket, "children_ticket_price_raw", "") or ""
    lower = raw.casefold()
    child_lower = child_raw.casefold()
    if "included" in lower:
        return 0.0, raw
    if lower.strip() == "free":
        return 0.0, raw

    if traveler_class == "adult":
        labeled = re.search(r"\badult\s*:\s*(?:egp\s*)?(\d[\d,]*(?:\.\d+)?)", raw, re.IGNORECASE)
        value = float(labeled.group(1).replace(",", "")) if labeled else (
            getattr(ticket, "price_locals_egp" if visitor_group == "locals" else "price_foreigners_egp", None)
        )
        if "$" in raw and "egp" not in lower:
            value = None
        if value is None and raw.strip().casefold() == "free":
            value = 0.0
        if value is not None:
            return float(value), raw
        return None, raw or "Adult price not available in verified data"

    if traveler_class == "student":
        labeled = re.search(r"\bstudent\s*:\s*(?:egp\s*)?(\d[\d,]*(?:\.\d+)?)", raw, re.IGNORECASE)
        if labeled:
            return float(labeled.group(1).replace(",", "")), raw
        if re.search(r"egp\s*\d[\d,.]*\s+for\s+(?:adult\s+)?students?\b", raw, re.IGNORECASE):
            return _amount(raw), raw
        return None, raw or "Student price not available in verified data"

    if traveler_class == "senior":
        labeled = re.search(r"\bsenior(?:\s*\([^)]*\))?\s*:\s*(?:egp\s*)?(\d[\d,]*(?:\.\d+)?)", raw, re.IGNORECASE)
        if labeled:
            return float(labeled.group(1).replace(",", "")), raw
        if re.search(r"egp\s*\d[\d,.]*\s+for\s+(?:adult\s+)?(?:students?\s+and\s+)?seniors?\b", raw, re.IGNORECASE):
            return _amount(raw), raw
        free_cases = (getattr(ticket, "free_entry_cases", "") or "").casefold()
        if visitor_group == "locals" and re.search(r"egyptians?\s+(?:aged\s*)?60\+|locals?\s+(?:aged\s*)?60\+", free_cases):
            return 0.0, getattr(ticket, "free_entry_cases", "")
        return None, raw or "Senior price not available in verified data"

    if traveler_class == "child_under_6":
        free_case = (getattr(ticket, "free_entry_cases", "") or "").casefold()
        if "included" in child_lower or child_lower.strip() == "free":
            return 0.0, child_raw
        if "free" in child_lower and re.search(r"under\s*0?\s*(?:6|7)|under\s*age\s*(?:6|7)", child_lower):
            return 0.0, child_raw
        if "children <6" in free_case or "children under 6" in free_case:
            return 0.0, getattr(ticket, "free_entry_cases", "")
        return None, child_raw or "Child price for under-6 visitors not available in verified data"

    if traveler_class == "child_6_12":
        if "included" in child_lower or child_lower.strip() == "free":
            return 0.0, child_raw
        if "free" in child_lower and re.search(r"under\s*(?:12|13)|ages?\s*6\s*(?:-|to)\s*12", child_lower):
            return 0.0, child_raw
        if "under 6" in child_lower or "under6" in child_lower or "under 7" in child_lower or "under7" in child_lower:
            return None, child_raw
        discount = re.search(r"(\d+(?:\.\d+)?)\s*%", child_lower)
        if discount:
            adult, _ = _class_price(ticket, visitor_group, "adult")
            fraction = float(discount.group(1)) / 100
            return (adult * fraction, child_raw) if adult is not None else (None, child_raw)
        if "half" in child_lower:
            adult, _ = _class_price(ticket, visitor_group, "adult")
            return (adult * 0.5, child_raw) if adult is not None else (None, child_raw)
        value = _amount(child_raw)
        if value is not None:
            return value, child_raw
        return None, child_raw or "Child price for ages 6–12 not available in verified data"

    raise ValueError(f"Unknown traveler ticket class: {traveler_class}")


def _ticket_cost_for_group(
    attraction: Attraction, visitor_group: str, counts: TravelerCounts,
) -> tuple[float, bool, list[str], str]:
    ticket = _entry_ticket(attraction)
    classes = [
        ("adult", counts.adults),
        ("child_under_6", counts.children_under_6),
        ("child_6_12", counts.children_6_12),
        ("student", counts.students),
        ("senior", counts.seniors),
    ]
    total = 0.0
    complete = True
    missing: list[str] = []
    labels: list[str] = []
    for traveler_class, count in classes:
        if not count:
            continue
        amount, label = _class_price(ticket, visitor_group, traveler_class)
        labels.append(f"{traveler_class.replace('_', ' ')} × {count}: {label}")
        if amount is None:
            complete = False
            missing.append(traveler_class)
        else:
            total += amount * count
    return total, complete, missing, "; ".join(labels) or "No travelers specified"


def _ticket_cost(attraction: Attraction, visitor_group: str) -> tuple[Optional[float], str]:
    """Backward-compatible adult-rate helper used by older callers and tests."""
    amount, _ = _class_price(_entry_ticket(attraction), visitor_group, "adult")
    return amount, ("Price not available in verified data" if amount is None else str(amount))


def _travel_minutes(left: Attraction, right: Attraction) -> int:
    lat1, lat2 = math.radians(left.latitude), math.radians(right.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(right.longitude - left.longitude)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    distance_km = 6371 * 2 * math.asin(min(1.0, math.sqrt(a)))
    # Straight-line distance is inflated for roads, then divided by an urban average speed.
    return 0 if distance_km < 0.1 else max(10, math.ceil(distance_km * 1.35 / 25 * 60))


def _planned_visit_duration(attraction: Attraction, pace_capacity: int) -> int:
    """Interpret the catalog's 1440-minute value as an all-day destination marker.

    It does not mean a traveler should spend 24 continuous hours at a resort city
    or oasis. Reserve the selected pace's day capacity and explain this estimate.
    """
    if attraction.visit_duration_minutes >= 1440:
        return pace_capacity
    return max(15, attraction.visit_duration_minutes)


def _sort_nearest(attractions: list[Attraction]) -> list[Attraction]:
    """Greedy geographic clustering/order; avoids repeatedly crossing the city."""
    remaining = list(attractions)
    ordered: list[Attraction] = []
    if not remaining:
        return ordered
    current = min(remaining, key=lambda item: (item.latitude, item.longitude))
    ordered.append(current)
    remaining.remove(current)
    while remaining:
        current = min(remaining, key=lambda item: _travel_minutes(ordered[-1], item))
        ordered.append(current)
        remaining.remove(current)
    return ordered


def _select_day_candidate(
    candidates: list[Attraction], current: time, last: Optional[Attraction], visit_date: date,
    active_minutes: int, capacity: int,
) -> Optional[tuple[Attraction, int, int, int, bool]]:
    feasible = []
    for attraction in candidates:
        duration = _planned_visit_duration(attraction, capacity)
        transit = _travel_minutes(last, attraction) if last else 0
        if active_minutes + transit + duration > capacity:
            continue
        arrival = current.hour * 60 + current.minute + transit
        windows, assumed = _opening_window(attraction, visit_date)
        for opens, closes, last_entry in windows:
            start = max(arrival, opens)
            if start + duration > closes or (last_entry is not None and start > last_entry):
                continue
            wait = start - arrival
            feasible.append((transit + wait, attraction, start, start + duration, transit, assumed))
    if not feasible:
        return None
    _, attraction, start, end, transit, assumed = min(feasible, key=lambda item: (item[0], item[1].attraction_id))
    return attraction, start, end, transit, assumed


def _city_centroid(attractions: list[Attraction]) -> tuple[float, float]:
    return (
        sum(item.latitude for item in attractions) / len(attractions),
        sum(item.longitude for item in attractions) / len(attractions),
    )


def _order_city_groups(
    attractions: list[Attraction], start_city: str,
) -> list[tuple[str, list[Attraction]]]:
    grouped: dict[str, list[Attraction]] = {}
    for attraction in attractions:
        grouped.setdefault(attraction.city, []).append(attraction)
    groups = [(city, _sort_nearest(places)) for city, places in grouped.items()]
    if not groups:
        return []
    first = next((group for group in groups if group[0].casefold() == start_city.casefold()), groups[0])
    ordered = [first]
    remaining = [group for group in groups if group is not first]
    while remaining:
        last_center = _city_centroid(ordered[-1][1])
        next_group = min(
            remaining,
            key=lambda group: _travel_minutes(
                type("CityPoint", (), {"latitude": last_center[0], "longitude": last_center[1]})(),
                type("CityPoint", (), {
                    "latitude": _city_centroid(group[1])[0],
                    "longitude": _city_centroid(group[1])[1],
                })(),
            ),
        )
        ordered.append(next_group)
        remaining.remove(next_group)
    return ordered


def _build_itinerary(
    db: Session,
    request: ItineraryGenerateRequest,
    extra_notes: Optional[list[str]] = None,
    *,
    use_saved_if_empty: bool = True,
    initial_location: Optional[tuple[float, float]] = None,
) -> ItineraryResponse:
    requested_ids = list(dict.fromkeys(value.upper() for value in request.attraction_ids))
    if not requested_ids and use_saved_if_empty:
        requested_ids = list_saved_places(db, request.session_id)
    verified_ids = [value for value in requested_ids if not _community_place_id(value)]
    community_ids = {value: _community_place_id(value) for value in requested_ids if _community_place_id(value)}
    stmt = (select(Attraction).where(col(Attraction.attraction_id).in_(verified_ids))
            .options(selectinload(Attraction.opening_hours), selectinload(Attraction.ticket_prices)))
    found = {row.attraction_id: row for row in db.exec(stmt).all()} if verified_ids else {}
    community_found = {}
    if community_ids:
        rows = db.exec(select(CommunityPlace).where(col(CommunityPlace.place_id).in_(list(community_ids.values())))).all()
        by_osm_id = {row.place_id: row for row in rows}
        for trip_id, place_id in community_ids.items():
            community = by_osm_id.get(place_id)
            if community is None:
                continue
            community_found[trip_id] = SimpleNamespace(
                attraction_id=trip_id, name_en=community.name, name_ar=community.name_ar or community.name,
                city=community.city, category=community.category,
                visit_duration_minutes=COMMUNITY_VISIT_MINUTES.get(community.category, 60),
                latitude=community.latitude, longitude=community.longitude, official_url=community.source_url,
                is_open=True, closure_reason=None, opening_hours=[], ticket_prices=[], is_community=True,
            )
    notes = list(extra_notes or [])
    valid: list[Attraction] = []
    pace_capacity = PACE_MINUTES[request.pace]
    for attraction_id in requested_ids:
        place = community_found.get(attraction_id) or found.get(attraction_id)
        if place is None:
            notes.append(f"{attraction_id} was skipped because it is not in a local place catalog.")
        elif not place.is_open:
            notes.append(f"{place.name_en} was skipped because it is marked closed: {place.closure_reason or 'closure status'}.")
        elif not request.include_all_cities and place.city.casefold() != request.destination_city.casefold():
            notes.append(f"{place.name_en} was skipped because it is in {place.city}, not {request.destination_city}.")
        elif _planned_visit_duration(place, pace_capacity) > pace_capacity:
            notes.append(
                f"{place.name_en} was not scheduled because its {place.visit_duration_minutes}-minute visit "
                f"exceeds the selected {request.pace} daily limit of {pace_capacity} minutes. "
                "Choose a faster pace or a shorter visit duration."
            )
        else:
            valid.append(place)
            if getattr(place, "is_community", False):
                notes.append(
                    f"{place.name_en} is a community-listed place, not independently verified. "
                    f"Its {COMMUNITY_VISIT_MINUTES.get(place.category, 60)}-minute visit duration is an estimate; "
                    "confirm opening hours and any fees before visiting."
                )
            if place.visit_duration_minutes >= 1440:
                notes.append(
                    f"{place.name_en} is cataloged as an all-day destination. The plan reserves "
                    f"{pace_capacity} minutes for it at the selected {request.pace} pace; choose "
                    "specific activities and verify their individual durations before travel."
                )
    city_groups = _order_city_groups(valid, request.destination_city) if request.include_all_cities else (
        [(request.destination_city, _sort_nearest(valid))] if valid else []
    )
    planned_city_sequence: list[str] = []
    days: list[DayItinerary] = []
    intercity_legs = []
    traveler_counts = request.traveler_counts or TravelerCounts(adults=request.travelers)
    ticket_estimate_complete = True
    ticket_total = 0.0
    has_scheduled_places = False
    has_community_stops = False
    missing_ticket_categories: list[str] = []
    trip_cost_by_category = {cost.category: cost for cost in request.trip_costs}
    additional_total = sum(cost.amount_egp for cost in request.trip_costs)
    limit_hit = False
    city_index = 0
    previous_city: Optional[str] = None
    previous_center: Optional[tuple[float, float]] = None
    active_route = None
    remaining_route_minutes = 0
    route_segment_number = 0

    for day_number in range(1, request.trip_days + 1):
        day_date = request.start_date + timedelta(days=day_number - 1)
        cursor = request.start_time
        last_place: Optional[Attraction] = (
            SimpleNamespace(latitude=initial_location[0], longitude=initial_location[1])
            if day_number == 1 and initial_location else None
        )
        active = 0
        stops: list[ScheduledStop] = []
        day_budget = 0.0
        day_has_cost = False
        day_assumptions = False
        day_leg = None
        while city_index < len(city_groups) and not city_groups[city_index][1]:
            city_index += 1
        while city_index < len(city_groups):
            current_city, pending = city_groups[city_index]
            current_center = _city_centroid(pending)
            if active_route is None and previous_city is not None and previous_city != current_city:
                candidate_route = get_intercity_leg(
                    previous_city, current_city, previous_center, current_center,
                    request.intercity_transport_mode, request.traveler_selected_minutes,
                )
                route_segment_count = math.ceil(candidate_route.travel_minutes / pace_capacity)
                final_segment_minutes = candidate_route.travel_minutes - pace_capacity * (route_segment_count - 1)
                shortest_visit_minutes = min(_planned_visit_duration(place, pace_capacity) for place in pending)
                minimum_days_to_visit = route_segment_count + int(
                    final_segment_minutes + shortest_visit_minutes > pace_capacity
                )
                days_remaining = request.trip_days - day_number + 1
                if days_remaining < minimum_days_to_visit:
                    notes.append(
                        f"{current_city} was left out of the scheduled route: its estimated "
                        f"{candidate_route.travel_minutes // 60}h {candidate_route.travel_minutes % 60}m "
                        f"transfer needs {route_segment_count} travel day(s) and there is not enough time "
                        f"for a visit afterward; only {days_remaining} trip day(s) remain."
                    )
                    city_index += 1
                    continue
                active_route = candidate_route
                route_segment_count = math.ceil(active_route.travel_minutes / pace_capacity)
                active_route = active_route.model_copy(update={
                    "total_travel_minutes": active_route.travel_minutes,
                    "segment_count": route_segment_count,
                })
                intercity_legs.append(active_route)
                remaining_route_minutes = active_route.travel_minutes
                route_segment_number = 0
            if not planned_city_sequence or planned_city_sequence[-1] != current_city:
                planned_city_sequence.append(current_city)
            if active_route is not None:
                route_segment_number += 1
                active = min(remaining_route_minutes, pace_capacity)
                remaining_route_minutes -= active
                segment_count = active_route.segment_count
                segment_note = active_route.note
                if segment_count > 1:
                    segment_note += " A multi-day transfer is assumed, with an overnight rest between travel days."
                day_leg = active_route.model_copy(update={
                    "travel_minutes": active,
                    "total_travel_minutes": active_route.travel_minutes,
                    "segment_number": route_segment_number,
                    "segment_count": segment_count,
                    "note": segment_note,
                })
                arrival_minutes = request.start_time.hour * 60 + request.start_time.minute + active
                arrival_minutes = min(arrival_minutes, 23 * 60 + 59)
                cursor = time(arrival_minutes // 60, arrival_minutes % 60)
                if remaining_route_minutes == 0:
                    previous_city = current_city
                    previous_center = current_center
            else:
                previous_city = current_city
                previous_center = current_center
            city_label = current_city
            break
        else:
            current_city, pending = previous_city or request.destination_city, []
            city_label = current_city

        while pending and active <= pace_capacity and remaining_route_minutes == 0:
            picked = _select_day_candidate(pending, cursor, last_place, day_date, active, pace_capacity)
            if picked is None:
                break
            place, start, end, transit, assumed = picked
            has_scheduled_places = True
            is_community = getattr(place, "is_community", False)
            cost, ticket_complete, missing_classes, price_label = _ticket_cost_for_group(
                place, request.visitor_group, traveler_counts,
            )
            if is_community and place.category in {"restaurant", "cafe"}:
                cost, ticket_complete, missing_classes = 0.0, True, []
                price_label = "Meal costs are not included; add a traveler estimate if needed"
            elif is_community:
                price_label = "Community listing has no verified ticket or entry-fee price"
            if not ticket_complete:
                ticket_estimate_complete = False
                missing_ticket_categories.extend(
                    f"{traveler_class.replace('_', ' ')} admission at {place.name_en}"
                    for traveler_class in missing_classes
                )
            day_budget += cost
            day_has_cost = True
            if request.budget_limit_egp is not None and ticket_total + day_budget + additional_total > request.budget_limit_egp:
                # Keep the visit: surface the exceeded limit and let the traveler choose.
                limit_hit = True
            open_label = (
                "Community hours unavailable; assumed 09:00–17:00; verify before travel"
                if is_community else
                "Assumed 09:00–17:00; verify before travel" if assumed else
                "Verified catalog hours"
            )
            has_community_stops = has_community_stops or is_community
            stops.append(ScheduledStop(
                stop_order=len(stops) + 1, attraction_id=place.attraction_id,
                name_en=place.name_en, name_ar=place.name_ar, category=place.category,
                latitude=place.latitude, longitude=place.longitude,
                start_time=f"{start // 60:02d}:{start % 60:02d}",
                end_time=f"{end // 60:02d}:{end % 60:02d}",
                visit_duration_minutes=end - start,
                transit_from_prev_minutes=transit, applicable_opening_hours=open_label,
                applicable_ticket_price=price_label,
                ticket_estimate_complete=ticket_complete,
                missing_ticket_classes=missing_classes,
                selection_reason=(
                    "مكان محفوظ، جرى ترتيبه حسب القرب الجغرافي ومواعيد الزيارة المتاحة."
                    if request.language == "ar" else
                    "Saved place, scheduled by geographic proximity and available opening window."
                ),
                source_url=(place.opening_hours[0].source_url if place.opening_hours else place.official_url),
                last_verified_at=(place.opening_hours[0].last_verified_at if place.opening_hours else None),
                estimated_cost_egp=cost,
                source_type="community" if is_community else "verified_catalog",
                map_url=(
                    f"https://www.google.com/maps/dir/?api=1&origin={last_place.latitude}%2C{last_place.longitude}"
                    f"&destination={place.latitude}%2C{place.longitude}&travelmode=driving"
                    if last_place else
                    f"https://www.google.com/maps/search/?api=1&query={place.latitude}%2C{place.longitude}"
                ),
            ))
            day_assumptions = day_assumptions or assumed
            active += transit + (end - start)
            cursor = time(end // 60, end % 60)
            last_place = place
            pending.remove(place)
        ticket_total += day_budget
        day_notes = []
        if not stops and day_leg is None:
            day_notes.append("No additional saved places for this destination were available to schedule on this day.")
        if day_assumptions:
            day_notes.append("Some places had no machine-readable verified hours; a 09:00–17:00 window was assumed.")
        if limit_hit:
            day_notes.append("Estimated ticket costs exceed the entered budget limit.")
        days.append(DayItinerary(
            day_number=day_number,
            day_title=(
                f"اليوم {day_number} · {day_date.isoformat()}"
                if request.language == "ar" else f"Day {day_number} · {day_date.isoformat()}"
            ),
            city_or_zone=city_label,
            total_active_minutes=active,
            stops=stops,
            unscheduled_notes=" ".join(day_notes) if day_notes else None,
            estimated_budget_egp=round(day_budget, 2) if day_has_cost else None,
            intercity_leg=day_leg,
        ))
        if city_index < len(city_groups) and not city_groups[city_index][1]:
            city_index += 1
        if remaining_route_minutes == 0:
            active_route = None

    unscheduled = [place for _, group in city_groups for place in group]
    for place in unscheduled:
        scheduled_dates = [request.start_date + timedelta(days=offset) for offset in range(request.trip_days)]
        closed_all_days = True
        for visit_date in scheduled_dates:
            windows, assumed_hours = _opening_window(place, visit_date)
            if windows or assumed_hours:
                closed_all_days = False
                break
        if closed_all_days:
            notes.append(f"{place.name_en} was not scheduled because verified hours show it is closed on the selected dates.")
        else:
            notes.append(f"{place.name_en} could not fit into the selected days and opening windows.")
    if active_route is not None and remaining_route_minutes > 0:
        notes.append(
            f"The {active_route.from_city} to {active_route.to_city} transfer needs "
            f"{math.ceil(remaining_route_minutes / pace_capacity)} more travel day(s); "
            "the selected trip ends before arrival."
        )
    if limit_hit and not any("budget limit" in note.lower() for note in notes):
        notes.append("Estimated known trip costs exceed the entered budget limit; missing prices may make this total partial.")
    if missing_ticket_categories:
        notes.append("Ticket estimate is partial; missing verified prices for: " + ", ".join(dict.fromkeys(missing_ticket_categories)) + ".")
    if not requested_ids:
        notes.append("No places were selected. Save attractions to your trip list or choose places before generating.")

    missing_categories = list(dict.fromkeys(missing_ticket_categories))
    missing_categories.extend(category for category in ("transport", "meals", "lodging")
                              if category not in trip_cost_by_category)
    total_complete = ticket_estimate_complete and all(
        category in trip_cost_by_category for category in ("transport", "meals", "lodging")
    )
    line_items = []
    if has_scheduled_places:
        line_items.append(BudgetLineItem(
            category="attraction tickets", amount_egp=round(ticket_total, 2),
            source_type="community_unverified" if has_community_stops else "verified_catalog",
            note=("Includes community places with unknown entry fees; one or more ticket prices are missing."
                  if has_community_stops and not ticket_estimate_complete else
                  "Includes community places; entry fees are not independently verified."
                  if has_community_stops else
                  "Partial: one or more traveler-class prices are missing."
                  if not ticket_estimate_complete else "Ticket prices from the verified attraction catalog."),
        ))
    for cost_input in request.trip_costs:
        line_items.append(BudgetLineItem(
            category=cost_input.category, amount_egp=cost_input.amount_egp,
            source_type="traveler_input", source_url=cost_input.source_url,
            note=cost_input.note or "Traveler-provided trip-cost estimate.",
        ))
    budget_breakdown = BudgetBreakdown(
        attraction_tickets_egp=round(ticket_total, 2) if has_scheduled_places else None,
        transport_egp=trip_cost_by_category["transport"].amount_egp if "transport" in trip_cost_by_category else None,
        meals_egp=trip_cost_by_category["meals"].amount_egp if "meals" in trip_cost_by_category else None,
        lodging_egp=trip_cost_by_category["lodging"].amount_egp if "lodging" in trip_cost_by_category else None,
        estimated_total_egp=round(ticket_total + additional_total, 2)
        if has_scheduled_places or request.trip_costs else None,
        total_complete=total_complete,
        missing_categories=missing_categories,
        line_items=line_items,
    )

    response = ItineraryResponse(
        itinerary_id=uuid.uuid4().hex,
        destination_city=request.destination_city,
        language=request.language,
        pace=request.pace,
        start_date=request.start_date,
        start_time=request.start_time,
        trip_days=request.trip_days,
        visitor_group=request.visitor_group,
        assumptions_made=[
            "Within-city travel time is a road-adjusted coordinate estimate, not live traffic or a booked route.",
            *(["Intercity durations are generalized coordinate estimates for the selected mode, not live routes, schedules, or fares."]
              if intercity_legs else []),
            *(["Long intercity transfers are split across days and assume overnight rest; accommodation is not selected or priced."]
              if any(leg.segment_count > 1 for leg in intercity_legs) else []),
            *(["Traveler-selected intercity durations are entered by the traveler and are not independently verified."]
              if any(leg.transport_mode == "traveler_selected" for leg in intercity_legs) else []),
            "Admission estimates use the selected traveler counts and the first base-entry ticket record available per attraction.",
            "Transport, meals, and lodging amounts are included only when entered by the traveler; those amounts are not verified by RehlaGuide.",
        ],
        days=days,
        overflow_suggestions=notes,
        estimated_budget_egp=budget_breakdown.estimated_total_egp,
        budget_estimate_complete=budget_breakdown.total_complete,
        budget_breakdown=budget_breakdown,
        budget_limit_egp=request.budget_limit_egp,
        traveler_counts=traveler_counts,
        trip_costs=request.trip_costs,
        route_method=(
            "Coordinate-based intercity estimates; no live route, timetable, or booking provider"
            if request.include_all_cities else
            "road-adjusted coordinate estimate; no live traffic provider"
        ),
        city_sequence=planned_city_sequence,
        intercity_transport_mode=request.intercity_transport_mode,
        traveler_selected_minutes=request.traveler_selected_minutes,
        intercity_legs=intercity_legs,
        includes_multiple_cities=request.include_all_cities and len(city_groups) > 1,
        include_all_cities=request.include_all_cities,
    )
    return response


def _store(
    db: Session, request: ItineraryGenerateRequest, response: ItineraryResponse,
    event_type: str = "itinerary_plan", persist_attraction_ids: Optional[list[str]] = None,
    latency_ms: int = 0,
) -> ItineraryResponse:
    _ensure_session(db, request.session_id)
    conversation = db.get(ConversationSession, request.session_id)
    if conversation is not None:
        conversation.preferred_language = request.language
        conversation.updated_at = datetime.now(timezone.utc)
    profile = db.get(TravelerProfile, request.session_id)
    if profile is None:
        profile = TravelerProfile(session_id=request.session_id)
    profile.preferred_language = request.language
    profile.destination = request.destination_city
    profile.trip_days = request.trip_days
    profile.travelers = request.travelers
    profile.pace = request.pace
    profile.updated_at = datetime.now(timezone.utc)
    db.add(profile)
    row = db.get(ActiveItinerary, request.session_id)
    values = dict(
        session_id=request.session_id, itinerary_id=response.itinerary_id,
        destination_city=request.destination_city, trip_days=request.trip_days,
        start_date=request.start_date, start_time=request.start_time.strftime("%H:%M"),
        pace=request.pace, visitor_group=request.visitor_group, language=request.language,
        travelers=request.travelers,
        budget_limit_egp=request.budget_limit_egp,
        attraction_ids_json=list(dict.fromkeys(value.upper() for value in (
            persist_attraction_ids if persist_attraction_ids is not None else request.attraction_ids
        ))),
        itinerary_json=response.model_dump(mode="json"), updated_at=datetime.now(timezone.utc),
    )
    if row is None:
        row = ActiveItinerary(**values)
    else:
        for key, value in values.items():
            setattr(row, key, value)
    db.add(row)
    db.commit()
    analytics_service.log_event(
        session_id=request.session_id, event_type=event_type, language=response.language,
        city=request.destination_city,
        attraction_ids=[stop.attraction_id for day in response.days for stop in day.stops],
        latency_ms=latency_ms,
    )
    return response


def generate(db: Session, request: ItineraryGenerateRequest) -> ItineraryResponse:
    started = perf_counter()
    if not request.attraction_ids:
        request = request.model_copy(update={"attraction_ids": list_saved_places(db, request.session_id)})
    response = _build_itinerary(db, request)
    return _store(db, request, response, latency_ms=round((perf_counter() - started) * 1000))


def get_active(db: Session, session_id: str) -> Optional[ItineraryResponse]:
    row = db.get(ActiveItinerary, session_id)
    return ItineraryResponse.model_validate(row.itinerary_json) if row else None


def replan(db: Session, session_id: str, changes: ItineraryReplanRequest) -> ItineraryResponse:
    started = perf_counter()
    row = db.get(ActiveItinerary, session_id)
    if row is None:
        raise ValueError("There is no active itinerary to replan. Generate one first.")
    old = ItineraryResponse.model_validate(row.itinerary_json or {})
    completed_by_id = {stop.attraction_id: stop for stop in old.completed_stops}
    for day in old.days:
        for stop in day.stops:
            if stop.completed:
                completed_by_id[stop.attraction_id] = stop
    completed_ids = set(old.completed_attraction_ids) | set(completed_by_id)
    all_ids = list(row.attraction_ids_json or [])
    excluded = {item.upper() for item in changes.exclude_attraction_ids}
    blocked_completed = excluded & completed_ids
    ids = [value for value in all_ids if value not in excluded and value not in completed_ids]
    ids.extend(item.upper() for item in changes.include_attraction_ids
               if item.upper() not in ids and item.upper() not in completed_ids)
    # Completed visits remain part of the trip record, even if a user tries to remove them.
    all_ids = list(dict.fromkeys([*completed_ids, *ids]))
    today = date.today()
    replan_date = changes.replan_from_date or max(row.start_date, today)
    trip_end = row.start_date + timedelta(days=row.trip_days - 1)
    if replan_date < row.start_date:
        raise ValueError("Replanning cannot start before the itinerary's first day.")
    if replan_date > trip_end:
        raise ValueError("Replanning date is after the itinerary ends.")
    remaining_days = (trip_end - replan_date).days + 1
    all_counts = old.traveler_counts or TravelerCounts(adults=row.travelers)
    costs = old.trip_costs
    current_location = None
    if changes.current_latitude is not None:
        current_location = (changes.current_latitude, changes.current_longitude)
    elif completed_by_id:
        last_completed = max(completed_by_id.values(), key=lambda item: item.completed_at or datetime.min.replace(tzinfo=timezone.utc))
        current_location = (last_completed.latitude, last_completed.longitude)
    stored_plan = row.itinerary_json or {}
    request = ItineraryGenerateRequest(
        session_id=session_id, destination_city=row.destination_city, trip_days=remaining_days,
        start_date=replan_date, start_time=changes.replan_from_time or time.fromisoformat(row.start_time), pace=row.pace,
        visitor_group=row.visitor_group, language=row.language, travelers=row.travelers, attraction_ids=ids,
        budget_limit_egp=row.budget_limit_egp,
        include_all_cities=bool(stored_plan.get("include_all_cities", False)),
        intercity_transport_mode=stored_plan.get("intercity_transport_mode", "road"),
        traveler_selected_minutes=stored_plan.get("traveler_selected_minutes"),
        traveler_counts=all_counts, trip_costs=costs,
    )
    notes = [f"Replanned: {changes.reason.strip()}" if changes.reason else "Schedule recalculated against current attraction status and opening hours."]
    if blocked_completed:
        notes.append("Completed places were kept in the trip history and cannot be removed by replanning.")
    response = _build_itinerary(db, request, notes, use_saved_if_empty=False, initial_location=current_location)
    completed_stops = list(completed_by_id.values())
    completed_cost = sum(stop.estimated_cost_egp or 0 for stop in completed_stops)
    current_ticket = response.budget_breakdown.attraction_tickets_egp or 0
    if completed_stops:
        completed_missing = [
            f"{traveler_class.replace('_', ' ')} admission at {stop.name_en}"
            for stop in completed_stops for traveler_class in stop.missing_ticket_classes
        ]
        response.completed_stops = completed_stops
        response.completed_attraction_ids = sorted(completed_ids)
        response.budget_breakdown.attraction_tickets_egp = round(current_ticket + completed_cost, 2)
        response.budget_breakdown.estimated_total_egp = round(
            (response.budget_breakdown.estimated_total_egp or 0) + completed_cost, 2
        )
        response.estimated_budget_egp = response.budget_breakdown.estimated_total_egp
        response.budget_estimate_complete = response.budget_breakdown.total_complete and all(
            stop.ticket_estimate_complete for stop in completed_stops
        )
        if completed_missing:
            response.budget_breakdown.missing_categories = list(dict.fromkeys(
                [*response.budget_breakdown.missing_categories, *completed_missing]
            ))
        for line in response.budget_breakdown.line_items:
            if line.category == "attraction tickets":
                line.amount_egp = response.budget_breakdown.attraction_tickets_egp
                if completed_missing:
                    line.note = "Partial: one or more traveler-class prices are missing, including completed visits."
        response.budget_breakdown.total_complete = response.budget_estimate_complete
        if (row.budget_limit_egp is not None and response.estimated_budget_egp is not None
                and response.estimated_budget_egp > row.budget_limit_egp):
            response.overflow_suggestions.append(
                "Known completed and remaining trip costs exceed the entered budget limit; missing prices may make this total partial."
            )
    return _store(
        db, request, response, event_type="itinerary_replan", persist_attraction_ids=all_ids,
        latency_ms=round((perf_counter() - started) * 1000),
    )


def update_progress(db: Session, session_id: str, update: ItineraryProgressUpdate) -> ItineraryResponse:
    row = db.get(ActiveItinerary, session_id)
    if row is None:
        raise ValueError("There is no active itinerary to update.")
    response = ItineraryResponse.model_validate(row.itinerary_json or {})
    stops = {stop.attraction_id: stop for day in response.days for stop in day.stops}
    stops.update({stop.attraction_id: stop for stop in response.completed_stops})
    requested = {value.upper() for value in update.completed_attraction_ids}
    unknown = requested - set(stops)
    if unknown:
        raise ValueError("Progress can only be updated for places in the active itinerary: " + ", ".join(sorted(unknown)))
    now = datetime.now(timezone.utc)
    for attraction_id, stop in stops.items():
        stop.completed = attraction_id in requested
        stop.completed_at = (stop.completed_at or now) if stop.completed else None
    response.completed_attraction_ids = sorted(requested)
    response.completed_stops = [stops[item] for item in sorted(requested)]
    row.itinerary_json = response.model_dump(mode="json")
    row.updated_at = now
    db.add(row)
    db.commit()
    return response
