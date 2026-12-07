"""Deterministic itinerary planner + dynamic replanner (Pillar 1).

Rules (enforced here, never delegated to an LLM):
  * Only verified Tier 1 attractions from SQLite with is_open == True are ever scheduled.
  * All clock times, opening-window checks and transit maths are plain Python.
  * No overlaps: next.start >= prev.end + transit (+ lunch break when one is inserted).
  * start >= open, start <= last entry, end <= close, for the opening-hours row that applies.
  * No attraction appears twice across the whole trip.
  * Per-day pace limits (stops and visit+transit minutes) are never exceeded.

Opening hours: if the trip has a start_date, each day uses the hours row whose open_days_list
contains that weekday (e.g. Saint Catherine has different Friday hours). Without dates, the
primary row is used and an assumption lists sites with restricted open days.

Full-day sites (visit_duration_minutes >= 300, e.g. Saint Catherine 480, Siwa 1440) are the only
ones whose visit may be trimmed (to the opening window / pace budget, min 90 min); every other
site is scheduled for its full verified duration or not at all.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache
from typing import Dict, Iterable, List, Literal, Optional, Sequence, Set, Tuple

from sqlmodel import Session, col, select

from app.models import Attraction
from app.schemas import (
    AttractionDetailResponse, DayItinerary, ItineraryResponse, OpeningHourSchema, ScheduledStop,
)
from app.services.attraction_service import load_details
from app.services.query_parsing import CATEGORY_KEYWORDS, CITY_ALIASES, extract_filters, normalize

Lang = Literal["en", "ar"]

# --------------------------------------------------------------------------- pace & transit
@dataclass(frozen=True)
class PaceRule:
    max_stops: int
    max_active_minutes: int   # visit + transit (breaks excluded)
    lunch_minutes: int        # inserted once if the day spans midday (0 = none)


PACE_RULES: Dict[str, PaceRule] = {
    "relaxed": PaceRule(2, 240, 60),
    "moderate": PaceRule(3, 360, 45),
    "packed": PaceRule(4, 480, 0),
}

TORTUOSITY = 1.35            # road distance / straight-line distance
URBAN_SPEED_KMH = 30.0
URBAN_RADIUS_KM = 20.0       # beyond this (road km) we are on highways between towns
HIGHWAY_SPEED_KMH = 70.0
MIN_TRANSIT_MINUTES = 15
FULL_DAY_SITE_MINUTES = 300
MIN_TRIMMED_VISIT = 90
MIDDAY = 12 * 60
FLAGSHIP_IDS = {"GIZ001", "GIZ002", "GIZ003", "CAI001", "CAI002", "LXR001", "LXR002", "LXR004",
                "ASW001", "ASW002", "ALX001", "ALX002", "SSN001"}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def calculate_transit_minutes(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Road time between two distinct sites: haversine x 1.35, 30 km/h urban for the first 20 km,
    70 km/h beyond (inter-town highway). Minimum 15 minutes between distinct sites; 0 if identical."""
    km = haversine_km(lat1, lon1, lat2, lon2)
    if km < 1e-6:
        return 0
    road = km * TORTUOSITY
    urban = min(road, URBAN_RADIUS_KM)
    minutes = urban / URBAN_SPEED_KMH * 60 + max(0.0, road - URBAN_RADIUS_KM) / HIGHWAY_SPEED_KMH * 60
    return max(MIN_TRANSIT_MINUTES, int(math.ceil(minutes)))


# --------------------------------------------------------------------------- time helpers
def to_min(hhmm: Optional[str]) -> Optional[int]:
    if not hhmm or not re.fullmatch(r"\d{2}:\d{2}", hhmm):
        return None
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def fmt(minutes: int) -> str:
    minutes = max(0, min(minutes, 23 * 60 + 59))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def is_closed_row(h: OpeningHourSchema) -> bool:
    return h.opening_hour_raw.strip().lower() == "closed" or h.open_time_24h is None or h.close_time_24h is None


def hours_for_day(a: AttractionDetailResponse, weekday: Optional[str]) -> Optional[OpeningHourSchema]:
    """The opening-hours row that applies (None = closed / no usable hours that day)."""
    rows = [h for h in a.opening_hours if not is_closed_row(h)]
    if weekday:
        rows = [h for h in rows if weekday in h.open_days_list]
    if not rows:
        return None
    primary = [h for h in rows if h.is_primary_session]
    return (primary or rows)[0]


# --------------------------------------------------------------------------- cities
# Trip destination -> SQLite city values. Greater Cairo includes the Giza sites.
TRIP_CITIES: Dict[str, List[str]] = {
    "Cairo": ["Cairo", "Giza", "Giza / Memphis"],
    "Giza": ["Giza", "Giza / Memphis"],
    "Alexandria": ["Alexandria"],
    "Luxor": ["Luxor"],
    "Aswan": ["Aswan"],
    "South Sinai": ["South Sinai"],
    "Fayoum": ["Fayoum"],
    "Matrouh": ["Matrouh"],
    "Red Sea": ["Red Sea"],
}
CITY_LABEL_TO_TRIP = {"Memphis": "Giza", "Sinai": "South Sinai"}
CITY_AR = {"Cairo": "القاهرة الكبرى", "Giza": "الجيزة", "Alexandria": "الإسكندرية", "Luxor": "الأقصر",
           "Aswan": "أسوان", "South Sinai": "جنوب سيناء", "Fayoum": "الفيوم", "Matrouh": "مطروح",
           "Red Sea": "البحر الأحمر"}


def resolve_trip_city(text: Optional[str]) -> Optional[str]:
    """'luxor' / 'الأقصر' / 'Sharm' / 'South Sinai' -> canonical trip city, else None."""
    if not text:
        return None
    for key in TRIP_CITIES:
        if normalize(text) == normalize(key):
            return key
    label = extract_filters(text, [], []).city_label
    if label:
        return CITY_LABEL_TO_TRIP.get(label, label)
    return None


# --------------------------------------------------------------------------- interests
INTEREST_ALIASES: Dict[str, List[str]] = {
    "museum": [], "archaeolog": ["history", "historical", "ancient", "pharaonic", "pharaohs", "تاريخ", "تاريخي",
                                 "فرعوني", "فرعونية", "قديم", "قديمة"],
    "fort": [], "national park": ["nature", "diving", "snorkeling", "snorkelling", "reef", "reefs", "wildlife",
                                  "طبيعة", "غوص", "غطس", "شعاب"],
    "religious": ["spiritual", "christian", "islamic", "روحاني"], "oasis": ["desert", "صحراء"],
    "resort": ["relax by the sea", "sea", "بحر"], "library": [], "landmark": [],
}


def interest_stems(texts: Iterable[str]) -> List[str]:
    """Free-text interests ('history', 'museums', 'غوص') -> category stems used for scoring."""
    out: List[str] = []
    for t in texts:
        n = normalize(t)
        for stem, kws in CATEGORY_KEYWORDS.items():
            if stem in n or any(normalize(k) in n for k in kws + INTEREST_ALIASES.get(stem, [])):
                out.append(stem)
        if n in CATEGORY_KEYWORDS:
            out.append(n)
    return list(dict.fromkeys(out))


# --------------------------------------------------------------------------- preferences
@dataclass
class TripPreferences:
    city: str
    num_days: int = 2
    pace: str = "moderate"
    visitor_group: str = "foreigners"
    interests: List[str] = field(default_factory=list)
    language: Lang = "en"
    day_start_time: str = "09:00"
    day_start_overrides: Dict[int, str] = field(default_factory=dict)
    start_date: Optional[date] = None
    max_budget_egp_per_day: Optional[float] = None
    excluded_ids: Set[str] = field(default_factory=set)
    preferred_ids: Set[str] = field(default_factory=set)   # replan: keep these when possible

    def start_for(self, day: int) -> str:
        return self.day_start_overrides.get(day, self.day_start_time)

    def weekday_for(self, day: int) -> Optional[str]:
        return WEEKDAYS[(self.start_date + timedelta(days=day - 1)).weekday()] if self.start_date else None

    def date_for(self, day: int) -> Optional[date]:
        return self.start_date + timedelta(days=day - 1) if self.start_date else None


# --------------------------------------------------------------------------- candidates
@dataclass
class Candidate:
    a: AttractionDetailResponse
    score: float
    price_egp: Optional[float]
    reasons: List[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return self.a.attraction_id


def ticket_for_group(a: AttractionDetailResponse, group: str) -> Tuple[Optional[float], str]:
    if not a.ticket_prices:
        return None, "not specified"
    t = a.ticket_prices[0]
    if group == "locals":
        return t.price_locals_egp, t.price_for_locals_raw
    return t.price_foreigners_egp, t.price_for_foreigners_raw


def load_candidates(db: Session, prefs: TripPreferences) -> Tuple[List[Candidate], List[str]]:
    """Open, non-excluded verified attractions in the trip city, scored. Returns (candidates, notes)."""
    cities = TRIP_CITIES.get(prefs.city, [prefs.city])
    ids = db.exec(
        select(Attraction.attraction_id)
        .where(col(Attraction.city).in_(cities))
        .where(Attraction.is_open == True)  # noqa: E712  (SQL expression)
    ).all()
    details = load_details(db, [i for i in ids if i not in prefs.excluded_ids])
    stems = interest_stems(prefs.interests)
    notes: List[str] = []
    out: List[Candidate] = []
    for a in details:
        price, _ = ticket_for_group(a, prefs.visitor_group)
        if prefs.max_budget_egp_per_day and price is not None and price > prefs.max_budget_egp_per_day:
            notes.append(a.attraction_id)
            continue
        score, reasons = 1.0, []
        matched = [s for s in stems if s in a.category.lower()]
        if matched:
            score += 3.0
            reasons.append("interest")
        if a.attraction_id in FLAGSHIP_IDS:
            score += 1.5
            reasons.append("flagship")
        if a.attraction_id in prefs.preferred_ids:
            score += 5.0
        if a.visit_duration_minutes >= FULL_DAY_SITE_MINUTES and not matched:
            score -= 0.5
        out.append(Candidate(a, score, price, reasons))
    out.sort(key=lambda c: (-c.score, c.id))
    return out, notes


# --------------------------------------------------------------------------- clustering
def cluster_by_day(cands: List[Candidate], num_days: int, per_day: int) -> List[List[Candidate]]:
    """Greedy spatial clustering: farthest-point seeds, then assign by score to the nearest
    seed with capacity. Keeps each day's stops geographically close."""
    pool = cands[: num_days * per_day]
    if not pool:
        return [[] for _ in range(num_days)]
    seeds = [pool[0]]
    while len(seeds) < min(num_days, len(pool)):
        far = max((c for c in pool if c not in seeds),
                  key=lambda c: min(haversine_km(c.a.latitude, c.a.longitude, s.a.latitude, s.a.longitude) for s in seeds))
        seeds.append(far)
    days: List[List[Candidate]] = [[s] for s in seeds] + [[] for _ in range(num_days - len(seeds))]
    for c in pool:
        if c in seeds:
            continue
        options = sorted(range(len(seeds)),
                         key=lambda d: haversine_km(c.a.latitude, c.a.longitude, seeds[d].a.latitude, seeds[d].a.longitude))
        for d in options:
            if len(days[d]) < per_day:
                days[d].append(c)
                break
    # Busiest cluster first so day 1 gets the strongest set.
    days.sort(key=lambda d: -sum(c.score for c in d))
    return days


# --------------------------------------------------------------------------- day scheduler
@dataclass
class Placement:
    c: Candidate
    start: int
    end: int
    transit: int
    duration: int
    shortened: bool
    hours: OpeningHourSchema
    lunch_before: Optional[Tuple[int, int]] = None


@dataclass
class DayPlan:
    day: int
    start_time: str
    placements: List[Placement] = field(default_factory=list)

    @property
    def active_minutes(self) -> int:
        return sum(p.duration + p.transit for p in self.placements)


def _try_place(c: Candidate, clock: int, prev: Optional[Placement], active: int, spent: float,
               lunch_due: bool, rule: PaceRule, prefs: TripPreferences, weekday: Optional[str]) -> Optional[Placement]:
    hours = hours_for_day(c.a, weekday)
    if hours is None:
        return None
    open_m, close_m, last_m = to_min(hours.open_time_24h), to_min(hours.close_time_24h), to_min(hours.last_entry_24h)
    if open_m is None or close_m is None:
        return None
    transit = 0 if prev is None else calculate_transit_minutes(
        prev.c.a.latitude, prev.c.a.longitude, c.a.latitude, c.a.longitude)
    lunch: Optional[Tuple[int, int]] = None
    earliest = clock
    if lunch_due:
        lunch = (clock, clock + rule.lunch_minutes)
        earliest += rule.lunch_minutes
    start = max(earliest + transit, open_m)
    if last_m is not None and start > last_m:
        return None
    if start >= close_m:
        return None
    full_day = c.a.visit_duration_minutes >= FULL_DAY_SITE_MINUTES
    duration = c.a.visit_duration_minutes
    budget_left = rule.max_active_minutes - active - transit
    if full_day:
        duration = min(duration, close_m - start, budget_left)
        if duration < MIN_TRIMMED_VISIT:
            return None
    elif start + duration > close_m or duration > budget_left:
        return None
    if prefs.max_budget_egp_per_day and c.price_egp and spent + c.price_egp > prefs.max_budget_egp_per_day:
        return None
    return Placement(c, start, start + duration, transit, duration,
                     duration < c.a.visit_duration_minutes, hours, lunch)


def _greedy_day(day: int, prefs: TripPreferences, priority: List[Candidate], fill: List[Candidate],
                first: Optional[Candidate]) -> Tuple[DayPlan, List[Candidate]]:
    """One greedy pass. `first` forces the opening stop; afterwards: nearest feasible priority
    stop (earliest start, then shortest transfer), then top-up from `fill` by score."""
    rule = PACE_RULES[prefs.pace]
    weekday = prefs.weekday_for(day)
    plan = DayPlan(day, prefs.start_for(day))
    clock = to_min(plan.start_time) or 9 * 60
    lunch_done = rule.lunch_minutes == 0 or clock >= 13 * 60
    spent = 0.0
    remaining, fill_left = list(priority), [c for c in fill if c not in priority]
    prev: Optional[Placement] = None
    while len(plan.placements) < rule.max_stops:
        lunch_due = not lunch_done and prev is not None and clock >= MIDDAY
        best: Optional[Placement] = None
        if prev is None and first is not None:
            best = _try_place(first, clock, None, 0, 0.0, False, rule, prefs, weekday)
            if best is None:
                break
        else:
            for pool in (remaining, fill_left):
                options = [p for p in (_try_place(c, clock, prev, plan.active_minutes, spent, lunch_due, rule, prefs, weekday)
                                       for c in pool) if p]
                if not options:
                    continue
                if prev is None:       # no forced start: earliest-closing (morning-restricted) site first
                    best = min(options, key=lambda p: (to_min(p.hours.close_time_24h), -p.c.score, p.c.id))
                elif pool is remaining:  # nearest neighbour among planned stops
                    best = min(options, key=lambda p: (p.start, p.transit, -p.c.score, p.c.id))
                else:                  # top-up: best score, then closest
                    best = min(options, key=lambda p: (-p.c.score, p.transit, p.c.id))
                break
        if best is None:
            break
        if best.lunch_before:
            lunch_done = True
        plan.placements.append(best)
        spent += best.c.price_egp or 0.0
        clock = best.end
        prev = best
        if best.c in remaining:
            remaining.remove(best.c)
        elif best.c in fill_left:
            fill_left.remove(best.c)
    return plan, remaining


def _idle_minutes(plan: DayPlan) -> int:
    idle, clock = 0, to_min(plan.start_time) or 0
    for p in plan.placements:
        lunch = (p.lunch_before[1] - p.lunch_before[0]) if p.lunch_before else 0
        idle += max(0, p.start - clock - p.transit - lunch)
        clock = p.end
    return idle


def schedule_day(day: int, prefs: TripPreferences, priority: List[Candidate],
                 fill: List[Candidate]) -> Tuple[DayPlan, List[Candidate]]:
    """Deterministic day scheduler. Runs the greedy pass once per feasible opening stop (plus the
    default earliest-closing start) and keeps the best day: highest total score, then most
    priority stops placed, then most sightseeing minutes, then least idle waiting.
    (Replans protect existing stops via TripPreferences.preferred_ids, a large score bonus.)
    Returns the plan and the priority candidates that could not be placed."""
    runs = [_greedy_day(day, prefs, priority, fill, None)]
    for c in list(priority) + [f for f in fill if f not in priority]:
        runs.append(_greedy_day(day, prefs, priority, fill, c))
    pset = {c.id for c in priority}

    def key(run):
        plan, _ = run
        ids = [p.c.id for p in plan.placements]
        return (round(sum(p.c.score for p in plan.placements), 3), sum(i in pset for i in ids),
                sum(p.duration for p in plan.placements), -_idle_minutes(plan), [-ord(ch) for ch in "".join(ids)])

    best_plan, _ = max(runs, key=key)
    placed = {p.c.id for p in best_plan.placements}
    return best_plan, [c for c in priority if c.id not in placed]


# --------------------------------------------------------------------------- localized text
DAY_AR = {"Mon": "الاثنين", "Tue": "الثلاثاء", "Wed": "الأربعاء", "Thu": "الخميس", "Fri": "الجمعة",
          "Sat": "السبت", "Sun": "الأحد"}


def _hours_text(h: OpeningHourSchema, lang: Lang) -> str:
    if lang == "en":
        s = f"{h.opening_days_raw}, {h.opening_hour_raw} – {h.closing_hour_raw}"
        if h.last_entry_24h:
            s += f" (last entry {h.last_entry_hour_raw})"
        return s
    days = "يوميًا" if len(h.open_days_list) == 7 else "، ".join(DAY_AR[d] for d in h.open_days_list) or "الأيام غير محددة"
    s = f"{days}: {h.open_time_24h}–{h.close_time_24h}"
    if h.last_entry_24h:
        s += f" (آخر دخول {h.last_entry_24h})"
    return s


def _price_text(c: Candidate, group: str, lang: Lang) -> str:
    value, raw = ticket_for_group(c.a, group)
    if lang == "en":
        who = "Egyptian residents" if group == "locals" else "Foreign visitors"
        return f"{who}: {raw}"
    who = "للمصريين" if group == "locals" else "للأجانب"
    if value is None:
        return f"{who}: {raw}"
    if value == 0:
        return f"{who}: مجانًا"
    amount = f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"
    return f"{who}: {amount} جنيه"


def _reason(p: Placement, prev: Optional[Placement], prefs: TripPreferences, lang: Lang) -> str:
    c, h = p.c, p.hours
    parts_en, parts_ar = [], []
    if "interest" in c.reasons:
        parts_en.append(f"matches your interests ({c.a.category})")
        parts_ar.append(f"يتوافق مع اهتماماتك ({c.a.category})")
    if "flagship" in c.reasons:
        parts_en.append("one of the city's must-see sites")
        parts_ar.append("من أبرز معالم المدينة")
    if prev is None:
        parts_en.append(f"first stop because it opens {h.open_time_24h} and closes {h.close_time_24h}")
        parts_ar.append(f"المحطة الأولى لأنه يفتح {h.open_time_24h} ويغلق {h.close_time_24h}")
    else:
        parts_en.append(f"{p.transit} min from {prev.c.a.name_en}")
        parts_ar.append(f"على بعد {p.transit} دقيقة من {prev.c.a.name_ar}")
    if p.shortened:
        parts_en.append(f"visit trimmed to {p.duration} min to fit the opening window / {prefs.pace} pace")
        parts_ar.append(f"تم تقليص الزيارة إلى {p.duration} دقيقة لتناسب مواعيد الفتح ووتيرة الرحلة")
    return ("; ".join(parts_en).capitalize() + ".") if lang == "en" else ("؛ ".join(parts_ar) + ".")


_TIME_OR_MONEY = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s?(?:am|pm)\b|EGP|\$|جنيه|صباح|مساء", re.IGNORECASE)


@lru_cache(maxsize=256)
def visitor_tip(attraction_id: str, lang: Lang) -> Optional[str]:
    """First sentence of the verified 'Visitor guidance' section that does NOT restate hours or
    prices (those always come from SQLite, so narrative text can never contradict the schedule)."""
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchValue

        from app.core.config import get_settings
        from app.services import vector_store

        with vector_store.search_lock:
            points, _ = vector_store.get_qdrant_client().scroll(
                get_settings().verified_collection, limit=1, with_payload=["text"],
                scroll_filter=Filter(must=[
                    FieldCondition(key="attraction_id", match=MatchValue(value=attraction_id)),
                    FieldCondition(key="language", match=MatchValue(value=lang)),
                    FieldCondition(key="chunk_type", match=MatchValue(value="visitor_guidance_and_access")),
                ]))
    except Exception:
        return None
    if not points:
        return None
    text = (points[0].payload or {}).get("text", "")
    m = re.search(r"\*\*(?:Visitor guidance|إرشادات الزوار)\*\*\s*\n(.+?)(?:\n\s*\n|\Z)", text, re.S)
    if not m:
        return None
    for sentence in re.split(r"(?<=[.!؟?])\s+", m.group(1).strip()):
        if 20 <= len(sentence) <= 260 and not _TIME_OR_MONEY.search(sentence):
            return sentence.strip()
    return None


def _assumptions(prefs: TripPreferences, cands: List[Candidate], budget_excluded: List[str], lang: Lang) -> List[str]:
    en, ar = [], []
    en.append("Ticket prices are shown for " + ("Egyptian residents." if prefs.visitor_group == "locals" else "foreign visitors."))
    ar.append("أسعار التذاكر معروضة " + ("للمصريين." if prefs.visitor_group == "locals" else "للزوار الأجانب."))
    en.append(f"Each day starts at {prefs.day_start_time} unless changed; travel times are road estimates "
              f"(straight-line distance x {TORTUOSITY}, {URBAN_SPEED_KMH:.0f} km/h in town).")
    ar.append(f"يبدأ كل يوم الساعة {prefs.day_start_time} ما لم يُطلب غير ذلك؛ أوقات التنقل تقديرية "
              f"(المسافة المباشرة × {TORTUOSITY} بسرعة {URBAN_SPEED_KMH:.0f} كم/س داخل المدينة).")
    if prefs.city == "Cairo":
        en.append("Greater Cairo includes the Giza plateau, Saqqara and Dahshur.")
        ar.append("تشمل القاهرة الكبرى هضبة الجيزة وسقارة ودهشور.")
    if not prefs.start_date:
        limited = [c for c in cands if (h := hours_for_day(c.a, None)) and len(h.open_days_list) < 7]
        if limited:
            en.append("No travel dates given, so open days were not checked. Sites with limited days: "
                      + "; ".join(f"{c.a.name_en} ({hours_for_day(c.a, None).opening_days_raw})" for c in limited) + ".")
            ar.append("لم تُحدد تواريخ السفر، لذا لم يتم التحقق من أيام العمل. معالم تعمل أيامًا محددة: "
                      + "؛ ".join(f"{c.a.name_ar} ({_hours_text(hours_for_day(c.a, None), 'ar')})" for c in limited) + ".")
    if budget_excluded:
        en.append(f"Excluded as over your daily budget of EGP {prefs.max_budget_egp_per_day:,.0f}: {', '.join(budget_excluded)}.")
        ar.append(f"تم استبعاد معالم تتجاوز ميزانيتك اليومية ({prefs.max_budget_egp_per_day:,.0f} جنيه): {', '.join(budget_excluded)}.")
    if prefs.excluded_ids:
        en.append(f"Skipped at your request or reported closed: {', '.join(sorted(prefs.excluded_ids))}.")
        ar.append(f"تم تخطي هذه المعالم بناءً على طلبك أو لإغلاقها: {', '.join(sorted(prefs.excluded_ids))}.")
    return en if lang == "en" else ar


def _freshness_note(details: Iterable[AttractionDetailResponse], lang: Lang) -> List[str]:
    """Assumption line for scheduled stops whose verified hours/prices may be outdated."""
    flagged = [a for a in details if a.data_freshness != "fresh"]
    if not flagged:
        return []
    if lang == "en":
        names = "; ".join(f"{a.name_en} (verified {a.last_verified_at or 'date unknown'})" for a in flagged)
        return [f"Possibly outdated data — please confirm hours and prices on site for: {names}."]
    names = "؛ ".join(f"{a.name_ar} (آخر تحقق {a.last_verified_at or 'غير معروف'})" for a in flagged)
    return [f"قد تكون البيانات قديمة — يُرجى التأكد من المواعيد والأسعار في الموقع لكل من: {names}."]


def _overflow_text(c: Candidate, lang: Lang) -> str:
    h = hours_for_day(c.a, None)
    window = f"{h.open_time_24h}–{h.close_time_24h}" if h else "—"
    if lang == "en":
        return f"{c.a.name_en} ({c.a.visit_duration_minutes} min, open {window}) — didn't fit the chosen days/pace."
    return f"{c.a.name_ar} ({c.a.visit_duration_minutes} دقيقة، يفتح {window}) — لم يتسع له الجدول بهذه الوتيرة."


def _day_title(plan: DayPlan, city: str, lang: Lang) -> str:
    names = [p.c.a.name_en if lang == "en" else p.c.a.name_ar for p in plan.placements]
    if not names:
        return f"Day {plan.day}: free day" if lang == "en" else f"اليوم {plan.day}: يوم حر"
    joined = " & ".join(names[:2]) if lang == "en" else " و".join(names[:2])
    more = (f" +{len(names) - 2}" if len(names) > 2 else "")
    return f"Day {plan.day}: {joined}{more}" if lang == "en" else f"اليوم {plan.day}: {joined}{more}"


def build_day(plan: DayPlan, prefs: TripPreferences) -> DayItinerary:
    lang = prefs.language
    stops: List[ScheduledStop] = []
    breaks: List[str] = []
    prev: Optional[Placement] = None
    for i, p in enumerate(plan.placements, 1):
        if p.lunch_before:
            label = "lunch/rest" if lang == "en" else "استراحة غداء"
            breaks.append(f"{fmt(p.lunch_before[0])}-{fmt(p.lunch_before[1])} {label}")
        h = p.hours
        stops.append(ScheduledStop(
            stop_order=i, attraction_id=p.c.id, name_en=p.c.a.name_en, name_ar=p.c.a.name_ar,
            category=p.c.a.category, latitude=p.c.a.latitude, longitude=p.c.a.longitude,
            start_time=fmt(p.start), end_time=fmt(p.end), visit_duration_minutes=p.duration,
            transit_from_prev_minutes=p.transit,
            applicable_opening_hours=_hours_text(h, lang),
            applicable_ticket_price=_price_text(p.c, prefs.visitor_group, lang),
            selection_reason=_reason(p, prev, prefs, lang),
            visitor_tip=visitor_tip(p.c.id, lang),
            source_url=h.source_url or p.c.a.official_url,
            last_verified_at=h.last_verified_at,
            shortened_visit=p.shortened,
        ))
        prev = p
    note = None
    if not stops:
        note = ("No verified site fits this day's start time, opening hours and pace."
                if lang == "en" else "لا يوجد معلم مُتحقق منه يناسب وقت البداية ومواعيد الفتح والوتيرة في هذا اليوم.")
    city = prefs.city if lang == "en" else CITY_AR.get(prefs.city, prefs.city)
    return DayItinerary(day_number=plan.day, day_title=_day_title(plan, city, lang), city_or_zone=city,
                        total_active_minutes=plan.active_minutes, stops=stops, unscheduled_notes=note,
                        day_start_time=plan.start_time, date=prefs.date_for(plan.day), break_windows=breaks)


# --------------------------------------------------------------------------- generate
def generate_itinerary(db: Session, prefs: TripPreferences, itinerary_id: Optional[str] = None) -> ItineraryResponse:
    rule = PACE_RULES[prefs.pace]
    cands, budget_excluded = load_candidates(db, prefs)
    clusters = cluster_by_day(cands, prefs.num_days, rule.max_stops)
    used: Set[str] = set()
    spill: List[Candidate] = []
    plans: List[DayPlan] = []
    for day in range(1, prefs.num_days + 1):
        own = [c for c in clusters[day - 1] if c.id not in used]
        fill = [c for c in spill if c.id not in used]
        plan, unplaced = schedule_day(day, prefs, own, fill)
        used |= {p.c.id for p in plan.placements}
        spill = [c for c in spill + unplaced if c.id not in used]
        plans.append(plan)
    # Fill any spare capacity with remaining candidates, day by day (still deterministic).
    leftovers = [c for c in cands if c.id not in used]
    for i, plan in enumerate(plans):
        if not leftovers or len(plan.placements) >= rule.max_stops:
            continue
        keep = [p.c for p in plan.placements]
        new_plan, _ = schedule_day(plan.day, prefs, keep, leftovers)
        if {p.c.id for p in plan.placements} <= {p.c.id for p in new_plan.placements}:
            plans[i] = new_plan
            used |= {p.c.id for p in new_plan.placements}
            leftovers = [c for c in leftovers if c.id not in used]
    overflow = [c for c in cands if c.id not in used]
    return ItineraryResponse(
        itinerary_id=itinerary_id or f"itn_{uuid.uuid4().hex[:12]}",
        destination_city=prefs.city if prefs.language == "en" else CITY_AR.get(prefs.city, prefs.city),
        language=prefs.language, pace=prefs.pace, visitor_group=prefs.visitor_group,
        assumptions_made=_assumptions(prefs, cands, budget_excluded, prefs.language)
        + _freshness_note([pl.c.a for p in plans for pl in p.placements], prefs.language),
        days=[build_day(p, prefs) for p in plans],
        overflow_suggestions=[_overflow_text(c, prefs.language) for c in overflow],
        interests=list(prefs.interests), start_date=prefs.start_date,
        max_budget_egp_per_day=prefs.max_budget_egp_per_day,
    )


# --------------------------------------------------------------------------- replan
def prefs_from_itinerary(itin: ItineraryResponse, **overrides) -> TripPreferences:
    city = resolve_trip_city(itin.destination_city) or itin.destination_city
    p = TripPreferences(
        city=city, num_days=len(itin.days), pace=itin.pace, visitor_group=itin.visitor_group,
        interests=list(itin.interests), language=itin.language,
        day_start_time=itin.days[0].day_start_time if itin.days else "09:00",
        day_start_overrides={d.day_number: d.day_start_time for d in itin.days},
        start_date=itin.start_date, max_budget_egp_per_day=itin.max_budget_egp_per_day,
    )
    return replace(p, **overrides)


def _stop_ids(itin: ItineraryResponse) -> List[str]:
    return [s.attraction_id for d in itin.days for s in d.stops]


def _names(db: Session, ids: Iterable[str], lang: Lang) -> str:
    details = {a.attraction_id: a for a in load_details(db, list(ids))}
    names = [(details[i].name_en if lang == "en" else details[i].name_ar) if i in details else i for i in ids]
    return ", ".join(names) if lang == "en" else "، ".join(names)


def replan_itinerary(
    db: Session,
    itin: ItineraryResponse,
    closed_attraction_ids: Sequence[str] = (),
    new_day_start_time: Optional[str] = None,
    target_day: Optional[int] = None,
    pace: Optional[str] = None,
    num_days: Optional[int] = None,
    visitor_group: Optional[str] = None,
    language: Optional[Lang] = None,
    excluded_ids: Sequence[str] = (),
) -> Tuple[ItineraryResponse, str]:
    """Return (new itinerary, localized explanation). Unaffected days are kept as they were."""
    lang: Lang = language or itin.language
    current_ids = _stop_ids(itin)
    closed_now = {a.attraction_id for a in load_details(db, current_ids) if not a.is_open}
    closed = {i.upper() for i in closed_attraction_ids} | closed_now
    excluded = closed | {i.upper() for i in excluded_ids}
    prefs = prefs_from_itinerary(
        itin, language=lang, excluded_ids=excluded,
        visitor_group=visitor_group or itin.visitor_group, pace=pace or itin.pace,
        num_days=num_days or len(itin.days),
    )
    lines_en: List[str] = []
    lines_ar: List[str] = []

    # Structural changes -> rebuild, but prefer keeping the stops the traveler already has.
    if (pace and pace != itin.pace) or (num_days and num_days != len(itin.days)):
        prefs.preferred_ids = set(current_ids) - excluded
        if new_day_start_time:
            prefs.day_start_overrides[target_day or 1] = new_day_start_time
        prefs.day_start_overrides = {d: t for d, t in prefs.day_start_overrides.items() if d <= prefs.num_days}
        new = generate_itinerary(db, prefs, itin.itinerary_id)
        new_ids = _stop_ids(new)
        if pace and pace != itin.pace:
            lines_en.append(f"Pace changed from {itin.pace} to {pace}; the trip was rebuilt with the new daily limits.")
            lines_ar.append(f"تم تغيير الوتيرة من {itin.pace} إلى {pace} وإعادة بناء الرحلة وفق الحدود اليومية الجديدة.")
        if num_days and num_days != len(itin.days):
            lines_en.append(f"Trip length changed from {len(itin.days)} to {num_days} days.")
            lines_ar.append(f"تم تغيير مدة الرحلة من {len(itin.days)} إلى {num_days} أيام.")
        kept = [i for i in current_ids if i in new_ids]
        dropped = [i for i in current_ids if i not in new_ids]
        added = [i for i in new_ids if i not in current_ids]
        lines_en.append(f"Kept {len(kept)} of {len(current_ids)} stops.")
        lines_ar.append(f"تم الإبقاء على {len(kept)} من {len(current_ids)} محطات.")
        if dropped:
            lines_en.append(f"Removed: {_names(db, dropped, 'en')}.")
            lines_ar.append(f"تمت إزالة: {_names(db, dropped, 'ar')}.")
        if added:
            lines_en.append(f"Added: {_names(db, added, 'en')}.")
            lines_ar.append(f"تمت إضافة: {_names(db, added, 'ar')}.")
    else:
        # Targeted repair: only days with a closed stop or a new start time are rescheduled,
        # and the traveler's existing stops are strongly preferred over new ones.
        if new_day_start_time:
            prefs.day_start_overrides[target_day or 1] = new_day_start_time
        prefs.preferred_ids = set(current_ids) - excluded
        cands, _ = load_candidates(db, prefs)
        by_id = {c.id: c for c in cands}
        used = {i for i in current_ids if i not in excluded}
        new_days: List[DayItinerary] = []
        for d in itin.days:
            day_ids = [s.attraction_id for s in d.stops]
            hit = [i for i in day_ids if i in excluded]
            retime = new_day_start_time and (target_day or 1) == d.day_number and new_day_start_time != d.day_start_time
            if not hit and not retime and lang == itin.language and prefs.visitor_group == itin.visitor_group:
                new_days.append(d)
                continue
            keep = [by_id[i] for i in day_ids if i in by_id]
            fill = [c for c in cands if c.id not in used]
            plan, _ = schedule_day(d.day_number, prefs, keep, fill if (hit or retime) else [])
            placed = [p.c.id for p in plan.placements]
            used = (used - set(day_ids)) | set(placed)
            new_days.append(build_day(plan, prefs))
            n = d.day_number
            for i in hit:
                a = load_details(db, [i])
                reason = (a[0].closure_reason if a and a[0].closure_reason else None)
                name_en = a[0].name_en if a else i
                name_ar = a[0].name_ar if a else i
                lines_en.append(f"Day {n}: removed {name_en} (closed{': ' + reason if reason else ''}).")
                lines_ar.append(f"اليوم {n}: تمت إزالة {name_ar} (مغلق{': ' + reason if reason else ''}).")
            if retime:
                lines_en.append(f"Day {n}: start moved from {d.day_start_time} to {new_day_start_time}; times recalculated.")
                lines_ar.append(f"اليوم {n}: تم تغيير وقت البداية من {d.day_start_time} إلى {new_day_start_time} وإعادة حساب المواعيد.")
            dropped = [i for i in day_ids if i not in placed and i not in excluded]
            added = [i for i in placed if i not in day_ids]
            if dropped:
                lines_en.append(f"Day {n}: {_names(db, dropped, 'en')} no longer fit(s) the new schedule (moved to suggestions).")
                lines_ar.append(f"اليوم {n}: {_names(db, dropped, 'ar')} لم يعد مناسبًا للجدول الجديد (نُقل إلى الاقتراحات).")
            if added:
                lines_en.append(f"Day {n}: added {_names(db, added, 'en')} as the best open alternative that fits.")
                lines_ar.append(f"اليوم {n}: تمت إضافة {_names(db, added, 'ar')} كأفضل بديل مفتوح يناسب الوقت.")
        if visitor_group and visitor_group != itin.visitor_group:
            lines_en.append("Ticket prices now shown for " + ("Egyptian residents." if visitor_group == "locals" else "foreign visitors."))
            lines_ar.append("أسعار التذاكر معروضة الآن " + ("للمصريين." if visitor_group == "locals" else "للزوار الأجانب."))
        overflow = [c for c in cands if c.id not in used]
        new = itin.model_copy(update={
            "days": new_days, "language": lang, "visitor_group": prefs.visitor_group,
            "destination_city": prefs.city if lang == "en" else CITY_AR.get(prefs.city, prefs.city),
            "overflow_suggestions": [_overflow_text(c, lang) for c in overflow],
            "assumptions_made": _assumptions(prefs, cands, [], lang) + _freshness_note(
                [by_id[s.attraction_id].a for d in new_days for s in d.stops if s.attraction_id in by_id], lang),
        })
    if not lines_en:
        lines_en.append("Nothing needed to change: every stop is still open and fits its time window.")
        lines_ar.append("لا حاجة لأي تغيير: جميع المحطات ما زالت مفتوحة وتناسب مواعيدها.")
    summary = " ".join(lines_en) if lang == "en" else " ".join(lines_ar)
    return new.model_copy(update={"replan_summary": summary}), summary
