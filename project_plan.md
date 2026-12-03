# RehlaGuide project plan

## Current starting point

The `phase2-rag-chat` branch has completed the verified attraction foundation and the Phase 2 grounded factual chat layer. It also includes the Tier 2 Wikidata ingestion and retrieval path.

The current implementation is ready to extend from factual question answering into itinerary planning and user-facing delivery.

The Streamlit traveler interface is now implemented as the first user-facing layer. It provides the visual shell, exploration views, map, grounded planner chat, and analytics overview while the itinerary backend is being built.

## Completed phases

### Phase 1: Verified data and attraction API

- 29 verified attractions, 49 opening-hours records, and 40 ticket-price records
- SQLite persistence with normalized days, times, dates, and EGP values
- FastAPI attraction list, detail, health, and status routes
- Bilingual Markdown knowledge base
- Verified Qdrant collection with 174 English and Arabic chunks
- Phase 1 integrity and API tests

### Phase 2: Two-tier RAG and grounded chat

- English and Arabic query detection
- Attraction alias matching and discovery filters
- Verified semantic retrieval with SQLite operational-data joins
- Tier 2 Wikidata retrieval for supplementary historical context
- Tier separation that prevents unverified hours and prices from entering answers
- Deterministic grounded answer generation
- Optional Gemini and Groq providers with response guardrails
- Cache hits and targeted invalidation after attraction status changes
- Analytics events and summary endpoint
- Automated Phase 2 and Wikidata tests

## Next phases

### Phase 3: Deterministic itinerary engine

Implement a scheduling service that uses the verified attraction records.

1. Extract a structured traveler profile from a planning request.
2. Select attractions by city, category, interests, duration, open status, and visitor group.
3. Group attractions geographically to reduce unnecessary travel.
4. Calculate visit durations and transit buffers.
5. Fit stops into opening hours and last-entry limits.
6. Apply relaxed, moderate, and packed pacing rules.
7. Return `ItineraryResponse` objects using the existing schemas.
8. Add deterministic tests for overlapping stops, closed sites, last entry, and insufficient time.

### Phase 4: Conversation state and replanning

The first stateful-conversation milestone is implemented: SQLite stores anonymous sessions,
conversation turns, and structured traveler preferences; the bilingual router resolves
follow-ups and uses an allowlisted tool dispatcher for profile lookup and grounded retrieval.

Remaining itinerary work:

1. Persist active itineraries and route messages into itinerary planning and modifications.
2. Support swapping, removing, and adding attractions to an active itinerary.
3. Preserve completed days when a user reports a delay.
4. Remove closed attractions and recalculate the affected future schedule.
5. Keep the response language consistent across turns and replans.
6. Add tests for first-time travelers, Arabic families, single-fact questions, and mid-trip disruptions.

### Phase 5: Traveler interface

Extend the implemented `frontend/streamlit.py` interface.

1. Continue the English and Arabic planner chat experience.
2. Display grounded answers with source URLs and verification dates.
3. Connect day-by-day itinerary cards after the scheduling service is available.
4. Display opening hours, ticket categories, visit durations, and visitor tips.
5. Keep the Folium map connected to live itinerary stops.
6. Add controls for itinerary edits and replanning.
7. Support Arabic RTL presentation.

### Phase 6: Analytics dashboard and operations

Extend the implemented Admin view around the existing analytics API.

1. Display destination popularity and query volume.
2. Display language, intent, data tier, cache-hit, and latency distributions.
3. Display attraction data freshness and missing source coverage.
4. Add provider usage and failure reporting.
5. Add performance checks for the project latency targets.

### Phase 7: Deployment and release

1. Add a Dockerfile for the FastAPI service.
2. Complete `docker-compose.yml` for the API, frontend, and required storage services.
3. Move all deploy-time settings into environment variables.
4. Restrict CORS for production.
5. Add CI for tests, data verification, and syntax checks.
6. Document database, verified Qdrant, and Wikidata refresh procedures.
7. Add a production smoke test for health, attraction lookup, chat, and analytics.

## Ownership plan

| Role | Responsibility | Main areas |
|---|---|---|
| Agent and conversation lead | Session state, routing, prompts | `app/api/v1/chat.py`, new session services |
| Data and RAG engineer | Verified corpus, Wikidata refresh, retrieval | `data/`, `rag/`, `app/services/rag_service.py` |
| Itinerary algorithm lead | Scheduling and replanning | new itinerary services, `app/api/v1/itineraries.py` |
| Backend API lead | API contracts, persistence, cache, logs | `app/`, `app/core/` |
| Frontend and map lead | Streamlit, cards, map, RTL | `frontend/streamlit.py` |
| QA and dashboard lead | Tests, analytics, CI, evaluation | `tests/`, `app/api/v1/analytics.py` |

## Definition of done

- Users can ask verified factual questions in English or Arabic.
- The system clearly separates verified operational facts from supplementary historical context.
- The system gives an explicit response when a requested attraction is not covered.
- Users can create, modify, and replan itineraries.
- Generated stops satisfy opening hours, travel buffers, duration, and closure constraints.
- The traveler can view grounded answers, discovery cards, and a map.
- The traveler can view generated itinerary cards after the scheduling service is connected.
- Administrators can inspect usage, language, data tier, cache, latency, and health metrics.
- The complete test suite and capstone evaluation suite pass.
- The documented Docker deployment starts successfully.
