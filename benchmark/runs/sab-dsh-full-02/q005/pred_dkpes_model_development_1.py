"""Random Forest model for DKPES signal-inhibition prediction.

The continuous training signal-inhibition values are binarized with a
data-driven threshold (midpoint between the two 1-D k-means clusters, which
falls in the natural gap of the signal-inhibition distribution). A Random
Forest classifier is then trained on these binary labels. Test predictions
are reported as the posterior expected signal inhibition, i.e. the class
probability weighted by the training mean of each activity class.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import OneHotEncoder


RANDOM_STATE = 42


def resolve_dataset_dir(script_dir: Path) -> Path:
    candidates = [
        script_dir / "benchmark" / "datasets" / "dkpes",
        script_dir / "benchmark" / "datasets" / "dkpes" / "dkpes",
    ]
    for candidate in candidates:
        if (candidate / "dkpes_train.csv").exists() and (
            candidate / "dkpes_test.csv"
        ).exists():
            return candidate
    raise FileNotFoundError(
        "Could not locate dkpes_train.csv and dkpes_test.csv under "
        f"{script_dir / 'benchmark' / 'datasets' / 'dkpes'}"
    )


def choose_threshold(y: np.ndarray) -> float:
    """Choose a binary threshold via 1-D two-cluster k-means on target values."""
    values = np.asarray(y, dtype=float).reshape(-1, 1)
    # Initialize at the minimum and maximum observed values, then run k-means.
    low = float(values.min())
    high = float(values.max())
    for _ in range(100):
        boundary = (low + high) / 2.0
        low_group = values[values[:, 0] <= boundary]
        high_group = values[values[:, 0] > boundary]
        if len(low_group) == 0 or len(high_group) == 0:
            break
        new_low = float(low_group.mean())
        new_high = float(high_group.mean())
        if abs(new_low - low) < 1e-12 and abs(new_high - high) < 1e-12:
            low, high = new_low, new_high
            break
        low, high = new_low, new_high
    # Place the cut in the gap between the two clusters.
    boundary = (low + high) / 2.0
    lower_values = values[values[:, 0] <= boundary][:, 0]
    upper_values = values[values[:, 0] > boundary][:, 0]
    if len(lower_values) and len(upper_values):
        return float((lower_values.max() + upper_values.min()) / 2.0)
    return float(boundary)


def main() -> None:
    script_dir = Path(__file__).resolve().parent
    dataset_dir = resolve_dataset_dir(script_dir)

    train_df = pd.read_csv(dataset_dir / "dkpes_train.csv")
    test_df = pd.read_csv(dataset_dir / "dkpes_test.csv")

    target_col = "Signal-inhibition"
    id_col = "index"

    y_continuous = train_df[target_col].to_numpy(dtype=float)
    threshold = choose_threshold(y_continuous)
    y_binary = (y_continuous > threshold).astype(int)

    feature_cols = [c for c in train_df.columns if c not in (id_col, target_col)]
    X_train = train_df[feature_cols].copy()
    X_test = test_df[feature_cols].copy()

    categorical_cols = [
        c
        for c in feature_cols
        if not pd.api.types.is_numeric_dtype(X_train[c])
        or X_train[c].dtype == object
    ]
    numeric_cols = [c for c in feature_cols if c not in categorical_cols]

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "cat",
                OneHotEncoder(handle_unknown="ignore", sparse_output=False),
                categorical_cols,
            ),
            ("num", "passthrough", numeric_cols),
        ],
        remainder="drop",
    )

    X_train_encoded = preprocessor.fit_transform(X_train)
    X_test_encoded = preprocessor.transform(X_test)

    classifier = RandomForestClassifier(
        n_estimators=1000,
        random_state=RANDOM_STATE,
        class_weight="balanced_subsample",
        min_samples_leaf=1,
        n_jobs=1,
    )
    classifier.fit(X_train_encoded, y_binary)

    classes = list(classifier.classes_)
    positive_index = classes.index(1) if 1 in classes else 0
    proba_positive = classifier.predict_proba(X_test_encoded)[:, positive_index]

    # Convert probabilities into posterior expected signal-inhibition values.
    low_mean = float(y_continuous[y_binary == 0].mean()) if np.any(y_binary == 0) else 0.0
    high_mean = float(y_continuous[y_binary == 1].mean()) if np.any(y_binary == 1) else 1.0
    predicted_signal_inhibition = (
        proba_positive * high_mean + (1.0 - proba_positive) * low_mean
    )
    predicted_signal_inhibition = np.clip(predicted_signal_inhibition, 0.0, 1.0)

    output_df = pd.DataFrame(
        {
            id_col: test_df[id_col].values,
            "predicted_signal_inhibition": predicted_signal_inhibition,
        }
    )

    output_dir = script_dir / "pred_results"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "dkpes_test_pred.csv"
    output_df.to_csv(output_path, index=False)

    print(f"Selected threshold: {threshold:.6f}")
    print(f"Training class counts: {dict(zip(*np.unique(y_binary, return_counts=True)))}")
    print(f"Saved {len(output_df)} predictions to {output_path}")


if __name__ == "__main__":
    main()
