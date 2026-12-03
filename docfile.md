# RehlaGuide implementation guide

This document records what is implemented on `itinerary_algorithm`, how the application components fit together, and which limits remain. It describes the source tree and checked-in source data; local SQLite, Qdrant, model caches, and generated artifacts may differ between machines.

## Product status

RehlaGuide currently supports verified attraction browsing, bilingual grounded factual chat, anonymous persistent conversation/profile memory, saved trip places, deterministic one-city itinerary scheduling and replanning, and a Streamlit traveler interface. It also has a supplementary historical-only Wikidata collection and a basic analytics dashboard/API.

Natural-language chat does not invoke the itinerary planner. Travelers generate and modify plans from **My trip** in Streamlit or through the itinerary API. Multi-city scheduling, user authentication, a live routing provider, restaurant data, and production deployment are not implemented.

## Source data and trust tiers

### Verified attraction catalog

- `data/raw_csv/attractions.csv`: 29 verified attractions with stable IDs, English/Arabic names, city, category, visit duration, coordinates, and official URL.
- `data/raw_csv/opening_hours.csv`: 49 hour/session rows. `data/scripts/ingest_sql.py` normalizes weekday lists, 24-hour times, primary sessions, and verification dates where parseable.
- `data/raw_csv/ticket_prices.csv`: 40 ticket-price rows, including raw descriptions and parsed numeric EGP fields where available.
- `data/raw_csv/attraction_photos.csv`: reviewed Wikimedia Commons filenames for all 29 catalog attraction IDs.
- `data/raw_md/`: nine bilingual historical/visitor-information files; the verified vector pipeline produces 174 chunks (87 per language).

Operational facts are read from SQLite. The Qdrant verified collection provides historical context, FAQs, visitor guidance, highlights, and accessibility text; it is not the only source of current opening, price, or closure facts.

### Photo metadata

`data/scripts/ingest_commons_photos.py` batches reviewed Commons filenames and saves image URL, Commons file page, available author/license metadata, and fetch timestamp into `attraction_photos`. Run with no option to preview; `--write` imports/upserts metadata. Streamlit renders the stored image and available attribution without requesting Commons on each page view. A new local checkout must build SQLite and import the photo records.

### Supplementary Wikidata tier

- The snapshot in `data/raw_wikidata/` contains approximately 2,400 source records.
- `fetch_wikidata.py` can refresh the source snapshot and optionally collect Wikipedia lead summaries.
- `ingest_wikidata.py` cleans and stores records in `unverified_attractions` and can build `rehlaguide_wikidata_unverified` in Qdrant.
- Records are historical/cultural only. They have no authoritative hour/price schema. Ingestion and retrieval remove/reject operational claims, phone numbers, and verified-attraction duplicates.
- Answers identify the supplementary tier and recommend checking official sources for current operational details.

## Persistence model

`app/models.py` defines the SQLModel tables. `app/db/database.py:init_db()` creates missing tables without dropping existing rows.

- `attractions`, `opening_hours`, `ticket_prices`, `attraction_photos`: verified attraction catalog and imagery metadata.
- `unverified_attractions`: supplementary Wikidata content.
- `conversation_sessions`, `conversation_messages`, `traveler_profiles`: anonymous session, ordered user/assistant/tool history, and structured traveler preferences.
- `saved_trip_places`: composite session/attraction key for persistent trip lists.
- `active_itineraries`: latest generated plan for a session, including settings and serialized response.
- `analytics_events`: chat, attraction lookup, itinerary generation, and replan events.

Generated `data/rehlaguide.db`, Qdrant files, processed chunks, and model files are local artifacts. Re-ingesting may refresh source-backed data; ordinary application startup only creates missing tables.

## FastAPI application

`app/main.py` registers the health, attraction, chat, itinerary, and analytics routers. The lifespan starts the database tables and optionally warms the embedding model/local Qdrant client (`RAG_WARMUP` setting). The API docs appear at `/docs`.

### Attraction API

`app/api/v1/attractions.py` supports:

- `GET /api/v1/attractions`: optional case-insensitive city/category filters, `max_duration_minutes`, and `is_open`.
- `GET /api/v1/attractions/{attraction_id}`: verified details and analytics logging.
- `PATCH /api/v1/attractions/{attraction_id}/status`: status and closure reason update, cache clearing, and stale-chat-cache invalidation. This endpoint has no authentication and is for prototype/development use.

### Chat, agent, and conversation

- `app/api/v1/chat.py` adapts HTTP to `conversation_service.py`.
- `conversation_service.py` shares the same chat logic with Streamlit, resolves language, manages SQLite sessions/profile/message history, applies cache eligibility, persists turns, and logs analytics.
- `agent_service.py` applies deterministic policy routing or asks a configured provider for a constrained JSON tool plan. Pydantic validates the plan against an allowlist. The available tools are `load_traveler_profile` and `search_travel_knowledge`; the model cannot invoke arbitrary code, SQL, or URLs.
- Follow-up place names can be resolved using recent verified/supplementary references. Direct opening-hours questions return a concise verified hours answer.
- Profile questions return stored destination/duration/travelers/interests/pace/budget and, when available, the active plan summary and stops.
- Itinerary generation/replanning updates traveler profile fields from the plan settings, and the latest active itinerary is persisted in SQLite.
- Up to 200 messages are retained per session; recent user/assistant messages (up to 12) are used as context. Tool audit rows are persisted but excluded from natural-language history.
- Profile/history endpoints are `GET /api/v1/chat/{session_id}`, `PATCH /api/v1/chat/{session_id}/profile`, and `DELETE /api/v1/chat/{session_id}/messages`.

The session ID is an anonymous bearer-like identifier, not authentication. Streamlit keeps it in the URL so refreshes resume the session. Anyone with that URL/ID can access its data; do not use it for sensitive information.

### Retrieval and answer generation

- `query_parsing.py` detects English/Arabic, resolves aliases, and extracts city/category/duration signals.
- `rag_service.py` separates verified tier retrieval from the supplementary tier, applies filters and score thresholds, joins verified operational facts from SQLite, and caches eligible answers.
- `vector_store.py` shares the multilingual E5 embedder and local Qdrant client.
- `llm_service.py` uses deterministic grounded templates when no provider is available, or optional Gemini/Groq calls. Output checks enforce the expected language and prevent operational claims from the unverified tier. Invalid provider output falls back to the deterministic answer.
- Provider selection is configured by `LLM_PROVIDER`; `none` forces deterministic behavior, `auto` selects configured Gemini/Groq keys, and explicit `gemini`/`groq` settings choose a provider when its key is present.

### Itinerary API and algorithm

`app/api/v1/itineraries.py` exposes saved places, generation, active-plan retrieval, and replanning. `app/services/itinerary_service.py` implements the deterministic algorithm.

Routes:

- `GET /api/v1/itineraries/{session_id}/places`
- `POST` and `DELETE /api/v1/itineraries/{session_id}/places/{attraction_id}`
- `POST /api/v1/itineraries` (generate; empty `attraction_ids` means use saved places)
- `GET /api/v1/itineraries/{session_id}` (latest plan)
- `POST /api/v1/itineraries/{session_id}/replan` (explicit additions/removals and optional reason)

Generation request fields include `session_id`, `destination_city`, `trip_days`, `start_date`, `start_time`, pace (`relaxed`/`moderate`/`packed`), visitor group (`locals`/`foreigners`), response language, traveler count, optional attraction IDs, and optional ticket budget limit.

Algorithm behavior:

1. Load requested/saved attractions with current SQLite status, hours, and ticket rows.
2. Exclude closed, unknown, or out-of-city attractions and report them.
3. Order candidate stops using a deterministic nearest-neighbor heuristic on coordinates.
4. For each day, choose geographically close feasible places, calculate a road-adjusted travel buffer, wait until the next matching opening window if needed, and ensure the visit duration fits before close/normalized last-entry time.
5. Apply daily active-time limits of 330/450/570 minutes for relaxed/moderate/packed pace.
6. Estimate ticket cost with the first available ticket record for the selected visitor group, multiplying by traveler count. The amount is marked partial if any scheduled stop has no numeric/recognizable price.
7. Persist the latest `ItineraryResponse`; replanning rebuilds the schedule using the current catalog and supplied stop additions/removals.

Important limits:

- One itinerary can include one city only. Streamlit shows a warning and names saved places in other cities that are excluded. The API reports out-of-city IDs as overflow notes.
- Travel time is an estimate from straight-line coordinates with a road factor and average speed; it is not a route API, live traffic, transit, or travel booking. Map buttons open Google Maps externally.
- Missing machine-readable opening hours are presented as an explicit 09:00–17:00 assumption. Explicit closure rows and nonmatching known weekday schedules are not treated as missing hours.
- Costs assume each traveler pays the adult ticket rate and use one catalog ticket row. Student, child, senior, mixed group, transport, meals, and lodging costs are not calculated.
- Budget limits produce a warning; stops are not automatically removed to fit a limit.
- Replanning does not preserve completed stops, current location, or actual trip progress. The active itinerary is one latest plan per session; generating another replaces that session's active plan, while the saved-place list remains.
- Itinerary controls and itinerary cards are not fully translated/RTL even when the response language is Arabic.

### Analytics API

`analytics_service.py` logs best-effort events for chat, attraction lookup, itinerary plan, and replan. `GET /api/v1/analytics/summary` aggregates event counts, cache rate, average latency, language, tier, event types, cities, and top attractions. It is usage telemetry, not a full admin authorization/audit system.

## Streamlit application

`frontend/streamlit.py` is a single-file UI with service logic kept in the `app/services` modules.

- The top navigation provides Home, Explore places, My trip, AI trip planner, Destinations, Restaurants & cafés, About, and Admin.
- Home routes to exploration or the saved-trip builder, and has a separate assistant prompt.
- Explore and Destinations show filters/cards, open/closed status, available Commons images with attribution, detail dialogs, add/remove actions, and a Folium map.
- Add/remove operations persist to `saved_trip_places`; the card and detail dialog share the same toggle logic.
- My trip displays persistent stops, one-city warnings, plan settings, daily schedules, empty-day guidance, price estimates, estimated transfers, external map directions, and replan controls.
- AI trip planner saves preferences and uses the grounded persistent chat service.
- Restaurants & cafés is static demonstration content. There is no live or verified restaurant catalog.
- Admin reads the current analytics tables and displays summary cards/charts/top destinations. There is no login, role model, or full admin backend.
- The language selector controls chat/itinerary response language only. The overall page remains primarily English and has no full RTL translation.
- UI CSS sets the navy/gold/cream theme, responsive card layout, and primary button contrast. Streamlit's unused top header is hidden so it does not cover the language selector.

## Configuration and local operation

`.env.example` lists LLM keys/model names, retrieval thresholds/cache settings, database/Qdrant paths, collection names, embedding model, and warmup. `.env` is ignored by git.

PowerShell commands from repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env

# Optional deterministic mode
$env:LLM_PROVIDER = "none"

# API
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# In a separate terminal, Streamlit
.\.venv\Scripts\python.exe -m streamlit run frontend\streamlit.py --server.port 8503 --server.fileWatcherType none
```

The initial vector build downloads the multilingual E5 embedding model (about 500 MB). The API warmup also loads it by default. Local Qdrant holds a process lock on its storage folder; do not run multiple clients against the same local folder concurrently. The Streamlit watcher may print optional `torchvision` inspection noise on Windows with some Transformers versions; `--server.fileWatcherType none` avoids that scan and requires manual app restart after edits.

## Tests and verification

Existing test modules cover Phase 1 ingestion, Phase 2 retrieval/chat, and Wikidata ingestion. Run them after building the local SQLite and Qdrant artifacts:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v
```

The itinerary engine does not yet have dedicated automated regression cases for overlapping windows, last-entry edge cases, multi-city plans, budget mixes, or mid-trip progress. The documentation does not claim a current full-suite pass for this branch.

## Remaining work

- Multi-city itinerary planning and realistic intercity routing/overnight allocation.
- Natural-language generation and modification of the active itinerary.
- Completed-stop/time-delay replanning and traveler-location support.
- More complete ticket-choice/group budgeting and transportation/meal/lodging estimates.
- Automated itinerary edge-case and broader evaluation suites.
- Full Arabic UI translation and RTL presentation.
- Verified restaurant/café data and API.
- Authentication, authorization, and protected admin/status operations.
- Production routing integration, deployment hardening, Docker image/compose setup, CI/CD, and performance monitoring.
