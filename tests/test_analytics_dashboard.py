"""Ten focused checks for analytics aggregation and admin dashboard filters.

Run from the repository root with:
    .venv\Scripts\python.exe -m pytest -v tests\test_analytics_dashboard.py

The project conftest routes database access to a temporary copy. These tests
exercise analytics data only and do not start the web server or call external APIs.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.db.database import engine, init_db
from app.models import AnalyticsEvent
from app.services import analytics_service


@pytest.fixture(scope="module", autouse=True)
def _initialize_database():
    init_db()


@pytest.fixture
def db():
    with Session(engine) as session:
        yield session


def _event_type() -> str:
    return "analytics-test-" + uuid4().hex


def _add(db, event_type, *, timestamp=None, language="en", tier="verified", city="Cairo",
         attraction_ids=None, cache_hit=False, latency_ms=0, session_id=None):
    event = AnalyticsEvent(
        event_type=event_type, timestamp=timestamp or datetime.now(timezone.utc),
        session_id=session_id or uuid4().hex, language=language, data_tier_used=tier,
        city=city, attraction_ids_json=attraction_ids or [], cache_hit=cache_hit,
        latency_ms=latency_ms,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def test_summary_counts_events_for_selected_type(db):
    kind = _event_type()
    _add(db, kind)
    _add(db, kind)
    _add(db, _event_type())
    result = analytics_service.summarize(db, event_type=kind)
    assert result.total_queries == 2


def test_summary_filters_events_outside_selected_window(db):
    kind = _event_type()
    _add(db, kind, timestamp=datetime.now(timezone.utc) - timedelta(days=10))
    _add(db, kind, timestamp=datetime.now(timezone.utc))
    result = analytics_service.summarize(db, event_type=kind, since_days=2)
    assert result.total_queries == 1


def test_list_events_returns_newest_first(db):
    kind = _event_type()
    older = _add(db, kind, timestamp=datetime.now(timezone.utc) - timedelta(hours=1))
    newer = _add(db, kind, timestamp=datetime.now(timezone.utc))
    result = analytics_service.list_events(db, event_type=kind)
    assert [event.id for event in result[:2]] == [newer.id, older.id]


def test_list_events_honors_display_limit(db):
    kind = _event_type()
    for _ in range(3):
        _add(db, kind)
    assert len(analytics_service.list_events(db, event_type=kind, limit=2)) == 2


def test_summary_aggregates_english_and_arabic_usage(db):
    kind = _event_type()
    _add(db, kind, language="en")
    _add(db, kind, language="ar")
    _add(db, kind, language="ar")
    result = analytics_service.summarize(db, event_type=kind)
    assert result.language_distribution == {"en": 1, "ar": 2}


def test_summary_reports_answer_data_tiers(db):
    kind = _event_type()
    _add(db, kind, tier="verified")
    _add(db, kind, tier="unverified_fallback")
    result = analytics_service.summarize(db, event_type=kind)
    assert result.tier_distribution == {"verified": 1, "unverified_fallback": 1}


def test_summary_calculates_cache_hit_rate(db):
    kind = _event_type()
    _add(db, kind, cache_hit=True)
    _add(db, kind, cache_hit=False)
    result = analytics_service.summarize(db, event_type=kind)
    assert result.cache_hit_rate_pct == 50


def test_summary_calculates_average_latency(db):
    kind = _event_type()
    _add(db, kind, latency_ms=20)
    _add(db, kind, latency_ms=80)
    result = analytics_service.summarize(db, event_type=kind)
    assert result.average_latency_ms == 50


def test_summary_aggregates_destination_usage(db):
    kind = _event_type()
    _add(db, kind, city="Luxor")
    _add(db, kind, city="Luxor")
    _add(db, kind, city="Aswan")
    result = analytics_service.summarize(db, event_type=kind)
    assert [(item.city, item.count) for item in result.top_cities] == [("Luxor", 2), ("Aswan", 1)]


def test_summary_returns_empty_state_metrics_without_matching_events(db):
    result = analytics_service.summarize(db, event_type=_event_type())
    assert result.total_queries == 0
    assert result.average_latency_ms == 0
    assert result.cache_hit_rate_pct == 0
