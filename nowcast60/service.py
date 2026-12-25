"""Public Python interface shared by the CLI and agent integrations."""

import sqlite3

from .common import HOUR, clock, get, resolve, stamp, zone
from .community import DEFAULT, nearby
from .history import adjust, database, history, profile, save
from .providers import collect, safe
from .regional import match_region, summary
from .surface import blend


def forecast(
    *, site=None, location=None, units="auto", country=None, fetch=get, now=None, community=DEFAULT
):
    """Request exactly one hour. Named sites retain snapshots, one-off locations do not."""
    if bool(site) == bool(location):
        raise ValueError("Supply one site ID or one location")
    if site:
        with database(site) as db:
            place = profile(db)
    else:
        place = resolve(location, units, country, fetch)
    start = now or clock()
    local = None
    if site:
        try:
            with database(site) as db:
                local = history(db, start)
        except (sqlite3.Error, ValueError):
            pass
    feeds = collect(place, start, fetch, local.get("recent") if local else None)
    zone_name = (
        feeds["model"].get("timezone") or feeds.get("grid", {}).get("timezone") or place["timezone"]
    )
    tz = zone(zone_name)
    pref = place["units"] if units == "auto" else units
    if pref not in ("us", "metric", "auto"):
        raise ValueError("Choose us, metric or auto")
    if pref == "auto":
        pref = "us" if place["country"] == "US" or "base" in feeds.get("grid", {}) else "metric"
    report = dict(
        schema="nowcast60/1",
        location=place,
        site=site,
        units=pref,
        timezone=str(tz),
        window_start=stamp(start),
        window_end=stamp(start + HOUR),
        local_start=start.astimezone(tz).isoformat(),
        local_end=(start + HOUR).astimezone(tz).isoformat(),
        feeds=feeds,
        community=nearby(place, start, community),
        history=local,
        persisted=False,
        instructions="Official warnings take priority. Do not wait for confirmation. "
        "Missing, unsupported or empty data never means all clear. "
        "For local alerts consult the responsible weather service.",
        credits="Weather by Open-Meteo (CC BY 4.0), place search via GeoNames. "
        "US data where available from NOAA / NWS.",
    )
    region = match_region(place)
    if region:
        report["region"] = safe(summary, region, region, place, feeds["surface"].get("stations", []))
    available = feeds["model"]["status"] == "available"
    hourly = feeds["hourly"]["status"] == "available"
    report["status"] = (
        "available"
        if available
        and feeds["alerts"]["status"] == "available"
        and feeds["storm"]["status"] == "available"
        and feeds["radar"]["status"] == "available"
        and feeds["surface"]["status"] == "available"
        else "limited"
        if available or hourly
        else "no_full_forecast"
    )
    blend(report)
    report["issued_at"] = stamp(now or clock())
    if site:
        try:
            with database(site) as db:
                if local:
                    adjust(local, feeds["model"].get("rows", []))
                report["persisted"] = True
                save(db, report)
        except (OSError, sqlite3.Error, ValueError) as e:
            report.update(persisted=False, history_error=type(e).__name__)
    return report
