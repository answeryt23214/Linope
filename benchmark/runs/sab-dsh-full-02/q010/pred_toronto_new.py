#!/usr/bin/env python3
"""Toronto fire-station service coverage analysis (Etobicoke York planning district).

The script:
  1. Loads the three Etobicoke York planning-section polygons and all 84 citywide
     fire stations from the supplied GeoJSON files.
  2. Projects coordinates to a local kilometre grid and computes, for every 50 m
     cell inside the planning district, the straight-line distance to the nearest
     fire station (all 84 stations are candidates, including those outside the
     district).
  3. Summarises coverage by planning section, extracts contiguous gap clusters
     beyond 2.0 km and 2.5 km, and writes a standalone multi-panel figure to
     pred_results/Fire_Service_Analysis.png.

Requires: numpy, scipy, matplotlib (no geopandas / shapely required).
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from matplotlib.path import Path as MplPath
from scipy import ndimage
from scipy.spatial import cKDTree

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "Toronto_fire"
DISTRICT_FILE = DATA_DIR / "etobicoke.geojson"
STATION_FILE = DATA_DIR / "fire_station.geojson"
OUTPUT_FILE = ROOT / "pred_results" / "Fire_Service_Analysis.png"

GRID_RES_KM = 0.05          # 50 m analysis cells
GAP_KM = 2.0                # primary coverage-gap threshold
SEVERE_KM = 2.5             # severe-gap threshold
MAX_DIST_COLOR_KM = 3.5     # colour-scale cap

# Local equirectangular projection (kilometres), centred on the study area.
LON0 = -79.53
LAT0 = 43.68
EARTH_R_KM = 6371.0088
KM_PER_DEG_LAT = EARTH_R_KM * np.pi / 180.0
KM_PER_DEG_LON = KM_PER_DEG_LAT * np.cos(np.radians(LAT0))

# Palette
INK = "#14213D"
MUTED = "#5C677D"
FAINT = "#8A94A6"
GRID = "#E5E7EB"
PAPER = "#FFFFFF"
MAP_BG = "#F6F4EF"
BOUNDARY = "#252A34"
STATION_DARK = "#111827"
STATION_OUT = "#6B7280"
GAP_COLOR = "#E76F51"
SEVERE_COLOR = "#A4161A"
TEAL = "#0F766E"
ORANGE_DARK = "#B45309"


# ---------------------------------------------------------------------------
# Geometry / project helpers
# ---------------------------------------------------------------------------
def project(lon, lat):
    """Project longitude/latitude arrays to local kilometres."""
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    return np.column_stack(
        [(lon - LON0) * KM_PER_DEG_LON, (lat - LAT0) * KM_PER_DEG_LAT]
    )


def unproject(x, y):
    """Inverse of project() for scalar or array inputs."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    return LON0 + x / KM_PER_DEG_LON, LAT0 + y / KM_PER_DEG_LAT


def project_coords(coords):
    coords = np.asarray(coords, dtype=float)
    return project(coords[:, 0], coords[:, 1])


def polygon_parts(geometry):
    """Return a list of polygons; each polygon is a list of rings (lon/lat arrays)."""
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return geometry["coordinates"]
    raise ValueError(f"Unsupported geometry type: {geometry['type']}")


def points_in_rings(points, rings):
    """Vectorised point-in-polygon with holes (even-odd treatment for holes)."""
    mask = MplPath(np.asarray(rings[0], dtype=float)).contains_points(
        points, radius=1e-9
    )
    for hole in rings[1:]:
        mask &= ~MplPath(np.asarray(hole, dtype=float)).contains_points(
            points, radius=1e-9
        )
    return mask


def load_geojson(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)["features"]


def station_id(name):
    """Extract the numeric station identifier from e.g. 'FIRE STATION 441'."""
    cleaned = name.upper().replace("FIRE STATION", "").strip()
    return cleaned.split()[0]


def fmt_area(value):
    return f"{value:,.1f}"


# ---------------------------------------------------------------------------
# Load and analyse
# ---------------------------------------------------------------------------
def analyse():
    district_features = load_geojson(DISTRICT_FILE)
    station_features = load_geojson(STATION_FILE)

    # Planning sections (merge the disjoint polygons belonging to EY_C, etc.)
    sections = []
    for feature in district_features:
        props = feature["properties"]
        polys_ll = polygon_parts(feature["geometry"])
        polys_km = [
            [project_coords(ring) for ring in polygon] for polygon in polys_ll
        ]
        sections.append(
            {
                "code": props["LCODE_NAME"],
                "name": props["SECTION"],
                "short": props["SECTION"].replace(" Section", ""),
                "polys": polys_km,
                "polys_ll": polys_ll,
            }
        )

    # Fire stations
    stations = []
    for feature in station_features:
        props = feature["properties"]
        lon, lat = feature["geometry"]["coordinates"][:2]
        xy = project([lon], [lat])[0]
        stations.append(
            {
                "id": station_id(props["NAME"]),
                "name": props["NAME"],
                "address": props["ADDRESS"],
                "ward": props["WARD_NAME"],
                "municipality": props["MUN_NAME"],
                "lon": float(lon),
                "lat": float(lat),
                "x": float(xy[0]),
                "y": float(xy[1]),
            }
        )
    station_xy = np.array([[s["x"], s["y"]] for s in stations], dtype=float)
    tree = cKDTree(station_xy)

    # Stations physically inside each planning section
    station_section = np.full(len(stations), -1, dtype=int)
    for sec_idx, sec in enumerate(sections):
        mask = np.zeros(len(stations), dtype=bool)
        for rings in sec["polys"]:
            mask |= points_in_rings(station_xy, rings)
        station_section[mask] = sec_idx

    # Analysis grid over the district extent
    all_ring_xy = np.vstack(
        [ring for sec in sections for poly in sec["polys"] for ring in poly]
    )
    xmin, ymin = all_ring_xy.min(axis=0)
    xmax, ymax = all_ring_xy.max(axis=0)

    xs = np.arange(xmin + GRID_RES_KM / 2.0, xmax, GRID_RES_KM)
    ys = np.arange(ymin + GRID_RES_KM / 2.0, ymax, GRID_RES_KM)
    XX, YY = np.meshgrid(xs, ys)
    points_full = np.column_stack([XX.ravel(), YY.ravel()])

    point_section = np.full(len(points_full), -1, dtype=int)
    for sec_idx, sec in enumerate(sections):
        mask = np.zeros(len(points_full), dtype=bool)
        for rings in sec["polys"]:
            mask |= points_in_rings(points_full, rings)
        point_section[mask] = sec_idx

    inside = point_section >= 0
    points_inside = points_full[inside]
    sections_inside = point_section[inside]

    dist_inside, nearest_inside = tree.query(points_inside)
    cell_area = GRID_RES_KM ** 2

    grid_shape = XX.shape
    dist_surface = np.full(len(points_full), np.nan, dtype=float)
    dist_surface[inside] = dist_inside
    dist_surface = dist_surface.reshape(grid_shape)

    section_surface = np.full(len(points_full), -1, dtype=int)
    section_surface[inside] = sections_inside
    section_surface = section_surface.reshape(grid_shape)

    total_area = float(inside.sum() * cell_area)
    total_cells = int(inside.sum())
    overall = {
        "area": total_area,
        "cells": total_cells,
        "stations_in_area": int((station_section >= 0).sum()),
        "median": float(np.median(dist_inside)),
        "p90": float(np.percentile(dist_inside, 90)),
        "max": float(np.max(dist_inside)),
        "covered_2km": float(100.0 * np.mean(dist_inside <= GAP_KM)),
        "gap_share": float(100.0 * np.mean(dist_inside > GAP_KM)),
        "gap_area": float(np.sum(dist_inside > GAP_KM) * cell_area),
        "severe_share": float(100.0 * np.mean(dist_inside > SEVERE_KM)),
        "severe_area": float(np.sum(dist_inside > SEVERE_KM) * cell_area),
    }

    # Per-section summary
    section_stats = []
    for sec_idx, sec in enumerate(sections):
        mask = sections_inside == sec_idx
        d = dist_inside[mask]
        section_stats.append(
            {
                "code": sec["code"],
                "name": sec["name"],
                "short": sec["short"],
                "area": float(mask.sum() * cell_area),
                "cells": int(mask.sum()),
                "stations_in": int((station_section == sec_idx).sum()),
                "median": float(np.median(d)),
                "p90": float(np.percentile(d, 90)),
                "max": float(np.max(d)),
                "gap_share": float(100.0 * np.mean(d > GAP_KM)),
                "gap_area": float(np.sum(d > GAP_KM) * cell_area),
                "severe_share": float(100.0 * np.mean(d > SEVERE_KM)),
                "severe_area": float(np.sum(d > SEVERE_KM) * cell_area),
            }
        )

    # Contiguous coverage-gap clusters (> 2 km), ranked by area
    gap_mask = dist_surface > GAP_KM
    labelled, n_clusters = ndimage.label(gap_mask)
    raw_clusters = []
    for label in range(1, n_clusters + 1):
        cluster_mask = labelled == label
        area = float(cluster_mask.sum() * cell_area)
        if area < 0.05:
            continue
        yy, xx = np.where(cluster_mask)
        dvals = dist_surface[cluster_mask]

        # Representative interior point (cell nearest the cluster centroid)
        cx, cy = xs[xx].mean(), ys[yy].mean()
        rep_j = int(np.argmin((xs[xx] - cx) ** 2 + (ys[yy] - cy) ** 2))
        rx, ry = float(xs[xx[rep_j]]), float(ys[yy[rep_j]])

        # Max-distance point
        max_j = int(np.argmax(dvals))
        mx, my = float(xs[xx[max_j]]), float(ys[yy[max_j]])
        max_dist = float(dvals[max_j])

        # Nearest stations at the maximum and at the cluster representative point
        _, near_max = tree.query([[mx, my]])
        _, near_rep = tree.query([[rx, ry]])
        near_ids = []
        for idx in (int(near_max[0]), int(near_rep[0])):
            sid = stations[idx]["id"]
            if sid not in near_ids:
                near_ids.append(sid)

        # Section composition
        sec_cells = section_surface[cluster_mask]
        counts = np.bincount(sec_cells, minlength=len(sections))
        dominant_idx = int(np.argmax(counts))
        composition = counts / max(counts.sum(), 1)
        mix_indices = [i for i in np.argsort(counts)[::-1] if composition[i] >= 0.15]
        section_mix = " / ".join(sections[i]["code"] for i in mix_indices[:2])

        core_area = float(np.sum(dvals > SEVERE_KM) * cell_area)
        raw_clusters.append(
            {
                "area": area,
                "core_area": core_area,
                "max_dist": max_dist,
                "rep_x": rx,
                "rep_y": ry,
                "max_x": mx,
                "max_y": my,
                "near_ids": near_ids,
                "dominant_section": sections[dominant_idx]["code"],
                "section_mix": section_mix,
            }
        )

    raw_clusters.sort(key=lambda item: item["area"], reverse=True)
    clusters = raw_clusters[:4]
    gap_names = [
        "West Etobicoke",
        "Humber Valley",
        "Southwest Etobicoke",
        "North Etobicoke",
    ]
    for cluster, name in zip(clusters, gap_names):
        cluster["label"] = name

    # Coverage curve: share of study-area cells within each distance threshold
    curve_x = np.linspace(0.0, MAX_DIST_COLOR_KM, 281)
    curve_y = 100.0 * np.array([np.mean(dist_inside <= t) for t in curve_x])

    return {
        "sections": sections,
        "section_stats": section_stats,
        "stations": stations,
        "station_xy": station_xy,
        "station_section": station_section,
        "tree": tree,
        "xs": xs,
        "ys": ys,
        "XX": XX,
        "YY": YY,
        "dist_surface": dist_surface,
        "section_surface": section_surface,
        "overall": overall,
        "clusters": clusters,
        "curve_x": curve_x,
        "curve_y": curve_y,
        "xmin": xmin,
        "xmax": xmax,
        "ymin": ymin,
        "ymax": ymax,
    }


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------
def draw_panel_heading(fig, x, y, letter, title, subtitle=None):
    fig.text(
        x,
        y,
        f"{letter}   {title}",
        fontsize=11.7,
        fontweight="bold",
        color=INK,
        ha="left",
        va="top",
    )
    if subtitle:
        fig.text(
            x,
            y - 0.025,
            subtitle,
            fontsize=8.5,
            color=MUTED,
            ha="left",
            va="top",
        )


def make_figure(result):
    sections = result["sections"]
    section_stats = result["section_stats"]
    stations = result["stations"]
    station_xy = result["station_xy"]
    station_section = result["station_section"]
    xs, ys = result["xs"], result["ys"]
    XX, YY = result["XX"], result["YY"]
    dist_surface = result["dist_surface"]
    section_surface = result["section_surface"]
    overall = result["overall"]
    clusters = result["clusters"]
    tree = result["tree"]

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "text.color": INK,
            "axes.labelcolor": MUTED,
            "axes.edgecolor": "#D6D3CB",
            "axes.linewidth": 0.8,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
            "xtick.major.size": 3,
            "ytick.major.size": 3,
            "hatch.color": "#7F1D1D",
            "hatch.linewidth": 0.65,
        }
    )

    fig = plt.figure(figsize=(15.2, 10.3), facecolor=PAPER)
    fig.subplots_adjust(0, 0, 1, 1)

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------
    fig.text(
        0.032,
        0.963,
        "Toronto Fire Service Coverage — Etobicoke York",
        fontsize=25,
        fontweight="bold",
        color=INK,
        ha="left",
        va="top",
    )
    fig.text(
        0.032,
        0.930,
        (
            f"Area-based access screen · {GRID_RES_KM * 1000:.0f} m grid · "
            f"{overall['area']:.1f} km² across 3 planning sections · "
            f"nearest of {len(stations)} citywide stations "
            f"({overall['stations_in_area']} inside the study area)"
        ),
        fontsize=9.7,
        color=MUTED,
        ha="left",
        va="top",
    )

    # Top-right headline metric
    fig.text(
        0.968,
        0.961,
        f"{overall['gap_share']:.1f}%",
        fontsize=24,
        fontweight="bold",
        color=GAP_COLOR,
        ha="right",
        va="top",
    )
    fig.text(
        0.968,
        0.928,
        f"of area lies beyond {GAP_KM:.1f} km\n"
        f"{overall['severe_share']:.1f}% beyond {SEVERE_KM:.1f} km",
        fontsize=8.7,
        color=MUTED,
        ha="right",
        va="top",
        linespacing=1.45,
    )

    # ------------------------------------------------------------------
    # Panel A: map
    # ------------------------------------------------------------------
    draw_panel_heading(
        fig,
        0.032,
        0.902,
        "A",
        "Coverage distance surface & priority gap hotspots",
    )

    map_ax = fig.add_axes([0.032, 0.132, 0.445, 0.752])
    map_ax.set_facecolor(MAP_BG)
    map_ax.set_aspect("equal", adjustable="box")

    cmap = LinearSegmentedColormap.from_list(
        "fire_coverage",
        [
            (0.00, "#064E3B"),
            (0.16, "#0F766E"),
            (0.34, "#65A30D"),
            (0.50, "#F2C14E"),
            (0.64, "#F59E0B"),
            (0.79, "#E76F51"),
            (1.00, "#8F1D21"),
        ],
    )

    mesh = map_ax.pcolormesh(
        xs,
        ys,
        dist_surface,
        cmap=cmap,
        vmin=0.0,
        vmax=MAX_DIST_COLOR_KM,
        shading="auto",
        zorder=1,
        rasterized=True,
    )

    dplot = np.ma.masked_invalid(dist_surface)
    # Threshold contours
    map_ax.contour(
        XX,
        YY,
        dplot,
        levels=[GAP_KM],
        colors=["#7C2D12"],
        linewidths=1.35,
        zorder=3,
    )
    map_ax.contour(
        XX,
        YY,
        dplot,
        levels=[SEVERE_KM],
        colors=["#7F1D1D"],
        linewidths=1.35,
        zorder=3,
    )
    # Hatch the severe (>2.5 km) cores so they read clearly even when tiny
    severe_cf = map_ax.contourf(
        XX,
        YY,
        dplot,
        levels=[SEVERE_KM, 99.0],
        colors=["none"],
        hatches=["////"],
        zorder=4,
    )
    for collection in getattr(severe_cf, "collections", []):
        collection.set_edgecolor("#7F1D1D")
        collection.set_linewidth(0.0)

    # Planning section boundaries
    for sec in sections:
        for rings in sec["polys"]:
            ext = rings[0]
            map_ax.plot(
                ext[:, 0],
                ext[:, 1],
                color=BOUNDARY,
                lw=1.35,
                zorder=6,
                solid_joinstyle="round",
                path_effects=[
                    pe.Stroke(linewidth=2.6, foreground="white", alpha=0.75),
                    pe.Normal(),
                ],
            )

    # Map extent (small margin around study area)
    margin = 0.48
    xlim = (result["xmin"] - margin, result["xmax"] + margin)
    ylim = (result["ymin"] - margin, result["ymax"] + margin)
    map_ax.set_xlim(*xlim)
    map_ax.set_ylim(*ylim)

    # Stations: inside vs neighbouring
    visible = (
        (station_xy[:, 0] >= xlim[0] - 0.1)
        & (station_xy[:, 0] <= xlim[1] + 0.1)
        & (station_xy[:, 1] >= ylim[0] - 0.1)
        & (station_xy[:, 1] <= ylim[1] + 0.1)
    )
    inside_station = station_section >= 0
    outside_visible = visible & ~inside_station
    inside_visible = visible & inside_station

    map_ax.scatter(
        station_xy[outside_visible, 0],
        station_xy[outside_visible, 1],
        marker="s",
        s=34,
        facecolors="white",
        edgecolors=STATION_OUT,
        linewidths=1.0,
        zorder=7,
    )
    map_ax.scatter(
        station_xy[inside_visible, 0],
        station_xy[inside_visible, 1],
        marker="s",
        s=50,
        facecolors=STATION_DARK,
        edgecolors="white",
        linewidths=0.9,
        zorder=8,
    )

    # Label the stations most relevant to the identified gaps
    label_offsets = {
        "441": (5, -8),
        "412": (-3, 8),
        "415": (5, 4),
        "411": (5, 4),
        "432": (5, 2),
        "444": (-4, -11),
        "413": (-13, 7),
    }
    for station in stations:
        sid = station["id"]
        if sid not in label_offsets:
            continue
        dx, dy = label_offsets[sid]
        map_ax.annotate(
            sid,
            (station["x"], station["y"]),
            xytext=(dx, dy),
            textcoords="offset points",
            fontsize=7.4,
            fontweight="bold",
            color=STATION_DARK,
            ha="center",
            va="center",
            zorder=9,
            path_effects=[pe.withStroke(linewidth=2.2, foreground="white")],
        )

    # Numbered priority-gap badges
    for rank, cluster in enumerate(clusters, start=1):
        map_ax.text(
            cluster["rep_x"],
            cluster["rep_y"],
            str(rank),
            ha="center",
            va="center",
            fontsize=8.2,
            fontweight="bold",
            color="white",
            zorder=10,
            bbox=dict(
                boxstyle="circle,pad=0.30",
                facecolor=STATION_DARK,
                edgecolor="white",
                linewidth=1.1,
            ),
        )

    # Planning section labels (placed inside their polygons)
    section_label_xy = {
        "EY_C": (-79.561, 43.734),
        "EY_S": (-79.565, 43.612),
        "EY_E": (-79.486, 43.716),
    }
    for sec, stat in zip(sections, section_stats):
        lon, lat = section_label_xy.get(sec["code"], (LON0, LAT0))
        lx, ly = project([lon], [lat])[0]
        map_ax.text(
            lx,
            ly,
            f"{sec['short'].upper()} · {sec['code']}",
            fontsize=8.0,
            fontweight="bold",
            color="#1F2937",
            ha="center",
            va="center",
            zorder=9,
            bbox=dict(
                boxstyle="round,pad=0.25",
                facecolor="white",
                edgecolor="none",
                alpha=0.72,
            ),
        )

    # Longitude/latitude tick labels
    lon_ticks = [-79.60, -79.55, -79.50, -79.45]
    lat_ticks = [43.60, 43.65, 43.70, 43.75]
    xt = project(lon_ticks, [LAT0] * len(lon_ticks))[:, 0]
    yt = project([LON0] * len(lat_ticks), lat_ticks)[:, 1]
    map_ax.set_xticks(xt)
    map_ax.set_xticklabels([f"{abs(v):.2f}°W" for v in lon_ticks], fontsize=7.6)
    map_ax.set_yticks(yt)
    map_ax.set_yticklabels([f"{v:.2f}°N" for v in lat_ticks], fontsize=7.6)
    map_ax.tick_params(length=2.5, width=0.6, pad=2)
    map_ax.grid(False)
    for spine in map_ax.spines.values():
        spine.set_edgecolor("#D8D4CA")
        spine.set_linewidth(0.8)

    # North arrow (upper-left corner)
    map_ax.annotate(
        "",
        xy=(0.058, 0.965),
        xytext=(0.058, 0.895),
        xycoords="axes fraction",
        arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.4, mutation_scale=12),
        zorder=12,
    )
    map_ax.text(
        0.058,
        0.978,
        "N",
        transform=map_ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=8.3,
        fontweight="bold",
        color=INK,
        zorder=12,
    )

    # Scale bar (5 km, upper-right corner)
    scale_km = 5.0
    x_width_km = xlim[1] - xlim[0]
    scale_frac = scale_km / x_width_km
    sb_x1 = 0.965
    sb_x0 = sb_x1 - scale_frac
    sb_y = 0.925
    map_ax.add_patch(
        Rectangle(
            (sb_x0 - 0.018, sb_y - 0.038),
            scale_frac + 0.036,
            0.075,
            transform=map_ax.transAxes,
            facecolor="white",
            edgecolor="none",
            alpha=0.82,
            zorder=11,
        )
    )
    map_ax.plot(
        [sb_x0, sb_x1],
        [sb_y, sb_y],
        transform=map_ax.transAxes,
        color=INK,
        lw=1.6,
        zorder=12,
        solid_capstyle="butt",
    )
    for tx in (sb_x0, sb_x1):
        map_ax.plot(
            [tx, tx],
            [sb_y - 0.012, sb_y + 0.012],
            transform=map_ax.transAxes,
            color=INK,
            lw=1.2,
            zorder=12,
        )
    map_ax.text(
        sb_x0,
        sb_y - 0.021,
        "0",
        transform=map_ax.transAxes,
        fontsize=7.5,
        ha="center",
        va="top",
        color=INK,
        zorder=12,
    )
    map_ax.text(
        sb_x1,
        sb_y - 0.021,
        f"{scale_km:.0f} km",
        transform=map_ax.transAxes,
        fontsize=7.5,
        ha="center",
        va="top",
        color=INK,
        zorder=12,
    )

    # Legend (lower-right white space)
    legend_handles = [
        Line2D([0], [0], color=BOUNDARY, lw=1.4, label="Planning section"),
        Line2D(
            [0],
            [0],
            marker="s",
            linestyle="",
            markersize=6.2,
            markerfacecolor=STATION_DARK,
            markeredgecolor="white",
            markeredgewidth=0.8,
            label=f"Station inside ({overall['stations_in_area']})",
        ),
        Line2D(
            [0],
            [0],
            marker="s",
            linestyle="",
            markersize=5.4,
            markerfacecolor="white",
            markeredgecolor=STATION_OUT,
            markeredgewidth=1.0,
            label="Neighbouring station",
        ),
        Patch(facecolor=GAP_COLOR, edgecolor="none", label=f"Gap > {GAP_KM:.1f} km"),
        Patch(
            facecolor="#F4A58E",
            edgecolor="#7F1D1D",
            hatch="////",
            linewidth=0.8,
            label=f"Severe > {SEVERE_KM:.1f} km",
        ),
    ]
    map_ax.legend(
        handles=legend_handles,
        loc="lower right",
        bbox_to_anchor=(0.988, 0.018),
        frameon=True,
        facecolor="white",
        edgecolor="#DDD9CF",
        framealpha=0.94,
        fontsize=7.4,
        labelspacing=0.55,
        handlelength=1.25,
        borderpad=0.65,
    )
    # Horizontal colour bar under the map
    cax = fig.add_axes([0.105, 0.080, 0.300, 0.012])
    cbar = fig.colorbar(mesh, cax=cax, orientation="horizontal")
    cbar.set_ticks([0, 1, 2, SEVERE_KM, 3, MAX_DIST_COLOR_KM])
    cbar.set_ticklabels(["0", "1", "2", "2.5", "3", "3.5"])
    cbar.ax.tick_params(labelsize=7.8, length=2.5, width=0.6, pad=2)
    cbar.outline.set_edgecolor("#D6D3CB")
    cbar.outline.set_linewidth(0.7)
    cbar.set_label(
        "Distance to nearest fire station (km, straight-line)",
        fontsize=8.5,
        color=MUTED,
        labelpad=6,
    )
    for tick_label, tick_value in zip(
        cbar.ax.get_xticklabels(), cbar.get_ticks()
    ):
        if np.isclose(tick_value, GAP_KM):
            tick_label.set_color("#9A3412")
            tick_label.set_fontweight("bold")
        elif np.isclose(tick_value, SEVERE_KM):
            tick_label.set_color(SEVERE_COLOR)
            tick_label.set_fontweight("bold")

    # ------------------------------------------------------------------
    # Panel B: cumulative coverage profile
    # ------------------------------------------------------------------
    b_x, b_w = 0.552, 0.418
    b_y, b_h = 0.660, 0.200
    draw_panel_heading(
        fig,
        b_x,
        0.902,
        "B",
        "Cumulative coverage profile",
        "Share of district area lying within each straight-line distance",
    )
    ax_b = fig.add_axes([b_x, b_y, b_w, b_h])
    curve_x = result["curve_x"]
    curve_y = result["curve_y"]

    ax_b.axvspan(GAP_KM, MAX_DIST_COLOR_KM, color="#FEE2E2", alpha=0.55, zorder=0)
    ax_b.fill_between(curve_x, curve_y, color="#99F6E4", alpha=0.35, zorder=1)
    ax_b.plot(curve_x, curve_y, color=TEAL, lw=2.3, zorder=3)
    ax_b.axvline(GAP_KM, color=GAP_COLOR, ls=(0, (4, 3)), lw=1.2, zorder=2)
    ax_b.axvline(SEVERE_KM, color=SEVERE_COLOR, ls=(0, (4, 3)), lw=1.2, zorder=2)

    for thresh, color, label in [
        (GAP_KM, GAP_COLOR, f"{overall['covered_2km']:.1f}%"),
        (SEVERE_KM, SEVERE_COLOR, f"{100 - overall['severe_share']:.1f}%"),
    ]:
        yv = float(np.interp(thresh, curve_x, curve_y))
        ax_b.scatter(
            [thresh],
            [yv],
            s=36,
            color=color,
            edgecolor="white",
            linewidth=1.0,
            zorder=4,
        )
        ax_b.annotate(
            label,
            (thresh, yv),
            xytext=(6, -12) if thresh == GAP_KM else (-6, -15),
            textcoords="offset points",
            fontsize=8.2,
            fontweight="bold",
            color=color,
            ha="left" if thresh == GAP_KM else "right",
            va="top",
            zorder=5,
            path_effects=[pe.withStroke(linewidth=2.2, foreground="white")],
        )

    ax_b.set_xlim(0, MAX_DIST_COLOR_KM)
    ax_b.set_ylim(0, 102)
    ax_b.set_xticks([0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5])
    ax_b.set_yticks([0, 25, 50, 75, 100])
    ax_b.set_xlabel("Straight-line distance threshold (km)", fontsize=8.8, labelpad=3)
    ax_b.set_ylabel("Area within threshold (%)", fontsize=8.8, labelpad=3)
    ax_b.tick_params(labelsize=7.9)
    ax_b.grid(axis="y", color=GRID, lw=0.7, ls="-", zorder=0)
    for side in ("top", "right"):
        ax_b.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax_b.spines[side].set_color("#CFCBC2")

    # Small summary box in the open lower-right corner
    summary_text = (
        f"Beyond {GAP_KM:.1f} km: {fmt_area(overall['gap_area'])} km² "
        f"({overall['gap_share']:.1f}%)\n"
        f"Beyond {SEVERE_KM:.1f} km: {fmt_area(overall['severe_area'])} km² "
        f"({overall['severe_share']:.1f}%)"
    )
    ax_b.text(
        0.975,
        0.075,
        summary_text,
        transform=ax_b.transAxes,
        ha="right",
        va="bottom",
        fontsize=7.8,
        color=INK,
        linespacing=1.35,
        bbox=dict(
            boxstyle="round,pad=0.45",
            facecolor="white",
            edgecolor="#E7C9B7",
            alpha=0.92,
            linewidth=0.8,
        ),
        zorder=6,
    )

    # ------------------------------------------------------------------
    # Panel C: gap burden by planning section
    # ------------------------------------------------------------------
    c_y, c_h = 0.379, 0.183
    draw_panel_heading(
        fig,
        b_x,
        0.604,
        "C",
        "Gap burden by planning section",
        "Share of section area beyond each threshold; station counts inside section",
    )
    ax_c = fig.add_axes([b_x, c_y, b_w, c_h])

    order = np.argsort([s["gap_share"] for s in section_stats])[::-1]
    ordered_stats = [section_stats[i] for i in order]
    y_pos = np.arange(len(ordered_stats))[::-1]
    bar_h = 0.31

    gap_vals = [s["gap_share"] for s in ordered_stats]
    severe_vals = [s["severe_share"] for s in ordered_stats]
    ax_c.barh(
        y_pos + bar_h / 2,
        gap_vals,
        height=bar_h,
        color=GAP_COLOR,
        edgecolor="none",
        label=f"> {GAP_KM:.1f} km",
        zorder=2,
    )
    ax_c.barh(
        y_pos - bar_h / 2,
        severe_vals,
        height=bar_h,
        color=SEVERE_COLOR,
        edgecolor="none",
        label=f"> {SEVERE_KM:.1f} km",
        zorder=2,
    )

    for y, gap_v, severe_v in zip(y_pos, gap_vals, severe_vals):
        ax_c.text(
            gap_v + 0.35,
            y + bar_h / 2,
            f"{gap_v:.1f}%",
            va="center",
            ha="left",
            fontsize=8.0,
            fontweight="bold",
            color="#9A3412",
        )
        ax_c.text(
            severe_v + 0.35,
            y - bar_h / 2,
            f"{severe_v:.1f}%",
            va="center",
            ha="left",
            fontsize=8.0,
            color=SEVERE_COLOR,
        )

    ax_c.set_yticks(y_pos)
    ax_c.set_yticklabels(
        [
            f"{s['short']} ({s['code']})\n"
            f"{fmt_area(s['area'])} km² · {s['stations_in']} stations"
            for s in ordered_stats
        ],
        fontsize=7.6,
        color=INK,
    )
    for tick in ax_c.get_yticklabels():
        tick.set_linespacing(1.15)

    ax_c.set_xlim(0, max(max(gap_vals) * 1.24, 12))
    ax_c.set_xlabel("Share of section area (%)", fontsize=8.8, labelpad=3)
    ax_c.tick_params(axis="x", labelsize=7.9)
    ax_c.grid(axis="x", color=GRID, lw=0.7, zorder=0)
    ax_c.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax_c.spines[side].set_visible(False)
    ax_c.spines["bottom"].set_color("#CFCBC2")
    ax_c.legend(
        loc="lower right",
        ncol=2,
        frameon=False,
        fontsize=7.8,
        handlelength=1.2,
        columnspacing=1.1,
        borderaxespad=0.2,
    )

    # ------------------------------------------------------------------
    # Panel D: priority gap-cluster table
    # ------------------------------------------------------------------
    d_y, d_h = 0.105, 0.174
    draw_panel_heading(
        fig,
        b_x,
        0.321,
        "D",
        "Priority gap clusters (> 2.0 km)",
        "Contiguous > 2 km grid-cell clusters, ranked by area",
    )
    ax_d = fig.add_axes([b_x, d_y, b_w, d_h])
    ax_d.set_xlim(0, 1)
    ax_d.set_ylim(0, 4.12)
    ax_d.axis("off")

    col_x = {
        "rank": 0.026,
        "name": 0.065,
        "area": 0.505,
        "core": 0.630,
        "max": 0.760,
        "nearest": 0.890,
    }
    header_y = 3.83
    header_style = dict(
        fontsize=6.9,
        color=MUTED,
        fontweight="bold",
        va="top",
    )
    ax_d.text(col_x["name"], header_y, "GAP POCKET (SECTION)", ha="left", **header_style)
    ax_d.text(col_x["area"], header_y, "AREA >2 km\n(km²)", ha="center", **header_style, linespacing=1.25)
    ax_d.text(col_x["core"], header_y, "CORE >2.5 km\n(km²)", ha="center", **header_style, linespacing=1.25)
    ax_d.text(col_x["max"], header_y, "MAX DIST.\n(km)", ha="center", **header_style, linespacing=1.25)
    ax_d.text(col_x["nearest"], header_y, "NEAREST\nSTATION", ha="center", **header_style, linespacing=1.25)

    ax_d.plot([0.0, 0.985], [3.48, 3.48], color="#CFCBC2", lw=0.9)

    row_y = [3.02, 2.24, 1.46, 0.68]
    for rank, (cluster, y) in enumerate(zip(clusters, row_y), start=1):
        ax_d.text(
            col_x["rank"],
            y + 0.03,
            str(rank),
            ha="center",
            va="center",
            fontsize=8.2,
            fontweight="bold",
            color="white",
            bbox=dict(
                boxstyle="circle,pad=0.30",
                facecolor=STATION_DARK,
                edgecolor="none",
            ),
        )
        ax_d.text(
            col_x["name"],
            y + 0.03,
            f"{cluster['label']} ({cluster['section_mix']})",
            ha="left",
            va="center",
            fontsize=9.3,
            fontweight="bold",
            color=INK,
        )
        ax_d.text(
            col_x["area"],
            y + 0.03,
            f"{cluster['area']:.1f}",
            ha="center",
            va="center",
            fontsize=9.3,
            color=INK,
        )
        ax_d.text(
            col_x["core"],
            y + 0.03,
            f"{cluster['core_area']:.1f}",
            ha="center",
            va="center",
            fontsize=9.3,
            color="#7F1D1D" if cluster["core_area"] >= 0.1 else MUTED,
        )
        max_color = (
            SEVERE_COLOR
            if cluster["max_dist"] >= 3.0
            else ("#C2410C" if cluster["max_dist"] >= 2.5 else "#92400E")
        )
        ax_d.text(
            col_x["max"],
            y + 0.03,
            f"{cluster['max_dist']:.2f}",
            ha="center",
            va="center",
            fontsize=9.3,
            fontweight="bold",
            color=max_color,
        )
        ax_d.text(
            col_x["nearest"],
            y + 0.03,
            " / ".join(cluster["near_ids"]),
            ha="center",
            va="center",
            fontsize=9.0,
            color=INK,
        )
        if rank < len(clusters):
            ax_d.plot(
                [0.0, 0.985],
                [y - 0.385, y - 0.385],
                color="#EAE6DD",
                lw=0.7,
            )

    # Small explanatory line under the table
    ax_d.text(
        0.0,
        -0.08,
        "Ranking mirrors the numbered markers on the map. Gap extent is area-based and excludes population / demand weighting.",
        fontsize=7.2,
        color=MUTED,
        ha="left",
        va="top",
    )

    # ------------------------------------------------------------------
    # Footer
    # ------------------------------------------------------------------
    fig.text(
        0.032,
        0.022,
        (
            "Source: Toronto fire stations (84) & Etobicoke York planning sections (3) · "
            "50 m area grid · nearest-station Euclidean distance."
        ),
        fontsize=7.25,
        color="#6B7280",
        ha="left",
        va="bottom",
    )
    fig.text(
        0.968,
        0.022,
        "Proxy: straight-line distance, not road travel time.",
        fontsize=7.25,
        color="#6B7280",
        ha="right",
        va="bottom",
    )

    return fig


def main():
    result = analyse()
    fig = make_figure(result)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_FILE, dpi=220, facecolor=PAPER)
    plt.close(fig)

    overall = result["overall"]
    print(f"Saved: {OUTPUT_FILE}")
    print(
        f"Study area: {overall['area']:.1f} km² | "
        f"stations inside: {overall['stations_in_area']} | "
        f">{GAP_KM:.1f} km: {overall['gap_share']:.1f}% "
        f"({overall['gap_area']:.1f} km²) | "
        f">{SEVERE_KM:.1f} km: {overall['severe_share']:.1f}% "
        f"({overall['severe_area']:.1f} km²)"
    )
    for stat in result["section_stats"]:
        print(
            f"  {stat['code']} {stat['short']}: {stat['area']:.1f} km², "
            f"{stat['stations_in']} stations, gap {stat['gap_share']:.1f}%, "
            f"severe {stat['severe_share']:.1f}%, max {stat['max']:.2f} km"
        )
    for i, cluster in enumerate(result["clusters"], start=1):
        print(
            f"  Gap {i} {cluster['label']} ({cluster['section_mix']}): "
            f"{cluster['area']:.2f} km² >2 km, core {cluster['core_area']:.2f} km² >2.5 km, "
            f"max {cluster['max_dist']:.2f} km, nearest {' / '.join(cluster['near_ids'])}"
        )


if __name__ == "__main__":
    main()
