#!/usr/bin/env python3
"""Plot stacked error metrics for the NVC models' plain predictions.

For every model and syllogism, the plain prediction is a set of candidate
responses.  Errors are counted against the true response:

* miss:        the true response is not among the predicted responses
* false alarm: a predicted response that is not the true response
* total error: misses + false alarms

The plain prediction does not depend on the NVC rule, so duplicate
(model, task) rows in ``accuracies_data_for_plot.csv`` are collapsed before
counting errors.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def main() -> None:
    script_dir = Path(__file__).resolve().parent
    data_path = (
        script_dir
        / "benchmark"
        / "datasets"
        / "nvc"
        / "accuracies_data_for_plot.csv"
    )
    output_dir = script_dir / "pred_results"
    output_path = output_dir / "stackedbar_plain_prediction.png"

    df = pd.read_csv(data_path)

    # plain_prediction is repeated for each NVC rule; keep one row per
    # model/task pair so each syllogism is counted once per model.
    plain = (
        df[["model", "task", "plain_prediction", "truth"]]
        .drop_duplicates(subset=["model", "task"])
        .copy()
    )

    records = []
    for model, group in plain.groupby("model", sort=True):
        misses = 0
        false_alarms = 0
        for prediction, truth in zip(
            group["plain_prediction"], group["truth"]
        ):
            predicted = {
                item.strip()
                for item in str(prediction).split(";")
                if item.strip()
            }
            true_answers = {
                item.strip()
                for item in str(truth).split(";")
                if item.strip()
            }

            # A miss occurs when none of the true answers were predicted.
            if not true_answers.issubset(predicted):
                misses += 1

            # Each predicted answer other than the truth is a false alarm.
            false_alarms += len(predicted - true_answers)

        records.append(
            {
                "model": model,
                "misses": misses,
                "false_alarms": false_alarms,
                "total_errors": misses + false_alarms,
            }
        )

    errors = pd.DataFrame(records).sort_values("model").reset_index(drop=True)

    fig, ax = plt.subplots(figsize=(10, 6.5))
    x = range(len(errors))

    ax.bar(
        x,
        errors["misses"],
        label="Misses",
        color="#4C78A8",
        edgecolor="white",
        width=0.65,
    )
    ax.bar(
        x,
        errors["false_alarms"],
        bottom=errors["misses"],
        label="False alarms",
        color="#F58518",
        edgecolor="white",
        width=0.65,
    )

    # Annotate each stacked bar with its total number of errors.
    for i, total in enumerate(errors["total_errors"]):
        ax.text(
            i,
            total + 1.5,
            f"{int(total)}",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )

    ax.set_xticks(list(x))
    ax.set_xticklabels(errors["model"], rotation=30, ha="right")
    ax.set_xlabel("Model")
    ax.set_ylabel("Number of errors")
    ax.set_title(
        "Error Metrics for Plain Predictions by Model "
        "(labels show total errors)"
    )
    ax.set_ylim(0, errors["total_errors"].max() * 1.12)
    ax.legend(title="Error type")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)

    output_dir.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)

    print(f"Saved plot to {output_path}")


if __name__ == "__main__":
    main()
