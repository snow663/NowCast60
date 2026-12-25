# Newell, South Dakota · regional pilot

Ask a chat with Python and internet access to **“Update Newell for the next hour. Start with warnings. Show me how close each storm could get, recent hail or wind reports, tornado guidance and gaps in the data.”** The public preset is the town reference point at 44.7147° N, 103.4207° W. A private site uses the coordinates you give it. Coordinates go to weather providers. A forecast is a snapshot, with no ongoing monitoring.

~~~sh
python -m nowcast60 now newell-sd
python -m nowcast60 now newell-sd --json
python -m nowcast60 region newell-sd
~~~

The third command is offline and returns the archive and scores only. For a ZIP upload, replace the two arguments "-m nowcast60" with the ZIP filename. See [the chat guide](chat.md) or START_HERE.md inside the ZIP. A private site initialized as described in the [README](../README.md) picks up regional features automatically if it falls within 80 km (49.7 mi) of town. The active region never changes the point used for model queries, station distances, alerts, radar sampling or the local database. The same rule applies to the HTTP and MCP adapters.

## How to read a briefing

1. **Follow official warnings.** Each NOAA ProbSevere probability applies to a storm over the hour after its scan. It cannot confirm a tornado at ground level or give the chance of hail hitting a particular house.
2. **Check the motion.** The original short track uses a prior scan near six minutes earlier. When a matching ID is available about 12 minutes earlier, regional_track also gives distances to the projected outer edge at 0, 15, 30, 45 and 60 minutes from the request. It includes scan age. Zero means inside the projected outline. Check for disagreement between the two paths and the direct MRMS radar scenarios. Wind can arrive outside the outline. Changing direction, growth, splitting and dissipation can invalidate either projection.
3. **Check reports on the ground.** The new local_reports feed queries NWS Rapid City bulletins via Iowa State for hail, thunderstorm gusts, wind damage and tornadoes within 80 km of the requested point over the preceding 90 minutes. Each item includes event time, bulletin time, approximate direction and distance. Gusts and hail keep measured or estimated qualifiers when provided. Reports may arrive late, be revised or be absent. Only reports issued by request time are shown. Some areas near the edge are covered by other offices. These reports never replace the point alert check.
4. **Check the site.** The area elevation comes from USGS 3DEP. Station offsets in meters describe how much higher or lower an airport is than the surrounding terrain at the requested point. The tool applies no automatic temperature or wind adjustment based on elevation. Use on-site observations with timestamps to verify conditions at your location.
5. **Keep research separate.** The terrain_trial record gives the elevation change along a projected storm-center path over 24 minutes from the scan. When sufficiently similar examples exist, it lists the radar changes of five historical tracks on different days. Those values do not modify any weather forecast, severity probability or warning.

## What the historical record covers

The pilot uses [NWS Local Storm Reports archived by Iowa State](https://mesonet.agron.iastate.edu/request/gis/lsrs.phtml) from office UNR, April 1 through October 31 UTC in 2021–2026. It combines duplicates at the same time, coordinates and report type, retaining the largest magnitude. The radii below are cumulative, measured from the public Newell point. A storm day runs from noon UTC to the following noon.

| Radius | Reports | Storm days | Hail ≥1 in | Thunderstorm gust ≥58 mph | Wind damage | Tornado |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 km | 67 | 29 | 23 | 16 | 5 | 0 |
| 45 km | 429 | 102 | 90 | 133 | 11 | 2 |
| 80 km | 1,569 | 205 | 393 | 398 | 31 | 3 |

Report totals include smaller or unspecified hail and gusts. A single storm can produce many reports. Some locations have much better reporting coverage than others. Three tornado reports in the full archive provide far too little evidence to train a local tornado model. No missing report is labeled as a non-event.

### Did motion place storms closer to reported events?

For each eligible 2026 window, use the first two scans, about 12 minutes apart. Set the issue time five minutes after the second scan. Both inputs must have been produced and archived by then. Look at qualifying event locations in the following hour. Compare the distance from each location to the nearest matching storm outline held still or moved to the event time. Zero distance includes the interior. Both methods use the same tracked storms within 250 km at scan time. A missing track counts against both.

| Later report | Reports | Within 20 km with a stationary outline | Within 20 km with projected motion |
| --- | ---: | ---: | ---: |
| Hail ≥1 in | 22 | 20 | 21 |
| Gust ≥58 mph | 39 | 8 | 19 |
| Thunderstorm wind damage | 4 | 0 | 4 |
| Tornado | 0 | — | — |
| Total | 65 | 28 | 44 |

The comparison used 36 windows with 65 qualifying reports on 23 storm days. One report had no usable track. This is a retrospective geometry check. It considers any qualifying storm nearby at the event time, without attributing the event to a particular storm. The live screen also filters by proximity and samples the path at discrete times. **This test cannot estimate false alarms, forecast accuracy at an address, warning lead time or tornado detection performance.** Many windows were selected because there was a report. Reports in the same storm are correlated.

### Did elevation improve intensity prediction?

We predict the change in storm composite reflectivity (COMPREF in dBZ) about 24 minutes after a scan, conditional on the same storm ID remaining trackable. Scores are mean absolute errors. Smaller is better.

| Method | Per track | Each storm day weighted equally |
| --- | ---: | ---: |
| Hold intensity steady | 4.333 | 4.541 |
| Match past weather alone | 4.725 | 5.199 |
| Match past weather and terrain | 4.525 | 4.815 |

Adding terrain beat the weather-only comparison on four of seven test days. Holding intensity steady was better on average than either comparison. **Keep terrain in research mode.** Reflectivity changes alone cannot establish surface hail size, gust speed or a tornado. The test is small, includes only one season of tracks and excludes storms that could no longer be followed.

## Reproduce the work

Use the repository checkout. The optional radar dependencies include Pillow for the elevation TIFF. The cache must be outside the checkout. Raw products take roughly 180 MB. The default comparison leaves tracked files unchanged.

~~~sh
python -m pip install -e ".[radar]"
python -m tools.build_newell --download
python -m tools.build_newell
python -m unittest discover -s tests -v
python -m nowcast60 validate
~~~

The builder compares the result with the committed pilot and the separate holdout file. It records a SHA-256 digest of the source files, excluding the daily listings. Upstream archives and end-of-season reports can change. Review differences before using --write to replace the derived files. The tests recompute the intensity scores from the compact records without network access. The portable ZIP excludes the holdout and all raw records.

- **Selection.** In 2026, take the first report each storm day of hail ≥1 inch, gust ≥58 mph, thunderstorm wind damage or tornado within 80 km of town. Add 18 weekly checks starting June 1 at 00 UTC, skipping duplicate storm days. This gives 26 report windows and 13 extra windows. Select the nearest [NOAA MRMS](https://registry.opendata.aws/noaa-mrms-pds/) [ProbSevere v3](https://cimss.ssec.wisc.edu/probsevere/) scan within 100 seconds of each 12-minute step from 36 minutes before to 36 minutes after the anchor. All 273 scans were located. Exclude the entire August 11 storm day used for [earlier development](field-guide.md) from both tests. Use reports for selection and comparison only.
- **Time order.** Use the first eligible pair per storm day and ID. Require unique IDs in each scan, spacing of 10–14 minutes and centroid speeds at most 160 km/h. Require both input files to be available no later than five minutes after the second scan. Future scans never enter the predictors. Later truth requires continuity through approximately +12 and +24 minutes, with the final time within two minutes of +24. Report lost IDs separately. An ID match cannot rule out a merger.
- **Terrain.** Use the [USGS 3DEP elevation service](https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer) covering 105° to 101.8° W and 43.4° to 46° N. Average complete 4×4 pixel blocks to about 3 × 4 km, then interpolate between cell centers. For intensity matching the current centroid must fall within 100 km of Newell. Both that centroid and its projected position must lie inside the grid. The grid is too coarse for a rooftop elevation.
- **Matching.** Find the closest example per earlier training day by scaled Euclidean distance. The first four inputs are current dBZ, 12-minute change, MESH in inches and speed in km/h. The terrain version adds current area elevation and projected elevation change in meters. Scales in order are 10, 8, 1, 40, 400 and 200. Average changes on the five closest days. Live examples require April–October, a date after the training period and a fifth distance no greater than 3. The scores include all 24 test cases, including one outside this display limit.
- **Split.** Train on 40 complete tracks on 15 storm days before August 1. Another 38 eligible tracks lacked later IDs. Test on 24 complete tracks on seven subsequent storm days. Another 16 eligible tracks lacked later IDs. Keep test outcomes outside the runtime package. The separate report-proximity check spans both periods and uses no fitted model.

## Next local experiment

Log forecasts at fixed intervals across entire days, including quiet weather. Pair them with timestamped on-site wind and hail observations, explicit monitored negatives and instrument uptime. Compare raw guidance, projected tracks and a candidate adjustment on the same future storm days at 15, 30, 45 and 60 minutes. Track missed events, false alarms, time errors and coverage separately. Use fresh dates for any model tuned after this study. Keep private histories outside Git and share only selected records through the [contribution process](../CONTRIBUTING.md).
