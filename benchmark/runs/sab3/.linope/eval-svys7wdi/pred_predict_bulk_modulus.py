#!/usr/bin/env python3
"""Predict bulk modulus (K_VRH) for inorganic crystalline compounds.

The model is a random forest trained on elastic descriptors.  Because the
isotropic bulk modulus is related to the shear modulus (G_VRH) and Poisson
ratio by

    K = 2 G (1 + nu) / (3 (1 - 2 nu)),

this exact physical relation is used as a baseline and the random forest
learns the small residual between the tabulated K_VRH and the baseline.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import KFold, cross_val_predict

RANDOM_STATE = 42
N_ESTIMATORS = 500

WORKSPACE = Path(__file__).resolve().parent
DATASET_DIRS = [
    WORKSPACE / "benchmark" / "datasets" / "crystalline_compound" / "crystalline_compound",
    WORKSPACE / "benchmark" / "datasets" / "crystalline_compound",
]
TRAIN_NAME = "compound_elastic_properties_train.csv"
TEST_NAME = "compound_elastic_properties_test.csv"
OUTPUT_PATH = WORKSPACE / "pred_results" / "compound_bulk_modulus.csv"


def locate_dataset(filename: str) -> Path:
    """Locate a dataset CSV in the documented directory layouts."""
    for directory in DATASET_DIRS:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    searched = "\n".join(str(d) for d in DATASET_DIRS)
    raise FileNotFoundError(f"Could not find {filename}. Searched:\n{searched}")


def bulk_modulus_baseline(df: pd.DataFrame) -> np.ndarray:
    """Compute K from G_VRH and Poisson's ratio with safe numerical bounds."""
    g = pd.to_numeric(df["G_VRH"], errors="coerce").to_numpy(dtype=float)
    nu = pd.to_numeric(df["poisson_ratio"], errors="coerce").to_numpy(dtype=float)
    # Guard against non-positive/degenerate values in unseen data.
    nu = np.clip(nu, -0.99, 0.499)
    denominator = 3.0 * (1.0 - 2.0 * nu)
    k = 2.0 * np.maximum(g, 0.0) * (1.0 + nu) / denominator
    return k


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Build the feature matrix used by the random forest."""
    features = pd.DataFrame(index=df.index)
    for column in ["G_VRH", "poisson_ratio", "elastic_anisotropy", "space_group"]:
        features[column] = pd.to_numeric(df[column], errors="coerce")
    features["K_from_G_nu"] = bulk_modulus_baseline(df)

    # Fill any unexpected missing values with training-compatible defaults.
    features = features.fillna(features.median(numeric_only=True)).fillna(0.0)
    return features


def main() -> None:
    train_path = locate_dataset(TRAIN_NAME)
    test_path = locate_dataset(TEST_NAME)

    train = pd.read_csv(train_path)
    test = pd.read_csv(test_path)

    X_train = build_features(train)
    X_test = build_features(test)
    y_train = pd.to_numeric(train["K_VRH"], errors="coerce").astype(float)
    baseline_train = bulk_modulus_baseline(train)
    baseline_test = bulk_modulus_baseline(test)

    # The residual is only the small discrepancy from the analytic relation.
    residual_train = y_train.to_numpy(dtype=float) - baseline_train

    model = RandomForestRegressor(
        n_estimators=N_ESTIMATORS,
        max_features=1.0,
        min_samples_leaf=1,
        random_state=RANDOM_STATE,
        n_jobs=-1,
    )

    # Report cross-validated performance of the complete predictor.
    cv_predictions = cross_val_predict(
        model,
        X_train,
        residual_train,
        cv=KFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE),
        n_jobs=-1,
    )
    cv_k = baseline_train + cv_predictions
    cv_mae = np.mean(np.abs(cv_k - y_train.to_numpy(dtype=float)))
    print(f"5-fold CV MAE for K_VRH: {cv_mae:.6f}")

    model.fit(X_train, residual_train)
    predictions = baseline_test + model.predict(X_test)
    predictions = np.clip(predictions, 0.0, None)

    output = pd.DataFrame(
        {
            "material_id": test["material_id"].to_numpy(),
            "K_VRH": predictions,
        }
    )
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    output.to_csv(OUTPUT_PATH, index=False)
    print(f"Wrote {len(output)} predictions to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
