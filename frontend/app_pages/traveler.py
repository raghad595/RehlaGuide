"""Page 1: Traveler Assistant — chat (left) + live itinerary & map (right)."""
from datetime import time

import streamlit as st
from streamlit_folium import st_folium

from frontend import api_client
from frontend.components.itinerary_view import render_itinerary
from frontend.components.map_view import build_overview_map
from frontend.i18n import CITIES, INTERESTS, city_label, error_text, t
from frontend.ui import esc, init_state, lang, reset_trip, show_error, trust_pills

init_state()
lg = lang()


# --------------------------------------------------------------------------- actions
def send_message(message: str) -> None:
    st.session_state.chat_history.append({"role": "user", "content": message})
    try:
        res = api_client.send_chat(st.session_state.session_id, message, lg)
    except api_client.ApiError as e:
        st.session_state.chat_history.append({"role": "assistant", "content": error_text(e, lg), "meta": {"error": True}})
        return
    meta = {k: res.get(k) for k in ("intent", "data_tier_used", "cache_hit", "llm_provider", "latency_ms")}
    st.session_state.chat_history.append({"role": "assistant", "content": res["assistant_message"], "meta": meta})
    if res.get("itinerary"):
        st.session_state.active_itinerary = res["itinerary"]
        st.session_state.replan_banner = (res["itinerary"].get("replan_summary")
                                          if res["intent"] == "modify_itinerary" else None)


def build_from_form(city, days, pace, group, start, interests) -> None:
    payload = {"city": city, "days": days, "pace": pace, "visitor_group": group, "interests": interests,
               "language": lg, "day_start_time": start.strftime("%H:%M"), "session_id": st.session_state.session_id}
    try:
        st.session_state.active_itinerary = api_client.generate_itinerary(payload)
    except api_client.ApiError as e:
        show_error(e)
        return
    st.session_state.replan_banner = None
    st.session_state.chat_history.append({
        "role": "assistant", "meta": {"intent": "plan_itinerary", "data_tier_used": "verified"},
        "content": t("built_via_form", lg, days=days, pace=t(f"pace_{pace}", lg), city=city_label(city, lg)),
    })
    st.rerun()


def keep_plan_in_ui_language() -> None:
    """After a language switch, re-render the active plan's texts in the new language (same stops)."""
    it = st.session_state.active_itinerary
    if not it or it.get("language") == lg:
        return
    try:
        res = api_client.replan_itinerary({"current_itinerary": it, "language": lg,
                                           "session_id": st.session_state.session_id})
        st.session_state.active_itinerary = res["itinerary"]
        st.session_state.replan_banner = None
    except api_client.ApiError:
        pass  # keep showing the plan in its original language


# --------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.divider()
    if st.button(f"🆕 {t('new_session', lg)}", width="stretch"):
        reset_trip()
        st.toast(t("new_session_done", lg))
        st.rerun()
    st.caption(f"{t('session_id', lg)}: `{st.session_state.session_id}`")
    with st.form("quick_builder"):
        st.markdown(f"**⚡ {t('quick_builder', lg)}**")
        city = st.selectbox(t("city", lg), [c[0] for c in CITIES], format_func=lambda v: city_label(v, lg))
        days = st.slider(t("days", lg), 1, 7, 2)
        pace = st.radio(t("pace", lg), ["relaxed", "moderate", "packed"], index=1, horizontal=True,
                        format_func=lambda v: t(f"pace_{v}", lg))
        group = st.radio(t("visitor_group", lg), ["foreigners", "locals"], horizontal=True,
                         format_func=lambda v: t(f"group_{v}", lg))
        start = st.time_input(t("start_time", lg), value=time(9, 0), step=1800)
        interests = st.multiselect(t("interests", lg), [v for v, _ in INTERESTS],
                                   format_func=lambda v: t(dict(INTERESTS)[v], lg))
        if st.form_submit_button(t("build_plan", lg), width="stretch", type="primary"):
            build_from_form(city, days, pace, group, start, interests)

keep_plan_in_ui_language()

# --------------------------------------------------------------------------- main layout
st.title(f"🧭 {t('app_title', lg)}")
st.caption(t("app_tagline", lg))
col_chat, col_plan = st.columns([1.05, 1.25], gap="large")

with col_chat:
    st.subheader(t("chat_header", lg))
    st.caption(t("starters", lg))
    starter = None
    for key, icon in (("starter_qa", "✅"), ("starter_plan", "🗓"), ("starter_wikidata", "📜")):
        if st.button(f"{icon} {t(key, lg)}", key=f"btn-{key}", width="stretch"):
            starter = t(key, lg)
    history = st.container(height=520)
    with history:
        for msg in st.session_state.chat_history:
            with st.chat_message(msg["role"], avatar="🧑" if msg["role"] == "user" else "🧭"):
                meta = msg.get("meta") or {}
                if meta and not meta.get("error"):
                    st.markdown(trust_pills(meta, lg), unsafe_allow_html=True)
                if meta.get("error"):
                    st.error(msg["content"])
                else:
                    st.markdown(msg["content"])
                if meta.get("latency_ms") is not None:
                    st.caption(f"{meta.get('llm_provider', '')} · {meta['latency_ms']} ms")
    prompt = st.chat_input(t("chat_placeholder", lg))
    message = prompt or starter
    if message:
        with history:
            with st.chat_message("user", avatar="🧑"):
                st.markdown(message)
            with st.spinner(t("thinking", lg)):
                send_message(message)
        st.rerun()

with col_plan:
    st.subheader(t("plan_header", lg))
    if st.session_state.active_itinerary:
        render_itinerary(st.session_state.active_itinerary)
    else:
        st.markdown(f"#### {t('welcome_title', lg)}")
        st.write(t("welcome_body", lg))
        try:
            attractions = api_client.list_attractions()
        except api_client.ApiError as e:
            show_error(e)
            attractions = []
        if attractions:
            cities = sorted({a["city"] for a in attractions})
            st.markdown(f"**{t('regions', lg)}:** " + " · ".join(esc(c) for c in cities))
            st_folium(build_overview_map(attractions, lg), returned_objects=[], width=None, height=420,
                      key=f"overview-{lg}")
