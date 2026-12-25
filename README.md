# NowCast60

**Ask for the next hour at a place you care about.** NowCast60 gives an AI agent or a person a fresh forecast, local observations, and separate guidance for hail, damaging wind and tornadoes where available. Each user can build a private site history and contribute selected measurements to this repository.

> Use [NowCast60](https://github.com/snow663/NowCast60) to update the next 60 minutes for Newell, South Dakota. Lead with warnings. Tell me when conditions may change, what the nearby storms are doing and which observations are missing.

After setting up a saved site, just ask **“Update the next hour for home.”** The agent needs to be able to run the code with internet access or use the optional MCP server. Start with [the agent instructions](SKILL.md). There is also a [web-only fallback](docs/agents.md#web-only-fallback).

**Act on official warnings immediately.** This experimental tool runs on request. It does not monitor storms between requests, send warnings or confirm tornadoes. No local accuracy or extra warning time is guaranteed.

## Hand it to a chat

Give your assistant [the chat guide](docs/chat.md) and your chosen location. For a single runnable upload, build the portable archive from this checkout. A chat with Python and outbound web access can run it directly. A browsing-only chat can follow the manual path in START_HERE.md.

~~~sh
python -m tools.build_chat
python dist/NowCast60-Chat.zip now "Newell, SD"
~~~

The archive contains source, instructions and examples. It excludes keys, databases and community submissions. Use a current checkout to include the latest contributions.

## Newell, South Dakota pilot · 0.3

Run a live update with the public town preset, or inspect the historical study offline.

~~~sh
python -m nowcast60 now newell-sd
python -m nowcast60 region newell-sd
~~~

Points within 80 km of Newell automatically use the [Newell regional profile](docs/newell.md). The forecast stays centered on the requested coordinates. Check storm-edge distances every 15 minutes, recent NWS storm reports with their issue times, and terrain differences between the site and nearby airports. Existing forecasts elsewhere are unchanged.

In a retrospective comparison, projected storm outlines passed within 20 km of 44 of 65 selected severe reports at the event time. Stationary outlines covered 28. The sample cannot establish a false-alarm rate. A separate terrain experiment fell short of holding radar intensity steady, so it stays out of hazard forecasts.

## What changed in 0.2

- Compare each nearby airport's observation with the model at that station and time. Weight eligible differences by age, distance and wind direction. Keep the resulting local trial beside the raw forecast.
- Inspect storm-scale radar and GOES satellite features and their changes between NOAA scans. For direct point-centered radar analysis install the radar extra with the command below. It projects echo movement from three archived composites, accounting for scan age.
- Score predictions against later local readings by lead time. Review the [Newell replay, limits and future mobile API](docs/field-guide.md).

~~~sh
python -m pip install -e ".[radar]"
~~~

## Run from a checkout

Use Python 3.11 or newer. The command line needs no API keys or extra packages for personal use. Substitute python3 or py -3.12 for python as appropriate.

~~~sh
git clone https://github.com/snow663/NowCast60.git
cd NowCast60
python -m nowcast60 now "Newell, SD"
python -m nowcast60 now "Nairobi, Kenya" --json
~~~

For a site you will revisit, use a stable ID and confirm the resolved location. These coordinates are a town example.

~~~sh
python -m nowcast60 init home "44.7147,-103.4207" --country US --units us
python -m nowcast60 forecast home
python -m nowcast60 history home
~~~

Use a city with region and country, or decimal latitude followed by longitude. A two-letter country code helps resolve names. Coordinates avoid a geocoding request. If the host has no time-zone database, install tzdata or read the UTC times. Use --units metric or --units us to change the display. JSON measurements retain their named units.

## What the brief contains

| Source | Function | Coverage and limits |
| --- | --- | --- |
| [Open-Meteo](https://open-meteo.com/en/docs) | Weather conditions, precipitation, wind, gusts and temperature | Global model guidance where available. Some quarter-hour values are interpolated from hourly data. |
| [National Weather Service](https://www.weather.gov/documentation/services-web-api) | Active point alerts, hourly forecast and a nearby observation with distance and age | Supported US areas. Always consult official warnings directly. |
| [NOAA ProbSevere v3](https://cimss.ssec.wisc.edu/probsevere/ps/) | Machine-learning guidance for severe hail, thunderstorm gusts and tornadoes | Contiguous US. Probabilities apply to a storm over the hour after the scan. |
| [Aviation Weather Center](https://aviationweather.gov/data/api/) | Nearby measurements, trends and model comparisons | Worldwide where airport observations are available. |
| [MRMS](https://registry.opendata.aws/noaa-mrms-pds/) | Optional point-centered radar motion | Contiguous US. Echoes aloft may differ from ground effects. |
| Private history | User observations, prior forecasts, similar hours and tested local adjustments | Each site has its own database. New sites use the unadjusted model. |
| [Shared observations](community/) | Identify nearby contributions and review station history | Opt-in contributions from the current checkout. Unverified and separate from your site's measurements. |

The tool projects tracked storm footprints using two scans where possible. It keeps official alerts separate. **A storm-wide probability cannot tell you the probability at your house.** See [methods and limits](docs/methods.md) for timing, coverage, calibration and failure modes.

## Build local history

A named forecast stores a timestamped snapshot. It cannot tell what actually happened without a measurement. Provide one on-site reading or import a station log. Replace every example value with a real reading before using a real site.

~~~sh
python -m nowcast60 observe home '{"observed_at":"2025-07-12T15:15:00-06:00","temp_f":78.4,"gust_mph":22.8}'
python -m nowcast60 import home /path/to/my-station.csv
python -m nowcast60 forecast home --json
~~~

For the best matches, measure on UTC quarter hours. Gust is the maximum during the preceding 15 minutes. Skip missing fields. A one-time observation can inform the current brief. Historical observations alone can supply examples of similar conditions. Estimating forecast bias requires forecasts recorded before their verifying observations. See [data fields and examples](docs/data.md).

The default database is under ~/.nowcast60/ outside the repository. Back it up separately. If an agent runs in a temporary workspace, select persistent storage with NOWCAST60_HOME. The tool sends location queries to weather services. It never uploads your local records or commits files automatically. Review [privacy and sharing](CONTRIBUTING.md) before submitting data.

## Work with other users

Anyone can propose observations through a fork and pull request. Maintainers with write access can commit directly. Review the public location and timestamps before sharing. Use git pull --ff-only to refresh an existing clean checkout. Each forecast reads the copy already on disk.

- [Contribute measurements or code](CONTRIBUTING.md)
- [Connect an agent or MCP client](docs/agents.md)
- [Check the forecast method and test it offline](docs/methods.md)

## Sources and license

Code is under the [MIT license](LICENSE). Weather data from [Open-Meteo](https://open-meteo.com/) and place names via [GeoNames](https://www.geonames.org/) require attribution. The free Open-Meteo endpoints are for [noncommercial use subject to usage limits](https://open-meteo.com/en/terms). Data are normalized and displayed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Also uses NOAA and NWS public data in covered areas. The software license does not override data-provider terms.
