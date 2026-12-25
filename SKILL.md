---
name: nowcast60
description: Refresh a one-hour weather briefing for a location or private site, compare local measurements and report hail, wind, tornado guidance and official warning coverage.
---

# Give an updated 60-minute forecast

Use this workflow with an agent that can run Python or invoke the NowCast60 MCP tools. Do not depend on memory of a previous forecast.

## Choose the target

1. Reuse a saved site ID only when the user clearly selected it. If they give a place or coordinates, use those for a one-time request. Ask for a region or coordinates if ambiguous. Never infer a precise location from the IP address.
2. For a new recurring site, ask for a short private ID and a place or decimal coordinates. Country and preferred units help. Explain that the location goes to weather services and that a named profile keeps history on this computer. Use the confirmed location. A town center can be several miles from a rural station.
3. Observations are optional. A station reading needs a timestamp with offset, the site, the measurement and its unit. Verify the interval for gust, hail and precipitation. Missing means unknown. Record only observations supplied by the user or their authorized instrument. Separate monitored negatives from missing reports.

## Run once per request

From the repository root use one of these commands with the actual arguments. Use argument arrays or a tool call, never splice free-form text into shell code.

~~~sh
python -m nowcast60 now "Newell, SD" --json
python -m nowcast60 init home "44.7147,-103.4207" --country US
python -m nowcast60 forecast home --json
python -m nowcast60 history home
~~~

Alternatively call MCP tool forecast60 with a site or location. For private writes use initialize_site and record_observation only when requested. The other tools are local_history and shared_station. See [the agent guide](docs/agents.md). Do not sign a user up for periodic checks or send messages.

## Respond in this order

- Give the resolved place, local start and end, and time zone. Lead immediately with official warnings, issuing authority, expiry and protective instructions. If an alert is stale or unverified, say so next to the alert. Never wait for a model, radar debris or a witness to corroborate a warning. Never downgrade one.
- State which alert and storm sources were checked and which were missing. For international locations also check the appropriate national or local warning service if you have web access. Cite it separately with its issue time. Explicitly say when that check is unavailable. An empty storm screen, stale data, an unsupported area and a low probability cannot establish safety.
- Summarize likely changes over the hour, including wind and peak gust, precipitation and temperature. Use the requested units. JSON measurement keys have explicit units, independent of display preferences. Keep partial provider bins labeled. Never sum partial bins as an exact one-hour total. Keep observed readings separate from model samples.
- Give hail, damaging wind and tornado guidance separately. The percentages belong to an entire storm from the scan timestamp through valid_until. Never apply them to an address, combine storms as independent events, or call a rotation signal a confirmed tornado. Describe motion as an uncertain projection. Show the original gust along with any local adjustment.
- Mention on-site measurements and their ages. Nearby NWS stations and community stations have different locations. Shared reports are unverified. Describe past examples as past examples. Do not turn a count of reports into an event probability.
- Include source links, freshness, attribution and any limitations. State if a named location's history failed to save. A single request ends with one snapshot.
- On exit 3, read the JSON for warnings and partial information even though a full forecast was unavailable. Exit 2 means an input or execution problem. Do not reuse a stale forecast in either case.

## Newell regional pilot

Use newell-sd when the user requests the public Newell, South Dakota point. Preserve a supplied point or saved site. The regional profile activates within 80 km of town. Use feeds.local_reports for time-stamped NWS observations, including method, distance and bulletin time. Never present an earlier report as an active warning or a confirmation at the site. Empty results cannot exclude hazards. In feeds.storm compare regional_track samples at 15-minute intervals from window_start against experimental_motion and the radar scenarios. Flag disagreement. A zero gap means the point lies inside the projected outline. No exact arrival time is implied. The region archive and terrain_trial are research context only. Never use either to change risk estimates. See [the local study](docs/newell.md).

## Interpret the additional evidence

- feeds.surface contains nearby METAR observations in SI units. Check distance, age, elevation and flow direction. An airport can also be the NWS observation site. Count it once.
- feeds.station_comparison explains which readings support trial_temp_c and trial_wind_mps. These are experimental alternatives. Never stack them with local adjustments. Inspect history.skill_by_lead for paired performance and sample counts.
- In feeds.storm, radar_and_satellite and evidence_change are storm features already used by NOAA. Keep estimated maximum hail, GOES lightning and cloud growth distinct from local observations. Check the scan time and the remaining part of its one-hour window.
- feeds.radar contains optional direct radar sampling. Give the latest scan time, the time of the request and any differences between projected tracks. Convert minute offsets from window_start, including a zero offset. Null means no crossing projected for that scenario. Missing data or conflicting motion mean no usable projection. Neither dBZ nor a track provides a gust countdown.
- Use [the field guide](docs/field-guide.md) to interpret the calculations. When running from a ZIP, use the archive path in place of -m nowcast60 and read START_HERE.md.

## If code execution is unavailable

Use [the web-only procedure](docs/agents.md#web-only-fallback) if you can fetch fresh sources. If neither live tools nor current source documents are available, explain the gap, direct the user to official warnings and request timestamped data. Never claim the local database was updated if the host cannot persist it.
