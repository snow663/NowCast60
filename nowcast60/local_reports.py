"""Recent NWS local storm reports. Observations stay separate from official warnings."""

import math
import re
from datetime import UTC, datetime

from .common import MIN, distance, number, parse, stamp

IEM = "https://mesonet.agron.iastate.edu/geojson/lsr.php"
OFFICES = {"newell-sd": "UNR"}
KINDS = {"G": "thunderstorm gust", "H": "hail", "T": "tornado", "D": "thunderstorm wind damage"}
LOOKBACK = 90


def direction(lat, lon, x, y):
    north = x - lat
    east = (y - lon) * math.cos(math.radians(lat))
    if not north and not east:
        return "at point"
    sector = round(math.atan2(east, north) * 4 / math.pi)
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[sector % 8]


def recent(key, site, now, fetch):
    office = OFFICES[key]
    start = now - LOOKBACK * MIN
    url = f"{IEM}?wfos={office}&sts={start:%Y%m%d%H%M}&ets={now:%Y%m%d%H%M}"
    doc = fetch(url)
    if doc.get("type") != "FeatureCollection" or not isinstance(doc["features"], list):
        raise ValueError("Expected a collection of storm reports")
    unique = {}
    skipped = 0
    for f in doc["features"]:
        try:
            p = f["properties"]
            kind = p["type"]
            if kind not in KINDS or p["wfo"] != office:
                continue
            observed = parse(p["valid"])
            pid = p["product_id"]
            if not re.fullmatch(r"\d{12}-K" + office + r"-NWUS\d{2}-LSR" + office, pid):
                raise ValueError("Unknown product")
            issued = datetime.strptime(pid[:12], "%Y%m%d%H%M").replace(tzinfo=UTC)
            if not start <= observed <= issued <= now:
                continue
            lon, lat = f["geometry"]["coordinates"]
            lat, lon = number(lat, -90, 90), number(lon, -180, 180)
            km = distance(site["lat"], site["lon"], lat, lon)
            if km > 80:
                continue
            item = dict(
                event=KINDS[kind],
                observed_at=stamp(observed),
                issued_at=stamp(issued),
                product_id=pid,
                distance_km=round(km, 1),
                bearing=direction(site["lat"], site["lon"], lat, lon),
            )
            if kind in ("H", "G") and p.get("magf") is not None:
                if str(p["unit"]).lower() != ("mph" if kind == "G" else "inch"):
                    raise ValueError("Unrecognized storm report unit")
                item["gust_mph" if kind == "G" else "hail_in"] = number(
                    p["magf"], 0, 300 if kind == "G" else 15
                )
                item["method"] = {"E": "estimated", "M": "measured"}.get(
                    p.get("qualifier"), "unspecified"
                )
            identity = kind, observed, lat, lon
            if identity not in unique or unique[identity]["issued_at"] < item["issued_at"]:
                unique[identity] = item
        except (KeyError, AttributeError, ValueError, TypeError, IndexError, OverflowError):
            skipped += 1
    items = sorted(
        unique.values(),
        key=lambda r: (
            r["event"] != "tornado",
            -parse(r["observed_at"]).timestamp(),
            r["distance_km"],
        ),
    )
    return dict(
        status="partial" if skipped else "available",
        office=office,
        lookback_min=LOOKBACK,
        radius_km=80,
        checked_at=stamp(now),
        url=url,
        items=items,
        skipped=skipped,
        note="NWS reports via Iowa State. Delays and gaps are common. Events at other points do not establish current conditions or safety here.",
    )
