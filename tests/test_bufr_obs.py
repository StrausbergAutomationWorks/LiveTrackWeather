"""Surface observations from WMO BUFR (bufr_obs.py) and the vendored pybufrkit it decodes with.

The reference is ecCodes: 59 real messages (tests/fixtures/wis2_ua_hmc_20261210T03/) and the values ecCodes 2.50.1
decoded from them. Every value must match.
"""

import json
import re
import unittest

from _load import COMP, FIXTURES, load

bufr_obs = load("bufr_obs")
bitops = load("vendor.pybufrkit.bitops")
errors = load("vendor.pybufrkit.errors")
tables = load("vendor.pybufrkit.tables")

FIX = FIXTURES / "wis2_ua_hmc_20261210T03"
VENDOR = COMP / "vendor" / "pybufrkit"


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


class TestIntBitReader(unittest.TestCase):
    def test_reads_across_bytes(self):
        r = bitops.get_bit_reader(bytes([0b10110011, 0b01011100, 0xFF]))
        self.assertEqual(r.read_uint(3), 0b101)
        self.assertEqual(r.read_uint(7), 0b1001101)
        self.assertEqual(r.get_pos(), 10)
        self.assertEqual(r.read_bin(4), "0111")
        self.assertFalse(r.read_bool())        # bits 14 and 15 of 0b01011100 are 0
        self.assertFalse(r.read_bool())
        self.assertEqual(r.read_bytes(1), b"\xff")
        self.assertEqual(r.get_pos(), 24)

    def test_unaligned_bytes_and_zero_widths(self):
        r = bitops.get_bit_reader(b"\x0fBU\xf0")
        self.assertEqual(r.read_uint(4), 0)
        self.assertEqual(r.read_bytes(3), b"\xf4\x25\x5f")
        self.assertEqual(r.read_uint(0), 0)
        self.assertEqual(r.read_bytes(0), b"")
        self.assertEqual(r.read_bin(0), "")

    def test_signed_and_missing(self):
        r = bitops.get_bit_reader(bytes([0b10000101, 0b00000101]))
        self.assertEqual(r.read_int(8), -5)
        self.assertEqual(r.read_int(8), 5)
        r = bitops.get_bit_reader(b"\xff\x7f")
        self.assertIsNone(r.read_uint_or_none(8))
        self.assertEqual(r.read_uint_or_none(8), 0x7F)

    def test_read_past_the_end_raises(self):
        r = bitops.get_bit_reader(b"\x01")
        r.read_uint(7)
        with self.assertRaises(errors.BitReadError):
            r.read_uint(2)

    def test_dispatch(self):
        r = bitops.get_bit_reader(b"AB\x80")
        self.assertEqual(r.read("bytes", 16), b"AB")
        self.assertTrue(r.read("bool", 1))


class TestVendoredCopy(unittest.TestCase):
    def test_no_bitstring_or_six(self):
        for p in VENDOR.glob("*.py"):
            src = p.read_text(encoding="utf-8")
            code = re.sub(r'"""[\s\S]*?"""', "", src)
            self.assertNotRegex(code, r"\bbitstring\b", p.name)
            self.assertNotRegex(code, r"^\s*(import six|from six)", p.name)
            self.assertNotRegex(code, r"^\s*(from|import) pybufrkit", p.name)

    def test_licence_and_record(self):
        self.assertIn("MIT License", (VENDOR / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn("Yang Wang", (VENDOR / "LICENSE").read_text(encoding="utf-8"))
        rec = (VENDOR / "VENDORED.md").read_text(encoding="utf-8")
        self.assertIn("pybufrkit 0.2.25", rec)
        self.assertRegex(rec, r"SHA-256 `[0-9a-f]{64}`")

    def test_only_tables_43_and_used_for_every_version(self):
        shipped = sorted(p.name for p in (VENDOR / "tables" / "0" / "0_0").iterdir())
        self.assertEqual(shipped, ["43"])
        self.assertFalse((VENDOR / "tables" / "0" / "98_0").exists())
        self.assertEqual(tables.DEFAULT_MASTER_TABLE_VERSION, 43)

    def test_no_dropped_module_left(self):
        for name in ("commands.py", "encoder.py", "renderer.py", "tablespreparer.py", "__main__.py"):
            self.assertFalse((VENDOR / name).exists(), name)


if __name__ == "__main__":
    unittest.main()
