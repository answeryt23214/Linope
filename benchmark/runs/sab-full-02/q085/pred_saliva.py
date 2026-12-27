"""Feature extraction for the salivary cortisol dataset.

Loads ``benchmark/datasets/saliva_data/data.pkl`` (a MultiIndex DataFrame with
levels ``condition``/``subject``/``sample`` and column ``cortisol``) and, for
every subject, computes a set of summary / distribution features over the
repeated cortisol measurements.  The result is a dict-of-dicts mapping

    {subject: {"condition": ..., <feature>: value, ...}}

and is written to ``pred_results/saliva_pred.json``.
"""

from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

DATA_PATH = os.path.join("benchmark", "datasets", "saliva_data", "data.pkl")
OUT_PATH = os.path.join("pred_results", "saliva_pred.json")
VALUE_COLUMN = "cortisol"


def load_data(path: str = DATA_PATH) -> pd.DataFrame:
    """Load the pickled saliva DataFrame."""
    with open(path, "rb") as fh:
        df = pd.read_pickle(fh)
    if not isinstance(df, pd.DataFrame):
        raise TypeError(f"Expected a DataFrame, got {type(df)!r}")
    return df


def subject_features(values: np.ndarray, samples: np.ndarray) -> dict:
    """Compute sample-statistics / distribution features for one subject."""
    x = np.asarray(values, dtype=float)
    s = np.asarray(samples, dtype=float)
    n = x.size

    # Sort by sample order so that location features refer to measurement time.
    order = np.argsort(s) if s.size == n else np.arange(n)
    x = x[order]
    s = s[order] if s.size == n else np.arange(n, dtype=float)

    series = pd.Series(x)

    idx_min = int(np.argmin(x))
    idx_max = int(np.argmax(x))
    span = float(s[-1] - s[0]) if n > 1 and s[-1] != s[0] else float(n - 1)
    span = span if span > 0 else 1.0

    # Linear trend of cortisol over sample time (least squares slope/intercept).
    if n > 1:
        slope, intercept = np.polyfit(s, x, 1)
        # Trapezoidal area under the curve over sample time.
        auc = float(np.trapz(x, s)) if hasattr(np, "trapz") else float(np.trapezoid(x, s))
    else:  # pragma: no cover - every subject has several samples
        slope, intercept, auc = 0.0, float(x[0]), 0.0

    std = float(series.std(ddof=1)) if n > 1 else 0.0
    mean = float(x.mean())

    feats = {
        # --- basic sample statistics -------------------------------------------------
        "n_samples": int(n),
        "mean": mean,
        "median": float(np.median(x)),
        "std": std,
        "var": float(series.var(ddof=1)) if n > 1 else 0.0,
        "min": float(x.min()),
        "max": float(x.max()),
        "range": float(x.max() - x.min()),
        "sum": float(x.sum()),
        "q25": float(np.percentile(x, 25)),
        "q75": float(np.percentile(x, 75)),
        "iqr": float(np.percentile(x, 75) - np.percentile(x, 25)),
        "cv": float(std / mean) if mean != 0 else 0.0,
        # --- distribution shape ------------------------------------------------------
        "skewness": float(series.skew()) if n > 2 else 0.0,
        "kurtosis": float(series.kurt()) if n > 3 else 0.0,
        "mad": float(np.mean(np.abs(x - mean))),
        # --- locations of extremes / shape along the sample axis ---------------------
        "argmin_sample": float(s[idx_min]),
        "argmax_sample": float(s[idx_max]),
        "min_value": float(x[idx_min]),
        "max_value": float(x[idx_max]),
        "argmin_position": float((s[idx_min] - s[0]) / span),
        "argmax_position": float((s[idx_max] - s[0]) / span),
        # --- temporal profile --------------------------------------------------------
        "first_value": float(x[0]),
        "last_value": float(x[-1]),
        "delta_first_last": float(x[-1] - x[0]),
        "slope": float(slope),
        "intercept": float(intercept),
        "auc": float(auc),
    }
    return {k: (v if isinstance(v, (int, str)) else float(v)) for k, v in feats.items()}


def compute_features(df: pd.DataFrame) -> dict:
    """Build the {subject: {condition, **features}} dictionary."""
    if VALUE_COLUMN not in df.columns:
        raise KeyError(f"Column {VALUE_COLUMN!r} not found in data")

    index_names = list(df.index.names)
    col = df[VALUE_COLUMN]
    result: dict = {}

    grouped = col.groupby(level=["condition", "subject"], sort=True)
    for (condition, subject), chunk in grouped:
        samples = chunk.index.get_level_values("sample").to_numpy()
        feats = subject_features(chunk.to_numpy(), samples)
        entry = {"condition": str(condition)}
        entry.update(feats)
        result[str(subject)] = entry

    if not result:  # pragma: no cover
        raise ValueError(f"No subject groups found (index levels: {index_names})")
    return result


def main() -> None:
    df = load_data()
    features = compute_features(df)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        json.dump(features, fh, indent=2, sort_keys=True)

    print(f"Wrote features for {len(features)} subjects to {OUT_PATH}")
    n_feats = len(next(iter(features.values())))
    print(f"Features per subject: {n_feats}")


if __name__ == "__main__":
    main()
