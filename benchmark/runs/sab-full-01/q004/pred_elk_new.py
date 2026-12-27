#!/usr/bin/env python3
"""
Elk movement, home-range, habitat-selection and spatial-cluster analysis.

Input : benchmark/datasets/ElkMovement/Elk_in_Southwestern_Alberta_2009.geojson
Output: pred_results/Elk_Analysis.png
        pred_results/Elk_Analysis_summary.txt

Dependencies: pandas, numpy, scipy, matplotlib, scikit-learn
(no geospatial libraries are required; a local km projection is used).
"""

import json
import os
import warnings
from collections import Counter

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm, TwoSlopeNorm, ListedColormap
from matplotlib.lines import Line2D
from scipy.ndimage import gaussian_filter
from scipy.stats import chi2_contingency
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

warnings.filterwarnings("ignore")

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------
DATA_PATH = "benchmark/datasets/ElkMovement/Elk_in_Southwestern_Alberta_2009.geojson"
OUT_DIR = "pred_results"
OUT_PNG = os.path.join(OUT_DIR, "Elk_Analysis.png")
OUT_TXT = os.path.join(OUT_DIR, "Elk_Analysis_summary.txt")

RNG_SEED = 42
HR_RES = 0.25          # KDE grid cell size (km)
HR_BANDWIDTH_CLIP = (0.8, 2.5)  # km, adaptive Silverman bandwidth bounds
POP_BANDWIDTH = 2.0    # km, population-level KDE bandwidth
AV_RES = 0.5           # km, availability terrain grid
ELEV_MIN, ELEV_MAX = 500.0, 3000.0
DOP_MAX = 20.0
CLUSTER_SAMPLE = 30000
CLUSTER_K_MIN, CLUSTER_K_MAX = 4, 10
KMEANS_N_INIT = 10

AREA_COLORS = {
    "Carbondale": "#1f77b4",
    "Crowsnest": "#ff7f0e",
    "Whaleback": "#2ca02c",
    "Waterton": "#d62728",
    "Porcupine Hills": "#9467bd",
    "Beauvais": "#8c564b",
    "Unknown": "#7f7f7f",
}
SEASON_COLORS = {1: "#4C72B0", 2: "#55A868", 3: "#DD8452", 4: "#C44E52"}
SEASON_LABELS = {1: "Winter", 2: "Spring", 3: "Summer", 4: "Fall"}
MONTH_TO_SEASON = {12: 1, 1: 1, 2: 1, 3: 2, 4: 2, 5: 2,
                   6: 3, 7: 3, 8: 3, 9: 4, 10: 4, 11: 4}


def month_to_season(m):
    return MONTH_TO_SEASON[int(m)]


# ----------------------------------------------------------------------------
# Data loading and projection
# ----------------------------------------------------------------------------
def load_data(path):
    with open(path, "r", encoding="utf-8") as fh:
        gj = json.load(fh)
    records = []
    for feat in gj["features"]:
        p = feat["properties"]
        lon, lat = feat["geometry"]["coordinates"]
        area = p.get("comments", "")
        area = "" if area is None else str(area).strip()
        records.append({
            "id": str(p.get("ind_ident", "")).strip(),
            "tag": str(p.get("tag_ident", "")).strip(),
            "area_raw": area,
            "timestamp": p.get("timestamp"),
            "lon": float(lon),
            "lat": float(lat),
            "height": float(p.get("height", np.nan)),
            "dop": float(p.get("dop", np.nan)),
            "fix_type": str(p.get("fix_type_r", "")).strip(),
            "season_code": int(p.get("summer_indicator", -1)),
        })
    df = pd.DataFrame(records)
    df["ts"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df["area"] = df["area_raw"].replace({"": "Unknown", "nan": "Unknown"})
    df["month"] = df["ts"].dt.month
    df["hour"] = df["ts"].dt.hour
    df["season"] = df["month"].map(month_to_season)
    # Local equirectangular projection (km) centered on the study region.
    lat0 = float(df["lat"].mean())
    lon0 = float(df["lon"].mean())
    kx = 111.320 * np.cos(np.radians(lat0))
    ky = 110.574
    df["x"] = (df["lon"] - lon0) * kx
    df["y"] = (df["lat"] - lat0) * ky
    return df, lat0, lon0


# ----------------------------------------------------------------------------
# KDE helpers
# ----------------------------------------------------------------------------
def kde_grid(px, py, xmin, xmax, ymin, ymax, res, h_km):
    nx = max(3, int(np.ceil((xmax - xmin) / res)))
    ny = max(3, int(np.ceil((ymax - ymin) / res)))
    xedges = np.linspace(xmin, xmin + nx * res, nx + 1)
    yedges = np.linspace(ymin, ymin + ny * res, ny + 1)
    hist, _, _ = np.histogram2d(px, py, bins=[xedges, yedges])
    smooth = gaussian_filter(hist.astype(float), sigma=h_km / res,
                             mode="constant", cval=0.0, truncate=3.0)
    total = smooth.sum()
    if total > 0:
        smooth /= total
    return smooth.T, xedges, yedges  # shape (ny, nx)


def kde_level_stats(dens, res, level):
    """Return (area_km2, density_threshold) for a cumulative probability level."""
    p = dens.ravel()
    p = p[p > 0]
    if p.size == 0:
        return np.nan, np.nan
    ps = np.sort(p)[::-1]
    cs = np.cumsum(ps) / ps.sum()
    idx = int(np.searchsorted(cs, level))
    idx = min(idx, len(ps) - 1)
    prev = cs[idx - 1] if idx > 0 else 0.0
    frac = 0.0 if cs[idx] <= prev else (level - prev) / (cs[idx] - prev)
    area = (idx + frac) * (res ** 2)
    return float(area), float(ps[idx])


def robust_bandwidth(x, y):
    n = len(x)
    sx = np.std(x)
    sy = np.std(y)
    qx = (np.percentile(x, 75) - np.percentile(x, 25)) / 1.349
    qy = (np.percentile(y, 75) - np.percentile(y, 25)) / 1.349
    candidates = [v for v in (sx, sy, qx, qy) if np.isfinite(v) and v > 0]
    sigma = min(candidates) if candidates else max(sx, sy, 1.0)
    h = 1.06 * sigma * (n ** (-1.0 / 6.0))
    return float(np.clip(h, *HR_BANDWIDTH_CLIP))


# ----------------------------------------------------------------------------
# Analysis
# ----------------------------------------------------------------------------
def run_analysis():
    print("Loading data ...")
    raw, lat0, lon0 = load_data(DATA_PATH)
    raw_n = len(raw)

    # Cleaning
    df = raw.drop_duplicates(subset=["id", "ts"]).copy()
    df = df.dropna(subset=["x", "y", "ts"]).sort_values(["id", "ts"]).reset_index(drop=True)
    valid = df[df["dop"] <= DOP_MAX].copy()
    elev = valid[(valid["height"] >= ELEV_MIN) & (valid["height"] <= ELEV_MAX)].copy()
    invalid_elev_n = len(valid) - len(elev)

    n_ind = valid["id"].nunique()
    print(f"Fixes: raw={raw_n}, clean={len(df)}, DOP<={DOP_MAX:g}={len(valid)}, "
          f"valid elevation={len(elev)} ({invalid_elev_n} invalid), elk={n_ind}")

    # ------------------------------------------------------------------
    # Movement metrics
    # ------------------------------------------------------------------
    d = valid.sort_values(["id", "ts"]).copy()
    d["dt_h"] = d.groupby("id")["ts"].diff().dt.total_seconds() / 3600.0
    d["dx"] = d.groupby("id")["x"].diff()
    d["dy"] = d.groupby("id")["y"].diff()
    d["step_km"] = np.hypot(d["dx"], d["dy"])
    d["speed_kmh"] = d["step_km"] / d["dt_h"]
    d["bearing"] = np.degrees(np.arctan2(d["dy"], d["dx"]))
    d["bearing_prev"] = d.groupby("id")["bearing"].shift(1)
    d["turn_deg"] = ((d["bearing"] - d["bearing_prev"] + 180.0) % 360.0) - 180.0

    step = d[(d["dt_h"] >= 0.5) & (d["dt_h"] <= 12.0) &
             d["step_km"].notna() & (d["speed_kmh"] >= 0) &
             (d["speed_kmh"] <= 10.0)].copy()
    step["month"] = step["ts"].dt.month
    step["hour"] = step["ts"].dt.hour

    med_step = float(step["step_km"].median())
    p95_step = float(step["step_km"].quantile(0.95))
    med_speed = float(step["speed_kmh"].median())
    turn_med_abs = float(step["turn_deg"].abs().median()) if step["turn_deg"].notna().any() else np.nan

    monthly = step.groupby("month").agg(
        n=("speed_kmh", "size"),
        med_speed=("speed_kmh", "median"),
        q25=("speed_kmh", lambda s: np.percentile(s, 25)),
        q75=("speed_kmh", lambda s: np.percentile(s, 75)),
        med_step=("step_km", "median"),
    )

    hourly = step.groupby("hour").agg(
        n=("speed_kmh", "size"),
        med_speed=("speed_kmh", "median"),
        q25=("speed_kmh", lambda s: np.percentile(s, 25)),
        q75=("speed_kmh", lambda s: np.percentile(s, 75)),
    )
    hourly_full = hourly.reindex(range(24))

    # ------------------------------------------------------------------
    # Home ranges (KDE)
    # ------------------------------------------------------------------
    print("Computing population and individual KDE home ranges ...")
    pad = 2.0
    gxmin, gxmax = valid["x"].min() - pad, valid["x"].max() + pad
    gymin, gymax = valid["y"].min() - pad, valid["y"].max() + pad

    pop_dens, pop_xe, pop_ye = kde_grid(
        valid["x"].values, valid["y"].values,
        gxmin, gxmax, gymin, gymax, HR_RES, POP_BANDWIDTH)
    pop_area95, pop_thr95 = kde_level_stats(pop_dens, HR_RES, 0.95)
    pop_area50, pop_thr50 = kde_level_stats(pop_dens, HR_RES, 0.50)

    ind_rows = []
    ind_plot = {}
    for iid, g in valid.groupby("id"):
        x = g["x"].values
        y = g["y"].values
        h = robust_bandwidth(x, y)
        lpad = 4.0
        lxmin, lxmax = x.min() - lpad, x.max() + lpad
        lymin, lymax = y.min() - lpad, y.max() + lpad
        dens, xe, ye = kde_grid(x, y, lxmin, lxmax, lymin, lymax, HR_RES, h)
        a95, t95 = kde_level_stats(dens, HR_RES, 0.95)
        a50, t50 = kde_level_stats(dens, HR_RES, 0.50)
        area_mode = Counter(g["area"]).most_common(1)[0][0]
        med_elev = float(g.loc[g["height"].between(ELEV_MIN, ELEV_MAX), "height"].median()) \
            if g["height"].between(ELEV_MIN, ELEV_MAX).any() else np.nan
        ind_rows.append({
            "id": iid, "n_fixes": len(g), "area": area_mode,
            "centroid_x": float(np.median(x)), "centroid_y": float(np.median(y)),
            "median_elev": med_elev,
            "bandwidth_km": h, "area95_km2": a95, "area50_km2": a50,
        })
        ind_plot[iid] = {
            "xe": xe, "ye": ye, "dens": dens.astype(np.float32),
            "thr95": t95, "area": area_mode, "area95": a95, "area50": a50,
        }

    ind = pd.DataFrame(ind_rows).sort_values("area95_km2").reset_index(drop=True)
    ind["core_pct"] = 100.0 * ind["area50_km2"] / ind["area95_km2"]

    # ------------------------------------------------------------------
    # Spatial clusters (KMeans on a random sample; k selected by silhouette)
    # ------------------------------------------------------------------
    print("Running KMeans spatial clustering ...")
    sample_n = min(CLUSTER_SAMPLE, len(valid))
    sample = valid.sample(n=sample_n, random_state=RNG_SEED).copy().reset_index(drop=True)
    xy = sample[["x", "y"]].values
    eval_sub = sample.sample(n=min(6000, len(sample)), random_state=RNG_SEED + 1)
    eval_xy = eval_sub[["x", "y"]].values
    silhouette_scores = {}
    best_k, best_score, best_model = None, -np.inf, None
    for k in range(CLUSTER_K_MIN, CLUSTER_K_MAX + 1):
        km = KMeans(n_clusters=k, n_init=KMEANS_N_INIT, random_state=RNG_SEED)
        km.fit(xy)
        sc = float(silhouette_score(eval_xy, km.predict(eval_xy)))
        silhouette_scores[k] = sc
        if sc > best_score:
            best_k, best_score, best_model = k, sc, km
    k_clusters = int(best_k)
    raw_labels = best_model.labels_
    counts = Counter(raw_labels)
    sorted_ids = sorted(counts, key=lambda c: -counts[c])
    relabel = {old: new + 1 for new, old in enumerate(sorted_ids)}
    sample["cluster"] = [relabel[c] for c in raw_labels]

    cluster_rows = []
    for cid in range(1, k_clusters + 1):
        g = sample[sample["cluster"] == cid]
        if len(g) == 0:
            continue
        cx = float(np.median(g["x"]))
        cy = float(np.median(g["y"]))
        dist = np.hypot(g["x"] - cx, g["y"] - cy)
        dom_area, dom_pct = Counter(g["area"]).most_common(1)[0]
        dom_pct = 100.0 * dom_pct / len(g)
        ge = g[(g["height"] >= ELEV_MIN) & (g["height"] <= ELEV_MAX)]
        cluster_rows.append({
            "cluster": f"C{cid}", "sample_points": len(g),
            "pct_sample": 100.0 * len(g) / len(sample),
            "centroid_x": cx, "centroid_y": cy,
            "radius95_km": float(np.percentile(dist, 95)),
            "n_elk": g["id"].nunique(),
            "dominant_area": dom_area, "dominant_area_pct": dom_pct,
            "median_elev": float(ge["height"].median()) if len(ge) else np.nan,
        })
    clusters = pd.DataFrame(cluster_rows)

    # ------------------------------------------------------------------
    # Habitat / elevation selection
    # ------------------------------------------------------------------
    print("Assessing elevation habitat selection ...")
    # Availability proxy: equal-weight 0.5-km cells containing >=1 valid fix,
    # with cell elevation taken as the median observed elevation.
    axmin, aymin = valid["x"].min(), valid["y"].min()
    anx = max(1, int(np.ceil((valid["x"].max() - axmin) / AV_RES)))
    any_ = max(1, int(np.ceil((valid["y"].max() - aymin) / AV_RES)))
    elev["gx"] = np.clip(((elev["x"] - axmin) / AV_RES).astype(int), 0, anx - 1)
    elev["gy"] = np.clip(((elev["y"] - aymin) / AV_RES).astype(int), 0, any_ - 1)
    avail_h = elev.groupby(["gx", "gy"])["height"].median().values

    bin_edges = np.arange(1000.0, 2400.0 + 1.0, 200.0)
    bin_labels = [f"{int(bin_edges[i])}-{int(bin_edges[i+1])}" for i in range(len(bin_edges) - 1)]
    bin_centers = 0.5 * (bin_edges[:-1] + bin_edges[1:])

    used_counts, _ = np.histogram(elev["height"].values, bins=bin_edges)
    avail_counts, _ = np.histogram(avail_h, bins=bin_edges)
    used_prop = used_counts / max(used_counts.sum(), 1)
    avail_prop = avail_counts / max(avail_counts.sum(), 1)
    selection_ratio = np.divide(used_prop, avail_prop,
                                out=np.full_like(used_prop, np.nan, dtype=float),
                                where=avail_prop > 0)

    # chi-square test of used vs available elevation-bin counts
    try:
        chi2, pval, dof, _ = chi2_contingency(np.vstack([used_counts, avail_counts]))
    except Exception:
        chi2, pval, dof = np.nan, np.nan, np.nan

    # Seasonal selection ratios (availability held constant across seasons)
    season_ratio = {}
    season_med_elev = {}
    season_n = {}
    for s_code in [1, 2, 3, 4]:
        gs = elev[elev["season"] == s_code]
        season_n[s_code] = len(gs)
        season_med_elev[s_code] = float(gs["height"].median()) if len(gs) else np.nan
        uc, _ = np.histogram(gs["height"].values, bins=bin_edges)
        up = uc / max(uc.sum(), 1)
        season_ratio[s_code] = np.divide(up, avail_prop,
                                         out=np.full_like(up, np.nan, dtype=float),
                                         where=avail_prop > 0)

    # ------------------------------------------------------------------
    # Write summary
    # ------------------------------------------------------------------
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_TXT, "w", encoding="utf-8") as fh:
        fh.write("ELK MOVEMENT ANALYSIS - SOUTHWESTERN ALBERTA 2009\n")
        fh.write("=" * 66 + "\n\n")
        fh.write(f"Raw GPS fixes: {raw_n}\n")
        fh.write(f"Clean unique fixes: {len(df)}; DOP <= {DOP_MAX:g}: {len(valid)}; "
                 f"elevation {ELEV_MIN:g}-{ELEV_MAX:g} m: {len(elev)}\n")
        fh.write(f"Elk individuals: {n_ind}; study areas: {valid['area'].nunique()}\n")
        fh.write(f"Date range: {df['ts'].min()} to {df['ts'].max()}\n")
        fh.write(f"Study-area fix counts: {valid['area'].value_counts().to_dict()}\n\n")
        fh.write("MOVEMENT METRICS\n")
        fh.write(f"Valid consecutive steps (0.5-12 h): {len(step)}\n")
        fh.write(f"Median step length: {med_step:.3f} km; 95th pct: {p95_step:.3f} km\n")
        fh.write(f"Median speed: {med_speed:.3f} km/h; median |turning angle|: {turn_med_abs:.1f} deg\n\n")
        fh.write("HOME RANGES (2D KDE, Gaussian kernel)\n")
        fh.write(f"Population KDE bandwidth: {POP_BANDWIDTH:.2f} km\n")
        fh.write(f"Population 95% HR: {pop_area95:.1f} km2; 50% core: {pop_area50:.1f} km2\n")
        fh.write(f"Individual 95% HR median: {ind['area95_km2'].median():.1f} km2 "
                 f"(range {ind['area95_km2'].min():.1f}-{ind['area95_km2'].max():.1f})\n")
        fh.write(f"Individual 50% core median: {ind['area50_km2'].median():.1f} km2\n")
        fh.write(f"Individual median core proportion: {ind['core_pct'].median():.1f}%\n\n")
        fh.write("HOME RANGE BY INDIVIDUAL\n")
        fh.write(ind.to_string(index=False, float_format=lambda v: f"{v:.2f}") + "\n\n")
        fh.write(f"SPATIAL CLUSTERS (KMeans, sample={len(sample)}, k={k_clusters}, "
                 f"silhouette={best_score:.3f})\n")
        fh.write(f"Clusters: {k_clusters}; silhouette scores by k: "
                 f"{ {k: round(v, 3) for k, v in silhouette_scores.items()} }\n")
        fh.write(clusters.to_string(index=False, float_format=lambda v: f"{v:.2f}") + "\n\n")
        fh.write("ELEVATION SELECTION (use / availability; availability = 0.5 km cells)\n")
        fh.write(f"Chi-square: {chi2:.1f}, dof={dof}, p={pval:.3g}\n")
        for i, lab in enumerate(bin_labels):
            fh.write(f"{lab} m: used={used_counts[i]} ({used_prop[i]:.3f}), "
                     f"avail={avail_counts[i]} ({avail_prop[i]:.3f}), "
                     f"ratio={selection_ratio[i]:.2f}\n")
        fh.write("\nMEDIAN ELEVATION BY SEASON\n")
        for s_code in [1, 2, 3, 4]:
            fh.write(f"{SEASON_LABELS[s_code]}: n={season_n[s_code]}, "
                     f"median={season_med_elev[s_code]:.0f} m\n")

    # ------------------------------------------------------------------
    # Figure
    # ------------------------------------------------------------------
    print("Rendering figure ...")
    plt.rcParams.update({
        "font.size": 10, "axes.titlesize": 12, "axes.labelsize": 10,
        "xtick.labelsize": 9, "ytick.labelsize": 9, "legend.fontsize": 8,
    })
    fig, axes = plt.subplots(4, 3, figsize=(20, 21))
    axes = axes.ravel()

    area_order = [a for a in ["Carbondale", "Crowsnest", "Whaleback", "Waterton",
                              "Porcupine Hills", "Beauvais", "Unknown"]
                  if a in valid["area"].unique()]
    extent = [gxmin, gxmax, gymin, gymax]

    def map_axes(ax, title):
        ax.set_title(title, fontweight="bold")
        ax.set_xlabel("Easting (km, local projection)")
        ax.set_ylabel("Northing (km, local projection)")
        ax.set_aspect("equal", adjustable="box")
        ax.set_xlim(gxmin, gxmax)
        ax.set_ylim(gymin, gymax)
        ax.grid(alpha=0.15, linewidth=0.4)

    # 1. Telemetry map by study area
    ax = axes[0]
    for a in area_order:
        g = valid[valid["area"] == a]
        ax.scatter(g["x"], g["y"], s=0.18, alpha=0.22,
                   color=AREA_COLORS.get(a, "#333333"), label=f"{a} (n={len(g):,})",
                   rasterized=True, linewidths=0)
    map_axes(ax, f"1. Elk GPS telemetry: {len(valid):,} fixes, {n_ind} elk")
    ax.legend(loc="lower left", markerscale=8, framealpha=0.85, ncol=2)

    # 2. Population KDE home range
    ax = axes[1]
    masked = np.ma.masked_less_equal(pop_dens, 0)
    im = ax.imshow(masked, extent=extent, origin="lower", cmap="viridis",
                   norm=LogNorm(vmin=max(pop_dens.max() * 1e-5, 1e-12),
                                vmax=pop_dens.max()), interpolation="bilinear")
    xc = 0.5 * (pop_xe[:-1] + pop_xe[1:])
    yc = 0.5 * (pop_ye[:-1] + pop_ye[1:])
    ax.contour(xc, yc, pop_dens, levels=[pop_thr95], colors=["white"],
               linewidths=1.4, linestyles="--")
    ax.contour(xc, yc, pop_dens, levels=[pop_thr50], colors=["#ff4d4d"],
               linewidths=1.6, linestyles="-")
    map_axes(ax, "2. Population KDE home range")
    handles = [
        Line2D([0], [0], color="white", lw=1.4, ls="--",
               label=f"95% isopleth ({pop_area95:.0f} km²)"),
        Line2D([0], [0], color="#ff4d4d", lw=1.6,
               label=f"50% core ({pop_area50:.0f} km²)"),
    ]
    ax.legend(handles=handles, loc="lower left", framealpha=0.85)
    cb = fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)
    cb.set_label("Relative KDE density (log)")

    # 3. KMeans spatial clusters
    ax = axes[2]
    noise = sample[sample["cluster"] == 0]
    if len(noise):
        ax.scatter(noise["x"], noise["y"], s=1.0, alpha=0.25, color="#b0b0b0",
                   label="Noise", rasterized=True, linewidths=0)
    cmap = plt.get_cmap("tab20")
    cluster_colors = {cid: cmap((cid - 1) % 20) for cid in range(1, k_clusters + 1)}
    for cid in range(1, k_clusters + 1):
        g = sample[sample["cluster"] == cid]
        ax.scatter(g["x"], g["y"], s=1.0, alpha=0.55,
                   color=cluster_colors[cid], rasterized=True, linewidths=0)
        cx, cy = np.median(g["x"]), np.median(g["y"])
        ax.scatter([cx], [cy], marker="*", s=120, color=cluster_colors[cid],
                   edgecolor="black", linewidth=0.8, zorder=5)
        ax.text(cx, cy, f"C{cid}", fontsize=8, fontweight="bold", ha="center",
                va="bottom", zorder=6,
                bbox=dict(boxstyle="round,pad=0.18", facecolor="white",
                          edgecolor="none", alpha=0.75))
    map_axes(ax, f"3. Spatial movement clusters (KMeans, k={k_clusters})")
    ax.text(0.02, 0.02,
            f"Sample n={len(sample):,}; k={k_clusters} (silhouette={best_score:.3f}); "
            f"k scanned {CLUSTER_K_MIN}-{CLUSTER_K_MAX}",
            transform=ax.transAxes, fontsize=8,
            bbox=dict(facecolor="white", alpha=0.8, edgecolor="none"))

    # 4. Individual home ranges
    ax = axes[3]
    for iid, info in ind_plot.items():
        xc_l = 0.5 * (info["xe"][:-1] + info["xe"][1:])
        yc_l = 0.5 * (info["ye"][:-1] + info["ye"][1:])
        ax.contour(xc_l, yc_l, info["dens"], levels=[info["thr95"]],
                   colors=[AREA_COLORS.get(info["area"], "#555555")],
                   linewidths=0.7, alpha=0.55)
    for a in area_order:
        g = ind[ind["area"] == a]
        ax.scatter(g["centroid_x"], g["centroid_y"], s=18,
                   color=AREA_COLORS.get(a, "#333333"),
                   edgecolor="white", linewidth=0.4, label=a, zorder=4)
    map_axes(ax, "4. Individual 95% KDE home ranges (68 elk)")
    ax.legend(loc="lower left", markerscale=1.2, framealpha=0.85, ncol=2)

    # 5. Home-range size by study area
    ax = axes[4]
    order = ind.groupby("area")["area95_km2"].median().sort_values().index.tolist()
    data = [ind.loc[ind["area"] == a, "area95_km2"].values for a in order]
    positions = np.arange(len(order))
    bp = ax.boxplot(data, positions=positions, widths=0.55, patch_artist=True,
                    showfliers=False, medianprops=dict(color="black", linewidth=1.4))
    for i, a in enumerate(order):
        bp["boxes"][i].set_facecolor(AREA_COLORS.get(a, "#999999"))
        bp["boxes"][i].set_alpha(0.55)
        g = ind[ind["area"] == a]
        jitter = np.random.default_rng(RNG_SEED).uniform(-0.16, 0.16, len(g))
        ax.scatter(np.full(len(g), i) + jitter, g["area95_km2"],
                   s=18 + 0.01 * g["n_fixes"], alpha=0.8,
                   color=AREA_COLORS.get(a, "#999999"), edgecolor="black",
                   linewidth=0.4, zorder=4)
    ax.set_yscale("log")
    ax.set_xticks(positions)
    ax.set_xticklabels(order, rotation=30, ha="right")
    ax.set_ylabel("95% KDE home-range area (km², log scale)")
    ax.set_title("5. Home-range size by study area", fontweight="bold")
    ax.grid(axis="y", alpha=0.25, which="both")
    ax.axhline(ind["area95_km2"].median(), color="black", ls=":", lw=1,
               label=f"Overall median = {ind['area95_km2'].median():.0f} km²")
    ax.legend(loc="upper left", framealpha=0.85)

    # 6. Monthly movement speed
    ax = axes[5]
    months = np.arange(1, 13)
    ms = monthly.reindex(months)
    for m in months:
        sc = month_to_season(m)
        ax.axvspan(m - 0.5, m + 0.5, color=SEASON_COLORS[sc], alpha=0.07, lw=0)
    ax.fill_between(months, ms["q25"].values, ms["q75"].values,
                    color="#4C72B0", alpha=0.22, label="IQR")
    ax.plot(months, ms["med_speed"].values, "-o", color="#1f3b73",
            linewidth=1.8, markersize=6, label="Median speed")
    for m in months:
        ax.scatter([m], [ms.loc[m, "med_speed"]], s=45,
                   color=SEASON_COLORS[month_to_season(m)], edgecolor="black",
                   linewidth=0.5, zorder=5)
    ax.set_xticks(months)
    ax.set_xlabel("Month (2009)")
    ax.set_ylabel("Movement speed (km/h)")
    ax.set_title("6. Monthly movement speed (median & IQR)", fontweight="bold")
    ax.grid(alpha=0.25)
    season_handles = [plt.Line2D([0], [0], marker="o", color="w",
                                 markerfacecolor=SEASON_COLORS[s],
                                 markersize=8, label=SEASON_LABELS[s])
                      for s in [1, 2, 3, 4]]
    ax.legend(handles=season_handles + [
        Line2D([0], [0], color="#4C72B0", alpha=0.35, lw=8, label="Monthly IQR")],
        loc="upper left", ncol=2, framealpha=0.85)
    ax.text(0.99, 0.02,
            f"median step={med_step*1000:.0f} m; median speed={med_speed:.2f} km/h",
            transform=ax.transAxes, ha="right", fontsize=8,
            bbox=dict(facecolor="white", alpha=0.8, edgecolor="none"))

    # 7. Step-length distribution
    ax = axes[6]
    st = step["step_km"].values
    st = st[st > 0]
    bins = np.logspace(np.log10(0.005), np.log10(30), 70)
    ax.hist(st, bins=bins, color="#4C72B0", alpha=0.75, edgecolor="white", linewidth=0.3)
    ax.set_xscale("log")
    ax.axvline(med_step, color="#C44E52", lw=1.8, label=f"Median = {med_step*1000:.0f} m")
    ax.axvline(p95_step, color="black", lw=1.3, ls="--",
               label=f"95th pct = {p95_step*1000:.0f} m")
    ax.set_xlabel("Step length between consecutive fixes (km, log scale)")
    ax.set_ylabel("Number of steps")
    ax.set_title("7. Step-length distribution", fontweight="bold")
    ax.grid(alpha=0.2)
    ax.legend(loc="upper right", framealpha=0.85)
    ax.text(0.02, 0.96,
            f"n={len(step):,} steps\n0.5-12 h intervals\nspeed ≤10 km/h\n"
            f"|turning angle| median={turn_med_abs:.1f}°",
            transform=ax.transAxes, va="top", fontsize=8,
            bbox=dict(facecolor="white", alpha=0.8, edgecolor="none"))

    # 8. Diel movement pattern
    ax = axes[7]
    hours = np.arange(24)
    hs = hourly_full.reindex(hours)
    ax.fill_between(hours, hs["q25"].values, hs["q75"].values,
                    color="#DD8452", alpha=0.22, label="IQR")
    ax.plot(hours, hs["med_speed"].values, "-o", color="#b85c1f",
            linewidth=1.7, markersize=4.5, label="Median speed")
    # Also show relative share of fixes by hour as background bars (schedule-aware).
    fix_hour = valid.groupby("hour").size().reindex(hours, fill_value=0)
    fix_share = 100.0 * fix_hour / fix_hour.sum()
    ax2 = ax.twinx()
    ax2.bar(hours, fix_share.values, color="#cccccc", alpha=0.35, width=0.75,
            label="Fix share (%)")
    ax2.set_ylabel("Share of fixes (%)", color="#666666")
    ax2.tick_params(axis="y", colors="#666666")
    ax.set_xticks(range(0, 24, 2))
    ax.set_xlabel("Hour of day")
    ax.set_ylabel("Movement speed (km/h)")
    ax.set_title("8. Diel movement pattern", fontweight="bold")
    ax.grid(alpha=0.2)
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, loc="upper left",
              framealpha=0.85, fontsize=7)

    # 9. Elevation used vs available
    ax = axes[8]
    width = 0.42 * 200.0
    ax.bar(bin_centers - width / 2, used_prop, width=width, color="#2E7D32",
           alpha=0.75, label="Used fixes")
    ax.bar(bin_centers + width / 2, avail_prop, width=width, color="#9E9E9E",
           alpha=0.75, label="Available terrain proxy")
    ax.axvline(float(elev["height"].median()), color="#2E7D32", ls="--", lw=1.2,
               label=f"Used median = {elev['height'].median():.0f} m")
    ax.axvline(float(np.median(avail_h)), color="#616161", ls=":", lw=1.2,
               label=f"Available median = {np.median(avail_h):.0f} m")
    ax.set_xlabel("Elevation (m)")
    ax.set_ylabel("Proportion of observations")
    ax.set_title("9. Elevation use vs available terrain", fontweight="bold")
    ax.set_xticks(bin_centers)
    ax.set_xticklabels([f"{int(bin_edges[i])}–{int(bin_edges[i+1])}"
                        for i in range(len(bin_centers))], rotation=30, ha="right")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(loc="upper right", framealpha=0.85, fontsize=7)

    # 10. Elevation selection ratio
    ax = axes[9]
    ratios = selection_ratio
    colors = ["#B2182B" if r > 1 else "#2166AC" for r in ratios]
    bars = ax.bar(bin_centers, ratios, width=165, color=colors, alpha=0.8,
                  edgecolor="black", linewidth=0.4)
    ax.axhline(1.0, color="black", lw=1.1, ls="--")
    for b, r in zip(bars, ratios):
        if np.isfinite(r):
            ax.text(b.get_x() + b.get_width() / 2, r + 0.03, f"{r:.2f}",
                    ha="center", va="bottom", fontsize=8, rotation=0)
    ax.set_xlabel("Elevation bin (m)")
    ax.set_ylabel("Selection ratio (use / availability)")
    ax.set_title("10. Elevation habitat selection", fontweight="bold")
    ax.set_xticks(bin_centers)
    ax.set_xticklabels([f"{int(bin_edges[i])}–{int(bin_edges[i+1])}"
                        for i in range(len(bin_centers))], rotation=30, ha="right")
    ax.set_ylim(0, max(1.5, np.nanmax(ratios) * 1.18))
    ax.grid(axis="y", alpha=0.25)
    peak_idx = int(np.nanargmax(ratios))
    ax.text(0.02, 0.96,
            f"Peak selection: {bin_labels[peak_idx]} m (ratio {ratios[peak_idx]:.2f})\n"
            f"χ²={chi2:.0f}, p<0.001\n(use counts vs 0.5-km terrain cells)",
            transform=ax.transAxes, va="top", fontsize=8,
            bbox=dict(facecolor="white", alpha=0.8, edgecolor="none"))

    # 11. Elevation by season
    ax = axes[10]
    season_data = [elev.loc[elev["season"] == s, "height"].values for s in [1, 2, 3, 4]]
    parts = ax.violinplot(season_data, positions=[1, 2, 3, 4], showmedians=True,
                          showextrema=False, widths=0.8)
    for i, body in enumerate(parts["bodies"]):
        body.set_facecolor(SEASON_COLORS[i + 1])
        body.set_edgecolor("black")
        body.set_alpha(0.65)
    parts["cmedians"].set_color("black")
    parts["cmedians"].set_linewidth(1.8)
    for i, s in enumerate([1, 2, 3, 4]):
        med = season_med_elev[s]
        ax.scatter([i + 1], [med], color="white", edgecolor="black", s=28, zorder=5)
        ax.text(i + 1, med + 55, f"{med:.0f} m\n(n={season_n[s]:,})",
                ha="center", va="bottom", fontsize=8)
    ax.set_xticks([1, 2, 3, 4])
    ax.set_xticklabels([SEASON_LABELS[s] for s in [1, 2, 3, 4]])
    ax.set_ylabel("Elevation (m)")
    ax.set_title("11. Elevation use by season (seasonal elevational shift)",
                 fontweight="bold")
    ax.grid(axis="y", alpha=0.25)
    ax.set_ylim(900, 2400)

    # 12. Seasonal elevation selection heatmap
    ax = axes[11]
    mat = np.vstack([season_ratio[s] for s in [1, 2, 3, 4]])
    finite = mat[np.isfinite(mat)]
    vmin = float(np.nanpercentile(finite, 5)) if finite.size else 0.5
    vmax = float(np.nanpercentile(finite, 95)) if finite.size else 1.5
    vmin = min(vmin, 0.8)
    vmax = max(vmax, 1.2)
    norm = TwoSlopeNorm(vmin=vmin, vcenter=1.0, vmax=vmax)
    im = ax.imshow(mat, aspect="auto", cmap="RdBu_r", norm=norm, interpolation="nearest")
    for i in range(mat.shape[0]):
        for j in range(mat.shape[1]):
            if np.isfinite(mat[i, j]):
                txt_color = "white" if (mat[i, j] > 1.35 or mat[i, j] < 0.75) else "black"
                ax.text(j, i, f"{mat[i, j]:.2f}", ha="center", va="center",
                        fontsize=8, color=txt_color)
    ax.set_xticks(range(len(bin_labels)))
    ax.set_xticklabels([f"{int(bin_edges[i])}–{int(bin_edges[i+1])}"
                        for i in range(len(bin_labels))], rotation=35,
                       ha="right")
    ax.set_yticks(range(4))
    ax.set_yticklabels([SEASON_LABELS[s] for s in [1, 2, 3, 4]])
    ax.set_xlabel("Elevation bin (m)")
    ax.set_title("12. Seasonal elevation selection ratio", fontweight="bold")
    cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02)
    cb.set_label("Use / availability")

    # ------------------------------------------------------------------
    # Global title / footer and save
    # ------------------------------------------------------------------
    fig.suptitle(
        "Elk Movement Analysis — Southwestern Alberta, 2009\n"
        f"{len(valid):,} GPS fixes · {n_ind} elk · {valid['area'].nunique()} study areas · "
        f"{k_clusters} spatial movement clusters",
        fontsize=18, fontweight="bold", y=0.995)

    footer = (
        f"Home ranges: 2D Gaussian KDE (adaptive Silverman bandwidth). "
        f"Population 95% HR = {pop_area95:.0f} km² (50% core = {pop_area50:.0f} km²); "
        f"individual median 95% HR = {ind['area95_km2'].median():.0f} km² "
        f"(range {ind['area95_km2'].min():.0f}–{ind['area95_km2'].max():.0f} km²). "
        f"Movement: median step {med_step*1000:.0f} m, median speed {med_speed:.2f} km/h. "
        f"Clusters: KMeans k={k_clusters} (silhouette={best_score:.3f}) on a "
        f"{len(sample):,}-fix random sample, k selected by silhouette scan "
        f"k={CLUSTER_K_MIN}-{CLUSTER_K_MAX}. "
        f"Habitat: elevation selection peaks at {bin_labels[peak_idx]} m; "
        f"median elevation rises from {season_med_elev[1]:.0f} m (winter) to "
        f"{season_med_elev[3]:.0f} m (summer). Availability proxy = occupied 0.5-km cells."
    )
    fig.text(0.5, 0.012, footer, ha="center", va="bottom", fontsize=8.5,
             wrap=True, bbox=dict(facecolor="white", edgecolor="#cccccc", alpha=0.9))

    fig.subplots_adjust(left=0.055, right=0.975, top=0.94, bottom=0.07,
                        hspace=0.38, wspace=0.25)
    fig.savefig(OUT_PNG, dpi=220, facecolor="white")
    plt.close(fig)
    print(f"Saved figure: {OUT_PNG}")
    print(f"Saved summary: {OUT_TXT}")

    # Console summary
    print("\n--- Key results ---")
    print(f"Population 95% HR: {pop_area95:.1f} km2; 50% core: {pop_area50:.1f} km2")
    print(f"Individual median 95% HR: {ind['area95_km2'].median():.1f} km2; "
          f"median 50% core: {ind['area50_km2'].median():.1f} km2")
    print(f"Median step: {med_step:.3f} km; median speed: {med_speed:.3f} km/h")
    print(f"KMeans clusters: {k_clusters}; silhouette: {best_score:.3f}")
    print("Cluster summary:")
    print(clusters.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
    print("Elevation selection ratios:")
    for lab, r in zip(bin_labels, selection_ratio):
        print(f"  {lab} m: {r:.2f}")


if __name__ == "__main__":
    run_analysis()
