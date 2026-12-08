"""Dedicated local Qdrant store for community places.

Keeping this index in its own folder lets community-place reindexing happen while
the API holds the verified attraction Qdrant folder open.
"""
from __future__ import annotations

import threading

from app.core.config import get_settings
from app.services.vector_store import search_lock

_client = None
_client_lock = threading.Lock()


def get_client():
    global _client
    with _client_lock:
        if _client is None:
            from qdrant_client import QdrantClient

            path = get_settings().community_qdrant_path
            path.mkdir(parents=True, exist_ok=True)
            _client = QdrantClient(path=str(path))
        return _client


def close_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None
