"""Request IDs, safe access logs, and optional API-key protection."""
from __future__ import annotations

import hmac
import logging
import re
import time
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings

log = logging.getLogger("rehlaguide.http")


def api_key_is_valid(provided: str | None, expected: str | None) -> bool:
    """Fail closed when configured; never accept blank keys."""
    if not expected:
        return True
    if not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        started = time.perf_counter()
        supplied_id = request.headers.get("X-Request-ID", "")[:128]
        request_id = supplied_id if re.fullmatch(r"[A-Za-z0-9._-]{1,128}", supplied_id) else uuid.uuid4().hex
        response = None
        try:
            settings = get_settings()
            if request.url.path.startswith("/api/v1/") and not api_key_is_valid(
                request.headers.get("X-API-Key"), settings.api_access_key
            ):
                response = JSONResponse({"detail": "Valid X-API-Key required"}, status_code=401)
            else:
                response = await call_next(request)
            return response
        except Exception:
            log.exception("request failed request_id=%s method=%s path=%s", request_id, request.method, request.url.path)
            raise
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            if response is not None:
                response.headers["X-Request-ID"] = request_id
                response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
                log.info(
                    "request complete request_id=%s method=%s path=%s status=%s duration_ms=%s",
                    request_id, request.method, request.url.path,
                    response.status_code, elapsed_ms,
                )
