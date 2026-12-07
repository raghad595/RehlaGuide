# RehlaGuide 🧭

**A bilingual (English / العربية) Egyptian tourism assistant** that answers questions with *verified*
opening hours and ticket prices, builds feasible day-by-day itineraries, and replans instantly when a site
closes, without letting an LLM invent times or prices.

| Capstone pillar | Status | Where |
|---|---|---|
| 1. Agentic itinerary planning & dynamic replanning | ✅ | `app/services/itinerary_service.py`, `agent_service.py`, `session_service.py` |
| 2. Two-tier grounded RAG (verified + Wikidata fallback) | ✅ | `app/services/rag_service.py`, `llm_service.py` |
| 3. Bilingual traveler UI, map & analytics dashboard | ✅ | `frontend/` (Streamlit) |
| 4. Production hardening, monitoring, Docker, evaluation | ✅ | `app/middleware/`, `Dockerfile.*`, `eval/`, `docs/` |

Evaluation (all 4 success metrics pass): see [`docs/evaluation_report.md`](docs/evaluation_report.md).
Sudden-closure design write-up: [`docs/sudden_closure_replanning_architecture.md`](docs/sudden_closure_replanning_architecture.md).

---

## Architecture

```
 Streamlit UI (frontend/)  ── HTTP only (API_BASE_URL) ──►  FastAPI (app/)  /api/v1/*
   Traveler · Catalog · Analytics                               │
                                                                ├─ agent_service   intent: plan / modify / Q&A / clarify
                                                                ├─ itinerary_service  deterministic scheduler + replanner
                                                                ├─ rag_service    two-tier retrieval + answer cache
                                                                ├─ llm_service    Gemini → Groq → deterministic fallback
                                                                └─ observability  request IDs, JSON logs, spike monitor
                                                                     │
          SQLite data/rehlaguide.db  ◄─────────────────────────────┤  attractions · opening_hours · ticket_prices
                                                                     │  unverified_attractions · analytics_events
          Qdrant (local) data/qdrant_db ◄───────────────────────────┘  rehlaguide_attractions (verified, 174 chunks)
                                                                        rehlaguide_wikidata_unverified (3,282 chunks)
```

### Two-tier RAG

| | Tier 1: verified | Tier 2: unverified |
|---|---|---|
| Source | 29 curated attractions (`data/raw_csv`, `data/raw_md`) | ~2,150 Egyptian sites from Wikidata (`data/raw_wikidata`) |
| Stored in | SQLite (hours, prices, status) + Qdrant `rehlaguide_attractions` | SQLite `unverified_attractions` + Qdrant `rehlaguide_wikidata_unverified` |
| May state hours/prices? | **Yes**, quoted from SQLite with source URL and verification date | **Never**: history only, labelled *unverified (Wikidata)* |
| Used when | The question names a verified site, or similarity ≥ 0.84 | No verified match; named Wikidata site or similarity ≥ 0.84 |

If neither tier matches, the assistant says the site is not in the RehlaGuide knowledge base. Times, opening
windows and transit are always computed in Python. The LLM (optional) only phrases answers, and
guardrails reject any invented time or price.

---

## Quick start

### Option A: Docker Compose (one command)

```bash
cp .env.example .env            # optional: add GEMINI_API_KEY / GROQ_API_KEY
# First run on a fresh clone only: build the databases inside the container
docker compose run --rm backend sh -c "python data/scripts/ingest_sql.py && python data/scripts/ingest_vectors.py && python data/scripts/ingest_wikidata.py"
docker compose up --build
```
- UI: http://localhost:8501
- API docs: http://localhost:8000/docs

`./data` is bind-mounted. Stop any locally running API first, because local Qdrant allows one process per folder.

### Option B: Local (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env                      # optional API keys
$env:PYTHONPATH = "."
.venv\Scripts\python.exe data/scripts/ingest_sql.py        # SQLite (29 verified attractions)
.venv\Scripts\python.exe data/scripts/ingest_vectors.py    # Qdrant Tier 1 (174 chunks)
.venv\Scripts\python.exe data/scripts/ingest_wikidata.py   # Tier 2 from the committed snapshot

# two terminals:
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
.venv\Scripts\python.exe -m streamlit run frontend/streamlit_app.py
```

### Option B: Local (macOS / Linux)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
export PYTHONPATH=.
python data/scripts/ingest_sql.py && python data/scripts/ingest_vectors.py && python data/scripts/ingest_wikidata.py
uvicorn app.main:app --port 8000            # terminal 1
streamlit run frontend/streamlit_app.py     # terminal 2
```

Refreshing Wikidata (optional, ~12 min): `python data/scripts/fetch_wikidata.py --enrich-wiki 150`.
Without API keys (or with `LLM_PROVIDER=none`) everything works using the deterministic grounded answers.

---

## API (v1)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness/readiness: SQLite, Qdrant collections, cache stats, traffic (503 if degraded) |
| GET | `/api/v1/attractions` | List verified attractions (`city`, `category`, `max_duration_minutes`, `is_open` filters) |
| GET | `/api/v1/attractions/{attraction_id}` | Full record: hours, ticket tiers, status, data freshness (cached, `X-Cache`) |
| PATCH | `/api/v1/attractions/{attraction_id}/status` | Open/close a site (`is_open`, `closure_reason`); invalidates caches |
| POST | `/api/v1/chat` | Conversational agent: Q&A, plan, modify, clarify (EN/AR) |
| POST | `/api/v1/itineraries/generate` | Structured itinerary request (city, days, pace, visitor group, …) |
| POST | `/api/v1/itineraries/replan` | Replan by `itinerary_id`, `session_id` or `current_itinerary` (closures, new start time, pace, days) |
| GET | `/api/v1/itineraries/session/{session_id}` | Session preferences + active itinerary |
| GET | `/api/v1/analytics/summary` | Usage KPIs, p50/p95 latency, current/peak RPM, spike status |

Every response carries `X-Request-ID` and `X-Process-Time-Ms` (plus `X-Cache` and `X-Spike-Status` where
relevant). Unexpected errors return `{"error": ..., "request_id": ...}` and never a traceback.

---

## Tests & evaluation

```powershell
.venv\Scripts\python.exe -m pytest -v               # all phases; temp data copies, no LLM calls
.venv\Scripts\python.exe eval/run_benchmark.py      # 4 Capstone metrics -> eval/benchmark_results.json + docs/evaluation_report.md
```

Both run on **temporary copies** of the data (your database is never modified) and use the deterministic
LLM fallback, so they are reproducible and use no API quota.

## Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `auto` | `auto` (Gemini → Groq → deterministic), `gemini`, `groq`, `none` |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | – | Optional LLM keys |
| `GEMINI_MODEL` / `GROQ_MODEL` | `gemini-3.5-flash` / `openai/gpt-oss-120b` | Model names (providers retire models; see `app/core/config.py`) |
| `SPIKE_ALERT_RPM` | `60` | Requests/minute reported as a seasonal spike (soft limit) |
| `FRESHNESS_WARNING_DAYS` | `90` | Older verified data is flagged "confirm on site" |
| `DATABASE_PATH` / `QDRANT_PATH` | `./data/...` | Storage locations |

## Repository layout

```
app/            FastAPI backend (api/v1, services, middleware, models, schemas)
frontend/       Streamlit UI (app_pages/, components/, api_client.py, i18n.py)
data/           raw_csv, raw_md, raw_wikidata (committed); rehlaguide.db, qdrant_db (generated)
data/scripts/   ingestion: ingest_sql, ingest_vectors, fetch_wikidata, ingest_wikidata
eval/           run_benchmark.py, feasibility.py (shared itinerary validator)
docs/           evaluation_report.md, sudden_closure_replanning_architecture.md
tests/          pytest suites for phases 1–5
scripts/        try_rehlaguide.py (interactive terminal client)
```
