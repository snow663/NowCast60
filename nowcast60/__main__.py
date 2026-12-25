"""Run with python -m nowcast60 from the checkout."""

import argparse
import csv
import json
import re
import sqlite3
import sys
from http.client import HTTPException

from . import community
from .common import PRESETS, clock, resolve
from .history import add, csv_rows, database, history, init, profile
from .regional import summary
from .render import render
from .service import forecast


def parser():
    cli = argparse.ArgumentParser(
        prog="nowcast60", description="One-hour local weather and storm briefings"
    )
    sub = cli.add_subparsers(required=True, dest="command")
    for command, help_text in [
        ("now", "One-off forecast with no local writes"),
        ("init", "Initialize a private site"),
        ("forecast", "Refresh and save a site's one-hour forecast"),
        ("observe", "Record one timestamped JSON observation"),
        ("import", "Load a CSV file of observations"),
        ("history", "View history and correction evidence"),
        ("share", "Preview a community contribution or write it locally"),
        ("region", "Offline regional history and test scores"),
        ("station", "Review the historical record of a public station"),
        ("validate", "Check community station data"),
    ]:
        p = sub.add_parser(command, help=help_text)
        if command == "station":
            p.add_argument("station", help="Public ID like US/hills-west")
        if command == "region":
            p.add_argument("region", choices=sorted(PRESETS))
        if command not in ("now", "validate", "station", "region"):
            p.add_argument("site", help="Private site ID, e.g. home")
        if command in ("init", "now"):
            p.add_argument("location", help="City, region, country or latitude,longitude")
            p.add_argument("--country", help="Optional two-letter country code")
        if command in ("init", "now", "forecast"):
            p.add_argument("--units", choices=["us", "metric", "auto"], default="auto")
        if command in ("now", "forecast"):
            p.add_argument("--json", action="store_true")
        if command == "observe":
            p.add_argument("record", help="JSON object, or - to read stdin")
        if command == "import":
            p.add_argument("file", help="CSV file or - for stdin")
        if command == "share":
            p.add_argument("station", help="Public ID like US/hills-west")
            p.add_argument("month", help="UTC month YYYY-MM")
            p.add_argument(
                "--public-point", nargs=2, required=True, type=float, metavar=("LAT", "LON")
            )
            p.add_argument("--method", required=True, choices=["manual", "instrument", "mixed"])
            p.add_argument(
                "--write", action="store_true", help="Write reviewable files only. Does not commit."
            )
    return cli


def run(a):
    if a.command == "region":
        return summary(a.region)
    if a.command == "init":
        return init(a.site, resolve(a.location, a.units, a.country))
    if a.command == "now":
        return forecast(location=a.location, country=a.country, units=a.units)
    if a.command == "forecast":
        return forecast(site=a.site, units=a.units)
    if a.command == "observe":
        return add(a.site, [json.loads(a.record if a.record != "-" else sys.stdin.read())])
    if a.command == "import":
        if a.file == "-":
            return add(a.site, csv_rows(sys.stdin))
        with open(a.file, encoding="utf-8-sig", newline="") as stream:
            return add(a.site, csv_rows(stream))
    if a.command == "history":
        with database(a.site) as db:
            return dict(location=profile(db), **history(db, clock()))
    if a.command == "share":
        return community.prepare(a.site, a.station, a.month, *a.public_point, a.method, write=a.write)
    if a.command == "station":
        return community.station_history(a.station)
    return community.validate()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    # argparse treats a negative latitude followed by a comma as a flag.
    args = [(" " + v) if re.fullmatch(r"-[0-9.]+,\s*[-+0-9.]+", v) else v for v in args]
    a = parser().parse_args(args)
    try:
        result = run(a)
        if a.command in ("forecast", "now") and not a.json:
            print(render(result))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        return 3 if result.get("status") == "no_full_forecast" else 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        HTTPException,
        sqlite3.Error,
        csv.Error,
    ) as e:
        print(json.dumps({"error": str(e), "kind": type(e).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
