# RehlaGuide project plan

## Objective

Deliver a bilingual English and Arabic tourism assistant for Egypt that answers operational questions from verified structured data and produces feasible itineraries through deterministic scheduling. The assistant should preserve trip state across conversation turns and replan remaining days when a delay or closure occurs.

## Current baseline

The repository already has the Phase 1 data and API foundation.

- 29 attractions, 49 opening-hours records, and 40 ticket-price records
- SQLite persistence through SQLModel
- Normalized hours, days, dates, and EGP prices
- Attraction list, detail, health, and status-update endpoints
- Bilingual Markdown source corpus and structure-aware chunk generation
- Optional local Qdrant indexing with multilingual E5 embeddings
- Phase 1 verification scripts and tests

The implementation plan below starts from that baseline.

## Workstreams

### Workstream 1: Agent and conversation

Build the conversation boundary around the existing `ChatRequest` and `ChatResponse` schemas.

1. Detect English or Arabic and extract destination, dates or duration, interests, pace, budget, group type, and accessibility needs.
2. Persist a structured traveler profile by session ID.
3. Route factual questions, itinerary requests, itinerary modifications, and clarification turns.
4. Add response-language enforcement and grounded-answer instructions.
5. Connect the agent to attraction lookup, retrieval, scheduling, and replanning tools.

### Workstream 2: Data and retrieval

Complete the retrieval layer while preserving the SQL and vector boundary.

1. Validate every source record and define a refresh process for hours and prices.
2. Build the Qdrant query service with English and Arabic query support.
3. Add metadata filters for attraction, city, category, duration, language, and chunk type.
4. Implement query and passage prefixes required by the E5 model.
5. Combine retrieved narrative context with exact SQL operational facts.
6. Return an explicit unknown result when a required operational fact is unavailable.

### Workstream 3: Deterministic itinerary engine

Implement the scheduling service behind the existing itinerary schemas.

1. Group candidate attractions by city or geographic zone.
2. Calculate visit duration, travel buffers, opening windows, and last-entry limits.
3. Generate schedules without overlapping minutes.
4. Respect pace, budget, visitor group, climate, accessibility, and language preferences where data supports them.
5. Add itinerary modification operations such as swapping or removing a stop.
6. Preserve completed days during disruption replanning.
7. Drop closed attractions and recalculate only the affected remaining schedule.

### Workstream 4: Backend API and caching

Extend the versioned API structure after the existing attraction routes.

1. Add `POST /api/v1/chat`.
2. Add itinerary creation and modification routes under `/api/v1/itineraries`.
3. Add retrieval and factual-answer services behind the chat route.
4. Add session and itinerary persistence.
5. Replace or supplement the local TTL cache with a configurable cache backend.
6. Add structured logs, request IDs, latency measurements, and error responses.
7. Restrict CORS and move settings into environment-backed configuration.

### Workstream 5: Traveler interface

Implement the Streamlit traveler experience in `frontend/streamlit.py`.

1. Add a chat panel for English and Arabic input.
2. Render day-by-day itinerary cards with time, duration, price, opening-hour source, and visitor tips.
3. Add an interactive attraction map from stored coordinates.
4. Add itinerary editing controls for swaps, removals, and replanning.
5. Support Arabic RTL layout and preserve the response language across turns.
6. Display factual sources and unknown-data responses clearly.

### Workstream 6: Admin analytics and quality

Implement the admin route and dashboard in `app/api/v1/analytics.py` and the frontend layer.

1. Track destination popularity and query volume.
2. Track query language and intent distribution.
3. Track cache hits, response latency, retrieval failures, and provider usage.
4. Display database freshness and missing-source coverage.
5. Add the ten-case evaluation benchmark covering factual answers, itinerary feasibility, Arabic output, and disruption replanning.
6. Add CI to run parser tests, data verification, API tests, and formatting checks.

## Phased schedule

### Phase 1: Data schema and API contracts

The repository contains most of this phase. Keep the Pydantic and SQLModel contracts stable while completing environment configuration and documenting the data refresh process.

### Phase 2: Walking skeleton and retrieval

Implement `rag/retrieval.py`, the factual query service, and the chat route. Connect one simple UI flow that answers verified single-fact questions in English and Arabic.

### Phase 3: Deterministic itinerary engine

Implement scheduling, transit buffers, opening windows, pace constraints, itinerary modification, and closure replanning. Expose the service through the itinerary routes and agent tools.

### Phase 4: Traveler UI and dashboard

Complete the Streamlit interface, map rendering, Arabic RTL support, day cards, itinerary editing, and admin analytics views.

### Phase 5: Evaluation and deployment

Add the evaluation benchmark, caching and latency measurements, CI/CD, production environment configuration, Dockerfile, and a working `docker-compose up` deployment.

## Suggested six-person ownership

| Role | Primary ownership | Main files or areas |
|---|---|---|
| Agent and conversation lead | Routing, session state, prompts | `app/api/v1/chat.py`, agent services |
| Data and RAG engineer | Source data, chunking, retrieval | `data/`, `rag/` |
| Itinerary algorithm lead | Scheduling and replanning | itinerary service, `app/api/v1/itineraries.py` |
| Backend API and caching lead | FastAPI, persistence, cache, logs | `app/`, configuration |
| Frontend and map lead | Traveler UI and RTL support | `frontend/streamlit.py` |
| QA and dashboard lead | Analytics, evaluation, CI | `app/api/v1/analytics.py`, `tests/`, CI |

## Definition of done

- A user can ask for an Egyptian itinerary in English or Arabic.
- The system persists the traveler constraints across turns.
- The system answers prices and opening hours from structured data with source and verification metadata.
- The system states when an operational fact is unavailable.
- Generated stops fit opening hours, last entry, visit durations, and travel buffers.
- A closure or delay preserves completed days and recalculates the remaining itinerary.
- The traveler can see the itinerary on cards and a map.
- Administrators can inspect demand, language, latency, cache, and health metrics.
- `docker-compose up` starts the documented deployment.
- The complete test and evaluation suite passes against the current data snapshot.
