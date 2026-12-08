"""Create bilingual, source-labelled retrieval chunks for community places."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from app.models import CommunityPlace


@dataclass
class CommunityChunk:
    chunk_id: str
    place_id: str
    name: str
    name_ar: str
    city: str
    category: str
    language: str
    chunk_type: str
    source_url: str
    source_license: str
    fetched_at: str
    text: str


CATEGORY_LABELS = {
    "restaurant": ("restaurant", "مطعم"),
    "cafe": ("café", "مقهى"),
    "beach": ("beach", "شاطئ"),
    "attraction": ("attraction", "معلم سياحي"),
    "historic_site": ("historic site", "موقع تاريخي"),
}
CITY_LABELS_AR = {
    "Cairo": "القاهرة", "Giza": "الجيزة", "Memphis": "منف",
    "Alexandria": "الإسكندرية", "Luxor": "الأقصر", "Aswan": "أسوان",
    "Fayoum": "الفيوم", "Matrouh": "مطروح", "Siwa": "سيوة",
    "Red Sea": "البحر الأحمر", "South Sinai": "جنوب سيناء",
}
MEAL_LABELS_AR = {"breakfast": "الإفطار", "lunch": "الغداء", "dinner": "العشاء"}


def _chunks_for(place: CommunityPlace) -> list[CommunityChunk]:
    name_en = place.name.strip()
    name_ar = (place.name_ar or place.name).strip()
    category_en, category_ar = CATEGORY_LABELS.get(place.category, (place.category, place.category))
    meals_en = ", ".join(place.meals or []) or "not specified in OSM tags"
    meals_ar = "، ".join(MEAL_LABELS_AR.get(meal, meal) for meal in (place.meals or [])) or "غير محدد في وسوم OSM"
    hours_en = place.opening_hours or "not mapped"
    hours_ar = place.opening_hours or "غير مدون"
    city_ar = CITY_LABELS_AR.get(place.city, place.city)
    cuisine = place.cuisine or "not mapped"
    address = place.address or "not mapped"
    latlon = f"{place.latitude:.6f}, {place.longitude:.6f}"
    source_note_en = "Community-contributed OpenStreetMap information; not independently verified."
    source_note_ar = "بيانات مجتمعية من OpenStreetMap؛ لم يتم التحقق منها بشكل مستقل."
    rows = []
    for language in ("en", "ar"):
        if language == "en":
            offering = (
                f"Community place: {name_en}. City: {place.city}. Category: {category_en}. "
                f"Cuisine: {cuisine}. Meal services tagged in OSM: {meals_en}. "
                f"Community-listed opening hours: {hours_en}. {source_note_en}"
            )
            location = (
                f"Location record for {name_en} in {place.city}. Address: {address}. "
                f"Coordinates: {latlon}. Website: {place.website or 'not mapped'}. "
                f"Phone: {place.phone or 'not mapped'}. OpenStreetMap source: {place.source_url}."
            )
        else:
            offering = (
                f"مكان مجتمعي: {name_ar}. المدينة: {city_ar}. النوع: {category_ar}. "
                f"نوع المطبخ: {cuisine}. الوجبات المدونة في OSM: {meals_ar}. "
                f"ساعات العمل المدونة مجتمعيًا: {hours_ar}. {source_note_ar}"
            )
            location = (
                f"بيانات موقع {name_ar} في {city_ar}. العنوان: {address}. "
                f"الإحداثيات: {latlon}. الموقع الإلكتروني: {place.website or 'غير مدون'}. "
                f"الهاتف: {place.phone or 'غير مدون'}. مصدر OpenStreetMap: {place.source_url}."
            )
        for chunk_type, text in (("offerings", offering), ("location", location)):
            rows.append(CommunityChunk(
                chunk_id=f"{place.place_id}:{language}:{chunk_type}",
                place_id=place.place_id,
                name=name_en,
                name_ar=name_ar,
                city=place.city,
                category=place.category,
                language=language,
                chunk_type=chunk_type,
                source_url=place.source_url,
                source_license=place.source_license,
                fetched_at=place.fetched_at.isoformat(),
                text=text,
            ))
    return rows


def build_community_chunks(places: Iterable[CommunityPlace]) -> list[CommunityChunk]:
    """Produce separate offering/location chunks in EN and AR per place."""
    chunks = [chunk for place in places for chunk in _chunks_for(place)]
    chunks.sort(key=lambda item: (item.city.casefold(), item.name.casefold(), item.language, item.chunk_type))
    return chunks
