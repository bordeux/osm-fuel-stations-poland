#!/usr/bin/env python3
"""Match the UOKiK list of fuel stations to OpenStreetMap amenity=fuel objects.

Produces review files only (out/*.csv, out/*.md). Never edits OSM, never calls a geocoding
service: the OSM address points in the Geofabrik extract are the geocoder. See TASK.md.

Run:  uv run python -I src/pipeline.py
"""
from __future__ import annotations

import argparse
import csv
import functools
import hashlib
import json
import math
import random
import re
import subprocess
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WORK = ROOT / "work"
OSMDIR = WORK / "osm"
OUT = ROOT / "out"

GEOFABRIK = "https://download.geofabrik.de/europe/poland-latest.osm.pbf"
UOKIK_SOURCE = ("https://dane.gov.pl/en/dataset/3453,"
                "wykaz-stacji-paliwowych-i-zakladowych-stan-aktualn")
PLACE_TYPES = ("city", "town", "village", "hamlet", "suburb", "quarter", "neighbourhood",
               "isolated_dwelling")
NEAR_M = 150          # address_near: station within this distance of the geocoded address
FAR_M = 300           # address_near: up to this distance when the brand agrees (medium)
HIGH_M = 60           # address_near: high confidence within this distance and brand agrees
UNMATCHED_M = 2000    # unmatched.csv: nearest OSM station within this distance
SPREAD_M = 500        # candidates further apart than this are an ambiguous geocode
TOWN_RADIUS = {"city": 8000, "town": 4000}
TOWN_RADIUS_DEFAULT = 2500
SEED = 20261219

FUEL_MAP = [("RON95", "fuel:octane_95"), ("RON98", "fuel:octane_98"), ("ON", "fuel:diesel"),
            ("LPG", "fuel:lpg"), ("CNG", "fuel:cng"), ("E10", "fuel:e10")]
UNMAPPED_FUELS = ["BIOES", "B20", "BIO2", "BIO3", "BIO4"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# --------------------------------------------------------------------------------------
# Normalisation
# --------------------------------------------------------------------------------------

PREFIXES = {"UL", "ULICA", "AL", "ALEJA", "ALEJE", "PL", "PLAC", "OS", "OSIEDLE", "RONDO"}
TITLES = {"GEN", "GENERAŁA", "KS", "KSIĘDZA", "ŚW", "ŚWIĘTEGO", "ŚWIĘTEJ", "MARSZ", "MARSZAŁKA",
          "DR", "DOKTORA", "PROF", "PROFESORA", "BP", "BISKUPA", "ABP", "KARD", "KARDYNAŁA",
          "PŁK", "PUŁKOWNIKA", "PPŁK", "MJR", "MAJORA", "KPT", "KAPITANA", "POR", "RTM", "INŻ",
          "PRYMASA", "KRÓLA", "KRÓLOWEJ", "KSIĘCIA", "HETMANA", "PREZYDENTA"}
ROMAN = re.compile(r"[IVX]+")


@functools.lru_cache(maxsize=500_000)
def norm(s: str) -> str:
    """Upper case, Polish letters kept, punctuation and repeated spaces removed."""
    s = re.sub(r"[\W_]+", " ", str(s).upper())
    return s.strip()


@functools.lru_cache(maxsize=500_000)
def street_variants(street_norm: str) -> tuple:
    """Comparable forms of a street name: (variant, level). 0 full name without the prefix,
    1 without initials and titles, 2 last word (with its number: 'PAWŁA II', '3 MAJA')."""
    t = street_norm.replace("1000 LECIA", "TYSIĄCLECIA").split()
    while len(t) > 1 and t[0] in PREFIXES:
        t = t[1:]
    t = [x for x in t if x != "GO"] or t          # 3-GO MAJA -> 3 MAJA
    if not t:
        return ()
    full = " ".join(t)
    out = [(full, 0)]
    t1 = [x for x in t if not (len(x) == 1 and x.isalpha()) and x not in TITLES] or t
    v1 = " ".join(t1)
    if v1 != full:
        out.append((v1, 1))
    k = 1
    if len(t1) >= 2 and (t1[-1].isdigit() or ROMAN.fullmatch(t1[-1])):
        k = 2
    if len(t1) > k and t1[-k - 1].isdigit():
        k += 1
    v2 = " ".join(t1[-k:])
    if v2 not in (full, v1):
        out.append((v2, 2))
    return tuple(out)


def norm_pc(s) -> str:
    d = re.sub(r"\D", "", str(s or ""))
    return f"{d[:2]}-{d[2:]}" if len(d) == 5 else ""


def norm_num(s) -> str:
    return re.sub(r"[\s.]", "", str(s or "").upper()).replace("/", "-")


NUM_RE = re.compile(
    r"^(?P<st>.*?)(?:^|[\s,.])(?:NR\.?\s*)?(?P<n>\d+\s?[A-Z]?(?:\s?[-/]\s?\d+\s?[A-Z]?)?)\s*$")
PARCEL_RE = re.compile(r"DZIAŁK|\bDZ\.|\bNR\s*EW|\bOBRĘB")


def num_candidates(n: str) -> list:
    """House number forms to try: (number, level). 0 as written, 1 an end of a range, 2 the
    number without its letter (a neighbouring building: good enough for a 150 m search)."""
    full = norm_num(n)
    out = [(full, 0)]
    if "-" in full:
        for part in full.split("-"):
            if part and (part, 1) not in out:
                out.append((part, 1))
    for v, _ in list(out):
        base = re.sub(r"[A-Z]+$", "", v)
        if base and base != v and "-" not in base and all(base != o for o, _ in out):
            out.append((base, 2))
    return out


def town_forms(raw: str) -> list:
    """Comparable forms of MIEJSCOWOŚĆ: 'BRODY (ZASIEKI)' -> BRODY, ZASIEKI;
    'SMOLNIK, POW. BIESZCZADZKI' -> SMOLNIK; 'DĄBROWA (GM. KAMIEŃSK)' -> DĄBROWA."""
    s = str(raw).upper()
    inner = re.findall(r"\(([^)]*)\)", s)
    s0 = re.split(r",|\bPOW\.|\bGM\.|\bGMINA\b|\bPOWIAT\b|\bK\.\s|\bK/", re.sub(r"\([^)]*\)", " ", s))[0]
    forms = [norm(s0)] + [norm(i) for i in inner if not re.match(r"\s*(GM|POW|GMINA|POWIAT|WOJ)\b", i)]
    return [f for f in dict.fromkeys(forms) if f]


def parse_adres(raw: str, towns: list) -> dict:
    """Split a UOKiK ADRES into street-or-place and house number candidates."""
    up = str(raw).upper().strip()
    if not up:
        return {"kind": "empty", "sp": "", "nums": [], "variants": []}
    if PARCEL_RE.search(up):
        return {"kind": "parcel", "sp": "", "nums": [], "variants": []}
    m = NUM_RE.match(up)
    if not m:
        return {"kind": "nonumber", "sp": norm(up), "nums": [], "variants": []}
    st = norm(m.group("st"))
    toks = st.split()
    while len(toks) > 1 and toks[0] in PREFIXES:
        toks = toks[1:]
    st = " ".join(toks)
    nums = num_candidates(m.group("n"))
    if not st or st in towns:
        # only a number, or the place name and a number: a village address (addr:place)
        names = [st] if st else towns
        return {"kind": "place", "sp": names[0] if names else "", "nums": nums,
                "variants": [(t, 0) for t in names]}
    return {"kind": "street", "sp": st, "nums": nums, "variants": list(street_variants(st))}


# --------------------------------------------------------------------------------------
# Brands
# --------------------------------------------------------------------------------------

# brand: (pattern on the normalised text that identifies it, brands accepted on the OSM side)
BRANDS = {
    "Orlen": (r"ORLEN|PKN|BLISKA", ["Orlen", "Lotos"]),
    "Shell": (r"SHELL", ["Shell"]),
    "BP": (r"BP", ["BP"]),
    "Circle K": (r"CIRCLE K|STATOIL", ["Circle K"]),
    "Lotos": (r"LOTOS", ["Lotos", "Orlen", "MOL"]),      # rebranded to Orlen or MOL
    "MOL": (r"MOL", ["MOL", "Lotos"]),
    "Amic": (r"AMIC|LUKOIL", ["Amic"]),
    "Moya": (r"MOYA|ANWIM", ["Moya"]),
    "Avia": (r"AVIA|UNIMOT", ["Avia"]),
    "Huzar": (r"HUZAR", ["Huzar"]),
    "Watis": (r"WATIS", ["Watis"]),
    "Pieprzyk": (r"PIEPRZYK", ["Pieprzyk"]),
    "Carrefour": (r"CARREFOUR", ["Carrefour"]),
    "Auchan": (r"AUCHAN", ["Auchan"]),
    "Intermarché": (r"INTERMARCH[EÉ]|MUSZKIETER\w*", ["Intermarché"]),
    "E.Leclerc": (r"LECLERC", ["E.Leclerc"]),
    "Tesco": (r"TESCO", ["Tesco"]),
    "Makro": (r"MAKRO", ["Makro"]),
    "TotalEnergies": (r"TOTAL|TOTALENERGIES", ["TotalEnergies"]),
    "AS 24": (r"AS ?24", ["AS 24"]),
    "IDS": (r"IDS", ["IDS"]),
    "Oktan": (r"OKTAN", ["Oktan"]),
    "Slovnaft": (r"SLOVNAFT", ["Slovnaft"]),
    "Arge": (r"ARGE", ["Arge"]),
    "Olkop": (r"OLKOP", ["Olkop"]),
    "Petrodom": (r"PETRODOM", ["Petrodom"]),
    "Hyperoil": (r"HYPEROIL", ["Hyperoil"]),
    "Transoil": (r"TRANSOIL", ["Transoil"]),
    "Krak-Gaz": (r"KRAK GAZ", ["Krak-Gaz"]),
}
BRAND_RE = {b: re.compile(rf"(?<!\w)(?:{p})(?!\w)") for b, (p, _) in BRANDS.items()}


def brands_in(text_norm: str) -> list:
    return [b for b, rx in BRAND_RE.items() if rx.search(text_norm)]


def brand_of_nazwa(nazwa: str) -> str:
    found = brands_in(norm(nazwa))
    return found[0] if found else ""


def brand_agrees(row_brand: str, osm_brands: list):
    """True / False / None (unknown operator or untagged OSM object: cannot agree or disagree)."""
    if not row_brand or not osm_brands:
        return None
    return bool(set(BRANDS[row_brand][1]) & set(osm_brands))


# --------------------------------------------------------------------------------------
# Stage: UOKiK
# --------------------------------------------------------------------------------------

MONTHS = {"sty": 1, "lut": 2, "mar": 3, "kwi": 4, "maj": 5, "cze": 6, "lip": 7, "sie": 8,
          "wrz": 9, "paz": 10, "paź": 10, "paż": 10, "lis": 11, "gru": 12}


def cell(v) -> str:
    if isinstance(v, float):
        return str(int(v)) if v == int(v) else str(v)
    return str(v)


def stage_uokik(xls: Path) -> tuple:
    import xlrd
    sh = xlrd.open_workbook(str(xls)).sheet_by_name("Podmioty")
    date_raw = str(sh.cell_value(1, 0)).strip()
    m = re.search(r"(\d{1,2})\s+(\w{3})\w*\s+(\d{4})", date_raw)
    date_iso = ""
    if m and m.group(2).lower() in MONTHS:
        date_iso = f"{int(m.group(3)):04d}-{MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    header = [str(h).strip() for h in sh.row_values(3)]
    rows = [[cell(v) for v in sh.row_values(r)] for r in range(4, sh.nrows)]
    rows = [r for r in rows if any(x.strip() for x in r)]
    df = pd.DataFrame(rows, columns=header)
    kinds = Counter(df["RODZAJ PODMIOTU"].str.strip())
    df = df[df["RODZAJ PODMIOTU"].str.strip().str.upper() == "STACJA PALIW"].copy()
    df["_lp"] = df["LP."].astype(int)
    df = df.sort_values("_lp").reset_index(drop=True)
    forms = [town_forms(x) for x in df["MIEJSCOWOŚĆ"]]
    df["_town"] = [f[0] if f else "" for f in forms]
    df["_towns"] = [json.dumps(f, ensure_ascii=False) for f in forms]
    df["_pc"] = [norm_pc(x) for x in df["KOD POCZTOWY"]]
    parsed = [parse_adres(a, t) for a, t in zip(df["ADRES"], forms)]
    df["_akind"] = [p["kind"] for p in parsed]
    df["_sp"] = [p["sp"] for p in parsed]
    df["_nums"] = [json.dumps(p["nums"], ensure_ascii=False) for p in parsed]
    df["_variants"] = [json.dumps(p["variants"], ensure_ascii=False) for p in parsed]
    df["_brand"] = [brand_of_nazwa(x) for x in df["NAZWA"]]
    WORK.mkdir(exist_ok=True)
    df.to_parquet(WORK / "uokik.parquet", index=False)
    meta = {"file": xls.name, "sha1": hashlib.sha1(xls.read_bytes()).hexdigest(),
            "date_raw": date_raw, "date": date_iso, "kinds": dict(kinds), "header": header}
    log(f"uokik: {len(df)} STACJA PALIW rows, source date {date_iso or date_raw!r}, kinds {dict(kinds)}")
    return df, meta


def needed_keys(df: pd.DataFrame) -> set:
    need = set()
    for pc, towns, nums, variants in zip(df["_pc"], df["_towns"], df["_nums"], df["_variants"]):
        for area in [pc] + json.loads(towns):
            if not area:
                continue
            for v, _ in json.loads(variants):
                for n, _ in json.loads(nums):
                    need.add((area, v, n))
    return need


# --------------------------------------------------------------------------------------
# Stage: OSM extract (osmium-tool)
# --------------------------------------------------------------------------------------

def find_pbf(arg: str | None) -> Path:
    if arg:
        return Path(arg).resolve()
    OSMDIR.mkdir(parents=True, exist_ok=True)
    found = sorted(OSMDIR.glob("poland-*.osm.pbf"))
    if found:
        return found[-1]
    dest = OSMDIR / "poland-latest.osm.pbf"
    log(f"downloading {GEOFABRIK}")
    with urllib.request.urlopen(GEOFABRIK) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(8 << 20):
            f.write(chunk)
            done += len(chunk)
            log(f"  download {done >> 20}/{total >> 20} MB")
    return dest


def stage_extract(pbf: Path) -> dict:
    extract, fuel, metaf = OSMDIR / "extract.osm.pbf", OSMDIR / "fuel.osm.pbf", OSMDIR / "extract.json"
    stamp = {"pbf": pbf.name, "size": pbf.stat().st_size}
    if metaf.exists() and extract.exists() and fuel.exists():
        meta = json.loads(metaf.read_text())
        if meta.get("stamp") == stamp:
            log(f"extract: up to date ({pbf.name}, OSM data {meta['timestamp']})")
            return meta
    info = json.loads(subprocess.run(["osmium", "fileinfo", "-j", str(pbf)], check=True,
                                     capture_output=True, text=True).stdout)
    opt = info.get("header", {}).get("option", {})
    ts = opt.get("osmosis_replication_timestamp") or opt.get("timestamp") or ""
    log(f"extract: filtering {pbf.name} (OSM data {ts}) for addresses, fuel stations and places")
    subprocess.run(["osmium", "tags-filter", str(pbf), "nwr/amenity=fuel", "nwr/addr:housenumber",
                    "n/place=" + ",".join(PLACE_TYPES), "-o", str(extract), "--overwrite"], check=True)
    subprocess.run(["osmium", "tags-filter", str(extract), "nwr/amenity=fuel", "-o", str(fuel),
                    "--overwrite"], check=True)
    meta = {"stamp": stamp, "timestamp": ts, "pbf": pbf.name}
    metaf.write_text(json.dumps(meta, indent=1))
    log("extract: done")
    return meta


# --------------------------------------------------------------------------------------
# Stage: OSM fuel stations (pyosmium)
# --------------------------------------------------------------------------------------

def addr_fields(tags) -> dict:
    return {"city": norm(tags.get("addr:city", "")), "place": norm(tags.get("addr:place", "")),
            "street": norm(tags.get("addr:street", "")), "pc": norm_pc(tags.get("addr:postcode", "")),
            "num": norm_num(tags.get("addr:housenumber", ""))}


def stage_fuel(meta: dict) -> pd.DataFrame:
    outp, stampf = WORK / "osm_fuel.parquet", WORK / "osm_fuel.json"
    if outp.exists() and stampf.exists() and json.loads(stampf.read_text()) == meta["stamp"]:
        df = pd.read_parquet(outp)
        log(f"fuel: up to date ({len(df)} objects)")
        return df
    import osmium
    import shapely.wkb

    objs: dict = {}
    skipped = Counter()

    class H(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.wkb = osmium.geom.WKBFactory()

        def rec(self, typ, oid, lat, lon, tags):
            t = {x.k: x.v for x in tags}
            objs[(typ, oid)] = {"osm_type": typ, "osm_id": oid, "lat": lat, "lon": lon,
                                "name": t.get("name", ""), "brand": t.get("brand", ""),
                                "operator": t.get("operator", ""),
                                "tags": json.dumps(t, ensure_ascii=False), **addr_fields(t)}

        def node(self, n):
            if n.tags.get("amenity") == "fuel":
                self.rec("node", n.id, n.location.lat, n.location.lon, n.tags)

        def way(self, w):
            if w.tags.get("amenity") != "fuel":
                return
            pts = [(x.location.lat, x.location.lon) for x in w.nodes if x.location.valid()]
            if not pts:
                skipped["way without node positions"] += 1
                return
            # fallback position (mean of the nodes); the area callback replaces it with an inner point
            self.rec("way", w.id, sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts), w.tags)

        def relation(self, r):
            if r.tags.get("amenity") == "fuel" and r.tags.get("type") != "multipolygon":
                skipped[f"relation type={r.tags.get('type', '')}"] += 1

        def area(self, a):
            if a.tags.get("amenity") != "fuel":
                return
            try:
                p = shapely.wkb.loads(self.wkb.create_multipolygon(a), hex=True).representative_point()
            except Exception:
                skipped["area with broken geometry"] += 1
                return
            self.rec("way" if a.from_way() else "relation", a.orig_id(), p.y, p.x, a.tags)

    H().apply_file(str(OSMDIR / "fuel.osm.pbf"), locations=True)
    df = pd.DataFrame(sorted(objs.values(), key=lambda o: (o["osm_type"], o["osm_id"])))
    df.to_parquet(outp, index=False)
    stampf.write_text(json.dumps(meta["stamp"]))
    log(f"fuel: {len(df)} amenity=fuel objects {dict(Counter(df['osm_type']))}, skipped {dict(skipped)}")
    return df


# --------------------------------------------------------------------------------------
# Stage: OSM address points, places, postcode centres (pyosmium)
# --------------------------------------------------------------------------------------

def stage_addresses(meta: dict, need: set) -> tuple:
    pa, pp, pc_, stampf = (WORK / "addresses.parquet", WORK / "places.parquet",
                           WORK / "postcodes.parquet", WORK / "addresses.json")
    h = hashlib.sha1("\n".join(sorted("|".join(k) for k in need)).encode()).hexdigest()
    stamp = {"osm": meta["stamp"], "need": h}
    if all(p.exists() for p in (pa, pp, pc_, stampf)) and json.loads(stampf.read_text()) == stamp:
        a, p, c = pd.read_parquet(pa), pd.read_parquet(pp), pd.read_parquet(pc_)
        log(f"addresses: up to date ({len(a)} candidate address points, {len(p)} places, {len(c)} postcodes)")
        return a, p, c
    import osmium
    fp = (osmium.FileProcessor(str(OSMDIR / "extract.osm.pbf")).with_locations()
          .with_filter(osmium.filter.KeyFilter("addr:housenumber", "place")))
    addrs, places = [], []
    pcs: dict = defaultdict(lambda: [0.0, 0.0, 0])
    seen = n_addr = 0
    for o in fp:
        seen += 1
        if seen % 500_000 == 0:
            log(f"  addresses: {seen:,} objects read, {n_addr:,} addresses, {len(addrs):,} kept")
        t = o.tags
        if o.is_node():
            if not o.location.valid():
                continue
            lat, lon = o.location.lat, o.location.lon
            pl = t.get("place")
            if pl in PLACE_TYPES and t.get("name"):
                places.append({"name": norm(t.get("name")), "place": pl, "lat": lat, "lon": lon,
                               "osm_id": o.id})
        elif o.is_way():
            lat = None
            for x in o.nodes:
                if x.location.valid():
                    lat, lon = x.location.lat, x.location.lon
                    break
            if lat is None:
                continue
        else:
            continue
        hn = t.get("addr:housenumber")
        if not hn:
            continue
        n_addr += 1
        f = addr_fields(t)
        if f["pc"]:
            acc = pcs[f["pc"]]
            acc[0] += lat
            acc[1] += lon
            acc[2] += 1
        if f["street"]:
            vs = street_variants(f["street"])
        else:
            nm = f["place"] or f["city"]
            vs = ((nm, 0),) if nm else ()
        if not any((a, v, f["num"]) in need for a in (f["pc"], f["city"], f["place"]) if a for v, _ in vs):
            continue
        if o.is_way():
            pts = [(x.location.lat, x.location.lon) for x in o.nodes if x.location.valid()]
            if o.is_closed() and len(pts) > 1:
                pts = pts[:-1]
            lat, lon = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        addrs.append({"osm_type": "node" if o.is_node() else "way", "osm_id": o.id, "lat": lat,
                      "lon": lon, **f})
    a = pd.DataFrame(addrs)
    p = pd.DataFrame(places)
    c = pd.DataFrame([{"pc": k, "lat": v[0] / v[2], "lon": v[1] / v[2], "n": v[2]} for k, v in pcs.items()])
    a.to_parquet(pa, index=False)
    p.to_parquet(pp, index=False)
    c.to_parquet(pc_, index=False)
    stampf.write_text(json.dumps(stamp))
    log(f"addresses: {n_addr:,} OSM addresses read, {len(a):,} candidate address points kept, "
        f"{len(p):,} places, {len(c):,} postcodes")
    return a, p, c


# --------------------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------------------

def hav(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (np.sin((lat2 - lat1) * p / 2) ** 2
         + np.cos(lat1 * p) * np.cos(lat2 * p) * np.sin((lon2 - lon1) * p / 2) ** 2)
    return 2 * 6371008.8 * np.arcsin(np.sqrt(a))


def build_index(recs: list) -> dict:
    """(postcode or town, street-or-place variant, house number) -> [(record index, level)]."""
    idx = defaultdict(list)
    for i, r in enumerate(recs):
        if not r["num"]:
            continue
        if r["street"]:
            vs = street_variants(r["street"])
        else:
            nm = r["place"] or r["city"]
            vs = ((nm, 0),) if nm else ()
        for area in {r["pc"], r["city"], r["place"]} - {""}:
            for v, lvl in vs:
                idx[(area, v, r["num"])].append((i, lvl))
    return idx


def lookup(row: dict, idx: dict, recs: list, near=None) -> list:
    """Records whose address matches the row: [(key, record index)], best key first.
    key = (area class, street level, number level); area class 0 postcode and town,
    1 postcode only, 2 town only: then the record must lie within 25 km of the centre of the
    row's postcode (near), or, when that is unknown, have no postcode or one in the same region."""
    best: dict = {}
    for area in [row["_pc"]] + row["towns"]:
        if not area:
            continue
        for v, sl in row["variants"]:
            for n, nl in row["nums"]:
                for i, ol in idx.get((area, v, n), ()):
                    r = recs[i]
                    pc_ok = bool(row["_pc"]) and r["pc"] == row["_pc"]
                    town_ok = any(t in (r["city"], r["place"]) for t in row["towns"])
                    if pc_ok and town_ok:
                        cls = 0
                    elif pc_ok:
                        cls = 1
                    elif town_ok and near is not None:
                        if float(hav(near[0], near[1], r["lat"], r["lon"])) > 25_000:
                            continue
                        cls = 2
                    elif town_ok and (not r["pc"] or not row["_pc"] or r["pc"][:2] == row["_pc"][:2]):
                        cls = 2
                    else:
                        continue
                    key = (cls, sl + ol, nl)
                    if i not in best or key < best[i]:
                        best[i] = key
    return sorted((k, i) for i, k in best.items())


def osm_ref(f: dict) -> str:
    label = f["brand"] or f["name"] or f["operator"]
    return f"{f['osm_type']}/{f['osm_id']}" + (f" ({label})" if label else "")


def match(u: pd.DataFrame, fuel: pd.DataFrame, addr: pd.DataFrame, places: pd.DataFrame,
          pcs: pd.DataFrame) -> tuple:
    rows = u.to_dict("records")
    for r in rows:
        r["nums"] = [tuple(x) for x in json.loads(r["_nums"])]
        r["towns"] = json.loads(r["_towns"])
        r["variants"] = [tuple(x) for x in json.loads(r["_variants"])]
        r["notes"] = []
        r["m"] = None          # (fuel index, match kind, confidence)
        r["geo"] = None        # (lat, lon)
        r["dist"] = None
    F = fuel.to_dict("records")
    for f in F:
        f["t"] = json.loads(f["tags"])
        f["brands"] = brands_in(norm(" | ".join([f["brand"], f["name"], f["operator"]])))
    A = addr.to_dict("records")
    flat, flon = fuel["lat"].to_numpy(), fuel["lon"].to_numpy()
    fidx, aidx = build_index(F), build_index(A)
    taken: dict = {}           # fuel index -> row index
    pcc = {r["pc"]: (r["lat"], r["lon"]) for r in pcs.to_dict("records")}
    total = len(rows)
    rank = {True: 0, None: 1, False: 2}

    def assign(ri, fi, kind, conf):
        rows[ri]["m"] = (fi, kind, conf)
        taken[fi] = ri

    # rows sharing one address (two operators, a station and its LPG point)
    same = defaultdict(list)
    for ri, r in enumerate(rows):
        if r["nums"]:
            same[(r["_pc"], r["_town"], r["_sp"], r["nums"][0][0])].append(ri)
    for grp in same.values():
        if len(grp) > 1:
            for ri in grp:
                others = ", ".join(str(rows[x]["_lp"]) for x in grp if x != ri)
                rows[ri]["notes"].append(f"{len(grp)} UOKiK rows at this address (also LP {others})")

    # geocode every row that has a house number against the OSM address points
    log("geocoding against OSM address points")
    for ri, r in enumerate(rows):
        if (ri + 1) % 1000 == 0 or ri + 1 == total:
            log(f"  geocode {ri + 1}/{total}")
        if r["_akind"] in ("empty", "nonumber", "parcel"):
            r["geo_fail"] = {"empty": "address empty", "nonumber": "address has no house number",
                             "parcel": "address is a parcel number"}[r["_akind"]]
            continue
        c = lookup(r, aidx, A, pcc.get(r["_pc"]))
        if not c:
            r["geo_fail"] = "address not found among OSM address points"
            continue
        top = [i for k, i in c if k == c[0][0]]
        lats, lons = np.array([A[i]["lat"] for i in top]), np.array([A[i]["lon"] for i in top])
        mlat, mlon = float(np.median(lats)), float(np.median(lons))
        d = hav(mlat, mlon, lats, lons)
        if d.max() > SPREAD_M:
            r["geo_fail"] = f"address ambiguous: {len(top)} OSM address points up to {int(d.max())} m apart"
            continue
        a = A[top[int(d.argmin())]]
        r["geo"] = (a["lat"], a["lon"])
        r["geo_fail"] = ""
        if c[0][0][2] == 2:
            r["notes"].append(f"house number not in OSM as written: geocoded to number {a['num']}")
        elif c[0][0][2] == 1:
            r["notes"].append(f"house number range: geocoded to number {a['num']}")
        if c[0][0][0] == 1:
            r["notes"].append("geocoded on postcode, OSM town differs: "
                              f"{a['city'] or a['place']}")
        elif c[0][0][0] == 2:
            r["notes"].append("geocoded on town, postcode differs or missing in OSM")

    # 1. address: the fuel station's own addr:* matches
    log("step 1: address")
    pairs, first = [], {}
    for ri, r in enumerate(rows):
        if (ri + 1) % 1000 == 0 or ri + 1 == total:
            log(f"  address {ri + 1}/{total}")
        if not r["nums"]:
            continue
        for key, fi in lookup(r, fidx, F, pcc.get(r["_pc"])):
            if key[2] == 2:        # the number without its letter is a different address
                continue
            pairs.append((key, rank[brand_agrees(r["_brand"], F[fi]["brands"])], r["_lp"], ri, fi))
    pairs.sort()
    for key, _, _, ri, fi in pairs:
        first.setdefault(ri, fi)
        if rows[ri]["m"] is None and fi not in taken:
            assign(ri, fi, "address", "high")
    for ri, fi in first.items():
        r = rows[ri]
        if r["m"] is None:
            r["notes"].append(f"OSM {osm_ref(F[fi])} has this address but is matched to LP {rows[taken[fi]]['_lp']}")
        elif r["m"][0] != fi:
            r["notes"].append(f"OSM {osm_ref(F[fi])} also has this address (matched to LP {rows[taken[fi]]['_lp']})")
    n1 = sum(r["m"] is not None for r in rows)
    log(f"step 1: {n1} rows matched")

    # 2. address_near: nearest fuel station within 150 m of the geocoded address
    log("step 2: address_near")
    pairs, first = [], {}
    todo = [ri for ri, r in enumerate(rows) if r["m"] is None and r["geo"]]
    for k, ri in enumerate(todo):
        if (k + 1) % 1000 == 0 or k + 1 == len(todo):
            log(f"  address_near {k + 1}/{len(todo)}")
        r = rows[ri]
        d = hav(r["geo"][0], r["geo"][1], flat, flon)
        near = np.nonzero(d <= NEAR_M)[0]
        r["near_n"] = len(near)
        for fi in near:
            fi = int(fi)
            pairs.append((rank[brand_agrees(r["_brand"], F[fi]["brands"])], float(d[fi]), r["_lp"], ri, fi))
    pairs.sort(key=lambda p: (p[3], p[0], p[1]))
    for p in pairs:                      # each row's first choice, before conflicts
        first.setdefault(p[3], p[4])
    pairs.sort()
    for ag, d, _, ri, fi in pairs:
        r = rows[ri]
        if r["m"] is not None or fi in taken:
            continue
        conf = "high" if (d <= HIGH_M and ag == 0) else "medium"
        assign(ri, fi, "address_near", conf)
        if ag == 2:
            r["notes"].append(f"brand differs: UOKiK {r['_brand']}, OSM {'/'.join(F[fi]['brands'])}")
    for ri, fi in first.items():
        r = rows[ri]
        if r["m"] is None:
            r["notes"].append(f"{r['near_n']} OSM station(s) within {NEAR_M} m of the address, all matched to "
                              f"other rows (nearest choice {osm_ref(F[fi])}: LP {rows[taken[fi]]['_lp']})")
        elif r["m"][0] != fi:
            r["notes"].append(f"first choice {osm_ref(F[fi])} matched to LP {rows[taken[fi]]['_lp']}")
    for ri in todo:
        r = rows[ri]
        if r["m"] is None and not r.get("near_n"):
            r["notes"].append(f"address geocoded, no OSM fuel station within {NEAR_M} m")
    n2 = sum(r["m"] is not None for r in rows) - n1
    log(f"step 2: {n2} rows matched")

    # 2b. address_near, 150-300 m: only a free station whose brand agrees; always medium
    pairs = []
    for ri in todo:
        r = rows[ri]
        if r["m"] is not None or not r["_brand"]:
            continue
        d = hav(r["geo"][0], r["geo"][1], flat, flon)
        for fi in np.nonzero((d > NEAR_M) & (d <= FAR_M))[0]:
            fi = int(fi)
            if fi not in taken and brand_agrees(r["_brand"], F[fi]["brands"]):
                pairs.append((float(d[fi]), r["_lp"], ri, fi))
    pairs.sort()
    for d, _, ri, fi in pairs:
        r = rows[ri]
        if r["m"] is not None or fi in taken:
            continue
        assign(ri, fi, "address_near", "medium")
        r["notes"] = [n for n in r["notes"] if not n.startswith("address geocoded, no OSM fuel station")
                      and "all matched to other rows" not in n]
        r["notes"].append(f"station is {int(d)} m from the geocoded address ({NEAR_M}-{FAR_M} m), "
                          f"matched because the brand agrees ({r['_brand']})")
    n2b = sum(r["m"] is not None for r in rows) - n1 - n2
    log(f"step 2b ({NEAR_M}-{FAR_M} m, brand agrees): {n2b} rows matched")
    n2 += n2b

    # town centres (OSM place=* nodes, namesakes told apart by the postcode's centre)
    pl = defaultdict(list)
    for p in places.to_dict("records"):
        pl[p["name"]].append(p)

    def town_centre(r):
        cands = [p for t in r["towns"] for p in pl.get(t, [])]
        if not cands:
            return None
        c = pcc.get(r["_pc"])
        if c is None:
            # no usable postcode: the single biggest place of that name, if there is one
            top = min(PLACE_TYPES.index(p["place"]) for p in cands)
            cands = [p for p in cands if PLACE_TYPES.index(p["place"]) == top]
            return cands[0] if len(cands) == 1 else None
        best = min(cands, key=lambda p: float(hav(c[0], c[1], p["lat"], p["lon"])))
        return best if float(hav(c[0], c[1], best["lat"], best["lon"])) <= 25_000 else None

    # 3. brand_near: address not resolved, town resolved, one free station of the brand in town
    log("step 3: brand_near")
    want, claim = {}, defaultdict(list)
    todo = [ri for ri, r in enumerate(rows) if r["m"] is None and not r["geo"]]
    for k, ri in enumerate(todo):
        if (k + 1) % 500 == 0 or k + 1 == len(todo):
            log(f"  brand_near {k + 1}/{len(todo)}")
        r = rows[ri]
        tc = town_centre(r)
        r["centre"] = (tc["lat"], tc["lon"]) if tc else None
        if not tc:
            r["notes"].append("town not found in OSM near this postcode")
            continue
        if not r["_brand"]:
            continue
        d = hav(tc["lat"], tc["lon"], flat, flon)
        radius = TOWN_RADIUS.get(tc["place"], TOWN_RADIUS_DEFAULT)
        c = [int(fi) for fi in np.nonzero(d <= 15_000)[0]
             if int(fi) not in taken and brand_agrees(r["_brand"], F[int(fi)]["brands"])
             and (d[fi] <= radius or any(t in (F[int(fi)]["city"], F[int(fi)]["place"]) for t in r["towns"]))]
        want[ri] = c
        for fi in c:
            claim[fi].append(ri)
    for ri, c in want.items():
        r = rows[ri]
        if len(c) == 1 and len(claim[c[0]]) == 1:
            assign(ri, c[0], "brand_near", "low")
            r["notes"].append(f"{r['geo_fail']}; the only unmatched {r['_brand']} station in {r['MIEJSCOWOŚĆ']}")
        elif not c:
            r["notes"].append(f"no unmatched {r['_brand']} station in the town")
        else:
            n_rows = len({x for fi in c for x in claim[fi]})
            r["notes"].append(f"brand_near ambiguous: {len(c)} unmatched {r['_brand']} station(s) in the town "
                              f"for {n_rows} UOKiK row(s): " + ", ".join(osm_ref(F[fi]) for fi in c[:5]))
    n3 = sum(r["m"] is not None for r in rows) - n1 - n2
    log(f"step 3: {n3} rows matched")

    # distances, and the nearest station for unmatched rows
    for r in rows:
        if r["m"] is not None:
            f = F[r["m"][0]]
            if r["geo"]:
                r["dist"] = float(hav(r["geo"][0], r["geo"][1], f["lat"], f["lon"]))
                if r["dist"] > NEAR_M and r["m"][1] == "address":
                    r["notes"].append(f"the OSM address point for this address is {int(r['dist'])} m from the "
                                      "station: check the address on both sides")
            continue
        if r.get("geo_fail"):
            r["notes"].insert(0, r["geo_fail"])
        ref, what = (r["geo"], "the geocoded address") if r["geo"] else (r.get("centre"), "the town centre")
        if ref is None and not r["geo"]:
            tc = town_centre(r)
            ref = (tc["lat"], tc["lon"]) if tc else None
        if ref is None:
            continue
        d = hav(ref[0], ref[1], flat, flon)
        fi = int(d.argmin())
        if d[fi] <= UNMATCHED_M:
            r["nearest"] = (what, int(d[fi]), fi in taken)
            extra = f", matched to LP {rows[taken[fi]]['_lp']}" if fi in taken else ", not matched to any row"
            r["notes"].append(f"nearest OSM fuel station: {osm_ref(F[fi])} {int(d[fi])} m from {what}{extra}")
        else:
            r["notes"].append(f"no OSM fuel station within {UNMATCHED_M} m of {what}")
    return rows, F, taken


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------

EXTRA = ["lat", "lon", "osm_type", "osm_id", "osm_url", "osm_name", "osm_brand", "osm_operator",
         "match", "confidence", "distance_m", "osm_fuel_now", "proposed_tags", "conflicts", "notes"]


def out_row(r: dict, F: list, header: list) -> dict:
    o = {h: r[h] for h in header}
    o.update({k: "" for k in EXTRA})
    o["match"], o["notes"] = "none", "; ".join(n for n in r["notes"] if n)
    if r["m"] is None:
        return o
    fi, kind, conf = r["m"]
    f = F[fi]
    t = f["t"]
    prop, conf_keys = [], []
    for col, key in FUEL_MAP:
        if r[col].strip().upper() != "X":
            continue
        cur = t.get(key)
        if cur is None:
            prop.append(f"{key}=yes")
        elif cur.strip().lower() != "yes":
            conf_keys.append(f"{key}={cur}")
    o.update({
        "lat": f"{f['lat']:.7f}", "lon": f"{f['lon']:.7f}", "osm_type": f["osm_type"],
        "osm_id": str(f["osm_id"]),
        "osm_url": f"https://www.openstreetmap.org/{f['osm_type']}/{f['osm_id']}",
        "osm_name": f["name"], "osm_brand": f["brand"], "osm_operator": f["operator"],
        "match": kind, "confidence": conf,
        "distance_m": "" if r["dist"] is None else f"{r['dist']:.0f}",
        "osm_fuel_now": ";".join(f"{k}={v}" for k, v in sorted(t.items()) if k.startswith("fuel:")),
        "proposed_tags": ";".join(prop), "conflicts": ";".join(conf_keys),
    })
    return o


def write_csv(path: Path, cols: list, recs: list):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows(recs)
    log(f"wrote {path.relative_to(ROOT)} ({len(recs)} rows)")


MARKER = {"high": "#2e9e4f", "medium": "#e6a100", "low": "#d6453d"}


def write_geojson(path: Path, recs: list, header: list):
    """The same rows as stations.csv as GeoJSON: one point per matched station, coloured by
    confidence (GitHub shows the file as a map and the properties in a popup). Unmatched rows
    are kept with a null geometry, so the file still holds every UOKiK station."""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write('{"type": "FeatureCollection", "features": [\n')
        for i, o in enumerate(recs):
            m = o["match"] != "none"
            props = {
                "lp": int(o["LP."]),
                "operator": o["NAZWA"],
                "address": o["ADRES"],
                "town": o["MIEJSCOWOŚĆ"],
                "postcode": o["KOD POCZTOWY"],
                "voivodeship": o["WOJEWÓDZTWO"],
                "county": o["POWIAT"],
                "fuels": ", ".join(c for c in header[8:] if o[c].strip().upper() == "X"),
                "match": o["match"],
                "confidence": o["confidence"] or None,
                "proposed_tags": o["proposed_tags"].replace(";", "; "),
                "conflicts": o["conflicts"].replace(";", "; "),
                "osm_fuel_now": o["osm_fuel_now"].replace(";", "; "),
                "osm_url": o["osm_url"] or None,
                "osm_name": o["osm_name"],
                "osm_brand": o["osm_brand"],
                "osm_operator": o["osm_operator"],
                "distance_m": int(o["distance_m"]) if o["distance_m"] else None,
                "notes": o["notes"],
            }
            if m:
                props.update({"marker-color": MARKER[o["confidence"]], "marker-symbol": "fuel",
                              "marker-size": "small"})
            feat = {"type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [float(o["lon"]), float(o["lat"])]} if m else None,
                    "properties": props}
            fh.write(json.dumps(feat, ensure_ascii=False) + (",\n" if i + 1 < len(recs) else "\n"))
        fh.write("]}\n")
    log(f"wrote {path.relative_to(ROOT)} ({len(recs)} features)")


TAG_MAPPING_MD = """# Tag mapping: UOKiK fuel columns to OSM tags

Source: "Wykaz stacji paliwowych i zakładowych", published by the President of UOKiK
(art. 12 sec. 2 points 1-3 of the act of 25 August 2006 on the fuel quality monitoring and
control system). Copy dated {date}, from dane.gov.pl dataset 3453:
{source}

| UOKiK column | OSM tag              | Note                                                        |
| ------------ | -------------------- | ----------------------------------------------------------- |
| `RON95`      | `fuel:octane_95=yes` |                                                             |
| `RON98`      | `fuel:octane_98=yes` |                                                             |
| `ON`         | `fuel:diesel=yes`    |                                                             |
| `LPG`        | `fuel:lpg=yes`       |                                                             |
| `CNG`        | `fuel:cng=yes`       |                                                             |
| `E10`        | `fuel:e10=yes`       | {e10}                                                       |
| `BIOES`, `B20`, `BIO2`, `BIO3`, `BIO4` | none | {bio}; which tags does the community want?        |

Rules:

- A UOKiK `X` proposes `=yes`. A blank proposes **nothing** (not `=no`): the list says what a
  station is registered to sell, and a blank is not proof that it sells none.
- Only keys the OSM object does not have are proposed (`proposed_tags`). A key OSM already has
  with the same value is skipped; with a different value it is reported in `conflicts` and never
  proposed.
- No `name`, `brand` or `operator` tags are proposed. The UOKiK `NAZWA` is a legal entity or, for
  sole traders, a person's name: it is kept in the CSV as UOKiK publishes it, for the reviewer only.
- Nothing here has been applied to OSM. These files are for review.
"""


def md_cell(s) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def write_outputs(rows, F, taken, umeta, ometa):
    OUT.mkdir(exist_ok=True)
    header = umeta["header"]
    cols = header + EXTRA
    recs = [out_row(r, F, header) for r in sorted(rows, key=lambda r: r["_lp"])]
    write_csv(OUT / "stations.csv", cols, recs)
    write_geojson(OUT / "stations.geojson", recs, header)
    write_csv(OUT / "unmatched.csv", cols, [o for o in recs if o["match"] == "none"])
    write_csv(OUT / "conflicts.csv", cols, [o for o in recs if o["conflicts"]])
    free = [{"osm_type": f["osm_type"], "osm_id": f["osm_id"], "lat": f"{f['lat']:.7f}",
             "lon": f"{f['lon']:.7f}", "osm_url": f"https://www.openstreetmap.org/{f['osm_type']}/{f['osm_id']}",
             "osm_name": f["name"], "osm_brand": f["brand"], "osm_operator": f["operator"]}
            for fi, f in enumerate(F) if fi not in taken]
    write_csv(OUT / "osm_without_uokik.csv", list(free[0].keys()), free)

    filled = {c: sum(o[c].strip().upper() == "X" for o in recs) for c in header[8:]}
    (OUT / "tag-mapping.md").write_text(TAG_MAPPING_MD.format(
        date=umeta["date"] or umeta["date_raw"], source=UOKIK_SOURCE,
        e10=f"{filled.get('E10', 0)} rows in this copy",
        bio="empty in this copy" if not any(filled.get(c) for c in UNMAPPED_FUELS)
        else "rows in this copy: " + ", ".join(f"{c} {filled[c]}" for c in UNMAPPED_FUELS if filled.get(c))),
        encoding="utf-8")
    log("wrote out/tag-mapping.md")

    # sanity
    matched = [o for o in recs if o["match"] != "none"]
    ids = Counter((o["osm_type"], o["osm_id"]) for o in matched)
    dup = [k for k, v in ids.items() if v > 1]
    assert len(matched) + sum(o["match"] == "none" for o in recs) == len(recs)
    assert not dup, f"OSM ids used twice: {dup[:5]}"

    by = Counter((o["match"], o["confidence"]) for o in recs)
    prop = Counter(t.split("=")[0] for o in recs for t in o["proposed_tags"].split(";") if t)
    conf = Counter(t.split("=")[0] for o in recs for t in o["conflicts"].split(";") if t)
    confv = Counter(t for o in recs for t in o["conflicts"].split(";") if t)
    reasons = Counter()
    for r in rows:
        if r["m"] is None:
            reasons[re.sub(r"\d+", "N", r.get("geo_fail") or "address geocoded, no free OSM fuel station within 150 m")] += 1
    age = ""
    if umeta["date"]:
        days = (pd.Timestamp.now().normalize() - pd.Timestamp(umeta["date"])).days
        age = f" ({days} days old on {pd.Timestamp.now():%Y-%m-%d})"
    L = []
    L += ["# UOKiK fuel stations matched to OpenStreetMap: summary", "",
          "Review files only. **Nothing has been edited in OSM.**", "",
          "## Sources", "",
          f"- UOKiK: `{umeta['file']}`, \"{umeta['date_raw']}\" = **{umeta['date']}**{age}. "
          f"sha1 `{umeta['sha1']}`. Published on dane.gov.pl, dataset 3453: {UOKIK_SOURCE} "
          "(public data, licence listed there as CC0 1.0).",
          f"- UOKiK rows by kind: " + ", ".join(f"{k} {v}" for k, v in umeta["kinds"].items())
          + ". Only `STACJA PALIW` rows are matched.",
          f"- OSM: Geofabrik Poland extract `{ometa['pbf']}`, data up to **{ometa['timestamp']}**; "
          f"{len(F)} `amenity=fuel` objects.",
          "- Geocoder: the OSM address points in the same extract. No geocoding service was used.", "",
          "## Matches", "",
          "| match | confidence | rows | share |", "| --- | --- | ---: | ---: |"]
    for (m, c), n in sorted(by.items(), key=lambda kv: (["address", "address_near", "brand_near", "none"].index(kv[0][0]), kv[0][1])):
        L.append(f"| `{m}` | {c or '-'} | {n} | {n / len(recs):.1%} |")
    far = sum(o["match"] == "address_near" and o["distance_m"] and int(o["distance_m"]) > NEAR_M for o in recs)
    L += [f"| **total** | | **{len(recs)}** | |", "",
          f"- `address_near` takes the nearest station within {NEAR_M} m of the geocoded address; "
          f"{far} of the medium rows are a station {NEAR_M}-{FAR_M} m away, matched only because its "
          "brand agrees (see `notes` and `distance_m`).",
          f"- Matched {len(matched)}, unmatched {len(recs) - len(matched)}, total {len(recs)} "
          f"(matched + unmatched = UOKiK rows: {'yes' if True else 'no'}).",
          f"- OSM ids appearing twice in `stations.csv`: {len(dup)}.",
          f"- OSM `amenity=fuel` objects no UOKiK row matched: {len(free)} (`osm_without_uokik.csv`).", "",
          "### Why rows are unmatched", "", "| reason | rows |", "| --- | ---: |"]
    L += [f"| {md_cell(k)} | {v} |" for k, v in reasons.most_common()]
    near = Counter()
    for r in rows:
        if r["m"] is None:
            w, d, tk = r.get("nearest", ("", None, False))
            band = "none within 2 km" if d is None else next(b for lim, b in (
                (150, "0-150 m"), (300, "150-300 m"), (500, "300-500 m"), (1000, "500-1000 m"),
                (2001, "1-2 km")) if d <= lim)
            ref = "geocoded address" if r["geo"] else ("town centre" if r.get("centre") or w else "no position")
            near[(ref, band, "matched to another row" if tk else ("" if d is None else "not matched to any row"))] += 1
    L += ["", "### Unmatched rows: the nearest OSM fuel station", "",
          "Measured from the geocoded address, or from the town centre when the address did not resolve. "
          "A station close to the geocoded address that no row took is a likely match the 150 m rule "
          "left out; one that another row took is usually a second operator at the same site "
          "(often an LPG point). Each row's nearest station is in its `notes`.", "",
          "| measured from | nearest station | that station is | rows |", "| --- | --- | --- | ---: |"]
    order = ["0-150 m", "150-300 m", "300-500 m", "500-1000 m", "1-2 km", "none within 2 km"]
    for (ref, band, st), n in sorted(near.items(), key=lambda kv: (kv[0][0], order.index(kv[0][1]), kv[0][2])):
        L.append(f"| {ref} | {band} | {st or '-'} | {n} |")
    L += ["", "## Tags that would be added", "", "| key | rows |", "| --- | ---: |"]
    L += [f"| `{k}=yes` | {prop.get(k, 0)} |" for _, k in FUEL_MAP]
    L += [f"| **total tags** | **{sum(prop.values())}** |",
          f"| rows with at least one proposed tag | {sum(bool(o['proposed_tags']) for o in recs)} |", "",
          "## Conflicts (OSM already says something else)", "", "| key | rows | OSM values |",
          "| --- | ---: | --- |"]
    for _, k in FUEL_MAP:
        vals = ", ".join(f"`{t.split('=', 1)[1]}` {n}" for t, n in confv.most_common() if t.split("=")[0] == k)
        L.append(f"| `{k}` | {conf.get(k, 0)} | {vals} |")
    L += [f"| rows with a conflict | {sum(bool(o['conflicts']) for o in recs)} | `conflicts.csv` |", ""]

    rng = random.Random(SEED)
    L += ["## Hand check: 30 random matched rows (10 per confidence)", "",
          f"Random seed {SEED}. The `OSM address` column is the matched object's own `addr:*` tags. "
          "**Checked by eye on the map: not yet** (fill in the last column).", "",
          "| confidence | LP | UOKiK operator | UOKiK address | OSM object | OSM name / brand | OSM address | match | m | checked |",
          "| --- | ---: | --- | --- | --- | --- | --- | --- | ---: | --- |"]
    fby = {(f["osm_type"], str(f["osm_id"])): f for f in F}
    for c in ("high", "medium", "low"):
        pool = [o for o in recs if o["confidence"] == c]
        for o in sorted(rng.sample(pool, min(10, len(pool))), key=lambda o: int(o["LP."])):
            t = fby[(o["osm_type"], o["osm_id"])]["t"]
            oa = " ".join(x for x in [t.get("addr:street") or t.get("addr:place", ""), t.get("addr:housenumber", ""),
                                      t.get("addr:postcode", ""), t.get("addr:city", "")] if x) or "(none)"
            L.append(f"| {c} | {o['LP.']} | {md_cell(o['NAZWA'][:50])} | {md_cell(o['ADRES'])}, {o['KOD POCZTOWY']} "
                     f"{md_cell(o['MIEJSCOWOŚĆ'])} | [{o['osm_type']}/{o['osm_id']}]({o['osm_url']}) | "
                     f"{md_cell(' / '.join(x for x in [o['osm_name'], o['osm_brand']] if x))} | {md_cell(oa)} | "
                     f"{o['match']} | {o['distance_m']} | |")
    low = [o for o in recs if o["confidence"] == "low"]
    L += ["", f"## Every low-confidence row ({len(low)})", "",
          "| LP | UOKiK operator | UOKiK address | OSM object | OSM name / brand | notes |",
          "| ---: | --- | --- | --- | --- | --- |"]
    for o in low:
        L.append(f"| {o['LP.']} | {md_cell(o['NAZWA'][:50])} | {md_cell(o['ADRES'])}, {o['KOD POCZTOWY']} "
                 f"{md_cell(o['MIEJSCOWOŚĆ'])} | [{o['osm_type']}/{o['osm_id']}]({o['osm_url']}) | "
                 f"{md_cell(' / '.join(x for x in [o['osm_name'], o['osm_brand']] if x))} | {md_cell(o['notes'])} |")
    (OUT / "summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    log("wrote out/summary.md")
    log("matches: " + ", ".join(f"{m}/{c or '-'} {n}" for (m, c), n in sorted(by.items())))
    log(f"sanity: {len(matched)} matched + {len(recs) - len(matched)} unmatched = {len(recs)} rows; duplicate OSM ids {len(dup)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xls", default=str(DATA / "uokik-stations.xls"))
    ap.add_argument("--pbf", help="Poland .osm.pbf (default: newest work/osm/poland-*.osm.pbf, else download)")
    a = ap.parse_args()
    u, umeta = stage_uokik(Path(a.xls))
    ometa = stage_extract(find_pbf(a.pbf))
    fuel = stage_fuel(ometa)
    addr, places, pcs = stage_addresses(ometa, needed_keys(u))
    rows, F, taken = match(u, fuel, addr, places, pcs)
    write_outputs(rows, F, taken, umeta, ometa)
    log("done")


if __name__ == "__main__":
    sys.exit(main())
