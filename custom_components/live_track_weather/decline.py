"""Installations in Russia and Belarus are declined.

Two tests, in order:

1. Home Assistant's configured country is Russia (RU) or Belarus (BY). This
   alone declines, wherever the home location is.
2. The home location lies inside Russia or Belarus, as drawn in
   data/declined_area.json.gz (built by tools/build_area.py). That area follows
   Ukraine's internationally recognised borders, so a home in Crimea or any
   other occupied territory of Ukraine is NOT inside it. It stops 10 km short of
   every land border with another country, so a home near a border is never
   declined by a coarse line.

Set-up is refused (config_flow.py) and an existing entry refuses to load
(__init__.py). The check is a deterrent: a changed setting or a fork defeats it.

No Home Assistant imports: the tests load this module on its own.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

DECLINED_COUNTRIES = frozenset({"RU", "BY"})
AREA_FILE = Path(__file__).parent / "data" / "declined_area.json.gz"

_cache: list | None = None


def load_area(path: Path = AREA_FILE) -> list:
    """The area as polygons, each [bbox, rings]. Blocking: call from an executor."""
    doc = json.loads(gzip.decompress(path.read_bytes()))
    out = []
    for rings in doc["polygons"]:
        xs = [p[0] for p in rings[0]]
        ys = [p[1] for p in rings[0]]
        out.append(((min(xs), min(ys), max(xs), max(ys)), rings))
    return out


def area() -> list:
    """load_area(), read once per run. Blocking the first time."""
    global _cache
    if _cache is None:
        _cache = load_area()
    return _cache


def _in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def in_area(lat: float, lon: float, polygons: list) -> bool:
    """True when the point is inside the area (even-odd, so a polygon's holes are outside)."""
    x = ((lon + 180.0) % 360.0) - 180.0
    y = lat
    for (minx, miny, maxx, maxy), rings in polygons:
        if minx <= x <= maxx and miny <= y <= maxy:
            if sum(_in_ring(x, y, ring) for ring in rings) % 2:
                return True
    return False


def declined(country: str | None, lat: float | None, lon: float | None, polygons: list) -> str | None:
    """Why this installation is declined ("country" or "location"), or None when it is not."""
    if (country or "").strip().upper() in DECLINED_COUNTRIES:
        return "country"
    if lat is None or lon is None:
        return None
    if in_area(float(lat), float(lon), polygons):
        return "location"
    return None


async def async_declined(hass) -> str | None:
    """declined() for this Home Assistant's configured country and home location."""
    polygons = await hass.async_add_executor_job(area)
    cfg = hass.config
    return declined(cfg.country, cfg.latitude, cfg.longitude, polygons)
