"""Renders an ItineraryResponse (dict) as summary + day tabs + stop cards + map + replan panel."""
from __future__ import annotations

from datetime import time
from typing import Dict, Optional

import streamlit as st
from streamlit_folium import st_folium

from frontend import api_client
from frontend.components.map_view import build_itinerary_map, day_color
from frontend.i18n import city_label, t
from frontend.ui import esc, lang, show_error


def _stop_card(stop: Dict, day: int, lg: str) -> str:
    name = stop["name_ar"] if lg == "ar" else stop["name_en"]
    other = stop["name_en"] if lg == "ar" else stop["name_ar"]
    transit = (t("transit_badge", lg, m=stop["transit_from_prev_minutes"])
               if stop["transit_from_prev_minutes"] else t("first_stop", lg))
    trimmed = f'<span class="rg-badge">✂ {esc(t("trimmed", lg))}</span>' if stop.get("shortened_visit") else ""
    rows = [
        f'<div class="rg-row">🕘 <b>{esc(t("hours", lg))}:</b> {esc(stop["applicable_opening_hours"])}</div>',
        f'<div class="rg-row">🎟 <b>{esc(t("ticket", lg))}:</b> {esc(stop["applicable_ticket_price"])}</div>',
        f'<div class="rg-row">💡 <b>{esc(t("why", lg))}:</b> {esc(stop["selection_reason"])}</div>',
    ]
    if stop.get("visitor_tip"):
        rows.append(f'<div class="rg-row">🧭 <b>{esc(t("tip", lg))}:</b> {esc(stop["visitor_tip"])}</div>')
    if stop.get("source_url"):
        verified = (f' <span class="rg-badge">✔ {esc(t("verified_on", lg, d=stop["last_verified_at"]))}</span>'
                    if stop.get("last_verified_at") else "")
        rows.append(f'<div class="rg-row rg-muted">🔗 {esc(t("source", lg))}: '
                    f'<a href="{esc(stop["source_url"])}" target="_blank">{esc(stop["source_url"])}</a>{verified}</div>')
    direction = "rtl" if lg == "ar" else "ltr"
    return (f'<div class="rg-card" dir="{direction}">'
            f'<h4><span class="rg-num" style="background:{day_color(day)}">{stop["stop_order"]}</span>'
            f'{esc(name)} <span class="rg-muted">· {esc(other)}</span></h4>'
            f'<div><span class="rg-time">{esc(stop["start_time"])} – {esc(stop["end_time"])}</span> '
            f'<span class="rg-badge">🚗 {esc(transit)}</span>'
            f'<span class="rg-badge">⏱ {stop["visit_duration_minutes"]} min</span>{trimmed}</div>'
            + "".join(rows) + "</div>")


def plan_signature(it: Dict) -> str:
    """Stable id for the current plan content (itinerary id + every stop's id and time)."""
    import hashlib

    parts = [it["itinerary_id"]] + [f"{d['day_number']}:{s['attraction_id']}@{s['start_time']}"
                                    for d in it["days"] for s in d["stops"]]
    return hashlib.md5("|".join(parts).encode()).hexdigest()[:12]


def _summary_bar(it: Dict, lg: str) -> None:
    items = [(t("destination", lg), it["destination_city"]), (t("pace", lg), t(f"pace_{it['pace']}", lg)),
             (t("visitor_group", lg), t(f"group_{it['visitor_group']}", lg)), (t("days", lg), len(it["days"]))]
    st.markdown('<div class="rg-summary">' + "".join(f"<div><small>{esc(k)}</small><b>{esc(v)}</b></div>"
                                                     for k, v in items) + "</div>", unsafe_allow_html=True)
    with st.expander(t("assumptions", lg)):
        for a in it.get("assumptions_made", []):
            st.markdown(f"- {a}")


def _apply_replan(payload: Dict) -> None:
    try:
        res = api_client.replan_itinerary(payload)
    except api_client.ApiError as e:
        show_error(e)
        return
    st.session_state.active_itinerary = res["itinerary"]
    st.session_state.replan_banner = res["changes_explanation"]
    st.rerun()


def _replan_panel(it: Dict, lg: str) -> None:
    with st.container(border=True):
        st.markdown(f"**🔁 {t('replan_panel', lg)}**")
        st.caption(t("replan_note", lg))
        stops = [(d["day_number"], s) for d in it["days"] for s in d["stops"]]
        key = plan_signature(it)   # changes whenever stops change, so widgets never keep stale picks
        base = {"session_id": st.session_state.session_id, "current_itinerary": it, "language": lg}
        col_a, col_b = st.columns(2, gap="medium")
        with col_a:
            if stops:
                choice = st.selectbox(
                    t("replan_close_label", lg), options=range(len(stops)), key=f"close-{key}",
                    format_func=lambda i: (f"{t('day_n', lg, n=stops[i][0])} · #{stops[i][1]['stop_order']} "
                                           f"{stops[i][1]['name_ar'] if lg == 'ar' else stops[i][1]['name_en']}"),
                )
                if st.button(t("replan_close_btn", lg), key=f"close-btn-{key}", width="stretch", type="primary"):
                    _apply_replan({**base, "closed_attraction_ids": [stops[choice][1]["attraction_id"]]})
        with col_b:
            day = st.selectbox(t("replan_day_label", lg), options=[d["day_number"] for d in it["days"]],
                               format_func=lambda n: t("day_n", lg, n=n), key=f"day-{key}")
            new_time = st.time_input(t("replan_time_label", lg), value=time(13, 0), step=1800, key=f"time-{key}")
            if st.button(t("replan_day_btn", lg), key=f"day-btn-{key}", width="stretch"):
                _apply_replan({**base, "target_day": day, "new_day_start_time": new_time.strftime("%H:%M")})


def render_itinerary(it: Optional[Dict]) -> None:
    lg = lang()
    if not it:
        st.info(t("replan_none", lg))
        return
    if st.session_state.get("replan_banner"):
        st.success(f"**{t('replan_done', lg)}:** {st.session_state.replan_banner}")
    _summary_bar(it, lg)

    tabs = st.tabs([t("day_n", lg, n=d["day_number"]) for d in it["days"]])
    for tab, d in zip(tabs, it["days"]):
        with tab:
            meta = [t("starts_at", lg, t=d["day_start_time"]), t("active_minutes", lg, m=d["total_active_minutes"])]
            if d.get("date"):
                meta.insert(0, str(d["date"]))
            st.markdown(f"**{esc(d['day_title'])}**  \n<span class='rg-muted'>{esc(' · '.join(meta))}</span>",
                        unsafe_allow_html=True)
            if not d["stops"]:
                st.caption(d.get("unscheduled_notes") or t("no_stops", lg))
            for s in d["stops"]:
                st.markdown(_stop_card(s, d["day_number"], lg), unsafe_allow_html=True)
            if d.get("break_windows"):
                st.caption(f"☕ {t('breaks', lg)}: " + " · ".join(d["break_windows"]))

    if it.get("overflow_suggestions"):
        with st.expander(f"➕ {t('overflow', lg)} ({len(it['overflow_suggestions'])})"):
            for o in it["overflow_suggestions"]:
                st.markdown(f"- {o}")

    st.markdown(f"**🗺 {t('map', lg)}**")
    st.caption(t("map_legend", lg))
    st_folium(build_itinerary_map(it, lg), returned_objects=[], width=None, height=420,
              key=f"map-{plan_signature(it)}-{lg}")

    _replan_panel(it, lg)


__all__ = ["render_itinerary", "city_label"]
