# RehlaGuide implementation status

This status reflects the current `phase2-rag-chat` branch and its source tree, generated local data, tests, and configuration files.

## Overall status

The branch includes a working Phase 1 data and attraction API foundation plus a Phase 2 two-tier retrieval and grounded factual chat implementation. It also includes a Tier 2 Wikidata ingestion pipeline, persistent agent conversations and traveler preferences, a Streamlit traveler interface, and an imported Wikimedia Commons photo catalog for verified attractions.

The complete capstone product is still unfinished because itinerary planning and replanning, authenticated accounts and admin workflows, and container deployment are not implemented.

## Implemented

### Verified attraction data

- 29 verified attractions are stored in `data/raw_csv/attractions.csv`.
- 49 opening-hours records and 40 ticket-price records are available.
- SQLite models cover attractions, attraction photos, opening hours, ticket prices, analytics events, and unverified attractions.
- CSV ingestion normalizes days, times, dates, primary sessions, and numeric EGP values.
- Attraction status can be updated to open or closed with a closure reason.
- The generated local database is `data/rehlaguide.db`.

### Attraction photos and attribution

- `data/raw_csv/attraction_photos.csv` maps all 29 verified attraction IDs to reviewed Wikimedia Commons filenames.
- `data/scripts/ingest_commons_photos.py` fetches the image URL, Commons source-page URL, available author and license metadata, and fetch time in one batched API request.
- Running the importer without options previews the matches. `--write` upserts metadata into the `attraction_photos` SQLite table.
- Streamlit attraction cards display the imported image and available attribution, and link to the Commons file page. The app does not call Commons while users browse.
- The local SQLite database is git-ignored. A fresh checkout must ingest the attraction CSV first, then run the photo importer with `--write` to populate photo records.

### Verified RAG

- Nine bilingual Markdown source files are available under `data/raw_md`.
- The verified corpus produces 174 chunks, with 87 English chunks and 87 Arabic chunks.
- Qdrant stores the verified collection as `rehlaguide_attractions`.
- `intfloat/multilingual-e5-small` is used for passage and query embeddings.
- Retrieval supports city, category, language, and maximum-duration metadata filters.
- Verified retrieval joins live SQLite details so current status, hours, and prices are not stored only in vectors.

### Grounded chat

- `POST /api/v1/chat` is implemented in `app/api/v1/chat.py`.
- English and Arabic language detection is implemented.
- Query parsing supports attraction aliases, cities, categories, and duration filters.
- Named verified attractions, discovery queries, semantic matches, and unknown queries are routed separately.
- Deterministic answers are available without an LLM API key.
- Optional Gemini and Groq providers are supported through environment settings.
- LLM responses are checked for language compliance and Tier 2 operational-data leakage.
- Unknown questions return a clear no-matching-data response.
- Cached answers are invalidated when a referenced verified attraction changes status.

### Agent and conversation

- `app/services/agent_service.py` owns intent routing and a bounded, allowlisted tool dispatcher. When an LLM is configured, it proposes a constrained JSON plan that is validated against a closed Pydantic schema; otherwise a deterministic policy supplies the plan. Only `load_traveler_profile` and `search_travel_knowledge` can execute.
- `app/services/conversation_service.py` is the shared application service used by FastAPI and Streamlit.
- `conversation_sessions`, `conversation_messages`, and `traveler_profiles` persist anonymous sessions, ordered user/assistant/tool turns, and structured preferences in SQLite.
- Recent user/assistant messages are included as conversational context. Follow-up questions can resolve names from the prior answer, including supplementary Wikidata sites.
- Saved destination and interests can shape broad catalog searches. Preferences are passed to the LLM as user-provided personalization context, never as verified attraction facts.
- English/Arabic routing, language selection, deterministic fallback, Arabic/English output checks, and the existing Tier 2 operational-data guardrails remain active.
- The Streamlit session ID is stored in the URL to survive refreshes. The session routes have no authentication; anyone with the ID can read or update that conversation. This is appropriate only for the current prototype.
- No itinerary tool is registered because deterministic scheduling and replanning are not implemented.

### Tier 2 Wikidata pipeline

- A Wikidata snapshot is stored in `data/raw_wikidata`.
- The snapshot contains approximately 2,400 source records.
- `data/scripts/fetch_wikidata.py` can fetch and optionally enrich the snapshot with Wikipedia lead summaries.
- `data/scripts/ingest_wikidata.py` cleans the snapshot and loads `unverified_attractions` in SQLite.
- The Tier 2 Qdrant collection is `rehlaguide_wikidata_unverified`.
- The ingestion pipeline removes modern city records, invalid coordinates, records without substance, and duplicate matches to verified attractions.
- Tier 2 records are marked unverified and history-only.
- The validation template rejects hours, prices, fees, admission data, and phone numbers.
- Tier 2 text is sanitized again at retrieval time before it reaches an answer.

### Analytics

- Analytics events are stored in the `analytics_events` table.
- Attraction lookup and chat events record language, data tier, city, referenced attractions, cache status, and latency.
- `GET /api/v1/analytics/summary` returns query counts, cache rate, latency, language distribution, tier distribution, event types, top cities, and top attractions.

### Tests and generated data

- Phase 1 tests remain in `tests/test_phase1_ingestion.py`.
- Phase 2 RAG and chat tests are in `tests/test_phase2_rag_and_chat.py`.
- Wikidata ingestion tests are in `tests/test_wikidata_ingestion.py`.
- `tests/conftest.py` isolates tests using temporary copies of SQLite and Qdrant and forces the deterministic LLM fallback.
- Generated local artifacts include `data/rehlaguide.db` (including the 29 imported photo records), `data/processed_chunks.json`, and `data/qdrant_db`.

## Not implemented

### Itinerary planning

- `app/api/v1/itineraries.py` is empty.
- No deterministic scheduling engine exists.
- No geographic clustering, travel buffers, opening-window insertion, last-entry handling, pace rules, or budget-aware itinerary generation exists.
- No completed-day preservation or closure replanning exists.
- `ChatResponse` still contains itinerary fields for future use, but the chat endpoint currently returns factual Q&A with `intent="qa_factual"`.

### Conversation state

- `session_id` identifies an anonymous SQLite conversation session and is included in responses and analytics.
- Traveler preferences and up to 200 user/assistant/tool messages per session are persisted in SQLite; the agent uses the most recent 12 user/assistant messages as context.
- Session profile/history endpoints support reading a conversation, updating preferences, and clearing messages while keeping the profile.
- Chat routing does not yet create or modify itineraries; profile preferences can guide broad attraction discovery.

### User interfaces

- `frontend/streamlit.py` now provides Home, Explore, Destinations, Restaurants & Cafés, AI Trip Planner, Admin, and About views.
- The interface uses the supplied UI reference images for hero sections and follows their navy, gold, cream, card, badge, and map visual language.
- Explore and Destinations provide filters, attraction cards, open-status badges, add-to-trip actions, and a Folium map.
- Attraction cards show their Commons image, available author/license credit, and source-page link from SQLite.
- Main navigation uses a full-width wrapping selector so labels remain readable on smaller screens.
- The planner view connects its chat panel to the branch's grounded RAG services and displays current traveler preferences.
- The Admin view displays analytics summary cards, query trends, response tiers, and top destinations from SQLite events.
- Persistent itinerary cards, live itinerary generation, Arabic RTL layout, and authenticated admin workflows are not implemented.

### Deployment and operations

- `docker-compose.yml` is empty.
- No Dockerfile or production deployment configuration exists.
- No CI/CD workflow is present.
- CORS remains open to all origins for development.
- No load or latency benchmark verifies the project targets.
- No automated ten-case capstone evaluation benchmark exists.

## Configuration status

`.env.example` now documents LLM providers, model names, retrieval thresholds, cache settings, database path, Qdrant path, and collection settings. Copy it to `.env` before adding provider keys.

The default `LLM_PROVIDER=auto` uses Gemini when configured, Groq as the next provider when configured, and the deterministic fallback when no key is available. `LLM_PROVIDER=none` forces deterministic behavior.

## Verification note

The existing test-suite result (`87 passed, 11 skipped in 42.84s`) predates the Commons photo importer and is recorded as a baseline. The photo metadata import was completed separately for all 29 manifest entries.

## Completion status by project area

| Area | Status |
|---|---|
| Phase 1 schemas, SQLite, ingestion, and attraction API | Implemented |
| Verified bilingual chunking and Qdrant indexing | Implemented |
| Phase 2 retrieval and grounded factual chat | Implemented |
| Optional LLM providers and guardrails | Implemented |
| Tier 2 Wikidata ingestion and history-only fallback | Implemented |
| Analytics API | Implemented |
| Agent routing, bounded tools, and persistent conversation/profile memory | Implemented for the current local catalog tools |
| Itinerary generation and replanning | Not implemented |
| Streamlit traveler frontend | Implemented as a UI and factual-chat surface |
| Admin dashboard UI | Implemented; expanded backend and authentication remain planned |
| Docker deployment | Not implemented |
| Full end-to-end product | Incomplete |
