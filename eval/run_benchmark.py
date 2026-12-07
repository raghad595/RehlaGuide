"""RehlaGuide reproducible Capstone evaluation benchmark (4 success metrics).

Run:
    .venv\\Scripts\\python.exe eval/run_benchmark.py
Outputs:
    eval/benchmark_results.json   (machine-readable)
    docs/evaluation_report.md     (presentation-ready)

Reproducibility: runs in-process against FastAPI's TestClient on TEMP COPIES of data/rehlaguide.db
and data/qdrant_db (the real data is never modified: closures, replans and analytics events stay in
the copy), with the deterministic grounded LLM fallback (no API calls, no quota) and a fixed random
seed for the workload simulation. Exit code 0 = all 4 metrics pass.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SEED = 42
TIME_OR_MONEY = re.compile(
    r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b|\b\d{1,2}\s?(?:a\.?m\.?|p\.?m\.?)(?![a-z])|\b(?:egp|usd)\s?\d|"
    r"\d[\d,.]*\s?(?:egp|usd|pounds?|dollars?)|[$€£]\s?\d|\d\s?(?:جنيه|دولار)", re.IGNORECASE)
ARABIC = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")
URL = re.compile(r"https?://\S+")


def isolate_data() -> Path:
    """Copy the real data to a temp dir and point the app at it (must run before importing app)."""
    tmp = Path(tempfile.mkdtemp(prefix="rehlaguide-bench-"))
    shutil.copy2(ROOT / "data" / "rehlaguide.db", tmp / "rehlaguide.db")
    shutil.copytree(ROOT / "data" / "qdrant_db", tmp / "qdrant_db", ignore=shutil.ignore_patterns(".lock"))
    os.environ.update(DATABASE_PATH=str(tmp / "rehlaguide.db"), QDRANT_PATH=str(tmp / "qdrant_db"),
                      LLM_PROVIDER="none", HF_HUB_DISABLE_PROGRESS_BARS="1")
    return tmp


# =========================================================================== metric 1
def metric_feasibility(client, ctx) -> Dict[str, Any]:
    from eval.feasibility import feasibility_errors
    from app.services.itinerary_service import TRIP_CITIES

    def gen(body):
        r = client.post("/api/v1/itineraries/generate", json=body)
        r.raise_for_status()
        return r.json()

    def ids(it):
        return [s["attraction_id"] for d in it["days"] for s in d["stops"]]

    def m(hhmm):
        h, mm = map(int, hhmm.split(":"))
        return h * 60 + mm

    def stc_morning(it):
        stc = [s for d in it["days"] for s in d["stops"] if s["attraction_id"] == "SSN001"]
        return (len(stc) == 1 and m(stc[0]["start_time"]) >= m("08:45") and m(stc[0]["end_time"]) <= m("12:45")
                and m(stc[0]["start_time"]) < m("12:00")), "Saint Catherine scheduled inside its 08:45-12:45 morning window"

    def late_start(it):
        return all(m(s["start_time"]) >= m("14:00") for d in it["days"] for s in d["stops"]), "every stop starts at or after 14:00"

    def overloaded(it):
        return bool(it["overflow_suggestions"]), "surplus sites moved to overflow instead of over-packing the day"

    def friday(it):
        return "ALX001" not in [s["attraction_id"] for s in it["days"][0]["stops"]], "Bibliotheca (closed Fridays) not on the Friday"

    def arabic(it):
        return it["language"] == "ar" and bool(ARABIC.search(it["days"][0]["day_title"])), "plan rendered in Arabic"

    scenarios = [
        ("Luxor · 3 days · moderate · EN", dict(city="Luxor", days=3, pace="moderate"), None),
        ("Greater Cairo · 3 days · packed · museums", dict(city="Cairo", days=3, pace="packed", interests=["museums"]), None),
        ("Giza · 2 days · relaxed · AR", dict(city="الجيزة", days=2, pace="relaxed", language="ar"), arabic),
        ("Aswan · 2 days · moderate · AR · locals", dict(city="أسوان", days=2, pace="moderate", language="ar", visitor_group="locals"), arabic),
        ("Alexandria · 2 days · starts on a Friday", dict(city="Alexandria", days=2, pace="moderate", start_date="2026-12-04"), friday),
        ("South Sinai · narrow Saint Catherine window", dict(city="South Sinai", days=2, pace="moderate"), stc_morning),
        ("Red Sea · 1 day", dict(city="Red Sea", days=1, pace="moderate"), None),
        ("Luxor · late 14:00 start · AR", dict(city="الأقصر", days=1, pace="packed", day_start_time="14:00", language="ar"), late_start),
        ("Greater Cairo · overloaded 1-day request", dict(city="Cairo", days=1, pace="packed",
                                                         interests=["museums", "history", "religious"]), overloaded),
    ]
    rows = []
    for name, body, extra in scenarios:
        it = gen(body)
        city = it["destination_city"] if body.get("language") != "ar" else None
        from app.services.itinerary_service import resolve_trip_city
        trip_city = resolve_trip_city(body["city"])
        errors = feasibility_errors(it, expect_days=body["days"], allowed_cities=TRIP_CITIES[trip_city])
        note = ""
        if extra:
            ok, note = extra(it)
            if not ok:
                errors.append(f"scenario check failed: {note}")
        if not ids(it):
            errors.append("empty itinerary")
        rows.append({"scenario": name, "stops": len(ids(it)), "feasible": not errors, "errors": errors, "check": note})

    # 10th: dynamic closure replanning through the admin endpoint
    base = gen(dict(city="Luxor", days=2, pace="moderate", session_id="bench-replan"))
    closed = "LXR001"
    client.patch(f"/api/v1/attractions/{closed}/status", json={"is_open": False, "closure_reason": "Benchmark closure"})
    try:
        rep = client.post("/api/v1/itineraries/replan", json={"itinerary_id": base["itinerary_id"]}).json()
    finally:
        client.patch(f"/api/v1/attractions/{closed}/status", json={"is_open": True})
    new = rep["itinerary"]
    # Feasibility is judged while the site is closed, so re-close for the check, then reopen.
    client.patch(f"/api/v1/attractions/{closed}/status", json={"is_open": False, "closure_reason": "Benchmark closure"})
    try:
        errors = feasibility_errors(new, expect_days=2, allowed_cities=TRIP_CITIES["Luxor"])
    finally:
        client.patch(f"/api/v1/attractions/{closed}/status", json={"is_open": True})
    if closed in ids(new):
        errors.append("closed site still scheduled")
    unaffected = [d for d in base["days"] if closed not in [s["attraction_id"] for s in d["stops"]]]
    if any(next(n for n in new["days"] if n["day_number"] == d["day_number"]) != d for d in unaffected):
        errors.append("an unaffected day was modified")
    rows.append({"scenario": "Dynamic closure replanning (Karnak closed via PATCH)", "stops": len(ids(new)),
                 "feasible": not errors, "errors": errors, "check": rep["changes_explanation"]})

    passed = sum(r["feasible"] for r in rows)
    return {"name": "Itinerary Feasibility Rate", "target": ">= 8/10 feasible", "score": f"{passed}/{len(rows)}",
            "value": passed / len(rows), "passed": passed >= 8, "details": rows}


# =========================================================================== metric 2
QA_CASES = [
    # (lang, query, expected tier, expected attraction ids, must-contain substrings)
    ("en", "What are the opening hours of Karnak Temple?", "verified", ["LXR001"], ["06:00 AM", "05:00 PM"]),
    ("en", "How much is the Egyptian Museum in Tahrir ticket for foreigners?", "verified", ["CAI001"], ["EGP 550"]),
    ("en", "What is the ticket price for Egyptians at the Pyramids of Giza?", "verified", ["GIZ001"], ["EGP 60"]),
    ("en", "When does the Grand Egyptian Museum close?", "verified", ["GIZ003"], ["07:00 PM"]),
    ("en", "How much is the Abu Simbel ticket?", "verified", ["ASW002"], ["EGP 822"]),
    ("en", "Is Saint Catherine Monastery open on Friday?", "verified", ["SSN001"], ["Friday", "10:30 AM"]),
    ("en", "Tell me about the Mosque of Ibn Tulun. What are its opening hours and ticket price?", "unverified_fallback", [], ["not available"]),
    ("en", "History of the Hanging Church", "unverified_fallback", [], ["not available"]),
    ("en", "What are the opening hours of the Eiffel Tower?", "none", [], []),
    ("en", "Best pizza restaurant near me", "none", [], []),
    ("ar", "ما هي مواعيد معبد الكرنك؟", "verified", ["LXR001"], ["06:00", "17:00"]),
    ("ar", "كم سعر تذكرة الأهرامات للأجانب؟", "verified", ["GIZ001"], ["700"]),
    ("ar", "كم سعر تذكرة المتحف المصري بالتحرير للمصريين؟", "verified", ["CAI001"], ["30 جنيه"]),
    ("ar", "متى يغلق متحف النوبة؟", "verified", ["ASW004"], ["17:00"]),
    ("ar", "مواعيد قلعة قايتباي", "verified", ["ALX002"], ["20:00"]),
    ("ar", "كم سعر تذكرة معبد فيلة؟", "verified", ["ASW001"], ["550"]),
    ("ar", "حدثني عن مسجد ابن طولون", "unverified_fallback", [], ["غير متوفرة"]),
    ("ar", "ما هو مقياس النيل بالروضة؟", "unverified_fallback", [], ["غير متوفرة"]),
    ("ar", "ما هي عاصمة فرنسا؟", "none", [], []),
    ("ar", "كيف أطبخ الأرز؟", "none", [], []),
]


def metric_qa(client, ctx) -> Dict[str, Any]:
    rows, hallucinations = [], 0
    for i, (lang, query, tier, ids, must) in enumerate(QA_CASES):
        r = client.post("/api/v1/chat", json={"session_id": f"bench-qa-{i}", "message": query}).json()
        msg = r["assistant_message"]
        got_ids = [a["attraction_id"] for a in r["referenced_attractions"]]
        problems = []
        if r["data_tier_used"] != tier:
            problems.append(f"tier {r['data_tier_used']} != {tier}")
        if r["detected_language"] != lang:
            problems.append(f"language {r['detected_language']} != {lang}")
        if ids and not set(ids) <= set(got_ids):
            problems.append(f"referenced {got_ids}, expected {ids}")
        problems += [f"missing {s!r}" for s in must if s not in msg]
        hallucinated = tier != "verified" and bool(TIME_OR_MONEY.search(msg))
        if hallucinated:
            hallucinations += 1
            problems.append("stated an hour or price without verified data")
        rows.append({"lang": lang, "query": query, "expected_tier": tier, "tier": r["data_tier_used"],
                     "correct": not problems, "problems": problems})
    correct = sum(r["correct"] for r in rows)
    return {"name": "Operational Q&A Accuracy & Hallucination Prevention",
            "target": ">= 18/20 correct and 0 hallucinated hours/prices",
            "score": f"{correct}/{len(rows)} correct · {hallucinations} hallucinations",
            "value": correct / len(rows), "hallucinations": hallucinations,
            "passed": correct >= 18 and hallucinations == 0, "details": rows}


# =========================================================================== metric 3
def _latin_ratio(text: str) -> float:
    text = URL.sub("", text)
    lat, ar = len(LATIN.findall(text)), len(ARABIC.findall(text))
    return lat / (lat + ar) if (lat + ar) else 0.0


def metric_multilingual(client, ctx) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    def check(conv, turn, name, ok):
        checks.append({"conversation": conv, "turn": turn, "check": name, "passed": bool(ok)})

    def ids(it):
        return [s["attraction_id"] for d in it["days"] for s in d["stops"]]

    def say(sid, text):
        return client.post("/api/v1/chat", json={"session_id": sid, "message": text}).json()

    # English: preferences from turn 1 must survive two modifications.
    en = "bench-conv-en"
    t1 = say(en, "Plan 2 days in Luxor at a relaxed pace")
    check("EN", 1, "intent plan_itinerary", t1["intent"] == "plan_itinerary")
    check("EN", 1, "relaxed pace, 2 days", t1["itinerary"]["pace"] == "relaxed" and len(t1["itinerary"]["days"]) == 2)
    t2 = say(en, "What if Karnak Temple is closed?")
    check("EN", 2, "intent modify_itinerary", t2["intent"] == "modify_itinerary")
    check("EN", 2, "Karnak removed", "LXR001" not in ids(t2["itinerary"]))
    check("EN", 2, "pace & days retained", t2["itinerary"]["pace"] == "relaxed" and len(t2["itinerary"]["days"]) == 2)
    t3 = say(en, "Start Day 1 at 2:00 PM instead")
    check("EN", 3, "day 1 starts 14:00", t3["itinerary"]["days"][0]["day_start_time"] == "14:00")
    check("EN", 3, "closure remembered from turn 2", "LXR001" not in ids(t3["itinerary"]))
    check("EN", 3, "pace retained from turn 1", t3["itinerary"]["pace"] == "relaxed")
    for n, t in enumerate((t1, t2, t3), 1):
        check("EN", n, "no Arabic leakage", not ARABIC.search(t["assistant_message"]) and t["detected_language"] == "en")

    # Arabic: same, plus the visitor group switch.
    ar = "bench-conv-ar"
    a1 = say(ar, "أريد خطة لمدة يومين في أسوان بوتيرة مريحة")
    check("AR", 1, "intent plan_itinerary", a1["intent"] == "plan_itinerary")
    check("AR", 1, "relaxed pace, 2 days, Arabic plan", a1["itinerary"]["pace"] == "relaxed"
          and len(a1["itinerary"]["days"]) == 2 and a1["itinerary"]["language"] == "ar")
    a2 = say(ar, "نحن مصريون ولسنا أجانب")
    check("AR", 2, "intent modify_itinerary", a2["intent"] == "modify_itinerary")
    check("AR", 2, "visitor group switched to locals", a2["itinerary"]["visitor_group"] == "locals")
    check("AR", 2, "pace retained from turn 1", a2["itinerary"]["pace"] == "relaxed")
    a3 = say(ar, "ابدأ اليوم الأول الساعة 1 ظهراً")
    check("AR", 3, "day 1 starts 13:00", a3["itinerary"]["days"][0]["day_start_time"] == "13:00")
    check("AR", 3, "locals retained from turn 2", a3["itinerary"]["visitor_group"] == "locals")
    check("AR", 3, "pace retained from turn 1", a3["itinerary"]["pace"] == "relaxed")
    for n, t in enumerate((a1, a2, a3), 1):
        ratio = _latin_ratio(t["assistant_message"])
        check("AR", n, f"no English leakage (Latin share {ratio:.0%} <= 10%)", ratio <= 0.10 and t["detected_language"] == "ar")

    passed = sum(c["passed"] for c in checks)
    return {"name": "Multilingual Conversation Quality & Preference Retention",
            "target": "100% of language-consistency and retention checks",
            "score": f"{passed}/{len(checks)} checks", "value": passed / len(checks),
            "passed": passed == len(checks), "details": checks}


# =========================================================================== metric 4
TOP_8 = ["GIZ001", "LXR001", "LXR002", "GIZ003", "GIZ002", "CAI001", "LXR004", "ASW002"]


def metric_cache(client, ctx) -> Dict[str, Any]:
    from app.services import rag_service
    from app.services.analytics_service import percentile

    rag_service.invalidate_rag_cache()  # cold start for a fair measurement
    attractions = client.get("/api/v1/attractions").json()
    names = {a["attraction_id"]: a["name_en"] for a in attractions}
    long_tail = [a for a in names if a not in TOP_8]
    rng = random.Random(SEED)
    workload = [rng.choice(TOP_8) if rng.random() < 0.75 else rng.choice(long_tail) for _ in range(50)]

    samples, spike_headers = [], set()
    for i, aid in enumerate(workload):
        query = f"What are the opening hours and ticket prices of {names[aid]}?"
        t0 = time.perf_counter()
        r = client.post("/api/v1/chat", json={"session_id": f"bench-traveler-{i}", "message": query})
        ms = (time.perf_counter() - t0) * 1000
        body = r.json()
        spike_headers.add(r.headers.get("X-Spike-Status", "?"))
        samples.append({"attraction_id": aid, "popular": aid in TOP_8, "cache_hit": body["cache_hit"],
                        "x_cache": r.headers.get("X-Cache"), "latency_ms": round(ms, 2),
                        "tier": body["data_tier_used"]})
    hits = [s for s in samples if s["cache_hit"]]
    misses = [s for s in samples if not s["cache_hit"]]
    lat = [s["latency_ms"] for s in samples]
    header_consistent = all(s["x_cache"] == ("HIT" if s["cache_hit"] else "MISS") for s in samples)

    # Invalidation: a cached Karnak answer must disappear the moment Karnak is closed.
    q = f"What are the opening hours and ticket prices of {names['LXR001']}?"
    warm = client.post("/api/v1/chat", json={"session_id": "bench-inv-1", "message": q}).json()
    client.patch("/api/v1/attractions/LXR001/status", json={"is_open": False, "closure_reason": "Benchmark closure"})
    try:
        after = client.post("/api/v1/chat", json={"session_id": "bench-inv-2", "message": q}).json()
    finally:
        client.patch("/api/v1/attractions/LXR001/status", json={"is_open": True})
    reopened = client.post("/api/v1/chat", json={"session_id": "bench-inv-3", "message": q}).json()
    invalidation_ok = (warm["cache_hit"] and not after["cache_hit"] and "CURRENTLY CLOSED" in after["assistant_message"]
                       and not reopened["cache_hit"] and "Status: Open" in reopened["assistant_message"])

    summary = client.get("/api/v1/analytics/summary").json()
    hit_rate = len(hits) / len(samples)
    cold_med = statistics.median(s["latency_ms"] for s in misses) if misses else 0.0
    warm_med = statistics.median(s["latency_ms"] for s in hits) if hits else 0.0
    result = {
        "name": "Cache Hit Rate & Seasonal Spike Workload",
        "target": ">= 50% hit rate, warm hits faster than cold misses, immediate invalidation on closure",
        "workload": {"requests": len(samples), "seed": SEED, "popular_share": round(sum(s['popular'] for s in samples) / len(samples), 2),
                     "distinct_attractions": len(set(workload))},
        "cache_hit_rate_pct": round(100 * hit_rate, 1),
        "cold_miss_median_ms": round(cold_med, 2), "cold_miss_mean_ms": round(statistics.mean(s["latency_ms"] for s in misses), 2) if misses else 0.0,
        "warm_hit_median_ms": round(warm_med, 2), "warm_hit_mean_ms": round(statistics.mean(s["latency_ms"] for s in hits), 2) if hits else 0.0,
        "speedup_x": round(cold_med / warm_med, 1) if warm_med else None,
        "p50_latency_ms": percentile(lat, 50), "p95_latency_ms": percentile(lat, 95),
        "x_cache_header_consistent": header_consistent,
        "invalidation_ok": invalidation_ok,
        "spike_monitor": {"peak_rpm": summary["peak_rpm"], "spike_status_now": summary["spike_status"],
                          "statuses_seen_in_headers": sorted(spike_headers), "alert_threshold_rpm": summary["spike_alert_rpm"]},
        "details": samples,
    }
    result["score"] = (f"{result['cache_hit_rate_pct']}% hit rate · warm {warm_med:.1f} ms vs cold {cold_med:.1f} ms"
                       f" · invalidation {'OK' if invalidation_ok else 'FAILED'}")
    result["value"] = hit_rate
    result["passed"] = hit_rate >= 0.5 and warm_med < cold_med and invalidation_ok and header_consistent
    return result


# =========================================================================== report
def write_report(results: Dict[str, Any], path: Path) -> None:
    m1, m2, m3, m4 = (results["metrics"][k] for k in ("feasibility", "qa_accuracy", "multilingual", "cache"))
    ok = lambda b: "✅ PASS" if b else "❌ FAIL"  # noqa: E731
    lines = [
        "# RehlaGuide — Capstone Evaluation Report", "",
        f"_Generated {results['generated_at']} · commit `{results['git_commit']}` · {results['environment']['llm']} · "
        f"seed {SEED} · runtime {results['runtime_s']} s_", "",
        "Reproduce with `.venv\\Scripts\\python.exe eval/run_benchmark.py` (runs on temporary copies of the data; "
        "no API keys or LLM quota needed).", "",
        "## Summary", "",
        "| # | Success metric | Target | Result | Status |", "|---|---|---|---|---|",
    ]
    for i, m in enumerate((m1, m2, m3, m4), 1):
        lines.append(f"| {i} | {m['name']} | {m['target']} | {m['score']} | {ok(m['passed'])} |")
    lines += ["", f"**Overall: {ok(results['all_passed'])}**", "",
              "## Metric 1 — Itinerary Feasibility Rate", "",
              "Each plan is re-validated against SQLite by `eval/feasibility.py` (region match, opening / closing / "
              "last-entry windows, transit buffers with zero overlap, no duplicates, no closed sites, pace limits).", "",
              "| Scenario | Stops | Feasible | Scenario check / issues |", "|---|---|---|---|"]
    for r in m1["details"]:
        info = "; ".join(r["errors"]) if r["errors"] else (r["check"] or "—")
        lines.append(f"| {r['scenario']} | {r['stops']} | {ok(r['feasible'])} | {info.replace('|', '/')} |")
    lines += ["", "## Metric 2 — Operational Q&A Accuracy & Hallucination Prevention", "",
              f"{m2['score']}. A hallucination is any clock time or price stated for a site without verified data "
              "(Tier 2 Wikidata or not in the knowledge base).", "",
              "| Lang | Query | Expected tier | Got | Status |", "|---|---|---|---|---|"]
    for r in m2["details"]:
        status = ok(r["correct"]) + ("" if r["correct"] else f" ({'; '.join(r['problems'])})")
        lines.append(f"| {r['lang'].upper()} | {r['query']} | {r['expected_tier']} | {r['tier']} | {status} |")
    lines += ["", "## Metric 3 — Multilingual Conversation Quality & Preference Retention", "",
              "| Conversation | Turn | Check | Status |", "|---|---|---|---|"]
    for c in m3["details"]:
        lines.append(f"| {c['conversation']} | {c['turn']} | {c['check']} | {ok(c['passed'])} |")
    w = m4["workload"]
    lines += ["", "## Metric 4 — Cache Hit Rate & Seasonal Spike Workload", "",
              f"{w['requests']} chat requests from distinct travelers; Pareto mix (seed {w['seed']}): "
              f"{int(w['popular_share'] * 100)}% target the top-8 sites (Pyramids, Karnak, Luxor Temple, GEM, Sphinx, "
              f"Egyptian Museum, Valley of the Kings, Abu Simbel), the rest the long tail; {w['distinct_attractions']} distinct sites.", "",
              "| Measure | Value |", "|---|---|",
              f"| Cache hit rate | {m4['cache_hit_rate_pct']}% |",
              f"| Cold miss latency (median / mean) | {m4['cold_miss_median_ms']} / {m4['cold_miss_mean_ms']} ms |",
              f"| Warm hit latency (median / mean) | {m4['warm_hit_median_ms']} / {m4['warm_hit_mean_ms']} ms |",
              f"| Speed-up from cache (median) | {m4['speedup_x']}x |",
              f"| p50 / p95 latency (all 50) | {m4['p50_latency_ms']} / {m4['p95_latency_ms']} ms |",
              f"| `X-Cache` header matches body | {ok(m4['x_cache_header_consistent'])} |",
              f"| Invalidation after `PATCH .../LXR001/status` closure | {ok(m4['invalidation_ok'])} |",
              f"| Spike monitor: peak RPM / statuses seen | {m4['spike_monitor']['peak_rpm']} / "
              f"{', '.join(m4['spike_monitor']['statuses_seen_in_headers'])} (alert at {m4['spike_monitor']['alert_threshold_rpm']} rpm) |",
              "", "Latencies are in-process (TestClient) wall-clock times on the evaluation machine; they exclude network "
              "and LLM time (deterministic mode), so they measure retrieval + scheduling + caching.", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def git_commit() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, text=True).strip()
        return f"{sha}-dirty" if dirty else sha   # "-dirty": evaluated code has uncommitted changes
    except Exception:
        return "unknown"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="RehlaGuide Capstone evaluation benchmark")
    ap.add_argument("--json", type=Path, default=ROOT / "eval" / "benchmark_results.json")
    ap.add_argument("--report", type=Path, default=ROOT / "docs" / "evaluation_report.md")
    args = ap.parse_args(argv)

    started = time.perf_counter()
    tmp = isolate_data()
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import session_service

    metrics: Dict[str, Callable] = {"feasibility": metric_feasibility, "qa_accuracy": metric_qa,
                                    "multilingual": metric_multilingual, "cache": metric_cache}
    results: Dict[str, Any] = {"metrics": {}}
    try:
        with TestClient(app) as client:
            logging.getLogger("rehlaguide").setLevel(logging.ERROR)  # keep the console readable
            for key, fn in metrics.items():
                session_service.clear_all()
                t0 = time.perf_counter()
                results["metrics"][key] = fn(client, {})
                m = results["metrics"][key]
                print(f"[{'PASS' if m['passed'] else 'FAIL'}] {m['name']}: {m['score']}  ({time.perf_counter() - t0:.1f}s)", flush=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    results.update({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "environment": {"llm": "deterministic grounded fallback (LLM_PROVIDER=none)", "python": sys.version.split()[0],
                        "data": "temporary copy of data/rehlaguide.db + data/qdrant_db"},
        "runtime_s": round(time.perf_counter() - started, 1),
        "all_passed": all(m["passed"] for m in results["metrics"].values()),
    })
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(results, args.report)
    print(f"\nOverall: {'ALL 4 METRICS PASS' if results['all_passed'] else 'SOME METRICS FAILED'}"
          f"  ->  {args.json.relative_to(ROOT) if args.json.is_relative_to(ROOT) else args.json}, "
          f"{args.report.relative_to(ROOT) if args.report.is_relative_to(ROOT) else args.report}")
    return 0 if results["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
