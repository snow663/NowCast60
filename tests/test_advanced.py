"""Point prediction, feature provenance, time ordering and optional integrations."""

import importlib.util
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

from nowcast60.common import MIN, parse, point, stamp
from nowcast60.radar import R, analyze, decode
from nowcast60.storms import evidence
from nowcast60.surface import blend, match, observations
from nowcast60.verify import remember, skill

T = parse("2026-01-12T12:10:00Z")


class Surface(unittest.TestCase):
    def test_report_filters_units_flow_and_change(self):
        base = dict(icaoId="KTST", lat=40, lon=-100.3, temp=8, wdir=270, wspd=10, wgst=25, altim=1008)

        def reading(minutes, **kw):
            return dict(base, obsTime=(T - minutes * MIN).timestamp(), **kw)

        rows = [
            reading(5),
            reading(25),
            reading(-20),
            reading(110),
            dict(reading(0), icaoId="KFAR", lat=45),
            dict(reading(0), icaoId="KOUT", wdir=90),
            dict(reading(0), icaoId="KVRB", wdir="VRB"),
        ]
        rows[1]["temp"] = 2
        result = observations(point(40, -100), T, lambda _: rows)
        stations = {s["id"]: s for s in result["stations"]}
        self.assertEqual(set(stations), {"KTST", "KOUT", "KVRB"})
        self.assertAlmostEqual(stations["KTST"]["gust_mps"], 12.86, places=2)
        self.assertEqual(stations["KTST"]["change"]["temp_c"], 6)
        self.assertEqual(stations["KOUT"]["flow_alignment"], -1)
        self.assertEqual(stations["KTST"]["flow_alignment"], 1)
        self.assertNotIn("flow_alignment", stations["KVRB"])

    def test_match_site_and_time(self):
        doc = dict(
            latitude=40,
            longitude=-100,
            minutely_15_units=dict(time="unixtime", temperature_2m="°C", wind_speed_10m="m/s"),
            minutely_15={
                "time": [(T - 5 * MIN).timestamp(), (T + 10 * MIN).timestamp()],
                "temperature_2m": [5, 8],
                "wind_speed_10m": [1, 4],
            },
        )
        obs = dict(lat=40, lon=-100, temp_c=8, wind_mps=1, observed_at=stamp(T))
        self.assertEqual(match(doc, obs), dict(temp_c=2, wind_mps=-1))
        self.assertEqual(match(doc, dict(obs, lat=22)), {})
        self.assertEqual(match(doc, dict(obs, observed_at=stamp(T - 60 * MIN))), {})

    def test_abstention_and_decay(self):
        def trial(errors):
            data = [
                dict(station="X" + str(i), weight=1, residual={"temp_c": x})
                for i, x in enumerate(errors)
            ]
            rows = [dict(temp_c=4, gust_mps=32, sample_end=stamp(T + k * MIN)) for k in [5, 50, 65]]
            blend(
                dict(
                    window_start=stamp(T),
                    feeds={"station_comparison": {"matches": data}, "model": {"rows": rows}},
                )
            )
            return rows

        self.assertNotIn("trial_temp_c", trial([3])[0])
        self.assertNotIn("trial_temp_c", trial([-4, 6])[0])
        data = trial([3, 4])
        self.assertGreater(data[0]["trial_temp_c"], data[1]["trial_temp_c"])
        self.assertNotIn("trial_temp_c", data[2])
        self.assertEqual(data[0]["gust_mps"], 32)
        self.assertEqual(data[0]["temp_c"], 4)

    def test_quality_by_lead_uses_only_completed_pairs(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE observations(at TEXT PRIMARY KEY,record TEXT)")
        at = stamp(T + 30 * MIN)
        db.execute("INSERT INTO observations VALUES (?,?)", (at, json.dumps({"temp_c": 10})))
        row = dict(sample_end=at, temp_c=12, trial_temp_c=10.5)
        for lead in (30, 25, 8, -1):
            remember(
                db, {"issued_at": stamp(T + (30 - lead) * MIN), "feeds": {"model": {"rows": [row]}}}
            )
        self.assertFalse(skill(db, T))
        scores = skill(db, T + 31 * MIN)
        self.assertEqual([r["lead_min_inclusive"] for r in scores], [15, 30])
        self.assertTrue(all(r["pairs"] == 1 and r["error_reduction"] == 1.5 for r in scores))

    def test_hazard_features_keep_missing_unknown(self):
        data = evidence(
            {"properties": {"MESH": "1.23", "COMPREF": "59.5", "AccumFCD": "74", "ICP": "-999"}}
        )
        self.assertEqual(data["glm_flashes_5min"], 74)
        self.assertEqual(data["estimated_max_hail_in"], 1.23)
        self.assertNotIn("satellite_intense_convection_pct", data)


@unittest.skipUnless(
    importlib.util.find_spec("numpy") and importlib.util.find_spec("PIL"), "radar extra"
)
class Radar(unittest.TestCase):
    def test_translation_and_missing_coverage(self):
        import numpy as np

        frames = []
        y, x = np.ogrid[-R : R + 1, -R : R + 1]
        for i in (12, 6, 0):
            z = np.where((x + i + 30) ** 2 + y * y <= 100, 55.0, -99.0)
            frames.append((T - i * MIN, z))
        result = analyze(frames, T)
        self.assertEqual(result["projection"], "two_motion_estimates")
        for v in result["tracks"]:
            self.assertAlmostEqual(v["east_kmh"], 60)
            self.assertEqual(v["first_echo_min_by_dbz"]["50"], 17)
        with self.assertRaises(ValueError):
            analyze(frames, T + 13 * MIN)
        frames[-1][1][R, R] = np.nan
        with self.assertRaises(ValueError):
            analyze(frames, T)

    def test_quiet_and_corrupt(self):
        import numpy as np

        z = np.full((2 * R + 1, 2 * R + 1), -99.0)
        self.assertFalse(analyze([(T - t * MIN, z) for t in (12, 6, 0)], T)["tracks"])
        with self.assertRaises((ValueError, OSError)):
            decode(b"bad header", T, point(40, -100))


@unittest.skipUnless(
    importlib.util.find_spec("fastapi") and importlib.util.find_spec("httpx"), "API extra"
)
class Api(unittest.TestCase):
    def test_missing_key_rejected_no_private_site_access(self):
        import secrets

        from fastapi.testclient import TestClient

        from nowcast60.api import create_app

        with patch.dict(os.environ, NOWCAST60_API_KEY=""):
            with self.assertRaises(RuntimeError):
                create_app()
        token = secrets.token_urlsafe(32)
        with patch.dict(os.environ, NOWCAST60_API_KEY=token), patch("nowcast60.api.forecast") as f:
            f.return_value = {"status": "limited"}
            client = TestClient(create_app())
            data = {"latitude": 40, "longitude": -100}
            headers = {"Authorization": "Bearer " + token}
            self.assertEqual(client.post("/v1/forecast", json=data).status_code, 401)
            self.assertEqual(
                client.post("/v1/forecast", json=dict(data, site="home"), headers=headers).status_code,
                422,
            )
            f.assert_not_called()
            out = client.post("/v1/forecast", json=data, headers=headers)
            self.assertEqual(out.json(), {"status": "limited"})
            self.assertEqual(out.headers["Cache-Control"], "no-store")
            self.assertNotIn(token, out.text)
