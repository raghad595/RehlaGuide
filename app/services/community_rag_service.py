"""Local Qdrant semantic ranking for community place suggestions."""
from __future__ import annotations

from typing import Sequence

from app.services import community_vector_store, vector_store

COMMUNITY_COLLECTION = "rehlaguide_community_places"


def rank_place_ids(
    query: str, city: str, categories: Sequence[str], language: str, limit: int = 20,
) -> list[str]:
    """Rank local community records; return no ids when the index is unavailable."""
    client = community_vector_store.get_client()
    if not client.collection_exists(COMMUNITY_COLLECTION):
        return []
    from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue

    conditions = [
        FieldCondition(key="city", match=MatchValue(value=city)),
        FieldCondition(key="language", match=MatchValue(value=language)),
    ]
    if categories:
        conditions.append(FieldCondition(key="category", match=MatchAny(any=list(categories))))
    with vector_store.search_lock:
        vector = vector_store.embed_query(query)
        points = client.query_points(
            COMMUNITY_COLLECTION, query=vector, query_filter=Filter(must=conditions),
            limit=limit, with_payload=True,
        ).points
    ranked: list[str] = []
    seen = set()
    for point in points:
        payload = point.payload or {}
        place_id = payload.get("place_id")
        if place_id and place_id not in seen:
            ranked.append(place_id)
            seen.add(place_id)
    return ranked
