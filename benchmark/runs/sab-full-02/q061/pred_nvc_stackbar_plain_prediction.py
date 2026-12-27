#!/usr/bin/env python3
"""Create a stacked bar plot of plain-prediction error metrics for NVC models.

Error metrics are computed by comparing each model's ``plain_prediction`` set
against the ground-truth conclusion in ``accuracies_data_for_plot.csv``:

* misses       = true conclusion(s) not present in the prediction
* false alarms = predicted conclusion(s) not present in the truth
* total errors = misses + false alarms

Because ``plain_prediction`` is the baseline prediction and does not depend on
the NVC rule column, rows are deduplicated by (model, task) so that each of the
64 syllogisms is counted once per model.
"""

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


def parse_conclusion_set(value) -> set[str]:
    """Parse a semicolon-separated conclusion string into a set of labels."""
    if pd.isna(value):
        return set()
    text = str(value).strip()
    if not text:
        return set()
    return {part.strip() for part in text.split(";") if part.strip()}


def main() -> None:
    root = Path(__file__).resolve().parent
    csv_path = root / "benchmark" / "datasets" / "nvc" / "accuracies_data_for_plot.csv"
    output_path = root / "pred_results" / "stackedbar_plain_prediction.png"

    df = pd.read_csv(csv_path)

    # Keep the original model order from the file.
    model_order = list(dict.fromkeys(df["model"].dropna().tolist()))

    # plain_prediction is identical across NVC rules for a given model/task.
    baseline = df.drop_duplicates(subset=["model", "task"], keep="first").copy()

    records = []
    for model in model_order:
        model_rows = baseline[baseline["model"] == model]
        misses = 0
        false_alarms = 0
        for _, row in model_rows.iterrows():
            pred = parse_conclusion_set(row["plain_prediction"])
            truth = parse_conclusion_set(row["truth"])
            misses += len(truth - pred)
            false_alarms += len(pred - truth)
        records.append(
            {
                "model": model,
                "misses": misses,
                "false_alarms": false_alarms,
                "total_errors": misses + false_alarms,
                "n_tasks": len(model_rows),
            }
        )

    metrics = pd.DataFrame(records)
    print(metrics.to_string(index=False))

    fig, ax = plt.subplots(figsize=(10, 6))

    x = range(len(metrics))
    miss_vals = metrics["misses"].to_numpy()
    fa_vals = metrics["false_alarms"].to_numpy()

    bars_miss = ax.bar(
        x,
        miss_vals,
        width=0.68,
        label="Misses",
        color="#E69F00",
        edgecolor="black",
        linewidth=0.8,
    )
    bars_fa = ax.bar(
        x,
        fa_vals,
        bottom=miss_vals,
        width=0.68,
        label="False alarms",
        color="#56B4E9",
        edgecolor="black",
        linewidth=0.8,
    )

    # Annotate segment counts and total errors above each stacked bar.
    for i, row in metrics.reset_index(drop=True).iterrows():
        if row["misses"] > 0:
            ax.text(
                i,
                row["misses"] / 2,
                f"{int(row['misses'])}",
                ha="center",
                va="center",
                fontsize=8,
                color="black",
            )
        if row["false_alarms"] > 0:
            ax.text(
                i,
                row["misses"] + row["false_alarms"] / 2,
                f"{int(row['false_alarms'])}",
                ha="center",
                va="center",
                fontsize=8,
                color="black",
            )
        ax.text(
            i,
            row["total_errors"] + max(metrics["total_errors"]) * 0.015,
            f"Total {int(row['total_errors'])}",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
        )

    ax.set_xticks(list(x))
    ax.set_xticklabels(metrics["model"], rotation=25, ha="right")
    ax.set_xlabel("Model")
    ax.set_ylabel("Number of errors")
    ax.set_title(
        "Plain Prediction Error Metrics by Model (NVC dataset)\n"
        "Stacked bars: misses + false alarms = total errors (64 syllogisms/model)"
    )
    ax.set_ylim(0, max(metrics["total_errors"]) * 1.18)
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.set_axisbelow(True)
    ax.legend(title="Error type", loc="upper right")

    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved plot to {output_path}")


if __name__ == "__main__":
    main()
