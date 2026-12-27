"""Standalone HRV analysis of a resting ECG recording.

Pipeline
--------
1. Load ``bio_resting_5min_100hz.csv`` (100 Hz, column ``ECG``).
2. Clean the ECG (NeuroKit2 bandpass + powerline filter) and detect R peaks.
3. Convert R-peak locations into NN (RR) intervals -> the series used for HRV.
4. Extract HRV features in three domains:
   - time domain  : MeanNN, SDNN, RMSSD, pNN50, CVNN, TINN, HTI, ...
   - frequency domain: ULF/VLF/LF/HF power, LF/HF ratio, normalized units, ...
   - non-linear domain: Poincare (SD1/SD2, S, CSI, CVI), DFA alpha1/alpha2,
                        entropy (ApEn, SampEn, FuzzyEn, ShanEn), CD, HFD, KFD,
                        LZC, symbolic dynamics.
5. Save the extracted features to ``pred_results/hrv_analysis_pred.csv``.

Usage
-----
    python pred_HRV_analyze.py
    python pred_HRV_analyze.py --input benchmark/datasets/biosignals/bio_resting_5min_100hz.csv \
                              --output pred_results/hrv_analysis_pred.csv
"""

from __future__ import annotations

import argparse
import os

import numpy as np
import pandas as pd

SAMPLING_RATE = 100  # Hz, fixed by the dataset

DEFAULT_INPUT = os.path.join(
    "benchmark", "datasets", "biosignals", "bio_resting_5min_100hz.csv"
)
DEFAULT_OUTPUT = os.path.join("pred_results", "hrv_analysis_pred.csv")

# Column prefixes returned by neurokit2.hrv mapped onto the three HRV domains.
DOMAINS = {
    "time": [
        "HRV_MeanNN", "HRV_SDNN", "HRV_SDANN1", "HRV_SDNNI1", "HRV_SDANN2",
        "HRV_SDNNI2", "HRV_SDANN5", "HRV_SDNNI5", "HRV_RMSSD", "HRV_SDSD",
        "HRV_CVNN", "HRV_CVSD", "HRV_MedianNN", "HRV_MadNN", "HRV_MCVNN",
        "HRV_IQRNN", "HRV_SDRMSSD", "HRV_Prc20NN", "HRV_Prc80NN", "HRV_pNN50",
        "HRV_pNN20", "HRV_MinNN", "HRV_MaxNN", "HRV_HTI", "HRV_TINN",
    ],
    "frequency": [
        "HRV_ULF", "HRV_VLF", "HRV_LF", "HRV_HF", "HRV_VHF", "HRV_TP",
        "HRV_LFHF", "HRV_LFn", "HRV_HFn", "HRV_LnHF",
    ],
    "nonlinear": [
        "HRV_SD1", "HRV_SD2", "HRV_SD1SD2", "HRV_S", "HRV_CSI", "HRV_CVI",
        "HRV_CSI_Modified", "HRV_PIP", "HRV_IALS", "HRV_PSS", "HRV_PAS",
        "HRV_GI", "HRV_SI", "HRV_AI", "HRV_PI",
        "HRV_C1d", "HRV_C1a", "HRV_SD1d", "HRV_SD1a", "HRV_C2d", "HRV_C2a",
        "HRV_SD2d", "HRV_SD2a", "HRV_Cd", "HRV_Ca", "HRV_SDNNd", "HRV_SDNNa",
        "HRV_DFA_alpha1",
        "HRV_MFDFA_alpha1_Width", "HRV_MFDFA_alpha1_Peak",
        "HRV_MFDFA_alpha1_Mean", "HRV_MFDFA_alpha1_Max",
        "HRV_MFDFA_alpha1_Delta", "HRV_MFDFA_alpha1_Asymmetry",
        "HRV_MFDFA_alpha1_Fluctuation", "HRV_MFDFA_alpha1_Increment",
        "HRV_DFA_alpha2", "HRV_MFDFA_alpha2_Width", "HRV_MFDFA_alpha2_Peak",
        "HRV_MFDFA_alpha2_Mean", "HRV_MFDFA_alpha2_Max",
        "HRV_MFDFA_alpha2_Delta", "HRV_MFDFA_alpha2_Asymmetry",
        "HRV_MFDFA_alpha2_Fluctuation", "HRV_MFDFA_alpha2_Increment",
        "HRV_ApEn", "HRV_SampEn", "HRV_ShanEn", "HRV_FuzzyEn", "HRV_MSEn",
        "HRV_CMSEn", "HRV_RCMSEn", "HRV_CD", "HRV_HFD", "HRV_KFD", "HRV_LZC",
        "HRV_Symbolic_EqualProb4_0V", "HRV_Symbolic_EqualProb4_1V",
        "HRV_Symbolic_EqualProb4_2LV", "HRV_Symbolic_EqualProb4_2UV",
    ],
}


def load_ecg(path: str) -> np.ndarray:
    """Read the ECG channel from the dataset CSV."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Input dataset not found: {path}")
    data = pd.read_csv(path)
    if "ECG" not in data.columns:
        raise ValueError(
            f"No 'ECG' column in {path}; available columns: {list(data.columns)}"
        )
    ecg = pd.to_numeric(data["ECG"], errors="coerce")
    ecg = ecg.interpolate(limit_direction="both").to_numpy(dtype=float)
    if ecg.size < SAMPLING_RATE * 5:
        raise ValueError("ECG recording too short for HRV analysis.")
    return ecg


def detect_r_peaks(ecg: np.ndarray, sampling_rate: int = SAMPLING_RATE):
    """Clean the ECG and locate R peaks (Pan-Tompkins-like NeuroKit detector)."""
    import neurokit2 as nk

    cleaned = nk.ecg_clean(ecg, sampling_rate=sampling_rate, method="neurokit")
    signals, info = nk.ecg_peaks(
        cleaned, sampling_rate=sampling_rate, method="neurokit", correct_artifacts=True
    )
    peaks = np.asarray(info["ECG_R_Peaks"], dtype=int)
    if peaks.size < 10:
        raise RuntimeError("R-peak detection failed (too few peaks found).")
    return cleaned, peaks, signals


def nn_intervals(peaks: np.ndarray, sampling_rate: int = SAMPLING_RATE) -> np.ndarray:
    """Convert R-peak sample indices to NN (RR) intervals in milliseconds."""
    return np.diff(peaks) * 1000.0 / float(sampling_rate)


def extract_hrv_features(signals, sampling_rate: int = SAMPLING_RATE) -> pd.DataFrame:
    """Compute HRV indices in the time-, frequency- and non-linear domain."""
    import neurokit2 as nk

    hrv = nk.hrv(signals, sampling_rate=sampling_rate, show=False)
    hrv = hrv.infer_objects(copy=False)

    # Sanity check: every documented index must be reported.
    missing = [
        name for names in DOMAINS.values() for name in names if name not in hrv.columns
    ]
    for name in missing:  # keep the output schema stable across versions
        hrv[name] = np.nan
    return hrv, missing


def main() -> int:
    parser = argparse.ArgumentParser(description="HRV analysis (time / frequency / non-linear).")
    parser.add_argument("--input", default=DEFAULT_INPUT, help="Path to the ECG CSV file.")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Path of the result CSV.")
    args = parser.parse_args()

    ecg = load_ecg(args.input)
    duration_s = ecg.size / SAMPLING_RATE

    cleaned, peaks, signals = detect_r_peaks(ecg)
    nn = nn_intervals(peaks)
    print(f"[ECG] samples={ecg.size}  duration={duration_s:.1f} s  fs={SAMPLING_RATE} Hz")
    print(
        f"[PEAKS] n={peaks.size}  mean NN={nn.mean():.2f} ms  "
        f"HR={60000.0 / np.median(nn):.2f} bpm  "
        f"NN range=[{nn.min():.0f}, {nn.max():.0f}] ms"
    )

    hrv, missing = extract_hrv_features(signals)
    hrv = hrv[hrv.columns[:]]  # keep nk ordering

    # Order the columns by domain so the CSV reads time -> frequency -> non-linear.
    ordered = [c for domain in ("time", "frequency", "nonlinear") for c in DOMAINS[domain]]
    ordered += [c for c in hrv.columns if c not in ordered]
    hrv = hrv[ordered]

    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    hrv.to_csv(args.output, index=False)

    for domain, names in DOMAINS.items():
        print(f"[HRV:{domain}] {len(names)} indices")
    if missing:
        print(f"[WARN] indices not returned by neurokit2 (filled with NaN): {missing}")
    nan_cols = [c for c in hrv.columns if hrv[c].isna().all()]
    if nan_cols:
        print(f"[NOTE] all-NaN columns (e.g. spectral bands beyond recording length): {nan_cols}")
    print(f"[SAVED] {args.output}  shape={hrv.shape}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
