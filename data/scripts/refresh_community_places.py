"""Fetch and store OpenStreetMap places for every supported destination.

Run from the repository root with the project interpreter:
    .venv/Scripts/python.exe data/scripts/refresh_community_places.py

Records are community data, carry OSM attribution, and are never marked verified.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.services import community_place_service


def main() -> int:
    failed = False
    for city in community_place_service.CITY_CENTERS:
        try:
            result = community_place_service.search_places(city, refresh=True)
        except community_place_service.CommunityPlaceProviderError as exc:
            print(f"{city}: refresh failed: {exc}")
            failed = True
            continue
        counts: dict[str, int] = {}
        for place in result.results:
            counts[place.category] = counts.get(place.category, 0) + 1
        count_text = ", ".join(f"{category}={count}" for category, count in sorted(counts.items())) or "no mapped results"
        target = "TARGET MET" if len(result.results) >= 20 else "BELOW 20-PLACE TARGET"
        print(f"{city}: {len(result.results)} places ({count_text}) — {target}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
