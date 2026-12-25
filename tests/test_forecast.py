"""Offline synthetic feed replays. No network requests or real alert data."""

import unittest
from copy import deepcopy
from datetime import UTC, datetime

from nowcast60.common import HOUR, MIN, OM, PS, parse, point, resolve, stamp
from nowcast60.providers import FIELDS, alerts, model
from nowcast60.render import render
from nowcast60.service import forecast
from nowcast60.storms import gap, probsevere, screen

NOW = datetime(2025, 6, 1, 12, 7, tzinfo=UTC)
SITE = point(40, -100, country="US")


def meteo(when=NOW):
    t = when.replace(minute=when.minute // 15 * 15, second=0)
    raw = dict(time=[(t + i * 15 * MIN).timestamp() for i in range(6)])
    units = {"time": "unixtime"}
    for k, spec in FIELDS.items():
        raw[k] = [10] * 6
        units[k] = spec[-1]
    return dict(
        latitude=40,
        longitude=-100,
        timezone="America/Chicago",
        minutely_15=raw,
        minutely_15_units=units,
    )


def storms(t, lon=-100.2, hail=40, sid="1"):
    ring = [[lon, 40], [lon + 0.05, 40], [lon + 0.05, 40.05], [lon, 40.05], [lon, 40]]
    return dict(
        validTime=t.strftime("%Y%m%d_%H%M%S UTC"),
        product="ProbSevere 3.0",
        features=[
            dict(
                properties={"ID": sid},
                geometry=dict(type="Polygon", coordinates=[ring]),
                models=dict(
                    probhail={"PROB": str(hail)}, probwind={"PROB": 55}, probtor={"PROB": "3"}
                ),
            )
        ],
    )


def nws_alert(when=NOW):
    return dict(
        type="FeatureCollection",
        updated=stamp(when),
        features=[
            {
                "properties": dict(
                    status="Actual",
                    effective=stamp(when - MIN),
                    expires=stamp(when + 20 * MIN),
                    event="Tornado Warning",
                    instruction="Test fixture only",
                    parameters={"tornadoDetection": ["RADAR INDICATED"]},
                )
            }
        ],
    )


class ForecastTests(unittest.TestCase):
    def test_place(self):
        def geo(_):
            return {
                "results": [
                    dict(name="Town", admin1=i, country_code="US", latitude=39, longitude=x)
                    for i, x in (("South Dakota", -100), ("Iowa", -95))
                ]
            }

        self.assertEqual(resolve("Town, SD", fetch=geo)["lon"], -100)
        with self.assertRaisesRegex(ValueError, "Iowa"):
            resolve("Town", fetch=geo)
        with self.assertRaises(ValueError):
            resolve("Town, IL", fetch=geo)
        for loc in ["91,0", "0,181", "nan,0", "0,inf"]:
            with self.assertRaises(ValueError):
                resolve(loc)
        self.assertEqual(resolve("-30,150")["lat"], -30)

    def test_duration_and_edges(self):
        for minute in range(60):
            at = NOW.replace(minute=minute)
            rows = model(SITE, at, lambda _: meteo(at))["rows"]
            self.assertEqual(len(rows), 5 if minute % 15 else 4)
            self.assertEqual(parse(rows[-1]["end"]) - parse(rows[0]["start"]), HOUR)
            self.assertEqual(rows[0]["partial_bin"], bool(minute % 15))

    def test_reject_old_or_corrupt_forecasts(self):
        for mutation in ["old", "units", "nan", "location", "gap"]:
            m = meteo()
            if mutation == "old":
                m = meteo(NOW - HOUR)
            if mutation == "units":
                m["minutely_15_units"]["wind_gusts_10m"] = "mph"
            if mutation == "nan":
                m["minutely_15"]["temperature_2m"][1] = float("nan")
            if mutation == "location":
                m["longitude"] = -90
            if mutation == "gap":
                m["minutely_15"]["time"].pop(2)
            with self.assertRaises(ValueError, msg=mutation):
                model(SITE, NOW, lambda _: m)

    def test_alerts_expiry_and_freshness(self):
        raw = nws_alert()
        for k, v in [("expires", stamp(NOW)), ("status", "Exercise"), ("messageType", "Cancel")]:
            item = deepcopy(raw["features"][0])
            item["properties"][k] = v
            raw["features"].append(item)
        result = alerts("test", NOW, lambda _: raw)
        self.assertEqual(len(result["items"]), 1)
        raw["updated"] = stamp(NOW - HOUR)
        stale = alerts("test", NOW, lambda _: raw)
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(len(stale["items"]), 1)

    def test_warnings_survive_total_forecast_outage(self):
        def fetch(url):
            if "/alerts/" in url:
                return nws_alert()
            raise TimeoutError()

        data = forecast(location="40,-100", country="US", fetch=fetch, now=NOW)
        self.assertEqual(data["status"], "no_full_forecast")
        self.assertTrue("Tornado Warning" in render(data).splitlines()[1])
        self.assertEqual(data["feeds"]["storm"]["status"], "unavailable")
        self.assertEqual(
            data["feeds"]["alerts"]["items"][0]["details"]["tornadoDetection"], ["RADAR INDICATED"]
        )

    def test_outside_us_and_failure(self):
        def fetch(url):
            if "aviationweather.gov" in url:
                return []
            self.assertTrue(url.startswith(OM))
            doc = meteo()
            doc.update(latitude=-1.3, longitude=36.8, timezone="Africa/Nairobi")
            return doc

        report = forecast(location="-1.3,36.8", country="KE", fetch=fetch, now=NOW)
        self.assertEqual(report["status"], "limited")
        self.assertEqual(report["feeds"]["storm"]["status"], "unsupported")
        self.assertEqual(report["feeds"]["alerts"]["status"], "unsupported")
        self.assertIn("unsupported", render(report))
        self.assertIsNone(report["history"])
        self.assertFalse(report["persisted"])

    def test_stale_motion_and_empty_feed(self):
        now = storms(NOW)
        with self.assertRaises(ValueError):
            screen(storms(NOW - 11 * MIN), None, SITE, NOW)
        with self.assertRaises(ValueError):
            screen(storms(NOW + 4 * MIN), None, SITE, NOW)
        with self.assertRaises(ValueError):
            probsevere(SITE, NOW, lambda _: "no files")
        self.assertIsNone(
            screen(now, storms(NOW - MIN), SITE, NOW)["storms"][0]["experimental_motion"]
        )
        self.assertIsNone(
            screen(now, storms(NOW - 6 * MIN, sid="2"), SITE, NOW)["storms"][0]["change_points"]
        )
        now["features"] = []
        self.assertEqual(screen(now, None, SITE, NOW)["storms"], [])

    def test_geometry_track_and_probabilities(self):
        ring = [(-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1)]
        self.assertEqual(gap(ring), 0)
        self.assertEqual(gap(ring, 2, 0), 1)
        scans = {
            PS + "MRMS_PROBSEVERE_20250601_120700.json": storms(NOW, -100.7),
            PS + "MRMS_PROBSEVERE_20250601_120100.json": storms(NOW - 6 * MIN, -100.8, 25),
        }
        scans[PS] = "\n".join(scans)
        row = probsevere(SITE, NOW, scans.__getitem__)["storms"][0]
        self.assertEqual(row["change_points"]["hail"], 15)
        self.assertEqual(row["storm_probability_pct"]["tornado"], 3)
        self.assertAlmostEqual(row["experimental_motion"]["min_gap_km"], 0, places=1)
        self.assertGreater(row["experimental_motion"]["first_sample_within_20km_min"], 0)
        moving_away = screen(storms(NOW), storms(NOW - 6 * MIN, -100.1), SITE, NOW)["storms"][0]
        self.assertEqual(moving_away["experimental_motion"]["min_gap_km"], moving_away["scan_gap_km"])

    def test_malformed_object_does_not_invalidate_all(self):
        a = storms(NOW)
        a["features"].append(storms(NOW, hail=103)["features"][0])
        s = screen(a, None, SITE, NOW)
        self.assertEqual(s["status"], "partial")
        self.assertEqual(len(s["storms"]), 1)


if __name__ == "__main__":
    unittest.main()
