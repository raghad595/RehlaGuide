"""Persistent saved-place and deterministic itinerary endpoints."""
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlmodel import Session

from app.db.database import get_session
from app.schemas import (
    ItineraryGenerateRequest, ItineraryProgressUpdate, ItineraryReplanRequest, ItineraryResponse,
    SavedTripPlaceResponse,
)
from app.services import itinerary_service

router = APIRouter(prefix="/api/v1/itineraries", tags=["itineraries"])


@router.get("/{session_id}/places", response_model=List[str])
def get_saved_places(session_id: str, session: Session = Depends(get_session)) -> List[str]:
    return itinerary_service.list_saved_places(session, session_id)


@router.post("/{session_id}/places/{attraction_id}", response_model=SavedTripPlaceResponse)
def add_saved_place(session_id: str, attraction_id: str, session: Session = Depends(get_session)) -> SavedTripPlaceResponse:
    try:
        return itinerary_service.save_place(session, session_id, attraction_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{session_id}/places/{attraction_id}", status_code=204)
def delete_saved_place(session_id: str, attraction_id: str, session: Session = Depends(get_session)) -> Response:
    itinerary_service.remove_place(session, session_id, attraction_id)
    return Response(status_code=204)


@router.post("", response_model=ItineraryResponse)
def create_itinerary(request: ItineraryGenerateRequest, session: Session = Depends(get_session)) -> ItineraryResponse:
    return itinerary_service.generate(session, request)


@router.get("/{session_id}", response_model=ItineraryResponse)
def get_itinerary(session_id: str, session: Session = Depends(get_session)) -> ItineraryResponse:
    result = itinerary_service.get_active(session, session_id)
    if result is None:
        raise HTTPException(status_code=404, detail="No itinerary has been generated for this session.")
    return result


@router.post("/{session_id}/replan", response_model=ItineraryResponse)
def replan_itinerary(
    session_id: str, changes: ItineraryReplanRequest, session: Session = Depends(get_session),
) -> ItineraryResponse:
    try:
        return itinerary_service.replan(session, session_id, changes)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{session_id}/progress", response_model=ItineraryResponse)
def update_itinerary_progress(
    session_id: str, update: ItineraryProgressUpdate, session: Session = Depends(get_session),
) -> ItineraryResponse:
    try:
        return itinerary_service.update_progress(session, session_id, update)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
