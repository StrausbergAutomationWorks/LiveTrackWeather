"""Surface observations from WMO BUFR (bufr_obs.py), decoded with pybufrkit (a requirement in manifest.json).

The reference is ecCodes: real messages from WMO WIS2 (tests/fixtures/wis2_ua_hmc_20261210T03/ and
tests/fixtures/wis2_cases_20261210/) and, in expected.json, the records bufr_obs.record() builds from the elements
ecCodes 2.50.1 decoded from them (each message's elements read key by key in message order). Every value must match.
"""

import importlib.metadata
import json
import unittest

from _load import COMP, FIXTURES, load

bufr_obs = load("bufr_obs")

FIX = FIXTURES / "wis2_ua_hmc_20261210T03"


def same(test, got, want, where):
    """A record against its expected one: the same fields, numbers within 0.011, lists entry by entry."""
    test.assertEqual(sorted(got), sorted(want), where)
    n = 0
    for key, value in want.items():
        if isinstance(value, list):
            test.assertEqual(len(got[key]), len(value), f"{where} {key}")
            for i, (g, w) in enumerate(zip(got[key], value)):
                n += same(test, g, w, f"{where} {key}[{i}]")
        elif isinstance(value, str) or value is None:
            test.assertEqual(got[key], value, f"{where} {key}")
            n += 1
        else:
            test.assertAlmostEqual(float(got[key]), float(value), delta=0.011, msg=f"{where} {key}")
            n += 1
    return n


class TestAgainstEcCodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
        cls.decoded = {name: bufr_obs.decode_observations((FIX / name).read_bytes()) for name in cls.expected}

    def test_all_59_decode_one_station_each(self):
        self.assertEqual(len(self.expected), 59)
        for name, records in self.decoded.items():
            self.assertEqual(len(records), 1, name)

    def test_every_value_matches_ecCodes(self):
        compared = sum(same(self, self.decoded[name][0], want, name) for name, want in self.expected.items())
        self.assertGreater(compared, 1100)

    def test_some_stations_by_eye(self):
        kyiv = self.decoded["msg_030.bufr"][0]
        self.assertEqual(kyiv["station_name"], "Kyiv")
        self.assertEqual((kyiv["wmo_block"], kyiv["wmo_station"]), (33, 345))
        self.assertAlmostEqual(kyiv["air_temperature_k"] - 273.15, -1.5, places=1)
        self.assertEqual((kyiv["year"], kyiv["month"], kyiv["day"], kyiv["hour"]), (2026, 12, 10, 3))
        self.assertEqual(kyiv["wigos_id"], "0-20000-0-33345")
        self.assertNotIn("station_name", self.decoded["msg_001.bufr"][0])   # aws1h carries no name


CASES = FIXTURES / "wis2_cases_20261210"


class TestCasesAgainstEcCodes(unittest.TestCase):
    """One file per case from WIS2 (tests/fixtures/wis2_cases_20261210/README.md), every value against ecCodes."""

    @classmethod
    def setUpClass(cls):
        cls.expected = json.loads((CASES / "expected.json").read_text(encoding="utf-8"))
        cls.files = {name: bufr_obs.decode_file((CASES / name).read_bytes()) for name in cls.expected}
        cls.decoded = {name: recs for name, (recs, _failed) in cls.files.items()}

    @staticmethod
    def decoded_once(name):
        return bufr_obs.decode_file((CASES / name).read_bytes())[0]

    def test_every_file_reads_whole(self):
        self.assertEqual({n: f for n, (_r, f) in self.files.items() if f}, {})

    def test_every_value_matches(self):
        compared = 0
        for name, want in self.expected.items():
            got = self.decoded[name]
            self.assertEqual(len(got), len(want), name)
            for i, (g, w) in enumerate(zip(got, want)):
                compared += same(self, g, w, f"{name} station {i}")
        self.assertGreater(compared, 900)

    def test_operator_203_redefinition_is_not_the_elevation(self):
        self.assertEqual(self.decoded["il_ims_op203.bufr"][0]["elevation_m"], 65.0)

    def test_humidity_from_013009(self):
        self.assertAlmostEqual(self.decoded["ch_meteoswiss_013009.bufr"][0]["relative_humidity"], 98.7, places=1)

    def test_ship_position_from_005002_006002(self):
        ship = self.decoded["us_noaa_nws_ship.bufr"][0]
        self.assertEqual((ship["latitude"], ship["longitude"]), (36.9, -75.7))

    def test_ship_sea_temperature_and_waves(self):
        ship = self.decoded["us_noaa_nws_ship.bufr"][0]
        self.assertEqual(ship["ship_id"], "44099")
        self.assertAlmostEqual(ship["sea_temperature_k"], 286.45, places=2)
        self.assertEqual((ship["wave_period_s"], ship["wave_height_m"]), (13, 0.4))
        self.assertEqual((ship["wind_wave_period_s"], ship["wind_wave_height_m"]), (8, 0.5))

    def test_utf8_name(self):
        self.assertEqual(self.decoded["is_birk_utf8_name.bufr"][0]["station_name"], "Þykkvibær")

    def test_padded_missing_name_is_absent(self):
        self.assertNotIn("station_name", self.decoded["kz_padded_missing_name.bufr"][0])

    def test_dwd_local_descriptors(self):
        dwd = self.decoded["de_dwd_local_descriptors.bufr"]
        self.assertEqual(len(dwd), 25)
        self.assertTrue(all("latitude" in r and "wmo_station" in r for r in dwd))
        self.assertTrue(any("precipitation_periods" in r for r in dwd))
        automatic = self.decoded["de_dwd_local_automatic.bufr"]
        self.assertEqual(len(automatic), 1)
        self.assertIn("air_temperature_k", automatic[0])

    def test_dwd_optical_range_as_visibility(self):
        self.assertTrue(all("visibility_m" in r for r in self.decoded["de_dwd_local_descriptors.bufr"]))
        self.assertEqual(self.decoded["de_dwd_local_automatic.bufr"][0]["visibility_m"], 6054)

    def test_without_local_tables_dwd_fails(self):
        plain = bufr_obs.new_decoder(tables_local_dir=str(FIXTURES / "no_such_folder"))
        with self.assertRaises(Exception):
            plain.process((CASES / "de_dwd_local_descriptors.bufr").read_bytes(), wire_template_data=False)

    def test_periods_in_hours(self):
        """China (307080): maximum and minimum temperature over the period 004024 -24 to 0; precipitation over 24,
        12 and 6 hours; the gust over 004025 -720 minutes, with its direction (011043)."""
        dege = self.decoded["cn_cma_periods.bufr"][0]
        self.assertEqual(dege["wigos_id"], "0-20000-0-56144")
        self.assertEqual((dege["max_temperature_k"], dege["max_temperature_minutes"]), (279.75, 1440))
        self.assertEqual((dege["min_temperature_k"], dege["min_temperature_minutes"]), (262.25, 1440))
        self.assertEqual([p["minutes"] for p in dege["precipitation_periods"]], [1440, 720, 360])
        self.assertEqual(dege["precipitation_24h_kg_m2"], 0.0)
        self.assertNotIn("precipitation_1h_kg_m2", dege)
        self.assertEqual(dege["wind_gusts"], [{"minutes": 720, "ms": 9.4, "direction_deg": 93}])
        self.assertEqual((dege["wind_gust_ms"], dege["wind_gust_minutes"]), (9.4, 720))

    def test_periods_in_minutes(self):
        """Colombia (307091): precipitation over 004025 -60 minutes is the 1-hour amount; two minimum temperatures
        are both kept."""
        cristo = self.decoded["co_ideam_minutes.bufr"][0]
        self.assertEqual(cristo["wigos_id"], "0-170-0-12045020")
        self.assertEqual(cristo["precipitation_periods"], [{"minutes": 60, "kg_m2": 0.0}])
        self.assertEqual(cristo["precipitation_1h_kg_m2"], 0.0)
        self.assertEqual(len(cristo["min_temperatures"]), 2)

    def test_a_gts_bulletin_without_positions(self):
        """Kazakhstan's ISMD03 UAST through DWD's gateway: a heading before the message, 33 stations, none with a
        position (wmo_stations places them)."""
        records, failed = bufr_obs.decode_file((CASES / "kz_uast_bulletin_no_positions.bufr").read_bytes())
        self.assertEqual((len(records), failed), (33, 0))
        self.assertTrue(all("latitude" not in r and "wmo_block" in r and "wmo_station" in r for r in records))
        self.assertEqual((records[0]["wmo_block"], records[0]["wmo_station"]), (28, 785))


class TestRecord(unittest.TestCase):
    """record() on element sequences written out by hand."""

    def test_two_004024_in_a_row_are_one_period(self):
        r = bufr_obs.record([(4024, -12), (4024, 0), (12111, 280.0), (4024, -6), (13011, 1.5)])
        self.assertEqual(r["max_temperatures"], [{"minutes": 720, "k": 280.0}])
        self.assertEqual(r["precipitation_periods"], [{"minutes": 360, "kg_m2": 1.5}])
        self.assertEqual(r["precipitation_6h_kg_m2"], 1.5)

    def test_replication_factors_do_not_part_or_join_periods(self):
        r = bufr_obs.record([(4024, -24), (31001, 1), (4024, 0), (12112, 260.0)])
        self.assertEqual(r["min_temperatures"], [{"minutes": 1440, "k": 260.0}])

    def test_a_missing_period_is_none(self):
        r = bufr_obs.record([(4024, None), (4024, 0), (12111, 280.0), (4025, None), (13011, 0.2)])
        self.assertEqual(r["max_temperatures"], [{"minutes": None, "k": 280.0}])
        self.assertEqual(r["precipitation_periods"], [{"minutes": None, "kg_m2": 0.2}])
        self.assertNotIn("max_temperature_minutes", r)

    def test_the_10_minute_gust_first_else_the_shortest(self):
        pairs = [(4025, -180), (11043, 200), (11041, 15.0), (4025, -10), (11043, 210), (11041, 12.0)]
        r = bufr_obs.record(pairs)
        self.assertEqual((r["wind_gust_ms"], r["wind_gust_minutes"], r["wind_gust_direction_deg"]), (12.0, 10, 210))
        self.assertEqual(len(r["wind_gusts"]), 2)
        r = bufr_obs.record([(4025, -360), (11041, 20.0), (4025, -60), (11041, 14.0)])
        self.assertEqual((r["wind_gust_ms"], r["wind_gust_minutes"]), (14.0, 60))
        self.assertNotIn("wind_gust_direction_deg", r)

    def test_a_period_clears_the_gust_direction(self):
        r = bufr_obs.record([(4025, -10), (11043, 90), (4025, -60), (11041, 9.0)])
        self.assertEqual(r["wind_gusts"], [{"minutes": 60, "ms": 9.0}])

    def test_a_missing_period_does_not_keep_the_one_before(self):
        r = bufr_obs.record([(4025, -60), (13011, 1.0), (4025, None), (13011, 2.0)])
        self.assertEqual(r["precipitation_periods"], [{"minutes": 60, "kg_m2": 1.0}, {"minutes": None, "kg_m2": 2.0}])

    def test_the_10_minute_gust_even_when_a_shorter_one_is_given(self):
        r = bufr_obs.record([(4025, -1), (11041, 5.0), (4025, -10), (11041, 9.0)])
        self.assertEqual((r["wind_gust_ms"], r["wind_gust_minutes"]), (9.0, 10))

    def test_the_first_value_for_a_period(self):
        r = bufr_obs.record([(4024, -1), (13011, 0.4), (4024, -1), (13011, 0.9)])
        self.assertEqual(r["precipitation_1h_kg_m2"], 0.4)
        self.assertEqual(len(r["precipitation_periods"]), 2)

    def test_descriptors_that_state_their_period(self):
        r = bufr_obs.record([(13023, 4.0), (13019, 0.5), (13020, 1.0)])
        self.assertEqual((r["precipitation_24h_kg_m2"], r["precipitation_1h_kg_m2"], r["precipitation_3h_kg_m2"]),
                         (4.0, 0.5, 1.0))

    def test_wigos_identifier(self):
        r = bufr_obs.record([(1125, 0), (1126, 398), (1127, 0), (1128, b"35042".ljust(16, b" "))])
        self.assertEqual(r["wigos_id"], "0-398-0-35042")
        self.assertNotIn("wigos_id", bufr_obs.record([(1125, 0), (1126, 398), (1127, None), (1128, b"35042")]))

    def test_names_in_order_of_preference(self):
        self.assertEqual(bufr_obs.record([(1019, b"Long name"), (1018, b"SHORT")])["station_name"], "Long name")
        self.assertEqual(bufr_obs.record([(1015, b"\xff" * 20), (1018, b"SHORT")])["station_name"], "SHORT")


class TestSplitMessages(unittest.TestCase):
    def test_heading_padding_and_a_message_cut_short(self):
        one = (CASES / "il_ims_op203.bufr").read_bytes()
        two = (CASES / "ch_meteoswiss_013009.bufr").read_bytes()
        data = b"ISMD03 UAST 110000\r\r\n" + one + b"\r\r\n" + two[:100] + b"\r\r\n" + two + b"NNNN"
        self.assertEqual(bufr_obs.split_messages(data), [one, two])
        records, failed = bufr_obs.decode_file(data)
        self.assertEqual((len(records), failed), (2, 0))

    def test_a_message_that_cannot_be_read_loses_only_itself(self):
        one = (CASES / "il_ims_op203.bufr").read_bytes()
        two = (CASES / "ch_meteoswiss_013009.bufr").read_bytes()
        bad = bytearray(two)
        s3 = 8 + int.from_bytes(bad[8:11], "big")          # section 3 (edition 4, no section 2)
        self.assertEqual(bad[7], 4)
        self.assertFalse(bad[17] & 0x80)
        bad[s3 + 7:s3 + 9] = bytes([0x3F, 0xFF])               # its first descriptor: sequence 3 63 255, defined nowhere
        records, failed = bufr_obs.decode_file(one + bytes(bad) + two)
        self.assertEqual((len(records), failed), (2, 1))

    def test_data_other_than_surface_gives_no_records(self):
        """A sounding (data category 2, Thailand) and satellite data (category 12, a GTS bulletin) arrive on the
        same WIS2 topics; read as stations they would be dots with a position and a time and nothing else."""
        for name in ("th_tmd_temp_category2.bufr", "eusr_satellite_category12.bufr"):
            records, failed = bufr_obs.decode_file((CASES / name).read_bytes())
            self.assertEqual((records, failed), ([], 0), name)


class TestStationName(unittest.TestCase):
    def test_names(self):
        f = bufr_obs.station_name
        self.assertIsNone(f(b"\xff" * 20))
        self.assertIsNone(f(b"\xff" * 11 + b"\x00" * 9))
        self.assertIsNone(f(b"\xff" * 11 + b" " * 9))
        self.assertIsNone(f(None))
        self.assertIsNone(f(b""))
        self.assertIsNone(f(b"\x00\x00  "))
        self.assertEqual(f(b"Kyiv" + b"\x00" * 16), "Kyiv")
        self.assertEqual(f(b"  Lviv  "), "Lviv")
        self.assertEqual(f("Odesa\x00\x00"), "Odesa")
        self.assertEqual(f("Þykkvibær".encode("utf-8") + b"\x00\x00"), "Þykkvibær")
        self.assertEqual(f("Gävle".encode("latin-1")), "Gävle")


class TestLocalTables(unittest.TestCase):
    def test_dwd_table_8_and_its_record(self):
        folder = COMP / "vendor" / "bufr_local_tables" / "0" / "78_0" / "8"
        b = json.loads((folder / "TableB.json").read_text(encoding="utf-8"))
        self.assertEqual(b["020237"][1:5], ["m", 0, 0, 18])
        self.assertEqual(b["020238"][1:5], ["m", 0, 0, 18])
        self.assertTrue(all(int(k[1:3]) >= 48 or int(k[3:]) >= 192 for k in b), "a local table must not restate WMO")
        src = json.loads((folder / "SOURCE.json").read_text(encoding="utf-8"))
        self.assertRegex(src["commit"], r"^[0-9a-f]{40}$")
        self.assertIn("Apache License", (COMP / "vendor" / "bufr_local_tables" / "LICENSE").read_text(encoding="utf-8"))


class TestPybufrkitRequirement(unittest.TestCase):
    def test_the_installed_version_is_the_pinned_one(self):
        manifest = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
        pins = [r for r in manifest["requirements"] if r.startswith("pybufrkit")]
        self.assertEqual(pins, ["pybufrkit==" + importlib.metadata.version("pybufrkit")])

    def test_nothing_vendored_is_left(self):
        self.assertFalse((COMP / "vendor" / "pybufrkit").exists())

    def test_master_table_version_13(self):
        armenia = TestCasesAgainstEcCodes.decoded_once("am_ugee_v13_compressed.bufr")
        self.assertEqual(len(armenia), 14)
        self.assertEqual(armenia[0]["station_name"], "ASHOTSK")
        self.assertAlmostEqual(armenia[0]["air_temperature_k"], 259.75, places=2)


if __name__ == "__main__":
    unittest.main()
