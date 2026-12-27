"""Event-related biosignal analysis for ``bio_eventrelated_100hz.csv``.

This standalone script reproduces the event-related workflow for the single
participant in the dataset:

1. Localize the four stimulus events from the Photosensor trigger channel.
2. Process ECG, respiration (RSP), and electrodermal activity (EDA) channels.
3. Extract baseline-corrected mean heart rate, baseline-corrected mean
   respiratory rate, and maximum phasic EDA peak amplitude in each epoch
   (-1 s to +6 s around event onset).
4. Save ``Condition, ECG_Rate_Mean, RSP_Rate_Mean, EDA_Peak_Amplitude`` to
   ``pred_results/bio_eventrelated_100hz_analysis_pred.csv``.

Only numpy, pandas, and scipy are required.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import scipy.signal
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import uniform_filter1d


SAMPLING_RATE = 100
EPOCH_START = -1.0
EPOCH_END = 6.0
CONDITION_LIST = ["Negative", "Neutral", "Neutral", "Negative"]


# ---------------------------------------------------------------------------
# Event localization
# ---------------------------------------------------------------------------
def find_events(photosensor, conditions):
    """Find below-threshold trigger intervals and attach condition labels."""
    signal = np.asarray(photosensor, dtype=float)
    threshold = np.mean([np.nanmax(signal), np.nanmin(signal)])
    binary = (signal > threshold).astype(int)
    binary = np.abs(binary - 1)  # keep values below the threshold as events

    onsets = []
    durations = []
    index = 0
    for value, group in _groupby(binary):
        duration = len(group)
        if value == 1:
            onsets.append(index)
            durations.append(duration)
        index += duration

    onsets = np.asarray(onsets, dtype=int)
    durations = np.asarray(durations, dtype=int)

    if len(onsets) != len(conditions):
        raise ValueError(
            f"Expected {len(conditions)} events, but found {len(onsets)}."
        )
    return onsets, durations


def _groupby(values):
    """Simple run-length grouping equivalent to itertools.groupby."""
    start = 0
    for i in range(1, len(values) + 1):
        if i == len(values) or values[i] != values[start]:
            yield values[start], values[start:i]
            start = i


# ---------------------------------------------------------------------------
# Signal processing helpers
# ---------------------------------------------------------------------------
def butter_filter(signal, sampling_rate, lowcut=None, highcut=None, order=2):
    """Zero-phase Butterworth low/high/band-pass filtering (SOS form)."""
    if lowcut is not None and highcut is not None:
        btype = "bandpass"
        freq = [lowcut, highcut]
    elif lowcut is not None:
        btype = "highpass"
        freq = lowcut
    else:
        btype = "lowpass"
        freq = highcut
    sos = scipy.signal.butter(
        order, freq, btype=btype, output="sos", fs=sampling_rate
    )
    return scipy.signal.sosfiltfilt(sos, signal)


def clean_ecg(ecg, sampling_rate):
    """0.5 Hz high-pass Butterworth followed by a 50 Hz powerline smoother."""
    clean = butter_filter(ecg, sampling_rate, lowcut=0.5, order=5)
    # Moving average over one 50 Hz period (2 samples at 100 Hz), zero-phase.
    b = np.ones(int(sampling_rate / 50))
    a = np.array([len(b)], dtype=float)
    clean = scipy.signal.filtfilt(b, a, clean, method="pad")
    return clean


def find_rpeaks(ecg_clean, sampling_rate):
    """Gradient-based QRS/R-peak detector (NeuroKit-style)."""
    grad = np.gradient(ecg_clean)
    absgrad = np.abs(grad)
    smooth_kernel = int(np.rint(0.1 * sampling_rate))
    avg_kernel = int(np.rint(0.75 * sampling_rate))
    smoothgrad = uniform_filter1d(absgrad, smooth_kernel, mode="nearest")
    avggrad = uniform_filter1d(smoothgrad, avg_kernel, mode="nearest")
    gradthreshold = 1.5 * avggrad
    mindelay = int(np.rint(0.3 * sampling_rate))

    qrs = smoothgrad > gradthreshold
    beg_qrs = np.where(np.logical_and(np.logical_not(qrs[:-1]), qrs[1:]))[0]
    end_qrs = np.where(np.logical_and(qrs[:-1], np.logical_not(qrs[1:])))[0]
    if len(beg_qrs) == 0:
        return np.array([], dtype=int)

    end_qrs = end_qrs[end_qrs > beg_qrs[0]]
    num_qrs = min(len(beg_qrs), len(end_qrs))
    min_len = np.mean(end_qrs[:num_qrs] - beg_qrs[:num_qrs]) * 0.4

    peaks = [0]
    for i in range(num_qrs):
        beg = beg_qrs[i]
        end = end_qrs[i]
        if end - beg < min_len:
            continue
        data = ecg_clean[beg:end]
        locmax, props = scipy.signal.find_peaks(data, prominence=(None, None))
        if locmax.size > 0:
            peak = beg + locmax[np.argmax(props["prominences"])]
            if peak - peaks[-1] > mindelay:
                peaks.append(peak)
    peaks.pop(0)
    return np.asarray(peaks, dtype=int)


def interpolate_period(peaks, sampling_rate, desired_length):
    """Interpolate peak-to-peak period over the full signal (monotone cubic)."""
    peaks = np.asarray(peaks, dtype=int)
    period = np.ediff1d(peaks, to_begin=0) / sampling_rate
    period[0] = np.mean(period[1:])
    interp = PchipInterpolator(peaks, period, extrapolate=True)
    x_new = np.arange(desired_length)
    period_full = interp(x_new)
    # Constant extrapolation outside the first/last peak.
    period_full[x_new < peaks[0]] = period[0]
    period_full[x_new > peaks[-1]] = period[-1]
    return period_full


def compute_rate(peaks, sampling_rate, desired_length):
    return 60.0 / interpolate_period(peaks, sampling_rate, desired_length)


def clean_rsp(rsp, sampling_rate):
    """0.05-3 Hz second-order Butterworth band-pass."""
    return butter_filter(
        rsp, sampling_rate, lowcut=0.05, highcut=3.0, order=2
    )


def rsp_extrema(rsp_clean):
    """Find respiratory peaks and troughs (Khodadad et al., 2018)."""
    rsp_clean = np.asarray(rsp_clean, dtype=float)
    greater = rsp_clean > 0
    smaller = rsp_clean < 0
    risex = np.where(np.bitwise_and(smaller[:-1], greater[1:]))[0]
    fallx = np.where(np.bitwise_and(greater[:-1], smaller[1:]))[0]

    startx = "rise" if risex[0] < fallx[0] else "fall"
    allx = np.concatenate((risex, fallx))
    allx.sort(kind="mergesort")

    extrema = []
    for i in range(len(allx) - 1):
        if startx == "rise":
            argextreme = np.argmax if (i + 1) % 2 != 0 else np.argmin
        else:
            argextreme = np.argmin if (i + 1) % 2 != 0 else np.argmax
        beg = allx[i]
        end = allx[i + 1]
        extreme = argextreme(rsp_clean[beg:end])
        extrema.append(beg + extreme)
    extrema = np.asarray(extrema, dtype=int)

    # Remove extrema that are too small relative to their neighbor.
    vertical_diff = np.abs(np.diff(rsp_clean[extrema]))
    median_diff = np.median(vertical_diff)
    min_diff = np.where(vertical_diff > median_diff * 0.3)[0]
    extrema = extrema[min_diff]

    # Enforce alternating peaks and troughs.
    amplitudes = rsp_clean[extrema]
    extdiffs = np.sign(np.diff(amplitudes))
    extdiffs = np.add(extdiffs[:-1], extdiffs[1:])
    removeext = np.where(extdiffs != 0)[0] + 1
    extrema = np.delete(extrema, removeext)
    amplitudes = np.delete(amplitudes, removeext)

    # Start with a trough and end with a peak.
    if amplitudes[0] > amplitudes[1]:
        extrema = np.delete(extrema, 0)
    if amplitudes[-1] < amplitudes[-2]:
        extrema = np.delete(extrema, -1)
    peaks = extrema[1::2]
    troughs = extrema[0:-1:2]
    return peaks, troughs


def clean_eda(eda, sampling_rate):
    """Low-pass EDA at 3 Hz (4th-order Butterworth)."""
    return butter_filter(eda, sampling_rate, highcut=3.0, order=4)


def eda_phasic(eda_clean, sampling_rate):
    """High-pass filter at 0.05 Hz to isolate the phasic component."""
    return butter_filter(eda_clean, sampling_rate, lowcut=0.05, order=2)


# ---------------------------------------------------------------------------
# Event-related feature extraction
# ---------------------------------------------------------------------------
def epoch_slice(values, onset, sampling_rate, start, end):
    """Slice values using the same sample bounds as the epoch workflow."""
    start_idx = int(onset + start * sampling_rate)
    end_idx = int(onset + end * sampling_rate)
    return np.asarray(values[start_idx:end_idx], dtype=float)


def baseline_corrected_mean(values, onset, sampling_rate, start, end):
    """Mean after event onset minus the value closest to time zero."""
    epoch = epoch_slice(values, onset, sampling_rate, start, end)
    epoch_time = np.linspace(start, end, num=len(epoch), endpoint=True)
    zero_index = int(np.argmin(np.abs(epoch_time)))
    baseline = epoch[zero_index]
    post_event = epoch[zero_index + 1 :]
    return float(np.mean(post_event) - baseline)


def analyze_participant(data):
    fs = SAMPLING_RATE
    n_samples = len(data)

    onsets, durations = find_events(data["Photosensor"], CONDITION_LIST)

    # ECG: clean, detect R peaks, compute continuous heart rate.
    ecg_clean = clean_ecg(data["ECG"].to_numpy(dtype=float), fs)
    rpeaks = find_rpeaks(ecg_clean, fs)
    ecg_rate = compute_rate(rpeaks, fs, n_samples)

    # RSP: clean, find troughs, compute continuous respiratory rate from troughs.
    rsp_clean = clean_rsp(data["RSP"].to_numpy(dtype=float), fs)
    _, rsp_troughs = rsp_extrema(rsp_clean)
    rsp_rate = compute_rate(rsp_troughs, fs, n_samples)

    # EDA: clean, extract phasic component.
    eda_clean = clean_eda(data["EDA"].to_numpy(dtype=float), fs)
    eda_ph = eda_phasic(eda_clean, fs)

    rows = []
    for i, (onset, condition) in enumerate(zip(onsets, CONDITION_LIST)):
        ecg_mean = baseline_corrected_mean(
            ecg_rate, onset, fs, EPOCH_START, EPOCH_END
        )
        rsp_mean = baseline_corrected_mean(
            rsp_rate, onset, fs, EPOCH_START, EPOCH_END
        )
        eda_epoch = epoch_slice(eda_ph, onset, fs, EPOCH_START, EPOCH_END)
        eda_peak_amplitude = float(np.max(eda_epoch))

        rows.append(
            {
                "Condition": condition,
                "ECG_Rate_Mean": ecg_mean,
                "RSP_Rate_Mean": rsp_mean,
                "EDA_Peak_Amplitude": eda_peak_amplitude,
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "Condition",
            "ECG_Rate_Mean",
            "RSP_Rate_Mean",
            "EDA_Peak_Amplitude",
        ],
    )


def main():
    root = Path(__file__).resolve().parent
    data_path = root / "benchmark" / "datasets" / "biosignals" / "bio_eventrelated_100hz.csv"
    if not data_path.exists():
        data_path = Path("benchmark/datasets/biosignals/bio_eventrelated_100hz.csv")

    data = pd.read_csv(data_path)
    results = analyze_participant(data)

    output_path = root / "pred_results" / "bio_eventrelated_100hz_analysis_pred.csv"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(output_path, index=False)

    print(results.to_string(index=False))
    print(f"\nSaved results to: {output_path}")


if __name__ == "__main__":
    main()
