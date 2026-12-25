# Contribute a station or code

## Public observations

Contributors can fork the repository, add a station in their fork and submit a pull request. Users with write access can push a branch directly. Repository maintainers review contributions and control merges. Do not grant additional write access just to accept observations.

1. Choose a stable public ID in the form CC/station-slug. CC is an uppercase two-letter country code. The slug starts with a lowercase letter and uses 3 to 40 lowercase letters, digits or hyphens. Avoid personal names, addresses, workplaces, vehicle identifiers and GPS coordinates in the ID. Keep each station ID unique.
2. Confirm you have permission to share the measurements. Choose an approximate point representing the station, within 10 km. Exported coordinates are rounded to two decimal places. Even approximate coordinates and times can identify people or routines, especially in rural areas. Keep sensitive locations private. The public subjects are weather observations only.
3. Record real observations in a private site as described in the [data guide](docs/data.md). Use a UTC month. Preview first. In the example replace home, the public ID, month and coordinates with your own choices.

~~~sh
python -m nowcast60 share home US/hills-west 2025-07 --public-point 44.71 -103.42 --method mixed
~~~

4. Check the station metadata, row counts and paths. The exporter includes every measured field for the selected month. The preview writes nothing. To write the proposed files locally, repeat with --write. Inspect the CSV before staging. Remove any readings you do not want to publish from the proposed file. The private database stays unchanged.

~~~sh
git switch -c data/hills-west-2025-07
python -m nowcast60 share home US/hills-west 2025-07 --public-point 44.71 -103.42 --method mixed --write
python -m nowcast60 validate
git add -- community/US/hills-west/station.json community/US/hills-west/2025-07.csv
git diff --cached
~~~

5. After reviewing only the intended changes, commit and push the branch to your fork or authorized remote.

~~~sh
git commit -m "Add July 2025 observations for US/hills-west"
git push -u origin data/hills-west-2025-07
~~~

Open a pull request against snow663/NowCast60. Describe the instrument or observation method, missing periods, permission to publish and any corrections to prior records. Avoid private details. A public Git history may retain files even after removal in a later commit. No tool in this project pushes data for you.

## Review and reuse

The [community directory](community/) describes the exact on-disk format. Reviewers should check identity and continuity of an existing station separately from schema validation. A passing check means the data have the expected form. It cannot prove their origin or meteorological accuracy. Keep demonstration data under examples or tests.

## Code changes

Include deterministic tests for changed behavior. Use saved synthetic responses for standard tests. Keep public network calls out of pull-request checks. Preserve the distinction between official alerts, model guidance, observed events and experimental projections.

~~~sh
python -m unittest discover -s tests -v
python -m nowcast60 validate
~~~
