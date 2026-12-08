"""Forty cases for the Streamlit-to-FastAPI chat client.

Run with:
    .venv\Scripts\python.exe -m pytest -v tests\test_frontend_api_client.py
"""
import httpx
import pytest

from app.schemas import ChatRequest
from frontend import backend_client as client


@pytest.mark.parametrize(("configured", "expected"), [
    ("http://localhost:8000", "http://localhost:8000"),
    ("http://localhost:8001/", "http://localhost:8001"),
    ("http://127.0.0.1:8001///", "http://127.0.0.1:8001"),
    ("https://api.example.test/", "https://api.example.test"),
    ("http://api:8000/", "http://api:8000"),
    ("http://localhost", "http://localhost"),
    ("https://example.test/v1/", "https://example.test/v1"),
    ("http://192.168.1.2:8000/", "http://192.168.1.2:8000"),
    ("http://[::1]:8000/", "http://[::1]:8000"),
    ("custom://service///", "custom://service"),
])
def test_api_base_url_trims_trailing_slashes(monkeypatch, configured, expected):
    monkeypatch.setenv("API_BASE_URL", configured)
    assert client.api_base_url() == expected


@pytest.mark.parametrize(("key", "expected"), [
    ("", {}), (" ", {}), ("secret", {"X-API-Key": "secret"}),
    (" key ", {"X-API-Key": "key"}), ("0", {"X-API-Key": "0"}),
    ("مفتاح", {"X-API-Key": "مفتاح"}), ("a.b-c_1", {"X-API-Key": "a.b-c_1"}),
    ("\t", {}), ("x" * 128, {"X-API-Key": "x" * 128}),
    ("key\n", {"X-API-Key": "key"}),
])
def test_api_key_header_is_optional_and_trimmed(monkeypatch, key, expected):
    monkeypatch.setenv("API_ACCESS_KEY", key)
    assert client.api_headers() == expected


@pytest.mark.parametrize("answer", [
    "Karnak", "Abu Simbel", "Karnak opens at 06:00", "No match",
    "تمبل الأقصر", "مرحبا", "Saved itinerary", "Ask about a place",
    "Verified source found", "Try another question",
])
def test_successful_response_is_validated_as_chat_contract(monkeypatch, answer):
    captured = {}
    body = {
        "session_id": "ui-client-test",
        "detected_language": "en",
        "intent": "qa_factual",
        "assistant_message": answer,
        "latency_ms": 5,
        "tool_calls": [],
    }

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(client.httpx, "post", fake_post)
    reply = client.send_chat(ChatRequest(
        session_id="ui-client-test", message="Tell me about Karnak", preferred_language="en",
    ))
    assert reply.assistant_message == answer
    assert captured["url"].endswith("/api/v1/chat")
    assert captured["kwargs"]["json"]["session_id"] == "ui-client-test"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 408, 422, 429, 500, 502, 503])
def test_http_failures_are_reported_as_backend_unavailable(monkeypatch, status):
    request = httpx.Request("POST", "http://test/api/v1/chat")

    def fake_post(url, **kwargs):
        return httpx.Response(status, json={"detail": "error"}, request=request)

    monkeypatch.setattr(client.httpx, "post", fake_post)
    with pytest.raises(client.BackendUnavailable, match="API is unavailable"):
        client.send_chat(ChatRequest(
            session_id="ui-client-test", message="hello", preferred_language="en",
        ))
