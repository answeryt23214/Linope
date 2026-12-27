"""Visualize conscientiousness patterns in syllogistic reasoning.

Loads pre-computed weight matrices for the high and low conscientiousness
groups, converts each into a 64 (syllogism) x 9 (response option) heatmap,
computes the common pattern shared by the two groups, and renders a
three-panel figure:
    1) High conscientiousness
    2) Low conscientiousness
    3) Common pattern (element-wise mean of the two groups)

Output: pred_results/CogSci_pattern_high_com_low_plot_data_pred.png
"""

import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

N_SYLLOGISMS = 64   # 4 figures x 4 x 4 premise forms
N_RESPONSES = 9     # response / conclusion categories

DATA_DIR = os.path.join("benchmark", "datasets",
                        "CogSci_pattern_high_com_low_plot_data")
HIGH_FILE = os.path.join(DATA_DIR, "fit_result_conscientiousness_W_high.npy")
LOW_FILE = os.path.join(DATA_DIR, "fit_result_conscientiousness_W_low.npy")
OUT_FILE = os.path.join("pred_results",
                        "CogSci_pattern_high_com_low_plot_data_pred.png")


def load_pattern(path):
    """Load a (576, 2) weight matrix and return the 64x9 group pattern.

    Each row of the flat matrix is one (syllogism, response) cell and the
    two columns are the two weight components of the fitted model, so the
    total weight magnitude per cell is their sum.
    """
    w = np.load(path).astype(np.float64)
    assert w.shape == (N_SYLLOGISMS * N_RESPONSES, 2), w.shape
    combined = w.sum(axis=1)
    return combined.reshape(N_SYLLOGISMS, N_RESPONSES)


def main():
    high = load_pattern(HIGH_FILE)
    low = load_pattern(LOW_FILE)
    common = (high + low) / 2.0  # shared / common pattern across groups

    panels = [
        (high, "High conscientiousness"),
        (low, "Low conscientiousness"),
        (common, "Common pattern"),
    ]

    vmax = max(p[0].max() for p in panels)
    vmin = 0.0

    fig, axes = plt.subplots(1, 3, figsize=(16, 9), sharey=True)
    im = None
    for ax, (mat, title) in zip(axes, panels):
        im = ax.imshow(mat, aspect="auto", cmap="viridis",
                       vmin=vmin, vmax=vmax, interpolation="nearest")
        ax.set_title(title, fontsize=13)
        ax.set_xlabel("Response option (1-9)", fontsize=11)
        ax.set_xticks(np.arange(N_RESPONSES))
        ax.set_xticklabels(np.arange(1, N_RESPONSES + 1))
        if ax is axes[0]:
            ax.set_ylabel("Syllogism (1-64)", fontsize=11)
            ax.set_yticks(np.arange(0, N_SYLLOGISMS, 4))
            ax.set_yticklabels(np.arange(1, N_SYLLOGISMS + 1, 4))

    cbar = fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02)
    cbar.set_label("Weight magnitude", fontsize=11)
    fig.suptitle("Conscientiousness patterns in syllogistic reasoning",
                 fontsize=15)
    fig.subplots_adjust(left=0.06, right=0.92, top=0.86, bottom=0.08,
                        wspace=0.15)

    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    fig.savefig(OUT_FILE, dpi=150)
    plt.close(fig)
    print(f"Saved figure to {OUT_FILE}")
    print(f"high shape={high.shape}, low shape={low.shape}, "
          f"common shape={common.shape}, vmax={vmax:.4f}")


if __name__ == "__main__":
    main()
