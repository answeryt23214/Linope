"""Visualize original and generated EEG signals for Sub-03."""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "eeg2eeg_vis"

    original = np.load(data_dir / "sub03.npy")
    generated = np.load(data_dir / "fake_sub03.npy")

    # Average over the image and channel axes to obtain one signal per timepoint.
    original_signal = original.mean(axis=(0, 1))
    generated_signal = generated.mean(axis=(0, 1))

    timepoints = np.arange(original_signal.shape[0])
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(timepoints, original_signal, label="Original", linewidth=1.5)
    ax.plot(timepoints, generated_signal, label="Generated", linewidth=1.5)
    ax.set_title("Sub-03 EEG Signal: Original vs. Generated")
    ax.set_xlabel("Timepoint")
    ax.set_ylabel("Mean amplitude")
    ax.legend()
    ax.grid(True, alpha=0.3)
    fig.tight_layout()

    output_path = root / "pred_results" / "eeg2eeg_vis_pred.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
