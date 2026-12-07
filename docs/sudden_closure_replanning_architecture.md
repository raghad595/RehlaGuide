# Handling Sudden Schedule Changes in RehlaGuide

**Deliverable #5 — technical write-up** · covers `app/api/v1/attractions.py`, `app/api/v1/itineraries.py`,
`app/api/v1/chat.py`, `app/services/{itinerary,session,rag,agent}_service.py`

## 1. The problem

A travel plan is a set of promises about time: *"Karnak 09:00–12:00, then Luxor Temple at 13:00"*. Egyptian
sites close at short notice: restoration works, high winds at Ras Mohammed, Ramadan or holiday hours,
security events. Travelers also run late. A plan generated once by a language model cannot react: it does
not know a site closed, it may keep quoting cached "open" hours, and asking it to "fix the plan" invites
invented times. RehlaGuide treats a disruption as **new data** flowing through a deterministic pipeline.
The LLM never computes a time, checks an opening window or adds up transit minutes.

## 2. Two entry paths for a disruption

| Path | Trigger | Endpoint | Scope |
|---|---|---|---|
| **System / admin** | Operator marks a site closed (Attraction Catalog page) | `PATCH /api/v1/attractions/{id}/status` with `{"is_open": false, "closure_reason": "..."}` | Everyone: persisted in SQLite `attractions.is_open` |
| **Traveler (natural language)** | "What if Karnak Temple is closed?", «ماذا لو كان الكرنك مغلقاً؟», "Start Day 1 at 2 PM" | `POST /api/v1/chat` → intent `modify_itinerary` | That traveler's session |
| **Traveler (one click)** | "Mark Closed & Replan" / "Recalculate Day" in the UI | `POST /api/v1/itineraries/replan` | That traveler's plan |

The chat path is deterministic. `session_service.extract_constraints` detects closure cues (*closed, skip,
without, مغلق, تخطى, بدون…*) and resolves the named site with the same EN/AR alias matcher the RAG uses.
`agent_service.classify_intent` routes to `modify_itinerary` only when the traveler has an active plan, the
message changes something (closure, start time, pace, days, visitor group), and it is not a question:
"*Is* Karnak closed on Fridays?" stays a Q&A, while "What *if* Karnak is closed?" replans. Exclusions are
stored in the session, so later turns keep avoiding the site.

## 3. Cache invalidation and freshness

There are two caches, and both are cleared synchronously inside the PATCH request:

1. **Attraction detail cache** (`TTLCache`, 300 s): the closed site's entry is popped, then re-filled with
   the fresh record.
2. **RAG answer cache** (`TTLCache`, 600 s, keyed by language + normalized question): every entry remembers
   which verified attractions it cited. `invalidate_rag_cache(id)` drops **only** the answers that cited the
   closed site. "Karnak opening hours" is evicted, while "Abu Simbel ticket price" stays warm.

The benchmark (`eval/run_benchmark.py`, metric 4) verifies this end to end: a warm Karnak answer is a cache
**HIT**; immediately after the PATCH the same question is a **MISS** whose answer starts with
*CURRENTLY CLOSED — Benchmark closure*; after reopening it is a MISS again showing *Open*. The `X-Cache`
header reports HIT/MISS on every cached response.

Separately, `freshness.py` flags any attraction whose oldest verification date is older than
`FRESHNESS_WARNING_DAYS` (default 90) or missing. Such answers and itineraries tell the traveler to confirm
hours and prices on site.

## 4. The deterministic replanning algorithm

`itinerary_service.replan_itinerary(itinerary, closed_attraction_ids, new_day_start_time, target_day, pace,
num_days, visitor_group, language)` performs a **targeted repair**:

1. **Re-read reality.** Load every scheduled stop from SQLite. Anything with `is_open == False` is added to
   the closed set, together with explicitly reported closures and the session's exclusions. An admin closure
   is therefore picked up by *any* later replan, even one that didn't mention it.
2. **Choose the repair scope.** A pace or trip-length change rebuilds the whole trip, with every current stop
   given a +5 preference score so the traveler keeps as much of their plan as possible. Otherwise only days
   that contain a closed stop, or the day whose start time changed, are touched. **Unaffected days are
   returned unchanged** (the benchmark asserts byte-for-byte equality).
3. **Rebuild an affected day.** The surviving stops become the priority list. Open Tier 1 candidates in the
   same city that are not already used anywhere in the trip become the fill pool. Each candidate's score is
   1 + 3 (matches the traveler's interests) + 1.5 (flagship site) + 5 (already in the plan) − 0.5
   (unrequested full-day site).
4. **Schedule.** `schedule_day` runs a greedy pass once per possible opening stop and keeps the best day
   (score, then stops kept, then minutes of sightseeing, then least idle time). Every placement must satisfy
   start ≥ open, start ≤ last entry, end ≤ close, `next.start ≥ prev.end + transit`, the pace limits
   (relaxed 2 stops / 240 min, moderate 3 / 360, packed 4 / 480) and the daily budget. Transit is the
   straight-line distance × 1.35, driven at 30 km/h for the first 20 km and 70 km/h beyond, with a
   15-minute minimum.
5. **Explain.** Every change becomes a sentence in the traveler's language, e.g. *removed X (closed:
   reason)*, *added Y as the best open alternative that fits*, *Z no longer fits (moved to suggestions)*.

### Worked example: Luxor, 2 days, moderate pace (real output)

| | Before | After `PATCH /attractions/LXR001/status` (closed: *Restoration works*) + replan |
|---|---|---|
| Day 1 | 09:00–12:00 Karnak · lunch 12:00–12:45 · 13:00–15:00 Luxor Temple (+15 min) | 09:00–11:00 Luxor Temple · 11:15–13:15 Medinet Habu (+15 min) |
| Day 2 | 09:00–11:00 Hatshepsut · 11:15–14:45 Valley of the Kings | *unchanged* |
| Overflow | Medinet Habu | — |

Karnak is removed. Luxor Temple, the surviving stop, moves to the morning. Medinet Habu, the highest-scoring
open Luxor site not already in the trip, fills the gap. Day 2 is untouched. Explanation: *"Day 1: removed
Karnak Temple (closed: Restoration works). Day 1: added Medinet Habu as the best open alternative that
fits."*

### When nothing fits: South Sinai (real output)

The 2-day plan is Saint Catherine (09:00–12:45, the monastery's morning window) and Ras Mohammed. After Ras
Mohammed closes for *High winds*, the only other verified South Sinai site is already on Day 1. Day 2 becomes
empty with the note *"No verified site fits this day's start time, opening hours and pace,"* and the summary
says *"Day 2: removed Ras Mohammed National Park (closed: High winds)."* The system never invents a
replacement or moves a site into a window when it is closed.

## 5. End-to-end sequence

```
Operator/UI        FastAPI                     SQLite      Caches            Traveler UI (Streamlit)
    |  PATCH /attractions/LXR001/status          |            |                     |
    |------------------>| update is_open=False ->|            |                     |
    |                   | pop detail cache ------------------>|                     |
    |                   | invalidate_rag_cache(LXR001) ------>| drop answers citing |
    |<-- 200 detail ----|  (X-Request-ID, X-Process-Time-Ms)  |                     |
    |                                                         |                     |
Traveler: "What if Karnak is closed?"  or  [Mark Closed & Replan]                   |
    |                   |<------------------------------------------- POST /chat or /itineraries/replan
    |                   | session_service: extract closure, update session        |
    |                   | replan_itinerary: re-read is_open ->|                    |
    |                   | keep unaffected days; rebuild Day 1 (score, windows, transit)
    |                   | summary (LLM may only rephrase; times/prices guard-railed)
    |                   |-------------------------------------------> itinerary + changes_explanation
    |                   |                                         re-render cards + Folium route map
```

## 6. Current implementation vs. production scale

| Concern | Implemented now | Production extension |
|---|---|---|
| Closure source | Manual PATCH (operator console) and traveler reports | Ingest official feeds or webhooks (Ministry of Tourism & Antiquities notices, weather alerts) into the same PATCH path, with source and audit fields |
| Propagating to existing plans | Picked up on the traveler's next replan or modify turn (status is re-read from SQLite) | Event bus (Redis pub/sub or Kafka) publishes `attraction.closed`; a worker replans affected active sessions and pushes changes to clients over WebSocket or server-sent events |
| Cache invalidation | In-process `TTLCache`s, cleared synchronously | With several API replicas, use a shared Redis cache or broadcast invalidation over pub/sub so no replica serves a stale "open" answer |
| Session memory | In-process TTL store (24 h) | Redis or PostgreSQL so sessions survive restarts and are shared by all workers |
| Data store | SQLite + local Qdrant (single process) | PostgreSQL + Qdrant server (payload indexes, replicas) |
| Load | Spike monitor (sliding 60 s RPM, soft alert at `SPIKE_ALERT_RPM`) with JSON logs | Autoscaling on RPM/p95, a hard rate limiter at the gateway, and cache pre-warming for top sites before peak season |

The core rules stay the same at any scale: **deterministic scheduling, verified data only, immediate
invalidation, and an explanation the traveler can trust.**
