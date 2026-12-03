
from __future__ import annotations

import sys
import base64
import html
import os
import uuid
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

# Add project root to Python import path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import folium
import pandas as pd
import plotly.express as px
import streamlit as st
from sqlmodel import Session, col, select
from streamlit_folium import st_folium

from app.db.database import engine, init_db
from app.models import Attraction, AnalyticsEvent
from app.schemas import (
    ChatRequest, ItineraryGenerateRequest, ItineraryProgressUpdate, ItineraryReplanRequest,
    TravelerCounts, TripCostInput, TravelerProfileUpdate,
)
from app.services import analytics_service, conversation_service, itinerary_service
from app.services.attraction_service import load_details
PHOTO_DIR = ROOT / "ui_ux_photos"
PHOTO_MAP = {
    "home": PHOTO_DIR /          "IMG-20261030-WA0007.jpg",
    "explore": PHOTO_DIR /       "IMG-20261030-WA0007.jpg",
    "destinations": PHOTO_DIR /  "IMG-20261030-WA0007.jpg",
    "food": PHOTO_DIR /          "IMG-20261030-WA0007.jpg",
    "planner": PHOTO_DIR /       "IMG-20261030-WA0007.jpg",
    "admin": PHOTO_DIR /         "IMG-20261030-WA0007.jpg",
    "about": PHOTO_DIR /         "IMG-20261030-WA0007.jpg",
}

# Wikimedia Commons files are linked directly so each place has its own photo
# and a nearby link to the file page, where the photographer and license are listed.
PLACE_PHOTOS = {
    "GIZ001": "Pyramids of the Giza Necropolis.jpg",
    "GIZ002": "Great Sphinx of Giza May 2015.JPG",
    "GIZ003": "Grand Egyptian Museum.jpg",
    "CAI001": "1897 bis 1902 wurde das Ägyptische Museum in Kairo gebaut. 04.jpg",
    "CAI002": "NMEC-SiraLake.jpg",
    "GIZ004": "Saqqara, Ancient Egypt.jpg",
    "GIZ005": "Rote Pyramide (Dahschur) 04.jpg",
    "CAI003": "Mosque of Muhammad Ali nights.jpg",
    "ALX001": "Bibliotheca Alexandrina (Alexandrie bibliothèque).jpg",
    "ALX002": "Alexandria Egypt (235108463).jpeg",
    "ALX003": "Κατακόμβες Κομ Ελ Σουκάφα.jpg",
    "ALX004": "Egypt.Alexandria.PompeysPillar.01.jpg",
    "ALX005": "Stanley Bridge in Alexandria at daylight.jpg",
    "SSN001": "Saint Catherine's Monastery, Sinai, Egypt.jpg",
    "SSN002": "Ras mohammed coral reef landscape.jpg",
    "FYM001": "Whale fossils at Wadi el Hitan.jpg",
    "FYM002": "Waterfalls of Wadi El Rayan, Fayoum, Egypt.jpg",
    "MTR001": "Siwa Oasis, Western Desert, Egypt.jpg",
    "RED001": "Egypt.El-Gouna.jpg",
    "LXR001": "1st Pylon Karnak Temple.JPG",
    "LXR002": "Pylons and obelisk Luxor temple.JPG",
    "LXR003": "Templo funerario de Hatshepsut, Luxor, Egipto, 2022-04-03, DD 13.jpg",
    "LXR004": "Luxor, Tal der Könige (1995, 860x605).jpg",
    "LXR005": "ThebesMadinatHabuAerial.jpg",
    "ASW001": "Philae temple at night.jpg",
    "ASW002": "Großer Tempel (Abu Simbel) 31.jpg",
    "ASW003": "Temple of Sobek and Haroeris.jpg",
    "ASW004": "GD-EG-Musée Nubien001.JPG",
    "ASW005": "Obelisco inacabado, Asuán, Egipto, 2022-04-01, DD 153.jpg",
}

FOOD_PHOTOS = {
    "Zooba": "Zooba-koshari.jpg",
    "Abou Tarek": "Lentil soup served in a bread bowl at Koshary Abou Tarek, Cairo.jpg",
    "Café Riche": "CairoCafeRiche.jpg",
    # A representative Cairo Nile-side dining view; it is not a confirmed photo of Sequoia.
    "Sequoia": "Restaurants and cafes next to the Nile, Cairo.jpg",
    "9 Pyramids Lounge": "Pyramids of the Giza Necropolis.jpg",
}


def commons_image_url(filename: str) -> str:
    return f"https://commons.wikimedia.org/wiki/Special:FilePath/{quote(filename, safe='')}?width=1000"


def commons_source_url(filename: str) -> str:
    title = quote(filename.replace(" ", "_"), safe="()!,:.-_")
    return f"https://commons.wikimedia.org/wiki/File:{title}"

st.set_page_config(
    page_title="RehlaGuide | Explore Egypt, Smarter",
    page_icon="✦",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def image_data(path: Path) -> str:
    if not path.exists():
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


@st.cache_data(show_spinner=False, max_entries=16)
def cached_image_data(path: str) -> str:
    return image_data(Path(path))


def inject_styles() -> None:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Playfair+Display:wght@600;700&display=swap');

        :root {
            --navy: #0d356d;
            --navy-deep: #092b5a;
            --blue: #2b76d2;
            --gold: #e6a22d;
            --cream: #fffaf1;
            --ink: #173966;
            --muted: #66809e;
            --line: #dfe9f4;
            --green: #18a866;
            --orange: #f0a319;
        }

        html, body, [class*="css"] { font-family: 'DM Sans', sans-serif; }
        .stApp { background: #f7faff; color: var(--ink); }
        .block-container { max-width: 1480px; padding: 1rem 2rem 3rem; }
        header[data-testid="stHeader"] { display: none; }
        div[data-testid="stToolbar"] { display: none; }
        [data-testid="stSidebar"] { background: #f4f8fd; }
        h1, h2, h3, h4 { color: var(--navy); font-family: 'Playfair Display', serif; }
        h1 { font-size: clamp(2.4rem, 5vw, 4.6rem); line-height: 1.05; }
        h2 { font-size: 2rem; }
        p, label, span { color: var(--ink); }
        .topbar { display:flex; align-items:center; justify-content:space-between; padding: .5rem 0 1rem; }
        .brand { display:flex; align-items:center; gap:.65rem; color:var(--navy); font-size:1.55rem; font-weight:700; letter-spacing:-.04em; }
        .brand-mark { width:48px; height:38px; display:flex; align-items:center; justify-content:center; background:linear-gradient(135deg,#f5bd54,#ef8f25); clip-path:polygon(50% 0,100% 100%,0 100%); color:white; font-size:1.4rem; }
        .brand small { display:block; color:var(--muted); font-size:.62rem; letter-spacing:.01em; font-weight:500; margin-top:-.25rem; }
        .eyebrow { color:var(--gold); font-weight:700; letter-spacing:.16em; text-transform:uppercase; font-size:.74rem; }
        .hero { border-radius:1.3rem; min-height:340px; padding:3.4rem 4rem; display:flex; align-items:center; background-size:cover; background-position:center; overflow:hidden; position:relative; box-shadow:0 20px 50px rgba(15,58,111,.15); }
        .hero:before { content:''; position:absolute; inset:0; background:linear-gradient(90deg,rgba(4,35,75,.94),rgba(11,48,90,.58),rgba(10,39,79,.08)); }
        .hero > div { position:relative; max-width:710px; }
        .hero h1, .hero p, .hero .eyebrow { color:#fff; }
        .hero h1 { margin:.3rem 0 1rem; }
        .hero p { font-size:1.04rem; max-width:620px; color:#eef6ff; }
        .section-row { display:flex; align-items:end; justify-content:space-between; margin:2.1rem 0 .9rem; }
        .section-row h2 { margin:0; }
        .section-caption { color:var(--muted); margin:.2rem 0 0; }
        .pill { display:inline-flex; align-items:center; gap:.35rem; padding:.28rem .62rem; border-radius:999px; font-size:.72rem; font-weight:700; }
        .pill.verified { background:#dff8e9; color:#087b45; }
        .pill.unverified { background:#fff0cc; color:#a55b00; }
        .pill.blue { background:#e5f0ff; color:var(--navy); }
        .place-card { background:white; border:1px solid var(--line); border-radius:1rem; padding:1rem; min-height:185px; box-shadow:0 8px 20px rgba(29,71,119,.06); }
        .place-card h3 { font-family:'DM Sans',sans-serif; font-size:1.1rem; margin:.7rem 0 .2rem; }
        .place-card p { color:var(--muted); font-size:.86rem; min-height:42px; margin:.5rem 0; }
        .place-meta { color:var(--muted); font-size:.78rem; display:flex; gap:.6rem; flex-wrap:wrap; }
        .card-image { height:122px; border-radius:.75rem; background-size:cover; background-position:center; margin:-.05rem -.05rem 0; }
        .feature-icon { height:122px; display:flex; align-items:center; justify-content:center; border-radius:.75rem; background:linear-gradient(135deg,#e8f2ff,#fff3d8); font-size:3rem; }
        .info-card { background:white; border:1px solid var(--line); border-radius:1rem; padding:1.2rem; height:100%; }
        .info-card h3 { font-family:'DM Sans',sans-serif; font-size:1rem; margin:.55rem 0 .25rem; }
        .info-card p { color:var(--muted); font-size:.86rem; }
        .status-note { border-radius:.8rem; padding:.65rem .8rem; font-size:.78rem; background:#fff6df; border:1px solid #f6d18b; color:#8b5b06; }
        .stat-card { background:white; border:1px solid var(--line); border-radius:1rem; padding:1.2rem; box-shadow:0 8px 20px rgba(29,71,119,.05); }
        .stat-label { color:var(--muted); font-size:.78rem; }
        .stat-value { color:var(--navy); font-family:'Playfair Display',serif; font-size:2rem; font-weight:700; margin:.2rem 0; }
        .chat-bubble { border-radius:1rem; padding:1rem 1.1rem; margin:.5rem 0; max-width:88%; line-height:1.55; }
        .chat-user { background:#e7f0ff; margin-left:auto; }
        .chat-assistant { background:#fff; border:1px solid var(--line); }
        .trust-box { background:#eff8f1; border:1px solid #bce8c9; border-radius:1rem; padding:1.1rem; }
        .warning-box { background:#fff7e7; border:1px solid #f4d089; border-radius:1rem; padding:1.1rem; }
        .footer { margin-top:3rem; border-radius:1.1rem; padding:2rem; background:var(--navy-deep); color:white; }
        .footer h2, .footer p { color:white; }
        div.stButton > button { border-radius:.65rem; border:1px solid #b9d0ec; color:var(--navy); font-weight:600; }
        div.stButton > button[kind="primary"] { background:var(--navy); color:#fff; border-color:var(--navy); }
        div.stButton > button[kind="primary"] span { color:#fff !important; }
        div[data-testid="stMetric"] { background:white; border:1px solid var(--line); padding:1rem; border-radius:1rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )



NAV_PAGES = {
    "Home": "Home",
    "Explore places": "Explore",
    "My trip": "Trip",
    "AI trip planner": "Planner",
    "Destinations": "Destinations",
    "Restaurants & cafés": "Food",
    "About": "About",
    "Admin": "Admin",
}


def sync_page_from_navigation() -> None:
    st.session_state.page = NAV_PAGES[st.session_state.nav_page]


def topbar() -> None:
    left, right = st.columns([3, 1.5], vertical_alignment="center")

    with left:
        st.markdown(
            '<div class="brand"><div class="brand-mark">✦</div>'
            '<div>Rehla<span style="color:#e59a25">Guide</span>'
            '<small>Explore Egypt, Smarter.</small></div></div>',
            unsafe_allow_html=True
        )

    with right:
        language = st.selectbox(
            "Chat answer language",
            ["English", "العربية"],
            label_visibility="collapsed",
            key="language_selector"
        )

        st.session_state.language = "ar" if language == "العربية" else "en"
        st.caption("The interface is currently English; this setting changes chat answers.")

    selected_nav = next(
        (label for label, page in NAV_PAGES.items() if page == st.session_state.page),
        "Home",
    )
    # Keep the active page visible when a call-to-action changes routes.
    st.session_state.nav_page = selected_nav
    st.pills(
        "Main navigation",
        list(NAV_PAGES),
        key="nav_page",
        on_change=sync_page_from_navigation,
        width="stretch",
        wrap=True,
        label_visibility="collapsed",
    )



def hero(title: str, subtitle: str, photo_key: str, eyebrow: str = "YOUR AI TRAVEL COMPANION FOR EGYPT") -> None:
    image = cached_image_data(str(PHOTO_MAP[photo_key]))
    style = f"background-image:url('{image}');" if image else "background:linear-gradient(120deg,#0b356e,#2d79cf);"
    st.markdown(
        f'<section class="hero" style="{style}"><div><div class="eyebrow">{html.escape(eyebrow)}</div><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p></div></section>',
        unsafe_allow_html=True,
    )


def section_title(title: str, caption: str = "", action: Optional[str] = None) -> None:
    left, right = st.columns([4, 1])
    with left:
        st.markdown(f'<div class="section-row"><div><h2>{html.escape(title)}</h2><p class="section-caption">{html.escape(caption)}</p></div></div>', unsafe_allow_html=True)
    with right:
        if action and st.button(action, key=f"action_{title}"):
            st.session_state.page = "Explore"
            st.rerun()


@st.cache_data(show_spinner=False)
def load_attractions() -> List[Dict[str, Any]]:
    init_db()
    with Session(engine) as session:
        rows = session.exec(select(Attraction).order_by(Attraction.attraction_id)).all()
        return [
            {
                "id": row.attraction_id, "name_en": row.name_en, "name_ar": row.name_ar,
                "city": row.city, "category": row.category, "duration": row.visit_duration_minutes,
                "lat": row.latitude, "lon": row.longitude, "is_open": row.is_open,
                "closure_reason": row.closure_reason,
            }
            for row in rows
        ]


def toggle_trip_place(attraction_id: str, place_name: str) -> None:
    """Keep the card and details-dialog trip controls in sync with persistent storage."""
    session_id = st.session_state.conversation_session_id
    selected = attraction_id in st.session_state.trip_ids
    with Session(engine) as session:
        if selected:
            itinerary_service.remove_place(session, session_id, attraction_id)
            st.session_state.trip_ids.discard(attraction_id)
            st.toast(f"Removed {place_name} from My trip")
        else:
            itinerary_service.save_place(session, session_id, attraction_id)
            st.session_state.trip_ids.add(attraction_id)
            st.toast(f"Added {place_name} to My trip")


def place_card(place: Dict[str, Any]) -> None:
    status = "verified" if place.get("is_open", True) else "unverified"
    status_label = "✓ Open" if status == "verified" else "! Closed"
    with st.container(border=True):
        photo = PLACE_PHOTOS.get(place["id"])
        if photo:
            st.image(commons_image_url(photo), width="stretch", alt=f"{place['name_en']} in {place['city']}")
            st.caption(f"[Photo source and license · Wikimedia Commons]({commons_source_url(photo)})")
        else:
            st.markdown('<div class="feature-icon">✦</div>', unsafe_allow_html=True)
        st.markdown(f'<span class="pill {status}">{status_label}</span><h3>{html.escape(place["name_en"])}</h3>', unsafe_allow_html=True)
        duration_label = "Full-day destination" if place["duration"] >= 1440 else f"about {place['duration']} min"
        st.markdown(f'<div class="place-meta">📍 {html.escape(place["city"])} · ⏱ {html.escape(duration_label)}</div>', unsafe_allow_html=True)
        if place.get("closure_reason"):
            st.markdown(f'<div class="status-note">{html.escape(place["closure_reason"])}</div>', unsafe_allow_html=True)
        a, b = st.columns(2)
        with a:
            if st.button("View details", key=f"detail_{place['id']}", width="stretch"):
                show_attraction_details(place["id"])
        with b:
            selected = place["id"] in st.session_state.trip_ids
            label = "Remove from My trip" if selected else "Add to My trip"
            if st.button(label, key=f"trip_{place['id']}", width="stretch", type="primary"):
                toggle_trip_place(place["id"], place["name_en"])
                st.rerun()


@st.dialog("Attraction details", width="large")
def show_attraction_details(attraction_id: str) -> None:
    with Session(engine) as session:
        records = load_details(session, [attraction_id])
    if not records:
        st.error("This attraction is not available in the local catalog.")
        return
    detail = records[0]
    st.subheader(detail.name_en)
    st.caption(f"{detail.name_ar} · {detail.city} · {detail.category}")
    if not detail.is_open:
        st.warning(f"Currently closed: {detail.closure_reason or 'reason not specified'}")
    if detail.visit_duration_minutes >= 1440:
        st.write("Suggested visit: Full-day destination; time depends on the activities you choose.")
    else:
        st.write(f"Suggested visit: about {detail.visit_duration_minutes} minutes")
    if detail.official_url:
        st.link_button("Open official site", detail.official_url)
    st.markdown("**Opening hours**")
    if detail.opening_hours:
        for hours in detail.opening_hours:
            st.write(f"{hours.area_or_session}: {hours.opening_days_raw}, {hours.opening_hour_raw}–{hours.closing_hour_raw}")
    else:
        st.caption("No opening-hours record is available.")
    st.markdown("**Ticket prices**")
    if detail.ticket_prices:
        for ticket in detail.ticket_prices:
            st.write(f"{ticket.ticket_type}: locals {ticket.price_for_locals_raw}; visitors {ticket.price_for_foreigners_raw}")
    else:
        st.caption("No ticket-price record is available.")
    selected = attraction_id in st.session_state.trip_ids
    action_label = "Remove from My trip" if selected else "Add to My trip"
    action_icon = ":material/remove:" if selected else ":material/add:"
    if st.button(action_label, icon=action_icon, key=f"dialog_trip_{attraction_id}"):
        toggle_trip_place(attraction_id, detail.name_en)
        st.rerun()


def category_row() -> None:
    category_map = {
        "All places": "All",
        "Archaeological sites": "Archaeological Site",
        "Museums": "Museum",
        "Historical forts": "Historical Fort",
        "Nature": "National Park",
        "Libraries": "Library",
        "Landmarks": "Landmark",
    }
    categories = [name for name, value in category_map.items()
                  if value == "All" or any(value.lower() in p["category"].lower() for p in load_attractions())]
    picked = st.pills("Browse the verified catalog", categories, key="home_category")
    if picked and picked != st.session_state.get("home_category_applied"):
        st.session_state.home_category_applied = picked
        st.session_state.pending_explore_category = category_map[picked]
        st.session_state.page = "Explore"
        st.rerun()


def home_page() -> None:
    hero("Discover Egypt, Your Way.", "Plan personalized trips with historical sites, museums, restaurants, cafés, and unique local experiences, all in one place.", "home")
    left, right = st.columns([1.4, 1])
    with left:
        st.markdown("### Tell RehlaGuide about your dream trip")
        prompt = st.text_input(
            "Dream trip", placeholder="e.g. Plan a 3-day trip to Cairo with pyramids and local food",
            label_visibility="collapsed", key="home_dream_trip",
        )
        start_col, ask_col = st.columns(2)
        with start_col:
            if st.button("Start planning your trip", type="primary", width="stretch", icon=":material/map:"):
                st.session_state.page = "Trip" if st.session_state.trip_ids else "Explore"
                st.rerun()
        with ask_col:
            if st.button("Ask the assistant", width="stretch", icon=":material/chat:"):
                if prompt.strip():
                    st.session_state.pending_prompt = prompt.strip()
                    st.session_state.page = "Planner"
                    st.rerun()
                st.info("Describe your trip above, then ask the assistant.")
    with right:
        st.markdown('<div class="trust-box"><b>Reliable information</b><br><span>Verified operational details are clearly separated from supplementary historical information.</span></div>', unsafe_allow_html=True)
    category_row()
    section_title("Featured experiences in Egypt", "Handpicked places from the verified attraction catalog.", "See all")
    places = load_attractions()[:5]
    cols = st.columns(5)
    for col_, place in zip(cols, places):
        with col_:
            place_card(place)
    section_title("How RehlaGuide works", "Plan your Egyptian adventure in a few simple steps.")
    steps = [("01", "Tell us your preferences", "Choose destinations, duration, interests, budget, and language."), ("02", "Discover and plan", "Get grounded place recommendations and a realistic itinerary."), ("03", "Explore your itinerary", "See your plan with places, timing, travel routes, and a map."), ("04", "Adjust anytime", "Modify your trip and replan when your day changes.")]
    cols = st.columns(4)
    for col_, (number, title, text) in zip(cols, steps):
        with col_:
            st.markdown(f'<div class="info-card"><span class="pill blue">{number}</span><h3>{title}</h3><p>{text}</p></div>', unsafe_allow_html=True)
    st.markdown('<div class="footer"><h2>Ready to explore Egypt?</h2><p>Discover places, ask grounded questions, and shape a journey around the way you want to travel.</p></div>', unsafe_allow_html=True)


def map_view(places: List[Dict[str, Any]], height: int = 450) -> None:
    if not places:
        st.info("No mapped places match the current filters.")
        return
    center = [sum(p["lat"] for p in places) / len(places), sum(p["lon"] for p in places) / len(places)]
    fmap = folium.Map(location=center, zoom_start=5, tiles="OpenStreetMap")
    for place in places:
        color = "green" if place.get("is_open", True) else "orange"
        folium.Marker([place["lat"], place["lon"]], tooltip=place["name_en"], popup=f"{place['name_en']} · {place['city']}", icon=folium.Icon(color=color, icon="info-sign")).add_to(fmap)
    st_folium(fmap, use_container_width=True, height=height, returned_objects=[])


def explore_page(title: str = "Explore Egypt's wonders", photo_key: str = "explore") -> None:
    hero(title, "Discover historical sites, museums, restaurants, cafés, beaches, and local experiences.", photo_key, "EXPLORE PLACES")
    places = load_attractions()
    with st.sidebar:
        st.markdown("### Filters")
        city = st.selectbox("Region or city", ["All"] + sorted({p["city"] for p in places}), key="explore_city")
        categories = ["All"] + sorted({p["category"] for p in places})
        pending_category = st.session_state.pop("pending_explore_category", None)
        if pending_category in categories:
            st.session_state.explore_category = pending_category
        elif "explore_category" not in st.session_state:
            st.session_state.explore_category = "All"
        category = st.selectbox("Category", categories, key="explore_category")
        maximum = st.slider("Maximum visit duration", 30, 1440, 1440, step=30, key="explore_max_duration")
        open_only = st.checkbox("Open places only", value=False, key="explore_open_only")
    search = st.text_input("Search places", type="search", placeholder="Name or city", key="explore_search")
    filtered = [p for p in places if (city == "All" or city.lower() in p["city"].lower()) and (category == "All" or category.lower() in p["category"].lower()) and p["duration"] <= maximum and (not open_only or p["is_open"]) and (not search or search.casefold() in f"{p['name_en']} {p['name_ar']} {p['city']}".casefold())]
    left, main, right = st.columns([1.05, 2.65, 1.35])
    with left:
        st.markdown("### Filters")
        st.markdown(f'<div class="info-card"><b>Region</b><p>{html.escape(city)}</p><b>Category</b><p>{html.escape(category)}</p><b>Results</b><p>{len(filtered)} places match your choices.</p></div>', unsafe_allow_html=True)
    with main:
        st.markdown(f"### Showing {len(filtered)} places")
        for start in range(0, len(filtered), 3):
            cols = st.columns(3)
            for col_, place in zip(cols, filtered[start:start + 3]):
                with col_:
                    place_card(place)
    with right:
        st.markdown("### Map view")
        map_view(filtered, 360)
        st.markdown('<div class="warning-box"><b>Information status</b><br><span>Green badges represent operational records from the verified catalog. Supplementary sites are historical-only.</span></div>', unsafe_allow_html=True)


def destinations_page() -> None:
    explore_page("Destinations", "destinations")


def food_page() -> None:
    hero("Restaurants & Cafés", "Taste Egypt's flavors, from traditional dishes to modern cafés with memorable views.", "food", "LOCAL FOOD & EXPERIENCES")
    st.markdown('<div class="warning-box"><b>Food catalog preview</b><br><span>The current API dataset focuses on attractions. This page uses the same discovery layout and is ready for restaurant data when it is added.</span></div>', unsafe_allow_html=True)
    cards = [("Zooba", "Egyptian · Restaurant", "Modern Egyptian street food"), ("Abou Tarek", "Egyptian · Local favorite", "Classic koshary in Cairo"), ("Café Riche", "Café · Downtown", "Historic café atmosphere"), ("Sequoia", "Restaurant · Nile view", "Fine dining by the river"), ("9 Pyramids Lounge", "Café · Giza", "Pyramids view")]
    cols = st.columns(5)
    for col_, (name, category, description) in zip(cols, cards):
        with col_:
            with st.container(border=True):
                photo = FOOD_PHOTOS[name]
                st.image(commons_image_url(photo), width="stretch", alt=f"{name} or its Cairo dining setting")
                st.caption(f"[Photo source and license · Wikimedia Commons]({commons_source_url(photo)})")
                st.markdown(f"**{name}**")
                st.caption(category)
                st.write(description)


def ask_chat(message: str) -> Optional[Dict[str, Any]]:
    try:
        with Session(engine) as session:
            response = conversation_service.send_message(
                session,
                ChatRequest(
                    session_id=st.session_state.conversation_session_id,
                    message=message,
                    preferred_language=st.session_state.get("language", "en"),
                ),
            )
            st.session_state.planner_messages.extend([
                {"role": "user", "content": message},
                {"role": "assistant", "content": response.assistant_message},
            ])
            return {
                "answer": response.assistant_message,
                "provider": response.llm_provider,
                "tier": response.data_tier_used,
                "attractions": response.referenced_attractions,
            }
    except Exception as exc:
        st.error(f"The grounded assistant is unavailable: {exc}")
        return None


def save_planner_profile() -> None:
    profile = TravelerProfileUpdate(
        preferred_language=st.session_state.get("language", "en"),
        destination=st.session_state.planner_destination,
        trip_days=st.session_state.planner_duration,
        travelers=st.session_state.planner_travelers,
        interests=st.session_state.planner_interests,
        pace=st.session_state.planner_pace.lower(),
        budget=st.session_state.planner_budget.lower(),
    )
    with Session(engine) as session:
        conversation_service.update_profile(
            session, st.session_state.conversation_session_id, profile,
        )


def planner_page() -> None:
    hero("AI Trip Planner", "Tell RehlaGuide what you are looking for and shape a personalized Egyptian journey.", "planner", "YOUR DREAM TRIP, PLANNED WITH AI")
    session_id = st.session_state.conversation_session_id
    if st.button("Start a new conversation", icon=":material/add_comment:", key="new_conversation"):
        new_session_id = uuid.uuid4().hex
        st.query_params["session_id"] = new_session_id
        st.session_state.conversation_session_id = new_session_id
        st.session_state.loaded_conversation_session = None
        for key in (
            "planner_destination", "planner_duration", "planner_travelers",
            "planner_interests", "planner_pace", "planner_budget",
        ):
            st.session_state.pop(key, None)
        st.rerun()
    if st.session_state.get("loaded_conversation_session") != session_id:
        with Session(engine) as session:
            state = conversation_service.get_state(session, session_id)
        st.session_state.planner_messages = [
            {"role": message.role, "content": message.content}
            for message in state.messages
            if message.role in {"user", "assistant"}
        ]
        profile = state.profile
        st.session_state.setdefault("planner_destination", profile.destination if profile and profile.destination else "Cairo")
        st.session_state.setdefault("planner_duration", profile.trip_days if profile and profile.trip_days else 3)
        st.session_state.setdefault("planner_travelers", profile.travelers if profile and profile.travelers else 2)
        st.session_state.setdefault("planner_interests", profile.interests if profile and profile.interests else ["History"])
        st.session_state.setdefault("planner_pace", profile.pace.title() if profile and profile.pace else "Moderate")
        st.session_state.setdefault("planner_budget", profile.budget.title() if profile and profile.budget else "Medium")
        st.session_state.loaded_conversation_session = session_id
    left, center, right = st.columns([1.05, 2.05, 1.15])
    with left:
        st.markdown("### Plan your trip")
        destination = st.selectbox("Destination", ["Cairo", "Giza", "Luxor", "Alexandria", "Aswan", "Fayoum", "South Sinai", "Red Sea"], key="planner_destination")
        duration = st.slider("Duration", min_value=1, max_value=14, key="planner_duration")
        travelers = st.number_input("Travelers", min_value=1, max_value=20, key="planner_travelers")
        interests = st.multiselect("Interests", ["History", "Museums", "Local food", "Cafés", "Beaches", "Nature", "Shopping"], key="planner_interests")
        pace = st.select_slider("Pace", options=["Relaxed", "Moderate", "Packed"], key="planner_pace")
        budget = st.selectbox("Budget", ["Low", "Medium", "High"], key="planner_budget")
        st.info("To build a day-by-day schedule and estimate tickets plus optional trip costs, save places and open My trip.")
        if st.button("Save preferences", icon=":material/bookmark:", width="stretch", key="save_planner_profile"):
            save_planner_profile()
            st.toast("Trip preferences saved to this conversation.")
            st.rerun()
        if st.button("Ask for places matching my preferences", icon=":material/search:", width="stretch"):
            save_planner_profile()
            interest_text = ", ".join(interests) if interests else "popular attractions"
            query = f"Which {interest_text} places should I visit in {destination}? I have {duration} days and {travelers} travelers; my pace is {pace.lower()}."
            ask_chat(query)
            st.rerun()
    with center:
        st.markdown("### RehlaGuide assistant")
        st.caption("Conversation and saved trip preferences persist for this session.")
        for msg in st.session_state.planner_messages:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])
        if st.session_state.planner_messages and st.button("Clear conversation", icon=":material/delete:", key="clear_planner_chat"):
            with Session(engine) as session:
                conversation_service.clear_messages(session, session_id)
            st.session_state.planner_messages = []
            st.rerun()
        default = st.session_state.pop("pending_prompt", "")
        prompt = st.chat_input("Ask about a place, price, or opening hour", max_chars=2000)
        if default and not prompt:
            prompt = default
        if prompt:
            with st.spinner("Checking verified information..."):
                ask_chat(prompt)
            st.rerun()
        if not st.session_state.planner_messages:
            st.markdown('<div class="info-card"><h3>Start with a question</h3><p>Try “What are the ticket prices for the Egyptian Museum in Tahrir?” or ask about opening hours for Karnak Temple.</p></div>', unsafe_allow_html=True)
    with right:
        st.markdown("### Trip summary")
        st.markdown(f'<div class="stat-card"><div class="stat-label">Destination</div><div class="stat-value">{destination}</div><div class="place-meta">{duration} days · {travelers} travelers</div></div>', unsafe_allow_html=True)
        st.markdown('<div class="info-card"><h3>Preferences</h3><p>' + " · ".join(interests or ["Flexible interests"]) + f"<br>{pace} pace · {budget} budget</p></div>", unsafe_allow_html=True)
        st.markdown('<div class="trust-box"><b>Verified information</b><br><span>Opening hours and prices shown by the assistant come from the verified catalog.</span></div>', unsafe_allow_html=True)


def trip_page() -> None:
    hero("My trip", "Save places, build a day-by-day schedule, and replan when your plans change.", "planner", "YOUR SAVED PLACES")
    session_id = st.session_state.conversation_session_id
    with Session(engine) as session:
        saved_ids = itinerary_service.list_saved_places(session, session_id)
        active_itinerary = itinerary_service.get_active(session, session_id)
    st.session_state.trip_ids = set(saved_ids)
    places_by_id = {p["id"]: p for p in load_attractions()}
    selected = [places_by_id[aid] for aid in sorted(st.session_state.trip_ids) if aid in places_by_id]
    if not selected:
        st.info("Your trip is empty. Add places from Explore or a destination page.")
        if st.button("Explore places", icon=":material/explore:"):
            st.session_state.page = "Explore"
            st.rerun()
        return
    st.caption(f"{len(selected)} saved place{'s' if len(selected) != 1 else ''} · Saved to this conversation so they remain after a refresh.")
    for place in selected:
        with st.container(border=True):
            left, middle, right = st.columns([3, 2, 1])
            with left:
                st.subheader(place["name_en"])
                duration_label = "full-day destination" if place["duration"] >= 1440 else f"about {place['duration']} minutes"
                st.caption(f"{place['city']} · {place['category']} · {duration_label}")
            with middle:
                if st.button("View details", key=f"trip_detail_{place['id']}"):
                    show_attraction_details(place["id"])
            with right:
                if st.button("Remove", key=f"trip_remove_{place['id']}", icon=":material/close:"):
                    with Session(engine) as session:
                        itinerary_service.remove_place(session, session_id, place["id"])
                    st.session_state.trip_ids.discard(place["id"])
                    st.rerun()
    if st.button("Clear saved places", icon=":material/delete:"):
        with Session(engine) as session:
            for place in selected:
                itinerary_service.remove_place(session, session_id, place["id"])
        st.session_state.trip_ids.clear()
        st.rerun()
    st.markdown("### Build your itinerary")
    cities = sorted({place["city"] for place in selected})
    default_city = st.session_state.get("planner_destination", cities[0])
    if default_city not in cities:
        default_city = cities[0]
    with st.form("generate_itinerary_form"):
        destination = st.selectbox("Destination city", cities, index=cities.index(default_city))
        day_count = st.slider("Trip days", min_value=1, max_value=14, value=int(st.session_state.get("planner_duration", 1)))
        start_date = st.date_input("First day", value=date.today())
        start_time = st.time_input("Start time", value=time(9, 0), format="24h")
        pace = st.selectbox("Daily pace", ["relaxed", "moderate", "packed"], index=1)
        visitor_group = st.selectbox("Ticket pricing", ["foreigners", "locals"])
        st.markdown("**Traveler ticket classes**")
        group_cols = st.columns(5)
        adults = group_cols[0].number_input("Adults", min_value=0, max_value=20, value=max(1, int(st.session_state.get("planner_travelers", 2))), key="trip_adults")
        under6 = group_cols[1].number_input("Children under 6", min_value=0, max_value=20, value=0, key="trip_under6")
        children = group_cols[2].number_input("Children 6–12", min_value=0, max_value=20, value=0, key="trip_children")
        students = group_cols[3].number_input("Students", min_value=0, max_value=20, value=0, key="trip_students")
        seniors = group_cols[4].number_input("Seniors", min_value=0, max_value=20, value=0, key="trip_seniors")
        st.caption(f"Party size: {int(adults + under6 + children + students + seniors)} / 20")
        st.markdown("**Optional trip costs** · traveler estimates, shown separately from verified ticket prices")
        cost_columns = st.columns(3)
        trip_costs = []
        for column, category in zip(cost_columns, ("transport", "meals", "lodging")):
            with column:
                include_cost = st.checkbox(f"Include {category}", key=f"trip_cost_{category}_enabled")
                amount = st.number_input(f"{category.title()} (EGP)", min_value=0.0, value=0.0, step=100.0, key=f"trip_cost_{category}_amount")
                source_url = st.text_input(f"{category.title()} source URL (optional)", key=f"trip_cost_{category}_url")
                if include_cost:
                    trip_costs.append(TripCostInput(category=category, amount_egp=amount, source_url=source_url or None))
        budget_limit = st.number_input("Optional total budget limit (EGP)", min_value=0.0, value=0.0, step=500.0)
        build = st.form_submit_button("Generate day-by-day plan", type="primary", width="stretch")
    other_city_places = [place for place in selected if place["city"].casefold() != destination.casefold()]
    if other_city_places:
        groups: Dict[str, List[str]] = {}
        for place in other_city_places:
            groups.setdefault(place["city"], []).append(place["name_en"])
        excluded = " · ".join(f"{city}: {', '.join(names)}" for city, names in groups.items())
        st.info(
            f"This itinerary covers {destination} only. These saved places in other cities are not included: {excluded}. "
            "Choose another destination city and generate a separate plan for those places."
        )
    if build:
        city_ids = [place["id"] for place in selected if place["city"].casefold() == destination.casefold()]
        party_size = int(adults + under6 + children + students + seniors)
        if not 1 <= party_size <= 20:
            st.error("Enter at least one traveler and no more than 20 travelers in total.")
        else:
            request = ItineraryGenerateRequest(
                session_id=session_id, destination_city=destination, trip_days=day_count,
                start_date=start_date, start_time=start_time, pace=pace,
                visitor_group=visitor_group,
                traveler_counts=TravelerCounts(
                    adults=int(adults), children_under_6=int(under6), children_6_12=int(children),
                    students=int(students), seniors=int(seniors),
                ),
                attraction_ids=city_ids, trip_costs=trip_costs,
                budget_limit_egp=budget_limit or None,
                language=st.session_state.get("language", "en"),
            )
            with Session(engine) as session:
                active_itinerary = itinerary_service.generate(session, request)
    if active_itinerary and active_itinerary.includes_multiple_cities:
        st.warning(
            "Your saved plan was created in multi-city mode. Choose one destination city and generate a new plan; "
            "your saved places will remain available."
        )
        active_itinerary = None
    if active_itinerary:
        st.markdown("### Your scheduled plan")
        if active_itinerary.estimated_budget_egp is None:
            st.info("No numeric costs have been added to this plan yet.")
        else:
            budget_label = "complete" if active_itinerary.budget_estimate_complete else "partial; some prices are missing"
            st.metric("Known estimated trip costs", f"EGP {active_itinerary.estimated_budget_egp:,.0f}", help=f"{budget_label}. Ticket prices are catalog data; optional costs are traveler estimates.")
        breakdown = active_itinerary.budget_breakdown
        cost_cols = st.columns(4)
        for column, label, amount in zip(
            cost_cols, ("Tickets", "Transport", "Meals", "Lodging"),
            (breakdown.attraction_tickets_egp, breakdown.transport_egp, breakdown.meals_egp, breakdown.lodging_egp),
        ):
            column.metric(label, f"EGP {amount:,.0f}" if amount is not None else "Not entered")
        if breakdown.missing_categories:
            st.caption("Budget still missing: " + ", ".join(breakdown.missing_categories))
        st.caption(active_itinerary.route_method)
        unused_days = sum(not day.stops for day in active_itinerary.days)
        if unused_days:
            st.info(f"{unused_days} of {len(active_itinerary.days)} requested days have no scheduled visits. Add more saved places in this city or shorten the trip.")
        for day in active_itinerary.days:
            if not day.stops:
                continue
            with st.container(border=True):
                st.subheader(day.day_title)
                st.caption(f"{day.city_or_zone} · {day.total_active_minutes // 60}h {day.total_active_minutes % 60}m including estimated travel")
                if day.estimated_budget_egp is not None:
                    st.caption(f"Estimated entry fees for this day: EGP {day.estimated_budget_egp:,.0f}")
                for stop in day.stops:
                    st.markdown(f"**{stop.start_time}–{stop.end_time} · {stop.name_en}**")
                    st.caption(f"{stop.transit_from_prev_minutes} min estimated travel · {stop.applicable_opening_hours} · {stop.applicable_ticket_price}")
                    if stop.map_url:
                        map_label = "Open driving route" if stop.transit_from_prev_minutes else "Open map"
                        st.link_button(map_label, stop.map_url, key=f"itinerary_map_{active_itinerary.itinerary_id}_{stop.attraction_id}")
                if day.unscheduled_notes:
                    st.warning(day.unscheduled_notes)
        for note in active_itinerary.overflow_suggestions:
            st.warning(note)
        all_scheduled_stops = [stop for day in active_itinerary.days for stop in day.stops]
        current_ids = [stop.attraction_id for stop in all_scheduled_stops]
        completed_ids = set(active_itinerary.completed_attraction_ids)
        with st.form("itinerary_progress_form"):
            marked_complete = st.multiselect(
                "Places already visited", current_ids,
                default=[value for value in active_itinerary.completed_attraction_ids if value in current_ids],
                format_func=lambda value: places_by_id.get(value, {}).get("name_en", value),
            )
            progress_submit = st.form_submit_button("Save trip progress", icon=":material/check_circle:")
        if progress_submit:
            with Session(engine) as session:
                itinerary_service.update_progress(
                    session, session_id, ItineraryProgressUpdate(completed_attraction_ids=marked_complete),
                )
            st.success("Trip progress saved.")
            st.rerun()
        if active_itinerary.completed_stops:
            st.markdown("#### Completed visits")
            for stop in active_itinerary.completed_stops:
                st.caption(f"✓ {stop.name_en} · completed{f' {stop.completed_at:%Y-%m-%d %H:%M}' if stop.completed_at else ''}")
        with st.form("replan_itinerary_form"):
            current_ids = [stop.attraction_id for stop in all_scheduled_stops if stop.attraction_id not in completed_ids]
            removed = st.multiselect("Remove places before replanning", current_ids)
            other_saved = [
                place["id"] for place in selected
                if place["id"] not in current_ids and place["id"] not in completed_ids
                and place["city"].casefold() == active_itinerary.destination_city.casefold()
            ]
            added = st.multiselect("Add saved places", other_saved)
            reason = st.text_input("What changed? (optional)", placeholder="For example, one site is closed today")
            date_min = active_itinerary.start_date
            date_max = date_min + timedelta(days=active_itinerary.trip_days - 1)
            replan_date = st.date_input("Continue plan from", value=min(max(date.today(), date_min), date_max), min_value=date_min, max_value=date_max)
            replan_time = st.time_input("New start time", value=time(9, 0), format="24h")
            replan_submit = st.form_submit_button("Replan itinerary", icon=":material/refresh:")
        if replan_submit:
            changes = ItineraryReplanRequest(
                exclude_attraction_ids=removed,
                include_attraction_ids=added,
                reason=reason or None,
                replan_from_date=replan_date,
                replan_from_time=replan_time,
            )
            with Session(engine) as session:
                active_itinerary = itinerary_service.replan(session, session_id, changes)
            st.rerun()
    if st.button("Ask about these places", icon=":material/chat:"):
        names = ", ".join(p["name_en"] for p in selected)
        st.session_state.pending_prompt = f"Tell me about {names}, including verified opening hours and ticket prices."
        st.session_state.page = "Planner"
        st.rerun()


def admin_page() -> None:
    hero("Operations dashboard", "Monitor traveler activity, itinerary performance, and the sources used for answers.", "admin", "OPERATIONS OVERVIEW")
    window_labels = {"Last 24 hours": 1, "Last 7 days": 7, "Last 30 days": 30, "All time": None}
    filter_left, filter_right = st.columns(2)
    with filter_left:
        selected_window = st.selectbox("Reporting window", list(window_labels), index=2)
    with filter_right:
        selected_type = st.selectbox("Activity type", [
            "All activity", "Chat questions", "Place lookups", "Itinerary plans", "Replans",
        ])
    type_values = {
        "All activity": None, "Chat questions": "chat_qa", "Place lookups": "attraction_lookup",
        "Itinerary plans": "itinerary_plan", "Replans": "itinerary_replan",
    }
    since_days = window_labels[selected_window]
    event_type = type_values[selected_type]
    try:
        with Session(engine) as session:
            summary = analytics_service.summarize(
                session, top_n=8, since_days=since_days, event_type=event_type,
            )
            events = analytics_service.list_events(
                session, since_days=since_days, event_type=event_type, limit=5000,
            )
    except Exception as exc:
        st.error(f"Analytics are unavailable: {exc}")
        return
    plan_count = sum(event.event_type == "itinerary_plan" for event in events)
    replan_count = sum(event.event_type == "itinerary_replan" for event in events)
    active_sessions = len({event.session_id for event in events})
    cols = st.columns(5)
    stats = [
        ("Activity events", summary.total_queries),
        ("Traveler sessions", active_sessions),
        ("Plans generated", plan_count),
        ("Plans replanned", replan_count),
        ("Average response time", f"{summary.average_latency_ms:.0f} ms"),
    ]
    for col_, (label, value) in zip(cols, stats):
        with col_:
            st.markdown(f'<div class="stat-card"><div class="stat-label">{label}</div><div class="stat-value">{value}</div></div>', unsafe_allow_html=True)
    if events:
        data = pd.DataFrame([{
            "timestamp": event.timestamp.replace(tzinfo=None), "event": event.event_type,
            "city": event.city or "Not recorded", "language": event.language,
            "data source": event.data_tier_used, "cache hit": event.cache_hit,
            "latency_ms": event.latency_ms,
        } for event in events])
        chart_left, chart_mid, chart_right = st.columns(3)
        with chart_left:
            daily = data.groupby(data["timestamp"].dt.date).size().reset_index(name="events")
            daily.columns = ["date", "events"]
            fig = px.line(daily, x="date", y="events", markers=True, title="Activity over time")
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10), plot_bgcolor="white")
            st.plotly_chart(fig, width="stretch")
        with chart_mid:
            by_type = data.groupby("event").size().reset_index(name="events").sort_values("events")
            fig = px.bar(by_type, x="events", y="event", orientation="h", title="Activity by type")
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10))
            st.plotly_chart(fig, width="stretch")
        with chart_right:
            tiers = data.groupby("data source").size().reset_index(name="events")
            fig = px.pie(tiers, names="data source", values="events", title="Answer data sources", hole=.55)
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10))
            st.plotly_chart(fig, width="stretch")
        secondary_left, secondary_right = st.columns(2)
        with secondary_left:
            st.markdown("### Language use")
            st.dataframe(pd.DataFrame([{"Language": key, "Events": value} for key, value in summary.language_distribution.items()]), width="stretch", hide_index=True)
            st.markdown("### Top destinations")
            st.dataframe(pd.DataFrame([item.model_dump() for item in summary.top_cities]), width="stretch", hide_index=True)
        with secondary_right:
            st.markdown("### Most referenced places")
            st.dataframe(pd.DataFrame([item.model_dump() for item in summary.top_attractions]), width="stretch", hide_index=True)
            cache_col, hit_col = st.columns(2)
            cache_col.metric("Cache hit rate", f"{summary.cache_hit_rate_pct:.1f}%")
            hit_col.metric("Tracked attractions", len(load_attractions()))
        st.markdown("### Recent activity")
        # Session IDs and user messages are intentionally omitted from this admin view.
        st.dataframe(data.head(100), width="stretch", hide_index=True)
    else:
        st.info("No events match the selected reporting window and activity type yet.")


def about_page() -> None:
    hero("A smarter way to experience Egypt", "RehlaGuide helps travelers discover places, local experiences, and personalized journeys with grounded information.", "about", "ABOUT REHLAGUIDE")
    cols = st.columns(4)
    for col_, title, text in zip(cols, ["Reliable information", "AI-powered planning", "Multilingual support", "All of Egypt"], ["Verified operational details for confident travel planning.", "Personalized recommendations shaped around interests and time.", "English and Arabic with cultural awareness.", "Historical sites, restaurants, beaches, and local experiences."]):
        with col_:
            st.markdown(f'<div class="info-card"><div class="feature-icon">✦</div><h3>{title}</h3><p>{text}</p></div>', unsafe_allow_html=True)
    st.markdown("### Our commitment to reliable information")
    good, caution = st.columns(2)
    with good:
        st.markdown('<div class="trust-box"><h3>Verified operational information</h3><p>Opening hours, prices, visit durations, and status data come from structured verified records and can be used for planning.</p></div>', unsafe_allow_html=True)
    with caution:
        st.markdown('<div class="warning-box"><h3>Supplementary information</h3><p>Historical and cultural content from the Tier 2 catalog is clearly marked and has no verified operational details.</p></div>', unsafe_allow_html=True)


def main() -> None:
    inject_styles()
    query_session_id = st.query_params.get("session_id")
    session_id = query_session_id or st.session_state.get("conversation_session_id") or uuid.uuid4().hex
    if not query_session_id:
        st.query_params["session_id"] = session_id
    if st.session_state.get("conversation_session_id") != session_id:
        st.session_state.conversation_session_id = session_id
        st.session_state.planner_messages = []
        st.session_state.loaded_conversation_session = None
        with Session(engine) as session:
            conversation_state = conversation_service.get_state(session, session_id)
            saved_place_ids = itinerary_service.list_saved_places(session, session_id)
        st.session_state.trip_ids = set(saved_place_ids)
        saved_language = conversation_state.profile.preferred_language if conversation_state.profile else None
        if saved_language:
            st.session_state.language_selector = "العربية" if saved_language == "ar" else "English"
        for key in (
            "planner_destination", "planner_duration", "planner_travelers",
            "planner_interests", "planner_pace", "planner_budget",
        ):
            st.session_state.pop(key, None)
    st.session_state.setdefault("page", "Home")
    st.session_state.setdefault("trip_ids", set())
    st.session_state.setdefault("planner_messages", [])
    topbar()
    page = st.session_state.page
    if page == "Home":
        home_page()
    elif page == "Explore":
        explore_page()
    elif page == "Destinations":
        destinations_page()
    elif page == "Food":
        food_page()
    elif page == "Planner":
        planner_page()
    elif page == "Trip":
        trip_page()
    elif page == "Admin":
        admin_page()
    else:
        about_page()


if __name__ == "__main__":
    main()
