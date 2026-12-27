"""Quadtree map of NULL Species percentage for San Francisco street trees.

Reads the street-tree point layer and the administrative boundary GeoJSON,
builds an adaptive quadtree over the tree locations, and colours each leaf
cell by the percentage of trees whose ``Species`` value is NULL/missing.

Output: pred_results/trees_count_vis.png
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import colors
from matplotlib.collections import LineCollection
from matplotlib.patches import Rectangle
import numpy as np

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DATA_DIR = Path("benchmark/datasets/sfo_trees_count")
TREE_FILE = DATA_DIR / "street_trees_sample.geojson"
BOROUGH_FILE = DATA_DIR / "sfo_boroughs.geojson"
OUT_FILE = Path("pred_results/trees_count_vis.png")

# Adaptive quadtree stopping rule: split a cell while it contains more than
# MAX_POINTS_PER_LEAF trees, up to MAX_DEPTH levels.
MAX_POINTS_PER_LEAF = 100
MAX_DEPTH = 5


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def load_trees(path: Path):
    """Return (lon, lat, species_is_null) arrays from the tree GeoJSON."""
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    lons, lats, is_null = [], [], []
    for feature in data.get("features", []):
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates")
        if geom.get("type") != "Point" or not coords or len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        if not (np.isfinite(lon) and np.isfinite(lat)):
            continue
        props = feature.get("properties") or {}
        species = props.get("Species")
        lons.append(lon)
        lats.append(lat)
        is_null.append(species is None or str(species).strip() == "")

    return (
        np.asarray(lons, dtype=float),
        np.asarray(lats, dtype=float),
        np.asarray(is_null, dtype=bool),
    )


def load_boundary_rings(path: Path):
    """Return a list of Nx2 coordinate arrays for every polygon ring."""
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)

    rings = []
    for feature in data.get("features", []):
        geom = feature.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        if gtype == "Polygon":
            polygons = [coords]
        elif gtype == "MultiPolygon":
            polygons = coords
        else:
            continue
        for polygon in polygons:
            for ring in polygon:
                arr = np.asarray(ring, dtype=float)
                if arr.ndim == 2 and arr.shape[0] >= 2:
                    rings.append(arr[:, :2])
    return rings


# ---------------------------------------------------------------------------
# Quadtree
# ---------------------------------------------------------------------------
class QuadNode:
    """A quadtree node storing the tree indices that fall inside its bounds."""

    __slots__ = (
        "x0", "y0", "x1", "y1", "indices", "depth", "count",
        "null_count", "children", "is_split",
    )

    def __init__(self, x0, y0, x1, y1, indices, depth, null_flags):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.indices = indices
        self.depth = depth
        self.count = int(indices.size)
        self.null_count = int(null_flags[indices].sum()) if self.count else 0
        self.children = []
        self.is_split = False

    def subdivide(self, points, null_flags, max_points, max_depth):
        if self.count <= max_points or self.depth >= max_depth:
            return
        xm = 0.5 * (self.x0 + self.x1)
        ym = 0.5 * (self.y0 + self.y1)
        xs = points[self.indices, 0]
        ys = points[self.indices, 1]
        left = xs < xm
        bottom = ys < ym

        # SW, SE, NW, NE -- a strict partition of the parent's points.
        masks = (
            left & bottom,
            (~left) & bottom,
            left & (~bottom),
            (~left) & (~bottom),
        )
        bounds = (
            (self.x0, self.y0, xm, ym),
            (xm, self.y0, self.x1, ym),
            (self.x0, ym, xm, self.y1),
            (xm, ym, self.x1, self.y1),
        )
        self.is_split = True
        for mask, (x0, y0, x1, y1) in zip(masks, bounds):
            child = QuadNode(
                x0, y0, x1, y1,
                self.indices[mask], self.depth + 1, null_flags,
            )
            child.subdivide(points, null_flags, max_points, max_depth)
            self.children.append(child)

    def leaves(self):
        if not self.is_split:
            return [self]
        result = []
        for child in self.children:
            result.extend(child.leaves())
        return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    lon, lat, is_null = load_trees(TREE_FILE)
    if lon.size == 0:
        raise RuntimeError(f"No valid tree points found in {TREE_FILE}")
    rings = load_boundary_rings(BOROUGH_FILE)

    total_count = int(lon.size)
    total_null = int(is_null.sum())
    overall_pct = 100.0 * total_null / total_count

    # Project longitude by cos(latitude) so that quadtree cells are roughly
    # square on the ground (local equirectangular approximation).
    lat_mean = float(np.mean(lat))
    cos_lat = float(np.cos(np.deg2rad(lat_mean)))
    points = np.column_stack((lon * cos_lat, lat))

    xmin, ymin = points.min(axis=0)
    xmax, ymax = points.max(axis=0)
    # Make the root a true square in projected coordinates, centred on the
    # data extent, so all quadtree cells remain squares.
    side = float(max(xmax - xmin, ymax - ymin))
    cx, cy = 0.5 * (xmin + xmax), 0.5 * (ymin + ymax)
    rx0, rx1 = cx - 0.5 * side, cx + 0.5 * side
    ry0, ry1 = cy - 0.5 * side, cy + 0.5 * side

    root = QuadNode(
        rx0, ry0, rx1, ry1,
        np.arange(total_count), 0, is_null,
    )
    root.subdivide(points, is_null, MAX_POINTS_PER_LEAF, MAX_DEPTH)

    leaves = [leaf for leaf in root.leaves() if leaf.count > 0]
    leaf_pct = np.asarray(
        [100.0 * leaf.null_count / leaf.count for leaf in leaves], dtype=float
    )
    leaf_counts = np.asarray([leaf.count for leaf in leaves], dtype=int)

    print("San Francisco street-tree Species NULL analysis")
    print(f"  Total trees              : {total_count}")
    print(f"  Species NULL trees       : {total_null}")
    print(f"  Overall NULL percentage  : {overall_pct:.2f}%")
    print(f"  Quadtree leaf cells      : {len(leaves)}")
    print(
        "  Leaf NULL percentage     : "
        f"min={leaf_pct.min():.1f}%, median={np.median(leaf_pct):.1f}%, "
        f"max={leaf_pct.max():.1f}%"
    )
    print(
        "  Leaf tree-count range    : "
        f"{leaf_counts.min()} - {leaf_counts.max()} trees"
    )

    # ------------------------------------------------------------------
    # Figure
    # ------------------------------------------------------------------
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "figure.facecolor": "white",
        "axes.facecolor": "#f4f5f7",
    })
    fig, ax = plt.subplots(figsize=(12.5, 11.0), dpi=180)
    fig.subplots_adjust(left=0.065, right=0.88, bottom=0.08, top=0.82)

    # Colour scale for NULL percentage.
    vmin = 0.0
    vmax = max(20.0, float(np.ceil(np.max(leaf_pct) / 10.0) * 10.0))
    norm = colors.Normalize(vmin=vmin, vmax=vmax)
    cmap = plt.get_cmap("YlOrRd")

    # Fill quadtree leaves. Very small cells (<10 trees) are faded to flag
    # that their percentage is estimated from a small sample.
    min_reliable_count = 10
    for leaf, pct, count in zip(leaves, leaf_pct, leaf_counts):
        lon0 = leaf.x0 / cos_lat
        lon1 = leaf.x1 / cos_lat
        lat0, lat1 = leaf.y0, leaf.y1
        facecolor = cmap(norm(pct))
        alpha = 0.90 if count >= min_reliable_count else 0.35
        rect = Rectangle(
            (lon0, lat0), lon1 - lon0, lat1 - lat0,
            facecolor=facecolor, edgecolor="#ffffff",
            linewidth=0.55, alpha=alpha, zorder=2,
        )
        ax.add_patch(rect)

    # Draw all leaf outlines once more for crisp cell boundaries.
    # (Rectangles already provide boundaries; this keeps the layer subtle.)

    # Administrative boundary outline on top.
    segments = []
    for ring in rings:
        segments.append(ring)
    if segments:
        lc = LineCollection(
            segments, colors="#1f2933", linewidths=1.6, zorder=4,
            capstyle="round", joinstyle="round",
        )
        ax.add_collection(lc)

    # Small inset dots for trees help show where individual records sit.
    ax.scatter(
        lon, lat, s=0.8, c="#1f2933", alpha=0.18,
        linewidths=0, zorder=3,
    )

    # Extent: union of boundary and tree bounds with a small margin.
    all_x = [lon.min(), lon.max()]
    all_y = [lat.min(), lat.max()]
    for ring in rings:
        all_x.extend([ring[:, 0].min(), ring[:, 0].max()])
        all_y.extend([ring[:, 1].min(), ring[:, 1].max()])
    pad_x = 0.015 * (max(all_x) - min(all_x))
    pad_y = 0.015 * (max(all_y) - min(all_y))
    ax.set_xlim(min(all_x) - pad_x, max(all_x) + pad_x)
    ax.set_ylim(min(all_y) - pad_y, max(all_y) + pad_y)
    ax.set_aspect(1.0 / cos_lat, adjustable="box")

    # Light geographic grid and tick labels.
    ax.set_xticks([-122.50, -122.45, -122.40])
    ax.set_xticklabels(["122.50°W", "122.45°W", "122.40°W"], fontsize=9.5)
    ax.set_yticks([37.72, 37.76, 37.80])
    ax.set_yticklabels(["37.72°N", "37.76°N", "37.80°N"], fontsize=9.5)
    ax.grid(True, color="#ffffff", linewidth=0.7, alpha=0.75, zorder=1)
    for spine in ax.spines.values():
        spine.set_color("#9aa5b1")
        spine.set_linewidth(0.9)

    # Colour bar.
    sm = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
    sm.set_array([])
    cbar = fig.colorbar(
        sm, ax=ax, fraction=0.035, pad=0.018, shrink=0.82,
    )
    cbar.set_label(
        "Species NULL percentage (%)", fontsize=11, labelpad=10,
    )
    cbar.ax.tick_params(labelsize=9.5)
    cbar.outline.set_edgecolor("#9aa5b1")
    cbar.set_ticks(np.linspace(vmin, vmax, 6))

    # Title and summary note (placed at figure level so they never overlap).
    fig.text(
        0.5, 0.975,
        "San Francisco Street Trees: Species NULL Percentage by Quadtree Region",
        ha="center", va="top", fontsize=16.5, fontweight="bold",
        color="#1f2933",
    )
    summary = (
        f"Overall Species NULL: {total_null:,} / {total_count:,} trees "
        f"({overall_pct:.2f}%)   •   "
        f"Adaptive quadtree: {len(leaves)} leaf regions "
        f"(split > {MAX_POINTS_PER_LEAF} trees, max depth {MAX_DEPTH})\n"
        f"Cell colour = NULL percentage in that region; "
        f"faded cells contain < {min_reliable_count} trees "
        f"(small-sample estimates).   Boundary: sfo_boroughs.geojson"
    )
    fig.text(
        0.5, 0.925, summary,
        ha="center", va="top", fontsize=9.7, color="#3e4c59",
        linespacing=1.5,
    )

    fig.savefig(OUT_FILE, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved figure to {OUT_FILE}")


if __name__ == "__main__":
    main()
