"""Forty-five cases for Streamlit's English/Arabic navigation and direction contract.

Run with:
    .venv\Scripts\python.exe -m pytest -v tests\test_streamlit_ui_contract.py
"""
import ast
import pytest
from pathlib import Path

from frontend.ui_helpers import (
    ARABIC_NAVIGATION,
    layout_direction,
    navigation_labels,
    page_for_navigation,
)

LANGUAGE_PAGES = [
    (language, canonical, localized)
    for language in ("en", "ar")
    for canonical, localized in ARABIC_NAVIGATION.items()
]


@pytest.mark.parametrize(("canonical", "arabic"), list(ARABIC_NAVIGATION.items()))
def test_each_main_page_has_an_arabic_navigation_label(canonical, arabic):
    assert arabic in navigation_labels("ar").values()
    assert canonical in navigation_labels("en").values()


@pytest.mark.parametrize(("language", "canonical", "localized"), LANGUAGE_PAGES)
def test_navigation_page_routes_survive_both_languages(language, canonical, localized):
    label = localized if language == "ar" else canonical
    assert page_for_navigation(label, language) == canonical


@pytest.mark.parametrize(("language", "expected"), [
    ("ar", "rtl"),
    ("en", "ltr"),
    (None, "ltr"),
    ("AR", "ltr"),
    ("", "ltr"),
    ("fr", "ltr"),
    ("Arabic", "ltr"),
    ("en-US", "ltr"),
])
def test_layout_direction_has_safe_language_fallback(language, expected):
    assert layout_direction(language) == expected


@pytest.mark.parametrize("language", ["fr", "AR", "", None, "Arabic", "ar-EG", "English", "EN"])
def test_unrecognized_language_uses_english_navigation(language):
    assert set(navigation_labels(language)) == set(ARABIC_NAVIGATION)
    assert set(navigation_labels(language).values()) == set(ARABIC_NAVIGATION)


def test_language_switch_keeps_navigation_widget_values_stable():
    source = (Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py").read_text(encoding="utf-8")
    assert "list(NAV_PAGES)" in source
    assert "format_func=lambda label: labels[label]" in source


def test_explore_filters_render_in_the_visible_page_column():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    explore = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "explore_page"
    )
    assert not any(
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "st"
        and node.attr == "sidebar"
        for node in ast.walk(explore)
    )
    widget_names = {
        node.func.id
        for node in ast.walk(explore)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert {"ui_selectbox", "ui_slider", "ui_checkbox", "ui_text_input"} <= widget_names


def test_rtl_css_does_not_reverse_the_streamlit_app_shell():
    source = (Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py").read_text(encoding="utf-8")
    assert '[data-testid="stAppViewContainer"] { direction:ltr; }' in source
    assert '[data-testid="stMain"] .block-container, [data-testid="stSidebar"] .block-container { direction:__DIRECTION__; }' in source


def test_trip_page_navigation_does_not_send_the_question_automatically():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    trip_page = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "trip_page"
    )
    called_names = {
        node.func.id
        for node in ast.walk(trip_page)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "ask_chat" not in called_names
    assert any(
        isinstance(node, ast.Attribute)
        and node.attr == "suggested_chat_prompt"
        for node in ast.walk(trip_page)
    )


def test_planner_requires_an_explicit_click_to_send_the_saved_places_question():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    planner = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "planner_page"
    )
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "ui_button"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "Ask this question"
        for node in ast.walk(planner)
    )
