"""Station positions from WMO's register and one record per station (wmo_stations.py).

The register below is made up, in the shape OSCAR/Surface's station search answers (measured 2026-12-11: a page
{"totalCount", "pageCount", "pageNumber", "itemsPerPage", "stationSearchResults": [...]}, each station with
latitude, longitude, elevation, name, stationStatusCode and wigosStationIdentifiers). Positions and names are not
real ones.
"""

import unittest

from _load import load

ws = load("wmo_stations")


def station(ids, lat, lon, name, status="operational", elevation=100.0):
    return {"id": 1, "name": name, "latitude": lat, "longitude": lon, "elevation": elevation,
            "stationStatusCode": status, "declaredStatus": status.title(),
            "wigosStationIdentifiers": [{"wigosStationIdentifier": w, "primary": i == 0} for i, w in enumerate(ids)]}


PAGE = {"totalCount": 7, "pageCount": 1, "pageNumber": 1, "itemsPerPage": 50000, "stationSearchResults": [
    station(["0-20000-0-11111"], 10.0, 20.0, "Alpha"),
    station(["0-398-0-22222"], 11.0, 21.0, "Bravo"),                       # a country's issuer, WMO index as local id
    station(["0-348-1-22222"], 12.0, 22.0, "Charlie"),                      # issue 1: not a WMO index
    station(["0-100-0-33333"], 13.0, 23.0, "Delta"),
    station(["0-200-0-33333"], 14.0, 24.0, "Echo"),                         # two live stations claim 33333
    station(["0-300-0-44444"], 15.0, 25.0, "Foxtrot", status="closed"),
    station(["0-400-0-44444", "0-20000-0-55555"], 16.0, 26.0, "Golf", elevation=None),
    {"name": "no position", "latitude": None, "longitude": 1.0, "wigosStationIdentifiers": [{"wigosStationIdentifier": "0-1-0-66666"}]},
]}


class TestIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = ws.build_index([PAGE])

    def test_built(self):
        self.assertNotIn("0-1-0-66666", self.index["wigos"])
        self.assertEqual(self.index["wigos"]["0-20000-0-11111"], [10.0, 20.0, 100.0, "Alpha", True])
        self.assertEqual(self.index["wigos"]["0-300-0-44444"][4], False)
        self.assertEqual(sorted(self.index["by_index"]["33333"]), ["0-100-0-33333", "0-200-0-33333"])
        self.assertNotIn("0-348-1-22222", self.index["by_index"].get("22222", []))

    def test_urls(self):
        self.assertEqual(ws.oscar_urls()[0], "https://oscar.wmo.int/surface/rest/api/search/station?facilityType=landFixed")

    def test_locate(self):
        def at(**rec):
            hit = ws.locate(self.index, rec)
            return hit and hit[0]
        self.assertEqual(at(wmo_block=11, wmo_station=111), "0-20000-0-11111")
        self.assertEqual(at(wmo_block=22, wmo_station=222), "0-398-0-22222")
        self.assertIsNone(at(wmo_block=33, wmo_station=333))                 # ambiguous
        self.assertEqual(at(wmo_block=44, wmo_station=444), "0-400-0-44444")  # the closed one does not count
        self.assertEqual(at(wigos_id="0-400-0-44444"), "0-400-0-44444")
        self.assertIsNone(at(wmo_block=99, wmo_station=999))
        self.assertIsNone(at(ship_id="ABCD"))

    def test_fill_position(self):
        rec = {"wmo_block": 22, "wmo_station": 222, "air_temperature_k": 260.0}
        out = ws.fill_position(self.index, rec)
        self.assertEqual((out["latitude"], out["longitude"], out["elevation_m"], out["station_name"]), (11.0, 21.0, 100.0, "Bravo"))
        self.assertEqual((out["position_source"], out["oscar_wigos_id"]), ("oscar", "0-398-0-22222"))
        self.assertNotIn("latitude", rec)                                    # the report itself is left as it was
        own = ws.fill_position(self.index, {"wmo_block": 11, "wmo_station": 111, "latitude": 1.0, "longitude": 2.0,
                                            "station_name": "Own"})
        self.assertEqual((own["latitude"], own["station_name"], own["position_source"]), (1.0, "Own", "report"))
        g = ws.fill_position(self.index, {"wmo_block": 55, "wmo_station": 555, "elevation_m": 7.0, "station_name": "Mine"})
        self.assertEqual((g["latitude"], g["elevation_m"], g["station_name"]), (16.0, 7.0, "Mine"))


class TestMerge(unittest.TestCase):
    def test_one_record_per_station(self):
        t = {"year": 2026, "month": 12, "day": 11, "hour": 0, "minute": 0}
        gateway = {**t, "wmo_block": 35, "wmo_station": 42, "air_temperature_k": 261.0, "source": "gateway"}
        native = {**t, "wmo_block": 35, "wmo_station": 42, "wigos_id": "0-398-0-35042", "latitude": 52.0,
                  "longitude": 61.0, "wind_speed_ms": 3.0, "air_temperature_k": 261.2, "source": "kz"}
        older = {**t, "hour": 23, "day": 10, "wigos_id": "0-398-0-35042", "snow_depth_m": 0.3, "source": "kz"}
        ship = {**t, "ship_id": "ABCD", "latitude": 1.0, "longitude": 2.0}
        loose = {**t, "latitude": 3.0, "longitude": 4.0}
        out = ws.merge([gateway, native, older, ship, loose])
        self.assertEqual(len(out), 3)
        kz = next(r for r in out if r.get("wigos_id") == "0-398-0-35042")
        self.assertEqual(kz["air_temperature_k"], 261.2)        # the report naming its WIGOS id comes first
        self.assertEqual((kz["wind_speed_ms"], kz["latitude"]), (3.0, 52.0))
        self.assertEqual((kz["wmo_block"], kz["wmo_station"]), (35, 42))
        self.assertNotIn("snow_depth_m", kz)                    # an older report does not mix in
        self.assertEqual(kz["sources"], ["kz", "gateway"])
        bare = ws.merge([{**gateway, "source": "a"}, {**gateway, "air_temperature_k": None, "wind_speed_ms": 2.0,
                                                     "source": "b"}])
        self.assertEqual(len(bare), 1)
        self.assertEqual((bare[0]["air_temperature_k"], bare[0]["wind_speed_ms"]), (261.0, 2.0))   # filled, not lost
        self.assertIn(loose, out)

    def test_station_key(self):
        self.assertEqual(ws.station_key({"wmo_block": 6, "wmo_station": 260}), "0-20000-0-06260")
        self.assertEqual(ws.station_key({"wigos_id": "0-528-0-06260", "wmo_block": 6, "wmo_station": 260}), "0-528-0-06260")
        self.assertEqual(ws.station_key({"ship_id": "PBKZ"}), "ship:PBKZ")
        self.assertIsNone(ws.station_key({"latitude": 1.0}))


if __name__ == "__main__":
    unittest.main()
