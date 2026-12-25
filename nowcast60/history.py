"""Private, site-specific observation and forecast records. No remote writes."""

import csv
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from statistics import mean, median

from .common import HOUR, MIN, MPH, clock, number, parse, stamp
from .verify import remember, skill

RANGES = {
    "temp_c": (-110, 65),
    "wind_mps": (0, 160),
    "gust_mps": (0, 180),
    "wind_deg": (0, 360),
    "pressure_hpa": (250, 1100),
    "humidity_pct": (0, 100),
    "precip_mm": (0, 1000),
    "hail_mm": (0, 300),
}
COLUMNS = ["observed_at", *RANGES, "tornado"]
CONVERT = {
    "temp_f": ("temp_c", lambda x: (x - 32) / 1.8),
    "wind_mph": ("wind_mps", lambda x: x / MPH),
    "gust_mph": ("gust_mps", lambda x: x / MPH),
    "hail_in": ("hail_mm", lambda x: x * 25.4),
    "precip_in": ("precip_mm", lambda x: x * 25.4),
}
SCHEMA = """
CREATE TABLE site (profile TEXT NOT NULL);
CREATE TABLE observations (at TEXT PRIMARY KEY, record TEXT NOT NULL);
CREATE TABLE forecasts (id INTEGER PRIMARY KEY, issued TEXT, report TEXT NOT NULL);
CREATE TABLE targets (at TEXT PRIMARY KEY, issued TEXT, temp_c REAL, gust_mps REAL);
"""


def home():
    return Path(os.environ.get("NOWCAST60_HOME", Path.home() / ".nowcast60")).expanduser()


def path_for(alias):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", alias):
        raise ValueError("Site ID must be lowercase letters, numbers, underscore or hyphen")
    return home() / (alias + ".sqlite3")


def init(alias, site):
    path = path_for(alias)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=False)
    with database(alias) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO site VALUES (?)", (json.dumps(site),))
    return {"site": alias, "location": site}


@contextmanager
def database(alias):
    path = path_for(alias)
    if not path.is_file() or path.is_symlink():
        raise ValueError("Unknown site. Initialize it first or use now with coordinates.")
    db = sqlite3.connect(path, timeout=10)
    db.execute("PRAGMA trusted_schema=OFF")
    try:
        with db:
            yield db
    finally:
        db.close()


def profile(db):
    return json.loads(db.execute("SELECT profile FROM site").fetchone()[0])


def observation(row, now, public=False):
    if not isinstance(row, dict) or set(row) - set(COLUMNS) - (set() if public else set(CONVERT)):
        raise ValueError("Unexpected observation column")
    dt = parse(row.get("observed_at"))
    if dt > now or dt.microsecond:
        raise ValueError("Use a past timestamp in whole seconds")
    clean = {"observed_at": stamp(dt)}
    for k, v in row.items():
        if k == "observed_at" or v is None or v == "":
            continue
        if k == "tornado":
            if v not in ("not_seen", "reported", "confirmed"):
                raise ValueError("Use not_seen, reported, confirmed or leave tornado empty")
            clean[k] = v
            continue
        if k in CONVERT:
            k, convert = CONVERT[k]
            v = convert(number(v, -10000, 10000))
        if k in clean:
            raise ValueError("Two units for one measurement")
        clean[k] = round(number(v, *RANGES[k]), 4)
    if len(clean) < 2:
        raise ValueError("Observation needs at least one measured value or report")
    return clean


def csv_rows(stream):
    reader = csv.DictReader(stream)
    names = reader.fieldnames or []
    if len(set(names)) != len(names) or "observed_at" not in names:
        raise ValueError("Missing observed_at or duplicate column")
    for row in reader:
        if None in row or None in row.values():
            raise ValueError("Wrong number of CSV fields")
        yield row


def add(alias, rows, now=None):
    now = now or clock()
    inserted, duplicates = 0, 0
    with database(alias) as db:
        db.execute("BEGIN IMMEDIATE")
        for i, row in enumerate(rows, start=1):
            try:
                clean = observation(row, now)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid observation {i}. {exc}") from exc
            when = clean["observed_at"]
            prior = db.execute("SELECT record FROM observations WHERE at=?", (when,)).fetchone()
            if prior:
                if json.loads(prior[0]) != clean:
                    raise ValueError(f"Conflicting observation at {when}. Import rolled back.")
                duplicates += 1
                continue
            db.execute("INSERT INTO observations VALUES (?,?)", (when, json.dumps(clean)))
            inserted += 1
        if not inserted + duplicates:
            raise ValueError("No records supplied")
    return dict(site=alias, inserted=inserted, duplicates=duplicates)


def save(db, report):
    """Keep every issue. Score the first forecast made before each full source bin."""
    remember(db, report)
    issued = report["issued_at"]
    db.execute(
        "INSERT INTO forecasts(issued,report) VALUES (?,?)",
        (issued, json.dumps(report, allow_nan=False)),
    )
    for row in report["feeds"]["model"].get("rows", []):
        at = parse(row["sample_end"])
        if parse(issued) + 15 * MIN <= at <= parse(issued) + HOUR:
            db.execute(
                "INSERT OR IGNORE INTO targets VALUES (?,?,?,?)",
                (stamp(at), issued, row["temp_c"], row["gust_mps"]),
            )


def correction(pairs, cap, floor=None):
    """Assess a bounded median residual on newer, unseen UTC days."""
    dates = sorted({d for d, _ in pairs})
    result = dict(pairs=len(pairs), days=len(dates), offset=0, state="collecting")
    if len(dates) < 8:
        return result
    split = dates[-max(3, len(dates) // 3)]
    train = [v for d, v in pairs if d < split]
    test = [v for d, v in pairs if d >= split]
    if len(train) < 20 or len(test) < 12:
        return result
    bias = round(max(-cap if floor is None else floor, min(cap, median(train))), 2)
    original = mean(abs(v) for v in test)
    corrected = mean(abs(v - bias) for v in test)
    apply = original - corrected >= 0.1 and corrected <= 0.95 * original
    return dict(
        result,
        state="validated" if apply else "raw_preferred",
        offset=bias if apply else 0,
        candidate=bias,
        train=len(train),
        holdout=len(test),
        holdout_start=split,
        raw_mae=round(original, 3),
        candidate_mae=round(corrected, 3),
    )


def history(db, now):
    end = stamp(now)
    rows = db.execute(
        "SELECT record FROM observations WHERE at<=? ORDER BY at DESC LIMIT 1", (end,)
    ).fetchone()
    recent, latest = None, None
    if rows:
        last = json.loads(rows[0])
        latest = last["observed_at"]
        if now - parse(latest) <= 30 * MIN:
            recent = last
    matches = db.execute(
        """
        SELECT t.at, t.temp_c, t.gust_mps, o.record
        FROM targets t JOIN observations o ON o.at=t.at
        WHERE t.at BETWEEN ? AND ? ORDER BY t.at
        """,
        (stamp(now - 90 * 24 * HOUR), end),
    )
    temps, gusts = [], []
    for at, temp, gust, raw in matches:
        v = json.loads(raw)
        if "temp_c" in v and temp is not None:
            temps.append((at[:10], v["temp_c"] - temp))
        if "gust_mps" in v and gust is not None:
            gusts.append((at[:10], v["gust_mps"] - gust))
    counts = db.execute(
        """SELECT count(*),
        count(json_extract(record,'$.hail_mm')),
        sum(CASE WHEN json_extract(record,'$.hail_mm')>=25.4 THEN 1 ELSE 0 END),
        sum(CASE WHEN json_extract(record,'$.gust_mps')>=25.7222 THEN 1 ELSE 0 END),
        sum(CASE WHEN json_extract(record,'$.tornado') IN ('reported','confirmed') THEN 1 ELSE 0 END)
        FROM observations WHERE at<=?""",
        (end,),
    ).fetchone()
    return dict(
        observations=counts[0],
        latest_at=latest,
        recent=recent,
        saved_forecasts=db.execute("SELECT count(*) FROM forecasts").fetchone()[0],
        reports=dict(
            hail_measurements=counts[1],
            hail_ge_1in=counts[2] or 0,
            gust_ge_50kt=counts[3] or 0,
            tornado_reports=counts[4] or 0,
        ),
        temp_c=correction(temps, 3),
        gust_mps=correction(gusts, 5, floor=0),
        similar_hours=similar_hours(db, recent),
        skill_by_lead=skill(db, now),
    )


def adjust(history, bins):
    """Preserve provider values. A local gust estimate never reduces the displayed hazard."""
    for row in bins:
        for k in ["temp_c", "gust_mps"]:
            if row[k] is None or history[k]["state"] != "validated":
                continue
            adjusted = row[k] + history[k]["offset"]
            if k == "gust_mps":
                adjusted = max(row[k], adjusted)
            row["local_" + k] = round(adjusted, 2)


def similar_hours(db, current):
    """Past local examples only. Require separate days and complete hourly gust coverage."""
    keys = ("temp_c", "wind_mps", "wind_deg", "pressure_hpa")
    if not current or not all(k in current for k in keys):
        return []
    t = parse(current["observed_at"])
    candidates = {}
    # Use time of day at a fixed longitude, unaffected by DST.
    for at, raw in db.execute(
        "SELECT at,record FROM observations WHERE at BETWEEN ? AND ?",
        (stamp(t - 730 * 24 * HOUR), stamp(t - 24 * HOUR)),
    ):
        when = parse(at)
        delta = abs(when.hour * 60 + when.minute - t.hour * 60 - t.minute)
        if min(delta, 1440 - delta) > 120:
            continue
        row = json.loads(raw)
        if not all(k in row for k in keys):
            continue
        diff = [abs(row[k] - current[k]) for k in keys]
        diff[2] = min(diff[2], 360 - diff[2])
        scaled = [d / limit for d, limit in zip(diff, (3, 3, 45, 5))]
        if max(scaled) > 1:
            continue
        rank = sum(v * v for v in scaled)
        if at[:10] in candidates and rank >= candidates[at[:10]][0]:
            continue
        values = []
        for n in (15, 30, 45, 60):
            record = db.execute(
                "SELECT record FROM observations WHERE at=?", (stamp(when + n * MIN),)
            ).fetchone()
            if record and "gust_mps" in (a := json.loads(record[0])):
                values.append(a["gust_mps"])
        if len(values) == 4:
            candidates[at[:10]] = (rank, at, max(values))
    if len(candidates) < 3:
        return []
    return [
        dict(past_at=at, next_hour_observed_peak_mps=peak)
        for _, at, peak in sorted(candidates.values())[:5]
    ]
