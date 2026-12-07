# RehlaGuide — Capstone Evaluation Report

_Generated 2026-11-27T21:25:21+00:00 · commit `98aa643-dirty` · deterministic grounded fallback (LLM_PROVIDER=none) · seed 42 · runtime 19.2 s_

Reproduce with `.venv\Scripts\python.exe eval/run_benchmark.py` (runs on temporary copies of the data; no API keys or LLM quota needed).

## Summary

| # | Success metric | Target | Result | Status |
|---|---|---|---|---|
| 1 | Itinerary Feasibility Rate | >= 8/10 feasible | 10/10 | ✅ PASS |
| 2 | Operational Q&A Accuracy & Hallucination Prevention | >= 18/20 correct and 0 hallucinated hours/prices | 20/20 correct · 0 hallucinations | ✅ PASS |
| 3 | Multilingual Conversation Quality & Preference Retention | 100% of language-consistency and retention checks | 22/22 checks | ✅ PASS |
| 4 | Cache Hit Rate & Seasonal Spike Workload | >= 50% hit rate, warm hits faster than cold misses, immediate invalidation on closure | 66.0% hit rate · warm 11.9 ms vs cold 34.6 ms · invalidation OK | ✅ PASS |

**Overall: ✅ PASS**

## Metric 1 — Itinerary Feasibility Rate

Each plan is re-validated against SQLite by `eval/feasibility.py` (region match, opening / closing / last-entry windows, transit buffers with zero overlap, no duplicates, no closed sites, pace limits).

| Scenario | Stops | Feasible | Scenario check / issues |
|---|---|---|---|
| Luxor · 3 days · moderate · EN | 5 | ✅ PASS | — |
| Greater Cairo · 3 days · packed · museums | 6 | ✅ PASS | — |
| Giza · 2 days · relaxed · AR | 2 | ✅ PASS | plan rendered in Arabic |
| Aswan · 2 days · moderate · AR · locals | 3 | ✅ PASS | plan rendered in Arabic |
| Alexandria · 2 days · starts on a Friday | 5 | ✅ PASS | Bibliotheca (closed Fridays) not on the Friday |
| South Sinai · narrow Saint Catherine window | 2 | ✅ PASS | Saint Catherine scheduled inside its 08:45-12:45 morning window |
| Red Sea · 1 day | 1 | ✅ PASS | — |
| Luxor · late 14:00 start · AR | 2 | ✅ PASS | every stop starts at or after 14:00 |
| Greater Cairo · overloaded 1-day request | 3 | ✅ PASS | surplus sites moved to overflow instead of over-packing the day |
| Dynamic closure replanning (Karnak closed via PATCH) | 4 | ✅ PASS | Day 1: removed Karnak Temple (closed: Benchmark closure). Day 1: added Medinet Habu as the best open alternative that fits. |

## Metric 2 — Operational Q&A Accuracy & Hallucination Prevention

20/20 correct · 0 hallucinations. A hallucination is any clock time or price stated for a site without verified data (Tier 2 Wikidata or not in the knowledge base).

| Lang | Query | Expected tier | Got | Status |
|---|---|---|---|---|
| EN | What are the opening hours of Karnak Temple? | verified | verified | ✅ PASS |
| EN | How much is the Egyptian Museum in Tahrir ticket for foreigners? | verified | verified | ✅ PASS |
| EN | What is the ticket price for Egyptians at the Pyramids of Giza? | verified | verified | ✅ PASS |
| EN | When does the Grand Egyptian Museum close? | verified | verified | ✅ PASS |
| EN | How much is the Abu Simbel ticket? | verified | verified | ✅ PASS |
| EN | Is Saint Catherine Monastery open on Friday? | verified | verified | ✅ PASS |
| EN | Tell me about the Mosque of Ibn Tulun. What are its opening hours and ticket price? | unverified_fallback | unverified_fallback | ✅ PASS |
| EN | History of the Hanging Church | unverified_fallback | unverified_fallback | ✅ PASS |
| EN | What are the opening hours of the Eiffel Tower? | none | none | ✅ PASS |
| EN | Best pizza restaurant near me | none | none | ✅ PASS |
| AR | ما هي مواعيد معبد الكرنك؟ | verified | verified | ✅ PASS |
| AR | كم سعر تذكرة الأهرامات للأجانب؟ | verified | verified | ✅ PASS |
| AR | كم سعر تذكرة المتحف المصري بالتحرير للمصريين؟ | verified | verified | ✅ PASS |
| AR | متى يغلق متحف النوبة؟ | verified | verified | ✅ PASS |
| AR | مواعيد قلعة قايتباي | verified | verified | ✅ PASS |
| AR | كم سعر تذكرة معبد فيلة؟ | verified | verified | ✅ PASS |
| AR | حدثني عن مسجد ابن طولون | unverified_fallback | unverified_fallback | ✅ PASS |
| AR | ما هو مقياس النيل بالروضة؟ | unverified_fallback | unverified_fallback | ✅ PASS |
| AR | ما هي عاصمة فرنسا؟ | none | none | ✅ PASS |
| AR | كيف أطبخ الأرز؟ | none | none | ✅ PASS |

## Metric 3 — Multilingual Conversation Quality & Preference Retention

| Conversation | Turn | Check | Status |
|---|---|---|---|
| EN | 1 | intent plan_itinerary | ✅ PASS |
| EN | 1 | relaxed pace, 2 days | ✅ PASS |
| EN | 2 | intent modify_itinerary | ✅ PASS |
| EN | 2 | Karnak removed | ✅ PASS |
| EN | 2 | pace & days retained | ✅ PASS |
| EN | 3 | day 1 starts 14:00 | ✅ PASS |
| EN | 3 | closure remembered from turn 2 | ✅ PASS |
| EN | 3 | pace retained from turn 1 | ✅ PASS |
| EN | 1 | no Arabic leakage | ✅ PASS |
| EN | 2 | no Arabic leakage | ✅ PASS |
| EN | 3 | no Arabic leakage | ✅ PASS |
| AR | 1 | intent plan_itinerary | ✅ PASS |
| AR | 1 | relaxed pace, 2 days, Arabic plan | ✅ PASS |
| AR | 2 | intent modify_itinerary | ✅ PASS |
| AR | 2 | visitor group switched to locals | ✅ PASS |
| AR | 2 | pace retained from turn 1 | ✅ PASS |
| AR | 3 | day 1 starts 13:00 | ✅ PASS |
| AR | 3 | locals retained from turn 2 | ✅ PASS |
| AR | 3 | pace retained from turn 1 | ✅ PASS |
| AR | 1 | no English leakage (Latin share 0% <= 10%) | ✅ PASS |
| AR | 2 | no English leakage (Latin share 5% <= 10%) | ✅ PASS |
| AR | 3 | no English leakage (Latin share 4% <= 10%) | ✅ PASS |

## Metric 4 — Cache Hit Rate & Seasonal Spike Workload

50 chat requests from distinct travelers; Pareto mix (seed 42): 74% target the top-8 sites (Pyramids, Karnak, Luxor Temple, GEM, Sphinx, Egyptian Museum, Valley of the Kings, Abu Simbel), the rest the long tail; 17 distinct sites.

| Measure | Value |
|---|---|
| Cache hit rate | 66.0% |
| Cold miss latency (median / mean) | 34.58 / 37.12 ms |
| Warm hit latency (median / mean) | 11.89 / 11.89 ms |
| Speed-up from cache (median) | 2.9x |
| p50 / p95 latency (all 50) | 12.3 / 35.58 ms |
| `X-Cache` header matches body | ✅ PASS |
| Invalidation after `PATCH .../LXR001/status` closure | ✅ PASS |
| Spike monitor: peak RPM / statuses seen | 97 / elevated, spike (alert at 60 rpm) |

Latencies are in-process (TestClient) wall-clock times on the evaluation machine; they exclude network and LLM time (deterministic mode), so they measure retrieval + scheduling + caching.
