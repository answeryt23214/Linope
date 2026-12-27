"""Plot the rescaled H-matrix value distributions for conscientiousness.

The data live under benchmark/datasets/jnmf_visualization/ and the resulting
three-panel figure is saved to pred_results/H_distribution_conscientiousness.png.
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "jnmf_visualization"
    output_path = root / "pred_results" / "H_distribution_conscientiousness.png"

    H_low = np.load(data_dir / "fit_result_conscientiousness_H_low.npy")
    H_high = np.load(data_dir / "fit_result_conscientiousness_H_high.npy")

    # Requested splits:
    #   high   = second column of H_high
    #   low    = second column of H_low
    #   common = first columns of H_high and H_low concatenated
    high = H_high[:, 1].ravel()
    low = H_low[:, 1].ravel()
    common = np.concatenate((H_high[:, 0].ravel(), H_low[:, 0].ravel()))

    # Rescale every split by the largest value across all splits so that the
    # global maximum is exactly 1.0.
    global_max = max(high.max(), low.max(), common.max())
    high = high / global_max
    low = low / global_max
    common = common / global_max

    splits = [
        ("high", high),
        ("common", common),
        ("low", low),
    ]

    fig, axes = plt.subplots(1, 3, figsize=(15, 4.5), sharex=True, sharey=True)
    bins = np.linspace(0.0, 1.0, 21)
    colors = ["#4C72B0", "#55A868", "#C44E52"]

    for ax, (name, values), color in zip(axes, splits, colors):
        ax.hist(
            values,
            bins=bins,
            density=True,
            color=color,
            edgecolor="white",
            linewidth=0.8,
            alpha=0.85,
        )
        ax.set_title(name.capitalize(), fontsize=13)
        ax.set_xlabel("Rescaled value")
        ax.set_xlim(0.0, 1.0)
        ax.grid(axis="y", alpha=0.25, linestyle="--")
        ax.set_axisbelow(True)

    axes[0].set_ylabel("Density")
    fig.suptitle("Conscientiousness H distribution", fontsize=15)
    fig.tight_layout()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300, bbox_inches="tight")
    plt.close(fig)

    print(f"Saved figure to {output_path}")


if __name__ == "__main__":
    main()
