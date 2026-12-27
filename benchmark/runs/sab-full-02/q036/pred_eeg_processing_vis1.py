"""
EEG band-power processing and visualization (Muse example dataset).

Pipeline
--------
1. Read the Muse EEG CSV (timestamp + 4 EEG channels; the "Right AUX" channel is
   all zeros and is therefore discarded).
2. Put the samples on a uniform time grid (the recorded timestamps jitter by
   ~1 ms around the nominal 250 Hz sampling period).
3. For each of the four functionally distinct EEG frequency bands
   (delta, theta, alpha, beta) band-pass filter every channel and estimate the
   instantaneous band power from the analytic signal (Hilbert transform),
   i.e. power(t) = |analytic(signal)(t)|^2.
4. Average the band power over channels and smooth it with a 20-point moving
   average.
5. Plot the four bands against the timestamp (log-scaled power axis, because the
   recording contains a few very large movement/blink transients) and save the
   figure to pred_results/eeg_processing_vis1_pred.png.

Output: pred_results/eeg_processing_vis1_pred.png
"""

from __future__ import annotations

import os

import matplotlib
matplotlib.use("Agg")  # headless rendering

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, hilbert, sosfiltfilt

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DATA_PATH = os.path.join("benchmark", "datasets", "eeg_processing", "eeg_muse_example.csv")
OUT_PATH = os.path.join("pred_results", "eeg_processing_vis1_pred.png")

EEG_CHANNELS = ["TP9", "AF7", "AF8", "TP10"]  # "Right AUX" is all zeros -> unused
MOVING_AVERAGE_POINTS = 20
FILTER_ORDER = 4

# The four functionally distinct EEG frequency bands
BANDS = {
    "Delta (1-4 Hz)": (1.0, 4.0),
    "Theta (4-8 Hz)": (4.0, 8.0),
    "Alpha (8-13 Hz)": (8.0, 13.0),
    "Beta (13-30 Hz)": (13.0, 30.0),
}
BAND_COLORS = {
    "Delta (1-4 Hz)": "#1f77b4",
    "Theta (4-8 Hz)": "#2ca02c",
    "Alpha (8-13 Hz)": "#d62728",
    "Beta (13-30 Hz)": "#9467bd",
}


# ---------------------------------------------------------------------------
# Processing helpers
# ---------------------------------------------------------------------------
def load_eeg(path: str = DATA_PATH) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Load the CSV and return (timestamps, signals[channels, samples], channel names)."""
    df = pd.read_csv(path)
    df = df.dropna()

    available = [c for c in EEG_CHANNELS if c in df.columns]
    if not available:
        # Fallback: use every numeric column except the timestamp
        available = [
            c for c in df.columns
            if c != "timestamps" and np.issubdtype(df[c].dtype, np.number)
        ]

    timestamps = df["timestamps"].to_numpy(dtype=float)
    signals = df[available].to_numpy(dtype=float).T  # (n_channels, n_samples)
    return timestamps, signals, available


def estimate_sampling_rate(timestamps: np.ndarray) -> float:
    """Robust sampling-rate estimate (Hz); Muse 2 records at 250 Hz."""
    dt = np.diff(timestamps)
    dt = dt[np.isfinite(dt) & (dt > 0)]
    median_dt = float(np.median(dt))
    return round(1.0 / median_dt)


def resample_uniform(timestamps: np.ndarray, signals: np.ndarray, fs: float):
    """Interpolate the (slightly jittered) samples onto a uniform fs grid."""
    elapsed = timestamps - timestamps[0]
    duration = float(elapsed[-1])
    n_samples = int(round(duration * fs)) + 1
    t_uniform = np.arange(n_samples, dtype=float) / fs

    resampled = np.empty((signals.shape[0], n_samples), dtype=float)
    for i, sig in enumerate(signals):
        resampled[i] = np.interp(t_uniform, elapsed, sig)
    return t_uniform, resampled


def band_power(signals: np.ndarray, fs: float, low: float, high: float,
               order: int = FILTER_ORDER) -> np.ndarray:
    """Mean instantaneous band power across channels for one frequency band."""
    nyq = fs / 2.0
    sos = butter(order, [low / nyq, high / nyq], btype="bandpass", output="sos")

    powers = np.empty_like(signals, dtype=float)
    for i, sig in enumerate(signals):
        sig = sig - np.mean(sig)              # remove DC offset
        filtered = sosfiltfilt(sos, sig)      # zero-phase band-pass
        analytic = hilbert(filtered)          # analytic signal
        powers[i] = np.abs(analytic) ** 2     # instantaneous band power
    return powers.mean(axis=0)


def moving_average(x: np.ndarray, window: int = MOVING_AVERAGE_POINTS) -> np.ndarray:
    """Centered 20-point moving average (edges use the available samples)."""
    series = pd.Series(x)
    return series.rolling(window=window, center=True, min_periods=1).mean().to_numpy()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    timestamps, signals, channels = load_eeg()
    fs = estimate_sampling_rate(timestamps)
    print(f"Loaded {signals.shape[1]} samples x {len(channels)} channels "
          f"({', '.join(channels)}), fs ~ {fs} Hz, "
          f"duration ~ {timestamps[-1] - timestamps[0]:.2f} s")

    t_uniform, resampled = resample_uniform(timestamps, signals, fs)

    # Band power per band, then 20-point moving average
    smoothed = {}
    raw_power = {}
    for band, (low, high) in BANDS.items():
        hin = min(high, fs / 2.0 - 1.0)  # stay inside Nyquist
        power = band_power(resampled, fs, low, hin)
        raw_power[band] = power
        smoothed[band] = moving_average(power, MOVING_AVERAGE_POINTS)
        print(f"  {band:<16s} mean power = {power.mean():12.3f} uV^2   "
              f"max power = {power.max():12.3f} uV^2   "
              f"mean (20-pt MA) = {smoothed[band].mean():12.3f} uV^2")

    # ---------------------------- plotting ---------------------------------
    fig, ax = plt.subplots(figsize=(13, 6.5), dpi=150)

    eps = 1e-9
    for band in BANDS:
        ax.plot(
            t_uniform,
            np.maximum(smoothed[band], eps),
            label=band,
            color=BAND_COLORS[band],
            linewidth=1.3,
            alpha=0.9,
        )

    ax.set_yscale("log")  # transient artifacts span several orders of magnitude
    ax.set_title(
        f"EEG Frequency Band Power, 20-point moving average "
        f"({', '.join(channels)} averaged)",
        fontsize=13,
        fontweight="bold",
    )
    ax.set_xlabel(f"Timestamp (seconds since {timestamps[0]:.3f})", fontsize=11)
    ax.set_ylabel("Band power ($\\mu$V$^2$, log scale)", fontsize=11)
    ax.set_xlim(float(t_uniform[0]), float(t_uniform[-1]))
    ax.grid(True, which="major", linestyle="--", alpha=0.35)
    ax.legend(loc="upper left", fontsize=10, frameon=True, ncols=2)
    fig.tight_layout()

    out_dir = os.path.dirname(OUT_PATH)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    fig.savefig(OUT_PATH, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved figure to {OUT_PATH}")


if __name__ == "__main__":
    main()
