"""Surface observations from WMO BUFR (bufr_obs.py), decoded with pybufrkit (a requirement in manifest.json).

The reference is ecCodes: real messages from WMO WIS2 (tests/fixtures/wis2_ua_hmc_20261210T03/ and
tests/fixtures/wis2_cases_20261210/) and the values ecCodes 2.50.1 decoded from them. Every value must match.
"""

import importlib.metadata
import json
import unittest

from _load import COMP, FIXTURES, load

bufr_obs = load("bufr_obs")

FIX = FIXTURES / "wis2_ua_hmc_20261210T03"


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
        compared = 0
        for name, want in self.expected.items():
            got = self.decoded[name][0]
            self.assertEqual(sorted(got), sorted(want), name)
            for key, value in want.items():
                compared += 1
                if isinstance(value, str):
                    self.assertEqual(got[key], value, f"{name} {key}")
                else:
                    self.assertAlmostEqual(float(got[key]), float(value), delta=0.011, msg=f"{name} {key}")
        self.assertGreater(compared, 1100)

    def test_some_stations_by_eye(self):
        kyiv = self.decoded["msg_030.bufr"][0]
        self.assertEqual(kyiv["station_name"], "Kyiv")
        self.assertEqual((kyiv["wmo_block"], kyiv["wmo_station"]), (33, 345))
        self.assertAlmostEqual(kyiv["air_temperature_k"] - 273.15, -1.5, places=1)
        self.assertEqual((kyiv["year"], kyiv["month"], kyiv["day"], kyiv["hour"]), (2026, 12, 10, 3))
        self.assertNotIn("station_name", self.decoded["msg_001.bufr"][0])   # aws1h carries no name


CASES = FIXTURES / "wis2_cases_20261210"


class TestCasesAgainstEcCodes(unittest.TestCase):
    """One message per case from WIS2 (tests/fixtures/wis2_cases_20261210/README.md), every value against ecCodes."""

    @classmethod
    def setUpClass(cls):
        cls.expected = json.loads((CASES / "expected.json").read_text(encoding="utf-8"))
        cls.decoded = {name: bufr_obs.decode_observations((CASES / name).read_bytes()) for name in cls.expected}

    @staticmethod
    def decoded_once(name):
        return bufr_obs.decode_observations((CASES / name).read_bytes())

    def test_every_value_matches(self):
        compared = 0
        for name, want in self.expected.items():
            got = self.decoded[name]
            self.assertEqual(len(got), len(want), name)
            for i, (g, w) in enumerate(zip(got, want)):
                self.assertEqual(sorted(g), sorted(w), f"{name} station {i}")
                for key, value in w.items():
                    compared += 1
                    if isinstance(value, str):
                        self.assertEqual(g[key], value, f"{name} {i} {key}")
                    else:
                        self.assertAlmostEqual(float(g[key]), float(value), delta=0.011, msg=f"{name} {i} {key}")
        self.assertGreater(compared, 350)

    def test_operator_203_redefinition_is_not_the_elevation(self):
        self.assertEqual(self.decoded["il_ims_op203.bufr"][0]["elevation_m"], 65.0)

    def test_humidity_from_013009(self):
        self.assertAlmostEqual(self.decoded["ch_meteoswiss_013009.bufr"][0]["relative_humidity"], 98.7, places=1)

    def test_ship_position_from_005002_006002(self):
        ship = self.decoded["us_noaa_nws_ship.bufr"][0]
        self.assertEqual((ship["latitude"], ship["longitude"]), (36.9, -75.7))

    def test_utf8_name(self):
        self.assertEqual(self.decoded["is_birk_utf8_name.bufr"][0]["station_name"], "Þykkvibær")

    def test_padded_missing_name_is_absent(self):
        self.assertNotIn("station_name", self.decoded["kz_padded_missing_name.bufr"][0])

    def test_dwd_local_descriptors(self):
        dwd = self.decoded["de_dwd_local_descriptors.bufr"]
        self.assertEqual(len(dwd), 25)
        self.assertTrue(all("latitude" in r and "wmo_station" in r for r in dwd))
        self.assertTrue(any("precipitation_kg_m2" in r for r in dwd))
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
