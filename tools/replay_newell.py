"""Reproduce the 2026 Newell echo-timing check using NOAA's public archive.

Run from the checkout with python -m tools.replay_newell after installing the radar extra.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import numpy as np

from nowcast60.common import MIN, MRMS, get, parse, stamp
from nowcast60.radar import PRODUCT, STAMP, R, analyze, decode
from nowcast60.storms import screen

SITE = {"lat": 44.82, "lon": -103.21}
CUTOFF = parse("2026-08-12T00:33:00Z")
BASE = f"CONUS/{PRODUCT}/20260812/MRMS_{PRODUCT}_20260812-00"
STORM = "ProbSevere/20260812/MRMS_PROBSEVERE_20260812_00"


def inventory(prefix, fetch):
    xml = fetch(MRMS + "?list-type=2&prefix=" + prefix)
    entries = {}
    for suffix, date in re.findall(
        r"<Key>" + re.escape(prefix) + r"(\d{4}\.(?:json|grib2\.gz))</Key><LastModified>([^<]+)", xml
    ):
        t = datetime.strptime("20260812-00" + suffix[:4], STAMP).replace(tzinfo=UTC)
        entries[t] = (MRMS + prefix + suffix, parse(date))
    return entries


def replay(fetch=get):
    radar = inventory(BASE, fetch)
    storms = inventory(STORM, fetch)
    inputs = sorted(t for t in radar if radar[t][1] <= CUTOFF and t <= CUTOFF)
    if not inputs:
        raise ValueError("Archive missing data before cutoff")
    chosen = sorted(min(inputs, key=lambda t: abs(t - (inputs[-1] - n * MIN))) for n in (0, 6, 12))
    if any(t not in storms or storms[t][1] > CUTOFF for t in chosen[1:]):
        raise ValueError("Expected storm scans not present at issue time")
    with ThreadPoolExecutor(max_workers=4) as pool:
        grids = list(pool.map(fetch, [radar[t][0] for t in chosen]))
        old, latest = pool.map(fetch, [storms[t][0] for t in chosen[1:]])
    pred = analyze([(t, decode(b, t, SITE)) for t, b in zip(chosen, grids)], CUTOFF)
    guidance = screen(latest, old, SITE, CUTOFF)
    # Only access the verifying frames after computing the forecast.
    checks = sorted(t for t in radar if CUTOFF < t <= CUTOFF + 6 * MIN)
    if len(checks) != 3:
        raise ValueError("Missing verification scans")
    yy, xx = np.ogrid[-R : R + 1, -R : R + 1]
    with ThreadPoolExecutor(max_workers=3) as pool:
        future = list(pool.map(fetch, [radar[t][0] for t in checks]))
    peaks = [
        {
            "time": stamp(t),
            "max_dbz_3km": round(float(np.nanmax(decode(b, t, SITE)[yy**2 + xx**2 <= 9])), 1),
        }
        for t, b in zip(checks, future)
    ]
    return {
        "site": SITE,
        "cutoff": stamp(CUTOFF),
        "forecast": pred,
        "storm": guidance["storms"][0] if guidance["storms"] else None,
        "verification": peaks,
        "inputs": [
            {"url": link, "last_modified": stamp(modified)}
            for link, modified in [radar[t] for t in chosen] + [storms[t] for t in chosen[1:]]
        ],
        "later_radar": [radar[t][0] for t in checks],
    }


if __name__ == "__main__":
    print(json.dumps(replay(), indent=2))
