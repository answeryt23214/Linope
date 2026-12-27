#!/usr/bin/env python3
"""
Standalone ECG heart-rate-variability (HRV) analysis.

The script reads an ECG recording (100 Hz by default), detects R-peaks with a
pure NumPy/SciPy implementation of the NeuroKit-style gradient/QRS detector
followed by Kubios/Lipponen-Tarvainen artifact correction, and computes HRV
indices in the time, frequency, and non-linear domains.

Default input:
    benchmark/datasets/biosignals/bio_resting_5min_100hz.csv
Default output:
    pred_results/hrv_analysis_pred.csv

Only NumPy, SciPy, and pandas are required.
"""

from __future__ import annotations

import argparse
import itertools
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.signal
import scipy.stats
from scipy.interpolate import interp1d
from scipy.ndimage import uniform_filter1d
from scipy.spatial.distance import cdist


# ---------------------------------------------------------------------------
# ECG cleaning and R-peak detection
# ---------------------------------------------------------------------------
def clean_ecg(ecg: np.ndarray, sampling_rate: float = 100.0) -> np.ndarray:
    """High-pass filter (0.5 Hz, 5th-order Butterworth) + 50 Hz powerline smoothing."""
    ecg = np.asarray(ecg, dtype=float).ravel()
    if not np.all(np.isfinite(ecg)):
        finite = np.isfinite(ecg)
        if finite.sum() == 0:
            raise ValueError("ECG signal contains no finite samples.")
        idx = np.arange(len(ecg))
        ecg = np.interp(idx, idx[finite], ecg[finite])

    sos = scipy.signal.butter(
        5, 0.5, btype="highpass", fs=sampling_rate, output="sos"
    )
    cleaned = scipy.signal.sosfiltfilt(sos, ecg)

    # NeuroKit's powerline filter is a moving-average smoother over one
    # powerline period (two samples at 100 Hz, 50 Hz mains).
    width = max(int(sampling_rate / 50.0), 1)
    if width > 1:
        b = np.ones(width)
        a = [width]
        cleaned = scipy.signal.filtfilt(b, a, cleaned, method="pad")
    return cleaned


def _detect_rpeaks_neurokit(
    ecg_clean: np.ndarray,
    sampling_rate: float = 100.0,
    smoothwindow: float = 0.1,
    avgwindow: float = 0.75,
    gradthreshweight: float = 1.5,
    minlenweight: float = 0.4,
    mindelay: float = 0.3,
) -> np.ndarray:
    """Gradient/QRS-based R-peak detector (NeuroKit2-compatible)."""
    grad = np.gradient(ecg_clean)
    absgrad = np.abs(grad)
    smooth_kernel = int(np.rint(smoothwindow * sampling_rate))
    avg_kernel = int(np.rint(avgwindow * sampling_rate))
    smoothgrad = uniform_filter1d(absgrad, size=max(smooth_kernel, 1), mode="nearest")
    avggrad = uniform_filter1d(smoothgrad, size=max(avg_kernel, 1), mode="nearest")
    gradthreshold = gradthreshweight * avggrad
    mindelay_samples = int(np.rint(sampling_rate * mindelay))

    qrs = smoothgrad > gradthreshold
    beg_qrs = np.where(np.logical_and(np.logical_not(qrs[:-1]), qrs[1:]))[0]
    end_qrs = np.where(np.logical_and(qrs[:-1], np.logical_not(qrs[1:])))[0]

    if len(beg_qrs) == 0 or len(end_qrs) == 0:
        # Fallback for an exceptionally quiet/abnormal signal.
        fallback, _ = scipy.signal.find_peaks(
            ecg_clean,
            distance=max(int(0.3 * sampling_rate), 1),
            prominence=max(np.std(ecg_clean) * 0.5, 1e-12),
        )
        return fallback.astype(int)

    end_qrs = end_qrs[end_qrs > beg_qrs[0]]
    num_qrs = min(beg_qrs.size, end_qrs.size)
    if num_qrs == 0:
        return np.array([], dtype=int)

    min_len = np.mean(end_qrs[:num_qrs] - beg_qrs[:num_qrs]) * minlenweight
    peaks = [0]

    for i in range(num_qrs):
        beg = int(beg_qrs[i])
        end = int(end_qrs[i])
        if (end - beg) < min_len:
            continue
        segment = ecg_clean[beg:end]
        if len(segment) < 3:
            continue
        locmax, props = scipy.signal.find_peaks(segment, prominence=(None, None))
        if locmax.size > 0:
            peak = beg + int(locmax[np.argmax(props["prominences"])])
            if peak - peaks[-1] > mindelay_samples:
                peaks.append(peak)

    peaks.pop(0)
    return np.asarray(peaks, dtype=int)


# ---------------------------------------------------------------------------
# Kubios / Lipponen-Tarvainen artifact correction
# ---------------------------------------------------------------------------
def _rolling_quantile_threshold(signal: np.ndarray, alpha: float, window_width: int) -> np.ndarray:
    s = pd.Series(np.abs(signal))
    q1 = s.rolling(window_width, center=True, min_periods=1).quantile(0.25).to_numpy()
    q3 = s.rolling(window_width, center=True, min_periods=1).quantile(0.75).to_numpy()
    return alpha * ((q3 - q1) / 2.0)


def _find_artifacts_kubios(
    peaks: np.ndarray,
    c1: float = 0.13,
    c2: float = 0.17,
    alpha: float = 5.2,
    window_width: int = 91,
    medfilt_order: int = 11,
    sampling_rate: float = 100.0,
):
    rr = np.ediff1d(peaks, to_begin=0) / sampling_rate
    if len(rr) > 1:
        rr[0] = np.mean(rr[1:])
    elif len(rr) == 1:
        rr[0] = 1.0

    drrs = np.ediff1d(rr, to_begin=0)
    if len(drrs) > 1:
        drrs[0] = np.mean(drrs[1:])
    elif len(drrs) == 1:
        drrs[0] = 0.0

    th1 = _rolling_quantile_threshold(drrs, alpha, window_width)
    np.divide(drrs, th1, out=drrs, where=th1 != 0)
    drrs[th1 == 0] = np.nan

    padding = 2
    drrs_pad = np.pad(drrs, padding, "reflect")
    s12 = np.zeros(drrs.size)
    for d in range(padding, padding + drrs.size):
        if drrs_pad[d] > 0:
            s12[d - padding] = max(drrs_pad[d - 1], drrs_pad[d + 1])
        elif drrs_pad[d] < 0:
            s12[d - padding] = min(drrs_pad[d - 1], drrs_pad[d + 1])

    s22 = np.zeros(drrs.size)
    for d in range(padding, padding + drrs.size):
        if drrs_pad[d] >= 0:
            s22[d - padding] = min(drrs_pad[d + 1], drrs_pad[d + 2])
        elif drrs_pad[d] < 0:
            s22[d - padding] = max(drrs_pad[d + 1], drrs_pad[d + 2])

    medrr = (
        pd.Series(rr)
        .rolling(medfilt_order, center=True, min_periods=1)
        .median()
        .to_numpy()
    )
    mrrs = rr - medrr
    mrrs[mrrs < 0] *= 2
    th2 = _rolling_quantile_threshold(mrrs, alpha, window_width)
    np.divide(mrrs, th2, out=mrrs, where=th2 != 0)
    mrrs[th2 == 0] = np.nan

    extra_idcs, missed_idcs, ectopic_idcs, longshort_idcs = [], [], [], []
    i = 0
    while i < rr.size - 2:
        if np.abs(drrs[i]) <= 1:
            i += 1
            continue

        eq1 = np.logical_and(drrs[i] > 1, s12[i] < (-c1 * drrs[i] - c2))
        eq2 = np.logical_and(drrs[i] < -1, s12[i] > (-c1 * drrs[i] + c2))
        if np.any([eq1, eq2]):
            ectopic_idcs.append(i)
            i += 1
            continue

        if not np.any([np.abs(drrs[i]) > 1, np.abs(mrrs[i]) > 3]):
            i += 1
            continue

        longshort_candidates = [i]
        if np.abs(drrs[i + 1]) < np.abs(drrs[i + 2]):
            longshort_candidates.append(i + 1)

        for j in longshort_candidates:
            eq3 = np.logical_and(drrs[j] > 1, s22[j] < -1)
            eq4 = np.abs(mrrs[j]) > 3
            eq5 = np.logical_and(drrs[j] < -1, s22[j] > 1)
            if not np.any([eq3, eq4, eq5]):
                i += 1
                continue

            eq6 = np.abs(rr[j] / 2 - medrr[j]) < th2[j]
            eq7 = np.abs(rr[j] + rr[j + 1] - medrr[j]) < th2[j]

            if np.all([eq5, eq7]):
                extra_idcs.append(j)
                i += 1
                continue
            if np.all([eq3, eq6]):
                missed_idcs.append(j)
                i += 1
                continue
            longshort_idcs.append(j)
            i += 1

    artifacts = {
        "ectopic": ectopic_idcs,
        "missed": missed_idcs,
        "extra": extra_idcs,
        "longshort": longshort_idcs,
    }
    return artifacts


def _update_indices(source_idcs, update_idcs, update):
    if not update_idcs:
        return update_idcs
    update_idcs = list(update_idcs)
    for s in source_idcs:
        update_idcs = [u + update if u > s else u for u in update_idcs]
    return list(np.unique(update_idcs))


def _correct_extra(extra_idcs, peaks):
    return np.delete(peaks.copy(), extra_idcs)


def _correct_missed(missed_idcs, peaks):
    corrected = peaks.copy()
    idcs = np.array(missed_idcs)
    valid = np.logical_and(idcs > 1, idcs < len(corrected))
    idcs = idcs[valid]
    if len(idcs) == 0:
        return corrected
    prev_peaks = corrected[[i - 1 for i in idcs]]
    next_peaks = corrected[idcs]
    added = prev_peaks + (next_peaks - prev_peaks) / 2.0
    return np.insert(corrected, idcs, added)


def _correct_misaligned(misaligned_idcs, peaks):
    corrected = peaks.copy()
    idcs = np.array(misaligned_idcs)
    valid = np.logical_and(idcs > 1, idcs < len(corrected) - 1)
    idcs = idcs[valid]
    if len(idcs) == 0:
        return corrected
    prev_peaks = corrected[[i - 1 for i in idcs]]
    next_peaks = corrected[[i + 1 for i in idcs]]
    peaks_interp = prev_peaks + (next_peaks - prev_peaks) / 2.0
    corrected = np.delete(corrected, idcs)
    corrected = np.concatenate((corrected, peaks_interp)).astype(int)
    corrected.sort(kind="mergesort")
    return corrected


def _correct_artifacts(artifacts, peaks):
    extra_idcs = artifacts["extra"]
    missed_idcs = artifacts["missed"]
    ectopic_idcs = artifacts["ectopic"]
    longshort_idcs = artifacts["longshort"]

    if extra_idcs:
        peaks = _correct_extra(extra_idcs, peaks)
        missed_idcs = _update_indices(extra_idcs, missed_idcs, -1)
        ectopic_idcs = _update_indices(extra_idcs, ectopic_idcs, -1)
        longshort_idcs = _update_indices(extra_idcs, longshort_idcs, -1)
    if missed_idcs:
        peaks = _correct_missed(missed_idcs, peaks)
        ectopic_idcs = _update_indices(missed_idcs, ectopic_idcs, 1)
        longshort_idcs = _update_indices(missed_idcs, longshort_idcs, 1)
    if ectopic_idcs:
        peaks = _correct_misaligned(ectopic_idcs, peaks)
    if longshort_idcs:
        peaks = _correct_misaligned(longshort_idcs, peaks)
    return peaks


def fix_rpeaks_kubios(peaks: np.ndarray, sampling_rate: float = 100.0, iterative: bool = True) -> np.ndarray:
    """Iterative Kubios artifact correction for R-peak locations."""
    peaks = np.asarray(peaks, dtype=int)
    artifacts = _find_artifacts_kubios(peaks, sampling_rate=sampling_rate)
    peaks_clean = _correct_artifacts(artifacts, peaks)

    if iterative:
        n_artifacts_current = sum(len(v) for v in artifacts.values())
        while True:
            new_artifacts = _find_artifacts_kubios(peaks_clean, sampling_rate=sampling_rate)
            n_artifacts_previous = n_artifacts_current
            n_artifacts_current = sum(len(v) for v in new_artifacts.values())
            if n_artifacts_current >= n_artifacts_previous:
                break
            artifacts = new_artifacts
            peaks_clean = _correct_artifacts(artifacts, peaks_clean)
    return np.asarray(peaks_clean, dtype=int)


# ---------------------------------------------------------------------------
# Time-domain HRV
# ---------------------------------------------------------------------------
def _sdann_sdnni(rri_ms: np.ndarray, rri_time_s: np.ndarray, window_min: int = 1):
    window_size = window_min * 60.0 * 1000.0
    rri_cumsum = (rri_time_s - rri_time_s[0]) * 1000.0 + rri_ms[0]
    n_windows = int(np.round(rri_cumsum[-1] / window_size))
    if n_windows < 3:
        return np.nan, np.nan

    avg_rri = []
    sdnn_segments = []
    for i in range(n_windows):
        start = i * window_size
        starts = np.where(rri_cumsum >= start)[0]
        ends = np.where(rri_cumsum < start + window_size)[0]
        if len(starts) == 0 or len(ends) == 0:
            continue
        start_idx = starts[0]
        end_idx = ends[-1]
        if end_idx < start_idx:
            continue
        segment = rri_ms[start_idx : end_idx + 1]
        avg_rri.append(np.nanmean(segment))
        sdnn_segments.append(np.nanstd(segment, ddof=1))

    if len(avg_rri) < 2:
        return np.nan, np.nan
    return float(np.nanstd(avg_rri, ddof=1)), float(np.nanmean(sdnn_segments))


def _tinn(rri_ms: np.ndarray, bar_x: np.ndarray, bar_y: np.ndarray, binsize: float = 1000.0 / 128.0):
    min_error = np.inf
    X = bar_x[np.argmax(bar_y)]
    Y = np.max(bar_y)
    idx_where = np.where(bar_x - np.min(rri_ms) > 0)[0]
    if len(idx_where) == 0:
        return np.nan
    n = bar_x[idx_where[0]]
    m = X + binsize
    N, M = 0.0, 0.0

    while n < X:
        while m < np.max(rri_ms):
            n_start = np.where(bar_x == n)[0][0]
            n_end = np.where(bar_x == X)[0][0]
            qn = np.polyval(np.polyfit([n, X], [0, Y], deg=1), bar_x[n_start : n_end + 1])
            m_start = np.where(bar_x == X)[0][0]
            m_end = np.where(bar_x == m)[0][0]
            qm = np.polyval(np.polyfit([X, m], [Y, 0], deg=1), bar_x[m_start : m_end + 1])
            q = np.zeros(len(bar_x))
            q[n_start : n_end + 1] = qn
            q[m_start : m_end + 1] = qm
            error = np.sum((bar_y[n_start : m_end + 1] - q[n_start : m_end + 1]) ** 2)
            if error < min_error:
                N, M, min_error = n, m, error
            m += binsize
        n += binsize
    return float(M - N)


def compute_time_domain(rri_ms: np.ndarray, rri_time_s: np.ndarray) -> dict:
    diff_rri = np.diff(rri_ms)
    sdnn = np.nanstd(rri_ms, ddof=1)
    rmssd = np.sqrt(np.nanmean(diff_rri ** 2))
    sdsd = np.nanstd(diff_rri, ddof=1)
    mean_nn = np.nanmean(rri_ms)
    median_nn = np.nanmedian(rri_ms)
    mad_nn = 1.4826 * np.nanmedian(np.abs(rri_ms - median_nn))
    iqr_nn = scipy.stats.iqr(rri_ms)
    prc20, prc80 = np.nanpercentile(rri_ms, [20, 80])
    nn50 = int(np.sum(np.abs(diff_rri) > 50.0))
    nn20 = int(np.sum(np.abs(diff_rri) > 20.0))
    pnn50 = nn50 / (len(diff_rri) + 1) * 100.0
    pnn20 = nn20 / (len(diff_rri) + 1) * 100.0

    binsize = 1000.0 / 128.0
    bins = np.arange(0, np.max(rri_ms) + binsize, binsize)
    bar_y, bar_x = np.histogram(rri_ms, bins=bins)
    hti = len(rri_ms) / np.max(bar_y) if np.max(bar_y) > 0 else np.nan
    tinn = _tinn(rri_ms, bar_x, bar_y, binsize)

    sdann1, sdnni1 = _sdann_sdnni(rri_ms, rri_time_s, 1)
    sdann2, sdnni2 = _sdann_sdnni(rri_ms, rri_time_s, 2)
    sdann5, sdnni5 = _sdann_sdnni(rri_ms, rri_time_s, 5)

    instant_hr = 60000.0 / rri_ms
    out = {
        "MeanNN": float(mean_nn),
        "SDNN": float(sdnn),
        "SDANN1": float(sdann1),
        "SDNNI1": float(sdnni1),
        "SDANN2": float(sdann2),
        "SDNNI2": float(sdnni2),
        "SDANN5": float(sdann5),
        "SDNNI5": float(sdnni5),
        "RMSSD": float(rmssd),
        "SDSD": float(sdsd),
        "CVNN": float(sdnn / mean_nn),
        "CVSD": float(rmssd / mean_nn),
        "MedianNN": float(median_nn),
        "MadNN": float(mad_nn),
        "MCVNN": float(mad_nn / median_nn),
        "IQRNN": float(iqr_nn),
        "SDRMSSD": float(sdnn / rmssd) if rmssd > 0 else np.nan,
        "Prc20NN": float(prc20),
        "Prc80NN": float(prc80),
        "pNN50": float(pnn50),
        "pNN20": float(pnn20),
        "MinNN": float(np.nanmin(rri_ms)),
        "MaxNN": float(np.nanmax(rri_ms)),
        "HTI": float(hti),
        "TINN": float(tinn),
        "NN50": nn50,
        "NN20": nn20,
        "MeanHR": float(60000.0 / mean_nn),
        "MeanInstantHR": float(np.mean(instant_hr)),
        "StdHR": float(np.std(instant_hr, ddof=1)),
        "MinHR": float(np.min(instant_hr)),
        "MaxHR": float(np.max(instant_hr)),
    }
    return out


# ---------------------------------------------------------------------------
# Frequency-domain HRV
# ---------------------------------------------------------------------------
def _band_power(freq: np.ndarray, power: np.ndarray, lo: float, hi: float) -> float:
    mask = (freq >= lo) & (freq < hi)
    if not np.any(mask):
        return np.nan
    value = float(np.trapezoid(y=power[mask], x=freq[mask]))
    return np.nan if value == 0.0 else value


def compute_frequency_domain(
    rri_ms: np.ndarray,
    rri_time_s: np.ndarray,
    sampling_rate: float = 100.0,
    interpolation_rate: int = 100,
) -> dict:
    """
    Interpolate the RR series and compute Welch PSD band powers.

    Returns both absolute powers in ms^2 and NeuroKit-compatible normalized
    band powers (PSD divided by maximum PSD before band integration).
    """
    # Linear/quadratic interpolation of the tachogram, then Welch PSD.
    x_new = np.arange(
        start=rri_time_s[0],
        stop=rri_time_s[-1] + 1.0 / interpolation_rate,
        step=1.0 / interpolation_rate,
    )
    interp_fn = interp1d(
        rri_time_s,
        rri_ms,
        kind="quadratic",
        bounds_error=False,
        fill_value=([rri_ms[0]], [rri_ms[-1]]),
    )
    rri_interp = np.asarray(interp_fn(x_new), dtype=float)
    fs_interp = float(interpolation_rate)
    n = len(rri_interp)

    # Match NeuroKit's automatic Welch window / minimum-frequency behavior.
    min_frequency = (2.0 * fs_interp) / (n / 2.0)
    nperseg = int((2.0 / min_frequency) * fs_interp)
    if nperseg > n / 2.0:
        nperseg = int(n / 2.0)
    nfft = int(nperseg * 2)

    centered = rri_interp - np.mean(rri_interp)
    freq, psd_raw = scipy.signal.welch(
        centered,
        fs=fs_interp,
        scaling="density",
        detrend=False,
        nfft=nfft,
        average="mean",
        nperseg=nperseg,
        window="hann",
    )

    # Raw PSD: ms^2/Hz -> integrate to ms^2.
    bands = {
        "ULF": (0.0, 0.0033),
        "VLF": (0.0033, 0.04),
        "LF": (0.04, 0.15),
        "HF": (0.15, 0.4),
        "VHF": (0.4, 0.5),
    }
    raw_power = {name: _band_power(freq, psd_raw, lo, hi) for name, (lo, hi) in bands.items()}

    # Normalized PSD (maximum PSD = 1), as in NeuroKit's signal_power default.
    psd_norm = psd_raw / np.max(psd_raw) if np.max(psd_raw) > 0 else psd_raw
    keep = (freq >= min_frequency) & (freq <= 0.5)
    freq_n = freq[keep]
    psd_n = psd_norm[keep]
    norm_power = {name: _band_power(freq_n, psd_n, lo, hi) for name, (lo, hi) in bands.items()}

    total_raw = float(np.nansum([v for v in raw_power.values() if np.isfinite(v)]))
    total_norm = float(np.nansum([v for v in norm_power.values() if np.isfinite(v)]))
    lf_raw, hf_raw = raw_power["LF"], raw_power["HF"]
    lf_norm, hf_norm = norm_power["LF"], norm_power["HF"]

    # Spectral peak frequencies from the Welch PSD.
    def peak_freq(lo, hi):
        mask = (freq >= lo) & (freq < hi)
        if not np.any(mask):
            return np.nan
        return float(freq[mask][np.argmax(psd_raw[mask])])

    lf_hf_raw = lf_raw / hf_raw if hf_raw and hf_raw > 0 else np.nan
    lf_hf_norm = lf_norm / hf_norm if hf_norm and hf_norm > 0 else np.nan

    out = {
        # NeuroKit-compatible dimensionless outputs (normalized PSD integration)
        "HRV_ULF": norm_power["ULF"],
        "HRV_VLF": norm_power["VLF"],
        "HRV_LF": norm_power["LF"],
        "HRV_HF": norm_power["HF"],
        "HRV_VHF": norm_power["VHF"],
        "HRV_TP": total_norm,
        "HRV_LFHF": lf_hf_norm,
        "HRV_LFn": lf_norm / total_norm if total_norm > 0 else np.nan,
        "HRV_HFn": hf_norm / total_norm if total_norm > 0 else np.nan,
        "HRV_LnHF": float(np.log(hf_norm)) if hf_norm and hf_norm > 0 else np.nan,
        # Absolute powers in ms^2
        "ULF": raw_power["ULF"],
        "VLF": raw_power["VLF"],
        "LF": lf_raw,
        "HF": hf_raw,
        "VHF": raw_power["VHF"],
        "TP": total_raw,
        "VLF_Power": raw_power["VLF"],
        "LF_Power": lf_raw,
        "HF_Power": hf_raw,
        "VHF_Power": raw_power["VHF"],
        "Total_Power": total_raw,
        "LFHF": lf_hf_raw,
        "LF_HF_Ratio": lf_hf_raw,
        "LF_NU": (lf_raw / (lf_raw + hf_raw) * 100.0)
        if np.isfinite(lf_raw) and np.isfinite(hf_raw) and (lf_raw + hf_raw) > 0
        else np.nan,
        "HF_NU": (hf_raw / (lf_raw + hf_raw) * 100.0)
        if np.isfinite(lf_raw) and np.isfinite(hf_raw) and (lf_raw + hf_raw) > 0
        else np.nan,
        "LF_NU_percent": (lf_raw / (lf_raw + hf_raw) * 100.0)
        if np.isfinite(lf_raw) and np.isfinite(hf_raw) and (lf_raw + hf_raw) > 0
        else np.nan,
        "HF_NU_percent": (hf_raw / (lf_raw + hf_raw) * 100.0)
        if np.isfinite(lf_raw) and np.isfinite(hf_raw) and (lf_raw + hf_raw) > 0
        else np.nan,
        "LF_Peak_Hz": peak_freq(*bands["LF"]),
        "HF_Peak_Hz": peak_freq(*bands["HF"]),
        "VLF_Peak_Hz": peak_freq(*bands["VLF"]),
    }
    return out


# ---------------------------------------------------------------------------
# Non-linear HRV
# ---------------------------------------------------------------------------
def _find_consecutive(x):
    return [tuple(g) for _, g in itertools.groupby(x, lambda n, c=itertools.count(): n - next(c))]


def _zerocrossings(signal: np.ndarray) -> np.ndarray:
    df = np.diff(np.sign(signal))
    return np.nonzero(np.abs(df) > 0)[0]


def _embed(signal: np.ndarray, dimension: int, delay: int = 1) -> np.ndarray:
    n = len(signal)
    rows = n - (dimension - 1) * delay
    if rows <= 0:
        return np.empty((0, dimension))
    return np.array([signal[i : i + (dimension - 1) * delay + 1 : delay] for i in range(rows)])


def _entropy_phi(signal: np.ndarray, dimension: int, tolerance: float, approximate: bool):
    emb1 = _embed(signal, dimension, 1)
    if not approximate:
        emb1_for_count = emb1[:-1]
    else:
        emb1_for_count = emb1
    emb2 = _embed(signal, dimension + 1, 1)

    if len(emb1_for_count) == 0 or len(emb2) == 0:
        return np.array([np.nan, np.nan])

    d1 = cdist(emb1_for_count, emb1_for_count, metric="chebyshev")
    count1 = np.sum(d1 <= tolerance, axis=1).astype(float)
    d2 = cdist(emb2, emb2, metric="chebyshev")
    count2 = np.sum(d2 <= tolerance, axis=1).astype(float)

    phi = np.zeros(2)
    if approximate:
        phi[0] = np.mean(np.log(count1 / emb1_for_count.shape[0]))
        phi[1] = np.mean(np.log(count2 / emb2.shape[0]))
    else:
        phi[0] = np.mean((count1 - 1) / (emb1_for_count.shape[0] - 1))
        phi[1] = np.mean((count2 - 1) / (emb2.shape[0] - 1))
    return phi


def _append_entropy(phi: np.ndarray) -> float:
    if np.isclose(phi[0], 0):
        return -np.inf
    division = np.divide(phi[1], phi[0])
    if np.isclose(division, 0):
        return np.inf
    if division < 0:
        return np.nan
    return float(-np.log(division))


def approximate_entropy(signal: np.ndarray, tolerance: float) -> float:
    phi = _entropy_phi(signal, 2, tolerance, approximate=True)
    if np.any(~np.isfinite(phi)):
        return np.nan
    return float(np.abs(np.subtract(phi[0], phi[1])))


def sample_entropy(signal: np.ndarray, tolerance: float) -> float:
    phi = _entropy_phi(signal, 2, tolerance, approximate=False)
    if np.any(~np.isfinite(phi)):
        return np.nan
    return _append_entropy(phi)


def dfa_alpha(signal: np.ndarray, scale: np.ndarray) -> float:
    n = len(signal)
    profile = np.cumsum(signal - np.mean(signal))
    fluctuations = []
    for window in scale:
        window = int(window)
        if window < 2 or window >= n:
            continue
        starts = np.arange(0, n - window, window // 2)
        if len(starts) == 0:
            continue
        segments = np.array([profile[i : i + window] for i in starts], dtype=float)
        x = np.arange(window)
        coefs = np.polyfit(x, segments.T, 1).T
        trends = np.array([np.polyval(coefs[j], x) for j in range(len(segments))])
        variances = np.var(segments - trends, axis=1)
        variances = variances[variances > 1e-8 * np.max(variances)]
        if len(variances) == 0:
            fluctuations.append(np.nan)
        else:
            fluctuations.append(float(np.sqrt(np.mean(variances))))
    fluctuations = np.asarray(fluctuations, dtype=float)
    valid = np.isfinite(fluctuations) & (fluctuations > 0)
    if valid.sum() < 2:
        return np.nan
    return float(np.polyfit(np.log2(np.asarray(scale)[valid]), np.log2(fluctuations[valid]), 1)[0])


def _mfdfa_singularity_features(signal: np.ndarray, scale: np.ndarray) -> dict:
    """Multifractal DFA singularity-spectrum features for one scale range."""
    n = len(signal)
    profile = np.cumsum(signal - np.mean(signal))
    q = np.arange(-5, 6, dtype=float)
    fluctuations = np.full((len(scale), len(q)), np.nan, dtype=float)

    for i, window in enumerate(scale):
        window = int(window)
        if window < 2 or window >= n:
            continue
        starts = np.arange(0, n - window, window // 2)
        if len(starts) == 0:
            continue
        segments = np.array([profile[j : j + window] for j in starts], dtype=float)
        x = np.arange(window)
        coefs = np.polyfit(x, segments.T, 1).T
        trends = np.array([np.polyval(coefs[j], x) for j in range(len(segments))])
        variances = np.var(segments - trends, axis=1)
        variances = variances[variances > 1e-8 * np.max(variances)] if np.max(variances) > 0 else variances[:0]
        if len(variances) == 0:
            continue
        for j, qj in enumerate(q):
            if abs(qj) < 0.1:
                fluctuations[i, j] = np.exp(0.5 * np.mean(np.log(variances)))
            else:
                fluctuations[i, j] = np.mean(variances ** (qj / 2.0)) ** (1.0 / qj)

    slopes = np.zeros(len(q))
    for j in range(len(q)):
        valid = np.isfinite(fluctuations[:, j]) & (fluctuations[:, j] > 0)
        if valid.sum() >= 2:
            slopes[j] = np.polyfit(
                np.log2(np.asarray(scale)[valid]), np.log2(fluctuations[valid, j]), 1
            )[0]
        else:
            slopes[j] = np.nan

    tau = q * slopes - 1.0
    H = np.gradient(tau) / np.gradient(q)
    D = q * H - tau
    width = np.nanmax(H) - np.nanmin(H)
    peak = H[np.nanargmax(D)]
    mean = (np.nanmax(H) + np.nanmin(H)) / 2.0
    max_d = D[np.nanargmax(H)]
    delta = D[np.nanargmax(H)] - D[np.nanargmin(H)]
    asymmetry = (np.nanmin(H) - peak) / width if width != 0 else np.nan
    fluctuation = (
        np.sum(np.gradient(np.gradient(slopes)) ** 2) / (2.0 * np.max(np.abs(q)) + 2.0)
        if len(slopes) > 3
        else np.nan
    )
    increment = np.sum(np.gradient(slopes) ** 2 / np.gradient(q))
    return {
        "Width": float(width),
        "Peak": float(peak),
        "Mean": float(mean),
        "Max": float(max_d),
        "Delta": float(delta),
        "Asymmetry": float(asymmetry),
        "Fluctuation": float(fluctuation),
        "Increment": float(increment),
    }


def higuchi_fd(signal: np.ndarray, k_max: int = 10) -> float:
    n = len(signal)
    averages = []
    k_values = np.arange(1, min(k_max, n // 2) + 1)
    for k in k_values:
        k = int(k)
        idx = np.tile(np.arange(0, n, k), (k, 1)).astype(float)
        idx += np.tile(np.arange(0, k), (idx.shape[1], 1)).T
        mask = idx >= n
        idx[mask] = 0
        sig_values = signal[idx.astype(int)].astype(float)
        sig_values[mask] = np.nan
        normalization = (n - 1) / (np.floor((n - np.arange(1, k + 1)) / k).astype(int) * k)
        sets = (np.nansum(np.abs(np.diff(sig_values)), axis=1) * normalization) / k
        averages.append(np.sum(sets) / k)
    averages = np.asarray(averages, dtype=float)
    valid = np.isfinite(averages) & (averages > 0)
    if valid.sum() < 2:
        return np.nan
    return float(-np.polyfit(np.log(k_values[valid]), np.log(averages[valid]), 1)[0])


def katz_fd(signal: np.ndarray) -> float:
    dists = np.abs(np.diff(signal))
    length = np.sum(dists)
    a = np.mean(dists)
    d = np.max(np.abs(signal - signal[0]))
    if a <= 0 or d <= 0:
        return np.nan
    return float(np.log10(length / a) / np.log10(d / a))


def correlation_dimension(signal: np.ndarray, radius_count: int = 64) -> float:
    emb = _embed(signal, 2, 1)
    dist = cdist(emb, emb, metric="euclidean")
    dist_range = np.max(dist) - np.min(dist)
    r_min = np.min(dist) + 0.025 * dist_range
    r_max = np.min(dist) + 0.5 * dist_range
    r_vals = np.exp2(
        np.linspace(np.log2(1.0 + r_min), np.log2(1.0 + r_max), radius_count, endpoint=True) - 1.0
    )
    upper = dist[np.triu_indices_from(dist, k=1)]
    corr = np.array([np.sum(upper < r) for r in r_vals], dtype=float) / len(upper)
    nz = corr > 0
    if not np.any(nz):
        return np.nan
    return float(np.polyfit(np.log2(r_vals[nz]), np.log2(corr[nz]), 1)[0])


def lempel_ziv_complexity(signal: np.ndarray) -> float:
    symbolic = (signal > np.mean(signal)).astype(int)
    string = "".join(symbolic.astype(str))
    n = len(string)
    if n == 0:
        return np.nan
    s = "0" + string
    c = 1
    j = 1
    i = 0
    k = 1
    k_max = 1
    stop = False
    while not stop:
        if s[i + k] != s[j + k]:
            k_max = max(k_max, k)
            i += 1
            if i == j:
                c += 1
                j += k_max
                if j + 1 > n:
                    stop = True
                else:
                    i = 0
                    k = 1
                    k_max = 1
            else:
                k = 1
        else:
            k += 1
            if j + k > n:
                c += 1
                stop = True
    return float((c * np.log2(n)) / n)


def fuzzy_entropy(signal: np.ndarray, tolerance: float, dimension: int = 2) -> float:
    """Fuzzy sample entropy (FuzzyEn), matching NeuroKit's definition."""
    emb1 = _embed(signal, dimension, 1)[:-1]
    emb2 = _embed(signal, dimension + 1, 1)
    if len(emb1) < 2 or len(emb2) < 2:
        return np.nan

    emb1 = emb1 - np.mean(emb1, axis=1, keepdims=True)
    emb2 = emb2 - np.mean(emb2, axis=1, keepdims=True)
    d1 = cdist(emb1, emb1, metric="chebyshev")
    d2 = cdist(emb2, emb2, metric="chebyshev")
    count1 = np.sum(np.exp(-d1 / tolerance), axis=0)
    count2 = np.sum(np.exp(-d2 / tolerance), axis=0)

    phi0 = np.mean((count1 - 1.0) / (len(emb1) - 1.0))
    phi1 = np.mean((count2 - 1.0) / (len(emb2) - 1.0))
    division = phi1 / phi0 if not np.isclose(phi0, 0) else np.nan
    if np.isclose(division, 0):
        return float(np.inf)
    if division < 0:
        return np.nan
    return float(-np.log(division))


def symbolic_dynamics_equal_prob(signal: np.ndarray, quantization_level: int = 4) -> dict:
    percentiles = np.linspace(0, 100, quantization_level + 1)
    pv = np.percentile(signal, percentiles)
    symbols = np.clip(
        np.digitize(signal, pv, right=False) - 1, 0, quantization_level - 1
    )
    words = np.array([symbols[i : i + 3] for i in range(len(symbols) - 2)])
    if len(words) == 0:
        return {k: np.nan for k in ["0V", "1V", "2LV", "2UV"]}
    a, b, c = words[:, 0], words[:, 1], words[:, 2]
    two_changes = (a != b) & (b != c)
    monotone = ((a < b) & (b < c)) | ((a > b) & (b > c))
    n = len(words)
    return {
        "0V": float(np.sum((a == b) & (b == c))) / n,
        "1V": float(np.sum(((a == b) & (b != c)) | ((a != b) & (b == c)))) / n,
        "2LV": float(np.sum(two_changes & monotone)) / n,
        "2UV": float(np.sum(two_changes & ~monotone)) / n,
    }


def _coarsegrain(signal: np.ndarray, scale: int, method: str = "nonoverlapping") -> np.ndarray:
    if scale <= 1:
        return signal
    n = len(signal)
    if scale > n:
        return np.array([])
    if method == "nonoverlapping":
        j = n // scale
        return np.nanmean(np.reshape(signal[: j * scale], (j, scale)), axis=1)
    if method == "timeshift":
        return np.transpose(
            np.reshape(signal[: scale * (n // scale)], (n // scale, scale))
        )
    raise ValueError(f"Unknown coarse-graining method: {method}")


def _validmean(values) -> float:
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    return float(np.mean(x)) if len(x) else np.nan


def multiscale_sample_entropy(signal: np.ndarray, tolerance: float, method: str = "MSEn") -> float:
    scales = np.arange(1, int(len(signal) / 12.0))
    values = []
    for scale in scales:
        if method == "MSEn":
            coarse = _coarsegrain(signal, int(scale), "nonoverlapping")
            values.append(sample_entropy(coarse, tolerance))
        elif method in ("CMSEn", "RCMSEn"):
            coarse = _coarsegrain(signal, int(scale), "timeshift")
            if method == "CMSEn":
                if coarse.ndim == 1:
                    values.append(sample_entropy(coarse, tolerance))
                else:
                    values.append(
                        _validmean([sample_entropy(row, tolerance) for row in coarse])
                    )
            else:
                if coarse.ndim == 1:
                    phis = np.array(
                        [_entropy_phi(coarse, 2, tolerance, approximate=False)]
                    )
                else:
                    phis = np.array(
                        [_entropy_phi(row, 2, tolerance, approximate=False) for row in coarse]
                    )
                values.append(
                    _append_entropy(
                        np.array([_validmean(phis[:, 0]), _validmean(phis[:, 1])])
                    )
                )
        else:
            raise ValueError(f"Unknown multiscale entropy method: {method}")
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return np.nan
    return float(np.trapezoid(values) / len(values))


def compute_nonlinear_domain(rri_ms: np.ndarray) -> dict:
    # Poincare plot indices
    rri_n = rri_ms[:-1]
    rri_plus = rri_ms[1:]
    x1 = (rri_n - rri_plus) / np.sqrt(2.0)
    x2 = (rri_n + rri_plus) / np.sqrt(2.0)
    sd1 = np.std(x1, ddof=1)
    sd2 = np.std(x2, ddof=1)
    s_area = np.pi * sd1 * sd2
    T = 4.0 * sd1
    L = 4.0 * sd2
    csi = L / T
    cvi = np.log10(L * T)
    csi_modified = (L ** 2) / T

    # Heart-rate asymmetry (Yan, 2017; Piskorski, 2011)
    x = rri_n
    y = rri_plus
    N = len(x)
    diff = y - x
    dec = np.where(diff > 0)[0]
    acc = np.where(diff < 0)[0]
    nochange = np.where(diff == 0)[0]
    centroid_x = np.mean(x)
    centroid_y = np.mean(y)
    dist_l2_all = np.abs((x - centroid_x) + (y - centroid_y)) / np.sqrt(2.0)
    dist_all = np.abs(y - x) / np.sqrt(2.0)
    theta_all = np.abs(np.arctan(1.0) - np.arctan(y / x))
    r = np.sqrt(x ** 2 + y ** 2)
    sector_all = 0.5 * theta_all * r ** 2

    den_gi = np.sum(dist_all)
    gi = (np.sum(dist_all[dec]) / den_gi) * 100.0 if den_gi else np.nan
    den_si = np.sum(theta_all)
    si = (np.sum(theta_all[dec]) / den_si) * 100.0 if den_si else np.nan
    den_ai = np.sum(sector_all)
    ai = (np.sum(sector_all[dec]) / den_ai) * 100.0 if den_ai else np.nan
    m = N - len(nochange)
    pi = (len(acc) / m) * 100.0 if m else np.nan

    sd1d = np.sqrt(np.sum(dist_all[dec] ** 2) / (N - 1))
    sd1a = np.sqrt(np.sum(dist_all[acc] ** 2) / (N - 1))
    sd1I = np.sqrt(sd1d ** 2 + sd1a ** 2)
    c1d = (sd1d / sd1I) ** 2 if sd1I else np.nan
    c1a = (sd1a / sd1I) ** 2 if sd1I else np.nan

    long_dec = np.sum(dist_l2_all[dec] ** 2) / (N - 1)
    long_acc = np.sum(dist_l2_all[acc] ** 2) / (N - 1)
    long_nodiff = np.sum(dist_l2_all[nochange] ** 2) / (N - 1)
    sd2d = np.sqrt(long_dec + 0.5 * long_nodiff)
    sd2a = np.sqrt(long_acc + 0.5 * long_nodiff)
    sd2I = np.sqrt(sd2d ** 2 + sd2a ** 2)
    c2d = (sd2d / sd2I) ** 2 if sd2I else np.nan
    c2a = (sd2a / sd2I) ** 2 if sd2I else np.nan
    sdnnd = np.sqrt(0.5 * (sd1d ** 2 + sd2d ** 2))
    sdnna = np.sqrt(0.5 * (sd1a ** 2 + sd2a ** 2))
    sdnn_hra = np.sqrt(sdnnd ** 2 + sdnna ** 2)
    cd = (sdnnd / sdnn_hra) ** 2 if sdnn_hra else np.nan
    ca = (sdnna / sdnn_hra) ** 2 if sdnn_hra else np.nan

    # Heart-rate fragmentation (Costa, 2017)
    diff_rri = np.diff(rri_ms)
    zerocrossings = _zerocrossings(diff_rri)
    pip = len(zerocrossings) / (len(diff_rri) + 1)
    acc_idx = np.where(diff_rri > 0)[0]
    dec_idx = np.where(diff_rri < 0)[0]
    consecutive = _find_consecutive(acc_idx) + _find_consecutive(dec_idx)
    lengths = np.asarray([len(i) for i in consecutive], dtype=float)
    ials = 1.0 / np.average(lengths) if len(lengths) else np.nan
    pss = np.sum(lengths[lengths < 3]) / np.sum(lengths) if np.sum(lengths) else np.nan
    alternations = _find_consecutive(zerocrossings)
    alt_lengths = [len(i) for i in alternations]
    pas = (
        np.sum(np.asarray(alt_lengths) >= 4) / len(alt_lengths)
        if len(alt_lengths)
        else np.nan
    )

    # DFA alpha1 / alpha2
    n_rri = len(rri_ms)
    max_beats = (n_rri + 1) / 10.0
    short_scale = np.linspace(4, 11, 8).astype(int)
    dfa_a1 = dfa_alpha(rri_ms, short_scale)
    mfdfa_a1 = _mfdfa_singularity_features(rri_ms, short_scale)
    if max_beats >= 13 and int(max_beats) >= 12:
        long_scale = np.linspace(12, int(max_beats), int(max_beats - 12 + 1)).astype(int)
        dfa_a2 = dfa_alpha(rri_ms, long_scale)
        mfdfa_a2 = _mfdfa_singularity_features(rri_ms, long_scale)
    else:
        dfa_a2 = np.nan
        mfdfa_a2 = None

    # Complexity / entropy
    tolerance = 0.2 * np.std(rri_ms, ddof=1)
    apen = approximate_entropy(rri_ms, tolerance)
    sampen = sample_entropy(rri_ms, tolerance)
    fuzzyen = fuzzy_entropy(rri_ms, tolerance)
    msen = multiscale_sample_entropy(rri_ms, tolerance, "MSEn")
    cmsen = multiscale_sample_entropy(rri_ms, tolerance, "CMSEn")
    rcmsen = multiscale_sample_entropy(rri_ms, tolerance, "RCMSEn")
    _, counts = np.unique(rri_ms, return_counts=True)
    shanen = float(scipy.stats.entropy(counts, base=2))
    hfd = higuchi_fd(rri_ms, k_max=10)
    kfd = katz_fd(rri_ms)
    corr_dim = correlation_dimension(rri_ms, radius_count=64)
    lzc = lempel_ziv_complexity(rri_ms)
    symdyn = symbolic_dynamics_equal_prob(rri_ms, 4)

    out = {
        # NeuroKit-compatible names
        "HRV_SD1": float(sd1),
        "HRV_SD2": float(sd2),
        "HRV_SD1SD2": float(sd1 / sd2) if sd2 else np.nan,
        "HRV_S": float(s_area),
        "HRV_CSI": float(csi),
        "HRV_CVI": float(cvi),
        "HRV_CSI_Modified": float(csi_modified),
        "HRV_PIP": float(pip),
        "HRV_IALS": float(ials),
        "HRV_PSS": float(pss),
        "HRV_PAS": float(pas),
        "HRV_GI": float(gi),
        "HRV_SI": float(si),
        "HRV_AI": float(ai),
        "HRV_PI": float(pi),
        "HRV_C1d": float(c1d),
        "HRV_C1a": float(c1a),
        "HRV_SD1d": float(sd1d),
        "HRV_SD1a": float(sd1a),
        "HRV_C2d": float(c2d),
        "HRV_C2a": float(c2a),
        "HRV_SD2d": float(sd2d),
        "HRV_SD2a": float(sd2a),
        "HRV_Cd": float(cd),
        "HRV_Ca": float(ca),
        "HRV_SDNNd": float(sdnnd),
        "HRV_SDNNa": float(sdnna),
        "HRV_DFA_alpha1": float(dfa_a1),
        "HRV_DFA_alpha2": float(dfa_a2),
        **{
            f"HRV_MFDFA_alpha1_{key}": value
            for key, value in mfdfa_a1.items()
        },
        **(
            {
                f"HRV_MFDFA_alpha2_{key}": value
                for key, value in mfdfa_a2.items()
            }
            if mfdfa_a2 is not None
            else {
                f"HRV_MFDFA_alpha2_{key}": np.nan
                for key in [
                    "Width", "Peak", "Mean", "Max", "Delta", "Asymmetry",
                    "Fluctuation", "Increment",
                ]
            }
        ),
        "HRV_ApEn": float(apen),
        "HRV_SampEn": float(sampen),
        "HRV_ShanEn": float(shanen),
        "HRV_FuzzyEn": float(fuzzyen),
        "HRV_MSEn": float(msen),
        "HRV_CMSEn": float(cmsen),
        "HRV_RCMSEn": float(rcmsen),
        "HRV_CD": float(corr_dim),
        "HRV_HFD": float(hfd),
        "HRV_KFD": float(kfd),
        "HRV_LZC": float(lzc),
        "HRV_Symbolic_EqualProb4_0V": float(symdyn["0V"]),
        "HRV_Symbolic_EqualProb4_1V": float(symdyn["1V"]),
        "HRV_Symbolic_EqualProb4_2LV": float(symdyn["2LV"]),
        "HRV_Symbolic_EqualProb4_2UV": float(symdyn["2UV"]),
        # Standard / readable aliases
        "SD1": float(sd1),
        "SD2": float(sd2),
        "SD1_SD2_Ratio": float(sd1 / sd2) if sd2 else np.nan,
        "SD2_SD1_Ratio": float(sd2 / sd1) if sd1 else np.nan,
        "S": float(s_area),
        "Poincare_Area": float(s_area),
        "CSI": float(csi),
        "CVI": float(cvi),
        "CSI_Modified": float(csi_modified),
        "PIP": float(pip),
        "IALS": float(ials),
        "PSS": float(pss),
        "PAS": float(pas),
        "ApEn": float(apen),
        "SampEn": float(sampen),
        "ShanEn": float(shanen),
        "DFA_alpha1": float(dfa_a1),
        "DFA_Alpha1": float(dfa_a1),
        "DFA_alpha2": float(dfa_a2),
        "DFA_Alpha2": float(dfa_a2),
        "Hurst_Exponent": float(dfa_a2),
        "Correlation_Dimension": float(corr_dim),
        "CD": float(corr_dim),
        "Higuchi_FD": float(hfd),
        "HFD": float(hfd),
        "Katz_FD": float(kfd),
        "KFD": float(kfd),
        "Lempel_Ziv_Complexity": float(lzc),
        "LZC": float(lzc),
    }
    return out


# ---------------------------------------------------------------------------
# Main analysis pipeline
# ---------------------------------------------------------------------------
def analyze_hrv(ecg: np.ndarray, sampling_rate: float = 100.0) -> tuple[dict, np.ndarray]:
    cleaned = clean_ecg(ecg, sampling_rate)
    rpeaks_uncorrected = _detect_rpeaks_neurokit(cleaned, sampling_rate)
    if len(rpeaks_uncorrected) < 3:
        raise RuntimeError("Too few R-peaks detected to compute HRV.")
    rpeaks = fix_rpeaks_kubios(rpeaks_uncorrected, sampling_rate, iterative=True)
    if len(rpeaks) < 3:
        rpeaks = rpeaks_uncorrected

    rri_ms = np.diff(rpeaks) / sampling_rate * 1000.0
    # Remove any non-physiological / non-positive intervals defensively.
    valid = np.isfinite(rri_ms) & (rri_ms > 0)
    if not np.all(valid):
        rpeaks = rpeaks[np.r_[True, valid]]
        rri_ms = np.diff(rpeaks) / sampling_rate * 1000.0
    rri_time_s = np.cumsum(rri_ms / 1000.0)

    time_feats = compute_time_domain(rri_ms, rri_time_s)
    freq_feats = compute_frequency_domain(rri_ms, rri_time_s, sampling_rate=sampling_rate)
    nonlin_feats = compute_nonlinear_domain(rri_ms)

    features: dict = {
        "n_samples": int(len(ecg)),
        "sampling_rate_hz": float(sampling_rate),
        "duration_s": float(len(ecg) / sampling_rate),
        "n_rpeaks": int(len(rpeaks)),
        "n_rpeaks_uncorrected": int(len(rpeaks_uncorrected)),
        "n_rr_intervals": int(len(rri_ms)),
    }

    # Time-domain canonical names
    features.update(
        {
            "mean_nn_ms": time_feats["MeanNN"],
            "sdnn_ms": time_feats["SDNN"],
            "rmssd_ms": time_feats["RMSSD"],
            "sdsd_ms": time_feats["SDSD"],
            "nn50": time_feats["NN50"],
            "nn20": time_feats["NN20"],
            "pnn50": time_feats["pNN50"],
            "pnn20": time_feats["pNN20"],
            "cvnn": time_feats["CVNN"],
            "cv_sd": time_feats["CVSD"],
            "median_nn_ms": time_feats["MedianNN"],
            "mad_nn_ms": time_feats["MadNN"],
            "mcvnn": time_feats["MCVNN"],
            "iqr_nn_ms": time_feats["IQRNN"],
            "sd_rmssd": time_feats["SDRMSSD"],
            "prc20_nn_ms": time_feats["Prc20NN"],
            "prc80_nn_ms": time_feats["Prc80NN"],
            "min_nn_ms": time_feats["MinNN"],
            "max_nn_ms": time_feats["MaxNN"],
            "hti": time_feats["HTI"],
            "tinn_ms": time_feats["TINN"],
            "sdann1_ms": time_feats["SDANN1"],
            "sdnni1_ms": time_feats["SDNNI1"],
            "sdann2_ms": time_feats["SDANN2"],
            "sdnni2_ms": time_feats["SDNNI2"],
            "sdann5_ms": time_feats["SDANN5"],
            "sdnni5_ms": time_feats["SDNNI5"],
            "mean_hr_bpm": time_feats["MeanHR"],
            "mean_instant_hr_bpm": time_feats["MeanInstantHR"],
            "sd_hr_bpm": time_feats["StdHR"],
            "min_hr_bpm": time_feats["MinHR"],
            "max_hr_bpm": time_feats["MaxHR"],
        }
    )
    for key in [
        "MeanNN", "SDNN", "SDANN1", "SDNNI1", "SDANN2", "SDNNI2", "SDANN5",
        "SDNNI5", "RMSSD", "SDSD", "CVNN", "CVSD", "MedianNN", "MadNN",
        "MCVNN", "IQRNN", "SDRMSSD", "Prc20NN", "Prc80NN", "pNN50", "pNN20",
        "MinNN", "MaxNN", "NN50", "NN20", "HTI", "TINN",
    ]:
        features[key] = time_feats[key]
    features["HR_mean"] = time_feats["MeanHR"]
    features["HR_std"] = time_feats["StdHR"]
    features["HR_min"] = time_feats["MinHR"]
    features["HR_max"] = time_feats["MaxHR"]
    for key in [
        "MeanNN", "SDNN", "SDANN1", "SDNNI1", "SDANN2", "SDNNI2", "SDANN5",
        "SDNNI5", "RMSSD", "SDSD", "CVNN", "CVSD", "MedianNN", "MadNN",
        "MCVNN", "IQRNN", "SDRMSSD", "Prc20NN", "Prc80NN", "pNN50", "pNN20",
        "MinNN", "MaxNN", "HTI", "TINN",
    ]:
        features["HRV_" + key] = time_feats[key]

    # Frequency-domain canonical names and aliases
    features.update(
        {
            "ulf_power_ms2": freq_feats["ULF"],
            "vlf_power_ms2": freq_feats["VLF"],
            "lf_power_ms2": freq_feats["LF"],
            "hf_power_ms2": freq_feats["HF"],
            "vhf_power_ms2": freq_feats["VHF"],
            "total_power_ms2": freq_feats["TP"],
            "lf_hf_ratio": freq_feats["LFHF"],
            "lf_nu_percent": freq_feats["LF_NU_percent"],
            "hf_nu_percent": freq_feats["HF_NU_percent"],
            "lf_nu": freq_feats["LF_NU"],
            "hf_nu": freq_feats["HF_NU"],
            "lf_peak_hz": freq_feats["LF_Peak_Hz"],
            "hf_peak_hz": freq_feats["HF_Peak_Hz"],
            "vlf_peak_hz": freq_feats["VLF_Peak_Hz"],
        }
    )
    for key in [
        "ULF", "VLF", "LF", "HF", "VHF", "TP", "LFHF", "LF_Power", "HF_Power",
        "VLF_Power", "VHF_Power", "Total_Power", "LF_HF_Ratio", "LF_NU",
        "HF_NU", "LF_NU_percent", "HF_NU_percent", "LF_Peak_Hz", "HF_Peak_Hz",
        "VLF_Peak_Hz",
    ]:
        features[key] = freq_feats[key]
    for key in [
        "HRV_ULF", "HRV_VLF", "HRV_LF", "HRV_HF", "HRV_VHF", "HRV_TP",
        "HRV_LFHF", "HRV_LFn", "HRV_HFn", "HRV_LnHF",
    ]:
        features[key] = freq_feats[key]

    # Non-linear canonical names and aliases
    features.update(
        {
            "sd1_ms": nonlin_feats["HRV_SD1"],
            "sd2_ms": nonlin_feats["HRV_SD2"],
            "sd1_sd2_ratio": nonlin_feats["HRV_SD1SD2"],
            "sd2_sd1_ratio": nonlin_feats["SD2_SD1_Ratio"],
            "poincare_area_ms2": nonlin_feats["HRV_S"],
            "csi": nonlin_feats["HRV_CSI"],
            "cvi": nonlin_feats["HRV_CVI"],
            "csi_modified": nonlin_feats["HRV_CSI_Modified"],
            "pip": nonlin_feats["HRV_PIP"],
            "ials": nonlin_feats["HRV_IALS"],
            "pss": nonlin_feats["HRV_PSS"],
            "pas": nonlin_feats["HRV_PAS"],
            "gi": nonlin_feats["HRV_GI"],
            "si": nonlin_feats["HRV_SI"],
            "ai": nonlin_feats["HRV_AI"],
            "pi": nonlin_feats["HRV_PI"],
            "c1d": nonlin_feats["HRV_C1d"],
            "c1a": nonlin_feats["HRV_C1a"],
            "sd1d_ms": nonlin_feats["HRV_SD1d"],
            "sd1a_ms": nonlin_feats["HRV_SD1a"],
            "c2d": nonlin_feats["HRV_C2d"],
            "c2a": nonlin_feats["HRV_C2a"],
            "sd2d_ms": nonlin_feats["HRV_SD2d"],
            "sd2a_ms": nonlin_feats["HRV_SD2a"],
            "cd": nonlin_feats["HRV_Cd"],
            "ca": nonlin_feats["HRV_Ca"],
            "sdnnd_ms": nonlin_feats["HRV_SDNNd"],
            "sdnna_ms": nonlin_feats["HRV_SDNNa"],
            "apen": nonlin_feats["HRV_ApEn"],
            "sampen": nonlin_feats["HRV_SampEn"],
            "shanen": nonlin_feats["HRV_ShanEn"],
            "dfa_alpha1": nonlin_feats["HRV_DFA_alpha1"],
            "dfa_alpha2": nonlin_feats["HRV_DFA_alpha2"],
            "hurst_exponent": nonlin_feats["HRV_DFA_alpha2"],
            "correlation_dimension": nonlin_feats["HRV_CD"],
            "higuchi_fd": nonlin_feats["HRV_HFD"],
            "katz_fd": nonlin_feats["HRV_KFD"],
            "lempel_ziv_complexity": nonlin_feats["HRV_LZC"],
        }
    )
    for key in [
        "SD1", "SD2", "SD1SD2", "SD1_SD2_Ratio", "SD2_SD1_Ratio", "S",
        "Poincare_Area", "CSI", "CVI", "CSI_Modified", "PIP", "IALS", "PSS",
        "PAS", "GI", "SI", "AI", "PI", "ApEn", "SampEn", "ShanEn",
        "DFA_alpha1", "DFA_Alpha1", "DFA_alpha2", "DFA_Alpha2",
        "Hurst_Exponent", "CD", "HFD", "KFD", "LZC", "Correlation_Dimension",
        "Higuchi_FD", "Katz_FD", "Lempel_Ziv_Complexity",
    ]:
        if key in nonlin_feats:
            features[key] = nonlin_feats[key]
    for key, value in nonlin_feats.items():
        if key.startswith("HRV_"):
            features[key] = value

    return features, rpeaks


def main():
    base_dir = Path(__file__).resolve().parent
    default_input = (
        base_dir
        / "benchmark"
        / "datasets"
        / "biosignals"
        / "bio_resting_5min_100hz.csv"
    )
    default_output = base_dir / "pred_results" / "hrv_analysis_pred.csv"

    parser = argparse.ArgumentParser(description="Compute time/frequency/non-linear HRV features from ECG.")
    parser.add_argument("--input", type=Path, default=default_input, help="Input ECG CSV file.")
    parser.add_argument("--output", type=Path, default=default_output, help="Output feature CSV file.")
    parser.add_argument("--column", type=str, default="ECG", help="ECG column name.")
    parser.add_argument("--fs", type=float, default=100.0, help="Sampling rate in Hz.")
    args = parser.parse_args()

    df = pd.read_csv(args.input)
    if args.column not in df.columns:
        # Fall back to a case-insensitive ECG-like column match.
        candidates = [c for c in df.columns if "ecg" in str(c).lower()]
        if not candidates:
            raise ValueError(f"Column '{args.column}' not found in {args.input}.")
        args.column = candidates[0]

    ecg = df[args.column].to_numpy(dtype=float)
    features, rpeaks = analyze_hrv(ecg, sampling_rate=args.fs)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = pd.DataFrame([features])
    result.to_csv(args.output, index=False)

    print(f"Sampling rate: {args.fs:g} Hz")
    print(f"R-peaks detected (uncorrected/corrected): "
          f"{features['n_rpeaks_uncorrected']}/{features['n_rpeaks']}")
    print(f"Mean NN: {features['mean_nn_ms']:.3f} ms | Mean HR: {features['mean_hr_bpm']:.3f} bpm")
    print(f"SDNN: {features['sdnn_ms']:.3f} ms | RMSSD: {features['rmssd_ms']:.3f} ms")
    print(f"LF/HF: {features['lf_hf_ratio']:.4f} | SD1: {features['sd1_ms']:.3f} ms | "
          f"SD2: {features['sd2_ms']:.3f} ms")
    print(f"ApEn: {features['apen']:.4f} | SampEn: {features['sampen']:.4f} | "
          f"DFA alpha1/2: {features['dfa_alpha1']:.4f}/{features['dfa_alpha2']:.4f}")
    print(f"Saved {len(result.columns)} features to: {args.output}")


if __name__ == "__main__":
    main()
