"""Shared Streamlit state, CSS (incl. Arabic RTL) and small HTML helpers."""
from __future__ import annotations

import html
import uuid

import streamlit as st

from frontend import api_client
from frontend.i18n import error_text, t

STATE_DEFAULTS = {
    "ui_language": "en",
    "chat_history": [],        # [{"role": "user"|"assistant", "content": str, "meta": {...}}]
    "active_itinerary": None,  # ItineraryResponse dict
    "replan_banner": None,     # last changes_explanation
}


def init_state() -> None:
    if "session_id" not in st.session_state:
        st.session_state.session_id = f"ui-{uuid.uuid4().hex[:10]}"
    for k, v in STATE_DEFAULTS.items():
        if k not in st.session_state:
            st.session_state[k] = list(v) if isinstance(v, list) else v


def reset_trip() -> None:
    st.session_state.session_id = f"ui-{uuid.uuid4().hex[:10]}"
    st.session_state.chat_history = []
    st.session_state.active_itinerary = None
    st.session_state.replan_banner = None


def lang() -> str:
    value = st.session_state.get("ui_language")
    return value if value in ("en", "ar") else st.session_state.get("_last_language", "en")


def esc(value) -> str:
    return html.escape("" if value is None else str(value))


BASE_CSS = """
<style>
.rg-pill{display:inline-block;padding:2px 10px;margin:0 6px 4px 0;border-radius:999px;font-size:0.78rem;
  font-weight:600;line-height:1.6;border:1px solid transparent}
.rg-verified{background:#e6f4ea;color:#137333;border-color:#a8dab5}
.rg-unverified{background:#fef7e0;color:#8a5a00;border-color:#f6d77a}
.rg-none{background:#f1f3f4;color:#5f6368;border-color:#dadce0}
.rg-cache{background:#e8f0fe;color:#1a56c4;border-color:#aecbfa}
.rg-plan{background:#f3e8fd;color:#7627bb;border-color:#d7aefb}
.rg-card{border:1px solid rgba(128,128,128,.28);border-radius:12px;padding:12px 14px;margin:8px 0;
  background:rgba(128,128,128,.04)}
.rg-card h4{margin:0 0 4px 0;font-size:1.02rem}
.rg-num{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;
  color:#fff;font-weight:700;font-size:.85rem;margin-inline-end:8px}
.rg-time{font-weight:700;font-variant-numeric:tabular-nums}
.rg-muted{opacity:.72;font-size:.86rem}
.rg-row{margin:3px 0;font-size:.9rem}
.rg-badge{display:inline-block;padding:1px 8px;border-radius:6px;font-size:.75rem;background:rgba(128,128,128,.14);
  margin-inline-end:6px}
.rg-closed{color:#c5221f;font-weight:700}
.rg-open{color:#137333;font-weight:700}
.rg-summary{display:flex;flex-wrap:wrap;gap:8px 22px;margin:2px 0 10px 0}
.rg-summary div{min-width:90px}
.rg-summary small{display:block;opacity:.7;font-size:.8rem}
.rg-summary b{font-size:1.15rem}
/* Each paragraph takes its direction from its own first letter, so an English answer stays
   LTR inside the Arabic UI (and vice versa) instead of getting its punctuation flipped. */
[data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] li,
.rg-row, .rg-card h4{unicode-bidi:plaintext;text-align:start}
</style>
"""

RTL_CSS = """
<style>
[data-testid="stChatMessage"], [data-testid="stChatMessageContent"], .rg-card, .rg-rtl,
[data-testid="stMarkdownContainer"], [data-testid="stCaptionContainer"], [data-testid="stExpander"] summary,
[data-testid="stAlert"]{direction:rtl;text-align:right}
[data-testid="stChatInput"] textarea{direction:rtl;text-align:right}
</style>
"""


def inject_css() -> None:
    st.markdown(BASE_CSS, unsafe_allow_html=True)
    if lang() == "ar":
        st.markdown(RTL_CSS, unsafe_allow_html=True)


def pill(text: str, kind: str) -> str:
    return f'<span class="rg-pill rg-{kind}">{esc(text)}</span>'


def trust_pills(meta: dict, lg: str) -> str:
    """Pills for a ChatResponse: tier + cache + itinerary intent."""
    out = []
    intent = meta.get("intent")
    if intent == "plan_itinerary":
        out.append(pill(t("pill_plan", lg), "plan"))
    elif intent == "modify_itinerary":
        out.append(pill(t("pill_replan", lg), "plan"))
    elif intent == "clarification":
        out.append(pill(t("pill_clarify", lg), "none"))
    tier = meta.get("data_tier_used")
    if intent != "clarification":
        out.append({"verified": pill(t("pill_verified", lg), "verified"),
                    "unverified_fallback": pill(t("pill_unverified", lg), "unverified"),
                    "none": pill(t("pill_none", lg), "none")}.get(tier, ""))
    if meta.get("cache_hit"):
        out.append(pill(t("pill_cache", lg), "cache"))
    return "".join(out)


def show_error(err) -> None:
    st.error(error_text(err, lang()))


HEALTH_TTL_S = 10.0


def _backend_healthy() -> bool:
    """GET /health at most every 10 s per browser session (a refused connection costs ~3 s on Windows,
    which would otherwise be paid on every click while the backend is down)."""
    import time

    cached = st.session_state.get("_health")
    if cached and time.monotonic() - cached[1] < HEALTH_TTL_S:
        return cached[0]
    ok = api_client.check_health()
    st.session_state._health = (ok, time.monotonic())
    return ok


def _keep_a_language() -> None:
    """Clicking the selected option again deselects a segmented control; keep the old language."""
    if st.session_state.get("ui_language") not in ("en", "ar"):
        st.session_state.ui_language = st.session_state.get("_last_language", "en")


def sidebar_common() -> None:
    """Language toggle + backend health (rendered on every page)."""
    with st.sidebar:
        # The widget is bound straight to st.session_state.ui_language (single source of truth),
        # so a programmatic change and a click can never disagree.
        st.segmented_control(
            t("language", lang()), options=["en", "ar"],
            format_func=lambda v: "English" if v == "en" else "العربية",
            key="ui_language", on_change=_keep_a_language, width="stretch",
        )
        st.session_state._last_language = lang()
        if _backend_healthy():
            st.caption(f"🟢 {t('backend_ok', lang())} · {api_client.base_url()}")
        else:
            st.caption(f"🔴 {t('backend_down', lang())} · {api_client.base_url()}")
            st.caption(t("backend_down_help", lang()))
