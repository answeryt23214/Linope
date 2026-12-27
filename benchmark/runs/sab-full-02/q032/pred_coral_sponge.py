#!/usr/bin/env python3
"""
Raster analysis of elevation / environmental factors influencing coral and sponge
distribution at Santa Catalina Island.

Pipeline
--------
1. Raster analysis : derive terrain *slope* (degrees) and *aspect* (degrees, compass
   azimuth of the down-slope direction) from the Catalina bathymetry/elevation DEM
   (CatalinaBathymetry.tif, EPSG:3310, NAD83 / California Albers, 88.03 m cells) with
   Horn's (1981) 3x3 finite-difference operator - the same algorithm used by
   `gdaldem slope` / `gdaldem aspect`.  The derived grids are written as GeoTIFFs.
2. Database update : the coral / sponge occurrence records
   (CoralandSpongeCatalina.geojson) are stored in a SQLite database and enriched with
   the analysed raster values (elevation, slope, aspect, slope class, aspect compass
   sector), plus raster statistics and per-vernacular-name aggregates.
3. Visualisation   : the *updated database* is queried to draw the mean slope and mean
   aspect distribution of every coral and sponge vernacular name of Catalina Island
   -> pred_results/CoralandSponge.png

The program is standalone and idempotent (re-running updates the database in place).

Usage
-----
    python pred_coral_sponge.py
"""

from __future__ import annotations

import datetime as _dt
import sqlite3
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from matplotlib.patches import Patch
from rasterio.transform import rowcol
from rasterio.warp import transform as warp_transform

# --------------------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "benchmark" / "datasets" / "CoralSponge"
BATHY_TIF = DATASET / "CatalinaBathymetry.tif"
OCCURRENCES = DATASET / "CoralandSpongeCatalina.geojson"
DERIVED = ROOT / "derived"
SLOPE_TIF = DERIVED / "CatalinaSlopeDegrees.tif"
ASPECT_TIF = DERIVED / "CatalinaAspectDegrees.tif"
DB_PATH = ROOT / "CatalinaCoralSponge.sqlite"
OUT_PNG = ROOT / "pred_results" / "CoralandSponge.png"

SLOPE_NODATA = -1.0
ASPECT_NODATA = -1.0  # GDAL convention: -1 marks flat/undefined aspect

SLOPE_CLASSES = [
    ("flat (0-1 deg)", 0.0, 1.0),
    ("gentle (1-5 deg)", 1.0, 5.0),
    ("moderate (5-15 deg)", 5.0, 15.0),
    ("steep (15-30 deg)", 15.0, 30.0),
    ("very steep (>30 deg)", 30.0, 1e9),
]

COMPASS_16 = [
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
]


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def log(msg: str) -> None:
    print(msg, flush=True)


def clean(value):
    """Convert numpy / NaN values into something sqlite can store."""
    if value is None:
        return None
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return None if not np.isfinite(f) else f
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_, bool)):
        return int(value)
    return value


def compass_sector(aspect_deg: float) -> str | None:
    """16-point compass sector of an aspect azimuth."""
    if aspect_deg is None or not np.isfinite(aspect_deg) or aspect_deg < 0:
        return None
    idx = int(((aspect_deg % 360.0) + 11.25) // 22.5) % 16
    return COMPASS_16[idx]


def slope_class(slope_deg: float) -> str | None:
    if slope_deg is None or not np.isfinite(slope_deg) or slope_deg < 0:
        return None
    for name, lo, hi in SLOPE_CLASSES:
        if lo <= slope_deg < hi:
            return name
    return SLOPE_CLASSES[-1][0]


def taxon_group(vernacular: str | None) -> str:
    """Coral / sponge taxonomy group of a vernacular name category."""
    if not vernacular:
        return "other"
    v = vernacular.lower()
    if "sponge" in v:
        return "sponge"
    if "coral" in v or "sea pen" in v or v.endswith("pen"):
        # sea pens (Pennatulacea) are octocorals -> coral group
        return "coral"
    return "other"


def circular_stats(angles_deg: np.ndarray) -> tuple[float, float, float]:
    """Circular mean direction (deg, 0-360), resultant length R, circular std (deg)."""
    a = np.asarray(angles_deg, dtype="float64")
    a = a[np.isfinite(a) & (a >= 0)]
    if a.size == 0:
        return (np.nan, np.nan, np.nan)
    rad = np.deg2rad(a)
    sin_m = float(np.mean(np.sin(rad)))
    cos_m = float(np.mean(np.cos(rad)))
    r = float(np.hypot(sin_m, cos_m))
    mean_dir = float(np.rad2deg(np.arctan2(sin_m, cos_m)) % 360.0)
    circ_std = float(
        np.nan if r <= 0 else np.rad2deg(np.sqrt(-2.0 * np.log(min(max(r, 1e-12), 1.0))))
    )
    return (mean_dir, r, circ_std)


# --------------------------------------------------------------------------------------
# 1. Raster analysis : slope and aspect from the elevation/bathymetry grid
# --------------------------------------------------------------------------------------
def horn_slope_aspect(elev: np.ndarray, dx: float, dy: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Horn (1981) 3x3 finite differences, identical in convention to GDAL's
    `gdaldem slope -p -alg Horn` and `gdaldem aspect -alg Horn`.

        a b c        dz/dx = ((c + 2f + i) - (a + 2d + g)) / (8 * dx)     (east +)
        d e f        dz/dn = ((a + 2b + c) - (g + 2h + i)) / (8 * dy)     (north +)
        g h i

        slope  = atan(hypot(dz/dx, dz/dn))                [degrees]
        aspect = atan2(-dz/dx, -dz/dn) mod 360            [degrees clockwise from north]
                 (direction the surface faces = down-slope azimuth, -1 when flat)

    `dx`, `dy` are the (positive) cell sizes in map units.
    """
    z = np.pad(elev.astype("float64"), 1, mode="edge")
    a = z[:-2, :-2]
    b = z[:-2, 1:-1]
    c = z[:-2, 2:]
    d = z[1:-1, :-2]
    f = z[1:-1, 2:]
    g = z[2:, :-2]
    h = z[2:, 1:-1]
    i = z[2:, 2:]

    dzdx = ((c + 2.0 * f + i) - (a + 2.0 * d + g)) / (8.0 * dx)   # + towards east
    dzdn = ((a + 2.0 * b + c) - (g + 2.0 * h + i)) / (8.0 * dy)   # + towards north

    slope = np.degrees(np.arctan(np.hypot(dzdx, dzdn)))
    aspect = np.degrees(np.arctan2(-dzdx, -dzdn)) % 360.0

    flat = (dzdx == 0.0) & (dzdn == 0.0)
    aspect = np.where(flat, ASPECT_NODATA, aspect)
    return slope.astype("float32"), aspect.astype("float32")


def raster_analysis() -> dict:
    """Compute slope / aspect grids, persist them as GeoTIFF and return the grid arrays."""
    log("[1/4] Raster analysis: slope & aspect from CatalinaBathymetry.tif")

    with rasterio.open(BATHY_TIF) as ds:
        elev = ds.read(1)
        transform = ds.transform
        crs = ds.crs
        profile = ds.profile.copy()
        width, height = ds.width, ds.height
        bounds = ds.bounds

    dx = abs(float(transform.a))
    dy = abs(float(transform.e))
    log(f"      grid {height} x {width}, cell size {dx:.4f} m, CRS {crs}")

    slope, aspect = horn_slope_aspect(elev, dx, dy)

    DERIVED.mkdir(parents=True, exist_ok=True)
    out_profile = profile.copy()
    out_profile.update(
        dtype="float32",
        count=1,
        nodata=SLOPE_NODATA,
        compress="deflate",
        tiled=True,
        blockxsize=128,
        blockysize=128,
    )
    with rasterio.open(SLOPE_TIF, "w", **{**out_profile, "nodata": SLOPE_NODATA}) as dst:
        dst.write(slope, 1)
        dst.set_band_description(1, "slope_degrees")
        dst.update_tags(1, UNITS="degrees", ALGORITHM="Horn 1981 (3x3)", SOURCE=BATHY_TIF.name)
    with rasterio.open(ASPECT_TIF, "w", **{**out_profile, "nodata": ASPECT_NODATA}) as dst:
        dst.write(aspect, 1)
        dst.set_band_description(1, "aspect_degrees")
        dst.update_tags(
            1,
            UNITS="degrees clockwise from north (down-slope azimuth)",
            ALGORITHM="Horn 1981 (3x3)",
            SOURCE=BATHY_TIF.name,
        )

    log(f"      slope  deg: min {slope.min():.2f} max {slope.max():.2f} mean {slope.mean():.3f}")
    valid = aspect[aspect >= 0]
    log(f"      aspect deg: min {valid.min():.2f} max {valid.max():.2f} "
        f"mean(circular) {circular_stats(valid)[0]:.2f}  flat cells {int((aspect < 0).sum())}")
    log(f"      written -> {SLOPE_TIF.relative_to(ROOT)}, {ASPECT_TIF.relative_to(ROOT)}")

    return {
        "elev": elev.astype("float32"),
        "slope": slope,
        "aspect": aspect,
        "transform": transform,
        "crs": crs,
        "bounds": bounds,
        "dx": dx,
        "dy": dy,
        "width": width,
        "height": height,
        "source": BATHY_TIF.name,
    }


# --------------------------------------------------------------------------------------
# 2. Sampling of the analysed grids at the occurrence locations
# --------------------------------------------------------------------------------------
def sample_occurrences(grids: dict) -> pd.DataFrame:
    log("[2/4] Sampling slope / aspect / elevation at coral & sponge occurrences")

    import json

    with open(OCCURRENCES, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    records = [feat["properties"] for feat in payload["features"]]
    df = pd.DataFrame.from_records(records)
    log(f"      {len(df)} occurrence records, {df['VernacularNameCategory'].nunique()} "
        f"vernacular name categories")

    lon = df["longitude"].astype(float).to_numpy()
    lat = df["latitude"].astype(float).to_numpy()
    xs, ys = warp_transform("EPSG:4326", grids["crs"].to_wkt(), lon.tolist(), lat.tolist())
    xs = np.asarray(xs, dtype="float64")
    ys = np.asarray(ys, dtype="float64")

    rows, cols = rowcol(grids["transform"], xs.tolist(), ys.tolist())
    rows = np.asarray(rows, dtype="int64")
    cols = np.asarray(cols, dtype="int64")

    h, w = grids["elev"].shape
    inside = (rows >= 0) & (rows < h) & (cols >= 0) & (cols < w)
    r_safe = np.where(inside, rows, 0)
    c_safe = np.where(inside, cols, 0)

    elev_v = grids["elev"][r_safe, c_safe].astype("float64")
    slope_v = grids["slope"][r_safe, c_safe].astype("float64")
    aspect_v = grids["aspect"][r_safe, c_safe].astype("float64")
    elev_v = np.where(inside, elev_v, np.nan)
    slope_v = np.where(inside, slope_v, np.nan)
    aspect_v = np.where(inside, aspect_v, np.nan)

    df["x_albers"] = xs
    df["y_albers"] = ys
    df["elevation_m"] = elev_v                      # negative = below sea level (bathymetry)
    df["slope_deg"] = slope_v
    df["aspect_deg"] = aspect_v                     # -1 = flat / undefined
    df["aspect_compass"] = [compass_sector(a) for a in aspect_v]
    df["slope_class"] = [slope_class(s) for s in slope_v]
    df["taxon_group"] = [taxon_group(v) for v in df["VernacularNameCategory"]]
    df["in_raster"] = inside.astype(int)

    log(f"      points inside raster: {int(inside.sum())}/{len(df)}")
    log(f"      coral={int((df.taxon_group == 'coral').sum())} "
        f"sponge={int((df.taxon_group == 'sponge').sum())} "
        f"other={int((df.taxon_group == 'other').sum())}")
    return df


# --------------------------------------------------------------------------------------
# 3. Database update
# --------------------------------------------------------------------------------------
OCC_COLUMNS = [
    ("OBJECTID", "INTEGER PRIMARY KEY"),
    ("ShallowFlag", "INTEGER"),
    ("DatasetID", "TEXT"),
    ("CatalogNumber", "INTEGER"),
    ("SampleID", "TEXT"),
    ("Repository", "TEXT"),
    ("ScientificName", "TEXT"),
    ("VernacularNameCategory", "TEXT"),
    ("TaxonRank", "TEXT"),
    ("IdentificationQualifier", "TEXT"),
    ("Locality", "TEXT"),
    ("latitude", "REAL"),
    ("longitude", "REAL"),
    ("DepthInMeters", "REAL"),
    ("DepthMethod", "TEXT"),
    ("ObservationDate", "TEXT"),
    ("SurveyID", "TEXT"),
    ("Station", "TEXT"),
    ("EventID", "TEXT"),
    ("SamplingEquipment", "TEXT"),
    ("LocationAccuracy", "TEXT"),
    ("RecordType", "TEXT"),
    ("DataProvider", "TEXT"),
    # --- raster analysis results ------------------------------------------------------
    ("x_albers", "REAL"),
    ("y_albers", "REAL"),
    ("elevation_m", "REAL"),
    ("slope_deg", "REAL"),
    ("aspect_deg", "REAL"),
    ("aspect_compass", "TEXT"),
    ("slope_class", "TEXT"),
    ("taxon_group", "TEXT"),
    ("in_raster", "INTEGER"),
    ("updated_at", "TEXT"),
]


def update_database(grids: dict, df: pd.DataFrame) -> dict:
    """Create / update the SQLite database with the raster analysis results."""
    log(f"[3/4] Updating database {DB_PATH.name}")

    sqlite_file = DB_PATH
    if sqlite_file.exists():
        sqlite_file.unlink()
    conn = sqlite3.connect(sqlite_file)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    cur = conn.cursor()

    # ---- occurrences table (attribute data + sampled raster results) ------------------
    cur.execute(f"DROP TABLE IF EXISTS occurrences")
    cols_sql = ",\n        ".join(f'"{n}" {t}' for n, t in OCC_COLUMNS)
    cur.execute(f"CREATE TABLE occurrences (\n        {cols_sql}\n)")
    names = [n for n, _ in OCC_COLUMNS]
    now = _dt.datetime.now().isoformat(timespec="seconds")
    placeholders = ",".join("?" for _ in names)
    insert_sql = (
        f"INSERT INTO occurrences ({','.join('\"' + n + '\"' for n in names)}) "
        f"VALUES ({placeholders})"
        f" ON CONFLICT(OBJECTID) DO UPDATE SET "
        + ",".join(f'"{n}"=excluded."{n}"' for n in names if n != "OBJECTID")
    )
    rows = []
    for rec in df.to_dict("records"):
        rows.append(tuple(clean(rec.get(n)) for n in names[:-1]) + (now,))
    cur.executemany(insert_sql, rows)
    conn.commit()

    # ---- derived tables : raster statistics & per vernacular name aggregates ----------
    cur.execute("DROP TABLE IF EXISTS raster_analysis_summary")
    cur.execute(
        """
        CREATE TABLE raster_analysis_summary (
            variable        TEXT PRIMARY KEY,
            source_raster   TEXT,
            derived_raster  TEXT,
            units           TEXT,
            algorithm       TEXT,
            crs             TEXT,
            cell_size_m     REAL,
            valid_cells     INTEGER,
            min             REAL,
            p05             REAL,
            mean            REAL,
            median          REAL,
            p95             REAL,
            max             REAL,
            std             REAL,
            updated_at      TEXT
        )
        """
    )

    def describe(variable, derived, units, algo, arr, mask=None, circular=False):
        a = np.asarray(arr, dtype="float64").ravel()
        if mask is not None:
            a = a[np.asarray(mask).ravel()]
        a = a[np.isfinite(a)]
        mean_val = circular_stats(a)[0] if circular else float(np.mean(a))
        return (
            variable, grids["source"], derived, units, algo,
            str(grids["crs"].to_string()), float(grids["dx"]),
            int(a.size),
            float(np.min(a)), float(np.percentile(a, 5)), float(mean_val),
            float(np.median(a)), float(np.percentile(a, 95)), float(np.max(a)),
            float(np.std(a)), now,
        )

    cur.execute(
        "INSERT INTO raster_analysis_summary VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        describe("elevation", None, "metres (NAVD88-like DEM: <0 = bathymetry)", "source DEM",
                 grids["elev"]),
    )
    cur.execute(
        "INSERT INTO raster_analysis_summary VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        describe("slope", SLOPE_TIF.name, "degrees", "Horn 1981 3x3 finite differences",
                 grids["slope"], grids["slope"] >= 0, circular=False),
    )
    cur.execute(
        "INSERT INTO raster_analysis_summary VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        describe("aspect", ASPECT_TIF.name,
                 "degrees clockwise from north (mean = circular mean)",
                 "Horn 1981 3x3 finite differences (down-slope azimuth)",
                 grids["aspect"], grids["aspect"] >= 0, circular=True),
    )
    conn.commit()

    # ---- per vernacular name aggregation straight from the updated table --------------
    cur.execute("DROP TABLE IF EXISTS vernacular_slope_aspect_summary")
    cur.execute(
        """
        CREATE TABLE vernacular_slope_aspect_summary (
            VernacularNameCategory  TEXT PRIMARY KEY,
            taxon_group             TEXT,
            n_records               INTEGER,
            n_with_slope            INTEGER,
            mean_slope_deg          REAL,
            std_slope_deg           REAL,
            median_slope_deg        REAL,
            min_slope_deg           REAL,
            max_slope_deg           REAL,
            mean_aspect_deg         REAL,
            aspect_resultant_len    REAL,
            circular_std_deg        REAL,
            n_with_aspect           INTEGER,
            mean_elevation_m        REAL,
            mean_depth_m            REAL,
            dominant_aspect_sector  TEXT,
            updated_at              TEXT
        )
        """
    )

    q = """SELECT VernacularNameCategory, slope_deg, aspect_deg, elevation_m,
                  DepthInMeters, taxon_group, slope_class, aspect_compass
           FROM occurrences WHERE taxon_group IN ('coral','sponge')"""
    raw = pd.read_sql_query(q, conn)
    out_rows = []
    for vern, grp in raw.groupby("VernacularNameCategory"):
        sl = grp["slope_deg"].to_numpy(dtype="float64")
        sl_valid = sl[np.isfinite(sl) & (sl >= 0)]
        asp = grp["aspect_deg"].to_numpy(dtype="float64")
        asp_valid = asp[np.isfinite(asp) & (asp >= 0)]
        mean_dir, r_len, cstd = circular_stats(asp_valid) if asp_valid.size else (np.nan, np.nan, np.nan)
        sectors = pd.Series([compass_sector(a) for a in asp_valid]).dropna()
        dominant = sectors.value_counts().idxmax() if not sectors.empty else None
        out_rows.append(
            (
                vern, grp["taxon_group"].iloc[0], int(len(grp)), int(sl_valid.size),
                float(np.mean(sl_valid)) if sl_valid.size else None,
                float(np.std(sl_valid)) if sl_valid.size else None,
                float(np.median(sl_valid)) if sl_valid.size else None,
                float(np.min(sl_valid)) if sl_valid.size else None,
                float(np.max(sl_valid)) if sl_valid.size else None,
                None if not np.isfinite(mean_dir) else mean_dir,
                None if not np.isfinite(r_len) else r_len,
                None if not np.isfinite(cstd) else cstd,
                int(asp_valid.size),
                float(np.nanmean(grp["elevation_m"].to_numpy(dtype="float64"))),
                float(np.nanmean(grp["DepthInMeters"].to_numpy(dtype="float64"))),
                dominant, now,
            )
        )
    cur.executemany(
        f"INSERT OR REPLACE INTO vernacular_slope_aspect_summary VALUES "
        f"({','.join('?' * 17)})",
        out_rows,
    )

    # ---- slope-class cross tabulation (environmental factor distribution) -------------
    cur.execute("DROP TABLE IF EXISTS slope_class_distribution")
    cur.execute(
        """
        CREATE TABLE slope_class_distribution (
            VernacularNameCategory TEXT,
            slope_class            TEXT,
            n_records              INTEGER,
            pct_of_category        REAL,
            PRIMARY KEY (VernacularNameCategory, slope_class)
        )
        """
    )
    dist_rows = []
    for vern, grp in raw.groupby("VernacularNameCategory"):
        counts = grp["slope_class"].value_counts()
        total = int(counts.sum())
        for cls, n in counts.items():
            dist_rows.append((vern, cls, int(n), 100.0 * n / total if total else None))
    cur.executemany("INSERT OR REPLACE INTO slope_class_distribution VALUES (?,?,?,?)", dist_rows)

    # ---- provenance / index tables ----------------------------------------------------
    cur.execute("DROP TABLE IF EXISTS analysis_metadata")
    cur.execute(
        """
        CREATE TABLE analysis_metadata (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    cur.executemany(
        "INSERT OR REPLACE INTO analysis_metadata VALUES (?,?)",
        [
            ("dataset", "Catalina Island coral & sponge occurrences"),
            ("occurrence_source", str(OCCURRENCES.name)),
            ("elevation_raster", str(BATHY_TIF.name)),
            ("slope_raster", str(SLOPE_TIF.name)),
            ("aspect_raster", str(ASPECT_TIF.name)),
            ("algorithm", "Horn 1981 3x3 finite differences (GDAL gdaldem convention)"),
            ("cell_size_m", f"{grids['dx']:.6f}"),
            ("crs", str(grids["crs"].to_string())),
            ("raster_grid", f"{grids['height']} x {grids['width']}"),
            ("n_occurrences", str(len(df))),
            ("n_coral", str(int((df.taxon_group == 'coral').sum()))),
            ("n_sponge", str(int((df.taxon_group == 'sponge').sum()))),
            ("n_other_excluded", str(int((df.taxon_group == 'other').sum()))),
            ("run_timestamp", now),
        ],
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_occ_vernacular ON occurrences(VernacularNameCategory)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_occ_group ON occurrences(taxon_group)")
    conn.commit()

    n_occ = cur.execute("SELECT COUNT(*) FROM occurrences").fetchone()[0]
    n_sum = cur.execute("SELECT COUNT(*) FROM vernacular_slope_aspect_summary").fetchone()[0]
    conn.close()
    log(f"      occurrences rows      : {n_occ}")
    log(f"      vernacular summaries  : {n_sum}")
    log(f"      tables: occurrences, raster_analysis_summary, "
        f"vernacular_slope_aspect_summary, slope_class_distribution, analysis_metadata")
    return {"n_occ": n_occ, "n_summary": n_sum}


# --------------------------------------------------------------------------------------
# 4. Visualisation from the updated database
# --------------------------------------------------------------------------------------
def visualise() -> Path:
    log("[4/4] Visualising mean slope & aspect per vernacular name (from the database)")

    conn = sqlite3.connect(DB_PATH)
    summary = pd.read_sql_query(
        """
        SELECT VernacularNameCategory AS vernacular, taxon_group, n_records,
               mean_slope_deg, std_slope_deg, median_slope_deg,
               mean_aspect_deg, aspect_resultant_len, circular_std_deg,
               mean_elevation_m, mean_depth_m, dominant_aspect_sector
        FROM vernacular_slope_aspect_summary
        ORDER BY mean_slope_deg DESC
        """,
        conn,
    )
    pts = pd.read_sql_query(
        """
        SELECT VernacularNameCategory AS vernacular, taxon_group,
               slope_deg, aspect_deg
        FROM occurrences
        WHERE taxon_group IN ('coral','sponge') AND slope_deg IS NOT NULL
        """,
        conn,
    )
    conn.close()

    order = summary["vernacular"].tolist()
    cmap = plt.get_cmap("tab20")
    colors = {v: cmap(i % 20) for i, v in enumerate(order)}
    group_tag = {r.vernacular: r.taxon_group for r in summary.itertuples()}

    def label(v: str) -> str:
        return f"{v}  ({group_tag.get(v, '')}, n={int(summary.loc[summary.vernacular == v, 'n_records'].iloc[0])})"

    fig = plt.figure(figsize=(20, 16))
    gs = fig.add_gridspec(2, 2, hspace=0.40, wspace=0.30,
                          top=0.885, bottom=0.055, left=0.075, right=0.985)

    # ---------------- panel A : mean slope ------------------------------------------
    ax_a = fig.add_subplot(gs[0, 0])
    y = np.arange(len(order))[::-1]
    mean_slope = summary["mean_slope_deg"].to_numpy()
    std_slope = summary["std_slope_deg"].to_numpy()
    ax_a.barh(
        y, mean_slope, xerr=std_slope, capsize=3, height=0.68,
        color=[colors[v] for v in order], edgecolor="black", linewidth=0.6,
        error_kw=dict(ecolor="0.35", lw=1.0),
    )
    ax_a.set_yticks(y)
    ax_a.set_yticklabels([label(v) for v in order], fontsize=9)
    for yi, mi, si in zip(y, mean_slope, std_slope):
        ax_a.text(mi + si + 0.18, yi, f"{mi:.2f}", va="center", fontsize=8.5, color="0.15")
    ax_a.set_xlabel("Mean slope (degrees)", fontsize=10)
    ax_a.set_title("A. Mean terrain slope (±1 SD) per coral / sponge vernacular name",
                   fontsize=12, fontweight="bold")
    ax_a.grid(axis="x", ls=":", alpha=0.5)
    ax_a.set_axisbelow(True)
    ax_a.set_xlim(0, float(np.nanmax(mean_slope + std_slope)) * 1.18)

    # ---------------- panel B : mean aspect (polar vectors) -------------------------
    ax_b = fig.add_subplot(gs[0, 1], projection="polar")
    for v, yi in zip(order, y):
        row = summary.loc[summary.vernacular == v].iloc[0]
        mean_asp = row["mean_aspect_deg"]
        if not np.isfinite(mean_asp):
            continue
        theta = np.deg2rad(mean_asp)
        r = float(row["mean_slope_deg"])
        ax_b.bar(theta, r, width=np.deg2rad(16), color=colors[v], edgecolor="black",
                 linewidth=0.5, alpha=0.9, label=f"{v} ({mean_asp:.0f}°)")
    ax_b.set_theta_zero_location("N")   # 0 deg = North
    ax_b.set_theta_direction(-1)        # clockwise
    ax_b.set_thetagrids(np.arange(0, 360, 45), labels=["N", "NE", "E", "SE", "S", "SW", "W", "NW"],
                        fontsize=10)
    ax_b.set_rlabel_position(135)
    ax_b.tick_params(axis="y", labelsize=8)
    ax_b.set_title("B. Mean aspect direction (compass azimuth)\n"
                   "bar length = mean slope (degrees)",
                   fontsize=12, fontweight="bold", pad=16)
    ax_b.legend(loc="upper center", bbox_to_anchor=(0.5, -0.055), ncol=2, fontsize=7.8,
                frameon=False, columnspacing=1.0, handlelength=1.3,
                borderpad=0.2, labelspacing=0.3)

    # ---------------- panel C : slope distribution (boxplots) -----------------------
    ax_c = fig.add_subplot(gs[1, 0])
    data = [pts.loc[pts.vernacular == v, "slope_deg"].to_numpy(dtype=float) for v in order]
    bp = ax_c.boxplot(
        data, orientation="horizontal", widths=0.6, patch_artist=True, showfliers=False,
        medianprops=dict(color="black", lw=1.4),
        whiskerprops=dict(color="0.35"), capprops=dict(color="0.35"),
    )
    for patch, v in zip(bp["boxes"], order):
        patch.set_facecolor(colors[v])
        patch.set_edgecolor("black")
        patch.set_alpha(0.9)
    ax_c.set_yticks(np.arange(1, len(order) + 1))
    ax_c.set_yticklabels(order, fontsize=9)
    ax_c.invert_yaxis()
    ax_c.set_xlabel("Slope (degrees)", fontsize=10)
    ax_c.set_title("C. Slope distribution of the occurrence records per vernacular name",
                   fontsize=12, fontweight="bold")
    ax_c.grid(axis="x", ls=":", alpha=0.5)
    ax_c.set_axisbelow(True)
    ax_c.set_xlim(left=float(np.nanmin(pts["slope_deg"])) - 0.2)

    # ---------------- panel D : mean aspect bar chart -------------------------------
    ax_d = fig.add_subplot(gs[1, 1])
    az = summary["mean_aspect_deg"].to_numpy(dtype=float)
    base = np.zeros_like(az)
    ax_d.barh(y, az, height=0.68, color=[colors[v] for v in order], edgecolor="black",
              linewidth=0.6, alpha=0.9)
    ax_d.barh(y, 360.0 - az, left=az, height=0.68, color="0.92", edgecolor="black",
              linewidth=0.6, hatch="///", alpha=0.6)
    for yi, a, v in zip(y, az, order):
        row = summary.loc[summary.vernacular == v].iloc[0]
        txt = f"{a:.1f}°  R={row['aspect_resultant_len']:.2f}"
        ax_d.text(357.0, yi, txt, va="center", ha="right", fontsize=8.2, color="0.1",
                  bbox=dict(facecolor="white", edgecolor="0.6", linewidth=0.4, alpha=0.92,
                            boxstyle="round,pad=0.18"))
    ax_d.set_yticks(y)
    ax_d.set_yticklabels([label(v) for v in order], fontsize=9)
    ax_d.set_xlim(0, 360)
    ax_d.set_ylim(-1.7, len(order) - 0.35)
    ax_d.set_xticks(np.arange(0, 361, 45))
    ax_d.set_xticklabels(["N 0°", "NE 45°", "E 90°", "SE 135°", "S 180°",
                          "SW 225°", "W 270°", "NW 315°", "N 360°"], fontsize=9)
    ax_d.set_xlabel("Circular mean aspect (degrees clockwise from north)", fontsize=10)
    ax_d.set_title("D. Mean aspect per vernacular name (R = circular concentration)",
                   fontsize=12, fontweight="bold")
    ax_d.grid(axis="x", ls=":", alpha=0.5)
    ax_d.set_axisbelow(True)
    handles = [
        Patch(facecolor="0.75", edgecolor="black", hatch="///", label="remaining azimuth range"),
    ]
    ax_d.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, -0.005),
                fontsize=8.5, frameon=False)

    n_total = int(summary["n_records"].sum())
    fig.suptitle(
        "Catalina Island — Elevation & terrain controls on coral and sponge distribution\n"
        "Slope / aspect derived from CatalinaBathymetry.tif (EPSG:3310, 88.03 m cells, "
        f"Horn 3x3) and sampled at {n_total:,} coral & sponge occurrence records",
        fontsize=15, fontweight="bold",
    )
    fig.text(
        0.5, 0.012,
        f"Coral records: {int(summary.loc[summary.taxon_group == 'coral', 'n_records'].sum())}   |   "
        f"Sponge records: {int(summary.loc[summary.taxon_group == 'sponge', 'n_records'].sum())}   |   "
        f"total coral + sponge records analysed: {n_total}   |   "
        f"database: {DB_PATH.name} (occurrences · vernacular_slope_aspect_summary · "
        f"raster_analysis_summary)",
        ha="center", fontsize=9.5, color="0.25",
    )

    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    log(f"      figure written -> {OUT_PNG.relative_to(ROOT)}")
    return OUT_PNG


# --------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------
def main() -> None:
    log("=" * 78)
    log("Catalina Island — coral & sponge slope / aspect raster analysis")
    log("=" * 78)

    grids = raster_analysis()
    df = sample_occurrences(grids)
    update_database(grids, df)
    out = visualise()

    # Final console summary read back from the database
    conn = sqlite3.connect(DB_PATH)
    summary = pd.read_sql_query(
        "SELECT VernacularNameCategory, taxon_group, n_records, mean_slope_deg, "
        "mean_aspect_deg, aspect_resultant_len, dominant_aspect_sector "
        "FROM vernacular_slope_aspect_summary ORDER BY mean_slope_deg DESC",
        conn,
    )
    conn.close()
    print()
    print("Mean slope / aspect per coral & sponge vernacular name (Catalina Island)")
    print(summary.to_string(index=False))
    print()
    log(f"Done. Database: {DB_PATH}   Figure: {out}")


if __name__ == "__main__":
    main()
