import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nowcast60 import community
from nowcast60.common import HOUR, MIN, parse, point, stamp
from nowcast60.history import (
    add,
    adjust,
    correction,
    csv_rows,
    database,
    history,
    init,
    observation,
    path_for,
    save,
)

NOW = parse("2025-06-10T12:00:00Z")
SITE = point(40.01234, -100.01234, country="US", label="My private site")


def record(t, **values):
    return dict(observed_at=stamp(t), **values)


def snapshot(t, temp=12, gust=10):
    return {
        "issued_at": stamp(t),
        "feeds": {
            "model": {
                "rows": [
                    dict(sample_end=stamp(t + n * MIN), temp_c=temp, gust_mps=gust)
                    for n in (10, 15, 30, 45, 60, 75)
                ]
            }
        },
    }


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, NOWCAST60_HOME=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(tmp.name) / "community"
        self.root.mkdir()
        (self.root / "README.md").touch()
        init("home", SITE)

    def test_separate_sites_and_no_overwrite(self):
        init("farm", SITE)
        with self.assertRaises(FileExistsError):
            init("home", SITE)
        for bad in ["../other", ".", "", "foo/bar"]:
            with self.assertRaises(ValueError):
                path_for(bad)
        add("home", [record(NOW, temp_c=10)], NOW)
        with database("farm") as db:
            self.assertEqual(history(db, NOW)["observations"], 0)

    def test_import_and_conflicts(self):
        doc = "observed_at,temp_f,hail_in,gust_mph\n2025-06-10T06:00:00-06:00,50,1,60\n"
        self.assertEqual(add("home", csv_rows(io.StringIO(doc)), NOW)["inserted"], 1)
        self.assertEqual(add("home", csv_rows(io.StringIO(doc)), NOW)["duplicates"], 1)
        with self.assertRaises(ValueError):
            add("home", [record(NOW - MIN, temp_c=10), record(NOW, temp_c=90)], NOW)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            add("home", [record(NOW, temp_c=11)], NOW)
        with database("home") as db:
            result = history(db, NOW)
            self.assertEqual(result["observations"], 1)
            self.assertEqual(result["recent"]["temp_c"], 10)
            self.assertEqual(result["reports"]["hail_ge_1in"], 1)
            self.assertEqual(result["reports"]["gust_ge_50kt"], 1)
            self.assertIsNone(history(db, NOW + 31 * MIN)["recent"])
            self.assertEqual(history(db, NOW - MIN)["observations"], 0)

    def test_observation_validation(self):
        for row in [
            record(NOW),
            record(NOW, temp_c=float("nan")),
            record(NOW, temp_c=1, temp_f=50),
            record(NOW, temperature=1),
            record(NOW + MIN, temp_c=1),
            record(NOW, tornado="model"),
            record(NOW, gust_mps=-1),
            dict(observed_at="2025-01-01T12:00", temp_c=1),
        ]:
            with self.assertRaises(ValueError):
                observation(row, NOW)

    def test_first_issue_only_and_no_partial_targets(self):
        with database("home") as db:
            save(db, snapshot(NOW))
            save(db, snapshot(NOW, 50))
            self.assertEqual(
                db.execute("SELECT count(*),max(temp_c) FROM targets").fetchone(), (4, 12)
            )
        add("home", [record(NOW + 15 * MIN, temp_c=11)], NOW + HOUR)
        with database("home") as db:
            self.assertEqual(history(db, NOW)["temp_c"]["pairs"], 0)
            s = history(db, NOW + HOUR)
            self.assertEqual(s["saved_forecasts"], 2)
            self.assertEqual(s["temp_c"]["pairs"], 1)
            self.assertEqual(s["temp_c"]["state"], "collecting")

    def test_validated_offset_and_guardrails(self):
        observations = []
        with database("home") as db:
            for day in range(1, 9):
                t = NOW - day * 24 * HOUR
                save(db, snapshot(t))
                observations.extend(
                    record(t + n * MIN, temp_c=14, gust_mps=12) for n in (15, 30, 45, 60)
                )
        add("home", observations, NOW)
        with database("home") as db:
            result = history(db, NOW)
        self.assertEqual(result["temp_c"]["offset"], 2)
        self.assertEqual(result["gust_mps"]["holdout"], 12)
        bins = [dict(temp_c=20, gust_mps=8)]
        adjust(result, bins)
        self.assertEqual(bins[0]["local_gust_mps"], 10)
        self.assertEqual(bins[0]["temp_c"], 20)
        bad = [(str(d), 2 if d < 5 else -1) for d in range(8) for _ in range(4)]
        self.assertEqual(correction(bad, 3)["state"], "raw_preferred")
        self.assertEqual(correction([(str(d), -2) for d, _ in bad], 5, floor=0)["offset"], 0)
        self.assertEqual(correction([("one day", 1)] * 200, 3)["state"], "collecting")

    def test_past_examples_require_complete_windows(self):
        start = dict(temp_c=22, wind_mps=3, wind_deg=355, pressure_hpa=970)
        rows = [record(NOW, **dict(start, wind_deg=2))]
        for n in [1, 2, 3, 4]:
            t = NOW - 24 * n * HOUR
            rows.append(record(t, **start))
            for m in [15, 30, 45, 60]:
                if n != 4 or m != 30:
                    rows.append(record(t + m * MIN, gust_mps=8))
        add("home", rows, NOW)
        with database("home") as db:
            self.assertEqual(len(history(db, NOW)["similar_hours"]), 3)

    def prepare(self, write=False):
        return community.prepare(
            "home", "US/test-station", "2025-06", 40.01, -100.01, "manual", write=write, root=self.root
        )

    def test_preview_then_publish_and_context(self):
        add("home", [record(NOW, hail_mm=30)], NOW)
        preview = self.prepare()
        for name in preview["paths"]:
            self.assertFalse(Path(name).exists())
        meta, csvpath = map(Path, self.prepare(True)["paths"])
        public = meta.read_text() + csvpath.read_text()
        for secret in ["home", "private", "40.01234", "My private site"]:
            self.assertNotIn(secret, public)
        self.assertEqual(community.validate(self.root, NOW)["observations"], 1)
        self.assertEqual(self.prepare(True)["added"], 0)
        month = community.station_history("US/test-station", self.root, NOW)["months"][0]
        self.assertEqual(month["largest_hail_mm"], 30)
        self.assertIsNone(month["peak_gust_mps"])
        rec = community.nearby(SITE, NOW, self.root)["stations"][0]
        self.assertEqual(rec["recent"]["hail_mm"], 30)
        self.assertIsNone(community.nearby(SITE, NOW + HOUR, self.root)["stations"][0]["recent"])
        self.assertFalse(community.nearby(point(60, -90), NOW, self.root)["stations"])

    def test_public_invalid_data(self):
        add("home", [record(NOW, temp_c=12)], NOW)
        meta, csvpath = map(Path, self.prepare(True)["paths"])
        content = csvpath.read_text()
        for bad in [
            content.replace("12.0", "=1+1"),
            content + content.splitlines()[1] + "\n",
            content.replace("2025-06", "2025-05"),
            content.replace("temp_c", "email"),
        ]:
            csvpath.write_text(bad)
            with self.assertRaises(ValueError):
                community.validate(self.root, NOW)
        csvpath.write_text(content)
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), address="bad")))
        with self.assertRaises(ValueError):
            community.validate(self.root, NOW)
        with self.assertRaises(ValueError):
            community.meta("US/../../target", 40, -100, "manual")


if __name__ == "__main__":
    unittest.main()
