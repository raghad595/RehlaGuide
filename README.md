# RehlaGuide

RehlaGuide is a bilingual Egyptian tourism assistant in early implementation. The target product combines grounded attraction facts, multilingual retrieval, deterministic itinerary scheduling, conversational replanning, and a traveler-facing interface.

The current repository contains the Phase 1 data foundation and a partial API foundation. It has the attraction database models, CSV normalization and ingestion, bilingual knowledge-base content, structure-aware document chunking, Qdrant indexing, data verification checks, and the attraction API. The conversational agent, itinerary engine, retrieval service, frontend, analytics dashboard, and container deployment are planned but are not implemented in the current tree.

## Current implementation

The repository currently includes the following code paths.

- SQLModel models for attractions, opening hours, and ticket prices
- SQLite database initialization at `data/rehlaguide.db`
- Idempotent CSV ingestion with normalized opening times, day lists, dates, and EGP prices
- FastAPI application with `/health`
- Versioned attraction endpoints under `/api/v1/attractions`
- Case-insensitive city and category filters, duration filtering, and open-status filtering
- Attraction detail responses containing operational hours and ticket prices
- Attraction status updates for closure and reopening workflows
- In-memory five-minute detail caching
- A Markdown parser for attraction sections
- Bilingual structure-aware chunking into three retrieval groups per language
- Optional multilingual E5 embedding and local Qdrant indexing
- Phase 1 verification checks and parser/API tests

## Repository layout

```text
.
├── app/
│   ├── api/v1/
│   │   ├── attractions.py       Implemented attraction API
│   │   ├── analytics.py         Reserved for analytics API
│   │   ├── chat.py              Reserved for conversation API
│   │   └── itineraries.py       Reserved for itinerary API
│   ├── db/database.py           SQLite engine and session setup
│   ├── main.py                  FastAPI application entry point
│   ├── models.py                SQLModel persistence models
│   └── schemas.py               Pydantic API contracts
├── data/
│   ├── raw_csv/                 Attraction, hours, and pricing source tables
│   ├── raw_md/                  English and Arabic attraction knowledge base
│   └── scripts/                 Ingestion, indexing, and verification scripts
├── frontend/streamlit.py        Reserved for the traveler UI
├── ingestion/import_data.py     Reserved ingestion module
├── rag/
│   ├── chunk_documents.py       Markdown section parser
│   └── retrieval.py             Reserved retrieval module
├── tests/test_phase1_ingestion.py
├── requirements.txt
├── docker-compose.yml
└── pytest.ini
```

## Data inventory

The source data currently contains 29 attractions, 49 opening-hours records, and 40 ticket-price records. The attractions cover Cairo, Giza, Alexandria, Luxor, Aswan, Fayoum, Matrouh, Red Sea, and South Sinai. The knowledge base contains nine Markdown files with English and Arabic sections.

Operational data is stored in CSV files and loaded into SQLite.

- `data/raw_csv/attractions.csv`
- `data/raw_csv/opening_hours.csv`
- `data/raw_csv/ticket_prices.csv`

Narrative and visitor guidance content is stored in bilingual Markdown files under `data/raw_md`. The vector pipeline groups the content into `history_and_significance`, `highlights_and_faq`, and `visitor_guidance_and_access` chunks.

## API currently available

Start the API after installing dependencies and ingesting data.

```powershell
uvicorn app.main:app --reload
```

Available endpoints include:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Return API health status |
| `GET` | `/api/v1/attractions` | List attractions with optional filters |
| `GET` | `/api/v1/attractions/{attraction_id}` | Return one attraction with hours and prices |
| `PATCH` | `/api/v1/attractions/{attraction_id}/status` | Mark an attraction open or closed |

Example requests.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/attractions?city=Giza'
Invoke-RestMethod http://127.0.0.1:8000/api/v1/attractions/GIZ003
```

The FastAPI interactive documentation is available at `http://127.0.0.1:8000/docs` while the server is running.

## Data setup

Create a virtual environment and install the dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Load or refresh the SQLite database.

```powershell
$env:PYTHONPATH = "."
python data/scripts/ingest_sql.py
```

Build the processed bilingual chunks without loading the embedding model.

```powershell
python data/scripts/ingest_vectors.py --skip-index
```

Build the chunks and index them in a local Qdrant store. This downloads and runs `intfloat/multilingual-e5-small` on CPU.

```powershell
python data/scripts/ingest_vectors.py
```

Run the Phase 1 checks after both ingestion steps.

```powershell
python data/scripts/verify_phase1_data.py
python -m pytest -v
```

The scripts are designed to create these generated paths when run.

- `data/rehlaguide.db`
- `data/processed_chunks.json`
- `data/qdrant_db/`

## Design and data boundaries

The intended architecture keeps operational facts in SQL and narrative content in the vector store. Prices, opening hours, coordinates, and current open or closed status belong to SQLite. Historical context, highlights, FAQs, visitor guidance, and accessibility text belong to the bilingual retrieval corpus.

The current code implements the storage models and ingestion boundary. It does not yet implement a runtime retrieval endpoint or an LLM grounding workflow that combines SQL facts with retrieved narrative content.

## Configuration

`.env.example` is currently empty. No application settings module or provider configuration is implemented yet. API keys, model providers, database URLs, cache settings, and production CORS configuration still need to be added before deployment.

## Testing

`tests/test_phase1_ingestion.py` covers parser behavior, database counts, referential integrity, coordinate ranges, normalized hours and prices, vector parity, API health, attraction filtering, attraction details, missing IDs, and status-cache invalidation.

The test suite expects the SQLite database, processed chunks, and Qdrant collection to have been generated first. Run the ingestion commands before running `pytest`.

## Project status and next work

See [docfile.md](docfile.md) for the implementation status and [project_plan.md](project_plan.md) for the planned delivery sequence.

## License and source data

No license file is currently included. The raw data contains source URLs and verification dates in its records. Confirm permissions, freshness, and terms for every source before using the system in production.
