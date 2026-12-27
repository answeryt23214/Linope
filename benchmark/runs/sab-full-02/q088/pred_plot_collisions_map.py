#!/usr/bin/env python3
"""Plot the geographic distribution of fatal car crashes in New York City (2016).

The program parses the provided GeoJSON files directly (no GeoPandas/Shapely
dependency) and renders the NYC borough boundaries together with the locations
of fatal collisions.  The resulting figure is saved to
``pred_results/collisions_map_vis.png``.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch, Polygon as MplPolygon  # noqa: E402

# ---------------------------------------------------------------------------
# Paths (relative to this script so the program works from any directory)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "nyc_collisions_map"
COLLISIONS_FILE = DATA_DIR / "fatal_collisions.geojson"
BOROUGHS_FILE = DATA_DIR / "nyc_boroughs.geojson"
OUTPUT_FILE = ROOT / "pred_results" / "collisions_map_vis.png"

# Consistent colours for the five boroughs (used for both fill and points).
BOROUGH_COLORS = {
    "MANHATTAN": "#d62728",
    "BROOKLYN": "#1f77b4",
    "QUEENS": "#2ca02c",
    "BRONX": "#ff7f0e",
    "STATEN ISLAND": "#9467bd",
}
DEFAULT_COLOR = "#7f7f7f"


def load_geojson(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def iter_polygons(geometry: dict):
    """Yield polygons (lists of rings) from a GeoJSON Polygon/MultiPolygon."""
    if not geometry:
        return
    geom_type = geometry.get("type")
    coords = geometry.get("coordinates", [])
    if geom_type == "Polygon":
        yield coords
    elif geom_type == "MultiPolygon":
        for polygon in coords:
            yield polygon


def draw_boroughs(ax, boroughs: dict) -> None:
    """Draw borough polygons with a light fill and subtle outline."""
    for feature in boroughs.get("features", []):
        props = feature.get("properties", {})
        name = str(props.get("BoroName", "")).upper()
        color = BOROUGH_COLORS.get(name, DEFAULT_COLOR)
        for polygon in iter_polygons(feature.get("geometry")):
            if not polygon:
                continue
            exterior = polygon[0]
            ax.add_patch(
                MplPolygon(
                    exterior,
                    closed=True,
                    facecolor=color,
                    edgecolor="#555555",
                    linewidth=0.7,
                    alpha=0.14,
                    zorder=1,
                )
            )
            # Keep holes (if any) unfilled so the map stays accurate.
            for hole in polygon[1:]:
                ax.add_patch(
                    MplPolygon(
                        hole,
                        closed=True,
                        facecolor="white",
                        edgecolor="#555555",
                        linewidth=0.4,
                        zorder=1.1,
                    )
                )


def main() -> None:
    collisions = load_geojson(COLLISIONS_FILE)
    boroughs = load_geojson(BOROUGHS_FILE)

    features = collisions.get("features", [])

    # Parse crash locations and attributes.
    points = []  # (lon, lat, borough, persons_killed)
    for feature in features:
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "Point":
            continue
        lon, lat = geometry["coordinates"][:2]
        props = feature.get("properties") or {}
        borough = str(props.get("BOROUGH") or "UNKNOWN").strip().upper()
        killed = props.get("NUMBER OF PERSONS KILLED") or 1
        try:
            killed = int(killed)
        except (TypeError, ValueError):
            killed = 1
        points.append((float(lon), float(lat), borough, killed))

    if not points:
        raise SystemExit("No point features found in the collisions dataset.")

    n_crashes = len(points)
    n_killed = sum(p[3] for p in points)

    fig, ax = plt.subplots(figsize=(11, 10.5), dpi=150)

    # 1) Borough boundaries / background polygons.
    draw_boroughs(ax, boroughs)

    # 2) Fatal collision points, coloured by borough and sized by fatalities.
    min_killed = min(p[3] for p in points)
    max_killed = max(p[3] for p in points)

    for lon, lat, borough, killed in points:
        color = BOROUGH_COLORS.get(borough, DEFAULT_COLOR)
        size = 30 + 38 * (killed - min_killed)
        ax.scatter(
            lon,
            lat,
            s=size,
            c=color,
            edgecolors="black",
            linewidths=0.55,
            alpha=0.82,
            zorder=3,
        )

    # 3) Extent: frame around the borough boundaries.
    xs, ys = [], []
    for feature in boroughs.get("features", []):
        for polygon in iter_polygons(feature.get("geometry")):
            for ring in polygon:
                xs.extend(pt[0] for pt in ring)
                ys.extend(pt[1] for pt in ring)
    if not xs:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]

    pad_x = 0.015 * (max(xs) - min(xs))
    pad_y = 0.02 * (max(ys) - min(ys))
    ax.set_xlim(min(xs) - pad_x, max(xs) + pad_x)
    ax.set_ylim(min(ys) - pad_y, max(ys) + pad_y)

    # Approximate equal-distance aspect ratio for a latitude-longitude map.
    mean_lat = (min(ys) + max(ys)) / 2.0
    ax.set_aspect(1.0 / math.cos(math.radians(mean_lat)))

    ax.grid(True, linestyle=":", linewidth=0.5, color="gray", alpha=0.45, zorder=0)
    ax.set_axisbelow(True)
    ax.set_xlabel("Longitude (°)", fontsize=11)
    ax.set_ylabel("Latitude (°)", fontsize=11)

    ax.set_title(
        "Fatal Motor Vehicle Crashes in New York City (2016)\n"
        f"{n_crashes} fatal crashes · {n_killed} persons killed",
        fontsize=15,
        fontweight="bold",
        pad=12,
    )

    # 4) Legends: borough counts and person-killed marker sizes.
    counts = Counter(p[2] for p in points)
    borough_handles = [
        Patch(
            facecolor=BOROUGH_COLORS.get(name, DEFAULT_COLOR),
            edgecolor="#333333",
            alpha=0.75,
            label=f"{name.title()} ({counts.get(name, 0)})",
        )
        for name in sorted(
            set(counts) | set(BOROUGH_COLORS),
            key=lambda n: (-counts.get(n, 0), n),
        )
        if counts.get(name, 0) > 0
    ]
    legend1 = ax.legend(
        handles=borough_handles,
        title="Borough (fatal crashes)",
        loc="upper left",
        frameon=True,
        framealpha=0.9,
        fontsize=9.5,
        title_fontsize=10,
    )
    ax.add_artist(legend1)

    killed_values = sorted(set(p[3] for p in points))
    size_handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="none",
            markersize=math.sqrt(30 + 38 * (k - min_killed)),
            markerfacecolor="#666666",
            markeredgecolor="black",
            markeredgewidth=0.6,
            label=f"{k} person{'s' if k != 1 else ''} killed",
        )
        for k in killed_values
    ]
    ax.legend(
        handles=size_handles,
        title="Fatalities per crash",
        loc="lower right",
        frameon=True,
        framealpha=0.9,
        fontsize=9.5,
        title_fontsize=10,
    )

    ax.text(
        0.0,
        -0.062,
        "Source: NYC fatal collisions (2016) and NYC borough boundaries",
        transform=ax.transAxes,
        ha="left",
        va="top",
        fontsize=8,
        color="#555555",
    )

    fig.tight_layout()
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_FILE, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    print(f"Plotted {n_crashes} fatal crashes ({n_killed} persons killed).")
    print(f"Saved figure to: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
