"""Surface weather observations from WMO BUFR messages, decoded in pure Python.

National weather services publish their station reports (SYNOP and automatic stations) on WMO WIS2 as BUFR, a
binary format. The decoder is pybufrkit's, vendored in vendor/pybufrkit/ with its bit reader rewritten so it runs
on Home Assistant's own Python (vendor/pybufrkit/VENDORED.md). This module turns one message into one record per
station it carries.

Values are as the message holds them, in SI units (temperatures in K, pressures in Pa, speeds in m/s, visibility
in m, precipitation in kg/m2); a value the station did not report is absent. Blocking (the tables are read from
disk the first time): call it from an executor.

No Home Assistant imports: the tests load this module on its own.
"""

from __future__ import annotations

from .vendor.pybufrkit.dataquery import DataQuerent, NodePathParser
from .vendor.pybufrkit.decoder import Decoder

# record key -> WMO Table B descriptor
FIELDS = {
    "station_name": "001015",
    "wmo_block": "001001",
    "wmo_station": "001002",
    "latitude": "005001",
    "longitude": "006001",
    "elevation_m": "007030",
    "year": "004001",
    "month": "004002",
    "day": "004003",
    "hour": "004004",
    "minute": "004005",
    "air_temperature_k": "012101",
    "dew_point_k": "012103",
    "relative_humidity": "013003",
    "pressure_msl_pa": "010051",
    "pressure_station_pa": "010004",
    "wind_direction_deg": "011001",
    "wind_speed_ms": "011002",
    "wind_gust_ms": "011041",
    "precipitation_kg_m2": "013011",
    "visibility_m": "020001",
    "cloud_cover_pct": "020010",
    "present_weather": "020003",
    "snow_depth_m": "013013",
}

_decoder: Decoder | None = None
_querent = DataQuerent(NodePathParser())


def station_name(raw) -> str | None:
    """A CCITT IA5 name as text: NUL and space padding removed; all-ones bytes (BUFR's missing value) are None."""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = raw.encode("latin-1", "replace")
    if not raw or all(b == 0xFF for b in raw):
        return None
    text = raw.replace(b"\x00", b" ").decode("latin-1").strip()
    return text or None


def _first(values):
    """The first reported value in one station's results (a descriptor can occur more than once)."""
    stack = list(values) if isinstance(values, (list, tuple)) else [values]
    while stack:
        v = stack.pop(0)
        if isinstance(v, (list, tuple)):
            stack[0:0] = list(v)
        elif v is not None:
            return v
    return None


def decode_observations(data: bytes) -> list[dict]:
    """One record per station in a BUFR message. Raises the decoder's error on a message it cannot read."""
    global _decoder
    if _decoder is None:
        _decoder = Decoder()
    message = _decoder.process(data)
    records: dict[int, dict] = {}
    for key, descriptor in FIELDS.items():
        result = _querent.query(message, descriptor)
        for i in result.subset_indices():
            value = _first(result.get_values(i))
            if key == "station_name":
                value = station_name(value)
            if value is not None:
                records.setdefault(i, {})[key] = value
    return [records[i] for i in sorted(records)]
