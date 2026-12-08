"""Forty-one cases for API access, root links, and request middleware behavior.

Run with:
    .venv\\Scripts\\python.exe -m pytest -v tests\\test_backend_middleware.py
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.core import middleware
from app.core.middleware import RequestContextMiddleware, api_key_is_valid
from app.main import app as rehlaguide_app


@pytest.mark.parametrize(("provided", "expected"), [
    ("correct-key", "correct-key"),
    ("x", "x"),
    ("123456", "123456"),
    ("a" * 128, "a" * 128),
    ("مفتاح", "مفتاح"),
])
def test_matching_keys_are_accepted(provided, expected):
    assert api_key_is_valid(provided, expected) is True


@pytest.mark.parametrize("expected", ["secret", "token", "x", "a" * 128, "مفتاح"])
def test_missing_keys_are_rejected_when_configured(expected):
    assert api_key_is_valid(None, expected) is False


@pytest.mark.parametrize(("provided", "expected"), [
    ("wrong", "right"), ("secret ", "secret"), ("Secret", "secret"),
    ("", "configured"), ("configured", "configured "),
])
def test_nonmatching_keys_are_rejected(provided, expected):
    assert api_key_is_valid(provided, expected) is False


@pytest.mark.parametrize(("provided", "expected"), [
    (None, None), ("", None), ("any", None), ("secret", None), ("  ", None),
])
def test_unconfigured_api_key_keeps_local_development_open(provided, expected):
    assert api_key_is_valid(provided, expected) is True


@pytest.mark.parametrize(("provided", "expected"), [
    ("a", "A"), ("key", "KEY"), ("É", "é"), (" secret", "secret"), ("secret", "secret "),
])
def test_key_comparison_is_exact_and_case_sensitive(provided, expected):
    assert api_key_is_valid(provided, expected) is False


@pytest.mark.parametrize(("provided", "expected"), [
    ("k" * 256, "k" * 256),
    ("旅" * 64, "旅" * 64),
    ("key-with-dashes", "key-with-dashes"),
    ("a.b_c", "a.b_c"),
    ("0", "0"),
])
def test_long_and_unicode_keys_compare_safely(provided, expected):
    assert api_key_is_valid(provided, expected) is True


@pytest.mark.parametrize(("provided", "expected"), [
    ("a" * 255, "a" * 256),
    ("旅" * 63, "旅" * 64),
    ("key-with-dash", "key-with-dashes"),
    ("a.b-c", "a.b_c"),
    ("1", "0"),
])
def test_near_matching_keys_are_rejected(provided, expected):
    assert api_key_is_valid(provided, expected) is False


def test_api_root_explains_where_to_go_instead_of_returning_404():
    response = TestClient(rehlaguide_app).get("/")
    assert response.status_code == 200
    assert response.json() == {
        "service": "RehlaGuide API",
        "message": "The API is running.",
        "docs": "/docs",
        "health": "/health",
        "streamlit": "http://localhost:8501",
    }


@pytest.mark.parametrize(("expected", "provided", "path", "status", "request_id"), [
    ("secret", None, "/api/v1/check", 401, None),
    ("secret", "wrong", "/api/v1/check", 401, None),
    ("secret", "secret", "/api/v1/check", 200, "client-id-7"),
    (None, None, "/api/v1/check", 200, None),
    ("secret", "secret", "/health", 200, "bad id"),
])
def test_middleware_enforces_api_key_and_returns_safe_request_context(
    monkeypatch, expected, provided, path, status, request_id,
):
    monkeypatch.setattr(middleware, "get_settings", lambda: SimpleNamespace(api_access_key=expected))
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)
    app.get("/api/v1/check")(lambda: {"ok": True})
    app.get("/health")(lambda: {"ok": True})
    headers = {}
    if provided is not None:
        headers["X-API-Key"] = provided
    if request_id is not None:
        headers["X-Request-ID"] = request_id

    response = TestClient(app).get(path, headers=headers)
    assert response.status_code == status
    assert response.headers.get("X-Request-ID")
    assert response.headers.get("X-Process-Time-Ms", "").isdigit()
    if request_id == "client-id-7":
        assert response.headers["X-Request-ID"] == request_id
