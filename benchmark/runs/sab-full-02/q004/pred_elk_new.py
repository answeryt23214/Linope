#!/usr/bin/env python3
"""
Elk movement analysis - Southwestern Alberta (2009)
===================================================
Standalone analysis program that:
  1. Loads the Elk GPS telemetry GeoJSON (150k+ fixes, 68 elk).
  2. Projects coordinates to a local azimuthal-equidistant metric grid.
  3. Estimates individual and population home ranges (100% MCP and
     volume-contour kernel density estimation: 95% range and 50% core).
  4. Assesses habitat selection for elevation bands (seasonal use vs.
     availability, chi-square tests) and use of study areas.
  5. Identifies spatial clusters of elk movements with DBSCAN (fix-level
     hotspots) and clustering of individual home-range centres (herds).
  6. Quantifies movement metrics (step length, speed, diel activity,
     seasonal elevational migration).
  7. Produces a 12-panel summary figure saved as
     pred_results/Elk_Analysis.png and prints a text summary.

Dependencies: numpy, pandas, scipy, scikit-learn, matplotlib.
Run from the workspace root:  python pred_elk_new.py
"""

import json
import sys
import textwrap
import time
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
from matplotlib.gridspec import GridSpec, GridSpecFromSubplotSpec
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from scipy.ndimage import gaussian_filter
from scipy.spatial import ConvexHull
from scipy.stats import chi2_contingency
from sklearn.cluster import DBSCAN

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
R_EARTH = 6371008.8  # mean Earth radius (m)
GRID_CELL_M = 400.0  # KDE grid cell size (m)
GRID_PAD_M = 10000.0  # padding around data extent for KDE (m)
DBSCAN_EPS_FIX_M = 1500.0
DBSCAN_MIN_SAMPLES = 25
HERD_EPS_M = 8000.0
HERD_MIN_SAMPLES = 2
ELEV_BIN_EDGES = np.arange(800.0, 2401.0, 200.0)  # 8 bands, 800-2400 m
ELEV_VALID_RANGE = (500.0, 3000.0)

SEASON_MAP = {1: "Winter", 2: "Spring", 3: "Summer", 4: "Autumn"}
SEASON_ORDER = ["Winter", "Spring", "Summer", "Autumn"]
SEASON_COLORS = {
    "Winter": "#4e79a7",
    "Spring": "#59a14f",
    "Summer": "#e15759",
    "Autumn": "#f28e2b",
}
AREA_COLORS = {
    "Carbondale": "#1f77b4",
    "Crowsnest": "#ff7f0e",
    "Whaleback": "#2ca02c",
    "Waterton": "#d62728",
    "Porcupine Hills": "#9467bd",
    "Beauvais": "#8c564b",
    "Unassigned": "#7f7f7f",
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ----------------------------------------------------------------------------
# Data loading and geometry helpers
# ----------------------------------------------------------------------------
def resolve_paths(data_arg=None, out_arg=None):
    base = Path(__file__).resolve().parent
    if data_arg is None:
        candidates = [
            Path("benchmark/datasets/ElkMovement/Elk_in_Southwestern_Alberta_2009.geojson"),
            base / "benchmark/datasets/ElkMovement/Elk_in_Southwestern_Alberta_2009.geojson",
        ]
        data_path = next((c for c in candidates if c.exists()), None)
        if data_path is None:
            raise FileNotFoundError("Elk GeoJSON dataset not found")
    else:
        data_path = Path(data_arg)
    out_path = Path(out_arg) if out_arg else Path("pred_results/Elk_Analysis.png")
    if out_path.parent == Path("pred_results") and not Path("benchmark").exists():
        # If launched from another cwd, anchor output next to the script
        if (base / "pred_results").exists() or True:
            out_path = base / "pred_results/Elk_Analysis.png"
    return data_path, out_path


def load_dataset(path):
    with open(path, "r", encoding="utf-8") as fh:
        gj = json.load(fh)
    rows = []
    for feat in gj["features"]:
        pr = feat["properties"]
        co = feat["geometry"]["coordinates"]
        rows.append(
            (
                co[0],
                co[1],
                pr.get("ind_ident"),
                pr.get("timestamp"),
                pr.get("height"),
                pr.get("comments"),
                pr.get("summer_indicator"),
                pr.get("dop"),
                pr.get("fix_type_r"),
            )
        )
    df = pd.DataFrame(
        rows,
        columns=[
            "lon",
            "lat",
            "ind_ident",
            "timestamp",
            "height",
            "comments",
            "summer_indicator",
            "dop",
            "fix_type",
        ],
    )
    return df


def project_aeqd(lon, lat):
    """Local azimuthal equidistant projection centred on the data (metres)."""
    lon_r = np.radians(lon)
    lat_r = np.radians(lat)
    lon0 = np.radians(np.mean(lon))
    lat0 = np.radians(np.mean(lat))
    dlon = lon_r - lon0
    k = np.sqrt(
        2.0 / (1.0 + np.sin(lat0) * np.sin(lat_r) + np.cos(lat0) * np.cos(lat_r) * np.cos(dlon))
    )
    x = R_EARTH * k * np.cos(lat_r) * np.sin(dlon)
    y = R_EARTH * k * (
        np.cos(lat0) * np.sin(lat_r) - np.sin(lat0) * np.cos(lat_r) * np.cos(dlon)
    )
    return x, y, lon0, lat0


def mcp_area_km2(x, y):
    if len(x) < 3:
        return np.nan
    try:
        hull = ConvexHull(np.column_stack([x, y]))
        return float(hull.volume / 1e6)
    except Exception:
        return np.nan


def hull_ring(x, y):
    try:
        hull = ConvexHull(np.column_stack([x, y]))
        verts = hull.points[hull.vertices]
        return np.vstack([verts, verts[0]])
    except Exception:
        return None


def adaptive_bandwidth(x, y, n, lo, hi):
    sx = np.std(x)
    sy = np.std(y)
    sigma = np.sqrt(0.5 * (sx * sx + sy * sy))
    h = sigma * (max(n, 2) ** (-1.0 / 6.0))
    return float(np.clip(h, lo, hi))


def kde_surface(x, y, x_edges, y_edges, cell, bandwidth):
    """2D Gaussian KDE evaluated on a grid; returns probability per cell (ny, nx)."""
    counts, _, _ = np.histogram2d(x, y, bins=[x_edges, y_edges])
    sigma = max(bandwidth / cell, 0.6)
    sm = gaussian_filter(counts, sigma=sigma, mode="constant", cval=0.0, truncate=4.0)
    total = sm.sum()
    if total <= 0:
        return np.zeros_like(sm.T)
    return (sm / total).T.astype(np.float32)


def volume_threshold(surface, level):
    """Density threshold enclosing `level` of the probability mass."""
    vals = np.sort(surface.ravel())[::-1]
    cum = np.cumsum(vals.astype(np.float64))
    cum /= cum[-1]
    idx = min(int(np.searchsorted(cum, level)), vals.size - 1)
    return float(vals[idx])


def surface_area_km2(surface, threshold, cell):
    return float((surface >= threshold).sum() * (cell / 1000.0) ** 2)


# ----------------------------------------------------------------------------
# Main analysis
# ----------------------------------------------------------------------------
def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    t_start = time.time()
    data_path, out_path = resolve_paths()
    log(f"Loading {data_path}")
    df = load_dataset(data_path)

    # ---- Clean attributes -------------------------------------------------
    df["area"] = (
        df["comments"]
        .fillna("Unassigned")
        .astype(str)
        .str.strip()
        .replace({"": "Unassigned", "nan": "Unassigned"})
    )
    df["time"] = pd.to_datetime(df["timestamp"], format="%Y-%m-%d %H:%M:%S", errors="coerce")
    df = df.dropna(subset=["time", "lon", "lat", "ind_ident"]).reset_index(drop=True)
    df["month"] = df["time"].dt.month
    df["hour"] = df["time"].dt.hour
    df["season"] = df["summer_indicator"].map(SEASON_MAP).fillna("Unknown")
    df["elev_valid"] = df["height"].between(*ELEV_VALID_RANGE)

    x, y, lon0, lat0 = project_aeqd(df["lon"].to_numpy(), df["lat"].to_numpy())
    df["x"] = x
    df["y"] = y
    df["xk"] = x / 1000.0
    df["yk"] = y / 1000.0
    n_fixes = len(df)
    elk_ids = sorted(df["ind_ident"].unique())
    n_elk = len(elk_ids)
    log(f"Loaded {n_fixes:,} fixes from {n_elk} elk; {df['area'].nunique()} areas")

    # ---- Grid for KDE -----------------------------------------------------
    xmin, xmax = x.min() - GRID_PAD_M, x.max() + GRID_PAD_M
    ymin, ymax = y.min() - GRID_PAD_M, y.max() + GRID_PAD_M
    nx = int(np.ceil((xmax - xmin) / GRID_CELL_M))
    ny = int(np.ceil((ymax - ymin) / GRID_CELL_M))
    x_edges = xmin + np.arange(nx + 1) * GRID_CELL_M
    y_edges = ymin + np.arange(ny + 1) * GRID_CELL_M
    xc = 0.5 * (x_edges[:-1] + x_edges[1:])
    yc = 0.5 * (y_edges[:-1] + y_edges[1:])
    xc_km, yc_km = xc / 1000.0, yc / 1000.0
    cell_km = GRID_CELL_M / 1000.0

    # ---- Individual home ranges ------------------------------------------
    log("Estimating individual home ranges (MCP + KDE volume contours)")
    ind_records = []
    for ind, sub in df.groupby("ind_ident"):
        if len(sub) < 30:
            continue
        sx = sub["x"].to_numpy()
        sy = sub["y"].to_numpy()
        n = len(sub)
        bw = adaptive_bandwidth(sx, sy, n, 800.0, 2500.0)
        surf = kde_surface(sx, sy, x_edges, y_edges, GRID_CELL_M, bw)
        thr95 = volume_threshold(surf, 0.95)
        thr50 = volume_threshold(surf, 0.50)
        med_area = str(sub["area"].mode().iloc[0])
        ind_records.append(
            {
                "id": ind,
                "n": n,
                "mcp": mcp_area_km2(sx, sy),
                "kde95": surface_area_km2(surf, thr95, GRID_CELL_M),
                "kde50": surface_area_km2(surf, thr50, GRID_CELL_M),
                "bw": bw,
                "thr95": thr95,
                "thr50": thr50,
                "surf": surf,
                "area": med_area,
                "cx": sx.mean() / 1000.0,
                "cy": sy.mean() / 1000.0,
            }
        )
    hr = pd.DataFrame(
        [{k: r[k] for k in ("id", "n", "mcp", "kde95", "kde50", "bw", "area", "cx", "cy")} for r in ind_records]
    )
    hr = hr.sort_values("mcp", ascending=False).reset_index(drop=True)

    # ---- Population-level home range -------------------------------------
    bw_pool = adaptive_bandwidth(x, y, n_fixes, 1500.0, 3500.0)
    surf_pool = kde_surface(x, y, x_edges, y_edges, GRID_CELL_M, bw_pool)
    thr95_pool = volume_threshold(surf_pool, 0.95)
    thr50_pool = volume_threshold(surf_pool, 0.50)
    area95_pool = surface_area_km2(surf_pool, thr95_pool, GRID_CELL_M)
    area50_pool = surface_area_km2(surf_pool, thr50_pool, GRID_CELL_M)
    mcp_pool = mcp_area_km2(x, y)
    pool_hull = hull_ring(x, y)

    # ---- Habitat: elevation selection ------------------------------------
    log("Assessing elevation habitat selection and study-area use")
    ve = df.loc[df["elev_valid"], ["height", "season", "area", "ind_ident", "month", "time"]].copy()
    bidx = np.digitize(ve["height"].to_numpy(), ELEV_BIN_EDGES) - 1
    keep = (bidx >= 0) & (bidx < len(ELEV_BIN_EDGES) - 1)
    ve = ve.loc[keep].copy()
    ve["bidx"] = bidx[keep]
    nbins = len(ELEV_BIN_EDGES) - 1
    bin_centers = 0.5 * (ELEV_BIN_EDGES[:-1] + ELEV_BIN_EDGES[1:])
    overall_counts = np.bincount(ve["bidx"].astype(int), minlength=nbins).astype(float)
    avail_prop = overall_counts / overall_counts.sum()

    sel_ratios = {}
    season_n = {}
    season_used_counts = {}
    season_chi = {}
    for s in SEASON_ORDER:
        sub = ve[ve["season"] == s]
        season_n[s] = int(len(sub))
        used = np.bincount(sub["bidx"].astype(int), minlength=nbins).astype(float)
        season_used_counts[s] = used
        with np.errstate(divide="ignore", invalid="ignore"):
            w = np.where(avail_prop > 0, (used / max(used.sum(), 1)) / avail_prop, np.nan)
        sel_ratios[s] = w
        other = overall_counts - used
        tab = np.vstack([used, other])
        tab = tab[:, tab.sum(axis=0) > 0]
        try:
            chi2_s, p_s, _, _ = chi2_contingency(tab)
            season_chi[s] = (float(chi2_s), float(p_s))
        except Exception:
            season_chi[s] = (np.nan, np.nan)

    # Global season x elevation contingency test
    season_table = np.vstack([season_used_counts[s] for s in SEASON_ORDER])
    season_table = season_table[:, season_table.sum(axis=0) > 0]
    try:
        chi2_glob, p_glob, dof_glob, _ = chi2_contingency(season_table)
        n_tab = season_table.sum()
        cramers_v = float(np.sqrt(chi2_glob / (n_tab * (min(season_table.shape) - 1))))
    except Exception:
        chi2_glob, p_glob, dof_glob, cramers_v = np.nan, np.nan, 0, np.nan

    top_bin_i = int(np.argmax(overall_counts))
    top_bin_label = f"{int(ELEV_BIN_EDGES[top_bin_i])}-{int(ELEV_BIN_EDGES[top_bin_i + 1])} m"
    top_bin_share = float(overall_counts[top_bin_i] / overall_counts.sum())

    elev_med_by_season = {
        s: float(ve.loc[ve["season"] == s, "height"].median()) for s in SEASON_ORDER
    }
    overall_elev_med = float(ve["height"].median())
    overall_elev_min = float(ve["height"].min())
    overall_elev_max = float(ve["height"].max())

    # ---- Habitat: study area use & seasonality ---------------------------
    area_counts = df["area"].value_counts()
    area_order = area_counts.index.tolist()
    area_tab = pd.crosstab(df["area"], df["season"]).reindex(columns=SEASON_ORDER, fill_value=0)
    area_tab = area_tab.loc[area_order]
    try:
        chi2_area, p_area, _, _ = chi2_contingency(area_tab.values)
        v_area = float(np.sqrt(chi2_area / (area_tab.values.sum() * (min(area_tab.values.shape) - 1))))
    except Exception:
        chi2_area, p_area, v_area = np.nan, np.nan, np.nan

    # ---- Spatial clusters (DBSCAN on fixes) ------------------------------
    log("Clustering fixes with DBSCAN (eps=1.5 km, minPts=25)")
    pts = np.column_stack([x, y])
    try:
        db = DBSCAN(eps=DBSCAN_EPS_FIX_M, min_samples=DBSCAN_MIN_SAMPLES, algorithm="ball_tree", n_jobs=-1).fit(pts)
    except TypeError:
        db = DBSCAN(eps=DBSCAN_EPS_FIX_M, min_samples=DBSCAN_MIN_SAMPLES, algorithm="ball_tree").fit(pts)
    fix_labels = db.labels_
    cluster_ids = sorted(
        [int(c) for c in np.unique(fix_labels) if c >= 0],
        key=lambda c: -int((fix_labels == c).sum()),
    )
    cluster_names = {c: f"C{i + 1}" for i, c in enumerate(cluster_ids)}
    n_clusters = len(cluster_ids)
    noise_pct = 100.0 * float((fix_labels == -1).mean())

    cluster_rows = []
    for c in cluster_ids:
        mask = fix_labels == c
        sub = df.loc[mask]
        cx_m = float(sub["x"].mean())
        cy_m = float(sub["y"].mean())
        ring = hull_ring(sub["x"].to_numpy(), sub["y"].to_numpy())
        hull_km2 = mcp_area_km2(sub["x"].to_numpy(), sub["y"].to_numpy())
        dom_area = sub["area"].value_counts().index[0]
        dom_share = float(sub["area"].value_counts(normalize=True).iloc[0])
        season_counts = sub["season"].value_counts().reindex(SEASON_ORDER, fill_value=0)
        frac = season_counts / max(season_counts.sum(), 1)
        ev = sub.loc[sub["elev_valid"], "height"]
        cluster_rows.append(
            {
                "id": c,
                "name": cluster_names[c],
                "n": int(mask.sum()),
                "n_ind": int(sub["ind_ident"].nunique()),
                "dom_area": dom_area,
                "dom_share": dom_share,
                "hull_km2": hull_km2,
                "mean_elev": float(ev.mean()) if len(ev) else np.nan,
                "cx_km": cx_m / 1000.0,
                "cy_km": cy_m / 1000.0,
                "ring": ring,
                "frac_Winter": float(frac["Winter"]),
                "frac_Spring": float(frac["Spring"]),
                "frac_Summer": float(frac["Summer"]),
                "frac_Autumn": float(frac["Autumn"]),
            }
        )
    cluster_df = pd.DataFrame(cluster_rows)

    # ---- Herd clusters from individual home-range centres -----------------
    log("Clustering individual home-range centres (herd structure)")
    cent = df.groupby("ind_ident")[["x", "y"]].mean()
    herd_labels = DBSCAN(eps=HERD_EPS_M, min_samples=HERD_MIN_SAMPLES).fit_predict(cent.to_numpy())
    herd_map = pd.Series(herd_labels, index=cent.index)
    df["herd"] = df["ind_ident"].map(herd_map)
    herd_ids = sorted(
        [int(h) for h in np.unique(herd_labels) if h >= 0],
        key=lambda h: -int((herd_labels == h).sum()),
    )
    n_herd = len(herd_ids)
    herd_rows = []
    for h in herd_ids:
        members = herd_map.index[herd_map == h].tolist()
        sub = df[df["herd"] == h]
        ring = hull_ring(sub["x"].to_numpy(), sub["y"].to_numpy())
        herd_rows.append(
            {
                "id": h,
                "n_elk": len(members),
                "n_fixes": int(len(sub)),
                "members": members,
                "dom_area": sub["area"].value_counts().index[0],
                "ring": ring,
                "cx_km": float(sub["x"].mean() / 1000.0),
                "cy_km": float(sub["y"].mean() / 1000.0),
            }
        )
    herd_df = pd.DataFrame(herd_rows)
    herd_sizes = [int(r["n_elk"]) for r in herd_rows]

    # ---- Movement metrics -------------------------------------------------
    log("Computing movement metrics")
    mv = df.sort_values(["ind_ident", "time"]).copy()
    grp = mv.groupby("ind_ident", sort=False)
    mv["dx"] = grp["x"].diff()
    mv["dy"] = grp["y"].diff()
    mv["dt_h"] = grp["time"].diff().dt.total_seconds() / 3600.0
    mv["step"] = np.hypot(mv["dx"], mv["dy"])
    mv["speed"] = mv["step"] / (mv["dt_h"] * 1000.0)
    valid_mv = (
        mv["dt_h"].notna()
        & (mv["dt_h"] > 0)
        & (mv["dt_h"] <= 24)
        & (mv["speed"] > 0)
        & (mv["speed"] <= 10)
        & mv["step"].notna()
    )
    vm = mv.loc[valid_mv].copy()
    med_step = float(vm["step"].median())
    med_dt = float(vm["dt_h"].median())
    med_speed = float(vm["speed"].median())
    total_distance_km = float(vm["step"].sum() / 1000.0)

    diel = (
        vm.groupby("hour")["speed"]
        .agg(
            median="median",
            q25=lambda v: v.quantile(0.25),
            q75=lambda v: v.quantile(0.75),
            count="count",
        )
        .reindex(range(24))
    )
    if diel["median"].notna().any():
        peak_hour = int(diel["median"].idxmax())
    else:
        peak_hour = 0

    # Monthly elevation (elevational migration)
    monthly_elev = ve.groupby("month")["height"].mean().reindex(range(1, 13))
    m_min, m_max = int(monthly_elev.idxmin()), int(monthly_elev.idxmax())
    month_abbr = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    # Study-area monthly elevation curves (only areas with enough data)
    named_areas = [a for a in area_order if a != "Unassigned"][:6]
    elev_area_month = (
        ve[ve["area"].isin(named_areas)]
        .groupby(["area", "month"])["height"]
        .agg(["mean", "sem", "count"])
        .reset_index()
    )
    elev_area_month = elev_area_month[elev_area_month["count"] >= 10]

    # ---- Aggregate statistics for summary --------------------------------
    med_mcp = float(hr["mcp"].median())
    q1_mcp, q3_mcp = float(hr["mcp"].quantile(0.25)), float(hr["mcp"].quantile(0.75))
    med_kde95 = float(hr["kde95"].median())
    med_kde50 = float(hr["kde50"].median())
    largest = hr.iloc[0]
    top_area = area_order[0]
    top_area_share = 100.0 * float(area_counts.iloc[0]) / n_fixes
    top_cluster = cluster_df.iloc[0]

    data_start = df["time"].min()
    data_end = df["time"].max()

    log(
        f"Home ranges: median MCP={med_mcp:.1f} km2, KDE95={med_kde95:.1f} km2, "
        f"KDE50={med_kde50:.1f} km2; clusters={n_clusters}, herds={n_herd}"
    )

    # ========================================================================
    # Plotting
    # ========================================================================
    log("Building figure")
    fig = plt.figure(figsize=(20.0, 23.0), dpi=130, facecolor="white")
    gs = GridSpec(
        4,
        3,
        figure=fig,
        hspace=0.36,
        wspace=0.25,
        left=0.045,
        right=0.985,
        top=0.945,
        bottom=0.03,
    )
    fig.suptitle(
        "Elk (Cervus elaphus) Movement, Home Ranges, Habitat Selection and Spatial Clusters — Southwestern Alberta, 2009",
        fontsize=17,
        fontweight="bold",
        y=0.982,
    )
    fig.text(
        0.5,
        0.958,
        f"{n_fixes:,} GPS fixes · {n_elk} elk · {df['area'].nunique()} study areas · "
        f"local azimuthal-equidistant projection (km) · 95%/50% KDE volume contours",
        ha="center",
        fontsize=10.5,
        color="0.3",
    )

    map_xlim = (x.min() / 1000.0 - 3.0, x.max() / 1000.0 + 3.0)
    map_ylim = (y.min() / 1000.0 - 3.0, y.max() / 1000.0 + 3.0)

    def style_map(ax, xlabel=True):
        ax.set_aspect("equal")
        ax.set_xlim(*map_xlim)
        ax.set_ylim(*map_ylim)
        ax.grid(True, color="0.9", lw=0.5, zorder=0)
        ax.tick_params(labelsize=8)
        if xlabel:
            ax.set_xlabel("Easting (km, local AEQD)", fontsize=9)
        ax.set_ylabel("Northing (km)", fontsize=9)

    def add_scalebar(ax, length_km=20):
        xl, yl = ax.get_xlim(), ax.get_ylim()
        x0 = xl[0] + 0.06 * (xl[1] - xl[0])
        y0 = yl[0] + 0.07 * (yl[1] - yl[0])
        ax.plot(
            [x0, x0 + length_km],
            [y0, y0],
            color="black",
            lw=2.5,
            solid_capstyle="butt",
            zorder=25,
        )
        ax.text(
            x0 + length_km / 2.0,
            y0 + 0.015 * (yl[1] - yl[0]),
            f"{length_km} km",
            ha="center",
            va="bottom",
            fontsize=8,
            zorder=25,
        )
        ax.text(
            xl[0] + 0.07 * (xl[1] - xl[0]),
            yl[1] - 0.07 * (yl[1] - yl[0]),
            "N ↑",
            fontsize=10,
            fontweight="bold",
            ha="center",
            va="center",
            zorder=25,
        )

    area_color_map = {
        a: AREA_COLORS.get(a, plt.get_cmap("Dark2")(i % 8))
        for i, a in enumerate(area_order)
    }

    # ---------------- Panel A: study-area overview map --------------------
    axA = fig.add_subplot(gs[0, 0])
    pt_colors = df["area"].map(area_color_map).to_numpy()
    axA.scatter(
        df["xk"],
        df["yk"],
        c=pt_colors,
        s=0.35,
        alpha=0.3,
        linewidths=0,
        rasterized=True,
        zorder=2,
    )
    top5 = df["ind_ident"].value_counts().head(5).index.tolist()
    track_colors = ["#000000", "#7b3294", "#008837", "#c51b7d", "#4d4d4d"]
    for i, ind in enumerate(top5):
        sub = df[df["ind_ident"] == ind].sort_values("time")
        axA.plot(
            sub["xk"],
            sub["yk"],
            lw=0.8,
            color=track_colors[i],
            alpha=0.75,
            zorder=4,
        )
        axA.text(
            sub["xk"].mean(),
            sub["yk"].mean(),
            f"{ind}",
            fontsize=7,
            fontweight="bold",
            ha="center",
            va="center",
            color=track_colors[i],
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.65),
            zorder=25,
        )
    for a in area_order:
        sub = df[df["area"] == a]
        axA.text(
            sub["xk"].mean(),
            sub["yk"].mean(),
            a,
            fontsize=7.2,
            ha="center",
            va="center",
            color="0.15",
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="0.7", lw=0.4, alpha=0.65),
            zorder=20,
        )
    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            color="w",
            markerfacecolor=area_color_map[a],
            markersize=6,
            label=f"{a} ({int(area_counts[a]):,})",
        )
        for a in area_order
    ]
    handles.append(Line2D([0], [0], color="black", lw=1.2, label="Tracks: top-5 elk"))
    axA.legend(
        handles=handles,
        loc="lower left",
        fontsize=6.8,
        ncol=2,
        framealpha=0.85,
        title="Study area (fixes)",
        title_fontsize=7.2,
    )
    style_map(axA)
    add_scalebar(axA, 20)
    axA.set_title("A. Study area, GPS fixes & example elk tracks", fontsize=11, fontweight="bold")

    # ---------------- Panel B: population utilization distribution --------
    axB = fig.add_subplot(gs[0, 1])
    p_km2 = surf_pool / (cell_km * cell_km)
    show_mask = surf_pool >= max(thr95_pool * 0.4, surf_pool.max() * 1e-4)
    masked = np.ma.masked_where(~show_mask, p_km2)
    vmin = float(np.percentile(p_km2[show_mask], 3)) if show_mask.any() else 1.0
    norm = LogNorm(vmin=max(vmin, 1e-3), vmax=float(p_km2.max()))
    pcm = axB.pcolormesh(
        x_edges / 1000.0,
        y_edges / 1000.0,
        masked,
        cmap="YlOrRd",
        norm=norm,
        shading="auto",
        rasterized=True,
        zorder=1,
    )
    axB.contour(
        xc_km,
        yc_km,
        surf_pool,
        levels=sorted([thr95_pool, thr50_pool]),
        colors=["black", "#08306b"],
        linewidths=[1.5, 2.0],
        zorder=6,
    )
    if pool_hull is not None:
        axB.plot(
            pool_hull[:, 0] / 1000.0,
            pool_hull[:, 1] / 1000.0,
            "--",
            color="#1f77b4",
            lw=1.5,
            zorder=5,
            label=f"100% MCP ({mcp_pool:,.0f} km²)",
        )
    contour_handles = [
        Line2D([0], [0], color="black", lw=1.5, label=f"95% KDE ({area95_pool:,.0f} km²)"),
        Line2D([0], [0], color="#08306b", lw=2.0, label=f"50% core ({area50_pool:,.0f} km²)"),
    ]
    if pool_hull is not None:
        contour_handles.append(
            Line2D([0], [0], color="#1f77b4", ls="--", lw=1.5, label=f"100% MCP ({mcp_pool:,.0f} km²)")
        )
    axB.legend(handles=contour_handles, loc="lower left", fontsize=7.2, framealpha=0.85)
    cbar = fig.colorbar(pcm, ax=axB, shrink=0.78, pad=0.02)
    cbar.set_label("Utilization density (fixes km⁻², log scale)", fontsize=8)
    cbar.ax.tick_params(labelsize=7)
    style_map(axB)
    add_scalebar(axB, 20)
    axB.set_title("B. Population utilization distribution & home range", fontsize=11, fontweight="bold")

    # ---------------- Panel C: individual home ranges ---------------------
    axC = fig.add_subplot(gs[0, 2])
    for rec in ind_records:
        if rec["n"] < 200:
            continue
        col = area_color_map.get(rec["area"], "#888888")
        axC.contour(
            xc_km,
            yc_km,
            rec["surf"],
            levels=[rec["thr50"]],
            colors=[col],
            linewidths=0.9,
            alpha=0.8,
            zorder=3,
        )
    axC.contour(
        xc_km,
        yc_km,
        surf_pool,
        levels=[thr95_pool],
        colors=["black"],
        linewidths=1.6,
        linestyles="--",
        zorder=6,
    )
    for ind in df["ind_ident"].value_counts().head(6).index:
        sub = df[df["ind_ident"] == ind]
        axC.text(
            sub["xk"].mean(),
            sub["yk"].mean(),
            ind,
            fontsize=7.5,
            fontweight="bold",
            ha="center",
            va="center",
            bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.7),
            zorder=20,
        )
    handles_C = [
        Patch(facecolor=area_color_map[a], edgecolor=area_color_map[a], label=a)
        for a in area_order
        if a != "Unassigned"
    ]
    handles_C.append(Line2D([0], [0], color="black", ls="--", lw=1.6, label="Population 95% KDE"))
    axC.legend(handles=handles_C, loc="lower left", fontsize=6.8, ncol=2, framealpha=0.85)
    style_map(axC)
    add_scalebar(axC, 20)
    axC.set_title("C. Individual 50% core KDE ranges (outlines; n ≥ 200 fixes)", fontsize=11, fontweight="bold")

    # ---------------- Panel D: home-range size comparison -----------------
    axD = fig.add_subplot(gs[1, 0])
    top_hr = hr.head(22)
    xx = np.arange(len(top_hr))
    axD.bar(xx - 0.27, top_hr["mcp"], width=0.26, color="#6baed6", label="100% MCP")
    axD.bar(xx, top_hr["kde95"], width=0.26, color="#fd8d3c", label="95% KDE")
    axD.bar(xx + 0.27, top_hr["kde50"], width=0.26, color="#74c476", label="50% KDE core")
    axD.set_xticks(xx)
    axD.set_xticklabels(top_hr["id"], rotation=90, fontsize=7.5)
    axD.set_ylabel("Home-range area (km²)", fontsize=9)
    axD.grid(True, axis="y", color="0.9", lw=0.5)
    axD.tick_params(labelsize=8)
    axD.legend(fontsize=8, loc="upper right")
    axD.text(
        0.98,
        0.62,
        f"All {len(hr)} elk medians\nMCP: {med_mcp:.1f} km²\n95% KDE: {med_kde95:.1f} km²\n50% core: {med_kde50:.1f} km²",
        transform=axD.transAxes,
        ha="right",
        va="top",
        fontsize=8,
        bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="0.7", alpha=0.9),
    )
    axD.set_title("D. Home-range size by individual (top 22 of 68 elk)", fontsize=11, fontweight="bold")

    # ---------------- Panel E: elevation selection ratios -----------------
    axE = fig.add_subplot(gs[1, 1])
    for s in SEASON_ORDER:
        w = sel_ratios[s]
        ok = np.isfinite(w) & (season_used_counts[s] > 0)
        axE.plot(
            bin_centers[ok],
            w[ok],
            marker="o",
            ms=4.2,
            lw=1.6,
            color=SEASON_COLORS[s],
            label=f"{s} (n={season_n[s]:,})",
        )
    axE.axhline(1.0, color="black", ls="--", lw=1.1, label="Expected (no selection)")
    axE.set_xlabel("Elevation band midpoint (m)", fontsize=9)
    axE.set_ylabel("Selection ratio (use / availability)", fontsize=9)
    axE.set_xticks(bin_centers)
    axE.set_xticklabels([f"{int(b):d}" for b in bin_centers], fontsize=8)
    axE.tick_params(axis="y", labelsize=8)
    axE.grid(True, color="0.9", lw=0.5)
    axE.legend(fontsize=7.8, loc="upper right")
    p_txt = "p < 1e-300" if np.isfinite(p_glob) and p_glob < 1e-300 else f"p = {p_glob:.2g}"
    axE.text(
        0.02,
        0.98,
        f"Season × elevation: χ² = {chi2_glob:,.0f}, {p_txt}\nCramér's V = {cramers_v:.3f} (availability = pooled annual fixes)",
        transform=axE.transAxes,
        ha="left",
        va="top",
        fontsize=7.6,
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="0.7", alpha=0.9),
    )
    axE.set_title("E. Elevation habitat selection by season", fontsize=11, fontweight="bold")

    # ---------------- Panel F: study-area use & seasonality ---------------
    axF = fig.add_subplot(gs[1, 2])
    frac_tab = area_tab.div(area_tab.sum(axis=1), axis=0)
    ypos = np.arange(len(frac_tab))
    left = np.zeros(len(frac_tab))
    for s in SEASON_ORDER:
        vals = frac_tab[s].to_numpy()
        axF.barh(
            ypos,
            vals,
            left=left,
            color=SEASON_COLORS[s],
            height=0.72,
            label=s,
        )
        left += vals
    axF.set_yticks(ypos)
    axF.set_yticklabels(frac_tab.index.tolist(), fontsize=8.5)
    axF.set_xlim(0, 1.32)
    axF.set_xlabel("Fraction of fixes by season", fontsize=9)
    axF.tick_params(axis="x", labelsize=8)
    axF.grid(True, axis="x", color="0.9", lw=0.5)
    for i, a in enumerate(frac_tab.index):
        cnt = int(area_counts[a])
        axF.text(
            1.015,
            i,
            f"{cnt:,} ({100.0 * cnt / n_fixes:.1f}%)",
            va="center",
            fontsize=7.6,
        )
    axF.legend(fontsize=7.8, loc="lower right", ncol=2)
    p_area_txt = "p < 1e-300" if np.isfinite(p_area) and p_area < 1e-300 else f"p = {p_area:.2g}"
    axF.text(
        0.015,
        0.02,
        f"Area × season: χ² = {chi2_area:,.0f}, {p_area_txt}, V = {v_area:.3f}",
        transform=axF.transAxes,
        ha="left",
        va="bottom",
        fontsize=7.4,
        bbox=dict(boxstyle="round,pad=0.28", fc="white", ec="0.7", alpha=0.9),
    )
    axF.set_title("F. Habitat use by study area & season", fontsize=11, fontweight="bold")

    # ---------------- Panel G: spatial clusters map -----------------------
    axG = fig.add_subplot(gs[2, 0])
    palette = plt.get_cmap("tab20")
    cluster_color = {c: palette(i % 20) for i, c in enumerate(cluster_ids)}
    point_colors = np.array(
        [cluster_color[c] if c >= 0 else (0.82, 0.82, 0.82, 1.0) for c in fix_labels]
    )
    axG.scatter(
        df["xk"],
        df["yk"],
        c=point_colors,
        s=0.35,
        alpha=0.38,
        linewidths=0,
        rasterized=True,
        zorder=2,
    )
    for row in cluster_rows:
        if row["n"] >= 100 and row["ring"] is not None:
            ring = row["ring"] / 1000.0
            axG.plot(
                ring[:, 0],
                ring[:, 1],
                color=cluster_color[row["id"]],
                lw=1.7,
                alpha=0.95,
                zorder=6,
            )
        if row["n"] >= 1500:
            axG.text(
                row["cx_km"],
                row["cy_km"],
                f"{row['name']} ({row['n'] / 1000:.1f}k)",
                fontsize=7,
                fontweight="bold",
                ha="center",
                va="center",
                bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="none", alpha=0.7),
                zorder=22,
            )
    for i, hrow in enumerate(herd_rows):
        if hrow["ring"] is not None:
            ring = hrow["ring"] / 1000.0
            axG.plot(ring[:, 0], ring[:, 1], color="black", ls="--", lw=1.5, alpha=0.8, zorder=8)
            axG.text(
                hrow["cx_km"],
                hrow["cy_km"] + 2.5,
                f"H{i + 1}: {hrow['n_elk']} elk",
                fontsize=7,
                fontweight="bold",
                ha="center",
                color="black",
                bbox=dict(boxstyle="round,pad=0.14", fc="white", ec="0.3", lw=0.5, alpha=0.75),
                zorder=23,
            )
    handles_G = [
        Line2D([0], [0], marker="o", color="w", markerfacecolor="0.82", markersize=6, label=f"Noise ({noise_pct:.1f}%)"),
        Line2D([0], [0], color="black", ls="--", lw=1.5, label="Herd clusters (elk centres)"),
    ]
    axG.legend(handles=handles_G, loc="lower left", fontsize=7.2, framealpha=0.85)
    style_map(axG)
    add_scalebar(axG, 20)
    axG.set_title(
        f"G. Spatial clusters of movements — DBSCAN (ε=1.5 km, minPts=25): {n_clusters} clusters",
        fontsize=10.5,
        fontweight="bold",
    )

    # ---------------- Panel H: cluster profiles ---------------------------
    axH = fig.add_subplot(gs[2, 1])
    top_c = cluster_df.head(10)
    yh = np.arange(len(top_c))[::-1]
    left = np.zeros(len(top_c))
    for s in SEASON_ORDER:
        vals = top_c[f"frac_{s}"].to_numpy()
        axH.barh(yh, vals, left=left, color=SEASON_COLORS[s], height=0.74, label=s)
        left += vals
    axH.set_yticks(yh)
    axH.set_yticklabels(
        [
            f"{r['name']} · {r['dom_area']} · {r['n_ind']} elk"
            for _, r in top_c.iterrows()
        ],
        fontsize=8,
    )
    axH.set_xlim(0, 1.28)
    axH.set_xlabel("Seasonal composition (fraction of cluster fixes)", fontsize=9)
    axH.tick_params(axis="x", labelsize=8)
    axH.grid(True, axis="x", color="0.9", lw=0.5)
    for yi, (_, r) in zip(yh, top_c.iterrows()):
        axH.text(1.015, yi, f"{int(r['n']):,}", va="center", fontsize=7.8)
    axH.legend(fontsize=7.8, loc="lower right", ncol=2)
    axH.set_title("H. Spatial cluster profiles (top 10 by fixes)", fontsize=11, fontweight="bold")

    # ---------------- Panel I: monthly elevational migration --------------
    axI = fig.add_subplot(gs[2, 2])
    months = np.arange(1, 13)
    for a in named_areas:
        g = elev_area_month[elev_area_month["area"] == a].sort_values("month")
        if len(g) == 0:
            continue
        axI.errorbar(
            g["month"],
            g["mean"],
            yerr=g["sem"],
            fmt="-o",
            ms=3.6,
            lw=1.4,
            capsize=2,
            color=area_color_map[a],
            label=f"{a} (n={int(area_counts[a]):,})",
        )
    axI.set_xticks(months)
    axI.set_xticklabels(month_abbr, fontsize=8)
    axI.set_xlabel("Month (2009)", fontsize=9)
    axI.set_ylabel("Mean GPS elevation ± SE (m)", fontsize=9)
    axI.tick_params(axis="y", labelsize=8)
    axI.grid(True, color="0.9", lw=0.5)
    axI.legend(fontsize=6.8, loc="upper left", ncol=2, framealpha=0.85)
    axI2 = axI.twinx()
    monthly_counts = df.groupby("month").size().reindex(months, fill_value=0)
    axI2.bar(months, monthly_counts, color="0.75", alpha=0.35, width=0.65, zorder=0)
    axI2.set_ylabel("Fixes per month (all elk)", color="0.45", fontsize=8)
    axI2.tick_params(axis="y", colors="0.45", labelsize=7)
    axI.set_zorder(axI2.get_zorder() + 1)
    axI.patch.set_visible(False)
    axI.set_title("I. Seasonal elevational migration (monthly mean elevation)", fontsize=11, fontweight="bold")

    # ---------------- Panel J: movement metrics ---------------------------
    subJ = GridSpecFromSubplotSpec(2, 1, subplot_spec=gs[3, 0], hspace=0.55)
    axJ1 = fig.add_subplot(subJ[0])
    log_step = np.log10(vm["step"].to_numpy())
    axJ1.hist(log_step, bins=60, color="#4c78a8", alpha=0.85, edgecolor="white", lw=0.3)
    axJ1.axvline(np.log10(max(med_step, 1.0)), color="#d62728", ls="--", lw=1.5)
    axJ1.text(
        0.98,
        0.95,
        f"median = {med_step:,.0f} m\n(n = {len(vm):,} steps)",
        transform=axJ1.transAxes,
        ha="right",
        va="top",
        fontsize=7.8,
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="0.7", alpha=0.9),
    )
    axJ1.set_xlabel("log₁₀ step length (m)", fontsize=8.5)
    axJ1.set_ylabel("Frequency", fontsize=8.5)
    axJ1.tick_params(labelsize=7.5)
    axJ1.grid(True, color="0.92", lw=0.5)
    axJ1.set_title("J. Movement steps and diel speed pattern", fontsize=11, fontweight="bold")

    axJ2 = fig.add_subplot(subJ[1])
    axJ2.plot(diel.index, diel["median"], color="#d95f02", lw=1.8, marker="o", ms=3.2, label="Median")
    axJ2.fill_between(
        diel.index,
        diel["q25"],
        diel["q75"],
        color="#d95f02",
        alpha=0.22,
        label="IQR",
    )
    axJ2.set_xlabel("Hour of day", fontsize=8.5)
    axJ2.set_ylabel("Speed (km/h)", fontsize=8.5)
    axJ2.set_xticks(range(0, 24, 3))
    axJ2.tick_params(labelsize=7.5)
    axJ2.grid(True, color="0.92", lw=0.5)
    axJ2.legend(fontsize=7.2, loc="upper right", ncol=2)
    axJ2.text(
        0.02,
        0.95,
        f"median speed {med_speed:.2f} km/h · median Δt {med_dt:.1f} h\nsteps filtered: 0 < Δt ≤ 24 h, speed ≤ 10 km/h",
        transform=axJ2.transAxes,
        ha="left",
        va="top",
        fontsize=7.2,
        bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="0.7", alpha=0.9),
    )

    # ---------------- Panel K: elevation use vs availability --------------
    axK = fig.add_subplot(gs[3, 1])
    axK.hist(
        ve["height"],
        bins=60,
        density=True,
        color="0.75",
        alpha=0.55,
        label=f"Available (all fixes, n={len(ve):,})",
    )
    for s in SEASON_ORDER:
        sub = ve.loc[ve["season"] == s, "height"]
        if len(sub) > 0:
            axK.hist(
                sub,
                bins=60,
                density=True,
                histtype="step",
                lw=1.6,
                color=SEASON_COLORS[s],
                label=f"{s} (n={len(sub):,})",
            )
    axK.axvline(overall_elev_med, color="black", ls=":", lw=1.2)
    axK.text(
        0.02,
        0.96,
        f"Valid elevation fixes: {len(ve):,} ({100.0 * len(ve) / n_fixes:.1f}%)\n"
        f"Range {overall_elev_min:.0f}–{overall_elev_max:.0f} m; median {overall_elev_med:.0f} m\n"
        f"Most-used band: {top_bin_label} ({100.0 * top_bin_share:.1f}% of fixes)",
        transform=axK.transAxes,
        ha="left",
        va="top",
        fontsize=7.5,
        bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="0.7", alpha=0.9),
    )
    axK.set_xlabel("Elevation (m)", fontsize=9)
    axK.set_ylabel("Probability density", fontsize=9)
    axK.tick_params(labelsize=8)
    axK.grid(True, color="0.92", lw=0.5)
    axK.legend(fontsize=7.0, loc="upper right", ncol=1, framealpha=0.85)
    axK.set_title("K. Elevation use vs availability by season", fontsize=11, fontweight="bold")

    # ---------------- Panel L: summary text -------------------------------
    axL = fig.add_subplot(gs[3, 2])
    axL.axis("off")

    p_glob_txt = "p < 1e-300" if np.isfinite(p_glob) and p_glob < 1e-300 else f"p = {p_glob:.2g}"
    blocks = [
        (
            "KEY FINDINGS",
            [
                f"Data: {n_fixes:,} GPS fixes from {n_elk} elk, {data_start:%d %b %Y}–{data_end:%d %b %Y}, "
                f"{df['area'].nunique()} study areas in SW Alberta.",
            ],
        ),
        (
            "HOME RANGES",
            [
                f"Median 100% MCP {med_mcp:.1f} km² (IQR {q1_mcp:.1f}–{q3_mcp:.1f}); median 95% KDE "
                f"{med_kde95:.1f} km²; median 50% core {med_kde50:.1f} km² (n={len(hr)} elk).",
                f"Largest range: {largest['id']} (MCP {largest['mcp']:,.0f} km², 95% KDE {largest['kde95']:,.0f} km²). "
                f"Population 95% KDE {area95_pool:,.0f} km², core {area50_pool:,.0f} km², MCP {mcp_pool:,.0f} km².",
            ],
        ),
        (
            "HABITAT SELECTION",
            [
                f"Valid elevations: {len(ve):,} fixes, {overall_elev_min:.0f}–{overall_elev_max:.0f} m "
                f"(median {overall_elev_med:.0f} m); {top_bin_label} band used most ({100.0 * top_bin_share:.1f}%).",
                f"Season × elevation χ² = {chi2_glob:,.0f}, {p_glob_txt}, V = {cramers_v:.3f}. "
                f"Winter median elevation {elev_med_by_season['Winter']:.0f} m vs summer "
                f"{elev_med_by_season['Summer']:.0f} m (upward seasonal shift).",
                f"Study areas: {top_area} holds {top_area_share:.1f}% of fixes; area × season "
                f"χ² = {chi2_area:,.0f}, V = {v_area:.3f} (seasonal redistribution among areas).",
            ],
        ),
        (
            "SPATIAL CLUSTERS",
            [
                f"DBSCAN on fixes (ε=1.5 km, minPts=25): {n_clusters} spatial clusters ({noise_pct:.1f}% noise). "
                f"Largest {top_cluster['name']} = {int(top_cluster['n']):,} fixes, {int(top_cluster['n_ind'])} elk, "
                f"{top_cluster['dom_area']} ({top_cluster['hull_km2']:,.0f} km² hull).",
                f"Elk home-range centres form {n_herd} herd/subpopulation clusters "
                f"({', '.join(str(s) for s in herd_sizes)} elk; {sum(1 for h in herd_labels if h < 0)} unclustered).",
            ],
        ),
        (
            "MOVEMENT & MIGRATION",
            [
                f"Median step {med_step:,.0f} m (median Δt {med_dt:.1f} h, median speed {med_speed:.2f} km/h); "
                f"total tracked distance {total_distance_km:,.0f} km; diel speed peak ≈ {peak_hour:02d}:00.",
                f"Monthly mean elevation {monthly_elev.min():.0f} m ({month_abbr[m_min - 1]}) to "
                f"{monthly_elev.max():.0f} m ({month_abbr[m_max - 1]}), a {monthly_elev.max() - monthly_elev.min():.0f} m "
                f"elevational migration signal (winter low, summer high).",
            ],
        ),
    ]

    axL.text(
        0.0,
        1.0,
        "L. SUMMARY OF FINDINGS",
        transform=axL.transAxes,
        fontsize=11.5,
        fontweight="bold",
        va="top",
    )
    y_cursor = 0.955
    for heading, lines in blocks:
        axL.text(
            0.0,
            y_cursor,
            heading,
            transform=axL.transAxes,
            fontsize=9.0,
            fontweight="bold",
            color="#1f4e79",
            va="top",
        )
        y_cursor -= 0.036
        for line in lines:
            wrapped = textwrap.wrap(line, width=82)
            for j, segment in enumerate(wrapped):
                prefix = "• " if j == 0 else "   "
                axL.text(
                    0.0,
                    y_cursor,
                    prefix + segment,
                    transform=axL.transAxes,
                    fontsize=7.5,
                    va="top",
                )
                y_cursor -= 0.029
            y_cursor -= 0.006
        y_cursor -= 0.008

    # ---- Save figure ------------------------------------------------------
    out_path.parent.mkdir(parents=True, exist_ok=True)
    log(f"Saving figure to {out_path.resolve()}")
    fig.savefig(out_path, dpi=130, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # ---- Console summary --------------------------------------------------
    print("\n" + "=" * 78)
    print("ELK MOVEMENT ANALYSIS - SUMMARY")
    print("=" * 78)
    for heading, lines in blocks:
        print(f"\n{heading}")
        for line in lines:
            print("  - " + line)
    print(f"\nFigure saved: {out_path.resolve()}")
    print(f"Total runtime: {time.time() - t_start:.1f} s")
    return out_path


if __name__ == "__main__":
    main()

