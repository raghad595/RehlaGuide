import time

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from app.db.database import get_session
from app.schemas import (
    ItineraryGenerateRequest, ItineraryReplanRequest, ItineraryReplanResponse, ItineraryResponse,
    SessionStateResponse,
)
from app.services import analytics_service, itinerary_service, session_service

router = APIRouter(prefix="/api/v1/itineraries", tags=["itineraries"])


def _stop_ids(itin: ItineraryResponse):
    return [s.attraction_id for d in itin.days for s in d.stops]


@router.post("/generate", response_model=ItineraryResponse)
def generate(req: ItineraryGenerateRequest, db: Session = Depends(get_session)) -> ItineraryResponse:
    started = time.perf_counter()
    city = itinerary_service.resolve_trip_city(req.city)
    if not city:
        raise HTTPException(422, f"Unknown destination '{req.city}'. Try one of: "
                                 f"{', '.join(itinerary_service.TRIP_CITIES)}")
    prefs = itinerary_service.TripPreferences(
        city=city, num_days=req.days, pace=req.pace, visitor_group=req.visitor_group,
        interests=req.interests, language=req.language, day_start_time=req.day_start_time,
        start_date=req.start_date, max_budget_egp_per_day=req.max_budget_egp_per_day,
        excluded_ids={i.upper() for i in req.excluded_attraction_ids},
    )
    itin = itinerary_service.generate_itinerary(db, prefs)
    session_service.save_itinerary(itin, req.session_id)
    if req.session_id:  # keep the session's preferences in sync with the structured request
        s = session_service.get_session(req.session_id)
        s.destination_city, s.num_days, s.pace, s.visitor_group = city, req.days, req.pace, req.visitor_group
        s.language, s.day_start_time, s.interests = req.language, req.day_start_time, list(req.interests)
        s.max_budget_egp_per_day = req.max_budget_egp_per_day
        s.excluded_attraction_ids = sorted(prefs.excluded_ids)
        session_service.save_session(s)
    analytics_service.log_event(
        session_id=req.session_id or "api", event_type="itinerary_plan", language=req.language,
        city=city, attraction_ids=_stop_ids(itin), latency_ms=int((time.perf_counter() - started) * 1000))
    return itin


@router.post("/replan", response_model=ItineraryReplanResponse)
def replan(req: ItineraryReplanRequest, db: Session = Depends(get_session)) -> ItineraryReplanResponse:
    started = time.perf_counter()
    current = req.current_itinerary
    if current is None and req.itinerary_id:
        current = session_service.get_itinerary(req.itinerary_id)
    if current is None and req.session_id:
        s = session_service.peek_session(req.session_id)
        current = s.active_itinerary if s else None
    if current is None:
        raise HTTPException(404, "No itinerary found: pass current_itinerary, a known itinerary_id, or a session_id with an active plan")
    excluded = []
    if req.session_id and (s := session_service.peek_session(req.session_id)):
        s.excluded_attraction_ids = sorted(set(s.excluded_attraction_ids) | {i.upper() for i in req.closed_attraction_ids})
        excluded = s.excluded_attraction_ids
        for field in ("pace", "visitor_group", "language"):
            if getattr(req, field):
                setattr(s, field, getattr(req, field))
        if req.days:
            s.num_days = req.days
        session_service.save_session(s)
    new, changes = itinerary_service.replan_itinerary(
        db, current, closed_attraction_ids=req.closed_attraction_ids,
        new_day_start_time=req.new_day_start_time, target_day=req.target_day,
        pace=req.pace, num_days=req.days, visitor_group=req.visitor_group, language=req.language,
        excluded_ids=excluded,
    )
    session_service.save_itinerary(new, req.session_id)
    analytics_service.log_event(
        session_id=req.session_id or "api", event_type="itinerary_replan", language=new.language,
        city=itinerary_service.resolve_trip_city(new.destination_city), attraction_ids=_stop_ids(new),
        latency_ms=int((time.perf_counter() - started) * 1000))
    return ItineraryReplanResponse(itinerary=new, changes_explanation=changes)


@router.get("/session/{session_id}", response_model=SessionStateResponse)
def session_state(session_id: str) -> SessionStateResponse:
    s = session_service.peek_session(session_id)
    if s is None:
        raise HTTPException(404, f"Unknown session '{session_id}'")
    return SessionStateResponse(session_id=session_id, preferences=s, active_itinerary=s.active_itinerary)
