"""Installations in Russia and Belarus are declined (decline.py): the two tests, the shipped area, the line
every language shows, and where config_flow.py and __init__.py call the check."""

import asyncio
import gzip
import json
import re
import unittest

from _load import COMP, load

decline = load("decline")
POLYS = decline.load_area()

# Russian, then Ukrainian; the same text in every language file.
LINE = ("Эта интеграция "
        "недоступна для "
        "установок в вашем "
        "регионе.\n"
        "Ця інтеграція "
        "недоступна для "
        "установок у вашому "
        "регіоні.")

INSIDE = {  # lat, lon: inside Russia or Belarus and more than 10 km from any other country's land
    "Moscow": (55.756, 37.617), "Saint Petersburg": (59.939, 30.316), "Kaliningrad": (54.710, 20.452),
    "Vladivostok": (43.116, 131.882), "Novosibirsk": (55.030, 82.920), "Murmansk": (68.970, 33.075),
    "Sochi": (43.585, 39.723), "Belgorod": (50.595, 36.587), "Kursk": (51.730, 36.193),
    "Rostov-on-Don": (47.222, 39.718), "Pskov": (57.819, 28.332), "Minsk": (53.902, 27.562),
    "Gomel": (52.441, 30.988), "Grodno": (53.677, 23.830), "Vitebsk": (55.190, 30.205),
    "Chukotka east of 180": (66.000, -174.000), "Chukotka west of 180": (66.500, 175.000),
}
OCCUPIED = {  # Ukraine's recognised territory under occupation: never declined by location
    "Simferopol": (44.952, 34.102), "Sevastopol": (44.616, 33.525), "Kerch": (45.357, 36.468),
    "Yalta": (44.495, 34.166), "Donetsk": (48.015, 37.802), "Luhansk": (48.574, 39.307),
    "Mariupol": (47.097, 37.543), "Melitopol": (46.849, 35.367), "Henichesk": (46.171, 34.817),
}
ELSEWHERE = {
    "Kharkiv": (49.993, 36.231), "Kyiv": (50.450, 30.523), "Chernihiv": (51.494, 31.289),
    "Helsinki": (60.170, 24.938), "Tallinn": (59.437, 24.754), "Riga": (56.949, 24.105),
    "Vilnius": (54.687, 25.280), "Warsaw": (52.230, 21.012), "Chisinau": (47.011, 28.863),
    "Tbilisi": (41.716, 44.783), "Almaty": (43.238, 76.946), "Ulaanbaatar": (47.919, 106.918),
    "Harbin": (45.803, 126.535), "Tokyo": (35.680, 139.769), "Nome": (64.501, -165.406),
    "Little Diomede": (65.758, -168.950), "Chicago": (41.878, -87.630), "Black Sea": (43.500, 34.000),
    # inside Russia or Belarus but within 10 km of another country: the band lets them through
    "Narva": (59.378, 28.198), "Ivangorod": (59.372, 28.220), "Brest": (52.097, 23.734),
}


class TestDeclined(unittest.TestCase):
    def test_country_alone_declines(self):
        for c in ("RU", "BY", "ru", " by "):
            self.assertEqual(decline.declined(c, 41.878, -87.630, POLYS), "country", c)
            self.assertEqual(decline.declined(c, None, None, POLYS), "country", c)

    def test_country_ru_in_occupied_territory_declines(self):
        for name, (lat, lon) in OCCUPIED.items():
            self.assertEqual(decline.declined("RU", lat, lon, POLYS), "country", name)

    def test_occupied_territory_passes_by_location(self):
        for country in ("UA", None, ""):
            for name, (lat, lon) in OCCUPIED.items():
                self.assertIsNone(decline.declined(country, lat, lon, POLYS), name)

    def test_location_inside_declines(self):
        for country in (None, "", "US", "UA", "DE"):
            for name, (lat, lon) in INSIDE.items():
                self.assertEqual(decline.declined(country, lat, lon, POLYS), "location", f"{name} {country}")

    def test_elsewhere_passes(self):
        for name, (lat, lon) in ELSEWHERE.items():
            self.assertIsNone(decline.declined(None, lat, lon, POLYS), name)
            self.assertIsNone(decline.declined("UA", lat, lon, POLYS), name)

    def test_other_countries_do_not_decline(self):
        for c in ("UA", "US", "KZ", "GE", "LT", "PL", "EE", "FI", "R", "RUS", "BLR"):
            self.assertIsNone(decline.declined(c, 41.878, -87.630, POLYS), c)

    def test_no_location(self):
        self.assertIsNone(decline.declined(None, None, None, POLYS))
        self.assertIsNone(decline.declined("UA", 55.756, None, POLYS))

    def test_longitude_wraps(self):
        self.assertTrue(decline.in_area(55.756, 37.617 + 360.0, POLYS))
        self.assertTrue(decline.in_area(66.0, -174.0 + 360.0, POLYS))

    def test_holes_are_outside(self):
        square = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]
        hole = [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]
        polys = [((0, 0, 10, 10), [square, hole])]
        self.assertTrue(decline.in_area(2, 2, polys))
        self.assertFalse(decline.in_area(5, 5, polys))
        self.assertFalse(decline.in_area(11, 5, polys))

    def test_async_declined_reads_the_config(self):
        class Cfg:
            country, latitude, longitude = None, 55.756, 37.617

        class Hass:
            config = Cfg()

            async def async_add_executor_job(self, fn, *a):
                return fn(*a)

        hass = Hass()
        self.assertEqual(asyncio.run(decline.async_declined(hass)), "location")
        Cfg.country, Cfg.latitude, Cfg.longitude = "BY", 41.878, -87.630
        self.assertEqual(asyncio.run(decline.async_declined(hass)), "country")
        Cfg.country, Cfg.latitude, Cfg.longitude = "UA", 44.952, 34.102
        self.assertIsNone(asyncio.run(decline.async_declined(hass)))


class TestAreaFile(unittest.TestCase):
    def setUp(self):
        self.raw = (COMP / "data" / "declined_area.json.gz").read_bytes()
        self.doc = json.loads(gzip.decompress(self.raw))

    def test_fixed_header(self):
        self.assertEqual(self.raw[:2], b"\x1f\x8b")
        self.assertEqual(self.raw[4:8], b"\x00\x00\x00\x00", "gzip header carries a timestamp")

    def test_meta(self):
        meta = self.doc["meta"]
        self.assertEqual(meta["countries"], ["RU", "BY"])
        self.assertEqual(meta["margin_km"], 10.0)
        self.assertLessEqual(meta["simplify_deg"], 0.01)
        self.assertIn("Ukraine point of view", meta["source"])
        self.assertIn("ne_10m_admin_0_countries_ukr", meta["source"])
        self.assertEqual(meta["polygons"], len(self.doc["polygons"]))
        self.assertEqual(meta["vertices"], sum(len(r) for p in self.doc["polygons"] for r in p))

    def test_rings(self):
        for rings in self.doc["polygons"]:
            for ring in rings:
                self.assertGreaterEqual(len(ring), 4)
                self.assertEqual(ring[0], ring[-1])
                for x, y in ring:
                    self.assertTrue(-180 <= x <= 180 and 35 <= y <= 82, (x, y))


class TestHooks(unittest.TestCase):
    def test_every_language_shows_the_same_line(self):
        for f in [COMP / "strings.json"] + sorted((COMP / "translations").glob("*.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(doc["config"]["abort"]["area_unavailable"], LINE, f.name)
            self.assertEqual(doc["exceptions"]["area_unavailable"]["message"], LINE, f.name)

    def test_config_flow_checks_first(self):
        src = (COMP / "config_flow.py").read_text(encoding="utf-8")
        body = src.split("async def async_step_user", 1)[1].split("async def ", 1)[0]
        check = body.index("await decline.async_declined(self.hass)")
        self.assertLess(check, body.index('return self.async_abort(reason="area_unavailable")'))
        self.assertLess(body.index('return self.async_abort(reason="area_unavailable")'),
                        body.index("async_set_unique_id"))

    def test_setup_refuses_first(self):
        src = (COMP / "__init__.py").read_text(encoding="utf-8")
        body = src.split("async def async_setup_entry", 1)[1].split("\nasync def ", 1)[0]
        first = re.search(r"if why := await decline\.async_declined\(hass\):\n(.*\n){1,2}\s+raise ConfigEntryError\("
                          r'translation_domain=DOMAIN, translation_key="area_unavailable"\)', body)
        self.assertIsNotNone(first)
        self.assertLess(first.start(), body.index("hass.data"))

    def test_running_entry_reloads_on_config_change(self):
        src = (COMP / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, _core_config_changed)", src)
        listener = src.split("async def _core_config_changed", 1)[1].split("entry.async_on_unload", 1)[0]
        self.assertIn("if await decline.async_declined(hass):", listener)
        self.assertIn("hass.config_entries.async_schedule_reload(entry.entry_id)", listener)


if __name__ == "__main__":
    unittest.main()
