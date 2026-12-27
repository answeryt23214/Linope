#!/usr/bin/env python3
"""Extract ECG-derived respiration (EDR) with four complementary methods.

The program:
  1. Reads a single-channel ECG recording.
  2. Detects R peaks and computes beat-to-beat heart period (R-R interval).
  3. Derives four EDR signals from each heartbeat:
       - R-peak amplitude
       - Heart period (R-R interval / respiratory sinus arrhythmia)
       - QRS area (integral of the absolute, baseline-corrected QRS complex)
       - QRS maximum slope (maximum absolute first derivative in the QRS)
  4. Interpolates the beat features onto a uniform grid, isolates the
     respiratory band (0.08-0.60 Hz), and compares the normalized EDR traces.
  5. Saves one summary figure to pred_results/EDR_analyze_pred.png.

Run from the workspace root:
    python pred_EDR_analyze.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.gridspec import GridSpec
from scipy.signal import butter, find_peaks, sosfiltfilt, welch


# ---------------------------------------------------------------------------
# Signal processing helpers
# ---------------------------------------------------------------------------
def bandpass_filter(
    signal: np.ndarray, fs: float, low_hz: float, high_hz: float, order: int = 3
) -> np.ndarray:
    """Zero-phase Butterworth band-pass filter."""
    nyquist = 0.5 * fs
    low = max(low_hz / nyquist, 1e-6)
    high = min(high_hz / nyquist, 0.999)
    sos = butter(order, [low, high], btype="bandpass", output="sos")
    return sosfiltfilt(sos, signal)


def standardize(values: np.ndarray) -> np.ndarray:
    """Return a zero-mean, unit-variance copy of a feature series."""
    values = np.asarray(values, dtype=float)
    std = np.std(values)
    if not np.isfinite(std) or std == 0:
        return np.zeros_like(values)
    return (values - np.mean(values)) / std


def trapz_compat(y: np.ndarray, dx: float) -> float:
    """Integrate with NumPy's trapezoidal rule on both NumPy 1.x and 2.x."""
    trapezoid = getattr(np, "trapezoid", None)
    if trapezoid is None:  # NumPy < 2.0
        trapezoid = np.trapz  # type: ignore[attr-defined]
    return float(trapezoid(y, dx=dx))


def reject_robust_outliers(
    sample_times: np.ndarray, values: np.ndarray, threshold: float = 5.0
) -> tuple[np.ndarray, np.ndarray]:
    """Remove isolated artifact beats using a median/MAD robust z-score."""
    values = np.asarray(values, dtype=float)
    median = np.median(values)
    mad = np.median(np.abs(values - median))
    if not np.isfinite(mad) or mad == 0:
        return sample_times, values
    robust_z = 0.6745 * (values - median) / mad
    keep = np.abs(robust_z) <= threshold
    return sample_times[keep], values[keep]


# ---------------------------------------------------------------------------
# ECG analysis
# ---------------------------------------------------------------------------
def detect_r_peaks(
    ecg: np.ndarray, fs: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Detect and refine R peaks.

    Detection uses a 5-25 Hz QRS-emphasizing filter.  Peak locations are then
    refined on a 0.5-40 Hz morphological signal to align with the R-wave apex.
    """
    qrs_band = bandpass_filter(ecg, fs, 5.0, 25.0, order=3)
    min_distance = max(1, int(round(0.33 * fs)))  # <= ~182 bpm
    prominence = 0.5 * np.std(qrs_band)
    coarse_peaks, _ = find_peaks(
        qrs_band, distance=min_distance, prominence=prominence
    )

    if len(coarse_peaks) < 5:
        raise ValueError(
            "Too few R peaks detected. Check the ECG channel or sampling rate."
        )

    morphology = bandpass_filter(ecg, fs, 0.5, 40.0, order=3)
    refine_half = max(1, int(round(0.030 * fs)))
    refined: list[int] = []
    for peak in coarse_peaks:
        left = max(0, int(peak) - refine_half)
        right = min(len(ecg), int(peak) + refine_half + 1)
        refined.append(left + int(np.argmax(morphology[left:right])))

    return np.asarray(refined, dtype=int), morphology, qrs_band


def extract_beat_features(
    ecg: np.ndarray, r_peaks: np.ndarray, morphology: np.ndarray, fs: float
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Extract four beat-synchronous features and their sample times.

    Returns
    -------
    dict
        Keys are method names.  Values are (sample_times_s, feature_values).
    """
    n = len(ecg)
    t_peaks = r_peaks / fs

    # Keep beats with enough surrounding signal for local baselines/windows.
    margin_before = int(round(0.30 * fs))
    margin_after = int(round(0.25 * fs))
    keep = (r_peaks > margin_before) & (r_peaks < n - margin_after)
    r_peaks = r_peaks[keep]
    t_peaks = t_peaks[keep]

    if len(r_peaks) < 5:
        raise ValueError("Not enough interior beats after excluding signal edges.")

    # Derivative used for the QRS-slope method (units: V/s).
    derivative = np.gradient(morphology) * fs

    base_left_before = int(round(0.22 * fs))
    base_left_after = int(round(0.15 * fs))
    base_right_before = int(round(0.13 * fs))
    base_right_after = int(round(0.20 * fs))

    qrs_half = int(round(0.060 * fs))
    amp_half = int(round(0.025 * fs))
    slope_half = int(round(0.055 * fs))

    r_amp: list[float] = []
    qrs_area: list[float] = []
    qrs_slope: list[float] = []

    for p in r_peaks:
        # Local isoelectric reference from segments before and after the QRS.
        left_baseline = morphology[p - base_left_before : p - base_left_after]
        right_baseline = morphology[p + base_right_before : p + base_right_after]
        baseline = float(np.median(np.concatenate([left_baseline, right_baseline])))

        # 1) R-peak amplitude relative to the local baseline.
        amp_segment = morphology[p - amp_half : p + amp_half + 1] - baseline
        r_amp.append(float(np.max(amp_segment)))

        # 2) QRS area: integral of the absolute baseline-corrected QRS.
        qrs_segment = morphology[p - qrs_half : p + qrs_half + 1] - baseline
        qrs_area.append(trapz_compat(np.abs(qrs_segment), dx=1.0 / fs))

        # 3) QRS maximum slope: max absolute derivative over the QRS window.
        slope_segment = derivative[p - slope_half : p + slope_half + 1]
        qrs_slope.append(float(np.max(np.abs(slope_segment))))

    # 4) Heart period from consecutive R peaks.  Associate each interval with
    # its midpoint time so it is aligned with the morphological features.
    rr_intervals = np.diff(t_peaks)
    t_rr = 0.5 * (t_peaks[:-1] + t_peaks[1:])

    features = {
        "r_peak_amplitude": (t_peaks, np.asarray(r_amp, dtype=float)),
        "heart_period": (t_rr, rr_intervals),
        "qrs_area": (t_peaks, np.asarray(qrs_area, dtype=float)),
        "qrs_slope": (t_peaks, np.asarray(qrs_slope, dtype=float)),
    }
    # Reject isolated artifact beats before EDR interpolation.  This mainly
    # protects morphology features from high-frequency spikes while leaving
    # genuine respiratory modulation intact.
    return {
        key: reject_robust_outliers(times, values, threshold=5.0)
        for key, (times, values) in features.items()
    }


def prepare_edr(
    sample_times: np.ndarray,
    values: np.ndarray,
    common_time: np.ndarray,
    fs_edr: float = 20.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Interpolate a beat feature, standardize it, and isolate respiration."""
    raw_z = standardize(values)
    interpolated = np.interp(common_time, sample_times, raw_z)
    respiratory = bandpass_filter(
        interpolated, fs_edr, 0.08, 0.60, order=2
    )
    respiratory = standardize(respiratory)
    return raw_z, respiratory


def dominant_frequency(
    signal: np.ndarray, fs: float, low_hz: float = 0.08, high_hz: float = 0.60
) -> tuple[float, np.ndarray, np.ndarray]:
    """Estimate the dominant respiratory-band frequency with Welch's PSD."""
    nperseg = min(512, len(signal))
    freqs, power = welch(signal, fs=fs, nperseg=nperseg, detrend="linear")
    mask = (freqs >= low_hz) & (freqs <= high_hz)
    if not np.any(mask):
        return float("nan"), freqs, power
    peak_freq = float(freqs[mask][int(np.argmax(power[mask]))])
    return peak_freq, freqs, power


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------
def make_figure(
    ecg: np.ndarray,
    fs: float,
    r_peaks: np.ndarray,
    features: dict[str, tuple[np.ndarray, np.ndarray]],
    edr_signals: dict[str, np.ndarray],
    common_time: np.ndarray,
    fs_edr: float,
    output_path: Path,
) -> None:
    """Create and save the one-figure EDR comparison summary."""
    colors = {
        "r_peak_amplitude": "#1f77b4",
        "heart_period": "#d62728",
        "qrs_area": "#2ca02c",
        "qrs_slope": "#9467bd",
    }
    labels = {
        "r_peak_amplitude": "R-peak amplitude",
        "heart_period": "Heart period (R-R)",
        "qrs_area": "QRS area",
        "qrs_slope": "QRS max slope",
    }
    units = {
        "r_peak_amplitude": "V",
        "heart_period": "s",
        "qrs_area": "V·s",
        "qrs_slope": "V/s",
    }
    method_order = [
        "r_peak_amplitude",
        "heart_period",
        "qrs_area",
        "qrs_slope",
    ]

    plt.rcParams.update(
        {
            "figure.facecolor": "white",
            "axes.facecolor": "#fcfcfc",
            "axes.edgecolor": "#444444",
            "axes.linewidth": 0.8,
            "axes.grid": True,
            "grid.color": "#a0a0a0",
            "grid.alpha": 0.25,
            "grid.linestyle": "--",
            "font.size": 10,
            "axes.titlesize": 11.5,
            "axes.labelsize": 10.5,
            "legend.fontsize": 8.5,
        }
    )

    fig = plt.figure(figsize=(16, 14), dpi=170)
    gs = GridSpec(
        5,
        2,
        figure=fig,
        height_ratios=[1.35, 1.15, 1.0, 1.0, 1.35],
        hspace=0.58,
        wspace=0.16,
    )

    # ------------------------------------------------------------------
    # 1) ECG excerpt with detected R peaks
    # ------------------------------------------------------------------
    ax_ecg = fig.add_subplot(gs[0, :])
    excerpt_seconds = min(15.0, len(ecg) / fs)
    excerpt_n = int(round(excerpt_seconds * fs))
    t_ecg = np.arange(excerpt_n) / fs
    ax_ecg.plot(t_ecg, ecg[:excerpt_n], color="#0b4f6c", linewidth=0.9, label="ECG")
    peaks_in_window = r_peaks[r_peaks < excerpt_n]
    ax_ecg.scatter(
        peaks_in_window / fs,
        ecg[peaks_in_window],
        color="#e63946",
        s=26,
        zorder=4,
        label=f"Detected R peaks ({len(r_peaks)} in recording)",
    )
    ax_ecg.set_xlim(0, excerpt_seconds)
    ax_ecg.set_title(
        f"ECG and detected R peaks (first {excerpt_seconds:.0f} s of {len(ecg) / fs:.1f} s)",
        loc="left",
        fontweight="bold",
    )
    ax_ecg.set_ylabel("ECG amplitude (V)")
    ax_ecg.set_xlabel("Time (s)")
    ax_ecg.legend(loc="upper right", ncol=2, framealpha=0.92)

    # ------------------------------------------------------------------
    # 2) Heart period (R-R interval)
    # ------------------------------------------------------------------
    ax_hp = fig.add_subplot(gs[1, :])
    t_hp, hp = features["heart_period"]
    mean_hp = float(np.mean(hp))
    hr_bpm = 60.0 / mean_hp
    ax_hp.step(
        t_hp,
        hp,
        where="mid",
        color="#d62728",
        linewidth=1.3,
        alpha=0.75,
        label="R-R interval",
    )
    ax_hp.scatter(t_hp, hp, color="#d62728", s=18, alpha=0.8, zorder=3)
    ax_hp.axhline(
        mean_hp,
        color="#333333",
        linestyle="--",
        linewidth=1.0,
        label=f"Mean = {mean_hp:.3f} s ({hr_bpm:.1f} bpm)",
    )
    ax_hp.set_xlim(0, len(ecg) / fs)
    ax_hp.set_title(
        "Heart period from R-R intervals (respiratory sinus arrhythmia)",
        loc="left",
        fontweight="bold",
    )
    ax_hp.set_ylabel("Heart period (s)")
    ax_hp.set_xlabel("Time (s)")
    ax_hp.legend(loc="upper right", ncol=2, framealpha=0.92)

    # ------------------------------------------------------------------
    # 3) Four individual EDR method panels (2 x 2)
    # ------------------------------------------------------------------
    panel_positions = [(2, 0), (2, 1), (3, 0), (3, 1)]
    peak_freqs: dict[str, float] = {}
    for key, (row, col) in zip(method_order, panel_positions):
        ax = fig.add_subplot(gs[row, col])
        t_samples, sample_values = features[key]
        sample_z = standardize(sample_values)
        filtered = edr_signals[key]
        freq, _, _ = dominant_frequency(filtered, fs=fs_edr)
        peak_freqs[key] = freq

        # Show the beat-by-beat standardized feature and the respiratory band.
        in_range = (t_samples >= common_time[0]) & (t_samples <= common_time[-1])
        ax.scatter(
            t_samples[in_range],
            sample_z[in_range],
            color="#9a9a9a",
            s=12,
            alpha=0.48,
            label="Beat feature (z-score)",
            zorder=2,
        )
        ax.plot(
            common_time,
            filtered,
            color=colors[key],
            linewidth=1.8,
            label="EDR respiratory band",
            zorder=3,
        )
        ax.axhline(0.0, color="#777777", linewidth=0.7, alpha=0.6)
        ax.set_xlim(common_time[0], common_time[-1])
        ax.set_title(
            f"{labels[key]}  |  peak ≈ {freq:.2f} Hz ({freq * 60:.1f} br/min)",
            loc="left",
            fontsize=10.5,
            fontweight="bold",
        )
        ax.set_ylabel("Normalized amplitude (z)")
        if row == 3:
            ax.set_xlabel("Time (s)")
        ax.legend(loc="upper right", ncol=2, framealpha=0.88, fontsize=7.8)

    # ------------------------------------------------------------------
    # 4) Direct overlay of the four normalized EDR traces
    # ------------------------------------------------------------------
    ax_cmp = fig.add_subplot(gs[4, :])
    matrix = np.vstack([edr_signals[k] for k in method_order])
    corr = np.corrcoef(matrix)
    for idx, key in enumerate(method_order):
        ax_cmp.plot(
            common_time,
            edr_signals[key],
            color=colors[key],
            linewidth=1.9,
            alpha=0.88,
            label=labels[key],
        )
    ax_cmp.axhline(0.0, color="#555555", linewidth=0.8, alpha=0.7)
    ax_cmp.set_xlim(common_time[0], common_time[-1])
    ax_cmp.set_title(
        "Comparison of four normalized EDR methods (0.08–0.60 Hz respiratory band)",
        loc="left",
        fontweight="bold",
    )
    ax_cmp.set_xlabel("Time (s)")
    ax_cmp.set_ylabel("Normalized EDR (z)")
    ax_cmp.legend(loc="upper right", ncol=4, framealpha=0.92)

    # Pairwise correlations as a compact inset text in the comparison panel.
    short_names = {
        "r_peak_amplitude": "R-amp",
        "heart_period": "Heart",
        "qrs_area": "Area",
        "qrs_slope": "Slope",
    }
    corr_lines = ["Pairwise r:"]
    for i in range(len(method_order)):
        for j in range(i + 1, len(method_order)):
            corr_lines.append(
                f"{short_names[method_order[i]]}–"
                f"{short_names[method_order[j]]}: {corr[i, j]:.2f}"
            )
    ax_cmp.text(
        0.992,
        0.04,
        "\n".join(corr_lines),
        transform=ax_cmp.transAxes,
        ha="right",
        va="bottom",
        fontsize=8.0,
        color="#333333",
        bbox=dict(boxstyle="round,pad=0.35", facecolor="white", edgecolor="#bbbbbb", alpha=0.90),
    )

    # Overall title and metadata.
    median_peak = float(np.nanmedian(list(peak_freqs.values())))
    subtitle = (
        f"Input: ecg_1000hz.csv   |   sampling rate: {fs:.0f} Hz   |   "
        f"{len(hp)} R-R intervals   |   mean HR: {hr_bpm:.1f} bpm   |   "
        f"median EDR dominant frequency: {median_peak:.2f} Hz "
        f"({median_peak * 60:.1f} br/min)"
    )
    fig.suptitle(
        "ECG-Derived Respiration (EDR) Analysis",
        fontsize=19,
        fontweight="bold",
        y=0.985,
    )
    fig.text(0.5, 0.960, subtitle, ha="center", va="top", fontsize=10.5, color="#333333")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=190, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    base_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=base_dir / "benchmark" / "datasets" / "biosignals" / "ecg_1000hz.csv",
        help="Path to the ECG CSV file (default: benchmark/datasets/biosignals/ecg_1000hz.csv)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=base_dir / "pred_results" / "EDR_analyze_pred.png",
        help="Output figure path (default: pred_results/EDR_analyze_pred.png)",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=1000.0,
        help="ECG sampling rate in Hz (default: 1000 for ecg_1000hz.csv)",
    )
    args = parser.parse_args()

    input_path = args.input
    if not input_path.is_absolute():
        input_path = (Path.cwd() / input_path).resolve()
    output_path = args.output
    if not output_path.is_absolute():
        output_path = (Path.cwd() / output_path).resolve()

    if not input_path.exists():
        raise FileNotFoundError(f"ECG file not found: {input_path}")

    ecg_df = pd.read_csv(input_path)
    if ecg_df.empty:
        raise ValueError(f"Empty ECG file: {input_path}")

    # Use the first column (the supplied file has a single column named ECG).
    ecg = pd.to_numeric(ecg_df.iloc[:, 0], errors="coerce").to_numpy(dtype=float)
    if np.isnan(ecg).any():
        # Linear interpolation of isolated missing samples for robustness.
        good = np.isfinite(ecg)
        if not np.any(good):
            raise ValueError("ECG column contains no finite values.")
        indices = np.arange(len(ecg))
        ecg = np.interp(indices, indices[good], ecg[good])

    fs = float(args.fs)
    r_peaks_all, morphology, _ = detect_r_peaks(ecg, fs)
    features = extract_beat_features(ecg, r_peaks_all, morphology, fs)

    # Common uniform time base spanning all feature sample times.
    start_time = max(t[0] for t, _ in features.values())
    end_time = min(t[-1] for t, _ in features.values())
    fs_edr = 20.0
    common_time = np.arange(start_time, end_time, 1.0 / fs_edr)

    edr_signals: dict[str, np.ndarray] = {}
    for key, (sample_times, values) in features.items():
        _, respiratory = prepare_edr(
            sample_times, values, common_time, fs_edr=fs_edr
        )
        edr_signals[key] = respiratory

    # Print a concise numerical summary for verification.
    t_hp, hp_values = features["heart_period"]
    mean_hp = float(np.mean(hp_values))
    print(f"Input: {input_path}")
    print(f"Sampling rate: {fs:.0f} Hz | samples: {len(ecg)} | duration: {len(ecg) / fs:.2f} s")
    print(f"Detected R peaks: {len(r_peaks_all)} | R-R intervals: {len(features['heart_period'][0])} | "
          f"morphology beats retained: {len(features['r_peak_amplitude'][0])} (robust outlier rejection)")
    print(
        f"Heart period: mean={mean_hp:.4f} s, SD={np.std(hp_values):.4f} s, "
        f"mean HR={60.0 / mean_hp:.2f} bpm"
    )
    for key, (_, vals) in features.items():
        peak_freq, _, _ = dominant_frequency(edr_signals[key], fs_edr)
        print(
            f"  {key:19s} mean={np.mean(vals):.5g} SD={np.std(vals):.5g} "
            f"dominant EDR frequency={peak_freq:.3f} Hz"
        )

    keys = ["r_peak_amplitude", "heart_period", "qrs_area", "qrs_slope"]
    corr = np.corrcoef(np.vstack([edr_signals[k] for k in keys]))
    print("Pairwise EDR correlations (respiratory band):")
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            print(f"  {keys[i]} vs {keys[j]}: r={corr[i, j]:.3f}")

    make_figure(
        ecg=ecg,
        fs=fs,
        r_peaks=r_peaks_all,
        features=features,
        edr_signals=edr_signals,
        common_time=common_time,
        fs_edr=fs_edr,
        output_path=output_path,
    )
    print(f"Saved figure: {output_path}")


if __name__ == "__main__":
    main()
