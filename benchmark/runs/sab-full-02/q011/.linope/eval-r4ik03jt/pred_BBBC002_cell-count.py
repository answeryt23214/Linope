#!/usr/bin/env python3
"""Cell counting model for BBBC002 (Drosophila KC167 cells, DAPI nuclei).

Usage
-----
    python pred_BBBC002_cell-count.py
    python pred_BBBC002_cell-count.py --data-root benchmark/datasets/BBBC002 \
                                     --out pred_results/cell-count_pred.csv

Method
------
1.  Training data: 40 DAPI TIF tiles + the two human counts per tile.  The
    regression target is the mean of the two human counts (the two counters
    disagree by 3.4 cells on average, which is the practical noise floor).
2.  Per image ~75 features are extracted with plain numpy/scipy:
      * multi-scale peak counts: background removal (grey opening), Gaussian
        smoothing (sigma = 1.5 .. 3.0) and local-maximum counting for a grid of
        minimum separations (7 .. 17 px) and noise-relative thresholds.  These
        behave like a matched-filter nucleus detector and adapt from sparse
        (~10 cells) to crowded (~180 cells) fields of view.
      * foreground mask statistics: Otsu threshold, number of connected
        components for several minimum object areas, area fraction, integrated
        intensity above background, object size statistics.
      * distance-transform peak counts (size-filtered watershed markers).
      * global intensity statistics and a robust background-noise estimate.
3.  Model: ensemble trained on log1p(count) and blended
       0.60 * Ridge (alpha=8, log1p features + acquisition-series one-hot)
     + 0.10 * GradientBoosting (depth 2)
     + 0.30 * ExtraTrees (500 trees, min_samples_leaf=2)
    Hyper-parameters / blend weights were chosen by leave-one-out
    cross-validation on the training split (LOO MAE ~3.2 cells).
4.  The 10 test images are scored and the predictions are written to
    pred_results/cell-count_pred.csv as a single column "count".
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd
from PIL import Image
from scipy import ndimage as ndi
from sklearn.ensemble import ExtraTreesRegressor, GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import LeaveOneOut

# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #
IMAGE_SUBDIR = "drosophila_kc167_1_images"
COUNTS_FILE = "BBBC002_v1_counts.txt"
DEFAULT_DATA_ROOT = os.path.join("benchmark", "datasets", "BBBC002")
DEFAULT_OUT = os.path.join("pred_results", "cell-count_pred.csv")

SIGMAS = (1.5, 2.0, 2.5, 3.0)
MIN_DISTANCES = (7, 9, 11, 13, 15, 17)
THRESHOLD_MULTS = (10.0, 20.0)
MIN_OBJECT_AREAS = (10, 30, 60, 120)
DIST_MIN_DISTANCES = (5, 7, 9)
DIST_MIN_RADII = (2.0, 3.5)

RIDGE_ALPHA = 8.0
BLEND_WEIGHTS = {"ridge": 0.60, "gb": 0.10, "et": 0.30}
RANDOM_STATE = 0


# --------------------------------------------------------------------------- #
# image loading / feature extraction
# --------------------------------------------------------------------------- #
def load_image(path: str) -> np.ndarray:
    """Read a (palettised / 8-bit) TIFF tile as a float grayscale array."""
    with Image.open(path) as im:
        if im.mode not in ("L", "I", "I;16", "F"):
            im = im.convert("L")
        arr = np.asarray(im)
    if arr.ndim == 3:  # safety net for RGB(A) tiles
        arr = arr[..., :3].mean(axis=2)
    return arr.astype(np.float64)


def otsu_threshold(img: np.ndarray, nbins: int = 256) -> float:
    """Classic Otsu threshold computed on a histogram."""
    v = img.ravel()
    lo, hi = float(v.min()), float(v.max())
    if hi <= lo:
        return hi
    hist, edges = np.histogram(v, bins=nbins, range=(lo, hi))
    hist = hist.astype(np.float64)
    centers = 0.5 * (edges[:-1] + edges[1:])
    w0 = np.cumsum(hist)
    w1 = hist.sum() - w0
    m0 = np.cumsum(hist * centers)
    m1 = (hist * centers).sum() - m0
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m0 / w0 - m1 / w1) ** 2 * w0 * w1
    between = np.nan_to_num(between)
    return float(centers[int(np.argmax(between))])


def extract_features(img: np.ndarray) -> dict:
    """Feature vector describing how many nuclei the tile contains."""
    f: dict[str, float] = {}

    # ---- background removal -------------------------------------------------
    background = ndi.grey_opening(img, size=(31, 31))
    sub = np.clip(img - background, 0.0, None)          # nuclei signal only
    noise = 1.4826 * np.median(np.abs(sub - np.median(sub))) + 1e-6

    f["noise"] = float(noise)
    f["bg_mean"] = float(background.mean())
    f["bg_max"] = float(background.max())
    f["img_max"] = float(img.max())
    f["img_mean"] = float(img.mean())
    f["img_p99"] = float(np.percentile(img, 99))
    f["img_p999"] = float(np.percentile(img, 99.9))

    # ---- multi-scale peak counts (nucleus detector) ------------------------
    for sigma in SIGMAS:
        smooth = ndi.gaussian_filter(sub, sigma)
        for md in MIN_DISTANCES:
            is_peak = smooth == ndi.maximum_filter(smooth, size=2 * md + 1)
            for tmul in THRESHOLD_MULTS:
                thr = max(tmul * noise, 8.0)
                f[f"pk_s{sigma}_m{md}_t{int(tmul)}"] = float(
                    np.count_nonzero(is_peak & (smooth > thr))
                )

    # ---- foreground mask statistics ----------------------------------------
    smooth15 = ndi.gaussian_filter(sub, 1.5)
    thr_otsu = otsu_threshold(smooth15)
    mask = smooth15 > max(thr_otsu, 4.0 * noise)
    labels, n_obj = ndi.label(mask)
    areas = np.bincount(labels.ravel())[1:] if n_obj else np.empty(0)

    f["otsu"] = float(thr_otsu)
    f["area_frac"] = float(mask.mean())
    f["n_obj"] = float(n_obj)
    f["int_total"] = float(sub[mask].sum())
    f["int_total_norm"] = float(sub[mask].sum() / max(noise, 1e-6))
    for amin in MIN_OBJECT_AREAS:
        f[f"n_obj_area{amin}"] = float(np.count_nonzero(areas >= amin))
    if n_obj:
        big = areas[areas >= 20]
        f["obj_med_area"] = float(np.median(areas))
        f["obj_mean_area"] = float(areas.mean())
        f["obj_max_area"] = float(areas.max())
        f["area_est"] = float(mask.sum() / max(np.median(big) if big.size else 1.0, 1.0))
    else:
        f["obj_med_area"] = 0.0
        f["obj_mean_area"] = 0.0
        f["obj_max_area"] = 0.0
        f["area_est"] = 0.0

    # ---- distance-transform (size filtered) markers ------------------------
    dist = ndi.distance_transform_edt(mask)
    f["dist_max"] = float(dist.max())
    for md in DIST_MIN_DISTANCES:
        is_peak = (dist == ndi.maximum_filter(dist, size=2 * md + 1)) & (dist > 0)
        for rmin in DIST_MIN_RADII:
            f[f"dp_m{md}_r{rmin}"] = float(np.count_nonzero(is_peak & (dist >= rmin)))

    return f


# --------------------------------------------------------------------------- #
# data handling
# --------------------------------------------------------------------------- #
def resolve_root(root: str) -> str:
    """Accept the dataset root given relative to cwd or to this script."""
    candidates = [
        root,
        os.path.join(os.path.dirname(os.path.abspath(__file__)), root),
    ]
    for c in candidates:
        if os.path.isdir(c):
            return c
    raise FileNotFoundError(f"dataset root not found: {root}")


def read_counts(path: str) -> pd.DataFrame:
    """Parse BBBC002_v1_counts.txt -> name, count_1, count_2, target."""
    rows = []
    with open(path, "r") as fh:
        fh.readline()  # header
        for line in fh:
            parts = line.strip().split("\t")
            if len(parts) < 3:
                continue
            rows.append((parts[0].strip(), float(parts[1]), float(parts[2])))
    df = pd.DataFrame(rows, columns=["name", "count_1", "count_2"])
    df["target"] = 0.5 * (df["count_1"] + df["count_2"])
    return df


def series_of(name: str) -> str:
    """Acquisition / RNAi series encoded in the file name, e.g. 'mad2'."""
    return name.split("_")[1] if "_" in name else "unknown"


def build_split(split_dir: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    counts = read_counts(os.path.join(split_dir, COUNTS_FILE))
    img_dir = os.path.join(split_dir, IMAGE_SUBDIR)
    rows = []
    for name in counts["name"]:
        path = os.path.join(img_dir, name + ".TIF")
        if not os.path.isfile(path):
            path = os.path.join(img_dir, name + ".tif")
        feats = extract_features(load_image(path))
        feats["name"] = name
        rows.append(feats)
    feats_df = pd.DataFrame(rows).merge(counts, on="name", how="left")
    feats_df["series"] = feats_df["name"].map(series_of)
    return feats_df, counts


def design_matrix(feat_df: pd.DataFrame, feature_cols: list[str], series_cols: list[str]):
    """log1p(features) plus one-hot acquisition series."""
    X = np.log1p(feat_df[feature_cols].to_numpy(dtype=np.float64))
    dummies = np.zeros((len(feat_df), len(series_cols)), dtype=np.float64)
    index = {s: i for i, s in enumerate(series_cols)}
    for row, s in enumerate(feat_df["series"]):
        if s in index:
            dummies[row, index[s]] = 1.0
    return np.hstack([X, dummies])


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
def fit_predict(X_train, y_train, X_pred) -> dict[str, np.ndarray]:
    """Fit the three base models on log1p(count) and return their predictions."""
    y_log = np.log1p(y_train)

    mu = X_train.mean(axis=0)
    sd = X_train.std(axis=0) + 1e-9
    ridge = Ridge(alpha=RIDGE_ALPHA).fit((X_train - mu) / sd, y_log)
    pred_ridge = np.expm1(ridge.predict((X_pred - mu) / sd))

    gb = GradientBoostingRegressor(
        n_estimators=400,
        max_depth=2,
        learning_rate=0.05,
        subsample=0.8,
        random_state=RANDOM_STATE,
    ).fit(X_train, y_log)
    pred_gb = np.expm1(gb.predict(X_pred))

    et = ExtraTreesRegressor(
        n_estimators=500,
        min_samples_leaf=2,
        random_state=RANDOM_STATE,
        n_jobs=-1,
    ).fit(X_train, y_log)
    pred_et = np.expm1(et.predict(X_pred))

    blended = (
        BLEND_WEIGHTS["ridge"] * pred_ridge
        + BLEND_WEIGHTS["gb"] * pred_gb
        + BLEND_WEIGHTS["et"] * pred_et
    )
    return {"ridge": pred_ridge, "gb": pred_gb, "et": pred_et, "blend": np.clip(blended, 0.0, None)}


def leave_one_out_cv(X: np.ndarray, y: np.ndarray) -> dict[str, float]:
    """Leave-one-out estimate of the accuracy on the training split."""
    preds = {k: np.zeros_like(y) for k in ("ridge", "gb", "et", "blend")}
    for train_idx, test_idx in LeaveOneOut().split(X):
        out = fit_predict(X[train_idx], y[train_idx], X[test_idx])
        for key in preds:
            preds[key][test_idx] = out[key]
    metrics = {}
    for key, p in preds.items():
        metrics[f"{key}_mae"] = float(np.abs(p - y).mean())
        metrics[f"{key}_rmse"] = float(np.sqrt(((p - y) ** 2).mean()))
    return metrics


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="BBBC002 cell counting")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--no-cv", action="store_true", help="skip the LOO cross-validation report")
    args = parser.parse_args(argv)

    root = resolve_root(args.data_root)
    train_df, train_counts = build_split(os.path.join(root, "train"))
    test_df, test_counts = build_split(os.path.join(root, "test"))

    feature_cols = [
        c for c in train_df.columns
        if c not in ("name", "series", "count_1", "count_2", "target")
    ]
    series_cols = sorted(train_df["series"].unique())

    X_train = design_matrix(train_df, feature_cols, series_cols)
    y_train = train_df["target"].to_numpy(dtype=np.float64)
    X_test = design_matrix(test_df, feature_cols, series_cols)

    print(f"training images : {len(train_df)}   features: {X_train.shape[1]}")
    print(f"test images     : {len(test_df)}")
    print(
        "human counter disagreement (mean |c1-c2|): %.2f cells"
        % np.abs(train_counts["count_1"] - train_counts["count_2"]).mean()
    )

    if not args.no_cv:
        metrics = leave_one_out_cv(X_train, y_train)
        print("leave-one-out CV on the training split:")
        for key in ("ridge", "gb", "et", "blend"):
            print(
                "  %-5s MAE = %6.3f cells   RMSE = %6.3f cells"
                % (key, metrics[f"{key}_mae"], metrics[f"{key}_rmse"])
            )

    out = fit_predict(X_train, y_train, X_test)
    predictions = np.clip(out["blend"], 0.0, None)

    result = pd.DataFrame({"count": np.round(predictions, 1)})
    out_path = args.out
    out_dir = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(out_dir, exist_ok=True)
    result.to_csv(out_path, index=False)

    preview = pd.DataFrame(
        {
            "file name": test_df["name"],
            "series": test_df["series"],
            "count": result["count"],
        }
    )
    print("\ntest predictions:")
    print(preview.to_string(index=False))
    print(f"\nwrote {len(result)} rows x 1 column ('count') to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
