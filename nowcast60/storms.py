"""NOAA object guidance. Never convert storm probabilities to point probabilities."""

import math
import re
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import URLError

from .common import HOUR, MIN, PS, get, number, stamp

FMT = "%Y%m%d_%H%M%S"
SCOPE = (
    "NOAA ProbSevere v3, contiguous US. Storm-wide probabilities for the hour "
    "after the scan. No point probabilities or tornado confirmation. "
    "An empty list does not exclude severe weather."
)


def scan_time(doc):
    return datetime.strptime(doc["validTime"], FMT + " UTC").replace(tzinfo=UTC)


def polygon(feature, site):
    """Local equirectangular coordinates in km, adequate for a proximity screen."""
    geom = feature["geometry"]
    if geom["type"] != "Polygon":
        raise ValueError("Expected polygon")
    points = [
        (
            111.195 * math.cos(math.radians(site["lat"])) * (number(x, -180, 180) - site["lon"]),
            111.195 * (number(y, -90, 90) - site["lat"]),
        )
        for x, y in geom["coordinates"][0]
    ]
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError("Invalid ring")
    return points


def centroid(points):
    a, cx, cy = 0, 0, 0
    for (x, y), (u, v) in zip(points, points[1:]):
        cross = x * v - u * y
        a += cross
        cx += (x + u) * cross
        cy += (y + v) * cross
    if abs(a) < 1e-8:
        raise ValueError("Empty footprint")
    return cx / (3 * a), cy / (3 * a)


def gap(points, x=0, y=0):
    """Distance from a point to the outer storm footprint, zero inside."""
    inside = False
    best = math.inf
    for (a, b), (c, d) in zip(points, points[1:]):
        u, v = c - a, d - b
        if (b > y) != (d > y) and x < a + u * (y - b) / v:
            inside = not inside
        t = min(1, max(0, ((x - a) * u + (y - b) * v) / (u * u + v * v or 1)))
        best = min(best, math.hypot(a + t * u - x, b + t * v - y))
    return 0.0 if inside else best


def probabilities(feature):
    result = {}
    for key, name in (("probhail", "hail"), ("probwind", "wind"), ("probtor", "tornado")):
        result[name] = number(feature["models"][key]["PROB"], 0, 100)
    return result


def evidence(feature):
    """Expose storm attributes already consumed by the NOAA model, never count them twice."""
    info = feature.get("properties", {})
    result = {}
    for name, key, low, high in (
        ("COMPREF", "composite_dbz", -40, 100),
        ("MESH", "estimated_max_hail_in", 0, 15),
        ("MAXLLAZ", "low_level_azimuthal_shear_s-1", 0, 1),
        ("EchoTop_50", "echo_top_50dbz_km", 0, 30),
        ("AVG_BEAM_HGT", "beam_height_kft", 0, 70),
        ("MaxFED", "glm_peak_flash_extent_density", 0, 100000),
        ("AccumFCD", "glm_flashes_5min", 0, 1000000),
        ("MAXRC_EMISS", "satellite_growth_pct_per_min", -100, 100),
        ("ICP", "satellite_intense_convection_pct", 0, 100),
    ):
        try:
            result[key] = number(info.get(name), low, high)
        except (TypeError, ValueError):
            continue
    return result


def velocity(poly, old, seconds):
    """Storm translation in kilometers per second from two polygon centroids."""
    x, y = centroid(poly)
    a, b = centroid(old)
    dx, dy = (x - a) / seconds, (y - b) / seconds
    if 3600 * math.hypot(dx, dy) > 160:
        raise ValueError("Unreliable storm motion")
    return dx, dy


def projected_gap(poly, velocity_km_s, seconds):
    dx, dy = velocity_km_s
    return gap(poly, -dx * seconds, -dy * seconds)


def approach(poly, old, seconds, age):
    """Translate the outer ring at a constant centroid velocity. No ETA claim."""
    if gap(poly) > 250:
        return None
    try:
        v = velocity(poly, old, seconds)
    except ValueError:
        return None
    speed = 3600 * math.hypot(*v)
    samples = [(projected_gap(poly, v, age + m * 60), m) for m in range(0, 61, 2)]
    near = [m for d, m in samples if d <= 20]
    return {
        "speed_kmh": round(speed, 1),
        "min_gap_km": round(min(samples)[0], 1),
        "first_sample_within_20km_min": min(near) if near else None,
    }


def screen(current, old, site, now):
    valid = scan_time(current)
    if not -MIN <= now - valid <= 10 * MIN:
        raise ValueError("Stale or future ProbSevere scan")
    if current.get("product") != "ProbSevere 3.0" or not isinstance(current["features"], list):
        raise ValueError("Unsupported storm feed format")
    previous, seconds = {}, None
    if old and old.get("product") == "ProbSevere 3.0":
        seconds = (valid - scan_time(old)).total_seconds()
        if 180 <= seconds <= 720:
            previous = {str(f["properties"]["ID"]): f for f in old["features"]}
    storms, skipped = [], 0
    for f in current["features"]:
        try:
            p = polygon(f, site)
            dist = gap(p)
            sid = str(f["properties"]["ID"])
            if not re.fullmatch(r"[0-9]{1,15}", sid):
                raise ValueError("Invalid storm identifier")
            probs, change, track = probabilities(f), None, None
            if sid in previous and dist <= 250:
                try:
                    before = previous[sid]
                    old_probs = probabilities(before)
                    change = {k: v - old_probs[k] for k, v in probs.items()}
                    track = approach(p, polygon(before, site), seconds, (now - valid).total_seconds())
                except (ValueError, TypeError, IndexError, KeyError):
                    pass
            latest_evidence = evidence(f)
            prior_evidence = evidence(previous[sid]) if change is not None else {}
            change_evidence = {
                k: round(v - prior_evidence[k], 5)
                for k, v in latest_evidence.items()
                if k in prior_evidence
            }
            if dist <= 80 or (track and track["min_gap_km"] <= 20):
                storms.append(
                    dict(
                        id=sid,
                        scan_gap_km=round(dist, 1),
                        storm_probability_pct=probs,
                        change_points=change,
                        experimental_motion=track,
                        radar_and_satellite=latest_evidence,
                        evidence_change=change_evidence,
                    )
                )
        except (ValueError, TypeError, IndexError, KeyError):
            skipped += 1
    storms.sort(
        key=lambda s: (
            min(s["scan_gap_km"], (s["experimental_motion"] or {}).get("min_gap_km", math.inf)),
            s["scan_gap_km"],
        )
    )
    return dict(
        status="partial" if skipped else "available",
        valid_at=stamp(valid),
        valid_until=stamp(valid + HOUR),
        scope=SCOPE,
        evidence_note="Storm-wide MRMS radar and GOES satellite features from ProbSevere. These are model inputs, not independent confirmations or measured hail at the site.",
        skipped_features=skipped,
        comparison_seconds=seconds if previous else None,
        storms=storms,
        screening="Within 80 km at scan or projected within 20 km. Two-scan "
        "straight-line extrapolation is uncertain, especially on splits or mergers.",
    )


def probsevere(site, now, fetch=get):
    files = {}
    for tag in re.findall(r"MRMS_PROBSEVERE_(\d{8}_\d{6})\.json", fetch(PS)):
        dt = datetime.strptime(tag, FMT).replace(tzinfo=UTC)
        if -MIN <= now - dt <= 24 * MIN:
            files[dt] = PS + "MRMS_PROBSEVERE_" + tag + ".json"
    latest = max(files, default=None)
    if latest is None or now - latest > 10 * MIN:
        raise ValueError("No recent ProbSevere scan in index")
    data = fetch(files[latest])
    if scan_time(data) != latest:
        raise ValueError("Mismatched scan timestamp")
    prior = [dt for dt in files if 3 * MIN <= latest - dt <= 12 * MIN]
    old = None
    t = None
    if prior:
        t = min(prior, key=lambda d: abs(latest - d - 6 * MIN))
        try:
            candidate = fetch(files[t])
            if (
                isinstance(candidate, dict)
                and scan_time(candidate) == t
                and isinstance(candidate["features"], list)
                and all("ID" in f["properties"] for f in candidate["features"])
            ):
                old = candidate
        except (OSError, URLError, HTTPException, ValueError, TypeError, KeyError, IndexError):
            pass
    result = screen(data, old, site, now)
    result.update(url=files[latest], previous_url=files[t] if old else None)
    if result["storms"]:
        # Optional regional context must never suppress a successful NOAA screen.
        from .regional import compare, match_region

        key = match_region(site)
        candidates = [dt for dt in files if 10 * MIN <= latest - dt <= 14 * MIN]
        if key and candidates:
            earlier = min(candidates, key=lambda dt: abs(latest - dt - 12 * MIN))
            try:
                reference = old if old and earlier == t else fetch(files[earlier])
                if scan_time(reference) != earlier:
                    raise ValueError("Mismatched prior regional scan")
                compare(key, result["storms"], data, reference, site, now)
                result["regional_comparison_url"] = files[earlier]
            except (
                OSError,
                HTTPException,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                IndexError,
                OverflowError,
            ):
                result["regional_comparison_status"] = "unavailable"
    return result
