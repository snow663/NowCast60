"""Reviewable, opt-in, monthly station files. No Git or network operations."""

import csv
import io
import json
import re
from pathlib import Path

from .common import MIN, clock, distance, number, parse
from .history import COLUMNS, csv_rows, database, observation, profile

KEY = re.compile(r"([A-Z]{2})/([a-z][a-z0-9-]{2,39})")
MONTH = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")
DEFAULT = Path("community")
if not (DEFAULT / "README.md").is_file():
    DEFAULT = Path(__file__).resolve().parent.parent / "community"


def meta(key, lat, lon, mode):
    if not KEY.fullmatch(key) or mode not in ("manual", "instrument", "mixed"):
        raise ValueError("Expected CC/station-id and manual, instrument or mixed")
    return dict(
        schema=1,
        station=key,
        latitude=round(number(lat, -90, 90), 2),
        longitude=round(number(lon, -180, 180), 2),
        method=mode,
    )


def read_meta(path, key):
    if path.is_symlink() or path.stat().st_size > 1024:
        raise ValueError("Invalid station file")
    content = path.read_text(encoding="utf-8")
    obj = json.loads(content)
    check = meta(key, obj["latitude"], obj["longitude"], obj["method"])
    if obj != check or type(obj["schema"]) is not int:
        raise ValueError("Use exactly the station fields and coordinates to at most 2 decimals")
    return check


def read_month(path, now):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.suffix != ".csv"
        or not MONTH.fullmatch(path.stem)
        or path.stat().st_size > 4_000_000
    ):
        raise ValueError(f"Invalid monthly observation file {path.name}")
    data = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv_rows(stream):
            if list(row) != COLUMNS:
                raise ValueError("Expected public CSV header in standard order")
            rec = observation(row, now, public=True)
            at = rec["observed_at"]
            if (
                not at.startswith(path.stem)
                or row["observed_at"] != at
                or (data and at <= next(reversed(data)))
            ):
                raise ValueError("Expected sorted, unique, canonical UTC times in the named month")
            if any(
                v and not re.fullmatch(r"-?\d{1,6}(?:\.\d{1,4})?", v)
                for k, v in row.items()
                if k not in ["observed_at", "tornado"]
            ):
                raise ValueError("Use only plain decimal measurements")
            data[at] = rec
    if not data:
        raise ValueError("Empty monthly file")
    return data


def prepare(alias, key, month, lat, lon, method, write=False, root=DEFAULT):
    """Preview by default. Never export the private site name or private coordinates."""
    station = meta(key, lat, lon, method)
    if not MONTH.fullmatch(month):
        raise ValueError("Use YYYY-MM for a UTC month")
    if root.is_symlink() or not (root / "README.md").is_file():
        raise ValueError("Run from the repository root")
    folder = root / key
    if folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError("No symlinked station directories")
    config, file = folder / "station.json", folder / (month + ".csv")
    if config.is_symlink() or file.is_symlink() or (folder.exists() and not config.exists()):
        raise ValueError("Invalid station folder")
    if config.exists() and read_meta(config, key) != station:
        raise ValueError("Station metadata differs. Check the ID, coordinates and method.")
    with database(alias) as db:
        site = profile(db)
        if site.get("country") and site["country"] != key[:2]:
            raise ValueError("Country does not match the site")
        if distance(site["lat"], site["lon"], station["latitude"], station["longitude"]) > 10:
            raise ValueError("Choose public coordinates within 10 km of the site")
        rows = db.execute(
            "SELECT at,record FROM observations WHERE at LIKE ? ORDER BY at", (month + "-%",)
        ).fetchall()
    if not rows:
        raise ValueError("No local observations in that UTC month")
    existing = read_month(file, clock()) if file.exists() else {}
    before = len(existing)
    for at, raw in rows:
        record = observation(json.loads(raw), clock(), public=True)
        if at in existing and existing[at] != record:
            raise ValueError("Conflicting public observation. Review before publishing.")
        existing[at] = record
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for at in sorted(existing):
        writer.writerow(existing[at])
    if write:
        folder.mkdir(parents=True, exist_ok=True)
        if not config.exists():
            config.write_text(json.dumps(station, indent=2) + "\n", encoding="utf-8")
        file.write_text(buf.getvalue(), encoding="utf-8", newline="")
    return dict(
        public_metadata=station,
        rows_after=len(existing),
        added=len(existing) - before,
        month=month,
        paths=[str(config), str(file)],
        written=write,
        notice="Public data can identify a place or routine. Review before committing. "
        "No data has been pushed by this command.",
    )


def validate(root=DEFAULT, now=None):
    """Validate every data file in a checkout, including unexpected files and symlinks."""
    now = now or clock()
    count, rows = 0, 0
    if root.is_symlink() or not (root / "README.md").is_file():
        raise ValueError("Community root missing")
    for cc in root.iterdir():
        if cc.name == "README.md" and not cc.is_symlink():
            continue
        if cc.is_symlink() or not cc.is_dir() or not re.fullmatch("[A-Z]{2}", cc.name):
            raise ValueError(f"Invalid community entry {cc.name}")
        for folder in cc.iterdir():
            if folder.is_symlink() or not folder.is_dir():
                raise ValueError("Invalid station directory")
            key = f"{cc.name}/{folder.name}"
            read_meta(folder / "station.json", key)
            count += 1
            months = [p for p in folder.iterdir() if p.name != "station.json"]
            if not months:
                raise ValueError(f"Missing observations for {key}")
            for file in months:
                rows += len(read_month(file, now))
    return dict(stations=count, observations=rows)


def nearby(site, now, root=DEFAULT):
    """Read checked-out station data as context only. Never use it to train a private site."""
    found, invalid = [], 0
    if not root.is_dir() or root.is_symlink():
        return {"status": "unavailable", "stations": []}
    for file in root.glob("*/*/station.json"):
        try:
            if file.parent.is_symlink() or file.parent.parent.is_symlink():
                raise ValueError("Symlinks are not supported")
            key = file.parent.relative_to(root).as_posix()
            info = read_meta(file, key)
            km = distance(site["lat"], site["lon"], info["latitude"], info["longitude"])
            if km > 80:
                continue
            newest = max(file.parent.glob("*.csv"), default=None)
            if newest is None:
                raise ValueError("No data")
            readings = read_month(newest, now)
            last = readings[max(readings)]
            current = now - parse(last["observed_at"]) <= 30 * MIN
            found.append(
                dict(
                    station=key,
                    approx_km=round(km, 1),
                    latest_at=last["observed_at"],
                    recent=last if current else None,
                    records_in_last_month_file=len(readings),
                )
            )
        except (OSError, TypeError, KeyError, ValueError, csv.Error):
            invalid += 1
    found.sort(key=lambda r: (r["recent"] is None, r["approx_km"]))
    return dict(
        status="partial" if invalid else "checked",
        stations=found[:5],
        skipped=invalid,
        note="Unverified community reports from this checkout. Locations are approximate.",
    )


def station_history(key, root=DEFAULT, now=None):
    """Return a historical summary from every monthly file at one named public station."""
    if not KEY.fullmatch(key) or root.is_symlink():
        raise ValueError("Use a station ID like US/hills-west")
    folder = root / key
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("Symlinks are not supported")
    info = read_meta(folder / "station.json", key)
    now = now or clock()
    summaries = []
    for file in sorted(folder.glob("*.csv")):
        readings = read_month(file, now)
        gusts = [r["gust_mps"] for r in readings.values() if "gust_mps" in r]
        hail = [r["hail_mm"] for r in readings.values() if "hail_mm" in r]
        reports = [
            r["observed_at"]
            for r in readings.values()
            if r.get("tornado") in ("reported", "confirmed")
        ]
        summaries.append(
            dict(
                month=file.stem,
                observations=len(readings),
                gust_samples=len(gusts),
                peak_gust_mps=max(gusts, default=None),
                hail_samples=len(hail),
                largest_hail_mm=max(hail, default=None),
                tornado_report_records=len(reports),
            )
        )
    return dict(
        station=info,
        months=summaries,
        note="Unverified community history. Counts refer to reports, not independent events. "
        "Coverage may be incomplete and reporting may favor extremes.",
    )
