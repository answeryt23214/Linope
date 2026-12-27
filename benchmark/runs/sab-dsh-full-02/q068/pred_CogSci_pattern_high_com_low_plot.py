"""Visualize conscientiousness patterns in syllogistic reasoning.

Loads the pre-computed weight matrices for the high- and low-conscientiousness
groups, computes their common (mean) pattern, and saves a three-panel heatmap
figure.
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "CogSci_pattern_high_com_low_plot_data"
    out_path = root / "pred_results" / "CogSci_pattern_high_com_low_plot_data_pred.png"

    w_high = np.load(data_dir / "fit_result_conscientiousness_W_high.npy")
    w_low = np.load(data_dir / "fit_result_conscientiousness_W_low.npy")

    if w_high.shape != w_low.shape:
        raise ValueError(f"Shape mismatch: high {w_high.shape}, low {w_low.shape}")

    # Element-wise average captures the pattern common to both groups.
    w_common = 0.5 * (w_high + w_low)

    matrices = [
        (w_high, "High Conscientiousness"),
        (w_low, "Low Conscientiousness"),
        (w_common, "Common Pattern"),
    ]

    vmin = 0.0
    vmax = max(float(m.max()) for m, _ in matrices)

    fig, axes = plt.subplots(1, 3, figsize=(15, 6), constrained_layout=True)
    for ax, (matrix, title) in zip(axes, matrices):
        im = ax.imshow(
            matrix,
            aspect="auto",
            cmap="viridis",
            vmin=vmin,
            vmax=vmax,
            interpolation="nearest",
        )
        ax.set_title(title, fontsize=13)
        ax.set_xlabel("Weight dimension")
        ax.set_ylabel("Syllogistic reasoning item")
        ax.set_xticks(np.arange(matrix.shape[1]))
        ax.set_yticks([])
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    fig.suptitle("Conscientiousness Patterns in Syllogistic Reasoning", fontsize=15)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved figure to {out_path}")


if __name__ == "__main__":
    main()
