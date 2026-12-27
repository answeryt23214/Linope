#!/usr/bin/env python3
"""
ECG processing & visualization
==============================
Standalone program that:

1. Loads the ECG recording (benchmark/datasets/ecg_processing_data/ecg_data.pkl)
   together with the sampling rate (sampling_rate.txt).
2. Removes baseline wander and detects R peaks with a Pan-Tompkins style
   detector (band-pass -> derivative -> squaring -> moving-window integration),
   refined on the baseline-corrected signal.
3. Performs outlier correction:
     * false-positive beat rejection (too-close beats / implausibly small beats)
     * missed-beat recovery (gaps much longer than the local RR interval)
     * R-peak amplitude outliers (robust MAD / modified z-score) replaced by
       the local median of valid neighbouring beats
     * RR / instantaneous heart-rate outliers (physiological bounds and large
       deviation from the local RR median) replaced by the local RR median
4. Produces an overview figure and saves it to
   pred_results/ecg_processing_vis1_pred_result.png
"""

import os
import pickle

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec
from scipy import signal


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def butter_filt(x, fs, cutoff, btype, order=3):
    """Zero-phase Butterworth filter with safe padding."""
    nyq = 0.5 * fs
    if btype == "band":
        wn = [cutoff[0] / nyq, cutoff[1] / nyq]
    else:
        wn = cutoff / nyq
    b, a = signal.butter(order, wn, btype=btype)
    padlen = min(3 * max(len(a), len(b)), len(x) - 1)
    return signal.filtfilt(b, a, x, padlen=padlen)


def moving_average(x, win):
    win = max(1, int(win))
    return np.convolve(x, np.ones(win) / win, mode="same")


def robust_median_mad(values):
    med = np.median(values)
    mad = np.median(np.abs(values - med))
    sigma = 1.4826 * mad
    return float(med), float(max(sigma, 1e-12))


def local_median(values, half_win):
    n = len(values)
    out = np.empty(n)
    for i in range(n):
        lo, hi = max(0, i - half_win), min(n, i + half_win + 1)
        out[i] = np.median(values[lo:hi])
    return out


# --------------------------------------------------------------------------- #
# R-peak detection (Pan-Tompkins style)
# --------------------------------------------------------------------------- #
def detect_r_peaks(x, fs):
    """Detect R peaks; returns sorted peak sample indices."""
    # 1) baseline removal (high-pass 0.5 Hz) -> clean signal for measurements
    x_hp = butter_filt(x, fs, 0.5, "high", order=2)
    # 2) QRS detection band-pass 5-15 Hz
    bp = butter_filt(x_hp, fs, (5.0, 15.0), "band", order=3)
    # 3) derivative, squaring, moving-window integration (~150 ms)
    deriv = np.gradient(bp)
    energy = moving_average(deriv ** 2, round(0.150 * fs))
    # 4) candidate peaks with refractory distance 250 ms
    threshold = 0.25 * np.percentile(energy, 99.0)
    cand, _ = signal.find_peaks(
        energy, height=threshold, distance=int(round(0.25 * fs))
    )
    # 5) refine each candidate to the local R maximum of the clean signal
    search = int(round(0.10 * fs))
    peaks = []
    for c in cand:
        lo, hi = max(0, c - search), min(len(x), c + search + 1)
        peaks.append(lo + int(np.argmax(x_hp[lo:hi])))
    peaks = np.unique(np.asarray(peaks, dtype=int))

    # 6) enforce refractory period (keep the larger beat if two are too close)
    keep = []
    i = 0
    min_dist = int(round(0.25 * fs))
    while i < len(peaks):
        j = i
        while j + 1 < len(peaks) and peaks[j + 1] - peaks[j] < min_dist:
            j += 1
        group = peaks[i:j + 1]
        best = group[np.argmax(np.abs(x_hp[group]))]
        keep.append(best)
        i = j + 1
    peaks = np.asarray(keep, dtype=int)

    # 7) missed-beat recovery: search inside unusually long RR gaps
    rr = np.diff(peaks) / fs
    med_amp = np.median(np.abs(x_hp[peaks]))
    added = []
    for i in range(len(peaks) - 1):
        local = np.median(rr[max(0, i - 10):i + 11])
        gap = rr[i]
        if gap > 1.6 * local:
            n_miss = max(1, int(round(gap / local)) - 1)
            for k in range(1, n_miss + 1):
                expected = int(peaks[i] + gap * fs * k / (n_miss + 1))
                lo = max(peaks[i] + int(0.20 * fs), expected - int(0.20 * fs))
                hi = min(peaks[i + 1] - int(0.20 * fs), expected + int(0.20 * fs))
                if hi - lo > 2:
                    p = lo + int(np.argmax(x_hp[lo:hi]))
                    if np.abs(x_hp[p]) > 0.35 * med_amp:
                        added.append(p)
    if added:
        peaks = np.unique(np.concatenate([peaks, np.asarray(added, dtype=int)]))

    # 8) false-positive rejection: implausibly small beats
    amp = np.abs(x_hp[peaks])
    med_amp, sigma_amp = robust_median_mad(amp)
    valid = amp > max(0.35 * med_amp, med_amp - 5.0 * sigma_amp)
    return np.sort(peaks[valid]), x_hp


# --------------------------------------------------------------------------- #
# Outlier correction
# --------------------------------------------------------------------------- #
def correct_outliers(peaks, x_hp, x_raw, fs):
    """Return a dict with detected peaks, corrected amplitudes and RR/HR."""
    rr = np.diff(peaks) / fs
    rr_med_local = local_median(rr, 15)
    rr_mad_local = np.array([
        np.median(np.abs(rr[max(0, i - 15):i + 16] - rr_med_local[i]))
        for i in range(len(rr))
    ])
    rr_sigma_local = np.maximum(1.4826 * rr_mad_local, 1e-3)

    # --- RR / heart-rate outliers -----------------------------------------
    # (a) physiological range, (b) >25 % away from the local median,
    # (c) robust z-score > 4 relative to the local RR distribution
    rr_out_mask = (
        (rr < 0.30) | (rr > 2.00)
        | (np.abs(rr - rr_med_local) > 0.25 * rr_med_local)
        | (np.abs(rr - rr_med_local) > 4.0 * rr_sigma_local)
    )
    rr_corr = rr.copy()
    for i in np.where(rr_out_mask)[0]:
        rr_corr[i] = rr_med_local[i]

    # --- R-peak amplitude outliers ----------------------------------------
    amp = x_raw[peaks]
    amp_med, amp_sigma = robust_median_mad(amp)
    amp_z = (amp - amp_med) / amp_sigma
    amp_out_mask = np.abs(amp_z) > 3.5

    amp_corr = amp.copy()
    n = len(amp)
    for i in np.where(amp_out_mask)[0]:
        lo, hi = max(0, i - 8), min(n, i + 9)
        neigh = np.arange(lo, hi)
        neigh = neigh[(~amp_out_mask[neigh]) & (neigh != i)]
        if len(neigh) > 0:
            amp_corr[i] = np.median(amp[neigh])
        else:
            amp_corr[i] = amp_med

    return {
        "rr": rr,
        "rr_corr": rr_corr,
        "rr_med_local": rr_med_local,
        "rr_out_mask": rr_out_mask,
        "amp": amp,
        "amp_corr": amp_corr,
        "amp_out_mask": amp_out_mask,
        "amp_z": amp_z,
        "amp_med": amp_med,
    }


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    here = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(here, "benchmark", "datasets", "ecg_processing_data")
    ecg_path = os.path.join(data_dir, "ecg_data.pkl")
    fs_path = os.path.join(data_dir, "sampling_rate.txt")
    out_dir = os.path.join(here, "pred_results")
    out_path = os.path.join(out_dir, "ecg_processing_vis1_pred_result.png")
    os.makedirs(out_dir, exist_ok=True)

    # ---------------- load data ----------------
    with open(ecg_path, "rb") as f:
        obj = pickle.load(f)
    if hasattr(obj, "iloc"):
        ecg = obj.iloc[:, 0].to_numpy(dtype=float)
    elif isinstance(obj, dict):
        ecg = np.asarray(list(obj.values())[0], dtype=float).ravel()
    else:
        ecg = np.asarray(obj, dtype=float).ravel()
    with open(fs_path, "r") as f:
        fs = float(f.read().strip().split()[0])

    n = len(ecg)
    t = np.arange(n) / fs
    duration = n / fs

    # ---------------- R-peak detection ----------------
    peaks, x_hp = detect_r_peaks(ecg, fs)

    # ---------------- outlier correction ----------------
    res = correct_outliers(peaks, x_hp, ecg, fs)
    rr = res["rr"]
    rr_corr = res["rr_corr"]
    amp = res["amp"]
    amp_corr = res["amp_corr"]
    rr_out_mask = res["rr_out_mask"]
    amp_out_mask = res["amp_out_mask"]

    t_beat = peaks / fs
    t_rr = (peaks[:-1] + np.diff(peaks) / 2.0) / fs  # midpoints of RR intervals

    hr_raw = 60.0 / rr
    hr_corr = 60.0 / rr_corr
    mean_hr = float(np.mean(hr_corr))
    med_hr = float(np.median(hr_corr))

    n_amp_out = int(amp_out_mask.sum())
    n_rr_out = int(rr_out_mask.sum())

    print("=== ECG processing summary ===")
    print(f"Sampling rate      : {fs:g} Hz")
    print(f"Samples / duration : {n} samples / {duration:.1f} s")
    print(f"R peaks detected   : {len(peaks)}")
    print(f"Mean heart rate    : {mean_hr:.1f} bpm (median {med_hr:.1f} bpm)")
    print(f"RR range (corrected): {rr_corr.min()*1000:.0f} - {rr_corr.max()*1000:.0f} ms")
    print(f"RR outliers corrected        : {n_rr_out}")
    print(f"R-peak amplitude outliers corrected: {n_amp_out}")

    # ---------------- figure ----------------
    plt.rcParams.update({
        "font.size": 9.5,
        "axes.titlesize": 11,
        "axes.titleweight": "bold",
        "axes.labelsize": 9.5,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "grid.linestyle": "--",
        "legend.fontsize": 8.5,
        "figure.facecolor": "white",
    })

    fig = plt.figure(figsize=(16, 11.5))
    gs = GridSpec(3, 2, height_ratios=[1.35, 1.0, 1.0], hspace=0.38, wspace=0.16,
                  left=0.055, right=0.985, top=0.915, bottom=0.055)

    c_raw = "#4c72b0"
    c_corr = "#2ca02c"
    c_out = "#d62728"
    c_amp = "#1f9ea8"

    # ---- Panel A: full overview ------------------------------------------
    ax = fig.add_subplot(gs[0, :])
    ax.plot(t, ecg, color=c_raw, lw=0.45, alpha=0.85, label="ECG signal (raw)")
    ax.plot(t_beat, ecg[peaks], linestyle="none", marker="o", ms=2.6,
            color=c_out, alpha=0.95, label=f"Detected R peaks (n={len(peaks)})")
    if n_amp_out > 0:
        ax.plot(t_beat[amp_out_mask], ecg[peaks][amp_out_mask], linestyle="none",
                marker="o", ms=9, mfc="none", mec="#ff7f0e", mew=1.6,
                label=f"Amplitude outliers corrected (n={n_amp_out})")
    if n_rr_out > 0:
        ax.plot(t_rr[rr_out_mask], 60.0 / rr[rr_out_mask], linestyle="none",
                marker="x", ms=7, color="purple", mew=1.4,
                label=f"RR outliers corrected (n={n_rr_out})")
    if n_rr_out == 0:
        ax.plot([], [], linestyle="none",
                label="RR outliers corrected (n=0)")
    ax.set_xlim(0, duration)
    ylo, yhi = np.percentile(ecg, [0.05, 99.95])
    ax.set_ylim(ylo - 250, yhi + 250)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude (a.u.)")
    ax.set_title("A. Overview of the ECG recording with detected R peaks")
    ax.legend(loc="upper right", ncol=4, framealpha=0.9)

    stats_txt = (
        f"fs = {fs:g} Hz | duration = {duration:.1f} s\n"
        f"R peaks = {len(peaks)} | mean HR = {mean_hr:.1f} bpm\n"
        f"RR outliers corrected = {n_rr_out}\n"
        f"Amplitude outliers corrected = {n_amp_out}"
    )
    ax.text(0.006, 0.97, stats_txt, transform=ax.transAxes, ha="left", va="top",
            fontsize=8.5, bbox=dict(boxstyle="round,pad=0.35", fc="white",
                                    ec="#999999", alpha=0.9))

    # ---- Panel B: zoom around artifact / corrected outlier beats ---------
    zoom1 = (465.0, 485.0)
    ax = fig.add_subplot(gs[1, 0])
    m = (t >= zoom1[0]) & (t <= zoom1[1])
    ax.plot(t[m], ecg[m], color=c_raw, lw=0.9, label="ECG signal")
    bm = (t_beat >= zoom1[0]) & (t_beat <= zoom1[1])
    ax.plot(t_beat[bm], ecg[peaks][bm], linestyle="none", marker="o", ms=5,
            color=c_out, label="Detected R peaks", zorder=4)
    om = bm & amp_out_mask
    if om.any():
        ax.plot(t_beat[om], ecg[peaks][om], linestyle="none", marker="o",
                ms=13, mfc="none", mec="#ff7f0e", mew=2.0,
                label="Outlier beat corrected", zorder=5)
        # show corrected amplitude level
        idxs = np.where(om)[0]
        offsets = [(-10, 24), (-120, 38), (48, 10), (0, 24)]
        for k, i in enumerate(idxs):
            dx, dy = offsets[k % len(offsets)]
            ax.plot([t_beat[i] - 0.35, t_beat[i] + 0.35],
                    [amp_corr[i], amp_corr[i]], color=c_corr, lw=1.6, ls="-",
                    zorder=5)
            ax.annotate(f"corrected\n{amp_corr[i]:.0f}",
                        xy=(t_beat[i], ecg[peaks][i]),
                        xytext=(dx, dy), textcoords="offset points",
                        ha="center", fontsize=7.5, color="#b35900",
                        arrowprops=dict(arrowstyle="->", color="#b35900", lw=1.0))
    ax.set_xlim(*zoom1)
    ax.set_ylim(ylo - 250, yhi + 1800)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude (a.u.)")
    ax.set_title("B. Zoom (465-485 s): artifact region with corrected outlier beats")
    ax.legend(loc="lower left", framealpha=0.9)

    # ---- Panel C: zoom on a clean segment --------------------------------
    zoom2 = (100.0, 110.0)
    ax = fig.add_subplot(gs[1, 1])
    m = (t >= zoom2[0]) & (t <= zoom2[1])
    ax.plot(t[m], ecg[m], color=c_raw, lw=0.9, label="ECG signal")
    bm = (t_beat >= zoom2[0]) & (t_beat <= zoom2[1])
    ax.plot(t_beat[bm], ecg[peaks][bm], linestyle="none", marker="o", ms=5,
            color=c_out, label="Detected R peaks", zorder=4)
    # annotate RR intervals of this segment
    bp = peaks[bm]
    for k in range(len(bp)):
        ax.annotate(f"R{k+1}", xy=(bp[k] / fs, ecg[bp[k]]),
                    xytext=(bp[k] / fs, ecg[bp[k]] + 480),
                    ha="center", fontsize=7, color="#333333")
    rrs = np.diff(bp) / fs
    for k in range(len(rrs)):
        xm = (bp[k] + bp[k + 1]) / 2.0 / fs
        ax.annotate(f"{rrs[k]*1000:.0f} ms", xy=(xm, -1450),
                    ha="center", va="top", fontsize=6.5, color="#555555")
        ax.plot([bp[k] / fs, bp[k + 1] / fs], [-1150, -1150],
                color="#888888", lw=0.8)
        ax.plot([bp[k] / fs, bp[k] / fs], [-1150, -950], color="#888888", lw=0.8)
        ax.plot([bp[k + 1] / fs, bp[k + 1] / fs], [-1150, -950], color="#888888", lw=0.8)
    ax.set_xlim(*zoom2)
    ax.set_ylim(-1800, yhi + 950)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude (a.u.)")
    ax.set_title("C. Zoom (100-110 s): clean segment, R peaks and RR intervals",
                 pad=24)
    ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.005), ncol=2,
              frameon=False, borderaxespad=0.0)

    # ---- Panel D: instantaneous heart rate -------------------------------
    ax = fig.add_subplot(gs[2, 0])
    ax.plot(t_rr, hr_raw, color="#9e9e9e", lw=1.0, alpha=0.9,
            label="HR from raw RR intervals")
    ax.plot(t_rr, hr_corr, color=c_corr, lw=1.0, alpha=0.95,
            label="HR after outlier correction")
    if n_rr_out > 0:
        ax.plot(t_rr[rr_out_mask], hr_raw[rr_out_mask], linestyle="none",
                marker="x", ms=8, mew=1.8, color=c_out,
                label=f"RR outliers (n={n_rr_out})")
    ax.axhline(mean_hr, color="#1f77b4", ls="--", lw=1.1,
               label=f"Mean HR = {mean_hr:.1f} bpm")
    ax.set_xlim(0, duration)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Heart rate (bpm)")
    ax.set_title("D. Instantaneous heart rate (RR tachogram) before / after correction",
                 pad=24)
    ax.legend(loc="lower left", bbox_to_anchor=(0.0, 1.005), ncol=4,
              frameon=False, borderaxespad=0.0, columnspacing=1.2,
              handlelength=1.8, handletextpad=0.5)

    # ---- Panel E: R-peak amplitude with outlier correction ---------------
    ax = fig.add_subplot(gs[2, 1])
    ax.plot(t_beat, amp, linestyle="none", marker=".", ms=5, color="#9e9e9e",
            label="Raw R-peak amplitude")
    ax.plot(t_beat, amp_corr, color=c_amp, lw=0.9, alpha=0.9,
            label="After outlier correction")
    ax.plot(t_beat[~amp_out_mask], amp[~amp_out_mask], linestyle="none",
            marker=".", ms=4.5, color="#3b6fb6")
    if n_amp_out > 0:
        ax.plot(t_beat[amp_out_mask], amp[amp_out_mask], linestyle="none",
                marker="o", ms=8, mfc="none", mec=c_out, mew=1.7,
                label=f"Amplitude outliers (n={n_amp_out})")
        ax.plot(t_beat[amp_out_mask], amp_corr[amp_out_mask], linestyle="none",
                marker="o", ms=6, color=c_corr)
    ax.axhline(res["amp_med"], color="#444444", ls="--", lw=1.0,
               label=f"Median = {res['amp_med']:.0f}")
    ax.set_xlim(0, duration)
    ax.set_ylim(min(amp.min(), amp_corr.min()) - 160,
                max(amp.max(), amp_corr.max()) + 160)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("R-peak amplitude (a.u.)")
    ax.set_title("E. R-peak amplitude series with outlier correction")
    ax.legend(loc="lower left", ncol=2, framealpha=0.9)

    fig.suptitle(
        "ECG Processing: R-Peak Detection and Outlier Correction",
        fontsize=15, fontweight="bold", y=0.975,
    )

    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    print(f"Saved figure -> {out_path}")


if __name__ == "__main__":
    main()
