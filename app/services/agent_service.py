"""Conversational agent: intent routing for POST /api/v1/chat.

    plan_itinerary   "Plan 3 days in Luxor, relaxed"      -> itinerary_service.generate_itinerary
    modify_itinerary "What if Karnak is closed?" (active)  -> itinerary_service.replan_itinerary
    clarification    a plan request with no destination   -> ask where / how many days
    qa_factual       everything else                       -> Phase 2 two-tier RAG (unchanged)

Intent detection is deterministic (cue words + what the message actually changed), so routing
never depends on an LLM and costs no quota. The LLM (if configured) only phrases summaries.
"""
from __future__ import annotations

import time
from typing import Optional, Tuple

from sqlmodel import Session

from app.schemas import ChatRequest, ChatResponse, ItineraryResponse, TravelerSession
from app.services import analytics_service, itinerary_service, llm_service, rag_service, session_service
from app.services.query_parsing import normalize
from app.services.session_service import QUESTION_START_RE, ExtractedConstraints

CLARIFY = {
    "en": ("I'd love to plan your trip! Which Egyptian destination would you like to visit "
           "(for example Cairo, Giza, Luxor, Aswan, Alexandria or South Sinai), and how many days do you have?"),
    "ar": ("يسعدني تخطيط رحلتك! أي وجهة في مصر تود زيارتها (مثل القاهرة أو الجيزة أو الأقصر أو أسوان "
           "أو الإسكندرية أو جنوب سيناء)، وكم يومًا لديك؟"),
}


def _itin_city(itin: ItineraryResponse) -> Optional[str]:
    return itinerary_service.resolve_trip_city(itin.destination_city) or itin.destination_city


def classify_intent(s: TravelerSession, ex: ExtractedConstraints, message: str) -> str:
    itin = s.active_itinerary
    is_question = bool(QUESTION_START_RE.search(normalize(message)))
    new_city = bool(ex.city and itin is not None and ex.city != _itin_city(itin))
    if itin is not None and not new_city and ex.changes_plan and not is_question:
        return "modify_itinerary"
    if ex.plan_cue or (ex.city and ex.num_days):
        return "plan_itinerary" if (ex.city or s.destination_city) else "clarification"
    if s.awaiting_destination and ex.city:
        return "plan_itinerary"        # answer to our "which destination?" question
    if itin is None and ex.changes_plan and not is_question:
        # Preferences without a destination yet ("we are Egyptian, 3 days, relaxed")
        return "plan_itinerary" if s.destination_city else "clarification"
    return "qa_factual"


def _prefs_from_session(s: TravelerSession, ex: ExtractedConstraints) -> itinerary_service.TripPreferences:
    overrides = {ex.target_day: ex.start_time} if ex.start_time and ex.target_day else {}
    return itinerary_service.TripPreferences(
        city=s.destination_city, num_days=s.num_days, pace=s.pace, visitor_group=s.visitor_group,
        interests=list(s.interests), language=s.language, day_start_time=s.day_start_time,
        day_start_overrides=overrides, start_date=ex.start_date,
        max_budget_egp_per_day=s.max_budget_egp_per_day, excluded_ids=set(s.excluded_attraction_ids),
    )


def _plan(db: Session, s: TravelerSession, ex: ExtractedConstraints) -> Tuple[ItineraryResponse, str, str]:
    itin = itinerary_service.generate_itinerary(db, _prefs_from_session(s, ex))
    session_service.save_itinerary(itin, s.session_id)
    text, provider = llm_service.summarize_itinerary(itin)
    return itin, text, provider


def _modify(db: Session, s: TravelerSession, ex: ExtractedConstraints) -> Tuple[ItineraryResponse, str, str]:
    current = s.active_itinerary
    new, changes = itinerary_service.replan_itinerary(
        db, current,
        closed_attraction_ids=ex.excluded_ids,
        new_day_start_time=ex.start_time,
        target_day=ex.target_day or (1 if ex.start_time else None),
        pace=ex.pace, num_days=ex.num_days, visitor_group=ex.visitor_group,
        language=s.language, excluded_ids=s.excluded_attraction_ids,
    )
    if ex.start_time and not ex.target_day:
        pass  # session.day_start_time already updated; day 1 was retimed above
    session_service.save_itinerary(new, s.session_id)
    text, provider = llm_service.summarize_itinerary(new, changes)
    return new, text, provider


def _qa(db: Session, req: ChatRequest, s: TravelerSession, language: str) -> ChatResponse:
    query = req.message
    # Session context: "which museums are worth it?" while planning Luxor -> search Luxor.
    if s.active_itinerary is not None and s.destination_city:
        cat = rag_service._catalog()
        f = rag_service.extract_filters(query, cat.cities, cat.categories)
        if not f.city_label and not cat.matcher.match(query) and rag_service.LIST_CUES_RE.search(normalize(query)):
            query = f"{query} in {s.destination_city}"
    key = rag_service.cache_key(query, language)
    cached = rag_service.cache_get(key)
    if cached is not None:
        return cached.model_copy(update={"session_id": req.session_id, "cache_hit": True})
    result = rag_service.retrieve(query, language, db)
    answer, provider = llm_service.generate_answer(result)
    response = ChatResponse(
        session_id=req.session_id, detected_language=language, intent="qa_factual",
        assistant_message=answer, referenced_attractions=result.attractions,
        data_tier_used=result.tier, supplementary_sources=result.unverified_sources(),
        llm_provider=provider, cache_hit=False, latency_ms=0,
    )
    rag_service.cache_put(key, response, result.attraction_ids)
    return response


EVENT_FOR_INTENT = {"plan_itinerary": "itinerary_plan", "modify_itinerary": "itinerary_replan"}


def handle_chat(db: Session, req: ChatRequest) -> ChatResponse:
    started = time.perf_counter()
    s, ex = session_service.update_session_from_message(req.session_id, req.message, req.preferred_language)
    language = s.language
    session_service.record_turn(req.session_id, "user", req.message)
    intent = classify_intent(s, ex, req.message)

    s.awaiting_destination = intent == "clarification"
    session_service.save_session(s)
    if intent == "clarification":
        response = ChatResponse(session_id=req.session_id, detected_language=language, intent="clarification",
                                assistant_message=CLARIFY[language], data_tier_used="none", latency_ms=0)
    elif intent in ("plan_itinerary", "modify_itinerary"):
        if intent == "modify_itinerary":
            itin, text, provider = _modify(db, s, ex)
        else:
            itin, text, provider = _plan(db, s, ex)
        response = ChatResponse(session_id=req.session_id, detected_language=language, intent=intent,
                                assistant_message=text, itinerary=itin, data_tier_used="verified",
                                llm_provider=provider, latency_ms=0)
    else:
        response = _qa(db, req, s, language)

    response.latency_ms = int((time.perf_counter() - started) * 1000)
    session_service.record_turn(req.session_id, "assistant", response.assistant_message)
    stop_ids = [st.attraction_id for d in response.itinerary.days for st in d.stops] if response.itinerary else []
    analytics_service.log_event(
        session_id=req.session_id,
        event_type=EVENT_FOR_INTENT.get(response.intent, "chat_qa"),
        language=language,
        data_tier_used=response.data_tier_used,
        city=_city_of(response, s),
        attraction_ids=stop_ids or [a.attraction_id for a in response.referenced_attractions],
        cache_hit=response.cache_hit,
        latency_ms=response.latency_ms,
    )
    return response


def _city_of(r: ChatResponse, s: TravelerSession) -> Optional[str]:
    if r.itinerary is not None:
        return s.destination_city
    if r.referenced_attractions:
        return r.referenced_attractions[0].city
    if r.supplementary_sources:
        return r.supplementary_sources[0].city
    return None
