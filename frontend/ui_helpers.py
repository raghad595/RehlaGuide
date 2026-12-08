"""Pure localization helpers shared by Streamlit navigation and UI checks."""
from __future__ import annotations

ARABIC_NAVIGATION = {
    "Home": "الرئيسية",
    "Explore places": "استكشف الأماكن",
    "My trip": "رحلتي",
    "AI trip planner": "مخطط الرحلة",
    "Destinations": "الوجهات",
    "Restaurants & cafés": "مطاعم ومقاهي",
    "About": "حول التطبيق",
    "Admin": "الإدارة",
}


def layout_direction(language: str | None) -> str:
    return "rtl" if language == "ar" else "ltr"


def localized_place_name(name_en: str | None, name_ar: str | None, language: str | None) -> str:
    """Use the catalog's Arabic name when available, with a safe English fallback."""
    if language == "ar" and name_ar:
        return name_ar
    return name_en or name_ar or ""


def navigation_labels(language: str | None) -> dict[str, str]:
    return ARABIC_NAVIGATION.copy() if language == "ar" else {
        label: label for label in ARABIC_NAVIGATION
    }


def page_for_navigation(label: str, language: str | None) -> str:
    canonical = {value: key for key, value in navigation_labels(language).items()}
    return canonical.get(label, label)
