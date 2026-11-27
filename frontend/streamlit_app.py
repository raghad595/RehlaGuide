"""RehlaGuide Streamlit frontend (talks to the FastAPI backend over HTTP only).

Run (backend must be running too):
    .venv\\Scripts\\python.exe -m streamlit run frontend/streamlit_app.py
Backend URL: env var API_BASE_URL (default http://127.0.0.1:8000).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # `streamlit run` only puts frontend/ on sys.path
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from frontend.i18n import t  # noqa: E402
from frontend.ui import init_state, inject_css, lang, sidebar_common  # noqa: E402

st.set_page_config(page_title="RehlaGuide", page_icon="🧭", layout="wide")
init_state()
inject_css()

nav = st.navigation([
    st.Page("app_pages/traveler.py", title=t("nav_traveler", lang()), icon="🧭", url_path="traveler", default=True),
    st.Page("app_pages/explorer.py", title=t("nav_explorer", lang()), icon="🏛️", url_path="explorer"),
    st.Page("app_pages/analytics.py", title=t("nav_analytics", lang()), icon="📊", url_path="analytics"),
])
sidebar_common()
nav.run()
