"""Observed weather from WMO WIS2: one dot per weather station worldwide (06_MAP_CONTRACT_WEATHER.md D23).

The world's national weather services publish their station reports on WMO's WIS2 as BUFR, announced by MQTT
notifications on WMO's Global Brokers. This module holds what does not talk to the network or to Home Assistant:

* parse_notification(): a notification's centre, data (when the notice carries it inline), canonical link and
  Point; core data only, by its topic.
* StationStore: one station per WIGOS id, else WMO index, else ship call sign, holding the reports of its latest
  observation time; a report older than KEEP_S leaves, one more than FUTURE_S ahead is not taken, and a report with
  no observed value never replaces one with values (it is passed over; the held report still leaves by KEEP_S). It is saved to and
  read back from .storage (to_json, from_json), so a restart does not empty the map.
* build(): the stations merged (wmo_stations.merge), placed (the report's position, else the notice's Point, else
  WMO's register), styled by air temperature (design B: 10 degC bands) and written as a D19 point file in the user's
  Home Assistant unit system, by the rule Home Assistant's weather entities use: temperature in the system's unit;
  pressure inHg under US customary, else hPa; wind mph under US customary, else km/h; visibility in the system's
  length unit; precipitation in its accumulated-precipitation unit; snow depth in or cm and waves ft or m.
* decode_batch(): notices' files decoded with bufr_obs (blocking: one executor job at a time, since bufr_obs keeps
  one decoder).

No Home Assistant imports: the tests load this module on its own.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import math
import re
from datetime import datetime, timezone
from typing import Any, Iterable

from . import wmo_stations as ws

# WMO WIS2 Global Brokers, in the order tried; each publishes the same notices to the public user everyone/everyone
# (WMO's published read access). The first is the one D23 names; the others are its fallbacks, in the order they
# answered when measured side by side for 8 minutes (2026-12-12 05:24-05:32Z): Meteo-France, CMA and INMET carried
# the same notices (99.9-100 % of the 1,399 seen), latency p50 0.3, 0.8 and 1.0 s; NOAA's did not accept a connection.
BROKERS = ("globalbroker.meteo.fr", "gb.wis.cma.cn", "globalbroker.inmet.gov.br", "wis2globalbroker.nws.noaa.gov")
PORT = 8883
USERNAME = PASSWORD = "everyone"
# Core data only, by topic (D23): every centre's own surface observations, and the GTS bulletins DWD's gateway
# republishes (they carry stations no national node publishes).
GTS_CENTRE = "de-dwd-gts-to-wis2"
TOPICS = ("origin/a/wis2/+/data/core/weather/surface-based-observations/#",
          f"origin/a/wis2/{GTS_CENTRE}/data/core/I/S/#")
# ... except EUMETSAT's ISXX bulletins on that gateway: satellite products, not station reports (MEASURED in report
# 378 section 12.1: 13,566 of them, 17.8 MB, in the 23Z hour of 2026-12-10), so they are not downloaded or decoded.
GTS_SKIP = (("I", "S", "X", "X"), "EUSR")

KEEP_S = 12 * 3600          # a report older than this leaves the map
FUTURE_S = 15 * 60          # a report dated further ahead than this is not taken
BUILD_S = 600               # the point file is rebuilt this often
SAVE_S = 3600               # the held stations are written to .storage this often, and at shutdown
LINK_MAX_AGE_S = 1800       # a link not fetched within this long is dropped
BLOCK_DEFAULT_S = 600       # a host answering 429 or 503 without Retry-After is left alone this long
BACKOFF_MIN_S = 5           # reconnecting: 5 s, doubling ...
BACKOFF_MAX_S = 600         # ... to 10 minutes
OSCAR_REFRESH_S = 30 * 86400    # WMO's register, fetched monthly
OSCAR_RETRY_S = 86400           # a failed fetch is tried again the next day
RECORDS_PER_STATION = 6     # reports of one station and time kept at most

LAYER = "wis2_stations"
STATIONS_STORE_KEY = "saw_wis2_stations"    # SAW-neutral names: shared caches of public data
OSCAR_STORE_KEY = "saw_oscar_stations"
STORE_VERSION = 1
ATTRIBUTION = "Observations: national weather services through WMO WIS2 (WMO Unified Data Policy, core data)"
POINT_ORDER = -1            # beneath every other point layer: the stations are the background

US = "us_customary"
METRIC = "metric"

# What a held report keeps: the fields the merge, the placing and the popup read. Everything else bufr_obs gives
# (the period lists, present weather, swell) is dropped on arrival.
KEEP_FIELDS = frozenset((
    "station_name", "wmo_block", "wmo_station", "ship_id", "wigos_id", "latitude", "longitude", "elevation_m",
    "year", "month", "day", "hour", "minute", "air_temperature_k", "dew_point_k", "relative_humidity",
    "pressure_msl_pa", "pressure_station_pa", "wind_direction_deg", "wind_speed_ms", "wind_gust_ms",
    "wind_gust_minutes", "visibility_m", "cloud_cover_pct", "snow_depth_m", "sea_temperature_k", "wave_height_m",
    "wave_period_s", "precipitation_1h_kg_m2", "precipitation_3h_kg_m2", "precipitation_6h_kg_m2",
    "precipitation_12h_kg_m2", "precipitation_24h_kg_m2", "max_temperature_k", "max_temperature_minutes",
    "min_temperature_k", "min_temperature_minutes", "source", "notif_point", "received"))

COLUMNS = (("station", "Station"), ("observed", "Observed"), ("temperature", "Temperature"), ("wind", "Wind"),
           ("pressure", "Pressure"), ("sky", "Sky"), ("precipitation", "Precipitation"), ("high_low", "High / low"),
           ("snow_depth", "Snow depth"), ("sea", "Sea"), ("source", "Source"))
# the columns that are observations: a station with none of them gets no dot
OBSERVED_COLUMNS = ("temperature", "wind", "pressure", "sky", "precipitation", "high_low", "snow_depth", "sea")

# design B: (style, lower bound degC or None, upper bound degC or None, colour)
BANDS = (("t1", None, -20, "#5E3C99"), ("t2", -20, -10, "#3B6FB6"), ("t3", -10, 0, "#6BAED6"),
         ("t4", 0, 10, "#74C476"), ("t5", 10, 20, "#FED976"), ("t6", 20, 30, "#FD8D3C"), ("t7", 30, None, "#D7301F"))
NO_TEMPERATURE = ("t0", "#BDBDBD")
RADIUS = 3
OUTLINE = "#37474F"

COMPASS = "N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split()
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_TRAILING_PAD = re.compile(r"[._\s]{2,}$|[._]+$")


def _number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


# ---------------------------------------------------------------------------------------------- notifications

def inline_data(props: dict[str, Any]) -> bytes | None:
    """The data a notice carries in properties.content, or None. Base64 or text; gzip (or base64 of gzip) undone."""
    c = props.get("content") if isinstance(props, dict) else None
    if not isinstance(c, dict) or not isinstance(c.get("value"), str) or not c["value"]:
        return None
    try:
        if c.get("encoding") == "base64":
            data = base64.b64decode(c["value"], validate=False)
        else:
            data = c["value"].encode("utf-8")
        if data[:4] == b"H4sI":
            data = base64.b64decode(data)
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
    except (binascii.Error, ValueError, OSError, EOFError):
        return None
    return data or None


def parse_notification(topic: str, body: Any) -> dict[str, Any] | None:
    """A WIS2 notice (topic, parsed JSON) -> {"centre", "data_id", "data", "href", "point"}; None when it is not
    core data or not a notice. data is the inline file or None; href the canonical link (http or https) or None;
    point [lon, lat] of a GeoJSON Point or None."""
    parts = topic.split("/")
    if len(parts) < 6 or parts[0] != "origin" or parts[4] != "data" or parts[5] != "core":
        return None
    if parts[3] == GTS_CENTRE and tuple(parts[6:10]) == GTS_SKIP[0] and parts[-1] == GTS_SKIP[1]:
        return None
    if not isinstance(body, dict):
        return None
    props = body.get("properties")
    if not isinstance(props, dict):
        return None
    href = None
    for link in body.get("links") or []:
        if isinstance(link, dict) and link.get("rel") == "canonical" and isinstance(link.get("href"), str) \
                and link["href"].startswith(("https://", "http://")):
            href = link["href"]
            break
    point = None
    geom = body.get("geometry")
    if isinstance(geom, dict) and geom.get("type") == "Point" and isinstance(geom.get("coordinates"), list) \
            and len(geom["coordinates"]) >= 2:
        lon, lat = geom["coordinates"][:2]
        if _valid_position(lat, lon):
            point = [float(lon), float(lat)]
    data = inline_data(props)
    if data is None and href is None:
        return None
    return {"centre": parts[3], "data_id": props.get("data_id"), "data": data, "href": href, "point": point}


def is_bufr(data: bytes) -> bool:
    """BUFR, possibly behind a GTS bulletin's heading. Anything else (XML, CSV) is not read."""
    return data.find(b"BUFR", 0, 512) >= 0


def decode_batch(items: Iterable[tuple[bytes, dict[str, Any]]]) -> tuple[list[tuple[list[dict], dict]], dict[str, int]]:
    """[(file, meta)] -> ([(records, meta)], counts). Blocking; call it from an executor, one batch at a time."""
    from . import bufr_obs
    out, counts = [], {"files": 0, "not_bufr": 0, "failed_messages": 0, "records": 0}
    for data, meta in items:
        if not is_bufr(data):
            counts["not_bufr"] += 1
            continue
        try:
            records, failed = bufr_obs.decode_file(data)
        except Exception:   # noqa: BLE001 - one bad file must not stop the batch
            records, failed = [], 1
        counts["files"] += 1
        counts["failed_messages"] += failed
        counts["records"] += len(records)
        if records:
            out.append((records, meta))
    return out, counts


# ---------------------------------------------------------------------------------------------- the stations

def obs_epoch(rec: dict[str, Any]) -> float | None:
    """The report's observation time as UTC epoch seconds, or None when it has no valid date and hour."""
    t = ws.obs_time(rec)
    if min(t[:4]) < 0:
        return None
    try:
        return datetime(t[0], t[1], t[2], t[3], max(t[4], 0), tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def slim(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k in KEEP_FIELDS}


class StationStore:
    """Per station (wmo_stations.station_key, with a WMO index folded into the WIGOS id a report pairs it with): the
    reports of its latest observation time. Plain data, so a snapshot can be built in an executor."""

    def __init__(self) -> None:
        self.groups: dict[str, dict[str, Any]] = {}    # key -> {"t": epoch, "recs": [report, ...], "obs": bool}
        self.alias: dict[str, str] = {}                # "0-20000-0-NNNNN" -> WIGOS id

    def __len__(self) -> int:
        return len(self.groups)

    def _put(self, key: str, t: float, rec: dict[str, Any]) -> bool:
        g = self.groups.get(key)
        observed = has_observation(rec)
        if g is None or t > g["t"]:
            if g is not None and g["obs"] and not observed:
                return False                # an empty report never replaces one with values
            self.groups[key] = {"t": t, "recs": [rec], "obs": observed}
            return True
        if t == g["t"] and len(g["recs"]) < RECORDS_PER_STATION:
            g["recs"] = g["recs"] + [rec]   # a new list: a snapshot taken before keeps its own
            g["obs"] = g["obs"] or observed
            return True
        return False

    def add(self, records: Iterable[dict[str, Any]], meta: dict[str, Any], now: float) -> int:
        """Take a file's reports; meta carries the notice's centre and Point. Returns how many were kept."""
        kept = 0
        for r in records:
            key = ws.station_key(r)
            if key is None:
                continue
            t = obs_epoch(r)
            if t is None:
                t = now
            if t > now + FUTURE_S or now - t > KEEP_S:
                continue
            idx = ws.wmo_index(r)
            if idx is not None and r.get("wigos_id"):
                short = "0-20000-0-" + idx
                if short != r["wigos_id"]:
                    self.alias[short] = r["wigos_id"]
                    moved = self.groups.pop(short, None)
                    if moved:
                        for old in moved["recs"]:
                            self._put(r["wigos_id"], moved["t"], old)
            key = self.alias.get(key, key)
            rec = slim(r)
            rec["source"] = meta.get("centre")
            if meta.get("point"):
                rec["notif_point"] = meta["point"]
            rec["received"] = round(now)
            kept += self._put(key, t, rec)
        return kept

    def expire(self, now: float) -> int:
        old = [k for k, g in self.groups.items() if now - g["t"] > KEEP_S]
        for k in old:
            del self.groups[k]
        live = set(self.groups)
        self.alias = {a: w for a, w in self.alias.items() if w in live}
        return len(old)

    def snapshot(self) -> list[dict[str, Any]]:
        """Every held report, for build() in an executor (the lists are never changed in place)."""
        return [r for g in list(self.groups.values()) for r in g["recs"]]

    def to_json(self) -> dict[str, Any]:
        return {"version": STORE_VERSION, "groups": {k: {"t": g["t"], "recs": g["recs"]}
                                                     for k, g in list(self.groups.items())},
                "alias": dict(self.alias)}

    @classmethod
    def from_json(cls, doc: Any, now: float) -> StationStore:
        """What .storage held; anything malformed is passed over, and reports past KEEP_S are not taken back."""
        store = cls()
        if not isinstance(doc, dict) or doc.get("version") != STORE_VERSION:
            return store
        for key, g in (doc.get("groups") or {}).items():
            if not isinstance(key, str) or not isinstance(g, dict) or not _number(g.get("t")):
                continue
            recs = [slim(r) for r in g.get("recs") or [] if isinstance(r, dict)]
            if recs and -FUTURE_S <= now - g["t"] <= KEEP_S:
                recs = recs[:RECORDS_PER_STATION]
                store.groups[key] = {"t": float(g["t"]), "recs": recs,
                                     "obs": any(has_observation(r) for r in recs)}
        alias = doc.get("alias")
        if isinstance(alias, dict):
            store.alias = {a: w for a, w in alias.items()
                           if isinstance(a, str) and isinstance(w, str) and w in store.groups}
        return store


# ---------------------------------------------------------------------------------------------- the point file

def _valid_position(lat: Any, lon: Any) -> bool:
    return (_number(lat) and _number(lon) and -90 <= lat <= 90 and -180 <= lon <= 180
            and not (lat == 0 and lon == 0))


def place(rec: dict[str, Any], index: dict[str, Any] | None) -> tuple[dict[str, Any], float, float, str] | None:
    """(the report, filled from the register when that placed it; latitude; longitude; where the position came
    from: "report", "notification" or "oscar"), or None when it cannot be placed."""
    if _valid_position(rec.get("latitude"), rec.get("longitude")):
        return rec, float(rec["latitude"]), float(rec["longitude"]), "report"
    p = rec.get("notif_point")
    if isinstance(p, list) and len(p) == 2 and _valid_position(p[1], p[0]):
        return rec, float(p[1]), float(p[0]), "notification"
    if index:
        bare = {k: v for k, v in rec.items() if k not in ("latitude", "longitude")}
        filled = ws.fill_position(index, bare)
        if filled.get("position_source") == "oscar" and _valid_position(filled.get("latitude"),
                                                                         filled.get("longitude")):
            return filled, float(filled["latitude"]), float(filled["longitude"]), "oscar"
    return None


def clean_name(name: Any) -> str | None:
    """A GTS name padded with dots or underscores, trimmed."""
    if not isinstance(name, str):
        return None
    return _TRAILING_PAD.sub("", name).strip() or None


def _temp(k: float, system: str) -> str:
    """Whole degF, or degC to one decimal; never "-0" (+ 0.0 turns -0.0 into 0.0)."""
    if system == US:
        return "%d °F" % round((k - 273.15) * 9 / 5 + 32)
    return "%.1f °C" % (round(k - 273.15, 1) + 0.0)


def _speed(ms: float, system: str) -> str:
    return "%d mph" % round(ms * 2.236936) if system == US else "%d km/h" % round(ms * 3.6)


def _pressure(pa: float, system: str) -> str:
    return "%.2f inHg" % (pa / 3386.389) if system == US else "%.1f hPa" % (pa / 100)


def _distance(m: float, system: str) -> str:
    return ("%g mi" % round(m / 1609.344, 1)) if system == US else ("%g km" % round(m / 1000, 1))


def _precip(kg_m2: float, system: str) -> str:
    if kg_m2 < 0:
        return "trace"
    return ("%.2f in" % (kg_m2 / 25.4)) if system == US else ("%g mm" % round(kg_m2, 1))


def _period(minutes: Any) -> str:
    return "%d min" % minutes if minutes < 60 else "%g h" % (minutes / 60)


def columns(rec: dict[str, Any], system: str, position_source: str) -> dict[str, str]:
    """The popup's lines for one merged station, by column key; a column with nothing to say is absent."""
    v: dict[str, str] = {}
    name = clean_name(rec.get("station_name"))
    idx = ws.wmo_index(rec)
    ident = rec.get("wigos_id") or rec.get("oscar_wigos_id") or (("0-20000-0-" + idx) if idx else None)
    if rec.get("ship_id"):
        ship = rec["ship_id"]
        v["station"] = "%s (ship or buoy %s)" % (name, ship) if name and name != ship else "ship or buoy %s" % ship
    else:
        v["station"] = "%s (%s)" % (name, ident) if name and ident else (name or ident or "?")
    t = ws.obs_time(rec)
    if min(t[:4]) >= 0 and 1 <= t[1] <= 12:
        v["observed"] = "%02d:%02d UTC %d %s" % (t[3], max(t[4], 0), t[2], MONTHS[t[1] - 1])
    tp = []
    if _number(rec.get("air_temperature_k")):
        tp.append(_temp(rec["air_temperature_k"], system))
    if _number(rec.get("dew_point_k")):
        tp.append("dew point " + _temp(rec["dew_point_k"], system))
    if _number(rec.get("relative_humidity")):
        tp.append("humidity %d %%" % round(rec["relative_humidity"]))
    if tp:
        v["temperature"] = ", ".join(tp)
    w = []
    if _number(rec.get("wind_speed_ms")):
        if rec["wind_speed_ms"] > 0:
            s = _speed(rec["wind_speed_ms"], system)
            if _number(rec.get("wind_direction_deg")):
                d = rec["wind_direction_deg"]
                s += " from %s (%d°)" % (COMPASS[int((d % 360) / 22.5 + 0.5) % 16], round(d))
        else:
            s = "calm"
        w.append(s)
    if _number(rec.get("wind_gust_ms")):
        g = "gusts " + _speed(rec["wind_gust_ms"], system)
        if _number(rec.get("wind_gust_minutes")) and rec["wind_gust_minutes"] > 0:
            g += " (%s)" % _period(rec["wind_gust_minutes"])
        w.append(g)
    if w:
        v["wind"] = ", ".join(w)
    if _number(rec.get("pressure_msl_pa")):
        v["pressure"] = _pressure(rec["pressure_msl_pa"], system) + " at sea level"
    elif _number(rec.get("pressure_station_pa")):
        v["pressure"] = _pressure(rec["pressure_station_pa"], system) + " at the station"
    sky = []
    if _number(rec.get("visibility_m")):
        sky.append("visibility " + _distance(rec["visibility_m"], system))
    if _number(rec.get("cloud_cover_pct")):
        sky.append("cloud cover %d %%" % round(rec["cloud_cover_pct"]))
    if sky:
        v["sky"] = ", ".join(sky)
    pr = [(h, rec[k]) for h, k in ((1, "precipitation_1h_kg_m2"), (3, "precipitation_3h_kg_m2"),
                                   (6, "precipitation_6h_kg_m2"), (12, "precipitation_12h_kg_m2"),
                                   (24, "precipitation_24h_kg_m2")) if _number(rec.get(k))]
    if pr:
        v["precipitation"] = ", ".join("%d h %s" % (h, _precip(x, system)) for h, x in pr)
    hl = []
    for word, key in (("high", "max_temperature"), ("low", "min_temperature")):
        if _number(rec.get(key + "_k")):
            s = word + " " + _temp(rec[key + "_k"], system)
            if _number(rec.get(key + "_minutes")) and rec[key + "_minutes"] > 0:
                s += " (%s)" % _period(rec[key + "_minutes"])
            hl.append(s)
    if hl:
        v["high_low"] = ", ".join(hl)
    if _number(rec.get("snow_depth_m")) and rec["snow_depth_m"] >= 0:
        v["snow_depth"] = ("%d in" % round(rec["snow_depth_m"] / 0.0254)) if system == US \
            else ("%d cm" % round(rec["snow_depth_m"] * 100))
    sea = []
    if _number(rec.get("sea_temperature_k")):
        sea.append(_temp(rec["sea_temperature_k"], system))
    if _number(rec.get("wave_height_m")):
        h = ("%g ft" % round(rec["wave_height_m"] / 0.3048, 1)) if system == US else ("%g m" % rec["wave_height_m"])
        s = "waves " + h
        if _number(rec.get("wave_period_s")):
            s += " every %d s" % round(rec["wave_period_s"])
        sea.append(s)
    if sea:
        v["sea"] = ", ".join(sea)
    sources = [s for s in (rec.get("sources") or [rec.get("source")]) if s]
    text = ", ".join("GTS via DWD" if s == GTS_CENTRE else s for s in sources)
    text += {"report": "", "notification": "; position from the WIS2 notice",
             "oscar": "; position from WMO's station register"}[position_source]
    if text:
        v["source"] = text.lstrip("; ")
    return v


def has_observation(rec: dict[str, Any]) -> bool:
    """Whether a report holds a value one of the observation columns would show (the rule build() draws a dot by)."""
    values = columns(rec, METRIC, "report")
    return any(values.get(k) for k in OBSERVED_COLUMNS)


def band(rec: dict[str, Any]) -> str:
    """The style of a station: its air temperature's 10 degC band (degC to one decimal), t0 without one."""
    if not _number(rec.get("air_temperature_k")):
        return NO_TEMPERATURE[0]
    c = round(rec["air_temperature_k"] - 273.15, 1)
    for style, _lo, hi, _colour in BANDS:
        if hi is None or c < hi:
            return style
    return BANDS[-1][0]


def band_label(lo_c: float | None, hi_c: float | None, system: str) -> str:
    def f(c: float) -> str:
        return "%d °F" % round(c * 9 / 5 + 32) if system == US else "%d °C" % c
    if lo_c is None:
        return "below " + f(hi_c)
    if hi_c is None:
        return f(lo_c) + " and above"
    return "%s to %s" % (f(lo_c), f(hi_c))


def styles(system: str) -> dict[str, dict[str, Any]]:
    """point_styles (D19), labelled in the user's temperature unit."""
    out = {style: {"color": colour, "label": "Weather observation, " + band_label(lo, hi, system),
                   "radius": RADIUS, "outline": OUTLINE} for style, lo, hi, colour in BANDS}
    out[NO_TEMPERATURE[0]] = {"color": NO_TEMPERATURE[1], "label": "Weather observation, no temperature",
                              "radius": RADIUS, "outline": OUTLINE}
    return out


def build(reports: list[dict[str, Any]], index: dict[str, Any] | None,
          system: str) -> tuple[list[list[Any]], list[dict[str, str]], dict[str, int]]:
    """Held reports -> (points, columns, counts): one dot per station that can be placed and has an observed value.
    Pure and blocking (about 8,000 stations); call it from an executor."""
    counts = {"stations": 0, "report": 0, "notification": 0, "oscar": 0, "not_placed": 0, "no_observation": 0}
    points: list[list[Any]] = []
    for rec in ws.merge(reports):
        counts["stations"] += 1
        placed = place(rec, index)
        if placed is None:
            counts["not_placed"] += 1
            continue
        rec2, lat, lon, source = placed
        values = columns(rec2, system, source)
        if not any(values.get(k) for k in OBSERVED_COLUMNS):
            counts["no_observation"] += 1
            continue
        counts[source] += 1
        points.append([round(lon, 4), round(lat, 4), band(rec2)] + [values.get(k) for k, _ in COLUMNS])
    return points, [{"key": k, "label": label} for k, label in COLUMNS], counts


# ---------------------------------------------------------------------------------------------- WMO's register

def save_plan(now: float, due: float | None) -> tuple[float, float]:
    """(delay, due): when the held stations are next written, on the event loop's clock. The first write is
    planned SAVE_S less half a build after the start (the file just read counts as fresh), so it falls between
    two builds; a passed time moves on by whole SAVE_S, keeping that phase. The same `due` comes back at every
    build until it has passed: Home Assistant's Store, asked again with a later time, pushes a pending delayed
    write back to it, so a delay of SAVE_S given at every build would never write."""
    if due is None:
        due = now + SAVE_S - BUILD_S / 2
    while due <= now:
        due += SAVE_S
    return due - now, due


def oscar_due(doc: Any, now: float) -> bool:
    """Whether the held register is missing, malformed or older than OSCAR_REFRESH_S."""
    return not (isinstance(doc, dict) and _number(doc.get("fetched")) and isinstance(doc.get("index"), dict)
                and now - doc["fetched"] < OSCAR_REFRESH_S)
