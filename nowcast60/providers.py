"""Live inputs stay separate so that one failed feed cannot conceal a warning."""

import re
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.parse import urlencode

from .common import (
    HOUR,
    MIN,
    MRMS,
    NWS,
    OM,
    PS,
    clock,
    distance,
    get,
    number,
    parse,
    stamp,
)
from .local_reports import IEM, OFFICES, recent
from .radar import radar
from .regional import match_region
from .storms import SCOPE, probsevere
from .surface import METAR, observations, residuals

FIELDS = {
    "temperature_2m": ("temp_c", -110, 80, "°C"),
    "wind_speed_10m": ("wind_mps", 0, 160, "m/s"),
    "wind_gusts_10m": ("gust_mps", 0, 180, "m/s"),
    "wind_direction_10m": ("wind_deg", 0, 360, "°"),
    "precipitation": ("precip_mm", 0, 1000, "mm"),
    "weather_code": ("wmo", 0, 99, "wmo code"),
}
US_AREAS = {"US", "AS", "GU", "PR", "VI", "MP", "UM"}
FEED_ERRORS = (
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    OverflowError,
    OSError,
    HTTPException,
    struct.error,
    EOFError,
    zlib.error,
)


def model(site, now, fetch):
    url = (
        OM
        + "?"
        + urlencode(
            {
                "latitude": site["lat"],
                "longitude": site["lon"],
                "minutely_15": ",".join(FIELDS),
                "forecast_minutely_15": 7,
                "past_minutely_15": 1,
                "timezone": "auto",
                "timeformat": "unixtime",
                "wind_speed_unit": "ms",
            }
        )
    )
    raw = fetch(url)
    grid = distance(
        site["lat"], site["lon"], number(raw["latitude"], -90, 90), number(raw["longitude"], -180, 180)
    )
    if grid > 80:
        raise ValueError("Model grid too far from requested location")
    series = raw["minutely_15"]
    units = raw["minutely_15_units"]
    if units.get("time") != "unixtime" or any(units.get(k) != spec[3] for k, spec in FIELDS.items()):
        raise ValueError("Unexpected model units")
    rows = []
    for i, ts in enumerate(series["time"]):
        end = datetime.fromtimestamp(ts, UTC)
        start = end - 15 * MIN
        left, right = max(start, now), min(end, now + HOUR)
        if left >= right:
            continue
        row = dict(
            start=stamp(left),
            end=stamp(right),
            sample_end=stamp(end),
            partial_bin=(left != start or right != end),
        )
        for field, (key, low, high, _) in FIELDS.items():
            value = series[field][i]
            row[key] = None if value is None else number(value, low, high)
        if all(row[k] is None for k in ["gust_mps", "wind_mps", "temp_c", "precip_mm", "wmo"]):
            raise ValueError("Model returned an empty time bin")
        rows.append(row)
    if (
        not rows
        or rows[0]["start"] != stamp(now)
        or rows[-1]["end"] != stamp(now + HOUR)
        or any(a["end"] != b["start"] for a, b in zip(rows, rows[1:]))
    ):
        raise ValueError("Model timeline does not span the requested hour")
    return dict(
        status="available",
        url=url,
        timezone=raw.get("timezone", "UTC"),
        provider="Open-Meteo",
        grid_distance_km=round(grid, 1),
        rows=rows,
        note="Overlapping 15-minute provider bins. Precipitation and peak gust cover the "
        "whole source bin even at partial edges. Other readings are at sample_end. "
        "Hourly data may be interpolated. Model issue time is unavailable.",
    )


def alerts(url, now, fetch):
    raw = fetch(url)
    updated = parse(raw["updated"])
    if not isinstance(raw["features"], list) or raw.get("type") != "FeatureCollection":
        raise ValueError("Invalid NWS alert collection")
    active = []
    skipped = 0
    for f in raw["features"]:
        try:
            a = f["properties"]
            if a["status"] != "Actual" or a.get("messageType") == "Cancel":
                continue
            if parse(a["expires"]) <= now or parse(a["effective"]) > now + HOUR:
                continue
            params = a.get("parameters") or {}
            active.append(
                dict(
                    event=a["event"],
                    severity=a.get("severity"),
                    headline=a.get("headline"),
                    instruction=a.get("instruction"),
                    issuer=a.get("senderName"),
                    effective=a["effective"],
                    expires=a["expires"],
                    ends=a.get("ends"),
                    url=f.get("id"),
                    details={
                        k: params[k]
                        for k in (
                            "tornadoDetection",
                            "maxHailSize",
                            "maxWindGust",
                            "thunderstormDamageThreat",
                            "tornadoDamageThreat",
                        )
                        if k in params
                    },
                )
            )
        except FEED_ERRORS:
            skipped += 1
    active.sort(key=lambda a: (a["event"] != "Tornado Warning", "Warning" not in a["event"]))
    status = "partial" if skipped else "available"
    if not -2 * MIN <= now - updated <= 15 * MIN:
        status = "stale"
    return dict(status=status, updated=stamp(updated), url=url, items=active, skipped=skipped)


def nws_hourly(base, now, fetch):
    url = base + "/forecast/hourly"
    p = fetch(url)["properties"]
    if not -5 * MIN <= now - parse(p["updateTime"]) <= 12 * HOUR:
        raise ValueError("Old NWS hourly forecast")
    rows = [
        {
            k: row.get(k)
            for k in (
                "startTime",
                "endTime",
                "temperature",
                "temperatureUnit",
                "windSpeed",
                "windDirection",
                "shortForecast",
                "probabilityOfPrecipitation",
            )
        }
        for row in p["periods"]
        if parse(row["endTime"]) > now and parse(row["startTime"]) < now + HOUR
    ]
    if not rows:
        raise ValueError("No overlapping NWS periods")
    complete = (
        parse(rows[0]["startTime"]) <= now
        and parse(rows[-1]["endTime"]) >= now + HOUR
        and all(parse(a["endTime"]) == parse(b["startTime"]) for a, b in zip(rows, rows[1:]))
    )
    return dict(
        status="available" if complete else "partial", url=url, issued=p["updateTime"], rows=rows
    )


def nws_observation(base, site, now, fetch):
    stations = fetch(base + "/stations")["features"]
    for station in stations[:2]:
        try:
            sid = station["properties"]["stationIdentifier"]
            if not re.fullmatch("[A-Z0-9]{3,10}", sid):
                continue
            lon, lat = station["geometry"]["coordinates"][:2]
            km = distance(site["lat"], site["lon"], lat, lon)
            if km > 80:
                continue
            url = f"{NWS}/stations/{sid}/observations/latest"
            p = fetch(url)["properties"]
            if not -2 * MIN <= now - parse(p["timestamp"]) <= 75 * MIN:
                continue
            values = {}
            for field, key, units, scale in [
                ("temperature", "temp_c", "wmoUnit:degC", 1),
                ("windSpeed", "wind_mps", "wmoUnit:km_h-1", 1 / 3.6),
                ("windGust", "gust_mps", "wmoUnit:km_h-1", 1 / 3.6),
                ("barometricPressure", "pressure_hpa", "wmoUnit:Pa", 0.01),
            ]:
                r = p.get(field) or {}
                if (
                    r.get("value") is not None
                    and r.get("unitCode") == units
                    and r.get("qualityControl") not in ["X", "Q"]
                ):
                    values[key] = round(number(r["value"], -150, 120000) * scale, 2)
            if values:
                return dict(
                    status="available",
                    url=url,
                    station=sid,
                    distance_km=round(km, 1),
                    observed_at=p["timestamp"],
                    **values,
                )
        except FEED_ERRORS:
            continue
    raise ValueError("No recent nearby NWS observation")


def safe(fn, source, *args):
    try:
        return fn(*args)
    except FEED_ERRORS as e:
        return dict(
            status="unavailable",
            url=source,
            reason=str(e)[:160] if isinstance(e, ValueError) else type(e).__name__,
        )


def grid(url, fetch):
    prop = fetch(url)["properties"]
    office = prop["gridId"]
    if not re.fullmatch("[A-Z0-9]{3}", office):
        raise ValueError("Invalid office")
    base = f"{NWS}/gridpoints/{office}/{int(prop['gridX'])},{int(prop['gridY'])}"
    return dict(
        status="available",
        base=base,
        state=prop["relativeLocation"]["properties"]["state"],
        timezone=prop.get("timeZone"),
        url=url,
    )


def collect(site, now=None, fetch=get, local=None):
    now = now or clock()
    lat, lon, country = site["lat"], site["lon"], site.get("country")
    point = f"{lat:.4f},{lon:.4f}"
    at = NWS + "/alerts/active?point=" + point
    pt = NWS + "/points/" + point
    possible = country in US_AREAS or (
        not country
        and (
            (17 <= lat <= 73 and (lon <= -64 or lon >= 170))
            or (12 <= lat <= 22 and 143 <= lon <= 147)
            or (-16 <= lat <= -10 and lon < -165)
        )
    )
    conus = 24 <= lat <= 50 and -126 <= lon <= -66
    feeds = {k: {"status": "unsupported"} for k in ("alerts", "storm", "hourly", "station")}
    feeds["radar"] = {"status": "unsupported"}

    def surface():
        network = safe(observations, METAR, site, now, fetch)
        comparison = safe(residuals, OM, site, network.get("stations", []), now, local, fetch)
        return network, comparison

    with ThreadPoolExecutor(max_workers=8) as pool:
        stations = pool.submit(surface)
        jobs = {"model": pool.submit(safe, model, OM, site, now, fetch)}
        region = match_region(site)
        if region in OFFICES:
            jobs["local_reports"] = pool.submit(safe, recent, IEM, region, site, now, fetch)
        if possible:
            jobs["alerts"] = pool.submit(safe, alerts, at, at, now, fetch)
            if conus and country == "US":
                jobs["storm"] = pool.submit(safe, probsevere, PS, site, now, fetch)
                jobs["radar"] = pool.submit(safe, radar, MRMS, site, now, fetch)
            area = safe(grid, pt, pt, fetch)
            feeds["grid"] = area
            if area["status"] == "available":
                base = area["base"]
                jobs["hourly"] = pool.submit(safe, nws_hourly, base, base, now, fetch)
                jobs["station"] = pool.submit(safe, nws_observation, base, base, site, now, fetch)
                if conus and "storm" not in jobs and area["state"]:
                    jobs["storm"] = pool.submit(safe, probsevere, PS, site, now, fetch)
                    jobs["radar"] = pool.submit(safe, radar, MRMS, site, now, fetch)
            else:
                for key in ("hourly", "station"):
                    feeds[key] = area
                if conus and "storm" not in jobs:
                    feeds["storm"] = dict(status="unavailable", reason="US coverage not verified")
                if not country:
                    feeds["unknown_area"] = True
        feeds["surface"], feeds["station_comparison"] = stations.result()
        for name, task in jobs.items():
            feeds[name] = task.result()
    if feeds.get("unknown_area") and not feeds["alerts"].get("items"):
        feeds["alerts"]["status"] = "unverified"
    feeds["storm"].setdefault("scope", SCOPE)
    return feeds
