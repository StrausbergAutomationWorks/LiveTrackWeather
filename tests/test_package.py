"""What ships: manifest, translations, the two data files, no BOM anywhere."""

import gzip
import json
import re
import unittest

from _load import COMP, ROOT


class TestPackage(unittest.TestCase):
    def test_manifest(self):
        m = json.loads((COMP / "manifest.json").read_text(encoding="utf-8"))
        const = (COMP / "const.py").read_text(encoding="utf-8")
        self.assertEqual(m["domain"], "live_track_weather")
        self.assertIn('DOMAIN = "live_track_weather"', const)
        self.assertIn(f'VERSION = "{m["version"]}"', const)
        self.assertEqual(m["iot_class"], "cloud_polling")
        self.assertIn("http", m["dependencies"])

    def test_no_bom_anywhere(self):
        for p in ROOT.rglob("*"):
            if p.is_file() and ".git" not in p.parts and p.suffix in (".py", ".json", ".md", ".txt"):
                self.assertFalse(p.read_bytes().startswith(b"\xef\xbb\xbf"), p)

    def test_translations_match_strings(self):
        self.assertEqual((COMP / "strings.json").read_bytes(),
                         (COMP / "translations" / "en.json").read_bytes())

    def test_shape_file(self):
        raw = (COMP / "www" / "nws_zones.json.gz").read_bytes()
        self.assertEqual(raw[:2], b"\x1f\x8b")
        self.assertEqual(raw[4:8], b"\x00\x00\x00\x00", "gzip header carries a timestamp")
        doc = json.loads(gzip.decompress(raw))
        meta, shapes = doc["meta"], doc["shapes"]
        self.assertEqual(meta["simplify_deg"], 0.005)
        self.assertEqual(len(shapes), sum(meta["shapes"].values()))
        self.assertEqual(list(shapes), sorted(shapes))
        key = re.compile(r"^(county/[A-Z]{2}C\d{3}|forecast/[A-Z]{2}Z\d{3}|fire/[A-Z]{2}Z\d{3})$")
        bad = [k for k in shapes if not key.match(k)]
        self.assertEqual(bad, [])
        # The plain file must NOT ship: the .gz answers requests for it.
        self.assertFalse((COMP / "www" / "nws_zones.json").exists())

    def test_colour_table(self):
        doc = json.loads((COMP / "data" / "nws_hazard_colours.json").read_text(encoding="utf-8"))
        ev = doc["events"]
        self.assertGreaterEqual(len(ev), 100)
        self.assertEqual(ev["Tornado Warning"], {"color": "#FF0000", "priority": 2})
        self.assertEqual(len({e["priority"] for e in ev.values()}), len(ev))
        for e in ev.values():
            self.assertRegex(e["color"], r"^#[0-9A-F]{6}$")


if __name__ == "__main__":
    unittest.main()

class TestOptionPages(unittest.TestCase):
    """The options' menu (Weather SSOT 9.7): const.OPTION_PAGES, config_flow.py's steps and every language's texts agree."""

    def setUp(self):
        from _load import load
        self.pages = load("const").OPTION_PAGES
        self.files = [COMP / "strings.json"] + sorted((COMP / "translations").glob("*.json"))

    def test_config_flow_has_a_step_per_page(self):
        src = (COMP / "config_flow.py").read_text(encoding="utf-8")
        steps = re.findall(r"async def async_step_(\w+)\(", src)
        self.assertEqual(steps, ["user", "init"] + list(self.pages))
        for page in self.pages:
            self.assertIn(f'return await self._page("{page}", user_input)', src)

    def test_every_field_on_exactly_one_page(self):
        fields = [f for v in self.pages.values() for f in v]
        self.assertEqual(len(fields), len(set(fields)))

    def test_every_language_names_every_page_and_field(self):
        for f in self.files:
            steps = json.loads(f.read_text(encoding="utf-8"))["options"]["step"]
            self.assertEqual(list(steps), ["init"] + list(self.pages), f.name)
            self.assertEqual(list(steps["init"]["menu_options"]), list(self.pages), f.name)
            self.assertTrue(steps["init"]["description"].strip(), f.name)
            for page, fields in self.pages.items():
                self.assertTrue(steps["init"]["menu_options"][page].strip(), (f.name, page))
                self.assertEqual(steps[page]["title"], steps["init"]["menu_options"][page], (f.name, page))
                self.assertEqual(set(steps[page]["data"]), set(fields), (f.name, page))
                self.assertTrue(set(steps[page].get("data_description", {})) <= set(fields), (f.name, page))

    def test_translations_have_the_options_keys_of_strings(self):
        def paths(o, pre=""):
            out = set()
            if isinstance(o, dict):
                for k, v in o.items():
                    out |= {pre + "/" + k} | paths(v, pre + "/" + k)
            return out
        ref = paths(json.loads((COMP / "strings.json").read_text(encoding="utf-8"))["options"])
        for f in self.files[1:]:
            self.assertEqual(paths(json.loads(f.read_text(encoding="utf-8"))["options"]), ref, f.name)

