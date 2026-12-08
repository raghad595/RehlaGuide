"""Forty-seven focused checks for Streamlit copy, interpolation, and language updates.

Run with:
    .venv\\Scripts\\python.exe -m pytest -v tests\\test_streamlit_i18n.py
"""
import ast
from pathlib import Path

import pytest

from frontend.i18n import ARABIC_TEXT, translate, translate_dynamic, translate_markup, translate_ui_text
from frontend.ui_helpers import localized_place_name


KNOWN_TRANSLATIONS = [
    ("Adults", "بالغون"),
    ("Children under 6", "أطفال دون ٦ سنوات"),
    ("Children 6–12", "أطفال من ٦ إلى ١٢ سنة"),
    ("Students", "طلاب"),
    ("Seniors", "كبار السن"),
    ("Tickets", "التذاكر"),
    ("Transport", "النقل"),
    ("Meals", "الوجبات"),
    ("Lodging", "الإقامة"),
    ("Not entered", "لم يُدخل"),
    ("Cache hit rate", "معدل الاستفادة من الذاكرة المؤقتة"),
    ("Tracked attractions", "المعالم المتابعة"),
    ("Home", "الرئيسية"),
    ("My trip", "رحلتي"),
    ("Generate day-by-day plan", "أنشئ جدولاً يومياً"),
    ("Clear conversation", "امسح المحادثة"),
]

DYNAMIC_TRANSLATIONS = [
    ("Party size: 3 / 20", "عدد المسافرين: 3 / ٢٠"),
    ("Currently closed: maintenance", "مغلق حالياً: maintenance"),
    ("Estimated entry fees for this day: EGP 120", "رسوم الدخول التقديرية لهذا اليوم: 120 جنيه مصري"),
    ("Cairo · 2h 30m including estimated travel", "القاهرة · 2 س و30 د شاملة وقت الانتقال التقديري"),
    ("Showing 4 places", "عرض 4 أماكن"),
    ("4 places match your choices.", "تطابق اختياراتك 4 أماكن."),
    ("3 of 5 requested days have no scheduled visits. Add more saved places in this city or shorten the trip.",
     "لا توجد زيارات مجدولة في 3 من أصل 5 أيام. أضف أماكن أخرى في هذه المدينة أو قلّل مدة الرحلة."),
    ("Ticket estimate is partial; missing verified prices for: student admission.",
     "تقدير التذاكر جزئي؛ الأسعار الموثقة غير متوفرة لـ: student admission."),
    ("Budget still missing: transport, lodging", "تكاليف الميزانية غير المدخلة: النقل, الإقامة"),
    ("Community-listed hours: 09:00–17:00", "ساعات العمل المدرجة مجتمعياً: 09:00–17:00"),
    ("Phone: +20 123", "الهاتف: +20 123"),
    ("Added Karnak Temple to My trip", "أُضيف Karnak Temple إلى رحلتي"),
]

ENGLISH_PASSTHROUGH = [
    "Home",
    "Adults",
    "Opening hours",
    "A sentence not in the catalog.",
    "Karnak Temple",
]

MARKUP_TRANSLATIONS = [
    ("### Your scheduled plan", "### جدول رحلتك"),
    ("<h3>Reliable information</h3>", "<h3>معلومات موثوقة</h3>"),
    ("<p>Opening hours</p>", "<p>ساعات العمل</p>"),
    ("<strong>Tickets</strong>", "<strong>التذاكر</strong>"),
    ("<p>Party size: 3 / 20</p>", "<p>عدد المسافرين: 3 / ٢٠</p>"),
]


@pytest.mark.parametrize(("english", "arabic"), KNOWN_TRANSLATIONS)
def test_known_interface_copy_has_arabic_translation(english, arabic):
    assert ARABIC_TEXT[english] == arabic
    assert translate(english, "ar") == arabic


@pytest.mark.parametrize(("english", "arabic"), DYNAMIC_TRANSLATIONS)
def test_dynamic_ui_templates_translate_without_losing_values(english, arabic):
    assert translate_dynamic(english, "ar") == arabic
    assert translate_ui_text(english, "ar") == arabic


@pytest.mark.parametrize("copy", ENGLISH_PASSTHROUGH)
def test_english_ui_copy_is_unchanged(copy):
    assert translate(copy, "en") == copy
    assert translate_dynamic(copy, "en") == copy


@pytest.mark.parametrize(("english", "arabic"), MARKUP_TRANSLATIONS)
def test_markdown_and_html_copy_translates_without_changing_markup(english, arabic):
    assert translate_markup(english, "ar") == arabic


@pytest.mark.parametrize("language", ["en", "fr"])
def test_markup_is_preserved_for_english_and_unknown_language(language):
    markup = "<div><strong>Tickets</strong></div>"
    assert translate_markup(markup, language) == markup


def test_main_applies_styles_after_language_selector_updates_state():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    main = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    calls = [
        node.value.func.id
        for node in main.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
    ]
    assert calls.index("topbar") < calls.index("inject_styles")


def test_style_block_bypasses_copy_translation_for_faster_language_reruns():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    inject_styles = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "inject_styles"
    )
    calls = [
        node.func
        for node in ast.walk(inject_styles)
        if isinstance(node, ast.Call)
    ]
    assert any(
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "st"
        and func.attr == "markdown"
        for func in calls
    )
    assert not any(isinstance(func, ast.Name) and func.id == "ui_markdown" for func in calls)


def test_hero_does_not_translate_its_large_background_image_data():
    source_path = Path(__file__).resolve().parents[1] / "frontend" / "streamlit.py"
    module = ast.parse(source_path.read_text(encoding="utf-8"))
    hero = next(
        node for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "hero"
    )
    calls = [
        node.func
        for node in ast.walk(hero)
        if isinstance(node, ast.Call)
    ]
    assert any(
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "st"
        and func.attr == "markdown"
        for func in calls
    )
    assert not any(isinstance(func, ast.Name) and func.id == "ui_markdown" for func in calls)
    assert sum(isinstance(func, ast.Name) and func.id == "tx" for func in calls) == 3


@pytest.mark.parametrize(("name_en", "name_ar", "language", "expected"), [
    ("Karnak Temple", "معبد الكرنك", "ar", "معبد الكرنك"),
    ("Karnak Temple", None, "ar", "Karnak Temple"),
    ("Karnak Temple", "معبد الكرنك", "en", "Karnak Temple"),
    (None, "معبد الكرنك", "en", "معبد الكرنك"),
])
def test_place_name_uses_selected_language_with_fallback(name_en, name_ar, language, expected):
    assert localized_place_name(name_en, name_ar, language) == expected
