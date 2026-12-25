# Site records and observation format

## One site per measuring location

The default path is ~/.nowcast60/SITE.sqlite3. Each site stores its resolved coordinates, observations, complete briefing snapshots and forecast targets. Use a new site ID after a move or a material change in sensor exposure. The database is local and unencrypted. The application creates new databases with owner-only permissions where the operating system supports them. Use an appropriate private directory and local access controls.

To transfer your history, stop clients using that site, copy the closed database to another private NOWCAST60_HOME, then use the same site ID. A new checkout alone contains no private history. Back up the database before altering it. Use only databases from trusted sources.

## Record your own observations

Use a CSV with a header, one row per time, and at least one measurement or report. A JSON observation uses the same field names. Use an explicit UTC offset or Z. Omit unmeasured fields or leave them blank. Zero is a measurement. Temperature in the examples uses a period for the decimal separator.

| Key | Meaning |
| --- | --- |
| observed_at | ISO 8601 timestamp including time zone, whole seconds, at the end of the measurement interval |
| temp_c or temp_f | Air temperature in °C or °F at that time |
| wind_mps or wind_mph | Wind speed at observation time |
| gust_mps or gust_mph | Maximum gust over the preceding 15 minutes |
| wind_deg | Direction the wind comes from, degrees clockwise from true north |
| pressure_hpa | Station pressure in hPa. Stay consistent about height and reference. |
| humidity_pct | Relative humidity from 0 to 100 |
| precip_mm or precip_in | Precipitation total over the preceding 15 minutes, not a running gauge total |
| hail_mm or hail_in | Largest observed hailstone diameter over the preceding 15 minutes |
| tornado | During that interval use not_seen for active observation with no sighting, reported for a report or confirmed for independent official confirmation. Leave blank when unknown. |

A reported confirmation is a contributor's claim. Its presence in the database does not independently verify the event. Never insert a predicted value as an observation. Do not infer a zero from the absence of reports. Use the same sampling method for comparisons.

Timestamps are normalized to UTC. A repeated identical record is ignored. A conflicting record at the same time or a bad row rejects the entire batch. If you have multiple readings at one time, combine the available fields into one row before importing. No automatic replacement or deletion occurs.

The [metric example](../examples/observations.csv) and [US example](../examples/observations-us.csv) are alternative **synthetic** logs. Test one in a disposable profile. Do not publish examples or merge them into real measurements.

~~~sh
python -m nowcast60 init demo "40,-100" --country US
python -m nowcast60 import demo examples/observations.csv
python -m nowcast60 history demo
~~~

## How local history gets used

An on-site reading up to 30 minutes old appears separately from the model. If temperature, wind speed, direction and pressure are present, the tool also searches for similar hours with measured follow-up gusts. These are descriptive comparisons.

For correction tests, supply quarter-hour endpoint readings, such as 18:00, 18:15, 18:30 and 18:45 UTC. Forecast at least 15 minutes before the measurement and no more than 60 minutes before it. Additional requests do not duplicate verification targets. A site can have a long observation archive and zero paired forecasts. See [methods](methods.md) for the holdout rules.

When a user asks for an update with new measurements, record the measurements first, then run forecast. To contribute selected station months, see [the public data workflow](../CONTRIBUTING.md).
