"""Phase 4: Streamlit frontend — i18n parity, map builder, HTTP contracts, decoupling, page renders.

The frontend's api_client is pointed at FastAPI's TestClient (same process, temp data from
conftest.py, deterministic LLM), so every request the UI makes hits the real /api/v1 routes and
every response is validated against app/schemas.py.
"""
import re
from pathlib import Path

import folium
import pytest
from fastapi.testclient import TestClient
from folium import plugins

from app.main import app
from app.schemas import (
    AnalyticsSummaryResponse, AttractionDetailResponse, AttractionSummary, ChatResponse, ItineraryReplanResponse,
    ItineraryResponse, SessionStateResponse,
)
from app.services import session_service
from frontend import api_client
from frontend.components.map_view import EGYPT_CENTER, build_itinerary_map, build_overview_map, day_color
from frontend.i18n import CITIES, INTERESTS, STRINGS, t

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
ARABIC = re.compile(r"[؀-ۿ]")


class _Borrowed:
    """Hand api_client a long-lived TestClient without closing it after each request."""
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self.client

    def __exit__(self, *exc):
        return False


@pytest.fixture(scope="module")
def _testclient():
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def backend(_testclient):
    """Route the frontend's api_client to the in-process backend for this test only."""
    api_client.set_client_factory(lambda timeout: _Borrowed(_testclient))
    yield _testclient
    api_client.set_client_factory(None)


@pytest.fixture(autouse=True)
def fresh_sessions():
    session_service.clear_all()
    yield


# --------------------------------------------------------------------------- i18n
def test_i18n_parity():
    en, ar = STRINGS["en"], STRINGS["ar"]
    assert set(en) == set(ar), f"missing in ar: {set(en) - set(ar)}; missing in en: {set(ar) - set(en)}"
    for key in en:
        assert en[key].strip() and ar[key].strip(), key
        assert set(re.findall(r"{(\w+)}", en[key])) == set(re.findall(r"{(\w+)}", ar[key])), f"placeholders differ: {key}"
        assert ARABIC.search(ar[key]), f"Arabic text for {key!r} has no Arabic script"
    for _, en_label, ar_label in CITIES:
        assert en_label and ARABIC.search(ar_label)
    assert all(k in en for _, k in INTERESTS)
    assert t("day_n", "ar", n=2) == "اليوم 2" and t("unknown_key", "ar") == "unknown_key"


# --------------------------------------------------------------------------- decoupling & modern APIs
def test_frontend_never_imports_backend_internals():
    forbidden = re.compile(r"^\s*(from|import)\s+(app(\.|\s|$)|qdrant_client|sqlmodel|sqlalchemy|sentence_transformers)", re.M)
    offenders = [str(p.relative_to(FRONTEND)) for p in FRONTEND.rglob("*.py") if forbidden.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


def test_no_removed_streamlit_parameters():
    offenders = [str(p.relative_to(FRONTEND)) for p in FRONTEND.rglob("*.py")
                 if "use_container_width" in p.read_text(encoding="utf-8")]
    assert offenders == []
    for p in FRONTEND.rglob("*.py"):
        for call in re.findall(r"st_folium\((.*?)\)\n", p.read_text(encoding="utf-8"), re.S):
            assert "returned_objects=[]" in call, f"{p.name}: st_folium without returned_objects=[]"


def test_no_module_shadows_streamlit():
    assert not (FRONTEND / "streamlit.py").exists()


def test_no_legacy_pages_directory():
    """A folder named `pages/` next to the entry script triggers Streamlit's legacy auto-discovery:
    deep links like /analytics then skip st.navigation (no language toggle, no CSS)."""
    assert not (FRONTEND / "pages").exists()
    assert (FRONTEND / "app_pages" / "traveler.py").exists()


# --------------------------------------------------------------------------- map builder
def _sample_itinerary(backend):
    return api_client.generate_itinerary({"city": "Luxor", "days": 2, "pace": "moderate"})


def _children(m, cls):
    found, stack = [], [m]
    while stack:
        node = stack.pop()
        if isinstance(node, cls):
            found.append(node)
        stack.extend(node._children.values())
    return found


def test_map_builds_markers_and_routes(backend):
    it = _sample_itinerary(backend)
    m = build_itinerary_map(it, "en")
    assert isinstance(m, folium.Map)
    n_stops = sum(len(d["stops"]) for d in it["days"])
    assert len(_children(m, folium.Marker)) == n_stops
    routes = _children(m, plugins.AntPath)
    assert len(routes) == sum(1 for d in it["days"] if len(d["stops"]) > 1)
    html = m.get_root().render()
    assert day_color(1) in html and day_color(2) in html and "fitBounds" in html
    assert it["days"][0]["stops"][0]["start_time"] in html            # popup content
    ar_html = build_itinerary_map(it, "ar").get_root().render()
    assert it["days"][0]["stops"][0]["name_ar"] in ar_html and 'dir="rtl"' in ar_html


def test_map_defaults_to_egypt_without_itinerary():
    for empty in (None, {"days": []}):
        m = build_itinerary_map(empty, "en")
        assert list(m.location) == EGYPT_CENTER and not _children(m, folium.Marker)
    assert day_color(4) == day_color(7) != day_color(1)


def test_overview_map(backend):
    rows = api_client.list_attractions()
    m = build_overview_map(rows, "ar")
    assert len(_children(m, folium.CircleMarker)) == len(rows) == 29


# --------------------------------------------------------------------------- HTTP contracts
def test_api_client_contracts(backend):
    assert api_client.check_health() is True

    chat = api_client.send_chat("ui-contract", "What are Karnak Temple's opening hours?", "en")
    ChatResponse.model_validate(chat)
    assert chat["data_tier_used"] == "verified"

    plan = api_client.send_chat("ui-contract", "Plan 2 days in Luxor", "en")
    assert plan["intent"] == "plan_itinerary"
    ItineraryResponse.model_validate(plan["itinerary"])

    gen = api_client.generate_itinerary({"city": "Aswan", "days": 2, "pace": "relaxed", "visitor_group": "locals",
                                         "interests": ["history"], "language": "ar", "day_start_time": "09:30",
                                         "session_id": "ui-contract-2"})
    ItineraryResponse.model_validate(gen)

    first = gen["days"][0]["stops"][0]["attraction_id"]
    rep = api_client.replan_itinerary({"session_id": "ui-contract-2", "current_itinerary": gen,
                                       "closed_attraction_ids": [first], "language": "ar"})
    ItineraryReplanResponse.model_validate(rep)
    assert first not in [s["attraction_id"] for d in rep["itinerary"]["days"] for s in d["stops"]]
    day = api_client.replan_itinerary({"current_itinerary": gen, "target_day": 1, "new_day_start_time": "13:00"})
    assert day["itinerary"]["days"][0]["day_start_time"] == "13:00"

    state = api_client.get_session_itinerary("ui-contract-2")
    SessionStateResponse.model_validate(state)
    assert api_client.get_session_itinerary("never-seen") is None

    rows = api_client.list_attractions(city="Luxor", category="Archaeological", is_open=True)
    assert rows and all(AttractionSummary.model_validate(r).city == "Luxor" for r in rows)
    detail = api_client.get_attraction_detail("LXR001")
    AttractionDetailResponse.model_validate(detail)

    try:
        closed = api_client.update_attraction_status("LXR005", False, "UI test")
        assert closed["is_open"] is False and closed["closure_reason"] == "UI test"
        assert "LXR005" in [r["attraction_id"] for r in api_client.list_attractions(is_open=False)]
    finally:
        assert api_client.update_attraction_status("LXR005", True)["is_open"] is True

    AnalyticsSummaryResponse.model_validate(api_client.get_analytics_summary())


def test_every_ui_city_is_accepted_by_backend(backend):
    for value, _, _ in CITIES:
        it = api_client.generate_itinerary({"city": value, "days": 1})
        assert it["days"], value


def test_api_errors_are_typed(backend):
    with pytest.raises(api_client.ApiError) as e:
        api_client.get_attraction_detail("NOPE999")
    assert e.value.code == "not_found" and e.value.status == 404
    with pytest.raises(api_client.ApiError) as e:
        api_client.generate_itinerary({"city": "Paris", "days": 2})
    assert e.value.code == "bad_request"


def test_backend_down_is_friendly(monkeypatch):
    api_client.set_client_factory(None)
    monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:9")    # nothing listens on port 9
    try:
        assert api_client.check_health() is False
        with pytest.raises(api_client.ApiError) as e:
            api_client.list_attractions()
        assert e.value.code == "backend_down"
        from frontend.i18n import error_text
        assert "127.0.0.1:9" in error_text(e.value, "en") and ARABIC.search(error_text(e.value, "ar"))
    finally:
        monkeypatch.delenv("API_BASE_URL")


# --------------------------------------------------------------------------- page renders (AppTest)
APP = str(FRONTEND / "streamlit_app.py")


def _app():
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(APP, default_timeout=60)


def _no_exceptions(at):
    assert not at.exception, [e.value for e in at.exception]


def test_traveler_page_chat_plan_and_language_switch(backend):
    at = _app().run()
    _no_exceptions(at)
    assert at.title[0].value.endswith("RehlaGuide")
    assert len(at.button) >= 4                                       # 3 starters + new session (+ form submit)

    at.chat_input[0].set_value("Plan 2 days in Luxor at a moderate pace").run()
    _no_exceptions(at)
    it = at.session_state["active_itinerary"]
    assert it and it["language"] == "en" and len(it["days"]) == 2
    from tests.test_phase3_itinerary_and_agent import assert_itinerary_feasible
    assert_itinerary_feasible(it)
    roles = [m["role"] for m in at.session_state["chat_history"]]
    assert roles == ["user", "assistant"]
    assert at.session_state["chat_history"][1]["meta"]["intent"] == "plan_itinerary"
    assert len(at.tabs) >= 2                                         # day tabs rendered
    assert any('dir="ltr"' in (m.value or "") for m in at.markdown)  # English cards are LTR

    at.session_state["ui_language"] = "ar"                           # language toggle
    at.run()
    _no_exceptions(at)
    it_ar = at.session_state["active_itinerary"]
    assert it_ar["language"] == "ar" and ARABIC.search(it_ar["days"][0]["day_title"])
    assert [s["attraction_id"] for d in it_ar["days"] for s in d["stops"]] == \
           [s["attraction_id"] for d in it["days"] for s in d["stops"]]   # same stops, translated
    rtl_cards = [m.value for m in at.markdown if 'class="rg-card" dir="rtl"' in (m.value or "")]
    assert len(rtl_cards) == len(before_ids := [s for d in it_ar["days"] for s in d["stops"]])  # every card RTL
    assert all(ARABIC.search(c) for c in rtl_cards)
    from frontend.ui import RTL_CSS
    assert "direction:rtl" in RTL_CSS and "stChatMessage" in RTL_CSS  # CSS injected for chat bubbles in AR


def test_traveler_starter_wikidata_prompt(backend):
    at = _app().run()
    starter = next(b for b in at.button if "Nilometer" in (b.label or ""))
    starter.click().run()
    _no_exceptions(at)
    last = at.session_state["chat_history"][-1]
    assert last["meta"]["data_tier_used"] in ("unverified_fallback", "none")


def test_traveler_replan_panel_mark_closed(backend):
    at = _app().run()
    at.chat_input[0].set_value("Plan 2 days in Luxor").run()
    before = [s["attraction_id"] for d in at.session_state["active_itinerary"]["days"] for s in d["stops"]]
    btn = next(b for b in at.button if b.label == t("replan_close_btn", "en"))
    btn.click().run()
    _no_exceptions(at)
    after = [s["attraction_id"] for d in at.session_state["active_itinerary"]["days"] for s in d["stops"]]
    assert before[0] not in after
    assert at.session_state["replan_banner"]


def test_explorer_and_analytics_pages_render(backend):
    at = _app().run()
    at.switch_page("app_pages/explorer.py").run()
    _no_exceptions(at)
    assert any(b.label == t("view_details", "en") for b in at.button)
    assert len([b for b in at.button if b.label == t("view_details", "en")]) == 29
    at.switch_page("app_pages/analytics.py").run()
    _no_exceptions(at)
    labels = [m.label for m in at.metric]
    assert labels[:4] == [t("kpi_total", "en"), t("kpi_cache", "en"), t("kpi_latency", "en"), t("kpi_verified", "en")]


def test_pages_survive_backend_down():
    """Simulated outage: every request fails like a refused connection, instantly (a real closed
    port costs ~3 s per request on Windows, which made this test slow and flaky)."""
    import httpx

    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    api_client.set_client_factory(
        lambda timeout: httpx.Client(base_url="http://backend.invalid", transport=httpx.MockTransport(refuse)))
    try:
        assert api_client.check_health() is False
        for page in (None, "app_pages/explorer.py", "app_pages/analytics.py"):
            at = _app().run()
            if page:
                at.switch_page(page).run()
            _no_exceptions(at)
            assert at.error, f"{page or 'traveler'}: expected a friendly error banner"
            assert "backend" in at.error[0].value.lower() or "API" in at.error[0].value
    finally:
        api_client.set_client_factory(None)
