#!/usr/bin/env python3
"""
Standalone Respiratory Rate Variability (RRV) analysis pipeline.

The script:
  1. Loads the RSP channel from bio_eventrelated_100hz.csv (or a user supplied CSV).
  2. Cleans the respiratory signal (artifact/saturation handling, band-pass
     filtering, smoothing and detrending).
  3. Detects inhalation peaks and derives breath-to-breath (RR-like) intervals
     and an instantaneous respiratory-rate signal.
  4. Computes time-domain, frequency-domain and nonlinear RRV indices.
  5. Writes a one-row feature table to pred_results/rrv_analysis_pred.csv.

Only numpy, pandas and scipy are required.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import warnings

import numpy as np
import pandas as pd
from scipy.signal import butter, find_peaks, savgol_filter, sosfiltfilt, welch

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = BASE_DIR / "benchmark" / "datasets" / "biosignals" / "bio_eventrelated_100hz.csv"
DEFAULT_OUTPUT = BASE_DIR / "pred_results" / "rrv_analysis_pred.csv"
DEFAULT_FS = 100.0  # Hz


# ---------------------------------------------------------------------------
# Signal loading and cleaning
# ---------------------------------------------------------------------------
def load_rsp_signal(csv_path: Path, column: str | None = None) -> np.ndarray:
    """Load the RSP channel from a CSV file. Missing values are interpolated."""
    df = pd.read_csv(csv_path)
    if column is not None:
        if column not in df.columns:
            raise ValueError(f"Column '{column}' not found in {csv_path}")
        rsp_col = column
    else:
        candidates = [c for c in df.columns if c.strip().upper() == "RSP"]
        if not candidates:
            candidates = [c for c in df.columns if "RSP" in c.upper()]
        if not candidates:
            raise ValueError(f"No RSP column found in {csv_path}; columns={list(df.columns)}")
        rsp_col = candidates[0]

    x = pd.to_numeric(df[rsp_col], errors="coerce").astype(float)
    x = x.interpolate(method="linear", limit_direction="both").to_numpy(dtype=float)
    if len(x) < 10:
        raise ValueError("RSP signal is too short to analyze.")
    return x


def _dilate_mask(mask: np.ndarray, fs: float, seconds: float = 0.10) -> np.ndarray:
    """Dilate a boolean mask by a number of seconds on both sides."""
    n_pad = max(1, int(round(seconds * fs)))
    kernel = np.ones(2 * n_pad + 1, dtype=int)
    return np.convolve(mask.astype(int), kernel, mode="same") > 0


def clean_rsp_signal(x: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Clean the raw RSP signal.

    Steps
    -----
    1. Detect sensor saturation/clipping near the upper rail and replace those
       samples by linear interpolation from valid neighbours.
    2. Band-pass filter to the physiological respiratory band (0.05-1.0 Hz),
       removing baseline drift and high-frequency noise.
    3. Apply light Savitzky-Golay smoothing.

    Returns
    -------
    cleaned : np.ndarray
        Filtered and smoothed respiratory signal.
    artifact_mask : np.ndarray
        Boolean mask of samples considered artifact/saturation.
    """
    x = np.asarray(x, dtype=float).copy()
    x[~np.isfinite(x)] = np.nanmean(x[np.isfinite(x)])

    # --- Handle clipping / saturation near the upper rail --------------------
    signal_range = float(np.ptp(x))
    artifact_mask = np.zeros(len(x), dtype=bool)
    if signal_range > 0:
        # On this recording the sensor saturates at its maximal value: long
        # flat-topped plateaus near the top of the range.
        high_rail = np.nanmax(x) - 0.04 * signal_range
        artifact_mask = x >= high_rail

    # Dilate the mask slightly so filter ringing around artifacts is ignored.
    artifact_dilated = _dilate_mask(artifact_mask, fs, seconds=0.10)

    # Replace artifact samples with linear interpolation across the gap.
    if artifact_dilated.any():
        good = ~artifact_dilated
        if good.sum() < 2:
            raise ValueError("Too few valid RSP samples after artifact detection.")
        idx = np.arange(len(x))
        x_clean = x.copy()
        x_clean[~good] = np.interp(idx[~good], idx[good], x[good])
    else:
        x_clean = x

    # --- Band-pass filtering (respiratory band 0.05 - 1.0 Hz) ----------------
    nyq = fs / 2.0
    low = 0.05
    high = 1.0
    if high >= nyq:
        high = 0.99 * nyq
    if low >= high:
        low = 0.05 * high
    sos = butter(3, [low, high], btype="bandpass", fs=fs, output="sos")
    filtered = sosfiltfilt(sos, x_clean)

    # --- Light smoothing ------------------------------------------------------
    win = int(round(0.40 * fs))
    if win % 2 == 0:
        win += 1
    win = max(5, min(win, len(filtered) if len(filtered) % 2 == 1 else len(filtered) - 1))
    if win >= 5:
        filtered = savgol_filter(filtered, window_length=win, polyorder=2)

    return filtered, artifact_dilated


# ---------------------------------------------------------------------------
# Peak extraction and respiratory-rate signal
# ---------------------------------------------------------------------------
def extract_inhalation_peaks(
    cleaned_rsp: np.ndarray,
    artifact_mask: np.ndarray,
    fs: float,
    min_distance_s: float = 1.5,
) -> np.ndarray:
    """
    Detect inhalation (positive) peaks in the cleaned RSP signal.

    `min_distance_s=1.5` corresponds to a maximum plausible respiratory rate of
    40 breaths/min. Peaks located inside saturated/artifact regions are ignored.
    """
    signal_std = float(np.std(cleaned_rsp))
    prominence = max(1e-6, 0.25 * signal_std)
    distance = max(1, int(round(min_distance_s * fs)))

    peaks, _ = find_peaks(
        cleaned_rsp,
        distance=distance,
        prominence=prominence,
    )
    if len(peaks):
        peaks = peaks[~artifact_mask[peaks]]
    return peaks


def build_respiratory_rate_signal(
    peaks: np.ndarray,
    artifact_mask: np.ndarray,
    fs: float,
) -> dict:
    """
    Convert inhalation peak locations into breath-to-breath intervals and an
    instantaneous respiratory-rate (breaths/min) signal.

    Intervals that overlap an artifact/saturated segment are discarded. The
    remaining intervals are timestamped at their midpoint and interpolated onto
    a uniform 4 Hz grid for frequency-domain analysis.
    """
    peak_times = peaks / fs
    if len(peak_times) < 3:
        raise ValueError("Not enough inhalation peaks detected for RRV analysis.")

    mid_times = []
    ibi_s = []
    for i in range(len(peaks) - 1):
        start, end = int(peaks[i]), int(peaks[i + 1])
        if artifact_mask[start:end + 1].any():
            continue
        interval = (end - start) / fs
        # Physiological sanity bounds (1.5 s already enforced by peak distance)
        if interval < 1.0 or interval > 15.0:
            continue
        ibi_s.append(interval)
        mid_times.append(0.5 * (peak_times[i] + peak_times[i + 1]))

    if len(ibi_s) < 4:
        raise ValueError("Not enough valid breath intervals for RRV analysis.")

    mid_times = np.asarray(mid_times, dtype=float)
    ibi_s = np.asarray(ibi_s, dtype=float)
    rr_ms = ibi_s * 1000.0
    resp_rate_bpm = 60.0 / ibi_s

    # Uniformly resampled tachogram / respiratory-rate signal (4 Hz).
    resample_fs = 4.0
    grid_times = np.arange(mid_times[0], mid_times[-1] + 1e-9, 1.0 / resample_fs)
    rr_grid_ms = np.interp(grid_times, mid_times, rr_ms)
    resp_rate_grid_bpm = np.interp(grid_times, mid_times, resp_rate_bpm)

    return {
        "peak_times_s": peak_times,
        "interval_times_s": mid_times,
        "ibi_s": ibi_s,
        "rr_ms": rr_ms,
        "resp_rate_bpm": resp_rate_bpm,
        "resample_fs": resample_fs,
        "grid_times_s": grid_times,
        "rr_grid_ms": rr_grid_ms,
        "resp_rate_grid_bpm": resp_rate_grid_bpm,
    }


# ---------------------------------------------------------------------------
# RRV feature computations
# ---------------------------------------------------------------------------
def time_domain_features(ibi_s: np.ndarray) -> dict:
    """Time-domain RRV indices (interval features reported in ms and %)."""
    rr_ms = ibi_s * 1000.0
    resp_rate = 60.0 / ibi_s
    diffs = np.diff(rr_ms)

    mean_rr = float(np.mean(rr_ms))
    median_rr = float(np.median(rr_ms))
    sdnn = float(np.std(rr_ms, ddof=1)) if len(rr_ms) > 1 else 0.0
    rmssd = float(np.sqrt(np.mean(diffs ** 2))) if len(diffs) else 0.0
    sdsd = float(np.std(diffs, ddof=1)) if len(diffs) > 1 else 0.0
    nn50 = int(np.sum(np.abs(diffs) > 50.0)) if len(diffs) else 0
    pnn50 = float(100.0 * nn50 / len(diffs)) if len(diffs) else 0.0
    cv_rr = float(100.0 * sdnn / mean_rr) if mean_rr > 0 else 0.0

    rr_min = float(np.min(rr_ms))
    rr_max = float(np.max(rr_ms))
    rr_range = float(rr_max - rr_min)

    mean_resp_rate = float(np.mean(resp_rate))
    sd_resp_rate = float(np.std(resp_rate, ddof=1)) if len(resp_rate) > 1 else 0.0
    cv_resp_rate = 100.0 * sd_resp_rate / mean_resp_rate if mean_resp_rate > 0 else 0.0

    return {
        "mean_RR_ms": mean_rr,
        "median_RR_ms": median_rr,
        "SDNN_ms": sdnn,
        "RMSSD_ms": rmssd,
        "SDSD_ms": sdsd,
        "NN50": nn50,
        "pNN50_percent": pnn50,
        "CV_RR_percent": cv_rr,
        "min_RR_ms": rr_min,
        "max_RR_ms": rr_max,
        "range_RR_ms": rr_range,
        "mean_respiratory_rate_bpm": mean_resp_rate,
        "SD_respiratory_rate_bpm": sd_resp_rate,
        "CV_respiratory_rate_percent": cv_resp_rate,
        "min_respiratory_rate_bpm": float(np.min(resp_rate)),
        "max_respiratory_rate_bpm": float(np.max(resp_rate)),
    }


def _band_power(freqs: np.ndarray, psd: np.ndarray, low: float, high: float) -> float:
    """Integrate a PSD over a frequency band using the trapezoidal rule."""
    mask = (freqs >= low) & (freqs <= high)
    if np.sum(mask) < 2:
        return 0.0
    return float(np.trapezoid(psd[mask], freqs[mask]))


def frequency_domain_features(
    rr_grid_ms: np.ndarray,
    resample_fs: float,
) -> dict:
    """
    Frequency-domain RRV indices from the uniformly resampled RR tachogram.

    Standard HRV-like frequency bands are used:
      VLF: 0.0033-0.04 Hz
      LF : 0.04-0.15 Hz
      HF : 0.15-0.40 Hz
    Powers are expressed in ms^2.
    """
    x = np.asarray(rr_grid_ms, dtype=float)
    x = x - np.mean(x)
    if len(x) < 4:
        return {
            "VLF_power_ms2": 0.0,
            "LF_power_ms2": 0.0,
            "HF_power_ms2": 0.0,
            "total_power_ms2": 0.0,
            "VLF_power_percent": 0.0,
            "LF_power_percent": 0.0,
            "HF_power_percent": 0.0,
            "LF_power_nu": 0.0,
            "HF_power_nu": 0.0,
            "LF_HF_ratio": 0.0,
            "peak_frequency_Hz": 0.0,
            "spectral_entropy": 0.0,
        }

    nperseg = min(256, len(x))
    if nperseg < 8:
        nperseg = len(x)
    noverlap = nperseg // 2 if nperseg > 8 else 0
    nfft = max(4096, int(2 ** np.ceil(np.log2(max(nperseg, 16) * 8))))

    freqs, psd = welch(
        x,
        fs=resample_fs,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        nfft=nfft,
        detrend="linear",
        scaling="density",
    )
    psd = np.maximum(psd, 0.0)

    vlf = _band_power(freqs, psd, 0.0033, 0.04)
    lf = _band_power(freqs, psd, 0.04, 0.15)
    hf = _band_power(freqs, psd, 0.15, 0.40)
    total = _band_power(freqs, psd, 0.0033, 0.40)

    vlf_pct = 100.0 * vlf / total if total > 0 else 0.0
    lf_pct = 100.0 * lf / total if total > 0 else 0.0
    hf_pct = 100.0 * hf / total if total > 0 else 0.0
    lf_hf_sum = lf + hf
    lf_nu = 100.0 * lf / lf_hf_sum if lf_hf_sum > 0 else 0.0
    hf_nu = 100.0 * hf / lf_hf_sum if lf_hf_sum > 0 else 0.0
    lf_hf_ratio = lf / hf if hf > 0 else 0.0

    band_mask = (freqs >= 0.0033) & (freqs <= 0.40)
    if np.any(band_mask) and np.max(psd[band_mask]) > 0:
        peak_frequency = float(freqs[band_mask][np.argmax(psd[band_mask])])
    else:
        peak_frequency = 0.0

    # Normalized spectral entropy of the PSD within 0.0033-0.40 Hz.
    p = psd[band_mask]
    p_sum = float(np.sum(p))
    if p_sum > 0 and np.sum(p > 0) > 1:
        p_norm = p / p_sum
        p_norm = p_norm[p_norm > 0]
        spectral_entropy = float(-np.sum(p_norm * np.log(p_norm)) / np.log(len(p_norm)))
    else:
        spectral_entropy = 0.0

    return {
        "VLF_power_ms2": vlf,
        "LF_power_ms2": lf,
        "HF_power_ms2": hf,
        "total_power_ms2": total,
        "VLF_power_percent": float(vlf_pct),
        "LF_power_percent": float(lf_pct),
        "HF_power_percent": float(hf_pct),
        "LF_power_nu": float(lf_nu),
        "HF_power_nu": float(hf_nu),
        "LF_HF_ratio": float(lf_hf_ratio),
        "peak_frequency_Hz": peak_frequency,
        "spectral_entropy": spectral_entropy,
    }


# --------------------------- nonlinear helpers -----------------------------
def _sample_entropy(x: np.ndarray, m: int = 2, r_factor: float = 0.2) -> float:
    """Sample entropy using Chebyshev distance and r = r_factor * SD."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n <= m + 1:
        return 0.0
    sd = float(np.std(x, ddof=1))
    r = r_factor * sd
    if r <= 0:
        return 0.0

    def _count_matches(template_len: int) -> int:
        templates = np.array(
            [x[i:i + template_len] for i in range(n - template_len + 1)]
        )
        count = 0
        for i in range(len(templates) - 1):
            dist = np.max(np.abs(templates[i + 1:] - templates[i]), axis=1)
            count += int(np.sum(dist <= r))
        return count

    b = _count_matches(m)
    a = _count_matches(m + 1)
    if b == 0:
        return 0.0
    if a == 0:
        # No (m+1)-length matches: return the maximum finite value consistent
        # with one pseudo-match (avoids inf in the output table).
        return float(-np.log(1.0 / (b * b)))
    return float(-np.log(a / b))


def _approx_entropy(x: np.ndarray, m: int = 2, r_factor: float = 0.2) -> float:
    """Approximate entropy (Pincus) using Chebyshev distance."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n <= m + 1:
        return 0.0
    sd = float(np.std(x, ddof=1))
    r = r_factor * sd
    if r <= 0:
        return 0.0

    def _phi(template_len: int) -> float:
        templates = np.array(
            [x[i:i + template_len] for i in range(n - template_len + 1)]
        )
        c = np.empty(len(templates), dtype=float)
        for i in range(len(templates)):
            dist = np.max(np.abs(templates - templates[i]), axis=1)
            c[i] = np.sum(dist <= r) / len(templates)
        return float(np.mean(np.log(np.maximum(c, 1e-12))))

    return float(_phi(m) - _phi(m + 1))


def _dfa_alpha1(x: np.ndarray) -> float:
    """Short-term detrended fluctuation analysis exponent (scales 4-16 beats)."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 10:
        return 0.0
    y = np.cumsum(x - np.mean(x))
    max_scale = min(16, n // 2)
    if max_scale < 4:
        return 0.0
    scales = np.unique(
        np.round(np.logspace(np.log10(4), np.log10(max_scale), num=8)).astype(int)
    )
    scales = scales[(scales >= 4) & (scales <= max_scale)]

    used_scales = []
    fluct = []
    for scale in scales:
        n_windows = n // scale
        if n_windows < 2:
            continue
        segments = y[:n_windows * scale].reshape(n_windows, scale)
        t = np.arange(scale, dtype=float)
        rms = []
        for seg in segments:
            coeff = np.polyfit(t, seg, 1)
            trend = np.polyval(coeff, t)
            rms.append(np.mean((seg - trend) ** 2))
        used_scales.append(scale)
        fluct.append(np.sqrt(np.mean(rms)))

    if len(used_scales) < 2:
        return 0.0
    alpha = np.polyfit(np.log(used_scales), np.log(fluct), 1)[0]
    return float(alpha)


def _higuchi_fd(x: np.ndarray, kmax: int = 10) -> float:
    """Higuchi fractal dimension of a one-dimensional time series."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 8:
        return 0.0
    kmax = min(kmax, max(2, n // 4))
    lk_list = []
    k_list = []
    for k in range(1, kmax + 1):
        lengths = []
        for m in range(k):
            idx = np.arange(m, n, k)
            if len(idx) < 2:
                continue
            # Number of intervals in this subsequence.
            interval_count = len(idx) - 1
            length = np.sum(np.abs(x[idx[1:]] - x[idx[:-1]]))
            length *= (n - 1) / (interval_count * k)
            lengths.append(length)
        if lengths:
            k_list.append(k)
            lk_list.append(np.mean(lengths))
    if len(k_list) < 2 or np.any(np.asarray(lk_list) <= 0):
        return 0.0
    fd = np.polyfit(np.log(1.0 / np.asarray(k_list)), np.log(lk_list), 1)[0]
    return float(fd)


def _katz_fd(x: np.ndarray) -> float:
    """Katz fractal dimension of a normalized one-dimensional time series."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 3:
        return 0.0
    x_norm = (x - np.mean(x)) / (np.std(x) + 1e-12)
    # Curve in the (sample index, value) plane, with index scaled to [0, 1].
    t = np.linspace(0.0, 1.0, n)
    diffs = np.sqrt(np.diff(t) ** 2 + np.diff(x_norm) ** 2)
    total_length = float(np.sum(diffs))
    if total_length <= 0:
        return 0.0
    distances = np.sqrt((t - t[0]) ** 2 + (x_norm - x_norm[0]) ** 2)
    diameter = float(np.max(distances))
    if diameter <= 0:
        return 0.0
    n_steps = n - 1
    fd = np.log10(n_steps) / (np.log10(n_steps) + np.log10(diameter / total_length))
    return float(fd)


def _shannon_entropy_rr(rr_ms: np.ndarray, n_bins: int = 8) -> float:
    """Shannon entropy (bits) of the empirical RR interval distribution."""
    rr_ms = np.asarray(rr_ms, dtype=float)
    if len(rr_ms) < 2 or np.ptp(rr_ms) == 0:
        return 0.0
    hist, _ = np.histogram(rr_ms, bins=min(n_bins, max(2, len(rr_ms) // 2)))
    p = hist[hist > 0].astype(float)
    if p.sum() == 0:
        return 0.0
    p /= p.sum()
    return float(-np.sum(p * np.log2(p)))


def nonlinear_features(rr_ms: np.ndarray) -> dict:
    """Nonlinear RRV indices (Poincare, entropy, fractal measures)."""
    rr_ms = np.asarray(rr_ms, dtype=float)
    diffs = np.diff(rr_ms)

    sdnn = float(np.std(rr_ms, ddof=1)) if len(rr_ms) > 1 else 0.0
    sdsd = float(np.std(diffs, ddof=1)) if len(diffs) > 1 else 0.0
    sd1 = float(np.sqrt(0.5) * sdsd)
    sd2_sq = 2.0 * sdnn ** 2 - 0.5 * sdsd ** 2
    sd2 = float(np.sqrt(max(sd2_sq, 0.0)))
    sd1_sd2 = float(sd1 / sd2) if sd2 > 0 else 0.0
    poincare_area = float(np.pi * sd1 * sd2)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sampen = _sample_entropy(rr_ms, m=2, r_factor=0.2)
        apen = _approx_entropy(rr_ms, m=2, r_factor=0.2)
        dfa_alpha1 = _dfa_alpha1(rr_ms)
        higuchi = _higuchi_fd(rr_ms, kmax=10)
        katz = _katz_fd(rr_ms)
        shannon = _shannon_entropy_rr(rr_ms, n_bins=8)

    return {
        "SD1_ms": sd1,
        "SD2_ms": sd2,
        "SD1_SD2_ratio": sd1_sd2,
        "Poincare_area_ms2": poincare_area,
        "sample_entropy": float(sampen),
        "approx_entropy": float(apen),
        "DFA_alpha1": float(dfa_alpha1),
        "Higuchi_FD": float(higuchi),
        "Katz_FD": float(katz),
        "Shannon_entropy_RR": float(shannon),
    }


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------
def analyze_rrv(
    csv_path: Path,
    fs: float = DEFAULT_FS,
    rsp_column: str | None = None,
) -> pd.DataFrame:
    """Run the complete RRV pipeline and return a one-row feature DataFrame."""
    raw_rsp = load_rsp_signal(csv_path, column=rsp_column)
    cleaned_rsp, artifact_mask = clean_rsp_signal(raw_rsp, fs)
    peaks = extract_inhalation_peaks(cleaned_rsp, artifact_mask, fs)
    rr_data = build_respiratory_rate_signal(peaks, artifact_mask, fs)

    ibi_s = rr_data["ibi_s"]
    rr_ms = rr_data["rr_ms"]

    features: dict[str, float | int | str] = {
        "source_file": Path(csv_path).name,
        "sampling_rate_hz": float(fs),
        "duration_s": float(len(raw_rsp) / fs),
        "n_inhalation_peaks": int(len(peaks)),
        "n_valid_breaths": int(len(ibi_s)),
        "artifact_percent": float(100.0 * artifact_mask.mean()),
    }
    features.update(time_domain_features(ibi_s))
    features.update(
        frequency_domain_features(
            rr_data["rr_grid_ms"],
            resample_fs=rr_data["resample_fs"],
        )
    )
    features.update(nonlinear_features(rr_ms))

    return pd.DataFrame([features])


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clean RSP, extract inhalation peaks/respiratory rate, and compute RRV indices."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"Input CSV with an RSP column (default: {DEFAULT_INPUT})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output CSV path (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--fs",
        type=float,
        default=DEFAULT_FS,
        help="Sampling rate of the RSP signal in Hz (default: 100).",
    )
    parser.add_argument(
        "--column",
        type=str,
        default=None,
        help="Name of the RSP column (default: auto-detect).",
    )
    args = parser.parse_args()

    result = analyze_rrv(args.input, fs=args.fs, rsp_column=args.column)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.output, index=False)

    print(f"RRV analysis complete. Results written to: {args.output}")
    print(
        "Detected {n_peaks} inhalation peaks, {n_breaths} valid breath intervals."
        .format(
            n_peaks=int(result.loc[0, "n_inhalation_peaks"]),
            n_breaths=int(result.loc[0, "n_valid_breaths"]),
        )
    )
    print(
        "Mean RR = {mean:.1f} ms, SDNN = {sdnn:.1f} ms, RMSSD = {rmssd:.1f} ms, "
        "mean respiratory rate = {rate:.1f} breaths/min".format(
            mean=float(result.loc[0, "mean_RR_ms"]),
            sdnn=float(result.loc[0, "SDNN_ms"]),
            rmssd=float(result.loc[0, "RMSSD_ms"]),
            rate=float(result.loc[0, "mean_respiratory_rate_bpm"]),
        )
    )


if __name__ == "__main__":
    main()
