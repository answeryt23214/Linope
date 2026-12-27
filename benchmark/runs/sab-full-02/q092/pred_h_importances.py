"""Compute importance factors for the jnmf_visualization dataset.

Loads the fitted NMF factor matrices (W_high, W_low, H_high, H_low) for the
conscientiousness split and derives six interpretation factors, saving them as
JSON to ``pred_results/jnmf_h_importances.json``.
"""

import json
import os

import numpy as np

DATASET_DIR = os.path.join("benchmark", "datasets", "jnmf_visualization")
PREFIX = "fit_result_conscientiousness_"
OUT_PATH = os.path.join("pred_results", "jnmf_h_importances.json")


def load_matrix(name):
    path = os.path.join(DATASET_DIR, f"{PREFIX}{name}.npy")
    return np.load(path).astype(np.float64)


def main():
    w_high = load_matrix("W_high")
    w_low = load_matrix("W_low")
    h_high = load_matrix("H_high")
    h_low = load_matrix("H_low")

    # Sanity checks: both factor sets are rank-2 (2 latent components)
    for label, mat in (("W_high", w_high), ("W_low", w_low), ("H_high", h_high), ("H_low", h_low)):
        assert mat.ndim == 2 and mat.shape[1] == 2, f"{label} expected 2 columns, got {mat.shape}"

    h_total = h_high.sum() + h_low.sum()

    common_error = 1.0 - float(np.dot(w_high[:, 0], w_low[:, 0]))
    common_importance = float((h_high[:, 0].sum() + h_low[:, 0].sum()) / h_total)
    high_importance = float(h_high[:, 1].sum() / h_high.sum())
    low_importance = float(h_low[:, 1].sum() / h_low.sum())
    distinct_error = float(np.dot(w_high[:, 1], w_low[:, 1]))
    distinct_importance = float((h_high[:, 1].sum() + h_low[:, 1].sum()) / h_total)

    scores = {
        "common error": common_error,
        "common importance": common_importance,
        "high importance": high_importance,
        "low importance": low_importance,
        "distinct error": distinct_error,
        "distinct importance": distinct_importance,
    }

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(scores, f, indent=4)

    print(json.dumps(scores, indent=4))
    print(f"Saved to {OUT_PATH}")


if __name__ == "__main__":
    main()
