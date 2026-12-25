# Community station data

This folder starts empty of weather reports. Submit real, authorized data through the [contribution workflow](../CONTRIBUTING.md). The directory holds approximate public station metadata and monthly observation CSVs. Never add a private database here.

Use one directory per station under its country code. For example the two files for a single month might be US/hills-west/station.json and US/hills-west/2025-07.csv. Metadata has exactly these five fields.

~~~json
{
  "schema": 1,
  "station": "US/hills-west",
  "latitude": 44.71,
  "longitude": -103.42,
  "method": "mixed"
}
~~~

Choose manual, instrument or mixed. Use at most two decimal places for coordinates. CSV files use the complete header below and canonical UTC timestamps ending in Z. Sort by time, oldest first, without duplicates. Limit each file to 4 MB. Missing measurements stay blank.

~~~csv
observed_at,temp_c,wind_mps,gust_mps,wind_deg,pressure_hpa,humidity_pct,precip_mm,hail_mm,tornado
~~~

See the [field definitions](../docs/data.md). Use plain decimal numbers and only the accepted tornado labels. Submit corrections with an explanation. Never paste code, formulas, free-text messages, secrets or links in these files.

From the checkout run the following commands, replacing the example station with an existing one.

~~~sh
python -m nowcast60 validate
python -m nowcast60 station US/hills-west
~~~

A forecast searches the local checkout for stations within 80 km, showing up to five with fresh reports first. Only readings up to 30 minutes old are treated as recent. Git is useful for exchanging records and often too slow for live warning decisions. All shared data remain separate from private calibration. The station command summarizes the complete monthly record, including sample counts and reported extremes.
