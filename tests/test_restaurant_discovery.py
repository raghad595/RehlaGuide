"""Forty offline tests for OpenStreetMap restaurant discovery and attribution.

Run with:
    .venv\Scripts\python.exe -m pytest -v tests\test_restaurant_discovery.py

All provider responses are mocked; this suite never calls Overpass.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from app.schemas import RestaurantSearchResponse
from app.services import restaurant_service as service


class FakeResponse:
    def __init__(self, payload=None, status=200, json_error=False):
        self.payload = payload
        self.status = status
        self.json_error = json_error

    def raise_for_status(self):
        if self.status >= 400:
            request = httpx.Request("POST", service.OVERPASS_URL)
            response = httpx.Response(self.status, request=request)
            raise httpx.HTTPStatusError("provider error", request=request, response=response)

    def json(self):
        if self.json_error:
            raise ValueError("invalid JSON")
        return self.payload


def _element(osm_id=7, *, amenity="restaurant", name="Nile Table", kind="node", tags=None):
    default_tags = {"amenity": amenity, "name": name, "cuisine": "Egyptian"}
    default_tags.update(tags or {})
    value = {"type": kind, "id": osm_id, "tags": default_tags}
    if kind == "node":
        value.update({"lat": 30.04, "lon": 31.23})
    else:
        value["center"] = {"lat": 30.04, "lon": 31.23}
    return value


@pytest.fixture(autouse=True)
def _clear_cache():
    service.clear_cache()
    yield
    service.clear_cache()


@pytest.mark.parametrize("city", list(service.CITY_CENTERS))
def test_supported_city_query_contains_its_center_and_radius(city):
    query = service.build_overpass_query(city)
    lat, lon = service.CITY_CENTERS[city]
    assert f"{lat},{lon}" in query and "around:7000" in query


def test_unsupported_city_is_rejected_before_network_call():
    with pytest.raises(ValueError, match="Unsupported restaurant destination"):
        service.build_overpass_query("Atlantis")


@pytest.mark.parametrize("category", ["all", "restaurant", "cafe", "fast_food", "food_court"])
def test_supported_categories_are_declared(category):
    assert category in service.ALLOWED_CATEGORIES


def test_unknown_category_is_rejected():
    with pytest.raises(ValueError, match="Category must be"):
        service.search_restaurants("Cairo", category="bar")


@pytest.mark.parametrize("limit", [0, 101])
def test_result_limit_is_bounded(limit):
    with pytest.raises(ValueError, match="Result limit"):
        service.search_restaurants("Cairo", limit=limit)


def test_node_element_parses_coordinates_and_source_link():
    item = service.parse_element(_element(), "Cairo")
    assert item.latitude == 30.04 and item.longitude == 31.23
    assert item.source_url == "https://www.openstreetmap.org/node/7"


def test_way_element_uses_center_coordinates():
    item = service.parse_element(_element(kind="way", osm_id=8), "Cairo")
    assert item.osm_id == "way/8" and item.latitude == 30.04


def test_relation_element_uses_center_coordinates():
    item = service.parse_element(_element(kind="relation", osm_id=9), "Cairo")
    assert item.osm_id == "relation/9"


def test_unrecognized_amenity_is_ignored():
    assert service.parse_element(_element(amenity="bar"), "Cairo") is None


def test_missing_venue_name_is_ignored():
    assert service.parse_element(_element(tags={"name": ""}), "Cairo") is None


def test_invalid_coordinates_are_ignored():
    value = _element()
    value["lat"] = 91
    assert service.parse_element(value, "Cairo") is None


def test_missing_way_center_is_ignored():
    value = _element(kind="way")
    value.pop("center")
    assert service.parse_element(value, "Cairo") is None


def test_address_is_built_from_address_tags():
    item = service.parse_element(_element(tags={"addr:housenumber": "12", "addr:street": "Nile St", "addr:suburb": "Zamalek"}), "Cairo")
    assert item.address == "12, Nile St, Zamalek"


def test_full_address_tag_takes_precedence():
    item = service.parse_element(_element(tags={"addr:full": "12 Nile Street, Cairo", "addr:street": "ignored"}), "Cairo")
    assert item.address == "12 Nile Street, Cairo"


def test_website_gets_https_scheme_when_missing():
    item = service.parse_element(_element(tags={"website": "example.org"}), "Cairo")
    assert item.website == "https://example.org"


def test_source_url_contains_osm_type_and_id():
    item = service.parse_element(_element(12, kind="relation"), "Cairo")
    assert item.source_url.endswith("/relation/12")


def test_result_is_explicitly_unverified_community_data():
    item = service.parse_element(_element(), "Cairo")
    assert item.is_verified is False
    assert "ratings" not in item.model_fields


def test_category_filter_only_returns_matching_venues(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [
        _element(1, amenity="restaurant"), _element(2, amenity="cafe", name="Tea House"),
    ]}))
    response = service.search_restaurants("Cairo", category="cafe")
    assert [item.category for item in response.results] == ["cafe"]


def test_text_filter_searches_venue_name(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [
        _element(1, name="Nile Table"), _element(2, name="Garden Café"),
    ]}))
    response = service.search_restaurants("Cairo", query="garden")
    assert [item.name for item in response.results] == ["Garden Café"]


def test_text_filter_searches_cuisine_and_address(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [
        _element(1, tags={"cuisine": "seafood"}),
        _element(2, tags={"addr:street": "Garden Road"}),
    ]}))
    assert len(service.search_restaurants("Cairo", query="seafood").results) == 1


def test_response_respects_result_limit(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [_element(i) for i in range(1, 6)]}))
    assert len(service.search_restaurants("Cairo", limit=2).results) == 2


def test_repeated_search_uses_city_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: (calls.append(1) or FakeResponse({"elements": [_element()]})))
    service.search_restaurants("Cairo")
    service.search_restaurants("Cairo")
    assert len(calls) == 1
    service.clear_cache()
    service.search_restaurants("Cairo")
    assert len(calls) == 2


def test_cache_is_separate_for_each_city(monkeypatch):
    calls = []
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: (calls.append(1) or FakeResponse({"elements": []})))
    service.search_restaurants("Cairo")
    service.search_restaurants("Giza")
    assert len(calls) == 2


def test_provider_http_error_becomes_domain_error(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse(status=503))
    with pytest.raises(service.RestaurantProviderError, match="temporarily unavailable"):
        service.search_restaurants("Cairo")


def test_invalid_provider_json_becomes_domain_error(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse(json_error=True))
    with pytest.raises(service.RestaurantProviderError):
        service.search_restaurants("Cairo")


def test_wrong_provider_payload_shape_is_rejected(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse([_element()]))
    with pytest.raises(service.RestaurantProviderError, match="unexpected response"):
        service.search_restaurants("Cairo")


def test_duplicate_osm_elements_are_deduplicated(monkeypatch):
    element = _element()
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [element, element]}))
    assert len(service.search_restaurants("Cairo").results) == 1


def test_query_bounds_result_size_and_categories():
    query = service.build_overpass_query("Alexandria")
    assert "out center tags 100" in query
    assert "restaurant|cafe|fast_food|food_court" in query


def test_request_sets_identifiable_user_agent(monkeypatch):
    captured = {}
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: (captured.update(k) or FakeResponse({"elements": []})))
    service.search_restaurants("Cairo")
    assert "RehlaGuide" in captured["headers"]["User-Agent"]


def test_request_sets_a_bounded_timeout(monkeypatch):
    captured = {}
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: (captured.update(k) or FakeResponse({"elements": []})))
    service.search_restaurants("Cairo")
    assert captured["timeout"].read == 15.0


def test_response_includes_visible_osm_attribution(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": []}))
    response = service.search_restaurants("Cairo")
    assert response.attribution_text == "© OpenStreetMap contributors"
    assert response.attribution_url == "https://www.openstreetmap.org/copyright"


def test_response_carries_provider_fetch_time(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": [_element()]}))
    response = service.search_restaurants("Cairo")
    assert isinstance(response.fetched_at, datetime)
    assert response.results[0].fetched_at == response.fetched_at


def test_empty_city_result_is_a_valid_response(monkeypatch):
    monkeypatch.setattr(service.httpx, "post", lambda *a, **k: FakeResponse({"elements": []}))
    response = service.search_restaurants("Cairo")
    assert isinstance(response, RestaurantSearchResponse) and response.results == []


def test_phone_and_opening_hours_are_preserved(monkeypatch):
    item = service.parse_element(_element(tags={"phone": "+20 2 123", "opening_hours": "Mo-Su 10:00-22:00"}), "Cairo")
    assert item.phone == "+20 2 123" and item.opening_hours == "Mo-Su 10:00-22:00"


def test_arabic_name_is_used_when_no_other_name_exists():
    item = service.parse_element(_element(tags={"name": "", "name:ar": "مطعم النيل"}), "Cairo")
    assert item.name == "مطعم النيل"


