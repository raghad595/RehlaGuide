# RehlaGuide

RehlaGuide is an English/Arabic travel assistant for Egypt. It combines verified attraction data, grounded chat, saved places, deterministic itinerary planning, community-sourced restaurant discovery, and a Streamlit map interface. FastAPI provides the versioned API; SQLite stores application data and local Qdrant stores multilingual retrieval vectors.

## What works

### Places, chat, and data
- 29 verified attractions across Cairo, Giza, Alexandria, Luxor, Aswan, Fayoum, Matrouh/Siwa, the Red Sea, and South Sinai.
- SQLite records include coordinates, visit durations, status, 49 opening-hour rows, 40 ticket rows, and source/verification details where available.
- Attraction filters, detail pages, Wikimedia Commons images with available attribution, Folium maps, and save/remove controls.
- Bilingual English/Arabic query detection, attraction matching, contextual follow-ups, and two-tier retrieval: verified catalog facts plus a clearly unverified Wikidata historical tier.
- Deterministic answers work without an LLM key. Gemini and Groq are optional, with language and grounding checks.
- A bounded agent supports factual search and explicit itinerary plan/add/remove/replan actions. Removing a stop or replacing an active plan asks for confirmation.
- SQLite stores anonymous conversation sessions, profiles, saved places, messages, and active itineraries. Up to 200 messages are retained and 12 recent user/assistant messages may be used as context.

### Itinerary planning
- Streamlit plans **one city at a time**. Other-city saved places remain available for separate plans.
- The deterministic scheduler orders local stops geographically, estimates local road travel from coordinates, applies known opening windows and last-entry limits, and applies relaxed/moderate/packed daily limits.
- Party ticket estimates support adults, children under 6, children 6–12, students, and seniors. Missing class prices make totals partial instead of being treated as zero.
- Traveler-entered transport, meals, and lodging costs are labeled separately from verified ticket prices.
- Travelers can mark visits complete and replan remaining stops while preserving completed stops and their ticket estimates.
- The optional multi-city API and its road/rail/air duration estimates are experimental and are not exposed in the traveler UI.

### Restaurants, UI, and analytics
- Restaurants & cafés searches OpenStreetMap Overpass data on demand. Results are community-contributed, cached in memory for 20 minutes, linked to their OSM records, and displayed with attribution. RehlaGuide does not treat these as verified venues.
- Streamlit pages: Home, Explore places, My trip, AI trip planner, Destinations, Restaurants & cafés, About, Admin.
- Arabic navigation labels, RTL layout direction, and Arabic chat answers are available. Many page labels, forms, and help texts remain English, so complete Arabic translation is not finished.
- Analytics summarize usage, language/tier, latency, cache, cities, and popular attractions. `ADMIN_ACCESS_KEY` enables the Admin page.

## Remaining limitations
- Session IDs are anonymous identifiers; there are no individual accounts or per-user ownership checks. `API_ACCESS_KEY` optionally requires one shared key for all `/api/v1` requests; it is not account authentication.
- No live route, traffic, timetable, transport-fare, or booking provider is connected. Map links open external maps and itinerary durations are estimates.
- Restaurant data completeness and freshness depend on the public Overpass service and OSM contributors.
- CI runs project tests and builds a Docker image. Pushing a version tag (`v*`) runs release checks and publishes a versioned container image to GHCR. Deploying that image to a live host still requires a hosting target and deployment credentials.
- This is a prototype; verify current closures, prices, hours, restaurant information, and transport details with official sources.

## Architecture

    Streamlit UI -> FastAPI chat API -> bounded agent -> SQLite + Qdrant
          |               |              deterministic planner/retriever
          |               +-- optional API key, request IDs, duration headers, access logs
          +-- saved trip/itinerary services, Folium maps, restaurant search

Catalog-verified facts, calculated estimates, and community/provider-sourced records are labeled separately.

## Windows setup (PowerShell)

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    Copy-Item .env.example .env

Build the local data after a fresh checkout. The first vector ingestion downloads the multilingual embedding model.

    .\.venv\Scripts\python.exe data/scripts/ingest_sql.py
    .\.venv\Scripts\python.exe data/scripts/ingest_commons_photos.py --write
    .\.venv\Scripts\python.exe data/scripts/ingest_vectors.py
    .\.venv\Scripts\python.exe data/scripts/ingest_wikidata.py

Run the API in one PowerShell window:

    $env:LLM_PROVIDER = "none"
    .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001

Run Streamlit in a second window:

    .\.venv\Scripts\python.exe -m streamlit run frontend\streamlit.py --server.port 8503 --server.fileWatcherType none

Open http://localhost:8503 and http://127.0.0.1:8001/docs. `API_BASE_URL` defaults to `http://127.0.0.1:8001`. Keep both processes on the same `DATABASE_PATH`; only the API process should open the local Qdrant directory while the app runs. Streamlit sends chat to FastAPI to avoid the local Qdrant single-process lock.

Optional `.env` settings:
- `LLM_PROVIDER=none` uses deterministic answers; Gemini/Groq keys enable optional providers.
- `API_ACCESS_KEY` requires `X-API-Key` on all `/api/v1` endpoints when non-empty.
- `ADMIN_ACCESS_KEY` enables Admin; unset means the dashboard is disabled.
- `API_BASE_URL` selects the FastAPI URL; Docker Compose sets it to `http://api:8000`.

## Docker Compose

    docker compose up --build

On the first start, Compose initializes SQLite, verified vectors, and Wikidata, then starts API and Streamlit. A marker in the named data volume prevents re-ingestion from resetting data on later image rebuilds. Open http://localhost:8501. Stop with Ctrl+C or `docker compose down`. Named `rehlaguide-data` and `rehlaguide-models` volumes preserve generated data and downloaded models. Configure API/admin keys before exposing the app outside localhost.

## Tests

Dedicated 40-case suites cover itinerary budgets/progress, chat itinerary actions, restaurant discovery, backend middleware, Streamlit navigation/RTL behavior, the Streamlit-to-API client, RAG safety, and analytics aggregation. Existing suites cover ingestion, retrieval, Wikidata, and schedule behavior.

Run all tests yourself in PowerShell after building data:

    $env:PYTHONPATH = "."
    .\.venv\Scripts\python.exe -m pytest -v

Or run one focused suite:

    .\.venv\Scripts\python.exe -m pytest -v tests\test_chat_itinerary_actions.py
    .\.venv\Scripts\python.exe -m pytest -v tests\test_itinerary_budget_progress.py
    .\.venv\Scripts\python.exe -m pytest -v tests\test_frontend_api_client.py

Test fixtures expect `data/rehlaguide.db` and `data/qdrant_db`; ingestion builds them if absent. Tests use temporary copies and mock external restaurant/HTTP responses.

## Project files
- `app/api/v1/`: versioned FastAPI routes.
- `app/services/`: agent, conversation, retrieval, itinerary, analytics, vector, and restaurant logic.
- `app/models.py`, `app/schemas.py`: SQLModel tables and Pydantic contracts.
- `frontend/streamlit.py`, `frontend/backend_client.py`: UI and API client.
- `data/raw_csv/`, `data/raw_md/`, `data/raw_wikidata/`: source datasets.
- `tests/`: focused regression and feature suites.
- `Dockerfile`, `docker-compose.yml`, `.github/workflows/`: container setup, CI, and GHCR release delivery.

See [docfile.md](docfile.md) for technical details and [project_plan.md](project_plan.md) for remaining acceptance work.
