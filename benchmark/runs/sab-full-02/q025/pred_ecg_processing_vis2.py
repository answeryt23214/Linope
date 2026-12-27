"""
ECG processing and HRV visualization (phase 2).

Pipeline
--------
1. Load ECG data (ecg_data.pkl) and the sampling rate (sampling_rate.txt).
2. Preprocess: robust detrending / band-pass filtering.
3. R peak detection (Pan-Tompkins style: 5-15 Hz band-pass -> derivative ->
   squaring -> moving-window integration -> adaptive threshold -> local
   refinement on the 0.5-45 Hz signal).
4. Outlier correction: physiological bounds + local-median deviation test on
   the RR series, outliers are replaced by linear interpolation.
5. Split the recording into two phases by wall-clock time:
       phase 1: 12:32 -> 12:35
       phase 2: 12:35 -> 12:38
6. HRV analysis of phase 2 (time domain, Poincare, frequency domain) and
   save the final figure to:
       pred_results/ecg_processing_vis2_pred_result.png

Run:  python pred_ecg_processing_vis2.py
"""

from __future__ import annotations

import datetime as dt
import os
import pickle

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Ellipse
from scipy.signal import butter, filtfilt, find_peaks, welch

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "benchmark", "datasets", "ecg_processing_data")
ECG_FILE = os.path.join(DATA_DIR, "ecg_data.pkl")
FS_FILE = os.path.join(DATA_DIR, "sampling_rate.txt")
OUT_DIR = os.path.join(HERE, "pred_results")
OUT_PNG = os.path.join(OUT_DIR, "ecg_processing_vis2_pred_result.png")

# Phase boundaries (wall clock time of the recording day, local time)
PHASE_1 = ("12:32", "12:35")
PHASE_2 = ("12:35", "12:38")

# Analysis constants
RR_MIN, RR_MAX = 0.30, 2.00          # s  (30 - 200 bpm, physiological bounds)
RR_LOCAL_DEV = 0.20                  # relative deviation from local median
WINDOW_MEDIAN = 5                    # beats used for the local median
GRID_FS = 4.0                        # Hz, resampling grid for the PSD
LF_BAND = (0.04, 0.15)
HF_BAND = (0.15, 0.40)


# --------------------------------------------------------------------------- #
# 1. Loading
# --------------------------------------------------------------------------- #
def load_data():
    """Load the ECG recording and the sampling rate."""
    with open(ECG_FILE, "rb") as fh:
        df = pickle.load(fh)

    if isinstance(df, pd.DataFrame):
        col = "ecg" if "ecg" in df.columns else df.columns[0]
        values = df[col].to_numpy(dtype=float)
        index = df.index
    else:  # pragma: no cover - defensive
        values = np.asarray(df, dtype=float).ravel()
        index = pd.RangeIndex(len(values))

    fs_values = pd.read_csv(FS_FILE, header=None).to_numpy().ravel()
    fs = float(fs_values[0])

    if not isinstance(index, pd.DatetimeIndex):
        index = pd.date_range(start="1970-01-01", periods=len(values),
                              freq=pd.Timedelta(seconds=1.0 / fs), tz="UTC")
    return values, fs, index


# --------------------------------------------------------------------------- #
# 2. Preprocessing
# --------------------------------------------------------------------------- #
def bandpass(signal: np.ndarray, fs: float, low: float, high: float,
             order: int = 3) -> np.ndarray:
    """Zero-phase Butterworth band-pass filter."""
    nyq = fs / 2.0
    high = min(high, nyq * 0.99)
    b, a = butter(order, [low / nyq, high / nyq], btype="band")
    return filtfilt(b, a, signal)


def preprocess(signal: np.ndarray, fs: float) -> np.ndarray:
    """Basic cleaning: NaN handling, amplitude clipping, 0.5-45 Hz band-pass."""
    x = np.asarray(signal, dtype=float).copy()

    # missing samples -> linear interpolation
    bad = ~np.isfinite(x)
    if bad.any():
        good = np.flatnonzero(~bad)
        x[bad] = np.interp(np.flatnonzero(bad), good, x[good])

    # remove isolated non-physiological glitches.  The QRS upstroke is the
    # steepest genuine event of an ECG, so anything steeper than 3x the 99.9th
    # percentile of the absolute first difference is considered an artefact.
    diff = np.diff(x, prepend=x[0])
    d_abs = np.abs(diff)
    slope_ref = float(np.percentile(d_abs, 99.9)) + 1e-9
    spikes = d_abs > 3.0 * slope_ref
    n_spikes = int(spikes.sum())
    if spikes.any():
        # repair the sample(s) involved in the jump
        bad_idx = np.unique(np.clip(np.concatenate([np.flatnonzero(spikes),
                                                    np.flatnonzero(spikes) + 1]),
                                    0, len(x) - 1))
        good = np.setdiff1d(np.arange(len(x)), bad_idx)
        x[bad_idx] = np.interp(bad_idx, good, x[good])

    # 0.5-45 Hz band-pass: removes baseline wander and high frequency noise
    clean = bandpass(x, fs, 0.5, 45.0)
    return clean, n_spikes


# --------------------------------------------------------------------------- #
# 3. R peak detection
# --------------------------------------------------------------------------- #
def detect_r_peaks(signal: np.ndarray, fs: float) -> np.ndarray:
    """Pan-Tompkins style R peak detector. Returns sample indices."""
    # --- QRS energy envelope ---
    det = bandpass(signal, fs, 5.0, 15.0)                 # QRS dominated band
    deriv = np.gradient(det) * fs                         # slope
    energy = deriv ** 2                                   # non-linear emphasis
    win = max(1, int(round(0.12 * fs)))                   # 120 ms integration
    envelope = np.convolve(energy, np.ones(win) / win, mode="same")

    # --- candidate peaks with a 250 ms refractory period ---
    refractory = max(1, int(round(0.25 * fs)))
    candidates, _ = find_peaks(envelope, distance=refractory)
    if candidates.size == 0:
        raise RuntimeError("No QRS candidate found - check the input signal.")

    # --- adaptive threshold (local energy level) ---
    level = (pd.Series(envelope)
             .rolling(int(round(2.0 * fs)), center=True, min_periods=1)
             .mean()
             .to_numpy())
    keep = envelope[candidates] > 0.35 * level[candidates]
    peaks = candidates[keep]

    # fallback if the adaptive threshold is too strict
    if peaks.size < 3:
        strong = np.median(envelope[candidates]) * 1.5
        peaks = candidates[envelope[candidates] > strong]

    # --- refine: snap to the local amplitude maximum of the QRS complex ---
    search = max(1, int(round(0.08 * fs)))
    refined = np.empty_like(peaks)
    n = len(signal)
    for i, p in enumerate(peaks):
        lo, hi = max(0, p - search), min(n, p + search + 1)
        segment = np.abs(signal[lo:hi])
        refined[i] = lo + int(np.argmax(segment))

    # remove duplicates / enforce refractory period after refinement
    refined = np.unique(refined)
    keep_mask = np.ones(len(refined), dtype=bool)
    last = -np.inf
    for i, p in enumerate(refined):
        if p - last < refractory:
            keep_mask[i] = False
        else:
            last = p
    return refined[keep_mask]


# --------------------------------------------------------------------------- #
# 4. Outlier correction
# --------------------------------------------------------------------------- #
def correct_rr(rr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Detect and repair ectopic / missed-beat artefacts in an RR series.

    A beat interval is an outlier when it leaves the physiological range or
    deviates more than RR_LOCAL_DEV from its local (5 beat) median.
    Outliers are replaced by linear interpolation of the neighbouring valid
    intervals.
    """
    rr = np.asarray(rr, dtype=float).copy()
    original = rr.copy()
    outliers = np.zeros(len(rr), dtype=bool)

    if len(rr) < 4:
        return rr, outliers

    valid = (rr >= RR_MIN) & (rr <= RR_MAX)
    for _ in range(3):
        series = pd.Series(np.where(valid, rr, np.nan))
        local_median = (series.rolling(WINDOW_MEDIAN, center=True, min_periods=1)
                        .median()
                        .to_numpy())
        with np.errstate(invalid="ignore"):
            dev = np.abs(rr - local_median) / local_median
        new_valid = valid & (dev <= RR_LOCAL_DEV)
        if np.array_equal(new_valid, valid):
            break
        valid = new_valid

    outliers = ~valid
    if outliers.any() and (~outliers).sum() >= 2:
        idx = np.arange(len(rr))
        rr[outliers] = np.interp(idx[outliers], idx[~outliers], rr[~outliers])
    rr = np.where(np.isfinite(rr) & (rr > 0), rr, original)
    return rr, outliers


# --------------------------------------------------------------------------- #
# 5. HRV metrics
# --------------------------------------------------------------------------- #
def hrv_time_domain(rr: np.ndarray) -> dict:
    """Standard time-domain HRV indices for an RR series (seconds)."""
    rr = np.asarray(rr, dtype=float)
    diff = np.diff(rr)
    nn50 = int(np.sum(np.abs(diff) > 0.05))
    var_rr = float(np.var(rr, ddof=1))
    var_diff = float(np.var(diff, ddof=1))
    sd1 = np.sqrt(max(var_diff / 2.0, 0.0))
    sd2 = np.sqrt(max(2.0 * var_rr - var_diff / 2.0, 0.0))
    return {
        "n_beats": int(len(rr)),
        "mean_rr": float(np.mean(rr)),
        "mean_hr": float(60.0 / np.mean(rr)),
        "sdnn": float(np.std(rr, ddof=1)),
        "rmssd": float(np.sqrt(np.mean(diff ** 2))),
        "sdsd": float(np.std(diff, ddof=1)),
        "pnn50": float(100.0 * nn50 / max(1, len(diff))),
        "hr_min": float(60.0 / np.max(rr)),
        "hr_max": float(60.0 / np.min(rr)),
        "sd1": float(sd1),
        "sd2": float(sd2),
    }


def hrv_frequency_domain(rr: np.ndarray, fs_grid: float = GRID_FS) -> dict:
    """Welch PSD of the interpolated RR tachogram (4 Hz grid)."""
    rr = np.asarray(rr, dtype=float)
    if len(rr) < 8:
        return {"f": None, "psd": None, "lf": np.nan, "hf": np.nan,
                "total": np.nan, "lf_hf": np.nan}

    t_beat = np.cumsum(rr) - rr  # time of each beat (s)
    t_uni = np.arange(t_beat[0], t_beat[-1], 1.0 / fs_grid)
    # cubic spline interpolation of the tachogram onto a uniform grid
    try:
        from scipy.interpolate import CubicSpline
        tach = CubicSpline(t_beat, rr)(t_uni)
    except Exception:  # pragma: no cover
        tach = np.interp(t_uni, t_beat, rr)
    tach = tach - np.mean(tach)

    nperseg = int(min(len(tach), 4 * fs_grid * 16))  # <= 64 s segments
    nperseg = max(32, nperseg)
    f, psd = welch(tach, fs=fs_grid, nperseg=nperseg,
                   noverlap=nperseg // 2, detrend="linear")

    trapz = getattr(np, "trapezoid", None) or np.trapz

    def band_power(lo, hi):
        """Integrated power in ms^2 (PSD is in s^2/Hz -> 1e6)."""
        sel = (f >= lo) & (f < hi)
        if not sel.any():
            return np.nan
        return float(trapz(psd[sel], f[sel]) * 1e6)

    lf = band_power(*LF_BAND)
    hf = band_power(*HF_BAND)
    total = band_power(0.0033, 0.4)
    return {"f": f, "psd": psd, "lf": lf, "hf": hf, "total": total,
            "lf_hf": float(lf / hf) if hf and hf > 0 else np.nan}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def day_timestamp(index: pd.DatetimeIndex, hhmm: str) -> pd.Timestamp:
    """Build a timestamp for 'HH:MM' on the recording day (same timezone)."""
    hour, minute = (int(v) for v in hhmm.split(":"))
    tz = index.tz
    day = index[0].date()
    naive = dt.datetime.combine(day, dt.time(hour, minute, 0))
    if tz is not None:
        return pd.Timestamp(naive).tz_localize(tz)
    return pd.Timestamp(naive)


def slice_phase(peaks_sec: np.ndarray, t_start: float,
                t_end: float) -> np.ndarray:
    """Indices of R peaks whose sample time lies inside [t_start, t_end)."""
    return np.flatnonzero((peaks_sec >= t_start) & (peaks_sec < t_end))


# --------------------------------------------------------------------------- #
# 6. Main
# --------------------------------------------------------------------------- #
def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)

    # ---------------- 1. load ----------------
    ecg, fs, index = load_data()
    n = len(ecg)
    t_sec = np.arange(n) / fs
    t0_ns = index[0].value
    peak_time = t0_ns / 1e9 + t_sec  # absolute time (s) for every sample

    print(f"[load] samples={n}  fs={fs} Hz  duration={n / fs:.1f} s")
    print(f"[load] record: {index[0]} -> {index[-1]}")

    # ---------------- 2. preprocessing ----------------
    clean, n_spikes = preprocess(ecg, fs)
    print(f"[preprocess] 0.5-45 Hz band-pass applied, "
          f"{n_spikes} spike samples repaired")

    # ---------------- 3. R peak detection ----------------
    peak_idx = detect_r_peaks(clean, fs)
    peak_sec = t_sec[peak_idx]
    peak_abs = peak_time[peak_idx]
    print(f"[detect] {len(peak_idx)} R peaks detected "
          f"(mean HR ~ {60.0 / np.mean(np.diff(peak_sec)):.1f} bpm)")

    # ---------------- 4. outlier correction of the global RR series -------
    rr_all = np.diff(peak_sec)
    rr_all_corr, out_mask = correct_rr(rr_all)
    print(f"[correct] {int(out_mask.sum())} / {len(rr_all)} RR intervals "
          f"flagged as outliers and interpolated "
          f"({100.0 * out_mask.mean():.2f} %)")

    # keep only valid beats: drop the beats -> use the corrected RR series and
    # rebuild a clean beat time axis (used for the phase splitting)
    beat_t = np.concatenate(([peak_sec[0]], peak_sec[0] + np.cumsum(rr_all_corr)))
    beat_abs = (t0_ns / 1e9) + beat_t

    # ---------------- 5. phase splitting ----------------
    p1s = day_timestamp(index, PHASE_1[0])
    p1e = day_timestamp(index, PHASE_1[1])
    p2s = day_timestamp(index, PHASE_2[0])
    p2e = day_timestamp(index, PHASE_2[1])
    p1s_abs, p1e_abs = p1s.value / 1e9, p1e.value / 1e9
    p2s_abs, p2e_abs = p2s.value / 1e9, p2e.value / 1e9

    def phase_series(t_start, t_end):
        """Corrected RR intervals belonging to [t_start, t_end)."""
        beats = np.flatnonzero((beat_abs >= t_start) & (beat_abs < t_end))
        if beats.size < 2:
            return np.array([]), np.array([])
        rr = np.diff(beat_t[beats])
        rr, mask = correct_rr(rr)          # per-phase re-check
        tm = beat_abs[beats][1:]           # end time of each interval
        return rr, tm

    rr1, t1 = phase_series(p1s_abs, p1e_abs)
    rr2, t2 = phase_series(p2s_abs, p2e_abs)

    stats1 = hrv_time_domain(rr1)
    stats2 = hrv_time_domain(rr2)
    freq2 = hrv_frequency_domain(rr2)

    print(f"\n[phase 1] {PHASE_1[0]} - {PHASE_1[1]}: "
          f"{stats1['n_beats']} intervals, mean RR {stats1['mean_rr'] * 1000:.1f} ms, "
          f"HR {stats1['mean_hr']:.1f} bpm, SDNN {stats1['sdnn'] * 1000:.1f} ms, "
          f"RMSSD {stats1['rmssd'] * 1000:.1f} ms")
    print(f"[phase 2] {PHASE_2[0]} - {PHASE_2[1]}: "
          f"{stats2['n_beats']} intervals, mean RR {stats2['mean_rr'] * 1000:.1f} ms, "
          f"HR {stats2['mean_hr']:.1f} bpm, SDNN {stats2['sdnn'] * 1000:.1f} ms, "
          f"RMSSD {stats2['rmssd'] * 1000:.1f} ms, "
          f"pNN50 {stats2['pnn50']:.1f} %, SD1 {stats2['sd1'] * 1000:.1f} ms, "
          f"SD2 {stats2['sd2'] * 1000:.1f} ms")
    print(f"[phase 2] LF {freq2['lf']:.1f} ms^2, HF {freq2['hf']:.1f} ms^2, "
          f"LF/HF {freq2['lf_hf']:.2f}")

    # absolute timestamps (tz aware) for plotting
    tz = index.tz
    def to_dt(sec_abs):
        return pd.to_datetime(sec_abs, unit="s", utc=True).tz_convert(tz)

    x_all = index
    dt_p2 = to_dt(t2)
    dt_p1 = to_dt(t1)

    # ---------------- 7. figure ----------------
    plt.rcParams.update({
        "font.size": 10,
        "axes.titlesize": 12,
        "axes.titleweight": "bold",
        "axes.grid": True,
        "grid.alpha": 0.25,
        "figure.facecolor": "white",
    })
    fig = plt.figure(figsize=(16, 15))
    gs = fig.add_gridspec(4, 2, height_ratios=[1.0, 1.1, 1.15, 0.85],
                          hspace=0.42, wspace=0.22)
    fig.suptitle("ECG Processing and Heart Rate Variability  –  "
                 f"phase 2 ({PHASE_2[0]}–{PHASE_2[1]})",
                 fontsize=16, fontweight="bold", y=0.995)

    # ---- (a) full ECG + R peaks + phase windows ----
    ax0 = fig.add_subplot(gs[0, :])
    ax0.plot(t_sec, clean, color="#1f77b4", lw=0.5, label="ECG (0.5–45 Hz)")
    ax0.plot(peak_sec, clean[peak_idx], ".", ms=3.0, color="#d62728",
             label=f"detected R peaks (n={len(peak_idx)})")
    y_lo, y_hi = np.percentile(clean, [0.5, 99.5])
    pad = 0.20 * (y_hi - y_lo)
    ax0.set_ylim(y_lo - pad, y_hi + 2.2 * pad)
    for (ts, te, color, label) in [
            (p1s_abs, p1e_abs, "#6baed6",
             f"phase 1  {PHASE_1[0]}–{PHASE_1[1]}"),
            (p2s_abs, p2e_abs, "#fdae6b",
             f"phase 2  {PHASE_2[0]}–{PHASE_2[1]}  (HRV)")]:
        ax0.axvspan(ts - t0_ns / 1e9, te - t0_ns / 1e9, color=color, alpha=0.3,
                    label=label)
    ax0.set_xlim(0, t_sec[-1])
    ax0.set_xlabel("time within recording (s)")
    ax0.set_ylabel("amplitude (ADC units)")
    ax0.set_title("(a) ECG recording, detected R peaks and the two phases")
    ax0.legend(loc="upper right", ncol=2, fontsize=8.5, framealpha=0.92)

    # ---- (b) zoom: 10 s of ECG inside phase 2 with RR annotations ----
    ax1 = fig.add_subplot(gs[1, 0])
    zoom_start = p2s_abs - t0_ns / 1e9 + 60.0          # 12:36:00
    zoom_len = 10.0
    zs, ze = int(zoom_start * fs), int((zoom_start + zoom_len) * fs)
    zs, ze = max(0, zs), min(n, ze)
    ax1.plot(t_sec[zs:ze], clean[zs:ze], color="#1f77b4", lw=1.0)
    zpeaks = peak_idx[(peak_idx >= zs) & (peak_idx < ze)]
    ax1.plot(t_sec[zpeaks], clean[zpeaks], "v", ms=6.5, color="#d62728",
             label="R peak")
    ymax = np.max(clean[zs:ze])
    for j in range(1, len(zpeaks)):
        rri = (zpeaks[j] - zpeaks[j - 1]) / fs * 1000.0
        xm = (zpeaks[j] + zpeaks[j - 1]) / 2.0 / fs
        ax1.annotate("", xy=(t_sec[zpeaks[j]] - 0.005, ymax * 0.72),
                     xytext=(t_sec[zpeaks[j - 1]] + 0.005, ymax * 0.72),
                     arrowprops=dict(arrowstyle="<->", color="#2ca02c", lw=0.9))
        ax1.text(xm, ymax * 0.78, f"{rri:.0f}", ha="center", va="bottom",
                 fontsize=7.2, color="#1a7a1a")
    ax1.set_xlim(zoom_start, zoom_start + zoom_len)
    ax1.set_ylim(np.min(clean[zs:ze]) * 1.05, ymax * 1.16)
    ax1.set_xlabel("time within recording (s)")
    ax1.set_ylabel("amplitude (ADC units)")
    ax1.set_title("(b) R peak detection – 10 s excerpt of phase 2 "
                  "(RR in ms above)")
    ax1.legend(loc="lower right", fontsize=8.5, framealpha=0.92)

    # ---- (c) RR tachogram of phase 2 ----
    ax2 = fig.add_subplot(gs[1, 1])
    ax2.plot(dt_p2, rr2 * 1000.0, "-", color="#2ca02c", lw=1.3,
             marker="o", ms=3.2, mfc="white", mec="#2ca02c",
             label="RR interval (outlier corrected)")
    ax2.axhline(stats2["mean_rr"] * 1000.0, color="#d62728", lw=1.4,
                ls="--", label=f"mean = {stats2['mean_rr'] * 1000:.0f} ms")
    ax2.axhspan((stats2["mean_rr"] - stats2["sdnn"]) * 1000.0,
                (stats2["mean_rr"] + stats2["sdnn"]) * 1000.0,
                color="#d62728", alpha=0.12,
                label=f"mean ± SDNN (±{stats2['sdnn'] * 1000:.0f} ms)")
    ax2.set_xlim(p2s, p2e)
    ax2.set_title("(c) RR interval tachogram – phase 2")
    ax2.set_xlabel("time (local)")
    ax2.set_ylabel("RR interval (ms)")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    ax2.xaxis.set_major_locator(mdates.MinuteLocator(byminute=range(0, 60, 1)))
    ax2.xaxis.set_minor_locator(mdates.SecondLocator(bysecond=[30]))
    ax2.legend(loc="upper left", fontsize=8.5, framealpha=0.92)

    # ---- (d) Poincare plot ----
    ax3 = fig.add_subplot(gs[2, 0])
    if len(rr2) > 2:
        x_po, y_po = rr2[:-1] * 1000.0, rr2[1:] * 1000.0
    else:
        x_po = y_po = np.array([np.nan])
    ax3.plot(x_po, y_po, "o", ms=4.5, color="#9467bd", alpha=0.6,
             label=f"RR$_{{n+1}}$ vs RR$_n$  (n={len(rr2)})")
    lo_lim = float(min(x_po.min(), y_po.min()))
    hi_lim = float(max(x_po.max(), y_po.max()))
    d = 0.06 * (hi_lim - lo_lim) + 1e-6
    ax3.plot([lo_lim - d, hi_lim + d], [lo_lim - d, hi_lim + d],
             "k--", lw=1.0, alpha=0.6, label="identity line")
    ax3.axvline(stats2["mean_rr"] * 1000.0, color="gray", lw=0.9, ls=":")
    ax3.axhline(stats2["mean_rr"] * 1000.0, color="gray", lw=0.9, ls=":")
    ell = Ellipse((stats2["mean_rr"] * 1000.0, stats2["mean_rr"] * 1000.0),
                  width=2 * stats2["sd2"] * 1000.0,
                  height=2 * stats2["sd1"] * 1000.0, angle=45.0,
                  edgecolor="#ff7f0e", facecolor="none", lw=1.8,
                  label=f"SD1={stats2['sd1'] * 1000:.1f} ms, "
                        f"SD2={stats2['sd2'] * 1000:.1f} ms")
    ax3.add_patch(ell)
    ax3.set_xlim(lo_lim - d, hi_lim + d)
    ax3.set_ylim(lo_lim - d, hi_lim + d)
    ax3.set_aspect("equal", adjustable="box")
    ax3.set_xlabel("RR$_n$ (ms)")
    ax3.set_ylabel("RR$_{n+1}$ (ms)")
    ax3.set_title("(d) Poincaré plot – phase 2")
    ax3.legend(loc="upper left", fontsize=8.5, framealpha=0.92)

    # ---- (e) frequency domain ----
    ax4 = fig.add_subplot(gs[2, 1])
    if freq2["f"] is not None:
        f, psd = freq2["f"], freq2["psd"]
        psd_ms = psd * 1e6  # s^2/Hz -> ms^2/Hz
        ax4.plot(f, psd_ms, color="#1f77b4", lw=1.5)
        ax4.fill_between(f, 0, psd_ms, where=(f >= LF_BAND[0]) & (f < LF_BAND[1]),
                         color="#ff7f0e", alpha=0.40,
                         label=f"LF {LF_BAND[0]}–{LF_BAND[1]} Hz = "
                               f"{freq2['lf']:.0f} ms²")
        ax4.fill_between(f, 0, psd_ms, where=(f >= HF_BAND[0]) & (f < HF_BAND[1]),
                         color="#2ca02c", alpha=0.40,
                         label=f"HF {HF_BAND[0]}–{HF_BAND[1]} Hz = "
                               f"{freq2['hf']:.0f} ms²")
        ax4.set_xlim(0, 0.45)
        ax4.set_yscale("log")
        ax4.set_ylim(max(np.nanmin(psd_ms) * 0.5, 1e-2), np.nanmax(psd_ms) * 3)
        ax4.set_xlabel("frequency (Hz)")
        ax4.set_ylabel("PSD (ms²/Hz)")
        ax4.legend(loc="upper right", fontsize=8.5, framealpha=0.92)
    else:
        ax4.text(0.5, 0.5, "not enough beats for PSD", ha="center",
                 transform=ax4.transAxes)
    ax4.set_title(f"(e) RR power spectrum – phase 2 (LF/HF = {freq2['lf_hf']:.2f})")

    # ---- (f) metrics summary ----
    ax5 = fig.add_subplot(gs[3, :])
    ax5.axis("off")
    left, right = [], []
    for name, span, st, tgt in [("phase 1", f"{PHASE_1[0]}–{PHASE_1[1]}", stats1, left),
                                ("phase 2", f"{PHASE_2[0]}–{PHASE_2[1]}", stats2, right)]:
        tgt += [f"{name}   ({span})",
                f"  RR intervals : {st['n_beats']}",
                f"  mean RR      : {st['mean_rr'] * 1000:6.1f} ms",
                f"  mean HR      : {st['mean_hr']:6.1f} bpm  [{st['hr_min']:.0f}–{st['hr_max']:.0f}]",
                f"  SDNN         : {st['sdnn'] * 1000:6.1f} ms",
                f"  RMSSD        : {st['rmssd'] * 1000:6.1f} ms",
                f"  SDSD         : {st['sdsd'] * 1000:6.1f} ms",
                f"  pNN50        : {st['pnn50']:6.1f} %",
                f"  SD1 / SD2    : {st['sd1'] * 1000:.1f} / {st['sd2'] * 1000:.1f} ms"]
    right += ["",
              "  frequency domain (Welch, 4 Hz tachogram)",
              f"  total power  : {freq2['total']:6.0f} ms²",
              f"  LF power     : {freq2['lf']:6.0f} ms²",
              f"  HF power     : {freq2['hf']:6.0f} ms²",
              f"  LF/HF ratio  : {freq2['lf_hf']:6.2f}",
              "",
              f"  R peaks: {len(peak_idx)}   "
              f"outliers repaired: {int(out_mask.sum())} / {len(rr_all)} RR "
              f"({100.0 * out_mask.mean():.2f} %)"]

    box = dict(boxstyle="round,pad=0.6", facecolor="#f5f5f5",
               edgecolor="#bbbbbb")
    ax5.text(0.005, 0.98, "\n".join(left), va="top", ha="left",
             family="monospace", fontsize=9.2, bbox=box, transform=ax5.transAxes)
    ax5.text(0.505, 0.98, "\n".join(right), va="top", ha="left",
             family="monospace", fontsize=9.2, bbox=box, transform=ax5.transAxes)
    ax5.set_title("(f) HRV summary – phase 1 vs phase 2", loc="left")

    fig.savefig(OUT_PNG, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"\n[save] figure written to {OUT_PNG}")


if __name__ == "__main__":
    main()
