#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Burn scar assessment from multi-temporal Landsat 8 imagery (2014 pre-fire vs 2015 post-fire)
===========================================================================================

Workflow
--------
1.  Read the Landsat 8 L1T surface-reflectance bands (Blue, Green, Red, NIR, SWIR2)
    of both acquisition dates, honouring the raster nodata value.
2.  Convert DNs to top-of-atmosphere reflectance using the per-band
    ReflectanceGain / ReflectanceBias stored in the file metadata and apply the
    sun-elevation correction (rho = (M*DN + A) / sin(theta_sun)).
3.  Build a validity / cloud mask (nodata, non-positive DNs, bright cloud or
    snow pixels in either scene).
4.  Compute the Normalized Burn Ratio (NBR) for each date

        NBR = (NIR - SWIR2) / (NIR + SWIR2)

    and the differenced Normalized Burn Ratio

        dNBR = NBR_2014 (pre-fire) - NBR_2015 (post-fire)

5.  Classify dNBR into standard burn-severity classes (USGS dNBR thresholds),
    clean the burned mask (median smoothing, morphological de-speckling and
    minimum-mapping-unit filtering).
6.  Vectorise the damage areas into polygons with ``rasterio.features.shapes``
    and export them as GeoJSON (an ESRI Shapefile is written as well when
    geopandas is available).
7.  Produce the visual analysis figure ``pred_results/burn_scar_analysis.png``.

Outputs (written to <project>/pred_results/)
-------------------------------------------
burn_scar_analysis.png          final visual assessment (required deliverable)
burn_scar_polygons.geojson      burn scar polygons, dNBR severity classes
burn_scar_polygons.shp          same polygons as ESRI Shapefile (if geopandas exists)
dnbr_2014_2015.tif              dNBR raster (GeoTIFF)
burn_severity_2014_2015.tif     burn severity class raster (GeoTIFF)
burn_scar_summary.txt           console summary of the analysis

Usage
-----
    python pred_BurnScar.py
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import numpy as np

import rasterio
from rasterio.features import shapes, rasterize
from rasterio.transform import array_bounds

from scipy import ndimage

import matplotlib

matplotlib.use("Agg")  # head-less rendering
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

PRE_FILE = "G_2014.tif"     # 2014 - pre-fire scene
POST_FILE = "G_2015.tif"    # 2015 - post-fire scene

BANDS = ["Blue", "Green", "Red", "NearInfrared", "ShortWaveInfrared_2"]
# Fallback band order (Landsat 8 OLI) if band descriptions are missing
FALLBACK_BAND_INDEX = {
    "CoastalAerosol": 1,
    "Blue": 2,
    "Green": 3,
    "Red": 4,
    "NearInfrared": 5,
    "ShortWaveInfrared_1": 6,
    "ShortWaveInfrared_2": 7,
    "Cirrus": 8,
}

# --- cloud / snow masking thresholds on TOA reflectance -------------------- #
CLOUD_BLUE_MAX = 0.30      # very bright in the blue band  -> cloud or snow
CLOUD_RED_MAX = 0.45       # very bright in the red band   -> cloud or snow

# --- smoothing / minimum mapping unit -------------------------------------- #
DNBR_MEDIAN_WINDOW = 3     # 3x3 median filter (reduces salt & pepper noise)
MIN_PATCH_HA = 4.0         # minimum mapping unit for a burn patch (hectares)
MIN_POLY_HA = 1.0          # minimum polygon area kept in the vector output

# --- dNBR burn severity thresholds (USGS / Key & Benson) ------------------- #
NBR_T = 0.10               # burned  : dNBR >= 0.10
SEVERITY_CLASSES = [
    # (class id, min dNBR, label, colour)
    (2, 0.10, "Low severity (0.10-0.27)", "#f7e59a"),
    (3, 0.27, "Moderate-low (0.27-0.44)", "#f3a447"),
    (4, 0.44, "Moderate-high (0.44-0.66)", "#dc4f28"),
    (5, 0.66, "High severity (> 0.66)", "#7f1416"),
]
REGROWTH_CLASS = 1             # dNBR <= -0.10 -> enhanced regrowth
UNBURNED_CLASS = 0             # -0.10 < dNBR < 0.10
REGROWTH_T = -0.10

SEVERITY_LABEL = {cid: lab for cid, _, lab, _ in SEVERITY_CLASSES}
SEVERITY_COLOR = {cid: col for cid, _, _, col in SEVERITY_CLASSES}

OUT_DIR_NAME = "pred_results"
PNG_NAME = "burn_scar_analysis.png"
GEOJSON_NAME = "burn_scar_polygons.geojson"
SHP_NAME = "burn_scar_polygons.shp"
DNBR_TIF_NAME = "dnbr_2014_2015.tif"
SEVERITY_TIF_NAME = "burn_severity_2014_2015.tif"
SUMMARY_NAME = "burn_scar_summary.txt"


# --------------------------------------------------------------------------- #
# Path helpers
# --------------------------------------------------------------------------- #

def resolve_root() -> Path:
    """Project root = folder containing this script."""
    return Path(__file__).resolve().parent


def resolve_data_dir(root: Path) -> Path:
    """Locate the folder that holds the two Landsat scenes."""
    candidates = [
        root / "benchmark" / "datasets" / "BurnScar",
        root / "benchmark" / "datasets" / "BurnScar" / "BurnScar",
        root / "benchmark" / "datasets" / "burnscar",
        root / "datasets" / "BurnScar",
        root / "BurnScar",
        root,
    ]
    for cand in candidates:
        if (cand / PRE_FILE).is_file() and (cand / POST_FILE).is_file():
            return cand
    # last resort: walk the tree looking for the scene
    for dirpath, _dirnames, filenames in os.walk(root):
        if PRE_FILE in filenames and POST_FILE in filenames:
            return Path(dirpath)
    raise FileNotFoundError(
        "Could not locate {}/{} below {}".format(PRE_FILE, POST_FILE, root)
    )


# --------------------------------------------------------------------------- #
# Raster I/O and radiometric conversion
# --------------------------------------------------------------------------- #

def read_scene(path: Path):
    """Read the required Landsat bands and convert DNs to TOA reflectance.

    Returns (reflectance_dict, meta_dict).
    """
    with rasterio.open(path) as ds:
        descriptions = list(ds.descriptions)
        tags = ds.tags()
        nodata = ds.nodata
        sun_elevation = float(tags.get("SunElevation", 90.0))
        cos_factor = math.sin(math.radians(sun_elevation))
        if cos_factor <= 0:
            cos_factor = 1.0

        refl = {}
        for name in BANDS:
            if name in descriptions:
                idx = descriptions.index(name) + 1
            else:
                idx = FALLBACK_BAND_INDEX[name]
            btags = ds.tags(idx)
            gain = float(btags.get("ReflectanceGain", 2.0e-5))
            bias = float(btags.get("ReflectanceBias", -0.1))

            dn = ds.read(idx).astype("float64")
            invalid = ~np.isfinite(dn)
            if nodata is not None:
                invalid |= np.isclose(dn, nodata)
            invalid |= dn <= 0.0

            arr = (dn * gain + bias) / cos_factor
            arr[invalid] = np.nan
            refl[name] = arr

        meta = {
            "path": str(path),
            "height": ds.height,
            "width": ds.width,
            "transform": ds.transform,
            "crs": ds.crs,
            "nodata": nodata,
            "sun_elevation": sun_elevation,
            "acquisition_date": tags.get("AcquisitionDate", "n/a"),
            "sensor": tags.get("SensorName", "Landsat 8"),
            "res": (abs(ds.transform.a), abs(ds.transform.e)),
        }
        # pixel area (m^2) from the geotransform
        meta["pixel_area"] = abs(ds.transform.a * ds.transform.e)
    return refl, meta


def match_grid(pre_meta, refl_post, post_meta):
    """Make sure both scenes share the same grid (resample post if needed)."""
    if (pre_meta["height"], pre_meta["width"]) == refl_post["Blue"].shape:
        return refl_post
    from rasterio.warp import reproject, Resampling

    shape = (pre_meta["height"], pre_meta["width"])
    out = {}
    for name, arr in refl_post.items():
        src = np.where(np.isfinite(arr), arr, -9999.0).astype("float32")
        dst = np.full(shape, -9999.0, dtype="float32")
        reproject(
            source=src, destination=dst,
            src_transform=post_meta["transform"], src_crs=post_meta["crs"],
            dst_transform=pre_meta["transform"], dst_crs=pre_meta["crs"],
            resampling=Resampling.bilinear, src_nodata=-9999.0, dst_nodata=-9999.0,
        )
        dst[dst == -9999.0] = np.nan
        out[name] = dst.astype("float64")
    return out


# --------------------------------------------------------------------------- #
# Spectral indices
# --------------------------------------------------------------------------- #

def compute_nbr(refl: dict) -> np.ndarray:
    """NBR = (NIR - SWIR2) / (NIR + SWIR2)."""
    nir = refl["NearInfrared"]
    swir = refl["ShortWaveInfrared_2"]
    denom = nir + swir
    with np.errstate(invalid="ignore", divide="ignore"):
        nbr = (nir - swir) / denom
    nbr[(denom <= 0) | ~np.isfinite(nbr)] = np.nan
    return nbr


def build_valid_mask(pre_refl: dict, post_refl: dict) -> np.ndarray:
    """Valid (cloud-free, non-nodata) pixels in *both* scenes."""
    valid = np.ones(pre_refl["Blue"].shape, dtype=bool)
    for refl in (pre_refl, post_refl):
        for name in BANDS:
            valid &= np.isfinite(refl[name])
        valid &= refl["Blue"] < CLOUD_BLUE_MAX
        valid &= refl["Red"] < CLOUD_RED_MAX
    return valid


def nan_median_filter(arr: np.ndarray, size: int = 3) -> np.ndarray:
    """3x3 median smoothing that keeps NaN (nodata/masked) pixels intact."""
    finite = np.isfinite(arr)
    if not finite.any():
        return arr.copy()
    fill_value = float(np.nanmedian(arr))
    filled = np.where(finite, arr, fill_value)
    smoothed = ndimage.median_filter(filled, size=size, mode="nearest")
    smoothed[~finite] = np.nan
    return smoothed


# --------------------------------------------------------------------------- #
# Severity classification and mask cleaning
# --------------------------------------------------------------------------- #

def classify_dnbr(dnbr: np.ndarray) -> np.ndarray:
    """Map dNBR to USGS burn-severity classes (0 = unburned)."""
    cls = np.zeros(dnbr.shape, dtype=np.uint8)
    finite = np.isfinite(dnbr)
    cls[finite & (dnbr <= REGROWTH_T)] = REGROWTH_CLASS
    for cid, lo, _label, _col in SEVERITY_CLASSES:
        cls[finite & (dnbr >= lo)] = cid
    return cls


def clean_burn_mask(mask: np.ndarray, min_px: int) -> np.ndarray:
    """Remove single-pixel noise, tiny patches and tiny holes."""
    struct = np.ones((3, 3), dtype=bool)
    m = ndimage.binary_closing(mask, structure=struct)
    m = ndimage.binary_opening(m, structure=struct)

    # drop patches smaller than the minimum mapping unit
    lbl, n = ndimage.label(m, structure=struct)
    if n:
        counts = np.bincount(lbl.ravel())
        keep = counts >= min_px
        keep[0] = False
        m = keep[lbl]

    # fill holes that are smaller than the minimum mapping unit
    inv = ~m
    lbl_h, n_h = ndimage.label(inv, structure=struct)
    if n_h:
        counts_h = np.bincount(lbl_h.ravel())
        tiny = (counts_h > 0) & (counts_h < min_px)
        tiny[0] = False
        # never fill a hole that touches the image border (it's the background)
        border_labels = set(np.unique(np.concatenate(
            [lbl_h[0, :], lbl_h[-1, :], lbl_h[:, 0], lbl_h[:, -1]])))
        for b in border_labels:
            if b < tiny.size:
                tiny[b] = False
        m = m | tiny[lbl_h]
    return m


# --------------------------------------------------------------------------- #
# Vectorisation
# --------------------------------------------------------------------------- #

def _ring_area(ring) -> float:
    """Absolute area of a linear ring (shoelace formula)."""
    pts = np.asarray(ring, dtype="float64")
    if pts.shape[0] < 4:
        return 0.0
    x, y = pts[:, 0], pts[:, 1]
    return abs(0.5 * float(np.sum(x[:-1] * y[1:] - x[1:] * y[:-1])))


def geometry_area(geom) -> float:
    """Polygon area in m^2 (exterior minus holes)."""
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    total = 0.0
    for poly in polys:
        if not poly:
            continue
        area = _ring_area(poly[0])
        for hole in poly[1:]:
            area -= _ring_area(hole)
        total += abs(area)
    return total


def polygonize_severity(class_raster: np.ndarray, burned: np.ndarray, transform):
    """Vectorise the burn-severity raster into (class_id, geometry) pairs."""
    src = np.where(burned, class_raster, 0).astype("int32")
    feats = []
    for geom, value in shapes(src, mask=src > 0, transform=transform, connectivity=4):
        value = int(value)
        if value <= 0:
            continue
        feats.append((value, geom))
    return feats


def build_features(feats, dnbr: np.ndarray, transform, shape, min_area_m2: float):
    """Attach attributes (area, mean/max dNBR) to every polygon."""
    # keep polygons above the minimum mapping unit
    kept = []
    for value, geom in feats:
        area = geometry_area(geom)
        if area >= min_area_m2:
            kept.append((value, geom, area))
    if not kept:
        return [], []

    # rasterise polygon ids so that per-polygon statistics are cheap
    shapes_iter = [(geom, i + 1) for i, (_v, geom, _a) in enumerate(kept)]
    labels = rasterize(
        shapes_iter, out_shape=shape, transform=transform,
        fill=0, dtype="int32", all_touched=False,
    )
    flat_lab = labels.ravel()
    nb = len(kept)
    dnbr_f = np.where(np.isfinite(dnbr), dnbr, 0.0)
    counts = np.bincount(flat_lab, minlength=nb + 1)[1:]
    sums = np.bincount(flat_lab, weights=dnbr_f.ravel(), minlength=nb + 1)[1:]
    maxv = np.full(nb + 1, -np.inf)
    np.maximum.at(maxv, flat_lab, dnbr_f.ravel())
    mean_dnbr = sums / np.maximum(counts, 1)
    max_dnbr = maxv[1:]

    features = []
    for i, (value, geom, area) in enumerate(kept):
        pts = np.asarray(geom["coordinates"][0], dtype="float64")
        cx, cy = float(pts[:, 0].mean()), float(pts[:, 1].mean())
        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "poly_id": i + 1,
                "severity_class": int(value),
                "severity": SEVERITY_LABEL.get(int(value), "burned"),
                "area_ha": round(float(area) / 1e4, 3),
                "area_km2": round(float(area) / 1e6, 5),
                "mean_dnbr": round(float(mean_dnbr[i]), 4),
                "max_dnbr": round(float(max_dnbr[i]), 4),
                "centroid_x": round(cx, 1),
                "centroid_y": round(cy, 1),
            },
        })
    return features, labels


def write_geojson(features, crs, path: Path):
    collection = {
        "type": "FeatureCollection",
        "name": "burn_scar_polygons",
        "crs": {"type": "name", "properties": {"name": crs.to_string() if crs else "EPSG:32612"}},
        "features": features,
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(collection, fh)
    return path


def write_shapefile(features, crs, path: Path):
    """Optional ESRI Shapefile export (needs geopandas/shapely)."""
    try:
        import geopandas as gpd
    except Exception as exc:  # pragma: no cover - optional dependency
        return None, exc
    try:
        gdf = gpd.GeoDataFrame.from_features(features, crs=crs)
        gdf.to_file(path)
        return path, None
    except Exception as exc:  # pragma: no cover
        return None, exc


# --------------------------------------------------------------------------- #
# Plotting helpers
# --------------------------------------------------------------------------- #

def stretch_rgb(bands, lo=2.0, hi=98.0, gamma=1.0) -> np.ndarray:
    """Percentile stretch a list of 3 reflectance bands into an RGB image."""
    out = np.zeros(bands[0].shape + (3,), dtype="float32")
    for i, arr in enumerate(bands):
        finite = np.isfinite(arr)
        if not finite.any():
            continue
        p_lo, p_hi = np.percentile(arr[finite], [lo, hi])
        span = max(p_hi - p_lo, 1e-6)
        scaled = np.clip((arr - p_lo) / span, 0.0, 1.0)
        if gamma != 1.0:
            scaled = scaled ** gamma
        scaled[~finite] = 0.0
        out[..., i] = scaled.astype("float32")
    return out


def index_cmap(name, bad="#d7d7d7"):
    """Colormap with a dedicated colour for masked (NaN) pixels."""
    cm = plt.get_cmap(name).copy()
    cm.set_bad(bad)
    return cm


def severity_cmap():
    """Discrete colormap for classes 0..5."""
    colors = [
        "#eef0ef",  # 0 unburned (never drawn on the burn maps)
        "#2c7bb6",  # 1 enhanced regrowth
        SEVERITY_COLOR[2],
        SEVERITY_COLOR[3],
        SEVERITY_COLOR[4],
        SEVERITY_COLOR[5],
    ]
    return ListedColormap(colors)


def map_extent_km(transform, shape):
    h, w = shape
    left, bottom, right, top = array_bounds(h, w, transform)
    return [left / 1000.0, right / 1000.0, bottom / 1000.0, top / 1000.0]


def annotate_map(ax, extent_km, title, xlabel=True):
    ax.set_title(title, fontsize=11, fontweight="bold")
    ax.set_xlabel("UTM easting (km, EPSG:32612)" if xlabel else "", fontsize=8)
    ax.set_ylabel("UTM northing (km)", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.set_xlim(extent_km[0], extent_km[1])
    ax.set_ylim(extent_km[2], extent_km[3])
    ax.set_aspect("equal")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> int:
    root = resolve_root()
    data_dir = resolve_data_dir(root)
    out_dir = root / OUT_DIR_NAME
    out_dir.mkdir(parents=True, exist_ok=True)

    pre_path = data_dir / PRE_FILE
    post_path = data_dir / POST_FILE

    print("=" * 78)
    print("BURN SCAR ASSESSMENT - Landsat 8 NBR / dNBR change detection")
    print("=" * 78)
    print("pre-fire  scene : {}".format(pre_path))
    print("post-fire scene : {}".format(post_path))
    print("output folder   : {}".format(out_dir))

    # ---------------- 1. load scenes ---------------- #
    pre_refl, pre_meta = read_scene(pre_path)
    post_refl, post_meta = read_scene(post_path)
    post_refl = match_grid(pre_meta, post_refl, post_meta)

    transform = pre_meta["transform"]
    crs = pre_meta["crs"]
    shape = (pre_meta["height"], pre_meta["width"])
    pixel_area = pre_meta["pixel_area"]

    print("\nscene grid      : {} x {} pixels, {:.0f} m, CRS {}".format(
        shape[1], shape[0], pre_meta["res"][0], crs))
    print("2014 sun elev   : {:.2f} deg".format(pre_meta["sun_elevation"]))
    print("2015 sun elev   : {:.2f} deg".format(post_meta["sun_elevation"]))

    # ---------------- 2. indices ---------------- #
    nbr_pre = compute_nbr(pre_refl)
    nbr_post = compute_nbr(post_refl)
    valid = build_valid_mask(pre_refl, post_refl)

    dnbr = nbr_pre - nbr_post
    dnbr[~valid] = np.nan

    dnbr_s = nan_median_filter(dnbr, DNBR_MEDIAN_WINDOW)   # noise reduction

    n_valid = int(np.isfinite(dnbr_s).sum())
    total_area_km2 = n_valid * pixel_area / 1e6
    print("\nvalid pixels    : {:,} ({:,.1f} % of scene, {:,.0f} km2)".format(
        n_valid, 100.0 * n_valid / dnbr.size, total_area_km2))
    print("dNBR statistics : min {:+.3f} | p05 {:+.3f} | median {:+.3f} | "
          "p95 {:+.3f} | max {:+.3f}".format(
              float(np.nanmin(dnbr_s)), float(np.nanpercentile(dnbr_s, 5)),
              float(np.nanmedian(dnbr_s)), float(np.nanpercentile(dnbr_s, 95)),
              float(np.nanmax(dnbr_s))))

    # ---------------- 3. classification ---------------- #
    class_raster = classify_dnbr(dnbr_s)
    min_px = max(1, int(round(MIN_PATCH_HA * 1e4 / pixel_area)))
    raw_burned = np.isfinite(dnbr_s) & (dnbr_s >= NBR_T)
    burned = clean_burn_mask(raw_burned, min_px)
    # pixels absorbed by the morphological closing / hole filling are part of the
    # scar perimeter -> they belong to the lowest burn severity class
    class_raster[burned & (class_raster < 2)] = SEVERITY_CLASSES[0][0]
    print("\nburned pixels   : {:,} raw -> {:,} after cleaning "
          "(MMU = {:.1f} ha = {} px)".format(
              int(raw_burned.sum()), int(burned.sum()), MIN_PATCH_HA, min_px))

    # ---------------- 4. vectorisation ---------------- #
    feats = polygonize_severity(class_raster, burned, transform)
    features, _labels = build_features(
        feats, dnbr_s, transform, shape, MIN_POLY_HA * 1e4)
    if not features:
        raise RuntimeError("No burn scar polygons found - check thresholds.")

    geojson_path = write_geojson(features, crs, out_dir / GEOJSON_NAME)
    shp_path, shp_err = write_shapefile(features, crs, out_dir / SHP_NAME)

    # ---------------- 5. summary statistics ---------------- #
    burned_area = burned.sum() * pixel_area
    class_area_m2 = {}
    for cid, _lo, _lab, _col in SEVERITY_CLASSES:
        sel = burned & (class_raster == cid)
        class_area_m2[cid] = float(sel.sum()) * pixel_area

    # connected burn scars (8-connectivity) -> scar level statistics
    scar_lbl, n_scar = ndimage.label(burned, structure=np.ones((3, 3), dtype=bool))
    scar_flat = scar_lbl.ravel()
    scar_px = np.bincount(scar_flat)[1:].astype("float64")
    scar_area_ha = scar_px * pixel_area / 1e4
    dnbr_fill = np.where(np.isfinite(dnbr_s), dnbr_s, 0.0)
    scar_mean = np.bincount(scar_flat, weights=dnbr_fill.ravel(),
                            minlength=n_scar + 1)[1:] / np.maximum(scar_px, 1.0)
    scar_max = np.full(n_scar + 1, -np.inf)
    np.maximum.at(scar_max, scar_flat, dnbr_fill.ravel())
    scar_max = scar_max[1:]

    lines = []
    lines.append("BURN SCAR ASSESSMENT SUMMARY")
    lines.append("=" * 60)
    lines.append("Pre-fire  scene : {} ({})".format(PRE_FILE, pre_meta["acquisition_date"]))
    lines.append("Post-fire scene : {} ({})".format(POST_FILE, post_meta["acquisition_date"]))
    lines.append("CRS             : {}".format(crs))
    lines.append("Pixel size      : {:.0f} m".format(pre_meta["res"][0]))
    lines.append("Valid pixels    : {:,} ({:,.1f} km2)".format(n_valid, total_area_km2))
    lines.append("")
    lines.append("dNBR = NBR(2014) - NBR(2015), NBR = (NIR - SWIR2)/(NIR + SWIR2)")
    lines.append("Burned threshold: dNBR >= {:.2f}".format(NBR_T))
    lines.append("")
    lines.append("Total burned area : {:,.2f} km2 ({:,.0f} ha, {:,} pixels)".format(
        burned_area / 1e6, burned_area / 1e4, int(burned.sum())))
    lines.append("Burn scars        : {} connected patches, {} larger than 10 ha".format(
        n_scar, int((scar_area_ha >= 10.0).sum())))
    lines.append("Burn scar polygons: {} ({} in GeoJSON)".format(len(features), geojson_path.name))
    vec_area_ha = sum(f["properties"]["area_ha"] for f in features)
    lines.append("Vector coverage   : {:,.2f} km2 ({:.1f} % of the burned pixels)".format(
        vec_area_ha / 100.0, 100.0 * vec_area_ha * 1e4 / max(burned_area, 1.0)))
    lines.append("")
    lines.append("Area by burn severity class")
    for cid, _lo, label, _col in SEVERITY_CLASSES:
        a = class_area_m2[cid]
        lines.append("  {:32s} {:8.2f} km2  ({:5.1f} % of burned)".format(
            label, a / 1e6, 100.0 * a / max(burned_area, 1.0)))
    lines.append("")
    lines.append("Largest burn scars (connected patches)")
    for i in np.argsort(scar_area_ha)[::-1][:5]:
        lines.append("  scar {:4d}  {:8.1f} ha  mean dNBR {:+.3f}  max dNBR {:+.3f}".format(
            int(i) + 1, scar_area_ha[i], scar_mean[i], scar_max[i]))
    top_polys = sorted(features, key=lambda f: f["properties"]["area_ha"], reverse=True)[:3]
    lines.append("")
    lines.append("Largest severity polygons (vector layer)")
    for f in top_polys:
        p = f["properties"]
        lines.append("  poly {:4d}  {:8.1f} ha  mean dNBR {:+.3f}  {} class".format(
            p["poly_id"], p["area_ha"], p["mean_dnbr"], p["severity"].split(" (")[0]))
    lines.append("")
    lines.append("Vector output : {}".format(geojson_path))
    if shp_path is not None:
        lines.append("                {}".format(shp_path))
    else:
        lines.append("                (shapefile skipped: {})".format(type(shp_err).__name__))
    summary = "\n".join(lines)
    (out_dir / SUMMARY_NAME).write_text(summary + "\n", encoding="utf-8")
    print("\n" + summary)

    # ---------------- 6. raster outputs ---------------- #
    prof = dict(
        driver="GTiff", height=shape[0], width=shape[1], count=1,
        crs=crs, transform=transform, compress="deflate", tiled=True,
    )
    with rasterio.open(out_dir / DNBR_TIF_NAME, "w", dtype="float32",
                       nodata=-9999.0, **prof) as dst:
        dst.write(np.where(np.isfinite(dnbr_s), dnbr_s, -9999.0).astype("float32"), 1)
    sev_out = np.where(burned, class_raster, 0).astype("uint8")
    sev_out[~np.isfinite(dnbr_s)] = 255
    with rasterio.open(out_dir / SEVERITY_TIF_NAME, "w", dtype="uint8",
                       nodata=255, **prof) as dst:
        dst.write(sev_out, 1)

    # ---------------- 7. figure ---------------- #
    extent_km = map_extent_km(transform, shape)

    rgb_pre = stretch_rgb([pre_refl["Red"], pre_refl["Green"], pre_refl["Blue"]],
                          lo=1.5, hi=99.0, gamma=0.78)
    rgb_post = stretch_rgb([post_refl["Red"], post_refl["Green"], post_refl["Blue"]],
                           lo=1.5, hi=99.0, gamma=0.78)
    # false colour (NIR-Red-Green) used as a dim backdrop for the vector layer
    bg = stretch_rgb([post_refl["NearInfrared"], post_refl["Red"], post_refl["Green"]],
                     lo=2.0, hi=98.0, gamma=0.85)
    bg_dim = np.clip(bg * 0.30 + 0.68, 0, 1)

    fig = plt.figure(figsize=(21.0, 16.5), facecolor="white")
    gs = fig.add_gridspec(3, 3, hspace=0.22, wspace=0.13,
                          left=0.045, right=0.975, top=0.925, bottom=0.045)

    # ---- (0,0) 2014 true colour ---- #
    ax = fig.add_subplot(gs[0, 0])
    ax.imshow(rgb_pre, extent=extent_km, origin="upper", interpolation="nearest")
    annotate_map(ax, extent_km, "A. Pre-fire true colour - 2014 (Landsat 8, 30 m)")
    ax.text(0.02, 0.97, "Bands 4-3-2 / TOA reflectance", transform=ax.transAxes,
            fontsize=7, color="white", va="top",
            bbox=dict(fc="black", alpha=0.45, ec="none", pad=2))

    # ---- (0,1) 2015 true colour ---- #
    ax = fig.add_subplot(gs[0, 1])
    ax.imshow(rgb_post, extent=extent_km, origin="upper", interpolation="nearest")
    annotate_map(ax, extent_km, "B. Post-fire true colour - 2015")
    ax.text(0.02, 0.97, "Bands 4-3-2 / TOA reflectance", transform=ax.transAxes,
            fontsize=7, color="white", va="top",
            bbox=dict(fc="black", alpha=0.45, ec="none", pad=2))

    # ---- (0,2) dNBR histogram ---- #
    ax = fig.add_subplot(gs[0, 2])
    vals = dnbr_s[np.isfinite(dnbr_s)]
    bins = np.linspace(-0.6, 1.1, 171)
    ax.hist(vals, bins=bins, color="#8c8c8c", log=True, edgecolor="none")
    ax.axvspan(NBR_T, 1.1, color="#d7301f", alpha=0.08)
    for xv, lab in [(NBR_T, "0.10\nlow"), (0.27, "0.27"), (0.44, "0.44"), (0.66, "0.66\nhigh")]:
        ax.axvline(xv, color="#b2182b", ls="--", lw=1.0)
        ax.text(xv, ax.get_ylim()[1] * 0.45, lab, fontsize=6.5, ha="center",
                color="#b2182b")
    ax.set_xlim(-0.6, 1.1)
    ax.set_xlabel("dNBR  (NBR$_{2014}$ - NBR$_{2015}$)", fontsize=9)
    ax.set_ylabel("pixel count (log scale)", fontsize=9)
    ax.set_title("C. dNBR distribution and severity thresholds", fontsize=11, fontweight="bold")
    ax.tick_params(labelsize=7)
    ax.grid(alpha=0.25, lw=0.4)
    ax.text(0.98, 0.95, "burned: {:,} px\n({:,.1f} km$^2$)".format(
                int(burned.sum()), burned_area / 1e6),
            transform=ax.transAxes, ha="right", va="top", fontsize=8,
            bbox=dict(fc="#fff3f0", ec="#d7301f", lw=0.6, pad=3))

    # ---- (1,0) NBR 2014 ---- #
    ax = fig.add_subplot(gs[1, 0])
    im = ax.imshow(nbr_pre, extent=extent_km, origin="upper",
                   cmap=index_cmap("RdYlGn"), vmin=-0.15, vmax=0.85,
                   interpolation="nearest")
    annotate_map(ax, extent_km, "D. NBR 2014 (pre-fire)")
    cb = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.02)
    cb.ax.tick_params(labelsize=6.5)

    # ---- (1,1) NBR 2015 ---- #
    ax = fig.add_subplot(gs[1, 1])
    im = ax.imshow(nbr_post, extent=extent_km, origin="upper",
                   cmap=index_cmap("RdYlGn"), vmin=-0.15, vmax=0.85,
                   interpolation="nearest")
    annotate_map(ax, extent_km, "E. NBR 2015 (post-fire)")
    cb = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.02)
    cb.ax.tick_params(labelsize=6.5)

    # ---- (1,2) dNBR ---- #
    ax = fig.add_subplot(gs[1, 2])
    im = ax.imshow(dnbr_s, extent=extent_km, origin="upper",
                   cmap=index_cmap("RdYlGn_r"), vmin=-0.3, vmax=1.0,
                   interpolation="nearest")
    annotate_map(ax, extent_km, "F. dNBR = NBR 2014 - NBR 2015")
    cb = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.02)
    cb.set_label("dNBR", fontsize=8)
    cb.ax.tick_params(labelsize=6.5)

    # polygon rings (map km coordinates) shared by the two vector panels
    polys, cols = [], []
    for feat in features:
        geom = feat["geometry"]
        cid = feat["properties"]["severity_class"]
        col = SEVERITY_COLOR.get(cid, "#d7301f")
        if geom["type"] == "Polygon":
            rings = [geom["coordinates"][0]]
        else:
            rings = [part[0] for part in geom["coordinates"]]
        for ring in rings:
            polys.append(np.asarray(ring, dtype="float64") / 1000.0)
            cols.append(col)

    # ---- (2,0) severity raster ---- #
    ax = fig.add_subplot(gs[2, 0])
    sev_plot = np.where(burned, class_raster, np.nan).astype("float32")
    cmap = severity_cmap()
    cmap.set_bad(alpha=0.0)
    ax.imshow(sev_plot, extent=extent_km, origin="upper", cmap=cmap,
              vmin=-0.5, vmax=5.5, interpolation="nearest")
    ax.set_facecolor("#f7f7f5")
    annotate_map(ax, extent_km, "G. Burn severity classification (dNBR classes)")
    handles = [Patch(fc=SEVERITY_COLOR[cid], ec="0.3", lw=0.4,
                     label="{}: {:,.0f} km$^2$".format(lab, class_area_m2[cid] / 1e6))
               for cid, _lo, lab, _c in SEVERITY_CLASSES]
    ax.legend(handles=handles, loc="lower left", fontsize=6.5, framealpha=0.9,
              title="Severity class (area)", title_fontsize=6.5)

    # zoom inset on the largest connected burn scar (same classification)
    try:
        i_big = int(np.argmax(scar_area_ha))
        rr, cc = np.where(scar_lbl == i_big + 1)
        if rr.size:
            r0, r1, c0, c1 = rr.min(), rr.max(), cc.min(), cc.max()
            pad = 12
            r0, c0 = max(0, r0 - pad), max(0, c0 - pad)
            r1, c1 = min(shape[0] - 1, r1 + pad), min(shape[1] - 1, c1 + pad)
            x0, y0 = transform * (c0, r1 + 1)
            x1, y1 = transform * (c1 + 1, r0)
            zx0, zx1, zy0, zy1 = x0 / 1000.0, x1 / 1000.0, y0 / 1000.0, y1 / 1000.0

            ax_in = ax.inset_axes([0.035, 0.615, 0.36, 0.315])
            ax_in.imshow(sev_plot, extent=extent_km, origin="upper", cmap=cmap,
                         vmin=-0.5, vmax=5.5, interpolation="nearest")
            ax_in.set_facecolor("#f7f7f5")
            if polys:
                ax_in.add_collection(PolyCollection(
                    polys, facecolors="none", edgecolors="0.15",
                    linewidths=0.35, zorder=3))
            ax_in.set_xlim(zx0, zx1)
            ax_in.set_ylim(zy0, zy1)
            ax_in.set_aspect("equal")
            ax_in.set_xticks([])
            ax_in.set_yticks([])
            ax_in.set_title("zoom on largest scar ({:,.0f} ha)\nseverity + polygon outlines".format(
                scar_area_ha[i_big]), fontsize=6.0, pad=1.5)
            for sp in ax_in.spines.values():
                sp.set_edgecolor("0.25")
                sp.set_linewidth(0.9)
            ax.indicate_inset_zoom(ax_in, edgecolor="0.25", alpha=0.85, lw=0.8)
    except Exception as exc:  # zoom inset is decorative only
        print("[warn] zoom inset skipped: {}".format(exc))

    # ---- (2,1) vector polygons ---- #
    ax = fig.add_subplot(gs[2, 1])
    ax.imshow(bg_dim, extent=extent_km, origin="upper", interpolation="nearest")
    if polys:
        pc = PolyCollection(polys, facecolors=cols, edgecolors="0.2",
                            linewidths=0.3, alpha=0.85, zorder=3)
        ax.add_collection(pc)
    annotate_map(ax, extent_km,
                 "H. Burn scar polygons ({} features, {:,.1f} km$^2$)".format(
                     len(features), burned_area / 1e6))
    ax.text(0.02, 0.97, "vector overlay: burn_scar_polygons.geojson\n"
                        "on 2015 false colour (NIR-Red-Green)",
            transform=ax.transAxes, fontsize=6.5, va="top", color="0.15",
            bbox=dict(fc="white", alpha=0.80, ec="0.6", lw=0.4, pad=2))

    # ---- (2,2) area bar chart ---- #
    ax = fig.add_subplot(gs[2, 2])
    labels = [lab.split(" (")[0] for _c, _l, lab, _col in SEVERITY_CLASSES]
    areas = [class_area_m2[cid] / 1e6 for cid, _l, _lab, _c in SEVERITY_CLASSES]
    colors = [SEVERITY_COLOR[cid] for cid, _l, _lab, _c in SEVERITY_CLASSES]
    bars = ax.bar(range(len(areas)), areas, color=colors, edgecolor="0.25", lw=0.6)
    for b, a in zip(bars, areas):
        ax.text(b.get_x() + b.get_width() / 2, a, " {:,.1f}\n km$^2$".format(a),
                ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(range(len(areas)))
    ax.set_xticklabels([l.replace(" ", "\n", 1) for l in labels], fontsize=8)
    ax.set_ylabel("area (km$^2$)", fontsize=9)
    ax.set_title("I. Burned area by severity class", fontsize=11, fontweight="bold")
    ax.tick_params(labelsize=7)
    ax.grid(axis="y", alpha=0.25, lw=0.4)
    ax.set_ylim(0, max(areas) * 1.35 if max(areas) > 0 else 1)
    ax.text(0.98, 0.97,
            "total burned: {:,.1f} km$^2$\n{:,.0f} ha  |  {} polygons\n"
            "threshold dNBR $\\geq$ 0.10".format(
                burned_area / 1e6, burned_area / 1e4, len(features)),
            transform=ax.transAxes, ha="right", va="top", fontsize=8,
            bbox=dict(fc="#fff8e7", ec="0.6", lw=0.5, pad=3.5))

    fig.suptitle(
        "Burn scar assessment - Landsat 8 NBR / dNBR change detection, 2014 (pre-fire) vs 2015 (post-fire)",
        fontsize=16, fontweight="bold", y=0.982)
    fig.text(0.5, 0.947,
             "dNBR = NBR$_{{2014}}$ - NBR$_{{2015}}$   |   NBR = (NIR - SWIR2) / (NIR + SWIR2)   |   "
             "burned where dNBR $\\geq$ 0.10   |   {} polygons >= {:.1f} ha, total {:,.1f} km$^2$   |   CRS EPSG:32612, 30 m".format(
                 len(features), MIN_POLY_HA, burned_area / 1e6),
             ha="center", fontsize=9.5, color="0.25")

    png_path = out_dir / PNG_NAME
    fig.savefig(png_path, dpi=110, facecolor="white")
    plt.close(fig)

    print("\nfigure saved    : {}".format(png_path))
    print("raster saved    : {} , {}".format(out_dir / DNBR_TIF_NAME, out_dir / SEVERITY_TIF_NAME))
    print("done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
