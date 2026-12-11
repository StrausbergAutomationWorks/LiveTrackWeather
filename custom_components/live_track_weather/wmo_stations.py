"""Where a WMO station is, and one record per station from several sources.

Some station reports carry no position (several GTS bulletins from Central Asia that DWD's gateway republishes on
WIS2 give block and station number only). WMO's own station register, OSCAR/Surface, has it: its public station
search (OSCAR_SEARCH, no key) lists every registered station with its WIGOS identifiers, position, elevation, name
and declared status. Each installation fetches the register for itself (oscar_urls(), a few tens of MB, monthly
is plenty) and keeps the compact index build_index() makes from it; nothing of it ships with the integration.

A report is matched to the register by its WIGOS identifier, else by its WMO index as "0-20000-0-NNNNN", else by
a station some country registers under its own issuer with the WMO index as its local identifier
("0-398-0-35042" for Kazakhstan's Zhitikara): that last match is used only when one operational station has it.

A station can arrive twice: as a GTS bulletin through DWD's gateway and from its own country's WIS2 node, or as two
messages for one hour. merge() keeps, per station, the latest observation time, and fills what that report lacks
from other reports of the same time, so nothing that either carried is lost.

Pure Python, no Home Assistant import.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable

OSCAR_SEARCH = "https://oscar.wmo.int/surface/rest/api/search/station"
OSCAR_FACILITY_TYPES = ("landFixed", "seaFixed", "lakeRiverFixed")   # fixed stations; ships and buoys move
_WMO_LOCAL = re.compile(r"0-\d+-0-(\d{5})")


def oscar_urls() -> list[str]:
    """The station search, one request per kind of fixed station (the search answers up to 50,000 a page)."""
    return [f"{OSCAR_SEARCH}?facilityType={t}" for t in OSCAR_FACILITY_TYPES]


def build_index(pages: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """The station search's answers -> {"wigos": {id: [lat, lon, elevation_m or None, name or None,
    operational]}, "by_index": {"NNNNN": [ids under another issuer with that local identifier and issue 0]}}."""
    wigos: dict[str, list] = {}
    for page in pages:
        for s in (page or {}).get("stationSearchResults") or []:
            lat, lon = s.get("latitude"), s.get("longitude")
            if not _number(lat) or not _number(lon):
                continue
            elev = s.get("elevation")
            row = [round(float(lat), 6), round(float(lon), 6), float(elev) if _number(elev) else None,
                   (s.get("name") or "").strip() or None,
                   (s.get("stationStatusCode") or s.get("declaredStatus") or "").lower().startswith(("operational", "partly"))]
            for w in s.get("wigosStationIdentifiers") or []:
                wid = (w.get("wigosStationIdentifier") or "").strip()
                if wid and (wid not in wigos or (row[4] and not wigos[wid][4])):
                    wigos[wid] = row
    by_index: dict[str, list[str]] = {}
    for wid in wigos:
        m = _WMO_LOCAL.fullmatch(wid)
        if m and not wid.startswith("0-20000-"):
            by_index.setdefault(m.group(1), []).append(wid)
    return {"wigos": wigos, "by_index": by_index}


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def wmo_index(rec: dict[str, Any]) -> str | None:
    b, s = rec.get("wmo_block"), rec.get("wmo_station")
    if not _number(b) or not _number(s):
        return None
    return "%05d" % (int(b) * 1000 + int(s))


def locate(index: dict[str, Any], rec: dict[str, Any]) -> tuple[str, list] | None:
    """(the register's WIGOS id, its row) for a report, or None."""
    wigos = index.get("wigos") or {}
    wid = rec.get("wigos_id")
    if wid and wid in wigos:
        return wid, wigos[wid]
    idx = wmo_index(rec)
    if idx is None:
        return None
    wid = "0-20000-0-" + idx
    if wid in wigos:
        return wid, wigos[wid]
    live = [w for w in (index.get("by_index") or {}).get(idx, ()) if wigos.get(w, [None] * 5)[4]]
    if len(live) == 1:
        return live[0], wigos[live[0]]
    return None


def fill_position(index: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """The report, with the register's position (and elevation and name where the report has none) when it
    carries no position of its own; position_source says where the position came from."""
    if _number(rec.get("latitude")) and _number(rec.get("longitude")):
        return rec if "position_source" in rec else {**rec, "position_source": "report"}
    hit = locate(index, rec)
    if hit is None:
        return rec
    wid, (lat, lon, elev, name, _op) = hit
    out = {**rec, "latitude": lat, "longitude": lon, "position_source": "oscar", "oscar_wigos_id": wid}
    if elev is not None and not _number(rec.get("elevation_m")):
        out["elevation_m"] = elev
    if name and not rec.get("station_name"):
        out["station_name"] = name
    return out


def station_key(rec: dict[str, Any]) -> str | None:
    """One name per station: its WIGOS id, else "0-20000-0-" and its WMO index, else "ship:" and its call sign."""
    if rec.get("wigos_id"):
        return rec["wigos_id"]
    idx = wmo_index(rec)
    if idx is not None:
        return "0-20000-0-" + idx
    if rec.get("ship_id"):
        return "ship:" + rec["ship_id"]
    return None


def obs_time(rec: dict[str, Any]) -> tuple:
    return tuple(int(rec[k]) if _number(rec.get(k)) else -1 for k in ("year", "month", "day", "hour", "minute"))


def merge(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """One record per station: the latest observation time, each field from the first report of that time that
    has it (a list from the first that has one); reports that name the station by its WIGOS id come first, then
    those that give only its WMO index, each in the order given. sources lists the source of every report used.
    A report naming no station is kept on its own. A WMO index and a WIGOS id are one station when a report
    carries both."""
    alias: dict[str, str] = {}
    groups: dict[str, list[dict]] = {}
    loose = []
    for r in records:
        key = station_key(r)
        if key is None:
            loose.append(r)
            continue
        idx = wmo_index(r)
        if idx is not None and r.get("wigos_id"):
            alias["0-20000-0-" + idx] = r["wigos_id"]
        groups.setdefault(key, []).append(r)
    for short, full in alias.items():
        if short in groups and short != full:
            groups.setdefault(full, []).extend(groups.pop(short))
    out = []
    for rs in groups.values():
        latest = max(obs_time(r) for r in rs)
        same = [r for r in rs if obs_time(r) == latest]
        merged: dict[str, Any] = {}
        sources = []
        for r in same:
            for k, v in r.items():
                if k == "source":
                    continue
                if k not in merged or merged[k] in (None, [], ""):
                    merged[k] = v
            if r.get("source") and r["source"] not in sources:
                sources.append(r["source"])
        if sources:
            merged["sources"] = sources
        out.append(merged)
    return out + loose
