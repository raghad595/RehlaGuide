"""Forty analytics aggregation cases across language, tier, and latency dimensions.

Run with:
    .venv\Scripts\python.exe -m pytest -v tests\test_analytics_quality.py
"""
from datetime import datetime, timezone
from itertools import product
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.db.database import engine, init_db
from app.models import AnalyticsEvent
from app.services.analytics_service import summarize

CASES = list(product(
    ("en", "ar"),
    ("verified", "unverified_fallback"),
    (False, True),
    (0, 125, 1200, 9000, 60000),
))


@pytest.fixture(scope="module", autouse=True)
def _initialize():
    init_db()


@pytest.mark.parametrize(("language", "tier", "cache_hit", "latency"), CASES)
def test_summary_preserves_each_event_dimension(language, tier, cache_hit, latency):
    event_type = "quality-" + uuid4().hex
    with Session(engine) as session:
        session.add(AnalyticsEvent(
            session_id=uuid4().hex,
            event_type=event_type,
            language=language,
            data_tier_used=tier,
            city="Cairo",
            attraction_ids_json=[],
            cache_hit=cache_hit,
            latency_ms=latency,
            timestamp=datetime.now(timezone.utc),
        ))
        session.commit()
        result = summarize(session, event_type=event_type)

    assert result.total_queries == 1
    assert result.language_distribution == {language: 1}
    assert result.tier_distribution == {tier: 1}
    assert result.cache_hit_rate_pct == (100.0 if cache_hit else 0.0)
    assert result.average_latency_ms == latency
    assert result.top_cities[0].city == "Cairo"
