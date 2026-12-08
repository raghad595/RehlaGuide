from datetime import date, datetime, timezone
from typing import Any, Optional, List, Dict
from sqlmodel import SQLModel, Field, Relationship, Column, JSON

class Attraction(SQLModel, table=True):
    __tablename__ = "attractions"

    attraction_id: str = Field(primary_key=True, index=True)  # From CSV Table 1
    name_en: str = Field(index=True)
    name_ar: str = Field(index=True)
    city: str = Field(index=True)                             # Used for region filtering
    category: str = Field(index=True)                         # e.g., religious, nature, ancient_history
    visit_duration_minutes: int
    latitude: float
    longitude: float
    official_url: Optional[str] = None

    # Added operational state columns for Pillar 1 Dynamic Replanning
    is_open: bool = Field(default=True, index=True)
    closure_reason: Optional[str] = None

    # 1-to-Many Relationships
    opening_hours: List["OpeningHour"] = Relationship(back_populates="attraction")
    ticket_prices: List["TicketPrice"] = Relationship(back_populates="attraction")


class AttractionPhoto(SQLModel, table=True):
    """One sourced cover image per verified attraction."""
    __tablename__ = "attraction_photos"

    attraction_id: str = Field(primary_key=True, foreign_key="attractions.attraction_id")
    image_url: str
    source_page_url: str
    author: Optional[str] = None
    license_name: Optional[str] = None
    license_url: Optional[str] = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)


class CommunityPlace(SQLModel, table=True):
    """Refreshable OpenStreetMap place record; community-sourced, not operationally verified."""
    __tablename__ = "community_places"

    place_id: str = Field(primary_key=True, index=True)  # OSM type/id, e.g. node/123
    name: str = Field(index=True)
    name_ar: Optional[str] = None
    city: str = Field(index=True)
    category: str = Field(index=True)  # restaurant, cafe, beach, attraction, historic_site
    latitude: float
    longitude: float
    cuisine: Optional[str] = None
    opening_hours: Optional[str] = None
    meals: List[str] = Field(default=[], sa_column=Column(JSON))
    address: Optional[str] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    source_url: str
    source_name: str = "OpenStreetMap"
    source_license: str = "Open Database License (ODbL)"
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)


class SavedCommunityTripPlace(SQLModel, table=True):
    """Community places saved to a traveler's trip without treating them as verified attractions."""
    __tablename__ = "saved_community_trip_places"

    session_id: str = Field(foreign_key="conversation_sessions.session_id", primary_key=True)
    place_id: str = Field(foreign_key="community_places.place_id", primary_key=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)


class OpeningHour(SQLModel, table=True):
    __tablename__ = "opening_hours"

    id: Optional[int] = Field(default=None, primary_key=True) # From CSV Table 2
    attraction_id: str = Field(foreign_key="attractions.attraction_id", index=True)
    area_or_session: str = Field(default="Main Site")         # From 'Area/Session'
    
    # Raw human-readable strings from CSV (for grounded LLM display)
    opening_days_raw: str                                     # From 'Opening_Days'
    opening_hour_raw: str                                     # From 'Opening_Hour'
    closing_hour_raw: str                                     # From 'Closing_Hour'
    last_entry_hour_raw: Optional[str] = None                 # From 'Last_Entry_Hour'
    
    # Normalized machine-readable fields (for Phase 3 Deterministic Scheduler)
    open_days_list: List[str] = Field(default=[], sa_column=Column(JSON)) # e.g. ["Mon","Tue","Wed","Thu","Sat"]
    open_time_24h: Optional[str] = None                       # e.g. "09:00"
    close_time_24h: Optional[str] = None                      # e.g. "11:30"
    last_entry_24h: Optional[str] = None                      # e.g. "11:00"
    is_primary_session: bool = Field(default=True)            # Marks default slot for scheduler

    notes: Optional[str] = None                               # From 'Notes'
    source_url: Optional[str] = None                          # From 'Source_URL'
    last_verified_at: Optional[date] = None                   # From 'Last_Verified_At'

    attraction: Optional[Attraction] = Relationship(back_populates="opening_hours")


class TicketPrice(SQLModel, table=True):
    __tablename__ = "ticket_prices"

    id: Optional[int] = Field(default=None, primary_key=True) # From CSV Table 3
    attraction_id: str = Field(foreign_key="attractions.attraction_id", index=True)
    ticket_type: str                                          # From 'Ticket_Type'
    
    # Raw strings from CSV (preserves exact notes like "500 EGP / 250 Student")
    price_for_locals_raw: str                                 # From 'Price_for_Locals'
    price_for_foreigners_raw: str                             # From 'Price_for_Foreigners'
    children_ticket_price_raw: Optional[str] = None           # From 'Children_Ticket_Price'
    free_entry_cases: Optional[str] = None                    # From 'Free_Entry_Cases'

    # Normalized numeric EGP floats (for budget filtering & cost estimation)
    price_locals_egp: Optional[float] = None
    price_foreigners_egp: Optional[float] = None
    price_children_egp: Optional[float] = None

    source_url: Optional[str] = None                          # From 'Source_URL'
    booking_url: Optional[str] = None                         # From 'Booking_URL'
    last_verified_at: Optional[date] = None                   # From 'Last_Verified_At'

    attraction: Optional[Attraction] = Relationship(back_populates="ticket_prices")

def _utcnow() -> datetime:
    # Timezone-aware UTC. (datetime.utcnow() is deprecated, and this SQLModel version
    # rejects naive datetimes on insert.)
    return datetime.now(timezone.utc)


class ConversationSession(SQLModel, table=True):
    """Persistent anonymous conversation container; session IDs are not authentication."""
    __tablename__ = "conversation_sessions"

    session_id: str = Field(primary_key=True, max_length=128)
    preferred_language: Optional[str] = None
    created_at: datetime = Field(default_factory=_utcnow, index=True)
    updated_at: datetime = Field(default_factory=_utcnow, index=True)


class TravelerProfile(SQLModel, table=True):
    """Small set of trip preferences owned by a conversation session."""
    __tablename__ = "traveler_profiles"

    session_id: str = Field(foreign_key="conversation_sessions.session_id", primary_key=True)
    preferred_language: Optional[str] = None
    destination: Optional[str] = None
    trip_days: Optional[int] = None
    travelers: Optional[int] = None
    interests: List[str] = Field(default=[], sa_column=Column(JSON))
    pace: Optional[str] = None
    budget: Optional[str] = None
    updated_at: datetime = Field(default_factory=_utcnow, index=True)


class SavedTripPlace(SQLModel, table=True):
    """Attractions saved to a traveler's persistent trip list."""
    __tablename__ = "saved_trip_places"

    session_id: str = Field(foreign_key="conversation_sessions.session_id", primary_key=True)
    attraction_id: str = Field(foreign_key="attractions.attraction_id", primary_key=True)
    created_at: datetime = Field(default_factory=_utcnow, index=True)


class ActiveItinerary(SQLModel, table=True):
    """Latest generated itinerary per anonymous traveler session."""
    __tablename__ = "active_itineraries"

    session_id: str = Field(foreign_key="conversation_sessions.session_id", primary_key=True)
    itinerary_id: str = Field(index=True)
    destination_city: str
    trip_days: int
    start_date: date
    start_time: str
    pace: str
    visitor_group: str
    language: str = "en"
    travelers: int
    budget_limit_egp: Optional[float] = None
    attraction_ids_json: List[str] = Field(default=[], sa_column=Column(JSON))
    itinerary_json: Dict[str, Any] = Field(default={}, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=_utcnow, index=True)


class PendingTripAction(SQLModel, table=True):
    """A destructive chat itinerary action awaiting explicit traveler confirmation."""
    __tablename__ = "pending_trip_actions"

    session_id: str = Field(foreign_key="conversation_sessions.session_id", primary_key=True)
    action_type: str
    payload: Dict[str, Any] = Field(default={}, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow, index=True)


class ConversationMessage(SQLModel, table=True):
    """Ordered user, assistant, or tool messages for a persistent session."""
    __tablename__ = "conversation_messages"

    id: Optional[int] = Field(default=None, primary_key=True)
    session_id: str = Field(foreign_key="conversation_sessions.session_id", index=True)
    role: str = Field(index=True)  # user | assistant | tool
    content: str
    language: Optional[str] = None
    intent: Optional[str] = None
    data_tier: Optional[str] = None
    tool_name: Optional[str] = None
    referenced_attractions_json: List[str] = Field(default=[], sa_column=Column(JSON))
    referenced_places_json: List[Dict[str, str]] = Field(default=[], sa_column=Column(JSON))
    tool_calls_json: List[str] = Field(default=[], sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=_utcnow, index=True)


class AnalyticsEvent(SQLModel, table=True):
    __tablename__ = "analytics_events"

    id: Optional[int] = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=_utcnow, index=True)
    session_id: str = Field(index=True)
    event_type: str = Field(index=True)      # chat_qa | attraction_lookup | itinerary_plan | itinerary_replan
    language: str = Field(index=True)        # en | ar
    data_tier_used: str = Field(default="verified")  # verified | unverified_fallback | none
    city: Optional[str] = Field(default=None, index=True)
    attraction_ids_json: List[str] = Field(default=[], sa_column=Column(JSON))
    cache_hit: bool = Field(default=False)
    latency_ms: int = Field(default=0)


class UnverifiedAttraction(SQLModel, table=True):
    """Tier 2: Egyptian sites from Wikidata. Historical/cultural context ONLY.

    Deliberately has NO opening-hours or ticket-price columns: Wikidata has no reliable
    operational data, and the chat API must never present any for these sites.
    """
    __tablename__ = "unverified_attractions"

    qid: str = Field(primary_key=True, index=True)
    name_en: Optional[str] = Field(default=None, index=True)
    name_ar: Optional[str] = Field(default=None, index=True)
    description_en: Optional[str] = None
    description_ar: Optional[str] = None
    summary_en: Optional[str] = None          # Wikipedia lead extract, when fetched
    summary_ar: Optional[str] = None
    city_en: Optional[str] = Field(default=None, index=True)   # normalized governorate/city
    city_ar: Optional[str] = Field(default=None, index=True)
    category: str = Field(default="historical_monument", index=True)
    architectural_styles_en: Optional[str] = None
    architectural_styles_ar: Optional[str] = None
    inception: Optional[str] = None
    heritage_status: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    image_url: Optional[str] = None
    source_url: str                            # https://www.wikidata.org/wiki/{qid}
    wikipedia_en_url: Optional[str] = None
    wikipedia_ar_url: Optional[str] = None
    matches_verified_id: Optional[str] = Field(default=None, index=True)  # -> attractions.attraction_id
    is_verified: bool = Field(default=False)
    trust_tier: str = Field(default="unverified_historical_only")
    fetched_at: datetime = Field(default_factory=_utcnow)
