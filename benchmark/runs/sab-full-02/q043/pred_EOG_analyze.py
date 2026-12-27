#!/usr/bin/env python3
"""Analyze an Electrooculography (EOG) signal and detect eye blinks.

Pipeline
--------
1. Load the vertical EOG channel (``vEOG``) sampled at 100 Hz.
2. Clean the signal with a band-pass filter that removes slow drifts/trends
   (high-pass ~0.3 Hz) and high-frequency noise (low-pass ~10 Hz).
3. Detect eye-blink peaks in the cleaned signal with a peak-detection
   algorithm (NeuroKit2's neurokit method, with a SciPy fallback).
4. Plot the raw signal, the cleaned signal and the detected blink peaks, and
   save the figure to ``pred_results/EOG_analyze_pred.png``.

Usage
-----
    python pred_EOG_analyze.py
    python pred_EOG_analyze.py --data path/to/eog_100hz.csv --out pred_results/EOG_analyze_pred.png
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # non-interactive backend for headless execution
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.signal import butter, filtfilt, find_peaks

try:  # NeuroKit2 provides EOG-specific cleaning + blink detection
    import neurokit2 as nk
except ImportError:  # pragma: no cover
    nk = None

SAMPLING_RATE = 100  # Hz, matches eog_100hz.csv

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA = BASE_DIR / "benchmark" / "datasets" / "biosignals" / "eog_100hz.csv"
DEFAULT_OUT = BASE_DIR / "pred_results" / "EOG_analyze_pred.png"


def load_eog(path: Path) -> np.ndarray:
    """Load the EOG signal from a CSV file as a 1-D float array."""
    df = pd.read_csv(path)
    if df.shape[1] == 0:
        raise ValueError(f"No columns found in {path}")
    # Prefer an explicit vertical EOG column when present, else use first column.
    eog_col = None
    for col in df.columns:
        if "veog" in str(col).lower():
            eog_col = col
            break
    if eog_col is None:
        eog_col = df.columns[0]
    signal = pd.to_numeric(df[eog_col], errors="coerce").to_numpy(dtype=float)
    # Fill any missing samples by linear interpolation.
    if np.isnan(signal).any():
        idx = np.arange(signal.size)
        good = ~np.isnan(signal)
        signal[~good] = np.interp(idx[~good], idx[good], signal[good])
    return signal


def bandpass_filter(signal: np.ndarray, fs: int = SAMPLING_RATE,
                    lowcut: float = 0.3, highcut: float = 10.0) -> np.ndarray:
    """Zero-phase Butterworth band-pass filter (removes trends + noise)."""
    nyq = 0.5 * fs
    low = max(lowcut / nyq, 1e-5)
    high = min(highcut / nyq, 0.999)
    b, a = butter(4, [low, high], btype="bandpass")
    return filtfilt(b, a, signal)


def clean_eog(signal: np.ndarray, fs: int = SAMPLING_RATE) -> np.ndarray:
    """Remove noise and slow trends from the EOG signal."""
    if nk is not None:
        try:
            cleaned = nk.eog_clean(signal, sampling_rate=fs, method="neurokit")
            return np.asarray(cleaned, dtype=float)
        except Exception:
            pass
    return bandpass_filter(signal, fs=fs)


def detect_blinks(cleaned: np.ndarray, fs: int = SAMPLING_RATE) -> np.ndarray:
    """Return sample indices of detected eye-blink peaks."""
    if nk is not None:
        try:
            peaks = nk.eog_findpeaks(cleaned, sampling_rate=fs, method="neurokit")
            peaks = np.asarray(peaks, dtype=int)
            if peaks.size > 0:
                return peaks
        except Exception:
            pass
    # SciPy fallback: find prominent positive peaks with refractory spacing.
    span = max(float(np.ptp(cleaned)), 1e-12)
    peaks, _ = find_peaks(
        cleaned,
        height=0.3 * span,
        distance=max(1, int(0.25 * fs)),  # at most ~4 blinks per second
        prominence=0.2 * span,
    )
    return np.asarray(peaks, dtype=int)


def plot_result(raw: np.ndarray, cleaned: np.ndarray, peaks: np.ndarray,
                fs: int, out_path: Path) -> None:
    """Visualize raw/cleaned EOG and mark detected eye-blink peaks."""
    t = np.arange(raw.size) / fs

    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True,
                             gridspec_kw={"height_ratios": [1, 2]})

    # Top: raw signal
    axes[0].plot(t, raw, color="#7f8c8d", lw=0.8, label="Raw vEOG")
    axes[0].set_ylabel("Amplitude")
    axes[0].set_title("Raw EOG signal")
    axes[0].legend(loc="upper right")

    # Bottom: cleaned signal with blink peaks
    axes[1].plot(t, cleaned, color="#2c3e50", lw=0.9, label="Filtered EOG")
    if peaks.size:
        axes[1].plot(t[peaks], cleaned[peaks], "o", color="#e74c3c", ms=6,
                     label=f"Eye blinks (n={peaks.size})")
        # Annotate a subset so the figure stays readable.
        step = max(1, peaks.size // 15)
        for i in peaks[::step]:
            axes[1].annotate(f"{t[i]:.2f}s", (t[i], cleaned[i]),
                             textcoords="offset points", xytext=(0, 9),
                             ha="center", fontsize=7, color="#c0392b")
    # Mark blink regions lightly.
    for i in peaks:
        axes[1].axvline(t[i], color="#e74c3c", alpha=0.12, lw=1)
    axes[1].set_xlabel("Time (s)")
    axes[1].set_ylabel("Amplitude")
    axes[1].set_title("Filtered EOG with detected eye-blink peaks")
    axes[1].legend(loc="upper right")

    for ax in axes:
        ax.grid(alpha=0.25)

    fig.suptitle("EOG Analysis: Filtering and Eye-Blink Detection", fontsize=13)
    fig.tight_layout(rect=[0, 0, 1, 0.97])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="EOG filtering and eye-blink detection")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA,
                        help="Path to the EOG CSV file")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="Path to save the visualization PNG")
    parser.add_argument("--fs", type=int, default=SAMPLING_RATE,
                        help="Sampling rate in Hz (default: 100)")
    args = parser.parse_args()

    raw = load_eog(args.data)
    cleaned = clean_eog(raw, fs=args.fs)
    peaks = detect_blinks(cleaned, fs=args.fs)

    plot_result(raw, cleaned, peaks, args.fs, args.out)

    peak_times = peaks / args.fs
    duration = raw.size / args.fs
    print(f"Loaded EOG: {raw.size} samples ({duration:.1f} s) at {args.fs} Hz")
    print(f"Detected {peaks.size} eye blinks.")
    if peaks.size:
        print(f"Blink rate: {peaks.size / (duration / 60.0):.1f} blinks/min")
        print("Blink peak sample indices:", peaks.tolist())
        print("Blink peak times (s):", [round(float(x), 2) for x in peak_times])
    print(f"Saved visualization to: {args.out}")


if __name__ == "__main__":
    main()
