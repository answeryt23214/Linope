#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Toronto Fire Services -- station locations & service-coverage analysis
======================================================================
Standalone program (numpy / scipy / matplotlib only -- no geopandas, no shapely).

Inputs
------
benchmark/datasets/Toronto_fire/etobicoke.geojson      study area (Etobicoke York planning district)
benchmark/datasets/Toronto_fire/fire_station.geojson   Toronto fire stations (city-wide, 84 points)

Output
------
pred_results/Fire_Service_Analysis.png   -- 4-panel analysis figure
Console report with coverage statistics, gaps and station service loads.

Method
------
1. GeoJSON geometries are projected from WGS-84 lon/lat to UTM zone 17N
   (metres -> kilometres) with the standard transverse-Mercator series.
2. The planning district is rasterised on a 75 m grid (~33 400 cells).
3. Straight-line distance from every cell centre to the nearest fire station
   (KD-tree over ALL 84 city stations -- mutual aid included) gives the
   service-distance surface.
4. Coverage is measured at several distance thresholds; 2.5 km is used as the
   primary service standard (proxy for the NFPA 1710 1.5-mile travel distance).
5. Contiguous cells beyond the standard are labelled as coverage gaps
   (8-connected components) and characterised by area, depth and nearest station.
6. A nearest-station (Voronoi) partition gives the service load of each station.
"""

from __future__ import annotations

import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from matplotlib.path import Path
from scipy import ndimage
from scipy.spatial import cKDTree

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DATASET_DIR = os.path.join("benchmark", "datasets", "Toronto_fire")
STUDY_FILE = os.path.join(DATASET_DIR, "etobicoke.geojson")
STATION_FILE = os.path.join(DATASET_DIR, "fire_station.geojson")
OUT_FILE = os.path.join("pred_results", "Fire_Service_Analysis.png")

GRID_RES_KM = 0.075           # 75 m analysis grid
PRIMARY_STANDARD_KM = 2.5     # service standard used to define gaps
SECONDARY_STANDARD_KM = 2.0   # tighter urban-response benchmark
ROAD_FACTOR = 1.3             # typical street-network detour factor
MIN_GAP_AREA_KM2 = 0.10       # ignore sliver gaps when reporting clusters

DIST_BINS = np.array([0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0])
DIST_COLORS = ["#1a9850", "#66bd63", "#a6d96a", "#d9ef8b",
               "#fee08b", "#fdae61", "#f46d43", "#d73027"]

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "axes.titlesize": 11,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "legend.fontsize": 8,
    "figure.dpi": 110,
    "hatch.color": "#7f0000",
    "hatch.linewidth": 0.6,
})


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #
def load_geojson(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def lonlat_to_utm_km(lon, lat, zone=17):
    """WGS-84 lon/lat (degrees) -> UTM zone (km). Standard TM series, ~mm accuracy."""
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    k0 = 0.9996

    lon = np.radians(np.asarray(lon, dtype=float))
    lat = np.radians(np.asarray(lat, dtype=float))
    lon0 = np.radians((zone - 1) * 6 - 180 + 3)

    ep2 = e2 / (1.0 - e2)
    sin_lat, cos_lat, tan_lat = np.sin(lat), np.cos(lat), np.tan(lat)

    N = a / np.sqrt(1.0 - e2 * sin_lat ** 2)
    T = tan_lat ** 2
    C = ep2 * cos_lat ** 2
    A = cos_lat * (lon - lon0)
    M = a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * lat
             - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * np.sin(2 * lat)
             + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * np.sin(4 * lat)
             - (35 * e2 ** 3 / 3072) * np.sin(6 * lat))

    x = k0 * N * (A + (1 - T + C) * A ** 3 / 6
                  + (5 - 18 * T + T ** 2 + 72 * C - 58 * ep2) * A ** 5 / 120) + 500000.0
    y = k0 * (M + N * tan_lat * (A ** 2 / 2 + (5 - T + 9 * C + 4 * C ** 2) * A ** 4 / 24
                                 + (61 - 58 * T + T ** 2 + 600 * C - 330 * ep2) * A ** 6 / 720))
    return x / 1000.0, y / 1000.0


def polygon_parts(geometry):
    """Return a list of polygons; each polygon is a list of rings [outer, hole, ...]."""
    gtype = geometry["type"]
    if gtype == "Polygon":
        return [geometry["coordinates"]]
    if gtype == "MultiPolygon":
        return geometry["coordinates"]
    raise ValueError(f"Unsupported geometry type: {gtype}")


def ring_area(ring):
    """Absolute shoelace area of a closed ring (km^2 if input in km)."""
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def project_ring(ring):
    x, y = lonlat_to_utm_km(ring[:, 0], ring[:, 1])
    return np.column_stack([x, y])


def ring_contains(rings, points):
    """Even-odd containment test (outer ring minus holes) for Nx2 points."""
    mask = Path(rings[0]).contains_points(points)
    for hole in rings[1:]:
        mask &= ~Path(hole).contains_points(points)
    return mask


def compass_bearing(dx, dy):
    """16-point compass label for an offset (east=+x, north=+y)."""
    names = ["E", "ENE", "NE", "NNE", "N", "NNW", "NW", "WNW",
             "W", "WSW", "SW", "SSW", "S", "SSE", "SE", "ESE"]
    ang = (np.degrees(np.arctan2(dy, dx)) + 360.0) % 360.0
    return names[int(((ang + 11.25) % 360.0) // 22.5)]


# --------------------------------------------------------------------------- #
# Data preparation
# --------------------------------------------------------------------------- #
def load_study_area():
    """Project the planning polygons; one record per polygon part."""
    data = load_geojson(STUDY_FILE)
    polygons = []
    for feat in data["features"]:
        props = feat["properties"]
        for part in polygon_parts(feat["geometry"]):
            outer = project_ring(np.asarray(part[0], dtype=float))
            holes = [project_ring(np.asarray(h, dtype=float)) for h in part[1:]]
            area = ring_area(outer) - sum(ring_area(h) for h in holes)
            polygons.append({
                "code": props.get("LCODE_NAME", "?"),
                "section": props.get("SECTION", "?"),
                "district": props.get("DISTRICT", "?"),
                "rings": [outer] + holes,
                "outer": outer,
                "area_km2": area,
            })
    return polygons


def load_stations():
    data = load_geojson(STATION_FILE)
    feats = data["features"]
    lon = np.array([f["geometry"]["coordinates"][0] for f in feats], dtype=float)
    lat = np.array([f["geometry"]["coordinates"][1] for f in feats], dtype=float)
    x, y = lonlat_to_utm_km(lon, lat)
    stations = {
        "name": [f["properties"].get("NAME", "") for f in feats],
        "address": [f["properties"].get("ADDRESS", "") for f in feats],
        "ward": [f["properties"].get("WARD_NAME", "") for f in feats],
        "municipality": [f["properties"].get("MUN_NAME", "") for f in feats],
        "x": x, "y": y,
        "lon": lon, "lat": lat,
    }
    stations["xy"] = np.column_stack([x, y])
    stations["short"] = [n.replace("FIRE STATION ", "").strip() for n in stations["name"]]
    return stations


# --------------------------------------------------------------------------- #
# Raster analysis
# --------------------------------------------------------------------------- #
def build_grid(polygons, res=GRID_RES_KM):
    all_pts = np.vstack([p["outer"] for p in polygons])
    xmin, ymin = all_pts.min(axis=0)
    xmax, ymax = all_pts.max(axis=0)
    nx = int(np.ceil((xmax - xmin) / res))
    ny = int(np.ceil((ymax - ymin) / res))

    xs = xmin + (np.arange(nx) + 0.5) * res          # cell centres (km)
    ys = ymin + (np.arange(ny) + 0.5) * res
    XX, YY = np.meshgrid(xs, ys)
    pts = np.column_stack([XX.ravel(), YY.ravel()])

    inside = np.zeros(ny * nx, dtype=bool)
    poly_id = np.full(ny * nx, -1, dtype=int)
    for i, poly in enumerate(polygons):
        m = ring_contains(poly["rings"], pts)
        poly_id[m & (poly_id < 0)] = i
        inside |= m

    return {"res": res, "xs": xs, "ys": ys, "XX": XX, "YY": YY, "pts": pts,
            "inside": inside.reshape(ny, nx), "poly_id": poly_id.reshape(ny, nx),
            "xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax}


def distance_surface(grid, station_xy):
    """Straight-line distance (km) from every cell to its nearest station."""
    tree = cKDTree(station_xy)
    dist, nearest = tree.query(grid["pts"])
    shape = grid["inside"].shape
    return dist.reshape(shape), nearest.reshape(shape)


def section_stats(polygons, grid, dist, thresholds):
    """Coverage statistics aggregated by planning-section code (EY_C / EY_S / EY_E)."""
    codes = []
    for p in polygons:
        if p["code"] not in codes:
            codes.append(p["code"])

    rows = []
    for code in codes:
        pids = [i for i, p in enumerate(polygons) if p["code"] == code]
        sel = np.isin(grid["poly_id"], pids) & grid["inside"]
        d = dist[sel]
        rows.append({
            "code": code,
            "section": polygons[pids[0]]["section"],
            "area_km2": float(sum(polygons[i]["area_km2"] for i in pids)),
            "raster_area_km2": float(sel.sum() * grid["res"] ** 2),
            "mean_km": float(d.mean()),
            "median_km": float(np.median(d)),
            "p95_km": float(np.percentile(d, 95)),
            "max_km": float(d.max()),
            "covered": {t: float(100.0 * (d <= t).mean()) for t in thresholds},
        })
    return rows


def gap_clusters(grid, dist, nearest, stations, threshold):
    """Connected components of cells beyond `threshold` km (8-connectivity)."""
    gap = grid["inside"] & (dist > threshold)
    labels, n = ndimage.label(gap, structure=np.ones((3, 3)))
    res = grid["res"]
    cx0, cy0 = grid["xmin"], grid["ymin"]
    d_cx = (grid["xmax"] + grid["xmin"]) / 2.0
    d_cy = (grid["ymax"] + grid["ymin"]) / 2.0

    clusters = []
    for k in range(1, n + 1):
        sel = labels == k
        area = sel.sum() * res * res
        if area < MIN_GAP_AREA_KM2:
            continue
        rr, cc = np.nonzero(sel)
        gx, gy = grid["xs"][cc], grid["ys"][rr]
        dvals = dist[sel]
        ws = dvals / dvals.sum()
        i_worst = int(np.argmax(dvals))
        st_idx = int(nearest[rr[i_worst], cc[i_worst]])
        clusters.append({
            "area_km2": float(area),
            "cx": float(gx.mean()), "cy": float(gy.mean()),
            "wx": float((gx * ws).sum()), "wy": float((gy * ws).sum()),
            "max_km": float(dvals.max()),
            "mean_km": float(dvals.mean()),
            "station": stations["short"][st_idx],
            "station_address": stations["address"][st_idx],
            "bearing": compass_bearing(gx.mean() - d_cx, gy.mean() - d_cy),
            "dist_from_center_km": float(np.hypot(gx.mean() - d_cx, gy.mean() - d_cy)),
        })
    clusters.sort(key=lambda c: -c["area_km2"])
    return clusters, float(gap.sum() * res * res)


def station_service_load(grid, nearest):
    """Nearest-station (Voronoi) partition clipped to the study area."""
    res = grid["res"]
    load = {}
    for k in np.unique(nearest[grid["inside"]]):
        k = int(k)
        load[k] = float(((nearest == k) & grid["inside"]).sum() * res * res)
    return load


def station_gap_load(grid, nearest, dist):
    """Area assigned to each station that lies beyond the primary standard."""
    res = grid["res"]
    out = {}
    mask = grid["inside"] & (dist > PRIMARY_STANDARD_KM)
    for k in np.unique(nearest[mask]):
        k = int(k)
        out[k] = float(((nearest == k) & mask).sum() * res * res)
    return out


# --------------------------------------------------------------------------- #
# Reporting
# --------------------------------------------------------------------------- #
def print_report(ctx):
    g, st, polys = ctx["grid"], ctx["stations"], ctx["polygons"]
    total_area = sum(p["area_km2"] for p in polys)
    in_area = g["inside"].sum() * g["res"] ** 2
    d = ctx["dist_in"]

    print("=" * 78)
    print("TORONTO FIRE SERVICES -- SERVICE COVERAGE ANALYSIS")
    print("Study area: Etobicoke York planning district")
    print("=" * 78)
    print(f"District polygons     : {len(polys)} "
          f"({', '.join(p['code'] + ' ' + p['section'] for p in polys)})")
    print(f"Study area            : {total_area:8.2f} km2 (vector) / {in_area:8.2f} km2 (raster)")
    print(f"Grid                  : {g['res'] * 1000:.0f} m cells, "
          f"{int(g['inside'].sum()):,} cells inside the district")
    print(f"Fire stations (city)  : {len(st['name'])}")
    print(f"  inside district     : {ctx['n_inside']}")
    print(f"  serving the district: {ctx['n_serving']} "
          f"({ctx['n_serving'] - ctx['n_inside']} mutual-aid stations outside)")
    print(f"Station density       : {ctx['n_inside'] / (total_area / 100.0):.1f} stations / 100 km2")
    print(f"Mutual-aid edge area  : {ctx['mutual_aid_area']:.2f} km2 "
          f"({100 * ctx['mutual_aid_area'] / in_area:.1f}% of the district)")
    print()
    print("-- Distance to nearest fire station ------------------------------------")
    print(f"  mean {d.mean():.2f} km | median {np.median(d):.2f} km | "
          f"p90 {np.percentile(d, 90):.2f} km | p95 {np.percentile(d, 95):.2f} km | "
          f"max {d.max():.2f} km")
    print()
    print("-- Coverage by threshold (share of district area inside the distance) ----")
    for t in ctx["thresholds"]:
        pct = 100.0 * (d <= t).mean()
        print(f"  <= {t:4.2f} km straight-line : {pct:6.1f}%  ({pct / 100 * in_area:6.1f} km2)"
              f"   [~{t * ROAD_FACTOR:.1f} km road at x{ROAD_FACTOR} detour]")
    print()
    print("-- Coverage by planning section ----------------------------------------")
    print(f"  {'section':<18}{'area km2':>10}{'mean km':>10}{'max km':>9}"
          f"{'<=2.0':>9}{'<=2.5':>9}{'<=3.0':>9}")
    for r in ctx["sections"]:
        print(f"  {r['code'] + ' ' + r['section'].replace(' Section', ''):<18}"
              f"{r['area_km2']:>10.2f}{r['mean_km']:>10.2f}{r['max_km']:>9.2f}"
              f"{r['covered'][2.0]:>8.1f}%{r['covered'][2.5]:>8.1f}%{r['covered'][3.0]:>8.1f}%")
    print(f"  {'DISTRICT TOTAL':<18}{total_area:>10.2f}{d.mean():>10.2f}{d.max():>9.2f}"
          f"{100 * (d <= 2.0).mean():>8.1f}%{100 * (d <= 2.5).mean():>8.1f}%"
          f"{100 * (d <= 3.0).mean():>8.1f}%")
    print()
    for thr, label in ((PRIMARY_STANDARD_KM, "PRIMARY standard"),
                       (SECONDARY_STANDARD_KM, "tighter benchmark")):
        cl = ctx["clusters"][thr]
        gap_area = ctx["gap_areas"][thr]
        print(f"-- Coverage gaps beyond {thr:.1f} km ({label}) " + "-" * 20)
        print(f"  total gap area {gap_area:.2f} km2 = {100 * gap_area / in_area:.2f}% "
              f"of the district; {len(cl)} cluster(s) >= {MIN_GAP_AREA_KM2} km2")
        for i, c in enumerate(cl[:5], 1):
            print(f"   G{i}: {c['area_km2']:5.2f} km2 | worst point {c['max_km']:.2f} km from "
                  f"Station {c['station']} ({c['station_address']}) | "
                  f"{c['bearing']} sector, {c['dist_from_center_km']:.1f} km from district centre")
        print()
    print("-- Station service load (nearest-station partition, top 10) -------------")
    for name, area, inside_flag, gap_area in ctx["load_rows"][:10]:
        print(f"  {name:<20} {area:6.2f} km2"
              f"   gap share {gap_area:5.2f} km2"
              f"   {'in-district' if inside_flag else 'mutual aid (outside district)'}")
    print()
    print(f"Figure saved to: {OUT_FILE}")
    print("=" * 78)


# --------------------------------------------------------------------------- #
# Label placement helper
# --------------------------------------------------------------------------- #
def choose_label_point(sel, edt, dist, gap_pts, xs, ys, penalty=1.0, clearance=1.8):
    """Pick a text anchor inside `sel`: interior, but away from stations / gaps."""
    score = np.where(sel, edt - penalty * np.maximum(0.0, clearance - dist), -9.0)
    rr, cc = np.nonzero(sel)
    cx, cy = xs[cc], ys[rr]
    keep = np.ones(rr.size, dtype=bool)
    for gx, gy in gap_pts:
        keep &= np.hypot(cx - gx, cy - gy) > 2.2
    if not keep.any():
        keep[:] = True
    rr, cc = rr[keep], cc[keep]
    idx = int(np.argmax(score[rr, cc]))
    return float(xs[cc[idx]]), float(ys[rr[idx]])


# --------------------------------------------------------------------------- #
# Visualisation
# --------------------------------------------------------------------------- #
def make_figure(ctx):
    g = ctx["grid"]
    dist = ctx["dist"]
    inside = g["inside"]
    stations = ctx["stations"]
    res = g["res"]

    xmin, ymin = g["xmin"], g["ymin"]          # local km coordinates
    XX = g["XX"] - xmin
    YY = g["YY"] - ymin
    xs_rel = g["xs"] - xmin
    ys_rel = g["ys"] - ymin
    width, height = g["xmax"] - xmin, g["ymax"] - ymin
    sx = stations["x"] - xmin
    sy = stations["y"] - ymin

    fig = plt.figure(figsize=(18.5, 12.2))
    gs = fig.add_gridspec(3, 2, width_ratios=[1.05, 1.0],
                          left=0.048, right=0.978, top=0.882, bottom=0.062,
                          wspace=0.16, hspace=0.52)

    total_area = sum(p["area_km2"] for p in ctx["polygons"])
    fig.suptitle("Toronto Fire Services — Service Coverage Analysis of the Etobicoke York Planning District",
                 fontsize=17, fontweight="bold", y=0.985)
    fig.text(0.5, 0.945,
             f"{len(ctx['sections'])} planning sections · {total_area:.1f} km² · "
             f"{ctx['n_inside']} in-district stations + {ctx['n_serving'] - ctx['n_inside']} mutual-aid stations "
             f"({ctx['mutual_aid_area']:.1f} km² of the district edge) · "
             f"75 m grid · straight-line distance ≈ road distance / {ROAD_FACTOR} (UTM 17N)",
             ha="center", fontsize=11, color="#333333")

    # ================================================================== MAP ==
    ax = fig.add_subplot(gs[:, 0])
    cmap = ListedColormap(DIST_COLORS)
    norm = BoundaryNorm(DIST_BINS, cmap.N)
    dist_disp = np.ma.masked_where(~inside, dist)
    mesh = ax.pcolormesh(XX, YY, dist_disp, cmap=cmap, norm=norm,
                         shading="nearest", zorder=1)

    ax.contour(XX, YY, dist_disp, levels=[1.0], colors=["#0b2545"],
               linewidths=0.9, linestyles=":", zorder=3, alpha=0.85)
    ax.contour(XX, YY, dist_disp, levels=[PRIMARY_STANDARD_KM], colors=["#08306b"],
               linewidths=1.8, linestyles="--", zorder=3)

    for poly in ctx["polygons"]:
        outer = poly["outer"] - np.array([xmin, ymin])
        ax.plot(outer[:, 0], outer[:, 1], color="#111111", lw=1.1, zorder=5)
        for hole in poly["rings"][1:]:
            hole = hole - np.array([xmin, ymin])
            ax.plot(hole[:, 0], hole[:, 1], color="#111111", lw=0.8, zorder=5)

    # hatched coverage gaps
    gap_mask = (inside & (dist > PRIMARY_STANDARD_KM)).astype(float)
    gap_plot = np.ma.masked_where(gap_mask < 0.5, gap_mask)
    ax.contourf(XX, YY, gap_plot, levels=[0.5, 1.5], colors=["#f2b3ad"], alpha=0.8, zorder=2)
    ax.contourf(XX, YY, gap_plot, levels=[0.5, 1.5], colors="none", hatches=["////"], zorder=4)

    # stations (only those that serve the district)
    serving_idx = ctx["serving_idx"]
    for k in sorted(serving_idx):
        is_in = bool(ctx["station_inside"][k])
        ax.scatter(sx[k], sy[k], marker="^" if is_in else "s",
                   s=95 if is_in else 70,
                   c="#c1121f" if is_in else "#6a3d9a",
                   edgecolors="white", linewidths=0.9, zorder=8)
        ax.annotate(stations["short"][k], (sx[k], sy[k]), textcoords="offset points",
                    xytext=(5, 4), fontsize=6.8, color="#111111", zorder=9,
                    fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.10", fc="white", ec="none", alpha=0.55))

    # ---- map furniture first, so that text callouts can avoid it ----
    ax.set_xlim(-0.3, width + 0.3)
    ax.set_ylim(-0.3, height + 0.3)
    ax.set_aspect("equal")
    ax.set_xlabel("UTM 17N easting offset (km)")
    ax.set_ylabel("UTM 17N northing offset (km)")
    ax.set_title("A · Nearest-station service distance, station network and coverage gaps",
                 loc="left")
    ax.grid(True, ls=":", lw=0.4, color="white", alpha=0.65, zorder=0.5)

    # scale bar (lower left, outside the district)
    bar_x, bar_y = 0.6, 0.65
    ax.add_patch(Rectangle((bar_x, bar_y), 5.0, 0.22, fc="#111111", ec="#111111", zorder=11))
    ax.add_patch(Rectangle((bar_x, bar_y), 2.5, 0.22, fc="white", ec="#111111", zorder=11))
    ax.text(bar_x + 2.5, bar_y + 0.42, "0        2.5        5 km",
            fontsize=7.5, ha="center", va="bottom", zorder=11)
    # north arrow (lower right, outside the district)
    ax.annotate("N", xy=(width - 1.3, 2.6), xytext=(width - 1.3, 0.7),
                ha="center", fontsize=10, fontweight="bold",
                arrowprops=dict(arrowstyle="-|>", color="#111111", lw=1.6), zorder=11)

    legend_handles = [
        Line2D([0], [0], marker="^", color="none", markerfacecolor="#c1121f",
               markeredgecolor="white", markersize=10,
               label=f"Fire station inside district ({ctx['n_inside']})"),
        Line2D([0], [0], marker="s", color="none", markerfacecolor="#6a3d9a",
               markeredgecolor="white", markersize=8.5,
               label=f"Mutual-aid station outside ({ctx['n_serving'] - ctx['n_inside']})"),
        Line2D([0], [0], color="#08306b", ls="--", lw=1.8,
               label=f"{PRIMARY_STANDARD_KM:.1f} km service standard"),
        Line2D([0], [0], color="#0b2545", ls=":", lw=1.2, label="1.0 km distance ring"),
        Patch(facecolor="#f2b3ad", edgecolor="#7f0000", hatch="////",
              label=f"Coverage gap (> {PRIMARY_STANDARD_KM:.1f} km)"),
    ]
    leg = ax.legend(handles=legend_handles, loc="upper right", framealpha=0.95,
                    edgecolor="#888888", borderpad=0.6, labelspacing=0.55)

    # ---- section labels (aggregated per planning section) ----
    gap_pts = [(c["cx"] - xmin, c["cy"] - ymin)
               for c in ctx["clusters"][PRIMARY_STANDARD_KM]]
    label_texts = []
    for row in ctx["sections"]:
        pids = [i for i, p in enumerate(ctx["polygons"]) if p["code"] == row["code"]]
        main = max(pids, key=lambda i: ctx["polygons"][i]["area_km2"])
        for pid in pids:
            sel = g["poly_id"] == pid
            edt = ndimage.distance_transform_edt(sel) * res
            lx, ly = choose_label_point(sel, edt, dist, gap_pts, xs_rel, ys_rel)
            if pid == main:
                txt_obj = ax.text(
                    lx, ly,
                    f"{row['code']} · {row['section'].replace(' Section', '')}\n"
                    f"{row['area_km2']:.0f} km² · mean {row['mean_km']:.2f} km",
                    ha="center", va="center", fontsize=7.8, color="#0b2545",
                    fontweight="bold", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.30", fc="white", ec="#0b2545",
                              lw=0.8, alpha=0.90))
            else:
                txt_obj = ax.text(
                    lx, ly, row["code"], ha="center", va="center", fontsize=7.5,
                    color="#0b2545", fontweight="bold", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.20", fc="white", ec="#0b2545",
                              lw=0.6, alpha=0.85))
            label_texts.append(txt_obj)

    # ---- gap callouts: create, measure real text boxes, then reposition ----
    top_gaps = ctx["clusters"][PRIMARY_STANDARD_KM][:3]
    callouts = []
    for i, c in enumerate(top_gaps, 1):
        gx, gy = c["cx"] - xmin, c["cy"] - ymin
        ann = ax.annotate(
            f"GAP G{i} · {c['area_km2']:.1f} km²\n"
            f"max {c['max_km']:.2f} km — Stn {c['station']}",
            xy=(gx, gy), xytext=(gx + 3.4, gy + 3.0),
            fontsize=7.4, color="#7f0000", fontweight="bold", zorder=10,
            ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.30", fc="#fff5f4", ec="#b2182b", lw=1.0),
            arrowprops=dict(arrowstyle="->", color="#b2182b", lw=1.4,
                            shrinkA=4, shrinkB=3,
                            connectionstyle="arc3,rad=0.12"))
        callouts.append((ann, gx, gy, c))

    fig.canvas.draw()                      # needed to measure rendered text boxes
    renderer = fig.canvas.get_renderer()
    inv = ax.transData.inverted()

    def data_bbox(artist):
        bb = artist.get_window_extent(renderer)
        (x0, y0), (x1, y1) = inv.transform([(bb.x0, bb.y0), (bb.x1, bb.y1)])
        return (min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1))

    def boxes_overlap(a, b, margin=0.15):
        return not (a[1] + margin < b[0] or b[1] + margin < a[0]
                    or a[3] + margin < b[2] or b[3] + margin < a[2])

    # obstacle rectangles: station markers + their number tags, section labels,
    # legend, scale bar, north arrow
    obstacles = []
    for k in serving_idx:
        obstacles.append((sx[k] - 0.35, sx[k] + 1.00, sy[k] - 0.32, sy[k] + 0.48))
    for t in label_texts:
        obstacles.append(data_bbox(t))
    obstacles.append(data_bbox(leg))
    obstacles.append((0.30, 6.10, 0.30, 1.55))                    # scale bar
    obstacles.append((width - 2.10, width - 0.55, 0.30, 3.10))     # north arrow

    offsets = [(3.8, 2.8), (3.8, -2.8), (-3.8, 2.8), (-3.8, -2.8),
               (0.0, 3.4), (0.0, -3.4), (5.4, 2.4), (5.4, -2.4),
               (-5.4, 2.4), (-5.4, -2.4), (7.2, 0.0), (-7.2, 0.0),
               (6.6, 3.8), (6.6, -3.8), (-6.6, 3.8), (-6.6, -3.8),
               (9.0, 2.0), (9.0, -2.0), (-9.0, 2.0), (-9.0, -2.0)]
    placed_boxes = []
    for ann, gx, gy, c in callouts:
        b0 = data_bbox(ann)
        hw, hh = (b0[1] - b0[0]) / 2.0, (b0[3] - b0[2]) / 2.0
        chosen = None
        for require_inside in (True, False):
            for dx, dy in offsets:
                tx, ty = gx + dx, gy + dy
                box = (tx - hw, tx + hw, ty - hh, ty + hh)
                if (box[0] < 0.2 or box[1] > width - 0.2
                        or box[2] < 0.2 or box[3] > height - 0.2):
                    continue
                if any(boxes_overlap(box, o) for o in obstacles):
                    continue
                if any(boxes_overlap(box, o) for o in placed_boxes):
                    continue
                if require_inside and not ctx["inside_of"](tx + xmin, ty + ymin):
                    continue
                chosen = (tx, ty, box)
                break
            if chosen is not None:
                break
        if chosen is None:                 # last resort: keep initial position
            tx = min(max(gx + 3.4, 0.5 + hw), width - 0.5 - hw)
            ty = min(max(gy + 3.0, 0.5 + hh), height - 0.5 - hh)
            chosen = (tx, ty, (tx - hw, tx + hw, ty - hh, ty + hh))
        ann.set_position((chosen[0], chosen[1]))
        placed_boxes.append(chosen[2])

    cb = fig.colorbar(mesh, ax=ax, orientation="horizontal", fraction=0.032,
                      pad=0.055, aspect=42, ticks=DIST_BINS)
    cb.set_label("Straight-line distance to nearest fire station (km)", fontsize=9)
    cb.ax.tick_params(labelsize=8)

    # ==================================================== B: COVERAGE PROFILE ==
    ax_cov = fig.add_subplot(gs[0, 1])
    d = np.sort(ctx["dist_in"])
    cum = 100.0 * np.arange(1, d.size + 1) / d.size
    ax_cov.fill_between(d, cum, color="#9ecae1", alpha=0.55, zorder=1)
    ax_cov.plot(d, cum, color="#08519c", lw=2.4, zorder=3,
                label="Cumulative share of district area")

    thr_style = ((2.0, "#e08214", ":"), (2.5, "#b2182b", "--"), (3.0, "#1a9850", ":"))
    handles = [Line2D([0], [0], color="#08519c", lw=2.4,
                      label="Cumulative share of district area")]
    for t, col, ls in thr_style:
        pct = 100.0 * (d <= t).mean()
        ax_cov.axvline(t, color=col, ls=ls, lw=1.6, zorder=2)
        ax_cov.plot([], [], color=col, ls=ls, lw=1.6,
                    label=f"≤ {t:.1f} km  →  {pct:.1f}% covered"
                          + ("  (standard)" if abs(t - PRIMARY_STANDARD_KM) < 1e-9 else ""))
        handles.append(Line2D([0], [0], color=col, ls=ls, lw=1.6,
                              label=f"≤ {t:.1f} km  →  {pct:.1f}% covered"
                                    + ("  (standard)" if abs(t - PRIMARY_STANDARD_KM) < 1e-9 else "")))
    ax_cov.set_xlim(0, max(3.9, d.max() + 0.2))
    ax_cov.set_ylim(0, 103)
    ax_cov.set_xlabel("Straight-line distance to nearest station (km)")
    ax_cov.set_ylabel("Share of district area covered (%)")
    ax_cov.set_title("B · Coverage profile", loc="left", pad=40)
    ax_cov.grid(True, ls=":", lw=0.5, alpha=0.6)
    ax_cov.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 1.005),
                  ncol=2, frameon=False, handlelength=1.6, columnspacing=1.6, fontsize=8)

    txt = (f"mean   {ctx['dist_in'].mean():.2f} km\n"
           f"median {np.median(ctx['dist_in']):.2f} km\n"
           f"p95    {np.percentile(ctx['dist_in'], 95):.2f} km\n"
           f"max    {ctx['dist_in'].max():.2f} km")
    ax_cov.text(0.025, 0.96, txt, transform=ax_cov.transAxes, ha="left", va="top",
                fontsize=8.2, family="monospace",
                bbox=dict(boxstyle="round,pad=0.4", fc="#f7fbff", ec="#6baed6", alpha=0.95))

    ax_ins = ax_cov.inset_axes([0.63, 0.12, 0.34, 0.36])
    ax_ins.hist(ctx["dist_in"], bins=np.arange(0, d.max() + 0.25, 0.25),
                color="#4292c6", edgecolor="white", lw=0.4)
    ax_ins.set_title("area distribution (bins of 0.25 km)", fontsize=7.0)
    ax_ins.tick_params(labelsize=6.4)
    ax_ins.set_yticks([])
    for sp in ("top", "right", "left"):
        ax_ins.spines[sp].set_visible(False)

    # =================================================== C: SECTION SUMMARY ==
    ax_sec = fig.add_subplot(gs[1, 1])
    rows = ctx["sections"]
    labels = [f"{r['code']}\n{r['section'].replace(' Section', '')}\n{r['area_km2']:.0f} km²"
              for r in rows]
    labels.append(f"District\nTOTAL\n{total_area:.0f} km²")
    thr_list = [2.0, 2.5, 3.0]
    colors = ["#fdae61", "#b2182b", "#1a9850"]
    x = np.arange(len(labels))
    w = 0.26
    for j, (t, col) in enumerate(zip(thr_list, colors)):
        vals = [r["covered"][t] for r in rows] + [100.0 * (ctx["dist_in"] <= t).mean()]
        bars = ax_sec.bar(x + (j - 1) * w, vals, width=w, color=col,
                          edgecolor="white", lw=0.6, label=f"≤ {t:.1f} km")
        for b, v in zip(bars, vals):
            ax_sec.text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.0f}",
                        ha="center", va="bottom", fontsize=7.2, color="#222222")
    for xi, r in zip(x[:-1], rows):
        ax_sec.text(xi, 5, f"mean {r['mean_km']:.2f} km", ha="center", fontsize=7.4,
                    color="white", fontweight="bold")
    ax_sec.text(x[-1], 5, f"mean {ctx['dist_in'].mean():.2f} km", ha="center", fontsize=7.4,
                color="white", fontweight="bold")
    ax_sec.set_xticks(x)
    ax_sec.set_xticklabels(labels, fontsize=8)
    ax_sec.set_ylim(0, 112)
    ax_sec.set_ylabel("Area covered (%)")
    ax_sec.set_title("C · Coverage by planning section", loc="left", pad=22)
    ax_sec.legend(loc="lower center", bbox_to_anchor=(0.5, 1.005), ncol=3,
                  frameon=False, handlelength=1.4, columnspacing=1.4)
    ax_sec.grid(True, axis="y", ls=":", lw=0.5, alpha=0.6)

    # ==================================================== D: STATION LOADS ==
    ax_st = fig.add_subplot(gs[2, 1])
    top = ctx["load_rows"][:12]
    names = [n.replace("FIRE STATION ", "Stn ") for n, _, _, _ in top][::-1]
    areas = [a for _, a, _, _ in top][::-1]
    gaps_a = [ga for _, _, _, ga in top][::-1]
    inner = [a - ga for a, ga in zip(areas, gaps_a)]

    ypos = np.arange(len(names))
    b1 = ax_st.barh(ypos, inner, color="#c1121f", edgecolor="white", lw=0.6,
                    height=0.72, label="Area within 2.5 km of the station")
    b2 = ax_st.barh(ypos, gaps_a, left=inner, color="#f2b3ad", edgecolor="#7f0000",
                    hatch="////", lw=0.6, height=0.72,
                    label="Area beyond 2.5 km (gap contribution)")
    for b, a, ga in zip(b1, areas, gaps_a):
        y = b.get_y() + b.get_height() / 2
        lbl = f"{a:.1f}" + (f"  ({ga:.1f} in gap)" if ga >= 0.1 else "")
        ax_st.text(a + 0.25, y, lbl, va="center", fontsize=7.3,
                   color="#7f0000" if ga >= 0.1 else "#222222")

    ax_st.set_yticks(ypos)
    ax_st.set_yticklabels(names, fontsize=8)
    ax_st.set_xlabel("District area served (km², nearest-station partition)")
    ax_st.set_xlim(0, max(areas) * 1.80)
    ax_st.set_title("D · Station service load and gap contribution", loc="left", pad=22)
    ax_st.grid(True, axis="x", ls=":", lw=0.5, alpha=0.6)
    ax_st.legend(loc="lower right", framealpha=0.93, fontsize=7.6)

    cl = ctx["clusters"][PRIMARY_STANDARD_KM][:3]
    lines = [f"Coverage gaps beyond {PRIMARY_STANDARD_KM:.1f} km"]
    for i, c in enumerate(cl, 1):
        lines.append(f"G{i}  {c['area_km2']:.1f} km² · max {c['max_km']:.2f} km · "
                     f"{c['bearing']} · Stn {c['station']}")
    lines.append(f"total {ctx['gap_areas'][PRIMARY_STANDARD_KM]:.1f} km² "
                 f"({100 * ctx['gap_areas'][PRIMARY_STANDARD_KM] / ctx['in_area_km2']:.1f}% of district)")
    ax_st.text(0.988, 0.975, "\n".join(lines), transform=ax_st.transAxes,
               ha="right", va="top", fontsize=7.5, color="#7f0000",
               bbox=dict(boxstyle="round,pad=0.38", fc="#fff5f4", ec="#b2182b", alpha=0.95))

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    fig.savefig(OUT_FILE, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def ring_contains_union(polygons, points):
    mask = np.zeros(len(points), dtype=bool)
    for poly in polygons:
        mask |= ring_contains(poly["rings"], points)
    return mask


def main():
    polygons = load_study_area()
    stations = load_stations()
    grid = build_grid(polygons)

    dist, nearest = distance_surface(grid, stations["xy"])
    st_inside = ring_contains_union(polygons, stations["xy"])

    load = station_service_load(grid, nearest)
    gap_load = station_gap_load(grid, nearest, dist)

    serving = sorted(load.items(), key=lambda kv: -kv[1])
    load_rows = [(stations["name"][k], a, bool(st_inside[k]), gap_load.get(k, 0.0))
                 for k, a in serving]
    mutual_aid_area = float(sum(a for k, a in serving if not st_inside[k]))

    thresholds = [1.0, 1.5, 2.0, 2.5, 3.0, 4.0]
    sections = section_stats(polygons, grid, dist, thresholds)

    clusters, gap_areas = {}, {}
    for t in (PRIMARY_STANDARD_KM, SECONDARY_STANDARD_KM):
        clusters[t], gap_areas[t] = gap_clusters(grid, dist, nearest, stations, t)

    def inside_of(x, y):
        return bool(ring_contains_union(polygons, np.array([[x, y]]))[0])

    ctx = {
        "inside_of": inside_of,
        "polygons": polygons,
        "stations": stations,
        "grid": grid,
        "dist": dist,
        "nearest": nearest,
        "dist_in": dist[grid["inside"]],
        "station_inside": st_inside,
        "n_inside": int(st_inside.sum()),
        "n_serving": len(load),
        "serving_idx": {k for k, _ in serving},
        "mutual_aid_area": mutual_aid_area,
        "thresholds": thresholds,
        "sections": sections,
        "clusters": clusters,
        "gap_areas": gap_areas,
        "load_rows": load_rows,
        "in_area_km2": float(grid["inside"].sum() * grid["res"] ** 2),
    }

    print_report(ctx)
    make_figure(ctx)


if __name__ == "__main__":
    main()
