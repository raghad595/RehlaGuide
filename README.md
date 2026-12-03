# RehlaGuide

RehlaGuide is a bilingual English and Arabic tourism assistant for Egypt. The current branch contains the Phase 1 attraction data foundation and a Phase 2 grounded question-answering system with two retrieval tiers.

The verified tier uses structured SQLite records for operational facts and a bilingual Qdrant collection for narrative content. The supplementary tier uses Wikidata-derived historical content and deliberately excludes operational claims such as opening hours, ticket prices, fees, and phone numbers.

## Current capabilities

- FastAPI health and attraction APIs
- Attraction filtering by city, category, visit duration, and open status
- Attraction details with opening hours, ticket prices, coordinates, source URLs, and verification dates
- Attraction closure and reopening updates
- Bilingual English and Arabic query detection
- Verified factual chat through `POST /api/v1/chat`
- Policy-routed, bounded agent tools for traveler-profile lookup and grounded knowledge retrieval
- Persistent conversation history and traveler preferences stored in SQLite
- Follow-up resolution using recent verified or supplementary place references
- Deterministic grounded answer fallback when no LLM key is configured
- Optional Gemini and Groq answer generation with language and grounding guardrails
- Semantic retrieval with `intfloat/multilingual-e5-small`
- Metadata filtering by city, category, language, and visit duration
- Cache hits for repeated questions and targeted cache invalidation after status updates
- Analytics event logging and summary API
- Tier 2 Wikidata fetching, cleaning, SQLite storage, and Qdrant indexing
- Streamlit traveler UI with Home, Explore, Destinations, Restaurants & Cafés, AI Trip Planner, Admin, and About views
- Folium attraction map and filterable verified attraction cards
- One Wikimedia Commons photo per verified attraction, with available author/license attribution stored in SQLite
- Planner chat connected to the branch's grounded RAG services
- Phase 1, Phase 2, and Wikidata ingestion tests

The itinerary engine and API, authenticated accounts, expanded admin backend, and Docker deployment are still planned work.

## Architecture

```text
User question
    |
    v
POST /api/v1/chat
    |
    +--> language detection and query parsing
    |
    +--> Tier 1 verified retrieval
    |       |-- SQLite operational facts
    |       `-- Qdrant verified narrative chunks
    |
    `--> Tier 2 supplementary retrieval when the site is not verified
            `-- Qdrant Wikidata historical content only
    |
    v
Deterministic answer or optional Gemini/Groq answer
```

Operational facts remain in SQLite. The verified Qdrant collection contains historical context, highlights, FAQs, visitor guidance, and accessibility text. The Wikidata collection is filtered and sanitized before it can reach an answer.

## Repository layout

```text
.
├── app/
│   ├── api/v1/
│   │   ├── attractions.py       Attraction data and status API
│   │   ├── analytics.py         Analytics summary API
│   │   ├── chat.py              Grounded factual chat API
│   │   └── itineraries.py       Reserved for itinerary API
│   ├── core/config.py           Environment-backed settings
│   ├── db/database.py           SQLite engine and sessions
│   ├── main.py                  FastAPI application entry point
│   ├── models.py                SQLModel tables
│   ├── schemas.py               Pydantic request and response contracts
│   └── services/
│       ├── analytics_service.py Event logging and aggregation
│       ├── agent_service.py     Policy router and bounded tool executor
│       ├── attraction_service.py SQLite attraction reads
│       ├── conversation_service.py Session, profile, and message persistence
│       ├── llm_service.py       Provider calls and grounded fallbacks
│       ├── query_parsing.py     Language, aliases, and filter parsing
│       ├── rag_service.py       Two-tier retrieval and cache
│       └── vector_store.py      Shared embedder and Qdrant client
├── data/
│   ├── raw_csv/                 Verified attraction tables and Commons photo manifest
│   ├── raw_md/                  Verified bilingual narrative content
│   ├── raw_wikidata/            Tier 2 Wikidata snapshot and chunks
│   └── scripts/                 Ingestion, fetch, index, and verification tools
├── frontend/streamlit.py        Streamlit traveler interface
├── tests/
│   ├── test_phase1_ingestion.py
│   ├── test_phase2_rag_and_chat.py
│   └── test_wikidata_ingestion.py
├── .env.example
├── requirements.txt
├── docker-compose.yml
└── pytest.ini
```

## Data inventory

The verified source data contains 29 attractions, 49 opening-hours records, and 40 ticket-price records across Cairo, Giza, Alexandria, Luxor, Aswan, Fayoum, Matrouh, Red Sea, and South Sinai.

The photo manifest in `data/raw_csv/attraction_photos.csv` maps those attraction IDs to reviewed Wikimedia Commons filenames. Image URLs and available author, license, source-page, and fetch-time metadata are stored in SQLite's `attraction_photos` table. The Streamlit cards display the photo, its available attribution, and a link to the Commons file page. The app does not call Commons while users browse.

The verified narrative corpus contains nine bilingual Markdown files. The vector pipeline creates 174 verified chunks, with three chunk types in each language for every attraction.

The Tier 2 source snapshot contains approximately 2,400 Wikidata attraction records. The raw files are stored in `data/raw_wikidata` and are cleaned before SQLite and Qdrant ingestion.

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Return API health status |
| `GET` | `/api/v1/attractions` | List verified attractions with filters |
| `GET` | `/api/v1/attractions/{attraction_id}` | Return verified details, hours, and prices |
| `PATCH` | `/api/v1/attractions/{attraction_id}/status` | Update open or closed status |
| `POST` | `/api/v1/chat` | Answer a grounded factual question in English or Arabic |
| `GET` | `/api/v1/chat/{session_id}` | Read a session's profile and conversation messages |
| `PATCH` | `/api/v1/chat/{session_id}/profile` | Save or update trip preferences |
| `DELETE` | `/api/v1/chat/{session_id}/messages` | Clear messages while keeping saved preferences |
| `GET` | `/api/v1/analytics/summary` | Return event, language, tier, cache, latency, city, and attraction summaries |

Example requests.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/attractions?city=Giza'
Invoke-RestMethod http://127.0.0.1:8000/api/v1/attractions/GIZ003

$body = @{ session_id = "demo"; message = "What are the ticket prices for the Egyptian Museum in Tahrir?" } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/v1/chat -Method Post -ContentType "application/json" -Body $body
```

FastAPI documentation is available at `http://127.0.0.1:8000/docs` while the server is running.

## Setup

Create and activate the virtual environment, then install dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Set the project import path.

```powershell
$env:PYTHONPATH = "."
```

Using the explicit virtual-environment interpreter is reliable when the shell or IDE may select another Python installation.

```powershell
.\.venv\Scripts\python.exe --version
.\.venv\Scripts\python.exe -c "import pandas, sqlmodel, fastapi, qdrant_client, sentence_transformers, pytest; print('All imports work')"
```

## Build the verified data

Load or refresh SQLite.

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_sql.py
```

Preview the Commons metadata import. This makes a single batched request to Wikimedia Commons and does not write to SQLite:

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_commons_photos.py
```

Save or refresh the photo attribution records after reviewing the preview:

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_commons_photos.py --write
```

The importer enriches only the reviewed filenames in the manifest; it does not discover or automatically approve new images. On a fresh checkout, run `ingest_sql.py` first, then run the photo importer with `--write`. The generated SQLite database is git-ignored, so each checkout needs its own import.

Create processed verified chunks without embedding.

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_vectors.py --skip-index
```

Create the verified Qdrant collection. The first run downloads `intfloat/multilingual-e5-small`, which is approximately 500 MB.

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_vectors.py
```

## Build the Tier 2 Wikidata data

The existing snapshot can be cleaned and ingested without making network requests.

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_wikidata.py --skip-index
```

Build the supplementary Qdrant collection as well.

```powershell
.\.venv\Scripts\python.exe data/scripts/ingest_wikidata.py
```

Fetch a new Wikidata snapshot when source data needs refreshing.

```powershell
.\.venv\Scripts\python.exe data/scripts/fetch_wikidata.py
```

The Wikidata ingestion scripts intentionally keep Tier 2 historical and cultural. They reject operational fields and remove operational sentences from free text.

Stop the API before running local Qdrant ingestion scripts because local Qdrant uses a folder lock.

## Configuration

Copy `.env.example` to `.env` when provider or storage settings need to be changed.

```powershell
Copy-Item .env.example .env
```

The default `LLM_PROVIDER=auto` uses Gemini when `GEMINI_API_KEY` is present, Groq when `GROQ_API_KEY` is present, and the deterministic grounded answer otherwise. Set `LLM_PROVIDER=none` to force deterministic answers.

The main settings include LLM provider and model names, retrieval thresholds, cache size and TTL, database path, Qdrant path, collection names, embedding model, and RAG startup warmup.

## Run the API

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

The default startup warmup loads the embedding model and opens Qdrant. The first startup can therefore take longer and use the model cache.

## Run the Streamlit interface

```powershell
.\.venv\Scripts\python.exe -m streamlit run frontend\streamlit.py
```

Attraction cards read photo URLs and attribution from SQLite. If an attraction has no imported photo record, its card displays a visual fallback. The planner stores its anonymous session ID in the URL so a refresh restores the same conversation and preferences. Anyone with that URL can access that session; this is a prototype session mechanism, not user authentication. Do not store sensitive personal data in it.

With an LLM provider configured, the agent requests a constrained JSON tool plan; Pydantic validates it against a closed schema before the local tool loop runs. Without a provider, a deterministic policy router supplies the plan. Only profile lookup and grounded catalog retrieval are registered; arbitrary code execution and itinerary creation are unavailable.

## Testing

The test suite covers parser behavior, verified data integrity, Qdrant chunk parity, API behavior, bilingual query parsing, verified chat, unknown-site handling, Tier 2 fallback, operational-data sanitization, LLM guardrails, cache invalidation, analytics, and Wikidata cleaning and ingestion contracts.

Run the full suite after generating the verified SQLite and Qdrant artifacts.

```powershell
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest -v
```

## Remaining work

- Deterministic itinerary generation and replanning
- Itinerary API routes
- Natural-language profile extraction and active itinerary state
- Admin dashboard backend expansion and authentication
- Dockerfile and working `docker-compose up` deployment
- CI/CD and performance benchmarks

See [docfile.md](docfile.md) for the detailed implementation status and [project_plan.md](project_plan.md) for the next delivery phases.

## License and source data

No license file is included. Confirm source permissions, freshness, and terms before production use.
