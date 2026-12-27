"""Create a stacked bar chart of prediction error metrics per model.

Error metrics are computed from the final model predictions in
``benchmark/datasets/nvc/accuracies_data_for_plot.csv``:

* misses: the true conclusion was not part of the model's predicted response set
* false alarms: the model predicted responses that are not the true conclusion
* total errors: misses + false alarms (symmetric set difference)

The resulting figure is saved to ``pred_results/stackedbar_prediction.png``.
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def parse_response_set(value) -> set:
    """Parse a semicolon-separated prediction/truth string into a set."""
    if pd.isna(value):
        return set()
    text = str(value).strip()
    if not text:
        return set()
    return {part.strip() for part in text.split(";") if part.strip()}


def locate_data_file() -> Path:
    script_dir = Path(__file__).resolve().parent
    candidates = [
        script_dir / "benchmark" / "datasets" / "nvc" / "accuracies_data_for_plot.csv",
        Path("benchmark") / "datasets" / "nvc" / "accuracies_data_for_plot.csv",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "Could not find accuracies_data_for_plot.csv in expected locations: "
        + ", ".join(str(c) for c in candidates)
    )


def compute_errors(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for _, row in df.iterrows():
        truth_set = parse_response_set(row["truth"])
        pred_set = parse_response_set(row["prediction"])
        misses = len(truth_set - pred_set)
        false_alarms = len(pred_set - truth_set)
        rows.append(
            {
                "model": row["model"],
                "misses": misses,
                "false_alarms": false_alarms,
                "total_errors": misses + false_alarms,
            }
        )

    errors = pd.DataFrame(rows)
    summary = (
        errors.groupby("model", sort=False)[["misses", "false_alarms", "total_errors"]]
        .sum()
        .reset_index()
    )
    summary = summary.sort_values("total_errors", ascending=False).reset_index(drop=True)
    return summary


def plot_errors(summary: pd.DataFrame, output_path: Path) -> None:
    models = summary["model"].tolist()
    misses = summary["misses"].to_numpy()
    false_alarms = summary["false_alarms"].to_numpy()
    total_errors = summary["total_errors"].to_numpy()
    x = range(len(models))

    fig, ax = plt.subplots(figsize=(10, 6))

    bars_miss = ax.bar(
        x,
        misses,
        width=0.6,
        color="#d95f02",
        edgecolor="white",
        label="Misses",
    )
    bars_fa = ax.bar(
        x,
        false_alarms,
        width=0.6,
        bottom=misses,
        color="#7570b3",
        edgecolor="white",
        label="False alarms",
    )

    # Show the total error count as markers above the stacked bars.
    ax.scatter(
        x,
        total_errors,
        color="black",
        marker="D",
        s=45,
        zorder=5,
        label="Total errors",
    )

    for i, total in enumerate(total_errors):
        ax.annotate(
            str(int(total)),
            xy=(i, total),
            xytext=(0, 9),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )

    # Label the stacked segments when they are large enough to read.
    for i, (m, fa) in enumerate(zip(misses, false_alarms)):
        if m > 0:
            ax.text(
                i,
                m / 2,
                str(int(m)),
                ha="center",
                va="center",
                color="white",
                fontsize=9,
                fontweight="bold",
            )
        if fa > 0:
            ax.text(
                i,
                m + fa / 2,
                str(int(fa)),
                ha="center",
                va="center",
                color="white",
                fontsize=9,
                fontweight="bold",
            )

    ax.set_title(
        "Prediction Error Metrics by Model (Misses and False Alarms)",
        fontsize=14,
        fontweight="bold",
    )
    ax.set_xlabel("Model", fontsize=12)
    ax.set_ylabel("Number of errors", fontsize=12)
    ax.set_xticks(list(x))
    ax.set_xticklabels(models, rotation=25, ha="right")
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.set_axisbelow(True)
    max_total = max(total_errors) if len(total_errors) else 0
    ax.set_ylim(0, max_total * 1.15 if max_total else 1)
    ax.legend(loc="upper right", frameon=True)
    fig.tight_layout()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    data_path = locate_data_file()
    output_path = Path(__file__).resolve().parent / "pred_results" / "stackedbar_prediction.png"

    df = pd.read_csv(data_path)
    summary = compute_errors(df)
    print("Prediction error metrics per model:")
    print(summary.to_string(index=False))

    plot_errors(summary, output_path)
    print(f"\nSaved plot to {output_path}")


if __name__ == "__main__":
    main()
