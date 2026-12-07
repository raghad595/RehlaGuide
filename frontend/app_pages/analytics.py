"""Page 3: Destination Popularity & Analytics Dashboard."""
import plotly.express as px
import streamlit as st

from frontend import api_client
from frontend.i18n import t
from frontend.ui import init_state, lang, pill, show_error

init_state()
lg = lang()

head, btn = st.columns([4, 1], vertical_alignment="bottom")
head.title(f"📊 {t('analytics_title', lg)}")
btn.button(f"🔄 {t('refresh', lg)}", width="stretch")   # any click re-runs the page = fresh fetch

try:
    data = api_client.get_analytics_summary()
except api_client.ApiError as e:
    show_error(e)
    st.stop()

total = data["total_queries"]
verified_rate = 100.0 * data["tier_distribution"].get("verified", 0) / total if total else 0.0
k1, k2, k3, k4 = st.columns(4)
k1.metric(t("kpi_total", lg), f"{total:,}", border=True)
k2.metric(t("kpi_cache", lg), f"{data['cache_hit_rate_pct']:.1f}%", border=True)
k3.metric(t("kpi_latency", lg), f"{data['average_latency_ms']:.0f} ms", border=True)
k4.metric(t("kpi_verified", lg), f"{verified_rate:.1f}%", border=True)

# --- System Health & Seasonal Spike Monitor (Phase 5 fields; .get() keeps older backends working)
SPIKE_KIND = {"normal": "verified", "elevated": "unverified", "spike": "none"}
spike = data.get("spike_status", "normal")
with st.container(border=True):
    st.markdown(f"**🩺 {t('health_strip', lg)}** &nbsp; "
                + pill(f"{t('spike_label', lg)}: {t('spike_' + spike, lg)}", SPIKE_KIND.get(spike, "none")),
                unsafe_allow_html=True)
    h1, h2, h3, h4 = st.columns(4)
    h1.metric(t("p50", lg), f"{data.get('p50_latency_ms', 0):.0f} ms")
    h2.metric(t("p95", lg), f"{data.get('p95_latency_ms', 0):.0f} ms")
    h3.metric(t("rpm", lg), t("rpm_value", lg, cur=data.get("current_rpm", 0), peak=data.get("peak_rpm", 0)))
    h4.metric(t("error_rate", lg), f"{data.get('error_rate_pct', 0):.1f}%")
    st.caption(t("spike_help", lg, limit=data.get("spike_alert_rpm", 60)))

if total == 0:
    st.info(t("analytics_empty", lg))
    st.stop()

PALETTE = ["#1f6feb", "#1a7f37", "#e8710a", "#8250df", "#c5221f", "#0f7b8a"]


def hbar(rows, label_key, title):
    rows = sorted(rows, key=lambda r: r["count"])
    fig = px.bar(x=[r["count"] for r in rows], y=[r[label_key] for r in rows], orientation="h",
                 labels={"x": t("requests", lg), "y": ""}, title=title, color_discrete_sequence=[PALETTE[0]])
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=50, b=10))
    return fig


def donut(dist: dict, label_prefix: str, title: str):
    labels = [t(f"{label_prefix}{k}", lg) for k in dist]
    fig = px.pie(names=labels, values=list(dist.values()), hole=0.55, title=title, color_discrete_sequence=PALETTE)
    fig.update_traces(textposition="inside", textinfo="percent")
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=50, b=10),
                      legend=dict(orientation="h", yanchor="top", y=-0.02, xanchor="center", x=0.5))
    return fig


c1, c2 = st.columns(2, gap="large")
with c1:
    if data["top_cities"]:
        st.plotly_chart(hbar(data["top_cities"], "city", t("chart_cities", lg)), width="stretch")
with c2:
    if data["top_attractions"]:
        rows = [{"label": (a.get("name_ar") if lg == "ar" else a.get("name_en")) or a["attraction_id"],
                 "count": a["count"]} for a in data["top_attractions"]]
        st.plotly_chart(hbar(rows, "label", t("chart_attractions", lg)), width="stretch")

c3, c4, c5 = st.columns(3, gap="large")
with c3:
    st.plotly_chart(donut(data["language_distribution"], "lang_", t("chart_language", lg)), width="stretch")
with c4:
    st.plotly_chart(donut(data["tier_distribution"], "tier_", t("chart_tiers", lg)), width="stretch")
with c5:
    st.plotly_chart(donut(data["event_type_distribution"], "event_", t("chart_events", lg)), width="stretch")
