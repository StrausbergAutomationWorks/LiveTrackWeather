"""Surface weather observations from WMO BUFR messages, decoded in pure Python.

National weather services publish their station reports (SYNOP and automatic stations) on WMO WIS2 as BUFR, a
binary format. The decoder is pybufrkit (MIT, Yang Wang), a requirement in manifest.json; it carries WMO's BUFR
tables for every master table version from 6 to 43, and its bit reader is asked for the standard-library one
(bitops_impl='python'). This module turns one message into one record per station it carries.

Values are as the message holds them, in SI units (temperatures in K, pressures in Pa, speeds in m/s, visibility
in m, precipitation in kg/m2); a value the station did not report is absent. Each field takes the first reported
value of its first descriptor that has one: ships give their position at lower precision (005002, 006002), and
some services send relative humidity at 0.1 % (013009) with 013003 missing; Deutscher Wetterdienst's automatic
stations give visibility only as meteorological optical range (its local 020237), which stands in for 020001. Values
that are not observations are skipped: a new reference value defined by operator 203 (pybufrkit hands it back as an
ordinary value of the descriptor it redefines), and the statistics and substituted values that markers (operators
223-225, 232) add.
Blocking (the tables are read from disk the first time): call it from an executor.

No Home Assistant imports: the tests load this module on its own.
"""

from __future__ import annotations

from pathlib import Path

from pybufrkit.decoder import Decoder
from pybufrkit.descriptors import ElementDescriptor, MarkerDescriptor

# record key -> WMO Table B descriptors, in order of preference
FIELDS = {
    "station_name": ("001015",),
    "wmo_block": ("001001",),
    "wmo_station": ("001002",),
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
    "wind_gust_ms": ("011041",),
    "precipitation_kg_m2": ("013011",),
    "visibility_m": ("020001", "020237"),   # 020237: meteorological optical range, DWD's local descriptor
    "cloud_cover_pct": ("020010",),
    "present_weather": ("020003",),
    "snow_depth_m": ("013013",),
}
_WANTED = frozenset(int(d) for alts in FIELDS.values() for d in alts)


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


def decode_observations(data: bytes) -> list[dict]:
    """One record per station in a BUFR message. Raises the decoder's error on a message it cannot read."""
    global _decoder
    if _decoder is None:
        _decoder = new_decoder()
    message = _decoder.process(data, wire_template_data=False, bitops_impl="python")
    td = message.template_data.value
    every = _decoder.refval_at.get("all", ())
    records = []
    for descriptors, values in zip(td.decoded_descriptors_all_subsets, td.decoded_values_all_subsets):
        skip = _decoder.refval_at.get(id(values), every)
        first: dict[int, object] = {}
        for i, (d, v) in enumerate(zip(descriptors, values)):
            if v is None or i in skip or not isinstance(d, ElementDescriptor) or isinstance(d, MarkerDescriptor):
                continue
            if d.id in _WANTED and d.id not in first:
                first[d.id] = v
        rec = {}
        for key, alternatives in FIELDS.items():
            for descriptor in alternatives:
                value = first.get(int(descriptor))
                if key == "station_name":
                    value = station_name(value)
                if value is not None:
                    rec[key] = value
                    break
        if rec:
            records.append(rec)
    return records
