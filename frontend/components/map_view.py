"""Folium maps: itinerary route map and the all-attractions overview map."""
from __future__ import annotations

import html
from typing import Dict, List, Optional

import folium
from folium import plugins

EGYPT_CENTER = [26.8206, 30.8025]
DAY_COLORS = {1: "#1f6feb", 2: "#1a7f37", 3: "#8250df"}   # blue, green, purple
DAY4_PLUS = "#e8710a"                                       # orange


def day_color(day: int) -> str:
    return DAY_COLORS.get(day, DAY4_PLUS)


def _numbered_icon(n: int, color: str) -> folium.DivIcon:
    return folium.DivIcon(
        icon_size=(28, 28), icon_anchor=(14, 14),
        html=(f'<div style="background:{color};color:#fff;border:2px solid #fff;border-radius:50%;'
              f'width:28px;height:28px;display:flex;align-items:center;justify-content:center;'
              f'font-weight:700;font-size:13px;box-shadow:0 1px 4px rgba(0,0,0,.45)">{n}</div>'),
    )


def _popup(stop: Dict, day: int, lang: str) -> folium.Popup:
    name = stop["name_ar"] if lang == "ar" else stop["name_en"]
    direction = "rtl" if lang == "ar" else "ltr"
    day_label = f"اليوم {day}" if lang == "ar" else f"Day {day}"
    body = (f'<div dir="{direction}" style="font-family:sans-serif;min-width:190px">'
            f'<b>{html.escape(name)}</b><br>'
            f'{day_label} · {html.escape(stop["start_time"])}–{html.escape(stop["end_time"])}<br>'
            f'<span style="color:#555">{html.escape(stop["applicable_ticket_price"])}</span></div>')
    return folium.Popup(body, max_width=280)


def build_itinerary_map(itinerary: Optional[Dict], lang: str = "en") -> folium.Map:
    """Numbered, day-coloured markers + a dashed animated route per day; fits bounds to the stops.
    With no itinerary (or no stops) it returns a map centred on Egypt."""
    m = folium.Map(location=EGYPT_CENTER, zoom_start=6, tiles="OpenStreetMap", control_scale=True)
    points: List[List[float]] = []
    for day in (itinerary or {}).get("days", []):
        n, color = day["day_number"], day_color(day["day_number"])
        route = []
        group = folium.FeatureGroup(name=(f"اليوم {n}" if lang == "ar" else f"Day {n}"))
        for stop in day["stops"]:
            loc = [stop["latitude"], stop["longitude"]]
            route.append(loc)
            folium.Marker(loc, icon=_numbered_icon(stop["stop_order"], color),
                          popup=_popup(stop, n, lang),
                          tooltip=stop["name_ar"] if lang == "ar" else stop["name_en"]).add_to(group)
        if len(route) > 1:
            plugins.AntPath(route, color=color, weight=4, dash_array=[8, 14], delay=900, opacity=0.85).add_to(group)
        group.add_to(m)
        points.extend(route)
    if points:
        if len(points) == 1:   # a box around the single stop (fit_bounds on one point zooms to max)
            lat, lon = points[0]
            m.fit_bounds([[lat - 0.02, lon - 0.02], [lat + 0.02, lon + 0.02]])
        else:
            m.fit_bounds(points, padding=(30, 30))
        if len((itinerary or {}).get("days", [])) > 1:
            folium.LayerControl(collapsed=True).add_to(m)
    return m


def build_overview_map(attractions: List[Dict], lang: str = "en") -> folium.Map:
    """Every verified attraction (green = open, red = closed), centred on Egypt."""
    m = folium.Map(location=EGYPT_CENTER, zoom_start=6, tiles="OpenStreetMap", control_scale=True)
    for a in attractions:
        name = a["name_ar"] if lang == "ar" else a["name_en"]
        folium.CircleMarker(
            [a["latitude"], a["longitude"]], radius=7, weight=2,
            color="#137333" if a["is_open"] else "#c5221f", fill=True, fill_opacity=0.75,
            tooltip=f'{name} · {a["city"]}',
        ).add_to(m)
    if attractions:   # show every site (Siwa is far west, Abu Simbel far south)
        m.fit_bounds([[a["latitude"], a["longitude"]] for a in attractions], padding=(20, 20))
    return m


def build_point_map(lat: float, lon: float, label: str) -> folium.Map:
    m = folium.Map(location=[lat, lon], zoom_start=14, tiles="OpenStreetMap")
    folium.Marker([lat, lon], tooltip=label).add_to(m)
    return m
