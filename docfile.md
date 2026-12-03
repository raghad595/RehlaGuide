# RehlaGuide implementation status

This document describes what is present in the repository at the time of review and what remains to be built. It is based on the source tree, source files, configuration files, CSV data, Markdown knowledge base, and test definitions.

## Status summary

The project is at a Phase 1 foundation stage. Data contracts, SQLModel persistence, CSV normalization, SQLite ingestion, structured Markdown chunking, optional Qdrant indexing, and attraction API functionality are present. The end-to-end assistant described in the project report is not complete.

## Done

### Data and persistence

- 29 attraction records are defined in `data/raw_csv/attractions.csv`.
- 49 opening-hours records are defined in `data/raw_csv/opening_hours.csv`.
- 40 ticket-price records are defined in `data/raw_csv/ticket_prices.csv`.
- `app/models.py` defines `Attraction`, `OpeningHour`, and `TicketPrice` tables.
- `app/db/database.py` initializes a SQLite database at `data/rehlaguide.db`.
- CSV ingestion is idempotent and refreshes parent and child tables in foreign-key order.
- Opening days, times, dates, and primary sessions are normalized during ingestion.
- Ticket prices preserve raw values and extract numeric EGP values when possible.
- Attraction open or closed state and a closure reason are stored in the database model.

### API

- `app/main.py` creates the FastAPI application.
- `GET /health` is implemented.
- `GET /api/v1/attractions` is implemented.
- Attraction listing supports city, category, maximum visit duration, and open-status filters.
- `GET /api/v1/attractions/{attraction_id}` returns attraction details with related hours and prices.
- `PATCH /api/v1/attractions/{attraction_id}/status` supports closure and reopening updates.
- Attraction detail responses use a five-minute in-memory TTL cache.
- Pydantic schemas define contracts for attractions, itinerary objects, chat requests, and chat responses, even where the related routes are not yet implemented.

### RAG preparation

- Nine bilingual Markdown source files are present under `data/raw_md`.
- `rag/chunk_documents.py` parses attraction headings and optional attraction IDs.
- `data/scripts/ingest_vectors.py` separates English and Arabic content.
- The vector pipeline groups content into three chunk types per language.
- The pipeline uses `intfloat/multilingual-e5-small` and can create a local Qdrant collection named `rehlaguide_attractions`.
- `data/processed_chunks.json` and `data/qdrant_db/` are generated outputs, not source files in the current repository.

### Verification and tests

- `data/scripts/verify_phase1_data.py` checks referential integrity, Egyptian coordinate bounds, normalized hours and prices, JSON chunk parity, and Qdrant chunk parity.
- `tests/test_phase1_ingestion.py` contains parser tests and API smoke tests.
- The test definitions cover a target database count of 29 attractions and verify cache invalidation during status updates.

## Not done

### Conversational agent

- `app/api/v1/chat.py` is empty.
- There is no intent extraction from natural language.
- There is no session memory or structured traveler profile persistence.
- There is no English and Arabic response-language guardrail.
- There is no tool-calling loop or limit on model calls per turn.

### Itinerary generation

- `app/api/v1/itineraries.py` is empty.
- There is no deterministic scheduling engine.
- There is no geographic clustering, transit-buffer calculation, opening-hour window insertion, or pace handling.
- There is no completed-day preservation or disruption replanning workflow.
- The itinerary Pydantic schemas exist, but no service currently creates `ItineraryResponse` objects.

### Retrieval and grounded answers

- `rag/retrieval.py` is empty.
- There is no query embedding, metadata filtering, hybrid retrieval, or runtime Qdrant search.
- There is no service that combines SQL operational facts with retrieved narrative content.
- There is no explicit unknown-fact response path for unavailable prices or hours.

### Frontend and analytics

- `frontend/streamlit.py` is empty.
- There is no split-screen traveler interface.
- There is no day-by-day itinerary card layout, interactive map, or Arabic RTL presentation.
- `app/api/v1/analytics.py` is empty.
- There is no admin dashboard, query-language tracking, destination popularity view, health view, or cache-hit reporting.

### Deployment and configuration

- `docker-compose.yml` is empty.
- `.env.example` is empty.
- There is no Dockerfile, production server configuration, provider configuration, or secrets management integration.
- CORS is currently open to all origins for development.
- The project has no license file.

### Quality and production readiness

- The latency targets in the project report are not measured.
- No load, concurrency, or cache-performance tests are present.
- No CI/CD workflow is present.
- No automated evaluation benchmark for the ten target cases is present.
- Operational source freshness is represented in data fields, but no refresh or verification workflow is implemented.
- The current implementation does not provide a production guarantee for hallucination-free operational answers because the LLM and retrieval path do not exist yet.

## Verification note

The local environment used for this review does not have `pytest` installed, so the test suite was not executed. The repository was inspected statically. Run the setup and ingestion commands in `README.md`, then run `python -m pytest -v` to verify the generated data and API behavior.

## Completion criteria for the planned product

The product can be considered complete when the chat, retrieval, itinerary, replanning, traveler UI, admin dashboard, configuration, deployment, and evaluation components are implemented and connected through the existing schemas and API versioning structure. The Phase 1 verification suite should pass after every data refresh.
