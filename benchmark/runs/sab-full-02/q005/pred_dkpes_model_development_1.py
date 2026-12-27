#!/usr/bin/env python3
"""
DKPES - Random Forest classifier for chemical signal inhibition
================================================================

Task
----
The DKPES dataset describes chemicals (steroid-sulfatase-like screening data)
by a set of 2-D pharmacophore/topological descriptors plus 3-D shape/color
similarity scores, together with a continuous experimental read-out,
``Signal-inhibition`` (fraction of inhibited enzyme, 0 - 1, higher = stronger
inhibition).

The experimental read-out has to be turned into a *binary* activity label
before a classifier can be trained, so this program

  1. chooses an appropriate binarisation threshold for ``Signal-inhibition``
     by repeated stratified cross-validation (CV) over all candidate cut-off
     values (mid-points between consecutive observed values) that keep both
     classes populated,
  2. tunes a small Random Forest (RF) hyper-parameter grid at the selected
     threshold,
  3. trains the final RF classifier on all labelled training compounds,
  4. converts the RF class probability into a prediction on the original
     ``Signal-inhibition`` scale (linear calibration fitted on out-of-fold
     probabilities) and
  5. writes the test-set predictions (compound index + predicted
     signal inhibition) to ``pred_results/dkpes_test_pred.csv``.

Usage
-----
    python pred_dkpes_model_development_1.py
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LinearRegression
from sklearn.metrics import (
    balanced_accuracy_score,
    mean_squared_error,
    roc_auc_score,
)
from sklearn.model_selection import RepeatedStratifiedKFold

warnings.filterwarnings("ignore")

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DATA_DIR = Path("benchmark") / "datasets" / "dkpes"
TRAIN_PATH = DATA_DIR / "dkpes_train.csv"
TEST_PATH = DATA_DIR / "dkpes_test.csv"
OUT_PATH = Path("pred_results") / "dkpes_test_pred.csv"

ID_COL = "index"
TARGET = "Signal-inhibition"

# Columns that are identifiers / free text and therefore not model features.
NON_FEATURES = {ID_COL, TARGET, "ShapeQuery"}

# A threshold is only admissible when both classes hold at least this fraction
# of the training set (avoids degenerate, wildly imbalanced binarisations).
MIN_CLASS_FRACTION = 0.25

# Cross-validation protocol (small data set -> repeated stratified K-fold).
N_SPLITS = 5
N_REPEATS = 3
CV_SEED = 42

# Random Forest settings.
SEARCH_TREES = 150          # cheap forest for the threshold / grid searches
HYPERPARAM_GRID = [
    {"max_features": mf, "min_samples_leaf": msl, "max_depth": md}
    for mf in ("sqrt", 0.4)
    for msl in (1, 2)
    for md in (None, 4)
]
FINAL_PARAMS = {
    "n_estimators": 500,
    "max_features": "sqrt",
    "min_samples_leaf": 1,
    "max_depth": None,
    "random_state": CV_SEED,
    "n_jobs": 1,
}


# --------------------------------------------------------------------------- #
# Data handling
# --------------------------------------------------------------------------- #
def load_data():
    """Read the DKPES training/test tables and return (X, y, X_test, test_index)."""
    train = pd.read_csv(TRAIN_PATH)
    test = pd.read_csv(TEST_PATH)

    feature_cols = [c for c in train.columns if c not in NON_FEATURES]
    # keep only columns that are also present in the test table, in fixed order
    feature_cols = [c for c in feature_cols if c in test.columns]

    X = train[feature_cols].to_numpy(dtype=float)
    y = train[TARGET].to_numpy(dtype=float)
    X_test = test[feature_cols].to_numpy(dtype=float)
    test_index = test[ID_COL].astype(str).to_numpy()

    # sanity checks: no missing values, all features numeric
    assert not np.isnan(X).any(), "training features contain missing values"
    assert not np.isnan(X_test).any(), "test features contain missing values"
    assert not np.isnan(y).any(), "training target contains missing values"

    print(f"[data] training compounds : {X.shape[0]}  ({X.shape[1]} features)")
    print(f"[data] test compounds     : {X_test.shape[0]}")
    print(f"[data] target '{TARGET}': min={y.min():.3f} median={np.median(y):.3f} "
          f"mean={y.mean():.3f} max={y.max():.3f}")
    return X, y, X_test, test_index, feature_cols


# --------------------------------------------------------------------------- #
# Cross-validated evaluation helpers
# --------------------------------------------------------------------------- #
def oof_probabilities(params, X, yb, n_repeats=N_REPEATS, seed=CV_SEED):
    """
    Repeated stratified K-fold out-of-fold probability of the positive class.

    Returns an array of shape (n_repeats, n_samples): for every repeat the
    five fold predictions are averaged so that each repeat yields a complete
    out-of-fold prediction vector for all training compounds.
    """
    cv = RepeatedStratifiedKFold(n_splits=N_SPLITS, n_repeats=n_repeats,
                                 random_state=seed)
    fold_preds = []
    for tr_idx, te_idx in cv.split(X, yb):
        model = RandomForestClassifier(**params)
        model.fit(X[tr_idx], yb[tr_idx])
        p = np.full(len(yb), np.nan)
        p[te_idx] = model.predict_proba(X[te_idx])[:, 1]
        fold_preds.append(p)
    P = np.array(fold_preds)
    return np.array([np.nanmean(P[r * N_SPLITS:(r + 1) * N_SPLITS], axis=0)
                     for r in range(n_repeats)])


def evaluate(params, X, y, yb, n_repeats=N_REPEATS, seed=CV_SEED):
    """
    Cross-validated quality of a binarisation + Random Forest combination.

    Reported metrics (mean over CV repeats):
      auc    ROC-AUC of the predicted probability for the binary label,
      bacc   balanced accuracy at the 0.5 probability cut-off,
      spear  Spearman correlation between the probability and the continuous
             signal-inhibition value (ranking quality of the prediction),
      r2/rmse  quality of the calibrated prediction on the original scale.
    """
    reps = oof_probabilities(params, X, yb, n_repeats=n_repeats, seed=seed)
    aucs, baccs, spears, rmses = [], [], [], []
    for p in reps:
        aucs.append(roc_auc_score(yb, p))
        baccs.append(balanced_accuracy_score(yb, (p >= 0.5).astype(int)))
        spears.append(spearmanr(p, y).statistic)
        # leave-one-fold-out linear calibration probability -> signal inhibition
        lin = LinearRegression().fit(p.reshape(-1, 1), y)
        pred = np.clip(lin.predict(p.reshape(-1, 1)), 0.0, 1.0)
        rmses.append(mean_squared_error(y, pred) ** 0.5)
    metrics = {
        "auc": float(np.mean(aucs)),
        "bacc": float(np.mean(baccs)),
        "spearman": float(np.nanmean(spears)),
        "rmse": float(np.mean(rmses)),
    }
    # composite score: a good cut-off must separate the two classes well AND
    # preserve the ranking of the underlying continuous read-out.
    metrics["score"] = metrics["auc"] + metrics["bacc"] + metrics["spearman"]
    return metrics


# --------------------------------------------------------------------------- #
# Step 1 - threshold selection for the binary labels
# --------------------------------------------------------------------------- #
def candidate_thresholds(y):
    """Mid-points between consecutive observed target values (admissible only)."""
    values = np.sort(np.unique(y))
    mids = (values[:-1] + values[1:]) / 2.0
    n = len(y)
    min_count = int(np.ceil(MIN_CLASS_FRACTION * n))
    out = []
    for t in mids:
        n_pos = int((y > t).sum())
        if min_count <= n_pos <= n - min_count:
            out.append(float(t))
    return out


def select_threshold(X, y):
    """Pick the binarisation threshold with the best cross-validated score."""
    candidates = candidate_thresholds(y)
    print(f"\n[step 1] searching {len(candidates)} candidate thresholds "
          f"(mid-points between observed values, both classes >= "
          f"{MIN_CLASS_FRACTION:.0%} of the data)")

    base = {"n_estimators": SEARCH_TREES, "max_features": "sqrt",
            "min_samples_leaf": 1, "max_depth": None,
            "random_state": CV_SEED, "n_jobs": 1}

    records = []
    for t in candidates:
        yb = (y > t).astype(int)
        m = evaluate(base, X, y, yb)
        records.append({"threshold": t, "n_positive": int(yb.sum()),
                        "n_negative": int((1 - yb).sum()), **m})

    table = pd.DataFrame(records).sort_values("score", ascending=False)
    pd.set_option("display.width", 160)
    print(table.head(10).to_string(
        index=False,
        float_format=lambda v: f"{v:.3f}" if isinstance(v, float) else str(v)))

    best = table.iloc[0]
    threshold = float(best["threshold"])
    n_pos = int(best["n_positive"])
    print(f"[step 1] selected threshold = {threshold:.4f} "
          f"(inhibition > {threshold:.4f} -> active; "
          f"{n_pos} active / {len(y) - n_pos} inactive)")
    return threshold, table


# --------------------------------------------------------------------------- #
# Step 2 - Random Forest hyper-parameter selection at the chosen threshold
# --------------------------------------------------------------------------- #
def select_hyperparameters(X, y, threshold):
    """Grid search over a small, capacity-limited RF grid."""
    yb = (y > threshold).astype(int)
    print(f"\n[step 2] tuning Random Forest on {len(HYPERPARAM_GRID)} "
          f"hyper-parameter combinations")
    records = []
    for grid in HYPERPARAM_GRID:
        params = {"n_estimators": SEARCH_TREES, "random_state": CV_SEED,
                  "n_jobs": 1, **grid}
        m = evaluate(params, X, y, yb)
        records.append({**grid, "max_depth": str(grid["max_depth"]), **m})
    table = pd.DataFrame(records).sort_values("score", ascending=False)
    print(table.to_string(index=False,
                          float_format=lambda v: f"{v:.3f}" if isinstance(v, float) else str(v)))
    best = table.iloc[0]
    chosen = {
        "max_features": best["max_features"] if isinstance(best["max_features"], str)
        else float(best["max_features"]),
        "min_samples_leaf": int(best["min_samples_leaf"]),
        "max_depth": None if best["max_depth"] == "None" else int(best["max_depth"]),
    }
    print(f"[step 2] selected hyper-parameters: {chosen}")
    return chosen


# --------------------------------------------------------------------------- #
# Step 3/4 - final model, calibration and prediction
# --------------------------------------------------------------------------- #
def fit_final_model(X, y, threshold, hyperparams):
    """
    Train the final classifier on all training compounds and fit a linear
    calibration that maps the RF class probability onto the continuous
    signal-inhibition scale (fitted on out-of-fold probabilities).
    """
    yb = (y > threshold).astype(int)
    params = {**FINAL_PARAMS, **hyperparams}

    print(f"\n[step 3] training final Random Forest "
          f"({params['n_estimators']} trees) on all {len(y)} compounds")
    model = RandomForestClassifier(**params)
    model.fit(X, yb)

    # out-of-fold probabilities -> calibration of probability to the real scale
    oof = oof_probabilities({**params, "n_estimators": SEARCH_TREES}, X, yb,
                            n_repeats=N_REPEATS, seed=CV_SEED).mean(axis=0)
    calibrator = LinearRegression().fit(oof.reshape(-1, 1), y)
    print(f"[step 3] calibration: signal_inhibition = "
          f"{calibrator.coef_[0]:.4f} * p(active) + {calibrator.intercept_:.4f}")

    oof_cal = np.clip(calibrator.predict(oof.reshape(-1, 1)), 0.0, 1.0)
    print(f"[step 3] out-of-fold quality (continuous scale): "
          f"spearman={spearmanr(oof, y).statistic:.3f}  "
          f"pearson={np.corrcoef(oof, y)[0, 1]:.3f}  "
          f"rmse={mean_squared_error(y, oof_cal) ** 0.5:.3f}  "
          f"(baseline rmse={mean_squared_error(y, np.full_like(y, y.mean())) ** 0.5:.3f})")
    return model, calibrator, oof, oof_cal


def predict(model, calibrator, X_test, threshold, test_index):
    """Predict signal inhibition for the test compounds and save the CSV."""
    proba = model.predict_proba(X_test)[:, 1]
    pred = np.clip(calibrator.predict(proba.reshape(-1, 1)), 0.0, 1.0)

    out = pd.DataFrame({ID_COL: test_index, TARGET: pred})
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False)

    print(f"\n[step 4] test predictions written to {OUT_PATH}")
    print("        labels would be active for predicted inhibition > "
          f"{threshold:.4f} (n={(pred > threshold).sum()}/{len(pred)})")
    print(out.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    return out


def main():
    print("=" * 78)
    print("DKPES - Random Forest classification of chemical signal inhibition")
    print("=" * 78)

    X, y, X_test, test_index, feature_cols = load_data()
    print(f"[data] features used: {feature_cols}")

    threshold, _ = select_threshold(X, y)
    hyperparams = select_hyperparameters(X, y, threshold)
    model, calibrator, _, _ = fit_final_model(X, y, threshold, hyperparams)
    out = predict(model, calibrator, X_test, threshold, test_index)

    assert len(out) == len(X_test), "prediction output size mismatch"
    assert out[TARGET].notna().all(), "missing predictions"
    print("\nDone.")


if __name__ == "__main__":
    main()
