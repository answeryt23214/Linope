"""Compute importance factors for the jnmf_visualization dataset."""

import json
from pathlib import Path

import numpy as np


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "jnmf_visualization"

    w_high = np.load(data_dir / "fit_result_conscientiousness_W_high.npy")
    w_low = np.load(data_dir / "fit_result_conscientiousness_W_low.npy")
    h_high = np.load(data_dir / "fit_result_conscientiousness_H_high.npy")
    h_low = np.load(data_dir / "fit_result_conscientiousness_H_low.npy")

    h_high_total = h_high.sum()
    h_low_total = h_low.sum()
    h_combined_total = h_high_total + h_low_total

    importances = {
        "common error": float(1.0 - np.dot(w_high[:, 0], w_low[:, 0])),
        "common importance": float(
            (h_high[:, 0].sum() + h_low[:, 0].sum()) / h_combined_total
        ),
        "high importance": float(h_high[:, 1].sum() / h_high_total),
        "low importance": float(h_low[:, 1].sum() / h_low_total),
        "distinct error": float(np.dot(w_high[:, 1], w_low[:, 1])),
        "distinct importance": float(
            (h_high[:, 1].sum() + h_low[:, 1].sum()) / h_combined_total
        ),
    }

    output_path = root / "pred_results" / "jnmf_h_importances.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(importances, f, indent=2)


if __name__ == "__main__":
    main()
