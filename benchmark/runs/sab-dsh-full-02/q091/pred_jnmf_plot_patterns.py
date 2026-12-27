"""Visualize high, common, and low consciousness patterns from JNMF results."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    root = Path(__file__).resolve().parent
    dataset_dir = root / "benchmark" / "datasets" / "jnmf_visualization"
    # Also support the nested layout described in the task prompt.
    if not (dataset_dir / "fit_result_conscientiousness_W_high.npy").exists():
        dataset_dir = dataset_dir / "jnmf_visualization"

    w_high = np.load(dataset_dir / "fit_result_conscientiousness_W_high.npy")
    w_low = np.load(dataset_dir / "fit_result_conscientiousness_W_low.npy")

    high_pattern = w_high[:, 1].reshape(64, 9)
    low_pattern = w_low[:, 1].reshape(64, 9)
    common_pattern = ((w_high[:, 0] + w_low[:, 0]) / 2.0).reshape(64, 9)

    patterns = [
        (high_pattern, "High consciousness"),
        (common_pattern, "Common pattern"),
        (low_pattern, "Low consciousness"),
    ]

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    for ax, (pattern, title) in zip(axes, patterns):
        im = ax.imshow(pattern, cmap="viridis", aspect="auto")
        ax.set_title(title)
        ax.set_xlabel("Column")
        ax.set_ylabel("Row")
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)

    fig.tight_layout()
    output_dir = root / "pred_results"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "patterns_conscientiousness.png"
    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved {output_path}")


if __name__ == "__main__":
    main()
