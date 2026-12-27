"""Standalone RRV (Respiratory Rate Variability) analysis for bio_eventrelated_100hz.csv.

Pipeline:
1. Load RSP signal (100 Hz).
2. Clean the RSP signal (NeuroKit2 rsp_clean).
3. Extract inhalation peaks/troughs (rsp_peaks + rsp_fixpeaks).
4. Compute the continuous respiratory rate signal (rsp_rate).
5. Compute RRV indices (time domain, frequency domain, nonlinear) via rsp_rrv.
6. Save the results to pred_results/rrv_analysis_pred.csv.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import neurokit2 as nk

SAMPLING_RATE = 100


def find_dataset() -> Path:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "benchmark" / "datasets" / "biosignals" / "bio_eventrelated_100hz.csv",
        here / "biosignals" / "bio_eventrelated_100hz.csv",
        here / "bio_eventrelated_100hz.csv",
        Path("benchmark/datasets/biosignals/bio_eventrelated_100hz.csv"),
    ]
    for c in candidates:
        if c.exists():
            return c
    raise FileNotFoundError("Could not locate bio_eventrelated_100hz.csv")


def main():
    dataset_path = find_dataset()
    data = pd.read_csv(dataset_path)
    if "RSP" not in data.columns:
        raise ValueError(f"'RSP' column not found. Columns: {list(data.columns)}")

    rsp_raw = data["RSP"].values.astype(float)

    # 1. Clean RSP signal
    rsp_clean = nk.rsp_clean(rsp_raw, sampling_rate=SAMPLING_RATE, method="khodadad2018")

    # 2. Extract peaks (exhalation) and troughs (inhalation onsets)
    signals, info = nk.rsp_peaks(rsp_clean, sampling_rate=SAMPLING_RATE)
    info = nk.rsp_fixpeaks(info["RSP_Peaks"], info["RSP_Troughs"])

    # 3. Respiratory rate signal (breaths per minute)
    rsp_rate = nk.rsp_rate(
        rsp_clean,
        troughs=info,
        sampling_rate=SAMPLING_RATE,
        method="trough",
    )

    # 4. RRV analysis: time domain, frequency domain, nonlinear features
    rrv = nk.rsp_rrv(
        rsp_rate,
        troughs=info,
        sampling_rate=SAMPLING_RATE,
        silent=True,
    )

    # Save results
    out_dir = Path(__file__).resolve().parent / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "rrv_analysis_pred.csv"
    rrv.to_csv(out_path, index=False)

    print(f"Dataset: {dataset_path}")
    print(f"Inhalation peaks: {len(info['RSP_Peaks'])}, troughs: {len(info['RSP_Troughs'])}")
    print(f"Mean respiratory rate: {np.nanmean(rsp_rate):.2f} breaths/min")
    print(f"RRV indices computed: {rrv.shape[1]}")
    print(rrv.T.to_string())
    print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
