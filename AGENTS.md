# AGENTS.md

Guidance for AI coding agents working in this repository.

## What this is

A one-script pipeline that matches the official UOKiK list of fuel stations in Poland to
OpenStreetMap `amenity=fuel` objects and writes review files for the Polish OSM community.
[`TASK.md`](TASK.md) is the specification: read it before changing matching rules, columns or
tag mapping. [`README.md`](README.md) is the public summary.

## Hard rules

- **Never edit OpenStreetMap.** No uploads, no API writes, no changesets, not even to the
  sandbox, unless the user explicitly asks for it in the current conversation. The community has
  to agree first (see the forum thread linked below), and the
  [Automated Edits code of conduct](https://wiki.openstreetmap.org/wiki/Automated_Edits_code_of_conduct)
  and [Import guidelines](https://wiki.openstreetmap.org/wiki/Import/Guidelines) apply.
- **No geocoding services.** No Nominatim, no paid geocoders. The OSM address points in the
  Geofabrik extract are the geocoder. Everything runs locally.
- **Never propose `name`, `brand` or `operator` tags, and never propose `=no`.** A blank in the
  UOKiK list proposes nothing. A key OSM already has goes to `conflicts`, never to
  `proposed_tags`.
- **`data/uokik-stations.xls` is untrusted input and stays unchanged.** Read it with
  `python -I`. To update it, replace it with a newer copy from the dane.gov.pl dataset and let
  the script record the new date.
- **Do not hand-edit anything in `out/`.** Those files are generated. Change the script and
  rerun it.

## Commands

```sh
uv run python -I src/pipeline.py      # full run; writes out/ and work/
uv run python -I src/selftest.py src  # prints address parsing and brand examples
```

- Needs Python 3.12, `uv`, and `osmium-tool` on the PATH.
- The first run downloads the Poland extract (about 2 GB) to `work/osm/`. Later runs reuse the
  intermediate files in `work/` and take under a minute.
- Long runs: start them in the background, send output to `work/run.log`, and do not pipe the
  output through `tail` or `head`.
- To use a fresh OSM extract, put a newer `poland-*.osm.pbf` in `work/osm/` (the newest file
  name wins) or pass `--pbf`.

## Layout

| Path              | Contents                                                              |
| ----------------- | --------------------------------------------------------------------- |
| `src/pipeline.py` | The whole pipeline: normalise, extract, geocode, match, write outputs |
| `src/selftest.py` | Small examples for the parsing and brand functions                    |
| `data/`           | The UOKiK source file                                                 |
| `out/`            | Generated review files (committed)                                    |
| `work/`           | Extract and parquet caches (git-ignored, rebuilt by the script)       |
| `TASK.md`         | Specification                                                         |

## How the script is organised

Stages run in order and cache their results in `work/`, keyed by a stamp of their inputs:

1. `stage_uokik`: read the spreadsheet, parse addresses and towns, detect the brand.
2. `stage_extract`: `osmium tags-filter` for addresses, fuel stations and places.
3. `stage_fuel`: fuel stations with a position (a node's own, an inner point of an area).
4. `stage_addresses`: only the address points the UOKiK rows could need, plus places and
   postcode centres.
5. `match`: `address`, then `address_near` (150 m, or 150-300 m when the brand agrees), then
   `brand_near`. One OSM object takes at most one UOKiK row.
6. `write_outputs`: CSV, GeoJSON, `summary.md`, `tag-mapping.md`, and the sanity checks.

Changing address parsing changes which address points stage 4 keeps; its stamp covers that, so
a rerun rebuilds it automatically.

## When you change something

- Matching rules, thresholds, columns or tag mapping: update `TASK.md` in the same change, and
  the README if the public description or the result numbers change.
- Rerun the pipeline and commit the regenerated `out/` files together with the code.
- Check the last lines of `work/run.log`: matched + unmatched must equal the UOKiK row count,
  and duplicate OSM ids must be 0. The script asserts both.
- Keep `stations.csv` and `stations.geojson` carrying the same rows.
- New brands go in the `BRANDS` table; unknown operators have no brand and can neither agree
  nor disagree.

## Data and licences

- UOKiK list: CC0 1.0, from
  https://dane.gov.pl/en/dataset/3453,wykaz-stacji-paliwowych-i-zakladowych-stan-aktualn
- OSM-derived fields (`lat`, `lon`, `osm_*`): ODbL, © OpenStreetMap contributors.
- Script: MIT.
- `NAZWA` can be a sole trader's personal name. Keep it as published in the outputs; do not use
  it for anything else.

## Git

- Do not commit `work/`.
- Commit and push only when the user asks.
- The repository is public: keep private details (work email addresses, local paths, internal
  system names) out of files and commit messages.

## Community discussion

https://community.openstreetmap.org/t/aktualizacje-stacji-paliw/151711 — check it for replies
before proposing how the data should be applied.
