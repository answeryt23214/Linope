#!/usr/bin/env python3
"""Plot the geographic distribution of fatal NYC car crashes in 2016.

The map combines the NYC borough boundaries in ``nyc_boroughs.geojson`` with
the fatal collision point locations in ``fatal_collisions.geojson``.  It uses
only matplotlib, numpy, and the Python standard library so that it can be run
as a standalone script.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from matplotlib.patheffects import withStroke


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "nyc_collisions_map"
BOROUGHS_PATH = DATA_DIR / "nyc_boroughs.geojson"
COLLISIONS_PATH = DATA_DIR / "fatal_collisions.geojson"
OUTPUT_PATH = BASE_DIR / "pred_results" / "collisions_map_vis.png"

# Muted, distinguishable fills for the five boroughs.
WATER_COLOR = "#d9eaf4"
BOROUGH_STYLES = {
    "Bronx": {"fill": "#f4e4cc", "edge": "#ffffff"},
    "Brooklyn": {"fill": "#e4ecd6", "edge": "#ffffff"},
    "Manhattan": {"fill": "#f4dcd9", "edge": "#ffffff"},
    "Queens": {"fill": "#e6e3f1", "edge": "#ffffff"},
    "Staten Island": {"fill": "#d9ece3", "edge": "#ffffff"},
}
DEFAULT_BOROUGH_STYLE = {"fill": "#eee9dd", "edge": "#ffffff"}

CRASH_COLOR = "#c62828"
TEXT_COLOR = "#24333f"
MUTED_TEXT_COLOR = "#5f707c"


def load_geojson(path: Path) -> dict:
    """Load a GeoJSON FeatureCollection from disk."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def ring_signed_area(ring: list[list[float]]) -> float:
    """Return the signed area of a coordinate ring (positive = CCW)."""
    coords = np.asarray(ring, dtype=float)
    if len(coords) == 0:
        return 0.0
    x = coords[:, 0]
    y = coords[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def polygon_path(rings: list[list[list[float]]]) -> MplPath:
    """Build a compound matplotlib path from a GeoJSON polygon's rings.

    The exterior ring is wound counter-clockwise and interior rings clockwise
    so that holes are cut out correctly under matplotlib's nonzero fill rule.
    """
    vertices: list[tuple[float, float]] = []
    codes: list[int] = []

    for ring_index, ring in enumerate(rings):
        if len(ring) < 3:
            continue

        oriented = [tuple(point[:2]) for point in ring]
        area = ring_signed_area(ring)
        should_be_ccw = ring_index == 0
        if (should_be_ccw and area < 0) or (not should_be_ccw and area > 0):
            oriented.reverse()

        if oriented[0] != oriented[-1]:
            oriented.append(oriented[0])

        vertices.extend(oriented)
        ring_codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(oriented) - 2)
        ring_codes.append(MplPath.CLOSEPOLY)
        codes.extend(ring_codes)

    if not vertices:
        return MplPath(np.empty((0, 2)), np.empty((0,), dtype=np.uint8))
    return MplPath(np.asarray(vertices, dtype=float), np.asarray(codes, dtype=np.uint8))


def iter_polygons(geometry: dict):
    """Yield each polygon (list of rings) from a GeoJSON geometry."""
    geom_type = geometry.get("type")
    coordinates = geometry.get("coordinates", [])
    if geom_type == "Polygon":
        yield coordinates
    elif geom_type == "MultiPolygon":
        yield from coordinates


def draw_boroughs(ax: plt.Axes, boroughs: dict) -> None:
    """Draw borough polygon fills and outlines."""
    for feature in boroughs.get("features", []):
        properties = feature.get("properties", {})
        name = properties.get("BoroName", "Unknown")
        style = BOROUGH_STYLES.get(name, DEFAULT_BOROUGH_STYLE)
        geometry = feature.get("geometry") or {}

        for rings in iter_polygons(geometry):
            path = polygon_path(rings)
            if len(path.vertices) == 0:
                continue
            patch = PathPatch(
                path,
                facecolor=style["fill"],
                edgecolor=style["edge"],
                linewidth=1.15,
                joinstyle="round",
                capstyle="round",
                zorder=2,
            )
            ax.add_patch(patch)


def add_borough_labels(ax: plt.Axes) -> None:
    """Label the five boroughs with lightly haloed text."""
    labels = {
        "Staten Island": (-74.166, 40.588, 0),
        "Brooklyn": (-73.951, 40.632, 0),
        "Queens": (-73.782, 40.733, 0),
        "Bronx": (-73.861, 40.888, 0),
        "Manhattan": (-73.981, 40.789, 58),
    }
    halo = [withStroke(linewidth=3.2, foreground="white", alpha=0.85)]
    for name, (lon, lat, rotation) in labels.items():
        ax.text(
            lon,
            lat,
            name,
            ha="center",
            va="center",
            fontsize=10.5 if name != "Manhattan" else 9.8,
            fontweight="bold",
            color=TEXT_COLOR,
            alpha=0.82,
            rotation=rotation,
            rotation_mode="anchor",
            zorder=4,
            path_effects=halo,
        )


def add_scale_bar(ax: plt.Axes, lat: float = 40.503) -> None:
    """Add a 10 km / 5 mi scale bar in the lower-right corner."""
    x_start = -73.862
    km = 10.0
    deg_lon = km / (111.32 * math.cos(math.radians(lat)))
    x_end = x_start + deg_lon
    tick_height = 0.007

    # Alternating dark/light bar with end ticks.
    ax.plot(
        [x_start, x_end],
        [lat, lat],
        color="#344752",
        linewidth=3.0,
        solid_capstyle="butt",
        zorder=6,
    )
    ax.plot(
        [x_start + deg_lon / 2, x_end],
        [lat, lat],
        color="white",
        linewidth=1.8,
        solid_capstyle="butt",
        zorder=7,
    )
    for x in (x_start, x_start + deg_lon / 2, x_end):
        ax.plot(
            [x, x],
            [lat - tick_height / 2, lat + tick_height / 2],
            color="#344752",
            linewidth=1.1,
            zorder=8,
        )

    ax.text(
        x_start,
        lat + 0.010,
        "0",
        ha="center",
        va="bottom",
        fontsize=8,
        color=TEXT_COLOR,
        zorder=8,
    )
    ax.text(
        x_start + deg_lon / 2,
        lat + 0.010,
        "5",
        ha="center",
        va="bottom",
        fontsize=8,
        color=TEXT_COLOR,
        zorder=8,
    )
    ax.text(
        x_end,
        lat + 0.010,
        "10 km",
        ha="left",
        va="bottom",
        fontsize=8,
        color=TEXT_COLOR,
        zorder=8,
    )


def main() -> None:
    boroughs = load_geojson(BOROUGHS_PATH)
    collisions = load_geojson(COLLISIONS_PATH)

    features = collisions.get("features", [])
    lons: list[float] = []
    lats: list[float] = []
    fatalities: list[int] = []

    for feature in features:
        geometry = feature.get("geometry") or {}
        coords = geometry.get("coordinates")
        if geometry.get("type") != "Point" or not coords or len(coords) < 2:
            continue
        properties = feature.get("properties", {})
        killed = properties.get("NUMBER OF PERSONS KILLED", 1)
        try:
            killed = max(1, int(killed))
        except (TypeError, ValueError):
            killed = 1
        lons.append(float(coords[0]))
        lats.append(float(coords[1]))
        fatalities.append(killed)

    lons_array = np.asarray(lons, dtype=float)
    lats_array = np.asarray(lats, dtype=float)
    fatalities_array = np.asarray(fatalities, dtype=int)
    n_crashes = len(lons_array)
    n_fatalities = int(fatalities_array.sum())

    fig, ax = plt.subplots(figsize=(12, 12), facecolor="#f7fafc")
    fig.subplots_adjust(left=0.025, right=0.975, bottom=0.045, top=0.875)

    ax.set_facecolor(WATER_COLOR)
    draw_boroughs(ax, boroughs)
    add_borough_labels(ax)

    # Marker area scales gently with the number of people killed in the crash.
    sizes = 50.0 + 72.0 * (fatalities_array - 1)
    ax.scatter(
        lons_array,
        lats_array,
        s=sizes,
        color=CRASH_COLOR,
        edgecolors="white",
        linewidths=1.05,
        alpha=0.84,
        zorder=5,
    )

    # Geographic extent with a little breathing room around the city.
    ax.set_xlim(-74.275, -73.685)
    ax.set_ylim(40.485, 40.930)
    # Latitude/longitude aspect correction for a true-to-shape NYC map.
    ax.set_aspect(1.0 / math.cos(math.radians(40.71)))

    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)

    add_scale_bar(ax)

    # Compact legend for crash severity.
    legend_handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="None",
            markerfacecolor=CRASH_COLOR,
            markeredgecolor="white",
            markeredgewidth=1.0,
            markersize=8,
            alpha=0.9,
            label="1 person killed",
        ),
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="None",
            markerfacecolor=CRASH_COLOR,
            markeredgecolor="white",
            markeredgewidth=1.0,
            markersize=11.5,
            alpha=0.9,
            label="2 people killed",
        ),
    ]
    legend = ax.legend(
        handles=legend_handles,
        title="Fatalities per crash",
        loc="upper left",
        bbox_to_anchor=(0.012, 0.988),
        frameon=True,
        facecolor="white",
        edgecolor="none",
        framealpha=0.88,
        borderpad=0.8,
        labelspacing=0.9,
        handletextpad=0.7,
        fontsize=9.5,
        title_fontsize=10,
    )
    legend.get_title().set_color(TEXT_COLOR)
    legend.get_title().set_fontweight("bold")
    for text in legend.get_texts():
        text.set_color(TEXT_COLOR)

    fig.text(
        0.5,
        0.962,
        "Fatal Car Crashes in New York City, 2016",
        ha="center",
        va="top",
        fontsize=23,
        fontweight="bold",
        color=TEXT_COLOR,
    )
    fig.text(
        0.5,
        0.927,
        f"{n_crashes} fatal crashes and {n_fatalities} fatalities across the five boroughs",
        ha="center",
        va="top",
        fontsize=12.5,
        color=MUTED_TEXT_COLOR,
    )
    fig.text(
        0.975,
        0.020,
        "Data: NYC fatal collision records and NYC borough boundaries",
        ha="right",
        va="bottom",
        fontsize=8.5,
        color=MUTED_TEXT_COLOR,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved map to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
