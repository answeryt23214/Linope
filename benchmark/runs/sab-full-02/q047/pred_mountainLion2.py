#!/usr/bin/env python
"""
Mountain lion habitat suitability - distance to nearest road
============================================================

Task
----
  1. Combine the vector road network (``road.geojson``) with the mountain lion
     habitat polygons (``Mountain_Lion_Habitat.geojson``).
  2. Rasterise the roads onto the 30 m analysis grid shared by the dataset
     (EPSG:26911 / NAD83 UTM zone 11N, taken from ``Elevation.tif``).
  3. Compute, for *every* cell of the grid, the Euclidean distance (in metres)
     from the nearest road cell (exact Euclidean distance transform).
  4. Visualise the result and save it as ``pred_results/distance_to_habitat.png``.

Implementation notes
--------------------
``shapely`` / ``pyproj`` / ``geopandas`` cannot be imported in this environment,
so all vector handling is done with :mod:`rasterio` only:

  * ``rasterio.warp.transform_geom``  reprojects GeoJSON geometries (GDAL/PROJ)
  * ``rasterio.features.rasterize``   burns geometries into a numpy array

The distance transform uses ``scipy.ndimage.distance_transform_edt`` with the
pixel size as sampling, which gives true Euclidean distances (no diagonal bias)
in metres directly on the rasterised road grid.

Outputs
-------
  pred_results/distance_to_habitat.png   figure requested by the task
  pred_results/distance_to_habitat.tif   the distance surface itself (bonus)
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.warp import transform_geom
from scipy.ndimage import distance_transform_edt

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402

# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "MountainLionNew"
OUT_DIR = ROOT / "pred_results"

GRID_RASTER = DATA_DIR / "Elevation.tif"                     # defines grid/CRS
ROAD_VECTOR = DATA_DIR / "road.geojson"                      # roads (lon/lat)
HABITAT_VECTOR = DATA_DIR / "Mountain_Lion_Habitat.geojson"  # habitat polygons
OUT_PNG = OUT_DIR / "distance_to_habitat.png"
OUT_TIF = OUT_DIR / "distance_to_habitat.tif"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def looks_like_lonlat(geom: dict) -> bool:
    """True when the geometry coordinates are geographic degrees (WGS84)."""
    xs, ys = [], []

    def _walk(node):
        if isinstance(node, (list, tuple)):
            if node and isinstance(node[0], (int, float)) and len(node) >= 2:
                xs.append(float(node[0]))
                ys.append(float(node[1]))
            else:
                for child in node:
                    _walk(child)

    _walk(geom.get("coordinates", []))
    if not xs:
        return False
    return max(abs(x) for x in xs) <= 180.0 and max(abs(y) for y in ys) <= 90.0


def load_geojson_features(path: Path):
    log(f"reading vector data: {path.name} ({path.stat().st_size / 1e6:.1f} MB)")
    with path.open("r", encoding="utf-8") as fh:
        gj = json.load(fh)
    feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
    feats = [ft for ft in feats if ft.get("geometry")]
    log(f"  -> {len(feats):,} features")
    return feats


def reproject_geometries(feats, dst_crs, src_crs="EPSG:4326"):
    """Reproject GeoJSON geometries to ``dst_crs`` (metric data passes through)."""
    geoms, n_reproj = [], 0
    for ft in feats:
        geom = ft["geometry"]
        if looks_like_lonlat(geom):
            geom = transform_geom(src_crs, dst_crs, geom)
            n_reproj += 1
        geoms.append(geom)
    log(f"  reprojected {n_reproj:,}/{len(feats):,} geometries ({src_crs} -> {dst_crs})")
    return geoms


def rasterize_geometries(geoms, shape, transform):
    """Burn geometries onto the grid -> boolean mask of touched cells."""
    mask = rasterize(
        ((g, 1) for g in geoms),
        out_shape=shape,
        transform=transform,
        fill=0,
        all_touched=True,   # keeps 1-pixel-wide road lines connected
        dtype="uint8",
    )
    return mask.astype(bool)


def polygon_rings(geom: dict):
    """Yield every ring (list of [x, y]) of a Polygon / MultiPolygon geometry."""
    if geom["type"] == "Polygon":
        for ring in geom["coordinates"]:
            yield ring
    elif geom["type"] == "MultiPolygon":
        for poly in geom["coordinates"]:
            for ring in poly:
                yield ring


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t_start = time.time()

    # ---------------- 1. analysis grid -------------------------------- #
    with rasterio.open(GRID_RASTER) as src:
        grid_shape = (src.height, src.width)
        grid_transform = src.transform
        grid_crs = src.crs
        grid_profile = src.profile.copy()
        bounds = src.bounds
    px_x = abs(grid_transform.a)   # pixel width  (m)
    px_y = abs(grid_transform.e)   # pixel height (m)

    log(f"grid: {grid_shape[1]} x {grid_shape[0]} cells, "
        f"res = {px_x:g} x {px_y:g} m, crs = {grid_crs}")

    # ---------------- 2. roads -> raster mask ------------------------- #
    road_feats = load_geojson_features(ROAD_VECTOR)
    road_geoms = reproject_geometries(road_feats, grid_crs)
    road_mask = rasterize_geometries(road_geoms, grid_shape, grid_transform)
    n_road_cells = int(road_mask.sum())
    log(f"road raster: {n_road_cells:,} cells contain a road "
        f"({100.0 * n_road_cells / road_mask.size:.3f}% of the grid)")
    if n_road_cells == 0:
        raise RuntimeError(
            "No road cell falls inside the analysis grid - check the vector CRS "
            "and the raster extent."
        )

    # ---------------- 3. Euclidean distance to nearest road ----------- #
    log("computing Euclidean distance transform (metres)...")
    # distance_transform_edt gives, for every cell, the distance to the closest
    # cell where the input is False -> feed it the INVERSE of the road mask so
    # that the road cells are the sources (distance 0).
    dist_m = distance_transform_edt(
        ~road_mask, sampling=(px_y, px_x)
    ).astype("float32")
    log(f"distance raster: min {dist_m.min():.1f} m, max {dist_m.max():.1f} m, "
        f"mean {dist_m.mean():.1f} m")

    # ---------------- 4. habitat overlay + stats ---------------------- #
    hab_feats = load_geojson_features(HABITAT_VECTOR)
    hab_geoms = reproject_geometries(hab_feats, grid_crs)
    hab_mask = rasterize_geometries(hab_geoms, grid_shape, grid_transform)
    hab_area_km2 = int(hab_mask.sum()) * px_x * px_y / 1e6
    log(f"habitat raster: {int(hab_mask.sum()):,} cells ({hab_area_km2:.2f} km^2)")

    hab_dist = dist_m[hab_mask]
    log("distance to the nearest road inside the habitat patches:")
    log(f"  overall: min {hab_dist.min():.1f} m | mean {hab_dist.mean():.1f} m | "
        f"median {np.median(hab_dist):.1f} m | max {hab_dist.max():.1f} m")

    patch_stats = []
    for ft, geom in zip(hab_feats, hab_geoms):
        name = (ft.get("properties") or {}).get("Name", "habitat")
        one = rasterize_geometries([geom], grid_shape, grid_transform)
        if not one.any():
            continue
        vals = dist_m[one]
        patch_stats.append(dict(name=name, mean=float(vals.mean()),
                                vmin=float(vals.min()), vmax=float(vals.max())))
        log(f"  - {name:<13s} cells={int(one.sum()):>6,}  "
            f"mean={vals.mean():8.1f} m  min={vals.min():8.1f} m  "
            f"max={vals.max():8.1f} m")

    # ---------------- 5. write the distance surface ------------------- #
    prof = grid_profile.copy()
    prof.update(
        driver="GTiff", count=1, dtype="float32", nodata=None,
        compress="deflate",
        height=grid_shape[0], width=grid_shape[1],
        transform=grid_transform, crs=grid_crs,
    )
    with rasterio.open(OUT_TIF, "w", **prof) as dst:
        dst.write(dist_m, 1)
        dst.update_tags(
            UNITS="metres",
            DESCRIPTION="Euclidean distance from each cell to the nearest road cell",
        )
    log(f"wrote {OUT_TIF.relative_to(ROOT)}")

    # ---------------- 6. visualisation -------------------------------- #
    log("rendering figure...")
    km = 1000.0
    extent_km = (bounds.left / km, bounds.right / km,
                 bounds.bottom / km, bounds.top / km)
    vmax = float(np.percentile(dist_m, 99.0))   # clip the tail for contrast

    fig, ax = plt.subplots(figsize=(13.5, 10.8), dpi=150)
    im = ax.imshow(
        dist_m,
        extent=extent_km,
        origin="upper",
        cmap="RdYlGn",                # red = on/near a road, green = remote
        norm=Normalize(vmin=0.0, vmax=vmax),
        interpolation="nearest",
        zorder=1,
    )

    # habitat patch outlines, drawn straight from the reprojected vectors
    for ft, geom in zip(hab_feats, hab_geoms):
        name = (ft.get("properties") or {}).get("Name", "")
        stat = next((s for s in patch_stats if s["name"] == name), None)
        xs_all, ys_all = [], []
        for ring in polygon_rings(geom):
            arr = np.asarray(ring, dtype=float) / km
            ax.plot(arr[:, 0], arr[:, 1], color="black", linewidth=2.2, zorder=5)
            xs_all.append(arr[:, 0])
            ys_all.append(arr[:, 1])
        if xs_all and stat is not None:
            cx = float(np.concatenate(xs_all).mean())
            cy = float(np.concatenate(ys_all).mean())
            ax.annotate(
                f"{name}\nmean {stat['mean'] / km:.2f} km",
                xy=(cx, cy), xytext=(0, 30), textcoords="offset points",
                ha="center", fontsize=8.5, fontweight="bold", color="black",
                bbox=dict(boxstyle="round,pad=0.28", fc="white", ec="black",
                          lw=0.8, alpha=0.88),
                arrowprops=dict(arrowstyle="-", color="black", lw=0.8),
                zorder=6,
            )

    cbar = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)
    cbar.set_label("Euclidean distance to the nearest road (m)", fontsize=11)
    cbar.ax.tick_params(labelsize=9)

    ax.set_title(
        "Mountain lion habitat - Euclidean distance from the nearest road\n"
        f"NAD83 / UTM zone 11N, 30 m grid  |  {n_road_cells:,} road cells  |  "
        f"max distance {float(dist_m.max()) / km:.1f} km  |  "
        f"habitat mean {hab_dist.mean():.0f} m",
        fontsize=12.5, pad=14,
    )
    ax.set_xlabel("Easting (km, EPSG:26911)", fontsize=10)
    ax.set_ylabel("Northing (km, EPSG:26911)", fontsize=10)
    ax.tick_params(labelsize=9)
    ax.set_xlim(bounds.left / km, bounds.right / km)
    ax.set_ylim(bounds.bottom / km, bounds.top / km)

    # summary table of the habitat patches
    lines = [f"Distance to nearest road inside habitat ({hab_area_km2:.1f} km² total)"]
    for s in patch_stats:
        lines.append(f"  {s['name']:<13s} mean {s['mean']:6.0f} m   "
                     f"min {s['vmin']:5.0f} m   max {s['vmax']:5.0f} m")
    lines.append(f"  {'all patches':<13s} mean {hab_dist.mean():6.0f} m   "
                 f"min {hab_dist.min():5.0f} m   max {hab_dist.max():5.0f} m")
    ax.text(
        0.012, 0.012, "\n".join(lines), transform=ax.transAxes,
        ha="left", va="bottom", fontsize=8.4, family="monospace",
        bbox=dict(boxstyle="round,pad=0.45", fc="white", ec="0.35",
                  lw=0.9, alpha=0.92),
        zorder=7,
    )

    ax.plot([], [], color="black", linewidth=2.2,
            label="Mountain lion habitat patch")
    ax.legend(loc="upper right", fontsize=9, framealpha=0.92)

    fig.tight_layout()
    fig.savefig(OUT_PNG, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    log(f"wrote {OUT_PNG.relative_to(ROOT)}")

    log(f"done in {time.time() - t_start:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
