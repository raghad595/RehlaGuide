"""Phase 5: observability headers, health/readiness, analytics telemetry, spike monitor, global error
handling, data-freshness guardrail, deployment files, and the evaluation benchmark end-to-end."""
import json
import logging
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from app.api.v1 import attractions as attractions_api
from app.core.config import get_settings
from app.main import app
from app.middleware import observability
from app.middleware.observability import JsonFormatter, monitor, status_for
from app.services import freshness, rag_service, session_service, vector_store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def clean_state():
    rag_service.invalidate_rag_cache()
    attractions_api.clear_cache()
    session_service.clear_all()
    yield
    rag_service.invalidate_rag_cache()
    attractions_api.clear_cache()


@pytest.fixture
def setting():
    """Temporarily override a Settings attribute (get_settings() is cached)."""
    s, saved = get_settings(), {}

    def _set(**kw):
        for k, v in kw.items():
            saved.setdefault(k, getattr(s, k))
            setattr(s, k, v)
    yield _set
    for k, v in saved.items():
        setattr(s, k, v)


# --------------------------------------------------------------------------- headers
def test_request_id_and_timing_headers(client):
    r = client.get("/api/v1/attractions")
    assert len(r.headers["X-Request-ID"]) == 32
    assert float(r.headers["X-Process-Time-Ms"]) >= 0
    echoed = client.get("/api/v1/attractions", headers={"X-Request-ID": "trace-abc-12345"})
    assert echoed.headers["X-Request-ID"] == "trace-abc-12345"            # propagated from a gateway
    bad = client.get("/api/v1/attractions", headers={"X-Request-ID": "x"})  # invalid -> replaced
    assert bad.headers["X-Request-ID"] != "x"


def test_x_cache_header(client):
    assert client.get("/api/v1/attractions/LXR002").headers["X-Cache"] == "MISS"
    assert client.get("/api/v1/attractions/LXR002").headers["X-Cache"] == "HIT"
    body = {"session_id": "p5-cache", "message": "What are the opening hours of Philae Temple?"}
    assert client.post("/api/v1/chat", json=body).headers["X-Cache"] == "MISS"
    assert client.post("/api/v1/chat", json={**body, "session_id": "p5-cache-2"}).headers["X-Cache"] == "HIT"
    plan = client.post("/api/v1/chat", json={"session_id": "p5-plan", "message": "Plan 1 day in Luxor"})
    assert "X-Cache" not in plan.headers                                   # plans are never cached


# --------------------------------------------------------------------------- health
def test_health_reports_dependencies(client):
    r = client.get("/health")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ok" and body["version"] == "v1"
    assert body["database"] == {"status": "ok", "attractions": 29}
    assert body["qdrant"]["status"] == "ok" and body["qdrant"]["verified_points"] == 174
    assert set(body["cache"]) == {"rag_answer_entries", "rag_answer_capacity", "attraction_detail_entries", "active_sessions"}
    assert {"current_rpm", "peak_rpm", "spike_status"} <= set(body["traffic"])


def test_health_degraded_when_vector_store_is_empty(client, monkeypatch):
    monkeypatch.setattr(vector_store, "collection_point_count", lambda name: 0)
    r = client.get("/health")
    assert r.status_code == 503 and r.json()["status"] == "degraded"
    assert r.json()["qdrant"]["status"] == "error"


# --------------------------------------------------------------------------- analytics & spikes
def test_analytics_summary_new_fields_are_backwards_compatible(client):
    client.post("/api/v1/chat", json={"session_id": "p5-a", "message": "Karnak opening hours"})
    s = client.get("/api/v1/analytics/summary").json()
    for key in ("total_queries", "cache_hit_rate_pct", "top_cities", "tier_distribution"):   # Phase 2 fields
        assert key in s
    assert 0 <= s["p50_latency_ms"] <= s["p95_latency_ms"]
    assert s["spike_status"] in ("normal", "elevated", "spike")
    assert s["current_rpm"] >= 1 and s["peak_rpm"] >= s["current_rpm"]


def test_percentile_nearest_rank():
    from app.services.analytics_service import percentile
    assert percentile([], 95) == 0.0
    assert percentile([10, 20, 30, 40], 50) == 20.0 and percentile([10, 20, 30, 40], 95) == 40.0
    assert percentile(list(range(1, 101)), 95) == 95.0


def test_spike_monitor_soft_limit(client, setting):
    setting(spike_alert_rpm=10, spike_elevated_ratio=0.5)
    monitor.reset()
    assert status_for(0) == "normal" and status_for(5) == "elevated" and status_for(10) == "spike"
    statuses = [client.get("/api/v1/attractions").headers["X-Spike-Status"] for _ in range(12)]
    assert statuses[0] == "normal" and "elevated" in statuses and statuses[-1] == "spike"
    assert all(client.get("/api/v1/attractions").status_code == 200 for _ in range(3))   # never rejected
    summary = client.get("/api/v1/analytics/summary").json()
    assert summary["spike_status"] == "spike" and summary["peak_rpm"] >= 15 and summary["spike_alert_rpm"] == 10
    assert "X-Spike-Status" not in client.get("/health").headers                       # probes don't count
    monitor.reset()


def test_json_log_formatter():
    record = logging.LogRecord("rehlaguide.access", logging.INFO, __file__, 1, "request", None, None)
    record.fields = {"request_id": "abc", "status_code": 200, "latency_ms": 1.5}
    line = json.loads(JsonFormatter().format(record))
    assert line["message"] == "request" and line["request_id"] == "abc" and line["status_code"] == 200
    assert line["timestamp"].endswith("+00:00")


# --------------------------------------------------------------------------- error handling
def test_unhandled_errors_return_clean_json(client):
    def boom():
        raise RuntimeError("secret internal detail /etc/passwd")

    app.add_api_route("/__test_boom", boom, methods=["GET"])
    try:
        r = client.get("/__test_boom", headers={"X-Request-ID": "boom-request-0001"})
    finally:
        app.router.routes[:] = [rt for rt in app.router.routes if getattr(rt, "path", "") != "/__test_boom"]
    assert r.status_code == 500
    body = r.json()
    assert set(body) == {"error", "request_id"} and body["request_id"] == "boom-request-0001"
    assert "secret" not in r.text and "Traceback" not in r.text and "RuntimeError" not in r.text
    assert r.headers["X-Request-ID"] == "boom-request-0001"


def test_validation_and_404_errors_unchanged(client):
    assert client.get("/api/v1/attractions/NOPE").json() == {"detail": "Attraction 'NOPE' not found"}
    assert client.post("/api/v1/chat", json={"session_id": "x", "message": ""}).status_code == 422


# --------------------------------------------------------------------------- data freshness
def test_freshness_assessment(setting):
    setting(freshness_warning_days=90)
    today = date(2026, 12, 1)
    assert freshness.assess(today - timedelta(days=30), today) == ("fresh", 30)
    assert freshness.assess(today - timedelta(days=91), today) == ("stale", 91)
    assert freshness.assess(None, today) == ("unknown", None)
    assert freshness.oldest_verification([date(2026, 10, 25), None, date(2026, 1, 1)]) == date(2026, 1, 1)
    assert freshness.warning_text("fresh", today, 1, "en") is None
    assert "confirm" in freshness.warning_text("stale", today, 120, "en")
    assert "يُرجى التأكد" in freshness.warning_text("unknown", None, None, "ar")


def test_stale_data_flagged_in_api_chat_and_itineraries(client, setting):
    setting(freshness_warning_days=100_000)
    fresh = client.get("/api/v1/attractions/LXR001").json()
    assert fresh["data_freshness"] == "fresh" and fresh["last_verified_at"] == "2026-10-25"

    setting(freshness_warning_days=1)            # the dataset (verified 2026-10-25) is now "old"
    attractions_api.clear_cache()
    rag_service.invalidate_rag_cache()
    stale = client.get("/api/v1/attractions/LXR001").json()
    assert stale["data_freshness"] == "stale" and stale["freshness_age_days"] > 1

    en = client.post("/api/v1/chat", json={"session_id": "p5-f1", "message": "Karnak opening hours"}).json()
    assert "may be outdated" in en["assistant_message"] and "confirm" in en["assistant_message"]
    ar = client.post("/api/v1/chat", json={"session_id": "p5-f2", "message": "مواعيد معبد الكرنك"}).json()
    assert "قد تكون قديمة" in ar["assistant_message"]
    from app.db.database import engine
    from sqlmodel import Session
    with Session(engine) as s:
        result = rag_service.retrieve("Karnak opening hours", "en", s)
    assert "POSSIBLY OUTDATED" in result.verified_operational_block()      # LLM context is flagged too

    plan = client.post("/api/v1/itineraries/generate", json={"city": "Luxor", "days": 1}).json()
    assert any("Possibly outdated" in a for a in plan["assumptions_made"])


# --------------------------------------------------------------------------- deployment files
def test_docker_and_compose_files():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    be, fe = compose["services"]["backend"], compose["services"]["frontend"]
    assert be["ports"] == ["8000:8000"] and "./data:/app/data" in be["volumes"]
    assert fe["ports"] == ["8501:8501"] and fe["environment"]["API_BASE_URL"] == "http://backend:8000"
    assert fe["depends_on"]["backend"]["condition"] == "service_healthy" and "healthcheck" in be
    backend = (ROOT / "Dockerfile.backend").read_text(encoding="utf-8")
    assert "HEALTHCHECK" in backend and "uvicorn" in backend and "EXPOSE 8000" in backend
    frontend = (ROOT / "Dockerfile.frontend").read_text(encoding="utf-8")
    assert "API_BASE_URL=http://backend:8000" in frontend and "EXPOSE 8501" in frontend
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
    assert {".venv/", "__pycache__/", ".git/", ".env", "tests/", ".pytest_cache/"} <= set(ignored)


# --------------------------------------------------------------------------- benchmark end-to-end
def test_benchmark_runs_and_all_metrics_pass(tmp_path):
    out_json, out_md = tmp_path / "results.json", tmp_path / "report.md"
    proc = subprocess.run([sys.executable, str(ROOT / "eval" / "run_benchmark.py"),
                           "--json", str(out_json), "--report", str(out_md)],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=900)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    results = json.loads(out_json.read_text(encoding="utf-8"))
    assert results["all_passed"] is True
    m = results["metrics"]
    assert m["feasibility"]["value"] >= 0.8 and m["qa_accuracy"]["hallucinations"] == 0
    assert m["multilingual"]["passed"] and m["cache"]["invalidation_ok"]
    assert "✅ PASS" in out_md.read_text(encoding="utf-8")
