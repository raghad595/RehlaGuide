"""Data-freshness guardrail for verified operational data (hours & prices).

An attraction is "stale" when its OLDEST verification date (across the opening-hours and
ticket rows the assistant may quote) is older than FRESHNESS_WARNING_DAYS (default 90), and
"unknown" when no date exists. Both make the assistant tell travelers to confirm on site.
"""
from __future__ import annotations

from datetime import date
from typing import Iterable, Literal, Optional, Tuple

from app.core.config import get_settings

Freshness = Literal["fresh", "stale", "unknown"]


def oldest_verification(dates: Iterable[Optional[date]]) -> Optional[date]:
    known = [d for d in dates if d]
    return min(known) if known else None


def assess(last_verified: Optional[date], today: Optional[date] = None) -> Tuple[Freshness, Optional[int]]:
    """-> (status, age_in_days)."""
    if last_verified is None:
        return "unknown", None
    age = ((today or date.today()) - last_verified).days
    return ("stale" if age > get_settings().freshness_warning_days else "fresh"), age


def warning_text(status: Freshness, last_verified: Optional[date], age: Optional[int], lang: str) -> Optional[str]:
    """Traveler-facing caution, or None when the data is fresh."""
    if status == "fresh":
        return None
    if lang == "ar":
        if status == "unknown":
            return "⚠ لا يوجد تاريخ تحقق لهذه المعلومات؛ يُرجى التأكد من المواعيد والأسعار في الموقع قبل الزيارة."
        return (f"⚠ آخر تحقق من هذه المعلومات كان في {last_verified} (منذ {age} يومًا) وقد تكون قديمة؛ "
                "يُرجى التأكد من المواعيد والأسعار في الموقع قبل الزيارة.")
    if status == "unknown":
        return "⚠ These hours/prices have no verification date; please confirm on site before visiting."
    return (f"⚠ Last verified {last_verified} ({age} days ago), so this may be outdated; "
            "please confirm hours and prices on site before visiting.")
