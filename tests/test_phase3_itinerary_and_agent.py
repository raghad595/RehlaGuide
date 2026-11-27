"""Phase 3: deterministic itinerary planner, replanning, session memory and the chat agent.

`assert_itinerary_feasible` re-checks every plan directly against SQLite (independently of the
planner's own helpers), so a planner bug cannot hide behind the same code in the validator.
Runs on temp data copies with the deterministic LLM fallback (conftest.py): no API quota used.
"""
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.db.database import engine
from app.main import app
from app.models import Attraction, OpeningHour
from app.schemas import ItineraryResponse
from app.services import session_service
from app.services.itinerary_service import PACE_RULES, calculate_transit_minutes

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
FRIDAY = date(2026, 12, 4)
assert FRIDAY.weekday() == 4


def _m(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


# --------------------------------------------------------------------------- the validator
def assert_itinerary_feasible(itin, expect_days=None):
    """Raises AssertionError listing every violation. Checks (against SQLite, not the planner):
    1 no overlaps incl. transit; 2 inside an opening window of an hours row open that day;
    3 no closed attraction; 4 no duplicates; 5 pace limits (stops & visit+transit minutes)."""
    if isinstance(itin, dict):
        itin = ItineraryResponse.model_validate(itin)
    rule = PACE_RULES[itin.pace]
    errors, seen = [], set()
    with Session(engine) as s:
        attractions = {a.attraction_id: a for a in s.exec(select(Attraction)).all()}
        hours = {}
        for h in s.exec(select(OpeningHour)).all():
            hours.setdefault(h.attraction_id, []).append(h)
    if expect_days is not None and len(itin.days) != expect_days:
        errors.append(f"expected {expect_days} days, got {len(itin.days)}")
    for d in itin.days:
        tag = f"day {d.day_number}"
        if len(d.stops) > rule.max_stops:
            errors.append(f"{tag}: {len(d.stops)} stops > {rule.max_stops} ({itin.pace})")
        active = sum(st.visit_duration_minutes + st.transit_from_prev_minutes for st in d.stops)
        if active != d.total_active_minutes:
            errors.append(f"{tag}: total_active_minutes {d.total_active_minutes} != recomputed {active}")
        if active > rule.max_active_minutes:
            errors.append(f"{tag}: {active} active min > {rule.max_active_minutes} ({itin.pace})")
        weekday = WEEKDAYS[d.date.weekday()] if d.date else None
        prev_end = None
        for i, st in enumerate(d.stops):
            sid = f"{tag} stop {i + 1} {st.attraction_id}"
            if not (HHMM.match(st.start_time) and HHMM.match(st.end_time)):
                errors.append(f"{sid}: bad time format")
                continue
            start, end = _m(st.start_time), _m(st.end_time)
            if end - start != st.visit_duration_minutes or st.visit_duration_minutes <= 0:
                errors.append(f"{sid}: end-start {end - start} != visit {st.visit_duration_minutes}")
            if i == 0 and st.transit_from_prev_minutes != 0:
                errors.append(f"{sid}: first stop must have 0 transit")
            if i == 0 and start < _m(d.day_start_time):
                errors.append(f"{sid}: starts {st.start_time} before day start {d.day_start_time}")
            if prev_end is not None and start < prev_end + st.transit_from_prev_minutes:
                errors.append(f"{sid}: overlap ({st.start_time} < prev end + {st.transit_from_prev_minutes} min)")
            prev_end = end
            a = attractions.get(st.attraction_id)
            if a is None:
                errors.append(f"{sid}: not a verified Tier 1 attraction")
                continue
            if not a.is_open:
                errors.append(f"{sid}: attraction is CLOSED in SQLite")
            if st.attraction_id in seen:
                errors.append(f"{sid}: duplicate attraction")
            seen.add(st.attraction_id)
            if st.visit_duration_minutes > a.visit_duration_minutes:
                errors.append(f"{sid}: visit longer than verified duration")
            if st.visit_duration_minutes < a.visit_duration_minutes and not st.shortened_visit:
                errors.append(f"{sid}: visit shortened without being flagged")
            windows = [h for h in hours.get(st.attraction_id, [])
                       if h.open_time_24h and h.close_time_24h and (weekday is None or weekday in h.open_days_list)]
            ok = any(_m(h.open_time_24h) <= start and end <= _m(h.close_time_24h)
                     and (h.last_entry_24h is None or start <= _m(h.last_entry_24h)) for h in windows)
            if not ok:
                errors.append(f"{sid}: {st.start_time}-{st.end_time} outside every opening window "
                              f"{[(h.open_time_24h, h.close_time_24h, h.last_entry_24h) for h in windows]} on {weekday}")
    assert not errors, "Infeasible itinerary:\n  " + "\n  ".join(errors)
    return True


def stop_ids(itin):
    itin = itin if isinstance(itin, dict) else itin.model_dump()
    return [s["attraction_id"] for d in itin["days"] for s in d["stops"]]


# --------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def fresh_sessions():
    session_service.clear_all()
    yield
    session_service.clear_all()


def generate(client, **body):
    r = client.post("/api/v1/itineraries/generate", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def chat(client, sid, message, **extra):
    r = client.post("/api/v1/chat", json={"session_id": sid, "message": message, **extra})
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- transit
def test_transit_minutes():
    assert calculate_transit_minutes(25.71, 32.65, 25.71, 32.65) == 0                 # same place
    assert calculate_transit_minutes(25.71, 32.65, 25.69, 32.63) == 15                # 2.9 km -> min 15
    kom_ombo = calculate_transit_minutes(24.07, 32.88, 24.45, 32.92)                    # ~42 km
    assert 50 <= kom_ombo <= 90
    abu_simbel = calculate_transit_minutes(24.07, 32.88, 22.33, 31.62)                  # ~230 km
    assert abu_simbel > 200


# --------------------------------------------------------------------------- 12 feasibility scenarios
SCENARIOS = [
    ("luxor-3d-moderate-en", dict(city="Luxor", days=3, pace="moderate", language="en")),
    ("luxor-2d-relaxed-ar", dict(city="الأقصر", days=2, pace="relaxed", language="ar")),
    ("cairo-3d-packed-museums", dict(city="Cairo", days=3, pace="packed", interests=["museums"])),
    ("giza-2d-moderate-locals", dict(city="Giza", days=2, pace="moderate", visitor_group="locals")),
    ("aswan-2d-moderate-ar", dict(city="أسوان", days=2, pace="moderate", language="ar")),
    ("alexandria-2d-friday-start", dict(city="Alexandria", days=2, pace="moderate", start_date=str(FRIDAY))),
    ("sinai-2d-moderate", dict(city="South Sinai", days=2, pace="moderate")),
    ("cairo-1d-relaxed-history", dict(city="Cairo", days=1, pace="relaxed", interests=["history"])),
    ("luxor-1d-late-start", dict(city="Luxor", days=1, pace="packed", day_start_time="14:00")),
    ("fayoum-2d-relaxed", dict(city="Fayoum", days=2, pace="relaxed")),
    ("cairo-2d-budget-600", dict(city="Cairo", days=2, pace="packed", max_budget_egp_per_day=600)),
    ("red-sea-1d", dict(city="Red Sea", days=1, pace="moderate")),
]


@pytest.mark.parametrize("name, body", SCENARIOS, ids=[s[0] for s in SCENARIOS])
def test_generated_itinerary_is_feasible(client, name, body):
    itin = generate(client, **body)
    assert_itinerary_feasible(itin, expect_days=body["days"])
    assert stop_ids(itin), f"{name}: empty itinerary"
    assert itin["assumptions_made"]
    if body.get("language") == "ar":
        assert re.search(r"[؀-ۿ]", itin["days"][0]["day_title"])
        assert re.search(r"[؀-ۿ]", itin["days"][0]["stops"][0]["selection_reason"])


def test_success_metric_at_least_8_of_10_feasible(client):
    """Capstone metric: >= 8/10 feasible itineraries (we require all of them)."""
    feasible = 0
    for _, body in SCENARIOS:
        try:
            feasible += assert_itinerary_feasible(generate(client, **body))
        except AssertionError:
            pass
    assert feasible == len(SCENARIOS) >= 10


# --------------------------------------------------------------------------- specific constraints
def test_saint_catherine_only_in_its_morning_window(client):
    itin = generate(client, city="South Sinai", days=2, pace="moderate")
    stc = [s for d in itin["days"] for s in d["stops"] if s["attraction_id"] == "SSN001"]
    assert len(stc) == 1
    s = stc[0]
    assert _m(s["start_time"]) >= _m("08:45") and _m(s["end_time"]) <= _m("12:45")
    assert _m(s["start_time"]) < _m("12:00")              # morning slot, never afternoon
    assert s["shortened_visit"] is True                   # 480-min area trimmed to the monastery window


def test_late_start_skips_morning_only_sites(client):
    itin = generate(client, city="South Sinai", days=1, pace="packed", day_start_time="14:00")
    assert_itinerary_feasible(itin)
    assert "SSN001" not in stop_ids(itin)                 # monastery closes 12:45
    assert all(_m(s["start_time"]) >= _m("14:00") for d in itin["days"] for s in d["stops"])
    assert any("Saint Catherine" in o for o in itin["overflow_suggestions"])

    luxor = generate(client, city="Luxor", days=1, pace="packed", day_start_time="14:00")
    assert_itinerary_feasible(luxor)
    assert all(_m(s["start_time"]) >= _m("14:00") for s in luxor["days"][0]["stops"])


def test_friday_closure_respected_with_dates(client):
    itin = generate(client, city="Alexandria", days=2, pace="packed", start_date=str(FRIDAY))
    day1 = [s["attraction_id"] for s in itin["days"][0]["stops"]]
    assert "ALX001" not in day1                            # Bibliotheca is closed on Fridays
    assert itin["days"][0]["date"] == str(FRIDAY)


def test_budget_filter(client):
    itin = generate(client, city="Cairo", days=2, pace="packed", max_budget_egp_per_day=600)
    with Session(engine) as s:
        for aid in stop_ids(itin):
            a = s.get(Attraction, aid)
            assert a.ticket_prices[0].price_foreigners_egp is None or a.ticket_prices[0].price_foreigners_egp <= 600
    assert "GIZ001" not in stop_ids(itin) and "GIZ003" not in stop_ids(itin)   # 700 / 1,570 EGP


def test_locals_prices_selected(client):
    locals_ = generate(client, city="Luxor", days=2, pace="moderate", visitor_group="locals")
    foreign = generate(client, city="Luxor", days=2, pace="moderate", visitor_group="foreigners")
    with Session(engine) as s:
        for itin, field, label in ((locals_, "price_for_locals_raw", "Egyptian residents"),
                                   (foreign, "price_for_foreigners_raw", "Foreign visitors")):
            for d in itin["days"]:
                for st in d["stops"]:
                    raw = getattr(s.get(Attraction, st["attraction_id"]).ticket_prices[0], field)
                    assert st["applicable_ticket_price"] == f"{label}: {raw}"
    karnak = next(st for d in locals_["days"] for st in d["stops"] if st["attraction_id"] == "LXR001")
    assert "EGP 40" in karnak["applicable_ticket_price"] and "600" not in karnak["applicable_ticket_price"]


def test_unknown_city_rejected(client):
    assert client.post("/api/v1/itineraries/generate", json={"city": "Paris", "days": 2}).status_code == 422


# --------------------------------------------------------------------------- replanning (REST)
def test_admin_closure_then_replan_replaces_stop(client):
    itin = generate(client, city="Aswan", days=2, pace="moderate", session_id="admin-test")
    target = stop_ids(itin)[0]
    try:
        assert client.patch(f"/api/v1/attractions/{target}/status",
                            json={"is_open": False, "closure_reason": "Emergency restoration"}).status_code == 200
        r = client.post("/api/v1/itineraries/replan", json={"itinerary_id": itin["itinerary_id"]})
        assert r.status_code == 200, r.text
        new, why = r.json()["itinerary"], r.json()["changes_explanation"]
        assert target not in stop_ids(new)
        assert_itinerary_feasible(new)                    # also proves no closed site is scheduled
        assert "closed" in why.lower() and "Emergency restoration" in why
        untouched = [d for d in itin["days"] if target not in [s["attraction_id"] for s in d["stops"]]]
        for d in untouched:                              # unaffected days preserved exactly
            assert next(n for n in new["days"] if n["day_number"] == d["day_number"]) == d
    finally:
        client.patch(f"/api/v1/attractions/{target}/status", json={"is_open": True})


def test_replan_late_start_on_target_day(client):
    itin = generate(client, city="Luxor", days=2, pace="moderate")
    r = client.post("/api/v1/itineraries/replan",
                    json={"current_itinerary": itin, "new_day_start_time": "14:00", "target_day": 1}).json()
    new = r["itinerary"]
    assert_itinerary_feasible(new)
    assert new["days"][0]["day_start_time"] == "14:00"
    assert all(_m(s["start_time"]) >= _m("14:00") for s in new["days"][0]["stops"])
    assert new["days"][1] == itin["days"][1]             # day 2 untouched
    assert "14:00" in r["changes_explanation"]


def test_replan_pace_change_rebuilds_within_limits(client):
    itin = generate(client, city="Cairo", days=2, pace="packed")
    new = client.post("/api/v1/itineraries/replan", json={"current_itinerary": itin, "pace": "relaxed"}).json()
    assert new["itinerary"]["pace"] == "relaxed"
    assert_itinerary_feasible(new["itinerary"])
    assert set(stop_ids(new["itinerary"])) <= set(stop_ids(itin)) | set()  # relaxed keeps a subset
    assert "relaxed" in new["changes_explanation"]


def test_replan_unknown_itinerary_404(client):
    assert client.post("/api/v1/itineraries/replan", json={"itinerary_id": "nope"}).status_code == 404


# --------------------------------------------------------------------------- chat agent + memory
def test_multi_turn_session_memory_and_replanning(client):
    sid = "trip-luxor"
    t1 = chat(client, sid, "Plan 2 days in Luxor at a moderate pace")
    assert t1["intent"] == "plan_itinerary" and t1["data_tier_used"] == "verified"
    assert_itinerary_feasible(t1["itinerary"], expect_days=2)
    assert "LXR001" in stop_ids(t1["itinerary"])
    assert "Karnak Temple" in t1["assistant_message"]

    t2 = chat(client, sid, "What if Karnak Temple is closed?")
    assert t2["intent"] == "modify_itinerary"
    assert "LXR001" not in stop_ids(t2["itinerary"])
    assert_itinerary_feasible(t2["itinerary"], expect_days=2)
    assert "Karnak" in t2["assistant_message"]          # change explained

    t3 = chat(client, sid, "Make it relaxed pace")
    assert t3["intent"] == "modify_itinerary" and t3["itinerary"]["pace"] == "relaxed"
    assert_itinerary_feasible(t3["itinerary"], expect_days=2)
    assert "LXR001" not in stop_ids(t3["itinerary"])    # still remembered as closed

    t4 = chat(client, sid, "Start Day 1 at 2:00 PM instead")
    assert t4["intent"] == "modify_itinerary"
    assert t4["itinerary"]["days"][0]["day_start_time"] == "14:00"
    assert_itinerary_feasible(t4["itinerary"])

    t5 = chat(client, sid, "نحن مصريون ولسنا أجانب")
    assert t5["intent"] == "modify_itinerary" and t5["detected_language"] == "ar"
    assert t5["itinerary"]["visitor_group"] == "locals" and t5["itinerary"]["language"] == "ar"
    assert all("للمصريين" in s["applicable_ticket_price"] for d in t5["itinerary"]["days"] for s in d["stops"])
    assert_itinerary_feasible(t5["itinerary"])

    state = client.get(f"/api/v1/itineraries/session/{sid}").json()
    prefs = state["preferences"]
    assert prefs["destination_city"] == "Luxor" and prefs["pace"] == "relaxed"
    assert prefs["visitor_group"] == "locals" and "LXR001" in prefs["excluded_attraction_ids"]
    assert state["active_itinerary"]["itinerary_id"] == t5["itinerary"]["itinerary_id"]
    assert len(prefs["conversation_history"]) == 6        # capped at the last 6 turns


def test_arabic_plan_request(client):
    r = chat(client, "trip-aswan-ar", "أريد جدول سياحي لمدة يومين في أسوان")
    assert r["intent"] == "plan_itinerary" and r["detected_language"] == "ar"
    assert_itinerary_feasible(r["itinerary"], expect_days=2)
    assert r["itinerary"]["language"] == "ar"
    assert re.search(r"[؀-ۿ]", r["assistant_message"])


def test_clarification_when_no_destination(client):
    en = chat(client, "no-city-en", "Can you plan a 3 day trip for me?")
    assert en["intent"] == "clarification" and en["itinerary"] is None
    assert "destination" in en["assistant_message"] and "days" in en["assistant_message"]
    ar = chat(client, "no-city-ar", "أريد خطة رحلة لمدة ثلاثة أيام")
    assert ar["intent"] == "clarification" and "وجهة" in ar["assistant_message"]
    # Follow-up answering the question builds the plan from memory (3 days remembered).
    follow = chat(client, "no-city-en", "Luxor please")
    assert follow["intent"] == "plan_itinerary"
    assert len(follow["itinerary"]["days"]) == 3


def test_factual_question_during_planning_stays_qa(client):
    sid = "trip-qa"
    chat(client, sid, "Plan 2 days in Luxor")
    r = chat(client, sid, "Is Karnak closed on Fridays?")
    assert r["intent"] == "qa_factual" and r["itinerary"] is None
    state = client.get(f"/api/v1/itineraries/session/{sid}").json()
    assert "LXR001" not in state["preferences"]["excluded_attraction_ids"]   # a question is not a skip
    temples = chat(client, sid, "Which temples are worth visiting?")        # session city used as context
    assert temples["intent"] == "qa_factual" and temples["data_tier_used"] == "verified"
    assert temples["referenced_attractions"]
    assert all(a["city"] == "Luxor" for a in temples["referenced_attractions"])


def test_analytics_logs_plan_and_replan(client):
    before = client.get("/api/v1/analytics/summary").json()["event_type_distribution"]
    chat(client, "trip-analytics", "Plan 1 day in Giza")
    chat(client, "trip-analytics", "Make it packed")
    generate(client, city="Luxor", days=1)
    after = client.get("/api/v1/analytics/summary").json()["event_type_distribution"]
    assert after.get("itinerary_plan", 0) - before.get("itinerary_plan", 0) == 2
    assert after.get("itinerary_replan", 0) - before.get("itinerary_replan", 0) == 1


def test_llm_summary_guardrail_rejects_invented_times(monkeypatch, client):
    from app.services import llm_service

    itin = ItineraryResponse.model_validate(generate(client, city="Luxor", days=1))
    real = itin.days[0].stops[0]
    good = f"Day 1 starts at {real.start_time} with {real.name_en}."
    assert llm_service.itinerary_guardrails(good, itin, "en") == good
    assert llm_service.itinerary_guardrails(f"{real.name_en} at 07:15.", itin, "en") is None      # invented time
    assert llm_service.itinerary_guardrails(f"{real.name_en} costs EGP 999.", itin, "en") is None  # invented price
    monkeypatch.setattr(llm_service, "provider_chain", lambda: ["groq"])
    monkeypatch.setattr(llm_service, "_call_provider", lambda *a: f"{real.name_en} at 06:45!")
    text, provider = llm_service.summarize_itinerary(itin)
    assert provider == "deterministic" and real.start_time in text
