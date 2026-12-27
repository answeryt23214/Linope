"""Filter vertical EOG data and detect eye-blink peaks.

The script loads ``benchmark/datasets/biosignals/eog_100hz.csv``, removes
slow baseline trends and high-frequency noise with a zero-phase Butterworth
band-pass filter, detects positive blink peaks, and saves an annotated
visualization to ``pred_results/EOG_analyze_pred.png``.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import signal


SAMPLING_RATE_HZ = 100.0
BANDPASS_LOW_HZ = 0.5
BANDPASS_HIGH_HZ = 10.0
FILTER_ORDER = 3
MIN_PEAK_DISTANCE_S = 0.30
MIN_PEAK_WIDTH_S = 0.03
MAX_PEAK_WIDTH_S = 0.80
PROMINENCE_STD_FACTOR = 2.5


def load_eog(csv_path: Path) -> np.ndarray:
    """Load the vEOG column and fill any missing samples by interpolation."""
    data = pd.read_csv(csv_path)
    if "vEOG" not in data.columns:
        raise ValueError(f"Expected a 'vEOG' column in {csv_path}")

    eog = data["vEOG"].to_numpy(dtype=float)
    finite = np.isfinite(eog)
    if not finite.all():
        indices = np.arange(eog.size)
        eog = np.interp(indices, indices[finite], eog[finite])
    return eog


def filter_eog(eog: np.ndarray, fs: float) -> np.ndarray:
    """Remove slow trends and high-frequency noise with a zero-phase filter."""
    sos = signal.butter(
        FILTER_ORDER,
        [BANDPASS_LOW_HZ, BANDPASS_HIGH_HZ],
        btype="bandpass",
        fs=fs,
        output="sos",
    )
    return signal.sosfiltfilt(sos, eog)


def detect_blink_peaks(eog_filtered: np.ndarray, fs: float) -> tuple[np.ndarray, dict]:
    """Detect prominent positive EOG peaks consistent with eye blinks."""
    prominence = PROMINENCE_STD_FACTOR * np.std(eog_filtered)
    peaks, properties = signal.find_peaks(
        eog_filtered,
        prominence=prominence,
        distance=max(1, int(round(MIN_PEAK_DISTANCE_S * fs))),
        width=(
            MIN_PEAK_WIDTH_S * fs,
            MAX_PEAK_WIDTH_S * fs,
        ),
    )
    return peaks, properties


def make_visualization(
    raw_eog: np.ndarray,
    filtered_eog: np.ndarray,
    peaks: np.ndarray,
    fs: float,
    output_path: Path,
) -> None:
    """Plot raw/filtered EOG and annotate detected eye-blink peaks."""
    time = np.arange(raw_eog.size) / fs
    # Dataset values are in volts; convert to microvolts for readability.
    raw_uv = raw_eog * 1e6
    filtered_uv = filtered_eog * 1e6
    peak_times = peaks / fs
    peak_values = filtered_uv[peaks]
    blink_rate = len(peaks) / (raw_eog.size / fs) * 60.0

    fig = plt.figure(figsize=(16, 10))
    grid = fig.add_gridspec(3, 1, height_ratios=[1.0, 1.25, 1.0])
    ax_raw = fig.add_subplot(grid[0])
    ax_filtered = fig.add_subplot(grid[1], sharex=ax_raw)
    ax_zoom = fig.add_subplot(grid[2])

    # Raw recording: shows the drift and noise removed by filtering.
    ax_raw.plot(time, raw_uv, color="#7f8c8d", linewidth=0.85, alpha=0.95)
    ax_raw.scatter(
        peak_times,
        raw_uv[peaks],
        color="#d62728",
        s=16,
        zorder=4,
        edgecolors="white",
        linewidths=0.35,
    )
    ax_raw.set_title(
        "Raw vEOG signal (slow trends and high-frequency noise present)",
        fontsize=11,
        loc="left",
    )
    ax_raw.set_ylabel("Amplitude (µV)")
    ax_raw.grid(alpha=0.25)

    # Cleaned signal with detected blink peaks.
    ax_filtered.plot(
        time,
        filtered_uv,
        color="#1f77b4",
        linewidth=1.05,
        label="Filtered EOG (0.5–10 Hz band-pass)",
    )
    ax_filtered.vlines(
        peak_times,
        ymin=filtered_uv.min() * 1.08,
        ymax=peak_values,
        color="#d62728",
        alpha=0.28,
        linewidth=0.9,
    )
    ax_filtered.scatter(
        peak_times,
        peak_values,
        color="#d62728",
        s=34,
        zorder=5,
        edgecolors="white",
        linewidths=0.7,
        label=f"Detected eye-blink peaks (n = {len(peaks)})",
    )
    ax_filtered.set_title(
        "Filtered vEOG and detected eye-blink peak locations",
        fontsize=11,
        loc="left",
    )
    ax_filtered.set_ylabel("Amplitude (µV)")
    ax_filtered.set_xlabel("Time (s)")
    ax_filtered.grid(alpha=0.25)
    ax_filtered.legend(loc="upper right", framealpha=0.95, fontsize=9)

    # Zoomed view of the final 24 seconds to make individual blinks legible.
    zoom_start = max(0.0, time[-1] - 24.0)
    zoom_mask = time >= zoom_start
    ax_zoom.plot(
        time[zoom_mask],
        filtered_uv[zoom_mask],
        color="#1f77b4",
        linewidth=1.25,
    )
    zoom_peaks = peaks[time[peaks] >= zoom_start]
    for peak_idx in zoom_peaks:
        peak_time = peak_idx / fs
        ax_zoom.axvline(peak_time, color="#d62728", alpha=0.30, linewidth=0.9)
        ax_zoom.scatter(
            [peak_time],
            [filtered_uv[peak_idx]],
            color="#d62728",
            s=34,
            zorder=5,
            edgecolors="white",
            linewidths=0.7,
        )
    zoom_top = ax_zoom.get_ylim()[1]
    zoom_bottom = ax_zoom.get_ylim()[0]
    ax_zoom.set_ylim(zoom_bottom, zoom_top + 0.22 * (zoom_top - zoom_bottom))
    for peak_idx in zoom_peaks:
        peak_time = peak_idx / fs
        ax_zoom.text(
            peak_time,
            ax_zoom.get_ylim()[1] * 0.97,
            f"{peak_time:.2f}s",
            rotation=90,
            ha="center",
            va="top",
            fontsize=7.5,
            color="#8b0000",
        )
    ax_zoom.set_title(
        f"Zoomed view ({zoom_start:.0f}–{time[-1]:.0f} s): individual detected blinks",
        fontsize=11,
        loc="left",
    )
    ax_zoom.set_xlim(zoom_start, time[-1])
    ax_zoom.set_ylabel("Amplitude (µV)")
    ax_zoom.set_xlabel("Time (s)")
    ax_zoom.grid(alpha=0.25)

    fig.subplots_adjust(
        left=0.065,
        right=0.985,
        top=0.875,
        bottom=0.075,
        hspace=0.42,
    )
    fig.suptitle(
        "Electrooculography (EOG) Analysis: Filtering and Eye-Blink Detection",
        fontsize=15,
        fontweight="bold",
        y=0.975,
    )
    fig.text(
        0.5,
        0.928,
        (
            f"Recording: {time[-1]:.1f} s at {fs:.0f} Hz  |  "
            f"Detected blinks: {len(peaks)}  |  "
            f"Average blink rate: {blink_rate:.1f} blinks/min"
        ),
        ha="center",
        va="center",
        fontsize=10,
        color="#333333",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=180, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    csv_path = base_dir / "benchmark" / "datasets" / "biosignals" / "eog_100hz.csv"
    output_path = base_dir / "pred_results" / "EOG_analyze_pred.png"

    raw_eog = load_eog(csv_path)
    filtered_eog = filter_eog(raw_eog, SAMPLING_RATE_HZ)
    peaks, _ = detect_blink_peaks(filtered_eog, SAMPLING_RATE_HZ)
    make_visualization(
        raw_eog,
        filtered_eog,
        peaks,
        SAMPLING_RATE_HZ,
        output_path,
    )

    peak_times = peaks / SAMPLING_RATE_HZ
    duration_s = raw_eog.size / SAMPLING_RATE_HZ
    print(f"Loaded {raw_eog.size} EOG samples ({duration_s:.2f} s at {SAMPLING_RATE_HZ:.0f} Hz)")
    print(
        f"Filter: zero-phase Butterworth band-pass "
        f"{BANDPASS_LOW_HZ}-{BANDPASS_HIGH_HZ} Hz (order {FILTER_ORDER})"
    )
    print(f"Detected {len(peaks)} eye-blink peaks ({len(peaks) / duration_s * 60:.1f} blinks/min)")
    print("Peak times (s): " + ", ".join(f"{t:.2f}" for t in peak_times))
    print(f"Saved visualization to: {output_path}")


if __name__ == "__main__":
    main()
