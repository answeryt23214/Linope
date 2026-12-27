#!/usr/bin/env python3
"""
Train K-nearest-neighbor models on the DILI molecular-descriptor dataset.

For each label-defined training split (MCNC, MCLCNC and all), the script
performs a cross-validated hyperparameter search over KNN settings and writes
test-set predictions to pred_results/MD_{split}_KNN.csv with a 'label' column
containing 'DILI' or 'NoDILI'.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import balanced_accuracy_score
from sklearn.model_selection import GridSearchCV, StratifiedKFold, cross_val_predict
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "dili_MD"
OUT_DIR = ROOT / "pred_results"

TRAIN_FEATURES = DATA_DIR / "mol_descriptors_training.csv"
TRAIN_META = DATA_DIR / "standardized_compounds_excl_ambiguous_cluster.csv"
TEST_FEATURES = DATA_DIR / "test.csv"

# Training-split definitions based on DILI concern categories.
SPLITS = {
    # Most-DILI-Concern vs No-DILI-Concern
    "MCNC": (
        {"vMost-DILI-Concern"},
        {"vNo-DILI-Concern"},
    ),
    # Most-DILI-Concern + Less-DILI-Concern vs No-DILI-Concern
    "MCLCNC": (
        {"vMost-DILI-Concern", "vLess-DILI-Concern"},
        {"vNo-DILI-Concern"},
    ),
    # All training compounds: DILI concern vs no DILI concern
    "all": (
        {"vMost-DILI-Concern", "vLess-DILI-Concern"},
        {"vNo-DILI-Concern", "sider_inactive"},
    ),
}


def load_features(path: Path) -> pd.DataFrame:
    """Read descriptor CSV and drop the leading unnamed index column."""
    df = pd.read_csv(path)
    if df.columns[0].startswith("Unnamed:"):
        df = df.iloc[:, 1:]
    return df


def build_split(
    features: pd.DataFrame, concern: pd.Series, positive: set, negative: set
) -> tuple[np.ndarray, np.ndarray]:
    """Return (X, y) for compounds whose labels belong to positive/negative."""
    pos_mask = concern.isin(positive)
    neg_mask = concern.isin(negative)
    mask = pos_mask | neg_mask
    X = features.loc[mask].to_numpy(dtype=float)
    y = pos_mask.loc[mask].astype(int).to_numpy()
    return X, y


def train_and_predict(
    X_train: np.ndarray, y_train: np.ndarray, X_test: np.ndarray
) -> tuple[np.ndarray, float, dict]:
    """Run cross-validated KNN hyperparameter search, fit, and predict."""
    pipeline = Pipeline(
        [
            ("scaler", StandardScaler()),
            ("knn", KNeighborsClassifier()),
        ]
    )

    param_grid = {
        "knn__n_neighbors": [3, 5, 7, 9, 11, 15, 21, 31],
        "knn__weights": ["uniform", "distance"],
        "knn__metric": ["euclidean", "manhattan", "cosine"],
    }

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    search = GridSearchCV(
        pipeline,
        param_grid=param_grid,
        scoring="roc_auc",
        cv=cv,
        n_jobs=1,
        refit=True,
    )
    search.fit(X_train, y_train)
    best_model = search.best_estimator_

    # Calibrate the probability decision threshold on out-of-fold predictions so
    # that class imbalance in a training split does not force a majority-class
    # prediction on every test compound.
    oof_proba = cross_val_predict(
        best_model, X_train, y_train, cv=cv, method="predict_proba", n_jobs=1
    )[:, 1]
    thresholds = np.arange(0.05, 0.951, 0.05)
    balances = [balanced_accuracy_score(y_train, oof_proba >= t) for t in thresholds]
    threshold = float(thresholds[int(np.argmax(balances))])

    test_proba = best_model.predict_proba(X_test)[:, 1]
    predictions = (test_proba >= threshold).astype(int)
    return predictions, threshold, search.best_params_


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    train_features = load_features(TRAIN_FEATURES)
    test_features = load_features(TEST_FEATURES)
    meta = pd.read_csv(TRAIN_META)

    if len(train_features) != len(meta):
        raise ValueError(
            f"Training features ({len(train_features)}) and metadata ({len(meta)}) rows differ"
        )

    concern = meta["vDILIConcern"].reset_index(drop=True)
    X_test = test_features.to_numpy(dtype=float)

    for split_name, (positive, negative) in SPLITS.items():
        print(f"Training split: {split_name}")
        X_train, y_train = build_split(train_features, concern, positive, negative)
        preds, threshold, best_params = train_and_predict(X_train, y_train, X_test)
        labels = np.where(preds == 1, "DILI", "NoDILI")
        out_path = OUT_DIR / f"MD_{split_name}_KNN.csv"
        pd.DataFrame({"label": labels}).to_csv(out_path, index=False)
        print(
            f"    n_train={len(y_train)} best_params={best_params} "
            f"threshold={threshold:.2f} DILI={int(preds.sum())}/{len(preds)}"
        )
        print(f"    saved {out_path}")


if __name__ == "__main__":
    main()
