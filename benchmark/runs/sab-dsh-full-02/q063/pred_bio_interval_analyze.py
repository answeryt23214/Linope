#!/usr/bin/env python3
"""Analyze resting-state ECG and RSP signals from bio_resting_5min_100hz.csv.

The script:
  1. Loads the 5-minute resting-state recording (100 Hz, ECG/RSP/PPG columns).
  2. Cleans the ECG and RSP signals with zero-phase Butterworth band-pass filters.
  3. Detects R-peaks (ECG) via a template-matched QRS detector and inspiratory
     peaks (RSP) via prominence-based peak detection.
  4. Corrects physiologically implausible/artifact intervals (short false peaks
     are removed, missed beats/breaths inside long gaps are re-inserted).
  5. Computes mean signal rates plus HRV and RRV variability metrics
     (time-domain, Poincare, and frequency-domain HRV).
  6. Saves processed-signal visualizations to:
        pred_results/bio_ecg_plot.png
        pred_results/bio_rsp_plot.png
     and a JSON summary to:
        pred_results/bio_interval_results.json
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, correlate, detrend, find_peaks, sosfiltfilt, welch

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FS = 100.0  # sampling rate in Hz (from the dataset filename)
DATASET_REL_PATH = Path("benchmark/datasets/biosignals/bio_resting_5min_100hz.csv")
OUTPUT_DIR_REL_PATH = Path("pred_results")


def _bandpass(x: np.ndarray, low: float, high: float, fs: float, order: int = 3) -> np.ndarray:
    """Zero-phase Butterworth band-pass filter using second-order sections."""
    nyq = fs / 2.0
    low = max(float(low), 1e-6)
    high = min(float(high), nyq * 0.99)
    sos = butter(order, [low / nyq, high / nyq], btype="bandpass", output="sos")
    return sosfiltfilt(sos, x)


def _fill_nans(x: np.ndarray) -> np.ndarray:
    """Linearly interpolate NaNs/Infs in a 1-D signal."""
    x = np.asarray(x, dtype=float).copy()
    bad = ~np.isfinite(x)
    if bad.all():
        return np.zeros_like(x)
    if bad.any():
        idx = np.arange(len(x))
        x[bad] = np.interp(idx[bad], idx[~bad], x[~bad])
    return x


def _trapz(y: np.ndarray, x: np.ndarray) -> float:
    fn = getattr(np, "trapezoid", None)
    if fn is None:
        fn = np.trapz
    return float(fn(y, x))


# ---------------------------------------------------------------------------
# ECG processing
# ---------------------------------------------------------------------------
def detect_ecg_peaks(ecg_raw: np.ndarray, fs: float = FS) -> tuple[np.ndarray, np.ndarray]:
    """Clean ECG and detect R-peak sample indices robustly.

    Uses an initial peak set to build a median QRS template, then applies a
    normalized matched filter to find QRS complexes even in noisy segments.
    """
    ecg = _bandpass(ecg_raw, 0.5, 40.0, fs, order=3)

    # Initial candidate peaks on the band-passed ECG.
    init_peaks, _ = find_peaks(
        ecg,
        distance=int(0.35 * fs),
        prominence=1.0 * np.std(ecg),
    )
    if len(init_peaks) < 10:
        init_peaks, _ = find_peaks(
            ecg,
            distance=int(0.30 * fs),
            prominence=0.5 * np.std(ecg),
        )
    if len(init_peaks) < 5:
        # Last-resort fallback: simple amplitude/threshold detector.
        return init_peaks.astype(int), ecg

    init_rr = np.diff(init_peaks) / fs
    med_rr = float(np.median(init_rr))
    amp = ecg[init_peaks]

    # Select high-confidence normal beats as template seeds.
    good_rr = np.zeros(len(init_peaks), dtype=bool)
    if len(init_rr) > 0:
        good_rr[0] = 0.8 * med_rr < init_rr[0] < 1.2 * med_rr
        good_rr[-1] = 0.8 * med_rr < init_rr[-1] < 1.2 * med_rr
        if len(init_peaks) > 2:
            good_rr[1:-1] = (
                (init_rr[:-1] > 0.8 * med_rr)
                & (init_rr[:-1] < 1.2 * med_rr)
                & (init_rr[1:] > 0.8 * med_rr)
                & (init_rr[1:] < 1.2 * med_rr)
            )
    good_amp = (amp > np.percentile(amp, 20)) & (amp < np.percentile(amp, 85))
    seeds = init_peaks[good_rr & good_amp]
    if len(seeds) < 5:
        seeds = init_peaks[good_amp]
    if len(seeds) < 3:
        seeds = init_peaks

    # Build median QRS template centered on the seed peaks.
    half = int(round(0.15 * fs))
    template = []
    for p in seeds:
        if p - half >= 0 and p + half + 1 <= len(ecg):
            seg = ecg[p - half : p + half + 1].copy()
            seg -= seg.mean()
            template.append(seg)
    if template:
        template_arr = np.median(np.vstack(template), axis=0)
        template_arr -= template_arr.mean()
        denom_t = float(np.sum(template_arr ** 2))
        num = correlate(ecg, template_arr, mode="same")
        local_energy = np.convolve(ecg ** 2, np.ones(len(template_arr)), mode="same")
        norm_corr = num / np.sqrt(np.maximum(local_energy * denom_t, 1e-12))

        peaks, _ = find_peaks(
            norm_corr,
            distance=int(0.35 * fs),
            height=0.40,
        )
        # Refine each matched-filter peak to the local ECG maximum.
        refine_half = int(round(0.10 * fs))
        refined = []
        for p in peaks:
            lo = max(0, p - refine_half)
            hi = min(len(ecg), p + refine_half + 1)
            refined.append(lo + int(np.argmax(ecg[lo:hi])))
        refined = np.asarray(refined, dtype=int)
        refined = np.unique(refined)

        # Remove duplicate/too-close refined positions.
        if len(refined) > 1:
            keep = [refined[0]]
            for p in refined[1:]:
                if p - keep[-1] >= int(0.25 * fs):
                    keep.append(p)
                elif ecg[p] > ecg[keep[-1]]:
                    keep[-1] = p
            refined = np.asarray(keep, dtype=int)
        if len(refined) >= 0.5 * len(init_peaks):
            peaks = refined
            score = np.interp(peaks, np.arange(len(norm_corr)), np.abs(norm_corr))
        else:
            peaks = init_peaks.astype(int)
            score = ecg[peaks]
    else:
        peaks = init_peaks.astype(int)
        score = ecg[peaks]

    # Discard tiny-amplitude edge/noise detections.
    if len(peaks) > 0:
        med_peak_amp = float(np.median(ecg[peaks]))
        valid = ecg[peaks] > 0.25 * med_peak_amp
        peaks = peaks[valid]
        score = score[valid]

    peaks, _ = correct_intervals(
        peaks,
        fs=fs,
        score=score,
        short_factor=0.65,
        long_factor=1.50,
    )
    return peaks, ecg


def correct_intervals(
    peaks: np.ndarray,
    fs: float = FS,
    score: np.ndarray | None = None,
    short_factor: float = 0.65,
    long_factor: float = 1.50,
) -> tuple[np.ndarray, np.ndarray]:
    """Correct implausible intervals caused by artifacts or missed events.

    - Intervals shorter than ``short_factor * median`` are treated as false
      extra peaks; the lower-scoring bounding peak is removed.
    - Intervals longer than ``long_factor * median`` are treated as missed
      events; evenly spaced intermediate peaks are inserted.
    """
    peaks = np.asarray(peaks, dtype=int).copy()
    if score is None:
        score = np.ones(len(peaks), dtype=float)
    else:
        score = np.asarray(score, dtype=float).copy()
    if len(peaks) < 3:
        return peaks, score

    for _ in range(len(peaks) * 2 + 20):
        if len(peaks) < 3:
            break
        rr = np.diff(peaks) / fs
        med = float(np.median(rr))
        if not np.isfinite(med) or med <= 0:
            break

        short_idx = np.where(rr < short_factor * med)[0]
        if len(short_idx) > 0:
            i = int(short_idx[0])
            remove = i if score[i] <= score[i + 1] else i + 1
            peaks = np.delete(peaks, remove)
            score = np.delete(score, remove)
            continue

        long_idx = np.where(rr > long_factor * med)[0]
        if len(long_idx) > 0:
            i = int(long_idx[0])
            k = max(2, int(round(rr[i] / med)))
            interp_times = np.linspace(peaks[i], peaks[i + 1], k + 1)[1:-1]
            new_peaks = np.round(interp_times).astype(int)
            # Avoid duplicate sample positions.
            new_peaks = new_peaks[(new_peaks > peaks[i]) & (new_peaks < peaks[i + 1])]
            new_peaks = np.unique(new_peaks)
            if len(new_peaks) == 0:
                break
            ins_pos = i + 1
            peaks = np.insert(peaks, ins_pos, new_peaks)
            insert_scores = np.full(len(new_peaks), float(np.median(score)))
            score = np.insert(score, ins_pos, insert_scores)
            continue

        break

    return peaks, score


# ---------------------------------------------------------------------------
# RSP processing
# ---------------------------------------------------------------------------
def detect_rsp_peaks(rsp_raw: np.ndarray, fs: float = FS) -> tuple[np.ndarray, np.ndarray]:
    """Clean RSP and detect inspiratory peaks (one per respiratory cycle)."""
    rsp = _bandpass(rsp_raw, 0.05, 1.0, fs, order=3)
    peaks, props = find_peaks(
        rsp,
        distance=int(1.5 * fs),
        prominence=0.30 * np.std(rsp),
    )

    # If detection is sparse due to low-amplitude stretches, relax slightly.
    expected_min = int((len(rsp) / fs) / 8.0)  # at least ~7.5 breaths/min
    if len(peaks) < expected_min:
        peaks, props = find_peaks(
            rsp,
            distance=int(1.2 * fs),
            prominence=0.15 * np.std(rsp),
        )

    score = props.get("prominences", np.ones(len(peaks)))
    peaks, _ = correct_intervals(
        peaks,
        fs=fs,
        score=score,
        short_factor=0.50,
        long_factor=1.80,
    )
    return peaks, rsp


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def _poincare_metrics(rr_s: np.ndarray) -> dict[str, float]:
    """SD1/SD2 from RR (or breath) intervals in seconds."""
    if len(rr_s) < 3:
        return {"SD1": 0.0, "SD2": 0.0, "SD2_SD1": 0.0}
    diffs = np.diff(rr_s)
    sdsd = float(np.std(diffs, ddof=1)) if len(diffs) > 1 else 0.0
    sdnn = float(np.std(rr_s, ddof=1))
    sd1 = np.sqrt(0.5) * sdsd
    sd2_sq = max(2.0 * sdnn ** 2 - 0.5 * sdsd ** 2, 0.0)
    sd2 = float(np.sqrt(sd2_sq))
    ratio = float(sd2 / sd1) if sd1 > 1e-12 else 0.0
    return {"SD1": float(sd1), "SD2": float(sd2), "SD2_SD1": ratio}


def _hrv_frequency(rr_s: np.ndarray, fs_interp: float = 4.0) -> dict[str, float]:
    """Frequency-domain HRV from a 4 Hz interpolated RR tachogram."""
    empty = {
        "VLF_Power_ms2": 0.0,
        "LF_Power_ms2": 0.0,
        "HF_Power_ms2": 0.0,
        "Total_Power_ms2": 0.0,
        "LF_HF_Ratio": 0.0,
        "LF_nu": 0.0,
        "HF_nu": 0.0,
    }
    if len(rr_s) < 8:
        return empty
    # Time of each interval midpoint (RR intervals plotted at midpoints).
    times = np.cumsum(rr_s) - 0.5 * rr_s
    times = times - times[0]
    if times[-1] <= 0:
        return empty
    t_uni = np.arange(0.0, times[-1] + 1e-9, 1.0 / fs_interp)
    if len(t_uni) < 16:
        return empty
    rr_ms = rr_s * 1000.0
    interp = np.interp(t_uni, times, rr_ms)
    interp = detrend(interp, type="linear")
    nperseg = min(256, len(interp))
    freqs, psd = welch(
        interp,
        fs=fs_interp,
        nperseg=nperseg,
        noverlap=nperseg // 2,
        detrend="linear",
        scaling="density",
    )

    def band_power(lo: float, hi: float) -> float:
        mask = (freqs >= lo) & (freqs <= hi)
        if np.count_nonzero(mask) < 2:
            return 0.0
        return max(_trapz(psd[mask], freqs[mask]), 0.0)

    vlf = band_power(0.0033, 0.04)
    lf = band_power(0.04, 0.15)
    hf = band_power(0.15, 0.40)
    total = band_power(0.0033, 0.40)
    lf_hf = lf / hf if hf > 1e-12 else 0.0
    lf_nu = 100.0 * lf / (lf + hf) if (lf + hf) > 1e-12 else 0.0
    hf_nu = 100.0 * hf / (lf + hf) if (lf + hf) > 1e-12 else 0.0
    return {
        "VLF_Power_ms2": float(vlf),
        "LF_Power_ms2": float(lf),
        "HF_Power_ms2": float(hf),
        "Total_Power_ms2": float(total),
        "LF_HF_Ratio": float(lf_hf),
        "LF_nu": float(lf_nu),
        "HF_nu": float(hf_nu),
    }


def compute_ecg_metrics(peaks: np.ndarray, fs: float = FS) -> tuple[dict, np.ndarray]:
    """Compute heart rate and HRV metrics from corrected R-peak locations."""
    if len(peaks) < 2:
        raise ValueError("Not enough R-peaks detected in the ECG signal.")
    rr = np.diff(peaks) / fs
    rr = rr[np.isfinite(rr) & (rr > 0)]
    if len(rr) < 2:
        raise ValueError("Not enough valid RR intervals for HRV analysis.")

    rr_ms = rr * 1000.0
    diff_ms = np.diff(rr_ms)
    mean_nn = float(np.mean(rr_ms))
    mean_hr = float(np.mean(60.0 / rr))
    mean_hr_from_mean_nn = float(60.0 / np.mean(rr))
    sdnn = float(np.std(rr_ms, ddof=1))
    rmssd = float(np.sqrt(np.mean(diff_ms ** 2))) if len(diff_ms) > 0 else 0.0
    sdsd = float(np.std(diff_ms, ddof=1)) if len(diff_ms) > 1 else 0.0
    pnn50 = float(100.0 * np.mean(np.abs(diff_ms) > 50.0)) if len(diff_ms) > 0 else 0.0
    pnn20 = float(100.0 * np.mean(np.abs(diff_ms) > 20.0)) if len(diff_ms) > 0 else 0.0
    cv = 100.0 * sdnn / mean_nn if mean_nn > 0 else 0.0
    poincare = _poincare_metrics(rr)
    freq = _hrv_frequency(rr)

    metrics = {
        # Mean signal rate
        "mean_rate_bpm": mean_hr,
        "mean_hr_bpm": mean_hr,
        "mean_hr_from_mean_rr_bpm": mean_hr_from_mean_nn,
        # Time-domain HRV
        "mean_nn_ms": mean_nn,
        "median_nn_ms": float(np.median(rr_ms)),
        "sdnn_ms": sdnn,
        "rmssd_ms": rmssd,
        "sdsd_ms": sdsd,
        "pnn50_percent": pnn50,
        "pnn20_percent": pnn20,
        "cv_percent": cv,
        "min_rr_ms": float(np.min(rr_ms)),
        "max_rr_ms": float(np.max(rr_ms)),
        # Poincare HRV (ms)
        "sd1_ms": poincare["SD1"] * 1000.0,
        "sd2_ms": poincare["SD2"] * 1000.0,
        "sd2_sd1_ratio": poincare["SD2_SD1"],
        # Frequency-domain HRV
        **freq,
        # NeuroKit-style aliases
        "ECG_Rate_Mean": mean_hr,
        "HRV_MeanNN": mean_nn,
        "HRV_SDNN": sdnn,
        "HRV_RMSSD": rmssd,
        "HRV_SDSD": sdsd,
        "HRV_pNN50": pnn50,
        "HRV_pNN20": pnn20,
        "HRV_CVNN": cv,
        "HRV_SD1": poincare["SD1"] * 1000.0,
        "HRV_SD2": poincare["SD2"] * 1000.0,
        "HRV_SD2SD1": poincare["SD2_SD1"],
        "HRV_LF": freq["LF_Power_ms2"],
        "HRV_HF": freq["HF_Power_ms2"],
        "HRV_LFHF": freq["LF_HF_Ratio"],
        "HRV_LFn": freq["LF_nu"],
        "HRV_HFn": freq["HF_nu"],
        "HRV_TP": freq["Total_Power_ms2"],
        "n_beats": int(len(peaks)),
        "n_rr_intervals": int(len(rr)),
        "duration_s": float(len(peaks) / fs) if fs else 0.0,
    }
    return metrics, rr


def compute_rsp_metrics(peaks: np.ndarray, fs: float = FS) -> tuple[dict, np.ndarray]:
    """Compute respiratory rate and respiratory rate variability metrics."""
    if len(peaks) < 2:
        raise ValueError("Not enough respiratory peaks detected in the RSP signal.")
    ibi = np.diff(peaks) / fs
    ibi = ibi[np.isfinite(ibi) & (ibi > 0)]
    if len(ibi) < 2:
        raise ValueError("Not enough valid breath intervals for RRV analysis.")

    diff_s = np.diff(ibi)
    mean_ibi = float(np.mean(ibi))
    mean_rate = float(np.mean(60.0 / ibi))
    mean_rate_from_mean_ibi = float(60.0 / mean_ibi)
    sd_ibi = float(np.std(ibi, ddof=1))
    rmssd = float(np.sqrt(np.mean(diff_s ** 2))) if len(diff_s) > 0 else 0.0
    sdsd = float(np.std(diff_s, ddof=1)) if len(diff_s) > 1 else 0.0
    cv = 100.0 * sd_ibi / mean_ibi if mean_ibi > 0 else 0.0
    pnn = float(100.0 * np.mean(np.abs(diff_s) > 0.05)) if len(diff_s) > 0 else 0.0
    poincare = _poincare_metrics(ibi)

    metrics = {
        # Mean signal rate
        "mean_rate_brpm": mean_rate,
        "mean_rsp_rate_brpm": mean_rate,
        "mean_rsp_rate_from_mean_ibi_brpm": mean_rate_from_mean_ibi,
        # Variability metrics (seconds)
        "mean_ibi_s": mean_ibi,
        "median_ibi_s": float(np.median(ibi)),
        "sd_ibi_s": sd_ibi,
        "rmssd_s": rmssd,
        "sdsd_s": sdsd,
        "cv_percent": cv,
        "pnn50ms_percent": pnn,
        "min_ibi_s": float(np.min(ibi)),
        "max_ibi_s": float(np.max(ibi)),
        # Poincare RRV (seconds)
        "sd1_s": poincare["SD1"],
        "sd2_s": poincare["SD2"],
        "sd2_sd1_ratio": poincare["SD2_SD1"],
        # NeuroKit-style aliases
        "RSP_Rate_Mean": mean_rate,
        "RSP_RRV_Mean": mean_ibi,
        "RSP_RRV_Median": float(np.median(ibi)),
        "RSP_RRV_SD": sd_ibi,
        "RSP_RRV_RMSSD": rmssd,
        "RSP_RRV_SDSD": sdsd,
        "RSP_RRV_CV": cv,
        "RSP_RRV_SD1": poincare["SD1"],
        "RSP_RRV_SD2": poincare["SD2"],
        "RSP_RRV_SD2SD1": poincare["SD2_SD1"],
        "n_breaths": int(len(peaks)),
        "n_ibi_intervals": int(len(ibi)),
        "duration_s": float(len(peaks) / fs) if fs else 0.0,
    }
    return metrics, ibi


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def plot_ecg(
    ecg_clean: np.ndarray,
    peaks: np.ndarray,
    rr: np.ndarray,
    fs: float,
    out_path: Path,
) -> None:
    """Save processed ECG, RR tachogram, and instantaneous HR plot."""
    t = np.arange(len(ecg_clean)) / fs
    peak_t = peaks / fs
    rr_t = (peaks[1:] + peaks[:-1]) / (2.0 * fs)
    if len(rr) > len(rr_t):
        rr = rr[: len(rr_t)]
    hr = 60.0 / rr

    fig, axes = plt.subplots(3, 1, figsize=(14, 9), sharex=True)

    axes[0].plot(t, ecg_clean, color="#1f77b4", lw=0.7, label="Processed ECG")
    axes[0].plot(
        peak_t,
        ecg_clean[peaks],
        "o",
        color="#d62728",
        ms=2.5,
        mew=0,
        label=f"R-peaks (n={len(peaks)})",
    )
    axes[0].set_ylabel("ECG amplitude")
    axes[0].set_title(
        "Processed ECG and detected R-peaks  "
        f"(mean HR = {np.mean(hr):.1f} bpm)"
    )
    axes[0].legend(loc="upper right", fontsize=8, frameon=False)

    axes[1].plot(rr_t, rr, color="#2ca02c", lw=0.8, marker=".", ms=3)
    axes[1].axhline(
        np.mean(rr),
        color="black",
        ls="--",
        lw=0.8,
        label=f"Mean RR = {np.mean(rr):.3f} s",
    )
    axes[1].set_ylabel("RR interval (s)")
    axes[1].set_title("RR interval tachogram")
    axes[1].legend(loc="upper right", fontsize=8, frameon=False)

    axes[2].plot(rr_t, hr, color="#9467bd", lw=0.8, marker=".", ms=3)
    axes[2].axhline(
        np.mean(hr),
        color="black",
        ls="--",
        lw=0.8,
        label=f"Mean HR = {np.mean(hr):.1f} bpm",
    )
    axes[2].set_ylabel("Heart rate (bpm)")
    axes[2].set_xlabel("Time (s)")
    axes[2].set_title("Instantaneous heart rate")
    axes[2].legend(loc="upper right", fontsize=8, frameon=False)
    axes[2].set_xlim(0, t[-1] if len(t) else 1)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_rsp(
    rsp_raw: np.ndarray,
    rsp_clean: np.ndarray,
    peaks: np.ndarray,
    ibi: np.ndarray,
    fs: float,
    out_path: Path,
) -> None:
    """Save processed RSP, breath-interval, and respiratory-rate plot."""
    t = np.arange(len(rsp_clean)) / fs
    peak_t = peaks / fs
    ibi_t = (peaks[1:] + peaks[:-1]) / (2.0 * fs)
    if len(ibi) > len(ibi_t):
        ibi = ibi[: len(ibi_t)]
    br = 60.0 / ibi

    fig, axes = plt.subplots(3, 1, figsize=(14, 9), sharex=True)

    axes[0].plot(
        t,
        rsp_raw,
        color="#b0b0b0",
        lw=0.6,
        alpha=0.7,
        label="Raw RSP",
    )
    axes[0].plot(
        t,
        rsp_clean,
        color="#17becf",
        lw=0.9,
        label="Processed RSP",
    )
    axes[0].plot(
        peak_t,
        rsp_clean[peaks],
        "o",
        color="#d62728",
        ms=3,
        mew=0,
        label=f"Inspiratory peaks (n={len(peaks)})",
    )
    axes[0].set_ylabel("RSP amplitude")
    axes[0].set_title(
        "Processed RSP and detected inspiratory peaks  "
        f"(mean respiratory rate = {np.mean(br):.1f} breaths/min)"
    )
    axes[0].legend(loc="upper right", fontsize=8, frameon=False)

    axes[1].plot(ibi_t, ibi, color="#2ca02c", lw=0.8, marker=".", ms=3)
    axes[1].axhline(
        np.mean(ibi),
        color="black",
        ls="--",
        lw=0.8,
        label=f"Mean breath interval = {np.mean(ibi):.2f} s",
    )
    axes[1].set_ylabel("Breath interval (s)")
    axes[1].set_title("Respiratory interval series")
    axes[1].legend(loc="upper right", fontsize=8, frameon=False)

    axes[2].plot(ibi_t, br, color="#9467bd", lw=0.8, marker=".", ms=3)
    axes[2].axhline(
        np.mean(br),
        color="black",
        ls="--",
        lw=0.8,
        label=f"Mean respiratory rate = {np.mean(br):.1f} br/min",
    )
    axes[2].set_ylabel("Respiratory rate (breaths/min)")
    axes[2].set_xlabel("Time (s)")
    axes[2].set_title("Instantaneous respiratory rate")
    axes[2].legend(loc="upper right", fontsize=8, frameon=False)
    axes[2].set_xlim(0, t[-1] if len(t) else 1)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> dict:
    root = Path(__file__).resolve().parent
    dataset_path = root / DATASET_REL_PATH
    output_dir = root / OUTPUT_DIR_REL_PATH
    output_dir.mkdir(parents=True, exist_ok=True)

    if not dataset_path.exists():
        raise FileNotFoundError(f"Dataset not found: {dataset_path}")

    df = pd.read_csv(dataset_path)
    required = {"ECG", "RSP"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Dataset is missing required columns: {sorted(missing)}")

    ecg_raw = _fill_nans(df["ECG"].to_numpy(dtype=float))
    rsp_raw = _fill_nans(df["RSP"].to_numpy(dtype=float))

    # --- ECG / HRV ---
    ecg_peaks, ecg_clean = detect_ecg_peaks(ecg_raw, fs=FS)
    ecg_metrics, rr = compute_ecg_metrics(ecg_peaks, fs=FS)
    ecg_metrics["duration_s"] = float(len(ecg_raw) / FS)

    # --- RSP / RRV ---
    rsp_peaks, rsp_clean = detect_rsp_peaks(rsp_raw, fs=FS)
    rsp_metrics, ibi = compute_rsp_metrics(rsp_peaks, fs=FS)
    rsp_metrics["duration_s"] = float(len(rsp_raw) / FS)

    # --- Visualization ---
    plot_ecg(
        ecg_clean,
        ecg_peaks,
        rr,
        FS,
        output_dir / "bio_ecg_plot.png",
    )
    plot_rsp(
        rsp_raw,
        rsp_clean,
        rsp_peaks,
        ibi,
        FS,
        output_dir / "bio_rsp_plot.png",
    )

    results = {
        "dataset": str(DATASET_REL_PATH).replace("\\", "/"),
        "sampling_rate_hz": FS,
        "duration_s": float(len(ecg_raw) / FS),
        "ECG": ecg_metrics,
        "RSP": rsp_metrics,
        "plots": {
            "ecg": str(OUTPUT_DIR_REL_PATH / "bio_ecg_plot.png").replace("\\", "/"),
            "rsp": str(OUTPUT_DIR_REL_PATH / "bio_rsp_plot.png").replace("\\", "/"),
        },
    }

    results_path = output_dir / "bio_interval_results.json"
    with open(results_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)

    print(json.dumps(results, indent=2))
    print(f"\nSaved plots to: {output_dir}")
    print(f"Saved results to: {results_path}")
    return results


if __name__ == "__main__":
    main()
