r"""Forty cases for safe natural-language itinerary actions.

Run from the repository root with:
    .venv\Scripts\python.exe -m pytest -v tests\test_chat_itinerary_actions.py

Actions execute only through the allowlisted itinerary service tools. This file is
provided for the project owner to run; implementation work does not run pytest.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.db.database import engine, init_db
from app.models import ActiveItinerary, ConversationSession, PendingTripAction, TravelerProfile
from app.schemas import ChatRequest, ItineraryGenerateRequest
from app.services import agent_service, conversation_service, itinerary_service


@pytest.fixture(scope="module", autouse=True)
def _initialize_database():
    init_db()


@pytest.fixture
def db():
    with Session(engine) as session:
        yield session


def _sid() -> str:
    return "chat-trip-tool-" + uuid4().hex


def _profile(db, session_id, *, destination="Giza", trip_days=2, travelers=2, pace="moderate"):
    db.add(ConversationSession(session_id=session_id))
    db.add(TravelerProfile(
        session_id=session_id, preferred_language="en", destination=destination,
        trip_days=trip_days, travelers=travelers, pace=pace,
    ))
    db.commit()


def _saved_profile(db, *, destination="Giza", attraction_ids=("GIZ001",)):
    session_id = _sid()
    _profile(db, session_id, destination=destination)
    for attraction_id in attraction_ids:
        itinerary_service.save_place(db, session_id, attraction_id)
    return session_id


def _active_plan(db, *, attraction_ids=("GIZ001", "GIZ002")):
    session_id = _saved_profile(db, attraction_ids=attraction_ids)
    request = ItineraryGenerateRequest(
        session_id=session_id, destination_city="Giza", trip_days=3,
        start_date=date(2026, 12, 3), start_time=time(9), pace="packed",
        language="en", travelers=2, attraction_ids=list(attraction_ids),
    )
    itinerary_service.generate(db, request)
    return session_id, itinerary_service.get_active(db, session_id)


# Cases 1–10: explicit plan/create wording in English and Arabic.
@pytest.mark.parametrize("message", [
    "Plan my trip", "Build a trip itinerary", "Create an itinerary", "Make a day-by-day trip",
    "Please plan a trip to Giza", "Build my itinerary for two days", "أنشئ رحلة إلى الجيزة",
    "خطط رحلة إلى الجيزة", "اعمل برنامج رحلة", "أنشئ برنامجاً يومياً",
])
def test_plan_requests_are_recognized(message):
    assert agent_service.is_itinerary_action(message)


# Cases 11–18: explicit edit wording and confirmation/cancellation avoid cached QA.
@pytest.mark.parametrize("message", [
    "replan my itinerary", "reschedule the plan", "change my plan", "remove Karnak",
    "skip the museum", "add Qaitbay to my trip", "نعم", "إلغاء",
])
def test_edits_and_confirmations_bypass_answer_cache(message):
    assert agent_service.is_itinerary_action(message)


# Cases 19–21: fallback clarification when required profile/saved places are absent.
def test_plan_without_profile_asks_for_destination_and_duration(db):
    _, intent, answer = agent_service._route_itinerary_action("Plan my trip", _sid(), "en", None, db)
    assert intent == "plan_itinerary" and "destination" in answer.lower()


def test_plan_without_saved_places_asks_to_save_places(db):
    session_id = _sid()
    _profile(db, session_id)
    profile = db.get(TravelerProfile, session_id)
    _, intent, answer = agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    assert intent == "plan_itinerary" and "save places" in answer.lower()


def test_plan_without_same_city_places_does_not_create_a_plan(db):
    session_id = _saved_profile(db, destination="Giza", attraction_ids=("ALX001",))
    profile = db.get(TravelerProfile, session_id)
    call, intent, answer = agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    assert call is None and intent == "plan_itinerary" and "no saved places" in answer.lower()


# Cases 22–24: generated tool arguments are profile-backed and city-restricted.
def test_plan_request_creates_validated_generation_tool_call(db):
    session_id = _saved_profile(db, attraction_ids=("GIZ001", "ALX001"))
    profile = db.get(TravelerProfile, session_id)
    call, intent, answer = agent_service._route_itinerary_action("Build my itinerary", session_id, "en", profile, db)
    assert call.name == "generate_itinerary" and intent == "plan_itinerary" and answer is None
    request = ItineraryGenerateRequest.model_validate(call.arguments)
    assert request.destination_city == "Giza" and request.attraction_ids == ["GIZ001"]

    other_session = _saved_profile(db, destination="Giza", attraction_ids=("GIZ005",))
    other_call, _, _ = agent_service._route_itinerary_action(
        "Build my itinerary", other_session, "en", db.get(TravelerProfile, other_session), db,
    )
    assert ItineraryGenerateRequest.model_validate(other_call.arguments).destination_city == "Giza / Memphis"


def test_plan_request_uses_profile_pace_and_party_size(db):
    session_id = _saved_profile(db)
    profile = db.get(TravelerProfile, session_id)
    profile.pace = "relaxed"
    profile.travelers = 3
    db.add(profile)
    db.commit()
    call, _, _ = agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    request = ItineraryGenerateRequest.model_validate(call.arguments)
    assert request.pace == "relaxed" and request.traveler_counts.total == 3


# Cases 25–28: replacing an active plan requires a stored confirmation.
def test_existing_plan_is_not_replaced_without_confirmation(db):
    session_id, _ = _active_plan(db)
    profile = db.get(TravelerProfile, session_id)
    call, intent, answer = agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    pending = db.get(PendingTripAction, session_id)
    assert call is None and intent == "plan_itinerary" and pending.action_type == "generate"
    assert "reply yes" in answer.lower()


def test_confirmation_returns_only_allowlisted_generation_tool(db):
    session_id, _ = _active_plan(db)
    profile = db.get(TravelerProfile, session_id)
    agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    call, intent, answer = agent_service._route_itinerary_action("yes", session_id, "en", profile, db)
    assert call.name == "generate_itinerary" and intent == "plan_itinerary" and answer is None
    assert db.get(PendingTripAction, session_id) is None


def test_cancel_confirmation_discards_pending_plan(db):
    session_id, _ = _active_plan(db)
    profile = db.get(TravelerProfile, session_id)
    agent_service._route_itinerary_action("Plan my trip", session_id, "en", profile, db)
    call, intent, answer = agent_service._route_itinerary_action("no", session_id, "en", profile, db)
    assert call is None and intent == "clarification" and "cancelled" in answer.lower()
    assert db.get(PendingTripAction, session_id) is None


def test_expired_pending_action_is_not_executed(db):
    session_id = _sid()
    _profile(db, session_id)
    db.add(PendingTripAction(
        session_id=session_id, action_type="generate", payload={"session_id": session_id},
        created_at=datetime.now(timezone.utc) - timedelta(minutes=20),
    ))
    db.commit()
    call, _, _ = agent_service._route_itinerary_action("yes", session_id, "en", db.get(TravelerProfile, session_id), db)
    assert call is None


# Cases 29–34: removals and additions are matched to active/saved itinerary records.
def test_remove_without_active_plan_returns_clear_message(db):
    call, intent, answer = agent_service._route_itinerary_action("remove Karnak", _sid(), "en", None, db)
    assert call is None and intent == "modify_itinerary" and "no saved itinerary" in answer.lower()


def test_remove_without_place_name_requests_clarification(db):
    session_id, _ = _active_plan(db)
    call, intent, answer = agent_service._route_itinerary_action(
        "Remove a place", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    assert call is None and intent == "modify_itinerary" and "which place" in answer.lower()


def test_remove_named_stop_is_queued_for_confirmation(db):
    session_id, active = _active_plan(db)
    first = active.days[0].stops[0]
    call, intent, answer = agent_service._route_itinerary_action(
        f"Remove {first.name_en} from my plan", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    pending = db.get(PendingTripAction, session_id)
    assert call is None and intent == "modify_itinerary"
    assert pending.payload["changes"]["exclude_attraction_ids"] == [first.attraction_id]
    assert "reply yes" in answer.lower()


def test_completed_stop_is_not_offered_for_removal(db):
    session_id, active = _active_plan(db)
    completed_id = active.days[0].stops[0].attraction_id
    itinerary_service.update_progress(db, session_id, __import__("app.schemas", fromlist=["ItineraryProgressUpdate"]).ItineraryProgressUpdate(
        completed_attraction_ids=[completed_id],
    ))
    active = itinerary_service.get_active(db, session_id)
    completed_name = next(stop.name_en for stop in active.days[0].stops if stop.attraction_id == completed_id)
    call, _, answer = agent_service._route_itinerary_action(
        f"Remove {completed_name}", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    assert call is None and "which place" in answer.lower()


def test_add_same_city_saved_place_routes_to_replan(db):
    session_id, active = _active_plan(db, attraction_ids=("GIZ001",))
    itinerary_service.save_place(db, session_id, "GIZ002")
    call, intent, answer = agent_service._route_itinerary_action(
        "Add Great Sphinx to my plan", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    assert call.name == "replan_itinerary" and intent == "modify_itinerary" and answer is None
    assert call.arguments["changes"]["include_attraction_ids"] == ["GIZ002"]


def test_add_out_of_city_saved_place_is_rejected(db):
    session_id, _ = _active_plan(db, attraction_ids=("GIZ001",))
    itinerary_service.save_place(db, session_id, "ALX001")
    call, intent, answer = agent_service._route_itinerary_action(
        "Add Bibliotheca Alexandrina to my plan", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    assert call is None and intent == "modify_itinerary" and "same city" in answer.lower()


def test_replan_request_routes_to_replan_tool(db):
    session_id, _ = _active_plan(db)
    call, intent, answer = agent_service._route_itinerary_action(
        "Replan my itinerary because a site closed", session_id, "en", db.get(TravelerProfile, session_id), db,
    )
    assert call.name == "replan_itinerary" and intent == "modify_itinerary" and answer is None


# Cases 35–40: registered tools and full conversation response remain integrated.
def test_registry_contains_only_local_search_and_itinerary_writes():
    assert set(agent_service.TOOL_REGISTRY) == {
        "load_traveler_profile", "search_travel_knowledge", "generate_itinerary", "replan_itinerary",
    }


def test_run_turn_returns_plan_intent_and_itinerary(db):
    session_id = _saved_profile(db)
    turn = agent_service.run_turn(
        message="Plan my trip", language="en", session_id=session_id, history=[], db=db,
    )
    assert turn.intent == "plan_itinerary" and turn.itinerary is not None
    assert "generate_itinerary" in turn.tool_calls


def test_run_turn_confirmation_executes_replacement(db):
    session_id, _ = _active_plan(db, attraction_ids=("GIZ001",))
    agent_service.run_turn(message="Plan my trip", language="en", session_id=session_id, history=[], db=db)
    turn = agent_service.run_turn(message="yes", language="en", session_id=session_id, history=[], db=db)
    assert turn.itinerary is not None and turn.intent == "plan_itinerary"


def test_chat_response_persists_tool_calls_and_itinerary(db):
    session_id = _saved_profile(db)
    response = conversation_service.send_message(db, ChatRequest(session_id=session_id, message="Plan my trip"))
    state = conversation_service.get_state(db, session_id)
    assert response.itinerary is not None
    assert "generate_itinerary" in response.tool_calls
    assistant = next(message for message in reversed(state.messages) if message.role == "assistant")
    assert "generate_itinerary" in assistant.tool_calls


def test_factual_question_does_not_trigger_itinerary_write(db):
    session_id = _sid()
    _profile(db, session_id)
    turn = agent_service.run_turn(
        message="Tell me about Karnak Temple", language="en", session_id=session_id, history=[], db=db,
    )
    assert turn.itinerary is None
    assert "generate_itinerary" not in turn.tool_calls


def test_cancelled_pending_action_does_not_overwrite_active_plan(db):
    session_id, before = _active_plan(db, attraction_ids=("GIZ001",))
    agent_service.run_turn(message="Plan my trip", language="en", session_id=session_id, history=[], db=db)
    agent_service.run_turn(message="no", language="en", session_id=session_id, history=[], db=db)
    after = itinerary_service.get_active(db, session_id)
    assert after.itinerary_id == before.itinerary_id
