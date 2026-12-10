"""Build data/declined_area.json.gz: where a home location declines set-up (area.py).

Source: Natural Earth 1:10m admin-0 countries, the Ukraine point-of-view file
(ne_10m_admin_0_countries_ukr), public domain. That file follows Ukraine's
internationally recognised borders, so Crimea and the other occupied
territories are Ukraine's polygon. (The default admin-0 file draws Crimea as
Russia's; it must not be used here.)

The area is Russia and Belarus MINUS a band along every land border with any
other country, Ukraine included. At 1:10m a border can sit kilometres from the
real line, and a home near one must never be declined by mistake, so errors
fall on the side of allowing. Coasts are not banded.

Each neighbour is clipped near the area, cut into 5-degree tiles, and each
tile buffered in its own azimuthal equidistant projection, so the band is
MARGIN_KM wide on the ground at every latitude. The result is simplified by
far less than the band (SIMPLIFY_DEG), rounded to 4 decimals, written with a
fixed gzip header so the same input gives the same bytes.

Needs shapely, pyproj and pyshp (developer machine only; nothing here runs in
Home Assistant):

    python tools/build_area.py --src <folder holding ne_10m_admin_0_countries_ukr.*>
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import pathlib

import shapefile
from pyproj import Transformer
from shapely.geometry import MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import transform, unary_union

STEM = "ne_10m_admin_0_countries_ukr"
COUNTRIES = ("RUS", "BLR")
ISO = ("RU", "BY")
MARGIN_KM = 10.0
SIMPLIFY_DEG = 0.005
TILE_DEG = 5.0
OUT = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "live_track_weather" / "data" / "declined_area.json.gz"


def _buffer_metric(geom, km: float):
    """Buffer by km on the ground: per 5-degree tile, in a projection centred on that tile's piece."""
    minx, miny, maxx, maxy = geom.bounds
    parts = []
    x = math.floor(minx / TILE_DEG) * TILE_DEG
    while x < maxx:
        y = math.floor(miny / TILE_DEG) * TILE_DEG
        while y < maxy:
            piece = geom.intersection(box(x, y, x + TILE_DEG, y + TILE_DEG))
            if not piece.is_empty:
                c = piece.representative_point()
                proj = f"+proj=aeqd +lat_0={c.y:.6f} +lon_0={c.x:.6f} +units=m +ellps=WGS84"
                fwd = Transformer.from_crs("EPSG:4326", proj, always_xy=True).transform
                inv = Transformer.from_crs(proj, "EPSG:4326", always_xy=True).transform
                parts.append(transform(inv, transform(fwd, piece).buffer(km * 1000.0, 32)))
            y += TILE_DEG
        x += TILE_DEG
    return unary_union(parts)


def _rings(poly: Polygon) -> list:
    return [[[round(a, 4), round(b, 4)] for a, b in ring.coords]
            for ring in [poly.exterior, *poly.interiors]]


def build(src: pathlib.Path) -> dict:
    r = shapefile.Reader(str(src / STEM), encoding="utf-8")
    names = [f[0] for f in r.fields[1:]]
    area, others = [], []
    for sr in r.iterShapeRecords():
        a3 = dict(zip(names, sr.record))["ADM0_A3"]
        g = shape(sr.shape.__geo_interface__)
        (area if a3 in COUNTRIES else others).append(g)
    area = unary_union(area)
    near = area.buffer(1.0)
    neighbours = unary_union([g.intersection(near) for g in others if g.intersects(near)])
    band = _buffer_metric(neighbours, MARGIN_KM)
    result = area.difference(band).simplify(SIMPLIFY_DEG, preserve_topology=True)
    polys = list(result.geoms) if isinstance(result, MultiPolygon) else [result]
    polys = sorted((p for p in polys if not p.is_empty), key=lambda p: (-p.area, p.bounds))
    version = (src / (STEM + ".VERSION.txt")).read_text(encoding="utf-8").strip()
    return {
        "meta": {
            "source": f"Natural Earth 1:10m admin-0 countries, Ukraine point of view ({STEM}), version {version}, public domain",
            "countries": list(ISO),
            "margin_km": MARGIN_KM,
            "simplify_deg": SIMPLIFY_DEG,
            "polygons": len(polys),
            "vertices": sum(len(ring) for p in polys for ring in _rings(p)),
        },
        "polygons": [_rings(p) for p in polys],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, type=pathlib.Path)
    doc = build(ap.parse_args().src)
    raw = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode("utf-8")
    OUT.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(f"{OUT.name}: {doc['meta']['polygons']} polygons, {doc['meta']['vertices']} vertices, "
          f"{len(raw)} b json, {OUT.stat().st_size} b gz")


if __name__ == "__main__":
    main()
