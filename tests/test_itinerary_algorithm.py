"""Repeatable checks for saved places and the deterministic itinerary workflow.

Run with:
    .venv\\Scripts\\python.exe -m pytest -v -s tests\\test_itinerary_algorithm.py

The repository conftest.py points SQLite/Qdrant settings at temporary copies. These tests
call the route handlers/services directly, so they do not start the embedding-model warmup.
"""
from __future__ import annotations

from datetime import date, time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from app.api.v1.itineraries import (
    add_saved_place, create_itinerary, delete_saved_place,
    get_itinerary, get_saved_places, replan_itinerary,
)
from app.db.database import engine, init_db
from app.models import Attraction
from app.schemas import ChatRequest, ItineraryGenerateRequest, ItineraryReplanRequest
from app.services import conversation_service
from app.services.itinerary_service import _select_day_candidate, _ticket_cost
from app.services.routing_service import get_intercity_leg


@pytest.fixture(scope="module", autouse=True)
def initialize_test_database():
    init_db()


@pytest.fixture
def db():
    with Session(engine) as session:
        yield session


def _session() -> str:
    return f"itinerary-test-{uuid4().hex}"


def _request(session_id: str, **overrides) -> ItineraryGenerateRequest:
    values = {
        "session_id": session_id,
        "destination_city": "Giza",
        "trip_days": 1,
        "start_date": "2026-12-03",  # Thursday: selected Giza sites have opening hours.
        "start_time": "09:00",
        "pace": "packed",
        "visitor_group": "foreigners",
        "language": "en",
        "travelers": 2,
        "attraction_ids": ["GIZ001", "GIZ002", "GIZ003"],
        "budget_limit_egp": 10000,
    }
    values.update(overrides)
    return ItineraryGenerateRequest.model_validate(values)


def _data(response) -> dict:
    return response.model_dump(mode="json")


def _stop_ids(plan: dict) -> list[str]:
    return [stop["attraction_id"] for day in plan["days"] for stop in day["stops"]]


def test_saved_places_can_be_added_listed_and_removed(db):
    session_id = _session()
    added = add_saved_place(session_id, "GIZ001", db)
    assert added.attraction_id == "GIZ001"

    # Adding an existing place is idempotent.
    add_saved_place(session_id, "GIZ001", db)
    assert get_saved_places(session_id, db) == ["GIZ001"]

    assert delete_saved_place(session_id, "GIZ001", db).status_code == 204
    assert get_saved_places(session_id, db) == []


def test_unknown_attraction_cannot_be_saved(db):
    with pytest.raises(HTTPException) as error:
        add_saved_place(_session(), "NOT-A-PLACE", db)
    assert error.value.status_code == 404


def test_generates_geographically_ordered_plan_with_budget(db):
    session_id = _session()
    plan = _data(create_itinerary(_request(session_id), db))
    stop_ids = _stop_ids(plan)

    assert set(stop_ids) == {"GIZ001", "GIZ002", "GIZ003"}
    assert len(stop_ids) == len(set(stop_ids))
    assert plan["destination_city"] == "Giza"
    assert plan["estimated_budget_egp"] == pytest.approx(4540.0)
    assert plan["budget_estimate_complete"] is False
    assert plan["budget_breakdown"]["total_complete"] is False
    assert {"transport", "meals", "lodging"}.issubset(plan["budget_breakdown"]["missing_categories"])
    assert plan["route_method"]
    assert all(stop["map_url"] for day in plan["days"] for stop in day["stops"])
    day = next(day for day in plan["days"] if day["stops"])
    assert day["total_active_minutes"] <= 570

    print("\nGenerated Giza itinerary:")
    for stop in day["stops"]:
        print(f"  {stop['start_time']}-{stop['end_time']} {stop['name_en']} "
              f"(travel before stop: {stop['transit_from_prev_minutes']} min)")
    print(f"  Estimated ticket total: EGP {plan['estimated_budget_egp']:.0f}")


def test_all_day_destination_sentinel_is_scheduled_with_pace_limit(db):
    plan = _data(create_itinerary(_request(
        _session(), destination_city="Red Sea", trip_days=1, pace="relaxed",
        attraction_ids=["RED001"],
    ), db))
    stops = [stop for day in plan["days"] for stop in day["stops"]]

    assert [stop["attraction_id"] for stop in stops] == ["RED001"]
    assert stops[0]["visit_duration_minutes"] == 330
    assert any("all-day destination" in note for note in plan["overflow_suggestions"])


def test_empty_attraction_ids_use_saved_places(db):
    session_id = _session()
    add_saved_place(session_id, "GIZ001", db)
    add_saved_place(session_id, "GIZ002", db)

    plan = _data(create_itinerary(_request(session_id, attraction_ids=[]), db))
    assert set(_stop_ids(plan)) == {"GIZ001", "GIZ002"}


def test_active_itinerary_and_profile_are_persisted_and_recalled(db):
    session_id = _session()
    created = _data(create_itinerary(_request(session_id, attraction_ids=["GIZ001"]), db))
    fetched = _data(get_itinerary(session_id, db))
    assert fetched["itinerary_id"] == created["itinerary_id"]

    state = conversation_service.get_state(db, session_id)
    assert state.profile is not None
    assert state.profile.destination == "Giza"
    assert state.profile.trip_days == 1

    memory = conversation_service.send_message(db, ChatRequest(
        session_id=session_id,
        message="What do you know about my trip preferences?",
        preferred_language="en",
    ))
    assert "Giza" in memory.assistant_message
    assert "Great Pyramids" in memory.assistant_message or "Pyramids" in memory.assistant_message


def test_out_of_city_places_are_reported_not_scheduled(db):
    plan = _data(create_itinerary(_request(
        _session(), destination_city="Alexandria", attraction_ids=["ALX001", "GIZ001"],
    ), db))
    assert "ALX001" in _stop_ids(plan)
    assert "GIZ001" not in _stop_ids(plan)
    assert any("Great Pyramids" in note and "not Alexandria" in note for note in plan["overflow_suggestions"])


def test_verified_friday_closure_is_not_replaced_with_assumed_hours(db):
    plan = _data(create_itinerary(_request(
        _session(),
        destination_city="Alexandria",
        trip_days=1,
        start_date="2026-12-04",  # Friday; Bibliotheca Alexandrina is closed.
        attraction_ids=["ALX001"],
    ), db))
    assert "ALX001" not in _stop_ids(plan)
    assert any("Bibliotheca Alexandrina" in note and "closed" in note.lower()
               for note in plan["overflow_suggestions"])


def test_schedule_waits_for_verified_opening_time(db):
    plan = _data(create_itinerary(_request(
        _session(),
        destination_city="Alexandria",
        trip_days=1,
        start_date="2026-12-05",  # Saturday.
        start_time="09:00",
        attraction_ids=["ALX001"],
    ), db))
    stop = next(stop for day in plan["days"] for stop in day["stops"])
    assert stop["attraction_id"] == "ALX001"
    assert stop["start_time"] == "10:00"
    assert stop["applicable_opening_hours"] == "Verified catalog hours"


def _fake_place(*, duration=60, windows=None, latitude=0.0, longitude=0.0):
    hours = [SimpleNamespace(
        open_days_list=["Sat"], opening_days_raw="Saturday",
        opening_hour_raw="09:00 AM", closing_hour_raw="05:00 PM",
        open_time_24h=f"{opens // 60:02d}:{opens % 60:02d}",
        close_time_24h=f"{closes // 60:02d}:{closes % 60:02d}",
        last_entry_24h=(f"{last // 60:02d}:{last % 60:02d}" if last is not None else None),
    ) for opens, closes, last in (windows or [(9 * 60, 17 * 60, None)])]
    return SimpleNamespace(
        attraction_id="TEST", name_en="Test place", visit_duration_minutes=duration,
        latitude=latitude, longitude=longitude, opening_hours=hours, ticket_prices=[],
    )


def test_multiple_opening_sessions_select_a_feasible_window():
    place = _fake_place(windows=[(10 * 60, 12 * 60, None), (13 * 60, 15 * 60, None)])
    picked = _select_day_candidate([place], time(9, 0), None, date(2026, 12, 5), 0, 450)
    assert picked is not None
    assert picked[1:3] == (10 * 60, 11 * 60)


def test_last_entry_prevents_arrival_after_cutoff():
    place = _fake_place(windows=[(9 * 60, 17 * 60, 10 * 60)])
    assert _select_day_candidate([place], time(10, 1), None, date(2026, 12, 5), 0, 450) is None


def test_visit_must_fit_inside_the_opening_window():
    place = _fake_place(duration=90, windows=[(9 * 60, 10 * 60, None)])
    assert _select_day_candidate([place], time(9, 0), None, date(2026, 12, 5), 0, 450) is None


def test_pace_capacity_includes_travel_buffer():
    previous = _fake_place(latitude=0.0, longitude=0.0)
    distant = _fake_place(latitude=0.0, longitude=1.0)
    # Visit alone fits the remaining 80 minutes; estimated transit plus visit does not.
    assert _select_day_candidate([distant], time(9, 0), previous, date(2026, 12, 5), 250, 330) is None


def test_missing_machine_readable_price_is_reported_as_unavailable():
    place = SimpleNamespace(ticket_prices=[SimpleNamespace(
        price_for_locals_raw="Check official site",
        price_for_foreigners_raw="Check official site",
        price_locals_egp=None,
        price_foreigners_egp=None,
    )])
    amount, label = _ticket_cost(place, "foreigners")
    assert amount is None
    assert label == "Price not available in verified data"


def test_oversized_visit_is_left_unscheduled_with_an_explanation(db):
    plan = _data(create_itinerary(_request(
        _session(), destination_city="Fayoum", pace="relaxed",
        attraction_ids=["FYM001"], budget_limit_egp=None,
    ), db))
    assert _stop_ids(plan) == []
    assert plan["days"][0]["stops"] == []
    assert any("exceeds the selected relaxed daily limit" in note for note in plan["overflow_suggestions"])
    assert "No additional saved places" in plan["days"][0]["unscheduled_notes"]


@pytest.mark.parametrize("mode", ["road", "rail", "air"])
def test_intercity_modes_return_labeled_estimates(mode):
    leg = get_intercity_leg("Alexandria", "Aswan", (31.2, 29.9), (24.1, 32.9), mode)
    assert leg.transport_mode == mode
    assert leg.travel_minutes > 0
    assert leg.distance_km > 0
    assert leg.source_type == "estimate"
    assert leg.provider == "RehlaGuide coordinate fallback"
    assert leg.retrieved_at is not None
    assert "no verified" in leg.note.lower() or "planning estimate" in leg.note.lower() or "generalized" in leg.note.lower()


def test_traveler_selected_mode_uses_the_entered_duration():
    leg = get_intercity_leg(
        "Alexandria", "Aswan", (31.2, 29.9), (24.1, 32.9), "traveler_selected", 240,
    )
    assert leg.transport_mode == "traveler_selected"
    assert leg.travel_minutes == 240
    assert leg.source_type == "estimate"
    assert "traveler-entered" in leg.note.lower()


def test_multi_city_itinerary_schedules_city_groups_and_keeps_route_on_replan(db):
    session_id = _session()
    request = _request(
        session_id,
        destination_city="Alexandria",
        trip_days=4,
        attraction_ids=["ALX001", "ASW005"],
        include_all_cities=True,
        intercity_transport_mode="traveler_selected",
        traveler_selected_minutes=180,
    )
    initial = _data(create_itinerary(request, db))

    assert initial["includes_multiple_cities"] is True
    assert initial["city_sequence"] == ["Alexandria", "Aswan"]
    assert set(_stop_ids(initial)) == {"ALX001", "ASW005"}
    leg = next(leg for day in initial["days"] if (leg := day.get("intercity_leg")))
    assert leg["from_city"] == "Alexandria"
    assert leg["to_city"] == "Aswan"
    assert leg["travel_minutes"] == 180
    assert leg["source_type"] == "estimate"

    replanned = _data(replan_itinerary(session_id, ItineraryReplanRequest(reason="Keep route mode"), db))
    assert replanned["intercity_transport_mode"] == "traveler_selected"
    assert replanned["traveler_selected_minutes"] == 180
    assert replanned["city_sequence"] == ["Alexandria", "Aswan"]


def test_long_intercity_transfer_is_split_without_exceeding_daily_pace(db):
    plan = _data(create_itinerary(_request(
        _session(), destination_city="Aswan", trip_days=7, pace="moderate",
        attraction_ids=["ALX001", "ALX002", "ALX004", "ASW001", "ASW003", "FYM001", "FYM002"],
        include_all_cities=True,
        intercity_transport_mode="road",
    ), db))
    route_days = [day for day in plan["days"] if day["intercity_leg"]]

    assert len(route_days) > 1
    assert plan["city_sequence"] == ["Aswan", "Alexandria"]
    assert "ALX001" in _stop_ids(plan)
    assert "FYM001" not in _stop_ids(plan)
    assert "FYM002" not in _stop_ids(plan)
    assert any("Wadi El-Hitan" in note and "exceeds the selected moderate daily limit" in note
               for note in plan["overflow_suggestions"])
    assert [day["intercity_leg"]["segment_number"] for day in route_days] == list(range(1, len(route_days) + 1))
    assert all(day["total_active_minutes"] <= 450 for day in plan["days"])
    assert all(day["intercity_leg"]["total_travel_minutes"] > day["intercity_leg"]["travel_minutes"]
               for day in route_days)


def test_plan_does_not_start_a_transfer_that_cannot_finish_in_trip_days(db):
    plan = _data(create_itinerary(_request(
        _session(), destination_city="Alexandria", trip_days=4, pace="moderate",
        attraction_ids=["ALX001", "ALX002", "GIZ001", "ASW002"],
        include_all_cities=True, intercity_transport_mode="road",
    ), db))

    assert plan["city_sequence"] == ["Alexandria", "Giza"]
    assert "ASW002" not in _stop_ids(plan)
    assert [(leg["from_city"], leg["to_city"]) for leg in plan["intercity_legs"]] == [
        ("Alexandria", "Giza"),
    ]
    assert any("Aswan was left out of the scheduled route" in note
               and "only 1 trip day(s) remain" in note for note in plan["overflow_suggestions"])
    assert all(day["total_active_minutes"] <= 450 for day in plan["days"])


def test_replan_can_remove_a_stop(db):
    session_id = _session()
    create_itinerary(_request(session_id), db)
    plan = _data(replan_itinerary(session_id, ItineraryReplanRequest(
        exclude_attraction_ids=["GIZ002"], reason="Skip this stop",
    ), db))

    assert "GIZ002" not in _stop_ids(plan)
    assert "GIZ001" in _stop_ids(plan)
    assert any("Replanned: Skip this stop" in note for note in plan["overflow_suggestions"])


def test_replan_removes_a_place_that_closed_after_generation(db):
    session_id = _session()
    create_itinerary(_request(session_id, attraction_ids=["GIZ001", "GIZ002"]), db)
    attraction = db.get(Attraction, "GIZ001")
    assert attraction is not None
    original_open, original_reason = attraction.is_open, attraction.closure_reason
    try:
        attraction.is_open = False
        attraction.closure_reason = "Temporary test closure"
        db.add(attraction)
        db.commit()

        plan = _data(replan_itinerary(session_id, ItineraryReplanRequest(), db))
        assert "GIZ001" not in _stop_ids(plan)
        assert "GIZ002" in _stop_ids(plan)
        assert any("Great Pyramids" in note and "Temporary test closure" in note
                   for note in plan["overflow_suggestions"])
    finally:
        attraction.is_open = original_open
        attraction.closure_reason = original_reason
        db.add(attraction)
        db.commit()


def test_replan_requires_an_existing_itinerary(db):
    with pytest.raises(HTTPException) as error:
        replan_itinerary(_session(), ItineraryReplanRequest(), db)
    assert error.value.status_code == 404
    assert "Generate one first" in error.value.detail
