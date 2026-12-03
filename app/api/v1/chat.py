"""HTTP adapter for persistent chat turns, session history, and traveler preferences."""
from fastapi import APIRouter, Depends, Response
from sqlmodel import Session

from app.db.database import get_session
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationStateResponse,
    TravelerProfileResponse,
    TravelerProfileUpdate,
)
from app.services import conversation_service

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
def chat(req: ChatRequest, session: Session = Depends(get_session)) -> ChatResponse:
    return conversation_service.send_message(session, req)


@router.get("/{session_id}", response_model=ConversationStateResponse)
def get_conversation(
    session_id: str, session: Session = Depends(get_session),
) -> ConversationStateResponse:
    return conversation_service.get_state(session, session_id)


@router.patch("/{session_id}/profile", response_model=TravelerProfileResponse)
def update_traveler_profile(
    session_id: str,
    changes: TravelerProfileUpdate,
    session: Session = Depends(get_session),
) -> TravelerProfileResponse:
    return conversation_service.update_profile(session, session_id, changes)


@router.delete("/{session_id}/messages", status_code=204)
def clear_conversation_messages(
    session_id: str, session: Session = Depends(get_session),
) -> Response:
    conversation_service.clear_messages(session, session_id)
    return Response(status_code=204)
