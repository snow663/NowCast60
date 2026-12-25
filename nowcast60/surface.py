"""Nearby METARs plus a conservative residual estimate for the requested point."""

import math
import re
from datetime import UTC, datetime
from urllib.parse import urlencode

from .common import MIN, OM, distance, number, parse, stamp

METAR = "https://aviationweather.gov/api/data/metar"
KNOT = 1852 / 3600


def observations(site, now, fetch):
    lat, lon = site["lat"], site["lon"]
    width = min(8, 0.83 / max(0.05, math.cos(math.radians(lat))))
    bbox = (max(-90, lat - 0.83), max(-180, lon - width), min(90, lat + 0.83), min(180, lon + width))
    url = (
        METAR
        + "?"
        + urlencode({"format": "json", "hours": 2, "bbox": ",".join(f"{n:.4f}" for n in bbox)})
    )
    data = fetch(url)
    if not isinstance(data, list):
        raise ValueError("Unrecognized METAR data")
    groups = {}
    for obs in data:
        try:
            tag = obs["icaoId"]
            if not re.fullmatch(r"[A-Z0-9]{3,7}", tag):
                continue
            at = datetime.fromtimestamp(obs["obsTime"], UTC)
            age = (now - at) / MIN
            x, y = number(obs["lat"], -90, 90), number(obs["lon"], -180, 180)
            km = distance(lat, lon, x, y)
            if age < 0 or age > 120 or km > 90:
                continue
            entry = dict(
                id=tag,
                lat=x,
                lon=y,
                distance_km=round(km, 2),
                observed_at=stamp(at),
                age_min=round(age, 1),
            )
            for field, key, lo, hi, factor in [
                ("temp", "temp_c", -100, 65, 1),
                ("wspd", "wind_mps", 0, 220, KNOT),
                ("wgst", "gust_mps", 0, 250, KNOT),
                ("wdir", "wind_deg", 0, 360, 1),
                ("altim", "altimeter_hpa", 800, 1100, 1),
                ("elev", "elevation_m", -450, 6000, 1),
            ]:
                if obs.get(field) not in (None, "VRB"):
                    try:
                        entry[key] = round(number(obs[field], lo, hi) * factor, 2)
                    except (TypeError, ValueError):
                        continue
            if all(k not in entry for k in ("temp_c", "gust_mps", "wind_mps")):
                continue
            if "wind_deg" in entry and entry.get("wind_mps", 0) > 1 and km > 0:
                angle = math.radians(entry["wind_deg"])
                east = (lon - y) * 111.195 * math.cos(math.radians(lat))
                north = (lat - x) * 111.195
                # Wind directions are the direction from which the wind blows.
                entry["flow_alignment"] = round(
                    max(-1, min(1, (-east * math.sin(angle) - north * math.cos(angle)) / km)), 2
                )
            groups.setdefault(tag, {})[at] = entry
        except (TypeError, ValueError, KeyError, OverflowError, OSError):
            continue
    stations = []
    for rows in groups.values():
        latest = max(rows)
        rec = rows[latest]
        if now - latest > 75 * MIN:
            continue
        prev = [t for t in rows if 15 * MIN <= latest - t <= 65 * MIN]
        if prev:
            earlier = max(prev)
            rec["change"] = {
                k: round(rec[k] - rows[earlier][k], 2)
                for k in ("temp_c", "wind_mps", "altimeter_hpa")
                if k in rec and k in rows[earlier]
            }
            rec["change"]["minutes"] = round((latest - earlier) / MIN, 1)
        stations.append(rec)
    stations.sort(key=lambda s: s["distance_km"] + s["age_min"] * 0.4)
    return dict(
        status="available" if stations else "no_recent_stations",
        url=url,
        stations=stations[:8],
        note="METAR airport reports. Gust sampling may differ from the site log.",
    )


def match(doc, station):
    """Interpolate a station's own model field to the observation time."""
    km = distance(
        station["lat"],
        station["lon"],
        number(doc["latitude"], -90, 90),
        number(doc["longitude"], -180, 180),
    )
    series = doc["minutely_15"]
    units = doc["minutely_15_units"]
    if km > 30 or units.get("time") != "unixtime":
        return {}
    at = parse(station["observed_at"]).timestamp()
    ts = series["time"]
    i = next((i for i, (a, b) in enumerate(zip(ts, ts[1:])) if a <= at <= b and b - a == 900), None)
    if i is None:
        return {}
    weight = (at - ts[i]) / 900
    errors = {}
    for k, field, unit, lo, hi in (
        ("temp_c", "temperature_2m", "°C", -110, 80),
        ("wind_mps", "wind_speed_10m", "m/s", 0, 160),
    ):
        if k not in station or units.get(field) != unit:
            continue
        a, b = series[field][i : i + 2]
        if a is not None and b is not None:
            baseline = number(a, lo, hi) * (1 - weight) + number(b, lo, hi) * weight
            errors[k] = round(station[k] - baseline, 2)
    return errors


def residuals(site, reports, now, local, fetch):
    """One batch of background model samples for the airports and optional private reading."""
    pool = [dict(s) for s in reports if s["age_min"] <= 45]
    if local and ("temp_c" in local or "wind_mps" in local):
        age = (now - parse(local["observed_at"])) / MIN
        if 0 <= age <= 30:
            pool.append(
                dict(local, id="@site", lat=site["lat"], lon=site["lon"], distance_km=0, age_min=age)
            )
    if not pool:
        return {"status": "no_fresh_observations", "matches": []}
    query = {
        key: ",".join(str(s[k]) for s in pool)
        for key, k in [("latitude", "lat"), ("longitude", "lon")]
    }
    url = (
        OM
        + "?"
        + urlencode(
            dict(
                query,
                minutely_15="temperature_2m,wind_speed_10m",
                timeformat="unixtime",
                wind_speed_unit="ms",
                forecast_minutely_15=2,
                past_minutely_15=6,
            )
        )
    )
    raw = fetch(url)
    docs = raw if isinstance(raw, list) else [raw]
    if len(docs) != len(pool):
        raise ValueError("Incomplete station background response")
    matches = []
    for s, doc in zip(pool, docs):
        try:
            errors = match(doc, s)
            if errors:
                matches.append(
                    dict(
                        station=s["id"],
                        observed_at=s["observed_at"],
                        weight=round(
                            (4 if s["id"] == "@site" else 1 + 0.4 * s.get("flow_alignment", 0))
                            * math.exp(-s["age_min"] / 35 - s["distance_km"] / 35),
                            5,
                        ),
                        residual=errors,
                    )
                )
        except (ValueError, TypeError, KeyError, IndexError):
            continue
    return dict(status="available" if matches else "no_matches", url=url, matches=matches)


def blend(report):
    """Compute a shadow candidate. Only later observations can establish its skill."""
    feed = report["feeds"]["station_comparison"]
    rows = report["feeds"]["model"].get("rows", [])
    if not rows:
        return
    for k in ("temp_c", "wind_mps"):
        selected = [s for s in feed.get("matches", []) if k in s["residual"] and s["weight"] > 0]
        if not selected:
            continue
        onsite = any(s["station"] == "@site" for s in selected)
        weight = sum(s["weight"] for s in selected)
        errors = [s["residual"][k] for s in selected]
        if not onsite and (len(selected) < 2 or weight < 0.25 or max(errors) - min(errors) > 5):
            feed[k] = {"state": "insufficient_or_conflicting"}
            continue
        # Keep the influence bounded and decay it as lead time increases.
        offset = sum(s["weight"] * max(-4, min(4, s["residual"][k])) for s in selected) / weight
        offset = max(-3, min(3, offset)) * min(1, weight)
        feed[k] = dict(
            state="experimental",
            sources=len(selected),
            initial_offset=round(offset, 2),
            range_of_errors=round(max(errors) - min(errors), 2),
        )
        for row in rows:
            lead = (parse(row["sample_end"]) - parse(report["window_start"])) / MIN
            if row.get(k) is not None and 0 < lead <= 60:
                val = row[k] + offset * math.exp(-lead / 40)
                row["trial_" + k] = round(max(val, 0) if k == "wind_mps" else val, 2)
    feed["note"] = (
        "Experimental residual estimate only. Preserve the raw forecast. Never use it to lower a warning or gust."
    )
