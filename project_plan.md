# RehlaGuide project plan

## Scope decisions
- Current client: Streamlit.
- Traveler-facing itinerary: one city at a time. Travelers may keep saved places in multiple cities and create separate plans.
- Route estimates in the local scheduler are clearly labeled estimates. There is no live directions, timetable, booking, or transport-fare provider.
- Budget shows verified ticket amounts by traveler class plus separately labeled traveler-entered transport, meal, and lodging costs.
- Operational facts require source and verification dates where the data source provides them. Verified facts, calculated estimates, and community/provider data remain distinct.
- Anonymous sessions are a prototype convenience, not account authentication.

## Work completed in this branch

| Workstream | Implemented |
|---|---|
| Agent and conversation | EN/AR language handling, grounded answer routing, bounded allowlisted search/profile/itinerary tools, persisted session history and preferences, confirmation before destructive itinerary actions, deterministic fallback |
| Data and RAG | 29 verified attractions, bilingual narrative corpus and E5/Qdrant indexing, supplementary Wikidata history tier, safe filtering of operational claims, name/filter plus semantic retrieval |
| Itinerary algorithm | Deterministic single-city scheduling, geographic stop ordering, opening-window/day/last-entry handling, daily pace, local road-time estimates, all supported ticket classes, optional cost inputs, persisted progress and replan |
| Backend and caching | Versioned FastAPI endpoints, SQLModel/Pydantic contracts, SQLite, TTL caches, optional shared API-key middleware, request IDs/duration headers, access/error logs |
| Streamlit and maps | Main traveler/admin pages, FastAPI chat client, save/plan/replan flows, Folium maps, restaurant search, Arabic navigation labels and RTL layout direction |
| QA and packaging | Dedicated 40-case suites for itinerary budget/progress, agent trip actions, restaurant discovery, middleware, UI localization/navigation, API client, RAG safety, and analytics; CI workflow; gated GHCR release workflow; Docker image and Compose startup |
| Restaurants | On-demand OpenStreetMap Overpass search with bounded query, in-memory cache, OSM links and attribution; all records explicitly unverified community data |

The focused 40-case files are `tests/test_itinerary_budget_progress.py`, `tests/test_chat_itinerary_actions.py`, `tests/test_restaurant_discovery.py`, `tests/test_backend_middleware.py`, `tests/test_streamlit_ui_contract.py`, `tests/test_frontend_api_client.py`, `tests/test_rag_safety.py`, and `tests/test_analytics_quality.py`.

## Remaining work in priority order

### 1. Run and fix the full user-owned regression pass
The implementation suites are written, but this coding session does not execute pytest per the user's standing instruction. After building local SQL/Qdrant artifacts, run `python -m pytest -v` from the project virtual environment. Resolve any failing cases and repeat the run locally and in CI.

**Acceptance:** every current test passes, including the new API middleware and Streamlit-to-FastAPI path. Manually verify a chat turn, refresh persistence, plan generation, completed-stop replan, Arabic display, and restaurant provider failure.

### 2. Complete Arabic UI translation
Translate all navigation-adjacent text, forms, validation/errors, itinerary notes, accessibility labels, and admin/restaurant content. Check RTL wrapping, mixed Arabic/Latin names, dates, prices, controls, and maps at desktop and mobile widths.

**Acceptance:** a traveler can complete browse → save → chat → plan → progress/replan in Arabic without untranslated task-critical text or layout overlap.

### 3. Add account authentication and ownership
Replace anonymous session IDs as the access boundary with authenticated users. Scope chat, profile, saved places, and itineraries to the signed-in owner. Add roles for admin-only status updates and analytics. Add migration, retention, deletion, and privacy behavior.

`API_ACCESS_KEY` is only a shared service key; it does not provide per-user isolation. `ADMIN_ACCESS_KEY` protects the Streamlit dashboard entry, not a complete role system.

**Acceptance:** one user cannot read or change another user's data, and privileged operations require an administrator role.

### 4. Decide on live travel providers (optional)
The user-facing product remains one-city planning, so no intercity provider is needed in this UI. If live within-city driving/transit or route estimates are required, select a provider after confirming Egypt coverage, pricing, storage terms, attribution, quotas, and latency. Add the provider behind a routing adapter; preserve the clearly labeled offline estimate when the service fails.

**Acceptance:** provider routes show provider, retrieval time, mode, and failure/fallback state; never present the fallback as live traffic.

### 5. Deploy the released container to a runtime
CI runs tests and builds the Docker image. Version tags run release checks and publish the image to GHCR. Runtime deployment still needs a hosting platform, deployment credentials, persistent-volume setup, and rollback policy.

**Acceptance:** deployment is automated for the selected platform, reports health, and keeps persistent data across restart/upgrade.

## Explicit non-goals for this branch
- React client; Streamlit remains the agreed client.
- Multi-city planning controls in the traveler UI; the prototype API retains experimental support, but the app makes separate one-city plans.
- Live travel booking, price guarantees, or unverified restaurant ratings/reviews.
- Treating anonymous session IDs or the shared API key as account authentication.

## Team ownership map

| Role | Main ownership | Code |
|---|---|---|
| Agent & conversation | Routing, memory, bounded tools, language guardrails | `app/services/agent_service.py`, `conversation_service.py`, `llm_service.py` |
| Data & RAG | Source ingestion, chunking, vectors, retrieval | `data/`, `app/services/rag_service.py`, `vector_store.py` |
| Itinerary algorithm | Scheduling, budgets, geographic ordering, replanning | `app/services/itinerary_service.py`, `app/api/v1/itineraries.py` |
| Backend API & caching | Routes, schemas, persistence, middleware, logs | `app/api/v1/`, `app/models.py`, `app/schemas.py`, `app/core/middleware.py` |
| Frontend & map | Streamlit flows, API client, map, Arabic layout | `frontend/` |
| QA & dashboard | Regression suites, analytics, CI and packaging | `tests/`, `.github/workflows/ci.yml`, Docker files |
