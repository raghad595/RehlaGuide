"""Forty offline checks for provider selection and configured Gemini model routing.

Run with:
    .venv\\Scripts\\python.exe -m pytest -v tests\\test_llm_provider_contract.py
"""
from itertools import product
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.services import llm_service


PROVIDER_CASES = list(product(
    ("gemini", "groq", "none", "auto"),
    (False, True),
    (False, True),
))
MODEL_NAMES = [
    "gemini-3.5-flash",
    "gemini-test-alpha",
    "gemini-test-beta",
    "gemini-2.0-flash",
    "custom-model-1",
    "custom-model-2",
    "custom-model-3",
]


def _settings(provider, has_gemini_key, has_groq_key, gemini_model="gemini-3.5-flash"):
    return SimpleNamespace(
        llm_provider=provider,
        gemini_api_key="gemini-test-key" if has_gemini_key else None,
        groq_api_key="groq-test-key" if has_groq_key else None,
        gemini_model=gemini_model,
        groq_model="groq-test-model",
        llm_timeout_seconds=1.0,
        llm_temperature=0.2,
    )


def _expected_provider(provider, has_gemini_key, has_groq_key):
    if provider == "none":
        return "deterministic"
    if provider == "gemini":
        return "gemini" if has_gemini_key else "deterministic"
    if provider == "groq":
        return "groq" if has_groq_key else "deterministic"
    if has_gemini_key:
        return "gemini"
    if has_groq_key:
        return "groq"
    return "deterministic"


@pytest.mark.parametrize(("provider", "has_gemini_key", "has_groq_key"), PROVIDER_CASES)
def test_provider_resolution_respects_mode_and_available_keys(
    monkeypatch, provider, has_gemini_key, has_groq_key,
):
    monkeypatch.setattr(
        llm_service, "get_settings",
        lambda: _settings(provider, has_gemini_key, has_groq_key),
    )
    assert llm_service.resolve_provider() == _expected_provider(
        provider, has_gemini_key, has_groq_key,
    )


@pytest.mark.parametrize(("provider", "has_gemini_key", "has_groq_key"), PROVIDER_CASES)
def test_provider_chain_keeps_groq_out_of_gemini_mode(
    monkeypatch, provider, has_gemini_key, has_groq_key,
):
    monkeypatch.setattr(
        llm_service, "get_settings",
        lambda: _settings(provider, has_gemini_key, has_groq_key),
    )
    expected = _expected_provider(provider, has_gemini_key, has_groq_key)
    chain = [] if expected == "deterministic" else [expected]
    if provider == "auto" and expected == "gemini" and has_groq_key:
        chain.append("groq")
    assert llm_service.provider_chain() == chain


@pytest.mark.parametrize("model_name", MODEL_NAMES)
def test_gemini_request_uses_the_configured_model_without_network(
    monkeypatch, model_name,
):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        @staticmethod
        def json():
            return {"candidates": [{"content": {"parts": [{"text": "grounded reply"}]}}]}

    class FakeClient:
        def __init__(self, timeout):
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        @staticmethod
        def post(url, **_kwargs):
            captured["url"] = url
            return FakeResponse()

    monkeypatch.setattr(llm_service, "httpx", SimpleNamespace(Client=FakeClient))
    monkeypatch.setattr(
        llm_service, "get_settings",
        lambda: _settings("gemini", True, False, gemini_model=model_name),
    )

    assert llm_service._call_provider("gemini", "system", "question") == "grounded reply"
    assert captured["url"].endswith(f"/models/{model_name}:generateContent")


def test_application_default_provider_is_gemini():
    assert Settings.model_fields["llm_provider"].default == "gemini"
