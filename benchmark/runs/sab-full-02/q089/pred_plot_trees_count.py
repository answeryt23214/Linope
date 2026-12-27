#!/usr/bin/env python3
"""
San Francisco street trees - "Species" NULL percentage analysed per region and
visualised as a quadtree map.

Datasets
--------
benchmark/datasets/sfo_trees_count/street_trees_sample.geojson  -> tree points
benchmark/datasets/sfo_trees_count/sfo_boroughs.geojson         -> admin region(s)

Output
------
pred_results/trees_count_vis.png

The program is standalone: it only needs numpy + matplotlib (+ the stdlib).
The GeoJSON geometry is handled with a small built-in ray-casting
point-in-polygon implementation, so geopandas / shapely are not required.

Method
------
1. Load the tree points and the administrative region polygon(s).
2. Per administrative region: total trees, trees with a NULL `Species` value and
   the resulting NULL percentage (point-in-polygon, holes respected).
3. Build an adaptive quadtree over the region bounding box: a cell is split as
   long as it holds more than MAX_POINTS trees (and depth < MAX_DEPTH); cells
   that intersect the region are always refined down to MIN_REGION_DEPTH so the
   tessellation reads as a proper map. Cells outside the region are discarded.
4. Visualise the leaf cells: (a) tree count per cell, (b) `Species` NULL
   percentage per cell, with the administrative region outline on top.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.cm import ScalarMappable  # noqa: E402
from matplotlib.collections import LineCollection, PolyCollection  # noqa: E402
from matplotlib.colors import LogNorm, Normalize  # noqa: E402

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "sfo_trees_count"
TREES_PATH = DATA_DIR / "street_trees_sample.geojson"
REGIONS_PATH = DATA_DIR / "sfo_boroughs.geojson"
OUT_PATH = BASE_DIR / "pred_results" / "trees_count_vis.png"

SPECIES_FIELD = "Species"      # attribute whose NULL percentage is analysed

MAX_DEPTH = 6                  # deepest allowed subdivision
MAX_POINTS = 60                # split a cell holding more trees than this
MIN_REGION_DEPTH = 3           # region-intersecting cells are refined to this
MASK_RES = 448                 # raster resolution used for region/cell tests


# --------------------------------------------------------------------------- #
# GeoJSON helpers
# --------------------------------------------------------------------------- #
def _load_geojson(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _polygon_parts(geometry: dict) -> list:
    """List of polygons (each a list of rings, outer ring first)."""
    if not geometry:
        return []
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if gtype == "Polygon":
        return [coords]
    if gtype == "MultiPolygon":
        return list(coords)
    if gtype == "GeometryCollection":
        parts = []
        for sub in geometry.get("geometries", []):
            parts.extend(_polygon_parts(sub))
        return parts
    return []


def ring_mask(x: np.ndarray, y: np.ndarray, ring) -> np.ndarray:
    """Vectorised ray casting: which points (x, y) fall inside this ring?"""
    ring = np.asarray(ring, dtype=float)
    if ring.shape[0] and not np.allclose(ring[0], ring[-1]):
        ring = np.vstack([ring, ring[0]])
    x1, y1 = ring[:-1, 0], ring[:-1, 1]
    x2, y2 = ring[1:, 0], ring[1:, 1]

    inside = np.zeros(np.shape(x), dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        for i in range(x1.size):
            crosses = (y1[i] > y) != (y2[i] > y)
            x_cross = x1[i] + (y - y1[i]) * (x2[i] - x1[i]) / (y2[i] - y1[i])
            inside ^= crosses & (x < x_cross)
    return inside


def region_mask(x: np.ndarray, y: np.ndarray, parts: list) -> np.ndarray:
    """Points inside the region: outer ring minus its holes, union over parts."""
    mask = np.zeros(np.shape(x), dtype=bool)
    for rings in parts:
        if not rings:
            continue
        part = ring_mask(x, y, rings[0])
        for hole in rings[1:]:
            part &= ~ring_mask(x, y, hole)
        mask |= part
    return mask


def region_boundary_segments(parts: list) -> list:
    """All ring boundaries as line segments (for plotting the outline)."""
    segments = []
    for rings in parts:
        for ring in rings:
            arr = np.asarray(ring, dtype=float)
            if arr.shape[0] >= 2:
                segments.append(arr[:, :2])
    return segments


def _ring_bbox(parts: list):
    xs, ys = [], []
    for rings in parts:
        for ring in rings:
            arr = np.asarray(ring, dtype=float)
            if arr.size:
                xs.append(arr[:, 0])
                ys.append(arr[:, 1])
    if not xs:
        return None
    xs = np.concatenate(xs)
    ys = np.concatenate(ys)
    return float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())


def load_regions(path: Path) -> list:
    """Administrative regions from the GeoJSON, with a usable display name."""
    data = _load_geojson(path)
    features = data.get("features", [])
    regions = []
    for i, feature in enumerate(features):
        props = feature.get("properties") or {}
        name = None
        for key in ("name", "NAME", "Name", "region", "district", "neighborhood",
                    "borough", "BOROUGH"):
            if props.get(key):
                name = str(props[key])
                break
        if not name:
            name = ("San Francisco (region_1)" if len(features) == 1
                    else f"region_{i + 1}")
        parts = _polygon_parts(feature.get("geometry") or {})
        if not parts:
            continue
        regions.append({"name": name, "parts": parts, "properties": props,
                        "bbox": _ring_bbox(parts)})
    return regions


def load_tree_points(path: Path):
    """Load the tree layer -> (xy [n, 2] float array, 'Species is NULL' flags)."""
    data = _load_geojson(path)
    xy, is_null = [], []
    for feature in data.get("features", []):
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates")
        if geom.get("type") != "Point" or not coords or len(coords) < 2:
            continue
        props = feature.get("properties") or {}
        value = props.get(SPECIES_FIELD, None)
        if isinstance(value, str) and value.strip() == "":
            value = None
        xy.append((float(coords[0]), float(coords[1])))
        is_null.append(value is None)
    return np.asarray(xy, dtype=float), np.asarray(is_null, dtype=bool)


# --------------------------------------------------------------------------- #
# Region raster mask (fast "does this quadtree cell touch the region?" test)
# --------------------------------------------------------------------------- #
class RegionRaster:
    def __init__(self, parts: list, bbox, res: int = MASK_RES):
        self.bbox = bbox
        self.res = res
        xmin, ymin, xmax, ymax = bbox
        xs = np.linspace(xmin, xmax, res)
        ys = np.linspace(ymin, ymax, res)
        gx, gy = np.meshgrid(xs, ys)                     # shape (res_y, res_x)
        self.mask = region_mask(gx.ravel(), gy.ravel(), parts).reshape(res, res)
        self.dx = (xmax - xmin) / (res - 1)
        self.dy = (ymax - ymin) / (res - 1)

    def cell_hits(self, x0: float, y0: float, x1: float, y1: float) -> bool:
        xmin, ymin, _, _ = self.bbox
        ix0 = int(np.floor((x0 - xmin) / self.dx))
        ix1 = int(np.ceil((x1 - xmin) / self.dx)) + 1
        iy0 = int(np.floor((y0 - ymin) / self.dy))
        iy1 = int(np.ceil((y1 - ymin) / self.dy)) + 1
        ix0, ix1 = max(ix0, 0), min(ix1, self.res)
        iy0, iy1 = max(iy0, 0), min(iy1, self.res)
        if ix1 <= ix0 or iy1 <= iy0:                     # cell smaller than a pixel
            ix = int(np.clip((x0 + x1) / 2 - xmin) / self.dx, 0, self.res - 1)
            iy = int(np.clip((y0 + y1) / 2 - ymin) / self.dy, 0, self.res - 1)
            return bool(self.mask[iy, ix])
        return bool(self.mask[iy0:iy1, ix0:ix1].any())


# --------------------------------------------------------------------------- #
# Quadtree
# --------------------------------------------------------------------------- #
def build_quadtree(xy: np.ndarray, is_null: np.ndarray, bbox,
                   raster: RegionRaster | None = None,
                   max_depth: int = MAX_DEPTH, max_points: int = MAX_POINTS,
                   min_region_depth: int = MIN_REGION_DEPTH) -> list:
    """Adaptive quadtree over `bbox`; returns the leaf cells that matter."""
    xmin, ymin, xmax, ymax = bbox
    leaves = []
    stack = [(np.arange(xy.shape[0]), xmin, ymin, xmax, ymax, 0)]

    while stack:
        idx, x0, y0, x1, y1, depth = stack.pop()
        n = int(idx.size)

        hits = True if raster is None else raster.cell_hits(x0, y0, x1, y1)
        if not hits and n == 0:                 # outside the region, no trees
            continue

        split = depth < max_depth and (
            n > max_points or (hits and depth < min_region_depth)
        )
        if split:
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            quad_of = np.zeros(n, dtype=int)
            if n:
                xs, ys = xy[idx, 0], xy[idx, 1]
                quad_of = (xs >= mx).astype(int) * 2 + (ys >= my).astype(int)
            quads = ((x0, y0, mx, my), (x0, my, mx, y1),
                     (mx, y0, x1, my), (mx, my, x1, y1))
            for q in range(4):
                sub = idx[quad_of == q]
                qx0, qy0, qx1, qy1 = quads[q]
                stack.append((sub, qx0, qy0, qx1, qy1, depth + 1))
            continue

        nulls = int(is_null[idx].sum()) if n else 0
        leaves.append({
            "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1),
            "depth": depth,
            "count": n,
            "nulls": nulls,
            "null_pct": (100.0 * nulls / n) if n else float("nan"),
            "in_region": bool(hits),
        })
    return leaves


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    xy, is_null = load_tree_points(TREES_PATH)
    regions = load_regions(REGIONS_PATH)
    if xy.size == 0:
        raise SystemExit("No tree points found in the dataset.")

    total_n, total_null = int(xy.shape[0]), int(is_null.sum())
    city_pct = 100.0 * total_null / total_n

    # ---------------- 1. NULL percentage per administrative region ----------- #
    print("=" * 80)
    print(f"'{SPECIES_FIELD}' NULL percentage per administrative region")
    print("=" * 80)
    print(f"tree points             : {total_n}")
    print(f"administrative regions  : {len(regions)}")
    print(f"'{SPECIES_FIELD}' NULL        : {total_null} ({city_pct:.2f}%)")
    print("-" * 80)
    print(f"{'region':<28}{'trees':>10}{'NULL':>10}{'NULL %':>10}")
    print("-" * 80)

    region_rows, union_mask = [], np.zeros(total_n, dtype=bool)
    for reg in regions:
        mask = region_mask(xy[:, 0], xy[:, 1], reg["parts"])
        union_mask |= mask
        n, nulls = int(mask.sum()), int(is_null[mask].sum())
        pct = (100.0 * nulls / n) if n else float("nan")
        region_rows.append({"name": reg["name"], "trees": n, "nulls": nulls,
                            "pct": pct})
        print(f"{reg['name']:<28}{n:>10}{nulls:>10}{pct:>9.2f}%")
    print("-" * 80)
    print(f"{'ALL (city-wide)':<28}{total_n:>10}{total_null:>10}{city_pct:>9.2f}%")
    print(f"tree points outside every region polygon: {int((~union_mask).sum())}")

    # ---------------- 2. quadtree over the region bounding box --------------- #
    if regions:
        parts = [p for reg in regions for p in reg["parts"]]
        rb = _ring_bbox(parts)
    else:
        parts, rb = [], None
    pb = (float(xy[:, 0].min()), float(xy[:, 1].min()),
          float(xy[:, 0].max()), float(xy[:, 1].max()))
    bbox = (
        min(pb[0], rb[0]) if rb else pb[0],
        min(pb[1], rb[1]) if rb else pb[1],
        max(pb[2], rb[2]) if rb else pb[2],
        max(pb[3], rb[3]) if rb else pb[3],
    )
    pad_x, pad_y = 0.015 * (bbox[2] - bbox[0]), 0.015 * (bbox[3] - bbox[1])
    bbox = (bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y)

    raster = RegionRaster(parts, bbox) if parts else None
    leaves = build_quadtree(xy, is_null, bbox, raster)

    data_cells = [c for c in leaves if c["count"] > 0]
    empty_cells = [c for c in leaves if c["count"] == 0]

    counts = np.array([c["count"] for c in data_cells], dtype=float)
    pcts = np.array([c["null_pct"] for c in data_cells], dtype=float)
    nulls = np.array([c["nulls"] for c in data_cells], dtype=float)
    depths = np.array([c["depth"] for c in leaves], dtype=int)

    print("-" * 80)
    print(f"quadtree: max_depth={MAX_DEPTH}, max_points={MAX_POINTS}, "
          f"min_region_depth={MIN_REGION_DEPTH}")
    print(f"  leaf cells total {len(leaves)} "
          f"(with trees {len(data_cells)}, empty {len(empty_cells)})")
    print(f"  trees per cell : min {counts.min():.0f} | median {np.median(counts):.1f} | "
          f"mean {counts.mean():.2f} | max {counts.max():.0f}")
    print(f"  NULL % per cell: min {pcts.min():.2f} | median {np.median(pcts):.2f} | "
          f"mean {pcts.mean():.2f} | max {pcts.max():.2f}")
    print(f"  cells without any NULL species: {int((nulls == 0).sum())}")
    print(f"  cells with NULL % >= 25: {int((pcts >= 25).sum())} "
          f"({int(counts[pcts >= 25].sum())} trees);  >= 50: {int((pcts >= 50).sum())} "
          f"({int(counts[pcts >= 50].sum())} trees)")
    print("  leaf depth histogram: " +
          ", ".join(f"d{d}={int((depths == d).sum())}" for d in np.unique(depths)))
    print("  top 5 cells by NULL % (>= 10 trees):")
    shown = 0
    for i in np.argsort(-pcts):
        if counts[i] < 10:
            continue
        c = data_cells[i]
        print(f"     {c['nulls']:>4}/{c['count']:<4} = {c['null_pct']:>6.2f}%  "
              f"lon[{c['x0']:.4f},{c['x1']:.4f}] lat[{c['y0']:.4f},{c['y1']:.4f}]")
        shown += 1
        if shown == 5:
            break

    # ---------------- 3. figure ---------------------------------------------- #
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    def rect(c):
        return [(c["x0"], c["y0"]), (c["x1"], c["y0"]),
                (c["x1"], c["y1"]), (c["x0"], c["y1"])]

    fig = plt.figure(figsize=(20, 10.9), facecolor="white")
    gs = fig.add_gridspec(2, 2, height_ratios=[1.0, 0.145], hspace=0.02, wspace=0.19,
                          left=0.045, right=0.955, top=0.915, bottom=0.01)
    ax_cnt = fig.add_subplot(gs[0, 0])
    ax_pct = fig.add_subplot(gs[0, 1])
    ax_txt = fig.add_subplot(gs[1, :])

    fig.suptitle("San Francisco street trees - species NULL analysis as a quadtree map",
                 fontsize=19.5, fontweight="bold", y=0.975)
    fig.text(0.5, 0.94,
             f"street_trees_sample.geojson ({total_n} trees) x sfo_boroughs.geojson "
             f"({len(regions)} administrative region)   |   adaptive quadtree: "
             f"max_depth={MAX_DEPTH}, max_points={MAX_POINTS} -> {len(leaves)} cells "
             f"({len(empty_cells)} without trees)",
             ha="center", fontsize=11.5, color="#444444")

    boundary = [seg for reg in regions for seg in region_boundary_segments(reg["parts"])]
    aspect = 1.0 / np.cos(np.deg2rad(float(np.mean(xy[:, 1]))))

    pct_vmax = max(1.0, float(np.percentile(pcts, 95)))
    cmap_pct = plt.get_cmap("YlOrRd").with_extremes(over="#7a0403")
    panels = [
        dict(ax=ax_cnt, values=counts, cmap="viridis",
             norm=LogNorm(vmin=max(1.0, counts.min()), vmax=counts.max()),
             cbar_label="trees per quadtree cell (log scale)", extend="neither",
             title="(a) Tree density - trees per quadtree cell\n"
                   f"city-wide NULL: {total_null}/{total_n} = {city_pct:.2f}%   |   "
                   f"{len(leaves)} cells ({len(empty_cells)} grey = no trees)"),
        dict(ax=ax_pct, values=pcts, cmap=cmap_pct,
             norm=Normalize(vmin=0.0, vmax=pct_vmax),
             cbar_label=f"'{SPECIES_FIELD}' NULL percentage per cell (%) "
                        f"(> {pct_vmax:.0f}% saturated)",
             extend="max",
             title=f"(b) '{SPECIES_FIELD}' NULL percentage per quadtree cell\n"
                   f"median cell NULL %: {np.median(pcts):.2f}   |   "
                   f"mean {pcts.mean():.2f}   |   max {pcts.max():.2f}"),
    ]

    for p in panels:
        ax = p["ax"]
        # cells without any tree -> "no data" tiles
        ax.add_collection(PolyCollection(
            [rect(c) for c in empty_cells], facecolor="#ececec", edgecolor="#c2c2c2",
            linewidths=0.4, zorder=1.5))
        coll = PolyCollection([rect(c) for c in data_cells], array=p["values"],
                              cmap=p["cmap"], norm=p["norm"], edgecolors="white",
                              linewidths=0.45, zorder=2)
        ax.add_collection(coll)
        ax.add_collection(LineCollection(boundary, colors="black", linewidths=1.5,
                                         zorder=4))
        ax.scatter(xy[:, 0], xy[:, 1], s=0.35, c="#101010", alpha=0.15, linewidths=0,
                   zorder=3)

        ax.set_xlim(bbox[0], bbox[2])
        ax.set_ylim(bbox[1], bbox[3])
        ax.set_aspect(aspect)
        ax.set_title(p["title"], fontsize=13.5, pad=9, linespacing=1.5)
        ax.set_xlabel("longitude", fontsize=10)
        ax.set_ylabel("latitude", fontsize=10)
        ax.tick_params(labelsize=8.5, colors="#333333")
        ax.set_facecolor("#f7f9fb")
        for spine in ax.spines.values():
            spine.set_color("#9a9a9a")
        ax.grid(True, linestyle=":", linewidth=0.4, color="#c8c8c8", zorder=1)

        cbar = fig.colorbar(ScalarMappable(norm=p["norm"], cmap=p["cmap"]), ax=ax,
                            fraction=0.036, pad=0.02, extend=p["extend"])
        cbar.set_label(p["cbar_label"], fontsize=10)
        cbar.ax.tick_params(labelsize=8.5)


    # ---------------- statistics block --------------------------------------- #
    ax_txt.axis("off")
    lines = [f"Administrative-region analysis (sfo_boroughs.geojson) - "
             f"'{SPECIES_FIELD}' NULL percentage",
             f"{'region':<28}{'trees':>9}{'NULL':>9}{'NULL %':>10}"]
    for row in region_rows:
        lines.append(f"{row['name']:<28}{row['trees']:>9}{row['nulls']:>9}"
                     f"{row['pct']:>9.2f}%")
    lines.append(f"{'ALL (city-wide)':<28}{total_n:>9}{total_null:>9}{city_pct:>9.2f}%")
    hist = "  ".join(f"depth-{d}: {int(c)}"
                     for d, c in enumerate(np.bincount(depths)) if c)
    lines.append("")
    lines.append(f"quadtree leaf cells: {len(leaves)} (max_depth={MAX_DEPTH}, "
                 f"max_points={MAX_POINTS}, min_region_depth={MIN_REGION_DEPTH})   {hist}")
    lines.append(f"trees/cell: min {counts.min():.0f} | median {np.median(counts):.1f} | "
                 f"mean {counts.mean():.2f} | max {counts.max():.0f}      "
                 f"NULL %/cell: min {pcts.min():.2f} | median {np.median(pcts):.2f} | "
                 f"mean {pcts.mean():.2f} | max {pcts.max():.2f}")
    lines.append("figure: (a) tree count per cell, (b) Species NULL % per cell; "
                 "grey tiles = quadtree cells without trees; black line = administrative "
                 "region outline; dots = individual trees")
    lines.append(f"cells with 0 NULL species: {int((nulls == 0).sum())} | "
                 f"cells with NULL % >= 25: {int((pcts >= 25).sum())} "
                 f"({int(counts[pcts >= 25].sum())} trees) | "
                 f"cells with NULL % >= 50: {int((pcts >= 50).sum())} "
                 f"({int(counts[pcts >= 50].sum())} trees)")

    ax_txt.text(0.0, 1.0, "\n".join(lines), va="top", ha="left", fontsize=9.4,
                family="monospace", color="#111111", transform=ax_txt.transAxes,
                linespacing=1.25)

    fig.savefig(OUT_PATH, dpi=170, facecolor="white")
    plt.close(fig)
    print("-" * 80)
    print(f"figure saved -> {OUT_PATH}")
    print("=" * 80)


if __name__ == "__main__":
    main()
