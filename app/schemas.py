from datetime import date, datetime, time
from typing import Dict, List, Optional, Literal
from pydantic import BaseModel, Field, model_validator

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
    estimated_cost_egp: Optional[float] = None
    map_url: Optional[str] = None
    completed: bool = False
    completed_at: Optional[datetime] = None
    ticket_estimate_complete: bool = True
    missing_ticket_classes: List[str] = Field(default_factory=list)
    source_type: Literal["verified_catalog", "community"] = "verified_catalog"


class TravelerCounts(BaseModel):
    adults: int = Field(default=0, ge=0, le=20)
    children_under_6: int = Field(default=0, ge=0, le=20)
    children_6_12: int = Field(default=0, ge=0, le=20)
    students: int = Field(default=0, ge=0, le=20)
    seniors: int = Field(default=0, ge=0, le=20)

    @property
    def total(self) -> int:
        return self.adults + self.children_under_6 + self.children_6_12 + self.students + self.seniors

    @model_validator(mode="after")
    def validate_party_size(self):
        if not 1 <= self.total <= 20:
            raise ValueError("Traveler counts must include between 1 and 20 people.")
        return self


class TripCostInput(BaseModel):
    category: Literal["transport", "meals", "lodging"]
    amount_egp: float = Field(ge=0)
    source_url: Optional[str] = Field(default=None, max_length=500)
    note: Optional[str] = Field(default=None, max_length=200)


class BudgetLineItem(BaseModel):
    category: str
    amount_egp: float
    source_type: Literal["verified_catalog", "community_unverified", "traveler_input"]
    source_url: Optional[str] = None
    note: Optional[str] = None


class BudgetBreakdown(BaseModel):
    attraction_tickets_egp: Optional[float] = None
    transport_egp: Optional[float] = None
    meals_egp: Optional[float] = None
    lodging_egp: Optional[float] = None
    estimated_total_egp: Optional[float] = None
    total_complete: bool = False
    missing_categories: List[str] = Field(default_factory=list)
    line_items: List[BudgetLineItem] = Field(default_factory=list)

class IntercityLeg(BaseModel):
    from_city: str
    to_city: str
    transport_mode: Literal["road", "rail", "air", "traveler_selected"]
    travel_minutes: int
    total_travel_minutes: Optional[int] = None
    segment_number: int = 1
    segment_count: int = 1
    distance_km: float
    source_type: Literal["estimate", "provider"] = "estimate"
    provider: str
    retrieved_at: datetime
    note: str
    map_url: Optional[str] = None


class DayItinerary(BaseModel):
    day_number: int
    day_title: str
    city_or_zone: str
    total_active_minutes: int
    stops: List[ScheduledStop]
    unscheduled_notes: Optional[str] = None
    estimated_budget_egp: Optional[float] = None
    intercity_leg: Optional[IntercityLeg] = None

class ItineraryResponse(BaseModel):
    itinerary_id: str
    destination_city: str
    language: Literal["en", "ar"]
    pace: Literal["relaxed", "moderate", "packed"]
    start_date: date = Field(default_factory=date.today)
    start_time: time = time(9, 0)
    trip_days: int = Field(default=1, ge=1, le=14)
    visitor_group: Literal["locals", "foreigners"] = "foreigners"
    assumptions_made: List[str]
    days: List[DayItinerary]
    overflow_suggestions: List[str] = []
    estimated_budget_egp: Optional[float] = None
    budget_estimate_complete: bool = False
    budget_breakdown: BudgetBreakdown = Field(default_factory=BudgetBreakdown)
    budget_limit_egp: Optional[float] = None
    traveler_counts: TravelerCounts = Field(default_factory=lambda: TravelerCounts(adults=1))
    trip_costs: List[TripCostInput] = Field(default_factory=list)
    completed_attraction_ids: List[str] = Field(default_factory=list)
    completed_stops: List[ScheduledStop] = Field(default_factory=list)
    route_method: str = "straight-line distance estimate"
    city_sequence: List[str] = Field(default_factory=list)
    intercity_transport_mode: Literal["road", "rail", "air", "traveler_selected"] = "road"
    traveler_selected_minutes: Optional[int] = None
    intercity_legs: List[IntercityLeg] = Field(default_factory=list)
    includes_multiple_cities: bool = False
    include_all_cities: bool = False
    generated_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())


class ItineraryGenerateRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    destination_city: str = Field(min_length=1, max_length=80)
    trip_days: int = Field(default=1, ge=1, le=14)
    start_date: date = Field(default_factory=date.today)
    start_time: time = time(9, 0)
    pace: Literal["relaxed", "moderate", "packed"] = "moderate"
    visitor_group: Literal["locals", "foreigners"] = "foreigners"
    language: Literal["en", "ar"] = "en"
    travelers: int = Field(default=1, ge=1, le=20)
    attraction_ids: List[str] = Field(default_factory=list, max_length=60)
    budget_limit_egp: Optional[float] = Field(default=None, ge=0)
    include_all_cities: bool = False
    intercity_transport_mode: Literal["road", "rail", "air", "traveler_selected"] = "road"
    traveler_selected_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    traveler_counts: Optional[TravelerCounts] = None
    trip_costs: List[TripCostInput] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def require_traveler_duration(self):
        if self.intercity_transport_mode == "traveler_selected" and self.traveler_selected_minutes is None:
            raise ValueError("traveler_selected_minutes is required for traveler-selected transport.")
        if self.traveler_counts is not None:
            self.travelers = self.traveler_counts.total
        categories = [cost.category for cost in self.trip_costs]
        if len(categories) != len(set(categories)):
            raise ValueError("Each optional trip-cost category may be supplied only once.")
        return self


class ItineraryReplanRequest(BaseModel):
    exclude_attraction_ids: List[str] = Field(default_factory=list, max_length=60)
    include_attraction_ids: List[str] = Field(default_factory=list, max_length=60)
    reason: Optional[str] = Field(default=None, max_length=300)
    replan_from_date: Optional[date] = None
    replan_from_time: Optional[time] = None
    current_latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    current_longitude: Optional[float] = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def validate_current_location(self):
        if (self.current_latitude is None) != (self.current_longitude is None):
            raise ValueError("Provide both current_latitude and current_longitude, or neither.")
        return self


class ItineraryProgressUpdate(BaseModel):
    completed_attraction_ids: List[str] = Field(default_factory=list, max_length=60)


class SavedTripPlaceResponse(BaseModel):
    session_id: str
    attraction_id: str
    added: bool = True
    created_at: datetime


# --- 3. CONVERSATIONAL & REPLANNING CONTRACTS (/api/v1/chat) ---

DataTier = Literal["verified", "unverified_fallback", "community", "none"]


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)
    preferred_language: Optional[Literal["en", "ar"]] = None


class TravelerProfileUpdate(BaseModel):
    preferred_language: Optional[Literal["en", "ar"]] = None
    destination: Optional[str] = Field(default=None, max_length=80)
    trip_days: Optional[int] = Field(default=None, ge=1, le=14)
    travelers: Optional[int] = Field(default=None, ge=1, le=20)
    interests: Optional[List[str]] = Field(default=None, max_length=12)
    pace: Optional[Literal["relaxed", "moderate", "packed"]] = None
    budget: Optional[Literal["low", "medium", "high"]] = None


class TravelerProfileResponse(BaseModel):
    preferred_language: Optional[Literal["en", "ar"]] = None
    destination: Optional[str] = None
    trip_days: Optional[int] = None
    travelers: Optional[int] = None
    interests: List[str] = Field(default_factory=list)
    pace: Optional[str] = None
    budget: Optional[str] = None


class ConversationMessageResponse(BaseModel):
    id: int
    role: Literal["user", "assistant", "tool"]
    content: str
    language: Optional[Literal["en", "ar"]] = None
    intent: Optional[str] = None
    data_tier: Optional[DataTier] = None
    tool_name: Optional[str] = None
    referenced_attractions: List[str] = Field(default_factory=list)
    referenced_places: List[Dict[str, str]] = Field(default_factory=list)
    tool_calls: List[str] = Field(default_factory=list)
    created_at: datetime


class ConversationStateResponse(BaseModel):
    session_id: str
    profile: Optional[TravelerProfileResponse] = None
    messages: List[ConversationMessageResponse] = Field(default_factory=list)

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
    intent: Literal["qa_factual", "plan_itinerary", "modify_itinerary", "clarification", "greeting"]
    assistant_message: str
    itinerary: Optional[ItineraryResponse] = None
    referenced_attractions: List[AttractionDetailResponse] = []
    referenced_places: List[Dict[str, str]] = Field(default_factory=list)
    data_tier_used: DataTier = "verified"
    supplementary_sources: List[UnverifiedSource] = []
    llm_provider: str = "deterministic"
    cache_hit: bool = False
    latency_ms: int
    tool_calls: List[str] = Field(default_factory=list)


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


class RestaurantSummary(BaseModel):
    osm_id: str
    name: str
    city: str
    category: Literal["restaurant", "cafe", "fast_food", "food_court"]
    cuisine: Optional[str] = None
    latitude: float
    longitude: float
    address: Optional[str] = None
    opening_hours: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    source_url: str
    fetched_at: datetime
    is_verified: Literal[False] = False


class RestaurantSearchResponse(BaseModel):
    city: str
    results: List[RestaurantSummary]
    fetched_at: datetime
    source_name: str = "OpenStreetMap contributors"
    attribution_url: str = "https://www.openstreetmap.org/copyright"
    attribution_text: str = "© OpenStreetMap contributors"


class CommunityPlaceSummary(BaseModel):
    place_id: str
    name: str
    name_ar: Optional[str] = None
    city: str
    category: Literal["restaurant", "cafe", "beach", "attraction", "historic_site"]
    cuisine: Optional[str] = None
    latitude: float
    longitude: float
    address: Optional[str] = None
    opening_hours: Optional[str] = None
    meals: List[str] = Field(default_factory=list)
    phone: Optional[str] = None
    website: Optional[str] = None
    source_url: str
    source_name: str = "OpenStreetMap contributors"
    source_license: str = "Open Database License (ODbL)"
    fetched_at: datetime
    is_verified: Literal[False] = False


class CommunityPlaceSearchResponse(BaseModel):
    city: str
    results: List[CommunityPlaceSummary]
    fetched_at: datetime
    stale: bool = False
    source_name: str = "OpenStreetMap contributors"
    attribution_url: str = "https://www.openstreetmap.org/copyright"
    attribution_text: str = "© OpenStreetMap contributors"
