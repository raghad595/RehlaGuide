# RehlaGuide project plan

## Current status

The current `itinerary_algorithm` branch includes the verified attraction/data APIs, bilingual grounded chat with anonymous persistent conversation/profile state, Wikidata historical fallback, analytics, Streamlit discovery/planner UI, persistent saved places, and deterministic single-city plus prototype multi-city itinerary generation/replanning.

The project is a working prototype. The explicit Streamlit/API itinerary workflow is implemented. Natural-language itinerary tool use, live/provider routing, full Arabic RTL, authentication, verified restaurant data, and deployment are not complete. See [README.md](README.md) for run instructions and [docfile.md](docfile.md) for implementation details and limits.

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
- Deterministic one-city and prototype multi-city scheduling with nearest-neighbor stop ordering, coordinate-based route estimates, weekday/opening-window insertion, and relaxed/moderate/packed capacity rules.
- Current open/closed status is applied at generation and replan time; missing machine hours are labeled as an assumption; overflow is reported.
- Ticket-admission estimate by visitor group/traveler count, with partial-estimate indication where data is missing.
- Latest active itinerary persists per session; explicit additions/removals and status/hour changes can trigger a rebuild.
- Streamlit My trip shows saved places, schedule cards, estimates, external map links, cross-city exclusion notice, and replan controls.

### UI and analytics

- Home, Explore, Destinations, My trip, AI trip planner, Restaurants & cafés preview, About, and Admin pages.
- Sourced Commons imagery and attribution; Folium exploration map; English/Arabic chat setting.
- Analytics API and dashboard for event counts, cache, latency, language/tier, city, and popular attractions.

## Remaining work: ordered implementation plan

Complete these steps in order. Each step should be reviewed and accepted before its dependent work begins. Keep the current deterministic fallback working throughout.

### Step 0 — Confirm product scope and acceptance criteria — decisions recorded

The user confirmed multi-city planning, all transport modes, Streamlit as the current client, and a complete budget with all traveler ticket classes. These are product targets; the current one-city/adult-entry prototype does not meet them yet.

| Area | Accepted target | How the API/UI must label it |
|---|---|---|
| Destinations and transport | Multi-city; road, rail, air, and traveler-selected modes | Route mode, provider/source, retrieval time, and whether the route is estimated or provider-sourced |
| Client | Continue with Streamlit; no React requirement now | The API remains usable independently of Streamlit |
| Budget | Total trip budget: attraction tickets for adult, child, student, and senior classes (including mixed parties), plus transport, meals, and accommodation when reliable prices are available | Show included and excluded categories, price source/date, and partial/estimated status; never present an unknown cost as zero |
| Facts and freshness | Operational hours, closures, and prices need a source URL and verification date; flag records older than 90 days for review | Separate catalog-verified facts from calculated estimates and external-provider data |
| Photos and attribution | Retain image source page, creator, license, and license URL when available | Display attribution next to each image; do not imply a photo license when metadata is missing |
| Privacy | Collect only trip details needed for planning; anonymous session IDs are prototype-only and are not account security | Explain persistence; add authentication/ownership checks before public deployment |
| Latency | Initial targets in a warmed local environment: p95 catalog reads ≤1 s, deterministic planning ≤2 s, provider-backed chat ≤10 s | Track local computation separately from external-provider latency and report provider failures |

These freshness and latency figures are initial project targets, not measured guarantees. External route, price, and restaurant services require a source/terms review before integration. Treat verified catalog content as the source of truth for the facts it covers; coordinate-derived duration/cost is an estimate; provider-sourced route data must identify the provider and fetch time.

**Done when:** these scope and labeling rules are reflected in API schemas, UI copy, and the provider design. Scope decisions are recorded; implementation is pending in Steps 2, 3, 5, 6, and 7.

### Step 1 — Stabilize the current single-city itinerary engine

1. Add a dedicated itinerary pytest suite before expanding the algorithm. **Written:** `tests/test_itinerary_algorithm.py` covers the current API/service workflow and the edge cases below. It has not been run in this work session, per the user's instruction.
2. Cover closed weekdays, multi-session opening hours, arrival-before-opening waits, last entry, visit duration, pace including travel buffers, wrong-city stops, missing/partial prices, closure replanning, and empty/overflow days. These scenarios now have explicit checks in the test file.
3. Run the suite, fix any failures, and keep response notes explicit when hours or prices need assumptions.
4. Manually verify saving, generating, retrieving, editing, and replanning survive a Streamlit refresh; API persistence checks alone do not prove the browser refresh flow.

**Depends on:** current itinerary API/service.
**Status:** the user reports that the written suite passed. Manual verification that the browser refresh preserves the trip is still outstanding.

**Done when:** the Streamlit refresh flow is manually verified and no closed or out-of-city stop is silently scheduled.

### Step 2 — Design and implement multi-city routing

1. **Provider review recorded:** [Google Routes](https://developers.google.com/maps/documentation/routes) supports road and public transit routes/matrices; it requires billing and applies pay-as-you-go charges and route-data storage restrictions ([billing](https://developers.google.com/maps/documentation/routes/usage-and-billing), [policies](https://developers.google.com/maps/documentation/routes/policies)). [Transitland](https://www.transit.land/plans-pricing/) offers transit routing, but Egypt feed coverage must be confirmed and its API key, quotas, and attribution terms apply. [Amadeus](https://admin.developers.amadeus.com/self-service/apis-docs/guides/developer-guides/pricing/) offers flight search with a free test quota and paid production overage, but does not supply Egyptian rail schedules. [Egyptian National Railways](https://enr.gov.eg/o-city/obs/enr/railway/en/home) provides a traveler booking portal, but no public route-planning API contract was found. No paid/live provider is enabled.
2. **Initial policy implemented:** use the chosen starting city, then nearest-centroid ordering for remaining schedulable city groups. Intercity legs consume daily pace and split into capped travel days when needed; an overnight rest between segments is explicitly assumed, while accommodation and service timetables are not inferred. Attractions whose visit duration exceeds the selected pace are reported and skipped so they cannot block later cities.
3. **Implemented:** `app/services/routing_service.py` defines a provider protocol and deterministic offline fallback. It supports road, rail, air, and traveler-entered duration estimates, and returns distance, duration, source type, provider, retrieval time, limitation note, and external map link when available.
4. **Implemented:** the itinerary API and Streamlit My trip allow one-city or all-saved-cities planning and show city order and intercity estimates. Single-city mode retains the existing notice for excluded cities.
5. **Needs validation:** run the new multi-city route and persistence checks, then review in Streamlit. Live provider integration and actual schedule/price data remain future work and require a separate source/terms/cost decision.

**Depends on:** Step 0 scope and Step 1 itinerary tests.
**Done when:** the multi-city checks pass, a saved trip across at least two cities schedules coherently in Streamlit, and every route distinguishes estimates from provider-sourced results. The implementation exists; validation is pending.

### Step 3 — Complete cost and in-trip replanning

1. Model visitor groups (adult, child, student, senior, and mixed parties) and select matching ticket categories.
2. Add transport costs only from a route/provider or a clearly labeled estimate; add meals/lodging only when sourced.
3. Add stop completion and current trip progress to the persistent itinerary state.
4. Replan only remaining stops after delay, closure, or a traveler edit, preserving completed stops and explaining changes.

**Depends on:** stable route contract from Step 2.
**Done when:** totals disclose included/excluded costs and a mid-trip replan preserves completed visits while recalculating feasible future stops.

### Step 4 — Connect itinerary planning to chat safely

1. Add allowlisted itinerary tools for creating and modifying a plan; do not allow arbitrary model code or direct database actions.
2. Resolve clear user intent, use saved profile/places, and ask for missing city/date/duration/party details.
3. Require explicit confirmation before destructive changes such as removing stops or replacing an active itinerary.
4. Keep factual Q&A separate from mutations and persist the tool-call/result audit trail.

**Depends on:** stable itinerary API and replan behavior from Steps 1–3.
**Done when:** English and Arabic planning/edit requests create the same validated API state as the UI and never silently overwrite a plan.

### Step 5 — Finish the traveler interface and Arabic RTL

1. Translate all navigation, forms, errors, schedule notes, and accessibility text into Arabic.
2. Apply RTL direction and verify cards, maps, controls, and mixed Arabic/Latin place names.
3. Show route provenance, assumptions, partial budget status, and cross-city/day overflow clearly.
4. Keep Streamlit unless Step 0 requires React; if React is required, define and implement its API client after the API contract is stable.

**Depends on:** stable API contracts from Steps 1–4.
**Done when:** a traveler can complete explore → save → plan → ask/edit → replan in both languages without untranslated or overlapping controls.

### Step 6 — Add verified restaurant and café data

1. Select sources and verify storage, attribution, freshness, and licensing requirements.
2. Define restaurant schemas and ingestion/update process; avoid treating static examples as live records.
3. Add list/detail/search endpoints, filters, map markers, photos/attribution, and grounded Q&A where sources support it.

**Depends on:** data-source and attribution policy from Step 0.
**Done when:** the Restaurants & cafés page uses sourced records and displays missing/stale data honestly.

### Step 7 — Add accounts and protect private/administrative operations

1. Add authentication and authorization for profiles, conversations, saved trips, and active itineraries.
2. Scope every read/write endpoint to the signed-in owner; add admin roles for attraction status updates and analytics.
3. Add request validation, rate limits, secrets handling, restricted CORS, and security tests.
4. Define a migration path from anonymous session IDs and document data retention/deletion.

**Depends on:** stable persistence and user flows from Steps 1–6.
**Done when:** users cannot read or mutate another account’s trip, and administrative actions require the right role.

### Step 8 — Build the QA, evaluation, and operations gate

1. Keep the itinerary 10-case suite and add chat, Arabic, security, and API contract regression tests.
2. Add a reproducible evaluation set for groundedness, source correctness, language, unknown-site handling, and itinerary feasibility.
3. Extend analytics with tool/provider failures, plan/replan outcomes, and data freshness; avoid storing unnecessary sensitive content.
4. Add CI for lint/type/syntax checks, tests, data contracts, and OpenAPI generation; establish latency/error targets.

**Depends on:** testable contracts from Steps 1–7. Begin CI scaffolding as soon as Step 1 tests exist.

**Done when:** every pull request runs the regression/evaluation checks and the dashboard exposes actionable reliability metrics.

### Step 9 — Package and deploy

1. Add a Dockerfile and complete compose configuration for API, Streamlit, and the chosen Qdrant mode.
2. Configure health/readiness checks, persistent volumes, environment-only secrets, logging, and backup/restore steps.
3. Restrict production CORS and document data/photo refresh operations.
4. Run a clean-environment smoke test for health, attractions, chat, saved places, itinerary generation/replan, and analytics.

**Depends on:** authentication/security (Step 7) and CI/operational checks (Step 8).
**Done when:** a clean deployment starts from documented commands, passes smoke tests, and preserves data across restart.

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

The project is complete only after all steps above have their “Done when” checks met; the current branch has not reached that point.
