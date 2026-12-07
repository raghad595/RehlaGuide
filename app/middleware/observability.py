"""Observability middleware: request IDs, timing headers, structured JSON logs, a seasonal
demand-spike monitor, and a last-resort JSON error response.

Headers added to every response:
    X-Request-ID        echoes a valid incoming X-Request-ID, else a new uuid4 hex
    X-Process-Time-Ms   server-side processing time
    X-Cache             HIT / MISS on endpoints that use a cache (set via request.state.cache_status)
    X-Spike-Status      normal / elevated / spike (soft limit: requests are never rejected)
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Deque, Dict, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import get_settings

access_log = logging.getLogger("rehlaguide.access")
error_log = logging.getLogger("rehlaguide.errors")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
UNTRACKED_PATHS = ("/health", "/docs", "/redoc", "/openapi.json", "/favicon.ico")


# --------------------------------------------------------------------------- JSON logging
class JsonFormatter(logging.Formatter):
    """One JSON object per line; `extra={"fields": {...}}` is merged into the record."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}) or {})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def setup_logging() -> None:
    """Attach a JSON handler to the 'rehlaguide' logger tree (idempotent)."""
    root = logging.getLogger("rehlaguide")
    if any(getattr(h, "_rehlaguide_json", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if get_settings().log_json else logging.Formatter("%(levelname)s %(name)s %(message)s"))
    handler._rehlaguide_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False


# --------------------------------------------------------------------------- spike monitor
class SpikeMonitor:
    """Sliding-window request counter. Thread-safe; O(1) amortized per request."""

    WINDOW_S = 60.0

    def __init__(self) -> None:
        self._events: Deque[Tuple[float, int]] = deque()   # (monotonic time, status code)
        self._lock = threading.Lock()
        self.peak_rpm = 0
        self.total_requests = 0
        self.total_errors = 0
        self.started_at = time.monotonic()

    def _trim(self, now: float) -> None:
        while self._events and now - self._events[0][0] > self.WINDOW_S:
            self._events.popleft()

    def record(self, status_code: int) -> int:
        now = time.monotonic()
        with self._lock:
            self._events.append((now, status_code))
            self._trim(now)
            rpm = len(self._events)
            self.peak_rpm = max(self.peak_rpm, rpm)
            self.total_requests += 1
            self.total_errors += status_code >= 500
            return rpm

    def snapshot(self) -> Dict[str, object]:
        s = get_settings()
        now = time.monotonic()
        with self._lock:
            self._trim(now)
            rpm = len(self._events)
            errors = sum(1 for _, code in self._events if code >= 500)
            peak = self.peak_rpm
        return {
            "current_rpm": rpm,
            "peak_rpm": peak,
            "error_rate_pct": round(100.0 * errors / rpm, 2) if rpm else 0.0,
            "spike_status": status_for(rpm),
            "spike_alert_rpm": s.spike_alert_rpm,
            "uptime_s": int(now - self.started_at),
        }

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self.peak_rpm = self.total_requests = self.total_errors = 0


def status_for(rpm: int) -> str:
    s = get_settings()
    if rpm >= s.spike_alert_rpm:
        return "spike"
    if rpm >= s.spike_alert_rpm * s.spike_elevated_ratio:
        return "elevated"
    return "normal"


monitor = SpikeMonitor()


# --------------------------------------------------------------------------- middleware
def error_payload(request_id: str) -> Dict[str, str]:
    return {"error": "Internal server error. Please try again; if it persists, report this request_id.",
            "request_id": request_id}


async def observability_middleware(request: Request, call_next):
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
    request.state.request_id = request_id
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:  # last resort: never leak a traceback to the client
        error_log.exception("unhandled error", extra={"fields": {"request_id": request_id, "path": request.url.path}})
        response = JSONResponse(status_code=500, content=error_payload(request_id))
    latency_ms = (time.perf_counter() - started) * 1000

    path = request.url.path
    tracked = not path.startswith(UNTRACKED_PATHS)
    rpm = monitor.record(response.status_code) if tracked else None
    spike = status_for(rpm) if rpm is not None else None

    response.headers["X-Request-ID"] = request_id
    response.headers["X-Process-Time-Ms"] = f"{latency_ms:.1f}"
    cache_status = getattr(request.state, "cache_status", None)
    if cache_status in ("HIT", "MISS"):
        response.headers["X-Cache"] = cache_status
    if spike:
        response.headers["X-Spike-Status"] = spike

    fields = {"request_id": request_id, "method": request.method, "path": path,
              "status_code": response.status_code, "latency_ms": round(latency_ms, 1)}
    if cache_status:
        fields["cache"] = cache_status
    if spike and spike != "normal":
        fields["spike_status"] = spike
        fields["current_rpm"] = rpm
        access_log.warning("demand spike: soft limit reached" if spike == "spike" else "elevated demand",
                           extra={"fields": fields})
    else:
        access_log.info("request", extra={"fields": fields})
    return response
