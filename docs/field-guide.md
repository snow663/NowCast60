# How the point forecast works

## What makes a local improvement measurable

Start with a precise latitude and longitude. A model grid cell, an airport and the actual yard can experience very different conditions. The tool keeps their observations separate. A local prediction earns credibility by reducing errors on later measurements at the requested site. Giving a point to several services does not by itself increase their spatial resolution.

**Ask about the next hour.** Each request fetches fresh sources. It is a snapshot, not a push-alert service. Keep official warning channels enabled.

## Surface measurements

The [Aviation Weather Center](https://aviationweather.gov/data/api/) provides worldwide METAR airport observations. Within a bounding box we keep up to eight reporting stations within 90 km and 75 minutes. The list favors proximity and freshness. Missing gusts are unknown. Station changes come from the same station 15–65 minutes earlier. A station tagged with positive flow alignment has winds blowing toward the target. Local wind direction is only a weak clue about which air is approaching. A thunderstorm can move in a different direction.

The station trial answers a specific question. How far off is the model at each measuring station **at the time the reading was made**? A second [Open-Meteo](https://open-meteo.com/en/docs) request samples the background model at those coordinates. We interpolate between adjacent 15-minute samples, rejecting time extrapolation and model grids farther than 30 km from the station. These are contemporaneous background estimates. They cannot stand in for a forecast archived hours earlier.

- Use station readings at most 45 minutes old. Weight their observation-minus-model differences by exp(−age in minutes / 35 − distance in km / 35), multiplied by 1 plus 0.4 times wind alignment. An optional on-site reading up to 30 minutes old starts at four times the base weight.
- Without an on-site match for the variable, require at least two reporting stations, total weight of at least 0.25 and an error range no wider than 5 °C or 5 m/s. Otherwise abstain. Temperatures and sustained wind are screened separately.
- Clip individual errors to ±4 and the weighted mean to ±3 in native units. Multiply by the smaller of one and total weight. Fade this offset exponentially over a 40-minute time scale. The trial does not adjust gusts, hail or tornado probabilities.
- Compare the **trial**, **private history adjustment** and **raw provider forecast** side by side. These share information. Do not add offsets together or call their agreement independent confirmation. Sparse networks, inversions, terrain, differing exposure and rapid frontal changes can defeat a correction.

The trial is experimental. Its thresholds are engineering defaults. The model does not automatically replace raw guidance with this candidate.

## Radar and satellite evidence

The [ProbSevere specification](https://cimss.ssec.wisc.edu/probsevere/wp-content/uploads/sites/29/2025/11/ProbSevere_v3_FileDescription.docx.pdf) describes the NOAA fields exposed here for contiguous-US storms. The tool reads storm-wide MRMS radar attributes and derived satellite measurements including GOES lightning counts, normalized cloud growth and intense convection estimates. Changes are differences between matched storm IDs. These inputs already contribute to ProbSevere. The hail size estimate is a storm maximum aloft. It is not a measurement at the site. Neither rotation nor a tornado probability proves ground contact.

The optional direct radar module uses [NOAA MRMS composite reflectivity](https://registry.opendata.aws/noaa-mrms-pds/) and [operational product definitions](https://www.nssl.noaa.gov/projects/mrms/operational/tables.php). Install the radar extra in the checkout. The chat ZIP uses the module automatically when NumPy and Pillow are already installed. It downloads three national composite grids per refresh, often several megabytes each. Set NOWCAST60_RADAR=off to conserve bandwidth. Base forecasts remain available if this module cannot run.

1. Reject outdated, malformed or unsupported grids. Decode the packed 1 km CONUS reflectivity fields. Sample a 301 km square on a grid centered at the target, treating missing coverage differently from no echoes.
2. Estimate motion twice by correlating echo patterns in consecutive scans roughly six minutes apart. Emphasize returns over 20 dBZ and locations near the target. Skip projections with too few echoes, weak correlation, unreliable motion or unobserved path segments. The two estimates share a scan.
3. Shift the latest field along each estimated velocity, accounting for its age. Report the first projected minute with a 25, 40 or 50 dBZ echo within 3 km. Zero refers to the estimated current footprint. Null means no crossing was projected on that track. The two results are scenarios, not confidence limits.

The method assumes echoes persist and move together. Growth, decay, terrain, wind shifts and multiple storm motions can break that assumption. Reflectivity is measured in the atmosphere. It cannot specify surface arrival, hail size at the point, gust speed, or tornado occurrence.

## Reproduce a real case

On August 11, 2026 the [NWS Rapid City event review](https://www.weather.gov/unr/2026-08-11) reported a 111 mph gust 13 miles northeast of Newell, South Dakota, at 6:51 p.m. MDT. The [archived local storm reports](https://mesonet.agron.iastate.edu/geojson/lsr.php?wfos=UNR&sts=202608120000&ets=202608120200) place it near 44.82° N, 103.21° W. This is a reported point rounded to hundredths of a degree.

~~~sh
python -m pip install -e ".[radar]"
python -m tools.replay_newell
~~~

The replay uses NOAA object-store modification times as an availability check. It freezes input at **6:33 p.m. MDT** (00:33 UTC on August 12). The last available input scan was at 6:30:40, with a 38.5 dBZ maximum within 3 km. The two tracks projected first 50 dBZ echoes at 6:38 and 6:40. Later scans showed 45.5 dBZ at 6:34:40, 46.0 at 6:36:40 and **52.0 at 6:38:42**. That is the first later scan above threshold, not an exact onset time. The gust was reported over 12 minutes later. The replay never predicted 111 mph.

This selected case is a reproducibility check. It cannot establish a general improvement, a warning lead time, or superiority to NWS forecasts. It is no longer an unseen case for future tuning. Retain it as a regression test.

## Test whether the improvements hold up

Named sites keep the estimates issued before each observation. In the history output, skill_by_lead compares each method against the simultaneous raw forecast on the **same** measurements in the last 90 days. Forecast horizons are grouped into four 15-minute bands. At most one forecast per method, target, variable and band is scored. Positive error_reduction means lower mean absolute error in °C or m/s. Missing reports never become zeros. Pairs on the same day or across lead times can be dependent.

The next research step is a preregistered comparison across unseen storm days and ordinary days. Freeze a model version and run it alongside raw model guidance and persistence on fixed schedules. Verify wind gusts against instrument maxima, hail against ground observations with explicit sampling coverage, and confirmed tornadoes against independent reports at a defined spatial scale. Measure false alarms and misses alongside time gained, and stratify by terrain, range to radar and reporting density. Reserve entire storms and regions for evaluation. The current scorecard does not validate hazard probabilities or automatically train a new severe-weather model.

## Android and other clients

The bundled HTTP adapter is a local single-operator prototype for an eventual client. It has no public endpoint. The default CLI requires no key. Install the API extra, set NOWCAST60_API_KEY to a randomly generated private token with at least 32 ASCII characters through the service's secret configuration, and start with the commands below. Keep the secret out of the checkout, chat, APK, URLs and logs.

~~~sh
python -m pip install -e ".[api,radar]"
python -m nowcast60.api
~~~

The service binds to 127.0.0.1 on port 8765. The schema is at /openapi.json. A client sends an Authorization header using the Bearer scheme and a JSON body to POST /v1/forecast. A 200 response may contain incomplete weather coverage. Inspect the status of every source and relay active warnings even when forecasts fail.

~~~json
{"latitude": 44.7147, "longitude": -103.4207, "country": "US", "units": "us"}
~~~

This endpoint takes coordinates only. It has no site-history tools. The server contacts upstream services with the point and sees the request. For a mobile deployment use HTTPS, user-scoped authentication, revocation, rate limiting, caching for shared regional data and a clear location retention policy. Keep provider credentials server-side. A shared key in a distributed app would be extractable. Follow [Android security guidance](https://developer.android.com/privacy-and-security/security-tips) and review provider licenses before commercial use.
