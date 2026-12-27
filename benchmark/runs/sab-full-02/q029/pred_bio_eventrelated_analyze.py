#!/usr/bin/env python3
"""
Event-related biosignal analysis for ``bio_eventrelated_100hz.csv``.

The script localizes the stimulus events from the Photosensor channel, processes
the ECG / RSP / EDA signals, builds epochs around each event, and computes the
event-related features requested for this dataset:

    Condition, ECG_Rate_Mean, RSP_Rate_Mean, EDA_Peak_Amplitude

The canonical implementation uses NeuroKit2 (the pipeline from the NeuroKit
event-related example).  A self-contained NumPy/SciPy fallback is provided so
that the script still runs if NeuroKit2 is not installed.

Output:
    pred_results/bio_eventrelated_100hz_analysis_pred.csv
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.interpolate import PchipInterpolator
from scipy.signal import butter, filtfilt, find_peaks, sosfiltfilt

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SAMPLING_RATE = 100
EPOCH_START = -1.0  # seconds relative to event onset
EPOCH_END = 6.0
DATASET_NAME = "bio_eventrelated_100hz.csv"
OUTPUT_NAME = "bio_eventrelated_100hz_analysis_pred.csv"

# The participant viewed 4 images (2 negative, 2 neutral) in this order, as
# indicated by the Photosensor triggers.
CONDITION_LIST = ["Negative", "Neutral", "Neutral", "Negative"]

OUTPUT_COLUMNS = [
    "Condition",
    "ECG_Rate_Mean",
    "RSP_Rate_Mean",
    "EDA_Peak_Amplitude",
]


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------
def locate_dataset() -> Path:
    """Locate bio_eventrelated_100hz.csv relative to the script/workspace."""
    here = Path(__file__).resolve().parent
    candidates = [
        here / "benchmark" / "datasets" / "biosignals" / DATASET_NAME,
        here / "benchmark" / "datasets" / "biosignals" / "biosignals" / DATASET_NAME,
        here / "datasets" / "biosignals" / DATASET_NAME,
        here / "datasets" / "biosignals" / "biosignals" / DATASET_NAME,
        here / DATASET_NAME,
        Path.cwd() / "benchmark" / "datasets" / "biosignals" / DATASET_NAME,
        Path.cwd() / "benchmark" / "datasets" / "biosignals" / "biosignals" / DATASET_NAME,
        Path.cwd() / DATASET_NAME,
    ]
    for path in candidates:
        if path.is_file():
            return path

    # Recursive fallback (bounded to the workspace).
    for root in (here, Path.cwd()):
        hits = sorted(root.rglob(DATASET_NAME))
        if hits:
            return hits[0]

    raise FileNotFoundError(f"Could not find {DATASET_NAME} in the workspace.")


def output_path() -> Path:
    here = Path(__file__).resolve().parent
    out_dir = here / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / OUTPUT_NAME


# ---------------------------------------------------------------------------
# NeuroKit2 pipeline (primary)
# ---------------------------------------------------------------------------
def _import_neurokit():
    """Import neurokit2, optionally attempting a quiet installation."""
    if os.environ.get("BIO_EVENTRELATED_FORCE_FALLBACK") == "1":
        return None
    try:
        return importlib.import_module("neurokit2")
    except Exception:
        pass

    # Best-effort install when running in a fresh environment.
    try:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "neurokit2"],
            check=False,
            timeout=180,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None

    try:
        return importlib.import_module("neurokit2")
    except Exception:
        return None


def analyze_with_neurokit(data: pd.DataFrame, nk) -> pd.DataFrame:
    onsets_fb, _ = _fallback_find_events(data["Photosensor"])
    events = nk.events_find(
        data["Photosensor"],
        threshold_keep="below",
        event_conditions=_event_conditions_for(len(onsets_fb)),
    )

    data_clean, _ = nk.bio_process(
        ecg=data["ECG"],
        rsp=data["RSP"],
        eda=data["EDA"],
        keep=data["Photosensor"],
        sampling_rate=SAMPLING_RATE,
    )

    epochs = nk.epochs_create(
        data_clean,
        events,
        sampling_rate=SAMPLING_RATE,
        epochs_start=EPOCH_START,
        epochs_end=EPOCH_END,
    )

    features = nk.bio_analyze(epochs, sampling_rate=SAMPLING_RATE)
    result = features.loc[:, OUTPUT_COLUMNS].copy()
    result = result.reset_index(drop=True)
    return result


# ---------------------------------------------------------------------------
# Pure NumPy/SciPy fallback (mirrors the NeuroKit2 pipeline closely)
# ---------------------------------------------------------------------------
def _event_conditions_for(n_events: int):
    if n_events == len(CONDITION_LIST):
        return list(CONDITION_LIST)
    return [CONDITION_LIST[i % len(CONDITION_LIST)] for i in range(n_events)]


def _fallback_find_events(event_channel, duration_min: int = 1):
    """Equivalent to nk.events_find(..., threshold_keep='below') for a 1-D signal."""
    signal = np.asarray(event_channel, dtype=float)
    threshold = np.nanmean([np.nanmax(signal), np.nanmin(signal)])
    above = signal > threshold
    # Events are where the signal is BELOW the threshold.
    binary = (~above).astype(int)

    padded = np.concatenate(([0], binary, [0]))
    diff = np.diff(padded)
    onsets = np.flatnonzero(diff == 1)
    offsets = np.flatnonzero(diff == -1)
    durations = offsets - onsets

    keep = durations >= duration_min
    onsets = onsets[keep]
    durations = durations[keep]
    return onsets.astype(int), durations.astype(int)


def _butter_filter(
    signal: np.ndarray,
    sampling_rate: int,
    lowcut: float | None = None,
    highcut: float | None = None,
    order: int = 2,
) -> np.ndarray:
    nyquist = sampling_rate / 2.0
    if lowcut is not None and highcut is not None:
        sos = butter(order, [lowcut / nyquist, highcut / nyquist], btype="bandpass", output="sos")
    elif lowcut is not None:
        sos = butter(order, lowcut / nyquist, btype="highpass", output="sos")
    elif highcut is not None:
        sos = butter(order, highcut / nyquist, btype="lowpass", output="sos")
    else:
        return np.asarray(signal, dtype=float)
    return sosfiltfilt(sos, np.asarray(signal, dtype=float))


def _rate_from_peaks(peaks, n_samples: int, sampling_rate: int) -> np.ndarray:
    """Replicates nk.signal_rate: period between consecutive peaks -> 60 / period."""
    peaks = np.asarray(peaks, dtype=float)
    period = np.ediff1d(peaks, to_begin=0.0) / sampling_rate
    period[0] = np.mean(period[1:])

    x_new = np.arange(n_samples, dtype=float)
    interpolator = PchipInterpolator(peaks, period, extrapolate=True)
    interpolated = interpolator(x_new)
    # Constant extrapolation outside the first/last peak (as in NeuroKit).
    interpolated[x_new < peaks[0]] = interpolated[int(peaks[0])]
    interpolated[x_new > peaks[-1]] = interpolated[int(peaks[-1])]
    return 60.0 / interpolated


def _fallback_ecg_clean(ecg: np.ndarray) -> np.ndarray:
    """NeuroKit 'neurokit' ECG cleaning: 0.5 Hz high-pass + powerline smoothing."""
    cleaned = _butter_filter(ecg, SAMPLING_RATE, lowcut=0.5, order=5)
    # Powerline removal in NeuroKit: moving average over one 50 Hz period.
    kernel = np.ones(int(SAMPLING_RATE / 50))
    cleaned = filtfilt(kernel, [len(kernel)], cleaned, method="pad")
    return cleaned


def _fallback_ecg_peaks(ecg: np.ndarray) -> np.ndarray:
    cleaned = _fallback_ecg_clean(ecg)
    peaks, _ = find_peaks(
        cleaned,
        distance=int(0.4 * SAMPLING_RATE),
        prominence=0.05,
    )
    return peaks


def _rsp_extrema(signal: np.ndarray) -> np.ndarray:
    greater = signal > 0
    smaller = signal < 0
    risex = np.where(smaller[:-1] & greater[1:])[0]
    fallx = np.where(greater[:-1] & smaller[1:])[0]
    if len(risex) == 0 or len(fallx) == 0:
        return np.array([], dtype=int)

    startx = "rise" if risex[0] < fallx[0] else "fall"
    allx = np.sort(np.concatenate((risex, fallx)), kind="mergesort")

    extrema = []
    for i in range(len(allx) - 1):
        if startx == "rise":
            arg = np.argmax if (i + 1) % 2 != 0 else np.argmin
        else:
            arg = np.argmin if (i + 1) % 2 != 0 else np.argmax
        beg, end = allx[i], allx[i + 1]
        extrema.append(beg + arg(signal[beg:end]))
    return np.asarray(extrema, dtype=int)


def _fallback_rsp_peaks(rsp_clean: np.ndarray, amplitude_min: float = 0.3):
    """Replicates NeuroKit's khodadad2018 respiration peak/trough detector."""
    extrema = _rsp_extrema(rsp_clean)
    vertical_diff = np.abs(np.diff(rsp_clean[extrema]))
    median_diff = np.median(vertical_diff)
    keep = np.where(vertical_diff > (median_diff * amplitude_min))[0]
    extrema = extrema[keep]

    amplitudes = rsp_clean[extrema]
    extdiffs = np.sign(np.diff(amplitudes))
    extdiffs = extdiffs[0:-1] + extdiffs[1:]
    remove = np.where(extdiffs != 0)[0] + 1
    extrema = np.delete(extrema, remove)
    amplitudes = np.delete(amplitudes, remove)

    if amplitudes[0] > amplitudes[1]:
        extrema = np.delete(extrema, 0)
    if amplitudes[-1] < amplitudes[-2]:
        extrema = np.delete(extrema, -1)

    peaks = extrema[1::2]
    troughs = extrema[0:-1:2]
    return peaks, troughs


def _fallback_events_for_neurokit(photosensor):
    onsets, durations = _fallback_find_events(photosensor)
    return onsets, durations


def analyze_with_scipy(data: pd.DataFrame) -> pd.DataFrame:
    fs = SAMPLING_RATE
    n_samples = len(data)

    # --- Events ---------------------------------------------------------
    onsets, durations = _fallback_find_events(data["Photosensor"])
    conditions = _event_conditions_for(len(onsets))

    # --- ECG ------------------------------------------------------------
    ecg = data["ECG"].to_numpy(dtype=float)
    ecg_peaks = _fallback_ecg_peaks(ecg)
    ecg_rate = _rate_from_peaks(ecg_peaks, n_samples, fs)

    # --- RSP ------------------------------------------------------------
    rsp = data["RSP"].to_numpy(dtype=float)
    rsp_clean = _butter_filter(rsp, fs, lowcut=0.05, highcut=3.0, order=2)
    rsp_peaks, rsp_troughs = _fallback_rsp_peaks(rsp_clean)
    rsp_rate = _rate_from_peaks(rsp_troughs, n_samples, fs)

    # --- EDA ------------------------------------------------------------
    eda = data["EDA"].to_numpy(dtype=float)
    eda_clean = _butter_filter(eda, fs, highcut=3.0, order=4)
    eda_phasic = _butter_filter(eda_clean, fs, lowcut=0.05, order=2)

    # --- Epoch features -------------------------------------------------
    start_offset = int(round(EPOCH_START * fs))  # -100
    end_offset = int(round(EPOCH_END * fs))      # +600 (exclusive)

    rows = []
    for onset, condition in zip(onsets, conditions):
        lo = max(0, onset + start_offset)
        hi = min(n_samples, onset + end_offset)
        if hi <= onset + 1:
            continue

        # Baseline = value at event onset (closest sample to t=0), matching
        # nk._eventrelated_rate. Post-event samples are strictly after onset.
        ecg_baseline = ecg_rate[onset]
        ecg_mean = float(np.mean(ecg_rate[onset + 1:hi]) - ecg_baseline)

        rsp_baseline = rsp_rate[onset]
        rsp_mean = float(np.mean(rsp_rate[onset + 1:hi]) - rsp_baseline)

        # EDA peak amplitude: maximum phasic value across the whole epoch
        # (baseline window included), matching nk._eda_eventrelated_eda.
        eda_peak = float(np.max(eda_phasic[lo:hi]))

        rows.append(
            {
                "Condition": condition,
                "ECG_Rate_Mean": ecg_mean,
                "RSP_Rate_Mean": rsp_mean,
                "EDA_Peak_Amplitude": eda_peak,
            }
        )

    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    data_path = locate_dataset()
    data = pd.read_csv(data_path)

    nk = _import_neurokit()
    if nk is not None:
        result = analyze_with_neurokit(data, nk)
        backend = f"NeuroKit2 {getattr(nk, '__version__', '')}".strip()
    else:
        result = analyze_with_scipy(data)
        backend = "NumPy/SciPy fallback"

    result = result.loc[:, OUTPUT_COLUMNS]

    out = output_path()
    result.to_csv(out, index=False)

    print(f"Dataset : {data_path}")
    print(f"Backend : {backend}")
    print(f"Saved   : {out}")
    print(result.to_string(index=False))


if __name__ == "__main__":
    main()
