#!/usr/bin/env python3
"""Extract ECG-derived respiration (EDR) with four methods and plot them.

The program reads an ECG record, detects the R peaks, computes the beat-to-beat
heart period (R-R interval), and derives four respiratory surrogates from the
ECG:

1. R-peak amplitude (RPA), baseline corrected.
2. Heart period / R-R interval (RRI).
3. Absolute QRS area, baseline corrected.
4. First principal component of the aligned QRS complexes (QRS morphology PCA).

Running the script without arguments uses
``benchmark/datasets/biosignals/ecg_1000hz.csv`` and writes
``pred_results/EDR_analyze_pred.png`` relative to this file.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.interpolate import interp1d
from scipy.signal import butter, find_peaks, sosfiltfilt


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = (
    SCRIPT_DIR / "benchmark" / "datasets" / "biosignals" / "ecg_1000hz.csv"
)
DEFAULT_OUTPUT = SCRIPT_DIR / "pred_results" / "EDR_analyze_pred.png"

COLORS = {
    "rpa": "#1f77b4",
    "rri": "#ff7f0e",
    "qrs_area": "#2ca02c",
    "qrs_pca": "#d62728",
}

METHOD_LABELS = {
    "rpa": "R-peak amplitude (RPA)",
    "rri": "Heart period / R-R interval (RRI)",
    "qrs_area": "QRS absolute area",
    "qrs_pca": "QRS morphology PCA (PC1)",
}

METHOD_UNITS = {
    "rpa": "Amplitude (a.u.)",
    "rri": "Heart period (ms)",
    "qrs_area": "Area (a.u.)",
    "qrs_pca": "PC1 score (a.u.)",
}


def infer_fs(path: Path, explicit_fs: float | None) -> float:
    """Return the sampling frequency from the CLI or a ``*_1000hz`` filename."""
    if explicit_fs is not None:
        return float(explicit_fs)
    match = re.search(r"(\d+(?:\.\d+)?)\s*hz", path.stem, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    print("Warning: sampling frequency not found in filename; assuming 1000 Hz.")
    return 1000.0


def load_ecg(path: Path) -> tuple[np.ndarray, str]:
    """Load the ECG column from a CSV file and repair missing samples."""
    df = pd.read_csv(path)
    if df.empty:
        raise ValueError(f"The input file is empty: {path}")

    columns = list(df.columns)
    ecg_col = next(
        (c for c in columns if str(c).strip().lower() == "ecg"), None
    )
    if ecg_col is None:
        ecg_col = next(
            (c for c in columns if "ecg" in str(c).strip().lower()), None
        )
    if ecg_col is None:
        numeric_cols = [
            c for c in columns if pd.api.types.is_numeric_dtype(df[c])
        ]
        if not numeric_cols:
            raise ValueError(f"No numeric ECG column found in {path}")
        ecg_col = numeric_cols[0]

    ecg = pd.to_numeric(df[ecg_col], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(ecg)
    if valid.sum() < 3:
        raise ValueError("The ECG column does not contain enough finite samples.")
    if not valid.all():
        sample_index = np.arange(len(ecg))
        ecg = np.interp(sample_index, sample_index[valid], ecg[valid])
    return ecg, str(ecg_col)


def bandpass_ecg(ecg: np.ndarray, fs: float) -> np.ndarray:
    """Band-pass filter the ECG to remove baseline wander and high-frequency noise."""
    nyquist = 0.5 * fs
    low = 0.5
    high = min(40.0, 0.45 * fs)
    if low >= high:
        low = 0.05 * fs
        high = 0.45 * fs
    sos = butter(4, [low / nyquist, high / nyquist], btype="band", output="sos")
    return sosfiltfilt(sos, ecg - np.median(ecg))


def detect_r_peaks(filtered_ecg: np.ndarray, fs: float) -> tuple[np.ndarray, float]:
    """Detect positive R peaks and return their sample indices and polarity."""
    upper = np.percentile(filtered_ecg, 99.5)
    lower = np.percentile(filtered_ecg, 0.5)
    polarity = 1.0 if abs(upper) >= abs(lower) else -1.0
    signal = filtered_ecg * polarity

    min_distance = max(1, int(round(0.30 * fs)))
    prominence = max(
        0.35 * max(np.percentile(signal, 99.0), 0.0),
        0.5 * float(np.std(signal)),
        1e-9,
    )
    peaks, _ = find_peaks(
        signal, distance=min_distance, prominence=prominence
    )

    # Keep only prominent positive peaks, if a flat/noisy trace produced extras.
    if peaks.size:
        keep = signal[peaks] > 0.15 * np.percentile(signal, 99.0)
        peaks = peaks[keep]
    if peaks.size < 4:
        raise ValueError(
            "Could not reliably detect at least four R peaks in the ECG signal."
        )
    return peaks, polarity


def extract_edr(
    filtered_ecg: np.ndarray, peaks: np.ndarray, fs: float
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray]], np.ndarray, np.ndarray]:
    """Compute heart periods and four beat-wise EDR surrogate series.

    Returns
    -------
    methods
        Mapping method name -> (time in seconds, value per beat).
    rr_ms
        Beat-to-beat heart period in milliseconds.
    t_rr
        Midpoint time of each R-R interval in seconds.
    """
    if peaks.size < 5:
        raise ValueError("At least five R peaks are needed for EDR extraction.")

    # Heart period: R-R interval in ms, placed at the interval midpoint.
    rr_ms = np.diff(peaks).astype(float) / fs * 1000.0
    t_rr = (peaks[:-1] + peaks[1:]).astype(float) / (2.0 * fs)

    # Beats used for morphology-based EDR need enough context on both sides.
    left_margin = int(round(0.18 * fs))
    right_margin = int(round(0.18 * fs))
    valid = (peaks >= left_margin) & (peaks <= len(filtered_ecg) - right_margin)
    valid_peaks = peaks[valid]
    if valid_peaks.size < 5:
        valid_peaks = peaks
    t_beat = valid_peaks.astype(float) / fs

    rpa_values = []
    qrs_area_values = []
    qrs_segments = []

    pre_end_shift = max(1, int(round(0.05 * fs)))
    pre_start_shift = max(pre_end_shift + 1, int(round(0.10 * fs)))
    qrs_left = max(1, int(round(0.07 * fs)))
    qrs_right = max(1, int(round(0.11 * fs)))
    pca_left = max(1, int(round(0.10 * fs)))
    pca_right = max(1, int(round(0.12 * fs)))

    for pk in valid_peaks:
        pre_start = max(0, pk - pre_start_shift)
        pre_end = max(pre_start + 1, pk - pre_end_shift)
        baseline = float(np.median(filtered_ecg[pre_start:pre_end]))

        # 1. R-peak amplitude relative to the PR-segment baseline.
        rpa_values.append(float(filtered_ecg[pk] - baseline))

        # 3. Absolute area under the baseline-corrected QRS complex.
        q0 = max(0, pk - qrs_left)
        q1 = min(len(filtered_ecg), pk + qrs_right)
        qrs = filtered_ecg[q0:q1] - baseline
        area = float(np.trapezoid(np.abs(qrs), dx=1.0 / fs))
        qrs_area_values.append(area)

        # 4. Segment used for QRS morphology PCA.
        p0 = max(0, pk - pca_left)
        p1 = min(len(filtered_ecg), pk + pca_right)
        segment = filtered_ecg[p0:p1] - baseline
        qrs_segments.append(segment)

    rpa_values = np.asarray(rpa_values, dtype=float)
    qrs_area_values = np.asarray(qrs_area_values, dtype=float)

    # Align QRS segments to a fixed length (normally they already are) and
    # obtain the first morphology principal component.
    min_len = min(segment.size for segment in qrs_segments)
    qrs_matrix = np.vstack([segment[:min_len] for segment in qrs_segments])
    centered = qrs_matrix - qrs_matrix.mean(axis=0, keepdims=True)
    u, s, _ = np.linalg.svd(centered, full_matrices=False)
    pca_values = u[:, 0] * s[0]
    if np.std(pca_values) > 0 and np.std(rpa_values) > 0:
        if np.corrcoef(pca_values, rpa_values)[0, 1] < 0:
            pca_values = -pca_values
    pca_values = pca_values[: valid_peaks.size]

    methods = {
        "rpa": (t_beat, rpa_values),
        "rri": (t_rr, rr_ms),
        "qrs_area": (t_beat, qrs_area_values),
        "qrs_pca": (t_beat, pca_values),
    }
    return methods, rr_ms, t_rr


def resample_edr_methods(
    methods: dict[str, tuple[np.ndarray, np.ndarray]]
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Interpolate all EDR methods onto a common 4 Hz time base and z-score."""
    start = max(float(t[0]) for t, _ in methods.values())
    end = min(float(t[-1]) for t, _ in methods.values())
    if end <= start:
        start = min(float(t[0]) for t, _ in methods.values())
        end = max(float(t[-1]) for t, _ in methods.values())
    t_common = np.arange(start, end + 1e-9, 0.25)
    if t_common.size < 2:
        t_common = np.linspace(start, end, 2)

    normalized: dict[str, np.ndarray] = {}
    for name, (t, values) in methods.items():
        interpolator = interp1d(
            t,
            values,
            kind="linear",
            bounds_error=False,
            fill_value=(float(values[0]), float(values[-1])),
        )
        series = np.asarray(interpolator(t_common), dtype=float)
        std = float(np.std(series))
        if std < 1e-12:
            normalized[name] = np.zeros_like(series)
        else:
            normalized[name] = (series - float(np.mean(series))) / std
    return t_common, normalized


def estimate_dominant_frequency(
    times: np.ndarray, values: np.ndarray
) -> float | None:
    """Estimate the dominant EDR frequency in the plausible respiration band."""
    if times.size < 4:
        return None
    dt = float(np.median(np.diff(times)))
    if dt <= 0:
        return None
    uniform_t = np.arange(times[0], times[-1], dt)
    uniform_y = np.interp(uniform_t, times, values)
    uniform_y = uniform_y - np.mean(uniform_y)
    if np.std(uniform_y) < 1e-12:
        return None
    freqs = np.fft.rfftfreq(uniform_y.size, d=dt)
    power = np.abs(np.fft.rfft(uniform_y * np.hanning(uniform_y.size)))
    mask = (freqs >= 0.08) & (freqs <= 0.60)
    if not np.any(mask):
        return None
    return float(freqs[mask][np.argmax(power[mask])])


def create_figure(
    ecg: np.ndarray,
    filtered_ecg: np.ndarray,
    fs: float,
    peaks: np.ndarray,
    polarity: float,
    methods: dict[str, tuple[np.ndarray, np.ndarray]],
    rr_ms: np.ndarray,
    t_rr: np.ndarray,
    output_path: Path,
    input_path: Path,
    column_name: str,
) -> None:
    """Create and save the multi-panel EDR analysis figure."""
    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.titlesize": 12,
            "axes.labelsize": 10,
            "legend.fontsize": 9,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )

    duration = len(ecg) / fs
    t_ecg = np.arange(len(ecg), dtype=float) / fs
    display_ecg = ecg * polarity
    peak_times = peaks.astype(float) / fs
    mean_rr = float(np.mean(rr_ms))
    sd_rr = float(np.std(rr_ms, ddof=1)) if rr_ms.size > 1 else 0.0
    mean_hr = 60_000.0 / mean_rr

    t_common, normalized = resample_edr_methods(methods)

    fig = plt.figure(figsize=(16, 15.5))
    gs = fig.add_gridspec(
        4,
        2,
        height_ratios=[1.65, 1.35, 1.7, 2.75],
        hspace=0.38,
        wspace=0.18,
    )
    fig.subplots_adjust(
        left=0.065, right=0.985, top=0.925, bottom=0.045
    )
    fig.suptitle(
        "ECG-Derived Respiration (EDR) Analysis",
        fontsize=19,
        fontweight="bold",
        y=0.975,
    )

    # A. ECG with detected R peaks.
    ax_ecg = fig.add_subplot(gs[0, :])
    ax_ecg.plot(
        t_ecg,
        display_ecg,
        color="#2c3e50",
        linewidth=0.7,
        alpha=0.85,
        label="ECG",
    )
    ax_ecg.plot(
        peak_times,
        display_ecg[peaks],
        linestyle="none",
        marker="o",
        markersize=4.5,
        markerfacecolor="#e74c3c",
        markeredgecolor="white",
        markeredgewidth=0.65,
        label=f"Detected R peaks (n={peaks.size})",
        zorder=5,
    )
    ax_ecg.set_xlim(0, duration)
    ax_ecg.set_xlabel("Time (s)")
    ax_ecg.set_ylabel("ECG amplitude (a.u.)")
    ax_ecg.set_title(
        f"A  ECG signal and R-peak detection  "
        f"(mean heart rate: {mean_hr:.1f} bpm)"
    )
    ax_ecg.legend(loc="upper right", ncol=2, frameon=True, framealpha=0.9)

    # B. Heart period.
    ax_hp = fig.add_subplot(gs[1, :])
    ax_hp.plot(
        t_rr,
        rr_ms,
        color="#8e44ad",
        linewidth=1.6,
        marker="o",
        markersize=3.6,
        label="Beat-to-beat R-R interval",
    )
    ax_hp.axhline(
        mean_rr,
        color="#2c3e50",
        linestyle="--",
        linewidth=1.2,
        label=f"Mean = {mean_rr:.1f} ms",
    )
    ax_hp.fill_between(
        [0, duration],
        mean_rr - sd_rr,
        mean_rr + sd_rr,
        color="#8e44ad",
        alpha=0.12,
        label=f"Mean ± 1 SD ({sd_rr:.1f} ms)",
    )
    ax_hp.set_xlim(0, duration)
    ax_hp.set_xlabel("Time (s)")
    ax_hp.set_ylabel("Heart period (ms)")
    ax_hp.set_title(
        f"B  Heart period (R-R interval): "
        f"{mean_rr:.1f} ± {sd_rr:.1f} ms  |  {mean_hr:.1f} bpm"
    )
    ax_hp.legend(loc="upper right", ncol=3, frameon=True, framealpha=0.9)

    # C. Normalized comparison of the four EDR methods.
    ax_cmp = fig.add_subplot(gs[2, :])
    for name in ("rpa", "rri", "qrs_area", "qrs_pca"):
        ax_cmp.plot(
            t_common,
            normalized[name],
            color=COLORS[name],
            linewidth=1.8,
            alpha=0.92,
            label=METHOD_LABELS[name],
        )
    ax_cmp.axhline(0.0, color="#666666", linewidth=0.8)
    ax_cmp.set_xlim(t_common[0], t_common[-1])
    ax_cmp.set_xlabel("Time (s)")
    ax_cmp.set_ylabel("Normalized EDR (z-score)")
    ax_cmp.set_title(
        "C  Comparison of the four EDR methods (each standardized to zero mean, unit variance)"
    )
    ax_cmp.legend(
        loc="upper right", ncol=2, frameon=True, framealpha=0.9
    )

    # D. Individual raw EDR series.
    bottom_gs = gs[3, :].subgridspec(2, 2, hspace=0.42, wspace=0.18)
    panel_letters = {"rpa": "D", "rri": "E", "qrs_area": "F", "qrs_pca": "G"}
    for index, name in enumerate(("rpa", "rri", "qrs_area", "qrs_pca")):
        ax = fig.add_subplot(bottom_gs[index // 2, index % 2])
        t_values, values = methods[name]
        ax.plot(
            t_values,
            values,
            color=COLORS[name],
            linewidth=1.45,
            marker="o",
            markersize=3.0,
            alpha=0.9,
        )
        ax.axhline(
            float(np.mean(values)),
            color="#555555",
            linestyle=":",
            linewidth=0.9,
        )
        ax.set_xlim(0, duration)
        ax.set_xlabel("Time (s)")
        ax.set_ylabel(METHOD_UNITS[name])
        ax.set_title(f"{panel_letters[name]}  {METHOD_LABELS[name]} EDR")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=220, facecolor="white")
    plt.close(fig)

    print(f"Input file        : {input_path}")
    print(f"ECG column        : {column_name}")
    print(f"Sampling frequency: {fs:g} Hz")
    print(
        f"Detected R peaks  : {peaks.size} "
        f"(first at {peak_times[0]:.3f} s, last at {peak_times[-1]:.3f} s)"
    )
    print(
        f"Heart period      : {mean_rr:.1f} ± {sd_rr:.1f} ms "
        f"({mean_rr / 1000.0:.3f} s), mean HR {mean_hr:.1f} bpm"
    )
    print("EDR methods       :")
    for name in ("rpa", "rri", "qrs_area", "qrs_pca"):
        t_values, values = methods[name]
        dominant = estimate_dominant_frequency(t_values, values)
        dom_text = f", dominant frequency {dominant:.2f} Hz" if dominant else ""
        print(
            f"  - {METHOD_LABELS[name]}: "
            f"{values.size} beats, range [{np.min(values):.4g}, "
            f"{np.max(values):.4g}]{dom_text}"
        )
    print(f"Saved figure      : {output_path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract and compare four ECG-derived respiration (EDR) methods."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"Path to the ECG CSV file (default: {DEFAULT_INPUT})",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=None,
        help="Sampling frequency in Hz (default: inferred from the filename).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output figure path (default: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    input_path = args.input.resolve()
    output_path = args.output.resolve()
    if not input_path.exists():
        raise FileNotFoundError(f"Input ECG file not found: {input_path}")

    fs = infer_fs(input_path, args.fs)
    ecg, column_name = load_ecg(input_path)
    filtered_ecg = bandpass_ecg(ecg, fs)
    peaks, polarity = detect_r_peaks(filtered_ecg, fs)
    methods, rr_ms, t_rr = extract_edr(filtered_ecg, peaks, fs)
    create_figure(
        ecg=ecg,
        filtered_ecg=filtered_ecg,
        fs=fs,
        peaks=peaks,
        polarity=polarity,
        methods=methods,
        rr_ms=rr_ms,
        t_rr=t_rr,
        output_path=output_path,
        input_path=input_path,
        column_name=column_name,
    )


if __name__ == "__main__":
    main()
