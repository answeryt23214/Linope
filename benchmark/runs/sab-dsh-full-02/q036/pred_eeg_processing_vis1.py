"""Compute EEG band power and plot its 20-point moving average.

The script reads the Muse EEG example recording, extracts the four functional
frequency bands (delta, theta, alpha, and beta), computes a time-resolved band
power for each band, applies a 20-point moving average, and saves a line chart.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import signal


ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "benchmark" / "datasets" / "eeg_processing" / "eeg_muse_example.csv"
OUTPUT_PATH = ROOT / "pred_results" / "eeg_processing_vis1_pred.png"

EEG_CHANNELS = ("TP9", "AF7", "AF8", "TP10")
FREQUENCY_BANDS = {
    "Delta (0.5–4 Hz)": (0.5, 4.0),
    "Theta (4–8 Hz)": (4.0, 8.0),
    "Alpha (8–13 Hz)": (8.0, 13.0),
    "Beta (13–30 Hz)": (13.0, 30.0),
}


def load_eeg_data(csv_path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Load timestamps and EEG channel data, and estimate the sampling rate."""
    data = pd.read_csv(csv_path)
    if "timestamps" not in data.columns:
        raise ValueError("The input CSV must contain a 'timestamps' column.")

    channels = [ch for ch in EEG_CHANNELS if ch in data.columns]
    if not channels:
        # Fall back to non-timestamp numeric columns that are not all-zero AUX data.
        channels = [
            ch
            for ch in data.select_dtypes(include=[np.number]).columns
            if ch != "timestamps"
            and not np.allclose(data[ch].to_numpy(dtype=float), 0.0, equal_nan=True)
        ]
    if not channels:
        raise ValueError("No EEG channels were found in the input CSV.")

    data = data.dropna(subset=["timestamps"]).sort_values("timestamps")
    timestamps = data["timestamps"].to_numpy(dtype=float)
    eeg = data[channels].apply(pd.to_numeric, errors="coerce")
    eeg = eeg.interpolate(limit_direction="both").fillna(0.0).to_numpy(dtype=float)

    if len(timestamps) < 2:
        raise ValueError("At least two timestamped samples are required.")

    mean_dt = np.mean(np.diff(timestamps))
    if mean_dt <= 0:
        raise ValueError("Timestamps must be strictly increasing.")
    fs = 1.0 / mean_dt
    if abs(fs - round(fs)) < 0.05:
        fs = float(round(fs))

    return timestamps, eeg, np.asarray(channels), fs


def compute_band_power_timeseries(
    eeg: np.ndarray,
    fs: float,
    window_seconds: float = 2.0,
    overlap_seconds: float = 1.5,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Compute mean-channel band power over time with a short-time spectrogram."""
    # Remove slow drift/DC offset before spectral estimation.
    highpass_hz = min(0.5, 0.25 * fs)
    sos = signal.butter(4, highpass_hz, btype="highpass", fs=fs, output="sos")
    filtered = signal.sosfiltfilt(sos, eeg, axis=0)

    nperseg = max(64, int(round(window_seconds * fs)))
    nperseg = min(nperseg, filtered.shape[0])
    noverlap = max(0, min(nperseg - 1, int(round(overlap_seconds * fs))))

    frequencies, times, psd = signal.spectrogram(
        filtered,
        fs=fs,
        axis=0,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        detrend="constant",
        scaling="density",
        mode="psd",
    )
    # psd has shape (frequency, channel, time); average the PSD across channels.
    mean_psd = np.mean(psd, axis=1)

    band_powers: dict[str, np.ndarray] = {}
    for band_name, (low_hz, high_hz) in FREQUENCY_BANDS.items():
        mask = (frequencies >= low_hz) & (frequencies <= high_hz)
        if np.count_nonzero(mask) < 2:
            raise ValueError(
                f"Not enough frequency bins for {band_name} at {fs:.2f} Hz sampling rate."
            )
        band_powers[band_name] = np.trapezoid(
            mean_psd[mask, :], frequencies[mask], axis=0
        )

    return times, band_powers


def moving_average(values: np.ndarray, window: int = 20) -> np.ndarray:
    """Return a centered, full-window simple moving average."""
    series = pd.Series(values, dtype=float)
    return (
        series.rolling(window=window, center=True, min_periods=window)
        .mean()
        .to_numpy()
    )


def plot_band_power(
    start_timestamp: float,
    times: np.ndarray,
    band_powers: dict[str, np.ndarray],
    output_path: Path,
) -> None:
    """Plot the 20-point moving average of each band's power over time."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    start = pd.to_datetime(start_timestamp, unit="s", utc=True)
    timestamps = start + pd.to_timedelta(times, unit="s")

    colors = {
        "Delta (0.5–4 Hz)": "#4C72B0",
        "Theta (4–8 Hz)": "#DD8452",
        "Alpha (8–13 Hz)": "#55A868",
        "Beta (13–30 Hz)": "#C44E52",
    }

    fig, ax = plt.subplots(figsize=(12, 6), constrained_layout=True)
    for band_name, power in band_powers.items():
        smoothed = moving_average(power, window=20)
        valid = np.isfinite(smoothed)
        ax.plot(
            timestamps[valid],
            smoothed[valid],
            label=band_name,
            color=colors[band_name],
            linewidth=2.0,
            alpha=0.9,
        )

    ax.set_title(
        "EEG Frequency Band Power — 20-Point Moving Average",
        fontsize=15,
        fontweight="bold",
        pad=12,
    )
    ax.set_xlabel(f"Timestamp (UTC) — {start.strftime('%Y-%m-%d')}", fontsize=11)
    ax.set_ylabel("Band Power (µV²)", fontsize=11)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M:%S", tz=None))
    ax.grid(True, linestyle="--", linewidth=0.6, alpha=0.45)
    ax.set_axisbelow(True)
    ax.legend(title="Frequency Band", loc="upper right", frameon=True, framealpha=0.9)
    ax.margins(x=0.01)

    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    timestamps, eeg, channels, fs = load_eeg_data(DATA_PATH)
    print(f"Loaded {len(timestamps)} samples from channels {', '.join(channels)} at {fs:.2f} Hz.")

    times, band_powers = compute_band_power_timeseries(eeg, fs)
    plot_band_power(timestamps[0], times, band_powers, OUTPUT_PATH)
    print(f"Saved figure to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
