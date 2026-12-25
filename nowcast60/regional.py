"""Terrain and historical storm comparisons. No changes to forecasts or warnings."""

import json
import math
from functools import lru_cache
from importlib.resources import files
from statistics import fmean

from .common import MIN, PRESETS, distance, stamp
from .storms import centroid, evidence, polygon, projected_gap, scan_time, velocity

RADIUS_KM = 80
TRACK_RADIUS_KM = 100
# Fixed scale per feature. Only the final two dimensions use terrain.
SCALES = (10, 8, 1, 40, 400, 200)
NEIGHBORS = 5


def match_region(site):
    matches = []
    for key, ref in PRESETS.items():
        km = distance(site["lat"], site["lon"], ref["lat"], ref["lon"])
        if km <= RADIUS_KM:
            matches.append((km, key))
    return min(matches)[1] if matches else None


@lru_cache
def load(key):
    if key not in PRESETS:
        raise ValueError("Unsupported pilot region")
    path = files("nowcast60").joinpath("data").joinpath(key + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


def elevation(grid, lat, lon):
    """Bilinear interpolation at the centers of block-averaged 3DEP pixels."""
    x = (lon - grid["west"]) / grid["step"] - 0.5
    y = (grid["north"] - lat) / grid["step"] - 0.5
    values = grid["meters"]
    if not (0 <= y < len(values) - 1 and 0 <= x < len(values[0]) - 1):
        return None
    col, row = int(x), int(y)
    dx, dy = x - col, y - row
    a, b = values[row : row + 2]
    return round(
        (1 - dy) * ((1 - dx) * a[col] + dx * a[col + 1]) + dy * ((1 - dx) * b[col] + dx * b[col + 1])
    )


def summary(key, site=None, stations=()):
    detailed = site is None
    pilot = load(key)
    center = PRESETS[key]
    site = site or center
    height = elevation(pilot["terrain"], site["lat"], site["lon"])
    result = {
        "id": key,
        "reference": center["name"],
        "radius_km": RADIUS_KM,
        "status": "available",
        "reference_distance_km": round(
            distance(site["lat"], site["lon"], center["lat"], center["lon"]), 2
        ),
        "area_elevation_m": height,
        "station_minus_area_m": {
            s["id"]: round(s["elevation_m"] - height)
            for s in stations
            if height is not None and "elevation_m" in s
        },
        "archive": pilot["archive"]["all"],
        "experiment": pilot["evaluation"]["summary"],
        "note": "USGS 3DEP area average. NWS Rapid City reports via Iowa State, April–October 2021–26, centered on the town. Report counts are neither unique storms nor live conditions. Research comparisons never change hazard guidance.",
    }
    if detailed:
        result.update(archive=pilot["archive"], experiment=pilot["evaluation"])
    return result


def center_km(feature, ref):
    return centroid(polygon(feature, ref))


def motion(old, new, seconds):
    if not 600 <= seconds <= 840:
        raise ValueError("Scans must be 10–14 minutes apart")
    vx = (new[0] - old[0]) / seconds
    vy = (new[1] - old[1]) / seconds
    if math.hypot(vx, vy) * 3600 > 160:
        raise ValueError("Unreliable storm ID or motion")
    return vx, vy


def predictors(before, current, seconds, ref, grid):
    """Use only the past two frames. The extrapolation is from scan time."""
    if str(before["properties"]["ID"]) != str(current["properties"]["ID"]):
        raise ValueError("Different storm IDs")
    x, y = center_km(current, ref)
    if math.hypot(x, y) > TRACK_RADIUS_KM:
        return None
    vx, vy = motion(center_km(before, ref), (x, y), seconds)

    def height(a, b):
        return elevation(
            grid,
            ref["lat"] + b / 111.195,
            ref["lon"] + a / (111.195 * math.cos(math.radians(ref["lat"]))),
        )

    terrain = height(x, y)
    ahead = height(x + vx * 1440, y + vy * 1440)
    if terrain is None or ahead is None:
        return None
    obs = evidence(current)
    dbz = obs["composite_dbz"]
    return [
        dbz,
        round((dbz - evidence(before)["composite_dbz"]) * 720 / seconds, 2),
        obs["estimated_max_hail_in"],
        round(3600 * math.hypot(vx, vy), 1),
        terrain,
        ahead - terrain,
    ]


def neighbors(training, vector, terrain=True):
    """One nearest example per storm day, then five distinct days."""
    n = 6 if terrain else 4

    def measure(row):
        return sum(((vector[i] - row["x"][i]) / SCALES[i]) ** 2 for i in range(n))

    days = {}
    for row in sorted(training, key=measure):
        days.setdefault(row["day"], row)
        if len(days) == NEIGHBORS:
            matches = list(days.values())
            return {
                "mean_change_dbz": round(fmean(m["change_dbz"] for m in matches), 2),
                "days": list(days),
                "changes_dbz": [m["change_dbz"] for m in matches],
                "max_scaled_distance": round(math.sqrt(measure(matches[-1])), 2),
            }
    raise ValueError("Insufficient distinct historical days")


def features_by_id(doc):
    if doc.get("product") != "ProbSevere 3.0":
        raise ValueError("Expected ProbSevere v3")
    by_id = {}
    for feature in doc["features"]:
        sid = str(feature["properties"]["ID"])
        by_id[sid] = None if sid in by_id else feature
    return {k: v for k, v in by_id.items() if v is not None}


def samples(before, current, seconds, site, age):
    """Alternative path from the older scan, relative to the requested point."""
    if not 600 <= seconds <= 840:
        raise ValueError("Scans must be 10–14 minutes apart")
    poly = polygon(current, site)
    v = velocity(poly, polygon(before, site), seconds)
    return [
        dict(lead_min=m, edge_gap_km=round(projected_gap(poly, v, age + 60 * m), 1))
        for m in (0, 15, 30, 45, 60)
    ]


def compare(key, storms, latest, prior, site, now):
    """Expose past analogs for similar tracks only. Don't issue a new hazard product."""
    pilot = load(key)
    t = scan_time(latest)
    delta = (t - scan_time(prior)).total_seconds()
    current, old = features_by_id(latest), features_by_id(prior)
    for storm in storms:
        sid = storm["id"]
        if sid not in current or sid not in old:
            continue
        try:
            storm["regional_track"] = {
                "prior_scan": stamp(scan_time(prior)),
                "scan_interval_seconds": delta,
                "edge_projection": samples(
                    old[sid], current[sid], delta, site, (now - t).total_seconds()
                ),
                "scope": "Experimental straight-line edge distances from the requested point, timed from window_start. Zero means inside the projected outline. Storms may turn, grow, split or dissipate.",
            }
            vector = predictors(old[sid], current[sid], delta, PRESETS[key], pilot["terrain"])
            if vector is None:
                continue
            result = {
                "region": key,
                "prior_scan": stamp(scan_time(prior)),
                "scan_plus_24m": stamp(t + 24 * MIN),
                "centroid_area_m": vector[4],
                "projected_elevation_change_m": vector[5],
                "status": "outside_training_period",
                "scope": "Reflectivity changes are past examples from surviving tracks, never a site prediction, arrival time or warning.",
            }
            if t.strftime("%Y%m%d") >= pilot["available_from"] and 4 <= t.month <= 10:
                trial = neighbors(pilot["training"], vector)
                if trial["max_scaled_distance"] <= 3:
                    result.update(status="historical_examples", analogs=trial)
                else:
                    result.update(status="insufficient_similarity")
            storm["terrain_trial"] = result
        except (ValueError, TypeError, KeyError, IndexError):
            continue
