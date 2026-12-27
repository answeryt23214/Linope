#!/usr/bin/env python3
"""
Deforestation percentage inside a 5.5 km buffer around roads - Rondonia, Brazil.

Inputs (WGS84 / EPSG:4326 GeoJSON, as shipped in the benchmark dataset):
    benchmark/datasets/deforestation/roads.geojson
    benchmark/datasets/deforestation/deforestedArea.geojson

Output:
    pred_results/deforestation_rate.csv  (column: percentage_deforestation)

Method
------
1. All coordinates are projected to a local metric CRS, UTM zone 20S
   (EPSG:32720, central meridian -63 deg), using the standard transverse
   Mercator forward series (implemented with numpy, no pyproj needed).
2. The road network is rasterised on a 50 m grid and an exact Euclidean
   distance transform of the road raster yields the 5.5 km buffer zone
   (union of 5.5 km buffers around every road).
3. The deforestation polygons are rasterised on the same grid.
4. percentage_deforestation = 100 * area(buffer & deforested) / area(buffer).
   Every cell area is rescaled by the UTM point-scale factor squared
   (true_area = cell_area / k^2) so that the reported areas are true
   ground areas rather than grid areas.

Only numpy / scipy / rasterio are required.
"""

from __future__ import annotations

import json
import math
import os

import numpy as np
import rasterio.features
from scipy import ndimage

# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #
BUFFER_M = 5500.0          # buffer radius around the road layer (metres)
PIXEL_M = 50.0             # grid resolution (metres)
STRIP_ROWS = 2048          # rows processed per distance-transform strip

# UTM zone 20S parameters (covers 66.8W - 60.1W, 7.97S - 13.68S)
UTM_LON0 = -63.0
UTM_K0 = 0.9996
UTM_X0 = 500000.0
UTM_Y0 = 10000000.0
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563

HERE = os.path.dirname(os.path.abspath(__file__))
ROADS = os.path.join(HERE, "benchmark", "datasets", "deforestation", "roads.geojson")
DEFOR = os.path.join(HERE, "benchmark", "datasets", "deforestation", "deforestedArea.geojson")
OUT_CSV = os.path.join(HERE, "pred_results", "deforestation_rate.csv")


# --------------------------------------------------------------------------- #
# projection: geographic (lon/lat) -> UTM (easting/northing)
# --------------------------------------------------------------------------- #
def utm_forward(lon, lat):
    """Forward transverse Mercator (Snyder eq. 8-9 .. 8-15), WGS84, zone 20S."""
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    e2 = WGS84_F * (2.0 - WGS84_F)
    ep2 = e2 / (1.0 - e2)

    lat_r = np.radians(lat)
    dlon = np.radians(lon - UTM_LON0)

    sin_lat = np.sin(lat_r)
    cos_lat = np.cos(lat_r)
    tan_lat = np.tan(lat_r)

    n_rad = WGS84_A / np.sqrt(1.0 - e2 * sin_lat ** 2)
    t = tan_lat ** 2
    c = ep2 * cos_lat ** 2
    a = cos_lat * dlon

    m = WGS84_A * (
        (1.0 - e2 / 4.0 - 3.0 * e2 ** 2 / 64.0 - 5.0 * e2 ** 3 / 256.0) * lat_r
        - (3.0 * e2 / 8.0 + 3.0 * e2 ** 2 / 32.0 + 45.0 * e2 ** 3 / 1024.0) * np.sin(2.0 * lat_r)
        + (15.0 * e2 ** 2 / 256.0 + 45.0 * e2 ** 3 / 1024.0) * np.sin(4.0 * lat_r)
        - (35.0 * e2 ** 3 / 3072.0) * np.sin(6.0 * lat_r)
    )

    easting = UTM_X0 + UTM_K0 * n_rad * (
        a
        + (1.0 - t + c) * a ** 3 / 6.0
        + (5.0 - 18.0 * t + t ** 2 + 72.0 * c - 58.0 * ep2) * a ** 5 / 120.0
    )
    northing = UTM_Y0 + UTM_K0 * (
        m
        + n_rad * tan_lat * (
            a ** 2 / 2.0
            + (5.0 - t + 9.0 * c + 4.0 * c ** 2) * a ** 4 / 24.0
            + (61.0 - 58.0 * t + t ** 2 + 600.0 * c - 330.0 * ep2) * a ** 6 / 720.0
        )
    )
    return easting, northing


def _project_nested(coords):
    """Recursively project nested GeoJSON coordinate lists to UTM."""
    first = coords[0]
    if isinstance(first[0], (int, float)):            # list of positions
        arr = np.asarray(coords, dtype=np.float64)
        x, y = utm_forward(arr[:, 0], arr[:, 1])
        return np.column_stack([x, y]).tolist()
    return [_project_nested(c) for c in coords]        # deeper nesting


def projected_geometries(path, bbox=None):
    """Yield GeoJSON-like geometries of a file, projected to UTM 20S."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    feats = data["features"] if isinstance(data, dict) else data
    for feat in feats:
        geom = feat.get("geometry") if feat.get("type") == "Feature" else feat
        if not geom or not geom.get("coordinates"):
            continue
        yield {"type": geom["type"], "coordinates": _project_nested(geom["coordinates"])}


# --------------------------------------------------------------------------- #
# area weighting: true ground area = grid area / k^2
# --------------------------------------------------------------------------- #
def column_area_weights(xs):
    """1/k^2 per grid column (k = UTM point scale factor)."""
    dx = np.asarray(xs, dtype=np.float64) - UTM_X0
    k = UTM_K0 * (1.0 + dx ** 2 / (2.0 * WGS84_A ** 2))
    return 1.0 / (k * k)


def main():
    # ---------------- grid geometry (from the road layer extent + buffer) ----
    roads = list(projected_geometries(ROADS))
    xs_min = ys_min = math.inf
    xs_max = ys_max = -math.inf
    for geom in roads:
        flat = np.asarray(_flatten_points(geom["coordinates"]), dtype=np.float64)
        xs_min = min(xs_min, flat[:, 0].min())
        xs_max = max(xs_max, flat[:, 0].max())
        ys_min = min(ys_min, flat[:, 1].min())
        ys_max = max(ys_max, flat[:, 1].max())

    # the buffer zone extends BUFFER_M beyond the roads
    xs_min -= BUFFER_M + PIXEL_M
    ys_min -= BUFFER_M + PIXEL_M
    xs_max += BUFFER_M + PIXEL_M
    ys_max += BUFFER_M + PIXEL_M

    ncols = int(math.ceil((xs_max - xs_min) / PIXEL_M))
    nrows = int(math.ceil((ys_max - ys_min) / PIXEL_M))
    transform = rasterio.Affine(PIXEL_M, 0.0, xs_min, 0.0, -PIXEL_M, ys_max)
    print(f"grid: {ncols} x {nrows} cells @ {PIXEL_M:g} m "
          f"({ncols * nrows / 1e6:.1f} M cells)")

    xs = xs_min + (np.arange(ncols) + 0.5) * PIXEL_M
    col_weight = column_area_weights(xs)
    cell_area = PIXEL_M * PIXEL_M

    # ---------------- rasterise roads --------------------------------------
    road_mask = np.zeros((nrows, ncols), dtype=np.uint8)
    burned = rasterio.features.rasterize(
        ((g, 1) for g in roads),
        out=road_mask,
        transform=transform,
        fill=0,
        all_touched=False,
        dtype=np.uint8,
    )
    n_road_cells = int(np.count_nonzero(road_mask))
    print(f"rasterised {len(roads)} road geometries -> {n_road_cells} road cells")
    del roads

    # ---------------- rasterise deforestation ------------------------------
    defor_mask = np.zeros((nrows, ncols), dtype=np.uint8)
    n_def_geoms = 0
    for g in projected_geometries(DEFOR):
        n_def_geoms += 1
        rasterio.features.rasterize(
            [(g, 1)],
            out=defor_mask,
            transform=transform,
            fill=0,
            all_touched=False,
            dtype=np.uint8,
            merge_alg=rasterio.enums.MergeAlg.replace,
        )
    print(f"rasterised {n_def_geoms} deforestation geometries -> "
          f"{int(np.count_nonzero(defor_mask))} deforested cells")

    # ---------------- buffer via Euclidean distance transform --------------
    pad = int(math.ceil(BUFFER_M / PIXEL_M)) + 2
    area_buffer = 0.0          # m^2 inside the 5.5 km road buffer
    area_both = 0.0            # m^2 deforested inside the 5.5 km road buffer
    dist_threshold = BUFFER_M / PIXEL_M      # in pixels

    for r0 in range(0, nrows, STRIP_ROWS):
        r1 = min(r0 + STRIP_ROWS, nrows)
        a0 = max(0, r0 - pad)
        a1 = min(nrows, r1 + pad)

        # distance of every cell to the nearest road cell (0 = road cell)
        dist_px = ndimage.distance_transform_edt(road_mask[a0:a1, :] == 0)
        in_buffer = dist_px[r0 - a0:r1 - a0, :] <= dist_threshold

        buf_counts = in_buffer.sum(axis=0, dtype=np.float64)      # per column
        both_counts = (in_buffer & (defor_mask[r0:r1, :] == 1)).sum(
            axis=0, dtype=np.float64
        )
        area_buffer += float(np.dot(buf_counts, col_weight)) * cell_area
        area_both += float(np.dot(both_counts, col_weight)) * cell_area

        del dist_px, in_buffer, buf_counts, both_counts

    pct = 100.0 * area_both / area_buffer
    print(f"buffer area (5.5 km around roads): {area_buffer / 1e6:,.2f} km^2")
    print(f"deforested area inside buffer:     {area_both / 1e6:,.2f} km^2")
    print(f"percentage_deforestation:          {pct:.6f} %")

    # ---------------- write result -----------------------------------------
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    with open(OUT_CSV, "w", encoding="utf-8", newline="") as fh:
        fh.write("percentage_deforestation\n")
        fh.write(f"{pct:.6f}\n")
    print(f"wrote {OUT_CSV}")
    return pct


def _flatten_points(coords):
    """Flatten nested coordinate lists into an (n, 2) array."""
    out = []
    stack = [coords]
    while stack:
        c = stack.pop()
        if isinstance(c[0][0], (int, float)):
            out.extend(c)
        else:
            stack.extend(c)
    return np.asarray(out, dtype=np.float64).reshape(-1, 2)


if __name__ == "__main__":
    main()
