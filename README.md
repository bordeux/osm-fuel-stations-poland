# UOKiK fuel stations matched to OpenStreetMap (Poland)

Poland's consumer protection office (UOKiK) publishes an official list of fuel stations with the
fuels each one sells (95, 98, diesel, LPG, CNG). OpenStreetMap mostly lacks that information.
This repository matches every station in the list to its OSM `amenity=fuel` object and writes
CSV files for the Polish OSM community to review.

**Nothing here has been applied to OpenStreetMap.** These are review files. Whether and how the
data goes into OSM is for the community to decide, following the
[import guidelines](https://wiki.openstreetmap.org/wiki/Import/Guidelines).

## Results

UOKiK list of 20 October 2025 (8,833 stations) against OSM data of 18 December 2026
(8,781 `amenity=fuel` objects):

| Match                                                    | Confidence | Stations |
| -------------------------------------------------------- | ---------- | -------: |
| `address`: the OSM station's own address tags match      | high       |    2,232 |
| `address_near`: station near the geocoded address        | high       |    1,245 |
| `address_near`                                           | medium     |    1,720 |
| `brand_near`: the only free station of the brand in town | low        |      313 |
| `none`                                                   |            |    3,323 |

The matched rows would add 8,395 `fuel:*=yes` tags to 2,884 stations. In 47 rows OSM already
says something else; those are reported as conflicts and never proposed.

**Map preview:** open [`out/stations.geojson`](out/stations.geojson) on GitHub. Each matched
station is a point (green high, orange medium, red low confidence); click it to see the UOKiK
row, the tags that would be added and the link to the OSM object.

Full numbers, the reasons rows stay unmatched, a 30-row sample for a hand check and every
low-confidence row are in [`out/summary.md`](out/summary.md).

## Files

| File                                                   | What it is                                                     |
| ------------------------------------------------------ | -------------------------------------------------------------- |
| [`out/summary.md`](out/summary.md)                     | Sources, counts, samples                                       |
| [`out/tag-mapping.md`](out/tag-mapping.md)             | Which UOKiK column becomes which OSM tag, and the rules        |
| [`out/stations.csv`](out/stations.csv)                 | Every UOKiK station with its OSM match, proposed tags, notes   |
| [`out/stations.geojson`](out/stations.geojson)         | The same rows as a map: click a point to see the proposed tags |
| [`out/unmatched.csv`](out/unmatched.csv)               | Stations with no match, and the nearest OSM station within 2 km |
| [`out/conflicts.csv`](out/conflicts.csv)               | Stations where OSM already has a different value               |
| [`out/osm_without_uokik.csv`](out/osm_without_uokik.csv) | OSM fuel stations no UOKiK row matched                       |
| [`TASK.md`](TASK.md)                                   | The full specification: columns, matching steps, checks        |
| [`src/pipeline.py`](src/pipeline.py)                   | The script that produces everything in `out/`                  |

## Tag mapping

| UOKiK column | OSM tag              |
| ------------ | -------------------- |
| `RON95`      | `fuel:octane_95=yes` |
| `RON98`      | `fuel:octane_98=yes` |
| `ON`         | `fuel:diesel=yes`    |
| `LPG`        | `fuel:lpg=yes`       |
| `CNG`        | `fuel:cng=yes`       |

A blank in the list proposes nothing (never `=no`). Only keys the OSM object lacks are proposed.
No `name`, `brand` or `operator` tags are proposed.

## How the matching works

1. The UOKiK list has no coordinates. Addresses are normalised on both sides (street prefixes,
   initials, house number ranges, village addresses).
2. `address`: an OSM fuel station whose own `addr:*` tags match the UOKiK address.
3. `address_near`: the address is geocoded to an OSM address point, and the nearest fuel station
   within 150 m is taken (up to 300 m when the station is free and its brand agrees).
4. `brand_near`: the address did not resolve, but the town has exactly one unmatched station of
   the operator's brand.
5. One OSM object takes at most one UOKiK row.

No geocoding service is used: the OSM address points in the same extract are the geocoder.

## Sources

- UOKiK: "Wykaz stacji paliwowych i zakładowych", dane.gov.pl dataset 3453:
  https://dane.gov.pl/en/dataset/3453,wykaz-stacji-paliwowych-i-zakladowych-stan-aktualn
  The copy used is in [`data/uokik-stations.xls`](data/uokik-stations.xls), unchanged.
  It is public data that anyone may use: the dataset page states the licence as
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) under "Restrictions on reuse".
- OpenStreetMap: the Geofabrik Poland extract. © OpenStreetMap contributors, ODbL. The `osm_*`,
  `lat` and `lon` columns in the CSV files (and the coordinates and `osm_*` properties in
  `stations.geojson`) are derived from it.

## Run it

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and
[osmium-tool](https://osmcode.org/osmium-tool/).

```sh
uv run python -I src/pipeline.py
```

The first run downloads the Poland extract (about 2 GB) into `work/osm/`. Later runs reuse the
intermediate files in `work/` and take under a minute.

## Licence

The script is under the MIT licence (see `LICENSE`). The UOKiK file is public data (CC0 1.0) and
the OSM-derived columns are ODbL, as listed under Sources.
