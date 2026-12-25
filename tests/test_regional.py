"""Verify Newell history, no look-ahead, and optional live integration offline."""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from nowcast60.common import MIN, PS, parse, point, resolve, stamp
from nowcast60.local_reports import recent
from nowcast60.regional import (
    compare,
    elevation,
    load,
    match_region,
    neighbors,
    summary,
)
from nowcast60.render import render
from nowcast60.service import forecast
from nowcast60.storms import probsevere, projected_gap, velocity
from tools.build_newell import evaluate, ground_check, outcomes, storm_day

REF = resolve("newell-sd")
NOW = parse("2026-08-20T20:00:00Z")


def scan(t, lon=-103.6):
    ring = [[lon, 44.7], [lon + 0.04, 44.7], [lon + 0.04, 44.74], [lon, 44.74], [lon, 44.7]]
    return {
        "product": "ProbSevere 3.0",
        "validTime": t.strftime("%Y%m%d_%H%M%S UTC"),
        "features": [
            {
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": {"ID": "10", "COMPREF": "56", "MESH": "0.3"},
                "models": {key: {"PROB": "17"} for key in ("probhail", "probwind", "probtor")},
            }
        ],
    }


def event(observed=-20, issued=-10):
    return dict(
        geometry={"coordinates": [-103.45, 44.72]},
        properties=dict(
            type="H",
            valid=stamp(NOW + observed * MIN),
            wfo="UNR",
            product_id=(NOW + issued * MIN).strftime("%Y%m%d%H%M-KUNR-NWUS53-LSRUNR"),
            qualifier="E",
            magf=1.75,
            unit="inch",
            remark="private text omitted",
        ),
    )


class Region(unittest.TestCase):
    def test_preset_explicit_and_bounded(self):
        self.assertEqual(REF["timezone"], "America/Denver")
        self.assertEqual(resolve("Newell-SD", "metric")["units"], "metric")
        with self.assertRaises(ValueError):
            resolve("newell-sd", country="CA")
        self.assertIsNone(match_region(point(42, -100)))
        place = point(44.6, -103.4)
        self.assertEqual(match_region(place), "newell-sd")
        info = summary("newell-sd", place, [dict(id="TEST", elevation_m=920)])
        self.assertGreater(info["reference_distance_km"], 10)
        self.assertEqual(info["station_minus_area_m"]["TEST"], 920 - info["area_elevation_m"])
        self.assertNotIn("training", info)
        self.assertNotIn("by_year", info["archive"])
        with self.assertRaises(ValueError):
            load("../../other")

    def test_grid_interpolation_and_bounds(self):
        grid = dict(west=0, north=2, step=1, meters=[[10, 20], [30, 40]])
        self.assertEqual(elevation(grid, 1, 1), 25)
        self.assertIsNone(elevation(grid, 1, -0.001))
        self.assertEqual(summary("newell-sd")["area_elevation_m"], 861)

    def test_archived_counts_and_holdout(self):
        pilot = load("newell-sd")
        archive = pilot["archive"]
        self.assertEqual(sum(r["reports"] for r in archive["by_year"].values()), 1569)
        self.assertEqual(archive["by_radius_km"]["80"], archive["all"])
        self.assertEqual(sum(r["reports"] for r in archive["by_month"].values()), 1569)
        test = json.loads(Path(__file__).with_name("newell-holdout.json").read_bytes())
        result = pilot["evaluation"]
        train = pilot["training"]
        self.assertTrue(all(r["day"] < result["first_test_day"] for r in train))
        self.assertTrue(all(r["day"] >= result["first_test_day"] for r in test))
        for row in train + test:
            self.assertEqual(storm_day(parse(row["at"])), row["day"])
            self.assertNotEqual(row["day"], result["excluded_day"])
        scores = evaluate(train, test)
        for k, v in scores.items():
            self.assertEqual(result[k], v)
        self.assertEqual(
            scores["summary"]["mae_dbz"], dict(persistence=4.333, analogs=4.725, terrain_analogs=4.525)
        )
        self.assertEqual(scores["summary"]["test_tracks"], 24)
        self.assertEqual(result["ground_report_proximity"]["all"]["within_20km_projected"], 44)
        self.assertEqual(storm_day(parse("2026-08-12T00:33Z")), "20260811")

    def test_analogs_use_distinct_days(self):
        row = {"day": "20260701", "x": [0] * 6, "change_dbz": 4}
        with self.assertRaises(ValueError):
            neighbors([row] * 10, [0] * 6)
        result = neighbors([row] * 4 + [dict(row, day=str(i)) for i in range(5)], [0] * 6)
        self.assertEqual(len(set(result["days"])), 5)
        self.assertEqual(result["mean_change_dbz"], 4)

    def test_reports_require_both_times_and_matching_units(self):
        invalid = event()
        invalid["properties"]["unit"] = "mm"
        revised = event(issued=-5)
        revised["properties"].update(qualifier="M", magf=2)
        remote = event()
        remote["geometry"]["coordinates"] = [-102, 46]
        items = [invalid, event(), revised, remote, event(-92, -40), event(-4, 3), event(-1, -8)]

        def fetch(url):
            self.assertTrue(url.endswith("wfos=UNR&sts=202608201830&ets=202608202000"))
            return dict(type="FeatureCollection", features=items)

        d = recent("newell-sd", REF, NOW, fetch)
        self.assertEqual(d["status"], "partial")
        self.assertEqual(len(d["items"]), 1)
        self.assertNotIn("private text", json.dumps(d))
        self.assertEqual(d["items"][0]["hail_in"], 2)
        self.assertEqual(d["items"][0]["method"], "measured")

    def test_paths_are_site_specific_and_preserve_warning_guidance(self):
        files = {
            PS + "MRMS_PROBSEVERE_" + (NOW - m * MIN).strftime("%Y%m%d_%H%M%S") + ".json": scan(
                NOW - m * MIN, -103.6 - m / 120
            )
            for m in (0, 6, 12)
        }
        files[PS] = "\n".join(files)
        row = probsevere(REF, NOW, files.__getitem__)["storms"][0]
        path = row["regional_track"]["edge_projection"]
        self.assertEqual([i["lead_min"] for i in path], [0, 15, 30, 45, 60])
        self.assertLess(path[1]["edge_gap_km"], path[0]["edge_gap_km"])
        self.assertEqual(row["storm_probability_pct"]["hail"], 17)
        other = probsevere(point(44.7, -103.58), NOW, files.__getitem__)["storms"][0]
        self.assertNotEqual(path, other["regional_track"]["edge_projection"])
        self.assertEqual(row["terrain_trial"]["status"], "historical_examples")
        broken = deepcopy(files)
        del broken[next(k for k in files if k.endswith("194800.json"))]
        partial = probsevere(REF, NOW, broken.__getitem__)
        self.assertEqual(partial["regional_comparison_status"], "unavailable")
        self.assertEqual(partial["storms"][0]["storm_probability_pct"], row["storm_probability_pct"])

    def test_abstains_before_training_or_with_duplicate_id(self):
        for t in (NOW.replace(year=2025), NOW.replace(month=12)):
            row = dict(id="10")
            compare("newell-sd", [row], scan(t), scan(t - 12 * MIN), REF, t)
            self.assertNotIn("analogs", row["terrain_trial"])
        doc = scan(NOW)
        doc["features"] *= 2
        row = dict(id="10")
        compare("newell-sd", [row], doc, scan(NOW - 12 * MIN), REF, NOW)
        self.assertNotIn("regional_track", row)

    def test_outages_do_not_hide_official_alerts(self):
        def fetch(url):
            if "/alerts/" in url:
                return {
                    "type": "FeatureCollection",
                    "updated": stamp(NOW),
                    "features": [
                        {
                            "properties": dict(
                                event="Tornado Warning",
                                status="Actual",
                                effective=stamp(NOW),
                                expires=stamp(NOW + 20 * MIN),
                            )
                        }
                    ],
                }
            raise TimeoutError()

        with patch("nowcast60.regional.load", side_effect=OSError):
            report = forecast(location="newell-sd", fetch=fetch, now=NOW)
        self.assertEqual(report["region"]["status"], "unavailable")
        self.assertEqual(report["feeds"]["local_reports"]["status"], "unavailable")
        self.assertIn("Tornado Warning", render(report).splitlines()[1])

    def test_ground_check_and_censored_trajectory(self):
        def frame(i):
            t = NOW + (i - 1) * 12 * MIN
            return t, t + MIN, {"10": scan(t, -104.1 + 0.14 * i)["features"][0]}

        report = dict(REF, kind="G", magnitude=58, time=NOW + 48 * MIN)
        with patch("tools.build_newell.read_frame", side_effect=lambda _, i: frame(i)):
            d = ground_check(None, {"20260820": [0, 1]}, [report])["all"]
            self.assertEqual(d["within_20km_stationary"], 0)
            self.assertEqual(d["within_20km_projected"], 1)
        frames = [frame(i) for i in range(5)]
        frames[3][-1].clear()
        from collections import Counter

        stats = Counter()
        with patch("tools.build_newell.read_frame", side_effect=lambda _, i: frames[i]):
            rows = list(outcomes(None, "20260820", range(5), load("newell-sd")["terrain"], stats))
        self.assertEqual(rows, [])
        self.assertEqual(stats["missing_id"], 1)

    def test_velocity_bound_and_zero_inside(self):
        poly = [(-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1)]
        self.assertEqual(projected_gap(poly, (0, 0), 120), 0)
        with self.assertRaises(ValueError):
            velocity(poly, [(x + 100, y) for x, y in poly], 720)
