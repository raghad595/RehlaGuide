"""Deterministic, SQLite-grounded itinerary generation and replanning."""
from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from app.models import ActiveItinerary, Attraction, ConversationSession, SavedTripPlace, TravelerProfile
from app.schemas import (
    DayItinerary, ItineraryGenerateRequest, ItineraryReplanRequest,
    ItineraryResponse, SavedTripPlaceResponse, ScheduledStop,
)
from app.services import analytics_service

PACE_MINUTES = {"relaxed": 330, "moderate": 450, "packed": 570}
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")
PRICE_RE = re.compile(r"(?:EGP\s*)?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)


def _ensure_session(db: Session, session_id: str) -> None:
    if db.get(ConversationSession, session_id) is None:
        db.add(ConversationSession(session_id=session_id))
        db.flush()


def list_saved_places(db: Session, session_id: str) -> list[str]:
    rows = db.exec(select(SavedTripPlace).where(SavedTripPlace.session_id == session_id)
                   .order_by(SavedTripPlace.created_at, SavedTripPlace.attraction_id)).all()
    return [row.attraction_id for row in rows]


def save_place(db: Session, session_id: str, attraction_id: str) -> SavedTripPlaceResponse:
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


def _ticket_cost(attraction: Attraction, visitor_group: str) -> tuple[Optional[float], str]:
    for ticket in attraction.ticket_prices:
        raw = ticket.price_for_locals_raw if visitor_group == "locals" else ticket.price_for_foreigners_raw
        normalized = ticket.price_locals_egp if visitor_group == "locals" else ticket.price_foreigners_egp
        if normalized is not None:
            return float(normalized), raw
        if raw and "included" in raw.lower():
            return 0.0, raw
        if raw:
            match = PRICE_RE.search(raw)
            if match:
                return float(match.group(1).replace(",", "")), raw
    return None, "Price not available in verified data"


def _travel_minutes(left: Attraction, right: Attraction) -> int:
    lat1, lat2 = math.radians(left.latitude), math.radians(right.latitude)
    dlat = lat2 - lat1
    dlon = math.radians(right.longitude - left.longitude)
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    distance_km = 6371 * 2 * math.asin(min(1.0, math.sqrt(a)))
    # Straight-line distance is inflated for roads, then divided by an urban average speed.
    return 0 if distance_km < 0.1 else max(10, math.ceil(distance_km * 1.35 / 25 * 60))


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
        duration = max(15, attraction.visit_duration_minutes)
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


def _build_itinerary(db: Session, request: ItineraryGenerateRequest, extra_notes: Optional[list[str]] = None) -> ItineraryResponse:
    requested_ids = list(dict.fromkeys(value.upper() for value in request.attraction_ids))
    if not requested_ids:
        requested_ids = list_saved_places(db, request.session_id)
    stmt = (select(Attraction).where(col(Attraction.attraction_id).in_(requested_ids))
            .options(selectinload(Attraction.opening_hours), selectinload(Attraction.ticket_prices)))
    found = {row.attraction_id: row for row in db.exec(stmt).all()}
    notes = list(extra_notes or [])
    valid: list[Attraction] = []
    for attraction_id in requested_ids:
        place = found.get(attraction_id)
        if place is None:
            notes.append(f"{attraction_id} was skipped because it is not in the verified catalog.")
        elif not place.is_open:
            notes.append(f"{place.name_en} was skipped because it is marked closed: {place.closure_reason or 'closure status'}.")
        elif place.city.casefold() != request.destination_city.casefold():
            notes.append(f"{place.name_en} was skipped because it is in {place.city}, not {request.destination_city}.")
        else:
            valid.append(place)
    pending = _sort_nearest(valid)
    days: list[DayItinerary] = []
    estimate_complete = True
    total_budget = 0.0
    has_budget_amount = False
    limit_hit = False
    pace_capacity = PACE_MINUTES[request.pace]

    for day_number in range(1, request.trip_days + 1):
        day_date = request.start_date + timedelta(days=day_number - 1)
        cursor = request.start_time
        last_place: Optional[Attraction] = None
        active = 0
        stops: list[ScheduledStop] = []
        day_budget = 0.0
        day_has_cost = False
        day_assumptions = False
        while pending:
            picked = _select_day_candidate(pending, cursor, last_place, day_date, active, pace_capacity)
            if picked is None:
                break
            place, start, end, transit, assumed = picked
            cost, price_label = _ticket_cost(place, request.visitor_group)
            if cost is None:
                estimate_complete = False
            else:
                day_budget += cost * request.travelers
                day_has_cost = has_budget_amount = True
            if request.budget_limit_egp is not None and total_budget + day_budget + (cost or 0) * request.travelers > request.budget_limit_egp:
                # Keep the visit: surface the exceeded limit and let the traveler choose.
                limit_hit = True
            open_label = "Assumed 09:00–17:00; verify before travel" if assumed else "Verified catalog hours"
            stops.append(ScheduledStop(
                stop_order=len(stops) + 1, attraction_id=place.attraction_id,
                name_en=place.name_en, name_ar=place.name_ar, category=place.category,
                latitude=place.latitude, longitude=place.longitude,
                start_time=f"{start // 60:02d}:{start % 60:02d}",
                end_time=f"{end // 60:02d}:{end % 60:02d}",
                visit_duration_minutes=place.visit_duration_minutes,
                transit_from_prev_minutes=transit, applicable_opening_hours=open_label,
                applicable_ticket_price=price_label,
                selection_reason=(
                    "مكان محفوظ، جرى ترتيبه حسب القرب الجغرافي ومواعيد الزيارة المتاحة."
                    if request.language == "ar" else
                    "Saved place, scheduled by geographic proximity and available opening window."
                ),
                source_url=(place.opening_hours[0].source_url if place.opening_hours else place.official_url),
                last_verified_at=(place.opening_hours[0].last_verified_at if place.opening_hours else None),
                estimated_cost_egp=(cost * request.travelers if cost is not None else None),
                map_url=(
                    f"https://www.google.com/maps/dir/?api=1&origin={last_place.latitude}%2C{last_place.longitude}"
                    f"&destination={place.latitude}%2C{place.longitude}&travelmode=driving"
                    if last_place else
                    f"https://www.google.com/maps/search/?api=1&query={place.latitude}%2C{place.longitude}"
                ),
            ))
            day_assumptions = day_assumptions or assumed
            active += transit + place.visit_duration_minutes
            cursor = time(end // 60, end % 60)
            last_place = place
            pending.remove(place)
        total_budget += day_budget
        day_notes = []
        if not stops:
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
            city_or_zone=request.destination_city,
            total_active_minutes=active,
            stops=stops,
            unscheduled_notes=" ".join(day_notes) if day_notes else None,
            estimated_budget_egp=round(day_budget, 2) if day_has_cost else None,
        ))
    for place in pending:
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
    if limit_hit and not any("budget limit" in note.lower() for note in notes):
        notes.append("Estimated entry fees exceed your budget limit; transport, meals and accommodation are not included.")
    if not requested_ids:
        notes.append("No places were selected. Save attractions to your trip list or choose places before generating.")

    response = ItineraryResponse(
        itinerary_id=uuid.uuid4().hex,
        destination_city=request.destination_city,
        language=request.language,
        pace=request.pace,
        visitor_group=request.visitor_group,
        assumptions_made=["Travel time is a road-adjusted estimate from coordinates, not live traffic or a booked route.",
                          "Budget uses the first available catalog ticket and assumes each traveler pays the adult rate.",
                          "Budget covers estimated attraction entry fees only; meals, transport, and lodging are excluded."],
        days=days,
        overflow_suggestions=notes,
        estimated_budget_egp=round(total_budget, 2) if has_budget_amount else None,
        budget_estimate_complete=estimate_complete,
        budget_limit_egp=request.budget_limit_egp,
        route_method="road-adjusted coordinate estimate; no live traffic provider",
    )
    return response


def _store(
    db: Session, request: ItineraryGenerateRequest, response: ItineraryResponse,
    event_type: str = "itinerary_plan",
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
        attraction_ids_json=list(dict.fromkeys(value.upper() for value in request.attraction_ids)),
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
    )
    return response


def generate(db: Session, request: ItineraryGenerateRequest) -> ItineraryResponse:
    if not request.attraction_ids:
        request = request.model_copy(update={"attraction_ids": list_saved_places(db, request.session_id)})
    response = _build_itinerary(db, request)
    return _store(db, request, response)


def get_active(db: Session, session_id: str) -> Optional[ItineraryResponse]:
    row = db.get(ActiveItinerary, session_id)
    return ItineraryResponse.model_validate(row.itinerary_json) if row else None


def replan(db: Session, session_id: str, changes: ItineraryReplanRequest) -> ItineraryResponse:
    row = db.get(ActiveItinerary, session_id)
    if row is None:
        raise ValueError("There is no active itinerary to replan. Generate one first.")
    ids = list(row.attraction_ids_json or [])
    ids = [value for value in ids if value not in {item.upper() for item in changes.exclude_attraction_ids}]
    ids.extend(item.upper() for item in changes.include_attraction_ids if item.upper() not in ids)
    request = ItineraryGenerateRequest(
        session_id=session_id, destination_city=row.destination_city, trip_days=row.trip_days,
        start_date=row.start_date, start_time=time.fromisoformat(row.start_time), pace=row.pace,
        visitor_group=row.visitor_group, language=row.language, travelers=row.travelers, attraction_ids=ids,
        budget_limit_egp=row.budget_limit_egp,
    )
    notes = [f"Replanned: {changes.reason.strip()}" if changes.reason else "Schedule recalculated against current attraction status and opening hours."]
    response = _build_itinerary(db, request, notes)
    return _store(db, request, response, event_type="itinerary_replan")
