r"""Forty focused cases for party tickets, trip costs, and progress-aware replanning.

Run from the repository root with:
    .venv\Scripts\python.exe -m pytest -v tests\test_itinerary_budget_progress.py

These tests use the isolated temporary database configured in tests/conftest.py.
They are intentionally provided for the project owner to run; do not run as part
of implementation work unless explicitly requested.
"""
from __future__ import annotations

from datetime import date, time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlmodel import Session

from app.api.v1.itineraries import update_itinerary_progress
from app.db.database import engine, init_db
from app.models import Attraction
from app.schemas import (
    ItineraryGenerateRequest, ItineraryProgressUpdate, ItineraryReplanRequest,
    TravelerCounts, TripCostInput,
)
from app.services import itinerary_service
from app.services.itinerary_service import _class_price


@pytest.fixture(scope="module", autouse=True)
def _initialize_database():
    init_db()


@pytest.fixture
def db():
    with Session(engine) as session:
        yield session


def _sid() -> str:
    return "budget-progress-" + uuid4().hex


def _request(session_id: str, **updates) -> ItineraryGenerateRequest:
    payload = {
        "session_id": session_id,
        "destination_city": "Giza",
        "trip_days": 4,
        "start_date": "2026-12-03",
        "start_time": "09:00",
        "pace": "packed",
        "visitor_group": "foreigners",
        "language": "en",
        "travelers": 2,
        "attraction_ids": ["GIZ001", "GIZ002", "GIZ003"],
    }
    payload.update(updates)
    return ItineraryGenerateRequest.model_validate(payload)


def _stop_ids(plan):
    return [stop.attraction_id for day in plan.days for stop in day.stops]


# Cases 1–5: party size limits and empty/mixed composition validation.
@pytest.mark.parametrize("counts", [
    {"adults": 1},
    {"adults": 1, "children_under_6": 1, "children_6_12": 1},
    {"adults": 0, "students": 1},
    {"adults": 0, "seniors": 20},
    {"adults": 10, "children_6_12": 10},
])
def test_valid_party_compositions_are_accepted(counts):
    party = TravelerCounts(**counts)
    assert 1 <= party.total <= 20


# Cases 7–11: class-specific price parsing, including unknown currency and child discount.
@pytest.mark.parametrize("visitor_group,traveler_class,raw,child_raw,expected", [
    ("foreigners", "adult", "Adult: EGP 700; Student: EGP 350", "Free under 6", 700.0),
    ("foreigners", "student", "Adult: EGP 700; Student: EGP 350", "Free under 6", 350.0),
    ("foreigners", "child_under_6", "Adult: EGP 700", "Free under 6", 0.0),
    ("foreigners", "child_6_12", "Adult: EGP 700", "50% off adult price", 350.0),
    ("foreigners", "adult", "$15 USD", "", None),
])
def test_ticket_class_price_is_parsed_without_currency_guessing(
    visitor_group, traveler_class, raw, child_raw, expected,
):
    ticket = SimpleNamespace(
        price_for_locals_raw=raw, price_for_foreigners_raw=raw,
        children_ticket_price_raw=child_raw, free_entry_cases="",
        price_locals_egp=None, price_foreigners_egp=None,
    )
    amount, _ = _class_price(ticket, visitor_group, traveler_class)
    assert amount == expected


# Case 12: locals aged 60+ can use an explicitly recorded free-entry rule.
def test_local_senior_free_entry_rule_is_honored():
    ticket = SimpleNamespace(
        price_for_locals_raw="Adult: EGP 40", price_for_foreigners_raw="Adult: EGP 600",
        children_ticket_price_raw="", free_entry_cases="Egyptians aged 60+ free",
        price_locals_egp=40, price_foreigners_egp=600,
    )
    assert _class_price(ticket, "locals", "senior")[0] == 0


# Case 13: duplicate optional categories would make the total ambiguous.
def test_duplicate_optional_cost_category_is_rejected():
    with pytest.raises(ValidationError):
        _request(_sid(), trip_costs=[
            {"category": "meals", "amount_egp": 100},
            {"category": "meals", "amount_egp": 200},
        ])


# Case 14: negative costs are rejected.
def test_negative_optional_cost_is_rejected():
    with pytest.raises(ValidationError):
        TripCostInput(category="transport", amount_egp=-1)


# Case 16: traveler composition controls the effective party size.
def test_party_composition_sets_request_traveler_count():
    request = _request(_sid(), travelers=1, traveler_counts={"adults": 2, "students": 1})
    assert request.travelers == 3
    with pytest.raises(ValidationError):
        _request(_sid(), traveler_counts={"adults": 20, "students": 1})


# Case 17: mixed group tickets are computed across the selected attractions.
def test_mixed_party_generates_itemized_ticket_total(db):
    plan = itinerary_service.generate(db, _request(
        _sid(), traveler_counts={"adults": 1, "students": 1},
    ))
    assert plan.budget_breakdown.attraction_tickets_egp is not None
    assert any(item.category == "attraction tickets" for item in plan.budget_breakdown.line_items)


# Case 18: ticket subtotal is kept but marked incomplete when a requested class is unknown.
def test_unknown_traveler_class_price_marks_ticket_total_partial(db):
    plan = itinerary_service.generate(db, _request(
        _sid(), traveler_counts={"adults": 1, "seniors": 1}, attraction_ids=["GIZ001"],
    ))
    assert plan.budget_breakdown.total_complete is False
    assert any("senior" in item for item in plan.budget_breakdown.missing_categories)


# Case 19: an entered amount appears as traveler-provided, not verified.
def test_optional_costs_are_labeled_as_traveler_inputs(db):
    cost = TripCostInput(category="transport", amount_egp=250, note="Taxi estimate")
    plan = itinerary_service.generate(db, _request(_sid(), trip_costs=[cost]))
    line = next(item for item in plan.budget_breakdown.line_items if item.category == "transport")
    assert line.source_type == "traveler_input"
    assert line.amount_egp == 250


# Case 20: optional trip costs are included in the known total.
def test_known_total_adds_tickets_and_all_entered_categories(db):
    costs = [TripCostInput(category=kind, amount_egp=amount) for kind, amount in (
        ("transport", 100), ("meals", 200), ("lodging", 0),
    )]
    plan = itinerary_service.generate(db, _request(_sid(), attraction_ids=["GIZ001"], trip_costs=costs))
    assert plan.estimated_budget_egp == pytest.approx(
        (plan.budget_breakdown.attraction_tickets_egp or 0) + 300,
    )


# Case 21: absent cost categories are called out even if ticket prices are known.
def test_missing_optional_categories_are_explicit(db):
    plan = itinerary_service.generate(db, _request(_sid(), attraction_ids=["GIZ001"]))
    assert {"transport", "meals", "lodging"}.issubset(set(plan.budget_breakdown.missing_categories))


# Case 22: budget limit compares ticket and traveler-entered costs.
def test_budget_limit_note_accounts_for_optional_costs(db):
    plan = itinerary_service.generate(db, _request(
        _sid(), attraction_ids=["GIZ001"], budget_limit_egp=1,
        trip_costs=[{"category": "transport", "amount_egp": 1000}],
    ))
    assert any("budget limit" in note.lower() for note in plan.overflow_suggestions)


# Case 23: saved plan survives a read and carries traveler composition/costs.
def test_saved_itinerary_persists_party_and_cost_inputs(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(
        session_id, traveler_counts={"adults": 1, "children_under_6": 1},
        trip_costs=[{"category": "meals", "amount_egp": 80}],
    ))
    reread = itinerary_service.get_active(db, session_id)
    assert reread.traveler_counts == plan.traveler_counts
    assert reread.trip_costs[0].amount_egp == 80


# Case 24: progress can mark a scheduled stop complete and is persisted.
def test_progress_marks_stop_complete_and_persists(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"]))
    stop_id = _stop_ids(plan)[0]
    updated = update_itinerary_progress(session_id, ItineraryProgressUpdate(completed_attraction_ids=[stop_id]), db)
    assert updated.completed_attraction_ids == [stop_id]
    assert itinerary_service.get_active(db, session_id).completed_stops[0].completed is True


# Case 25: progress can be cleared (traveler corrects an accidental check).
def test_progress_can_unmark_a_stop(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"]))
    stop_id = _stop_ids(plan)[0]
    itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=[stop_id]))
    cleared = itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=[]))
    assert cleared.completed_attraction_ids == []


# Case 26: unknown/unplanned attraction IDs cannot be marked complete.
def test_progress_rejects_unplanned_attraction(db):
    session_id = _sid()
    itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"]))
    with pytest.raises(ValueError, match="active itinerary"):
        itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=["ALX001"]))


# Case 28: replan preserves completed stops even when asked to remove them.
def test_replan_keeps_completed_place_and_its_cost(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001", "GIZ002"]))
    completed_id = _stop_ids(plan)[0]
    ticket_cost = next(stop.estimated_cost_egp for day in plan.days for stop in day.stops if stop.attraction_id == completed_id)
    itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=[completed_id]))
    replanned = itinerary_service.replan(db, session_id, ItineraryReplanRequest(
        exclude_attraction_ids=[completed_id], replan_from_date=date(2026, 12, 4),
    ))
    assert completed_id in replanned.completed_attraction_ids
    assert any(stop.attraction_id == completed_id for stop in replanned.completed_stops)
    assert (replanned.budget_breakdown.attraction_tickets_egp or 0) >= (ticket_cost or 0)


# Case 29: replan retains party and trip cost settings.
def test_replan_carries_party_and_optional_costs(db):
    session_id = _sid()
    itinerary_service.generate(db, _request(
        session_id, traveler_counts={"adults": 1, "students": 1},
        trip_costs=[{"category": "meals", "amount_egp": 100}],
    ))
    plan = itinerary_service.replan(db, session_id, ItineraryReplanRequest(replan_from_date=date(2026, 12, 4)))
    assert plan.traveler_counts.total == 2
    assert plan.budget_breakdown.meals_egp == 100


# Case 30: current coordinates must be supplied as a pair.
def test_replan_rejects_partial_current_location():
    with pytest.raises(ValidationError):
        ItineraryReplanRequest(current_latitude=29.9)


# Case 31: continuation after the stored trip range is rejected.
def test_replan_rejects_date_after_trip_end(db):
    session_id = _sid()
    itinerary_service.generate(db, _request(session_id, trip_days=2, attraction_ids=["GIZ001"]))
    with pytest.raises(ValueError, match="after the itinerary ends"):
        itinerary_service.replan(db, session_id, ItineraryReplanRequest(replan_from_date=date(2026, 12, 6)))


# Case 32: explicit replan date/time are used for the regenerated schedule.
def test_replan_uses_selected_start_date_and_time(db):
    session_id = _sid()
    itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001", "GIZ002"]))
    plan = itinerary_service.replan(db, session_id, ItineraryReplanRequest(
        replan_from_date=date(2026, 12, 4), replan_from_time=time(10, 30),
    ))
    assert plan.start_date == date(2026, 12, 4)
    assert plan.start_time == time(10, 30)


# Case 34: replan with no incomplete stops must not repopulate all saved places.
def test_replan_does_not_restore_excluded_places_from_saved_list(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001", "GIZ002"]))
    stop_ids = _stop_ids(plan)
    updated = itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=stop_ids))
    assert set(updated.completed_attraction_ids) == set(stop_ids)
    result = itinerary_service.replan(db, session_id, ItineraryReplanRequest(
        exclude_attraction_ids=stop_ids, replan_from_date=date(2026, 12, 4),
    ))
    assert _stop_ids(result) == []


def test_party_with_zero_travelers_is_rejected():
    with pytest.raises(ValidationError):
        TravelerCounts()


def test_adult_ticket_cost_scales_with_party_size(db):
    plan = itinerary_service.generate(db, _request(
        _sid(), attraction_ids=["GIZ001"], traveler_counts={"adults": 3},
    ))
    stop = next(stop for day in plan.days for stop in day.stops)
    assert stop.estimated_cost_egp == pytest.approx(3 * 700)


def test_budget_is_complete_when_ticket_and_all_optional_categories_are_entered(db):
    costs = [TripCostInput(category=category, amount_egp=0) for category in ("transport", "meals", "lodging")]
    plan = itinerary_service.generate(db, _request(
        _sid(), attraction_ids=["GIZ001"], traveler_counts={"adults": 1}, trip_costs=costs,
    ))
    assert plan.budget_breakdown.total_complete is True
    assert plan.budget_breakdown.missing_categories == []


def test_zero_cost_is_kept_as_an_explicit_budget_line(db):
    plan = itinerary_service.generate(db, _request(
        _sid(), attraction_ids=["GIZ001"], trip_costs=[{"category": "transport", "amount_egp": 0}],
    ))
    assert plan.budget_breakdown.transport_egp == 0
    assert any(item.category == "transport" and item.amount_egp == 0
               for item in plan.budget_breakdown.line_items)


def test_missing_under_six_price_is_not_assumed_free():
    ticket = SimpleNamespace(
        price_for_locals_raw="Adult: EGP 50", price_for_foreigners_raw="Adult: EGP 500",
        price_locals_egp=50, price_foreigners_egp=500,
        children_ticket_price_raw="", free_entry_cases="",
    )
    assert _class_price(ticket, "foreigners", "child_under_6")[0] is None


def test_child_six_to_twelve_explicit_price_is_used():
    ticket = SimpleNamespace(
        price_for_locals_raw="Adult: EGP 50", price_for_foreigners_raw="Adult: EGP 500",
        price_locals_egp=50, price_foreigners_egp=500,
        children_ticket_price_raw="EGP 120 (Ages 6-12)", free_entry_cases="",
    )
    assert _class_price(ticket, "foreigners", "child_6_12")[0] == 120


def test_unmarking_progress_clears_completed_timestamp(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"]))
    stop_id = _stop_ids(_data(plan))[0]
    itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=[stop_id]))
    cleared = itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate())
    assert cleared.completed_attraction_ids == [] and cleared.completed_stops == []
    assert all(not stop.completed and stop.completed_at is None for day in cleared.days for stop in day.stops)


def test_progress_update_is_visible_after_reading_active_plan(db):
    session_id = _sid()
    plan = itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"]))
    stop_id = _stop_ids(_data(plan))[0]
    itinerary_service.update_progress(db, session_id, ItineraryProgressUpdate(completed_attraction_ids=[stop_id]))
    reread = itinerary_service.get_active(db, session_id)
    assert reread.completed_attraction_ids == [stop_id]


def test_replan_requires_an_existing_itinerary(db):
    with pytest.raises(ValueError, match="Generate one first"):
        itinerary_service.replan(db, _sid(), ItineraryReplanRequest())


def test_explicit_current_coordinates_change_first_stop_travel_estimate(db):
    session_id = _sid()
    itinerary_service.generate(db, _request(session_id, attraction_ids=["GIZ001"], trip_days=2))
    plan = itinerary_service.replan(db, session_id, ItineraryReplanRequest(
        replan_from_date=date(2026, 12, 4), current_latitude=30.3, current_longitude=31.5,
    ))
    stop = next(stop for day in plan.days for stop in day.stops)
    assert stop.transit_from_prev_minutes > 0


