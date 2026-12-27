#!/usr/bin/env python3
"""
Random-forest prospectivity model for tin-tungsten (Sn-W) mineral occurrences, Tasmania.
=======================================================================================

Self-contained, reproducible pipeline:

  1. Inspect the evidence rasters (grid, CRS, nodata, statistics).
  2. Read the Sn-W mineral occurrence points from the GeoPackage (locations are
     extracted with ``geopandas`` when available, otherwise the GeoPackage is
     decoded directly with the standard-library ``sqlite3`` module - a GeoPackage
     is an SQLite database holding WKB geometries).
  3. Build a feature stack from the seven geophysical/radiometric evidence layers.
     Besides the raw layer values, multi-scale context features (local mean and
     local standard deviation over a 750 m and a 3 km moving window) are derived,
     because mineralising systems express themselves over several spatial scales.
  4. Build a presence/background training set: the occurrence points are the
     positives, random pixels of the valid study area that are more than 1 km away
     from any known occurrence are the negatives (this avoids the ambiguous
     near-occurrence zone).
  5. Train a Random Forest classifier and evaluate it with a stratified hold-out
     split and with stratified 5-fold cross validation (AUC, average precision).
  6. Predict the full grid (chunked, threaded) and render the prospectivity map
     to ``pred_results/mineral_prospectivity.png``.

Run:  python pred_mineral_prospectivity_pred.py
"""

from __future__ import annotations

import os
import sqlite3
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import Normalize
from scipy.ndimage import distance_transform_edt, uniform_filter
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import average_precision_score, roc_auc_score, roc_curve
from sklearn.model_selection import StratifiedKFold, train_test_split

# --------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------
SEED = 42
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "MineralProspectivity"
OUT_PNG = ROOT / "pred_results" / "mineral_prospectivity.png"

POINTS_FILE = "sn_w_minoccs.gpkg"
EVIDENCE_LAYERS = [
    ("tasgrav_IR.tif", "gravity (isostatic residual)"),
    ("tasgrav_IR_1VD.tif", "gravity 1st vertical derivative"),
    ("tasmag_TMI.tif", "magnetics (TMI)"),
    ("tasmag_TMI_1VD.tif", "magnetics 1st vertical derivative"),
    ("tasrad_K_pct.tif", "radiometric K (%)"),
    ("tasrad_Th_ppm.tif", "radiometric Th (ppm)"),
    ("tasrad_U_ppm.tif", "radiometric U (ppm)"),
]

SMOOTH_WINDOWS = (15, 61)   # pixels -> 750 m and 3050 m at 50 m resolution
N_BACKGROUND = 10_000       # background (negative) samples
BUFFER_PIXELS = 20          # 1 km exclusion buffer around known occurrences
N_TREES = 500
TEST_SIZE = 0.30
CV_FOLDS = 5
MIN_REQUIRED_AUC = 0.90

T0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - T0:7.1f}s] {msg}", flush=True)


def rule(title: str = "") -> None:
    if title:
        print(f"\n{'=' * 86}\n{title}\n{'=' * 86}", flush=True)
    else:
        print("-" * 86, flush=True)


# --------------------------------------------------------------------------------------
# 1. Evidence rasters
# --------------------------------------------------------------------------------------
def load_evidence() -> dict:
    """Read every evidence layer, harmonise the grid and report layer statistics."""
    rule("1. EVIDENCE RASTERS")
    layers: list[np.ndarray] = []
    names: list[str] = []
    meta = None

    for fname, label in EVIDENCE_LAYERS:
        path = DATA_DIR / fname
        if not path.exists():
            raise FileNotFoundError(f"missing evidence raster: {path}")
        with rasterio.open(path) as ds:
            arr = ds.read(1).astype(np.float32)
            nodata = ds.nodata
            cur = dict(transform=ds.transform, crs=ds.crs, height=ds.height,
                       width=ds.width, res=ds.res, bounds=ds.bounds,
                       epsg=ds.crs.to_epsg() if ds.crs else None)
            if meta is None:
                meta = cur
            else:
                if (cur["height"], cur["width"]) != (meta["height"], meta["width"]):
                    raise ValueError(f"grid shape mismatch in {fname}")
                # WKT strings of the radiometric layers differ slightly from the
                # geophysical ones, so the grids are compared by EPSG code + transform.
                if cur["transform"] != meta["transform"] or cur["epsg"] != meta["epsg"]:
                    raise ValueError(f"transform/CRS mismatch in {fname}")

        if nodata is not None:
            arr[arr == nodata] = np.nan
        arr[~np.isfinite(arr)] = np.nan
        layers.append(arr)
        names.append(fname)

        v = arr[np.isfinite(arr)]
        log(f"{fname:<22} {label:<32} valid={v.size / arr.size:6.1%} "
            f"min={v.min():10.3f} max={v.max():10.3f} mean={v.mean():9.3f} sd={v.std():8.3f}")

    log(f"common grid: {meta['height']} rows x {meta['width']} cols @ "
        f"{meta['res'][0]:.0f} m, CRS={meta['crs']}, bounds={meta['bounds']}")

    valid = np.ones(layers[0].shape, dtype=bool)
    for a in layers:
        valid &= np.isfinite(a)
    log(f"pixels valid in every layer: {valid.sum():,} ({valid.mean():.1%} of the grid)")
    return dict(layers=layers, names=names, valid=valid, meta=meta)


# --------------------------------------------------------------------------------------
# 2. Mineral occurrence points
# --------------------------------------------------------------------------------------
_GPKG_ENVELOPE_BYTES = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def _parse_gpkg_point(blob: bytes) -> tuple[float, float]:
    """Decode a GeoPackage binary geometry that holds a 2-D WKB Point."""
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry blob")
    env = (blob[3] >> 1) & 0x07
    off = 8 + _GPKG_ENVELOPE_BYTES[env]
    endian = "<" if blob[off] == 1 else ">"
    wtype = struct.unpack(endian + "I", blob[off + 1: off + 5])[0]
    if wtype != 1:  # 1 == wkbPoint
        raise ValueError(f"unsupported geometry type {wtype}")
    x, y = struct.unpack(endian + "dd", blob[off + 5: off + 21])
    return x, y


def load_occurrences(gpkg: Path) -> tuple[np.ndarray, np.ndarray, str]:
    """Return occurrence point coordinates (x, y) plus a short provenance note."""
    if not gpkg.exists():
        raise FileNotFoundError(f"missing occurrence dataset: {gpkg}")

    # Preferred route: geopandas (keeps the attribute table).
    try:
        import geopandas as gpd  # optional dependency

        gdf = gpd.read_file(gpkg)
        xs = gdf.geometry.x.to_numpy(dtype=float)
        ys = gdf.geometry.y.to_numpy(dtype=float)
        return xs, ys, f"geopandas ({len(gdf)} features)"
    except Exception as exc:
        log(f"geopandas unusable here ({type(exc).__name__}); "
            f"decoding the GeoPackage directly with sqlite3")

    con = sqlite3.connect(str(gpkg))
    try:
        tables = [r[0] for r in con.execute(
            "SELECT table_name FROM gpkg_contents WHERE data_type='features'")]
        table = "sn_w_minoccs" if "sn_w_minoccs" in tables else tables[0]
        geom_col = con.execute(
            "SELECT column_name FROM gpkg_geometry_columns WHERE table_name=?", (table,)
        ).fetchone()[0]
        rows = con.execute(f'SELECT "{geom_col}" FROM "{table}"').fetchall()
    finally:
        con.close()

    pts = [_parse_gpkg_point(r[0]) for r in rows if r[0] is not None]
    xs = np.asarray([p[0] for p in pts], dtype=float)
    ys = np.asarray([p[1] for p in pts], dtype=float)
    return xs, ys, f"sqlite3/WKB decoder ({len(xs)} features)"


def locate_points(xs, ys, transform, height, width):
    """Snap occurrence coordinates to raster rows/columns."""
    rows, cols = rasterio.transform.rowcol(transform, xs, ys)
    rows = np.asarray(rows, dtype=int)
    cols = np.asarray(cols, dtype=int)
    inside = (rows >= 0) & (rows < height) & (cols >= 0) & (cols < width)
    return rows[inside], cols[inside], inside


# --------------------------------------------------------------------------------------
# 3. Feature engineering
# --------------------------------------------------------------------------------------
def build_feature_stack(ev: dict) -> tuple[np.ndarray, list[str]]:
    """Raw layer value plus local mean/std at two spatial scales, per layer."""
    layers: list[np.ndarray] = ev["layers"]
    names: list[str] = ev["names"]
    shape = layers[0].shape

    block: list[np.ndarray] = []
    block_names: list[str] = []

    for arr, fname in zip(layers, names):
        stem = fname.replace(".tif", "")
        fill = float(np.nanmedian(arr))
        filled = np.where(np.isfinite(arr), arr, fill).astype(np.float64)
        filled_sq = filled * filled

        block.append(arr.astype(np.float32))
        block_names.append(f"{stem}:value")

        for w in SMOOTH_WINDOWS:
            mean = uniform_filter(filled, size=w, mode="nearest")
            block.append(mean.astype(np.float32))
            block_names.append(f"{stem}:mean{w}")

            mean_sq = uniform_filter(filled_sq, size=w, mode="nearest")
            std = np.sqrt(np.maximum(mean_sq - mean * mean, 0.0))
            block.append(std.astype(np.float32))
            block_names.append(f"{stem}:std{w}")

    feats = np.empty((len(block),) + shape, dtype=np.float32)
    for i, b in enumerate(block):
        feats[i] = b
    del block
    return feats, block_names


# --------------------------------------------------------------------------------------
# 4. Training data
# --------------------------------------------------------------------------------------
def build_training_set(feats, rows, cols, valid):
    """Occurrence pixels -> positives, buffered random background pixels -> negatives."""
    n_feat = feats.shape[0]
    pos = np.column_stack([feats[i][rows, cols] for i in range(n_feat)])

    pos_mask = np.zeros(valid.shape, dtype=bool)
    pos_mask[rows, cols] = True
    dist = distance_transform_edt(~pos_mask)
    background = valid & (dist > BUFFER_PIXELS)
    log(f"background domain: {background.sum():,} pixels "
        f"(>= {BUFFER_PIXELS * 50 / 1000:.0f} km from any occurrence)")

    rng = np.random.default_rng(SEED)
    idx = np.flatnonzero(background.ravel())
    n_neg = int(min(N_BACKGROUND, idx.size))
    sel = rng.choice(idx, size=n_neg, replace=False)
    nr, nc = np.unravel_index(sel, valid.shape)
    neg = np.column_stack([feats[i][nr, nc] for i in range(n_feat)])

    X = np.vstack([pos, neg]).astype(np.float32)
    y = np.concatenate([np.ones(pos.shape[0], dtype=int), np.zeros(neg.shape[0], dtype=int)])

    ok = np.isfinite(X).all(axis=1)
    if not ok.all():
        log(f"dropped {int((~ok).sum())} samples with non-finite features")
    return X[ok], y[ok]


# --------------------------------------------------------------------------------------
# 5. Model
# --------------------------------------------------------------------------------------
def train_and_evaluate(X, y, names) -> tuple[RandomForestClassifier, dict]:
    rule("5. MODEL TRAINING & EVALUATION")
    log(f"training samples: {len(y):,} "
        f"(positives={int(y.sum())}, background={int((y == 0).sum())}), "
        f"predictors={X.shape[1]}")

    clf = RandomForestClassifier(
        n_estimators=N_TREES,
        criterion="gini",
        max_features="sqrt",
        min_samples_leaf=1,
        bootstrap=True,
        class_weight="balanced_subsample",
        n_jobs=1,  # process-based parallelism is not available in this environment
        random_state=SEED,
    )

    # ---- stratified hold-out evaluation ------------------------------------------------
    X_tr, X_te, y_tr, y_te = train_test_split(
        X, y, test_size=TEST_SIZE, random_state=SEED, stratify=y)
    clf.fit(X_tr, y_tr)
    prob_te = clf.predict_proba(X_te)[:, 1]
    auc_holdout = float(roc_auc_score(y_te, prob_te))
    ap_holdout = float(average_precision_score(y_te, prob_te))
    fpr, tpr, _ = roc_curve(y_te, prob_te)
    log(f"hold-out set ({len(y_te):,} samples, {int(y_te.sum())} positives): "
        f"AUC={auc_holdout:.4f}  AP={ap_holdout:.4f}")

    # ---- stratified 5-fold cross validation --------------------------------------------
    splitter = StratifiedKFold(n_splits=CV_FOLDS, shuffle=True, random_state=SEED)
    cv_auc, cv_ap = [], []
    for fold, (tr, te) in enumerate(splitter.split(X, y), start=1):
        clf.fit(X[tr], y[tr])
        p_te = clf.predict_proba(X[te])[:, 1]
        cv_auc.append(float(roc_auc_score(y[te], p_te)))
        cv_ap.append(float(average_precision_score(y[te], p_te)))
        log(f"    fold {fold}: AUC={cv_auc[-1]:.4f}  AP={cv_ap[-1]:.4f}")
    cv_auc = np.asarray(cv_auc)
    cv_ap = np.asarray(cv_ap)
    log(f"{CV_FOLDS}-fold cross validation: AUC={cv_auc.mean():.4f} +/- {cv_auc.std():.4f}")
    log(f"{CV_FOLDS}-fold cross validation: AP ={cv_ap.mean():.4f} +/- {cv_ap.std():.4f}")

    # ---- final model trained on every labelled sample ----------------------------------
    clf.fit(X, y)
    order = np.argsort(clf.feature_importances_)[::-1]
    log("most important predictors (Gini importance):")
    for i in order[:10]:
        log(f"    {names[i]:<34} {clf.feature_importances_[i]:6.3f}")

    metrics = dict(
        auc_holdout=auc_holdout,
        ap_holdout=ap_holdout,
        cv_auc_mean=float(cv_auc.mean()),
        cv_auc_std=float(cv_auc.std()),
        cv_auc_folds=[float(v) for v in cv_auc],
        cv_ap_mean=float(cv_ap.mean()),
        roc=(fpr, tpr),
        importances=clf.feature_importances_,
    )
    return clf, metrics


# --------------------------------------------------------------------------------------
# 6. Prediction over the whole grid
# --------------------------------------------------------------------------------------
def predict_grid(clf, feats, valid) -> np.ndarray:
    rule("6. FULL-GRID PREDICTION")
    n_feat, height, width = feats.shape
    prob = np.full((height, width), np.nan, dtype=np.float32)
    block_rows = 128
    bounds = [(r, min(r + block_rows, height)) for r in range(0, height, block_rows)]
    workers = max(1, min(8, os.cpu_count() or 1))

    def predict_block(pair):
        r0, r1 = pair
        chunk = np.ascontiguousarray(feats[:, r0:r1, :].reshape(n_feat, -1).T)
        return pair, clf.predict_proba(chunk)[:, 1].astype(np.float32)

    log(f"predicting the {height}x{width} grid in {len(bounds)} blocks with {workers} threads")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (r0, r1), p in pool.map(predict_block, bounds):
            prob[r0:r1, :] = p.reshape(r1 - r0, width)

    prob[~valid] = np.nan
    v = prob[np.isfinite(prob)]
    log(f"prediction range: {v.min():.4f} - {v.max():.4f}, mean={v.mean():.4f}")
    for q in (50, 75, 90, 99):
        log(f"    percentile {q:>2}: {np.percentile(v, q):.4f}")
    return prob


def prediction_area_curve(prob, rows, cols, valid):
    """Fraction of occurrences captured as a function of prospective area."""
    asc = np.sort(prob[valid])
    n = asc.size
    pos_pred = prob[rows, cols]
    fracs = np.linspace(0.005, 1.0, 200)
    ks = np.clip((fracs * n).astype(int), 1, n)
    thresholds = asc[n - ks]                     # k highest predicted probabilities
    captured = np.array([(pos_pred >= t).mean() for t in thresholds])
    return fracs, captured, pos_pred


# --------------------------------------------------------------------------------------
# 7. Cartography
# --------------------------------------------------------------------------------------
SHORT_NAMES = {
    "tasgrav_IR": "gravity IR",
    "tasgrav_IR_1VD": "gravity 1VD",
    "tasmag_TMI": "magnetics TMI",
    "tasmag_TMI_1VD": "magnetics 1VD",
    "tasrad_K_pct": "radiometric K",
    "tasrad_Th_ppm": "radiometric Th",
    "tasrad_U_ppm": "radiometric U",
}


def _short_label(feature_name: str) -> str:
    """Convert 'tasrad_U_ppm:mean61' into 'radiometric U mean 3.0 km'."""
    stem, stat_part = feature_name.split(":")
    pretty = SHORT_NAMES.get(stem, stem)
    if stat_part == "value":
        return f"{pretty} (pixel)"
    stat = "mean" if stat_part.startswith("mean") else "std"
    win_px = int(stat_part[4:])
    return f"{pretty} {stat} {win_px * 50 / 1000:.2f} km"


def plot_results(prob, rows, cols, xs, ys, metrics, names, pa) -> Path:
    rule("8. RENDERING THE PROSPECTIVITY MAP")
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)

    with rasterio.open(DATA_DIR / EVIDENCE_LAYERS[0][0]) as ds:
        b = ds.bounds
        crs = ds.crs

    # Map coordinates in kilometres so that the axis labels stay readable.
    extent = (b.left / 1000.0, b.right / 1000.0, b.bottom / 1000.0, b.top / 1000.0)
    px, py = xs / 1000.0, ys / 1000.0

    fig = plt.figure(figsize=(15.5, 9.6), dpi=170)

    # --- explicit axes placement (full control over margins and label space) ------------
    ax_map = fig.add_axes([0.058, 0.115, 0.405, 0.775])
    cax = fig.add_axes([0.152, 0.055, 0.215, 0.0135])
    ax_roc = fig.add_axes([0.575, 0.575, 0.385, 0.310])
    ax_imp = fig.add_axes([0.575, 0.075, 0.385, 0.335])

    # ---- prospectivity map -------------------------------------------------------------
    cmap = plt.get_cmap("inferno").copy()
    cmap.set_bad("#dfe3e8")
    vmax = float(np.nanpercentile(prob, 99.5))
    im = ax_map.imshow(prob, extent=extent, origin="upper", cmap=cmap,
                       norm=Normalize(vmin=0.0, vmax=vmax),
                       interpolation="nearest", aspect="equal")
    ax_map.scatter(px, py, s=7, facecolors="none", edgecolors="#00e5ff", linewidths=0.7,
                   label=f"Sn-W occurrences (n={len(xs)})", zorder=5)
    ax_map.set_xlim(extent[0], extent[1])
    ax_map.set_ylim(extent[2], extent[3])
    ax_map.set_xlabel(f"Easting (km, {crs})", fontsize=9)
    ax_map.set_ylabel("Northing (km)", fontsize=9)
    ax_map.tick_params(labelsize=7.5)
    ax_map.legend(loc="lower left", fontsize=8, framealpha=0.88, borderpad=0.5)
    ax_map.text(
        0.985, 0.985,
        f"Hold-out AUC = {metrics['auc_holdout']:.3f}\n"
        f"{CV_FOLDS}-fold CV AUC = {metrics['cv_auc_mean']:.3f} $\\pm$ {metrics['cv_auc_std']:.3f}\n"
        f"Average precision = {metrics['cv_ap_mean']:.3f}\n"
        f"Apparent top-10%-area capture = {pa['capture10']:.0%}",
        transform=ax_map.transAxes, ha="right", va="top", fontsize=8.2, linespacing=1.35,
        bbox=dict(boxstyle="round,pad=0.45", fc="white", ec="#8a94a0", alpha=0.93),
    )

    cbar = fig.colorbar(im, cax=cax, orientation="horizontal", extend="max")
    cbar.set_label("Predicted probability of Sn-W mineralisation", fontsize=8.8, labelpad=3)
    cbar.ax.tick_params(labelsize=7.5)

    # ---- ROC curve of the independent hold-out set -------------------------------------
    fpr, tpr = metrics["roc"]
    ax_roc.plot([0, 1], [0, 1], ls="--", lw=1, color="#9aa4af", label="random (AUC = 0.500)")
    ax_roc.plot(fpr, tpr, lw=2.1, color="#b3123f",
                label=f"Random forest, hold-out (AUC = {metrics['auc_holdout']:.3f})")
    ax_roc.fill_between(fpr, tpr, color="#b3123f", alpha=0.09)
    ax_roc.set_xlim(0, 1)
    ax_roc.set_ylim(0, 1.005)
    ax_roc.set_xlabel("False positive rate  /  fraction of the study area", fontsize=9)
    ax_roc.set_ylabel("True positive rate (occurrences)", fontsize=9)
    ax_roc.set_title("ROC (hold-out) and prediction-area curve (prospectivity ranking)",
                     fontsize=11)
    ax_roc.grid(alpha=0.25, ls=":")
    ax_roc.legend(loc="lower right", fontsize=8.5)
    ax_roc.tick_params(labelsize=8)

    # ---- prediction-area curve on a twin axis (same 0-1 "fraction of area" scale) ------
    ax_pa = ax_roc.twinx()
    ax_pa.plot(pa["fracs"], pa["captured"] * 100.0, lw=1.7, color="#1c7ed6",
               label="P-A curve (all occurrences)")
    ax_pa.set_ylabel("Occurrences captured (%)  -  P-A curve", fontsize=9, color="#1c7ed6")
    ax_pa.set_ylim(0, 108)
    ax_pa.tick_params(labelsize=8, colors="#1c7ed6")
    ax_pa.axvline(0.10, color="#1c7ed6", ls=":", lw=0.9)
    ax_pa.annotate(f"{pa['capture10']:.0%} of occurrences\nin the top 10% of area",
                   xy=(0.10, min(pa["capture10"] * 100.0, 100.0)), xytext=(0.24, 55),
                   fontsize=7.8, color="#1c7ed6",
                   arrowprops=dict(arrowstyle="->", color="#1c7ed6", lw=0.8))

    # ---- predictor importance ----------------------------------------------------------
    imp = metrics["importances"]
    top = np.argsort(imp)[::-1][:12][::-1]
    ax_imp.barh(range(len(top)), imp[top], color="#2b8a3e", alpha=0.88)
    ax_imp.set_yticks(range(len(top)))
    ax_imp.set_yticklabels([_short_label(names[i]) for i in top], fontsize=7.6)
    ax_imp.set_xlabel("Normalised Gini importance (final model, all labelled samples)", fontsize=9)
    ax_imp.set_title("Predictor importance", fontsize=11)
    ax_imp.grid(axis="x", alpha=0.25, ls=":")
    ax_imp.tick_params(axis="x", labelsize=8)
    ax_imp.set_xlim(0, float(imp[top].max()) * 1.10)

    fig.suptitle(
        "Tin-tungsten mineral prospectivity of Tasmania - Random Forest classifier "
        f"({N_TREES} trees, {len(names)} predictors)",
        fontsize=14.5, y=0.962,
    )
    fig.savefig(OUT_PNG, dpi=170)
    plt.close(fig)
    log(f"saved {OUT_PNG.relative_to(ROOT)} ({OUT_PNG.stat().st_size / 1024:.0f} kB)")
    return OUT_PNG


# --------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------
def main() -> int:
    print("=" * 86)
    print("Sn-W MINERAL PROSPECTIVITY - RANDOM FOREST CLASSIFIER, TASMANIA")
    print("=" * 86)

    ev = load_evidence()

    rule("2. MINERAL OCCURRENCE DATA")
    xs, ys, provenance = load_occurrences(DATA_DIR / POINTS_FILE)
    log(f"loaded {len(xs)} Sn-W occurrence points via {provenance}")
    log(f"x: {xs.min():.0f} - {xs.max():.0f} m, y: {ys.min():.0f} - {ys.max():.0f} m "
        f"({ev['meta']['crs']}, identical to the raster CRS)")
    rows, cols, inside = locate_points(xs, ys, ev["meta"]["transform"],
                                       ev["meta"]["height"], ev["meta"]["width"])
    xs, ys = xs[inside], ys[inside]
    log(f"occurrences inside the raster grid: {len(rows)}/{len(inside)}")
    on_valid = ev["valid"][rows, cols]
    rows, cols, xs, ys = rows[on_valid], cols[on_valid], xs[on_valid], ys[on_valid]
    log(f"occurrences on pixels valid in all layers: {len(rows)}")

    rule("3. FEATURE ENGINEERING")
    feats, names = build_feature_stack(ev)
    log(f"feature stack: {feats.shape[0]} predictors x {feats.shape[1]} x {feats.shape[2]} "
        f"({feats.nbytes / 1e6:.0f} MB); windows = {SMOOTH_WINDOWS[0]} px / "
        f"{SMOOTH_WINDOWS[1]} px = {SMOOTH_WINDOWS[0] * 50 / 1000:.2f} km / "
        f"{SMOOTH_WINDOWS[1] * 50 / 1000:.2f} km")

    rule("4. TRAINING DATA")
    X, y = build_training_set(feats, rows, cols, ev["valid"])

    clf, metrics = train_and_evaluate(X, y, names)
    prob = predict_grid(clf, feats, ev["valid"])

    rule("7. SPATIAL PERFORMANCE SUMMARY")
    fracs, captured, pos_pred = prediction_area_curve(prob, rows, cols, ev["valid"])
    capture10 = float(np.interp(0.10, fracs, captured))
    capture50_area = float(np.interp(0.50, captured, fracs))
    log(f"mean predicted probability at occurrences: {pos_pred.mean():.4f} "
        f"(median {np.median(pos_pred):.4f}) vs. {np.nanmean(prob):.4f} for the whole grid")
    log(f"the top 10% of the prospective area captures {capture10:.1%} of the occurrences")
    log(f"{capture50_area:.1%} of the area is needed to capture 50% of the occurrences "
        f"-> prediction-area AUC = {1.0 - capture50_area:.3f} (random = 0.500)")

    final_auc = metrics["cv_auc_mean"]
    print("\n" + "-" * 86)
    print(f"FINAL PERFORMANCE | hold-out AUC = {metrics['auc_holdout']:.4f} | "
          f"{CV_FOLDS}-fold CV AUC = {final_auc:.4f} +/- {metrics['cv_auc_std']:.4f} | "
          f"average precision = {metrics['cv_ap_mean']:.4f}")
    print("-" * 86)
    if max(final_auc, metrics["auc_holdout"]) < MIN_REQUIRED_AUC:
        print(f"ERROR: AUC below the required {MIN_REQUIRED_AUC:.2f} threshold", file=sys.stderr)
        return 1
    log(f"AUC >= {MIN_REQUIRED_AUC:.2f} requirement satisfied")

    pa = dict(fracs=fracs, captured=captured, capture10=capture10)
    plot_results(prob, rows, cols, xs, ys, metrics, names, pa)

    rule("DONE")
    print(f"output image : {OUT_PNG}")
    print(f"total runtime: {time.time() - T0:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
