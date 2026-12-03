# RehlaGuide project plan

## Current status

The current `itinerary_algorithm` branch includes the verified attraction/data APIs, bilingual grounded chat with anonymous persistent conversation/profile state, Wikidata historical fallback, analytics, Streamlit discovery/planner UI, persistent saved places, and a deterministic one-city itinerary generator/replanner.

The project is a working prototype. The explicit Streamlit/API itinerary workflow is implemented. Natural-language itinerary tool use, multi-city travel, full Arabic RTL, authentication, verified restaurant data, production routing, and deployment are not complete. See [README.md](README.md) for run instructions and [docfile.md](docfile.md) for the implementation details and limits.

## Implemented areas

### Verified data and attraction API

- 29 verified attractions, 49 opening-hour records, 40 ticket-price records, and reviewed Commons photo filenames.
- SQLite ingestion with normalized weekday/time/date and numeric-price fields where available.
- Attraction list filters, detail lookup, hours/prices, open/closed status updates, and source/verification data.
- Bilingual verified narrative corpus with 174 English/Arabic chunks indexed in Qdrant.

### RAG, chat, and conversation state

- English/Arabic detection and parsing, attraction aliases, city/category/duration filters, grounded two-tier retrieval, cache, and invalidation after status changes.
- Deterministic answer fallback and optional guarded Gemini/Groq providers.
- Wikidata supplementary history pipeline with operational facts excluded.
- Bounded allowlisted profile/search tools; persistent anonymous conversations, profile preferences, and recent-turn context.
- Follow-up place resolution and direct concise opening-hours answers.
- Active itinerary settings/stops are available to profile-memory answers. Chat does not currently invoke itinerary generation/modification as a tool.

### Itinerary engine and trip UI

- Saved verified attractions persist by anonymous conversation session.
- Deterministic one-city daily schedule generation with nearest-neighbor stop ordering, coordinate-based road-adjusted travel estimates, weekday/opening-window insertion, and relaxed/moderate/packed capacity rules.
- Current open/closed status is applied at generation and replan time; missing machine hours are labeled as an assumption; overflow is reported.
- Ticket-admission estimate by visitor group/traveler count, with partial-estimate indication where data is missing.
- Latest active itinerary persists per session; explicit additions/removals and status/hour changes can trigger a rebuild.
- Streamlit My trip shows saved places, schedule cards, estimates, external map links, cross-city exclusion notice, and replan controls.

### UI and analytics

- Home, Explore, Destinations, My trip, AI trip planner, Restaurants & cafés preview, About, and Admin pages.
- Sourced Commons imagery and attribution; Folium exploration map; English/Arabic chat setting.
- Analytics API and dashboard for event counts, cache, latency, language/tier, city, and popular attractions.

## Next implementation priorities

### 1. Conversation-to-itinerary orchestration

- Add a constrained itinerary tool that can use saved profile and saved places after clear user intent.
- Support natural-language edits such as adding/removing a stop, changing duration, or replanning after a closure.
- Keep factual chat separate from itinerary mutations and ask for missing scheduling inputs when needed.

### 2. Multi-city planning and live routes

- Choose a routing provider and define how city-to-city travel, transport modes, overnight stays, and travel-day capacity work.
- Cluster by city/zone, assign travel days, and show the provider source, estimated time, and limitations.
- Keep deterministic fallback behavior when a routing service is unavailable.

### 3. Schedule quality and cost coverage

- Add regression cases for closed weekdays, multiple opening sessions, last entry, daylight/time boundaries, duration overflow, and insufficient days.
- Add traveler ticket categories/ages and mixed-group pricing.
- Add transport, meals, and lodging estimates only when sourced and clearly marked.
- Support marking completed stops and rebuilding only the remaining itinerary after delays.

### 4. UI and data expansion

- Translate all Streamlit pages and deliver complete Arabic RTL, not just Arabic chat answers.
- Add a sourced restaurant/café dataset and search API before presenting those listings as live data.
- Improve itinerary map presentation with route lines and clearly differentiated estimate versus live route.

### 5. Security and production delivery

- Add authenticated accounts and authorization for private sessions, admin, and attraction status changes.
- Restrict CORS, secure configuration, and review external data attribution/storage terms.
- Add Dockerfile and functional compose setup, CI checks, smoke tests, and performance/error monitoring.

## Ownership areas

| Area | Responsibility | Main files |
|---|---|---|
| Agent and conversation | Prompt policy, routing, session state, bounded tools | `app/services/agent_service.py`, `conversation_service.py`, `llm_service.py` |
| Data and RAG | Verified content, Wikidata, chunking, retrieval | `data/`, `app/services/rag_service.py`, `vector_store.py` |
| Itinerary algorithm | Scheduling, geography, time windows, price estimate, replan | `app/services/itinerary_service.py`, `app/api/v1/itineraries.py` |
| Backend API | Schemas, persistence, middleware, endpoint contracts | `app/api/v1/`, `app/models.py`, `app/schemas.py` |
| Frontend and map | Streamlit pages, trip flow, maps, language/RTL | `frontend/streamlit.py` |
| QA and dashboard | Automated checks, evaluation, analytics, CI | `tests/`, `app/api/v1/analytics.py` |

## Completion criteria for the full product

- Travelers can browse verified places, ask grounded questions, and clearly distinguish supplementary history from verified operational facts.
- Travelers can save places and create, edit, and replan single- and multi-city itineraries with transparent opening-hour, route, and cost assumptions.
- The app offers complete English and Arabic/RTL flows and sourced restaurant information.
- Private traveler data and admin operations are protected by authentication and authorization.
- Automated ingestion, chat, itinerary edge-case, security, and smoke checks pass in CI.
- The documented container deployment starts successfully and reports runtime health and provider failures.
