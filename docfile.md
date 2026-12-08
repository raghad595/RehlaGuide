# RehlaGuide implementation guide

This guide records the current implementation, data flow, operational boundaries, and local run instructions. For the feature summary see [README.md](README.md); the remaining product work is ordered in [project_plan.md](project_plan.md).

## System overview

- **Streamlit** renders the traveler experience, itinerary controls, maps, restaurant discovery, and gated Admin dashboard.
- **FastAPI** exposes versioned JSON contracts under `/api/v1`. Streamlit sends chat turns through the API client in `frontend/backend_client.py`.
- **SQLite + SQLModel** persist catalog records, conversations, profiles, saved places, active itinerary snapshots, progress, and analytics.
- **Qdrant local mode** stores verified and supplementary multilingual E5 vectors. Only the API process should keep a client open for a given local Qdrant directory.
- **TTLCache** bounds retrieval-answer and restaurant search caching in process memory.
- **Overpass API** supplies community-sourced restaurant/café records on demand. Results are not written into the verified attraction database.

The UI also calls existing itinerary/conversation services against the shared SQLite database for local planner operations. In Docker, the API and Streamlit containers mount the same named data volume.

## Data and trust levels

### Verified attraction catalog
Source records live under `data/raw_csv/` and bilingual narrative material under `data/raw_md/`. The current catalog contains 29 attractions, 49 opening-hour/session rows, 40 ticket rows, and a reviewed photo manifest. SQL ingestion normalizes weekdays, parseable opening times, verification dates, and prices while retaining source text.

`data/scripts/ingest_commons_photos.py --write` imports reviewed Wikimedia Commons file metadata. The UI shows the source page and author/license details when available.

### Retrieval
`app/services/query_parsing.py` handles language detection, aliases, and city/category/duration filters. `app/services/rag_service.py` first resolves named entities and filters, then uses multilingual semantic vector retrieval. It joins live SQLite operating status/hours/prices for verified attractions. This is a hybrid entity/filter plus dense-vector retriever; it is not a BM25 lexical index.

The Wikidata collection is a supplementary historical/cultural source. It is never allowed to establish current hours, prices, or closure status. The ingestion/retrieval path strips operational claims, and the answer path identifies the supplementary tier.

### Restaurant search
`app/services/restaurant_service.py` queries a bounded radius and result count at OpenStreetMap Overpass. It sets a RehlaGuide User-Agent and bounded timeout, validates/deduplicates records, retains source links and attribution, and caches results for 20 minutes. OSM entries and listed hours are community contributions and are not verified facts. Provider failures return a user-readable error; availability depends on the public service. The UI's restaurant map shows OpenStreetMap attribution.

## Chat and itinerary interaction

`conversation_service.py` persists each turn and profile. `agent_service.py` routes factual questions to the allowlisted knowledge search and routes explicit trip actions to local validated itinerary operations. It does not accept arbitrary model-authored tools, code, SQL, or URLs.

Plan creation uses the saved destination, trip length, preferences, and same-city saved places. It does not collect all itinerary controls through chat: ticket classes, optional expense inputs, date, and schedule options remain in the explicit **My trip** form. Removing a stop or replacing a plan creates a 15-minute pending action and requires yes/no confirmation. Adding a saved same-city stop and an explicit replan rebuild the active plan.

The UI is intentionally one city at a time. Other-city saved places remain saved and are listed for a separate plan. The API retains experimental multi-city routing contracts for compatibility, but they are not part of the current traveler flow.

## Itinerary algorithm and cost model

`app/services/itinerary_service.py` generates deterministic plans:

1. Load selected/saved places and their current verified status, opening windows, and ticket rules.
2. Exclude closed and out-of-city places for the selected city and report exclusions.
3. Order visits geographically with a nearest-neighbor heuristic.
4. Insert visits into each day's opening sessions, respecting opening day, arrival-before-open wait, last entry, close time, visit length, and daily pace.
5. Add coordinate-derived local road travel buffers; label each as an estimate.
6. Calculate each configured traveler ticket class from explicit catalog amounts/free-entry cases. Missing class prices are incomplete rather than zero.
7. Add traveler-entered transport, meals, and lodging as separate budget lines.
8. Persist the itinerary and completion state. Replanning carries forward completed stops and their reported ticket estimate, and uses the current saved place list.

Known schedule assumptions (such as missing machine-readable hours) appear in plan notes. Budget thresholds warn; they do not silently remove places. Local coordinate duration is not live navigation, traffic, a transit timetable, fare quote, or booking.

The API still has optional experimental multi-city fields and road/rail/air duration fallback math. The Streamlit UI no longer exposes the all-cities plan choice. Provider integrations and city-specific timetables/fare data are absent.

## API contracts

OpenAPI is available at `/docs`; `/health` reports process health.

| Route | Purpose |
|---|---|
| `GET /api/v1/attractions` | Verified attraction list and filters |
| `GET /api/v1/attractions/{id}` | Attraction details |
| `PATCH /api/v1/attractions/{id}/status` | Update operational state; privileged role model is not implemented |
| `POST /api/v1/chat` | Grounded conversation turn, optionally with an itinerary response |
| `GET /api/v1/chat/{session_id}` | Read profile and conversation history |
| `PATCH /api/v1/chat/{session_id}/profile` | Save traveler preferences |
| `DELETE /api/v1/chat/{session_id}/messages` | Clear session messages |
| `GET /api/v1/itineraries/{session_id}/places` | Read saved places |
| `POST /api/v1/itineraries/{session_id}/places/{attraction_id}` | Save a place |
| `DELETE /api/v1/itineraries/{session_id}/places/{attraction_id}` | Remove a place |
| `POST /api/v1/itineraries` | Generate and persist plan |
| `GET /api/v1/itineraries/{session_id}` | Read active plan |
| `POST /api/v1/itineraries/{session_id}/replan` | Add/remove/replan |
| `GET /api/v1/analytics/summary` | Usage aggregate |
| `GET /api/v1/restaurants` | Community-sourced nearby venues |

When `API_ACCESS_KEY` is non-empty, the middleware requires a matching `X-API-Key` for `/api/v1/*`. It does not establish individual user identity or data ownership. The Streamlit Admin page is disabled when `ADMIN_ACCESS_KEY` is unset; when configured, the entered key must match. These are prototype access gates, not a complete authentication/authorization system.

Middleware assigns or validates a safe request ID, adds `X-Request-ID` and `X-Process-Time-Ms`, and logs method/path/status/duration without message bodies. Error logs include the request ID. CORS currently allows any origin without credentials; restrict origins before public deployment.

## Run locally on Windows

Install dependencies and build local data on a fresh checkout:

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe data/scripts/ingest_sql.py
    .\.venv\Scripts\python.exe data/scripts/ingest_commons_photos.py --write
    .\.venv\Scripts\python.exe data/scripts/ingest_vectors.py
    .\.venv\Scripts\python.exe data/scripts/ingest_wikidata.py

Start FastAPI in one PowerShell window:

    $env:LLM_PROVIDER = "none"
    .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001

Start Streamlit in another:

    .\.venv\Scripts\python.exe -m streamlit run frontend\streamlit.py --server.port 8503 --server.fileWatcherType none

Streamlit uses `API_BASE_URL` (default `http://127.0.0.1:8001`) for chat and reads/writes the same configured SQLite database for its planner controls. Use the same `DATABASE_PATH` in both processes. Do not start a second API or Streamlit worker using the same local Qdrant folder.

## Docker Compose

`docker compose up --build` runs an initialization container for SQL, verified vectors, and Wikidata vectors when the data volume has not yet been initialized, then starts the API and Streamlit services. An initialization marker prevents a later image rebuild from re-ingesting and resetting data. The API health check gates Streamlit startup. Named volumes persist generated SQLite/Qdrant data and the Hugging Face model cache. First startup downloads dependencies/model weights and may take several minutes.

## Analytics and dashboard

`analytics_service.py` stores best-effort events in SQLite and aggregates totals, cache hit rate, average latency, language, data tier, event type, destination, and popular attractions. The Admin UI presents filters and charts. This is usage analytics, not a full operations observability or audit product. Session IDs should not be logged with user message contents.

## QA and CI

Focused 40-case suites are provided for:
- `tests/test_itinerary_budget_progress.py`
- `tests/test_chat_itinerary_actions.py`
- `tests/test_restaurant_discovery.py`
- `tests/test_backend_middleware.py`
- `tests/test_streamlit_ui_contract.py`
- `tests/test_frontend_api_client.py`
- `tests/test_rag_safety.py`
- `tests/test_analytics_quality.py`

Existing ingestion, retrieval, itinerary algorithm, and dashboard tests remain. Tests use an isolated temporary copy of generated SQLite/Qdrant data, so build both datasets first if absent. The project owner should run:

    $env:PYTHONPATH = "."
    .\.venv\Scripts\python.exe -m pytest -v

This implementation session does not execute pytest per the project owner's instruction. Static compilation, Compose config validation, and whitespace checks were performed; that is not a test-suite pass.

`.github/workflows/ci.yml` runs project tests and builds the Docker image on push and pull request. `.github/workflows/release-container.yml` runs the release checks and publishes version-tagged images to GHCR. Deployment to a live hosted environment remains pending a chosen platform, credentials, persistent storage, and rollback plan.

## Privacy, operations, and follow-up
- Session IDs are anonymous identifiers exposed to the client; anyone who obtains one may read its stored data. Do not use it for sensitive information.
- The shared API key does not protect one session from another, and the public status-update route lacks role checks.
- Add account-level owner isolation, complete Arabic translation, provider-backed route/fare integrations if required, deployment automation, backup/restore, and production CORS before public release.
- The ordered completion work is tracked in `project_plan.md`.
