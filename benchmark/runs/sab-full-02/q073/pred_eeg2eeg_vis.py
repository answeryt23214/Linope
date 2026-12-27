"""Visualize original and generated EEG signals for Sub-03.

Each EEG array contains multiple images/samples and channels for each timepoint.
The signals are averaged across all images/samples and channels, producing one
mean time series per source for comparison in a line plot.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main() -> None:
    workspace = Path(__file__).resolve().parent
    dataset_dir = workspace / "benchmark" / "datasets" / "eeg2eeg_vis"
    output_path = workspace / "pred_results" / "eeg2eeg_vis_pred.png"

    original = np.load(dataset_dir / "sub03.npy")
    generated = np.load(dataset_dir / "fake_sub03.npy")

    if original.ndim != 3 or generated.ndim != 3:
        raise ValueError(
            f"Expected 3D EEG arrays (images/channels/timepoints), got "
            f"original {original.shape} and generated {generated.shape}."
        )

    # Axes 0 and 1 represent images/samples and channels; axis 2 is time.
    original_mean = original.mean(axis=(0, 1))
    generated_mean = generated.mean(axis=(0, 1))

    if original_mean.shape != generated_mean.shape:
        raise ValueError(
            f"Time dimensions do not match after averaging: "
            f"{original_mean.shape} vs {generated_mean.shape}."
        )

    timepoints = np.arange(original_mean.size)

    fig, ax = plt.subplots(figsize=(12, 4.5))
    ax.plot(
        timepoints,
        original_mean,
        label="Original EEG (Sub-03)",
        color="#1f77b4",
        linewidth=1.5,
    )
    ax.plot(
        timepoints,
        generated_mean,
        label="Generated EEG (Sub-03)",
        color="#ff7f0e",
        linewidth=1.5,
        alpha=0.9,
    )
    ax.set_title("Sub-03 Original and Generated EEG Signal")
    ax.set_xlabel("Timepoint")
    ax.set_ylabel("Mean EEG amplitude")
    ax.grid(True, alpha=0.3)
    ax.legend()
    fig.tight_layout()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    print(f"Saved EEG visualization to {output_path}")
    print(f"Original averaged signal shape: {original_mean.shape}")
    print(f"Generated averaged signal shape: {generated_mean.shape}")


if __name__ == "__main__":
    main()
