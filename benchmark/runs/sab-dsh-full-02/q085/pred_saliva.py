"""Extract per-subject distribution/statistical features from saliva data."""

import json
from pathlib import Path

import numpy as np
import pandas as pd


def skewness(values: np.ndarray) -> float:
    """Fisher-Pearson coefficient of skewness (matches scipy.stats.skew default)."""
    values = np.asarray(values, dtype=float)
    n = values.size
    if n == 0:
        return float("nan")
    mean = values.mean()
    std = values.std(ddof=0)
    if std == 0 or not np.isfinite(std):
        return 0.0
    return float(np.mean(((values - mean) / std) ** 3))


def compute_features(group: pd.DataFrame) -> dict:
    samples = group.index.get_level_values("sample")
    values = group["cortisol"].to_numpy(dtype=float)
    order = np.argsort(samples)
    samples = [int(samples[i]) for i in order]
    values = values[order]
    n = len(values)

    max_idx = int(np.argmax(values))
    min_idx = int(np.argmin(values))

    mean = float(np.mean(values))
    std_pop = float(np.std(values, ddof=0))
    q1, median, q3 = np.percentile(values, [25, 50, 75])

    return {
        "n_samples": int(n),
        "mean": mean,
        "median": float(median),
        "std": float(np.std(values, ddof=1)) if n > 1 else 0.0,
        "variance": float(np.var(values, ddof=1)) if n > 1 else 0.0,
        "min": float(values[min_idx]),
        "max": float(values[max_idx]),
        "range": float(values[max_idx] - values[min_idx]),
        "min_location": samples[min_idx],
        "max_location": samples[max_idx],
        "min_index": min_idx,
        "max_index": max_idx,
        "skewness": skewness(values),
        "q1": float(q1),
        "q3": float(q3),
        "iqr": float(q3 - q1),
        "coefficient_of_variation": (
            float(std_pop / mean) if mean != 0 and np.isfinite(mean) else None
        ),
        "sum": float(np.sum(values)),
    }


def main() -> None:
    root = Path(__file__).resolve().parent
    data_path = root / "benchmark" / "datasets" / "saliva_data" / "data.pkl"
    output_path = root / "pred_results" / "saliva_pred.json"

    df = pd.read_pickle(data_path)

    results = {}
    for (condition, subject), group in df.groupby(level=["condition", "subject"], sort=True):
        features = compute_features(group)
        features["condition"] = str(condition)
        results[str(subject)] = features

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, sort_keys=True)

    print(f"Saved features for {len(results)} subjects to {output_path}")


if __name__ == "__main__":
    main()
