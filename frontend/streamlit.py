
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
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")

import folium
import pandas as pd
import plotly.express as px
import streamlit as st
from sqlmodel import Session, col, select
from streamlit_folium import st_folium

from app.db.database import engine, init_db
from app.models import Attraction, AnalyticsEvent, CommunityPlace
from app.schemas import (
    ChatRequest, ItineraryGenerateRequest, ItineraryProgressUpdate, ItineraryReplanRequest,
    TravelerCounts, TripCostInput, TravelerProfileUpdate,
)
from app.services import analytics_service, community_place_service, conversation_service, itinerary_service, restaurant_service
from app.services.attraction_service import load_details
from frontend.backend_client import send_chat
from frontend.ui_helpers import layout_direction, localized_place_name, navigation_labels, page_for_navigation
from frontend.i18n import translate, translate_dynamic, translate_markup, translate_ui_text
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


def tx(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    language = st.session_state.get("language", "en")
    if language != "ar":
        return value
    return translate_ui_text(value, language)


def ui_widget(method: str, *args, **kwargs):
    language = st.session_state.get("language", "en")
    localized_args = list(args)
    if localized_args and isinstance(localized_args[0], str):
        localized_args[0] = tx(localized_args[0])
    for key in ("label", "placeholder", "help"):
        if isinstance(kwargs.get(key), str):
            kwargs[key] = tx(kwargs[key])
    if method in {"selectbox", "multiselect", "radio", "pills", "select_slider"}:
        formatter = kwargs.get("format_func")
        if formatter is None:
            kwargs["format_func"] = lambda value: translate(str(value), language)
        else:
            kwargs["format_func"] = lambda value, fn=formatter: tx(fn(value))
    return getattr(st, method)(*localized_args, **kwargs)


def ui_markdown(body, *args, **kwargs):
    if isinstance(body, str):
        language = st.session_state.get("language", "en")
        body = translate_dynamic(body, language)
        body = translate(body, language)
        body = translate_markup(body, language)
    return st.markdown(body, *args, **kwargs)


def ui_caption(body, *args, **kwargs):
    return ui_widget("caption", tx(body), *args, **kwargs)


def ui_info(body, *args, **kwargs):
    return ui_widget("info", tx(body), *args, **kwargs)


def ui_warning(body, *args, **kwargs):
    return ui_widget("warning", tx(body), *args, **kwargs)


def ui_error(body, *args, **kwargs):
    return ui_widget("error", tx(body), *args, **kwargs)


def ui_success(body, *args, **kwargs):
    return ui_widget("success", tx(body), *args, **kwargs)


def ui_toast(body, *args, **kwargs):
    return ui_widget("toast", tx(body), *args, **kwargs)


def ui_write(body, *args, **kwargs):
    return ui_widget("write", tx(body), *args, **kwargs)


def ui_button(label, *args, **kwargs):
    return ui_widget("button", tx(label), *args, **kwargs)


def ui_form_submit_button(label, *args, **kwargs):
    return ui_widget("form_submit_button", tx(label), *args, **kwargs)


def ui_selectbox(label, *args, **kwargs):
    return ui_widget("selectbox", tx(label), *args, **kwargs)


def ui_multiselect(label, *args, **kwargs):
    return ui_widget("multiselect", tx(label), *args, **kwargs)


def ui_pills(label, *args, **kwargs):
    return ui_widget("pills", tx(label), *args, **kwargs)


def ui_radio(label, *args, **kwargs):
    return ui_widget("radio", tx(label), *args, **kwargs)


def ui_select_slider(label, *args, **kwargs):
    return ui_widget("select_slider", tx(label), *args, **kwargs)


def ui_slider(label, *args, **kwargs):
    return ui_widget("slider", tx(label), *args, **kwargs)


def ui_number_input(label, *args, **kwargs):
    return ui_widget("number_input", tx(label), *args, **kwargs)


def ui_text_input(label, *args, **kwargs):
    return ui_widget("text_input", tx(label), *args, **kwargs)


def ui_text_area(label, *args, **kwargs):
    return ui_widget("text_area", tx(label), *args, **kwargs)


def ui_chat_input(placeholder=None, *args, **kwargs):
    return ui_widget("chat_input", tx(placeholder) if placeholder else placeholder, *args, **kwargs)


def ui_checkbox(label, *args, **kwargs):
    return ui_widget("checkbox", tx(label), *args, **kwargs)


def ui_date_input(label, *args, **kwargs):
    return ui_widget("date_input", tx(label), *args, **kwargs)


def ui_time_input(label, *args, **kwargs):
    return ui_widget("time_input", tx(label), *args, **kwargs)


def ui_metric(label, *args, **kwargs):
    return ui_widget("metric", tx(label), *args, **kwargs)


def ui_link_button(label, *args, **kwargs):
    return ui_widget("link_button", tx(label), *args, **kwargs)


def ui_title(body, *args, **kwargs):
    return ui_widget("title", tx(body), *args, **kwargs)


def ui_header(body, *args, **kwargs):
    return ui_widget("header", tx(body), *args, **kwargs)


def ui_subheader(body, *args, **kwargs):
    return ui_widget("subheader", tx(body), *args, **kwargs)


def ui_dialog(title, *args, **kwargs):
    return st.dialog(tx(title), *args, **kwargs)


def place_display_name(place: Dict[str, Any]) -> str:
    return localized_place_name(
        place.get("name_en"), place.get("name_ar"), st.session_state.get("language")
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
    direction = layout_direction(st.session_state.get("language"))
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
        button[kind="primary"], button[data-testid="stBaseButton-primary"] {
            background:var(--navy) !important; color:#fff !important; border-color:var(--navy) !important;
            -webkit-text-fill-color:#fff !important; opacity:1 !important;
        }
        button[kind="primary"] *, button[data-testid="stBaseButton-primary"] * {
            color:#fff !important; fill:#fff !important; -webkit-text-fill-color:#fff !important; opacity:1 !important;
        }
        div[data-testid="stMetric"] { background:white; border:1px solid var(--line); padding:1rem; border-radius:1rem; }
        [data-testid="stAppViewContainer"] { direction:ltr; }
        [data-testid="stMain"] .block-container, [data-testid="stSidebar"] .block-container { direction:__DIRECTION__; }
        [data-testid="stAppViewContainer"] [data-testid="stMarkdownContainer"], [data-testid="stAppViewContainer"] label { text-align:__ALIGN__; }
        [data-testid="stAppViewContainer"] input, [data-testid="stAppViewContainer"] textarea { direction:__DIRECTION__; text-align:__ALIGN__; }
        </style>
        """.replace("__DIRECTION__", direction).replace("__ALIGN__", "right" if direction == "rtl" else "left"),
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
    selected = st.session_state.get("nav_page")

    if not selected:
        return

    canonical = page_for_navigation(
        selected,
        st.session_state.get("language", "en")
    )

    if canonical not in NAV_PAGES:
        return

    st.session_state.page = NAV_PAGES[canonical]


def topbar() -> None:
    left, right = st.columns([3, 1.5], vertical_alignment="center")

    with left:
        ui_markdown(
            '<div class="brand"><div class="brand-mark">✦</div>'
            '<div>Rehla<span style="color:#e59a25">Guide</span>'
            '<small>Explore Egypt, Smarter.</small></div></div>',
            unsafe_allow_html=True
        )

    with right:
        language = ui_selectbox(
            "Chat answer language",
            ["English", "العربية"],
            label_visibility="collapsed",
            key="language_selector"
        )

        st.session_state.language = (
            "ar" if language == "العربية" else "en"
        )

        ui_caption(
            "يغيّر هذا الاختيار لغة الواجهة واتجاهها ولغة إجابات المحادثة."
            if st.session_state.language == "ar"
            else "Choose Arabic or English for the interface direction and chat answers."
        )

    labels = navigation_labels(
        st.session_state.get("language", "en")
    )

    current_page = st.session_state.get("page", "Home")

    selected_nav = next(
        (
            label
            for label, page in NAV_PAGES.items()
            if page == current_page
        ),
        "Home"
    )

    # Initialize navigation state if missing or invalid.
    if st.session_state.get("nav_page") not in NAV_PAGES:
        st.session_state.nav_page = selected_nav

    ui_pills(
        "Main navigation",
        list(NAV_PAGES),
        key="nav_page",
        format_func=lambda label: labels[label],
        on_change=sync_page_from_navigation,
        width="stretch",
        wrap=True,
        label_visibility="collapsed",
    )



def hero(title: str, subtitle: str, photo_key: str, eyebrow: str = "YOUR AI TRAVEL COMPANION FOR EGYPT") -> None:
    image = cached_image_data(str(PHOTO_MAP[photo_key]))
    style = f"background-image:url('{image}');" if image else "background:linear-gradient(120deg,#0b356e,#2d79cf);"
    # The photo is a multi-megabyte data URI; never scan it through the text translator.
    ui_title = html.escape(tx(title))
    ui_subtitle = html.escape(tx(subtitle))
    ui_eyebrow = html.escape(tx(eyebrow))
    st.markdown(
        f'<section class="hero" style="{style}"><div><div class="eyebrow">{ui_eyebrow}</div><h1>{ui_title}</h1><p>{ui_subtitle}</p></div></section>',
        unsafe_allow_html=True,
    )


def section_title(title: str, caption: str = "", action: Optional[str] = None) -> None:
    left, right = st.columns([4, 1])
    with left:
        ui_markdown(f'<div class="section-row"><div><h2>{html.escape(title)}</h2><p class="section-caption">{html.escape(caption)}</p></div></div>', unsafe_allow_html=True)
    with right:
        if action and ui_button(action, key=f"action_{title}"):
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
            ui_toast(f"Removed {place_name} from My trip")
        else:
            itinerary_service.save_place(session, session_id, attraction_id)
            st.session_state.trip_ids.add(attraction_id)
            ui_toast(f"Added {place_name} to My trip")


def place_card(place: Dict[str, Any]) -> None:
    status = "verified" if place.get("is_open", True) else "unverified"
    status_label = "✓ Open" if status == "verified" else "! Closed"
    with st.container(border=True):
        photo = PLACE_PHOTOS.get(place["id"])
        if photo:
            st.image(commons_image_url(photo), width="stretch", alt=f"{place_display_name(place)} in {tx(place['city'])}")
            ui_caption(f"[Photo source and license · Wikimedia Commons]({commons_source_url(photo)})")
        else:
            ui_markdown('<div class="feature-icon">✦</div>', unsafe_allow_html=True)
        ui_markdown(f'<span class="pill {status}">{status_label}</span><h3>{html.escape(place_display_name(place))}</h3>', unsafe_allow_html=True)
        duration_label = "Full-day destination" if place["duration"] >= 1440 else f"about {place['duration']} min"
        ui_markdown(f'<div class="place-meta">📍 {html.escape(tx(place["city"]))} · ⏱ {html.escape(tx(duration_label))}</div>', unsafe_allow_html=True)
        if place.get("closure_reason"):
            ui_markdown(f'<div class="status-note">{html.escape(place["closure_reason"])}</div>', unsafe_allow_html=True)
        a, b = st.columns(2)
        with a:
            if ui_button("View details", key=f"detail_{place['id']}", width="stretch"):
                show_attraction_details(place["id"])
        with b:
            selected = place["id"] in st.session_state.trip_ids
            label = "Remove from My trip" if selected else "Add to My trip"
            if ui_button(label, key=f"trip_{place['id']}", width="stretch", type="primary"):
                toggle_trip_place(place["id"], place_display_name(place))
                st.rerun()


def community_place_card(place: Dict[str, Any]) -> None:
    """Render community records in the catalog grid while preserving their source status."""
    place_id = place.get("place_id") or itinerary_service.community_place_id_from_trip_id(place["id"])
    trip_id = itinerary_service.community_trip_id(place_id)
    name = place.get("name") or place.get("name_en") or place.get("name_ar") or "Unnamed place"
    category_label = place["category"].replace("_", " ").title()
    with st.container(border=True):
        ui_markdown(
            '<span class="pill unverified">Community listed · not verified</span>'
            f'<h3>{html.escape(name)}</h3>',
            unsafe_allow_html=True,
        )
        ui_markdown(
            f'<div class="place-meta">📍 {html.escape(tx(place["city"]))} · '
            f'{html.escape(tx(category_label))}</div>',
            unsafe_allow_html=True,
        )
        details = []
        if place.get("cuisine"):
            details.append(f"Cuisine: {place['cuisine']}")
        if place.get("meals"):
            details.append("Meal service tagged: " + ", ".join(place["meals"]))
        if place.get("opening_hours"):
            details.append(f"Community-listed hours: {place['opening_hours']}")
        if place.get("address"):
            details.append(place["address"])
        if details:
            ui_caption(" · ".join(details))
        details_col, trip_col = st.columns(2)
        with details_col:
            if ui_button("View details", key=f"community_detail_{trip_id}", width="stretch"):
                show_community_place_details(place_id)
        with trip_col:
            selected = trip_id in st.session_state.trip_ids
            label = "Remove from My trip" if selected else "Add to My trip"
            if ui_button(label, key=f"community_trip_{trip_id}", width="stretch", type="primary"):
                toggle_trip_place(trip_id, name)
                st.rerun()


@ui_dialog("Attraction details", width="large")
def show_attraction_details(attraction_id: str) -> None:
    with Session(engine) as session:
        records = load_details(session, [attraction_id])
    if not records:
        ui_error("This attraction is not available in the local catalog.")
        return
    detail = records[0]
    detail_name = localized_place_name(detail.name_en, detail.name_ar, st.session_state.get("language"))
    ui_subheader(detail_name)
    ui_caption(f"{detail_name} · {tx(detail.city)} · {tx(detail.category)}")
    if not detail.is_open:
        ui_warning(f"Currently closed: {detail.closure_reason or 'reason not specified'}")
    if detail.visit_duration_minutes >= 1440:
        ui_write("Suggested visit: Full-day destination; time depends on the activities you choose.")
    else:
        ui_write(f"Suggested visit: about {detail.visit_duration_minutes} minutes")
    if detail.official_url:
        ui_link_button("Open official site", detail.official_url)
    ui_markdown("**Opening hours**")
    if detail.opening_hours:
        for hours in detail.opening_hours:
            ui_write(f"{tx(hours.area_or_session)}: {tx(hours.opening_days_raw)}, {hours.opening_hour_raw}–{hours.closing_hour_raw}")
    else:
        ui_caption("No opening-hours record is available.")
    ui_markdown("**Ticket prices**")
    if detail.ticket_prices:
        for ticket in detail.ticket_prices:
            ui_write(f"{tx(ticket.ticket_type)}: {tx('locals')} {ticket.price_for_locals_raw}; {tx('visitors')} {ticket.price_for_foreigners_raw}")
    else:
        ui_caption("No ticket-price record is available.")
    selected = attraction_id in st.session_state.trip_ids
    action_label = "Remove from My trip" if selected else "Add to My trip"
    action_icon = ":material/remove:" if selected else ":material/add:"
    if ui_button(action_label, icon=action_icon, key=f"dialog_trip_{attraction_id}"):
        toggle_trip_place(attraction_id, detail.name_en)
        st.rerun()


@ui_dialog("Place details", width="large")
def show_community_place_details(place_id: str) -> None:
    with Session(engine) as session:
        place = session.get(CommunityPlace, place_id)
    if place is None:
        ui_error("This community place is no longer in the local catalog. Refresh this destination to update its listings.")
        return
    ui_subheader(localized_place_name(place.name, place.name_ar, st.session_state.get("language")))
    ui_caption(f"{tx(place.city)} · {tx(place.category.replace('_', ' ').title())} · community listed, not independently verified")
    if place.address:
        ui_write(f"Address: {place.address}")
    if place.cuisine:
        ui_write(f"Cuisine: {place.cuisine}")
    if place.meals:
        ui_write("Meal service tagged: " + ", ".join(place.meals))
    if place.opening_hours:
        ui_write(f"Community-listed hours: {place.opening_hours}")
    else:
        ui_write("Opening hours are not available in the community record.")
    ui_caption(
        "Ticket or entry fees have not been verified."
        if place.category not in {"restaurant", "cafe"}
        else "Food and drink prices are not included in this place record."
    )
    ui_caption(f"Coordinates: {place.latitude:.6f}, {place.longitude:.6f}")
    ui_caption("© OpenStreetMap contributors · Community data may be incomplete or out of date.")
    if place.website:
        ui_link_button("Open venue website", place.website, key=f"community_website_{place_id}")
    trip_id = itinerary_service.community_trip_id(place.place_id)
    selected = trip_id in st.session_state.trip_ids
    action = "Remove from My trip" if selected else "Add to My trip"
    if ui_button(action, type="primary", key=f"community_dialog_trip_{trip_id}"):
        toggle_trip_place(trip_id, place.name)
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
    picked = ui_pills("Browse the verified catalog", categories, key="home_category")
    if picked and picked != st.session_state.get("home_category_applied"):
        st.session_state.home_category_applied = picked
        st.session_state.pending_explore_category = category_map[picked]
        st.session_state.page = "Explore"
        st.rerun()


def home_page() -> None:
    hero("Discover Egypt, Your Way.", "Plan personalized trips with historical sites, museums, restaurants, cafés, and unique local experiences, all in one place.", "home")
    left, right = st.columns([1.4, 1])
    with left:
        ui_markdown("### Tell RehlaGuide about your dream trip")
        prompt = ui_text_input(
            "Dream trip", placeholder="e.g. Plan a 3-day trip to Cairo with pyramids and local food",
            label_visibility="collapsed", key="home_dream_trip",
        )
        start_col, ask_col = st.columns(2)
        with start_col:
            if ui_button("Start planning your trip", type="primary", width="stretch", icon=":material/map:"):
                st.session_state.page = "Trip" if st.session_state.trip_ids else "Explore"
                st.rerun()
        with ask_col:
            if ui_button("Ask the assistant", width="stretch", icon=":material/chat:"):
                if prompt.strip():
                    st.session_state.pending_prompt = prompt.strip()
                    st.session_state.page = "Planner"
                    st.rerun()
                ui_info("Describe your trip above, then ask the assistant.")
    with right:
        ui_markdown('<div class="trust-box"><b>Reliable information</b><br><span>Verified operational details are clearly separated from supplementary historical information.</span></div>', unsafe_allow_html=True)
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
            ui_markdown(f'<div class="info-card"><span class="pill blue">{number}</span><h3>{title}</h3><p>{text}</p></div>', unsafe_allow_html=True)
    ui_markdown('<div class="footer"><h2>Ready to explore Egypt?</h2><p>Discover places, ask grounded questions, and shape a journey around the way you want to travel.</p></div>', unsafe_allow_html=True)


def map_view(places: List[Dict[str, Any]], height: int = 450) -> None:
    if not places:
        ui_info("No mapped places match the current filters.")
        return
    center = [sum(p["lat"] for p in places) / len(places), sum(p["lon"] for p in places) / len(places)]
    fmap = folium.Map(location=center, zoom_start=5, tiles="OpenStreetMap")
    for place in places:
        color = "blue" if place.get("is_community") else ("green" if place.get("is_open", True) else "orange")
        name = place_display_name(place)
        city_label = tx(place["city"])
        source_label = " · OpenStreetMap community data" if place.get("is_community") else " · verified catalog"
        folium.Marker([place["lat"], place["lon"]], tooltip=name,
                      popup=f"{name} · {city_label}{source_label}",
                      icon=folium.Icon(color=color, icon="info-sign")).add_to(fmap)
    st_folium(fmap, use_container_width=True, height=height, returned_objects=[])


def explore_page(title: str = "Explore Egypt's wonders", photo_key: str = "explore") -> None:
    hero(title, "Discover historical sites, museums, restaurants, cafés, beaches, and local experiences.", photo_key, "EXPLORE PLACES")
    places = load_attractions()
    left, main, right = st.columns([1.2, 2.55, 1.35])
    with left:
        ui_markdown("### Filters")
        city = ui_selectbox("Region or city", ["All"] + sorted({p["city"] for p in places}), key="explore_city")
        categories = ["All"] + sorted({p["category"] for p in places})
        pending_category = st.session_state.pop("pending_explore_category", None)
        if pending_category in categories:
            st.session_state.explore_category = pending_category
        elif "explore_category" not in st.session_state:
            st.session_state.explore_category = "All"
        category = ui_selectbox("Category", categories, key="explore_category")
        maximum = ui_slider("Maximum visit duration", 30, 1440, 1440, step=30, key="explore_max_duration")
        open_only = ui_checkbox("Open places only", value=False, key="explore_open_only")
        search = ui_text_input("Search places", type="search", placeholder="Name or city", key="explore_search")
    filtered = [p for p in places if (city == "All" or city.lower() in p["city"].lower()) and (category == "All" or category.lower() in p["category"].lower()) and p["duration"] <= maximum and (not open_only or p["is_open"]) and (not search or search.casefold() in f"{p['name_en']} {p['name_ar']} {p['city']}".casefold())]
    with left:
        ui_caption(f"{len(filtered)} places match your choices.")
    with main:
        ui_markdown(f"### Showing {len(filtered)} places")
        for start in range(0, len(filtered), 3):
            cols = st.columns(3)
            for col_, place in zip(cols, filtered[start:start + 3]):
                with col_:
                    place_card(place)
    with right:
        ui_markdown("### Map view")
        map_view(filtered, 360)
        ui_markdown('<div class="warning-box"><b>Information status</b><br><span>Green badges represent operational records from the verified catalog. Supplementary sites are historical-only.</span></div>', unsafe_allow_html=True)


def destinations_page() -> None:
    hero("Destinations", "Explore verified attractions and community-listed food, cafés, and coastal places.", "destinations", "CITY GUIDE")
    with st.form("destination_search_form"):
        col_city, col_category, col_search = st.columns([1.2, 1, 1.5])
        with col_city:
            city = ui_selectbox("City or destination", list(community_place_service.CITY_CENTERS))
        with col_category:
            category = ui_selectbox("Place type", ["all", "restaurant", "cafe", "beach", "attraction", "historic_site"])
        with col_search:
            search_text = ui_text_input("Search name, cuisine, or meal", max_chars=100)
        submitted = ui_form_submit_button("Load destination places", type="primary", icon=":material/travel_explore:")

    if submitted:
        key = f"destination_community_{city}"
        st.session_state.pop(key, None)
        with st.spinner("Refreshing community place listings…"):
            try:
                response = community_place_service.search_places(city, "all", refresh=True)
                st.session_state[key] = response.model_dump(mode="json")
                st.session_state["destination_selected_city"] = city
            except community_place_service.CommunityPlaceProviderError as exc:
                ui_error(str(exc))
            except ValueError as exc:
                ui_error(str(exc))

    selected_city = st.session_state.get("destination_selected_city")
    response_data = st.session_state.get(f"destination_community_{selected_city}") if selected_city else None
    if not response_data:
        ui_info("Choose a destination and load its community listings. The map will combine those places with verified attractions.")
        return

    selected_city = response_data["city"]
    verified = [place for place in load_attractions() if selected_city.casefold() in place["city"].casefold()]
    community = response_data["results"]
    if category != "all":
        community = [place for place in community if place["category"] == category]
        if category in {"restaurant", "cafe", "beach"}:
            verified = []
        elif category == "historic_site":
            verified = [place for place in verified if any(
                word in place["category"].casefold()
                for word in ("archaeolog", "historic", "history", "fort", "religious", "museum")
            )]
    if search_text:
        needle = search_text.casefold()
        community = [place for place in community if needle in " ".join(filter(None, (
            place["name"], place.get("name_ar"), place.get("cuisine"), place.get("address"),
            " ".join(place.get("meals", [])),
        ))).casefold()]
        verified = [place for place in verified if needle in f"{place['name_en']} {place['name_ar']} {place['city']}".casefold()]

    community_map = [{
        "id": place["place_id"], "name_en": place["name"], "name_ar": place.get("name_ar"),
        "city": place["city"], "category": place["category"], "duration": 0,
        "lat": place["latitude"], "lon": place["longitude"], "is_open": True,
        "is_community": True,
    } for place in community]
    map_places = verified + community_map
    map_column, listings_column = st.columns([1.1, 1.9])
    with map_column:
        ui_subheader(f"{selected_city} map")
        map_view(map_places, 520)
        ui_caption("Green markers: verified attraction catalog · Blue markers: OpenStreetMap community listings")
        ui_caption(f"© OpenStreetMap contributors · {response_data['attribution_url']}")
    with listings_column:
        ui_subheader(f"{len(verified) + len(community)} places in {selected_city}")
        if len(verified) + len(community) < 20:
            ui_warning(f"The current sources returned {len(verified) + len(community)} places. This destination has not reached the 20-place target yet; no places were fabricated to fill the gap.")
        ui_caption("Verified attractions and community-listed places appear together. Community records may be incomplete or out of date; verify their details before visiting.")
        catalog_items = [
            (place.get("name_en", "").casefold(), False, place) for place in verified
        ] + [
            ((place.get("name") or "").casefold(), True, place) for place in community
        ]
        catalog_items.sort(key=lambda item: item[0])
        for start in range(0, len(catalog_items), 2):
            cols = st.columns(2)
            for col_, (_, is_community, place) in zip(cols, catalog_items[start:start + 2]):
                with col_:
                    if is_community:
                        community_place_card(place)
                    else:
                        place_card(place)
        ui_markdown(f"[© OpenStreetMap contributors · ODbL]({response_data['attribution_url']})")


def food_page() -> None:
    hero("Restaurants & Cafés", "Find nearby restaurants and cafés from the OpenStreetMap community catalog.", "food", "LOCAL FOOD & EXPERIENCES")
    ui_caption("Names, cuisine, opening hours, and addresses are community-contributed and may be incomplete or out of date. Verify details with the venue before visiting.")
    with st.form("restaurant_search_form"):
        col_city, col_category, col_query = st.columns([1.2, 1, 1.4])
        with col_city:
            city = ui_selectbox("City", list(restaurant_service.CITY_CENTERS))
        with col_category:
            category = ui_selectbox("Type", ["all", "restaurant", "cafe", "fast_food", "food_court"])
        with col_query:
            search_text = ui_text_input("Name or cuisine", max_chars=100)
        submitted = ui_form_submit_button("Find restaurants", type="primary", icon=":material/search:")
    if submitted:
        st.session_state.pop("restaurant_results", None)
        st.session_state.pop("restaurant_results_city", None)
        with st.spinner("Searching community map data..."):
            try:
                result = restaurant_service.search_restaurants(city, category, search_text or None)
                st.session_state.restaurant_results = result.model_dump(mode="json")
                st.session_state.restaurant_results_city = city
            except restaurant_service.RestaurantProviderError as exc:
                ui_error(str(exc))
            except ValueError as exc:
                ui_error(str(exc))
    result = st.session_state.get("restaurant_results")
    if not result:
        ui_info("Choose a city and search to see community-listed venues.")
        return
    ui_markdown(f"**{len(result['results'])} result(s) near {result['city']}** · Data fetched {result['fetched_at']}")
    ui_markdown(f"[{result['attribution_text']}]({result['attribution_url']})")
    results = result["results"]
    if results:
        center = [sum(item["latitude"] for item in results) / len(results),
                  sum(item["longitude"] for item in results) / len(results)]
        fmap = folium.Map(location=center, zoom_start=13, tiles="OpenStreetMap")
        for item in results:
            label = f"{item['name']} · {item['category']}"
            folium.Marker(
                [item["latitude"], item["longitude"]], tooltip=item["name"],
                popup=folium.Popup(html.escape(label), parse_html=False),
                icon=folium.Icon(color="orange" if item["category"] == "cafe" else "red", icon="cutlery", prefix="fa"),
            ).add_to(fmap)
        st_folium(fmap, use_container_width=True, height=420, returned_objects=[])
        for start in range(0, len(results), 3):
            cols = st.columns(3)
            for col_, item in zip(cols, results[start:start + 3]):
                with col_:
                    with st.container(border=True):
                        ui_subheader(item["name"])
                        ui_caption(" · ".join(part for part in (item["category"].replace("_", " "), item.get("cuisine")) if part))
                        if item.get("address"):
                            ui_write(item["address"])
                        if item.get("opening_hours"):
                            ui_caption(f"Community-listed hours: {item['opening_hours']}")
                        links = [f"[OpenStreetMap record]({item['source_url']})"]
                        if item.get("website"):
                            links.append(f"[Website]({item['website']})")
                        if item.get("phone"):
                            ui_caption(f"Phone: {item['phone']}")
                        ui_markdown(" · ".join(links))
    else:
        ui_info("No venues matched those filters. Try a broader type or a different city.")


def ask_chat(message: str) -> Optional[Dict[str, Any]]:
    try:
        st.session_state.pop("chat_itinerary_ready", None)
        response = send_chat(ChatRequest(
            session_id=st.session_state.conversation_session_id,
            message=message,
            preferred_language=st.session_state.get("language", "en"),
        ))
        st.session_state.planner_messages.extend([
            {"role": "user", "content": message},
            {"role": "assistant", "content": response.assistant_message},
        ])
        if response.itinerary is not None:
            st.session_state.chat_itinerary_ready = response.itinerary.itinerary_id
        return {
            "answer": response.assistant_message,
            "provider": response.llm_provider,
            "tier": response.data_tier_used,
            "attractions": response.referenced_attractions,
            "itinerary": response.itinerary,
        }
    except Exception as exc:
        ui_error(f"The grounded assistant is unavailable: {exc}")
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
    if ui_button("Start a new conversation", icon=":material/add_comment:", key="new_conversation"):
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
        ui_markdown("### Plan your trip")
        destination = ui_selectbox("Destination", ["Cairo", "Giza", "Luxor", "Alexandria", "Aswan", "Fayoum", "South Sinai", "Red Sea"], key="planner_destination")
        duration = ui_slider("Duration", min_value=1, max_value=14, key="planner_duration")
        travelers = ui_number_input("Travelers", min_value=1, max_value=20, key="planner_travelers")
        interests = ui_multiselect("Interests", ["History", "Museums", "Local food", "Cafés", "Beaches", "Nature", "Shopping"], key="planner_interests")
        pace = ui_select_slider("Pace", options=["Relaxed", "Moderate", "Packed"], key="planner_pace")
        budget = ui_selectbox("Budget", ["Low", "Medium", "High"], key="planner_budget")
        ui_info("To build a day-by-day schedule and estimate tickets plus optional trip costs, save places and open My trip.")
        if ui_button("Save preferences", icon=":material/bookmark:", width="stretch", key="save_planner_profile"):
            save_planner_profile()
            ui_toast("Trip preferences saved to this conversation.")
            st.rerun()
        if ui_button("Ask for places matching my preferences", icon=":material/search:", width="stretch"):
            save_planner_profile()
            interest_text = ", ".join(interests) if interests else "popular attractions"
            query = f"Which {interest_text} places should I visit in {destination}? I have {duration} days and {travelers} travelers; my pace is {pace.lower()}."
            ask_chat(query)
            st.rerun()
    with center:
        ui_markdown("### RehlaGuide assistant")
        ui_caption("Conversation and saved trip preferences persist for this session.")
        suggested_prompt = st.session_state.get("suggested_chat_prompt")
        if suggested_prompt:
            ui_caption("Suggested question about saved places")
            ui_markdown(f"> {suggested_prompt}")
            ask_suggestion_col, dismiss_suggestion_col = st.columns(2)
            with ask_suggestion_col:
                if ui_button("Ask this question", key="ask_saved_places_suggestion", type="primary"):
                    st.session_state.pop("suggested_chat_prompt", None)
                    with st.spinner("Checking verified information..."):
                        ask_chat(suggested_prompt)
                    st.rerun()
            with dismiss_suggestion_col:
                if ui_button("Dismiss suggestion", key="dismiss_saved_places_suggestion"):
                    st.session_state.pop("suggested_chat_prompt", None)
                    st.rerun()
        for msg in st.session_state.planner_messages:
            with st.chat_message(msg["role"]):
                ui_markdown(msg["content"])
        if st.session_state.get("chat_itinerary_ready"):
            ui_success("Your itinerary is saved. Open My trip to review the day-by-day schedule.")
            if ui_button("Open My trip", key="open_chat_generated_trip", icon=":material/luggage:"):
                st.session_state.page = "Trip"
                st.rerun()
        if st.session_state.planner_messages and ui_button("Clear conversation", icon=":material/delete:", key="clear_planner_chat"):
            with Session(engine) as session:
                conversation_service.clear_messages(session, session_id)
            st.session_state.planner_messages = []
            st.rerun()
        default = st.session_state.pop("pending_prompt", "")
        prompt = ui_chat_input("Ask about a place or ask me to plan, add, remove, or replan a stop", max_chars=2000)
        if default and not prompt:
            prompt = default
        if prompt:
            with st.spinner("Checking verified information..."):
                ask_chat(prompt)
            st.rerun()
        if not st.session_state.planner_messages:
            ui_markdown('<div class="info-card"><h3>Start with a question</h3><p>Ask about verified hours or prices, or save places and preferences first, then ask RehlaGuide to plan your trip.</p></div>', unsafe_allow_html=True)
    with right:
        ui_markdown("### Trip summary")
        ui_markdown(f'<div class="stat-card"><div class="stat-label">Destination</div><div class="stat-value">{destination}</div><div class="place-meta">{duration} days · {travelers} travelers</div></div>', unsafe_allow_html=True)
        ui_markdown('<div class="info-card"><h3>Preferences</h3><p>' + " · ".join(interests or ["Flexible interests"]) + f"<br>{pace} pace · {budget} budget</p></div>", unsafe_allow_html=True)
        ui_markdown('<div class="trust-box"><b>Verified information</b><br><span>Opening hours and prices shown by the assistant come from the verified catalog.</span></div>', unsafe_allow_html=True)


def trip_page() -> None:
    hero("My trip", "Save places, build a day-by-day schedule, and replan when your plans change.", "planner", "YOUR SAVED PLACES")
    session_id = st.session_state.conversation_session_id
    with Session(engine) as session:
        saved_ids = itinerary_service.list_saved_places(session, session_id)
        active_itinerary = itinerary_service.get_active(session, session_id)
    st.session_state.trip_ids = set(saved_ids)
    places_by_id = {p["id"]: p for p in load_attractions()}
    saved_osm_ids = [
        place_id for value in saved_ids
        if (place_id := itinerary_service.community_place_id_from_trip_id(value))
    ]
    if saved_osm_ids:
        with Session(engine) as session:
            community_rows = session.exec(
                select(CommunityPlace).where(col(CommunityPlace.place_id).in_(saved_osm_ids))
            ).all()
        for row in community_rows:
            trip_id = itinerary_service.community_trip_id(row.place_id)
            places_by_id[trip_id] = {
                "id": trip_id, "place_id": row.place_id,
                "name_en": row.name, "name_ar": row.name_ar or row.name,
                "city": row.city, "category": row.category,
                "duration": itinerary_service.COMMUNITY_VISIT_MINUTES.get(row.category, 60),
                "lat": row.latitude, "lon": row.longitude,
                "cuisine": row.cuisine, "meals": row.meals,
                "opening_hours": row.opening_hours, "address": row.address,
                "source_url": row.source_url, "is_community": True,
            }
    selected = [places_by_id[aid] for aid in sorted(st.session_state.trip_ids) if aid in places_by_id]
    if not selected:
        ui_info("Your trip is empty. Add places from Explore or a destination page.")
        if ui_button("Explore places", icon=":material/explore:"):
            st.session_state.page = "Explore"
            st.rerun()
        return
    ui_caption(f"{len(selected)} saved place{'s' if len(selected) != 1 else ''} · Saved to this conversation so they remain after a refresh.")
    for place in selected:
        if place.get("is_community"):
            community_place_card(place)
        else:
            with st.container(border=True):
                left, middle, right = st.columns([3, 2, 1])
                with left:
                    ui_subheader(place_display_name(place))
                    duration_label = "full-day destination" if place["duration"] >= 1440 else f"about {place['duration']} minutes"
                    ui_caption(f"{place['city']} · {place['category']} · {duration_label}")
                with middle:
                    if ui_button("View details", key=f"trip_detail_{place['id']}"):
                        show_attraction_details(place["id"])
                with right:
                    if ui_button("Remove", key=f"trip_remove_{place['id']}", icon=":material/close:"):
                        with Session(engine) as session:
                            itinerary_service.remove_place(session, session_id, place["id"])
                        st.session_state.trip_ids.discard(place["id"])
                        st.rerun()
    if ui_button("Clear saved places", icon=":material/delete:"):
        with Session(engine) as session:
            for place in selected:
                itinerary_service.remove_place(session, session_id, place["id"])
        st.session_state.trip_ids.clear()
        st.rerun()
    ui_markdown("### Build your itinerary")
    cities = sorted({place["city"] for place in selected})
    default_city = st.session_state.get("planner_destination", cities[0])
    if default_city not in cities:
        default_city = cities[0]
    with st.form("generate_itinerary_form"):
        destination = ui_selectbox("Destination city", cities, index=cities.index(default_city))
        day_count = ui_slider("Trip days", min_value=1, max_value=14, value=int(st.session_state.get("planner_duration", 1)))
        start_date = ui_date_input("First day", value=date.today())
        start_time = ui_time_input("Start time", value=time(9, 0), format="24h")
        pace = ui_selectbox("Daily pace", ["relaxed", "moderate", "packed"], index=1)
        visitor_group = ui_selectbox("Ticket pricing", ["foreigners", "locals"])
        ui_markdown("**Traveler ticket classes**")
        group_cols = st.columns(5)
        adults = group_cols[0].number_input(tx("Adults"), min_value=0, max_value=20, value=max(1, int(st.session_state.get("planner_travelers", 2))), key="trip_adults")
        under6 = group_cols[1].number_input(tx("Children under 6"), min_value=0, max_value=20, value=0, key="trip_under6")
        children = group_cols[2].number_input(tx("Children 6–12"), min_value=0, max_value=20, value=0, key="trip_children")
        students = group_cols[3].number_input(tx("Students"), min_value=0, max_value=20, value=0, key="trip_students")
        seniors = group_cols[4].number_input(tx("Seniors"), min_value=0, max_value=20, value=0, key="trip_seniors")
        ui_caption(f"Party size: {int(adults + under6 + children + students + seniors)} / 20")
        ui_markdown("**Optional trip costs** · traveler estimates, shown separately from verified ticket prices")
        cost_columns = st.columns(3)
        trip_costs = []
        for column, category in zip(cost_columns, ("transport", "meals", "lodging")):
            with column:
                include_cost = ui_checkbox(f"Include {category}", key=f"trip_cost_{category}_enabled")
                amount = ui_number_input(f"{category.title()} (EGP)", min_value=0.0, value=0.0, step=100.0, key=f"trip_cost_{category}_amount")
                source_url = ui_text_input(f"{category.title()} source URL (optional)", key=f"trip_cost_{category}_url")
                if include_cost:
                    trip_costs.append(TripCostInput(category=category, amount_egp=amount, source_url=source_url or None))
        budget_limit = ui_number_input("Optional total budget limit (EGP)", min_value=0.0, value=0.0, step=500.0)
        build = ui_form_submit_button("Generate day-by-day plan", type="primary", width="stretch")
    other_city_places = [place for place in selected if place["city"].casefold() != destination.casefold()]
    if other_city_places:
        groups: Dict[str, List[str]] = {}
        for place in other_city_places:
            groups.setdefault(place["city"], []).append(place["name_en"])
        excluded = " · ".join(f"{city}: {', '.join(names)}" for city, names in groups.items())
        ui_info(
            f"This itinerary covers {destination} only. These saved places in other cities are not included: {excluded}. "
            "Choose another destination city and generate a separate plan for those places."
        )
    if build:
        city_ids = [place["id"] for place in selected if place["city"].casefold() == destination.casefold()]
        party_size = int(adults + under6 + children + students + seniors)
        if not 1 <= party_size <= 20:
            ui_error("Enter at least one traveler and no more than 20 travelers in total.")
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
        ui_warning(
            "Your saved plan was created in multi-city mode. Choose one destination city and generate a new plan; "
            "your saved places will remain available."
        )
        active_itinerary = None
    if active_itinerary:
        ui_markdown("### Your scheduled plan")
        if active_itinerary.estimated_budget_egp is None:
            ui_info("No numeric costs have been added to this plan yet.")
        else:
            budget_label = "complete" if active_itinerary.budget_estimate_complete else "partial; some prices are missing"
            ui_metric("Known estimated trip costs", f"EGP {active_itinerary.estimated_budget_egp:,.0f}", help=f"{budget_label}. Ticket prices are catalog data; optional costs are traveler estimates.")
        breakdown = active_itinerary.budget_breakdown
        cost_cols = st.columns(4)
        for column, label, amount in zip(
            cost_cols, ("Tickets", "Transport", "Meals", "Lodging"),
            (breakdown.attraction_tickets_egp, breakdown.transport_egp, breakdown.meals_egp, breakdown.lodging_egp),
        ):
            column.metric(tx(label), f"EGP {amount:,.0f}" if amount is not None else tx("Not entered"))
        if breakdown.missing_categories:
            ui_caption("Budget still missing: " + ", ".join(tx(item) for item in breakdown.missing_categories))
        ui_caption(active_itinerary.route_method)
        unused_days = sum(not day.stops for day in active_itinerary.days)
        if unused_days:
            ui_info(f"{unused_days} of {len(active_itinerary.days)} requested days have no scheduled visits. Add more saved places in this city or shorten the trip.")
        for day in active_itinerary.days:
            if not day.stops:
                continue
            with st.container(border=True):
                ui_subheader(day.day_title)
                ui_caption(f"{day.city_or_zone} · {day.total_active_minutes // 60}h {day.total_active_minutes % 60}m including estimated travel")
                if day.estimated_budget_egp is not None:
                    ui_caption(f"Estimated entry fees for this day: EGP {day.estimated_budget_egp:,.0f}")
                for stop in day.stops:
                    stop_name = place_display_name(places_by_id.get(stop.attraction_id, {"name_en": stop.name_en}))
                    ui_markdown(f"**{stop.start_time}–{stop.end_time} · {stop_name}**")
                    source_note = (
                        "Community listing; confirm details before travel · "
                        if stop.source_type == "community" else ""
                    )
                    ui_caption(
                        f"{source_note}{stop.transit_from_prev_minutes} min estimated travel · "
                        f"{tx(stop.applicable_opening_hours)} · {tx(stop.applicable_ticket_price)}"
                    )
                    if stop.map_url:
                        map_label = "Open driving route" if stop.transit_from_prev_minutes else "Open map"
                        ui_link_button(map_label, stop.map_url, key=f"itinerary_map_{active_itinerary.itinerary_id}_{stop.attraction_id}")
                if day.unscheduled_notes:
                    ui_warning(day.unscheduled_notes)
        for note in active_itinerary.overflow_suggestions:
            ui_warning(note)
        all_scheduled_stops = [stop for day in active_itinerary.days for stop in day.stops]
        current_ids = [stop.attraction_id for stop in all_scheduled_stops]
        completed_ids = set(active_itinerary.completed_attraction_ids)
        with st.form("itinerary_progress_form"):
            marked_complete = ui_multiselect(
                "Places already visited", current_ids,
                default=[value for value in active_itinerary.completed_attraction_ids if value in current_ids],
                format_func=lambda value: place_display_name(places_by_id.get(value, {"name_en": value})),
            )
            progress_submit = ui_form_submit_button("Save trip progress", icon=":material/check_circle:")
        if progress_submit:
            with Session(engine) as session:
                itinerary_service.update_progress(
                    session, session_id, ItineraryProgressUpdate(completed_attraction_ids=marked_complete),
                )
            ui_success("Trip progress saved.")
            st.rerun()
        if active_itinerary.completed_stops:
            ui_markdown("#### Completed visits")
            for stop in active_itinerary.completed_stops:
                stop_name = place_display_name(places_by_id.get(stop.attraction_id, {"name_en": stop.name_en}))
                ui_caption(f"✓ {stop_name} · completed{f' {stop.completed_at:%Y-%m-%d %H:%M}' if stop.completed_at else ''}")
        with st.form("replan_itinerary_form"):
            current_ids = [stop.attraction_id for stop in all_scheduled_stops if stop.attraction_id not in completed_ids]
            place_label = lambda value: place_display_name(places_by_id.get(value, {"name_en": value}))
            removed = ui_multiselect("Remove places before replanning", current_ids, format_func=place_label)
            other_saved = [
                place["id"] for place in selected
                if place["id"] not in current_ids and place["id"] not in completed_ids
                and place["city"].casefold() == active_itinerary.destination_city.casefold()
            ]
            added = ui_multiselect("Add saved places", other_saved, format_func=place_label)
            reason = ui_text_input("What changed? (optional)", placeholder="For example, one site is closed today")
            date_min = active_itinerary.start_date
            date_max = date_min + timedelta(days=active_itinerary.trip_days - 1)
            replan_date = ui_date_input("Continue plan from", value=min(max(date.today(), date_min), date_max), min_value=date_min, max_value=date_max)
            replan_time = ui_time_input("New start time", value=time(9, 0), format="24h")
            replan_submit = ui_form_submit_button("Replan itinerary", icon=":material/refresh:")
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
    if ui_button("Ask about these places", icon=":material/chat:"):
        names = ", ".join(place_display_name(place) for place in selected)
        if st.session_state.get("language") == "ar":
            st.session_state.suggested_chat_prompt = f"أخبرني عن {names}، بما في ذلك ساعات العمل وأسعار التذاكر الموثقة."
        else:
            st.session_state.suggested_chat_prompt = f"Tell me about {names}, including verified opening hours and ticket prices."
        st.session_state.page = "Planner"
        st.rerun()


def admin_page() -> None:
    admin_key = os.getenv("ADMIN_ACCESS_KEY")
    if not admin_key:
        ui_warning("Admin dashboard is disabled. Configure ADMIN_ACCESS_KEY to enable it.")
        return
    supplied_admin_key = ui_text_input("Admin access key", type="password", key="admin_access_key")
    import hmac
    if not supplied_admin_key or not hmac.compare_digest(supplied_admin_key, admin_key):
        ui_info("Enter the admin access key to view analytics.")
        return
    hero("Operations dashboard", "Monitor traveler activity, itinerary performance, and the sources used for answers.", "admin", "OPERATIONS OVERVIEW")
    window_labels = {"Last 24 hours": 1, "Last 7 days": 7, "Last 30 days": 30, "All time": None}
    filter_left, filter_right = st.columns(2)
    with filter_left:
        selected_window = ui_selectbox("Reporting window", list(window_labels), index=2)
    with filter_right:
        selected_type = ui_selectbox("Activity type", [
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
        ui_error(f"Analytics are unavailable: {exc}")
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
            ui_markdown(f'<div class="stat-card"><div class="stat-label">{label}</div><div class="stat-value">{value}</div></div>', unsafe_allow_html=True)
    if events:
        data = pd.DataFrame([{
            "timestamp": event.timestamp.replace(tzinfo=None), "event": event.event_type,
            "city": event.city or "Not recorded", "language": event.language,
            "data source": event.data_tier_used, "cache hit": event.cache_hit,
            "latency_ms": event.latency_ms,
        } for event in events])
        data["event"] = data["event"].map(tx)
        data["city"] = data["city"].map(tx)
        data["language"] = data["language"].map(lambda value: tx({"en": "English", "ar": "Arabic"}.get(value, value)))
        data["data source"] = data["data source"].map(tx)
        data["cache hit"] = data["cache hit"].map(lambda value: tx("Yes") if value else tx("No"))
        chart_left, chart_mid, chart_right = st.columns(3)
        with chart_left:
            daily = data.groupby(data["timestamp"].dt.date).size().reset_index(name="events")
            daily.columns = ["date", "events"]
            fig = px.line(daily, x="date", y="events", markers=True, title=tx("Activity over time"), labels={"date": tx("date"), "events": tx("Events")})
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10), plot_bgcolor="white")
            st.plotly_chart(fig, width="stretch")
        with chart_mid:
            by_type = data.groupby("event").size().reset_index(name="events").sort_values("events")
            fig = px.bar(by_type, x="events", y="event", orientation="h", title=tx("Activity by type"), labels={"event": tx("event"), "events": tx("Events")})
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10))
            st.plotly_chart(fig, width="stretch")
        with chart_right:
            tiers = data.groupby("data source").size().reset_index(name="events")
            fig = px.pie(tiers, names="data source", values="events", title=tx("Answer data sources"), hole=.55, labels={"data source": tx("data source"), "events": tx("Events")})
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=50, b=10))
            st.plotly_chart(fig, width="stretch")
        secondary_left, secondary_right = st.columns(2)
        with secondary_left:
            ui_markdown("### Language use")
            language_rows = [{"Language": tx({"en": "English", "ar": "Arabic"}.get(key, key)), "Events": value} for key, value in summary.language_distribution.items()]
            st.dataframe(pd.DataFrame(language_rows).rename(columns=tx), width="stretch", hide_index=True)
            ui_markdown("### Top destinations")
            city_rows = [{"city": tx(item.city), "count": item.count} for item in summary.top_cities]
            st.dataframe(pd.DataFrame(city_rows).rename(columns={"city": tx("city"), "count": tx("Count")}), width="stretch", hide_index=True)
        with secondary_right:
            ui_markdown("### Most referenced places")
            place_rows = [{"Place": localized_place_name(item.name_en, item.name_ar, st.session_state.get("language")), "Events": item.count} for item in summary.top_attractions]
            st.dataframe(pd.DataFrame(place_rows).rename(columns=tx), width="stretch", hide_index=True)
            cache_col, hit_col = st.columns(2)
            cache_col.metric(tx("Cache hit rate"), f"{summary.cache_hit_rate_pct:.1f}%")
            hit_col.metric(tx("Tracked attractions"), len(load_attractions()))
        ui_markdown("### Recent activity")
        # Session IDs and user messages are intentionally omitted from this admin view.
        st.dataframe(data.head(100).rename(columns=tx), width="stretch", hide_index=True)
    else:
        ui_info("No events match the selected reporting window and activity type yet.")


def about_page() -> None:
    hero("A smarter way to experience Egypt", "RehlaGuide helps travelers discover places, local experiences, and personalized journeys with grounded information.", "about", "ABOUT REHLAGUIDE")
    cols = st.columns(4)
    for col_, title, text in zip(cols, ["Reliable information", "AI-powered planning", "Multilingual support", "All of Egypt"], ["Verified operational details for confident travel planning.", "Personalized recommendations shaped around interests and time.", "English and Arabic with cultural awareness.", "Historical sites, restaurants, beaches, and local experiences."]):
        with col_:
            ui_markdown(f'<div class="info-card"><div class="feature-icon">✦</div><h3>{title}</h3><p>{text}</p></div>', unsafe_allow_html=True)
    ui_markdown("### Our commitment to reliable information")
    good, caution = st.columns(2)
    with good:
        ui_markdown('<div class="trust-box"><h3>Verified operational information</h3><p>Opening hours, prices, visit durations, and status data come from structured verified records and can be used for planning.</p></div>', unsafe_allow_html=True)
    with caution:
        ui_markdown('<div class="warning-box"><h3>Supplementary information</h3><p>Historical and cultural content from the Tier 2 catalog is clearly marked and has no verified operational details.</p></div>', unsafe_allow_html=True)


def main() -> None:
    init_db()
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
    # Apply the selected language's direction in this run, after topbar updates it.
    inject_styles()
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
