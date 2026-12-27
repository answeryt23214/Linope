"""Create a heatmap of NVC predictions from various models against the MFA.

The input file ``accuracies_data_for_plot.csv`` contains one row per
(model, NVC rule, syllogism).  Its ``truth`` column is the human Most Frequent
Answer (MFA) for the syllogism, while ``hit_nvc`` is the accuracy of the
model's NVC-rule prediction against that MFA and ``improvement`` is the change
in accuracy compared with the plain model prediction.

The resulting heatmap shows models as rows and NVC prediction rules as columns.
Each cell is annotated with the mean accuracy against the MFA and, in
parentheses, the mean improvement over the plain model.
"""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    data_path = base_dir / "benchmark" / "datasets" / "nvc" / "accuracies_data_for_plot.csv"
    out_dir = base_dir / "pred_results"
    out_path = out_dir / "nvc_heatmap.png"

    df = pd.read_csv(data_path)
    df = df.dropna(subset=["model", "nvc", "task", "prediction", "truth"])

    # Mean accuracy of the NVC-rule predictions against the MFA, and the mean
    # improvement over the plain model predictions.
    acc = df.pivot_table(index="model", columns="nvc", values="hit_nvc", aggfunc="mean")
    imp = df.pivot_table(index="model", columns="nvc", values="improvement", aggfunc="mean")

    acc = acc.sort_index().sort_index(axis=1)
    imp = imp.reindex(index=acc.index, columns=acc.columns)

    # Summary of the MFA reference (truth) over the 64 syllogistic tasks.
    mfa_per_task = df.drop_duplicates(subset=["task"]).set_index("task")["truth"]
    n_tasks = len(mfa_per_task)
    n_nvc_tasks = int((mfa_per_task == "NVC").sum())

    values = acc.to_numpy(dtype=float)
    improvements = imp.to_numpy(dtype=float)

    fig, ax = plt.subplots(figsize=(11, 8), dpi=120)
    im = ax.imshow(values, cmap="YlGnBu", aspect="auto", vmin=np.nanmin(values), vmax=np.nanmax(values))

    ax.set_xticks(np.arange(values.shape[1]))
    ax.set_xticklabels(acc.columns, rotation=0, fontsize=10)
    ax.set_yticks(np.arange(values.shape[0]))
    ax.set_yticklabels(acc.index, fontsize=10)
    ax.set_xlabel("NVC Prediction Rule", fontsize=12, labelpad=10)
    ax.set_ylabel("Model", fontsize=12, labelpad=10)

    ax.set_title(
        "NVC Predictions vs. Most Frequent Answer (MFA)",
        fontsize=15,
        fontweight="bold",
        pad=30,
    )
    fig.text(
        0.5,
        0.925,
        f"Mean accuracy against MFA (improvement over base model in parentheses); "
        f"MFA = NVC for {n_nvc_tasks}/{n_tasks} syllogisms",
        ha="center",
        va="center",
        fontsize=10,
        color="#333333",
    )

    # Annotate each cell with accuracy and improvement over the plain model.
    vmin, vmax = np.nanmin(values), np.nanmax(values)
    mid = (vmin + vmax) / 2.0
    for i in range(values.shape[0]):
        for j in range(values.shape[1]):
            val = values[i, j]
            di = improvements[i, j]
            if np.isnan(val):
                text = "n/a"
            else:
                text = f"{val:.2f}\n({di:+.2f})"
            color = "white" if val > mid else "black"
            ax.text(
                j,
                i,
                text,
                ha="center",
                va="center",
                fontsize=9,
                color=color,
                linespacing=1.15,
            )

    # Grid lines between cells for readability.
    ax.set_xticks(np.arange(-0.5, values.shape[1], 1), minor=True)
    ax.set_yticks(np.arange(-0.5, values.shape[0], 1), minor=True)
    ax.grid(which="minor", color="white", linestyle="-", linewidth=1.5)
    ax.tick_params(which="minor", bottom=False, left=False)

    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("Mean accuracy against MFA (hit_nvc)", fontsize=11)

    fig.tight_layout(rect=(0, 0, 1, 0.90))
    out_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved heatmap to {out_path}")


if __name__ == "__main__":
    main()
