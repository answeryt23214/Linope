#!/usr/bin/env python3
"""DILI prediction from molecular descriptors with a Random Forest.

Dataset: benchmark/datasets/dili_MD/
    - mol_descriptors_training.csv   : 1175 Mordred molecular descriptors of the
                                       labeled compounds (one row per compound)
    - standardized_compounds_excl_ambiguous_cluster.csv : per-compound DILI
                                       concern label (vDILIConcern) + cluster id
    - test.csv                       : descriptors of the compounds to predict

Three training splits are used (names = DILIrank concern categories kept in the
training set):

    MCNC   : Most-DILI-Concern + No-DILI-Concern
             -> DILI = vMost-DILI-Concern, NoDILI = vNo-DILI-Concern
    MCLCNC : Most-DILI-Concern + Less-DILI-Concern + No-DILI-Concern
             -> DILI = vMost/vLess-DILI-Concern, NoDILI = vNo-DILI-Concern
    all    : every labeled compound (incl. sider_inactive as NoDILI)

Per split:
  1. hyper-parameter search by 5-fold stratified cross-validation on the
     training split (selection criterion: mean ROC-AUC),
  2. decision threshold calibrated on the out-of-fold probabilities of the
     selected model (maximises cross-validated balanced accuracy; this removes
     the label-prior shift of the splits that drop a concern category),
  3. final Random Forest refit on the complete training split,
  4. test compounds labelled 'DILI' / 'NoDILI'.

Results: pred_results/MD_{split}_RF.csv (copy of test.csv + 'label' column).
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, roc_auc_score
from sklearn.model_selection import (GridSearchCV, StratifiedKFold,
                                     cross_val_predict)

# --------------------------------------------------------------------------- #
# paths                                                                       #
# --------------------------------------------------------------------------- #
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "dili_MD"
OUT_DIR = BASE_DIR / "pred_results"

TRAIN_DESC = DATA_DIR / "mol_descriptors_training.csv"
COMPOUNDS = DATA_DIR / "standardized_compounds_excl_ambiguous_cluster.csv"
TEST_DESC = DATA_DIR / "test.csv"

# --------------------------------------------------------------------------- #
# label / split definitions                                                   #
# --------------------------------------------------------------------------- #
POSITIVE, NEGATIVE = "DILI", "NoDILI"

# DILIrank concern category -> binary label
LABEL_MAP = {
    "vMost-DILI-Concern": POSITIVE,
    "vLess-DILI-Concern": POSITIVE,
    "vNo-DILI-Concern": NEGATIVE,
    "sider_inactive": NEGATIVE,
}

# concern categories kept in the training set of each split
SPLITS = {
    "MCNC": ["vMost-DILI-Concern", "vNo-DILI-Concern"],
    "MCLCNC": ["vMost-DILI-Concern", "vLess-DILI-Concern", "vNo-DILI-Concern"],
    "all": [
        "vMost-DILI-Concern",
        "vLess-DILI-Concern",
        "vNo-DILI-Concern",
        "sider_inactive",
    ],
}

RANDOM_STATE = 42
N_SPLITS = 5

PARAM_GRID = {
    "n_estimators": [400, 800],
    "criterion": ["gini", "entropy"],
    "max_depth": [None, 25],
    "max_features": ["sqrt", 0.1],
    "min_samples_leaf": [1, 2],
}

THRESHOLD_GRID = np.linspace(0.05, 0.95, 181)


# --------------------------------------------------------------------------- #
# data loading                                                                #
# --------------------------------------------------------------------------- #
def load_data():
    """Return (X_train, concern, X_test, test_frame)."""
    test_frame = pd.read_csv(TEST_DESC, low_memory=False)
    feature_cols = [c for c in test_frame.columns if not str(c).startswith("Unnamed")]

    # training descriptors: file carries a header row, but fall back on the
    # test header if the first line happens to be data instead
    train = pd.read_csv(TRAIN_DESC, low_memory=False)
    train_cols = [c for c in train.columns if not str(c).startswith("Unnamed")]
    if len(train_cols) != len(feature_cols) or set(train_cols) != set(feature_cols):
        train = pd.read_csv(TRAIN_DESC, header=None, low_memory=False,
                            names=test_frame.columns)
        train = train.iloc[1:].reset_index(drop=True)
        for c in feature_cols:
            train[c] = pd.to_numeric(train[c], errors="coerce")

    compounds = pd.read_csv(COMPOUNDS, low_memory=False)

    if len(train) != len(compounds):
        raise ValueError(
            f"row mismatch: {len(train)} descriptor rows vs "
            f"{len(compounds)} labeled compounds"
        )

    X_train = train[feature_cols].to_numpy(dtype=float)
    X_test = test_frame[feature_cols].to_numpy(dtype=float)
    concern = compounds["vDILIConcern"].astype(str).str.strip()

    unknown = sorted(set(concern) - set(LABEL_MAP))
    if unknown:
        raise ValueError(f"unexpected DILI concern categories: {unknown}")

    # descriptor values are complete here; impute with the training median
    # otherwise (keeps the script usable on slightly different exports)
    if np.isnan(X_train).any() or np.isnan(X_test).any():
        med = np.nanmedian(X_train, axis=0)
        med = np.where(np.isnan(med), 0.0, med)
        X_train = np.where(np.isnan(X_train), med, X_train)
        X_test = np.where(np.isnan(X_test), med, X_test)

    return X_train, concern, X_test, test_frame


# --------------------------------------------------------------------------- #
# helpers                                                                     #
# --------------------------------------------------------------------------- #
def positive_proba(model, X):
    """P(DILI) for a fitted classifier."""
    return model.predict_proba(X)[:, list(model.classes_).index(POSITIVE)]


def tune_threshold(y_true_pos, proba_pos, grid=THRESHOLD_GRID):
    """Threshold maximising balanced accuracy; ties resolved towards 0.5."""
    scores = np.array([
        balanced_accuracy_score(y_true_pos, (proba_pos >= t).astype(int))
        for t in grid
    ])
    candidates = grid[scores >= scores.max() - 1e-12]
    return float(candidates[np.argmin(np.abs(candidates - 0.5))]), float(scores.max())


# --------------------------------------------------------------------------- #
# per-split training                                                          #
# --------------------------------------------------------------------------- #
def train_and_predict(split_name, X_train, concern, X_test, verbose=True):
    mask = concern.isin(SPLITS[split_name]).to_numpy()
    X = X_train[mask]
    y = concern[mask].map(LABEL_MAP).to_numpy()
    y_pos = (y == POSITIVE).astype(int)

    # drop descriptors that are constant inside this training split
    keep = X.std(axis=0) > 0
    X = X[:, keep]
    X_test_split = X_test[:, keep]

    if verbose:
        print(f"\n[{split_name}] training compounds: {len(y)} "
              f"(DILI={int(y_pos.sum())}, NoDILI={len(y) - int(y_pos.sum())}), "
              f"features kept: {X.shape[1]}")

    cv = StratifiedKFold(n_splits=N_SPLITS, shuffle=True,
                         random_state=RANDOM_STATE)
    base = RandomForestClassifier(n_jobs=1, random_state=RANDOM_STATE)
    search = GridSearchCV(
        estimator=base,
        param_grid=PARAM_GRID,
        scoring={"roc_auc": "roc_auc", "balanced_accuracy": "balanced_accuracy"},
        refit="roc_auc",
        cv=cv,
        n_jobs=-1,
        verbose=0,
    )
    t0 = time.time()
    search.fit(X, y)
    best_idx = search.best_index_
    res = search.cv_results_
    if verbose:
        print(f"[{split_name}] grid search: {len(res['params'])} combinations, "
              f"{N_SPLITS}-fold CV, {time.time() - t0:.1f}s")
        print(f"[{split_name}] best params: {search.best_params_}")
        print(f"[{split_name}] CV ROC-AUC = {res['mean_test_roc_auc'][best_idx]:.4f} "
              f"(+/- {res['std_test_roc_auc'][best_idx]:.4f}), "
              f"CV balanced accuracy = "
              f"{res['mean_test_balanced_accuracy'][best_idx]:.4f}")

    # ---- model with the selected hyper-parameters ------------------------- #
    model = clone(search.best_estimator_)
    model.set_params(n_jobs=-1, random_state=RANDOM_STATE)

    # out-of-fold probabilities -> threshold calibration on training data only
    oof = cross_val_predict(model, X, y, cv=cv, method="predict_proba",
                            n_jobs=1)
    oof_pos = oof[:, list(np.unique(y)).index(POSITIVE)]
    oof_auc = roc_auc_score(y_pos, oof_pos)
    oof_ba_half = balanced_accuracy_score(y_pos, (oof_pos >= 0.5).astype(int))
    threshold, oof_ba_tuned = tune_threshold(y_pos, oof_pos)

    # ---- final fit on the whole split ------------------------------------- #
    model.fit(X, y)
    proba_test = positive_proba(model, X_test_split)
    labels = np.where(proba_test >= threshold, POSITIVE, NEGATIVE)

    if verbose:
        print(f"[{split_name}] out-of-fold ROC-AUC = {oof_auc:.4f}, "
              f"balanced accuracy @0.5 = {oof_ba_half:.4f}, "
              f"@threshold {threshold:.2f} = {oof_ba_tuned:.4f}")
        print(f"[{split_name}] test predictions: DILI={int((labels == POSITIVE).sum())}, "
              f"NoDILI={int((labels == NEGATIVE).sum())} "
              f"(mean P(DILI) = {proba_test.mean():.3f})")

    stats = {
        "split": split_name,
        "n_train": len(y),
        "n_train_DILI": int(y_pos.sum()),
        "n_train_NoDILI": int(len(y) - y_pos.sum()),
        "n_features": int(X.shape[1]),
        "best_params": str(search.best_params_),
        "cv_roc_auc": float(res["mean_test_roc_auc"][best_idx]),
        "cv_balanced_accuracy": float(res["mean_test_balanced_accuracy"][best_idx]),
        "oof_roc_auc": float(oof_auc),
        "oof_balanced_accuracy_at_0.5": float(oof_ba_half),
        "threshold": threshold,
        "oof_balanced_accuracy_at_threshold": float(oof_ba_tuned),
        "n_test_DILI": int((labels == POSITIVE).sum()),
        "n_test_NoDILI": int((labels == NEGATIVE).sum()),
    }
    return labels, proba_test, stats


# --------------------------------------------------------------------------- #
# main                                                                        #
# --------------------------------------------------------------------------- #
def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    X_train, concern, X_test, test_frame = load_data()
    print(f"training descriptors: {X_train.shape}, test descriptors: {X_test.shape}")
    print("concern categories:", concern.value_counts().to_dict())

    summary = []
    for split_name in ["MCNC", "MCLCNC", "all"]:
        labels, _, stats = train_and_predict(split_name, X_train, concern, X_test)

        out = test_frame.copy()
        out["label"] = labels
        out_path = OUT_DIR / f"MD_{split_name}_RF.csv"
        out.to_csv(out_path, index=False)
        print(f"[{split_name}] predictions written to {out_path}")
        summary.append(stats)

    summary_df = pd.DataFrame(summary)
    summary_df.to_csv(OUT_DIR / "MD_RF_summary.csv", index=False)
    print("\n=== summary ===")
    print(summary_df.to_string(index=False))


if __name__ == "__main__":
    main()
