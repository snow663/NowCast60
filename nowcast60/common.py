"""Small shared primitives. All internal timestamps represent UTC."""

import json
import math
import os
import re
import urllib.request
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MIN = timedelta(minutes=1)
HOUR = 60 * MIN
MPH = 2.2369362920544
NWS = "https://api.weather.gov"
PS = "https://mrms.ncep.noaa.gov/ProbSevere/PROBSEVERE/"
MRMS = "https://noaa-mrms-pds.s3.amazonaws.com/"
OM = "https://api.open-meteo.com/v1/forecast"
GEO = "https://geocoding-api.open-meteo.com/v1/search"


def clock():
    return datetime.now(UTC).replace(microsecond=0)


def stamp(dt):
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse(value):
    dt = datetime.fromisoformat(str(value))
    if dt.tzinfo is None:
        raise ValueError("Time must have a UTC offset or Z")
    return dt.astimezone(UTC)


def zone(name):
    try:
        return ZoneInfo(name)
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        return UTC


def number(value, low, high):
    if isinstance(value, bool):
        raise ValueError("Expected a number")
    result = float(value)
    if not low <= result <= high:
        raise ValueError(f"Expected a finite number between {low} and {high}")
    return result


def distance(a, b, x, y):
    """Great circle distance in km between two latitude/longitude pairs."""
    lat, lon, lat2, lon2 = map(math.radians, (a, b, x, y))
    h = (
        math.sin((lat2 - lat) / 2) ** 2
        + math.cos(lat) * math.cos(lat2) * math.sin((lon2 - lon) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1, h)))


def get(url):
    """Only provider endpoints constructed by the application are fetched."""
    contact = os.environ.get("NOWCAST60_CONTACT", "https://github.com/snow663/NowCast60")
    req = urllib.request.Request(
        url, headers={"User-Agent": f"NowCast60/0.3 ({contact})", "Cache-Control": "no-cache"}
    )
    with urllib.request.urlopen(req, timeout=14) as response:
        data = response.read(16_000_001)
        if len(data) > 16_000_000:
            raise ValueError("Feed exceeds size limit")
        if url.startswith(MRMS) and not url.endswith(".json"):
            return data if url.endswith(".gz") else data.decode("utf-8")
        if url == PS:
            return data.decode("utf-8")
        return json.loads(data)


STATES = dict(
    zip(
        "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
        "NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC PR".split(),
        (
            "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|Florida|"
            "Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|"
            "Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|"
            "Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|"
            "Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|"
            "Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|"
            "District of Columbia|Puerto Rico"
        ).split("|"),
        strict=True,
    )
)


def point(lat, lon, label="", country=None, timezone="UTC", units="auto"):
    lat, lon = number(lat, -90, 90), number(lon, -180, 180)
    country = country.upper() if country else None
    if country and not re.fullmatch("[A-Z]{2}", country):
        raise ValueError("Use a two-letter country code")
    if units not in ("auto", "us", "metric"):
        raise ValueError("Use us, metric or auto")
    return dict(
        lat=lat,
        lon=lon,
        name=label or f"{lat:.5f}, {lon:.5f}",
        country=country,
        timezone=timezone,
        units=units,
    )


# Public reference points only. Saved sites always retain their own coordinates.
PRESETS = {
    "newell-sd": point(44.7147, -103.4207, "Newell, South Dakota, US", "US", "America/Denver"),
}


def resolve(location, units="auto", country=None, fetch=get):
    """Use exact city matches and reject ambiguity instead of picking by population."""
    key = location.strip().casefold()
    if key in PRESETS:
        preset = PRESETS[key]
        if country and country.upper() != preset["country"]:
            raise ValueError("Country does not match preset")
        return point(
            preset["lat"], preset["lon"], preset["name"], preset["country"], preset["timezone"], units
        )
    parts = [v.strip() for v in location.split(",")]
    if any(not p for p in parts) or len(parts) > 4 or len(location) > 200:
        raise ValueError("Use a city, region, country or a decimal latitude,longitude")
    if len(parts) == 2:
        try:
            lat, lon = map(float, parts)
        except ValueError:
            pass
        else:
            return point(lat, lon, country=country, units=units)
    query = {"name": parts[0], "count": 100, "language": "en", "format": "json"}
    if country:
        query["countryCode"] = country.upper()
    raw = fetch(GEO + "?" + urlencode(query))
    matches = {}
    for item in raw.get("results", []):
        cc = item.get("country_code", "")
        if country and country.upper() != cc:
            continue
        if parts[0].casefold() != item["name"].casefold() and parts[0] not in item.get(
            "postcodes", []
        ):
            continue
        region = item.get("admin1", "")
        keys = {v.casefold() for v in (cc, region, item.get("admin2", ""), item.get("country", ""))}
        if cc == "US":
            keys |= {abbr.lower() for abbr, state in STATES.items() if state == region}
            keys.add("usa")
        if not all(part.casefold() in keys for part in parts[1:]):
            continue
        label = ", ".join(filter(None, [item["name"], region, cc]))
        loc = point(item["latitude"], item["longitude"], label, cc, item.get("timezone", "UTC"), units)
        matches[loc["lat"], loc["lon"]] = loc
    if len(matches) != 1:
        choices = " | ".join(
            f"{m['name']} ({m['lat']}, {m['lon']})" for m in list(matches.values())[:6]
        )
        raise ValueError(
            "Specify region and country or coordinates. " + (choices or "No exact match.")
        )
    return next(iter(matches.values()))
