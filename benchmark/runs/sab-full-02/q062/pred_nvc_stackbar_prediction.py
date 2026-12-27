#!/usr/bin/env python3
"""Stacked bar plot of NVC prediction error metrics for the reasoning models.

The script reads ``benchmark/datasets/nvc/accuracies_data_for_plot.csv``, which
contains one row per (model, NVC rule, syllogism) with the model's set of
predicted responses (``prediction``), the model's plain predictions before the
NVC rule was applied (``plain_prediction``) and the correct response
(``truth``).  Syllogisms without a valid conclusion have ``NVC`` as truth.

Error metrics (signal-detection style, computed on the ``prediction`` column):

* **misses**        - the syllogism has no valid conclusion (truth is ``NVC``)
                      but the model did not predict ``NVC``.
* **false alarms**  - the syllogism has a valid conclusion (truth is not
                      ``NVC``) but the model predicted ``NVC``.
* **total errors**  - misses + false alarms.

The metrics are aggregated per model over all syllogisms and all NVC rules and
are drawn as a stacked bar chart that is saved to
``pred_results/stackedbar_prediction.png``.

Usage
-----
    python pred_nvc_stackbar_prediction.py
    python pred_nvc_stackbar_prediction.py --data <csv> --out <png>
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # head-less back-end so the script runs without a display

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Paths (resolved relative to this script, so it works from any directory)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DEFAULT_DATA = ROOT / "benchmark" / "datasets" / "nvc" / "accuracies_data_for_plot.csv"
DEFAULT_OUT = ROOT / "pred_results" / "stackedbar_prediction.png"

NVC = "NVC"

# Segment labels / colours of the stacked bars
METRICS = [
    ("misses", "Misses", "#4C72B0"),
    ("false_alarms", "False alarms", "#DD8452"),
    ("total_errors", "Total errors", "#C44E52"),
]


def split_responses(value) -> set[str]:
    """Return the set of responses encoded in a ``;``-separated string."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return set()
    tokens = (token.strip() for token in str(value).split(";"))
    return {token for token in tokens if token}


def load_data(csv_path: Path) -> pd.DataFrame:
    """Load the accuracy data used for plotting."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Data file not found: {csv_path}")
    return pd.read_csv(csv_path)


def compute_error_metrics(df: pd.DataFrame) -> pd.DataFrame:
    """Compute misses, false alarms and total errors per model."""
    data = df.copy()

    data["prediction_set"] = data["prediction"].apply(split_responses)
    data["truth_set"] = data["truth"].apply(split_responses)

    # Does the model predict "no valid conclusion" / is that the truth?
    data["predicted_nvc"] = data["prediction_set"].apply(lambda s: NVC in s)
    data["truth_is_nvc"] = data["truth_set"].apply(lambda s: NVC in s)

    # Miss: NVC is the truth but the model failed to predict it.
    data["miss"] = data["truth_is_nvc"] & ~data["predicted_nvc"]
    # False alarm: the model predicted NVC although a valid conclusion exists.
    data["false_alarm"] = ~data["truth_is_nvc"] & data["predicted_nvc"]

    grouped = data.groupby("model", sort=True)
    metrics = pd.DataFrame(
        {
            "misses": grouped["miss"].sum().astype(int),
            "false_alarms": grouped["false_alarm"].sum().astype(int),
        }
    )
    metrics["total_errors"] = metrics["misses"] + metrics["false_alarms"]
    return metrics


def plot_stacked_errors(metrics: pd.DataFrame, out_path: Path) -> Path:
    """Draw the stacked bar chart and save it as a PNG file."""
    models = list(metrics.index)
    x = np.arange(len(models))
    width = 0.6

    fig, ax = plt.subplots(figsize=(10, 6))

    bottom = np.zeros(len(models))
    for column, label, color in METRICS:
        values = metrics[column].to_numpy(dtype=float)
        bars = ax.bar(
            x,
            values,
            width,
            bottom=bottom,
            label=label,
            color=color,
            edgecolor="white",
            linewidth=0.6,
        )
        # Write the value of every non-empty segment onto the bar.
        for rect, value in zip(bars, values):
            if value > 0:
                ax.text(
                    rect.get_x() + rect.get_width() / 2.0,
                    rect.get_y() + rect.get_height() / 2.0,
                    f"{int(value)}",
                    ha="center",
                    va="center",
                    fontsize=9,
                    color="white",
                    fontweight="bold",
                )
        bottom = bottom + values

    ax.set_xticks(x)
    ax.set_xticklabels(models)
    ax.set_xlabel("Model")
    ax.set_ylabel("Number of prediction errors (count)")
    ax.set_title(
        "NVC Prediction Error Metrics per Model\n(misses, false alarms and total errors, "
        "stacked)"
    )
    ax.set_ylim(0, bottom.max() * 1.12 if bottom.max() > 0 else 1)
    ax.grid(axis="y", linestyle="-", alpha=0.3)
    ax.set_axisbelow(True)
    ax.legend(title="Error metric", loc="upper left", frameon=True)
    fig.tight_layout()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=100)
    plt.close(fig)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Stacked bar plot of NVC prediction error metrics per model."
    )
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="input CSV file")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output PNG file")
    args = parser.parse_args()

    df = load_data(args.data)
    metrics = compute_error_metrics(df)

    print(f"Loaded {len(df)} prediction rows from {args.data}")
    print(metrics.to_string())

    out_path = plot_stacked_errors(metrics, args.out)
    print(f"Saved stacked bar plot to {out_path}")


if __name__ == "__main__":
    main()
