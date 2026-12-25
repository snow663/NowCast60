"""Rebuild the public Newell study. The network is opt-in and the cache stays outside Git."""

import argparse
import hashlib
import json
import math
import re
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import fmean

from nowcast60.common import MIN, MRMS, PRESETS, distance, parse, stamp
from nowcast60.regional import (
    RADIUS_KM,
    center_km,
    features_by_id,
    motion,
    neighbors,
    predictors,
)
from nowcast60.storms import (
    FMT,
    evidence,
    gap,
    polygon,
    projected_gap,
    scan_time,
    velocity,
)

REF = PRESETS["newell-sd"]
ROOT = Path(__file__).resolve().parents[1]
YEARS = range(2021, 2027)
LSR = "https://mesonet.agron.iastate.edu/geojson/lsr.php?wfos=UNR&sts={0}04010000&ets={0}11010000"
DEM = (
    "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/"
    "exportImage?bbox=-105.0,43.4,-101.8,46&bboxSR=4326&imageSR=4326&size=321,261&format=tiff&pixelType=F32&f=image"
)
SPLIT = "20260801"
DEV_DAY = "20260811"  # already used in tools.replay_newell


def obtain(cache, urls, download):
    def one(item):
        name, url = item
        path = cache / name
        if path.exists():
            return
        if not download:
            raise ValueError(
                "Missing cached input " + name + ". Use --download to populate the cache."
            )
        request = urllib.request.Request(
            url, headers={"User-Agent": "NowCast60/0.3 (https://github.com/snow663/NowCast60)"}
        )
        with urllib.request.urlopen(request, timeout=45) as response:
            data = response.read(30_000_001)
        if not 0 < len(data) <= 30_000_000:
            raise ValueError("Unexpected download size")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, urls.items()))


def terrain(path):
    from PIL import Image

    with Image.open(path) as image:
        if image.mode != "F" or image.size != (321, 261):
            raise ValueError("Expected a 321×261 floating-point elevation grid")
        west, north = image.tag_v2[33922][3:5]
        dx, dy = image.tag_v2[33550][:2]
        if not (
            math.isclose(dx, dy)
            and math.isclose(west, -105)
            and abs(north - 46) < 0.01
            and abs(dx - 0.01) < 0.0001
        ):
            raise ValueError("Check 3DEP georeferencing")
        grid = []
        for y in range(0, 260, 4):
            row = []
            for x in range(0, 320, 4):
                values = [image.getpixel((x + i, y + j)) for i in range(4) for j in range(4)]
                if not all(200 < v < 3000 for v in values):
                    raise ValueError("Missing or invalid 3DEP elevation")
                row.append(round(fmean(values)))
            grid.append(row)
        return dict(west=west, north=north, step=4 * dx, meters=grid)


def storm_day(t):
    return (t - timedelta(hours=12)).strftime("%Y%m%d")


def reports(cache):
    records = {}
    for year in YEARS:
        doc = json.loads((cache / f"lsr{year}").read_bytes())
        for f in doc["features"]:
            p = f["properties"]
            kind = p["type"]
            if kind not in ("G", "H", "D", "T"):
                continue
            lon, lat = f["geometry"]["coordinates"]
            d = distance(REF["lat"], REF["lon"], lat, lon)
            t = parse(p["valid"])
            if d > RADIUS_KM or t.year != year or not 4 <= t.month <= 10:
                continue
            if kind in ("G", "H") and str(p["unit"]).lower() != ("mph" if kind == "G" else "inch"):
                raise ValueError("Check LSR units")
            key = t, kind, lat, lon
            mag = p["magf"] or 0
            if key not in records or mag > records[key]["magnitude"]:
                records[key] = dict(time=t, kind=kind, magnitude=mag, km=d, lat=lat, lon=lon)
    return sorted(records.values(), key=lambda r: r["time"])


def strong(r):
    return r["kind"] in ("D", "T") or r["magnitude"] >= (58 if r["kind"] == "G" else 1)


def counts(rows):
    return dict(
        reports=len(rows),
        storm_days=len({storm_day(r["time"]) for r in rows}),
        hail=sum(r["kind"] == "H" for r in rows),
        hail_ge_1in=sum(r["kind"] == "H" and strong(r) for r in rows),
        thunderstorm_gust=sum(r["kind"] == "G" for r in rows),
        gust_ge_58mph=sum(r["kind"] == "G" and strong(r) for r in rows),
        wind_damage=sum(r["kind"] == "D" for r in rows),
        tornado=sum(r["kind"] == "T" for r in rows),
    )


def archive(rows):
    return dict(
        all=counts(rows),
        by_year={str(y): counts([r for r in rows if r["time"].year == y]) for y in YEARS},
        by_month={str(m): counts([r for r in rows if r["time"].month == m]) for m in range(4, 11)},
        by_radius_km={str(d): counts([r for r in rows if r["km"] <= d]) for d in (20, 45, RADIUS_KM)},
    )


def windows(rows):
    anchors = {}
    for r in rows:
        t = r["time"]
        if t.year == 2026 and strong(r):
            anchors.setdefault(storm_day(t), t)
    events = len(anchors)
    for week in range(18):
        t = datetime(2026, 6, 1, tzinfo=UTC) + timedelta(weeks=week)
        anchors.setdefault(storm_day(t), t)
    times = {k: [t + i * MIN for i in range(-36, 37, 12)] for k, t in sorted(anchors.items())}
    return times, events


def scans(cache, times, download):
    dates = sorted({t.strftime("%Y%m%d") for targets in times.values() for t in targets})
    urls = {f"index/{d}": MRMS + f"?list-type=2&prefix=ProbSevere/{d}/" for d in dates}
    obtain(cache, urls, download)
    index = {}
    for name in urls:
        xml = (cache / name).read_text()
        if "<IsTruncated>false" not in xml:
            raise ValueError("Incomplete archive inventory")
        for key, tag, changed in re.findall(
            r"<Key>(ProbSevere/\d{8}/MRMS_PROBSEVERE_(\d{8}_\d{6})\.json)</Key><LastModified>([^<]+)",
            xml,
        ):
            index[datetime.strptime(tag, FMT).replace(tzinfo=UTC)] = (MRMS + key, parse(changed))
    required, frames = {}, {}
    for day, targets in times.items():
        frames[day] = []
        for target in targets:
            at = min(index, key=lambda t: abs(t - target))
            if abs(at - target) >= timedelta(seconds=100):
                raise ValueError("No scan near " + stamp(target))
            name = "scans/" + at.strftime(FMT)
            url, published = index[at]
            frames[day].append((at, name, published))
            required[name] = url
    obtain(cache, required, download)
    return frames, required


def read_frame(cache, entry):
    t, name, published = entry
    doc = json.loads((cache / name).read_bytes())
    if scan_time(doc) != t:
        raise ValueError("Wrong archive timestamp")
    produced = datetime.strptime(doc["productionTime"], FMT + " UTC").replace(tzinfo=UTC)
    return (t, max(published, produced), features_by_id(doc))


def ground_check(cache, frames, reports):
    """Positive-report proximity only. A missing report is never a negative label."""
    rows = []
    windows_checked = 0
    for day, entries in frames.items():
        if day == DEV_DAY:
            continue
        t0, p0, old = read_frame(cache, entries[0])
        t, p, current = read_frame(cache, entries[1])
        issue = t + 5 * MIN
        seconds = (t - t0).total_seconds()
        if max(p, p0) > issue or not 600 <= seconds <= 840:
            continue
        windows_checked += 1
        for r in reports:
            if not (issue < r["time"] <= issue + 60 * MIN and strong(r)):
                continue
            pairs = []
            for sid in sorted(current.keys() & old.keys()):
                try:
                    # Skip distant storms without projecting their polygons across the globe.
                    if abs(current[sid]["geometry"]["coordinates"][0][0][1] - r["lat"]) > 6:
                        continue
                    poly = polygon(current[sid], r)
                    stationary = gap(poly)
                    if stationary > 250:
                        continue
                    v = velocity(poly, polygon(old[sid], r), seconds)
                    moving = projected_gap(poly, v, (r["time"] - t).total_seconds())
                    pairs.append((stationary, moving))
                except (KeyError, TypeError, ValueError, IndexError):
                    continue
            a, b = [min((pair[i] for pair in pairs), default=math.inf) for i in (0, 1)]
            rows.append((day, r["kind"], a <= 20, b <= 20, bool(pairs)))

    def totals(group):
        return dict(
            reports=len(group),
            days=len({row[0] for row in group}),
            within_20km_stationary=sum(row[2] for row in group),
            within_20km_projected=sum(row[3] for row in group),
            no_usable_track=sum(not row[4] for row in group),
        )

    return dict(
        windows_checked=windows_checked,
        all=totals(rows),
        by_type={
            name: totals([row for row in rows if row[1] == kind])
            for kind, name in [("H", "hail"), ("G", "gust"), ("D", "wind_damage"), ("T", "tornado")]
        },
    )


def outcomes(cache, day, frames, grid, stats):
    data = [read_frame(cache, e) for e in frames]
    used = set()
    for i in range(1, len(data) - 2):
        t0, p0, old = data[i - 1]
        t, p, current = data[i]
        if max(p0, p) > t + 5 * MIN:
            stats["late_scan_pairs"] += 1
            continue
        for sid in sorted((old.keys() & current.keys()) - used):
            try:
                x = predictors(old[sid], current[sid], (t - t0).total_seconds(), REF, grid)
            except (ValueError, TypeError, KeyError, IndexError):
                continue
            if x is None:
                continue
            # Freeze first eligible pair before accessing later values, even for a lost track.
            used.add(sid)
            stats["eligible"] += 1
            t1, _, mid = data[i + 1]
            t2, _, future = data[i + 2]
            if sid not in mid or sid not in future:
                stats["missing_id"] += 1
                continue
            try:
                a, b, c = [center_km(frame[sid], REF) for frame in (current, mid, future)]
                motion(a, b, (t1 - t).total_seconds())
                motion(b, c, (t2 - t1).total_seconds())
                if abs((t2 - t) / MIN - 24) > 2:
                    raise ValueError("Wrong verification time")
                delta = evidence(future[sid])["composite_dbz"] - x[0]
            except (ValueError, TypeError, KeyError, IndexError):
                stats["rejected_continuity_or_value"] += 1
                continue
            stats["usable"] += 1
            yield dict(day=day, at=stamp(t), id=sid, x=x, change_dbz=round(delta, 2))


def evaluate(train, test):
    errors = defaultdict(list)
    supported = 0
    for row in test:
        basic = neighbors(train, row["x"], False)
        trial = neighbors(train, row["x"])
        supported += trial["max_scaled_distance"] <= 3
        errors[row["day"]].append(
            [
                abs(row["change_dbz"] - v)
                for v in (0, basic["mean_change_dbz"], trial["mean_change_dbz"])
            ]
        )
    if not errors:
        raise ValueError("No holdout tracks")

    def average(rows):
        return [fmean(r[i] for r in rows) for i in range(3)]

    def named(values):
        return {
            k: round(v, 3)
            for k, v in zip(("persistence", "analogs", "terrain_analogs"), values, strict=True)
        }

    means = {day: average(e) for day, e in errors.items()}
    summary = dict(
        target="24-minute change in storm composite reflectivity, continuous IDs only",
        training_tracks=len(train),
        training_days=len({r["day"] for r in train}),
        test_tracks=len(test),
        test_days=len(errors),
        within_similarity_limit=supported,
        mae_dbz=named(average([e for group in errors.values() for e in group])),
        equal_day_mae_dbz=named(average(list(means.values()))),
        terrain_wins_vs_plain_days=sum(m[2] < m[1] for m in means.values()),
        status="research_only",
    )
    return dict(
        summary=summary,
        per_day={k: dict(tracks=len(errors[k]), mae_dbz=named(v)) for k, v in means.items()},
    )


def build(cache, download=False):
    urls = {f"lsr{y}": LSR.format(y) for y in YEARS}
    urls["usgs"] = DEM
    obtain(cache, urls, download)
    rows = reports(cache)
    grid = terrain(cache / "usgs")
    times, events = windows(rows)
    frames, required = scans(cache, times, download)
    train, test = [], []
    stats = {"train": Counter(), "test": Counter()}
    for day, window in frames.items():
        if day == DEV_DAY:
            continue
        group = "train" if day < SPLIT else "test"
        stats[group]["windows"] += 1
        target = train if day < SPLIT else test
        target.extend(outcomes(cache, day, window, grid, stats[group]))
    study = evaluate(train, test)
    study["ground_report_proximity"] = ground_check(cache, frames, rows)
    study.update(
        first_test_day=SPLIT,
        excluded_day=DEV_DAY,
        report_windows=events,
        weekly_windows=len(times) - events,
        scans=len(required),
        counts=stats,
    )
    digest = hashlib.sha256()
    for name in sorted([*urls, *required]):
        digest.update(name.encode() + hashlib.sha256((cache / name).read_bytes()).digest())
    study["input_sha256"] = digest.hexdigest()
    return dict(
        archive=archive(rows), evaluation=study, available_from=SPLIT, terrain=grid, training=train
    ), test


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "nowcast60" / "newell")
    cli.add_argument("--download", action="store_true", help="Retrieve missing inputs, about 180 MB")
    cli.add_argument(
        "--write",
        action="store_true",
        help="Replace the pilot and the separate historical test fixture",
    )
    args = cli.parse_args()
    if args.cache.resolve().is_relative_to(ROOT):
        cli.error("Choose a cache outside the repository")
    profile, test_rows = build(args.cache, args.download)
    print(
        json.dumps(
            {"archive": profile["archive"]["all"], "experiment": profile["evaluation"]}, indent=2
        )
    )
    for name, content in [
        ("nowcast60/data/newell-sd.json", profile),
        ("tests/newell-holdout.json", test_rows),
    ]:
        path = ROOT / name
        if args.write:
            path.write_text(encode(content), encoding="utf-8")
        elif json.loads(path.read_text(encoding="utf-8")) != content:
            raise SystemExit("Archive differs from " + name)
