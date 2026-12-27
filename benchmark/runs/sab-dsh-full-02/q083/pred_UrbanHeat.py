#!/usr/bin/env python3
"""
Urban heat island analysis with ordinary Kriging interpolation.

The program:
  1. Loads point air-temperature samples and census block-group polygons.
  2. Fits an empirical/parametric semivariogram and performs ordinary Kriging
     over a regular grid covering the city.
  3. Computes the mean interpolated temperature inside every census block group.
  4. Uses the elderly demographic attributes (65+ population and density) to
     enhance the visualization (proportional symbols, elder-density map, and
     bivariate heat/exposure relationship).
  5. Saves the final figure to pred_results/interpolated_urban_heat.png.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.colors import Normalize, LogNorm
from matplotlib.patches import Patch
from matplotlib.lines import Line2D
from scipy.optimize import curve_fit
from scipy.spatial.distance import pdist, squareform

warnings.filterwarnings("ignore")

# ----------------------------------------------------------------------------
# Paths
# ----------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "UrbanHeat"
TEMP_PATH = DATA_DIR / "Temperature.geojson"
BLOCK_PATH = DATA_DIR / "block.geojson"
OUT_DIR = ROOT / "pred_results"
OUT_PATH = OUT_DIR / "interpolated_urban_heat.png"


# ----------------------------------------------------------------------------
# Data loading helpers
# ----------------------------------------------------------------------------
def load_geojson(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def extract_temperature_points(temp_fc: dict):
    """Return projected x/y coordinates and temperature values (deg F)."""
    xs, ys, vals = [], [], []
    for feat in temp_fc["features"]:
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        props = feat.get("properties", {})
        val = props.get("TemperatureF")
        if val is None:
            val = props.get("Temperature")
        if val is None:
            continue
        coords = geom.get("coordinates")
        if coords is not None and len(coords) >= 2:
            x, y = float(coords[0]), float(coords[1])
        else:
            lon = props.get("LONGITUDE")
            lat = props.get("LATITUDE")
            if lon is None or lat is None:
                continue
            x, y = float(lon), float(lat)
        xs.append(x)
        ys.append(y)
        vals.append(float(val))
    return np.asarray(xs), np.asarray(ys), np.asarray(vals)


def geometry_polygons(geom: dict):
    """Return exterior rings (list of coordinate arrays) for Polygon/MultiPolygon."""
    if geom is None:
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    polygons = []
    if gtype == "Polygon":
        polygons = [coords]
    elif gtype == "MultiPolygon":
        polygons = list(coords)
    rings = []
    for poly in polygons:
        if not poly:
            continue
        ring = np.asarray(poly[0], dtype=float)
        if ring.ndim == 2 and len(ring) >= 4:
            rings.append(ring)
    return rings


def ring_area_centroid(ring: np.ndarray):
    """Signed area and centroid of a closed polygon ring."""
    x = ring[:, 0]
    y = ring[:, 1]
    cross = x[:-1] * y[1:] - x[1:] * y[:-1]
    area2 = np.sum(cross)
    if abs(area2) < 1e-12:
        return 0.0, float(np.mean(x)), float(np.mean(y))
    cx = np.sum((x[:-1] + x[1:]) * cross) / (3.0 * area2)
    cy = np.sum((y[:-1] + y[1:]) * cross) / (3.0 * area2)
    return float(area2 / 2.0), float(cx), float(cy)


def feature_centroid(geom: dict):
    rings = geometry_polygons(geom)
    if not rings:
        return np.nan, np.nan
    best = None
    for ring in rings:
        area, cx, cy = ring_area_centroid(ring)
        if best is None or abs(area) > abs(best[0]):
            best = (area, cx, cy)
    return best[1], best[2]


# ----------------------------------------------------------------------------
# Ordinary Kriging
# ----------------------------------------------------------------------------
def exponential_variogram(h, nugget, partial_sill, range_):
    """Exponential semivariogram with effective range (3/range decay)."""
    h = np.asarray(h, dtype=float)
    return nugget + partial_sill * (1.0 - np.exp(-3.0 * h / range_))


def fit_variogram(xs, ys, values):
    """Fit an exponential semivariogram to binned empirical semivariances."""
    coords = np.column_stack([xs, ys])
    dmat = squareform(pdist(coords))
    iu, ju = np.triu_indices(len(values), k=1)
    dists = dmat[iu, ju]
    semivar = 0.5 * (values[iu] - values[ju]) ** 2

    max_dist = float(np.max(dists))
    var = float(np.var(values))
    if var <= 0:
        var = 1.0

    # Binned empirical semivariogram
    upper = max_dist * 0.65
    bins = np.linspace(0.0, upper, 13)
    central, gamma_emp, counts = [], [], []
    for lo, hi in zip(bins[:-1], bins[1:]):
        mask = (dists >= lo) & (dists < hi)
        n = int(np.sum(mask))
        if n > 0:
            central.append(float(np.mean(dists[mask])))
            gamma_emp.append(float(np.mean(semivar[mask])))
            counts.append(n)
    central = np.asarray(central)
    gamma_emp = np.asarray(gamma_emp)
    counts = np.asarray(counts, dtype=float)

    p0 = [max(var * 0.1, 1e-6), max(var * 0.85, 1e-6), max(max_dist / 3.0, 1.0)]
    lower = [0.0, 1e-9, max(max_dist * 0.02, 1e-3)]
    upper_b = [max(var * 2.0, 1.0), max(var * 4.0, 1.0), max(max_dist * 2.5, 1.0)]
    sigma = 1.0 / np.sqrt(np.maximum(counts, 1.0))

    try:
        popt, _ = curve_fit(
            exponential_variogram,
            central,
            gamma_emp,
            p0=p0,
            bounds=(lower, upper_b),
            sigma=sigma,
            maxfev=20000,
        )
        nugget, partial_sill, range_ = [float(v) for v in popt]
    except Exception:
        nugget, partial_sill, range_ = p0

    return {
        "nugget": nugget,
        "partial_sill": partial_sill,
        "range": range_,
        "bins": central,
        "empirical": gamma_emp,
        "max_dist": max_dist,
        "variance": var,
    }


def semivariogram_matrix(xs, ys, nugget, partial_sill, range_):
    """Kriging matrix Gamma for sample pairs (gamma(0)=0, diagonal jitter)."""
    coords = np.column_stack([xs, ys])
    dmat = squareform(pdist(coords))
    gamma = exponential_variogram(dmat, nugget, partial_sill, range_)
    np.fill_diagonal(gamma, 0.0)
    n = gamma.shape[0]
    system = np.ones((n + 1, n + 1), dtype=float)
    system[:n, :n] = gamma
    system[:n, n] = 1.0
    system[n, :n] = 1.0
    system[n, n] = 0.0
    # Small jitter for numerical stability
    jitter = max(np.var(1.0) * 1e-10, 1e-10)
    system[:n, :n] += np.eye(n) * jitter
    return system


def krige_surface(xs, ys, values, gx, gy, vario):
    """Ordinary Kriging predictions on a grid (gx, gy same shape)."""
    n = len(values)
    nugget = vario["nugget"]
    partial_sill = vario["partial_sill"]
    range_ = vario["range"]

    system = semivariogram_matrix(xs, ys, nugget, partial_sill, range_)
    rhs = np.concatenate([values, [0.0]])
    try:
        beta = np.linalg.solve(system, rhs)
    except np.linalg.LinAlgError:
        beta = np.linalg.lstsq(system, rhs, rcond=None)[0]

    # Distances from every grid node to every sample point
    px = gx.ravel()
    py = gy.ravel()
    sq = (px[:, None] - xs[None, :]) ** 2 + (py[:, None] - ys[None, :]) ** 2
    dist = np.sqrt(np.maximum(sq, 0.0))
    gamma0 = exponential_variogram(dist, nugget, partial_sill, range_)
    pred = gamma0 @ beta[:-1] + beta[-1]
    return pred.reshape(gx.shape)


def krige_points(xs, ys, values, qx, qy, vario):
    """Ordinary Kriging predictions at arbitrary query points."""
    qx = np.atleast_1d(np.asarray(qx, dtype=float))
    qy = np.atleast_1d(np.asarray(qy, dtype=float))
    n = len(values)
    system = semivariogram_matrix(
        xs, ys, vario["nugget"], vario["partial_sill"], vario["range"]
    )
    rhs = np.concatenate([values, [0.0]])
    try:
        beta = np.linalg.solve(system, rhs)
    except np.linalg.LinAlgError:
        beta = np.linalg.lstsq(system, rhs, rcond=None)[0]
    sq = (qx[:, None] - xs[None, :]) ** 2 + (qy[:, None] - ys[None, :]) ** 2
    dist = np.sqrt(np.maximum(sq, 0.0))
    gamma0 = exponential_variogram(
        dist, vario["nugget"], vario["partial_sill"], vario["range"]
    )
    return gamma0 @ beta[:-1] + beta[-1]


# ----------------------------------------------------------------------------
# Zonal statistics: mean Kriging surface per block group
# ----------------------------------------------------------------------------
def rasterize_block_ids(geoms, xmin, xmax, ymin, ymax, nx, ny):
    """Rasterize block-group IDs onto the Kriging grid (row 0 = top/north)."""
    dx = (xmax - xmin) / (nx - 1)
    dy = (ymax - ymin) / (ny - 1)
    try:
        from rasterio.features import rasterize
        from rasterio.transform import from_origin

        transform = from_origin(xmin - dx / 2.0, ymax + dy / 2.0, dx, dy)
        shapes = [(geom, idx) for idx, geom in enumerate(geoms, start=1)]
        ids = rasterize(
            shapes,
            out_shape=(ny, nx),
            transform=transform,
            fill=0,
            all_touched=False,
            dtype="int32",
        )
        return np.asarray(ids), True
    except Exception:
        # Fallback using matplotlib Path containment (no rasterio dependency)
        from matplotlib.path import Path as MplPath

        ids = np.zeros((ny, nx), dtype=np.int32)
        gx = np.linspace(xmin, xmax, nx)
        gy = np.linspace(ymax, ymin, ny)
        XX, YY = np.meshgrid(gx, gy)
        pts = np.column_stack([XX.ravel(), YY.ravel()])
        for idx, geom in enumerate(geoms, start=1):
            rings = geometry_polygons(geom)
            for ring in rings:
                path = MplPath(ring)
                inside = path.contains_points(pts)
                if np.any(inside):
                    flat_ids = ids.ravel()
                    flat_ids[inside] = idx
                    ids = flat_ids.reshape(ny, nx)
        return ids, False


def compute_zonal_means(ids, Z, geoms, xs, ys, values, vario):
    n_blocks = len(geoms)
    means = np.full(n_blocks, np.nan, dtype=float)
    counts = np.zeros(n_blocks, dtype=int)
    for idx in range(1, n_blocks + 1):
        mask = ids == idx
        c = int(np.sum(mask))
        counts[idx - 1] = c
        if c > 0:
            means[idx - 1] = float(np.mean(Z[mask]))

    # Guarantee every block group has a value (very small/edge blocks)
    missing = np.where(~np.isfinite(means))[0]
    if len(missing) > 0:
        cxs, cys = [], []
        for i in missing:
            cx, cy = feature_centroid(geoms[i])
            cxs.append(cx)
            cys.append(cy)
        pred = krige_points(xs, ys, values, cxs, cys, vario)
        means[missing] = pred
        # Last resort for non-finite centroids
        means[~np.isfinite(means)] = float(np.mean(values))
    return means, counts


# ----------------------------------------------------------------------------
# Plotting helpers
# ----------------------------------------------------------------------------
def polygon_collection(geoms, values, cmap, norm, edgecolor="#333333", linewidth=0.35):
    verts, vals = [], []
    for geom, val in zip(geoms, values):
        for ring in geometry_polygons(geom):
            verts.append(ring)
            vals.append(val)
    coll = PolyCollection(
        verts,
        array=np.asarray(vals, dtype=float),
        cmap=cmap,
        norm=norm,
        edgecolors=edgecolor,
        linewidths=linewidth,
        antialiased=True,
    )
    return coll


def main():
    temp_fc = load_geojson(TEMP_PATH)
    block_fc = load_geojson(BLOCK_PATH)

    xs, ys, values = extract_temperature_points(temp_fc)
    if len(values) < 3:
        raise RuntimeError("Insufficient temperature sample points for Kriging.")
    print(f"Loaded {len(values)} temperature samples: "
          f"{values.min():.2f}-{values.max():.2f} F (mean {values.mean():.2f} F)")

    features = block_fc["features"]
    geoms = [f.get("geometry") for f in features]
    props = [f.get("properties", {}) for f in features]

    total_pop = np.array([float(p.get("Block_Groups_TOTPOP10") or 0) for p in props])
    pop65 = np.array([float(p.get("Block_Groups_PopOver65") or 0) for p in props])
    dens65 = np.array(
        [float(p.get("Block_Groups_Over65Density") or 0) for p in props]
    )
    share65 = np.divide(
        pop65, total_pop, out=np.zeros_like(pop65, dtype=float), where=total_pop > 0
    )

    # City extent from block-group polygons
    all_xy = np.vstack([ring for g in geoms for ring in geometry_polygons(g)])
    xmin, ymin = all_xy.min(axis=0)
    xmax, ymax = all_xy.max(axis=0)

    # Grid covering the city (row 0 = north because y is descending)
    nx = ny = 220
    gx = np.linspace(xmin, xmax, nx)
    gy = np.linspace(ymax, ymin, ny)
    GX, GY = np.meshgrid(gx, gy)

    # Kriging
    vario = fit_variogram(xs, ys, values)
    print(
        "Fitted exponential semivariogram: "
        f"nugget={vario['nugget']:.4f}, sill={vario['partial_sill']:.4f}, "
        f"range={vario['range']:.1f} m"
    )
    Z = krige_surface(xs, ys, values, GX, GY, vario)
    print(f"Kriged grid {nx}x{ny}: {Z.min():.2f}-{Z.max():.2f} F")

    # Rasterize blocks onto grid and compute mean temperature per block group
    ids, used_rasterio = rasterize_block_ids(geoms, xmin, xmax, ymin, ymax, nx, ny)
    block_temp, cell_counts = compute_zonal_means(
        ids, Z, geoms, xs, ys, values, vario
    )
    print(f"Computed mean interpolated temperature for {len(block_temp)} block groups "
          f"(rasterio={used_rasterio}); "
          f"range {np.nanmin(block_temp):.2f}-{np.nanmax(block_temp):.2f} F")

    # Centroids for proportional symbols
    centroids = np.array([feature_centroid(g) for g in geoms], dtype=float)
    cx = centroids[:, 0]
    cy = centroids[:, 1]
    valid_cent = np.isfinite(cx) & np.isfinite(cy)

    # Thresholds used to identify heat + elderly exposure hotspots
    temp_q75 = float(np.nanpercentile(block_temp, 75))
    dens_q75 = float(np.nanpercentile(dens65, 75))
    priority = (block_temp >= temp_q75) & (dens65 >= dens_q75)

    # ------------------------------------------------------------------
    # Figure
    # ------------------------------------------------------------------
    fig = plt.figure(figsize=(17, 12), dpi=180, facecolor="white")
    gs = fig.add_gridspec(
        2, 2, width_ratios=[1.08, 1.0], height_ratios=[1.0, 1.0],
        hspace=0.30, wspace=0.26,
    )
    ax_main = fig.add_subplot(gs[:, 0])
    ax_demo = fig.add_subplot(gs[0, 1])
    ax_scatter = fig.add_subplot(gs[1, 1])

    fig.suptitle(
        "Urban Heat Island Analysis: Ordinary Kriging of Temperature and Elderly Exposure",
        fontsize=18, fontweight="bold", y=0.975,
    )

    # --- Panel A: choropleth of mean Kriged temperature per block group ---
    temp_cmap = plt.get_cmap("inferno")
    temp_norm = Normalize(vmin=float(np.nanmin(block_temp)),
                          vmax=float(np.nanmax(block_temp)))
    coll = polygon_collection(geoms, block_temp, temp_cmap, temp_norm,
                              edgecolor="#2b2b2b", linewidth=0.4)
    ax_main.add_collection(coll)

    # Overlay sample points
    ax_main.scatter(xs, ys, s=16, c="white", edgecolors="black",
                    linewidths=0.6, zorder=5, label="Temperature samples")

    # Proportional circles for population 65+ at block-group centroids
    if np.any(valid_cent):
        sizes = 25.0 + pop65[valid_cent] * 0.55
        ax_main.scatter(
            cx[valid_cent], cy[valid_cent], s=sizes,
            facecolors="none", edgecolors="#1b4f9c",
            linewidths=1.25, alpha=0.9, zorder=6,
        )
        # Highlight high heat / high elder-density priority blocks
        for i in np.where(priority & valid_cent)[0]:
            ax_main.scatter(cx[i], cy[i], s=70, marker="*",
                            c="#00ffd5", edgecolors="black",
                            linewidths=0.5, zorder=7)

    ax_main.set_xlim(xmin - 500, xmax + 500)
    ax_main.set_ylim(ymin - 500, ymax + 500)
    ax_main.set_aspect("equal", adjustable="box")
    ax_main.set_title(
        "A. Mean Kriged Surface Temperature by Census Block Group\n"
        "(circles sized by population 65+; stars mark high-heat / high-elder-density hotspots)",
        fontsize=13.5, fontweight="bold", pad=10,
    )
    ax_main.set_xlabel("Projected X (m, EPSG:6610)", fontsize=10)
    ax_main.set_ylabel("Projected Y (m, EPSG:6610)", fontsize=10)
    ax_main.grid(True, linestyle=":", linewidth=0.4, alpha=0.35)
    ax_main.tick_params(labelsize=8)

    cbar = fig.colorbar(coll, ax=ax_main, fraction=0.026, pad=0.015)
    cbar.set_label("Mean interpolated temperature (°F)", fontsize=11)
    cbar.ax.tick_params(labelsize=9)
    ax_main.set_anchor("N")

    # Custom legend for main map
    legend_handles = [
        Line2D([0], [0], marker="o", color="none", markerfacecolor="white",
               markeredgecolor="black", markersize=5, label="Temperature sample point"),
        Line2D([0], [0], marker="o", color="none", markerfacecolor="none",
               markeredgecolor="#1b4f9c", markersize=11,
               label="Proportional circle: Pop 65+"),
        Line2D([0], [0], marker="*", color="none", markerfacecolor="#00ffd5",
               markeredgecolor="black", markersize=10,
               label="Top-quartile heat & elder density"),
    ]
    # Size legend for Pop 65+
    for val in [100, 300, 600]:
        legend_handles.append(
            Line2D([0], [0], marker="o", color="none", markerfacecolor="none",
                   markeredgecolor="#1b4f9c",
                   markersize=np.sqrt(25.0 + val * 0.55),
                   label=f"{val} residents 65+")
        )
    ax_main.legend(handles=legend_handles, loc="lower left", fontsize=8.5,
                   framealpha=0.9, ncol=2)

    # --- Panel B: elderly population density choropleth ---
    elder_cmap = plt.get_cmap("YlGnBu")
    pos_dens = dens65[dens65 > 0]
    vmin_d = max(float(np.min(pos_dens)) if len(pos_dens) else 1.0, 1.0)
    vmax_d = max(float(np.max(dens65)), vmin_d * 1.01)
    elder_norm = LogNorm(vmin=vmin_d, vmax=vmax_d)
    coll_demo = polygon_collection(geoms, dens65, elder_cmap, elder_norm,
                                   edgecolor="#333333", linewidth=0.35)
    ax_demo.add_collection(coll_demo)

    # Hatch the joint heat + elderly-density priority block groups
    hot_verts = []
    for i in np.where(priority)[0]:
        for ring in geometry_polygons(geoms[i]):
            hot_verts.append(ring)
    if hot_verts:
        hot_patch = PolyCollection(
            hot_verts, facecolors="none", edgecolors="#d62728",
            linewidths=1.1, hatch="///", zorder=5,
        )
        ax_demo.add_collection(hot_patch)

    ax_demo.set_xlim(xmin - 500, xmax + 500)
    ax_demo.set_ylim(ymin - 500, ymax + 500)
    ax_demo.set_aspect("equal", adjustable="box")
    ax_demo.set_title(
        "B. Elderly (65+) Population Density by Block Group\n"
        "(hatched red = top-quartile heat AND top-quartile elder density)",
        fontsize=12.5, fontweight="bold", pad=8,
    )
    ax_demo.set_xlabel("Projected X (m, EPSG:6610)", fontsize=9)
    ax_demo.set_ylabel("Projected Y (m, EPSG:6610)", fontsize=9)
    ax_demo.grid(True, linestyle=":", linewidth=0.4, alpha=0.35)
    ax_demo.tick_params(labelsize=7.5)

    cbar_d = fig.colorbar(coll_demo, ax=ax_demo, fraction=0.046, pad=0.02)
    cbar_d.set_label("Population 65+ density (log scale)", fontsize=10)
    cbar_d.ax.tick_params(labelsize=8)
    demo_handles = [
        Patch(facecolor="none", edgecolor="#d62728", hatch="///",
              label="High heat + high elder density"),
    ]
    ax_demo.legend(handles=demo_handles, loc="lower left", fontsize=8,
                   framealpha=0.9)

    # --- Panel C: relationship between heat and elderly residents ---
    scatter_sizes = 22.0 + pop65 * 0.45
    sc = ax_scatter.scatter(
        dens65, block_temp, s=scatter_sizes, c=share65 * 100.0,
        cmap="viridis", edgecolors="#333333", linewidths=0.45,
        alpha=0.85, zorder=3,
    )
    ax_scatter.axvline(dens_q75, color="#d62728", linestyle="--", linewidth=1.0)
    ax_scatter.axhline(temp_q75, color="#d62728", linestyle="--", linewidth=1.0)
    ax_scatter.axvspan(dens_q75, vmax_d, ymin=0, ymax=1,
                       color="#d62728", alpha=0.05, zorder=0)

    # Log-linear regression line for visualization
    positive = dens65 > 0
    if np.sum(positive) >= 3:
        logd = np.log10(dens65[positive])
        slope, intercept = np.polyfit(logd, block_temp[positive], 1)
        xline = np.logspace(np.log10(vmin_d), np.log10(vmax_d), 100)
        ax_scatter.plot(xline, slope * np.log10(xline) + intercept,
                        color="#8b0000", linewidth=1.8, zorder=4)
        corr = float(np.corrcoef(logd, block_temp[positive])[0, 1])
        ax_scatter.text(
            0.03, 0.97,
            f"Pearson r (log elder density vs. mean temp) = {corr:.2f}\n"
            f"Hotspot thresholds: T ≥ {temp_q75:.2f}°F, density ≥ {dens_q75:,.0f}",
            transform=ax_scatter.transAxes, va="top", ha="left", fontsize=8.5,
            bbox=dict(boxstyle="round,pad=0.35", facecolor="white",
                      edgecolor="#cccccc", alpha=0.92),
        )

    ax_scatter.set_xscale("log")
    ax_scatter.set_xlabel("Population 65+ density (log scale)", fontsize=10)
    ax_scatter.set_ylabel("Mean interpolated temperature (°F)", fontsize=10)
    ax_scatter.set_title(
        "C. Heat Exposure vs. Elderly Population\n"
        "(bubble size ∝ Pop 65+; color = share of population aged 65+)",
        fontsize=12.5, fontweight="bold", pad=8,
    )
    ax_scatter.grid(True, linestyle=":", linewidth=0.5, alpha=0.45)
    ax_scatter.tick_params(labelsize=8.5)
    cbar_s = fig.colorbar(sc, ax=ax_scatter, fraction=0.046, pad=0.02)
    cbar_s.set_label("Population aged 65+ (%)", fontsize=10)
    cbar_s.ax.tick_params(labelsize=8)

    # Key findings panel (uses the open space below the main map)
    n_priority = int(np.sum(priority))
    findings = (
        "Key findings\n"
        f"• Mean interpolated temperature: {np.nanmin(block_temp):.1f}–"
        f"{np.nanmax(block_temp):.1f} °F across {len(features)} block groups\n"
        f"• Joint heat–elderly priority hotspots: {n_priority} block groups "
        f"(top-quartile heat & 65+ density)\n"
        f"• Residents aged 65+: {int(np.nansum(pop65)):,} "
        f"(average {np.nanmean(share65) * 100:.1f}% of block-group population)\n"
        f"• Semivariogram: nugget {vario['nugget']:.2f}, sill "
        f"{vario['partial_sill']:.2f} °F², range {vario['range'] / 1000:.1f} km"
    )
    fig.text(
        0.075, 0.285, findings, ha="left", va="top", fontsize=10.5,
        linespacing=1.55,
        bbox=dict(boxstyle="round,pad=0.6", facecolor="#f5f7fa",
                  edgecolor="#b8c2cc", alpha=0.95),
    )

    # Footer summary
    fig.text(
        0.5, 0.012,
        f"Kriging: ordinary Kriging, exponential semivariogram "
        f"(nugget={vario['nugget']:.3f}, sill={vario['partial_sill']:.3f}, "
        f"range={vario['range']:.1f} m) | "
        f"{len(features)} block groups | {n_priority} joint heat–elderly priority areas",
        ha="center", fontsize=9.5, color="#333333",
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PATH, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved figure to {OUT_PATH}")
    print(
        f"Elderly 65+ summary: total={int(np.nansum(pop65))}, "
        f"mean share={np.nanmean(share65) * 100:.1f}%, "
        f"priority hotspots={n_priority} block groups"
    )


if __name__ == "__main__":
    main()
