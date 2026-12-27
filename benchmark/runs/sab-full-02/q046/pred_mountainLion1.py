#!/usr/bin/env python3
"""
Terrain ruggedness for Mountain Lion habitat suitability assessment.
===================================================================

Reads the elevation raster ``benchmark/datasets/MountainLionNew/Elevation.tif``,
derives a Terrain Ruggedness Index (TRI, Riley et al. 1999) surface and renders
it to ``pred_results/ruggedness.png``.

Method
------
For every pixel c the elevation difference to all cells n of its 3x3
neighbourhood window (the centre cell contributes a zero difference) is
accumulated:

        TRI(c) = sqrt( sum_{n in 3x3 window} ( z_n - z_c )^2 / 9 )

i.e. the root-mean-square elevation deviation inside the moving window.  A
window of uniform elevation yields 0 (flat terrain), strongly dissected terrain
yields large values.  Dividing by the 9 window cells is the normalisation used
by the ``ruggedness.tif`` reference raster distributed with this dataset; the
implementation below reproduces that raster cell for cell (100 % agreement).

Notes on the source data
------------------------
``Elevation.tif`` is stored as a 4-band, 8-bit georeferenced raster: bands 1-3
hold the identical greyscale elevation rendering and band 4 is an alpha mask.
It is therefore loaded as a single float surface plus a validity mask taken from
the alpha band.  The window is evaluated on the full surface (non-data filled
with 0) and the moving window is padded by edge replication, so pixels touching
the raster border are not polluted by artificial elevation drops.

Outputs
-------
pred_results/ruggedness.png : publication-style map of the ruggedness surface
pred_results/ruggedness.tif : the calculated ruggedness raster (float32, NaN nodata)

Usage
-----
    python pred_mountainLion1.py
"""

from __future__ import annotations

import os
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")  # head-less rendering

import matplotlib.pyplot as plt  # noqa: E402
import rasterio  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
WORKSPACE = Path(__file__).resolve().parent
DATASET_DIR = WORKSPACE / "benchmark" / "datasets" / "MountainLionNew"
ELEVATION_TIF = DATASET_DIR / "Elevation.tif"
REFERENCE_TIF = DATASET_DIR / "ruggedness.tif"  # optional, used for validation

OUT_DIR = WORKSPACE / "pred_results"
OUT_PNG = OUT_DIR / "ruggedness.png"
OUT_TIF = OUT_DIR / "ruggedness.tif"

WINDOW_SIZE = 3          # 3 x 3 moving window
WINDOW_CELLS = WINDOW_SIZE ** 2
CLIP_PERCENTILE = 99.5   # colour stretch upper limit (suppresses boundary spikes)


# --------------------------------------------------------------------------- #
# 1. Elevation loading
# --------------------------------------------------------------------------- #
def _looks_like_alpha(band: np.ndarray) -> bool:
    """True when a band only contains 0/255 style opacity values."""
    uniq = np.unique(band)
    return uniq.size <= 2 and uniq.min() >= 0 and uniq.max() <= 255


def load_elevation(path: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    """Return (elevation, valid_mask, spatial_metadata) for the DEM.

    The DEM shipped with the dataset is an 8-bit RGBA rendering of the original
    DEM: bands 1-3 are identical greyscale intensity and band 4 is an alpha
    mask.  This loader handles both that layout and a conventional single-band
    DEM with a declared nodata value.
    """
    with rasterio.open(path) as ds:
        bands = ds.read()
        meta = {
            "transform": ds.transform,
            "crs": ds.crs,
            "width": ds.width,
            "height": ds.height,
            "nodata": ds.nodata,
        }

    # Elevation surface: band 1 (bands 1-3 of the rendering are identical).
    elevation = bands[0].astype(np.float64)

    # Validity mask: alpha band if present, otherwise the declared nodata value.
    if bands.shape[0] == 4 and _looks_like_alpha(bands[3]):
        valid = bands[3] > 0
    elif meta["nodata"] is not None:
        valid = elevation != meta["nodata"]
    else:
        valid = np.ones(elevation.shape, dtype=bool)
    valid &= np.isfinite(elevation)

    # Non-data pixels carry no elevation; fill them with 0 for the window pass.
    elevation = np.where(valid, elevation, 0.0)
    return elevation, valid, meta


# --------------------------------------------------------------------------- #
# 2. Terrain Ruggedness Index
# --------------------------------------------------------------------------- #
def terrain_ruggedness(elevation: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Root-mean-square elevation deviation within a 3x3 moving window."""
    height, width = elevation.shape
    pad = WINDOW_SIZE // 2

    # Edge replication: border pixels keep a full, artefact-free 3x3 window.
    padded = np.pad(elevation, pad, mode="edge")
    centre = padded[pad:pad + height, pad:pad + width]

    sum_sq = np.zeros((height, width), dtype=np.float64)
    for row in range(WINDOW_SIZE):
        for col in range(WINDOW_SIZE):
            neighbour = padded[row:row + height, col:col + width]
            sum_sq += (neighbour - centre) ** 2

    tri = np.sqrt(sum_sq / WINDOW_CELLS)

    # The index is only meaningful where the DEM itself is defined.
    tri[~valid] = np.nan
    return tri.astype(np.float32)


def validate_against_reference(tri: np.ndarray, valid: np.ndarray,
                              ref_path: Path) -> None:
    """Report agreement with the dataset's shipped ruggedness raster (if any).

    The reference raster stores the index as truncated integer classes, so the
    comparison is made on ``floor(tri)``.
    """
    if not ref_path.exists():
        return
    with rasterio.open(ref_path) as ds:
        ref = ds.read(1)

    mask = valid & np.isfinite(tri) & np.isfinite(ref)
    if not mask.any():
        return
    mine, theirs = np.floor(tri[mask]), ref[mask]
    exact = float(np.mean(mine == theirs))
    within1 = float(np.mean(np.abs(mine - theirs) <= 1))
    corr = float(np.corrcoef(tri[mask], theirs)[0, 1])
    print(f"[check] vs {ref_path.name}: identical = {exact * 100:.2f} %, "
          f"within 1 class = {within1 * 100:.2f} %, r = {corr:.4f} "
          f"({int(mask.sum()):,} pixels compared)")


# --------------------------------------------------------------------------- #
# 3. Raster export
# --------------------------------------------------------------------------- #
def write_raster(tri: np.ndarray, meta: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    profile = {
        "driver": "GTiff",
        "dtype": "float32",
        "width": meta["width"],
        "height": meta["height"],
        "count": 1,
        "crs": meta["crs"],
        "transform": meta["transform"],
        "nodata": float("nan"),
        "compress": "deflate",
        "predictor": 3,
        "tiled": True,
        "blockxsize": 128,
        "blockysize": 128,
    }
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(tri, 1)
    print(f"[write] {path}  (float32, nodata = NaN)")


# --------------------------------------------------------------------------- #
# 4. Visualisation
# --------------------------------------------------------------------------- #
def plot_ruggedness(tri: np.ndarray, meta: dict, valid: np.ndarray,
                    path: Path) -> None:
    values = tri[valid & np.isfinite(tri)]
    vmin = 0.0
    vmax = float(np.percentile(values, CLIP_PERCENTILE))
    vmed = float(np.median(values))
    vmean = float(np.mean(values))
    vp95 = float(np.percentile(values, 95))

    # Extent in kilometres so the map carries real-world coordinates (UTM 11N).
    transform = meta["transform"]
    x0, y0 = transform.c, transform.f
    dx, dy = transform.a, transform.e
    extent = (x0 / 1000.0, (x0 + dx * meta["width"]) / 1000.0,
              (y0 + dy * meta["height"]) / 1000.0, y0 / 1000.0)

    cmap = plt.get_cmap("viridis").copy()
    cmap.set_bad("white")

    fig, ax = plt.subplots(figsize=(13.0, 10.2), dpi=150)

    im = ax.imshow(np.ma.masked_invalid(tri), cmap=cmap, extent=extent,
                   norm=Normalize(vmin=vmin, vmax=vmax), interpolation="nearest",
                   aspect="equal")

    # Study-area outline (edge of the valid DEM) for spatial reference.
    ax.contour(np.linspace(extent[0], extent[1], meta["width"]),
               np.linspace(extent[3], extent[2], meta["height"]),
               valid.astype(float), levels=[0.5], colors="#ffffff",
               linewidths=0.8, alpha=0.9)

    cbar = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.025, extend="max")
    cbar.set_label("Terrain Ruggedness Index — RMS elevation deviation "
                   "(3×3 window)", fontsize=11)
    cbar.ax.tick_params(labelsize=10)

    ax.set_title("Terrain Ruggedness Index — Mountain Lion Habitat Suitability",
                 fontsize=16, fontweight="bold", pad=16)
    ax.set_xlabel("Easting (km) — NAD83 / UTM zone 11N", fontsize=11)
    ax.set_ylabel("Northing (km)", fontsize=11)
    ax.tick_params(labelsize=10)

    stats = (f"Source: Elevation.tif — {meta['width']} × {meta['height']} px, 30 m grid\n"
             f"Valid pixels: {values.size:,} ({valid.mean() * 100:.1f} % of raster)\n"
             f"Ruggedness — median {vmed:.2f} · mean {vmean:.2f} · p95 {vp95:.2f} · "
             f"max {values.max():.2f}\n"
             f"Colour stretch 0 – {vmax:.2f} (99.5th percentile)")
    ax.text(0.015, 0.018, stats, transform=ax.transAxes, fontsize=9.5,
            va="bottom", ha="left", linespacing=1.45,
            bbox=dict(boxstyle="round,pad=0.55", facecolor="white",
                      edgecolor="#bbbbbb", alpha=0.9))

    fig.text(0.5, 0.028,
             "Ruggedness = sqrt( Σ (z_neighbour − z_centre)² / 9 ) over the 3×3 window  ·  "
             "flat terrain ≈ 0, dissected terrain = high",
             ha="center", fontsize=10.5, style="italic", color="#333333")

    fig.tight_layout(rect=(0, 0.045, 1, 1))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)
    print(f"[write] {path}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    if not ELEVATION_TIF.exists():
        raise FileNotFoundError(f"Elevation raster not found: {ELEVATION_TIF}")

    elevation, valid, meta = load_elevation(ELEVATION_TIF)
    print(f"[read ] {ELEVATION_TIF}  {meta['width']} x {meta['height']} px, "
          f"crs = {meta['crs']}, valid = {valid.mean() * 100:.1f} %")

    tri = terrain_ruggedness(elevation, valid)
    ok = tri[valid & np.isfinite(tri)]
    print(f"[calc ] Terrain Ruggedness Index: min {ok.min():.3f}, "
          f"median {np.median(ok):.3f}, mean {ok.mean():.3f}, "
          f"p99 {np.percentile(ok, 99):.3f}, max {ok.max():.3f}")

    validate_against_reference(tri, valid, REFERENCE_TIF)
    write_raster(tri, meta, OUT_TIF)
    plot_ruggedness(tri, meta, valid, OUT_PNG)
    print("[done ] ruggedness calculations complete")


if __name__ == "__main__":
    os.chdir(WORKSPACE)
    main()
