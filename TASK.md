# UOKiK fuel stations matched to OpenStreetMap

## Goal

Match every station in the official UOKiK list of fuel stations in Poland to its OpenStreetMap
object, and produce CSV files that the Polish OSM community can review before anyone edits the
map. The list says which fuels each station sells (95, 98, diesel, LPG, CNG), which OSM mostly
lacks.

**This task never edits OSM.** It produces files only. Whether and how the data goes into OSM is
decided afterwards with the community (the Polish section of community.openstreetmap.org),
following the OSM import guidelines (https://wiki.openstreetmap.org/wiki/Import/Guidelines).

## Input

`data/uokik-stations.xls`: "Wykaz stacji paliwowych i zakładowych", published by the President of
UOKiK under art. 12 sec. 2 points 1-3 of the act of 25 August 2006 on the fuel quality monitoring
and control system. The file comes from the open-data portal dane.gov.pl, dataset 3453:
https://dane.gov.pl/en/dataset/3453,wykaz-stacji-paliwowych-i-zakladowych-stan-aktualn
The copy at hand is dated **20 October 2025** (over a year old on 2026-12-19: get the latest from
that dataset before the final run and record its date).
Checked 2026-12-19: the newest file in the dataset is still the 20 October 2025 one, identical
(same sha1) to `data/uokik-stations.xls`. The portal says the list is updated every half year.

- One sheet, `Podmioty`. Rows 1-3 are a title, the date and a blank row; row 4 is the header;
  data from row 5. Read with `xlrd` (it is an old `.xls`).
- 8,833 rows, all `RODZAJ PODMIOTU = STACJA PALIW`. If a newer copy has other kinds (stacja
  zakładowa: a company's own station, not public), leave them out of the matching and count them
  in the summary.
- Columns: `LP.`, `RODZAJ PODMIOTU`, `NAZWA` (the operator, a company or a sole trader),
  `ADRES` (street and number, sometimes only a number or a place name), `MIEJSCOWOŚĆ`,
  `KOD POCZTOWY`, `WOJEWÓDZTWO`, `POWIAT`, then one column per fuel marked `X`: `RON95`, `RON98`,
  `ON`, `BIOES`, `B20`, `E10`, `BIO2`, `BIO3`, `BIO4`, `LPG`, `CNG`.
- In the 2025-10-20 copy: RON95 7,260, RON98 4,366, ON 7,552, LPG 7,313, CNG 23; the bio and
  E10 columns are empty.
- **No coordinates.** Every location comes from matching.
- Biggest operators: Orlen 884, Shell 364, BP 327, Circle K 278, Lotos 159, MOL 116.

Treat the file as untrusted input: keep it in `data/`, read it with `python -I`.

## Output

All CSV files are UTF-8, comma-separated, with a header row, one row per UOKiK station.

### `out/stations.csv`

Every UOKiK column, unchanged and in the same order, then:

| Column               | Meaning                                                                          |
| -------------------- | -------------------------------------------------------------------------------- |
| `lat`, `lon`         | WGS84, 7 decimals: the matched OSM object's position (a node's own, or a way's inner point); empty when unmatched |
| `osm_type`           | `node`, `way` or `relation`; empty when unmatched                                |
| `osm_id`             | the OSM id; empty when unmatched                                                 |
| `osm_url`            | `https://www.openstreetmap.org/<type>/<id>`                                      |
| `osm_name`, `osm_brand`, `osm_operator` | the OSM object's tags as they are now, for the reviewer      |
| `match`              | `address`, `address_near`, `brand_near`, `none` (see Matching)                   |
| `confidence`         | `high`, `medium`, `low`                                                          |
| `distance_m`         | metres between the geocoded address and the OSM station, when both exist         |
| `osm_fuel_now`       | the OSM object's current `fuel:*` tags, `key=value;key=value`                   |
| `proposed_tags`      | the tags this row would add, `key=value;key=value` (only keys OSM lacks)         |
| `conflicts`          | keys where OSM already says something else (e.g. `fuel:lpg=no` vs UOKiK `X`)     |
| `notes`              | anything a reviewer should know (two stations at one address, address unclear)   |

### Also

- `out/stations.geojson`: the same rows as `stations.csv` as a GeoJSON FeatureCollection, for a
  map preview on GitHub and for use in other systems. One feature per UOKiK row, one per line:
  a point at the matched OSM object, coloured by confidence (`marker-color`: green high, orange
  medium, red low), or a null geometry when unmatched. Flat properties: the UOKiK fields with
  English keys, `fuels` (the UOKiK columns marked `X`), `match`, `confidence`, `proposed_tags`,
  `conflicts`, `osm_fuel_now`, `osm_url`, `osm_name`, `osm_brand`, `osm_operator`, `distance_m`,
  `notes`.
- `out/unmatched.csv`: the UOKiK rows with `match = none`, same columns, with the nearest OSM fuel
  station within 2 km (if any) in `notes`. These are candidates for stations missing from OSM.
- `out/conflicts.csv`: the rows with a non-empty `conflicts`.
- `out/osm_without_uokik.csv`: OSM `amenity=fuel` objects in Poland that no UOKiK row matched
  (id, type, position, name, brand, operator). Closed stations, private ones, boat or aviation
  fuel, or gaps in the list.
- `out/tag-mapping.md`: the mapping below, as the community will see it.
- `out/summary.md`: the source and its date, the OSM extract and its date, counts per match
  kind and confidence, counts of tags that would be added per key, conflicts per key, and 30
  random matched rows (10 per confidence) for a hand check.

## Tag mapping

| UOKiK column | OSM tag                  | Note                                                                 |
| ------------ | ------------------------ | -------------------------------------------------------------------- |
| `RON95`      | `fuel:octane_95=yes`     |                                                                      |
| `RON98`      | `fuel:octane_98=yes`     |                                                                      |
| `ON`         | `fuel:diesel=yes`        |                                                                      |
| `LPG`        | `fuel:lpg=yes`           |                                                                      |
| `CNG`        | `fuel:cng=yes`           |                                                                      |
| `E10`        | `fuel:e10=yes`           | empty in the 2025-10-20 copy                                         |
| `BIOES`, `B20`, `BIO2`, `BIO3`, `BIO4` | none     | empty in the copy; ask the community which tags they want before mapping |

Rules:

- A UOKiK `X` proposes `=yes`. A blank proposes **nothing** (not `=no`): the list says what a
  station is registered to sell, and a blank is not proof that it sells none.
- Only keys the OSM object does not have go into `proposed_tags`. A key OSM already has with the
  same value is skipped; with a different value it goes into `conflicts`, never into
  `proposed_tags`.
- No `name`, `brand` or `operator` tags are proposed. `NAZWA` is often a legal entity
  ("POLSKI KONCERN NAFTOWY ORLEN SPÓŁKA AKCYJNA") and for sole traders it is a person's name:
  keep it in the CSV as UOKiK publishes it, but never propose it as a tag.

## How to do it

### 1. OSM data

- Download the Poland extract from Geofabrik
  (`https://download.geofabrik.de/europe/poland-latest.osm.pbf`; it redirects to the current
  layout) and record its timestamp.
- With osmium: `osmium tags-filter poland-latest.osm.pbf nwr/amenity=fuel -o fuel.osm.pbf`.
  Read nodes, closed ways and multipolygons (pyosmium); a way's position is a point inside it.
  About 8,700 objects (8,722 on 2026-12-18).
- For geocoding, also the address points: `nwr/addr:housenumber` (nodes and buildings with
  `addr:street` or `addr:place`, `addr:housenumber`, `addr:postcode`, `addr:city`). Poland's OSM
  addresses come largely from the national address register (PRG), so most station addresses
  exist as address points.
- **Do not bulk-geocode with Nominatim**: its usage policy forbids bulk use. Paid geocoders are
  not needed: the OSM address points are the geocoder.

### 2. Normalise addresses

On both sides (UOKiK and OSM):

- upper case, Polish letters kept, punctuation and repeated spaces removed;
- street prefixes dropped: `UL.`, `ULICA`, `AL.`, `ALEJA`, `PL.`, `PLAC`, `OS.`, `OSIEDLE`,
  `RONDO`;
- house number split from the street: `ASNYKA 25` -> street `ASNYKA`, number `25`; keep letters
  (`23A`) and ranges (`12-14`: try both ends);
- a UOKiK `ADRES` with only a number, or a place name and number, is a village address
  (`addr:place` in OSM, the street empty): match it on town plus number;
- postcode as `NN-NNN`;
- street names: compare the last word too (`JANA PAWŁA II` vs `PAWŁA II`) and the full name
  without initials (`J. ASNYKA` vs `ASNYKA`).

### 3. Matching

For each UOKiK row, try in order; the first that succeeds wins:

1. **`address`**: an OSM fuel station whose own `addr:*` matches (postcode or town, street or
   place, house number). Confidence `high`.
2. **`address_near`**: geocode the UOKiK address to an OSM address point (same postcode or town,
   street, number), then take the nearest OSM fuel station within **150 m**. Confidence `high`
   within 60 m and a brand that agrees (see below), else `medium`.
   If none is within 150 m, a station **150-300 m** away is taken when it is free and its brand
   agrees; always `medium`, with the distance in `notes` (added 2026-12-19).
3. **`brand_near`**: the address did not resolve to a point, but the town did (its centre from
   OSM `place=*`): an OSM fuel station in that town whose brand agrees with `NAZWA` and which no
   other row took. Confidence `low`; list every such row for hand review.
4. Else `none`.

Brand agreement: map `NAZWA` to a brand with a small table (`POLSKI KONCERN NAFTOWY ORLEN` ->
Orlen, `SHELL POLSKA` -> Shell, `BP EUROPA` -> BP, `CIRCLE K POLSKA` -> Circle K, `LOTOS PALIWA`
-> Lotos (now often rebranded to Orlen or MOL: accept either), `MOL POLSKA` -> MOL, `AMIC` ->
Amic, `MOYA`, `AVIA`, `HUZAR`, ...), compared with OSM `brand`, `name` and `operator`. Unknown
operators (independents) have no brand: they cannot agree or disagree.

One OSM object takes at most one UOKiK row. When two rows want the same object (two operators at
one address, a station and its LPG point registered separately), keep the closer one or the one
whose brand agrees, and send the other to the next step with a note.

### 4. Write the files

Build `proposed_tags` and `conflicts` from the mapping and the matched object's current tags, then
write the outputs above. Sort `stations.csv` by `LP.`.

### 5. Check before handing it over

- Open 30 random matched rows (10 per confidence) in the OSM map from `osm_url` and confirm the
  station and the address by eye; note the result in `summary.md`.
- Every row with `confidence = low` is listed in `summary.md` with its link.
- Sanity counts: matched + unmatched = UOKiK rows; no OSM id appears twice in `stations.csv`.

## Script rules

- Python 3.12 with `uv` (`xlrd`, `osmium` (pyosmium), `shapely`); osmium-tool on the PATH.
- Everything runs locally; nothing is uploaded, posted or edited anywhere.
- Resumable and visible: save the intermediate files (`work/osm_fuel.parquet`,
  `work/addresses.parquet`, `work/uokik.parquet`) so a rerun skips what is done, and print
  progress (`n/total`) while matching.
- Run it in the background and never pipe its output through `tail` or `head`.

## Before it goes to the community (Chris)

- **Licence:** UOKiK publishes the list as public-sector information. The community (or OSM's
  licensing working group) must agree it can be used in OSM; a short written consent from UOKiK
  may be asked for. Settle this first: without it nothing goes in.
  The dane.gov.pl dataset page states the licence as **CC0 1.0** under "Restrictions on reuse"
  (https://creativecommons.org/publicdomain/zero/1.0/legalcode), confirmed on the page by Chris on
  2026-12-19. Quote it in the community post; the community still has the final say on using the
  data in OSM.
- Post on the Polish section of community.openstreetmap.org with `summary.md`, `tag-mapping.md`
  and the CSVs, and ask how they want it applied (a MapRoulette challenge reviewed station by
  station, or a documented import from a separate account).
- Use the latest UOKiK copy and a fresh OSM extract for the run you hand over, and state both
  dates.
