#!/usr/bin/env python3
"""ECG processing and HRV visualization.

Loads the supplied ECG pickle and sampling rate, detects R peaks, corrects
outlier RR intervals, splits the recording into two phases
(12:32-12:35 and 12:35-12:38), and creates an HRV plot for the second phase.
"""

from __future__ import annotations

import argparse
import pickle
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Ellipse
from scipy.ndimage import median_filter
from scipy.signal import butter, filtfilt, find_peaks
from scipy.stats import gaussian_kde


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT_DIR / "benchmark" / "datasets" / "ecg_processing_data"
DEFAULT_OUTPUT = ROOT_DIR / "pred_results" / "ecg_processing_vis2_pred_result.png"


def load_ecg_data(data_dir: Path) -> tuple[np.ndarray, float, pd.DatetimeIndex]:
    """Load ECG samples, sampling rate, and timestamp index."""
    data_dir = Path(data_dir)
    with open(data_dir / "ecg_data.pkl", "rb") as f:
        obj = pickle.load(f)

    sampling_rate_path = data_dir / "sampling_rate.txt"
    fs = float(sampling_rate_path.read_text(encoding="utf-8").strip().split()[0])

    if isinstance(obj, pd.DataFrame):
        df = obj.copy()
        if not isinstance(df.index, pd.DatetimeIndex):
            time_col = next(
                (
                    c
                    for c in ("time", "Time", "timestamp", "datetime")
                    if c in df.columns
                ),
                None,
            )
            if time_col is not None:
                df = df.set_index(time_col)
        df.index = pd.to_datetime(df.index)
        df = df.sort_index()

        ecg_col = next(
            (c for c in ("ecg", "ECG", "signal") if c in df.columns),
            None,
        )
        if ecg_col is None:
            numeric_cols = [
                c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
            ]
            if not numeric_cols:
                raise ValueError("No numeric ECG column found in ecg_data.pkl")
            ecg_col = numeric_cols[0]
        signal = df[ecg_col].to_numpy(dtype=float)
        index = pd.DatetimeIndex(df.index)
    elif isinstance(obj, pd.Series):
        s = obj.sort_index()
        signal = s.to_numpy(dtype=float)
        index = pd.DatetimeIndex(pd.to_datetime(s.index))
    else:
        signal = np.asarray(obj, dtype=float).ravel()
        index = pd.date_range(
            "2019-10-23 12:31:53",
            periods=len(signal),
            freq=pd.Timedelta(seconds=1.0 / fs),
        )

    if len(signal) == 0:
        raise ValueError("The loaded ECG signal is empty")
    if not np.all(np.isfinite(signal)):
        good = np.isfinite(signal)
        if good.sum() < 2:
            raise ValueError("The ECG signal does not contain enough finite values")
        positions = np.arange(len(signal))
        signal = np.interp(positions, positions[good], signal[good])

    return signal, fs, index


def refine_peaks_to_raw_apex(
    peak_indices: np.ndarray, signal: np.ndarray, fs: float
) -> np.ndarray:
    """Move each detected peak to the local maximum of the raw ECG."""
    half_window = max(1, int(round(0.05 * fs)))
    refined = []
    n = len(signal)
    for idx in peak_indices:
        lo = max(0, int(idx) - half_window)
        hi = min(n, int(idx) + half_window + 1)
        refined.append(lo + int(np.argmax(signal[lo:hi])))
    return np.unique(np.asarray(refined, dtype=int))


def detect_r_peaks(signal: np.ndarray, fs: float) -> np.ndarray:
    """Detect R peaks using a band-pass filter and adaptive prominence."""
    nyquist = fs / 2.0
    low = max(0.5, min(5.0, 0.45 * nyquist))
    high = min(20.0, 0.95 * nyquist)
    if low >= high:
        low, high = 0.5, 0.95 * nyquist
    b, a = butter(3, [low / nyquist, high / nyquist], btype="band")
    filtered = filtfilt(b, a, signal)

    signal_scale = max(
        np.percentile(filtered, 99.0) - np.median(filtered),
        np.std(filtered),
        1e-12,
    )
    prominence = max(0.35 * signal_scale, 0.75 * np.std(filtered), 1e-12)
    min_distance = max(1, int(round(0.30 * fs)))
    peaks, _ = find_peaks(
        filtered,
        distance=min_distance,
        prominence=prominence,
    )
    if len(peaks) == 0:
        raise ValueError("R-peak detection failed: no peaks were found")
    return refine_peaks_to_raw_apex(peaks, signal, fs)


def correct_rr_outliers(rr_seconds: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Detect and correct non-physiological or isolated outlier RR intervals.

    Outliers are identified using physiological bounds and a robust comparison
    with the local median. Flagged intervals are replaced by linear
    interpolation from the surrounding valid intervals.
    """
    rr = np.asarray(rr_seconds, dtype=float)
    if len(rr) == 0:
        return rr.copy(), np.zeros(0, dtype=bool)

    min_rr = 0.30
    max_rr = 2.00
    outliers = (rr < min_rr) | (rr > max_rr)
    corrected = rr.copy()
    n = len(rr)

    # Check for isolated outliers relative to the local median as well. The
    # local median is robust when only one or two intervals are corrupted.
    if n >= 3:
        window = 5 if n >= 5 else 3
        local_median = median_filter(rr, size=window, mode="nearest")
        residual = rr - local_median
        mad = 1.4826 * np.median(np.abs(residual - np.median(residual)))
        threshold = np.maximum(0.25 * local_median, 4.5 * mad)
        outliers = outliers | (np.abs(residual) > threshold)

    if outliers.any():
        good = ~outliers
        if good.sum() >= 2:
            positions = np.arange(n)
            corrected = np.interp(positions, positions[good], rr[good])
        elif good.sum() == 1:
            corrected = np.full(n, rr[good][0], dtype=float)
        else:
            corrected = np.full(n, np.median(rr), dtype=float)

    return corrected, outliers


def compute_hrv_metrics(rr_seconds: np.ndarray) -> dict[str, float]:
    """Compute time-domain HRV metrics from RR intervals in seconds."""
    rr = np.asarray(rr_seconds, dtype=float)
    rr_ms = rr * 1000.0
    mean_rr = float(np.mean(rr_ms))
    sdnn = float(np.std(rr_ms, ddof=1)) if len(rr_ms) > 1 else 0.0
    successive = np.diff(rr_ms)
    if len(successive) > 0:
        rmssd = float(np.sqrt(np.mean(successive**2)))
        pnn50 = float(100.0 * np.mean(np.abs(successive) > 50.0))
        sd_diff = (
            float(np.std(successive, ddof=1))
            if len(successive) > 1
            else 0.0
        )
    else:
        rmssd = 0.0
        pnn50 = 0.0
        sd_diff = 0.0
    sd1 = float(sd_diff / np.sqrt(2.0))
    sd2 = float(np.sqrt(max(0.0, 2.0 * sdnn**2 - 0.5 * sd_diff**2)))
    mean_hr = float(60.0 / np.mean(rr)) if np.mean(rr) > 0 else 0.0
    return {
        "mean_hr": mean_hr,
        "mean_rr": mean_rr,
        "sdnn": sdnn,
        "rmssd": rmssd,
        "pnn50": pnn50,
        "sd1": sd1,
        "sd2": sd2,
    }


def make_phase_timestamps(
    index: pd.DatetimeIndex, clock_time: str
) -> pd.Timestamp:
    """Build a timestamp on the recording date, preserving its timezone."""
    recording_date = pd.Timestamp(index[0]).date()
    timestamp = pd.Timestamp(f"{recording_date.isoformat()} {clock_time}")
    if index.tz is not None:
        timestamp = timestamp.tz_localize(index.tz)
    return timestamp


def extract_phase(
    peak_indices: np.ndarray,
    peak_times: pd.DatetimeIndex,
    rr_corrected: np.ndarray,
    rr_raw: np.ndarray,
    outlier_mask: np.ndarray,
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> dict[str, object]:
    """Extract peaks and RR intervals whose peaks fall inside a phase."""
    peak_mask = (peak_times >= start) & (peak_times < end)
    phase_peak_positions = np.flatnonzero(peak_mask)
    if len(phase_peak_positions) < 2:
        raise ValueError(f"Not enough R peaks in phase {start} to {end}")

    first = int(phase_peak_positions[0])
    last = int(phase_peak_positions[-1])
    rr_indices = np.arange(first, last)
    rr_phase = rr_corrected[rr_indices]
    rr_raw_phase = rr_raw[rr_indices]
    outliers_phase = outlier_mask[rr_indices]
    rr_times = (
        peak_times[first:last] + (peak_times[first + 1 : last + 1] - peak_times[first:last]) / 2
    )

    return {
        "peaks": phase_peak_positions,
        "peak_indices": peak_indices[phase_peak_positions],
        "peak_times": peak_times[phase_peak_positions],
        "rr": rr_phase,
        "rr_raw": rr_raw_phase,
        "outliers": outliers_phase,
        "rr_times": rr_times,
        "start": start,
        "end": end,
    }


def plot_hrv_phase2(
    signal: np.ndarray,
    fs: float,
    index: pd.DatetimeIndex,
    phase: dict[str, object],
    metrics: dict[str, float],
    output_path: Path,
    phase_outlier_count: int,
) -> None:
    """Create and save the phase-2 ECG/HRV visualization."""
    start = phase["start"]
    end = phase["end"]
    peak_indices = phase["peak_indices"]
    peak_times = phase["peak_times"]
    rr_seconds = phase["rr"]
    rr_raw_seconds = phase["rr_raw"]
    outliers = phase["outliers"]
    rr_times = phase["rr_times"]

    rr_ms = rr_seconds * 1000.0
    rr_raw_ms = rr_raw_seconds * 1000.0
    rr_time_s = np.array(
        [(t - start).total_seconds() for t in rr_times],
        dtype=float,
    )
    peak_time_s = np.array(
        [(t - start).total_seconds() for t in peak_times],
        dtype=float,
    )
    phase_sample_mask = (index >= start) & (index < end)
    phase_sample_indices = np.flatnonzero(phase_sample_mask)
    ecg_phase = signal[phase_sample_indices]
    ecg_time_s = (
        index[phase_sample_indices] - start
    ).total_seconds().to_numpy(dtype=float)

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10,
            "axes.titlesize": 11.5,
            "axes.labelsize": 10,
            "axes.edgecolor": "#3f3f3f",
            "axes.linewidth": 0.8,
            "xtick.color": "#333333",
            "ytick.color": "#333333",
            "text.color": "#222222",
            "axes.labelcolor": "#222222",
            "figure.facecolor": "white",
            "axes.facecolor": "white",
        }
    )

    fig = plt.figure(figsize=(15, 11), facecolor="white")
    gs = fig.add_gridspec(
        3,
        2,
        height_ratios=[1.0, 1.05, 1.05],
        hspace=0.42,
        wspace=0.22,
        left=0.075,
        right=0.975,
        top=0.895,
        bottom=0.065,
    )
    ax_ecg = fig.add_subplot(gs[0, :])
    ax_rr = fig.add_subplot(gs[1, :])
    ax_poincare = fig.add_subplot(gs[2, 0])
    ax_dist = fig.add_subplot(gs[2, 1])

    fig.suptitle(
        "Heart Rate Variability Analysis — Phase 2 (12:35–12:38)",
        fontsize=17,
        fontweight="bold",
        y=0.972,
    )
    fig.text(
        0.5,
        0.94,
        "2019-10-23  |  ECG R-peak detection, RR outlier correction, and HRV metrics  |  "
        f"Sampling rate: {fs:.0f} Hz",
        ha="center",
        va="center",
        fontsize=10.5,
        color="#555555",
    )

    # 1) Phase-2 ECG with detected R peaks.
    ax_ecg.plot(
        ecg_time_s,
        ecg_phase,
        color="#2b6f9e",
        linewidth=0.55,
        alpha=0.9,
        label="ECG",
        zorder=1,
    )
    ax_ecg.scatter(
        peak_time_s,
        signal[peak_indices],
        s=22,
        color="#d62728",
        edgecolors="white",
        linewidths=0.35,
        zorder=3,
        label=f"Detected R peaks (n={len(peak_indices)})",
    )
    ax_ecg.set_xlim(0.0, (end - start).total_seconds())
    ax_ecg.set_xlabel("Elapsed time from 12:35:00 (s)")
    ax_ecg.set_ylabel("ECG amplitude (a.u.)")
    ax_ecg.set_title(
        "Phase 2 ECG Signal with Detected R Peaks",
        loc="left",
        fontweight="bold",
        pad=10,
    )
    ax_ecg.grid(True, color="#d9d9d9", linewidth=0.6, alpha=0.65)
    ax_ecg.legend(loc="upper right", frameon=True, framealpha=0.92, fontsize=9)
    ax_ecg.text(
        0.012,
        0.96,
        f"Total beats in view: {len(peak_indices)}\n"
        f"RR intervals analyzed: {len(rr_seconds)}",
        transform=ax_ecg.transAxes,
        ha="left",
        va="top",
        fontsize=8.8,
        bbox=dict(
            boxstyle="round,pad=0.35",
            facecolor="white",
            edgecolor="#cccccc",
            alpha=0.9,
        ),
    )

    # 2) RR-interval tachogram.
    mean_rr = metrics["mean_rr"]
    sdnn = metrics["sdnn"]
    ax_rr.fill_between(
        [0.0, (end - start).total_seconds()],
        mean_rr - sdnn,
        mean_rr + sdnn,
        color="#4c78a8",
        alpha=0.11,
        label="Mean ± SD",
        zorder=0,
    )
    ax_rr.scatter(
        rr_time_s,
        rr_raw_ms,
        s=17,
        color="#9a9a9a",
        alpha=0.55,
        label="Raw RR",
        zorder=2,
    )
    ax_rr.plot(
        rr_time_s,
        rr_ms,
        color="#1f4e79",
        linewidth=1.5,
        marker="o",
        markersize=2.8,
        markerfacecolor="white",
        markeredgewidth=0.65,
        label="Corrected RR",
        zorder=4,
    )
    if phase_outlier_count > 0 and np.any(outliers):
        ax_rr.scatter(
            rr_time_s[outliers],
            rr_raw_ms[outliers],
            s=75,
            color="#d62728",
            marker="X",
            edgecolors="white",
            linewidths=0.6,
            zorder=6,
            label=f"Corrected outliers (n={phase_outlier_count})",
        )
    else:
        ax_rr.scatter(
            [],
            [],
            s=75,
            color="#d62728",
            marker="X",
            label="Corrected outliers (n=0)",
        )
    ax_rr.axhline(
        mean_rr,
        color="#2ca02c",
        linestyle="--",
        linewidth=1.2,
        label=f"Mean RR = {mean_rr:.0f} ms",
        zorder=5,
    )
    ax_rr.set_xlim(0.0, (end - start).total_seconds())
    ax_rr.set_xlabel("Elapsed time from 12:35:00 (s)")
    ax_rr.set_ylabel("RR interval (ms)")
    ax_rr.set_title(
        "RR-Interval Tachogram (Heart Rate Variability)",
        loc="left",
        fontweight="bold",
        pad=10,
    )
    ax_rr.grid(True, color="#d9d9d9", linewidth=0.6, alpha=0.65)
    ax_rr.legend(
        loc="upper right",
        ncol=3,
        frameon=True,
        framealpha=0.92,
        fontsize=8.5,
    )

    # 3) Poincare plot.
    if len(rr_ms) >= 2:
        rr_prev = rr_ms[:-1]
        rr_next = rr_ms[1:]
    else:
        rr_prev = rr_ms
        rr_next = rr_ms
    ax_poincare.scatter(
        rr_prev,
        rr_next,
        s=20,
        color="#4c78a8",
        alpha=0.62,
        edgecolors="white",
        linewidths=0.35,
        zorder=3,
    )
    low = min(float(np.min(rr_ms)), float(np.min(rr_ms)))
    high = max(float(np.max(rr_ms)), float(np.max(rr_ms)))
    pad = max(15.0, 0.08 * (high - low))
    lims = [low - pad, high + pad]
    ax_poincare.plot(
        lims,
        lims,
        color="#888888",
        linestyle="--",
        linewidth=1.0,
        label="Identity line",
        zorder=1,
    )
    ax_poincare.scatter(
        [mean_rr],
        [mean_rr],
        s=42,
        color="#2ca02c",
        edgecolors="white",
        linewidths=0.7,
        zorder=5,
        label="Mean RR",
    )
    if metrics["sd1"] > 0 and metrics["sd2"] > 0:
        ellipse = Ellipse(
            xy=(mean_rr, mean_rr),
            width=2.0 * metrics["sd2"],
            height=2.0 * metrics["sd1"],
            angle=45.0,
            facecolor="#f28e2b",
            edgecolor="#d97706",
            alpha=0.15,
            linewidth=1.2,
            zorder=2,
            label="SD1/SD2 ellipse",
        )
        ax_poincare.add_patch(ellipse)
    ax_poincare.set_xlim(lims)
    ax_poincare.set_ylim(lims)
    ax_poincare.set_aspect("equal", adjustable="box")
    ax_poincare.set_xlabel("RR$_n$ (ms)")
    ax_poincare.set_ylabel("RR$_{n+1}$ (ms)")
    ax_poincare.set_title(
        "Poincaré Plot of Successive RR Intervals",
        loc="left",
        fontweight="bold",
        pad=10,
    )
    ax_poincare.grid(True, color="#d9d9d9", linewidth=0.6, alpha=0.65)
    ax_poincare.legend(loc="upper left", frameon=True, framealpha=0.9, fontsize=8.3)
    ax_poincare.text(
        0.985,
        0.05,
        f"SD1 = {metrics['sd1']:.1f} ms\nSD2 = {metrics['sd2']:.1f} ms",
        transform=ax_poincare.transAxes,
        ha="right",
        va="bottom",
        fontsize=8.8,
        bbox=dict(
            boxstyle="round,pad=0.3",
            facecolor="white",
            edgecolor="#cccccc",
            alpha=0.9,
        ),
    )

    # 4) RR distribution and summary metrics.
    ax_dist.hist(
        rr_ms,
        bins=22,
        density=True,
        color="#76b7d5",
        edgecolor="white",
        alpha=0.78,
        label="RR distribution",
        zorder=2,
    )
    if len(rr_ms) > 2 and np.std(rr_ms) > 0:
        xs = np.linspace(float(np.min(rr_ms)), float(np.max(rr_ms)), 300)
        kde = gaussian_kde(rr_ms)
        ax_dist.plot(xs, kde(xs), color="#1f4e79", linewidth=1.8, label="KDE", zorder=3)
    ax_dist.axvline(
        mean_rr,
        color="#2ca02c",
        linestyle="--",
        linewidth=1.3,
        label="Mean",
        zorder=4,
    )
    ax_dist.axvline(
        mean_rr - sdnn,
        color="#7f7f7f",
        linestyle=":",
        linewidth=1.0,
        label="Mean ± SD",
        zorder=4,
    )
    ax_dist.axvline(
        mean_rr + sdnn,
        color="#7f7f7f",
        linestyle=":",
        linewidth=1.0,
        zorder=4,
    )
    ax_dist.set_xlabel("RR interval (ms)")
    ax_dist.set_ylabel("Density")
    ax_dist.set_title(
        "RR-Interval Distribution & HRV Metrics",
        loc="left",
        fontweight="bold",
        pad=10,
    )
    ax_dist.grid(True, color="#d9d9d9", linewidth=0.6, alpha=0.65)
    ax_dist.legend(loc="upper left", frameon=True, framealpha=0.9, fontsize=8.2)
    metrics_text = (
        f"Mean HR:    {metrics['mean_hr']:.1f} bpm\n"
        f"Mean RR:    {metrics['mean_rr']:.1f} ms\n"
        f"SDNN:       {metrics['sdnn']:.1f} ms\n"
        f"RMSSD:      {metrics['rmssd']:.1f} ms\n"
        f"pNN50:      {metrics['pnn50']:.1f} %\n"
        f"SD1:        {metrics['sd1']:.1f} ms\n"
        f"SD2:        {metrics['sd2']:.1f} ms\n"
        f"Outliers corrected: {phase_outlier_count}"
    )
    ax_dist.text(
        0.985,
        0.96,
        metrics_text,
        transform=ax_dist.transAxes,
        ha="right",
        va="top",
        fontsize=8.8,
        family="DejaVu Sans Mono",
        linespacing=1.35,
        bbox=dict(
            boxstyle="round,pad=0.45",
            facecolor="white",
            edgecolor="#bdbdbd",
            alpha=0.94,
        ),
        zorder=6,
    )

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        output_path,
        dpi=200,
        bbox_inches="tight",
        facecolor="white",
    )
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Process ECG data and generate a phase-2 HRV plot."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Directory containing ecg_data.pkl and sampling_rate.txt",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output PNG path",
    )
    args = parser.parse_args()

    signal, fs, index = load_ecg_data(args.data_dir)

    peak_indices = detect_r_peaks(signal, fs)
    peak_times = index[peak_indices]
    rr_raw = np.diff(peak_times.to_numpy()).astype("timedelta64[ns]").astype(float) / 1e9
    rr_corrected, outlier_mask = correct_rr_outliers(rr_raw)

    phase_specs = [
        ("Phase 1 (12:32–12:35)", "12:32:00", "12:35:00"),
        ("Phase 2 (12:35–12:38)", "12:35:00", "12:38:00"),
    ]
    phases = []
    for name, start_clock, end_clock in phase_specs:
        start = make_phase_timestamps(index, start_clock)
        end = make_phase_timestamps(index, end_clock)
        phase = extract_phase(
            peak_indices,
            peak_times,
            rr_corrected,
            rr_raw,
            outlier_mask,
            start,
            end,
        )
        phase["name"] = name
        phases.append(phase)

    phase2 = phases[1]
    metrics2 = compute_hrv_metrics(phase2["rr"])
    phase2_outliers = int(np.sum(phase2["outliers"]))
    plot_hrv_phase2(
        signal=signal,
        fs=fs,
        index=index,
        phase=phase2,
        metrics=metrics2,
        output_path=args.output,
        phase_outlier_count=phase2_outliers,
    )

    print(f"Sampling rate: {fs:g} Hz")
    print(f"Detected R peaks (whole recording): {len(peak_indices)}")
    print(
        "RR outlier correction (whole recording): "
        f"{int(np.sum(outlier_mask))} corrected interval(s)"
    )
    for phase in phases:
        metrics = compute_hrv_metrics(phase["rr"])
        print(
            f"{phase['name']}: {len(phase['peaks'])} peaks, "
            f"{len(phase['rr'])} RR intervals, "
            f"{int(np.sum(phase['outliers']))} corrected outlier(s), "
            f"mean HR={metrics['mean_hr']:.1f} bpm, "
            f"SDNN={metrics['sdnn']:.1f} ms, "
            f"RMSSD={metrics['rmssd']:.1f} ms"
        )
    print(f"Saved HRV plot: {args.output}")


if __name__ == "__main__":
    main()
