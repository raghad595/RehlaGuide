"""HTTP client for the RehlaGuide FastAPI backend.

The frontend talks to the backend ONLY through this module (never imports app/*).
Base URL: env var API_BASE_URL (default http://127.0.0.1:8000).

Every function returns the parsed JSON (dicts/lists shaped exactly like app/schemas.py) or
raises ApiError with a `code` the UI translates via i18n:
    backend_down | timeout | not_found | bad_request | server_error
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
CHAT_TIMEOUT_S = 90.0      # chat may call an LLM
DEFAULT_TIMEOUT_S = 20.0


class ApiError(Exception):
    def __init__(self, code: str, detail: str = "", status: Optional[int] = None):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail, self.status = code, detail, status


def base_url() -> str:
    return os.environ.get("API_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def _default_factory(timeout: float) -> httpx.Client:
    return httpx.Client(base_url=base_url(), timeout=httpx.Timeout(timeout, connect=5.0))


_client_factory: Callable[[float], httpx.Client] = _default_factory


def set_client_factory(factory: Optional[Callable[[float], httpx.Client]]) -> None:
    """Tests inject e.g. `lambda t: TestClient(app)`; None restores the real HTTP client."""
    global _client_factory
    _client_factory = factory or _default_factory


def _request(method: str, path: str, *, timeout: float = DEFAULT_TIMEOUT_S, **kwargs) -> Any:
    try:
        with _client_factory(timeout) as client:
            r = client.request(method, path, **kwargs)
    except httpx.ConnectError as exc:
        raise ApiError("backend_down", f"{base_url()} ({exc})") from exc
    except httpx.TimeoutException as exc:
        raise ApiError("timeout", path) from exc
    except httpx.HTTPError as exc:
        raise ApiError("backend_down", str(exc)) from exc
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        code = "not_found" if r.status_code == 404 else "bad_request" if r.status_code < 500 else "server_error"
        raise ApiError(code, str(detail)[:500], r.status_code)
    return r.json()


def _clean(params: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in params.items() if v not in (None, "", [])}


# --------------------------------------------------------------------------- endpoints
def check_health() -> bool:
    """True if GET /health answers {"status": "ok"}; never raises."""
    try:
        return _request("GET", "/health", timeout=3.0).get("status") == "ok"
    except ApiError:
        return False


def send_chat(session_id: str, message: str, preferred_language: Optional[str] = None) -> Dict[str, Any]:
    body = _clean({"session_id": session_id, "message": message, "preferred_language": preferred_language})
    return _request("POST", "/api/v1/chat", json=body, timeout=CHAT_TIMEOUT_S)


def generate_itinerary(payload: Dict[str, Any]) -> Dict[str, Any]:
    """payload = ItineraryGenerateRequest fields (city, days, pace, visitor_group, interests,
    language, day_start_time, start_date, max_budget_egp_per_day, excluded_attraction_ids, session_id)."""
    return _request("POST", "/api/v1/itineraries/generate", json=_clean(payload), timeout=CHAT_TIMEOUT_S)


def replan_itinerary(payload: Dict[str, Any]) -> Dict[str, Any]:
    """payload = ItineraryReplanRequest fields. Returns {"itinerary": ..., "changes_explanation": ...}."""
    return _request("POST", "/api/v1/itineraries/replan", json=_clean(payload), timeout=CHAT_TIMEOUT_S)


def get_session_itinerary(session_id: str) -> Optional[Dict[str, Any]]:
    """SessionStateResponse {session_id, preferences, active_itinerary}, or None if unknown session."""
    try:
        return _request("GET", f"/api/v1/itineraries/session/{session_id}")
    except ApiError as e:
        if e.code == "not_found":
            return None
        raise


def list_attractions(city: Optional[str] = None, category: Optional[str] = None,
                     is_open: Optional[bool] = None) -> List[Dict[str, Any]]:
    return _request("GET", "/api/v1/attractions", params=_clean({"city": city, "category": category,
                                                                   "is_open": is_open}))


def get_attraction_detail(attraction_id: str) -> Dict[str, Any]:
    return _request("GET", f"/api/v1/attractions/{attraction_id}")


def update_attraction_status(attraction_id: str, is_open: bool, closure_reason: Optional[str] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"is_open": is_open}
    if not is_open and closure_reason:
        body["closure_reason"] = closure_reason
    return _request("PATCH", f"/api/v1/attractions/{attraction_id}/status", json=body)


def get_analytics_summary() -> Dict[str, Any]:
    return _request("GET", "/api/v1/analytics/summary")
