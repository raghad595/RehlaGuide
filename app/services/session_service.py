"""Per-session traveler memory + bilingual constraint extraction.

Sessions live in an in-process TTL store (24 h idle expiry). That is enough for a single API
process; swap `_sessions` for Redis/SQLite if you run several workers.

`update_session_from_message` is deterministic (regex + the same alias/city matchers the RAG
uses), so it is free, testable and identical for every run. It returns what THIS message
changed, which the chat agent uses to decide between plan / modify / Q&A.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Tuple

from cachetools import TTLCache

from app.schemas import ItineraryResponse, TravelerSession
from app.services.itinerary_service import interest_stems, resolve_trip_city
from app.services.query_parsing import CATEGORY_KEYWORDS, detect_language, normalize

MAX_HISTORY = 6
_sessions: TTLCache = TTLCache(maxsize=10_000, ttl=24 * 3600)
_itineraries: TTLCache = TTLCache(maxsize=20_000, ttl=24 * 3600)
_lock = threading.RLock()


# --------------------------------------------------------------------------- store
def get_session(session_id: str) -> TravelerSession:
    with _lock:
        s = _sessions.get(session_id)
        if s is None:
            s = TravelerSession(session_id=session_id)
            _sessions[session_id] = s
        return s


def peek_session(session_id: str) -> Optional[TravelerSession]:
    with _lock:
        return _sessions.get(session_id)


def save_session(s: TravelerSession) -> None:
    with _lock:
        _sessions[s.session_id] = s


def save_itinerary(itin: ItineraryResponse, session_id: Optional[str] = None) -> None:
    with _lock:
        _itineraries[itin.itinerary_id] = itin
        if session_id:
            s = get_session(session_id)
            s.active_itinerary = itin
            save_session(s)


def get_itinerary(itinerary_id: str) -> Optional[ItineraryResponse]:
    with _lock:
        return _itineraries.get(itinerary_id)


def record_turn(session_id: str, role: str, content: str) -> None:
    with _lock:
        s = get_session(session_id)
        s.conversation_history = (s.conversation_history + [{"role": role, "content": content[:2000]}])[-MAX_HISTORY:]
        save_session(s)


def session_count() -> int:
    with _lock:
        return len(_sessions)


def clear_all() -> None:
    with _lock:
        _sessions.clear()
        _itineraries.clear()


# --------------------------------------------------------------------------- extraction
@dataclass
class ExtractedConstraints:
    language: str = "en"
    city: Optional[str] = None
    num_days: Optional[int] = None
    pace: Optional[str] = None
    visitor_group: Optional[str] = None
    start_time: Optional[str] = None
    target_day: Optional[int] = None
    excluded_ids: List[str] = field(default_factory=list)
    interests: List[str] = field(default_factory=list)
    budget_per_day: Optional[float] = None
    start_date: Optional[date] = None
    plan_cue: bool = False
    modify_cue: bool = False

    @property
    def changes_plan(self) -> bool:
        """True if this message changes something an existing itinerary depends on."""
        return any([self.num_days, self.pace, self.visitor_group, self.start_time, self.excluded_ids,
                    self.budget_per_day])


_EN_NUM = {"one": 1, "a": 1, "an": 1, "single": 1, "two": 2, "couple of": 2, "three": 3, "four": 4,
           "five": 5, "six": 6, "seven": 7, "a week": 7}
_AR_NUM = {"واحد": 1, "يوم واحد": 1, "يومين": 2, "يومان": 2, "ثلاث": 3, "ثلاثه": 3, "اربع": 4, "اربعه": 4,
           "خمس": 5, "خمسه": 5, "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "اسبوع": 7}

PLAN_CUE_RE = re.compile(
    r"\b(plan|itinerary|schedule|trip|tour|program|programme|day by day|days? in|nights? in|weekend in|"
    r"what should i (?:do|see|visit)|organi[sz]e)\b"
    r"|خطه|خطة|جدول|برنامج|رحله|رحلة|جوله|جولة|ايام في|يوم في|يومين في|نظم|رتب")
MODIFY_CUE_RE = re.compile(
    r"\b(what if|instead|change|replace|swap|skip|remove|drop|exclude|without|later|earlier|start|begin|"
    r"make it|switch|update|closed|shut|cancel|reschedule|move)\b"
    r"|بدل|بدلا|غير|غيّر|تغيير|اجعل|خلي|خليه|خليها|ابدا|ابدأ|نبدا|مغلق|مقفول|تخطي|تخطى|استبعد|احذف|بدون|الغ|"
    r"متاخر|متأخر|بعد الظهر|لسنا|مش اجانب")
# A factual question (answered by Q&A even if it mentions "Egyptians" or a city). "What if ..." /
# "ماذا لو ..." is deliberately NOT a question: it is how travelers report a closure to replan.
# (Matched against normalize()d text, so Arabic hamza/taa-marbuta forms are already unified.)
QUESTION_START_RE = re.compile(
    r"^\s*(?:is|are|was|were|does|do|did|can|could|will|would|should|when|where|which|who|whom|whose|why|how|"
    r"what(?!\s+if\b)|tell me|هل|متي|كم|ما(?!ذا لو)(?=\s)|ماذا(?! لو)|اين|لماذا|كيف|من هو|من هي)\b")

_RELAXED = r"relax(?:ed|ing)?|slow|comfortable|easy|leisurely|chill|take it easy|laid[- ]back|مريح|مريحه|هادي|هاديه|هادئ|هادئه|بهدوء|علي مهل|براحه"
_PACKED = r"packed|busy|intense|intensive|fast|full|as much as possible|maximi[sz]e|marathon|مكثف|مكثفه|مزدحم|سريع|كثير|اكبر عدد"
_MODERATE = r"moderate|balanced|normal|regular|medium|متوسط|متوسطه|معتدل|معتدله|عادي"

# Explicit phrases only: "Egyptian Museum" / "المتحف المصري" must NOT switch the visitor group.
_LOCALS_RE = re.compile(
    r"\b(egyptians|locals|local residents?|residents of egypt|we are from egypt|egyptian (?:citizens?|nationals?|residents?)|"
    r"(?:we are|we're|i am|i'm|as) (?:an? )?egyptians?|for egyptians)\b"
    r"|مصريين|مصريون|للمصريين|كمصريين|نحن مصري|انا مصري|احنا مصري|مواطنين مصريين|مقيمين|محليين")
_FOREIGN_RE = re.compile(r"\b(foreigners?|foreign|international|tourists from abroad|non[- ]egyptian)\b|اجانب|اجنبي|اجنبيه|سياح اجانب")
_NOT_FOREIGN_RE = re.compile(r"\bnot (?:foreigners?|foreign)\b|لسنا اجانب|مش اجانب|لسنا سياح|غير اجانب")
_NOT_LOCAL_RE = re.compile(r"\bnot (?:egyptians?|locals?)\b|لسنا مصريين|مش مصريين")

_EN_TIME_RE = re.compile(
    r"\b(?:start|begin|starting|leave|depart|from|at)\b[^0-9]{0,25}?(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?![\d:])",
    re.IGNORECASE)
_AR_TIME_RE = re.compile(r"(?:الساعه|ساعه|من)\s*(\d{1,2})(?::(\d{2}))?\s*(صباحا|صباح|ص|ظهرا|ظهر|عصرا|عصر|مساء|مساءا|م|ليلا)?")
_EN_DAY_REF_RE = re.compile(r"\bday\s*(\d)\b|\b(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\s+day\b", re.IGNORECASE)
_ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
_AR_DAY_REF_RE = re.compile(r"اليوم\s*(?:رقم\s*)?(\d)|اليوم\s+(الاول|الثاني|الثالث|الرابع|الخامس)")
_AR_ORD = {"الاول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4, "الخامس": 5}
_CLOSE_CUE_RE = re.compile(
    r"\b(closed|closure|shut|skip|remove|drop|exclude|without|avoid|don'?t want|do not want|no longer|not visit|cancel)\b"
    r"|مغلق|مقفول|مقفل|تخطي|تخطى|استبعد|احذف|بدون|لا اريد|مش عايز|مش عاوز|الغ|الغاء")
# A budget needs the word "budget" or a currency next to the number ("under 30 minutes" is not one).
_BUDGET_RE = re.compile(r"(?:budget|ميزاني\w*)[^0-9]{0,25}(\d[\d,]{1,7})", re.IGNORECASE)
_BUDGET_CURRENCY_RE = re.compile(
    r"(?:under|max(?:imum)?|up to|no more than|at most|less than|حد اقصي|اقل من|لا يزيد عن)\s*"
    r"(?:egp|le|e£)?\s*(\d[\d,]{1,7})\s*(?:egp|le\b|pounds?|جنيه)?", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")


def _days(norm: str) -> Optional[int]:
    m = re.search(r"\b(\d{1,2})\s*(?:-|\s)?\s*(?:days?|nights?)\b", norm)
    if m:
        n = int(m.group(1))
        return n + 1 if "night" in m.group(0) else n
    m = re.search(r"\b(one|two|three|four|five|six|seven|a|an|single|couple of)\s+(?:full\s+)?(days?|nights?)\b", norm)
    if m:
        n = _EN_NUM[m.group(1)]
        return n + 1 if m.group(2).startswith("night") else n
    if re.search(r"\b(a|one) week\b", norm):
        return 7
    if re.search(r"\bweekend\b", norm):
        return 2
    m = re.search(r"(\d{1,2})\s*(?:ايام|يوم|يوما|ليالي|ليله)", norm)
    if m:
        return int(m.group(1))
    if re.search(r"يومين|يومان", norm):
        return 2
    m = re.search(r"(ثلاث|ثلاثه|اربع|اربعه|خمس|خمسه|ست|سته|سبع|سبعه)\s+(?:ايام|ليال|ليالي)", norm)
    if m:
        return _AR_NUM[m.group(1)]
    if re.search(r"يوم واحد|ليوم واحد", norm):
        return 1
    if re.search(r"اسبوع", norm):
        return 7
    return None


def _pace(norm: str) -> Optional[str]:
    for pace, pattern in (("relaxed", _RELAXED), ("packed", _PACKED), ("moderate", _MODERATE)):
        if re.search(rf"(?<!\w)(?:{pattern})(?!\w)", norm):
            return pace
    return None


def _group(norm: str) -> Optional[str]:
    if _NOT_FOREIGN_RE.search(norm):
        return "locals"
    if _NOT_LOCAL_RE.search(norm):
        return "foreigners"
    if _LOCALS_RE.search(norm):
        return "locals"
    if _FOREIGN_RE.search(norm):
        return "foreigners"
    return None


def _to_24h(hour: int, minute: int, meridiem: Optional[str]) -> Optional[str]:
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    m = (meridiem or "").lower().replace(".", "")
    if m in ("pm", "ظهرا", "ظهر", "عصرا", "عصر", "مساء", "مساءا", "م", "ليلا") and hour < 12:
        hour += 12
    elif m in ("am", "صباحا", "صباح", "ص") and hour == 12:
        hour = 0
    elif not m and 1 <= hour <= 6:
        hour += 12     # "start at 2" for sightseeing means 14:00
    return f"{hour:02d}:{minute:02d}"


def _start_time(raw: str, norm: str) -> Optional[str]:
    # Remove "Day 1" / "first day" / "3 days" so their digits are never read as an hour.
    raw = re.sub(r"\bday\s*\d\b|\b\d+\s*(?:days?|nights?)\b", " ", raw, flags=re.IGNORECASE)
    norm = re.sub(r"اليوم\s*\d|\d+\s*(?:ايام|يوم)", " ", norm)
    m = _EN_TIME_RE.search(raw)
    if m and (m.group(3) or m.group(2) or re.search(r"\b(start|begin|starting|leave|depart)\b", raw, re.I)):
        return _to_24h(int(m.group(1)), int(m.group(2) or 0), m.group(3))
    m = _AR_TIME_RE.search(norm)
    if m:
        return _to_24h(int(m.group(1)), int(m.group(2) or 0), m.group(3))
    return None


def _target_day(raw: str, norm: str) -> Optional[int]:
    m = _EN_DAY_REF_RE.search(raw)
    if m:
        return int(m.group(1)) if m.group(1) else _ORDINALS[m.group(2).lower()]
    m = _AR_DAY_REF_RE.search(norm)
    if m:
        return int(m.group(1)) if m.group(1) else _AR_ORD[m.group(2)]
    return None


def _city_from_attractions(text: str) -> Optional[str]:
    from app.services import rag_service

    cat = rag_service._catalog()
    ids = cat.matcher.match(text)
    if not ids:
        return None
    from app.db.database import engine
    from sqlmodel import Session

    from app.models import Attraction

    with Session(engine) as s:
        a = s.get(Attraction, ids[0])
    return resolve_trip_city(a.city.split(" / ")[0]) if a else None


def extract_constraints(message: str) -> ExtractedConstraints:
    from app.services import rag_service

    raw = message or ""
    norm = normalize(raw)
    out = ExtractedConstraints(language=detect_language(raw))
    out.plan_cue = bool(PLAN_CUE_RE.search(norm))
    out.modify_cue = bool(MODIFY_CUE_RE.search(norm))
    out.city = resolve_trip_city(raw) or (_city_from_attractions(raw) if out.plan_cue else None)
    out.num_days = _days(norm)
    if out.num_days:
        out.num_days = max(1, min(out.num_days, 7))
    out.pace = _pace(norm)
    out.visitor_group = _group(norm)
    out.start_time = _start_time(raw, norm)
    out.target_day = _target_day(raw, norm)
    if _CLOSE_CUE_RE.search(norm) and not QUESTION_START_RE.search(norm):
        out.excluded_ids = rag_service._catalog().matcher.match(raw)
    out.interests = interest_stems([raw])
    m = _BUDGET_RE.search(norm)
    if not m:
        m2 = _BUDGET_CURRENCY_RE.search(raw.lower())
        m = m2 if m2 and re.search(r"egp|\ble\b|e£|pound|جنيه", m2.group(0)) else None
    if m:
        out.budget_per_day = float(m.group(1).replace(",", ""))
    m = _DATE_RE.search(raw)
    if m:
        try:
            out.start_date = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    return out


def update_session_from_message(session_id: str, message: str,
                                preferred_language: Optional[str] = None) -> Tuple[TravelerSession, ExtractedConstraints]:
    """Apply what this message says to the session. Returns (session, what this message changed)."""
    ex = extract_constraints(message)
    with _lock:
        s = get_session(session_id)
        s.language = preferred_language or ex.language
        if ex.city:
            if s.destination_city and ex.city != s.destination_city:
                s.excluded_attraction_ids = []   # new destination: old skips don't apply
            s.destination_city = ex.city
        if ex.num_days:
            s.num_days = ex.num_days
        if ex.pace:
            s.pace = ex.pace
        if ex.visitor_group:
            s.visitor_group = ex.visitor_group
        if ex.start_time and not ex.target_day:
            s.day_start_time = ex.start_time
        if ex.excluded_ids:
            s.excluded_attraction_ids = sorted(set(s.excluded_attraction_ids) | set(ex.excluded_ids))
        if ex.interests:
            s.interests = list(dict.fromkeys(s.interests + ex.interests))
        if ex.budget_per_day:
            s.max_budget_egp_per_day = ex.budget_per_day
        save_session(s)
        return s, ex


__all__ = [
    "get_session", "peek_session", "save_session", "save_itinerary", "get_itinerary", "record_turn",
    "clear_all", "update_session_from_message", "extract_constraints", "ExtractedConstraints",
    "CATEGORY_KEYWORDS",
]
