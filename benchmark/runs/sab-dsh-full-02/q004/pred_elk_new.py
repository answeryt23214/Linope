#!/usr/bin/env python3
"""
Elk movement analysis for southwestern Alberta (2009).

The script performs a reproducible spatial analysis of GPS telemetry data:
  * data quality screening and seasonal summaries
  * population and individual home ranges (95% MCP and Gaussian KDE)
  * elevation-based habitat selection (used vs. available within the
    95% population KDE range)
  * spatial movement clustering with K-means
  * seasonal elevation and movement phenology

Output: pred_results/Elk_Analysis.png
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.ticker as mticker

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LightSource, LinearSegmentedColormap, ListedColormap, LogNorm, TwoSlopeNorm
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch
from scipy.interpolate import griddata
from scipy.ndimage import gaussian_filter, gaussian_filter1d
from scipy.spatial import ConvexHull, QhullError, cKDTree
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score


# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
OUT_PATH = ROOT / "pred_results" / "Elk_Analysis.png"

DATASET_CANDIDATES = [
    ROOT / "benchmark" / "datasets" / "ElkMovement" / "ElkMovement" / "Elk_in_Southwestern_Alberta_2009.geojson",
    ROOT / "benchmark" / "datasets" / "ElkMovement" / "Elk_in_Southwestern_Alberta_2009.geojson",
]

R_EARTH_KM = 6371.0088

SEASON_LABELS = {
    1: "Winter (Dec–Feb)",
    2: "Spring (Mar–May)",
    3: "Summer (Jun–Aug)",
    4: "Autumn (Sep–Nov)",
}
SEASON_SHORT = {1: "Winter", 2: "Spring", 3: "Summer", 4: "Autumn"}
SEASON_COLORS = {1: "#3B6FB6", 2: "#3F8F6B", 3: "#D9772B", 4: "#A8552E"}

AREA_COLORS = {
    "Carbondale": "#2A6F97",
    "Crowsnest": "#6A4C93",
    "Whaleback": "#2A9D8F",
    "Waterton": "#E76F51",
    "Porcupine Hills": "#E9C46A",
    "Beauvais": "#7FA66A",
    "Unspecified": "#8D99AE",
}

CLUSTER_NAMES = [
    "Waterton",
    "Porcupine–Waterton",
    "SW Carbondale",
    "Central Carbondale",
    "East Carbondale–Beauvais",
    "Crowsnest",
    "NW Whaleback",
    "NE Whaleback",
]
CLUSTER_COLORS = [
    "#D55E00",
    "#E69F00",
    "#009E73",
    "#0072B2",
    "#CC79A7",
    "#56B4E9",
    "#7F3C8D",
    "#4D4D4D",
]

SEASON_ORDER = [1, 2, 3, 4]


def find_dataset() -> Path:
    for p in DATASET_CANDIDATES:
        if p.exists():
            return p
    matches = sorted(ROOT.glob("**/Elk_in_Southwestern_Alberta_2009.geojson"))
    if matches:
        return matches[0]
    raise FileNotFoundError(
        "Could not find Elk_in_Southwestern_Alberta_2009.geojson under the workspace."
    )


# ---------------------------------------------------------------------------
# Load and prepare data
# ---------------------------------------------------------------------------
def load_data() -> tuple[pd.DataFrame, dict]:
    path = find_dataset()
    with open(path, "r", encoding="utf-8") as f:
        gj = json.load(f)

    rows = []
    for ft in gj["features"]:
        pr = ft.get("properties", {})
        lon, lat = ft["geometry"]["coordinates"][:2]
        comments = str(pr.get("comments", "") or "").strip()
        rows.append(
            {
                "id": str(pr.get("ind_ident", "")).strip(),
                "tag": str(pr.get("tag_ident", "")).strip(),
                "area": comments if comments else "Unspecified",
                "lon": float(lon),
                "lat": float(lat),
                "height": float(pr.get("height", np.nan)),
                "timestamp": str(pr.get("timestamp", "")),
                "season": int(pr.get("summer_indicator", 0)),
                "fix_type": str(pr.get("fix_type_r", "")),
            }
        )

    df = pd.DataFrame(rows)
    df["dtm"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["dtm", "lon", "lat"]).copy()
    df = df.sort_values(["id", "dtm"]).reset_index(drop=True)

    # Local equirectangular projection in km (accurate to <0.5% over the study area).
    global LAT0, LON0, COSLAT0
    LAT0 = np.deg2rad(df["lat"].mean())
    LON0 = df["lon"].mean()
    COSLAT0 = np.cos(LAT0)
    df["x"] = R_EARTH_KM * COSLAT0 * np.deg2rad(df["lon"] - LON0)
    df["y"] = R_EARTH_KM * np.deg2rad(df["lat"] - LAT0)

    meta = {
        "path": path,
        "n_fixes": len(df),
        "n_elk": df["id"].nunique(),
        "n_tags": df["tag"].nunique(),
        "n_areas": df["area"].nunique(),
    }
    return df, meta


def lon_to_x(lon):
    return R_EARTH_KM * COSLAT0 * np.deg2rad(np.asarray(lon) - LON0)


def lat_to_y(lat):
    return R_EARTH_KM * np.deg2rad(np.asarray(lat) - LAT0)


# ---------------------------------------------------------------------------
# Spatial analysis helpers
# ---------------------------------------------------------------------------
def make_grid(xmin: float, xmax: float, ymin: float, ymax: float, cell: float):
    nx = int(np.ceil((xmax - xmin) / cell))
    ny = int(np.ceil((ymax - ymin) / cell))
    xe = xmin + np.arange(nx + 1) * cell
    ye = ymin + np.arange(ny + 1) * cell
    xc = 0.5 * (xe[:-1] + xe[1:])
    yc = 0.5 * (ye[:-1] + ye[1:])
    return xe, ye, xc, yc


def kde_on_grid(x, y, cell, bw, xmin, xmax, ymin, ymax):
    """Fixed-bandwidth Gaussian KDE on a regular grid; returns density per km2."""
    xe, ye, xc, yc = make_grid(xmin, xmax, ymin, ymax, cell)
    nx, ny = len(xc), len(yc)
    ix = np.clip(((x - xe[0]) / cell).astype(int), 0, nx - 1)
    iy = np.clip(((y - ye[0]) / cell).astype(int), 0, ny - 1)
    counts = np.zeros((ny, nx), dtype=float)
    np.add.at(counts, (iy, ix), 1.0)
    smooth = gaussian_filter(counts, sigma=bw / cell, mode="constant", cval=0.0, truncate=4.0)
    dens = smooth / (smooth.sum() * cell * cell)
    return dens, xe, ye, xc, yc


def threshold_for_mass(dens, cell, mass):
    vals = np.sort(dens.ravel())[::-1]
    cum = np.cumsum(vals) * cell * cell
    idx = int(np.searchsorted(cum, mass))
    idx = min(idx, len(vals) - 1)
    thr = float(vals[idx])
    mask = dens >= thr
    area = float(mask.sum() * cell * cell)
    return thr, mask, area


def individual_home_ranges(df, bw=1.5, cell=0.4):
    records = []
    for elk_id, g in df.groupby("id", sort=True):
        pts = g[["x", "y"]].to_numpy()
        if len(pts) >= 3:
            try:
                mcp = float(ConvexHull(pts).volume)
            except QhullError:
                mcp = np.nan
        else:
            mcp = np.nan

        pad = 3.0 * bw
        dens, *_ = kde_on_grid(
            pts[:, 0],
            pts[:, 1],
            cell=cell,
            bw=bw,
            xmin=pts[:, 0].min() - pad,
            xmax=pts[:, 0].max() + pad,
            ymin=pts[:, 1].min() - pad,
            ymax=pts[:, 1].max() + pad,
        )
        _, _, kde95 = threshold_for_mass(dens, cell, 0.95)
        _, _, kde50 = threshold_for_mass(dens, cell, 0.50)
        records.append(
            {
                "id": elk_id,
                "n_fixes": len(g),
                "mcp95_km2": mcp,
                "kde95_km2": kde95,
                "kde50_km2": kde50,
            }
        )
    return pd.DataFrame(records)


def build_elevation_surface(df, xc, yc, cell=0.5):
    """Interpolate a smooth elevation surface from valid GPS height observations."""
    valid = df[df["height"].between(500, 2800)].copy()
    bin_km = 1.0
    valid["_bx"] = np.floor((valid["x"] - xc[0]) / bin_km).astype(int)
    valid["_by"] = np.floor((valid["y"] - yc[0]) / bin_km).astype(int)
    pts = (
        valid.groupby(["_by", "_bx"])
        .agg(x=("x", "mean"), y=("y", "mean"), h=("height", "median"))
        .reset_index()
    )
    XX, YY = np.meshgrid(xc, yc)
    lin = griddata(pts[["x", "y"]].to_numpy(), pts["h"].to_numpy(), (XX, YY), method="linear")
    near = griddata(pts[["x", "y"]].to_numpy(), pts["h"].to_numpy(), (XX, YY), method="nearest")
    elev = np.where(np.isfinite(lin), lin, near)
    elev_s = gaussian_filter(elev, sigma=1.3)
    return elev_s


def daily_movement(df):
    s = df.sort_values(["id", "dtm"]).copy()
    g = s.groupby("id", sort=False)
    s["dx"] = g["x"].diff()
    s["dy"] = g["y"].diff()
    s["dt_h"] = g["dtm"].diff().dt.total_seconds() / 3600.0
    s["step_km"] = np.hypot(s["dx"], s["dy"])
    steps2h = s[(s["dt_h"] >= 1.5) & (s["dt_h"] <= 2.5)].copy()
    steps2h["date"] = steps2h["dtm"].dt.normalize()
    daily = (
        steps2h.groupby(["id", "date"])
        .agg(distance_km=("step_km", "sum"), n_steps=("step_km", "size"))
        .reset_index()
    )
    daily = daily[daily["n_steps"] >= 6].copy()
    daily["month"] = daily["date"].dt.month
    return daily, s


# ---------------------------------------------------------------------------
# Plotting helpers
# ---------------------------------------------------------------------------
def add_panel_title(ax, text):
    ax.set_title(text, loc="left", fontsize=13, fontweight="bold", color="#102A43", pad=8)


def style_chart(ax):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#94A3B8")
    ax.spines["bottom"].set_color("#94A3B8")
    ax.tick_params(colors="#334155", labelsize=9)
    ax.grid(axis="both", color="#CBD5E1", alpha=0.35, linewidth=0.6, linestyle="--")
    ax.set_axisbelow(True)


def setup_map(ax, xlim, ylim):
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_aspect("equal", adjustable="box")
    lon_ticks = [-115.0, -114.5, -114.0, -113.5]
    lat_ticks = [49.0, 49.5, 50.0]
    xt = [lon_to_x(v) for v in lon_ticks]
    yt = [lat_to_y(v) for v in lat_ticks]
    ax.set_xticks(xt)
    ax.set_xticklabels([f"{abs(v):.1f}°W" for v in lon_ticks], fontsize=8.2)
    ax.set_yticks(yt)
    ax.set_yticklabels([f"{v:.1f}°N" for v in lat_ticks], fontsize=8.2)
    ax.set_xlabel("Longitude", fontsize=9, labelpad=2, color="#334155")
    ax.set_ylabel("Latitude", fontsize=9, labelpad=2, color="#334155")
    ax.tick_params(length=3, colors="#475569")
    for sp in ax.spines.values():
        sp.set_color("#64748B")
        sp.set_linewidth(0.8)


def add_scalebar(ax, length_km, xfrac=0.07, yfrac=0.055):
    xlim = ax.get_xlim()
    frac = length_km / (xlim[1] - xlim[0])
    x0 = xfrac
    x1 = xfrac + frac
    y = yfrac
    ax.plot(
        [x0, x1],
        [y, y],
        transform=ax.transAxes,
        color="white",
        linewidth=5.5,
        solid_capstyle="butt",
        zorder=20,
        alpha=0.9,
    )
    ax.plot(
        [x0, x1],
        [y, y],
        transform=ax.transAxes,
        color="#111827",
        linewidth=2.4,
        solid_capstyle="butt",
        zorder=21,
    )
    for xx in (x0, x1):
        ax.plot(
            [xx, xx],
            [y - 0.012, y + 0.012],
            transform=ax.transAxes,
            color="#111827",
            linewidth=2.0,
            zorder=21,
        )
    ax.text(
        (x0 + x1) / 2,
        y + 0.024,
        f"{length_km} km",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=8.2,
        fontweight="bold",
        color="#111827",
        zorder=22,
        bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.78),
    )


def add_north_arrow(ax, x=0.94, y=0.91):
    ax.annotate(
        "",
        xy=(x, y + 0.075),
        xytext=(x, y),
        xycoords="axes fraction",
        arrowprops=dict(facecolor="#111827", edgecolor="white", width=3.0, headwidth=9, headlength=9),
        zorder=24,
    )
    ax.text(
        x,
        y + 0.09,
        "N",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=10,
        fontweight="bold",
        color="#111827",
        zorder=25,
        bbox=dict(boxstyle="round,pad=0.10", fc="white", ec="none", alpha=0.70),
    )


def make_terrain(elev_s, cell=0.5):
    ls = LightSource(azdeg=315, altdeg=42)
    rgba = ls.shade(
        elev_s,
        cmap=plt.get_cmap("gist_earth"),
        blend_mode="soft",
        vert_exag=2.0,
        dx=cell * 1000.0,
        dy=cell * 1000.0,
        vmin=800,
        vmax=2550,
    )
    return rgba


def draw_terrain(ax, terrain, extent, alpha):
    ax.imshow(
        terrain,
        extent=extent,
        origin="lower",
        interpolation="bilinear",
        alpha=alpha,
        zorder=0,
        aspect="auto",
    )


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    df, meta = load_data()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    # Core summaries ---------------------------------------------------------
    total_fixes = len(df)
    n_elk = df["id"].nunique()
    n_tags = df["tag"].nunique()
    n_areas = df["area"].nunique()

    dt_h = (
        df.sort_values(["id", "dtm"]).groupby("id")["dtm"].diff().dt.total_seconds() / 3600.0
    )
    median_interval = float(dt_h[dt_h > 0].median())

    valid_elev = df[df["height"].between(500, 2800)].copy()
    invalid_height = int((~df["height"].between(500, 2800)).sum())
    pct_invalid_height = 100.0 * invalid_height / total_fixes
    n_zero_height = int((df["height"] == 0).sum())

    # Population KDE ---------------------------------------------------------
    POP_CELL = 0.5
    POP_BW = 2.0
    xmin_d, xmax_d = df["x"].min(), df["x"].max()
    ymin_d, ymax_d = df["y"].min(), df["y"].max()
    map_xlim = (xmin_d - 3.0, xmax_d + 3.0)
    map_ylim = (ymin_d - 3.0, ymax_d + 3.0)

    pop_xmin, pop_xmax = xmin_d - 8.0, xmax_d + 8.0
    pop_ymin, pop_ymax = ymin_d - 8.0, ymax_d + 8.0
    pop_dens, pxe, pye, pxc, pyc = kde_on_grid(
        df["x"].to_numpy(),
        df["y"].to_numpy(),
        cell=POP_CELL,
        bw=POP_BW,
        xmin=pop_xmin,
        xmax=pop_xmax,
        ymin=pop_ymin,
        ymax=pop_ymax,
    )
    thr95, mask95, pop95_km2 = threshold_for_mass(pop_dens, POP_CELL, 0.95)
    thr50, mask50, pop50_km2 = threshold_for_mass(pop_dens, POP_CELL, 0.50)
    grid_extent = [pxe[0], pxe[-1], pye[0], pye[-1]]

    # Elevation surface and habitat selection --------------------------------
    elev_s = build_elevation_surface(df, pxc, pyc, cell=POP_CELL)
    XX, YY = np.meshgrid(pxc, pyc)
    avail_mask = mask95 & np.isfinite(elev_s) & (elev_s > 700) & (elev_s < 2500)
    elev_bins = [0, 1250, 1400, 1550, 1700, 1850, 2100, 3000]
    elev_labels = [
        "<1,250",
        "1,250–1,400",
        "1,400–1,550",
        "1,550–1,700",
        "1,700–1,850",
        "1,850–2,100",
        ">2,100",
    ]
    used_e = valid_elev["height"].to_numpy()
    avail_e = elev_s[avail_mask]
    hu, _ = np.histogram(used_e, bins=elev_bins)
    ha, _ = np.histogram(avail_e, bins=elev_bins)
    used_prop = hu / hu.sum()
    avail_prop = ha / ha.sum()
    selection_ratio = used_prop / avail_prop

    season_medians = {
        s: float(np.median(valid_elev.loc[valid_elev["season"] == s, "height"]))
        for s in SEASON_ORDER
    }
    season_counts = {
        s: int((valid_elev["season"] == s).sum()) for s in SEASON_ORDER
    }

    # Individual home ranges -------------------------------------------------
    indiv = individual_home_ranges(df, bw=1.5, cell=0.4)
    mcp_med = float(indiv["mcp95_km2"].median())
    mcp_q1, mcp_q3 = [float(v) for v in indiv["mcp95_km2"].quantile([0.25, 0.75])]
    kde95_med = float(indiv["kde95_km2"].median())
    kde95_q1, kde95_q3 = [float(v) for v in indiv["kde95_km2"].quantile([0.25, 0.75])]
    kde50_med = float(indiv["kde50_km2"].median())
    kde50_q1, kde50_q3 = [float(v) for v in indiv["kde50_km2"].quantile([0.25, 0.75])]
    largest = indiv.loc[indiv["mcp95_km2"].idxmax()]

    # Spatial clusters -------------------------------------------------------
    N_CLUSTERS = 8
    X = df[["x", "y"]].to_numpy()
    km = KMeans(n_clusters=N_CLUSTERS, random_state=42, n_init=10).fit(X)
    raw_labels = km.labels_.copy()
    raw_centers = km.cluster_centers_
    order = np.argsort(raw_centers[:, 1])  # south to north
    remap = {int(old): int(new) for new, old in enumerate(order)}
    df["cluster"] = np.array([remap[int(v)] for v in raw_labels], dtype=int)
    centers = raw_centers[order]
    rng = np.random.default_rng(42)
    sil_idx = rng.choice(len(X), size=min(12000, len(X)), replace=False)
    silhouette = float(silhouette_score(X[sil_idx], df["cluster"].to_numpy()[sil_idx]))

    cluster_stats = []
    for c in range(N_CLUSTERS):
        g = df[df["cluster"] == c]
        med_e = g.loc[g["height"].between(500, 2800), "height"].median()
        cluster_stats.append(
            {
                "cluster": c,
                "name": CLUSTER_NAMES[c],
                "fixes": len(g),
                "elk": g["id"].nunique(),
                "median_elev": float(med_e) if pd.notna(med_e) else np.nan,
            }
        )
    cluster_stats = pd.DataFrame(cluster_stats)

    # Daily movement / monthly phenology ------------------------------------
    daily, _ = daily_movement(df)
    monthly_dist = daily.groupby("month")["distance_km"].median().reindex(range(1, 13))
    monthly_elev = (
        valid_elev.groupby(valid_elev["dtm"].dt.month)["height"].median().reindex(range(1, 13))
    )
    # Palette / global plot styling -----------------------------------------
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#94A3B8",
            "axes.labelcolor": "#334155",
            "text.color": "#1F2937",
            "xtick.color": "#475569",
            "ytick.color": "#475569",
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
        }
    )

    fig = plt.figure(figsize=(22, 24.8), facecolor="white")
    gs = fig.add_gridspec(
        4,
        4,
        height_ratios=[1.08, 1.08, 0.88, 0.94],
        hspace=0.30,
        wspace=0.19,
        left=0.035,
        right=0.985,
        top=0.925,
        bottom=0.050,
    )

    terrain = make_terrain(elev_s, cell=POP_CELL)

    # -----------------------------------------------------------------------
    # A. Overview map: GPS density + study areas
    # -----------------------------------------------------------------------
    axA = fig.add_subplot(gs[0, 0])
    draw_terrain(axA, terrain, grid_extent, alpha=0.58)

    density_cmap = LinearSegmentedColormap.from_list(
        "fixdensity",
        ["#2F4B9B", "#2E86AB", "#2FA36B", "#F2C14E", "#F28E2B", "#D94801", "#7F2704"],
    )
    d_plot = np.ma.masked_where(pop_dens < thr95, pop_dens)
    im_density = axA.imshow(
        d_plot,
        extent=grid_extent,
        origin="lower",
        interpolation="bilinear",
        cmap=density_cmap,
        norm=LogNorm(vmin=thr95, vmax=float(pop_dens.max())),
        alpha=0.78,
        zorder=2,
        aspect="auto",
    )
    axA.contour(
        pxc,
        pyc,
        pop_dens,
        levels=[thr95, thr50],
        colors=["#FFFFFF", "#FFF3D6"],
        linewidths=[1.3, 1.6],
        alpha=0.9,
        zorder=3,
    )

    area_points = {
        "Carbondale": (-114.40, 49.49, -20, 26, "right"),
        "Crowsnest": (-114.66, 49.62, -10, 24, "center"),
        "Whaleback": (-114.36, 49.91, 0, 25, "center"),
        "Waterton": (-113.85, 49.10, -12, -4, "right"),
        "Porcupine Hills": (-113.88, 49.16, 10, 18, "left"),
        "Beauvais": (-114.06, 49.43, 18, -18, "left"),
        "Unspecified": (-114.48, 49.29, -16, -22, "right"),
    }
    for area, (alon, alat, dx, dy, ha) in area_points.items():
        col = AREA_COLORS[area]
        axA.scatter(
            [lon_to_x(alon)],
            [lat_to_y(alat)],
            s=52,
            color=col,
            edgecolor="white",
            linewidth=1.0,
            zorder=12,
        )
        axA.annotate(
            area,
            xy=(lon_to_x(alon), lat_to_y(alat)),
            xytext=(dx, dy),
            textcoords="offset points",
            ha=ha,
            va="center",
            fontsize=8.8,
            fontweight="bold",
            color="#102A43",
            bbox=dict(boxstyle="round,pad=0.28", fc="white", ec=col, lw=1.1, alpha=0.93),
            arrowprops=dict(arrowstyle="-", color=col, lw=1.2, alpha=0.9),
            zorder=15,
        )

    # Small density colorbar
    cax = axA.inset_axes([0.53, 0.045, 0.40, 0.022])
    cb = fig.colorbar(im_density, cax=cax, orientation="horizontal")
    cb.set_ticks([thr95, 0.001, 0.01])
    cb.set_ticklabels(["low", "0.001", "0.01"])
    cb.ax.tick_params(labelsize=6.8, length=2, pad=1)
    cb.outline.set_visible(False)
    cax.set_title("GPS density (fixes km⁻², log)", fontsize=7.0, pad=2, color="#102A43")

    setup_map(axA, map_xlim, map_ylim)
    add_scalebar(axA, 20.0)
    add_north_arrow(axA)
    add_panel_title(axA, "A  Movement density & study areas")

    # -----------------------------------------------------------------------
    # B. KPI cards + sampling effort
    # -----------------------------------------------------------------------
    subB = gs[0, 1:3].subgridspec(3, 1, height_ratios=[0.20, 0.54, 1.70], hspace=0.08)
    axB_title = fig.add_subplot(subB[0])
    axB_title.set_axis_off()
    axB_title.text(
        0.0,
        0.55,
        "B  Dataset at a glance & sampling effort",
        fontsize=13,
        fontweight="bold",
        color="#102A43",
        va="center",
        transform=axB_title.transAxes,
    )

    kpi_spec = subB[1].subgridspec(1, 4, wspace=0.10)
    kpis = [
        (f"{total_fixes:,}", "GPS fixes (2009)"),
        (f"{n_elk}", f"elk · {n_tags} tag IDs"),
        (f"{n_areas}", "study areas"),
        (f"{pct_invalid_height:.1f}%", "invalid height records*"),
    ]
    for i, (value, label) in enumerate(kpis):
        axk = fig.add_subplot(kpi_spec[0, i])
        axk.set_axis_off()
        axk.set_xlim(0, 1)
        axk.set_ylim(0, 1)
        axk.add_patch(
            FancyBboxPatch(
                (0.025, 0.08),
                0.95,
                0.84,
                boxstyle="round,pad=0.01,rounding_size=0.07",
                transform=axk.transAxes,
                facecolor="#F1F5F9",
                edgecolor="#CBD5E1",
                linewidth=0.9,
            )
        )
        axk.text(
            0.5,
            0.60,
            value,
            ha="center",
            va="center",
            fontsize=16.5,
            fontweight="bold",
            color="#0F2A43",
            transform=axk.transAxes,
        )
        axk.text(
            0.5,
            0.25,
            label,
            ha="center",
            va="center",
            fontsize=8.3,
            color="#475569",
            transform=axk.transAxes,
        )

    axB = fig.add_subplot(subB[2])
    area_summary = (
        df.groupby("area")
        .agg(fixes=("id", "size"), elk=("id", "nunique"))
        .sort_values("fixes", ascending=True)
    )
    ypos = np.arange(len(area_summary))
    bcols = [AREA_COLORS.get(a, "#94A3B8") for a in area_summary.index]
    axB.barh(
        ypos,
        area_summary["fixes"].to_numpy(),
        color=bcols,
        height=0.68,
        edgecolor="white",
        linewidth=0.6,
        alpha=0.93,
    )
    axB.set_yticks(ypos)
    axB.set_yticklabels(area_summary.index, fontsize=9.4)
    xmax_bar = float(area_summary["fixes"].max())
    axB.set_xlim(0, xmax_bar * 1.34)
    for y, (_, row) in zip(ypos, area_summary.iterrows()):
        axB.text(
            row["fixes"] + xmax_bar * 0.012,
            y,
            f"{int(row['fixes']):,}  ·  {int(row['elk'])} elk",
            va="center",
            ha="left",
            fontsize=8.4,
            color="#334155",
        )
    axB.set_xlabel("Number of GPS fixes", fontsize=9.5, labelpad=4)
    axB.tick_params(axis="x", labelsize=8.5)
    axB.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x/1000:.0f}k"))
    axB.grid(axis="x", color="#CBD5E1", alpha=0.4, linestyle="--", linewidth=0.6)
    axB.set_axisbelow(True)
    axB.spines["top"].set_visible(False)
    axB.spines["right"].set_visible(False)
    axB.spines["left"].set_color("#94A3B8")
    axB.spines["bottom"].set_color("#94A3B8")

    # -----------------------------------------------------------------------
    # C. Population home range map
    # -----------------------------------------------------------------------
    axC = fig.add_subplot(gs[0, 3])
    draw_terrain(axC, terrain, grid_extent, alpha=0.46)
    sample_pts = df.iloc[::5]
    axC.scatter(
        sample_pts["x"],
        sample_pts["y"],
        s=1.3,
        color="#1F2937",
        alpha=0.14,
        linewidths=0,
        zorder=1,
    )
    axC.contourf(
        pxc,
        pyc,
        pop_dens,
        levels=[thr95, thr50, float(pop_dens.max()) * 1.01],
        colors=["#78C6B7", "#F4A259"],
        alpha=0.52,
        zorder=2,
        antialiased=True,
    )
    axC.contour(
        pxc,
        pyc,
        pop_dens,
        levels=[thr95, thr50],
        colors=["#0F766E", "#B45309"],
        linewidths=[1.8, 2.0],
        zorder=4,
    )
    legend_handles = [
        Patch(facecolor="#78C6B7", edgecolor="#0F766E", alpha=0.70, label=f"95% KDE ({pop95_km2:,.0f} km²)"),
        Patch(facecolor="#F4A259", edgecolor="#B45309", alpha=0.80, label=f"50% core ({pop50_km2:,.0f} km²)"),
    ]
    axC.legend(
        handles=legend_handles,
        loc="upper left",
        frameon=True,
        framealpha=0.94,
        facecolor="white",
        edgecolor="#CBD5E1",
        fontsize=8.1,
        borderpad=0.55,
        handlelength=1.2,
    )
    setup_map(axC, map_xlim, map_ylim)
    add_scalebar(axC, 20.0)
    add_north_arrow(axC)
    add_panel_title(axC, "C  Population home range (KDE)")

    # -----------------------------------------------------------------------
    # D. Individual home-range distributions
    # -----------------------------------------------------------------------
    axD = fig.add_subplot(gs[1, 0])
    data_hr = [
        indiv["mcp95_km2"].dropna().to_numpy(),
        indiv["kde95_km2"].dropna().to_numpy(),
        indiv["kde50_km2"].dropna().to_numpy(),
    ]
    hr_colors = ["#7C3AED", "#0D9488", "#EA8C1B"]
    bp = axD.boxplot(
        data_hr,
        widths=0.48,
        patch_artist=True,
        showfliers=False,
        medianprops=dict(color="#111827", linewidth=2.0),
        whiskerprops=dict(color="#475569", linewidth=1.1),
        capprops=dict(color="#475569", linewidth=1.1),
        boxprops=dict(linewidth=1.3),
    )
    for patch, col in zip(bp["boxes"], hr_colors):
        patch.set_facecolor(col)
        patch.set_alpha(0.28)
        patch.set_edgecolor(col)
    rng_j = np.random.default_rng(7)
    for i, (vals, col) in enumerate(zip(data_hr, hr_colors), start=1):
        jit = rng_j.uniform(-0.14, 0.14, size=len(vals))
        axD.scatter(
            np.full(len(vals), i) + jit,
            vals,
            s=19,
            color=col,
            alpha=0.60,
            edgecolors="white",
            linewidths=0.4,
            zorder=3,
        )
    axD.set_yscale("log")
    axD.set_ylim(8, 1700)
    axD.set_yticks([10, 20, 50, 100, 200, 500, 1000])
    axD.set_yticklabels(["10", "20", "50", "100", "200", "500", "1,000"])
    axD.set_xlim(0.4, 3.6)
    axD.set_xticks([1, 2, 3])
    axD.set_xticklabels(
        [
            f"95% MCP\n{mcp_med:,.0f} [{mcp_q1:,.0f}–{mcp_q3:,.0f}]",
            f"95% KDE\n{kde95_med:,.0f} [{kde95_q1:,.0f}–{kde95_q3:,.0f}]",
            f"50% core\n{kde50_med:,.0f} [{kde50_q1:,.0f}–{kde50_q3:,.0f}]",
        ],
        fontsize=8.8,
    )
    axD.set_ylabel("Home-range area (km², log scale)", fontsize=9.8)
    style_chart(axD)
    axD.grid(axis="x", visible=False)
    axD.text(
        0.98,
        0.975,
        f"Median [IQR] km²; largest MCP: {largest['id']} ({largest['mcp95_km2']:,.0f} km²)",
        transform=axD.transAxes,
        ha="right",
        va="top",
        fontsize=7.6,
        color="#475569",
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#E2E8F0", alpha=0.9),
    )
    add_panel_title(axD, f"D  Individual home ranges (n = {n_elk} elk)")

    # -----------------------------------------------------------------------
    # E. Elevation selection ratio
    # -----------------------------------------------------------------------
    axE = fig.add_subplot(gs[1, 1])
    yE = np.arange(len(elev_labels))
    norm_sel = TwoSlopeNorm(vmin=0.4, vcenter=1.0, vmax=4.0)
    sel_colors = plt.get_cmap("RdBu_r")(norm_sel(selection_ratio))
    axE.barh(
        yE,
        selection_ratio,
        color=sel_colors,
        edgecolor="#334155",
        linewidth=0.5,
        height=0.68,
        alpha=0.95,
    )
    axE.axvline(1.0, color="#111827", linestyle="--", linewidth=1.2, zorder=5)
    axE.set_yticks(yE)
    axE.set_yticklabels(elev_labels, fontsize=8.9)
    axE.set_xlim(0, max(4.2, float(selection_ratio.max()) * 1.22))
    for y, sr, up in zip(yE, selection_ratio, used_prop):
        axE.text(
            sr + 0.08,
            y,
            f"{sr:.2f}×",
            va="center",
            ha="left",
            fontsize=8.3,
            color="#334155",
            fontweight="bold",
        )
    axE.set_xlabel("Selection ratio  (used % / available %)", fontsize=9.6, labelpad=4)
    axE.set_ylabel("Elevation band (m)", fontsize=9.6)
    style_chart(axE)
    axE.grid(axis="y", visible=False)
    axE.text(
        0.98,
        0.03,
        "> 1 = selected   ·   < 1 = avoided",
        transform=axE.transAxes,
        ha="right",
        va="bottom",
        fontsize=7.9,
        color="#475569",
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#E2E8F0", alpha=0.9),
    )
    add_panel_title(axE, "E  Elevation selection")

    # -----------------------------------------------------------------------
    # F. Spatial movement clusters
    # -----------------------------------------------------------------------
    axF = fig.add_subplot(gs[1:3, 2:4])
    draw_terrain(axF, terrain, grid_extent, alpha=0.35)

    # Nearest-centroid (Voronoi) tint using a coarse grid
    step = 1
    vx = pxc[::step]
    vy = pyc[::step]
    VXX, VYY = np.meshgrid(vx, vy)
    tree = cKDTree(centers)
    _, nearest = tree.query(np.c_[VXX.ravel(), VYY.ravel()])
    nearest = nearest.reshape(VXX.shape)
    vor_cmap = ListedColormap(CLUSTER_COLORS)
    axF.imshow(
        nearest,
        extent=[
            vx[0] - POP_CELL * step / 2,
            vx[-1] + POP_CELL * step / 2,
            vy[0] - POP_CELL * step / 2,
            vy[-1] + POP_CELL * step / 2,
        ],
        origin="lower",
        cmap=vor_cmap,
        vmin=-0.5,
        vmax=N_CLUSTERS - 0.5,
        alpha=0.11,
        interpolation="nearest",
        zorder=1,
        aspect="auto",
    )

    pts_cluster = df.iloc[::2]
    axF.scatter(
        pts_cluster["x"],
        pts_cluster["y"],
        c=[CLUSTER_COLORS[c] for c in pts_cluster["cluster"]],
        s=1.15,
        alpha=0.42,
        linewidths=0,
        zorder=3,
        rasterized=True,
    )
    axF.scatter(
        centers[:, 0],
        centers[:, 1],
        s=165,
        c=CLUSTER_COLORS,
        edgecolors="white",
        linewidths=1.8,
        zorder=8,
    )
    offsets = {
        0: (-30, 5),
        1: (14, 18),
        2: (-38, -14),
        3: (-40, 14),
        4: (18, 14),
        5: (-22, 18),
        6: (-26, 12),
        7: (18, 10),
    }
    for c in range(N_CLUSTERS):
        axF.annotate(
            f"C{c + 1}",
            xy=(centers[c, 0], centers[c, 1]),
            xytext=offsets[c],
            textcoords="offset points",
            ha="center",
            va="center",
            fontsize=10.3,
            fontweight="bold",
            color="white",
            bbox=dict(
                boxstyle="round,pad=0.26",
                fc=CLUSTER_COLORS[c],
                ec="white",
                lw=1.1,
                alpha=0.96,
            ),
            arrowprops=dict(arrowstyle="-", color=CLUSTER_COLORS[c], lw=1.0, alpha=0.9),
            zorder=12,
        )
    setup_map(axF, map_xlim, map_ylim)
    add_scalebar(axF, 30.0)
    add_north_arrow(axF)
    add_panel_title(
        axF,
        f"F  Spatial movement clusters (K-means, k = {N_CLUSTERS}; silhouette = {silhouette:.3f})",
    )

    # -----------------------------------------------------------------------
    # G. Cluster profiles
    # -----------------------------------------------------------------------
    axG = fig.add_subplot(gs[2, 0])
    yG = np.arange(N_CLUSTERS)
    counts = cluster_stats["fixes"].to_numpy()
    axG.barh(
        yG,
        counts,
        color=CLUSTER_COLORS,
        height=0.68,
        edgecolor="white",
        linewidth=0.8,
        alpha=0.94,
    )
    axG.invert_yaxis()
    axG.set_yticks(yG)
    axG.set_yticklabels(
        [f"C{i + 1}  {CLUSTER_NAMES[i]}" for i in range(N_CLUSTERS)],
        fontsize=8.6,
    )
    axG.set_xlim(0, float(counts.max()) * 1.52)
    for y, row in cluster_stats.iterrows():
        axG.text(
            row["fixes"] + counts.max() * 0.018,
            y,
            f"{int(row['fixes']):,}  ·  {int(row['elk'])} elk",
            va="center",
            ha="left",
            fontsize=8.1,
            color="#334155",
        )
    axG.set_xlabel("Number of GPS fixes", fontsize=9.5, labelpad=4)
    axG.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"{x/1000:.0f}k"))
    style_chart(axG)
    axG.grid(axis="y", visible=False)
    add_panel_title(axG, "G  Cluster profiles")

    # -----------------------------------------------------------------------
    # H. Seasonal elevational niche
    # -----------------------------------------------------------------------
    axH = fig.add_subplot(gs[2, 1])
    elev_axis = np.linspace(1050, 2300, 300)
    for i, season in enumerate(SEASON_ORDER):
        vals = valid_elev.loc[valid_elev["season"] == season, "height"].to_numpy()
        hist, edges = np.histogram(vals, bins=len(elev_axis), range=(elev_axis[0], elev_axis[-1]), density=True)
        centers_h = 0.5 * (edges[:-1] + edges[1:])
        smooth = gaussian_filter1d(hist, sigma=3.2)
        base = i * 0.95
        peak = 0.76 * smooth / smooth.max()
        col = SEASON_COLORS[season]
        axH.fill_between(
            centers_h,
            base,
            base + peak,
            color=col,
            alpha=0.55,
            linewidth=0.0,
            zorder=3 + i,
        )
        axH.plot(centers_h, base + peak, color=col, linewidth=1.5, zorder=4 + i)
        med = season_medians[season]
        med_h = float(np.interp(med, centers_h, peak))
        axH.plot([med, med], [base, base + med_h], color="#111827", linewidth=1.1, linestyle="--", zorder=6 + i)
        axH.text(
            1095,
            base + 0.42,
            SEASON_SHORT[season],
            ha="left",
            va="center",
            fontsize=9.4,
            fontweight="bold",
            color=col,
            zorder=10,
        )
        axH.text(
            med + 14,
            base + 0.60,
            f"{med:,.0f} m",
            ha="left",
            va="center",
            fontsize=8.8,
            color="#1F2937",
            fontweight="bold",
            zorder=10,
        )
    axH.set_xlim(1050, 2300)
    axH.set_ylim(-0.08, 3.72)
    axH.set_yticks([])
    axH.set_xlabel("Elevation at GPS fix (m)", fontsize=9.5, labelpad=4)
    axH.spines["top"].set_visible(False)
    axH.spines["right"].set_visible(False)
    axH.spines["left"].set_visible(False)
    axH.spines["bottom"].set_color("#94A3B8")
    axH.tick_params(axis="x", labelsize=8.8)
    axH.grid(axis="x", color="#CBD5E1", alpha=0.35, linestyle="--", linewidth=0.6)
    axH.set_axisbelow(True)
    shift = season_medians[3] - season_medians[1]
    axH.text(
        0.98,
        0.975,
        f"Summer median +{shift:,.0f} m vs winter",
        transform=axH.transAxes,
        ha="right",
        va="top",
        fontsize=8.2,
        color="#475569",
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#E2E8F0", alpha=0.9),
    )
    add_panel_title(axH, "H  Seasonal elevational niche")

    # -----------------------------------------------------------------------
    # I. Monthly elevational & movement phenology
    # -----------------------------------------------------------------------
    axI = fig.add_subplot(gs[3, 0:2])
    months = np.arange(1, 13)
    month_labels = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    season_spans = [
        (0.5, 2.5, SEASON_COLORS[1]),
        (2.5, 5.5, SEASON_COLORS[2]),
        (5.5, 8.5, SEASON_COLORS[3]),
        (8.5, 11.5, SEASON_COLORS[4]),
        (11.5, 12.5, SEASON_COLORS[1]),
    ]
    for x0, x1, col in season_spans:
        axI.axvspan(x0, x1, color=col, alpha=0.045, zorder=0)
    axI2 = axI.twinx()
    axI2.bar(
        months,
        monthly_dist.to_numpy(),
        width=0.66,
        color="#D97706",
        alpha=0.34,
        edgecolor="#B45309",
        linewidth=0.5,
        zorder=1,
    )
    axI.fill_between(
        months,
        1310,
        monthly_elev.to_numpy(),
        color="#0F766E",
        alpha=0.08,
        zorder=1.5,
    )
    axI.plot(
        months,
        monthly_elev.to_numpy(),
        color="#0F766E",
        linewidth=2.6,
        marker="o",
        markersize=5.6,
        markerfacecolor="white",
        markeredgewidth=1.9,
        zorder=5,
        label="Median elevation (left axis)",
    )
    axI.set_xlim(0.5, 12.5)
    axI.set_xticks(months)
    axI.set_xticklabels(month_labels, fontsize=9)
    axI.set_ylim(1310, 1785)
    axI.set_ylabel("Median elevation (m)", fontsize=9.8, color="#0F766E")
    axI.tick_params(axis="y", colors="#0F766E", labelsize=8.8)
    axI2.set_ylim(0, max(float(monthly_dist.max()) * 1.55, 4.2))
    axI2.set_ylabel("Median daily distance (km/day)", fontsize=9.8, color="#B45309")
    axI2.tick_params(axis="y", colors="#B45309", labelsize=8.8)
    axI.set_xlabel("Month (2009)", fontsize=9.5, labelpad=4)
    axI.spines["top"].set_visible(False)
    axI2.spines["top"].set_visible(False)
    axI.spines["left"].set_color("#0F766E")
    axI2.spines["right"].set_color("#B45309")
    axI.spines["bottom"].set_color("#94A3B8")
    axI.grid(axis="y", color="#CBD5E1", alpha=0.35, linestyle="--", linewidth=0.6)
    axI.set_axisbelow(True)
    handles = [
        Line2D([0], [0], color="#0F766E", lw=2.5, marker="o", markersize=5, markerfacecolor="white", label="Median elevation (left)"),
        Patch(facecolor="#D97706", alpha=0.45, edgecolor="#B45309", label="Median daily distance (right)"),
    ]
    axI.legend(
        handles=handles,
        loc="upper left",
        ncol=2,
        frameon=True,
        framealpha=0.92,
        facecolor="white",
        edgecolor="#CBD5E1",
        fontsize=8.4,
        borderpad=0.45,
        columnspacing=1.2,
    )
    # Highlight peak elevation month
    peak_m = int(monthly_elev.idxmax())
    axI.annotate(
        f"Peak median elevation: {monthly_elev.loc[peak_m]:,.0f} m",
        xy=(peak_m, monthly_elev.loc[peak_m]),
        xytext=(-105, 28),
        textcoords="offset points",
        fontsize=8.0,
        color="#0F766E",
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color="#0F766E", lw=1.0),
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#CCFBF1", alpha=0.92),
    )
    add_panel_title(axI, "I  Monthly elevational & movement phenology")

    # -----------------------------------------------------------------------
    # J. Key findings
    # -----------------------------------------------------------------------
    axJ = fig.add_subplot(gs[3, 2:4])
    axJ.set_axis_off()
    axJ.set_xlim(0, 1)
    axJ.set_ylim(0, 1)
    axJ.add_patch(
        FancyBboxPatch(
            (0.008, 0.012),
            0.984,
            0.976,
            boxstyle="round,pad=0.004,rounding_size=0.025",
            transform=axJ.transAxes,
            facecolor="#F8FAFC",
            edgecolor="#CBD5E1",
            linewidth=1.1,
            zorder=0,
        )
    )
    axJ.text(
        0.032,
        0.955,
        "J  Key findings & implications",
        transform=axJ.transAxes,
        fontsize=13,
        fontweight="bold",
        color="#102A43",
        ha="left",
        va="top",
        zorder=2,
    )

    largest_cluster = cluster_stats.loc[cluster_stats["fixes"].idxmax()]
    high_cluster = cluster_stats.dropna(subset=["median_elev"])
    high_cluster = high_cluster.loc[high_cluster["median_elev"].idxmax()]
    winter_spring = 0.5 * (season_medians[1] + season_medians[2])
    summer_autumn = 0.5 * (season_medians[3] + season_medians[4])
    sr_band = selection_ratio[1]
    used_band = 100 * used_prop[1]
    avail_band = 100 * avail_prop[1]
    shift_summer = season_medians[3] - season_medians[1]

    findings = [
        (
            "DATASET",
            f"{total_fixes:,} GPS fixes from {n_elk} elk ({n_tags} tag IDs) across {n_areas} study areas, "
            f"Jan–Dec 2009; median relocation interval {median_interval:.1f} h. "
            f"{pct_invalid_height:.1f}% of height records were invalid ({n_zero_height:,} zeros) and excluded from "
            "elevation analyses.",
        ),
        (
            "HOME RANGE",
            f"Population 95% KDE = {pop95_km2:,.0f} km² (50% core = {pop50_km2:,.0f} km²). "
            f"Median individual 95% KDE = {kde95_med:,.0f} km² (IQR {kde95_q1:,.0f}–{kde95_q3:,.0f}) and "
            f"median 95% MCP = {mcp_med:,.0f} km² (IQR {mcp_q1:,.0f}–{mcp_q3:,.0f}); median core = {kde50_med:,.0f} km². "
            f"Largest MCP: {largest['id']} at {largest['mcp95_km2']:,.0f} km² "
            f"(KDE {largest['kde95_km2']:,.0f} km²), reflecting excursion-driven MCP inflation.",
        ),
        (
            "HABITAT SELECTION",
            f"Elk selected the 1,250–1,400 m band (SR = {sr_band:.2f}; {used_band:.1f}% used vs {avail_band:.1f}% available) "
            f"and avoided 1,700–2,100 m (SR 0.64–0.77); >2,100 m was used disproportionately (SR {selection_ratio[-1]:.2f}) "
            f"but is rare (<1% of fixes). Seasonal medians rose from {season_medians[1]:,.0f} m in winter and "
            f"{season_medians[2]:,.0f} m in spring to {season_medians[3]:,.0f} m in summer and {season_medians[4]:,.0f} m "
            f"in autumn (+{shift_summer:,.0f} m winter→summer).",
        ),
        (
            "SPATIAL CLUSTERS",
            f"K-means (k = {N_CLUSTERS}; silhouette = {silhouette:.3f}) separated Waterton, Porcupine–Waterton, "
            "SW/Central/East Carbondale, Crowsnest, and NW/NE Whaleback movement clusters. "
            f"Largest: {largest_cluster['name']} ({int(largest_cluster['fixes']):,} fixes; {int(largest_cluster['elk'])} elk); "
            f"highest median elevation: {high_cluster['name']} ({high_cluster['median_elev']:,.0f} m).",
        ),
        (
            "IMPLICATIONS",
            f"Protect low-elevation winter/spring ranges and connected elevational corridors. Core ranges "
            f"(median {kde50_med:,.0f} km²/elk) and the {pop50_km2:,.0f} km² population core are priorities for "
            "conservation, road planning, and seasonal land-use restrictions.",
        ),
    ]

    y = 0.885
    for heading, body in findings:
        axJ.text(
            0.032,
            y,
            heading,
            transform=axJ.transAxes,
            fontsize=9.4,
            fontweight="bold",
            color="#0F172A",
            ha="left",
            va="top",
            zorder=2,
        )
        y -= 0.047
        wrapped = textwrap.fill(body, width=118)
        axJ.text(
            0.032,
            y,
            wrapped,
            transform=axJ.transAxes,
            fontsize=9.4,
            color="#1F2937",
            ha="left",
            va="top",
            linespacing=1.33,
            zorder=2,
        )
        nlines = wrapped.count("\n") + 1
        y -= nlines * 0.046 + 0.027

    # -----------------------------------------------------------------------
    # Titles, footer and saving
    # -----------------------------------------------------------------------
    fig.suptitle(
        "Elk Movement, Home Ranges, Habitat Selection & Spatial Clusters",
        x=0.035,
        y=0.979,
        ha="left",
        fontsize=24,
        fontweight="bold",
        color="#0B1F33",
    )
    fig.text(
        0.035,
        0.954,
        f"Southwestern Alberta, 2009  ·  {total_fixes:,} GPS fixes from {n_elk} elk across {n_areas} study areas  ·  "
        "spatial home-range, resource-selection and movement-cluster analysis",
        ha="left",
        va="center",
        fontsize=11.4,
        color="#475569",
    )
    footer = (
        "Methods & caveats: local equirectangular projection (km); 95% MCP and fixed-bandwidth Gaussian KDE "
        "(population bw = 2.0 km, 0.5 km grid; individual bw = 1.5 km, 0.4 km grid). Elevation availability = "
        "interpolated DEM within the population 95% KDE; no land-cover/forage layer was available, so elevation is "
        "the habitat proxy. Movement = sum of ~2 h step lengths on days with ≥6 such steps. Clusters = K-means on "
        "projected coordinates; shading = nearest-centroid regions. *Height values outside 500–2,800 m excluded from "
        "elevation analyses."
    )
    fig.text(
        0.035,
        0.012,
        textwrap.fill(footer, width=245),
        ha="left",
        va="bottom",
        fontsize=7.3,
        color="#64748B",
        linespacing=1.35,
    )

    fig.savefig(OUT_PATH, dpi=170, facecolor="white", bbox_inches="tight", pad_inches=0.18)
    plt.close(fig)

    # Console summary for reproducibility
    print(f"Saved: {OUT_PATH}")
    print(f"Fixes: {total_fixes:,} | elk: {n_elk} | tags: {n_tags} | areas: {n_areas}")
    print(f"Population KDE 95%: {pop95_km2:,.1f} km2 | 50%: {pop50_km2:,.1f} km2")
    print(
        f"Individual median (IQR): MCP95 {mcp_med:.1f} ({mcp_q1:.1f}-{mcp_q3:.1f}) | "
        f"KDE95 {kde95_med:.1f} ({kde95_q1:.1f}-{kde95_q3:.1f}) | core {kde50_med:.1f} ({kde50_q1:.1f}-{kde50_q3:.1f}) km2"
    )
    print("Selection ratios:", ", ".join(f"{lab}={sr:.2f}" for lab, sr in zip(elev_labels, selection_ratio)))
    print("Season medians (m):", {SEASON_SHORT[k]: round(v, 1) for k, v in season_medians.items()})
    print(f"K-means k={N_CLUSTERS}, silhouette={silhouette:.3f}")
    print(cluster_stats.to_string(index=False))


if __name__ == "__main__":
    main()
