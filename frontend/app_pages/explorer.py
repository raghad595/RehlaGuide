"""Page 2: Attraction Catalog & Live Status Console."""
import streamlit as st
from streamlit_folium import st_folium

from frontend import api_client
from frontend.components.map_view import build_point_map
from frontend.i18n import t
from frontend.ui import esc, init_state, lang, show_error

init_state()
lg = lang()


def _name(a) -> str:
    return a["name_ar"] if lg == "ar" else a["name_en"]


def show_details(attraction_id: str) -> None:
    try:
        a = api_client.get_attraction_detail(attraction_id)
    except api_client.ApiError as e:
        show_error(e)
        return
    st.markdown(f"### {esc(_name(a))}")
    st.caption(f"{a['attraction_id']} · {a['city']} · {a['category']} · {t('visit_minutes', lg, m=a['visit_duration_minutes'])}")
    if a["is_open"]:
        st.markdown(f"<span class='rg-open'>● {t('status_open', lg)}</span>", unsafe_allow_html=True)
    else:
        st.markdown(f"<span class='rg-closed'>● {t('closed_because', lg, reason=esc(a.get('closure_reason') or '—'))}</span>",
                    unsafe_allow_html=True)
    st.markdown(f"**{t('opening_hours', lg)}**")
    st.dataframe([{t("col_area", lg): h["area_or_session"], t("col_days", lg): h["opening_days_raw"],
                   t("col_open", lg): h["opening_hour_raw"], t("col_close", lg): h["closing_hour_raw"],
                   t("col_last", lg): h.get("last_entry_hour_raw") or "", t("col_notes", lg): h.get("notes") or ""}
                  for h in a["opening_hours"]], width="stretch", hide_index=True)
    st.markdown(f"**{t('ticket_prices', lg)}**")
    st.dataframe([{t("col_type", lg): p["ticket_type"], t("col_locals", lg): p["price_for_locals_raw"],
                   t("col_foreigners", lg): p["price_for_foreigners_raw"],
                   t("col_children", lg): p.get("children_ticket_price_raw") or "",
                   t("col_free", lg): p.get("free_entry_cases") or ""}
                  for p in a["ticket_prices"]], width="stretch", hide_index=True)
    dates = sorted({str(x["last_verified_at"]) for x in a["opening_hours"] + a["ticket_prices"] if x.get("last_verified_at")})
    c1, c2 = st.columns(2)
    c1.caption(f"{t('coordinates', lg)}: {a['latitude']}, {a['longitude']}")
    if dates:
        c2.caption(f"{t('last_verified', lg)}: {dates[-1]}")
    if a.get("official_url"):
        st.link_button(f"🔗 {t('official_link', lg)}", a["official_url"], width="content")
    st_folium(build_point_map(a["latitude"], a["longitude"], _name(a)), returned_objects=[], width=None,
              height=260, key=f"mini-{attraction_id}")


details_dialog = st.dialog(t("details_title", lg), width="large")(show_details)

st.title(f"🏛️ {t('explorer_title', lg)}")
try:
    everything = api_client.list_attractions()
except api_client.ApiError as e:
    show_error(e)
    st.stop()

c1, c2, c3 = st.columns(3)
ALL = "__all__"
city = c1.selectbox(t("city", lg), [ALL] + sorted({a["city"] for a in everything}),
                    format_func=lambda v: t("all", lg) if v == ALL else v)
category = c2.selectbox(t("category", lg), [ALL] + sorted({a["category"] for a in everything}),
                        format_func=lambda v: t("all", lg) if v == ALL else v)
status = c3.segmented_control(t("status", lg), ["all", "open", "closed"], default="all", width="stretch",
                              format_func=lambda v: {"all": t("all", lg), "open": t("status_open", lg),
                                                     "closed": t("status_closed", lg)}[v])
try:
    rows = api_client.list_attractions(city=None if city == ALL else city,
                                       category=None if category == ALL else category,
                                       is_open={"open": True, "closed": False}.get(status or "all"))
except api_client.ApiError as e:
    show_error(e)
    rows = []

if not rows:
    st.info(t("no_results", lg))
grid = st.columns(3, gap="medium")
for i, a in enumerate(rows):
    with grid[i % 3].container(border=True):
        state = (f"<span class='rg-open'>● {t('status_open', lg)}</span>" if a["is_open"] else
                 f"<span class='rg-closed'>● {t('closed_because', lg, reason=esc(a.get('closure_reason') or '—'))}</span>")
        st.markdown(f"**{esc(_name(a))}**  \n<span class='rg-muted'>{esc(a['city'])} · {esc(a['category'])} · "
                    f"{t('visit_minutes', lg, m=a['visit_duration_minutes'])}</span>  \n{state}",
                    unsafe_allow_html=True)
        if st.button(t("view_details", lg), key=f"details-{a['attraction_id']}", width="stretch"):
            details_dialog(a["attraction_id"])

st.divider()
with st.container(border=True):
    st.subheader(f"🛠 {t('status_manager', lg)}")
    st.caption(t("status_manager_help", lg))
    by_id = {a["attraction_id"]: a for a in everything}
    m1, m2 = st.columns([2, 1])
    target = m1.selectbox(t("attraction", lg), list(by_id),
                          format_func=lambda i: f"{i} · {_name(by_id[i])}" + ("" if by_id[i]["is_open"] else " ⛔"))
    new_state = m2.radio(t("status", lg), ["open", "closed"], horizontal=True,
                         index=0 if by_id[target]["is_open"] else 1,
                         format_func=lambda v: t("status_open", lg) if v == "open" else t("status_closed", lg),
                         key=f"state-{target}")
    reason = st.text_input(t("closure_reason", lg), value=by_id[target].get("closure_reason") or "",
                           placeholder=t("closure_reason_ph", lg), disabled=new_state == "open", key=f"reason-{target}")
    if st.button(t("apply_status", lg), type="primary", width="content"):
        try:
            res = api_client.update_attraction_status(target, new_state == "open", reason or None)
        except api_client.ApiError as e:
            show_error(e)
        else:
            label = t("status_open", lg) if res["is_open"] else t("status_closed", lg)
            st.toast(f"✅ {t('status_updated', lg, name=_name(res), state=label)}")
            st.rerun()
