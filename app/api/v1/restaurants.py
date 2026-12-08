"""Community-sourced restaurant and café search."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app.schemas import RestaurantSearchResponse
from app.services import restaurant_service

router = APIRouter(prefix="/api/v1/restaurants", tags=["restaurants"])


@router.get("", response_model=RestaurantSearchResponse)
def search_restaurants(
    city: str = Query(..., min_length=2, max_length=40),
    category: str = Query("all"),
    query: Optional[str] = Query(None, max_length=100),
    limit: int = Query(40, ge=1, le=restaurant_service.MAX_RESULTS),
) -> RestaurantSearchResponse:
    try:
        return restaurant_service.search_restaurants(city, category, query, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except restaurant_service.RestaurantProviderError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
