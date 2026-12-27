#!/usr/bin/env python3
"""CFT parameter extraction from the MIST heart-rate recording.

Loads the heart-rate data of the sheet ``MIST3`` in
``benchmark/datasets/mist_hr/hr_sample_mist.xlsx`` and computes three CFT
parameters, which are written to ``pred_results/cft_pred_results.json``:

``baseline_hr``
    Resting/baseline heart rate of the segment: the median heart rate over the
    pre-onset (baseline) period.  The median is used instead of the mean so the
    estimate is not inflated by the short elevated transient that this recording
    shows in its first ~25 s.
``onset_hr``
    Heart rate at the detected onset of the sustained cardio-acceleration.
    Read from a ~6 s centred moving average, so a single noisy sample cannot
    define the onset value.
``onset_hr_percent``
    Onset heart rate expressed as a percentage of the baseline heart rate,
    i.e. ``onset_hr / baseline_hr * 100``.

Onset detection method
----------------------
1. Sort the samples by time and keep the valid, positive heart-rate readings.
2. Smooth the series with a centred moving average (``SMOOTH_WINDOW`` samples,
   about 6 s at the ~0.63 s sampling interval of this recording) to suppress
   beat-to-beat noise.
3. Describe the resting level by the median of the smoothed series and its
   robust spread ``sigma = 1.4826 * MAD`` (median absolute deviation).
4. The onset is the first sample, searched after the first smoothing window,
   from which the smoothed heart rate stays above ``median + ONSET_K * sigma``
   for at least ``HOLD_SAMPLES`` consecutive samples (~3 s).  Requiring a
   sustained excursion rejects single-sample spikes.

Usage
-----
    python pred_cft.py
    python pred_cft.py --dataset path/to/hr_sample_mist.xlsx --output out.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

# --- configuration ---------------------------------------------------------
SHEET_NAME = "MIST3"
TIME_COL = "time"
HR_COL = "Heart_Rate"

SMOOTH_WINDOW = 10  # samples, ~6 s centred moving average
ONSET_K = 2.5       # onset threshold in units of robust sigma (MAD-based)
HOLD_SAMPLES = 5    # consecutive samples that must exceed the threshold (~3 s)

DEFAULT_DATASET = Path("benchmark/datasets/mist_hr/hr_sample_mist.xlsx")
DEFAULT_OUTPUT = Path("pred_results/cft_pred_results.json")

# Resolve default relative paths against the directory holding this script, so
# the program behaves the same no matter which directory it is launched from.
BASE_DIR = Path(__file__).resolve().parent


def resolve(path: Path, default: bool) -> Path:
    """Anchor relative default paths to the script directory."""
    if default and not path.is_absolute():
        return BASE_DIR / path
    return path


def load_segment(dataset: Path, sheet: str) -> pd.DataFrame:
    """Read one sheet and return a clean, time-sorted (time, heart rate) frame."""
    if not dataset.is_file():
        raise FileNotFoundError(f"dataset not found: {dataset}")

    df = pd.read_excel(dataset, sheet_name=sheet)

    # Match the column names case-insensitively and tolerate a renamed HR column.
    lookup = {str(c).strip().lower(): c for c in df.columns}
    time_col = lookup.get(TIME_COL.lower())
    hr_col = lookup.get(HR_COL.lower())
    if hr_col is None:
        raise KeyError(f"no heart-rate column in sheet {sheet!r}; found {list(df.columns)}")

    out = pd.DataFrame()
    if time_col is not None:
        out["time"] = pd.to_datetime(df[time_col], errors="coerce")
    out[HR_COL] = pd.to_numeric(df[hr_col], errors="coerce")

    # Drop unusable samples, then order chronologically.
    out = out[out[HR_COL].notna() & (out[HR_COL] > 0)]
    if "time" in out.columns:
        out = (
            out[out["time"].notna()]
            .sort_values("time")
            .drop_duplicates(subset="time", keep="first")
        )
    out = out.reset_index(drop=True)

    if len(out) < SMOOTH_WINDOW + HOLD_SAMPLES:
        raise ValueError(f"sheet {sheet!r} holds too few usable samples ({len(out)})")
    return out


def compute_cft_parameters(hr: np.ndarray) -> dict:
    """Return baseline_hr, onset_hr and onset_hr_percent for one HR segment."""
    series = pd.Series(hr, dtype="float64")
    min_periods = max(1, SMOOTH_WINDOW // 3)
    smoothed = (
        series.rolling(SMOOTH_WINDOW, center=True, min_periods=min_periods)
        .mean()
        .to_numpy()
    )

    level = float(np.nanmedian(smoothed))
    sigma = float(np.nanmedian(np.abs(smoothed - level)) * 1.4826)
    if not np.isfinite(sigma) or sigma <= 0:
        sigma = float(np.nanstd(smoothed)) or 1.0
    threshold = level + ONSET_K * sigma

    # Sustained exceedance: HOLD_SAMPLES consecutive smoothed samples above
    # the threshold.  Skipping the first smoothing window avoids spurious
    # detections caused by edge effects of the centred average.
    onset_idx = None
    start = min(SMOOTH_WINDOW, len(smoothed) - HOLD_SAMPLES)
    for i in range(max(start, 0), len(smoothed) - HOLD_SAMPLES + 1):
        window = smoothed[i : i + HOLD_SAMPLES]
        if np.all(np.isfinite(window)) and np.all(window > threshold):
            onset_idx = i
            break
    if onset_idx is None:
        raise ValueError(
            "no sustained heart-rate onset found above "
            f"{threshold:.2f} bpm (resting level {level:.2f}, sigma {sigma:.2f})"
        )
    if onset_idx == 0:
        raise ValueError("onset detected at the first sample; no baseline period available")

    baseline_hr = float(np.median(hr[:onset_idx]))
    onset_hr = float(smoothed[onset_idx])
    onset_hr_percent = onset_hr / baseline_hr * 100.0

    return {
        "baseline_hr": round(baseline_hr, 2),
        "onset_hr": round(onset_hr, 2),
        "onset_hr_percent": round(onset_hr_percent, 2),
        "_diagnostics": {
            "onset_index": int(onset_idx),
            "n_samples": int(len(hr)),
            "resting_level": round(level, 2),
            "robust_sigma": round(sigma, 2),
            "threshold": round(threshold, 2),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compute CFT parameters from the MIST3 heart-rate sheet."
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--sheet", default=SHEET_NAME)
    args = parser.parse_args()

    dataset = resolve(args.dataset, args.dataset == DEFAULT_DATASET)
    output = resolve(args.output, args.output == DEFAULT_OUTPUT)

    segment = load_segment(dataset, args.sheet)
    result = compute_cft_parameters(segment[HR_COL].to_numpy())

    payload = {
        "baseline_hr": result["baseline_hr"],
        "onset_hr": result["onset_hr"],
        "onset_hr_percent": result["onset_hr_percent"],
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    diag = result["_diagnostics"]
    onset_time = segment["time"].iloc[diag["onset_index"]] if "time" in segment else None
    print(f"sheet            : {args.sheet}")
    print(f"samples          : {diag['n_samples']}")
    print(f"resting level    : {diag['resting_level']} bpm (sigma {diag['robust_sigma']})")
    print(f"onset threshold  : {diag['threshold']} bpm")
    print(f"onset at sample  : {diag['onset_index']}" + (f" ({onset_time})" if onset_time is not None else ""))
    print(f"baseline_hr      : {payload['baseline_hr']} bpm")
    print(f"onset_hr         : {payload['onset_hr']} bpm")
    print(f"onset_hr_percent : {payload['onset_hr_percent']} %")
    print(f"written          : {output}")


if __name__ == "__main__":
    main()
