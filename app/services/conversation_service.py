"""Conversation persistence and application service shared by HTTP and Streamlit."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import List, Optional

from sqlmodel import Session, delete, select

from app.db.database import init_db
from app.models import ConversationMessage, ConversationSession, TravelerProfile
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationMessageResponse,
    ConversationStateResponse,
    TravelerProfileResponse,
    TravelerProfileUpdate,
)
from app.services import agent_service, analytics_service, rag_service
from app.services.query_parsing import detect_language

MAX_PERSISTED_MESSAGES = 200


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_session(db: Session, session_id: str, language: Optional[str] = None) -> ConversationSession:
    conversation = db.get(ConversationSession, session_id)
    if conversation is None:
        conversation = ConversationSession(session_id=session_id, preferred_language=language)
        db.add(conversation)
        db.flush()
    elif language:
        conversation.preferred_language = language
    return conversation


def _profile_response(profile: Optional[TravelerProfile]) -> Optional[TravelerProfileResponse]:
    if profile is None:
        return None
    return TravelerProfileResponse(
        preferred_language=profile.preferred_language,
        destination=profile.destination,
        trip_days=profile.trip_days,
        travelers=profile.travelers,
        interests=profile.interests or [],
        pace=profile.pace,
        budget=profile.budget,
    )


def _recent_messages(db: Session, session_id: str, limit: int = agent_service.MAX_HISTORY_MESSAGES) -> List[ConversationMessage]:
    rows = db.exec(
        select(ConversationMessage)
        .where(
            ConversationMessage.session_id == session_id,
            ConversationMessage.role.in_(["user", "assistant"]),
        )
        .order_by(ConversationMessage.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def get_state(db: Session, session_id: str) -> ConversationStateResponse:
    init_db()
    profile = db.get(TravelerProfile, session_id)
    rows = db.exec(
        select(ConversationMessage)
        .where(ConversationMessage.session_id == session_id)
        .order_by(ConversationMessage.id)
    ).all()
    return ConversationStateResponse(
        session_id=session_id,
        profile=_profile_response(profile),
        messages=[
            ConversationMessageResponse(
                id=row.id or 0,
                role=row.role,
                content=row.content,
                language=row.language,
                intent=row.intent,
                data_tier=row.data_tier,
                tool_name=row.tool_name,
                referenced_attractions=row.referenced_attractions_json or [],
                referenced_places=row.referenced_places_json or [],
                tool_calls=row.tool_calls_json or [],
                created_at=row.created_at,
            )
            for row in rows
        ],
    )


def update_profile(
    db: Session, session_id: str, changes: TravelerProfileUpdate,
) -> TravelerProfileResponse:
    init_db()
    conversation = _ensure_session(db, session_id)
    profile = db.get(TravelerProfile, session_id)
    if profile is None:
        profile = TravelerProfile(session_id=session_id)
        db.add(profile)
    for field in changes.model_fields_set:
        value = getattr(changes, field)
        if field == "interests" and value is None:
            value = []
        setattr(profile, field, value)
    profile.updated_at = _now()
    if changes.preferred_language:
        conversation.preferred_language = changes.preferred_language
    conversation.updated_at = _now()
    db.commit()
    db.refresh(profile)
    return _profile_response(profile)  # type: ignore[return-value]


def clear_messages(db: Session, session_id: str) -> None:
    init_db()
    conversation = _ensure_session(db, session_id)
    db.exec(delete(ConversationMessage).where(ConversationMessage.session_id == session_id))
    conversation.updated_at = _now()
    db.commit()


def send_message(db: Session, request: ChatRequest) -> ChatResponse:
    init_db()
    started = time.perf_counter()
    conversation = _ensure_session(db, request.session_id)
    profile = db.get(TravelerProfile, request.session_id)
    language = (
        request.preferred_language
        or (profile.preferred_language if profile else None)
        or conversation.preferred_language
        or detect_language(request.message)
    )
    conversation.preferred_language = language
    history = _recent_messages(db, request.session_id)

    # Cache only standalone questions without profile context. Pronoun/follow-up queries
    # are routed through the agent so prior attraction references always participate.
    cache_eligible = (
        profile is None
        and not agent_service.is_context_dependent(request.message)
        and not agent_service.is_itinerary_action(request.message)
        and not agent_service.is_community_places_request(request.message)
    )
    key = rag_service.cache_key(request.message, language)
    cached = rag_service.cache_get(key) if cache_eligible else None

    if cached is not None:
        response: ChatResponse = cached.model_copy(
            update={"session_id": request.session_id, "cache_hit": True}
        )
        if not response.tool_calls:
            response.tool_calls = ["search_travel_knowledge"]
    else:
        outcome = agent_service.run_turn(
            message=request.message,
            language=language,
            session_id=request.session_id,
            history=history,
            db=db,
        )
        result = outcome.retrieval
        response = ChatResponse(
            session_id=request.session_id,
            detected_language=language,
            intent=outcome.intent,
            assistant_message=outcome.answer,
            referenced_attractions=result.attractions,
            referenced_places=outcome.referenced_places,
            data_tier_used=outcome.data_tier_used or result.tier,
            supplementary_sources=result.unverified_sources(),
            llm_provider=outcome.provider,
            cache_hit=False,
            latency_ms=0,
            tool_calls=outcome.tool_calls,
            itinerary=outcome.itinerary,
        )
        if cache_eligible:
            rag_service.cache_put(key, response, result.attraction_ids)

    response.latency_ms = int((time.perf_counter() - started) * 1000)
    # Persist the complete turn in order. Tool summaries are audit records, not prompt
    # history; only user and assistant content is fed back into the language model.
    db.add(ConversationMessage(
        session_id=request.session_id,
        role="user",
        content=request.message,
        language=language,
    ))
    if cached is None:
        for tool_name, summary in outcome.tool_summaries:
            db.add(ConversationMessage(
                session_id=request.session_id,
                role="tool",
                tool_name=tool_name,
                content=summary,
                language=language,
            ))
    db.add(ConversationMessage(
        session_id=request.session_id,
        role="assistant",
        content=response.assistant_message,
        language=language,
        intent=response.intent,
        data_tier=response.data_tier_used,
        referenced_attractions_json=[a.attraction_id for a in response.referenced_attractions],
        referenced_places_json=[
            {"name_en": place.name_en, "name_ar": place.name_ar}
            for place in response.referenced_attractions
        ] + [
            {"name_en": place.name_en or "", "name_ar": place.name_ar or ""}
            for place in response.supplementary_sources
            if place.name_en or place.name_ar
        ] + response.referenced_places,
        tool_calls_json=response.tool_calls,
    ))
    conversation.updated_at = _now()
    db.flush()
    old_ids = db.exec(
        select(ConversationMessage.id)
        .where(ConversationMessage.session_id == request.session_id)
        .order_by(ConversationMessage.id.desc())
        .offset(MAX_PERSISTED_MESSAGES)
    ).all()
    if old_ids:
        db.exec(delete(ConversationMessage).where(ConversationMessage.id.in_(old_ids)))
    db.commit()

    analytics_service.log_event(
        session_id=request.session_id,
        event_type="chat_profile" if response.intent == "clarification" else "chat_qa",
        language=language,
        data_tier_used=response.data_tier_used,
        city=_city_of(response),
        attraction_ids=[a.attraction_id for a in response.referenced_attractions],
        cache_hit=response.cache_hit,
        latency_ms=response.latency_ms,
    )
    return response


def _city_of(response: ChatResponse) -> Optional[str]:
    if response.referenced_attractions:
        return response.referenced_attractions[0].city
    if response.supplementary_sources:
        return response.supplementary_sources[0].city
    return None
