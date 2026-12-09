"""Click text (contract D12 as amended 2026-12-08, Weather SSOT item 367): the US alerts' zones answer one key at
a time on a click; storm-based polygons, tropical cyclone shapes and the SPC outlook carry a short `info`.

The alerts fixture is a subset of NWS /alerts/active at 2026-12-09 04:58Z (49 of 440 alerts: every storm-based
polygon, the one alert without a headline, the alert naming the most zones, and every alert on the six keys named
by the most alerts), trimmed to the fields the parser reads.
"""

import json
import re
import unittest
from datetime import datetime, timezone

from _load import COMP, FIXTURES, load

alerts = load("alerts")
const = load("const")
st = load("storms")
ol = load("outlook")

COLOURS = json.loads((COMP / "data" / "nws_hazard_colours.json").read_text(encoding="utf-8"))["events"]
DOC = json.loads((FIXTURES / "alerts_active_text_20261209T0458Z.json").read_text(encoding="utf-8"))
LIVE = alerts.live_list(DOC, COLOURS)
LEN_PKZ641 = 2589   # 3,733 before each repeated paragraph was shown once (2026-12-09)
OLD = alerts.live_list(json.loads((FIXTURES / "alerts_active_20261005T2358Z.json").read_text(encoding="utf-8")),
                       COLOURS)


def alert(event, zones=("forecast/ILZ014",), **props):
    p = {"status": "Actual", "event": event, "affectedZones": [f"https://api.weather.gov/zones/{z}" for z in zones]}
    p.update(props)
    return {"geometry": None, "properties": p}


def live(*features):
    return alerts.live_list({"features": list(features)}, COLOURS)


class TestZoneAnswerOnARealNight(unittest.TestCase):
    def test_every_drawn_key_answers_within_the_cards_limits(self):
        self.assertEqual(len(LIVE["zones"]), 48)
        for key, event in LIVE["zones"].items():
            a = alerts.zone_answer(LIVE, key)
            self.assertTrue(a["title"].startswith(event), key)
            self.assertLessEqual(len(a["title"]), 200)
            self.assertLessEqual(len(a["text"]), 4000)
            self.assertTrue(alerts.valid_key(key), key)

    def test_a_key_with_five_alerts(self):
        a = alerts.zone_answer(LIVE, "forecast/PKZ641")
        self.assertEqual(a["title"], "Gale Warning, and 4 more")
        self.assertEqual(len(LIVE["zone_alerts"]["forecast/PKZ641"]), 5)
        self.assertTrue(a["text"].startswith(
            "Gale Warning issued December 8 at 3:35AM AKST until December 9 at 5:00PM AKST by NWS Juneau AK\n\n"))
        # highest NWS priority first: every Gale Warning before every Small Craft Advisory
        last_gale = a["text"].rindex("Gale Warning issued")
        first_sca = a["text"].index("Small Craft Advisory issued")
        self.assertLess(last_gale, first_sca)
        self.assertEqual(a["text"].count("Gale Warning issued") + a["text"].count("Small Craft Advisory issued"), 5)
        # the waters' name and the seas note stand once, under the first headline (each repeated paragraph once)
        self.assertEqual(a["text"].count("Wind forecasts reflect the predominant speed"), 1)
        self.assertEqual(len(a["text"]), LEN_PKZ641)

    def test_a_key_with_one_alert(self):
        a = alerts.zone_answer(LIVE, "forecast/MNZ001")
        self.assertEqual(a["title"], "Special Weather Statement")
        self.assertTrue(a["text"].startswith(
            "Special Weather Statement issued December 8 at 3:31PM CST by NWS Grand Forks ND\n\n"))

    def test_forecast_periods_keep_their_lines(self):
        a = alerts.zone_answer(LIVE, "forecast/PKZ641")
        self.assertIn("\n.TONIGHT...SE wind 35 kt. Seas 16 ft. Rain.\n.WED...", a["text"])

    def test_a_key_not_drawn_answers_nothing(self):
        self.assertIsNone(alerts.zone_answer(LIVE, "forecast/ILZ999"))
        self.assertIsNone(alerts.zone_answer({}, "forecast/ILZ014"))

    def test_a_zone_named_only_by_a_storm_based_polygon_answers_nothing(self):
        only_poly = set()
        for f in DOC["features"]:
            if f["geometry"]:
                only_poly |= {alerts.zone_key(u) for u in f["properties"]["affectedZones"]}
        only_poly -= set(LIVE["zones"])
        self.assertTrue(only_poly)
        for key in only_poly:
            self.assertIsNone(alerts.zone_answer(LIVE, key), key)
            self.assertNotIn(key, LIVE["zone_alerts"])

    def test_the_alert_without_a_headline_starts_with_its_event_and_office(self):
        f = next(f for f in DOC["features"] if not (f["properties"].get("headline") or "").strip())
        p = f["properties"]
        text = alerts.alert_text(p, p["event"])
        self.assertTrue(text.startswith(f"{p['event']} by {p['senderName']}"), text[:120])

    def test_the_answer_is_the_same_on_every_build(self):
        again = alerts.live_list(DOC, COLOURS)
        for key in LIVE["zones"]:
            self.assertEqual(alerts.zone_answer(LIVE, key), alerts.zone_answer(again, key))


class TestZoneAnswerRules(unittest.TestCase):
    def test_one_alert_naming_a_zone_twice_counts_once(self):
        lv = live(alert("Gale Warning", zones=("forecast/LMZ740", "forecast/LMZ740"), headline="H"))
        self.assertEqual(lv["zone_alerts"]["forecast/LMZ740"], [0])
        self.assertEqual(alerts.zone_answer(lv, "forecast/LMZ740"), {"title": "Gale Warning", "text": "H"})

    def test_highest_priority_first_whatever_the_order_in_the_document(self):
        lv = live(alert("Small Craft Advisory", headline="sca"), alert("Gale Warning", headline="gale"))
        self.assertEqual(alerts.zone_answer(lv, "forecast/ILZ014"),
                         {"title": "Gale Warning, and 1 more", "text": "gale\n\nsca"})

    def test_outranked_alerts_follow_nws_priority_not_when_sent(self):
        top, mid, low = "Storm Warning", "Small Craft Advisory", "Gale Watch"   # NWS: 32, 70, 85
        self.assertLess(COLOURS[top]["priority"], COLOURS[mid]["priority"])
        self.assertLess(COLOURS[mid]["priority"], COLOURS[low]["priority"])
        lv = live(alert(low, headline="low", sent="2026-12-09T01:00:00-06:00"),
                  alert(mid, headline="mid", sent="2026-12-09T02:00:00-06:00"),
                  alert(top, headline="top", sent="2026-12-09T03:00:00-06:00"))
        self.assertEqual(alerts.zone_answer(lv, "forecast/ILZ014"),
                         {"title": "Storm Warning, and 2 more", "text": "top\n\nmid\n\nlow"})

    def test_the_drawn_event_first_among_equal_priorities(self):
        # Two events missing from the colour table share priority 999; zones keeps the first seen.
        lv = live(alert("Brand New A", headline="a", sent="2026-12-09T02:00:00-06:00"),
                  alert("Brand New B", headline="b", sent="2026-12-09T01:00:00-06:00"))
        self.assertEqual(lv["zones"]["forecast/ILZ014"], "Brand New A")
        self.assertEqual(alerts.zone_answer(lv, "forecast/ILZ014")["text"], "a\n\nb")

    def test_same_event_ordered_by_when_sent(self):
        lv = live(alert("Gale Warning", headline="later", sent="2026-12-09T02:00:00-06:00"),
                  alert("Gale Warning", headline="earlier", sent="2026-12-09T01:00:00-06:00"))
        self.assertEqual(alerts.zone_answer(lv, "forecast/ILZ014")["text"], "earlier\n\nlater")

    def test_text_cut_at_4000_with_an_ellipsis(self):
        lv = live(*[alert("Gale Warning", headline=f"h{i}", description=str(i) * 2000) for i in range(3)])
        t = alerts.zone_answer(lv, "forecast/ILZ014")["text"]
        self.assertEqual(len(t), 4000)
        self.assertTrue(t.endswith("\u2026"))

    def test_text_at_exactly_4000_is_not_cut(self):
        lv = live(alert("Gale Warning", headline="h", description="y" * 3997))   # 1 + 2 + 3,997
        t = alerts.zone_answer(lv, "forecast/ILZ014")["text"]
        self.assertEqual(len(t), 4000)
        self.assertTrue(t.endswith("y"))

    def test_title_cut_at_200(self):
        lv = live(alert("E" * 300, headline="h"))
        title = alerts.zone_answer(lv, "forecast/ILZ014")["title"]
        self.assertEqual(len(title), 200)
        self.assertTrue(title.endswith("\u2026"))

    def test_storm_based_polygons_put_no_text_on_zones(self):
        f = alert("Tornado Warning", headline="tor")
        f["geometry"] = {"type": "Polygon", "coordinates": [[[-88, 41], [-87, 41], [-87, 42], [-88, 41]]]}
        lv = live(f)
        self.assertEqual((lv["zones"], lv["zone_alerts"], lv["alert_texts"]), ({}, {}, []))


class TestRepeatedParagraphs(unittest.TestCase):
    def test_a_repeated_paragraph_stands_once_under_the_first_headline(self):
        self.assertEqual(alerts.merge_texts(["A\n\nsame\n\nown a", "B\n\nsame\n\nown b"]),
                         "A\n\nsame\n\nown a\n\nB\n\nown b")

    def test_an_alert_whose_text_is_all_repeated_keeps_its_headline(self):
        self.assertEqual(alerts.merge_texts(["A\n\np\n\nq", "B\n\nq\n\np"]), "A\n\np\n\nq\n\nB")

    def test_headlines_are_never_dropped(self):
        self.assertEqual(alerts.merge_texts(["Same head\n\nx", "Same head\n\ny"]), "Same head\n\nx\n\nSame head\n\ny")
        self.assertEqual(alerts.merge_texts(["Only a headline", "x\n\nOnly a headline"]),
                         "Only a headline\n\nx\n\nOnly a headline")
        self.assertEqual(alerts.merge_texts([]), "")

    def test_two_alerts_of_one_product(self):
        same = "* WHAT...Waves.\n\n* WHERE...Coast."
        lv = live(alert("Coastal Flood Advisory", headline="cfa", description=same),
                  alert("Beach Hazards Statement", headline="bhs", description=same))
        self.assertEqual(alerts.zone_answer(lv, "forecast/ILZ014")["text"],
                         "cfa\n\n* WHAT...Waves.\n\n* WHERE...Coast.\n\nbhs")

    def test_no_paragraph_twice_in_any_answer_on_a_real_night(self):
        heads = {t["text"].split("\n\n")[0] for t in LIVE["alert_texts"]}
        for key in LIVE["zones"]:
            paras = [p for p in alerts.zone_answer(LIVE, key)["text"].split("\n\n") if p not in heads]
            self.assertEqual(len(paras), len(set(paras)), key)


class TestKeysAndText(unittest.TestCase):
    def test_valid_key(self):
        for k in ("forecast/ILZ014", "county/ILC031", "fire/WAZ658", "forecast/LMZ740"):
            self.assertTrue(alerts.valid_key(k), k)
        for k in ("forecast", "forecast/", "/ILZ014", "forecast/ILZ014/x", "forecast/IL Z014", "../etc",
                  "forecast/ILZ014\n", "FORECAST/ILZ014", "a" * 17 + "/X", "forecast/" + "Z" * 17, None, 5):
            self.assertFalse(alerts.valid_key(k), repr(k))

    def test_cut(self):
        self.assertEqual(alerts.cut("abc", 3), "abc")
        self.assertEqual(alerts.cut("abcd", 3), "ab\u2026")
        self.assertEqual(alerts.cut("a  bcd", 4), "a\u2026")

    def test_unwrap_joins_what_nws_wrapped(self):
        wrapped = "x" * 60 + "\nend of the sentence."
        self.assertEqual(alerts.unwrap(wrapped), "x" * 60 + " end of the sentence.")

    def test_unwrap_keeps_a_short_line_and_paragraphs(self):
        self.assertEqual(alerts.unwrap("Check road conditions...\nBy Phone: call 511\n\n\n\nNext paragraph."),
                         "Check road conditions...\nBy Phone: call 511\n\nNext paragraph.")

    def test_unwrap_list_items_and_periods_start_lines(self):
        long = "y" * 60
        self.assertEqual(alerts.unwrap(f"{long}\n* WHERE...here\n{long}\n- item\n{long}\n.TONIGHT...calm"),
                         f"{long}\n* WHERE...here\n{long}\n- item\n{long}\n.TONIGHT...calm")

    def test_unwrap_crlf_and_non_text(self):
        self.assertEqual(alerts.unwrap("a\r\n\r\nb"), "a\n\nb")
        self.assertEqual(alerts.unwrap(None), "")
        self.assertEqual(alerts.unwrap(""), "")

    def test_alert_text_parts(self):
        p = {"headline": "  Head   line ", "description": "Desc.", "instruction": "Do this."}
        self.assertEqual(alerts.alert_text(p, "Ev"), "Head line\n\nDesc.\n\nDo this.")
        self.assertEqual(alerts.alert_text({}, "Ev"), "Ev")
        self.assertEqual(alerts.alert_text({"senderName": "NWS Chicago IL"}, "Ev"), "Ev by NWS Chicago IL")


class TestStormBasedPolygons(unittest.TestCase):
    def test_every_polygon_carries_short_info(self):
        self.assertEqual(len(LIVE["polygons"]), 17)
        props = [f["properties"] for f in DOC["features"] if f["geometry"]]
        for pgn in LIVE["polygons"]:
            info = pgn["info"]
            self.assertEqual(info["title"], pgn["event"])
            self.assertLessEqual(len(info["text"]), 4000)
            head, area = info["text"].split("\n")
            self.assertIn(head, {" ".join(p["headline"].split()) for p in props})
            self.assertIn(area, {" ".join(p["areaDesc"].split()) for p in props})

    def test_one_polygon_exactly(self):
        info = next(p["info"] for p in LIVE["polygons"] if p["info"]["text"].startswith("Flood Warning issued "
                                                                                        "December 8 at 10:07PM"))
        self.assertEqual(info, {"title": "Flood Warning", "text": "Flood Warning issued December 8 at 10:07PM EST "
                                "until December 9 at 9:00PM EST by NWS Indianapolis IN\n"
                                "Jackson, IN; Lawrence, IN; Washington, IN"})

    def test_without_headline_or_area(self):
        self.assertEqual(alerts.polygon_info({}, "Tornado Warning"),
                         {"title": "Tornado Warning", "text": "Tornado Warning"})
        for pgn in OLD["polygons"]:   # the 2026-10-05 fixture carries no headline, office or area
            self.assertEqual(pgn["info"], {"title": pgn["event"], "text": pgn["event"]})


class TestPublished(unittest.TestCase):
    def test_click_text_never_in_the_attributes(self):
        sensor_src = (COMP / "sensor.py").read_text(encoding="utf-8")
        for k in alerts.PRIVATE_KEYS:
            self.assertNotIn(f'"{k}"', sensor_src, k)
        self.assertEqual(alerts.PRIVATE_KEYS, ("records", "zone_alerts", "alert_texts"))

    def test_zone_info_url_is_unrecorded_and_fixed(self):
        sensor_src = (COMP / "sensor.py").read_text(encoding="utf-8")
        live_attrs = re.search(r"^LIVE_ATTRS = \((.*)\)$", sensor_src, re.M).group(1)
        self.assertIn('"zone_info_url"', live_attrs)
        self.assertIn('"zone_info_url": ZONE_INFO_PATH,', sensor_src)
        self.assertEqual(const.ZONE_INFO_PATH, "/api/live_track_weather/zone_info")

    def test_path_follows_d4h(self):
        p = const.ZONE_INFO_PATH
        self.assertTrue(p.startswith("/api/"))
        self.assertRegex(p, r"^/[A-Za-z0-9_/-]+$")
        self.assertNotIn("//", p)
        self.assertLessEqual(len(p), 200)

    def test_view_is_signed_in_only_and_registered_once(self):
        src = (COMP / "zone_info.py").read_text(encoding="utf-8")
        self.assertIn("requires_auth = True", src)
        self.assertIn('url = ZONE_INFO_PATH + "/{key:.+}"', src)
        self.assertIn("if not valid_key(key):", src)
        self.assertIn("not coordinator.last_update_success", src)
        self.assertIn('"Cache-Control": "no-store"', src)
        init = (COMP / "__init__.py").read_text(encoding="utf-8")
        self.assertIn('if "zone_info_view" not in data:\n        hass.http.register_view(ZoneInfoView())', init)


class TestCycloneShapes(unittest.TestCase):
    @staticmethod
    def vance_shapes():
        fx = lambda n: st.kml_from_kmz((FIXTURES / n).read_bytes())
        s = next(x for x in st.nhc_storms(json.loads((FIXTURES / "nhc_CurrentStorms_20261027T0750Z.json")
                                                     .read_text(encoding="utf-8"))) if x["key"] == "ep222026")
        return s, st.shapes_for(s, {"cone": st.cone_polygons(fx("nhc_ep222026_023_cone.kmz")),
                                    "forecast": st.forecast_line(fx("nhc_ep222026_023_track.kmz")),
                                    "wind": st.wind_extent(fx("nhc_ep222026_023_initialradii.kmz")),
                                    "past": st.best_track_points(fx("nhc_ep222026_besttrack.kmz"))})

    def test_every_shape_of_an_nhc_storm(self):
        s, shapes = self.vance_shapes()
        self.assertEqual(len(shapes), 4)
        for x in shapes:
            info = x["info"]
            self.assertEqual(info["title"], "Tropical Storm Vance")
            lines = info["text"].split("\n")
            self.assertEqual(lines[0], x["event"])
            self.assertEqual(lines[1], st.SHAPE_NOTES[x["event"]])
            self.assertEqual(lines[2:5], ["Maximum wind 83 km/h (45 kt)", "Pressure 999 hPa", "Moving W at 8 km/h"])
            self.assertRegex(lines[5], r"^Advisory 23, 2026-10-\d\d \d\d:\d\d UTC$")
            self.assertEqual(lines[6], st.ATTRIBUTION_NHC)
            self.assertEqual(len(lines), 7)
        self.assertEqual(shapes, self.vance_shapes()[1], "the same on every poll")

    def test_an_eonet_storm(self):
        s = next(x for x in st.eonet_storms(json.loads((FIXTURES / "eonet_severeStorms_open_20261027T0752Z.geojson")
                                                       .read_text(encoding="utf-8")),
                                            datetime(2026, 10, 27, 7, 52, 12, tzinfo=timezone.utc),
                                            const.EONET_STALE_H) if x["key"] == "wp302026")
        (x,) = st.shapes_for(s, {})
        lines = x["info"]["text"].split("\n")
        self.assertEqual(x["info"]["title"], "Typhoon In-fa")
        self.assertEqual(lines[:2], ["Past track", "Where the centre has been."])
        self.assertTrue(lines[2].startswith("Maximum wind "))
        self.assertRegex(lines[3], r"^Last position 2026-10-\d\d \d\d:\d\d UTC$")
        self.assertEqual(lines[4], st.ATTRIBUTION_EONET)
        self.assertEqual(len(lines), 5)

    def test_compass(self):
        for deg, want in ((0, "N"), (11.24, "N"), (11.25, "NNE"), (90, "E"), (275, "W"), (348.75, "N"),
                          (348.74, "NNW"), (450, "E")):
            self.assertEqual(st.compass(deg), want, deg)

    def test_wind_notes_name_their_threshold(self):
        self.assertIn("64 kt (119 km/h)", st.SHAPE_NOTES["Hurricane-force winds"])
        self.assertIn("50 kt (93 km/h)", st.SHAPE_NOTES["50 kt winds"])
        self.assertIn("34 kt (63 km/h)", st.SHAPE_NOTES["Tropical-storm-force winds"])
        self.assertEqual(set(st.SHAPE_NOTES), set(st.STYLES))


class TestOutlookAreas(unittest.TestCase):
    def test_each_area_says_its_level_and_times(self):
        day1 = json.loads((FIXTURES / "spc_day1otlk_cat_20261028T1620Z.geojson").read_text(encoding="utf-8"))
        o = ol.parse(day1, datetime(2026, 10, 28, 19, 0, tzinfo=timezone.utc))
        infos = {p["event"]: p["info"] for p in o["polygons"]}
        self.assertEqual(infos["Slight Risk"], {"title": "Slight Risk", "text":
                         "Severe thunderstorm risk, level 2 of 5\n"
                         "Valid 2026-10-28 16:30 UTC to 2026-10-29 12:00 UTC\n"
                         "Issued 2026-10-28 16:20 UTC\n"
                         "NOAA Storm Prediction Center, Day 1 outlook"})
        self.assertTrue(infos["Marginal Risk"]["text"].startswith("Severe thunderstorm risk, level 1 of 5\n"))

    def test_without_times(self):
        self.assertEqual(ol.outlook_info("High Risk", 5, None, None, None),
                         {"title": "High Risk", "text": "Severe thunderstorm risk, level 5 of 5\n"
                                                        "NOAA Storm Prediction Center, Day 1 outlook"})


if __name__ == "__main__":
    unittest.main()
