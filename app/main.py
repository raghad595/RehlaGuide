import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.v1 import attractions as attractions_api
from app.api.v1.analytics import router as analytics_router
from app.api.v1.attractions import router as attractions_router
from app.api.v1.chat import router as chat_router
from app.api.v1.itineraries import router as itineraries_router
from app.core.config import get_settings
from app.db.database import engine, init_db
from app.middleware.observability import error_payload, monitor, observability_middleware, setup_logging
from app.services import rag_service, session_service, vector_store
from app.services.vector_store import close_qdrant_client, embed_query, get_qdrant_client

log = logging.getLogger("rehlaguide")


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging()
    init_db()  # creates missing tables (e.g. analytics_events); never drops data
    if get_settings().rag_warmup:
        try:  # load the embedding model + open Qdrant now, not on the first user request
            embed_query("warm-up")
            get_qdrant_client()
        except Exception:
            log.exception("RAG warm-up failed; it will be retried on the first chat request")
    yield
    close_qdrant_client()  # release the local Qdrant folder lock


app = FastAPI(
    title="RehlaGuide API",
    description="Bilingual (EN/AR) Egyptian tourism & itinerary planning assistant",
    version="0.5.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # dev only; restrict for production
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Process-Time-Ms", "X-Cache", "X-Spike-Status"],
)
# Outermost: sees every request (incl. CORS) and turns any unhandled error into clean JSON.
app.middleware("http")(observability_middleware)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Consistent JSON for unexpected errors; never leaks a traceback (it is logged instead)."""
    request_id = getattr(request.state, "request_id", "unknown")
    logging.getLogger("rehlaguide.errors").exception(
        "unhandled error", extra={"fields": {"request_id": request_id, "path": request.url.path}})
    return JSONResponse(status_code=500, content=error_payload(request_id))


app.include_router(attractions_router)
app.include_router(chat_router)
app.include_router(itineraries_router)
app.include_router(analytics_router)


@app.get("/health", tags=["meta"])
def health() -> JSONResponse:
    """Liveness + readiness: SQLite, Qdrant collections, caches. 503 if a dependency is down."""
    s = get_settings()
    started = time.perf_counter()
    db: dict = {"status": "ok"}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            db["attractions"] = conn.execute(text("SELECT COUNT(*) FROM attractions")).scalar_one()
    except Exception as exc:
        db = {"status": "error", "error": type(exc).__name__}

    qdrant: dict = {"status": "ok"}
    try:
        with vector_store.search_lock:
            qdrant["verified_points"] = vector_store.collection_point_count(s.verified_collection)
            qdrant["unverified_points"] = vector_store.collection_point_count(s.unverified_collection)
        if not qdrant["verified_points"]:
            qdrant["status"] = "error"
            qdrant["error"] = f"collection '{s.verified_collection}' missing or empty"
    except Exception as exc:
        qdrant = {"status": "error", "error": type(exc).__name__}

    ok = db["status"] == "ok" and qdrant["status"] == "ok"
    body = {
        "status": "ok" if ok else "degraded",
        "version": s.api_version,
        "database": db,
        "qdrant": qdrant,
        "cache": {
            "rag_answer_entries": rag_service.cache_size(),
            "rag_answer_capacity": s.rag_cache_maxsize,
            "attraction_detail_entries": attractions_api.cache_size(),
            "active_sessions": session_service.session_count(),
        },
        "traffic": monitor.snapshot(),
        "check_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    return JSONResponse(status_code=200 if ok else 503, content=body)
