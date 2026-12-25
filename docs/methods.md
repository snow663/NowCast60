# Forecast and verification methods

See [the field guide](field-guide.md) for the additional METAR, satellite, direct radar, verification and API features in version 0.2.

## Scope

NowCast60 assembles a single 60-minute briefing from existing forecasts, observations and storm guidance on each request. It uses NOAA's trained storm models where available. The local calculations are statistical comparisons and a simple motion extrapolation. No new tornado detector was trained or validated. Treat the results as experimental planning information and [follow official warnings immediately](https://www.weather.gov/safety/tornado-during).

## The requested window

The start is the UTC time of the request after the point has been resolved. The end is exactly 3,600 seconds later. Local times include the time-zone offset, including across daylight saving changes. Forecast issuance is recorded separately after retrieval. Check the fresh data time stamps against a trustworthy system clock.

[Open-Meteo](https://open-meteo.com/en/docs) supplies the point forecast. The tool uses the 15-minute series. Hourly values may be interpolated, including outside areas where high-resolution models are available. A request at 12:07 spans the last eight minutes of the period ending 12:15, three full periods, and the first seven minutes of the period ending 13:15. Only the overlap is displayed. Source values are unchanged. Temperature and wind refer to the source sample time. Gust and precipitation refer to the entire preceding source period. Do not add both edge accumulations to get an exact rolling total.

The model response must have the expected units, an appropriate grid point and consecutive samples covering the full interval. A current valid-time series does not guarantee a freshly run model. No exact model run time is provided. Missing values stay unknown.

## Official alerts and observations

US point alerts are requested separately from [NWS hourly guidance and stations](https://www.weather.gov/documentation/services-web-api). The tool checks the two closest returned stations and uses the first usable observation within 80 km and 75 minutes. A distant station may experience different conditions. Its data never serve as ground truth at the private site. The alert timestamp is flagged when more than 15 minutes old. Any potentially active warning is still displayed. A stale, failed or empty feed cannot rule out danger.

US feeds are selected using country information, coarse geographic screening and NWS point metadata. Near borders, coastlines, territories or an uncertain country, verify jurisdiction with the local authority. The NWS hourly fallback requires periods covering the hour and a forecast update within 12 hours. Non-US warnings require another source. The [WMO Severe Weather Information Centre](https://severeweather.wmo.int/) can help locate relevant warnings.

## Storm evidence

[ProbSevere v3](https://cimss.ssec.wisc.edu/probsevere/ps/) estimates the chance that a tracked thunderstorm produces a hazard in the hour after its scan. Severe hail is at least one inch in diameter. Severe convective gusts begin at 50 knots, about 58 mph. The tornado output is a probability. A storm may affect only a small area, change shape or decay. Coverage is limited to the contiguous US.

The tool checks the [public NCEP index](https://mrms.ncep.noaa.gov/ProbSevere/PROBSEVERE/) for a scan no older than 10 minutes and looks for an earlier scan about six minutes before it. The [file specification](https://cimss.ssec.wisc.edu/probsevere/wp-content/uploads/sites/29/2025/11/ProbSevere_v3_FileDescription.docx.pdf) describes the storm polygons and percentages. A scan several minutes old has less than 60 minutes left in its probability window. The last part of the requested hour can extend beyond that guidance.

- Nearby storms have an outer polygon within 80 km of the target at scan time. Boundary distance uses a local flat-earth approximation.
- Two valid scans 3 to 12 minutes apart with the same object ID permit a change in probability in percentage points. The experimental projection estimates centroid motion from those two polygons. It rejects speeds over 160 km/h, translates the latest footprint unchanged and samples its distance every two minutes through the requested hour. It includes other objects projected within 20 km. These are screening choices, not validated alert thresholds.
- Centroid shifts can result from growth, mergers and splits. A nearby storm can produce damaging weather outside the tracked polygon. The projection is not an arrival promise. Missing motion data leave nearby current-scan objects visible.
- Hail, wind and tornado probabilities cannot be added, multiplied together or assigned to an address. A model value of zero can be rounded. Do not treat it as a guarantee. Only official warning details or reliable observations can establish reported confirmation.

## Local checks

The application stores the first forecast received before the start of each complete 15-minute source period with an endpoint within the requested hour. Later refreshes do not overwrite that target. Verification joins site measurements by exact endpoint. No observation is imputed. Off-grid readings are still available as local context.

Temperature and gust are evaluated independently on the last 90 days. The most recent third of UTC days, with a minimum of three, is reserved for checking the candidate. At least eight separate days, 20 training pairs and 12 later test pairs are needed per variable. The offset is the median observed minus predicted value on earlier days, bounded to ±3 °C for temperature and 0 to +5 m/s for gusts. Gust adjustments are deliberately one-sided. The raw value stays visible. The tool applies the estimate only if mean absolute error on the later data declines by at least 5% and at least 0.1 in native units. This check is repeated as records change. It is not a guarantee of future skill. These thresholds are project defaults. No local offsets modify hail or tornado probabilities or warnings.

If enough measurements exist, up to five prior days with similar readings illustrate past gusts. The search uses the same site over the preceding 730 days, at least 24 hours earlier, within two hours of the current UTC time of day. Absolute differences must be within 3 °C, 3 m/s, 45° of wind direction and 5 hPa. It ranks by the sum of squared differences normalized by those limits, retaining the closest complete match per UTC day. Each requires four following quarter-hour gust readings. Fewer than three days yield no examples. These comparisons omit atmospheric structure and seasonality. They cannot be used to infer severe-weather probabilities.

## Reproducible checks

~~~sh
python -m unittest discover -s tests -v
python -m nowcast60 validate
~~~

These synthetic tests check data handling and failure behavior. They do not measure actual forecast skill. To evaluate that separately, preserve time-stamped forecasts and observations including uneventful days. Compare raw and adjusted errors on later days. For severe events examine missed events, false alarms and warning time at a fixed spatial scale. Do not score a storm-level probability as a point prediction.
