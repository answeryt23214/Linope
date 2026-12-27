"""Visualize high/common/low consciousness patterns from jNMF fit results."""

import os

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base_dir, "benchmark", "datasets", "jnmf_visualization")
    out_path = os.path.join(base_dir, "pred_results", "patterns_conscientiousness.png")

    w_high = np.load(os.path.join(data_dir, "fit_result_conscientiousness_W_high.npy"))
    w_low = np.load(os.path.join(data_dir, "fit_result_conscientiousness_W_low.npy"))

    # High and low consciousness patterns: second column of each W matrix.
    high_pattern = w_high[:, 1]
    low_pattern = w_low[:, 1]
    # Common pattern: average of the first columns of W_high and W_low.
    common_pattern = 0.5 * (w_high[:, 0] + w_low[:, 0])

    patterns = [
        ("High consciousness", high_pattern.reshape(64, 9)),
        ("Common", common_pattern.reshape(64, 9)),
        ("Low consciousness", low_pattern.reshape(64, 9)),
    ]

    vmin = min(p.min() for _, p in patterns)
    vmax = max(p.max() for _, p in patterns)

    fig, axes = plt.subplots(1, 3, figsize=(15, 7), constrained_layout=True)

    for ax, (title, pattern) in zip(axes, patterns):
        im = ax.imshow(
            pattern,
            aspect="auto",
            cmap="viridis",
            vmin=vmin,
            vmax=vmax,
            interpolation="nearest",
        )
        ax.set_title(title)
        ax.set_xlabel("Column")
        ax.set_ylabel("Row")
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved {out_path}")


if __name__ == "__main__":
    main()
