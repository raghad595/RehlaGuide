# RehlaGuide implementation guide

This document records what is implemented on `itinerary_algorithm`, how the application components fit together, and which limits remain. It describes the source tree and checked-in source data; local SQLite, Qdrant, model caches, and generated artifacts may differ between machines.

## Product status

RehlaGuide currently supports verified attraction browsing, bilingual grounded factual chat, anonymous persistent conversation/profile memory, saved trip places, deterministic one-city and prototype multi-city itinerary scheduling/replanning, and a Streamlit traveler interface. It also has a supplementary historical-only Wikidata collection and a basic analytics dashboard/API.

Natural-language chat does not invoke the itinerary planner. Travelers generate and modify plans from **My trip** in Streamlit or through the itinerary API. Product scope requires multi-city travel across road, rail, air, and traveler-selected modes, a full trip budget for every ticket class plus transport/meals/lodging where sourced, and Streamlit as the current UI. Live route providers, timetables, fares, user authentication, restaurant data, and production deployment are not implemented.

The initial acceptance targets are recorded in [project_plan.md](project_plan.md): operational facts carry source and verification dates and are flagged for review after 90 days; photos retain creator/license attribution where available; anonymous trip data is minimized and treated as prototype-only until authentication exists; warmed local p95 targets are 1 second for catalog reads, 2 seconds for deterministic itinerary generation, and 10 seconds for provider-backed chat. These are targets, not measured guarantees. The UI/API must distinguish catalog-verified facts, coordinate-derived estimates, and provider-sourced data with provider and retrieval time.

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

Generation request fields include `session_id`, `destination_city` (destination in one-city mode or starting city in multi-city mode), `trip_days`, `start_date`, `start_time`, pace (`relaxed`/`moderate`/`packed`), visitor group (`locals`/`foreigners`), response language, traveler count, optional attraction IDs and ticket budget limit, `include_all_cities`, `intercity_transport_mode` (`road`, `rail`, `air`, or `traveler_selected`), and optional `traveler_selected_minutes`.

Algorithm behavior:

1. Load requested/saved attractions with current SQLite status, hours, and ticket rows.
2. Exclude closed and unknown attractions. In single-city mode, also exclude out-of-city attractions and report them; in multi-city mode, retain and group them by catalog city.
3. Order city groups from the requested starting city by nearest centroid; order stops within each city using a deterministic nearest-neighbor heuristic.
4. In multi-city mode, add a labeled intercity leg when moving to a new city. Long legs split into daily segments within the selected pace; the fallback explicitly assumes an overnight rest between segments. Schedule feasible visits after arrival, calculate local road-adjusted travel buffers, wait until opening if needed, and fit each visit before close/last-entry time.
5. Apply daily active-time limits of 330/450/570 minutes for relaxed/moderate/packed pace.
6. Estimate ticket cost with the first available ticket record for the selected visitor group, multiplying by traveler count. The amount is marked partial if any scheduled stop has no numeric/recognizable price.
7. Persist the latest `ItineraryResponse`; replanning rebuilds the schedule using the current catalog and supplied stop additions/removals.

Important limits:

- Multi-city scheduling is an initial deterministic estimate. City ordering uses nearest centroids and does not model traveler preferences beyond the starting city, airport/station access, lodging, or published schedules. Multi-day road/rail/air transfer splits assume an overnight rest but do not select or price accommodation.
- A place whose individual visit duration exceeds the selected pace capacity is reported as unschedulable for that request and skipped, allowing later city groups to proceed. For example, an 8-hour visit requires packed pace (9.5-hour limit) in the current engine.
- Road estimates use centroid distance and a generalized road/speed factor. Rail and air estimates use generalized distance/speed plus fixed transfer buffers, not Egyptian train or flight timetables. Traveler-selected mode uses the duration entered by the traveler. Every leg is labeled `source_type=estimate`, names the coordinate fallback, includes a retrieval timestamp and limitation note, and does not claim a provider route.
- No live route provider is connected. Candidates reviewed for a future adapter are Google Routes (road and transit with billing and data storage restrictions), Transitland (transit with feed-dependent Egypt coverage, API key, quotas, and attribution), Amadeus (flight offers, free test quota then paid production overage), and Egyptian National Railways' official booking portal (no published route-planning API contract found).
- Single-city mode retains the existing behavior: Streamlit warns about saved places in other cities and the API reports them as excluded.
- Within-city travel time is an estimate from straight-line coordinates with a road factor and average speed; it is not live traffic or a route API. Map buttons open Google Maps externally.
- Missing machine-readable opening hours are presented as an explicit 09:00–17:00 assumption. Explicit closure rows and nonmatching known weekday schedules are not treated as missing hours.
- Current costs use one catalog ticket row and assume each traveler pays the adult ticket rate. Student, child, senior, mixed-group, transport, meals, and lodging costs are not calculated yet, despite being part of the accepted product target.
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
- My trip displays persistent stops, one/all-city scope, starting city, transport estimate selection or traveler-entered duration, city order, daily schedules, intercity legs, empty-day guidance, price estimates, external map directions, and replan controls.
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

`tests/test_itinerary_algorithm.py` covers saved places, schedules, costs, weekday closures, multiple opening sessions, opening-time insertion, last entry, visit-window fit, pace including travel buffers, missing prices, empty/overflow days, profile/active-plan persistence, and replanning. Multi-city cases were added for mode estimates and replan persistence. The user reports the earlier itinerary suite passed; the new multi-city cases have not yet been run. Run it to see a printed sample itinerary:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v -s tests\test_itinerary_algorithm.py
```

It uses the repository fixture's temporary database/Qdrant copies and calls itinerary handlers/services directly, avoiding the API embedding warmup. Existing test modules also cover Phase 1 ingestion, Phase 2 retrieval/chat, and Wikidata ingestion. Run them after building local SQLite and Qdrant artifacts:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v
```

The tests cover the deterministic coordinate fallback, not live route-provider behavior. Mixed ticket groups and completed-stop progress remain unimplemented. API-level persistence is covered; survival through a browser/Streamlit refresh still needs a manual check. The documentation does not claim a full-suite pass for this branch.

## Remaining work

The ordered roadmap is in [project_plan.md](project_plan.md). In brief: verify refresh persistence; validate the multi-city mode-estimate workflow; choose any live routing providers after reviewing cost and terms; finish cost/progress-aware replanning; connect itinerary actions to chat; complete Arabic RTL; add sourced restaurant data; secure accounts/admin operations; establish evaluation and CI; then package and deploy.
