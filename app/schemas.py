from datetime import date
from datetime import date as _Date  # field named `date` below would shadow the type
from typing import Dict, List, Optional, Literal
from pydantic import BaseModel, Field

# --- 1. ATTRACTION DATA CONTRACTS (/api/v1/attractions) ---

class OpeningHourSchema(BaseModel):
    area_or_session: str
    opening_days_raw: str
    opening_hour_raw: str
    closing_hour_raw: str
    last_entry_hour_raw: Optional[str] = None
    open_days_list: List[str]
    open_time_24h: Optional[str] = None
    close_time_24h: Optional[str] = None
    last_entry_24h: Optional[str] = None
    is_primary_session: bool = True
    notes: Optional[str] = None
    source_url: Optional[str] = None
    last_verified_at: Optional[date] = None

class TicketPriceSchema(BaseModel):
    ticket_type: str
    price_for_locals_raw: str
    price_for_foreigners_raw: str
    children_ticket_price_raw: Optional[str] = None
    free_entry_cases: Optional[str] = None
    price_locals_egp: Optional[float] = None
    price_foreigners_egp: Optional[float] = None
    price_children_egp: Optional[float] = None
    source_url: Optional[str] = None
    booking_url: Optional[str] = None
    last_verified_at: Optional[date] = None

class AttractionSummary(BaseModel):
    attraction_id: str
    name_en: str
    name_ar: str
    city: str
    category: str
    visit_duration_minutes: int
    latitude: float
    longitude: float
    is_open: bool = True
    closure_reason: Optional[str] = None

class AttractionStatusUpdate(BaseModel):
    is_open: bool
    closure_reason: Optional[str] = None

class AttractionDetailResponse(BaseModel):
    attraction_id: str
    name_en: str
    name_ar: str
    city: str
    category: str
    visit_duration_minutes: int
    latitude: float
    longitude: float
    official_url: Optional[str] = None
    is_open: bool = True
    closure_reason: Optional[str] = None
    opening_hours: List[OpeningHourSchema]
    ticket_prices: List[TicketPriceSchema]
    # Phase 5 freshness guardrail: oldest verification date behind the hours/prices above
    last_verified_at: Optional[date] = None
    data_freshness: Literal["fresh", "stale", "unknown"] = "unknown"
    freshness_age_days: Optional[int] = None


# --- 2. ITINERARY & SCHEDULING CONTRACTS (/api/v1/itineraries) ---

class ScheduledStop(BaseModel):
    stop_order: int
    attraction_id: str
    name_en: str
    name_ar: str
    category: str
    latitude: float
    longitude: float
    start_time: str = Field(description="24h format HH:MM, e.g., '09:00'")
    end_time: str = Field(description="24h format HH:MM, e.g., '11:30'")
    visit_duration_minutes: int
    transit_from_prev_minutes: int = 0
    applicable_opening_hours: str
    applicable_ticket_price: str
    selection_reason: str = Field(description="Grounded explanation in user's language")
    visitor_tip: Optional[str] = None
    source_url: Optional[str] = None
    last_verified_at: Optional[date] = None
    shortened_visit: bool = Field(False, description="Full-day site trimmed to fit its opening window / pace budget")

class DayItinerary(BaseModel):
    day_number: int
    day_title: str
    city_or_zone: str
    total_active_minutes: int
    stops: List[ScheduledStop]
    unscheduled_notes: Optional[str] = None
    day_start_time: str = "09:00"
    date: Optional[_Date] = None
    break_windows: List[str] = Field(default_factory=list, description="e.g. ['12:45-13:30 lunch/rest']")

Pace = Literal["relaxed", "moderate", "packed"]
VisitorGroup = Literal["locals", "foreigners"]

class ItineraryResponse(BaseModel):
    itinerary_id: str
    destination_city: str
    language: Literal["en", "ar"]
    pace: Pace
    visitor_group: VisitorGroup = "foreigners"
    assumptions_made: List[str]
    days: List[DayItinerary]
    overflow_suggestions: List[str] = []
    interests: List[str] = []
    start_date: Optional[date] = None
    max_budget_egp_per_day: Optional[float] = None
    replan_summary: Optional[str] = None


class ItineraryGenerateRequest(BaseModel):
    city: str = Field(min_length=2, description="e.g. 'Luxor', 'Cairo', 'الأقصر'")
    days: int = Field(2, ge=1, le=7)
    pace: Pace = "moderate"
    visitor_group: VisitorGroup = "foreigners"
    interests: List[str] = []
    language: Literal["en", "ar"] = "en"
    day_start_time: str = Field("09:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    start_date: Optional[date] = Field(None, description="Optional; enables day-of-week opening checks")
    max_budget_egp_per_day: Optional[float] = Field(None, gt=0)
    excluded_attraction_ids: List[str] = []
    session_id: Optional[str] = Field(None, description="If given, the plan is stored as this session's active itinerary")

class ItineraryReplanRequest(BaseModel):
    itinerary_id: Optional[str] = None
    session_id: Optional[str] = None
    current_itinerary: Optional[ItineraryResponse] = None
    closed_attraction_ids: List[str] = []
    new_day_start_time: Optional[str] = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    target_day: Optional[int] = Field(None, ge=1, description="Day for new_day_start_time (default: day 1)")
    pace: Optional[Pace] = None
    days: Optional[int] = Field(None, ge=1, le=7)
    visitor_group: Optional[VisitorGroup] = None
    language: Optional[Literal["en", "ar"]] = None

class ItineraryReplanResponse(BaseModel):
    itinerary: ItineraryResponse
    changes_explanation: str


# --- 3. CONVERSATIONAL & REPLANNING CONTRACTS (/api/v1/chat) ---

DataTier = Literal["verified", "unverified_fallback", "none"]


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)
    preferred_language: Optional[Literal["en", "ar"]] = None

class UnverifiedSource(BaseModel):
    """A Tier 2 (Wikidata) site used in an answer. Deliberately has NO hours/price fields."""
    wikidata_qid: Optional[str] = None
    name_en: Optional[str] = None
    name_ar: Optional[str] = None
    city: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    source_url: Optional[str] = None
    image_url: Optional[str] = None
    is_verified: Literal[False] = False

class ChatResponse(BaseModel):
    session_id: str
    detected_language: Literal["en", "ar"]
    intent: Literal["qa_factual", "plan_itinerary", "modify_itinerary", "clarification"]
    assistant_message: str
    itinerary: Optional[ItineraryResponse] = None
    referenced_attractions: List[AttractionDetailResponse] = []
    data_tier_used: DataTier = "verified"
    supplementary_sources: List[UnverifiedSource] = []
    llm_provider: str = "deterministic"
    cache_hit: bool = False
    latency_ms: int


# --- 4. ANALYTICS CONTRACTS (/api/v1/analytics) ---

class CityCount(BaseModel):
    city: str
    count: int

class AttractionCount(BaseModel):
    attraction_id: str
    name_en: Optional[str] = None
    name_ar: Optional[str] = None
    count: int

class AnalyticsSummaryResponse(BaseModel):
    total_queries: int
    cache_hit_rate_pct: float
    average_latency_ms: float
    language_distribution: Dict[str, int]
    tier_distribution: Dict[str, int]
    event_type_distribution: Dict[str, int]
    top_cities: List[CityCount]
    top_attractions: List[AttractionCount]
    # Phase 5 telemetry (defaults keep older clients/tests compatible)
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    current_rpm: int = 0
    peak_rpm: int = 0
    error_rate_pct: float = 0.0
    spike_status: Literal["normal", "elevated", "spike"] = "normal"
    spike_alert_rpm: int = 60

# --- 5. SESSION MEMORY CONTRACTS (/api/v1/itineraries/session) ---

class TravelerSession(BaseModel):
    """Per-session traveler preferences accumulated across chat turns."""
    session_id: str
    language: Literal["en", "ar"] = "en"
    destination_city: Optional[str] = None
    num_days: int = 2
    pace: Pace = "moderate"
    visitor_group: VisitorGroup = "foreigners"
    interests: List[str] = []
    max_budget_egp_per_day: Optional[float] = None
    day_start_time: str = "09:00"
    excluded_attraction_ids: List[str] = []
    active_itinerary: Optional[ItineraryResponse] = None
    awaiting_destination: bool = Field(False, description="A plan was requested; waiting for the city")
    conversation_history: List[Dict[str, str]] = Field(default_factory=list, description="Last 6 turns")

class SessionStateResponse(BaseModel):
    session_id: str
    preferences: TravelerSession
    active_itinerary: Optional[ItineraryResponse] = None
