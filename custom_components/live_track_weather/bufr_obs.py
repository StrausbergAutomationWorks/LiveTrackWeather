"""Surface weather observations from WMO BUFR messages, decoded in pure Python.

National weather services publish their station reports (SYNOP, automatic stations, ships) on WMO WIS2 as BUFR, a
binary format. The decoder is pybufrkit (MIT, Yang Wang), a requirement in manifest.json; it carries WMO's BUFR
tables for every master table version from 6 to 43, and its bit reader is asked for the standard-library one
(bitops_impl='python'). This module turns one message into one record per station it carries, and a file of
several messages (a GTS bulletin as DWD's gateway republishes it) into the records of every message it can read.

Values are as the message holds them, in SI units (temperatures in K, pressures in Pa, speeds in m/s, visibility,
heights and depths in m, precipitation in kg/m2, wave periods in s); a value the station did not report is absent.
Each plain field takes the first reported value of its first descriptor that has one: ships give their position at
lower precision (005002, 006002), some services send relative humidity at 0.1 % (013009) with 013003 missing, and
Deutscher Wetterdienst's automatic stations give visibility only as meteorological optical range (its local
020237), which stands in for 020001.

Precipitation, the wind gust and the maximum and minimum temperature hold over a period, which the message states
before each value (004024 in hours, 004025 in minutes; two 004024 in a row give a period from one to the other, as
for the maximum and minimum temperature). A station sends the same quantity for several periods, so every value is
kept with its period in minutes (None when the message leaves it missing), in message order:
precipitation_periods [{"minutes", "kg_m2"}], wind_gusts [{"minutes", "ms", "direction_deg"}], max_temperatures and
min_temperatures [{"minutes", "k"}]. The plain fields read from them are precipitation over 1, 3, 6, 12 and 24 hours
(the first value for that period; 013019-013023 state their period themselves), the wind gust over 10 minutes or,
without one, over the shortest period given (with wind_gust_minutes), and the first maximum and minimum temperature
with their periods.

A station is named by its WIGOS identifier (001125-001128, as "0-20000-0-33345") when the message carries one, by
its WMO block and station number, and a ship by its call sign (001011). Values that are not observations are
skipped: a new reference value defined by operator 203 (pybufrkit hands it back as an ordinary value of the
descriptor it redefines), and the statistics and substituted values that markers (operators 223-225, 232) add.
Blocking (the tables are read from disk the first time): call it from an executor.

No Home Assistant imports: the tests load this module on its own.
"""

from __future__ import annotations

from pathlib import Path

from pybufrkit.decoder import Decoder
from pybufrkit.descriptors import ElementDescriptor, MarkerDescriptor

# record key -> WMO Table B descriptors, in order of preference
FIELDS = {
    "station_name": ("001015", "001019", "001018"),
    "wmo_block": ("001001",),
    "wmo_station": ("001002",),
    "ship_id": ("001011",),
    "latitude": ("005001", "005002"),
    "longitude": ("006001", "006002"),
    "elevation_m": ("007030",),
    "year": ("004001",),
    "month": ("004002",),
    "day": ("004003",),
    "hour": ("004004",),
    "minute": ("004005",),
    "air_temperature_k": ("012101",),
    "dew_point_k": ("012103",),
    "relative_humidity": ("013003", "013009"),
    "pressure_msl_pa": ("010051",),
    "pressure_station_pa": ("010004",),
    "wind_direction_deg": ("011001",),
    "wind_speed_ms": ("011002",),
    "visibility_m": ("020001", "020237"),   # 020237: meteorological optical range, DWD's local descriptor
    "cloud_cover_pct": ("020010",),
    "present_weather": ("020003",),
    "snow_depth_m": ("013013",),
    "sea_temperature_k": ("022043",),
    "wave_direction_deg": ("022001",),
    "wave_period_s": ("022011",),
    "wave_height_m": ("022021",),
    "wind_wave_period_s": ("022012",),
    "wind_wave_height_m": ("022022",),
    "swell_direction_deg": ("022003",),
    "swell_period_s": ("022013",),
    "swell_height_m": ("022023",),
}
_TEXT = {"station_name": True, "ship_id": False}   # text fields; True: read as a station name (padding, UTF-8)

# descriptor -> (list it goes to, period in minutes when the descriptor states it, the unit key of its value)
PERIODIC = {
    13011: ("precipitation_periods", None, "kg_m2"),
    13019: ("precipitation_periods", 60, "kg_m2"),
    13020: ("precipitation_periods", 180, "kg_m2"),
    13021: ("precipitation_periods", 360, "kg_m2"),
    13022: ("precipitation_periods", 720, "kg_m2"),
    13023: ("precipitation_periods", 1440, "kg_m2"),
    11041: ("wind_gusts", None, "ms"),
    12111: ("max_temperatures", None, "k"),
    12112: ("min_temperatures", None, "k"),
}
PRECIPITATION_FIELDS = {60: "precipitation_1h_kg_m2", 180: "precipitation_3h_kg_m2", 360: "precipitation_6h_kg_m2",
                        720: "precipitation_12h_kg_m2", 1440: "precipitation_24h_kg_m2"}
_PERIOD_H, _PERIOD_MIN, _GUST_DIRECTION = 4024, 4025, 11043
_WIGOS = (1125, 1126, 1127, 1128)
_PLAIN = frozenset(int(d) for alts in FIELDS.values() for d in alts)
_WANTED = _PLAIN | set(PERIODIC) | set(_WIGOS) | {_PERIOD_H, _PERIOD_MIN, _GUST_DIRECTION}


class _Decoder(Decoder):
    """pybufrkit's decoder, noting where each operator-203 new reference value lands in the flat value lists."""

    def process(self, *args, **kwargs):
        self.refval_at = {}   # id(values list) -> positions; "all" for compressed data (same positions everywhere)
        return super().process(*args, **kwargs)

    def process_new_refval_uncompressed(self, state, bit_reader, descriptor, nbits):
        self.refval_at.setdefault(id(state.decoded_values), set()).add(len(state.decoded_values))
        super().process_new_refval_uncompressed(state, bit_reader, descriptor, nbits)

    def process_new_refval_compressed(self, state, bit_reader, descriptor, nbits_min_value):
        self.refval_at.setdefault("all", set()).add(len(state.decoded_values_all_subsets[0]))
        super().process_new_refval_compressed(state, bit_reader, descriptor, nbits_min_value)


# Local descriptors some services use (Deutscher Wetterdienst's national collection): vendor/bufr_local_tables/README.md
LOCAL_TABLES = Path(__file__).parent / "vendor" / "bufr_local_tables"

_decoder: _Decoder | None = None


def new_decoder(**kwargs) -> _Decoder:
    """A decoder reading the shipped local tables as well (tests and measurements may pass tables_root_dir)."""
    kwargs.setdefault("tables_local_dir", str(LOCAL_TABLES))
    return _Decoder(**kwargs)


def station_name(raw) -> str | None:
    """A station name as text: NUL and space padding removed; all-ones bytes (BUFR's missing value), padded or
    not, are None.

    The field is CCITT IA5 (ASCII), but some services put UTF-8 in it; that is read as UTF-8, anything else as
    Latin-1."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.encode("latin-1", "replace")
    raw = raw.replace(b"\x00", b" ").strip()
    if not raw or all(b == 0xFF for b in raw):
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return text.strip() or None


def _text(raw) -> str | None:
    return station_name(raw)


def _wigos(first: dict) -> str | None:
    series, issuer, issue, local = (first.get(d) for d in _WIGOS)
    local = _text(local)
    if None in (series, issuer, issue) or not local:
        return None
    return f"{int(series)}-{int(issuer)}-{int(issue)}-{local}"


def record(pairs) -> dict:
    """One station's record from its elements in message order, as (descriptor number, value or None) pairs.

    Every element of the subset must be passed, wanted or not: a period applies to the values that follow it, and
    two 004024 in a row are one period from the first to the second (class 31, replication factors and
    data-present indicators, does not count)."""
    first: dict[int, object] = {}
    lists: dict[str, list] = {}
    minutes = None             # the period in force
    after_hours = False        # the previous element was a 004024
    hours = None               # its value
    gust_direction = None
    for did, v in pairs:
        if did // 1000 == 31:      # replication factors and data-present indicators: structure, not observations
            continue
        if did in (_PERIOD_H, _PERIOD_MIN):
            if did == _PERIOD_H and after_hours:
                minutes = None if v is None or hours is None else abs(v - hours) * 60
            else:
                minutes = None if v is None else abs(v) * (60 if did == _PERIOD_H else 1)
            after_hours, hours = did == _PERIOD_H, v
            gust_direction = None
            continue
        after_hours = False
        if v is None:
            continue
        if did == _GUST_DIRECTION:
            gust_direction = v
            continue
        spec = PERIODIC.get(did)
        if spec is not None:
            name, fixed, unit = spec
            entry = {"minutes": fixed if fixed is not None else minutes, unit: v}
            if name == "wind_gusts" and gust_direction is not None:
                entry["direction_deg"] = gust_direction
            lists.setdefault(name, []).append(entry)
            continue
        if did in _WANTED and did not in first:
            first[did] = v
    rec: dict = {}
    for key, alternatives in FIELDS.items():
        for descriptor in alternatives:
            value = first.get(int(descriptor))
            if key in _TEXT:
                value = _text(value)
            if value is not None:
                rec[key] = value
                break
    wigos = _wigos(first)
    if wigos:
        rec["wigos_id"] = wigos
    for entry in lists.get("precipitation_periods", ()):
        field = PRECIPITATION_FIELDS.get(entry["minutes"])
        if field and field not in rec:
            rec[field] = entry["kg_m2"]
    gusts = lists.get("wind_gusts")
    if gusts:
        known = [g for g in gusts if g["minutes"]]
        best = next((g for g in gusts if g["minutes"] == 10), None) or (
            min(known, key=lambda g: g["minutes"]) if known else gusts[0])
        rec["wind_gust_ms"] = best["ms"]
        if best["minutes"] is not None:
            rec["wind_gust_minutes"] = best["minutes"]
        if "direction_deg" in best:
            rec["wind_gust_direction_deg"] = best["direction_deg"]
    for name, field in (("max_temperatures", "max_temperature"), ("min_temperatures", "min_temperature")):
        if lists.get(name):
            rec[field + "_k"] = lists[name][0]["k"]
            if lists[name][0]["minutes"] is not None:
                rec[field + "_minutes"] = lists[name][0]["minutes"]
    if rec:
        rec.update(lists)
    return rec


def element_pairs(message) -> list[list[tuple[int, object]]]:
    """Each subset's elements of a decoded message, as (descriptor number, value) pairs in message order, without
    operator 203's new reference values and the markers' values."""
    td = message.template_data.value
    every = _decoder.refval_at.get("all", ()) if _decoder is not None else ()
    out = []
    for descriptors, values in zip(td.decoded_descriptors_all_subsets, td.decoded_values_all_subsets):
        skip = _decoder.refval_at.get(id(values), every) if _decoder is not None else ()
        out.append([(d.id, v) for i, (d, v) in enumerate(zip(descriptors, values))
                    if i not in skip and isinstance(d, ElementDescriptor) and not isinstance(d, MarkerDescriptor)])
    return out


SURFACE_CATEGORIES = (0, 1)   # BUFR data categories: surface data, land and sea


def decode_observations(data: bytes) -> list[dict]:
    """One record per station in a BUFR message of surface data (data category 0 or 1; anything else, such as the
    satellite data and soundings that arrive on the same topics, gives no records). Raises the decoder's error on a
    message it cannot read."""
    global _decoder
    if _decoder is None:
        _decoder = new_decoder()
    message = _decoder.process(data, wire_template_data=False, bitops_impl="python")
    if message.data_category.value not in SURFACE_CATEGORIES:
        return []
    return [r for r in (record(p) for p in element_pairs(message)) if r]


def split_messages(data: bytes) -> list[bytes]:
    """The BUFR messages in a file, each by the length its section 0 states; what lies between them (a GTS
    bulletin's heading, padding) is passed over, and so is a message cut short."""
    out, i = [], 0
    while True:
        j = data.find(b"BUFR", i)
        if j < 0 or j + 8 > len(data):
            return out
        n = int.from_bytes(data[j + 4:j + 7], "big")
        if n < 8 or j + n > len(data) or data[j + n - 4:j + n] != b"7777":
            i = j + 4             # "BUFR" inside other bytes, or a message cut short: look further
            continue
        out.append(data[j:j + n])
        i = j + n


def decode_file(data: bytes) -> tuple[list[dict], int]:
    """Every station record in a file of one or more BUFR messages, and how many messages could not be read (a
    message that fails does not lose the others)."""
    records, failed = [], 0
    for message in split_messages(data):
        try:
            records.extend(decode_observations(message))
        except Exception:   # noqa: BLE001 - pybufrkit raises many kinds on a message it cannot read
            failed += 1
    return records, failed
