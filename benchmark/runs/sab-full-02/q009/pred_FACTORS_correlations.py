"""Compute Pearson correlations between FACTORS tasks and save a histogram.

Standalone program: loads the FACTORS dataset (training split), computes the
Pearson correlation coefficient between every pair of tasks (T_00001..T_00012),
and saves a histogram of the pairwise correlations to
``./pred_results/Factors_correlations.png``.
"""
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

TASK_PREFIX = "T_"


def find_dataset_file(filename: str) -> str:
    """Locate a FACTORS CSV relative to the script or workspace root."""
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(script_dir, "benchmark", "datasets", "FACTORS", filename),
        os.path.join(script_dir, "benchmark", "datasets", "FACTORS", "FACTORS", filename),
        os.path.join(os.getcwd(), "benchmark", "datasets", "FACTORS", filename),
        os.path.join(os.getcwd(), "benchmark", "datasets", "FACTORS", "FACTORS", filename),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(
        "Could not locate %s. Checked:\n  %s" % (filename, "\n  ".join(candidates))
    )


def load_factors_tasks(csv_path: str) -> pd.DataFrame:
    """Load only the task (T_*) columns from a FACTORS CSV file."""
    header = pd.read_csv(csv_path, nrows=0).columns.tolist()
    task_cols = [c for c in header if c.startswith(TASK_PREFIX)]
    if not task_cols:
        raise ValueError("No task columns starting with %r found in %s" % (TASK_PREFIX, csv_path))
    # Sort so task order is T_00001, T_00002, ...
    task_cols = sorted(task_cols)
    df = pd.read_csv(csv_path, usecols=task_cols)
    return df


def main() -> int:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(script_dir, "pred_results")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "Factors_correlations.png")

    csv_path = find_dataset_file("FACTORS_training_disguised_combined_full.csv")
    print("Loading FACTORS task data from:", csv_path)
    tasks_df = load_factors_tasks(csv_path)
    print("Loaded %d rows x %d tasks: %s" % (tasks_df.shape[0], tasks_df.shape[1], list(tasks_df.columns)))

    # Pearson correlation matrix between all tasks.
    corr = tasks_df.corr(method="pearson")
    print("\nPearson correlation matrix:")
    print(corr.round(4).to_string())

    # Pairwise correlations between each task and every OTHER task (exclude diagonal).
    n = len(corr.columns)
    pair_corrs = []
    for i in range(n):
        for j in range(i + 1, n):
            pair_corrs.append(corr.iloc[i, j])
    pair_corrs = np.asarray(pair_corrs, dtype=float)
    pair_corrs = pair_corrs[np.isfinite(pair_corrs)]

    print("\nNumber of task pairs: %d" % len(pair_corrs))
    if len(pair_corrs):
        print("min=%.4f max=%.4f mean=%.4f" % (pair_corrs.min(), pair_corrs.max(), pair_corrs.mean()))

    # Histogram of pairwise correlations.
    fig, ax = plt.subplots(figsize=(8, 5))
    bins = np.linspace(-1.0, 1.0, 21)
    ax.hist(pair_corrs, bins=bins, edgecolor="black", color="#4C72B0")
    ax.set_xlabel("Pearson correlation coefficient")
    ax.set_ylabel("Number of task pairs")
    ax.set_title("FACTORS task-task Pearson correlation histogram")
    ax.set_xlim(-1.0, 1.0)
    ax.grid(axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    print("Saved histogram to:", out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
