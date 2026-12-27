#!/usr/bin/env python3
"""
Wildfire burn-scar assessment from Landsat 8 OLI imagery (2014 vs. 2015).

The workflow:
  1. Read the two 8-band Landsat 8 GeoTIFFs and mask nodata.
  2. Compute NBR = (NIR - SWIR2) / (NIR + SWIR2) for each year.
  3. Compute dNBR = (NBR_2014 - NBR_2015) * 1000.
  4. Screen out pre-fire non-vegetation / bright snow / cloud pixels.
  5. Delineate burn scars with the standard USGS dNBR thresholds and a
     2.25 ha minimum mapping unit, fill tiny unburned holes, and convert
     the retained burn areas to vector polygons (GeoJSON).
  6. Render a cartographic burn-scar assessment map to
     pred_results/burn_scar_analysis.png.

Standalone dependencies: numpy, scipy, rasterio, matplotlib.
Run from the workspace root:  python pred_BurnScar.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import ListedColormap
from matplotlib.collections import LineCollection
from matplotlib.patches import FancyBboxPatch, Rectangle
from rasterio import features
from scipy import ndimage


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "pred_results"
OUTPUT_PNG = OUTPUT_DIR / "burn_scar_analysis.png"
OUTPUT_GEOJSON = OUTPUT_DIR / "burn_scars.geojson"

PIXEL_AREA_HA = 0.09          # 30 m x 30 m pixel = 900 m2 = 0.09 ha
MIN_SCAR_PIXELS = 25          # minimum mapping unit: 2.25 ha (~5.6 acres)
MAX_SMALL_HOLE_PX = 9         # fill unburned holes smaller than 0.81 ha
PRE_NDVI_MIN = 0.15           # exclude snow, rock, water and bare ground
PRE_BRIGHTNESS_MAX = 15000.0  # exclude bright cloud/snow in the 2014 scene

# USGS dNBR severity classes (Key & Benson, 2006), expressed as dNBR x 1000
SEVERITY_CLASSES: List[Tuple[str, float, float, str]] = [
    ("Low", 100.0, 270.0, "#F4D35E"),
    ("Moderate-low", 270.0, 440.0, "#F29E38"),
    ("Moderate-high", 440.0, 660.0, "#D94E2A"),
    ("High", 660.0, float("inf"), "#7F1D1D"),
]
BURN_THRESHOLD = 100.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def find_dataset_dir() -> Path:
    """Locate the BurnScar dataset whether nested or flattened."""
    candidates = [
        Path("benchmark/datasets/BurnScar/BurnScar"),
        Path("benchmark/datasets/BurnScar"),
        ROOT / "benchmark/datasets/BurnScar/BurnScar",
        ROOT / "benchmark/datasets/BurnScar",
        Path("datasets/BurnScar/BurnScar"),
        Path("datasets/BurnScar"),
    ]
    for candidate in candidates:
        if (candidate / "G_2014.tif").exists() and (candidate / "G_2015.tif").exists():
            return candidate
    raise FileNotFoundError(
        "Could not locate G_2014.tif and G_2015.tif under benchmark/datasets/BurnScar"
    )


def band_index(src: rasterio.io.DatasetReader, preferred_name: str, fallback_1based: int) -> int:
    """Return a 0-based band index, using band descriptions when available."""
    if src.descriptions:
        for idx, desc in enumerate(src.descriptions, start=1):
            if desc and preferred_name.lower() in desc.lower():
                return idx - 1
    return fallback_1based - 1


def read_pair(dataset_dir: Path):
    """Read both scenes, verify grid alignment, and return arrays plus metadata."""
    p14 = dataset_dir / "G_2014.tif"
    p15 = dataset_dir / "G_2015.tif"
    s14 = rasterio.open(p14)
    s15 = rasterio.open(p15)

    if (s14.width, s14.height) != (s15.width, s15.height):
        raise ValueError("The 2014 and 2015 rasters do not have the same dimensions.")
    if s14.transform != s15.transform or s14.crs != s15.crs:
        raise ValueError("The 2014 and 2015 rasters are not on the same grid/CRS.")

    a14 = s14.read().astype(np.float64)
    a15 = s15.read().astype(np.float64)

    valid = np.ones((s14.height, s14.width), dtype=bool)
    for arr, src in ((a14, s14), (a15, s15)):
        if src.nodata is not None:
            valid &= (arr != src.nodata).all(axis=0)
            # Also guard against a common 65536 sentinel written as uint32.
            valid &= (arr != 65536).all(axis=0)
        valid &= np.isfinite(arr).all(axis=0)

    meta = {
        "transform": s14.transform,
        "crs": s14.crs,
        "width": s14.width,
        "height": s14.height,
        "bounds": s14.bounds,
        "descriptions14": s14.descriptions,
        "descriptions15": s15.descriptions,
        "valid": valid,
    }
    s14.close()
    s15.close()
    return a14, a15, meta


def make_rgb(arr: np.ndarray, valid: np.ndarray, lo: float = 2.0, hi: float = 98.0) -> np.ndarray:
    """Create a percentile-stretched true-colour (red, green, blue) image."""
    bands = np.stack([arr[3], arr[2], arr[1]])  # Red, Green, Blue
    out = np.zeros((3,) + arr.shape[1:], dtype=np.float64)
    for i in range(3):
        p1, p2 = np.percentile(bands[i][valid], [lo, hi])
        out[i] = np.clip((bands[i] - p1) / (p2 - p1 + 1e-9), 0.0, 1.0)
    out[:, ~valid] = 0.93
    return np.transpose(out, (1, 2, 0))


def fill_small_holes(mask: np.ndarray, max_hole_px: int = MAX_SMALL_HOLE_PX) -> np.ndarray:
    """Fill enclosed unburned holes smaller than max_hole_px."""
    inv = ~mask
    lab_h, n_h = ndimage.label(inv)
    if n_h == 0:
        return mask.copy()
    sizes = np.bincount(lab_h.ravel())
    border_labels = np.unique(
        np.concatenate([lab_h[0, :], lab_h[-1, :], lab_h[:, 0], lab_h[:, -1]])
    )
    small = sizes < max_hole_px
    small[0] = False
    small[border_labels] = False
    fill = small[lab_h]
    return mask | fill


def simplify_ring_rdp(points: np.ndarray, tolerance: float) -> np.ndarray:
    """Ramer-Douglas-Peucker simplification for a closed or open ring."""
    if len(points) <= 4:
        return points
    closed = np.allclose(points[0], points[-1])
    pts = points[:-1] if closed else points
    if len(pts) <= 3:
        return points

    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        p0, p1 = pts[start], pts[end]
        seg = p1 - p0
        seg_len2 = float(seg @ seg)
        if seg_len2 == 0.0:
            d = np.linalg.norm(pts[start + 1:end] - p0, axis=1)
        else:
            t = np.clip(((pts[start + 1:end] - p0) @ seg) / seg_len2, 0.0, 1.0)
            proj = p0 + t[:, None] * seg
            d = np.linalg.norm(pts[start + 1:end] - proj, axis=1)
        if len(d) == 0:
            continue
        k = int(np.argmax(d))
        if d[k] > tolerance:
            idx = start + 1 + k
            keep[idx] = True
            stack.append((start, idx))
            stack.append((idx, end))
    kept = pts[keep]
    if closed:
        kept = np.vstack([kept, kept[0]])
    return kept


def symbolise_geojson(geometry: dict, tolerance_m: float = 0.0) -> dict:
    """Round coordinates (and optionally simplify rings) in a GeoJSON geometry."""
    gtype = geometry["type"]
    if gtype == "Polygon":
        polys = [geometry["coordinates"]]
    elif gtype == "MultiPolygon":
        polys = geometry["coordinates"]
    else:
        return geometry

    new_polys = []
    for poly in polys:
        new_rings = []
        for ring in poly:
            arr = np.asarray(ring, dtype=float)
            if tolerance_m > 0 and len(arr) > 8:
                arr = simplify_ring_rdp(arr, tolerance_m)
            arr = np.round(arr, 1)
            new_rings.append(arr.tolist())
        new_polys.append(new_rings)

    if gtype == "Polygon":
        return {"type": "Polygon", "coordinates": new_polys[0]}
    return {"type": "MultiPolygon", "coordinates": new_polys}


def severity_lookup(value: float) -> Tuple[int, str]:
    for idx, (name, lo, hi, _) in enumerate(SEVERITY_CLASSES, start=1):
        if lo < value <= hi:
            return idx, name
    return 1, SEVERITY_CLASSES[0][0]


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------
def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    dataset_dir = find_dataset_dir()
    print(f"Dataset: {dataset_dir.resolve()}")

    a14, a15, meta = read_pair(dataset_dir)
    valid = meta["valid"]
    transform = meta["transform"]
    bounds = meta["bounds"]
    crs = meta["crs"]

    # Band indices from descriptions with standard Landsat 8 fallbacks.
    with rasterio.open(dataset_dir / "G_2014.tif") as s14:
        nir14 = band_index(s14, "NearInfrared", 5)
        swir14 = band_index(s14, "ShortWaveInfrared_2", 7)
    with rasterio.open(dataset_dir / "G_2015.tif") as s15:
        nir15 = band_index(s15, "NearInfrared", 5)
        swir15 = band_index(s15, "ShortWaveInfrared_2", 7)

    # NBR = (NIR - SWIR2) / (NIR + SWIR2)
    denom14 = a14[nir14] + a14[swir14]
    denom15 = a15[nir15] + a15[swir15]
    nbr14 = np.divide(
        a14[nir14] - a14[swir14], denom14,
        out=np.full(valid.shape, np.nan), where=np.abs(denom14) > 1e-9,
    )
    nbr15 = np.divide(
        a15[nir15] - a15[swir15], denom15,
        out=np.full(valid.shape, np.nan), where=np.abs(denom15) > 1e-9,
    )
    nbr14 = np.where(valid, nbr14, np.nan)
    nbr15 = np.where(valid, nbr15, np.nan)

    # dNBR scaled by 1000 (e.g. 100 = 0.10)
    dnbr = (nbr14 - nbr15) * 1000.0
    dnbr = np.where(valid, dnbr, np.nan)

    # Pre-fire vegetation / snow-screen mask.
    ndvi14 = np.divide(
        a14[nir14] - a14[3], a14[nir14] + a14[3],
        out=np.zeros(valid.shape), where=(np.abs(a14[nir14] + a14[3]) > 1e-9),
    )
    brightness14 = a14[:4].mean(axis=0)
    veg_mask = valid & (ndvi14 > PRE_NDVI_MIN) & (brightness14 < PRE_BRIGHTNESS_MAX)

    # Burned area mask: dNBR above the low-severity threshold, within
    # pre-fire vegetated terrain, with a connected-component MMU.
    raw_burn = veg_mask & np.isfinite(dnbr) & (dnbr > BURN_THRESHOLD)
    labels, n_raw = ndimage.label(raw_burn)
    sizes = np.bincount(labels.ravel())
    keep = sizes >= MIN_SCAR_PIXELS
    keep[0] = False
    burn = keep[labels]
    burn = fill_small_holes(burn, MAX_SMALL_HOLE_PX)

    # Re-label retained scars and order them by area (1 = largest).
    labels, n_burn = ndimage.label(burn)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    component_ids = [int(i) for i in np.argsort(sizes)[::-1] if sizes[i] >= MIN_SCAR_PIXELS]
    rank_of = {cid: rank for rank, cid in enumerate(component_ids, start=1)}

    # Severity raster (1=low, 2=moderate-low, 3=moderate-high, 4=high).
    severity = np.zeros(burn.shape, dtype=np.uint8)
    severity[burn & (dnbr <= 270.0)] = 1
    severity[burn & (dnbr > 270.0) & (dnbr <= 440.0)] = 2
    severity[burn & (dnbr > 440.0) & (dnbr <= 660.0)] = 3
    severity[burn & (dnbr > 660.0)] = 4

    # ---- Vectorize burn scars to polygons ---------------------------------
    geofeatures: List[dict] = []
    polygon_count = 0
    for geom, value in features.shapes(
        labels.astype(np.int32), mask=burn, transform=transform, connectivity=4
    ):
        cid = int(value)
        if cid not in rank_of:
            continue
        comp = labels == cid
        n_px = int(comp.sum())
        area_ha = n_px * PIXEL_AREA_HA
        vals = dnbr[comp]
        mean_dnbr = float(np.nanmean(vals))
        max_dnbr = float(np.nanmax(vals))
        sev_vals = severity[comp]
        counts = np.bincount(sev_vals, minlength=5)[1:]
        dom_idx = int(np.argmax(counts)) + 1
        dom_name = SEVERITY_CLASSES[dom_idx - 1][0]
        pct_classes = {
            "pct_low": round(float(counts[0] / max(1, n_px) * 100.0), 1),
            "pct_moderate_low": round(float(counts[1] / max(1, n_px) * 100.0), 1),
            "pct_moderate_high": round(float(counts[2] / max(1, n_px) * 100.0), 1),
            "pct_high": round(float(counts[3] / max(1, n_px) * 100.0), 1),
        }
        rr, cc = np.where(comp)
        x_centroid, y_centroid = transform * (float(cc.mean()) + 0.5, float(rr.mean()) + 0.5)
        clean_geom = symbolise_geojson(geom, tolerance_m=0.0)
        rank = rank_of[cid]
        geofeatures.append(
            {
                "type": "Feature",
                "id": int(rank),
                "geometry": clean_geom,
                "properties": {
                    "scar_id": int(rank),
                    "area_ha": round(area_ha, 2),
                    "n_pixels": n_px,
                    "mean_dnbr": round(mean_dnbr, 1),
                    "max_dnbr": round(max_dnbr, 1),
                    "dominant_severity": dom_name,
                    "centroid_easting_m": round(float(x_centroid), 1),
                    "centroid_northing_m": round(float(y_centroid), 1),
                    **pct_classes,
                },
            }
        )
        polygon_count += 1

    geofeatures.sort(key=lambda f: f["properties"]["scar_id"])
    geojson = {
        "type": "FeatureCollection",
        "name": "burn_scars_2014_2015",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::32612"}},
        "metadata": {
            "description": "Burn scar polygons derived from Landsat 8 dNBR (2014 vs 2015)",
            "nbr_formula": "(NIR - SWIR2) / (NIR + SWIR2)",
            "dnbr_scale": "dNBR x 1000",
            "burn_threshold": BURN_THRESHOLD,
            "min_mapping_unit_ha": round(MIN_SCAR_PIXELS * PIXEL_AREA_HA, 2),
            "raster_crs": "EPSG:32612",
            "pixel_size_m": 30.0,
            "polygon_count": polygon_count,
        },
        "features": geofeatures,
    }
    with open(OUTPUT_GEOJSON, "w", encoding="utf-8") as fh:
        json.dump(geojson, fh, ensure_ascii=False)
    print(f"Vector polygons: {OUTPUT_GEOJSON} ({polygon_count} features)")

    # ---- Summary statistics ------------------------------------------------
    burn_px = int(burn.sum())
    burn_ha = burn_px * PIXEL_AREA_HA
    valid_px = int(valid.sum())
    burn_pct = burn_px / valid_px * 100.0
    largest = geofeatures[0]["properties"] if geofeatures else {}
    top3 = [f["properties"] for f in geofeatures[:3]]
    mean_dnbr_burn = float(np.nanmean(dnbr[burn]))

    class_area_ha = {}
    for idx, (name, lo, hi, _) in enumerate(SEVERITY_CLASSES, start=1):
        class_area_ha[name] = float(((severity == idx).sum()) * PIXEL_AREA_HA)

    print(f"Burned area: {burn_ha:,.0f} ha ({burn_pct:.1f}% of valid scene)")
    print(f"Burn scar polygons: {polygon_count}")
    for name, area in class_area_ha.items():
        print(f"  {name}: {area:,.1f} ha")
    print(f"Largest scar: {largest.get('area_ha', 0):,.1f} ha")

    # ---- Cartographic layout ------------------------------------------------
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#B9B3A8",
            "axes.linewidth": 0.7,
            "xtick.color": "#55606A",
            "ytick.color": "#55606A",
        }
    )

    fig = plt.figure(figsize=(15.0, 11.8), dpi=170, facecolor="#F7F5EF")
    gs = fig.add_gridspec(
        2, 4,
        width_ratios=[1.0, 1.0, 1.0, 1.95],
        height_ratios=[4.55, 1.03],
        left=0.045, right=0.975, top=0.855, bottom=0.060,
        wspace=0.16, hspace=0.27,
    )
    ax_main = fig.add_subplot(gs[0, 0:3])
    ax_side = fig.add_subplot(gs[:, 3])
    ax14 = fig.add_subplot(gs[1, 0])
    ax15 = fig.add_subplot(gs[1, 1])
    ax_hist = fig.add_subplot(gs[1, 2])

    left, bottom, right, top = bounds
    extent = (left, right, bottom, top)

    # -- Header -------------------------------------------------------------
    fig.text(
        0.045, 0.962, "Wildfire Burn Scar Assessment",
        fontsize=24, fontweight="bold", color="#17212B", ha="left", va="top",
    )
    fig.text(
        0.045, 0.923,
        "Landsat 8 OLI 2014–2015  ·  Normalized Burn Ratio change (dNBR)  ·  UTM Zone 12N, Montana study area",
        fontsize=10.4, color="#4D5963", ha="left", va="top",
    )
    # thin divider under the header
    fig.add_artist(
        plt.Line2D([0.045, 0.975], [0.902, 0.902], transform=fig.transFigure,
                   color="#C9C3B7", linewidth=0.9)
    )
    fig.text(
        0.975, 0.932, "BURN SEVERITY  ·  VECTOR SCAR EXTENT",
        fontsize=8.4, fontweight="bold", color="#7C6B54", ha="right", va="top",
    )

    # -- Main map: 2015 true colour + severity polygons/boundaries ----------
    rgb15 = make_rgb(a15, valid)
    # Slightly desaturate/lighten the backdrop so severity classes read clearly.
    lum = rgb15 @ np.array([0.299, 0.587, 0.114])
    rgb15_bg = 0.78 * rgb15 + 0.22 * lum[..., None]
    rgb15_bg = 0.92 * rgb15_bg + 0.08
    ax_main.imshow(rgb15_bg, extent=extent, origin="upper", interpolation="bilinear", zorder=0)

    sev_rgba = np.zeros((meta["height"], meta["width"], 4), dtype=float)
    for idx, (_, _, _, color) in enumerate(SEVERITY_CLASSES, start=1):
        sev_rgba[severity == idx, :3] = matplotlib.colors.to_rgb(color)
        sev_rgba[severity == idx, 3] = 0.84
    ax_main.imshow(sev_rgba, extent=extent, origin="upper", interpolation="nearest", zorder=2)

    # Polygon boundary lines drawn from the actual vector features.
    def rings_from_geometry(geometry: dict) -> List[np.ndarray]:
        rings = []
        if geometry["type"] == "Polygon":
            polys = [geometry["coordinates"]]
        else:
            polys = geometry["coordinates"]
        for poly in polys:
            for ring in poly:
                arr = np.asarray(ring, dtype=float)
                if len(arr) >= 3:
                    rings.append(arr)
        return rings

    all_rings: List[np.ndarray] = []
    major_rings: List[np.ndarray] = []
    for feature in geofeatures:
        props = feature["properties"]
        for ring in rings_from_geometry(feature["geometry"]):
            all_rings.append(ring)
            if props["area_ha"] >= 100.0:
                major_rings.append(ring)

    # subtle pale halo under the vector outlines
    ax_main.add_collection(
        LineCollection(all_rings, colors="#FFFFFF", linewidths=1.45, alpha=0.62, zorder=3)
    )
    ax_main.add_collection(
        LineCollection(all_rings, colors="#14181B", linewidths=0.58, alpha=0.92, zorder=4)
    )
    if major_rings:
        ax_main.add_collection(
            LineCollection(major_rings, colors="#FFFFFF", linewidths=2.6, alpha=0.75, zorder=5)
        )
        ax_main.add_collection(
            LineCollection(major_rings, colors="#111111", linewidths=1.15, alpha=0.98, zorder=6)
        )

    # Number the three largest burn scars on the map.
    if component_ids:
        idx_sorted = [cid for cid in component_ids[:3]]
        for rank, cid in enumerate(idx_sorted, start=1):
            comp = labels == cid
            # Deepest interior point gives a robust label anchor inside the polygon.
            dist = ndimage.distance_transform_edt(comp)
            pr, pc = np.unravel_index(int(np.argmax(dist)), dist.shape)
            x, y = transform * (pc + 0.5, pr + 0.5)
            ax_main.annotate(
                str(rank), xy=(x, y), xytext=(0, 0), textcoords="offset points",
                ha="center", va="center", fontsize=8.5, fontweight="bold", color="white",
                zorder=9,
                bbox=dict(boxstyle="circle,pad=0.32", fc="#17212B", ec="#FFFFFF", lw=0.9, alpha=0.96),
            )

    ax_main.set_xlim(left, right)
    ax_main.set_ylim(bottom, top)
    ax_main.set_aspect("equal", adjustable="box")
    ax_main.set_facecolor("#E9E5DC")

    # UTM coordinate ticks in kilometres.
    xtick = np.arange(np.ceil(left / 10000.0) * 10000.0, right + 1.0, 10000.0)
    ytick = np.arange(np.ceil(bottom / 10000.0) * 10000.0, top + 1.0, 10000.0)
    ax_main.set_xticks(xtick)
    ax_main.set_yticks(ytick)
    ax_main.set_xticklabels([f"{x / 1000.0:.0f}" for x in xtick], fontsize=7.2)
    ax_main.set_yticklabels([f"{y / 1000.0:.0f}" for y in ytick], fontsize=7.2)
    ax_main.set_xlabel("UTM Zone 12N Easting (km)", fontsize=7.7, color="#4D5963", labelpad=4)
    ax_main.set_ylabel("UTM Zone 12N Northing (km)", fontsize=7.7, color="#4D5963", labelpad=4)
    for spine in ax_main.spines.values():
        spine.set_color("#3B434A")
        spine.set_linewidth(1.0)
    ax_main.tick_params(length=2.5, width=0.6, pad=2)

    # Map labels: north arrow, scale bar, backdrop note.
    # North arrow drawn directly in axes-fraction coordinates.
    ax_main.add_patch(
        FancyBboxPatch(
            (0.902, 0.835), 0.064, 0.135,
            boxstyle="round,pad=0.012,rounding_size=0.018",
            transform=ax_main.transAxes, facecolor="#F7F5EF", edgecolor="#B9B3A8",
            linewidth=0.55, alpha=0.82, zorder=11, clip_on=False,
        )
    )
    ax_main.annotate(
        "", xy=(0.934, 0.947), xytext=(0.934, 0.862), xycoords="axes fraction",
        arrowprops=dict(arrowstyle="-|>", color="#17212B", lw=1.7, mutation_scale=13),
        zorder=12,
    )
    ax_main.text(
        0.934, 0.956, "N", transform=ax_main.transAxes, ha="center", va="bottom",
        fontsize=8.8, fontweight="bold", color="#17212B", zorder=12,
    )

    # Scale bar 0-10-20 km (data units are metres).
    sb_x0 = left + 1300.0
    sb_y0 = bottom + 1300.0
    sb_h = 520.0
    seg = 10000.0
    for k, fc in enumerate(["#17212B", "#F7F5EF"]):
        ax_main.add_patch(
            Rectangle((sb_x0 + k * seg, sb_y0), seg, sb_h, facecolor=fc,
                      edgecolor="#17212B", linewidth=0.75, zorder=11)
        )
    for k, label in enumerate(["0", "10", "20 km"]):
        ax_main.text(
            sb_x0 + k * seg, sb_y0 + sb_h + 260.0, label,
            ha="center" if k < 2 else "left", va="bottom",
            fontsize=7.4, fontweight="bold", color="#17212B", zorder=11,
        )
    ax_main.text(
        right - 900.0, bottom + 1000.0,
        "Backdrop: 2015 true-colour composite (Landsat 8, 30 m)",
        ha="right", va="bottom", fontsize=7.1, color="#17212B", zorder=11,
        bbox=dict(boxstyle="round,pad=0.25", fc="#F7F5EF", ec="none", alpha=0.80),
    )

    # -- Sidebar ------------------------------------------------------------
    ax_side.set_xlim(0, 1); ax_side.set_ylim(0, 1)
    ax_side.set_xticks([]); ax_side.set_yticks([])
    ax_side.set_facecolor("#FBFAF6")
    for spine in ax_side.spines.values():
        spine.set_color("#D5CFC3")
        spine.set_linewidth(0.9)

    # Header for severity legend
    ax_side.text(0.065, 0.972, "BURN SEVERITY (dNBR)", fontsize=10.2, fontweight="bold",
                 color="#17212B", ha="left", va="top")
    legend_y = 0.924
    for idx, (name, lo, hi, color) in enumerate(SEVERITY_CLASSES):
        y = legend_y - idx * 0.043
        ax_side.add_patch(
            Rectangle((0.065, y - 0.014), 0.075, 0.030, facecolor=color,
                      edgecolor="#3A3A3A", linewidth=0.55, zorder=2)
        )
        if np.isinf(hi):
            rng = f"> {lo:.0f}"
        else:
            rng = f"{lo:.0f} – {hi:.0f}"
        ax_side.text(0.17, y + 0.001, f"{name}", fontsize=8.8, fontweight="bold",
                     color="#26313A", ha="left", va="center")
        ax_side.text(0.545, y + 0.001, rng, fontsize=8.8, color="#3D4851", ha="left", va="center")
    # Vector boundary key
    y = legend_y - 4 * 0.043 - 0.012
    ax_side.add_patch(
        Rectangle((0.065, y - 0.013), 0.075, 0.026, facecolor="#F2C14E",
                  edgecolor="#111111", linewidth=1.15, zorder=3)
    )
    ax_side.text(0.17, y + 0.001, "Burn scar boundary  (vector polygon)", fontsize=8.4,
                 color="#26313A", ha="left", va="center")
    ax_side.text(0.065, y - 0.036, "Thresholds after Key & Benson (2006); dNBR × 1000.",
                 fontsize=7.4, color="#6B747B", ha="left", va="top")

    def divider(y: float) -> None:
        ax_side.plot([0.065, 0.935], [y, y], color="#D8D2C6", lw=0.7, zorder=1)

    divider(0.687)

    # Summary metrics
    ax_side.text(0.065, 0.662, "DAMAGE SUMMARY", fontsize=10.2, fontweight="bold",
                 color="#17212B", ha="left", va="top")
    metric_defs = [
        (0.612, f"{burn_ha:,.0f} ha", "Burned area", f"{burn_pct:.1f}%", "of valid scene"),
        (0.504, f"{polygon_count}", "Burn scar polygons",
         f"{largest.get('area_ha', 0):,.0f} ha", "largest scar"),
        (0.396, f"{mean_dnbr_burn:,.0f}", "Mean dNBR in scars",
         f"{class_area_ha['High']:,.1f} ha", "high severity (> 660)"),
    ]
    for y, val_l, label_l, val_r, label_r in metric_defs:
        ax_side.text(0.065, y, val_l, fontsize=14.8, fontweight="bold", color="#17212B",
                     ha="left", va="top")
        ax_side.text(0.065, y - 0.037, label_l, fontsize=7.8, color="#5C666E", ha="left", va="top")
        ax_side.text(0.545, y, val_r, fontsize=14.8, fontweight="bold", color="#17212B",
                     ha="left", va="top")
        ax_side.text(0.545, y - 0.037, label_r, fontsize=7.8, color="#5C666E", ha="left", va="top")

    divider(0.327)

    # Largest burn scars table
    ax_side.text(0.065, 0.302, "LARGEST BURN SCARS", fontsize=10.2, fontweight="bold",
                 color="#17212B", ha="left", va="top")
    ax_side.text(0.095, 0.265, "Rank", fontsize=7.3, color="#7A838A", ha="left", va="top")
    ax_side.text(0.245, 0.265, "Area (ha)", fontsize=7.3, color="#7A838A", ha="left", va="top")
    ax_side.text(0.545, 0.265, "Mean dNBR", fontsize=7.3, color="#7A838A", ha="left", va="top")
    for i, props in enumerate(top3):
        y = 0.228 - i * 0.040
        ax_side.scatter([0.118], [y - 0.004], s=185, color="#17212B", edgecolors="none",
                        transform=ax_side.transAxes, zorder=3)
        ax_side.text(0.118, y - 0.004, str(i + 1), fontsize=7.6, fontweight="bold", color="white",
                     ha="center", va="center", zorder=4, transform=ax_side.transAxes)
        ax_side.text(0.245, y - 0.004, f"{props['area_ha']:,.0f}", fontsize=8.7,
                     color="#26313A", ha="left", va="center")
        ax_side.text(0.545, y - 0.004, f"{props['mean_dnbr']:,.0f}", fontsize=8.7,
                     color="#26313A", ha="left", va="center")

    divider(0.118)

    # Method note
    method_text = (
        "METHOD\n"
        "NBR = (NIR − SWIR2) / (NIR + SWIR2); Landsat 8 bands 5 & 7.\n"
        "dNBR = (NBR₂₀₁₄ − NBR₂₀₁₅) × 1000; positive = vegetation loss.\n"
        "Pre-fire NDVI ≤ 0.15 or visible brightness ≥ 15,000 DN masks\n"
        "snow, cloud and bare ground. Scars < 2.25 ha (25 px) are removed.\n"
        "Vector polygons: pred_results/burn_scars.geojson (EPSG:32612)."
    )
    ax_side.text(0.065, 0.098, method_text, fontsize=7.25, color="#4C5760",
                 ha="left", va="top", linespacing=1.42)

    # -- Bottom-left: 2014 and 2015 NBR maps -------------------------------
    nbr_cmap = plt.get_cmap("RdYlGn").copy()
    nbr_cmap.set_bad("#E3DFD6")

    im14 = ax14.imshow(nbr14, extent=extent, origin="upper", cmap=nbr_cmap, vmin=-0.15, vmax=0.65,
                       interpolation="bilinear")
    im15 = ax15.imshow(nbr15, extent=extent, origin="upper", cmap=nbr_cmap, vmin=-0.15, vmax=0.65,
                       interpolation="bilinear")
    for ax, year, label in ((ax14, 2014, "pre-fire"), (ax15, 2015, "post-fire")):
        ax.set_title(f"{year} NBR  ·  {label}", loc="left", fontsize=10.0, fontweight="bold",
                     color="#17212B", pad=5)
        ax.set_xticks([]); ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_visible(True)
            spine.set_color("#4D555C")
            spine.set_linewidth(0.75)
        cbar = fig.colorbar(im14 if year == 2014 else im15, ax=ax, orientation="horizontal",
                            fraction=0.047, pad=0.025, aspect=28)
        cbar.ax.tick_params(labelsize=6.2, length=1.8, pad=1.5, colors="#4D5963")
        cbar.outline.set_edgecolor("#B9B3A8")
        cbar.outline.set_linewidth(0.5)
        cbar.set_ticks([-0.1, 0.2, 0.5])

    # -- Bottom-right-of-left: dNBR histogram ------------------------------
    hist_vals = dnbr[veg_mask & np.isfinite(dnbr)]
    bins = np.linspace(-150.0, 850.0, 141)
    ax_hist.hist(hist_vals, bins=bins, color="#5F6F77", edgecolor="none", alpha=0.9, zorder=2)
    for idx, (name, lo, hi, color) in enumerate(SEVERITY_CLASSES):
        if np.isinf(hi):
            hi_plot = 850.0
        else:
            hi_plot = hi
        ax_hist.axvspan(lo, hi_plot, color=color, alpha=0.20, zorder=1, lw=0)
    for x in [100.0, 270.0, 440.0, 660.0]:
        ax_hist.axvline(x, color="#26313A", lw=0.7, ls=(0, (2.5, 1.8)), alpha=0.85, zorder=3)
    ax_hist.set_yscale("log")
    ax_hist.set_xlim(-150.0, 850.0)
    ax_hist.set_ylim(1.0, None)
    ax_hist.set_title("dNBR distribution", loc="left", fontsize=10.0, fontweight="bold",
                      color="#17212B", pad=5)
    ax_hist.set_xlabel("dNBR × 1000", fontsize=7.8, color="#4D5963", labelpad=2)
    ax_hist.set_ylabel("Pixels (log scale)", fontsize=7.4, color="#4D5963", labelpad=2)
    ax_hist.tick_params(labelsize=6.8, length=2, pad=2)
    ax_hist.grid(axis="y", color="#DCD7CC", lw=0.5, alpha=0.7, zorder=0)
    for spine in ["top", "right"]:
        ax_hist.spines[spine].set_visible(False)
    for spine in ["left", "bottom"]:
        ax_hist.spines[spine].set_color("#9C978D")
        ax_hist.spines[spine].set_linewidth(0.65)
    ax_hist.text(
        0.98, 0.94, f"Burned (>100): {burn_ha:,.0f} ha",
        transform=ax_hist.transAxes, ha="right", va="top", fontsize=7.0, color="#26313A",
        bbox=dict(boxstyle="round,pad=0.22", fc="#F7F5EF", ec="#D5CFC3", lw=0.5, alpha=0.92),
    )

    # Subtle shared footer
    fig.text(
        0.045, 0.022,
        "Data: Landsat 8 OLI 30 m scenes G_2014 / G_2015  ·  NBR uses NIR (band 5) and SWIR2 (band 7)  ·  "
        "Burn scar polygons: pred_results/burn_scars.geojson",
        fontsize=7.2, color="#7A8288", ha="left", va="bottom",
    )

    fig.savefig(OUTPUT_PNG, dpi=170, facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved map: {OUTPUT_PNG}")


if __name__ == "__main__":
    main()
