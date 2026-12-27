#!/usr/bin/env python3
"""ECG processing and visualization: R-peak detection and outlier correction.

The program loads the supplied ECG recording and sampling rate, removes baseline
drift, detects R-peaks, detects and repairs extreme beat-morphology outliers, and
screens RR intervals for physiologic/robust outliers.  It saves an overview
figure to ``pred_results/ecg_processing_vis1_pred_result.png``.
"""

from __future__ import annotations

import pickle
import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import ndimage, signal


SCRIPT_DIR = Path(__file__).resolve().parent
DATA_SUBDIR = Path("benchmark") / "datasets" / "ecg_processing_data"
OUTPUT_PATH = (
    SCRIPT_DIR / "pred_results" / "ecg_processing_vis1_pred_result.png"
)


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def locate_data_dir() -> Path:
    """Find the dataset directory relative to the script or current directory."""
    candidates = [
        SCRIPT_DIR / DATA_SUBDIR,
        Path.cwd() / DATA_SUBDIR,
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        "Could not find benchmark/datasets/ecg_processing_data/ "
        f"under {SCRIPT_DIR} or {Path.cwd()}"
    )


def extract_ecg_signal(obj: object) -> np.ndarray:
    """Extract a 1-D signal array from common pickle container types."""
    if isinstance(obj, np.ndarray):
        arr = obj
    elif hasattr(obj, "columns") and hasattr(obj, "to_numpy"):
        # pandas DataFrame/Series
        columns = list(getattr(obj, "columns", []))
        if "ecg" in columns:
            arr = obj["ecg"].to_numpy()
        elif "ECG" in columns:
            arr = obj["ECG"].to_numpy()
        else:
            numeric = obj.select_dtypes(include=[np.number])
            if numeric.shape[1] == 0:
                raise ValueError("No numeric ECG column found in pickle data.")
            arr = numeric.iloc[:, 0].to_numpy()
    elif isinstance(obj, dict):
        for key in ("ecg", "ECG", "signal", "data", "values"):
            if key in obj:
                return extract_ecg_signal(obj[key])
        raise ValueError(f"No recognized ECG key in dictionary: {list(obj)}")
    else:
        arr = np.asarray(obj)

    arr = np.asarray(arr, dtype=float).squeeze()
    if arr.ndim != 1:
        arr = arr.reshape(-1)
    return arr


def load_recording(data_dir: Path) -> tuple[np.ndarray, float]:
    """Load the pickled ECG trace and the sampling rate text file."""
    pkl_path = data_dir / "ecg_data.pkl"
    fs_path = data_dir / "sampling_rate.txt"
    if not pkl_path.exists() or not fs_path.exists():
        raise FileNotFoundError(
            f"Expected ecg_data.pkl and sampling_rate.txt in {data_dir}"
        )

    with pkl_path.open("rb") as handle:
        obj = pickle.load(handle)
    ecg = extract_ecg_signal(obj)

    fs_text = fs_path.read_text(encoding="utf-8", errors="ignore")
    match = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", fs_text)
    if not match:
        raise ValueError(f"Could not parse sampling rate from {fs_path!r}.")
    fs = float(match.group(0))
    if not np.isfinite(fs) or fs <= 0:
        raise ValueError(f"Invalid sampling rate: {fs}")

    # Interpolate any missing/non-finite samples.
    finite = np.isfinite(ecg)
    if not np.all(finite):
        index = np.arange(ecg.size)
        if not finite.any():
            raise ValueError("The ECG signal contains no finite samples.")
        ecg = np.interp(index, index[finite], ecg[finite])

    return ecg, fs


# ---------------------------------------------------------------------------
# Signal processing, R-peak detection, and outlier correction
# ---------------------------------------------------------------------------
def zero_phase_bandpass(
    x: np.ndarray, fs: float, low: float, high: float, order: int = 3
) -> np.ndarray:
    """Apply a zero-phase Butterworth band-pass filter."""
    nyquist = fs / 2.0
    low = max(float(low), 1e-6)
    high = min(float(high), 0.98 * nyquist)
    if low >= high:
        return x.copy()
    sos = signal.butter(
        order, [low / nyquist, high / nyquist], btype="bandpass", output="sos"
    )
    try:
        return signal.sosfiltfilt(sos, x)
    except ValueError:
        # Fall back to causal filtering for very short recordings.
        return signal.sosfilt(sos, x)


def detect_r_peaks(
    raw: np.ndarray, fs: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return baseline-corrected ECG, detection envelope, and R-peak indices."""
    # Morphology-preserving signal with baseline wander and high-frequency noise
    # removed. Used for beat outlier assessment and plotting.
    clean = zero_phase_bandpass(raw, fs, 0.5, 40.0, order=3)

    # Pan-Tompkins-like accentuated QRS band for robust peak localization.
    detect = zero_phase_bandpass(raw, fs, 5.0, 25.0, order=3)
    window_len = max(3, int(round(0.08 * fs)))
    if window_len % 2 == 0:
        window_len += 1
    sigma = max(1.0, 0.02 * fs)
    kernel = signal.windows.gaussian(window_len, std=sigma)
    kernel /= kernel.sum()
    envelope = np.convolve(detect, kernel, mode="same")

    # Adaptive thresholds based on the robust upper tail of the envelope.
    p99 = float(np.percentile(envelope, 99.0))
    scale = max(p99, float(np.std(envelope)), 1e-9)
    min_distance = max(1, int(round(0.35 * fs)))  # refractory period (171 bpm)
    peaks, _ = signal.find_peaks(
        envelope,
        distance=min_distance,
        height=0.20 * scale,
        prominence=0.30 * scale,
    )

    # Refine each peak to the local maximum of the baseline-corrected trace.
    refined: list[int] = []
    search = max(1, int(round(0.03 * fs)))
    for peak in peaks:
        lo = max(0, int(peak) - search)
        hi = min(clean.size, int(peak) + search + 1)
        if hi > lo:
            refined.append(lo + int(np.argmax(clean[lo:hi])))

    r_peaks = np.asarray(sorted(set(refined)), dtype=int)
    return clean, envelope, r_peaks


def correct_outliers(
    clean: np.ndarray,
    r_peaks: np.ndarray,
    fs: float,
    morphology_corr_threshold: float = 0.97,
    rr_relative_threshold: float = 0.25,
) -> dict[str, object]:
    """Correct extreme morphology-outlier beats and screen RR intervals.

    Morphology outliers are beats whose correlation with a local median-beat
    template is below ``morphology_corr_threshold``. They are repaired by
    inserting a locally scaled, baseline-matched copy of the template with a
    short raised-cosine cross-fade. RR intervals are then flagged if they fall
    outside physiologic bounds or deviate by more than 25% from a 7-beat local
    median.
    """
    n_samples = clean.size
    corrected = clean.copy()

    pre = max(1, int(round(0.22 * fs)))
    post = max(1, int(round(0.33 * fs)))
    baseline_n = max(1, int(round(0.04 * fs)))
    valid_beat_positions = [
        idx
        for idx, peak in enumerate(r_peaks)
        if peak - pre >= 0 and peak + post < n_samples
    ]

    outlier_peak_indices: list[int] = []
    correlation_peaks = np.array([], dtype=int)
    correlations = np.array([], dtype=float)
    outlier_local = np.array([], dtype=int)
    outlier_correlations = np.array([], dtype=float)

    if valid_beat_positions:
        beats = np.asarray(
            [
                clean[r_peaks[i] - pre : r_peaks[i] + post]
                for i in valid_beat_positions
            ],
            dtype=float,
        )
        # Remove each beat's local baseline using its pre-QRS onset segment.
        beats = beats - np.median(beats[:, :baseline_n], axis=1, keepdims=True)
        n_beats = beats.shape[0]

        templates: list[np.ndarray] = []
        correlations = np.zeros(n_beats, dtype=float)
        max_shift = max(1, int(round(0.012 * fs)))  # about +/-3 samples at 256 Hz

        for k in range(n_beats):
            lo = max(0, k - 12)
            hi = min(n_beats, k + 13)
            neighbor_idx = [j for j in range(lo, hi) if j != k]
            if not neighbor_idx:
                neighbor_idx = [max(0, min(n_beats - 1, k))]
            template = np.median(beats[neighbor_idx], axis=0)
            templates.append(template)

            best_corr = -np.inf
            template_centered = template - float(np.mean(template))
            for shift in range(-max_shift, max_shift + 1):
                shifted = np.roll(beats[k], shift)
                shifted_centered = shifted - float(np.mean(shifted))
                denom = (
                    np.linalg.norm(shifted_centered)
                    * np.linalg.norm(template_centered)
                )
                corr = (
                    float(np.dot(shifted_centered, template_centered) / denom)
                    if denom > 1e-12
                    else 0.0
                )
                if corr > best_corr:
                    best_corr = corr
            correlations[k] = best_corr

        outlier_local = np.where(correlations < morphology_corr_threshold)[0]
        outlier_correlations = correlations[outlier_local]
        correlation_peaks = r_peaks[
            np.asarray(valid_beat_positions, dtype=int)
        ]

        fade = max(2, int(round(0.02 * fs)))
        for k in outlier_local:
            original_index = valid_beat_positions[k]
            peak = int(r_peaks[original_index])
            template = templates[k]

            # Scale the template to the local R-peak amplitude of clean beats.
            lo = max(0, k - 10)
            hi = min(n_beats, k + 11)
            good_neighbors = [
                j
                for j in range(lo, hi)
                if j != k and correlations[j] >= morphology_corr_threshold
            ]
            if not good_neighbors:
                good_neighbors = [j for j in range(lo, hi) if j != k]
            if good_neighbors:
                neighbor_peaks = np.array(
                    [
                        clean[r_peaks[valid_beat_positions[j]]]
                        for j in good_neighbors
                    ],
                    dtype=float,
                )
                local_peak_amplitude = float(np.median(neighbor_peaks))
            else:
                local_peak_amplitude = float(clean[peak])

            template_baseline = float(np.median(template[:baseline_n]))
            template_peak_height = float(np.max(template) - template_baseline)
            scale = local_peak_amplitude / max(template_peak_height, 1e-9)
            replacement = (template - template_baseline) * scale

            # Match the local baseline at the edges of the replacement window.
            edge_len = max(1, int(round(0.03 * fs)))
            edge_values = np.concatenate(
                [
                    clean[peak - pre : peak - pre + edge_len],
                    clean[peak + post - edge_len : peak + post],
                ]
            )
            replacement += float(np.median(edge_values))

            # Raised-cosine cross-fade at both ends.
            win = np.ones(replacement.size, dtype=float)
            fade_actual = min(fade, max(1, replacement.size // 2))
            ramp = 0.5 - 0.5 * np.cos(
                np.pi * np.arange(fade_actual) / max(fade_actual - 1, 1)
            )
            win[:fade_actual] = ramp
            win[-fade_actual:] = ramp[::-1]

            sl = slice(peak - pre, peak + post)
            corrected[sl] = clean[sl] * (1.0 - win) + replacement * win
            outlier_peak_indices.append(original_index)

    # ---- RR interval outlier screening/correction -------------------------
    rr = np.diff(r_peaks) / fs if r_peaks.size > 1 else np.array([], dtype=float)
    rr_corrected = rr.copy()
    rr_outlier_mask = np.zeros(rr.size, dtype=bool)
    if rr.size:
        local_median = ndimage.median_filter(rr, size=7, mode="nearest")
        rr_outlier_mask = (
            (rr < 0.30)
            | (rr > 2.00)
            | (np.abs(rr - local_median) > rr_relative_threshold * local_median)
        )
        if np.any(rr_outlier_mask) and not np.all(rr_outlier_mask):
            idx = np.arange(rr.size)
            rr_corrected[rr_outlier_mask] = np.interp(
                idx[rr_outlier_mask],
                idx[~rr_outlier_mask],
                rr[~rr_outlier_mask],
            )

    return {
        "corrected": corrected,
        "outlier_peak_indices": np.asarray(outlier_peak_indices, dtype=int),
        "outlier_correlations": outlier_correlations,
        "correlation_peaks": correlation_peaks,
        "correlations": correlations,
        "rr": rr,
        "rr_corrected": rr_corrected,
        "rr_outlier_mask": rr_outlier_mask,
    }


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def make_overview_figure(
    raw: np.ndarray,
    fs: float,
    r_peaks: np.ndarray,
    clean: np.ndarray,
    result: dict[str, object],
    output_path: Path,
) -> None:
    """Create and save the multi-panel ECG processing overview figure."""
    corrected = np.asarray(result["corrected"], dtype=float)
    outlier_idx = np.asarray(result["outlier_peak_indices"], dtype=int)
    outlier_peaks = r_peaks[outlier_idx] if outlier_idx.size else outlier_idx
    rr = np.asarray(result["rr"], dtype=float)
    rr_corrected = np.asarray(result["rr_corrected"], dtype=float)
    rr_bad = np.asarray(result["rr_outlier_mask"], dtype=bool)

    duration_s = raw.size / fs
    duration_min = duration_s / 60.0
    time_min = np.arange(raw.size) / fs / 60.0
    peak_time_min = r_peaks / fs / 60.0
    outlier_time_s = outlier_peaks / fs
    outlier_time_min = outlier_time_s / 60.0
    mean_hr = 60.0 / float(np.mean(rr_corrected)) if rr_corrected.size else np.nan
    mean_rr_ms = float(np.mean(rr_corrected) * 1000.0) if rr_corrected.size else np.nan
    sdnn_ms = (
        float(np.std(rr_corrected, ddof=1) * 1000.0)
        if rr_corrected.size > 1
        else 0.0
    )

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10.5,
            "axes.titlesize": 12.5,
            "axes.titleweight": "bold",
            "axes.labelsize": 10.5,
            "axes.edgecolor": "#475569",
            "axes.linewidth": 0.8,
            "axes.grid": True,
            "grid.color": "#e2e8f0",
            "grid.linewidth": 0.6,
            "grid.alpha": 0.9,
            "legend.frameon": True,
            "legend.framealpha": 0.94,
            "legend.edgecolor": "#cbd5e1",
            "xtick.color": "#334155",
            "ytick.color": "#334155",
            "figure.facecolor": "white",
        }
    )

    colors = {
        "raw": "#64748b",
        "peak": "#dc2626",
        "outlier": "#ea580c",
        "corrected": "#0f766e",
        "before": "#94a3b8",
        "after": "#1d4ed8",
        "shade": "#fdba74",
        "rr": "#334155",
        "median": "#15803d",
    }

    fig = plt.figure(figsize=(16.0, 13.0), facecolor="white")
    gs = fig.add_gridspec(
        4,
        1,
        height_ratios=[2.25, 2.25, 2.9, 2.25],
        hspace=0.44,
        left=0.065,
        right=0.935,
        top=0.905,
        bottom=0.055,
    )

    fig.suptitle(
        "ECG Processing Overview: R-Peak Detection & Outlier Correction",
        fontsize=19,
        fontweight="bold",
        color="#0f172a",
        y=0.972,
    )
    fig.text(
        0.5,
        0.941,
        (
            f"Duration {duration_min:.2f} min  |  {fs:g} Hz  |  "
            f"{raw.size:,} samples  |  {len(r_peaks)} R-peaks detected  |  "
            f"Mean HR {mean_hr:.1f} bpm  |  "
            f"{outlier_peaks.size} outlier beats corrected  |  "
            f"{int(rr_bad.sum())} RR outliers corrected"
        ),
        ha="center",
        va="center",
        fontsize=10.8,
        color="#334155",
    )

    # ------------------------------------------------------------------
    # Panel A: raw overview + detected R-peaks + flagged outlier beats
    # ------------------------------------------------------------------
    ax = fig.add_subplot(gs[0])
    ax.plot(
        time_min,
        raw,
        color=colors["raw"],
        linewidth=0.30,
        alpha=0.92,
        label="Raw ECG",
        rasterized=True,
    )
    ax.scatter(
        peak_time_min,
        raw[r_peaks],
        s=5,
        color=colors["peak"],
        edgecolors="none",
        zorder=4,
        label=f"Detected R-peaks (n={len(r_peaks)})",
    )
    if outlier_peaks.size:
        for t_out in outlier_time_s:
            ax.axvspan(
                max(0.0, (t_out - 0.16) / 60.0),
                min(duration_min, (t_out + 0.16) / 60.0),
                color=colors["shade"],
                alpha=0.32,
                linewidth=0,
                zorder=1,
            )
        ax.scatter(
            outlier_time_min,
            raw[outlier_peaks],
            s=58,
            facecolors="none",
            edgecolors=colors["outlier"],
            linewidths=1.5,
            zorder=5,
            label=f"Flagged outlier beats (n={outlier_peaks.size})",
        )
    ax.set_xlim(0.0, duration_min)
    ax.set_ylabel("Raw ECG (ADC units)")
    ax.set_title(
        "A   Raw ECG overview with detected R-peaks and flagged outlier beats",
        loc="left",
        pad=8,
    )
    ax.legend(loc="upper right", ncol=3, fontsize=8.4, borderpad=0.5)

    # ------------------------------------------------------------------
    # Panel B: baseline-corrected / outlier-corrected overview
    # ------------------------------------------------------------------
    ax = fig.add_subplot(gs[1])
    ax.plot(
        time_min,
        corrected,
        color=colors["corrected"],
        linewidth=0.32,
        alpha=0.95,
        label="Outlier-corrected ECG (0.5–40 Hz)",
        rasterized=True,
    )
    ax.scatter(
        peak_time_min,
        corrected[r_peaks],
        s=5,
        color=colors["peak"],
        edgecolors="none",
        zorder=4,
        label="R-peak locations",
    )
    if outlier_peaks.size:
        for t_out in outlier_time_s:
            ax.axvspan(
                max(0.0, (t_out - 0.16) / 60.0),
                min(duration_min, (t_out + 0.16) / 60.0),
                color=colors["shade"],
                alpha=0.26,
                linewidth=0,
                zorder=1,
            )
        ax.scatter(
            outlier_time_min,
            corrected[outlier_peaks],
            s=58,
            facecolors="none",
            edgecolors=colors["outlier"],
            linewidths=1.5,
            zorder=5,
            label="Corrected outlier beats",
        )
    ax.set_xlim(0.0, duration_min)
    ax.set_ylabel("Filtered ECG (ADC units)")
    ax.set_title(
        "B   Processed ECG after baseline removal and outlier-beat correction",
        loc="left",
        pad=8,
    )
    ax.legend(loc="upper right", ncol=3, fontsize=8.4, borderpad=0.5)

    # ------------------------------------------------------------------
    # Panel C: zoomed comparison around the densest outlier-beat cluster
    # ------------------------------------------------------------------
    ax = fig.add_subplot(gs[2])
    if outlier_time_s.size:
        if outlier_time_s.size > 1:
            density = np.array(
                [
                    np.sum(np.abs(outlier_time_s - t) <= 5.0)
                    for t in outlier_time_s
                ]
            )
            densest = outlier_time_s[int(np.argmax(density))]
            cluster = outlier_time_s[
                np.abs(outlier_time_s - densest) <= 5.0
            ]
            zoom_center = float(np.median(cluster))
        else:
            zoom_center = float(outlier_time_s[0])
    else:
        zoom_center = float(min(480.0, duration_s / 2.0))

    half_window = min(8.0, max(5.0, duration_s / 8.0))
    zoom_start = max(0.0, zoom_center - half_window)
    zoom_end = min(duration_s, zoom_center + half_window)
    i0 = int(round(zoom_start * fs))
    i1 = min(raw.size, int(round(zoom_end * fs)))
    zoom_t = np.arange(i0, i1) / fs

    ax.plot(
        zoom_t,
        clean[i0:i1],
        color=colors["before"],
        linewidth=1.55,
        alpha=0.90,
        label="Before correction (filtered)",
        zorder=2,
    )
    ax.plot(
        zoom_t,
        corrected[i0:i1],
        color=colors["after"],
        linewidth=1.10,
        alpha=0.98,
        label="After outlier correction",
        zorder=3,
    )

    in_view = (r_peaks >= i0) & (r_peaks < i1)
    ax.scatter(
        r_peaks[in_view] / fs,
        corrected[r_peaks[in_view]],
        s=22,
        color=colors["peak"],
        edgecolors="white",
        linewidths=0.45,
        zorder=6,
        label="R-peaks",
    )

    span_labeled = False
    point_labeled = False
    for idx, t_out in zip(outlier_idx, outlier_time_s):
        if zoom_start <= t_out <= zoom_end:
            ax.axvspan(
                max(zoom_start, t_out - pre_seconds(fs, 0.22)),
                min(zoom_end, t_out + pre_seconds(fs, 0.33)),
                color=colors["shade"],
                alpha=0.23,
                linewidth=0,
                zorder=0,
                label=(
                    "Corrected outlier-beat window" if not span_labeled else None
                ),
            )
            span_labeled = True
            p = int(r_peaks[idx])
            if i0 <= p < i1:
                ax.scatter(
                    [t_out],
                    [corrected[p]],
                    s=95,
                    facecolors="none",
                    edgecolors=colors["outlier"],
                    linewidths=1.7,
                    zorder=7,
                    label=(
                        "Corrected outlier beat" if not point_labeled else None
                    ),
                )
                point_labeled = True

    # Leave headroom above the waveform for the legend and annotation.
    y_low, y_high = ax.get_ylim()
    ax.set_ylim(y_low, y_high + 0.30 * (y_high - y_low))

    # Add an annotation pointing to the strongest morphology outlier if shown.
    outlier_correlations = np.asarray(
        result.get("outlier_correlations", []), dtype=float
    )
    if outlier_idx.size and outlier_correlations.size == outlier_idx.size:
        strongest_local = int(np.argmin(outlier_correlations))
        strongest_peak = int(outlier_peaks[strongest_local])
        strongest_corr = float(outlier_correlations[strongest_local])
        strongest_t = strongest_peak / fs
        if zoom_start <= strongest_t <= zoom_end:
            y_peak = float(corrected[strongest_peak])
            y_min, y_max = ax.get_ylim()
            ax.annotate(
                f"Repaired beat\n(r = {strongest_corr:.2f})",
                xy=(strongest_t, y_peak),
                xytext=(zoom_start + 0.7, y_max - 0.19 * (y_max - y_min)),
                fontsize=8.8,
                color="#7c2d12",
                arrowprops={
                    "arrowstyle": "->",
                    "color": colors["outlier"],
                    "lw": 1.2,
                },
                bbox={
                    "boxstyle": "round,pad=0.3",
                    "facecolor": "#fff7ed",
                    "edgecolor": "#fdba74",
                    "alpha": 0.95,
                },
                zorder=8,
            )

    ax.set_xlim(zoom_start, zoom_end)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("ECG amplitude (ADC units)")
    ax.set_title(
        "C   Zoomed view: template-based repair of extreme outlier beats",
        loc="left",
        pad=8,
    )
    ax.legend(
        loc="upper right",
        ncol=3,
        fontsize=7.9,
        borderpad=0.45,
        columnspacing=0.9,
    )

    # ------------------------------------------------------------------
    # Panel D: RR interval / heart-rate overview with correction bounds
    # ------------------------------------------------------------------
    ax = fig.add_subplot(gs[3])
    if rr.size:
        rr_time_min = r_peaks[1:] / fs / 60.0
        local_median = ndimage.median_filter(rr, size=7, mode="nearest")
        lower = local_median * (1.0 - 0.25)
        upper = local_median * (1.0 + 0.25)

        ax.fill_between(
            rr_time_min,
            lower,
            upper,
            color="#22c55e",
            alpha=0.10,
            linewidth=0,
            label="±25% local-median acceptance band",
        )
        ax.plot(
            rr_time_min,
            local_median,
            color=colors["median"],
            linewidth=1.0,
            linestyle="--",
            alpha=0.85,
            label="7-beat local median RR",
        )
        ax.plot(
            rr_time_min,
            rr,
            color="#cbd5e1",
            linewidth=0.7,
            zorder=2,
        )
        good = ~rr_bad
        ax.scatter(
            rr_time_min[good],
            rr[good],
            s=8,
            color=colors["rr"],
            alpha=0.72,
            edgecolors="none",
            zorder=3,
            label=f"RR intervals ({int(good.sum())})",
        )
        if np.any(rr_bad):
            ax.scatter(
                rr_time_min[rr_bad],
                rr[rr_bad],
                s=34,
                color=colors["outlier"],
                marker="^",
                zorder=5,
                label="Flagged RR outliers",
            )
            ax.scatter(
                rr_time_min[rr_bad],
                rr_corrected[rr_bad],
                s=34,
                color="#16a34a",
                marker="x",
                linewidths=1.2,
                zorder=6,
                label="Corrected RR values",
            )

        # Keep reasonable y limits so the acceptance band remains readable.
        data_low = min(float(np.min(lower)), float(np.min(rr)))
        data_high = max(float(np.max(upper)), float(np.max(rr)))
        pad = max(0.03, 0.06 * (data_high - data_low))
        ax.set_ylim(data_low - pad, data_high + pad)

        ax.set_xlim(0.0, duration_min)
        ax.set_xlabel("Time (min)")
        ax.set_ylabel("RR interval (s)")

        secax = ax.secondary_yaxis(
            "right",
            functions=(lambda x: 60.0 / np.maximum(x, 1e-9), lambda x: 60.0 / np.maximum(x, 1e-9)),
        )
        secax.set_ylabel("Heart rate (bpm)")
        secax.grid(False)

        stats_text = (
            f"Mean RR = {mean_rr_ms:.0f} ms   |   "
            f"SDNN = {sdnn_ms:.0f} ms   |   "
            f"Mean HR = {mean_hr:.1f} bpm   |   "
            f"RR outliers corrected = {int(rr_bad.sum())}"
        )
        ax.text(
            0.012,
            0.045,
            stats_text,
            transform=ax.transAxes,
            ha="left",
            va="bottom",
            fontsize=8.6,
            color="#1e293b",
            bbox={
                "boxstyle": "round,pad=0.32",
                "facecolor": "white",
                "edgecolor": "#cbd5e1",
                "alpha": 0.90,
            },
            zorder=8,
        )
        ax.legend(
            loc="upper right",
            ncol=3,
            fontsize=8.2,
            borderpad=0.45,
            columnspacing=1.0,
        )

    ax.set_title(
        "D   RR-interval and heart-rate overview with robust outlier bounds",
        loc="left",
        pad=8,
    )

    fig.text(
        0.5,
        0.012,
        (
            "Pipeline: 0.5–40 Hz zero-phase Butterworth baseline/noise removal  •  "
            "5–25 Hz QRS band + Gaussian smoothing + adaptive peak detection  •  "
            "local median-beat template correlation (< 0.97) flags and repairs outlier beats  •  "
            "RR screening: physiologic bounds and ±25% of a 7-beat local median"
        ),
        ha="center",
        va="bottom",
        fontsize=8.2,
        color="#64748b",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, facecolor="white", bbox_inches="tight")
    plt.close(fig)


def pre_seconds(fs: float, seconds: float) -> float:
    """Helper to mirror the integer pre/post beat window used in correction."""
    return int(round(seconds * fs)) / fs


def main() -> None:
    data_dir = locate_data_dir()
    raw, fs = load_recording(data_dir)
    clean, _envelope, r_peaks = detect_r_peaks(raw, fs)
    result = correct_outliers(clean, r_peaks, fs)

    make_overview_figure(raw, fs, r_peaks, clean, result, OUTPUT_PATH)

    print(f"Loaded {raw.size:,} samples at {fs:g} Hz from {data_dir}")
    print(f"Detected {len(r_peaks)} R-peaks (mean HR ~"
          f"{60.0 / np.mean(result['rr_corrected']):.1f} bpm)")
    print(f"Corrected {len(result['outlier_peak_indices'])} morphology-outlier beats")
    print(f"Corrected {int(np.sum(result['rr_outlier_mask']))} RR-interval outliers")
    print(f"Saved figure: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
