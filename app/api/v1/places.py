"""Community-sourced place discovery for destination pages and maps."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.schemas import CommunityPlaceSearchResponse
from app.services import community_place_service

router = APIRouter(prefix="/api/v1/places", tags=["places"])


@router.get("/community", response_model=CommunityPlaceSearchResponse)
def search_community_places(
    city: str = Query(..., min_length=2, max_length=40),
    category: str = Query("all"),
    query: Optional[str] = Query(None, max_length=100),
    refresh: bool = Query(False),
) -> CommunityPlaceSearchResponse:
    try:
        return community_place_service.search_places(city, category, query, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except community_place_service.CommunityPlaceProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
