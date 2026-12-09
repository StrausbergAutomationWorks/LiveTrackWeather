"""Turn an NWS /alerts/active document into the live list the map draws.

Pure Python, no Home Assistant import, so it is tested offline.

The live list is small on purpose. The shapes themselves ship once per
release in a static file; this names which of them to fill and how:

    zones     {shape key: event}   e.g. {"forecast/LMZ740": "Gale Warning"}
    polygons  [{"event": ..., "coordinates": [...]}]
    styles    {event: {"color": "#RRGGBB", "priority": n}} for the events
              drawn only: the NWS's own colour and priority, nothing added
              (Lee, 2026-10-05)
    count     every live alert, drawn or outranked

A shape key is the path after /zones/ in the alert's affectedZones URL, the
same key the shape file uses. Where several alerts name one zone, the zone
takes the event NWS ranks highest (the lowest priority number in its hazard
colour table). An alert that carries its own polygon (a storm-based warning)
is drawn as that polygon only: its zones are the counties it touches, and
filling them would overstate it.
"""

from __future__ import annotations

import re
from typing import Any

from .places import nws_record

# Used for an event missing from the NWS colour table. Last in priority, so a
# known event always draws over it.
FALLBACK_STYLE = {"color": "#808080", "priority": 999}

_ZONES_MARKER = "/zones/"


def zone_key(url: str) -> str | None:
    """'https://api.weather.gov/zones/forecast/ILZ014' -> 'forecast/ILZ014'."""
    i = url.find(_ZONES_MARKER)
    return url[i + len(_ZONES_MARKER):] if i >= 0 else None


def wanted(props: dict[str, Any]) -> bool:
    """Real alerts only. Test and exercise messages are never drawn."""
    return props.get("status") == "Actual" and props.get("event") != "Test Message"


def style_of(event: str, colours: dict[str, dict[str, Any]]) -> dict[str, Any]:
    s = colours.get(event, FALLBACK_STYLE)
    return {"color": s["color"], "priority": s["priority"]}


def round_coords(c, nd: int = 3):
    if isinstance(c[0], (int, float)):
        return [round(c[0], nd), round(c[1], nd)]
    return [round_coords(x, nd) for x in c]


# Click text (contract D12 as amended 2026-12-08, Weather SSOT item 367). The card's limits for an `info`.
INFO_TITLE_MAX = 200
INFO_TEXT_MAX = 4000
ELLIPSIS = "…"
# What live_list returns that is NOT an attribute of the map's sensor.
PRIVATE_KEYS = ("records", "zone_alerts", "alert_texts")
_KEY_RE = re.compile(r"[a-z]{1,16}/[A-Za-z0-9]{1,16}")
_BLANK = re.compile(r"\n[ \t]*\n")
# A line starting a list item ('* ', '- ') or a forecast period ('.TONIGHT...') starts a new line.
_ITEM = re.compile(r"[*-] |\.[A-Z]")
# NWS wraps at about 69 characters, so a line this long was wrapped; a shorter one ended where the writer meant.
WRAP_MIN = 50


def valid_key(key: Any) -> bool:
    """A shape key as the view takes it from a path, 'forecast/ILZ014', and nothing else."""
    return isinstance(key, str) and _KEY_RE.fullmatch(key) is not None


def cut(text: str, limit: int) -> str:
    """At most `limit` characters; a cut text ends with an ellipsis."""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + ELLIPSIS


def unwrap(text: Any) -> str:
    """NWS wraps its text at about 69 characters. A line NWS wrapped is joined to the next, so the popup wraps
    them to its own width; the blank lines between paragraphs stay, a short line keeps its break, and a list item
    or a forecast period starts a new line."""
    if not isinstance(text, str):
        return ""
    out = []
    for para in _BLANK.split(text.replace("\r\n", "\n").strip()):
        lines: list[str] = []
        prev = 0
        for raw in para.split("\n"):
            line = raw.strip()
            if not line:
                continue
            if lines and prev >= WRAP_MIN and not _ITEM.match(line):
                lines[-1] += " " + line
            else:
                lines.append(line)
            prev = len(raw.rstrip())
        if lines:
            out.append("\n".join(lines))
    return "\n\n".join(out)


def _headline(props: dict[str, Any], event: str) -> str:
    """NWS's own headline (event, issued, until and office, in local time); without one, the event and office."""
    h = props.get("headline")
    if isinstance(h, str) and h.strip():
        return " ".join(h.split())
    sender = props.get("senderName")
    return f"{event} by {sender.strip()}" if isinstance(sender, str) and sender.strip() else event


def alert_text(props: dict[str, Any], event: str) -> str:
    """One alert's click text: the headline, then the description and the instructions, unwrapped."""
    parts = [_headline(props, event), unwrap(props.get("description")), unwrap(props.get("instruction"))]
    return "\n\n".join(p for p in parts if p)


def polygon_info(props: dict[str, Any], event: str) -> dict[str, str]:
    """A storm-based polygon's short click text, which rides in the attributes: the headline and the area named.
    Both change only when the alert does, so the attributes stay the same between polls."""
    area = props.get("areaDesc")
    lines = [_headline(props, event)]
    if isinstance(area, str) and area.strip():
        lines.append(" ".join(area.split()))
    return {"title": cut(event, INFO_TITLE_MAX), "text": cut("\n".join(lines), INFO_TEXT_MAX)}


def merge_texts(texts: list[str]) -> str:
    """The alerts' texts one after another: each alert's headline always, then only its paragraphs not already
    shown above. NWS often writes one product for two hazards, so the second alert repeats the first's text word
    for word (126 of the 132 keys with more than one alert, 2026-12-09 05:14Z), so each repeated paragraph is
    shown once."""
    seen: set[str] = set()
    parts = []
    for t in texts:
        head, *body = t.split("\n\n")
        parts.append("\n\n".join([head] + [b for b in body if b not in seen]))
        seen.update(body)
    return "\n\n".join(parts)


def zone_answer(live: dict[str, Any], key: str) -> dict[str, str] | None:
    """What the zone_info view answers for one key of `zones`, or None (the view answers 404). The title is the
    event drawn on the key, and how many more alerts name it; the text is every alert naming the key, highest
    NWS priority first, each repeated paragraph shown once, cut at the card's 4,000 characters."""
    event = (live.get("zones") or {}).get(key)
    if event is None:
        return None
    texts = live.get("alert_texts") or []
    items = [texts[i] for i in (live.get("zone_alerts") or {}).get(key, ()) if 0 <= i < len(texts)]
    items.sort(key=lambda a: (a["priority"], a["event"] != event, a["sent"], a["id"]))
    title = event if len(items) <= 1 else f"{event}, and {len(items) - 1} more"
    answer = {"title": cut(title, INFO_TITLE_MAX)}
    text = cut(merge_texts([a["text"] for a in items]), INFO_TEXT_MAX)
    if text:
        answer["text"] = text
    return answer


def live_list(doc: dict[str, Any], colours: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The live list for one /alerts/active document.

    `colours` maps event name -> {"color": "#RRGGBB", "priority": int}.
    """
    zones: dict[str, str] = {}
    polygons: list[dict[str, Any]] = []
    styles: dict[str, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []
    count = 0
    unknown: set[str] = set()
    zone_alerts: dict[str, list[int]] = {}
    texts: list[dict[str, Any]] = []

    for feat in doc.get("features", []):
        props = feat.get("properties") or {}
        if not wanted(props):
            continue
        event = props.get("event") or "Unknown"
        if event not in colours:
            unknown.add(event)
        style = styles.setdefault(event, style_of(event, colours))
        count += 1
        geom = feat.get("geometry")
        # Every alert, outranked or not, for the places (Weather SSOT item 334): a place lists all of its own.
        records.append(nws_record(props, geom, style["priority"]))
        if geom and geom.get("type") in ("Polygon", "MultiPolygon"):
            polygons.append({
                "event": event,
                "type": geom["type"],
                "coordinates": round_coords(geom["coordinates"]),
                "info": polygon_info(props, event),
            })
            continue
        # Click text (item 367): kept here and served one key at a time on a click, never published.
        index = len(texts)
        texts.append({"event": event, "priority": style["priority"], "sent": props.get("sent") or "",
                      "id": props.get("id") or "", "text": alert_text(props, event)})
        for url in props.get("affectedZones") or []:
            key = zone_key(url)
            if key is None:
                continue
            named = zone_alerts.setdefault(key, [])
            if not named or named[-1] != index:
                named.append(index)
            held = zones.get(key)
            if held is None or style["priority"] < styles[held]["priority"]:
                zones[key] = event

    # Highest priority last, so a card painting in list order draws it on top.
    polygons.sort(key=lambda p: -styles[p["event"]]["priority"])
    # Styles for what is DRAWN: an event outranked on every zone it named
    # (a Gale Watch under a Gale Warning) has nothing on the map.
    drawn = set(zones.values()) | {p["event"] for p in polygons}
    return {
        "count": count,
        "zones": dict(sorted(zones.items())),
        "polygons": polygons,
        "styles": {e: s for e, s in sorted(styles.items()) if e in drawn},
        "unknown_events": sorted(unknown),
        "updated": doc.get("updated"),
        # Not an attribute of the map's sensor: read by the places (places.py), never published as is.
        "records": records,
        # Not attributes either: the click text, which the zone_info view reads one key at a time (zone_answer).
        "zone_alerts": zone_alerts,
        "alert_texts": texts,
    }
