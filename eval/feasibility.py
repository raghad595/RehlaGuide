"""Deterministic itinerary feasibility checker (shared by the test-suite and the benchmark).

Re-checks a plan directly against SQLite, independently of the planner's own helpers, so a
planner bug cannot hide behind the same code in the checker. Pace limits are the Capstone spec
values, deliberately NOT imported from app/services/itinerary_service.py.

Checks: region match · opening/closing/last-entry windows (weekday-aware when dates exist) ·
no overlaps incl. transit · no duplicates · no closed sites · pace limits · Tier 1 only.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional

from sqlmodel import Session, select

from app.db.database import engine
from app.models import Attraction, OpeningHour
from app.schemas import ItineraryResponse

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
SPEC_PACE_LIMITS = {"relaxed": (2, 240), "moderate": (3, 360), "packed": (4, 480)}  # (stops, minutes)


def _m(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def feasibility_errors(itin, expect_days: Optional[int] = None,
                       allowed_cities: Optional[Iterable[str]] = None) -> List[str]:
    """All violations found (empty list = feasible). `allowed_cities` = SQLite city values the
    trip may use (region match), e.g. ["Luxor"] or ["Cairo", "Giza", "Giza / Memphis"]."""
    if isinstance(itin, dict):
        itin = ItineraryResponse.model_validate(itin)
    max_stops, max_minutes = SPEC_PACE_LIMITS[itin.pace]
    errors: List[str] = []
    seen = set()
    with Session(engine) as s:
        attractions: Dict[str, Attraction] = {a.attraction_id: a for a in s.exec(select(Attraction)).all()}
        hours: Dict[str, List[OpeningHour]] = {}
        for h in s.exec(select(OpeningHour)).all():
            hours.setdefault(h.attraction_id, []).append(h)
    allowed = set(allowed_cities) if allowed_cities else None
    if expect_days is not None and len(itin.days) != expect_days:
        errors.append(f"expected {expect_days} days, got {len(itin.days)}")
    for d in itin.days:
        tag = f"day {d.day_number}"
        if len(d.stops) > max_stops:
            errors.append(f"{tag}: {len(d.stops)} stops > {max_stops} ({itin.pace})")
        active = sum(st.visit_duration_minutes + st.transit_from_prev_minutes for st in d.stops)
        if active != d.total_active_minutes:
            errors.append(f"{tag}: total_active_minutes {d.total_active_minutes} != recomputed {active}")
        if active > max_minutes:
            errors.append(f"{tag}: {active} active min > {max_minutes} ({itin.pace})")
        weekday = WEEKDAYS[d.date.weekday()] if d.date else None
        prev_end = None
        for i, st in enumerate(d.stops):
            sid = f"{tag} stop {i + 1} {st.attraction_id}"
            if not (HHMM.match(st.start_time) and HHMM.match(st.end_time)):
                errors.append(f"{sid}: bad time format")
                continue
            start, end = _m(st.start_time), _m(st.end_time)
            if end - start != st.visit_duration_minutes or st.visit_duration_minutes <= 0:
                errors.append(f"{sid}: end-start {end - start} != visit {st.visit_duration_minutes}")
            if i == 0 and st.transit_from_prev_minutes != 0:
                errors.append(f"{sid}: first stop must have 0 transit")
            if i == 0 and start < _m(d.day_start_time):
                errors.append(f"{sid}: starts {st.start_time} before day start {d.day_start_time}")
            if prev_end is not None and start < prev_end + st.transit_from_prev_minutes:
                errors.append(f"{sid}: overlap ({st.start_time} < prev end + {st.transit_from_prev_minutes} min)")
            prev_end = end
            a = attractions.get(st.attraction_id)
            if a is None:
                errors.append(f"{sid}: not a verified Tier 1 attraction")
                continue
            if allowed is not None and a.city not in allowed:
                errors.append(f"{sid}: city {a.city!r} outside the requested region {sorted(allowed)}")
            if not a.is_open:
                errors.append(f"{sid}: attraction is CLOSED in SQLite")
            if st.attraction_id in seen:
                errors.append(f"{sid}: duplicate attraction")
            seen.add(st.attraction_id)
            if st.visit_duration_minutes > a.visit_duration_minutes:
                errors.append(f"{sid}: visit longer than verified duration")
            if st.visit_duration_minutes < a.visit_duration_minutes and not st.shortened_visit:
                errors.append(f"{sid}: visit shortened without being flagged")
            windows = [h for h in hours.get(st.attraction_id, [])
                       if h.open_time_24h and h.close_time_24h and (weekday is None or weekday in h.open_days_list)]
            ok = any(_m(h.open_time_24h) <= start and end <= _m(h.close_time_24h)
                     and (h.last_entry_24h is None or start <= _m(h.last_entry_24h)) for h in windows)
            if not ok:
                errors.append(f"{sid}: {st.start_time}-{st.end_time} outside every opening window "
                              f"{[(h.open_time_24h, h.close_time_24h, h.last_entry_24h) for h in windows]} on {weekday}")
    return errors


def assert_itinerary_feasible(itin, expect_days: Optional[int] = None,
                              allowed_cities: Optional[Iterable[str]] = None) -> bool:
    errors = feasibility_errors(itin, expect_days, allowed_cities)
    assert not errors, "Infeasible itinerary:\n  " + "\n  ".join(errors)
    return True
