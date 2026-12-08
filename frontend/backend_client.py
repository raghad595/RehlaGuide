"""Small HTTP client for Streamlit-to-FastAPI conversations."""
from __future__ import annotations

import os
from typing import Optional

import httpx

from app.schemas import ChatRequest, ChatResponse


class BackendUnavailable(RuntimeError):
    pass


def api_base_url() -> str:
    return os.getenv("API_BASE_URL", "http://127.0.0.1:8001").rstrip("/")


def api_headers() -> dict[str, str]:
    key = os.getenv("API_ACCESS_KEY", "").strip()
    return {"X-API-Key": key} if key else {}


def send_chat(request: ChatRequest) -> ChatResponse:
    try:
        response = httpx.post(
            f"{api_base_url()}/api/v1/chat",
            json=request.model_dump(mode="json"),
            headers=api_headers(),
            timeout=httpx.Timeout(float(os.getenv("API_TIMEOUT_SECONDS", "90"))),
        )
        response.raise_for_status()
        return ChatResponse.model_validate(response.json())
    except (httpx.HTTPError, ValueError) as exc:
        raise BackendUnavailable(
            "The RehlaGuide API is unavailable. Start app.main on API_BASE_URL and try again."
        ) from exc
