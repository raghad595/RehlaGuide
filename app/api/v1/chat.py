from fastapi import APIRouter, Depends, Request
from sqlmodel import Session

from app.db.database import get_session
from app.schemas import ChatRequest, ChatResponse
from app.services import agent_service

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post("", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request, session: Session = Depends(get_session)) -> ChatResponse:
    """Conversational agent: Q&A (two-tier RAG), plan an itinerary, modify it, or ask to clarify."""
    response = agent_service.handle_chat(session, req)
    if response.intent == "qa_factual":   # only Q&A answers are cached -> X-Cache header
        request.state.cache_status = "HIT" if response.cache_hit else "MISS"
    return response
