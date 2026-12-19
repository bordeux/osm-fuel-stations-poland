# Tag mapping: UOKiK fuel columns to OSM tags

Source: "Wykaz stacji paliwowych i zakładowych", published by the President of UOKiK
(art. 12 sec. 2 points 1-3 of the act of 25 August 2006 on the fuel quality monitoring and
control system). Copy dated 2025-10-20, from dane.gov.pl dataset 3453:
https://dane.gov.pl/en/dataset/3453,wykaz-stacji-paliwowych-i-zakladowych-stan-aktualn

| UOKiK column | OSM tag              | Note                                                        |
| ------------ | -------------------- | ----------------------------------------------------------- |
| `RON95`      | `fuel:octane_95=yes` |                                                             |
| `RON98`      | `fuel:octane_98=yes` |                                                             |
| `ON`         | `fuel:diesel=yes`    |                                                             |
| `LPG`        | `fuel:lpg=yes`       |                                                             |
| `CNG`        | `fuel:cng=yes`       |                                                             |
| `E10`        | `fuel:e10=yes`       | 0 rows in this copy                                                       |
| `BIOES`, `B20`, `BIO2`, `BIO3`, `BIO4` | none | empty in this copy; which tags does the community want?        |

Rules:

- A UOKiK `X` proposes `=yes`. A blank proposes **nothing** (not `=no`): the list says what a
  station is registered to sell, and a blank is not proof that it sells none.
- Only keys the OSM object does not have are proposed (`proposed_tags`). A key OSM already has
  with the same value is skipped; with a different value it is reported in `conflicts` and never
  proposed.
- No `name`, `brand` or `operator` tags are proposed. The UOKiK `NAZWA` is a legal entity or, for
  sole traders, a person's name: it is kept in the CSV as UOKiK publishes it, for the reviewer only.
- Nothing here has been applied to OSM. These files are for review.
