"""Backward feature selection with logistic regression for the DKPES dataset.

The DKPES dataset describes steroid-like molecules with several binary/count
chemical features (3-Keto, 3-Hydroxy, ... Sulfur) and a continuous
"Signal-inhibition" target.  Here the target is binarized (active if the signal
inhibition is >= 0.5) and a logistic-regression model is used inside a
backward-elimination feature-selection loop.

The accuracy of the selected feature subset is estimated with stratified
cross-validation on the training data (the test labels are missing / -999) and
plotted as a function of the number of selected features.  The resulting figure
is saved to "pred_results/dkpes_feature_selection_analysis_pred.png".
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

# ---------------------------------------------------------------------------
# Paths / configuration
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
TRAIN_PATH = ROOT / "benchmark" / "datasets" / "dkpes" / "dkpes_train.csv"
TEST_PATH = ROOT / "benchmark" / "datasets" / "dkpes" / "dkpes_test.csv"
OUT_PATH = ROOT / "pred_results" / "dkpes_feature_selection_analysis_pred.png"

TARGET = "Signal-inhibition"
THRESHOLD = 0.5  # signal inhibition >= 0.5 -> active (1), otherwise inactive (0)

# Chemical features of the DKPES dataset.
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

RANDOM_STATE = 42


def evaluate_subset(X: pd.DataFrame, y: np.ndarray, cv) -> float:
    """Mean cross-validated accuracy of a logistic regression on X, y."""
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(max_iter=1000),
    )
    scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    return float(np.mean(scores))


def backward_feature_selection(X: pd.DataFrame, y: np.ndarray):
    """Greedy backward elimination maximizing cross-validated accuracy.

    At every step each remaining feature is tentatively removed and the
    resulting subset is scored with logistic regression + CV.  The removal
    that leaves the highest accuracy is kept.  Returns the history of
    (n_features, accuracy, removed_feature, remaining_features).
    """
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)

    features = list(X.columns)
    history = []

    current_acc = evaluate_subset(X[features], y, cv)
    history.append(
        {
            "n_features": len(features),
            "accuracy": current_acc,
            "removed_feature": None,
            "features": list(features),
        }
    )
    print(f"[{len(features):2d} features] CV accuracy = {current_acc:.4f}")

    while len(features) > 1:
        best_remove = None
        best_acc = -np.inf
        for feat in features:
            candidate = [f for f in features if f != feat]
            acc = evaluate_subset(X[candidate], y, cv)
            if acc > best_acc:
                best_acc = acc
                best_remove = feat

        features.remove(best_remove)
        history.append(
            {
                "n_features": len(features),
                "accuracy": best_acc,
                "removed_feature": best_remove,
                "features": list(features),
            }
        )
        print(
            f"[{len(features):2d} features] CV accuracy = {best_acc:.4f} "
            f"(removed {best_remove})"
        )

    return history


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    train = pd.read_csv(TRAIN_PATH)
    test = pd.read_csv(TEST_PATH)

    # Binarize the signal inhibition target: active if >= THRESHOLD.
    y_train = (train[TARGET] >= THRESHOLD).astype(int).to_numpy()
    X_train = train[CHEMICAL_FEATURES].astype(float)

    print(f"Training samples: {len(train)}")
    print(f"Binarization threshold: {TARGET} >= {THRESHOLD}")
    print(f"Class distribution (0/1): {np.bincount(y_train).tolist()}")
    print(
        f"Test set: {len(test)} samples "
        f"(labels unavailable: {int((test[TARGET] == -999).sum())} missing)"
    )

    history = backward_feature_selection(X_train, y_train)

    n_feats = [h["n_features"] for h in history]
    accs = [h["accuracy"] for h in history]

    # Identify the best subset (first occurrence on ties = the largest subset).
    best_idx = int(np.argmax(accs))
    best = history[best_idx]

    print("\nBest subset:")
    print(f"  Number of features : {best['n_features']}")
    print(f"  CV accuracy        : {best['accuracy']:.4f}")
    print(f"  Features           : {', '.join(best['features'])}")

    # Removed features in elimination order (from the full set).
    elimination_order = [
        h["removed_feature"] for h in history[1:] if h["removed_feature"]
    ]
    print("\nBackward elimination order:")
    print("  " + " -> ".join(elimination_order))

    # ------------------------------------------------------------------
    # Plot accuracy vs number of selected features
    # ------------------------------------------------------------------
    fig, ax = plt.subplots(figsize=(9, 5.5))
    ax.plot(
        n_feats,
        accs,
        marker="o",
        linewidth=2,
        color="#1f77b4",
        label="CV accuracy (logistic regression)",
    )
    ax.scatter(
        [best["n_features"]],
        [best["accuracy"]],
        s=120,
        color="crimson",
        zorder=5,
        label=f"Best: {best['n_features']} features, acc = {best['accuracy']:.3f}",
    )
    ax.annotate(
        f"{best['n_features']} features\nacc={best['accuracy']:.3f}",
        xy=(best["n_features"], best["accuracy"]),
        xytext=(10, -35),
        textcoords="offset points",
        arrowprops=dict(arrowstyle="->", color="crimson"),
        color="crimson",
        fontsize=9,
    )

    ax.set_xlabel("Number of selected features")
    ax.set_ylabel("Cross-validated accuracy")
    ax.set_title(
        "DKPES backward feature selection with logistic regression\n"
        f"(signal inhibition binarized at >= {THRESHOLD})"
    )
    ax.set_xticks(n_feats)
    ax.invert_xaxis()  # backward selection: from all features down to one
    ax.set_ylim(0, 1.05)
    ax.grid(alpha=0.3)
    ax.legend(loc="lower left", fontsize=9)

    # Show the feature that was removed at each step next to each point.
    removed_map = {
        h["n_features"]: h["removed_feature"] for h in history if h["removed_feature"]
    }
    for nf, acc in zip(n_feats, accs):
        if nf in removed_map:
            ax.annotate(
                f"-{removed_map[nf]}",
                xy=(nf, acc),
                xytext=(0, 8),
                textcoords="offset points",
                ha="center",
                fontsize=7,
                color="dimgray",
                rotation=30,
            )

    fig.tight_layout()
    fig.savefig(OUT_PATH, dpi=150)
    plt.close(fig)
    print(f"\nSaved plot to: {OUT_PATH}")


if __name__ == "__main__":
    main()
