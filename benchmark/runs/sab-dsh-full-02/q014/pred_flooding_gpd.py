#!/usr/bin/env python3
"""
Flooding impact analysis for the 2050 study area.

This standalone script:
  1. Reads the 2050 elevation raster and the study-area building footprints
     (using GeoPandas when available, with a dependency-light shapefile fallback).
  2. Converts the Dutch NAP elevation values to metres and identifies flood-prone
     land under a 0.0 m NAP design flood level.
  3. Samples elevation over each building footprint to estimate flood depth,
     assigns a depth-damage ratio, and estimates illustrative structural damage.
  4. Saves a publication-quality summary figure to:
         pred_results/flooding_analysis.png

Assumptions (also shown on the figure):
  * Elevation values are centimetres relative to NAP; they are converted to metres.
  * Design flood level is 0.0 m NAP (mean sea level).
  * Building ground elevation is the mean valid raster elevation within the footprint.
  * Structure-only depth-damage curve is piecewise linear (0% at 0 m to 90% at >=6 m).
  * Illustrative replacement cost is EUR 1,500 per m2 of building footprint.
These assumptions make the damage figures indicative, not a formal appraisal.
"""

from __future__ import annotations

import struct
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.collections import PolyCollection
from matplotlib.colors import ListedColormap, Normalize
from matplotlib.patches import Patch, Rectangle
from rasterio.features import rasterize
from rasterio.transform import rowcol
from rasterio.windows import Window, from_bounds

try:  # GeoPandas is preferred when the full geospatial stack is installed.
    import geopandas as gpd
    HAS_GEOPANDAS = True
except Exception:  # pragma: no cover - used in minimal environments
    gpd = None
    HAS_GEOPANDAS = False


# ---------------------------------------------------------------------------
# Analysis configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "Flooding"
RASTER_PATH = DATA_DIR / "Elevation_2050.tif"
BUILDINGS_PATH = DATA_DIR / "StudyAreaBuildings.shp"
OUTPUT_PATH = BASE_DIR / "pred_results" / "flooding_analysis.png"

DESIGN_FLOOD_LEVEL_M = 0.0       # 0 m NAP (mean sea level)
REPLACEMENT_COST_EUR_M2 = 1500.0  # illustrative structural replacement cost

# Piecewise-linear depth-damage curve for building structure (depth in m).
CURVE_DEPTH_M = np.array([0.0, 0.3, 0.6, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0])
CURVE_DAMAGE_RATIO = np.array([0.0, 0.08, 0.18, 0.30, 0.45, 0.56, 0.70, 0.80, 0.86, 0.90])

# Building / flood-depth classes
CLASS_ORDER = ["Not flooded", "Minor", "Moderate", "Severe", "Extreme"]
CLASS_LABELS = {
    "Not flooded": "Not flooded (>0 m)",
    "Minor": "Minor (0-0.5 m)",
    "Moderate": "Moderate (0.5-1.5 m)",
    "Severe": "Severe (1.5-3 m)",
    "Extreme": "Extreme (>3 m)",
}
CLASS_COLORS = {
    "Not flooded": "#D8DEE6",
    "Minor": "#FACC15",
    "Moderate": "#FB923C",
    "Severe": "#EF4444",
    "Extreme": "#8B2FC9",
}
UPLAND_COLOR = "#D8EDD1"
MAP_BACKGROUND = "#F4F3EE"


# ---------------------------------------------------------------------------
# Shapefile fallback reader (used when GeoPandas is unavailable)
# ---------------------------------------------------------------------------
def _signed_area(ring: np.ndarray) -> float:
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _point_in_ring(point, ring: np.ndarray) -> bool:
    px, py = point
    inside = False
    x1, y1 = ring[0]
    for x2, y2 in ring[1:]:
        if (y1 > py) != (y2 > py):
            x_cross = (x2 - x1) * (py - y1) / (y2 - y1) + x1
            if px < x_cross:
                inside = not inside
        x1, y1 = x2, y2
    return inside


def _read_dbf(path: Path):
    raw = path.read_bytes()
    n_records = struct.unpack("<I", raw[4:8])[0]
    header_len = struct.unpack("<H", raw[8:10])[0]
    record_len = struct.unpack("<H", raw[10:12])[0]
    fields = []
    pos = 32
    while raw[pos] != 0x0D:
        name = raw[pos:pos + 11].split(b"\x00")[0].decode("ascii", errors="ignore")
        field_type = chr(raw[pos + 11])
        length = raw[pos + 16]
        decimals = raw[pos + 17]
        fields.append((name, field_type, length, decimals))
        pos += 32

    records = []
    for i in range(n_records):
        rec = raw[header_len + i * record_len: header_len + (i + 1) * record_len]
        p = 1  # skip deletion flag
        row = {}
        for name, field_type, length, decimals in fields:
            value = rec[p:p + length].decode("latin1", errors="ignore").strip()
            p += length
            if field_type in ("F", "N", "D"):
                try:
                    row[name] = float(value) if value else np.nan
                except ValueError:
                    row[name] = np.nan
            else:
                row[name] = value
        records.append(row)
    return records


def _read_buildings_fallback(shp_path: Path, dbf_path: Path):
    """Read 2-D polygon geometries and areas without Shapely/GeoPandas."""
    records = _read_dbf(dbf_path) if dbf_path.exists() else []
    raw = shp_path.read_bytes()
    pos = 100
    geoms, ring_sets, areas = [], [], []

    for rec_idx in range(len(records) if records else 10**9):
        if pos + 8 > len(raw):
            break
        _, content_len_words = struct.unpack(">2i", raw[pos:pos + 8])
        rec = raw[pos + 8: pos + 8 + content_len_words * 2]
        pos += 8 + content_len_words * 2
        shape_type = struct.unpack("<i", rec[:4])[0]
        if shape_type == 0:  # null geometry
            geoms.append(None)
            ring_sets.append([])
            areas.append(float(records[rec_idx].get("Shape_Area", 0.0)))
            continue
        n_parts, n_points = struct.unpack("<2i", rec[36:44])
        parts = list(struct.unpack("<%di" % n_parts, rec[44:44 + 4 * n_parts]))
        pts_start = 44 + 4 * n_parts
        points = np.frombuffer(
            rec[pts_start:pts_start + 16 * n_points], dtype="<f8"
        ).reshape(-1, 2)

        rings = []
        for k, start in enumerate(parts):
            end = parts[k + 1] if k + 1 < n_parts else n_points
            rings.append(points[start:end])

        outer_rings = [r for r in rings if _signed_area(r) < 0]
        hole_rings = [r for r in rings if _signed_area(r) >= 0]
        if not outer_rings:  # orientation not as expected: treat all as outers
            outer_rings, hole_rings = rings, []

        polygons = [[outer] for outer in outer_rings]
        for hole in hole_rings:
            hc = hole.mean(axis=0)
            assigned = False
            for poly in polygons:
                outer = poly[0]
                if (outer[:, 0].min() <= hc[0] <= outer[:, 0].max() and
                        outer[:, 1].min() <= hc[1] <= outer[:, 1].max() and
                        _point_in_ring(hc, outer)):
                    poly.append(hole)
                    assigned = True
                    break
            if not assigned:
                polygons.append([hole])  # defensive fallback

        if len(polygons) == 1:
            geom = {
                "type": "Polygon",
                "coordinates": [r.tolist() for r in polygons[0]],
            }
        else:
            geom = {
                "type": "MultiPolygon",
                "coordinates": [[r.tolist() for r in poly] for poly in polygons],
            }
        geoms.append(geom)
        ring_sets.append([np.asarray(poly[0]) for poly in polygons])

        area = np.nan
        if records:
            area = float(records[rec_idx].get("Shape_Area", np.nan))
        if not np.isfinite(area) or area <= 0:
            area = 0.0
            for poly in polygons:
                poly_area = abs(_signed_area(poly[0]))
                for hole in poly[1:]:
                    poly_area -= abs(_signed_area(hole))
                area += max(poly_area, 0.0)
        areas.append(area)

    return geoms, ring_sets, np.asarray(areas, dtype=float)


def _strip_z(obj):
    """Recursively remove Z coordinates so geometries are reliably 2-D."""
    if isinstance(obj, dict):
        out = dict(obj)
        if "coordinates" in out:
            def clean(c):
                if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
                    return [float(c[0]), float(c[1])]
                return [clean(v) for v in c]
            out["coordinates"] = clean(out["coordinates"])
        if "geometries" in out:
            out["geometries"] = [_strip_z(g) for g in out["geometries"]]
        return out
    return obj


def _outer_rings_from_geojson(geom):
    gtype = geom.get("type")
    if gtype == "Polygon":
        return [np.asarray(geom["coordinates"][0], dtype=float)]
    if gtype == "MultiPolygon":
        return [np.asarray(poly[0], dtype=float) for poly in geom["coordinates"]]
    return []


def load_buildings(shp_path: Path, dbf_path: Path, target_crs):
    """Load polygonal buildings as GeoJSON-like dicts, outer rings and areas."""
    if HAS_GEOPANDAS:
        gdf = gpd.read_file(shp_path)
        if gdf.crs is not None and target_crs is not None:
            try:
                if gdf.crs.to_wkt() != target_crs:
                    gdf = gdf.to_crs(target_crs)
            except Exception:
                pass
        geoms, ring_sets, areas = [], [], []
        has_shape_area = "Shape_Area" in gdf.columns
        for _, row in gdf.iterrows():
            geom = row.geometry
            if geom is None or geom.is_empty:
                geoms.append(None)
                ring_sets.append([])
                areas.append(0.0)
                continue
            gj = _strip_z(geom.__geo_interface__)
            if gj.get("type") not in ("Polygon", "MultiPolygon"):
                geoms.append(None)
                ring_sets.append([])
                areas.append(0.0)
                continue
            geoms.append(gj)
            ring_sets.append(_outer_rings_from_geojson(gj))
            area = row["Shape_Area"] if has_shape_area else geom.area
            if area is None or not np.isfinite(area) or area <= 0:
                area = geom.area
            areas.append(float(area))
        print(f"Loaded {len(geoms):,} buildings with GeoPandas.")
        return geoms, ring_sets, np.asarray(areas, dtype=float)

    print("GeoPandas not available; using built-in shapefile reader.")
    return _read_buildings_fallback(shp_path, dbf_path)


# ---------------------------------------------------------------------------
# Elevation sampling helpers
# ---------------------------------------------------------------------------
def _ring_centroid(rings):
    total_area = 0.0
    cx = cy = 0.0
    for ring in rings:
        x, y = ring[:, 0], ring[:, 1]
        cross = x * np.roll(y, -1) - np.roll(x, -1) * y
        a = cross.sum() / 2.0
        if abs(a) < 1e-9:
            continue
        rx = np.sum((x + np.roll(x, -1)) * cross) / (6.0 * a)
        ry = np.sum((y + np.roll(y, -1)) * cross) / (6.0 * a)
        w = abs(a)
        cx += rx * w
        cy += ry * w
        total_area += w
    if total_area == 0.0:
        pts = np.vstack(rings)
        return float(pts[:, 0].mean()), float(pts[:, 1].mean())
    return float(cx / total_area), float(cy / total_area)


def _nearest_valid_value(arr, valid, row, col, max_radius=30):
    h, w = arr.shape
    for radius in range(0, max_radius + 1):
        r0, r1 = max(0, row - radius), min(h, row + radius + 1)
        c0, c1 = max(0, col - radius), min(w, col + radius + 1)
        sub_valid = valid[r0:r1, c0:c1]
        if not sub_valid.any():
            continue
        rr, cc = np.where(sub_valid)
        d2 = (rr + r0 - row) ** 2 + (cc + c0 - col) ** 2
        k = int(np.argmin(d2))
        return float(arr[rr[k] + r0, cc[k] + c0])
    raise RuntimeError("No valid elevation cell found near building.")


def sample_building_elevations(raster_arr, valid, transform, geoms, ring_sets, unit_scale):
    """Mean valid elevation (in metres) sampled over each building footprint."""
    height, width = raster_arr.shape
    z_buildings = np.zeros(len(geoms), dtype=float)

    for i, (geom, rings) in enumerate(zip(geoms, ring_sets)):
        if geom is None or not rings:
            z_buildings[i] = np.nan
            continue
        pts = np.vstack(rings)
        minx, miny = pts[:, 0].min(), pts[:, 1].min()
        maxx, maxy = pts[:, 0].max(), pts[:, 1].max()
        win = from_bounds(minx, miny, maxx, maxy, transform)
        r0 = max(0, int(np.floor(win.row_off)))
        c0 = max(0, int(np.floor(win.col_off)))
        r1 = min(height, max(r0 + 1, int(np.ceil(win.row_off + win.height))))
        c1 = min(width, max(c0 + 1, int(np.ceil(win.col_off + win.width))))
        local = raster_arr[r0:r1, c0:c1]
        local_valid = valid[r0:r1, c0:c1]
        local_transform = rasterio.windows.transform(
            Window(c0, r0, c1 - c0, r1 - r0), transform
        )

        vals = np.array([], dtype=float)
        for all_touched in (False, True):
            mask = rasterize(
                [(geom, 1)],
                out_shape=local.shape,
                transform=local_transform,
                fill=0,
                all_touched=all_touched,
                dtype="uint8",
            ).astype(bool)
            vals = local[mask & local_valid]
            if vals.size:
                break

        if vals.size:
            z_buildings[i] = float(np.mean(vals)) * unit_scale
        else:
            cx, cy = _ring_centroid(rings)
            rr, cc = rowcol(transform, [cx], [cy])
            rr, cc = int(rr[0]), int(cc[0])
            if 0 <= rr < height and 0 <= cc < width and valid[rr, cc]:
                z_buildings[i] = float(raster_arr[rr, cc]) * unit_scale
            elif 0 <= rr < height and 0 <= cc < width:
                z_buildings[i] = _nearest_valid_value(
                    raster_arr, valid, rr, cc
                ) * unit_scale
            else:
                z_buildings[i] = np.nan

    return z_buildings


# ---------------------------------------------------------------------------
# Classification and damage model
# ---------------------------------------------------------------------------
def classify_buildings(depths):
    classes = np.empty(len(depths), dtype=object)
    classes[:] = "Not flooded"
    classes[(depths > 0.0) & (depths <= 0.5)] = "Minor"
    classes[(depths > 0.5) & (depths <= 1.5)] = "Moderate"
    classes[(depths > 1.5) & (depths <= 3.0)] = "Severe"
    classes[depths > 3.0] = "Extreme"
    return classes


def depth_damage_ratio(depths):
    return np.interp(
        np.clip(depths, 0.0, None),
        CURVE_DEPTH_M,
        CURVE_DAMAGE_RATIO,
        left=0.0,
        right=CURVE_DAMAGE_RATIO[-1],
    )


# ---------------------------------------------------------------------------
# Figure helpers
# ---------------------------------------------------------------------------
def add_scale_bar(ax, x0, y0, total_m=1000.0, segment_m=500.0, height_m=52.0):
    n_seg = int(round(total_m / segment_m))
    for k in range(n_seg):
        face = "#111827" if k % 2 == 0 else "white"
        ax.add_patch(Rectangle(
            (x0 + k * segment_m, y0), segment_m, height_m,
            facecolor=face, edgecolor="#111827", linewidth=0.6, zorder=12
        ))
    ax.add_patch(Rectangle(
        (x0, y0), total_m, height_m,
        facecolor="none", edgecolor="#111827", linewidth=0.7, zorder=13
    ))
    for frac, label in [(0.0, "0"), (0.5, "0.5"), (1.0, "1 km")]:
        ax.text(
            x0 + frac * total_m, y0 + height_m + 26,
            label, ha="center" if frac < 1 else "left", va="bottom",
            fontsize=7.6, color="#111827", zorder=14,
            bbox=dict(boxstyle="round,pad=0.12", fc="white", ec="none", alpha=0.72),
        )


def add_north_arrow(ax, x, y, size):
    ax.annotate(
        "",
        xy=(x, y + size),
        xytext=(x, y),
        arrowprops=dict(facecolor="#111827", edgecolor="#111827",
                        width=2.6, headwidth=9.5, headlength=12),
        zorder=15,
    )
    ax.text(
        x, y + size * 1.16, "N", ha="center", va="bottom",
        fontsize=10.5, fontweight="bold", color="#111827", zorder=15,
        bbox=dict(boxstyle="round,pad=0.10", fc="white", ec="none", alpha=0.75),
    )


def style_cartesian(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#CBD5E1")
    ax.spines["bottom"].set_color("#CBD5E1")
    ax.tick_params(colors="#334155", labelsize=8.5)
    ax.grid(axis="x", color="#CBD5E1", alpha=0.45, linewidth=0.6)
    ax.set_axisbelow(True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    if not RASTER_PATH.exists():
        raise FileNotFoundError(f"Elevation raster not found: {RASTER_PATH}")
    if not BUILDINGS_PATH.exists():
        raise FileNotFoundError(f"Building shapefile not found: {BUILDINGS_PATH}")

    # ---- Read raster -----------------------------------------------------
    with rasterio.open(RASTER_PATH) as src:
        elev_raw = src.read(1).astype(float)
        transform = src.transform
        bounds = src.bounds
        raster_crs_wkt = src.crs.to_wkt() if src.crs is not None else None
        width, height = src.width, src.height
        nodata = src.nodata
        res_x, res_y = src.res

    valid = np.isfinite(elev_raw) & (elev_raw != 0.0)
    if nodata is not None and np.isfinite(nodata):
        valid &= elev_raw != nodata

    # Dutch NAP DEM values are supplied in centimetres. Detect scale robustly so
    # the script also works if a metre-based raster is substituted.
    nonzero = elev_raw[valid & np.isfinite(elev_raw)]
    median_abs = float(np.median(np.abs(nonzero))) if nonzero.size else 1.0
    unit_scale = 0.01 if median_abs > 50.0 else 1.0
    elevations_m = np.where(valid, elev_raw * unit_scale, np.nan)

    study_area_km2 = valid.sum() * abs(res_x * res_y) / 1e6
    upland_mask = valid & (elevations_m > DESIGN_FLOOD_LEVEL_M)
    flood_mask = valid & (elevations_m <= DESIGN_FLOOD_LEVEL_M)
    flood_depth = np.where(
        flood_mask,
        np.maximum(DESIGN_FLOOD_LEVEL_M - elevations_m, 0.0),
        np.nan,
    )

    # ---- Load and sample buildings --------------------------------------
    geoms, ring_sets, areas = load_buildings(
        BUILDINGS_PATH, BUILDINGS_PATH.with_suffix(".dbf"), raster_crs_wkt
    )
    z_buildings = sample_building_elevations(
        elev_raw, valid, transform, geoms, ring_sets, unit_scale
    )
    valid_bldg = np.isfinite(z_buildings) & np.isfinite(areas) & (areas > 0)
    z_buildings = z_buildings[valid_bldg]
    areas = areas[valid_bldg]
    geoms = [g for g, keep in zip(geoms, valid_bldg) if keep]
    ring_sets = [r for r, keep in zip(ring_sets, valid_bldg) if keep]

    depths = np.maximum(DESIGN_FLOOD_LEVEL_M - z_buildings, 0.0)
    classes = classify_buildings(depths)
    damage_ratio = depth_damage_ratio(depths)
    damage_eur = areas * REPLACEMENT_COST_EUR_M2 * damage_ratio
    exposure_eur = areas * REPLACEMENT_COST_EUR_M2

    n_buildings = len(areas)
    n_flooded = int((depths > 0).sum())
    flooded_area_m2 = float(areas[depths > 0].sum())
    total_damage_eur = float(damage_eur.sum())
    total_exposure_eur = float(exposure_eur.sum())

    # Area by flood-depth class
    depth_class_masks = {
        "Not flooded": upland_mask,
        "Minor": flood_mask & (flood_depth > 0.0) & (flood_depth <= 0.5),
        "Moderate": flood_mask & (flood_depth > 0.5) & (flood_depth <= 1.5),
        "Severe": flood_mask & (flood_depth > 1.5) & (flood_depth <= 3.0),
        "Extreme": flood_mask & (flood_depth > 3.0),
    }
    pixel_area_km2 = abs(res_x * res_y) / 1e6
    area_km2 = {k: float(m.sum() * pixel_area_km2) for k, m in depth_class_masks.items()}
    flood_area_km2 = float(flood_mask.sum() * pixel_area_km2)
    flood_area_pct = 100.0 * flood_area_km2 / study_area_km2

    # ---- Print summary ---------------------------------------------------
    print(f"Elevation unit scale applied: {unit_scale:g} (raw -> m)")
    print(f"Study area: {study_area_km2:.2f} km2")
    print(f"Flood-prone area (elevation <= {DESIGN_FLOOD_LEVEL_M:g} m): "
          f"{flood_area_km2:.2f} km2 ({flood_area_pct:.1f}%)")
    for key in CLASS_ORDER:
        print(f"  Area {key:11s}: {area_km2[key]:6.2f} km2 "
              f"({100 * area_km2[key] / study_area_km2:5.1f}%)")
    print(f"Buildings: {n_buildings:,}; flooded: {n_flooded:,} "
          f"({100 * n_flooded / n_buildings:.1f}%)")
    print(f"Building footprint in flood-prone zone: {flooded_area_m2 / 1e4:.1f} ha")
    print(f"Total replacement exposure: EUR {total_exposure_eur / 1e9:.2f} billion")
    print(f"Estimated structural damage: EUR {total_damage_eur / 1e9:.2f} billion")
    for key in CLASS_ORDER:
        m = classes == key
        print(f"  Buildings {key:11s}: n={int(m.sum()):4d}, "
              f"damage=EUR {damage_eur[m].sum() / 1e6:8.1f} M")

    # ---- Build figure ----------------------------------------------------
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "axes.titlesize": 12,
        "axes.labelsize": 9.5,
    })
    fig = plt.figure(figsize=(16.5, 10.2), dpi=200, facecolor="white")
    gs = fig.add_gridspec(
        2, 2,
        width_ratios=[2.22, 1.0],
        height_ratios=[1.0, 1.0],
        left=0.035, right=0.985, top=0.885, bottom=0.145,
        wspace=0.20, hspace=0.38,
    )
    ax_map = fig.add_subplot(gs[:, 0])
    ax_area = fig.add_subplot(gs[0, 1])
    ax_dmg = fig.add_subplot(gs[1, 1])

    # ---- Panel A: map ----------------------------------------------------
    left, right = bounds.left, bounds.right
    bottom, top = bounds.bottom, bounds.top
    extent = [left, right, bottom, top]

    ax_map.set_facecolor(MAP_BACKGROUND)

    # Raster flood depth on a deep-blue sequential scale.
    base_cmap = plt.get_cmap("Blues")
    depth_cmap = ListedColormap(base_cmap(np.linspace(0.16, 0.96, 256)))
    depth_masked = np.ma.masked_where(~flood_mask, flood_depth)
    vmax_depth = max(6.0, float(np.nanpercentile(flood_depth[flood_mask], 99.5)))
    depth_im = ax_map.imshow(
        depth_masked,
        extent=extent,
        origin="upper",
        cmap=depth_cmap,
        norm=Normalize(vmin=0.0, vmax=vmax_depth),
        interpolation="bilinear",
        zorder=1,
    )

    # Safe upland areas above the 0 m NAP design flood level.
    upland_array = np.ma.masked_where(~upland_mask, np.ones_like(elevations_m))
    ax_map.imshow(
        upland_array,
        extent=extent,
        origin="upper",
        cmap=ListedColormap([UPLAND_COLOR]),
        interpolation="nearest",
        zorder=1.5,
    )

    # 0 m boundary contour
    z_plot = elevations_m[::-1, :]  # bottom-to-top for contour
    xs = left + (np.arange(width) + 0.5) * res_x
    ys = bottom + (np.arange(height) + 0.5) * abs(res_y)
    ax_map.contour(
        xs, ys, z_plot,
        levels=[DESIGN_FLOOD_LEVEL_M],
        colors=["#14532D"],
        linewidths=0.85,
        alpha=0.9,
        zorder=2.5,
    )

    # Buildings
    poly_verts, poly_colors = [], []
    for cls, rings in zip(classes, ring_sets):
        for ring in rings:
            if ring.shape[0] >= 3:
                poly_verts.append(ring)
                poly_colors.append(CLASS_COLORS[cls])
    collection = PolyCollection(
        poly_verts,
        facecolors=poly_colors,
        edgecolors="#111827",
        linewidths=0.16,
        zorder=5,
        antialiased=True,
    )
    ax_map.add_collection(collection)

    ax_map.set_xlim(left, right)
    ax_map.set_ylim(bottom, top)
    ax_map.set_aspect("equal", adjustable="box")
    ax_map.set_xticks([])
    ax_map.set_yticks([])
    for spine in ax_map.spines.values():
        spine.set_color("#94A3B8")
        spine.set_linewidth(0.7)

    ax_map.set_title(
        "A. Flood depth and building exposure (2050)",
        loc="left", fontsize=13.5, fontweight="bold",
        color="#0F172A", pad=10,
    )

    # Map annotations: scale bar, north arrow, building legend
    map_w = right - left
    map_h = top - bottom
    add_scale_bar(ax_map, left + 0.045 * map_w, bottom + 0.045 * map_h)
    add_north_arrow(
        ax_map,
        right - 0.055 * map_w,
        top - 0.155 * map_h,
        0.055 * map_h,
    )

    building_counts = {k: int((classes == k).sum()) for k in CLASS_ORDER}
    legend_handles = [
        Patch(facecolor=CLASS_COLORS[k], edgecolor="#111827", linewidth=0.5,
              label=f"{CLASS_LABELS[k]}  (n={building_counts[k]:,})")
        for k in CLASS_ORDER
    ]
    legend_handles.append(
        Patch(facecolor=UPLAND_COLOR, edgecolor="#14532D", linewidth=0.5,
              label="Upland above 0 m NAP")
    )
    legend = ax_map.legend(
        handles=legend_handles,
        loc="lower right",
        frameon=True,
        framealpha=0.93,
        facecolor="white",
        edgecolor="#CBD5E1",
        fontsize=8.0,
        title="Building flood depth",
        title_fontsize=8.8,
        borderpad=0.65,
        labelspacing=0.42,
        handlelength=1.2,
        handleheight=0.85,
    )
    legend.get_title().set_fontweight("bold")
    legend.set_zorder(20)

    # Horizontal colorbar beneath the map
    cax = fig.add_axes([0.105, 0.083, 0.40, 0.011])
    cb = fig.colorbar(depth_im, cax=cax, orientation="horizontal")
    cb.set_label(
        f"Simulated flood depth below {DESIGN_FLOOD_LEVEL_M:g} m NAP (m)",
        fontsize=8.8, labelpad=4, color="#1F2937",
    )
    cb.ax.tick_params(labelsize=7.8, colors="#334155", length=2.5)
    cb.outline.set_edgecolor("#94A3B8")
    cb.outline.set_linewidth(0.5)
    cb.set_ticks([0, 1, 2, 3, 4, 5, 6] if vmax_depth <= 7 else [0, 2, 4, 6, 8])

    # ---- Panel B: flood-prone area by depth class ------------------------
    style_cartesian(ax_area)
    area_keys = ["Not flooded", "Minor", "Moderate", "Severe", "Extreme"]
    area_labels = {
        "Not flooded": "Upland / not flooded",
        "Minor": "Minor (0-0.5 m)",
        "Moderate": "Moderate (0.5-1.5 m)",
        "Severe": "Severe (1.5-3 m)",
        "Extreme": "Extreme (>3 m)",
    }
    area_colors = [
        UPLAND_COLOR if k == "Not flooded" else CLASS_COLORS[k] for k in area_keys
    ]
    area_vals = [area_km2[k] for k in area_keys]
    y_pos = np.arange(len(area_keys))
    ax_area.barh(
        y_pos, area_vals, color=area_colors,
        edgecolor="#334155", linewidth=0.55, height=0.68, zorder=3,
    )
    ax_area.set_yticks(y_pos)
    ax_area.set_yticklabels([area_labels[k] for k in area_keys], fontsize=8.8)
    ax_area.invert_yaxis()
    xmax_area = max(area_vals) * 1.38
    ax_area.set_xlim(0, xmax_area)
    for y, val in zip(y_pos, area_vals):
        pct = 100.0 * val / study_area_km2
        ax_area.text(
            val + xmax_area * 0.018, y,
            f"{val:.2f} km²  ({pct:.1f}%)",
            va="center", ha="left", fontsize=8.2, color="#1F2937",
        )
    ax_area.set_xlabel("Area (km²)", color="#1F2937")
    ax_area.set_title(
        "B. Flood-prone area by depth class",
        loc="left", fontsize=12.8, fontweight="bold", color="#0F172A", pad=10,
    )
    ax_area.text(
        0.985, 0.955,
        f"{flood_area_pct:.1f}% flood-prone\n({flood_area_km2:.2f} km² of {study_area_km2:.2f} km²)",
        transform=ax_area.transAxes, ha="right", va="top",
        fontsize=8.2, color="#1D4ED8", fontweight="bold",
        linespacing=1.35,
    )

    # ---- Panel C: building damage by class ------------------------------
    style_cartesian(ax_dmg)
    dmg_keys = ["Minor", "Moderate", "Severe", "Extreme"]
    dmg_vals_m = [damage_eur[classes == k].sum() / 1e6 for k in dmg_keys]
    counts = [int((classes == k).sum()) for k in dmg_keys]
    y_pos2 = np.arange(len(dmg_keys))
    ax_dmg.barh(
        y_pos2, dmg_vals_m,
        color=[CLASS_COLORS[k] for k in dmg_keys],
        edgecolor="#334155", linewidth=0.55, height=0.66, zorder=3,
    )
    ax_dmg.set_yticks(y_pos2)
    ax_dmg.set_yticklabels(
        [CLASS_LABELS[k].replace("0.5-1.5", "0.5-1.5") for k in dmg_keys],
        fontsize=8.8,
    )
    ax_dmg.invert_yaxis()
    xmax_dmg = max(dmg_vals_m) * 1.48
    ax_dmg.set_xlim(0, xmax_dmg)
    for y, val, n in zip(y_pos2, dmg_vals_m, counts):
        label = f"€{val:,.0f}M" if val >= 10 else f"€{val:,.1f}M"
        ax_dmg.text(
            val + xmax_dmg * 0.018, y,
            f"{label}  (n={n:,})",
            va="center", ha="left", fontsize=8.2, color="#1F2937",
        )
    ax_dmg.set_xlabel("Estimated structural damage (€ million)", color="#1F2937")
    ax_dmg.set_title(
        "C. Potential building damage by class",
        loc="left", fontsize=12.8, fontweight="bold", color="#0F172A", pad=10,
    )

    summary_text = (
        f"Buildings exposed: {n_flooded:,} / {n_buildings:,} "
        f"({100 * n_flooded / n_buildings:.1f}%)\n"
        f"Replacement exposure: €{total_exposure_eur / 1e9:.2f}B\n"
        f"Estimated damage: €{total_damage_eur / 1e9:.2f}B "
        f"({100 * total_damage_eur / total_exposure_eur:.0f}% of exposure)"
    )
    ax_dmg.text(
        0.985, 0.965, summary_text,
        transform=ax_dmg.transAxes, ha="right", va="top",
        fontsize=8.2, color="#0F172A", linespacing=1.45,
        bbox=dict(boxstyle="round,pad=0.55", facecolor="#F8FAFC",
                  edgecolor="#CBD5E1", linewidth=0.7, alpha=0.97),
    )

    # ---- Titles and assumptions footnote ---------------------------------
    fig.suptitle(
        "Land Subsidence and 2050 Flood Risk",
        x=0.035, y=0.972, ha="left", va="top",
        fontsize=21, fontweight="bold", color="#0F172A",
    )
    subtitle = (
        f"Future elevation assessed against a {DESIGN_FLOOD_LEVEL_M:.1f} m NAP design flood level"
        f"   |   Study area {study_area_km2:.2f} km²"
        f"   |   Flood-prone {flood_area_km2:.2f} km² ({flood_area_pct:.1f}%)"
        f"   |   {n_flooded:,} buildings exposed"
        f"   |   €{total_damage_eur / 1e9:.2f}B illustrative damage"
    )
    fig.text(
        0.035, 0.936, subtitle, ha="left", va="top",
        fontsize=10.2, color="#334155",
    )
    footnote = (
        "Data: Elevation_2050.tif and StudyAreaBuildings.shp (EPSG:28992 / RD New). "
        f"Elevation converted from cm to m (scale {unit_scale:g}). "
        "Flood depth = max(0, design flood level − building footprint mean ground elevation).\n"
        "Damage uses a structure-only piecewise-linear depth-damage curve (0% at 0 m, 90% at ≥6 m) "
        f"and an illustrative replacement cost of €{REPLACEMENT_COST_EUR_M2:,.0f}/m² footprint. "
        "Values are planning-level estimates, not a formal risk or valuation assessment."
    )
    fig.text(
        0.035, 0.010, footnote, ha="left", va="bottom",
        fontsize=7.2, color="#475569", linespacing=1.4,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=200, facecolor="white", bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    print(f"Saved figure: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
