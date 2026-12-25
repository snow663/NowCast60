"""A compact human view. JSON retains full precision, provenance and timestamps."""

from .common import MPH, parse, zone

CODES = {
    0: "clear",
    1: "mostly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "rime fog",
    51: "light drizzle",
    53: "drizzle",
    55: "heavy drizzle",
    56: "freezing drizzle",
    57: "freezing drizzle",
    61: "light rain",
    63: "rain",
    65: "heavy rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "light snow",
    73: "snow",
    75: "heavy snow",
    77: "snow grains",
    80: "showers",
    81: "showers",
    82: "heavy showers",
    85: "snow showers",
    86: "snow showers",
    95: "thunderstorm",
    96: "thunderstorm with hail",
    99: "thunderstorm with heavy hail",
}


def render(report):
    feeds = report["feeds"]
    usa = report["units"] == "us"
    tz = zone(report["timezone"])
    lines = []

    def at(when, fmt="%H:%M"):
        return parse(when).astimezone(tz).strftime(fmt)

    def temp(value):
        return f"{value * 1.8 + 32:.1f}°F" if usa else f"{value:.1f}°C"

    def speed(value):
        return f"{value * MPH:.1f} mph" if usa else f"{value * 3.6:.1f} km/h"

    def length(value):
        return f"{value / 25.4:.2f} in" if usa else f"{value:.1f} mm"

    def distance(km):
        return f"{km / 1.609344:.1f} mi" if usa else f"{km:.1f} km"

    def readings(row):
        output = []
        for field, name, unit in (
            ("temp_c", "", temp),
            ("local_temp_c", "local estimate ", temp),
            ("trial_temp_c", "station trial ", temp),
            ("wind_mps", "wind ", speed),
            ("trial_wind_mps", "station trial wind ", speed),
            ("gust_mps", "gust ", speed),
            ("local_gust_mps", "local gust ", speed),
            ("precip_mm", "precip ", length),
            ("pressure_hpa", "pressure ", lambda v: f"{v:.1f} hPa"),
            ("hail_mm", "hail ", length),
        ):
            if row.get(field) is not None:
                output.append(name + unit(row[field]))
        if row.get("wind_deg") is not None:
            output.append(f"wind from {row['wind_deg']:.0f}°")
        if row.get("humidity_pct") is not None:
            output.append(f"RH {row['humidity_pct']:g}%")
        if row.get("tornado"):
            output.append("tornado observation " + row["tornado"])
        return " · ".join(output)

    lines.append(
        f"{report['location']['name']}  |  {at(report['window_start'], '%Y-%m-%d %H:%M %Z')}"
        f" to {at(report['window_end'], '%H:%M %Z')}  |  {report['status']}"
    )
    alerts = feeds["alerts"]
    for item in alerts.get("items", []):
        lines.append(f"NWS · {item['event']} · expires {at(item['expires'], '%d %b %H:%M %Z')}")
        if item.get("headline"):
            lines.append(item["headline"])
        if item.get("details"):
            lines.append(" · ".join(f"{k} {v}" for k, v in item["details"].items()))
        if item.get("instruction"):
            lines.append(" ".join(item["instruction"].split()))
        if item.get("url"):
            lines.append(item["url"])
    if alerts["status"] != "available":
        lines.append(f"NWS alert check {alerts['status']}. Check your local warning authority now.")
    elif not alerts["items"]:
        lines.append(f"No active alerts returned by NWS at {at(alerts['updated'])}.")
    local_reports = feeds.get("local_reports")
    if local_reports:
        if local_reports["status"] != "available":
            lines.append(f"Recent NWS storm reports · {local_reports['status']}")
        if local_reports.get("items"):
            lines.append("Recent NWS reports via Iowa State · other points, possible delays")
            for item in local_reports["items"][:8]:
                amount = ""
                if "hail_in" in item:
                    amount = f" · {length(item['hail_in'] * 25.4)} {item['method']}"
                if "gust_mph" in item:
                    amount = f" · {speed(item['gust_mph'] / MPH)} {item['method']}"
                lines.append(
                    f"  {at(item['observed_at'])} {item['event']}{amount} · "
                    f"{distance(item['distance_km'])} {item['bearing']} · issued {at(item['issued_at'])}"
                )
            if len(local_reports["items"]) > 8:
                lines.append("  More reports in JSON.")
    storms = feeds["storm"]
    if storms["status"] in ("available", "partial"):
        lines.append(
            f"NOAA ProbSevere · scan {at(storms['valid_at'])} · storm-wide through "
            f"{at(storms['valid_until'])} · no point probabilities or tornado confirmation"
        )
        if not storms["storms"]:
            lines.append(
                "No tracked storms met the proximity screen. Severe weather is still possible."
            )
        if storms["status"] == "partial":
            lines.append("Some storm data could not be read.")
        for storm in storms["storms"]:
            p = storm["storm_probability_pct"]
            lines.append(
                f"Storm {storm['id']} · edge {distance(storm['scan_gap_km'])} at scan · "
                f"hail ≥1 in {p['hail']:g}% · wind ≥50 kt {p['wind']:g}% · tornado {p['tornado']:g}%"
            )
            indicators = storm.get("radar_and_satellite", {})
            parts = []
            for key, unit in (
                ("composite_dbz", "dBZ"),
                ("estimated_max_hail_in", "in estimated hail"),
                ("glm_flashes_5min", "GOES flashes/5 min"),
                ("satellite_growth_pct_per_min", "%/min cloud growth"),
            ):
                if key in indicators:
                    parts.append(f"{indicators[key]:g} {unit}")
            if parts:
                lines.append("  Storm features · " + " · ".join(parts))
            trial = storm.get("terrain_trial")
            if trial:
                delta = trial["projected_elevation_change_m"]
                height = f"{round(delta / 0.3048):+d} ft" if usa else f"{delta:+d} m"
                lines.append(
                    f"  Research · terrain change under projected storm center in 24 min {height}"
                )
            regional = storm.get("regional_track")
            if regional:
                timeline = " · ".join(
                    f"+{s['lead_min']}m {distance(s['edge_gap_km'])}"
                    for s in regional["edge_projection"]
                )
                lines.append("  Experimental projected edge distance from target · " + timeline)
            motion = storm["experimental_motion"]
            if motion:
                lines.append(
                    "  Experimental straight-line track · closest edge "
                    + distance(motion["min_gap_km"])
                    + " · track may change"
                )
    else:
        lines.append(f"Storm-specific hail, wind and tornado guidance {storms['status']}.")
    radar = feeds.get("radar", {})
    if radar.get("status") == "available":
        peak = radar["peak_within_3km_dbz"]
        observed = f"peak {peak:g} dBZ" if peak is not None else "no echo value"
        lines.append(f"MRMS at {at(radar['valid_at'])} · {observed} within 3 km")
        if radar["projection"] == "two_motion_estimates":
            for dbz in ("25", "40", "50"):
                first = [t["first_echo_min_by_dbz"][dbz] for t in radar["tracks"]]
                if any(x is not None for x in first):
                    estimates = " and ".join(
                        "no crossing" if x is None else f"+{x} min" for x in first
                    )
                    lines.append(f"  {dbz} dBZ · projected first echoes {estimates}")
            lines.append("  Echo timing is experimental. Ground conditions may differ.")
        else:
            lines.append("  Insufficient evidence for reliable echo motion.")
    elif radar.get("status") and radar["status"] != "unsupported":
        lines.append("Direct radar · " + radar["status"])
    if report["history"]:
        h = report["history"]
        if h["recent"]:
            lines.append(f"On site at {at(h['latest_at'])} · {readings(h['recent'])}")
        elif h["latest_at"]:
            lines.append("Last on-site reading over 30 minutes old, excluded from current conditions.")
        lines.append(
            f"History · {h['observations']} readings · temperature {h['temp_c']['state']}"
            f" ({h['temp_c']['pairs']} pairs) · gust {h['gust_mps']['state']}"
            f" ({h['gust_mps']['pairs']} pairs)"
        )
        if h.get("similar_hours"):
            values = [speed(e["next_hour_observed_peak_mps"]) for e in h["similar_hours"]]
            lines.append(
                "Past peak gusts after similar readings (examples only) · " + ", ".join(values)
            )
    region = report.get("region", {})
    if region.get("area_elevation_m") is not None:
        meters = region["area_elevation_m"]
        display = f"{round(meters / 0.3048):,} ft" if usa else f"{meters} m"
        lines.append(
            f"Regional pilot · {region['reference']} · USGS area elevation at target ≈ {display}"
        )
    s = feeds["station"]
    records = feeds.get("surface", {}).get("stations", [])
    if records:
        for record in records[:4]:
            lines.append(
                f"METAR {record['id']} · {distance(record['distance_km'])} away · "
                f"{at(record['observed_at'])} · {readings(record)}"
            )
    if s["status"] == "available" and s["station"] not in {r["id"] for r in records[:4]}:
        lines.append(
            f"NWS station {s['station']} · {distance(s['distance_km'])} away · "
            f"{at(s['observed_at'])} · {readings(s)}"
        )
    for shared in report["community"]["stations"]:
        if shared["recent"]:
            lines.append(
                f"Unverified {shared['station']} · approx. {distance(shared['approx_km'])} · "
                f"{at(shared['latest_at'])} · {readings(shared['recent'])}"
            )
    model = feeds["model"]
    if model["status"] == "available":
        lines.append("Open-Meteo · 15-minute periods, possibly interpolated")
        for row in model["rows"]:
            condition = CODES.get(row["wmo"], "condition unknown")
            mark = "*" if row["partial_bin"] else ""
            lines.append(f"{at(row['start'])}–{at(row['end'])}{mark}  {condition} · {readings(row)}")
        if any(r["partial_bin"] for r in model["rows"]):
            lines.append("* Partial overlap. Readings refer to the full source period.")
    else:
        lines.append("15-minute forecast unavailable.")
    for item in feeds["hourly"].get("rows", []):
        lines.append(
            f"NWS {at(item['startTime'])}–{at(item['endTime'])} · {item['shortForecast']} · "
            f"{item['temperature']}°{item['temperatureUnit']} · "
            f"{item['windDirection']} {item['windSpeed']}"
        )
    if report["status"] == "no_full_forecast":
        lines.append("No complete live forecast for the next hour.")
    if report.get("history_error"):
        lines.append("History unavailable. This briefing was not saved.")
    lines.append(report["instructions"])
    lines.append(report["credits"])
    return "\n".join(lines)
