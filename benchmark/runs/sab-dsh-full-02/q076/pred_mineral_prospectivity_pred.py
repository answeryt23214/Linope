#!/usr/bin/env python3
"""Random forest tin-tungsten prospectivity mapping for Tasmania.

The script:
  1. Reads tin-tungsten mineral occurrences from the GeoPackage.
  2. Loads the seven aligned geophysical/radiometric evidence rasters.
  3. Samples known occurrences (positives) and background cells (negatives)
     while excluding a 3 km buffer around every known occurrence.
  4. Evaluates a random forest classifier with a stratified hold-out split
     and stratified 5-fold cross-validation.
  5. Refits on all sampled data, predicts prospectivity for every valid
     50 m raster cell, and saves the final map to
     ``pred_results/mineral_prospectivity.png``.

Only numpy, scipy, scikit-learn, rasterio and matplotlib are required.
"""

from __future__ import annotations

import os
import sqlite3
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
import numpy as np
import rasterio
from rasterio.transform import rowcol, xy as rc_to_xy
from scipy.spatial import cKDTree
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "MineralProspectivity"
OUT_DIR = BASE_DIR / "pred_results"
OUT_PNG = OUT_DIR / "mineral_prospectivity.png"

RANDOM_STATE = 42
N_ESTIMATORS = 300
N_BACKGROUND = 5_000
BUFFER_M = 3_000.0
HOLDOUT_FRACTION = 0.30
PREDICTION_CHUNK_SIZE = 250_000


# ---------------------------------------------------------------------------
# GeoPackage point reader (avoids optional geopandas/fiona dependencies)
# ---------------------------------------------------------------------------
def parse_gpkg_point(blob: bytes) -> tuple[float, float]:
    """Decode an XY point from a GeoPackage geometry blob (WKB payload)."""
    if blob[:2] != b"GP":
        raise ValueError("Not a GeoPackage geometry blob")
    flags = blob[3]
    envelope_type = (flags >> 1) & 0x07
    envelope_bytes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[envelope_type]
    wkb = blob[8 + envelope_bytes :]
    byte_order = "<" if wkb[0] == 1 else ">"
    geometry_type = struct.unpack(byte_order + "I", wkb[1:5])[0]
    if geometry_type != 1:
        raise ValueError(f"Expected WKB Point geometry, got type {geometry_type}")
    return struct.unpack(byte_order + "dd", wkb[5:21])


def load_occurrences(gpkg_path: Path) -> np.ndarray:
    """Return an (n, 2) array of occurrence X/Y coordinates in EPSG:28355."""
    with sqlite3.connect(str(gpkg_path)) as con:
        rows = con.execute("SELECT geom FROM sn_w_minoccs").fetchall()
    if not rows:
        raise RuntimeError(f"No mineral occurrences found in {gpkg_path}")
    return np.asarray([parse_gpkg_point(row[0]) for row in rows], dtype=np.float64)


# ---------------------------------------------------------------------------
# Evidence raster loading
# ---------------------------------------------------------------------------
def load_evidence(
    data_dir: Path,
) -> tuple[np.ndarray, np.ndarray, rasterio.Affine, dict, list[str]]:
    """Load aligned rasters into a (rows, cols, layers) float32 stack."""
    raster_paths = sorted(data_dir.glob("*.tif"))
    if not raster_paths:
        raise RuntimeError(f"No GeoTIFF evidence layers found in {data_dir}")

    feature_names = [p.stem for p in raster_paths]
    arrays: list[np.ndarray] = []
    valid_mask: np.ndarray | None = None
    reference_profile = None
    reference_transform = None
    reference_crs = None

    for path in raster_paths:
        with rasterio.open(path) as src:
            arr = src.read(1).astype(np.float32, copy=False)
            nodata = src.nodata
            valid = np.isfinite(arr)
            if nodata is not None:
                valid &= arr != nodata

            if reference_profile is None:
                reference_profile = src.profile
                reference_transform = src.transform
                reference_crs = src.crs
                valid_mask = valid.copy()
            else:
                if arr.shape != valid_mask.shape:
                    raise ValueError(f"Raster grid mismatch: {path.name}")
                if src.transform != reference_transform:
                    raise ValueError(f"Raster transform mismatch: {path.name}")
                same_crs = src.crs == reference_crs
                if not same_crs:
                    src_epsg = src.crs.to_epsg() if src.crs is not None else None
                    ref_epsg = (
                        reference_crs.to_epsg()
                        if reference_crs is not None
                        else None
                    )
                    same_crs = (
                        src_epsg is not None
                        and ref_epsg is not None
                        and src_epsg == ref_epsg
                    )
                if not same_crs:
                    raise ValueError(f"Raster CRS mismatch: {path.name}")
                valid_mask &= valid

            arrays.append(arr)

    assert valid_mask is not None and reference_profile is not None
    assert reference_transform is not None
    if not valid_mask.any():
        raise RuntimeError("No valid cells in the common raster mask")

    stack = np.stack(arrays, axis=-1)
    return stack, valid_mask, reference_transform, reference_profile, feature_names


# ---------------------------------------------------------------------------
# Model and sampling helpers
# ---------------------------------------------------------------------------
def make_model(seed: int = RANDOM_STATE, n_jobs: int = 1) -> RandomForestClassifier:
    """Create the random forest classifier used for evaluation and mapping."""
    return RandomForestClassifier(
        n_estimators=N_ESTIMATORS,
        max_features="sqrt",
        min_samples_leaf=1,
        class_weight=None,
        n_jobs=n_jobs,
        random_state=seed,
    )


def sample_positives_and_background(
    stack: np.ndarray,
    valid_mask: np.ndarray,
    transform: rasterio.Affine,
    occurrences_xy: np.ndarray,
    seed: int = RANDOM_STATE,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extract positive features and buffered random-background features."""
    height, width = valid_mask.shape
    rows, cols = rowcol(transform, occurrences_xy[:, 0], occurrences_xy[:, 1])
    rows = np.asarray(rows, dtype=np.int64)
    cols = np.asarray(cols, dtype=np.int64)

    inside = (
        (rows >= 0)
        & (rows < height)
        & (cols >= 0)
        & (cols < width)
    )
    if not inside.all():
        print(f"  Warning: dropping {int((~inside).sum())} occurrences outside the raster")
    rows, cols = rows[inside], cols[inside]
    valid_points = valid_mask[rows, cols]
    if not valid_points.all():
        print(
            f"  Warning: dropping {int((~valid_points).sum())} occurrences on nodata cells"
        )
        rows, cols = rows[valid_points], cols[valid_points]
    if len(rows) == 0:
        raise RuntimeError("No occurrences fall on valid raster cells")

    x_pos = stack[rows, cols].astype(np.float32, copy=False)

    # Draw an oversized candidate pool from valid cells, remove cells within
    # BUFFER_M of any known occurrence, then take a deterministic background
    # sample. This reduces false-negative labels near known mineralisation.
    rng = np.random.default_rng(seed)
    valid_flat = np.flatnonzero(valid_mask)
    n_candidates = min(valid_flat.size, max(60_000, N_BACKGROUND * 12))
    candidate_flat = rng.choice(valid_flat, size=n_candidates, replace=False)
    cand_rows, cand_cols = np.unravel_index(candidate_flat, valid_mask.shape)

    xs, ys = rc_to_xy(transform, cand_rows, cand_cols)
    candidate_xy = np.column_stack([np.asarray(xs), np.asarray(ys)])
    tree = cKDTree(occurrences_xy[inside][valid_points])
    distances, _ = tree.query(candidate_xy)

    eligible = distances >= BUFFER_M
    if eligible.sum() < N_BACKGROUND:
        raise RuntimeError(
            f"Only {int(eligible.sum())} eligible background cells after "
            f"{BUFFER_M:.0f} m exclusion; reduce N_BACKGROUND or BUFFER_M"
        )
    eligible_indices = np.flatnonzero(eligible)
    chosen = rng.choice(eligible_indices, size=N_BACKGROUND, replace=False)
    bg_rows = cand_rows[chosen]
    bg_cols = cand_cols[chosen]

    x_bg = stack[bg_rows, bg_cols].astype(np.float32, copy=False)
    background_xy = candidate_xy[chosen]
    return x_pos, x_bg, occurrences_xy[inside][valid_points], background_xy


def evaluate_model(
    x: np.ndarray, y: np.ndarray, seed: int = RANDOM_STATE
) -> dict[str, float]:
    """Evaluate with a stratified hold-out split and 5-fold CV."""
    x_train, x_test, y_train, y_test = train_test_split(
        x,
        y,
        test_size=HOLDOUT_FRACTION,
        random_state=seed,
        stratify=y,
    )
    holdout_model = make_model(seed=seed)
    holdout_model.fit(x_train, y_train)
    holdout_prob = holdout_model.predict_proba(x_test)[:, 1]
    holdout_auc = float(roc_auc_score(y_test, holdout_prob))
    holdout_ap = float(average_precision_score(y_test, holdout_prob))

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    oof_prob = np.zeros(len(y), dtype=np.float64)
    for train_idx, test_idx in cv.split(x, y):
        fold_model = make_model(seed=seed)
        fold_model.fit(x[train_idx], y[train_idx])
        oof_prob[test_idx] = fold_model.predict_proba(x[test_idx])[:, 1]
    cv_auc = float(roc_auc_score(y, oof_prob))
    cv_ap = float(average_precision_score(y, oof_prob))

    return {
        "holdout_auc": holdout_auc,
        "holdout_ap": holdout_ap,
        "cv_auc": cv_auc,
        "cv_ap": cv_ap,
        "n_train": int(len(y_train)),
        "n_test": int(len(y_test)),
    }


def predict_valid_cells(
    model: RandomForestClassifier, x_valid: np.ndarray
) -> np.ndarray:
    """Predict positive-class probabilities in parallel row chunks.

    Threads are used (rather than process pools) for compatibility with
    restricted execution sandboxes and because tree traversal releases the GIL.
    """
    n_rows = x_valid.shape[0]
    chunks = [
        x_valid[i : i + PREDICTION_CHUNK_SIZE]
        for i in range(0, n_rows, PREDICTION_CHUNK_SIZE)
    ]

    def _predict(chunk: np.ndarray) -> np.ndarray:
        return model.predict_proba(chunk)[:, 1].astype(np.float32, copy=False)

    n_workers = min(16, os.cpu_count() or 1)
    if n_workers <= 1 or len(chunks) <= 1:
        return np.concatenate([_predict(chunk) for chunk in chunks])

    with ThreadPoolExecutor(max_workers=n_workers) as executor:
        results = list(executor.map(_predict, chunks))
    return np.concatenate(results)


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------
def save_prospectivity_map(
    probability: np.ndarray,
    valid_mask: np.ndarray,
    transform: rasterio.Affine,
    occurrences_xy: np.ndarray,
    metrics: dict[str, float],
    out_png: Path,
) -> None:
    """Render the predicted probability surface to a publication-style PNG."""
    out_png.parent.mkdir(parents=True, exist_ok=True)

    height, width = probability.shape
    left, bottom, right, top = rasterio.transform.array_bounds(height, width, transform)
    extent_km = (left / 1000.0, right / 1000.0, bottom / 1000.0, top / 1000.0)

    masked_prob = np.ma.masked_where(
        (~valid_mask) | (~np.isfinite(probability)), probability
    )
    cmap = LinearSegmentedColormap.from_list(
        "prospectivity",
        ["#f7fbff", "#d6e8f5", "#fee8a8", "#fdbb6f", "#e6553f", "#8b0000"],
        N=256,
    )
    cmap.set_bad("#e4e8eb")

    fig, ax = plt.subplots(figsize=(10.0, 13.2), dpi=200)
    fig.subplots_adjust(left=0.09, right=0.85, top=0.90, bottom=0.085)

    image = ax.imshow(
        masked_prob,
        extent=extent_km,
        origin="upper",
        cmap=cmap,
        vmin=0.0,
        vmax=1.0,
        interpolation="nearest",
        aspect="equal",
        zorder=1,
    )
    ax.set_facecolor("#e4e8eb")

    # Known occurrences for spatial reference.
    occ_km = occurrences_xy / 1000.0
    ax.scatter(
        occ_km[:, 0],
        occ_km[:, 1],
        s=10,
        facecolors="none",
        edgecolors="black",
        linewidths=0.55,
        alpha=0.80,
        zorder=3,
    )

    cax = fig.add_axes([0.875, 0.17, 0.022, 0.58])
    colorbar = fig.colorbar(image, cax=cax)
    colorbar.set_label("Predicted prospectivity probability", fontsize=10.5, labelpad=10)
    colorbar.set_ticks(np.linspace(0.0, 1.0, 6))
    colorbar.ax.tick_params(labelsize=9)

    ax.set_xlabel("Easting (km, UTM Zone 55S / EPSG:28355)", fontsize=11)
    ax.set_ylabel("Northing (km, UTM Zone 55S / EPSG:28355)", fontsize=11)
    ax.tick_params(labelsize=9)
    ax.ticklabel_format(style="plain", useOffset=False, axis="both")
    for spine in ax.spines.values():
        spine.set_color("#888888")
        spine.set_linewidth(0.8)

    fig.suptitle(
        "Tin–Tungsten Mineral Prospectivity, Tasmania",
        fontsize=18,
        fontweight="bold",
        y=0.965,
    )
    ax.set_title(
        "Random forest • 7 evidence layers • "
        f"Hold-out ROC-AUC = {metrics['holdout_auc']:.3f} • "
        f"5-fold CV ROC-AUC = {metrics['cv_auc']:.3f}",
        fontsize=10.5,
        color="#333333",
        pad=10,
    )

    # North arrow.
    ax.annotate(
        "",
        xy=(0.945, 0.955),
        xytext=(0.945, 0.885),
        xycoords="axes fraction",
        textcoords="axes fraction",
        arrowprops=dict(facecolor="black", edgecolor="black", width=2.2, headwidth=9, headlength=12),
        zorder=5,
    )
    ax.text(
        0.945,
        0.967,
        "N",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=12,
        fontweight="bold",
        color="black",
        zorder=5,
    )

    # Scale bar: 20 km.
    scale_km = 20.0
    x_scale = extent_km[0] + 0.065 * (extent_km[1] - extent_km[0])
    y_scale = extent_km[2] + 0.055 * (extent_km[3] - extent_km[2])
    ax.plot(
        [x_scale - 0.5, x_scale + scale_km + 0.5],
        [y_scale, y_scale],
        color="white",
        linewidth=5.0,
        solid_capstyle="butt",
        zorder=4,
    )
    ax.plot(
        [x_scale, x_scale + scale_km],
        [y_scale, y_scale],
        color="black",
        linewidth=2.6,
        solid_capstyle="butt",
        zorder=5,
    )
    ax.plot(
        [x_scale, x_scale],
        [y_scale - 1.4, y_scale + 1.4],
        color="black",
        linewidth=2.2,
        zorder=5,
    )
    ax.plot(
        [x_scale + scale_km, x_scale + scale_km],
        [y_scale - 1.4, y_scale + 1.4],
        color="black",
        linewidth=2.2,
        zorder=5,
    )
    ax.text(
        x_scale + scale_km / 2.0,
        y_scale + 2.6,
        "20 km",
        ha="center",
        va="bottom",
        fontsize=9,
        color="black",
        fontweight="bold",
        bbox=dict(facecolor="white", edgecolor="none", alpha=0.75, pad=1.5),
        zorder=6,
    )

    legend_handle = Line2D(
        [0],
        [0],
        marker="o",
        linestyle="None",
        markerfacecolor="none",
        markeredgecolor="black",
        markeredgewidth=0.8,
        markersize=5.5,
        label=f"Known Sn–W occurrences (n={len(occurrences_xy)})",
    )
    ax.legend(
        handles=[legend_handle],
        loc="lower right",
        frameon=True,
        facecolor="white",
        edgecolor="#777777",
        framealpha=0.90,
        fontsize=8.8,
    )

    fig.text(
        0.5,
        0.025,
        f"Random forest trained on {len(occurrences_xy)} occurrences and "
        f"{N_BACKGROUND:,} background cells (≥{BUFFER_M / 1000:.0f} km exclusion buffer). "
        "Grey = outside valid evidence footprint.",
        ha="center",
        va="center",
        fontsize=8.5,
        color="#555555",
    )

    fig.savefig(out_png, dpi=200, facecolor="white", bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    t0 = time.time()
    print("=" * 72)
    print("Random forest tin-tungsten prospectivity analysis — Tasmania")
    print("=" * 72)

    gpkg_path = DATA_DIR / "sn_w_minoccs.gpkg"
    if not gpkg_path.exists():
        raise FileNotFoundError(f"Mineral occurrence GeoPackage not found: {gpkg_path}")

    print(f"\n[1/5] Loading occurrence points: {gpkg_path.name}")
    occurrences_xy = load_occurrences(gpkg_path)
    print(f"      Occurrences loaded: {len(occurrences_xy):,}")

    print("\n[2/5] Loading evidence rasters and building common valid mask...")
    stack, valid_mask, transform, profile, feature_names = load_evidence(DATA_DIR)
    print(f"      Rasters: {len(feature_names)} ({', '.join(feature_names)})")
    print(f"      Grid: {valid_mask.shape[1]} x {valid_mask.shape[0]} cells at "
          f"{abs(transform.a):.0f} m")
    print(f"      Common valid cells: {int(valid_mask.sum()):,}")

    print(
        f"\n[3/5] Sampling {len(occurrences_xy):,} positive occurrences and "
        f"{N_BACKGROUND:,} background cells (≥{BUFFER_M / 1000:.0f} km away)..."
    )
    x_pos, x_bg, occ_xy_valid, bg_xy = sample_positives_and_background(
        stack, valid_mask, transform, occurrences_xy, seed=RANDOM_STATE
    )
    x = np.concatenate([x_pos, x_bg], axis=0)
    y = np.concatenate(
        [np.ones(len(x_pos), dtype=np.int8), np.zeros(len(x_bg), dtype=np.int8)]
    )
    print(f"      Positive samples: {len(x_pos):,}")
    print(f"      Background samples: {len(x_bg):,}")
    print(f"      Feature matrix: {x.shape[0]:,} x {x.shape[1]}")

    print("\n[4/5] Evaluating random forest classifier...")
    metrics = evaluate_model(x, y, seed=RANDOM_STATE)
    print(f"      Hold-out test ROC AUC: {metrics['holdout_auc']:.4f} "
          f"(AP: {metrics['holdout_ap']:.4f}; n_test={metrics['n_test']})")
    print(f"      5-fold CV ROC AUC:     {metrics['cv_auc']:.4f} "
          f"(AP: {metrics['cv_ap']:.4f})")
    if metrics["cv_auc"] < 0.90 and metrics["holdout_auc"] < 0.90:
        raise RuntimeError(
            "Model did not meet the required 0.90 ROC-AUC threshold "
            f"(hold-out={metrics['holdout_auc']:.4f}, CV={metrics['cv_auc']:.4f})"
        )

    print("\n[5/5] Fitting final model and predicting all valid raster cells...")
    final_model = make_model(seed=RANDOM_STATE)
    final_model.fit(x, y)
    print(
        f"      Top feature importances: "
        + ", ".join(
            f"{name}={importance:.3f}"
            for name, importance in sorted(
                zip(feature_names, final_model.feature_importances_),
                key=lambda item: item[1],
                reverse=True,
            )
        )
    )

    x_valid = stack[valid_mask]
    prob_valid = predict_valid_cells(final_model, x_valid)
    prob_grid = np.full(valid_mask.shape, np.nan, dtype=np.float32)
    prob_grid[valid_mask] = prob_valid

    print("      Rendering final prospecting map...")
    save_prospectivity_map(
        prob_grid,
        valid_mask,
        transform,
        occ_xy_valid,
        metrics,
        OUT_PNG,
    )

    valid_probs = prob_valid[np.isfinite(prob_valid)]
    print(
        f"      Prospectivity range: {valid_probs.min():.4f} – {valid_probs.max():.4f}; "
        f"mean={valid_probs.mean():.4f}"
    )
    print(f"\nSaved map: {OUT_PNG}")
    print(f"Done in {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
