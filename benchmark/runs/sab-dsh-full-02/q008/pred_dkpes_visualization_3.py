"""Backward feature selection for DKPES signal inhibition prediction.

The script binarizes the continuous Signal-inhibition values at 0.5 (i.e. at
least 50% signal inhibition is treated as the active class), performs greedy
backward elimination over the chemical descriptors using logistic regression
with repeated stratified cross-validation, and plots cross-validated accuracy
as a function of the number of retained features.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import RepeatedStratifiedKFold, cross_val_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "benchmark" / "datasets" / "dkpes"
TRAIN_PATH = DATA_DIR / "dkpes_train.csv"
TEST_PATH = DATA_DIR / "dkpes_test.csv"
OUTPUT_PATH = SCRIPT_DIR / "pred_results" / "dkpes_feature_selection_analysis_pred.png"

TARGET_COLUMN = "Signal-inhibition"
THRESHOLD = 0.5

# Chemical (structural modification) descriptors in the DKPES dataset.
CHEMICAL_FEATURES = [
    "3-Keto",
    "3-Hydroxy",
    "12-Keto",
    "12-Hydroxy",
    "19-Methyl",
    "18-Methyl",
    "Sulfate-Ester",
    "Sulfate-Oxygens",
    "C4-C5-DB",
    "C6-C7-DB",
    "Sulfur",
]


def make_model():
    return make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=2000, solver="lbfgs", random_state=42),
    )


def cross_validated_accuracy(features, X, y, cv):
    model = make_model()
    scores = cross_val_score(
        model, X[features].to_numpy(), y, cv=cv, scoring="accuracy"
    )
    return float(np.mean(scores))


def training_accuracy(features, X, y):
    model = make_model()
    model.fit(X[features].to_numpy(), y)
    return float(model.score(X[features].to_numpy(), y))


def standardized_coefficient_magnitudes(features, X, y):
    """Absolute coefficients from a full-data standardized logistic model."""
    model = make_model()
    model.fit(X[features].to_numpy(), y)
    coefs = np.abs(model.named_steps["logisticregression"].coef_[0])
    return dict(zip(features, coefs))


def backward_feature_selection(X, y):
    """Greedily remove the least useful chemical feature at each step.

    At every step the feature whose removal gives the best repeated-CV
    accuracy is removed; ties are broken by removing the feature with the
    smallest absolute standardized coefficient in the current model.
    """
    min_class_count = int(y.value_counts().min())
    n_splits = max(2, min(5, min_class_count))
    cv = RepeatedStratifiedKFold(
        n_splits=n_splits, n_repeats=20, random_state=42
    )

    current = list(CHEMICAL_FEATURES)
    history = []

    while current:
        cv_acc = cross_validated_accuracy(current, X, y, cv)
        train_acc = training_accuracy(current, X, y)
        history.append(
            {
                "n_features": len(current),
                "features": list(current),
                "cv_accuracy": cv_acc,
                "train_accuracy": train_acc,
            }
        )

        if len(current) == 1:
            break

        coef_mags = standardized_coefficient_magnitudes(current, X, y)
        candidate_results = []
        for feature in current:
            candidate = [f for f in current if f != feature]
            score = cross_validated_accuracy(candidate, X, y, cv)
            candidate_results.append((score, -coef_mags[feature], feature))

        # Highest CV accuracy first; on a tie remove the smallest coefficient.
        best_score, _, best_feature = max(candidate_results)
        current.remove(best_feature)

    max_cv = max(item["cv_accuracy"] for item in history)
    # history runs from most to fewest features, so this picks the largest
    # subset that attains the best CV accuracy (stop removing once no gain).
    best_item = next(
        item
        for item in history
        if item["cv_accuracy"] >= max_cv - 1e-12
    )
    return history, best_item


def main():
    train_df = pd.read_csv(TRAIN_PATH)
    test_df = pd.read_csv(TEST_PATH)

    # Keep only labeled rows. Missing labels are encoded as -999 in DKPES.
    labeled_train = train_df[
        train_df[TARGET_COLUMN].notna()
        & (train_df[TARGET_COLUMN] >= 0)
        & (train_df[TARGET_COLUMN] <= 1)
    ].copy()

    X = labeled_train[CHEMICAL_FEATURES].astype(float)
    y = (labeled_train[TARGET_COLUMN] >= THRESHOLD).astype(int)

    print(f"Training rows used: {len(labeled_train)}")
    print(f"Binarization threshold: Signal-inhibition >= {THRESHOLD}")
    print("Class counts:", y.value_counts().sort_index().to_dict())

    test_valid = test_df[
        test_df[TARGET_COLUMN].notna()
        & (test_df[TARGET_COLUMN] >= 0)
        & (test_df[TARGET_COLUMN] <= 1)
    ]
    if test_valid.empty:
        print(
            "Test set has no valid labels (values are -999), so model "
            "selection/evaluation uses cross-validation on the training set."
        )

    history, best_item = backward_feature_selection(X, y)

    print("\nBackward elimination path:")
    for item in history:
        print(
            f"  {item['n_features']:2d} features | "
            f"CV accuracy={item['cv_accuracy']:.4f} | "
            f"train accuracy={item['train_accuracy']:.4f} | "
            f"{', '.join(item['features'])}"
        )

    print(
        f"\nOptimal subset ({best_item['n_features']} features, "
        f"CV accuracy={best_item['cv_accuracy']:.4f}): "
        f"{', '.join(best_item['features'])}"
    )

    # Plot accuracy versus number of selected features.
    ordered = sorted(history, key=lambda item: item["n_features"])
    n_features = [item["n_features"] for item in ordered]
    cv_acc = [item["cv_accuracy"] for item in ordered]
    train_acc = [item["train_accuracy"] for item in ordered]

    fig, ax = plt.subplots(figsize=(10, 6.5))
    ax.plot(
        n_features,
        cv_acc,
        marker="o",
        linewidth=2,
        markersize=7,
        color="#1f77b4",
        label="Cross-validated accuracy",
    )
    ax.plot(
        n_features,
        train_acc,
        marker="s",
        linewidth=1.5,
        markersize=5,
        linestyle="--",
        color="#ff7f0e",
        alpha=0.8,
        label="Training accuracy",
    )

    ax.axvline(
        best_item["n_features"],
        color="#2ca02c",
        linestyle=":",
        linewidth=1.8,
        label=f"Selected: {best_item['n_features']} features",
    )
    ax.scatter(
        [best_item["n_features"]],
        [best_item["cv_accuracy"]],
        s=150,
        facecolors="none",
        edgecolors="#2ca02c",
        linewidths=2,
        zorder=5,
    )
    ax.annotate(
        f"Best CV accuracy: {best_item['cv_accuracy']:.3f}\n"
        f"({best_item['n_features']} features)",
        xy=(best_item["n_features"], best_item["cv_accuracy"]),
        xytext=(0.55, 0.20),
        textcoords="axes fraction",
        arrowprops={"arrowstyle": "->", "color": "#2ca02c"},
        fontsize=9,
        bbox={"boxstyle": "round,pad=0.3", "fc": "white", "ec": "#2ca02c"},
    )

    ax.set_xlabel("Number of selected chemical features", fontsize=12)
    ax.set_ylabel("Accuracy", fontsize=12)
    ax.set_title(
        "DKPES Backward Feature Selection (Logistic Regression)",
        fontsize=13,
        fontweight="bold",
    )
    ax.set_xticks(n_features)
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="lower right", fontsize=9)

    selected_text = (
        f"Threshold: Signal-inhibition >= {THRESHOLD}  |  "
        f"Selected features: {', '.join(best_item['features'])}"
    )
    fig.text(0.5, 0.01, selected_text, ha="center", va="bottom", fontsize=8.5)
    fig.tight_layout(rect=(0, 0.035, 1, 1))

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"\nSaved plot to: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
