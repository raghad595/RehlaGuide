from __future__ import annotations

import base64
import html
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import folium
import pandas as pd
import plotly.express as px
import streamlit as st
from sqlmodel import Session, col, select
from streamlit_folium import st_folium

from app.db.database import engine, init_db
from app.models import Attraction, AnalyticsEvent
from app.services import analytics_service, llm_service, rag_service


ROOT = Path(__file__).resolve().parents[1]
PHOTO_DIR = ROOT / "ui_ux_photos"
PHOTO_MAP = {
    "home": PHOTO_DIR / "IMG-20261030-WA0007.jpg",
    "explore": PHOTO_DIR / "IMG-20261030-WA0004.jpg",
    "destinations": PHOTO_DIR / "IMG-20261030-WA0005.jpg",
    "food": PHOTO_DIR / "IMG-20261030-WA0006.jpg",
    "planner": PHOTO_DIR / "IMG-20261030-WA0008.jpg",
    "admin": PHOTO_DIR / "IMG-20261030-WA0009.jpg",
    "about": PHOTO_DIR / "IMG-20261030-WA0010.jpg",
}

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
        header[data-testid="stHeader"] { background: rgba(255,255,255,.94); }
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
        div[data-testid="stMetric"] { background:white; border:1px solid var(--line); padding:1rem; border-radius:1rem; }
        </style>
        """,
        unsafe_allow_html=True,
    )



def topbar() -> None:
    left, nav, right = st.columns([2.4, 4.4, 2.5], vertical_alignment="center")

    with left:
        st.markdown(
            '<div class="brand"><div class="brand-mark">✦</div>'
            '<div>Rehla<span style="color:#e59a25">Guide</span>'
            '<small>Explore Egypt, Smarter.</small></div></div>',
            unsafe_allow_html=True
        )

    with nav:
        labels = ["Home", "Explore Places", "AI Trip Planner",
                  "Destinations", "Restaurants & Cafés", "About"]

        cols = st.columns(6)

        for col_, label in zip(cols, labels):
            with col_:
                if st.button(label, key=f"nav_{label}", use_container_width=True):
                    st.session_state.page = {
                        "Home": "Home",
                        "Explore Places": "Explore",
                        "AI Trip Planner": "Planner",
                        "Destinations": "Destinations",
                        "Restaurants & Cafés": "Food",
                        "About": "About",
                    }[label]
                    st.rerun()

    with right:
        language = st.selectbox(
            "Language",
            ["English", "العربية"],
            label_visibility="collapsed",
            key="language_selector"
        )

        st.session_state.language = "ar" if language == "العربية" else "en"



def hero(title: str, subtitle: str, photo_key: str, eyebrow: str = "YOUR AI TRAVEL COMPANION FOR EGYPT") -> None:
    image = image_data(PHOTO_MAP[photo_key])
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


def place_card(place: Dict[str, Any], image_key: str = "explore") -> None:
    status = "verified" if place.get("is_open", True) else "unverified"
    status_label = "✓ Verified" if status == "verified" else "! Closed"
    image = image_data(PHOTO_MAP[image_key])
    with st.container(border=True):
        if image:
            st.markdown(f'<div class="card-image" style="background-image:url(\'{image}\');"></div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="feature-icon">✦</div>', unsafe_allow_html=True)
        st.markdown(f'<span class="pill {status}">{status_label}</span><h3>{html.escape(place["name_en"])}</h3>', unsafe_allow_html=True)
        st.markdown(f'<div class="place-meta">📍 {html.escape(place["city"])} · ⏱ {place["duration"]} min</div>', unsafe_allow_html=True)
        if place.get("closure_reason"):
            st.markdown(f'<div class="status-note">{html.escape(place["closure_reason"])}</div>', unsafe_allow_html=True)
        a, b = st.columns(2)
        with a:
            st.button("View details", key=f"detail_{place['id']}", use_container_width=True)
        with b:
            if st.button("＋ Add to trip", key=f"trip_{place['id']}", use_container_width=True, type="primary"):
                st.session_state.trip_ids.add(place["id"])
                st.toast(f"Added {place['name_en']} to your trip")


def category_row() -> None:
    categories = ["All places", "Historical sites", "Museums", "Restaurants", "Cafés", "Shopping", "Parks & Nature", "Beaches", "Religious sites", "Local experiences"]
    cols = st.columns(5)
    for col_, category in zip(cols * 2, categories):
        with col_:
            st.button(category, key=f"category_{category}", use_container_width=True)


def home_page() -> None:
    hero("Discover Egypt, Your Way.", "Plan personalized trips with historical sites, museums, restaurants, cafés, and unique local experiences, all in one place.", "home")
    left, right = st.columns([1.4, 1])
    with left:
        st.markdown("### Tell RehlaGuide about your dream trip")
        prompt = st.text_input("Dream trip", placeholder="e.g. Plan a 3-day trip to Cairo with pyramids and local food", label_visibility="collapsed")
        if st.button("✈ Start planning your trip", type="primary"):
            st.session_state.page = "Planner"
            if prompt:
                st.session_state.pending_prompt = prompt
            st.rerun()
    with right:
        st.markdown('<div class="trust-box"><b>Reliable information</b><br><span>Verified operational details are clearly separated from supplementary historical information.</span></div>', unsafe_allow_html=True)
    category_row()
    section_title("Featured experiences in Egypt", "Handpicked places from the verified attraction catalog.", "See all")
    places = load_attractions()[:5]
    cols = st.columns(5)
    for col_, place in zip(cols, places):
        with col_:
            place_card(place, "home")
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
    fmap = folium.Map(location=center, zoom_start=5, tiles="CartoDB positron")
    for place in places:
        color = "green" if place.get("is_open", True) else "orange"
        folium.Marker([place["lat"], place["lon"]], tooltip=place["name_en"], popup=f"{place['name_en']} · {place['city']}", icon=folium.Icon(color=color, icon="info-sign")).add_to(fmap)
    st_folium(fmap, use_container_width=True, height=height, returned_objects=[])


def explore_page(title: str = "Explore Egypt's wonders", photo_key: str = "explore") -> None:
    hero(title, "Discover historical sites, museums, restaurants, cafés, beaches, and local experiences.", photo_key, "EXPLORE PLACES")
    places = load_attractions()
    with st.sidebar:
        st.markdown("### Filters")
        city = st.selectbox("Region or city", ["All"] + sorted({p["city"] for p in places}))
        category = st.selectbox("Category", ["All"] + sorted({p["category"] for p in places}))
        maximum = st.slider("Maximum visit duration", 30, 480, 480, step=30)
        verified_only = st.checkbox("Open places only", value=False)
    filtered = [p for p in places if (city == "All" or city.lower() in p["city"].lower()) and (category == "All" or category.lower() in p["category"].lower()) and p["duration"] <= maximum and (not verified_only or p["is_open"])]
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
                    place_card(place, photo_key)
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
            st.markdown(f'<div class="place-card"><div class="feature-icon">🍽</div><span class="pill blue">Local experience</span><h3>{name}</h3><div class="place-meta">{category}</div><p>{description}</p></div>', unsafe_allow_html=True)


def ask_chat(message: str) -> Optional[Dict[str, Any]]:
    try:
        with Session(engine) as session:
            result = rag_service.retrieve(message, rag_service.detect_language(message), session)
            answer, provider = llm_service.generate_answer(result)
            return {"answer": answer, "provider": provider, "tier": result.tier, "attractions": result.attractions}
    except Exception as exc:
        st.error(f"The grounded assistant is unavailable: {exc}")
        return None


def planner_page() -> None:
    hero("AI Trip Planner", "Tell RehlaGuide what you are looking for and shape a personalized Egyptian journey.", "planner", "YOUR DREAM TRIP, PLANNED WITH AI")
    left, center, right = st.columns([1.05, 2.05, 1.15])
    with left:
        st.markdown("### Plan your trip")
        destination = st.selectbox("Destination", ["Cairo", "Giza", "Luxor", "Alexandria", "Aswan", "Fayoum", "South Sinai", "Red Sea"])
        duration = st.slider("Duration", 1, 14, 3)
        travelers = st.number_input("Travelers", 1, 20, 2)
        interests = st.multiselect("Interests", ["History", "Museums", "Local food", "Cafés", "Beaches", "Nature", "Shopping"], ["History"])
        pace = st.select_slider("Pace", options=["Relaxed", "Moderate", "Packed"], value="Moderate")
        budget = st.selectbox("Budget", ["Low", "Medium", "High"])
        st.markdown('<div class="info-card"><b>Current planning support</b><p>The assistant can answer grounded attraction questions now. Itinerary generation is the next backend phase.</p></div>', unsafe_allow_html=True)
    with center:
        st.markdown("### RehlaGuide assistant")
        if "planner_messages" not in st.session_state:
            st.session_state.planner_messages = []
        for msg in st.session_state.planner_messages:
            bubble = "chat-user" if msg["role"] == "user" else "chat-assistant"
            st.markdown(f'<div class="chat-bubble {bubble}">{html.escape(msg["content"]).replace(chr(10), "<br>")}</div>', unsafe_allow_html=True)
        default = st.session_state.pop("pending_prompt", "")
        prompt = st.chat_input("Ask about a place, price, opening hour, or your trip")
        if default and not prompt:
            prompt = default
        if prompt:
            st.session_state.planner_messages.append({"role": "user", "content": prompt})
            with st.spinner("Checking verified information..."):
                response = ask_chat(prompt)
            if response:
                st.session_state.planner_messages.append({"role": "assistant", "content": response["answer"]})
            st.rerun()
        if not st.session_state.planner_messages:
            st.markdown('<div class="info-card"><h3>Start with a question</h3><p>Try “What are the ticket prices for the Egyptian Museum in Tahrir?” or ask about opening hours for Karnak Temple.</p></div>', unsafe_allow_html=True)
    with right:
        st.markdown("### Trip summary")
        st.markdown(f'<div class="stat-card"><div class="stat-label">Destination</div><div class="stat-value">{destination}</div><div class="place-meta">{duration} days · {travelers} travelers</div></div>', unsafe_allow_html=True)
        st.markdown('<div class="info-card"><h3>Preferences</h3><p>' + " · ".join(interests or ["Flexible interests"]) + f"<br>{pace} pace · {budget} budget</p></div>", unsafe_allow_html=True)
        st.markdown('<div class="trust-box"><b>Verified information</b><br><span>Opening hours and prices shown by the assistant come from the verified catalog.</span></div>', unsafe_allow_html=True)


def admin_page() -> None:
    hero("Welcome, Admin", "A quick overview of RehlaGuide activity, coverage, and data quality.", "admin", "OPERATIONS OVERVIEW")
    try:
        with Session(engine) as session:
            summary = analytics_service.summarize(session, top_n=5)
            events = session.exec(select(AnalyticsEvent).order_by(AnalyticsEvent.timestamp)).all()
    except Exception as exc:
        st.error(f"Analytics are unavailable: {exc}")
        return
    cols = st.columns(4)
    stats = [("AI questions", summary.total_queries), ("Cache hit rate", f"{summary.cache_hit_rate_pct:.1f}%"), ("Average latency", f"{summary.average_latency_ms:.0f} ms"), ("Tracked attractions", len(load_attractions()))]
    for col_, (label, value) in zip(cols, stats):
        with col_:
            st.markdown(f'<div class="stat-card"><div class="stat-label">{label}</div><div class="stat-value">{value}</div></div>', unsafe_allow_html=True)
    if events:
        data = pd.DataFrame([{"date": event.timestamp.date(), "event": event.event_type, "language": event.language, "tier": event.data_tier_used} for event in events])
        chart_left, chart_right = st.columns(2)
        with chart_left:
            daily = data.groupby("date").size().reset_index(name="queries")
            fig = px.line(daily, x="date", y="queries", markers=True, title="Questions over time")
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10), plot_bgcolor="white")
            st.plotly_chart(fig, use_container_width=True)
        with chart_right:
            fig = px.pie(data, names="tier", title="Verified versus supplementary responses", hole=.55)
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10))
            st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("Analytics will appear after the first attraction lookup or chat request.")
    st.markdown("### Top destinations")
    st.dataframe(pd.DataFrame([item.model_dump() for item in summary.top_cities]), use_container_width=True, hide_index=True)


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
    if "page" not in st.session_state:
        st.session_state.page = "Home"
    if "trip_ids" not in st.session_state:
        st.session_state.trip_ids = set()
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
    elif page == "Admin":
        admin_page()
    else:
        about_page()


if __name__ == "__main__":
    main()
