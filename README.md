# RehlaGuide

RehlaGuide is a bilingual English/Arabic travel guide for Egypt. It combines a verified attraction catalog, grounded question answering, persistent conversation and trip data, and a deterministic itinerary planner. The traveler interface is built with Streamlit; the application API is built with FastAPI.

## What works now

### Attraction catalog and maps

- 29 verified attractions across Cairo, Giza, Alexandria, Luxor, Aswan, Fayoum, Matrouh/Siwa, the Red Sea, and South Sinai.
- SQLite records for attraction coordinates, visit durations, open/closed status, 49 opening-hour rows, and 40 ticket-price rows.
- Attraction list filters for city, category, maximum visit duration, and open status.
- Attraction detail views with available hours, prices, official/source links, and verification dates.
- A development status API for opening or closing an attraction.
- Wikimedia Commons cover photos for the verified attractions, with source-page and available author/license attribution imported from a reviewed manifest.

### Grounded chat and conversation memory

- English and Arabic query-language detection, attraction aliases, city/category/duration parsing, and follow-up resolution.
- Verified answers use current operational details from SQLite and historical/visitor context from the verified Qdrant collection.
- A supplementary Wikidata tier can provide historical context for places outside the verified catalog. This tier is explicitly unverified and cannot provide hours or prices.
- Deterministic answer generation works without an LLM key. Gemini and Groq are optional providers with language and grounding checks.
- The bounded agent tool loop can load traveler preferences and search the travel knowledge base. It does not run model-authored code or SQL.
- SQLite stores anonymous conversation sessions, traveler preferences, and up to 200 ordered messages per session. The agent uses up to the 12 most recent user/assistant messages as context.
- The assistant can recall saved profile preferences and the active itinerary. Profile/history endpoints can read a session, update preferences, and clear messages while keeping the profile.
- Repeating a direct opening-hours question returns a concise hours answer. Follow-ups such as “When does it open?” use the place referenced in the conversation.

### Saved places and itinerary planning

- Travelers can add/remove verified places from **My trip**. The list persists in SQLite per conversation session, including across page refreshes.
- The planner generates and persists a day-by-day schedule for one city or groups saved places across multiple cities.
- Multi-city trips start in a selected city and order the remaining schedulable city clusters by geographic proximity. Intercity transfers consume daily pace and split into multiple capped travel days when needed; overnight rest between segments is an explicit assumption.
- Attractions whose individual visit duration exceeds the selected daily pace are reported with a suggestion to choose a faster pace; they do not block scheduling in later cities.
- Intercity road, rail, and air durations are generalized coordinate estimates; traveler-selected mode accepts a traveler-entered duration. The API labels every leg with estimate/provider provenance, provider name, retrieval time, and a limitation note.
- The route provider interface currently uses a deterministic no-network fallback. No live traffic, train timetable, flight schedule, route booking, or intercity fares are connected.
- Stops are ordered with a geographic nearest-neighbor heuristic and fitted into the opening windows for the selected dates.
- Closed places are excluded. Missing machine-readable hours use a clearly labeled 09:00–17:00 assumption; places that do not fit are reported.
- Relaxed, moderate, and packed paces use daily activity limits of 330, 450, and 570 minutes, including estimated travel buffers.
- Within-city travel-time estimates are derived from coordinates with a road-distance factor and assumed urban speed. Stop links open Google Maps searches or driving directions; road/rail intercity links open Google Maps externally where available.
- Ticket estimates use the first available catalog ticket for the selected visitor group and assume every traveler pays the adult rate. Missing prices make the estimate partial.
- The **Replan itinerary** controls can add/remove saved stops and rebuild the active plan against current closure and opening-hour records.
- The assistant can report the saved active itinerary, but natural-language chat does not create or modify it; generation and replanning use the Streamlit controls or API.

### Streamlit pages

- **Home**: quick routes to Explore or My trip, a separate assistant prompt, attraction categories, and featured places.
- **Explore places**: searchable/filterable verified attraction cards, status, sourced photos, details, and add/remove controls, plus a Folium map.
- **Destinations**: destination-focused attraction discovery.
- **My trip**: saved places, itinerary generation, daily schedule, cost/travel estimates, map links, and replanning controls.
- **AI trip planner**: profile preferences and grounded chat.
- **Restaurants & cafés**: a static preview; there is no restaurant dataset or restaurant API yet.
- **Admin**: analytics summaries and charts. This is a prototype dashboard, not an authenticated admin system.
- **About**: product information and data trust notes.

The language selector currently changes chat/itinerary response language; the whole Streamlit interface is not yet translated and does not provide full Arabic RTL layout.

### Analytics

Chat, attraction lookups, and itinerary generation/replanning write analytics events to SQLite. The summary API and Admin page show counts, language and data-tier distributions, cache rate, latency, cities, and top attractions.

## Important behavior and limits

- Multi-city itineraries group places by catalog city and estimate intercity legs for road, rail, air, or traveler-entered duration. Long transfers may be split across travel days with an explicit overnight-rest assumption.
- Intercity travel estimates are not live navigation, traffic, published timetables, fare quotes, or booked routes. Google Maps links open externally; RehlaGuide does not fetch live directions.
- Budget estimates cover attraction admission only. Transport, meals, lodging, child/student/senior ticket mixes, and incidental costs are not calculated.
- The budget uses the first available ticket row and treats each traveler as an adult in the selected local/foreign group.
- Completed-stop preservation and live-location replanning are not implemented.
- Session IDs are anonymous identifiers, not authentication. Anyone who obtains a session URL/ID can access its conversation, profile, saved places, and active itinerary. Do not put sensitive personal information in a session.
- The public attraction status-update endpoint and permissive development CORS are not production security controls.
- Local Qdrant uses a folder lock. Avoid running multiple processes that open the same local Qdrant directory; use a Qdrant server for concurrent API/frontend workers.

## Architecture

```text
Chat question
    -> language/query routing
    -> bounded agent tools
    -> verified SQLite + verified Qdrant
       or supplementary historical-only Qdrant
    -> deterministic answer or guarded Gemini/Groq answer

Saved places + itinerary settings
    -> deterministic scheduler
    -> geographic ordering + travel estimate
    -> opening-window insertion + pace limits
    -> ticket estimate + persistent active itinerary
```

Operational claims (status, hours, prices) come from SQLite verified records. Wikidata-derived content is historical/cultural context only and is sanitized before it reaches an answer.

## API endpoints

OpenAPI/Swagger is available at `http://127.0.0.1:8001/docs` when the API is running.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Health status |
| `GET` | `/api/v1/attractions` | List verified attractions; optional `city`, `category`, `max_duration_minutes`, `is_open` filters |
| `GET` | `/api/v1/attractions/{attraction_id}` | Attraction details, hours, and prices |
| `PATCH` | `/api/v1/attractions/{attraction_id}/status` | Update open/closed status (development endpoint; no auth) |
| `POST` | `/api/v1/chat` | Grounded English/Arabic chat |
| `GET` | `/api/v1/chat/{session_id}` | Read conversation profile and messages |
| `PATCH` | `/api/v1/chat/{session_id}/profile` | Save traveler preferences |
| `DELETE` | `/api/v1/chat/{session_id}/messages` | Clear messages but keep profile |
| `GET` | `/api/v1/itineraries/{session_id}/places` | List saved attraction IDs |
| `POST` | `/api/v1/itineraries/{session_id}/places/{attraction_id}` | Save a verified attraction |
| `DELETE` | `/api/v1/itineraries/{session_id}/places/{attraction_id}` | Remove a saved attraction |
| `POST` | `/api/v1/itineraries` | Generate and persist an itinerary; if `attraction_ids` is empty, use saved places |
| `GET` | `/api/v1/itineraries/{session_id}` | Read the active itinerary |
| `POST` | `/api/v1/itineraries/{session_id}/replan` | Rebuild with optional `exclude_attraction_ids`, `include_attraction_ids`, and `reason` |
| `GET` | `/api/v1/analytics/summary` | Analytics summary |

Example chat request:

```powershell
$body = @{
  session_id = "demo-session"
  message = "Tell me about Karnak Temple"
  preferred_language = "en"
} | ConvertTo-Json

Invoke-RestMethod http://127.0.0.1:8001/api/v1/chat `
  -Method Post -ContentType "application/json" -Body $body
```

Example itinerary request:

```powershell
$body = @{
  session_id = "demo-session"
  destination_city = "Alexandria"
  trip_days = 2
  start_date = "2026-12-05"
  start_time = "09:00"
  pace = "moderate"
  visitor_group = "foreigners"
  travelers = 2
  attraction_ids = @("ALX001", "ALX005")
  budget_limit_egp = 5000
} | ConvertTo-Json

Invoke-RestMethod http://127.0.0.1:8001/api/v1/itineraries `
  -Method Post -ContentType "application/json" -Body $body
```

## Data and repository layout

The verified catalog is supplied in `data/raw_csv/`; bilingual narrative sources are in `data/raw_md/`; the Wikidata snapshot is in `data/raw_wikidata/`. Generated SQLite, processed chunks, and local Qdrant files are ignored local artifacts.

```text
app/
  api/v1/                 FastAPI attraction, chat, analytics, and itinerary routes
  core/config.py          Environment-backed configuration
  db/database.py         SQLite engine and table initialization
  models.py              SQLModel persistence tables
  schemas.py             API request/response contracts
  services/
    agent_service.py      Policy router and allowlisted chat tools
    conversation_service.py Session/profile/message persistence
    itinerary_service.py Deterministic schedule, cost, and replan logic
    llm_service.py        Provider calls and grounded answer generation
    rag_service.py        Two-tier retrieval and answer cache
    vector_store.py       Embeddings and local Qdrant client
data/
  raw_csv/                Verified attraction, hour, price, and photo manifest
  raw_md/                 Bilingual verified narrative sources
  raw_wikidata/           Supplementary history snapshot and chunks
  scripts/                Ingestion, verification, and indexing tools
frontend/streamlit.py     Streamlit traveler application
tests/                    Existing Phase 1, Phase 2, and Wikidata tests
```

## Setup

From PowerShell in the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set `LLM_PROVIDER=none` for deterministic answers, or configure `GEMINI_API_KEY` or `GROQ_API_KEY` in `.env` and use `LLM_PROVIDER=auto`. Do not commit `.env` or provider keys.

## Build local data

On a fresh checkout, ingest the verified CSV data and photo metadata:

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_sql.py
.\.venv\Scripts\python.exe data/scripts/ingest_commons_photos.py --write
.\.venv\Scripts\python.exe data/scripts/ingest_vectors.py
.\.venv\Scripts\python.exe data/scripts/ingest_wikidata.py
```

The vector commands download `intfloat/multilingual-e5-small` on the first run. To fetch a refreshed supplementary snapshot, run `data/scripts/fetch_wikidata.py` before the Wikidata ingestion command. Commons import only enriches reviewed files from the manifest and stores available attribution metadata.

## Run locally

API in one PowerShell window:

```powershell
$env:LLM_PROVIDER = "none"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Open `http://127.0.0.1:8001/docs` for Swagger.

Streamlit in another PowerShell window:

```powershell
.\.venv\Scripts\python.exe -m streamlit run frontend\streamlit.py --server.port 8503 --server.fileWatcherType none
```

Open `http://localhost:8503`. `--server.fileWatcherType none` avoids noisy file-watcher introspection of optional Transformers modules on some Windows setups; restart Streamlit manually after code changes. If the API and UI both use the local Qdrant folder, chat requests may conflict with Qdrant's single-process folder lock.

## Tests

Run the repeatable itinerary checks and print a sample generated schedule:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v -s tests\test_itinerary_algorithm.py
```

The suite covers saved places, schedule generation, budget estimates, city filtering, weekday closures, opening-time waits, profile/itinerary persistence, and replanning. Pytest prints the generated Giza schedule. Tests use temporary copies of the local SQLite and Qdrant artifacts; they do not modify the normal app database. The user reports that the earlier itinerary suite passed. Multi-city cases have since been added for road/rail/air estimates, traveler-entered durations, and itinerary persistence/replanning; those new cases still need to be run.

The repository also contains Phase 1 ingestion/API tests, Phase 2 RAG/chat tests, and Wikidata ingestion tests. Generate the local SQLite/Qdrant artifacts first, then run the full suite:

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v
```

The itinerary suite is focused on deterministic service/API-handler behavior; it does not start the full FastAPI embedding warmup. No current full-suite result is asserted here.

## Documentation and next steps

- [Detailed implementation status](docfile.md)
- [Ordered project plan with dependencies and completion checks](project_plan.md)

The next work is ordered: (1) run the new multi-city route checks and verify Streamlit refresh persistence, (2) review estimates and decide whether to connect live providers, (3) expand the budget to all ticket classes and trip costs with progress-aware replanning, (4) connect safe itinerary tools to chat, (5) complete Arabic RTL, (6) add a sourced restaurant catalog, (7) add accounts and authorization, (8) establish the evaluation/CI gate, and (9) package and deploy. Agreed product targets and each step's dependencies and completion checks are recorded in [project_plan.md](project_plan.md).
