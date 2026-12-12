"""The WIS2 station layer's pure parts (contract D23): notices, the station store, placing, the popup in both unit
systems, the temperature bands and the point file. The BUFR files are tests/fixtures/wis2_cases_20261210 (real WIS2
messages, read against ecCodes in test_bufr_obs.py)."""

import base64
import gzip
import json
import unittest
from datetime import datetime, timezone

from _load import FIXTURES, load

wis2 = load("wis2")
ws = load("wmo_stations")
CASES = FIXTURES / "wis2_cases_20261210"

NOW = datetime(2026, 12, 11, 3, 30, tzinfo=timezone.utc).timestamp()
CORE = "origin/a/wis2/ch-meteoswiss/data/core/weather/surface-based-observations/synop"


def rep(**kw):
    """A report at 03:00Z on 11 Dec 2026 unless told otherwise."""
    base = {"year": 2026, "month": 12, "day": 11, "hour": 3, "minute": 0}
    base.update(kw)
    return base


def notice(value=None, encoding="base64", href=None, point=None, data_id="x/1"):
    props = {"data_id": data_id}
    if value is not None:
        props["content"] = {"encoding": encoding, "value": value, "size": 1}
    body = {"type": "Feature", "properties": props, "links": []}
    if href:
        body["links"] = [{"rel": "item", "href": "https://other/1"}, {"rel": "canonical", "href": href}]
    if point is not None:
        body["geometry"] = {"type": "Point", "coordinates": point}
    return body


class TestNotices(unittest.TestCase):
    def test_inline_base64(self):
        n = wis2.parse_notification(CORE, notice(base64.b64encode(b"BUFRxyz").decode()))
        self.assertEqual((n["centre"], n["data"], n["href"], n["point"]), ("ch-meteoswiss", b"BUFRxyz", None, None))

    def test_inline_text_and_gzip(self):
        self.assertEqual(wis2.parse_notification(CORE, notice("BUFR text", "utf-8"))["data"], b"BUFR text")
        gz = base64.b64encode(gzip.compress(b"BUFRgz")).decode()
        self.assertEqual(wis2.parse_notification(CORE, notice(gz))["data"], b"BUFRgz")
        twice = base64.b64encode(base64.b64encode(gzip.compress(b"BUFR2"))).decode()
        self.assertEqual(wis2.parse_notification(CORE, notice(twice))["data"], b"BUFR2")

    def test_link_and_point(self):
        n = wis2.parse_notification(CORE, notice(href="https://node/a.bufr", point=[8.5, 47.4, 400]))
        self.assertIsNone(n["data"])
        self.assertEqual(n["href"], "https://node/a.bufr")
        self.assertEqual(n["point"], [8.5, 47.4])

    def test_bad_point_is_none(self):
        for p in ([0, 0], [200, 10], [10, 95], ["a", 1], [1]):
            self.assertIsNone(wis2.parse_notification(CORE, notice("QlVGUg==", point=p))["point"], p)

    def test_only_core(self):
        rec = CORE.replace("/core/", "/recommended/")
        self.assertIsNone(wis2.parse_notification(rec, notice("QlVGUg==")))
        self.assertIsNone(wis2.parse_notification(CORE.replace("origin/", "cache/"), notice("QlVGUg==")))
        self.assertIsNotNone(wis2.parse_notification(
            "origin/a/wis2/de-dwd-gts-to-wis2/data/core/I/S/M/D/01/UGEE", notice("QlVGUg==")))

    def test_eumetsat_satellite_bulletins_not_taken(self):
        gts = "origin/a/wis2/de-dwd-gts-to-wis2/data/core/I/S/"
        self.assertIsNone(wis2.parse_notification(gts + "X/X/13/EUSR", notice("QlVGUg==")))
        self.assertIsNotNone(wis2.parse_notification(gts + "X/X/13/UGEE", notice("QlVGUg==")))
        self.assertIsNotNone(wis2.parse_notification(gts + "M/X/13/EUSR", notice("QlVGUg==")))
        self.assertIsNotNone(wis2.parse_notification(
            "origin/a/wis2/eu-eumetsat/data/core/weather/surface-based-observations/X/X/EUSR", notice("QlVGUg==")))

    def test_not_a_notice(self):
        self.assertIsNone(wis2.parse_notification(CORE, ["list"]))
        self.assertIsNone(wis2.parse_notification(CORE, {"properties": "x"}))
        self.assertIsNone(wis2.parse_notification(CORE, notice()))                      # neither data nor link
        self.assertIsNone(wis2.parse_notification(CORE, notice(href="ftp://x/y")))      # not http
        self.assertIsNone(wis2.parse_notification(CORE, notice("!!!not base64")))       # undecodable, no link

    def test_is_bufr(self):
        self.assertTrue(wis2.is_bufr(b"ISMD01 UGEE 110300\r\r\nBUFR..."))
        self.assertFalse(wis2.is_bufr(b"<?xml version='1.0'?><om>...</om>"))
        self.assertFalse(wis2.is_bufr(b"x" * 600 + b"BUFR"))

    def test_decode_batch(self):
        items = [((CASES / "ch_meteoswiss_013009.bufr").read_bytes(), {"centre": "ch-meteoswiss"}),
                 (b"<xml/>", {"centre": "ca"}),
                 ((CASES / "th_tmd_temp_category2.bufr").read_bytes(), {"centre": "th"}),
                 ((CASES / "kz_uast_bulletin_no_positions.bufr").read_bytes(), {"centre": wis2.GTS_CENTRE})]
        out, counts = wis2.decode_batch(items)
        self.assertEqual(counts, {"files": 3, "not_bufr": 1, "failed_messages": 0, "records": 34})
        self.assertEqual([(len(r), m["centre"]) for r, m in out], [(1, "ch-meteoswiss"), (33, wis2.GTS_CENTRE)])

    def test_decode_batch_bad_file_loses_only_itself(self):
        bad = b"BUFR\x00\x00\x24\x04" + b"\x00" * 24 + b"7777"   # 36 bytes as section 0 says, unreadable
        good = (CASES / "ch_meteoswiss_013009.bufr").read_bytes()
        out, counts = wis2.decode_batch([(bad, {"centre": "a"}), (good, {"centre": "b"})])
        self.assertEqual(counts["failed_messages"], 1)
        self.assertEqual([m["centre"] for _, m in out], ["b"])


class TestStore(unittest.TestCase):
    def setUp(self):
        self.s = wis2.StationStore()

    def test_newer_replaces_older_ignored(self):
        self.s.add([rep(wigos_id="0-1-0-A", air_temperature_k=270.0)], {"centre": "a"}, NOW)
        self.s.add([rep(wigos_id="0-1-0-A", hour=2, air_temperature_k=260.0)], {"centre": "b"}, NOW)
        self.assertEqual([r["air_temperature_k"] for r in self.s.snapshot()], [270.0])
        self.s.add([rep(wigos_id="0-1-0-A", minute=20, air_temperature_k=271.0)], {"centre": "c"}, NOW)
        self.assertEqual([r["source"] for r in self.s.snapshot()], ["c"])

    def test_same_time_kept_together_and_merged(self):
        self.s.add([rep(wmo_block=6, wmo_station=660, air_temperature_k=270.0)], {"centre": "ch-meteoswiss"}, NOW)
        self.s.add([rep(wmo_block=6, wmo_station=660, pressure_msl_pa=101000.0)], {"centre": wis2.GTS_CENTRE}, NOW)
        merged = ws.merge(self.s.snapshot())
        self.assertEqual(len(merged), 1)
        self.assertEqual((merged[0]["air_temperature_k"], merged[0]["pressure_msl_pa"]), (270.0, 101000.0))
        self.assertEqual(merged[0]["sources"], ["ch-meteoswiss", wis2.GTS_CENTRE])

    def test_at_most_six_reports_per_station_and_time(self):
        for i in range(9):
            self.s.add([rep(wigos_id="0-1-0-A", air_temperature_k=270.0 + i)], {"centre": str(i)}, NOW)
        self.assertEqual(len(self.s.snapshot()), wis2.RECORDS_PER_STATION)

    def test_twelve_hours(self):
        t12 = NOW - 12 * 3600
        when = datetime.fromtimestamp(t12, timezone.utc)
        r = rep(wigos_id="0-1-0-A", hour=when.hour, minute=when.minute, day=when.day, air_temperature_k=270.0)
        self.assertEqual(self.s.add([r], {}, NOW), 1)                         # exactly 12 h: kept
        self.assertEqual(self.s.expire(NOW), 0)
        self.assertEqual(self.s.expire(NOW + 1), 1)                           # past 12 h: gone
        self.assertEqual(len(self.s), 0)
        self.assertEqual(self.s.add([r], {}, NOW + 1), 0)                     # and not taken again

    def test_future(self):
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", minute=45)], {}, NOW), 1)    # 15 min ahead: kept
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-B", minute=46)], {}, NOW), 0)    # further: not taken

    def test_no_time_counts_as_received_now(self):
        r = {"wigos_id": "0-1-0-A", "air_temperature_k": 270.0}
        self.assertEqual(self.s.add([r], {}, NOW), 1)
        self.assertEqual(self.s.groups["0-1-0-A"]["t"], NOW)

    def test_no_station_no_report(self):
        self.assertEqual(self.s.add([rep(air_temperature_k=270.0)], {}, NOW), 0)

    def test_index_folded_into_wigos(self):
        self.s.add([rep(wmo_block=33, wmo_station=345, air_temperature_k=270.0)], {"centre": "gts"}, NOW)
        self.s.add([rep(wigos_id="0-804-0-1", wmo_block=33, wmo_station=345, pressure_msl_pa=1.0)],
                   {"centre": "ua"}, NOW)
        self.assertEqual(list(self.s.groups), ["0-804-0-1"])
        self.s.add([rep(wmo_block=33, wmo_station=345, dew_point_k=260.0)], {"centre": "gts2"}, NOW)
        self.assertEqual(list(self.s.groups), ["0-804-0-1"])
        self.assertEqual(len(self.s.snapshot()), 3)

    def test_an_empty_report_never_replaces_one_with_values(self):
        self.s.add([rep(wigos_id="0-1-0-A", hour=1, air_temperature_k=270.0)], {"centre": "a"}, NOW)
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=3, present_weather=2)], {"centre": "b"}, NOW), 0)
        self.assertEqual([(r["hour"], r["source"]) for r in self.s.snapshot()], [(1, "a")])
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=3, wind_speed_ms=2.0)], {"centre": "c"}, NOW), 1)
        self.assertEqual([(r["hour"], r["source"]) for r in self.s.snapshot()], [(3, "c")])
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=3)], {"centre": "d"}, NOW), 1)   # same time: kept
        self.assertEqual(len(self.s.snapshot()), 2)

    def test_empty_replaces_empty_and_values_replace_empty(self):
        self.s.add([rep(wigos_id="0-1-0-A", hour=1)], {"centre": "a"}, NOW)
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=2)], {"centre": "b"}, NOW), 1)
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=3, pressure_msl_pa=1e5)], {}, NOW), 1)
        self.assertEqual(self.s.groups["0-1-0-A"]["obs"], True)

    def test_values_arriving_at_the_same_time_count(self):
        self.s.add([rep(wigos_id="0-1-0-A", hour=1)], {"centre": "a"}, NOW)
        self.s.add([rep(wigos_id="0-1-0-A", hour=1, air_temperature_k=270.0)], {"centre": "b"}, NOW)
        self.assertEqual(self.s.add([rep(wigos_id="0-1-0-A", hour=3)], {"centre": "c"}, NOW), 0)

    def test_the_rule_holds_after_a_restart(self):
        self.s.add([rep(wigos_id="0-1-0-A", hour=1, air_temperature_k=270.0)], {"centre": "a"}, NOW)
        back = wis2.StationStore.from_json(json.loads(json.dumps(self.s.to_json())), NOW)
        self.assertEqual(back.add([rep(wigos_id="0-1-0-A", hour=3)], {"centre": "b"}, NOW), 0)

    def test_an_empty_station_with_an_older_full_report_keeps_its_dot(self):
        self.s.add([rep(wigos_id="0-1-0-A", hour=1, latitude=1.0, longitude=1.0, air_temperature_k=280.0)],
                   {"centre": "a"}, NOW)
        self.s.add([rep(wigos_id="0-1-0-A", hour=3, latitude=1.0, longitude=1.0)], {"centre": "a"}, NOW)
        points, _, counts = wis2.build(self.s.snapshot(), None, wis2.METRIC)
        self.assertEqual((len(points), counts["no_observation"], points[0][4]), (1, 0, "01:00 UTC 11 Dec"))

    def test_slim_and_meta(self):
        self.s.add([rep(wigos_id="0-1-0-A", air_temperature_k=270.0, present_weather=2,
                        precipitation_periods=[{"minutes": 60, "kg_m2": 0}])],
                   {"centre": "a", "point": [8.5, 47.4]}, NOW)
        r = self.s.snapshot()[0]
        self.assertNotIn("present_weather", r)
        self.assertNotIn("precipitation_periods", r)
        self.assertEqual((r["source"], r["notif_point"], r["received"]), ("a", [8.5, 47.4], round(NOW)))

    def test_json_round_trip(self):
        self.s.add([rep(wigos_id="0-804-0-1", wmo_block=33, wmo_station=345, air_temperature_k=270.0)],
                   {"centre": "ua"}, NOW)
        doc = json.loads(json.dumps(self.s.to_json()))
        back = wis2.StationStore.from_json(doc, NOW + 60)
        self.assertEqual(back.groups, self.s.groups)
        self.assertEqual(back.groups["0-804-0-1"]["obs"], True)
        self.assertEqual(back.alias, {"0-20000-0-33345": "0-804-0-1"})

    def test_from_json_drops_old_and_malformed(self):
        doc = {"version": 1, "groups": {
            "old": {"t": NOW - 13 * 3600, "recs": [{"wigos_id": "old"}]},
            "ahead": {"t": NOW + 3600, "recs": [{"wigos_id": "ahead"}]},
            "bad_t": {"t": "x", "recs": [{}]},
            "no_recs": {"t": NOW, "recs": []},
            "ok": {"t": NOW, "recs": [{"wigos_id": "ok", "junk": 1}, "not a dict"]}},
            "alias": {"0-20000-0-1": "old", "0-20000-0-2": "ok"}}
        back = wis2.StationStore.from_json(doc, NOW)
        self.assertEqual(list(back.groups), ["ok"])
        self.assertEqual(back.groups["ok"]["recs"], [{"wigos_id": "ok"}])
        self.assertEqual(back.alias, {"0-20000-0-2": "ok"})
        for junk in (None, [], {"version": 2, "groups": {}}, {"version": 1, "groups": None}):
            self.assertEqual(len(wis2.StationStore.from_json(junk, NOW)), 0)

    def test_expire_drops_dangling_alias(self):
        self.s.add([rep(wigos_id="0-804-0-1", wmo_block=33, wmo_station=345, air_temperature_k=1.0)], {}, NOW)
        self.s.expire(NOW + 13 * 3600)
        self.assertEqual(self.s.alias, {})


INDEX = {"wigos": {"0-20000-0-35042": [52.0, 61.2, 230.0, "ZHITIKARA", True],
                   "0-398-0-35043": [50.0, 60.0, None, "LOCAL", True]},
         "by_index": {"35043": ["0-398-0-35043"]}}


class TestPlace(unittest.TestCase):
    def test_order(self):
        r = rep(wmo_block=35, wmo_station=42, latitude=1.0, longitude=2.0, notif_point=[3.0, 4.0])
        self.assertEqual(wis2.place(r, INDEX)[1:], (1.0, 2.0, "report"))
        r = rep(wmo_block=35, wmo_station=42, notif_point=[3.0, 4.0])
        self.assertEqual(wis2.place(r, INDEX)[1:], (4.0, 3.0, "notification"))
        r = rep(wmo_block=35, wmo_station=42)
        rec, lat, lon, src = wis2.place(r, INDEX)
        self.assertEqual((lat, lon, src, rec["station_name"], rec["oscar_wigos_id"]),
                         (52.0, 61.2, "oscar", "ZHITIKARA", "0-20000-0-35042"))
        self.assertEqual(wis2.place(rep(wmo_block=35, wmo_station=43), INDEX)[1:], (50.0, 60.0, "oscar"))

    def test_bad_report_position_falls_through(self):
        r = rep(wmo_block=35, wmo_station=42, latitude=0.0, longitude=0.0)
        self.assertEqual(wis2.place(r, INDEX)[3], "oscar")
        r = rep(wmo_block=35, wmo_station=42, latitude=91.0, longitude=2.0, notif_point=[3.0, 4.0])
        self.assertEqual(wis2.place(r, INDEX)[3], "notification")

    def test_not_placed(self):
        self.assertIsNone(wis2.place(rep(wmo_block=99, wmo_station=999), INDEX))
        self.assertIsNone(wis2.place(rep(wmo_block=35, wmo_station=42), None))
        self.assertIsNone(wis2.place(rep(ship_id="ABCD"), INDEX))


FULL = rep(station_name="ZURICH/FLUNTERN....", wigos_id="0-20000-0-06660", wmo_block=6, wmo_station=660,
           air_temperature_k=273.15 + 2.34, dew_point_k=273.15 - 1.0, relative_humidity=78.4, wind_speed_ms=5.0,
           wind_direction_deg=250, wind_gust_ms=11.0, wind_gust_minutes=10, pressure_msl_pa=101325.0,
           pressure_station_pa=95000.0, visibility_m=24000.0, cloud_cover_pct=88,
           precipitation_24h_kg_m2=1.2, precipitation_1h_kg_m2=-0.1, precipitation_6h_kg_m2=0.0,
           max_temperature_k=280.15, max_temperature_minutes=720, min_temperature_k=270.15,
           min_temperature_minutes=30, snow_depth_m=0.12, sources=["ch-meteoswiss", wis2.GTS_CENTRE])


class TestColumns(unittest.TestCase):
    def test_metric(self):
        v = wis2.columns(FULL, wis2.METRIC, "report")
        self.assertEqual(v, {
            "station": "ZURICH/FLUNTERN (0-20000-0-06660)", "observed": "03:00 UTC 11 Dec",
            "temperature": "2.3 °C, dew point -1.0 °C, humidity 78 %",
            "wind": "18 km/h from WSW (250°), gusts 40 km/h (10 min)", "pressure": "1013.2 hPa at sea level",
            "sky": "visibility 24 km, cloud cover 88 %", "precipitation": "1 h trace, 6 h 0 mm, 24 h 1.2 mm",
            "high_low": "high 7.0 °C (12 h), low -3.0 °C (30 min)", "snow_depth": "12 cm",
            "source": "ch-meteoswiss, GTS via DWD"})

    def test_us_customary(self):
        v = wis2.columns(FULL, wis2.US, "oscar")
        self.assertEqual(v["temperature"], "36 °F, dew point 30 °F, humidity 78 %")
        self.assertEqual(v["wind"], "11 mph from WSW (250°), gusts 25 mph (10 min)")
        self.assertEqual(v["pressure"], "29.92 inHg at sea level")
        self.assertEqual(v["sky"], "visibility 14.9 mi, cloud cover 88 %")
        self.assertEqual(v["precipitation"], "1 h trace, 6 h 0.00 in, 24 h 0.05 in")
        self.assertEqual(v["high_low"], "high 45 °F (12 h), low 27 °F (30 min)")
        self.assertEqual(v["snow_depth"], "5 in")
        self.assertEqual(v["source"], "ch-meteoswiss, GTS via DWD; position from WMO's station register")

    def test_calm_station_pressure_ship_and_sea(self):
        r = rep(ship_id="WDC6923", wind_speed_ms=0.0, wind_direction_deg=0, pressure_station_pa=99000.0,
                sea_temperature_k=283.15, wave_height_m=1.5, wave_period_s=7, source="us-noaa-nws")
        v = wis2.columns(r, wis2.METRIC, "report")
        self.assertEqual((v["station"], v["wind"], v["pressure"], v["sea"], v["source"]),
                         ("ship or buoy WDC6923", "calm", "990.0 hPa at the station", "10.0 °C, waves 1.5 m every 7 s",
                          "us-noaa-nws"))
        v = wis2.columns({**r, "station_name": "BUOY 1"}, wis2.US, "notification")
        self.assertEqual((v["station"], v["sea"], v["source"]),
                         ("BUOY 1 (ship or buoy WDC6923)", "50 °F, waves 4.9 ft every 7 s",
                          "us-noaa-nws; position from the WIS2 notice"))

    def test_no_negative_zero(self):
        r = rep(wigos_id="0-1-0-A", air_temperature_k=273.15 - 0.04, dew_point_k=255.35)
        self.assertEqual(wis2.columns(r, wis2.METRIC, "report")["temperature"], "0.0 °C, dew point -17.8 °C")
        self.assertEqual(wis2.columns(r, wis2.US, "report")["temperature"], "32 °F, dew point 0 °F")

    def test_station_name_or_id_alone(self):
        self.assertEqual(wis2.columns(rep(wmo_block=35, wmo_station=42), wis2.METRIC, "report")["station"],
                         "0-20000-0-35042")
        self.assertEqual(wis2.columns(rep(station_name="X"), wis2.METRIC, "report")["station"], "X")
        self.assertEqual(wis2.clean_name("ASTANA_______"), "ASTANA")
        self.assertEqual(wis2.clean_name("ST. PAUL"), "ST. PAUL")
        self.assertIsNone(wis2.clean_name("...."))

    def test_nothing_observed_nothing_shown(self):
        v = wis2.columns(rep(wigos_id="0-1-0-A", snow_depth_m=-0.01), wis2.METRIC, "report")
        self.assertFalse(any(v.get(k) for k in wis2.OBSERVED_COLUMNS))


class TestBands(unittest.TestCase):
    def test_bands(self):
        for c, style in ((-30, "t1"), (-20.06, "t1"), (-20.04, "t2"), (-20.0, "t2"), (-10.06, "t2"), (-10, "t3"),
                         (-0.06, "t3"), (-0.04, "t4"), (0, "t4"), (9.94, "t4"), (9.96, "t5"), (19.9, "t5"), (20, "t6"), (29.94, "t6"), (29.96, "t7"), (45, "t7")):
            self.assertEqual(wis2.band({"air_temperature_k": 273.15 + c}), style, c)
        self.assertEqual(wis2.band({}), "t0")

    def test_styles(self):
        m, u = wis2.styles(wis2.METRIC), wis2.styles(wis2.US)
        self.assertEqual(list(m), ["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t0"])
        self.assertEqual([s["label"] for s in u.values()], [
            "Weather observation, below -4 °F", "Weather observation, -4 °F to 14 °F",
            "Weather observation, 14 °F to 32 °F", "Weather observation, 32 °F to 50 °F",
            "Weather observation, 50 °F to 68 °F", "Weather observation, 68 °F to 86 °F",
            "Weather observation, 86 °F and above", "Weather observation, no temperature"])
        self.assertEqual(m["t1"]["label"], "Weather observation, below -20 °C")
        self.assertEqual(m["t4"]["label"], "Weather observation, 0 °C to 10 °C")
        self.assertEqual([s["color"] for s in m.values()], ["#5E3C99", "#3B6FB6", "#6BAED6", "#74C476", "#FED976",
                                                            "#FD8D3C", "#D7301F", "#BDBDBD"])
        self.assertTrue(all(s["radius"] == 3 and s["outline"] == "#37474F" for s in m.values()))


class TestBuild(unittest.TestCase):
    def test_build(self):
        s = wis2.StationStore()
        s.add([rep(wigos_id="0-1-0-A", latitude=47.123456, longitude=8.987654, air_temperature_k=283.15)],
              {"centre": "a"}, NOW)
        s.add([rep(wmo_block=35, wmo_station=42, wind_speed_ms=2.0)], {"centre": wis2.GTS_CENTRE}, NOW)
        s.add([rep(wmo_block=99, wmo_station=999, air_temperature_k=283.15)], {"centre": "c"}, NOW)       # nowhere
        s.add([rep(wigos_id="0-1-0-B", latitude=1.0, longitude=1.0)], {"centre": "d"}, NOW)              # no value
        points, cols, counts = wis2.build(s.snapshot(), INDEX, wis2.METRIC)
        self.assertEqual(counts, {"stations": 4, "report": 1, "notification": 0, "oscar": 1, "not_placed": 1,
                                  "no_observation": 1})
        self.assertEqual([c["key"] for c in cols], [k for k, _ in wis2.COLUMNS])
        by = {p[3]: p for p in points}
        a = by["0-1-0-A"]
        self.assertEqual(a[:3], [8.9877, 47.1235, "t5"])
        self.assertEqual(len(a), 3 + len(wis2.COLUMNS))
        z = by["ZHITIKARA (0-20000-0-35042)"]
        self.assertEqual(z[:3], [61.2, 52.0, "t0"])
        self.assertEqual(z[-1], "GTS via DWD; position from WMO's station register")

    def test_fixture_stations_placed(self):
        out, _ = wis2.decode_batch([((CASES / "kz_uast_bulletin_no_positions.bufr").read_bytes(),
                                     {"centre": wis2.GTS_CENTRE})])
        s = wis2.StationStore()
        now = max(wis2.obs_epoch(r) for recs, _ in out for r in recs) + 600
        for recs, meta in out:
            s.add(recs, meta, now)
        self.assertEqual(len(s), 33)
        points, _, counts = wis2.build(s.snapshot(), None, wis2.METRIC)
        self.assertEqual((points, counts["not_placed"]), ([], 33))   # no register, no position: no dots


class TestSavePlan(unittest.TestCase):
    def test_first_write_falls_between_builds(self):
        self.assertEqual(wis2.save_plan(1000.0, None), (3300.0, 4300.0))

    def test_the_same_time_comes_back_until_it_passes(self):
        due = 4300.0
        for now in (1600.0, 2200.0, 3700.0, 4299.0):
            self.assertEqual(wis2.save_plan(now, due), (due - now, due))

    def test_a_passed_time_moves_on_by_whole_hours(self):
        self.assertEqual(wis2.save_plan(4300.0, 4300.0), (3600.0, 7900.0))
        self.assertEqual(wis2.save_plan(4600.0, 4300.0), (3300.0, 7900.0))
        self.assertEqual(wis2.save_plan(12000.0, 4300.0), (3100.0, 15100.0))   # a stalled loop: no backlog

    def test_one_write_an_hour_with_builds_every_ten_minutes(self):
        due, writes = None, []
        for k in range(0, 24 * 6 + 1):
            now = 1000.0 + k * wis2.BUILD_S + (k % 3)       # builds drift a little
            if due is not None and due <= now:
                writes.append(due)
            delay, due = wis2.save_plan(now, due)
            self.assertGreater(delay, 0)
            self.assertGreaterEqual(min(abs(due - (1000.0 + j * wis2.BUILD_S)) for j in range(200)), 250)
        self.assertEqual(len(writes), 24)
        self.assertEqual({round(b - a) for a, b in zip(writes, writes[1:])}, {3600})


class TestOscar(unittest.TestCase):
    def test_due(self):
        self.assertTrue(wis2.oscar_due(None, NOW))
        self.assertTrue(wis2.oscar_due({"fetched": NOW, "index": "x"}, NOW))
        self.assertFalse(wis2.oscar_due({"fetched": NOW - 29 * 86400, "index": {}}, NOW))
        self.assertTrue(wis2.oscar_due({"fetched": NOW - 30 * 86400, "index": {}}, NOW))


if __name__ == "__main__":
    unittest.main()
