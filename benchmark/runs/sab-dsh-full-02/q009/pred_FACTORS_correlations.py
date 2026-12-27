"""Compute Pearson correlations between FACTORS tasks and plot a histogram."""
import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

TASKS = [f"T_{i:05d}" for i in range(1, 13)]


def locate_dataset_dir():
    """Find the FACTORS dataset directory relative to this script or cwd."""
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "benchmark", "datasets", "FACTORS"),
        os.path.join(os.getcwd(), "benchmark", "datasets", "FACTORS"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "..", "..", "..", "benchmark", "datasets", "FACTORS"),
    ]
    for path in candidates:
        if os.path.isfile(os.path.join(
                path, "FACTORS_training_disguised_combined_full.csv")):
            return path
    raise FileNotFoundError("Could not locate the FACTORS dataset directory.")


def load_factors():
    """Load all FACTORS CSV splits and return a combined task DataFrame."""
    dataset_dir = locate_dataset_dir()
    csv_files = [
        "FACTORS_training_disguised_combined_full.csv",
        "FACTORS_test1_disguised_combined.csv",
        "FACTORS_test2_disguised_combined.csv",
    ]
    frames = []
    for name in csv_files:
        path = os.path.join(dataset_dir, name)
        if os.path.isfile(path):
            frames.append(pd.read_csv(path, usecols=TASKS))
    if not frames:
        raise FileNotFoundError("No FACTORS CSV files found.")
    return pd.concat(frames, ignore_index=True)


def main():
    df = load_factors()
    available_tasks = [t for t in TASKS if t in df.columns]

    # Pearson correlation between each pair of tasks.
    corr_matrix = df[available_tasks].corr(method="pearson")

    # Unique off-diagonal task pairs (each task with every other task).
    iu = np.triu_indices_from(corr_matrix.values, k=1)
    correlations = corr_matrix.values[iu]
    correlations = correlations[~np.isnan(correlations)]

    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "pred_results")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "Factors_correlations.png")

    plt.figure(figsize=(10, 6))
    plt.hist(correlations, bins=20, color="steelblue", edgecolor="black")
    plt.xlabel("Pearson correlation coefficient")
    plt.ylabel("Frequency")
    plt.title("Distribution of pairwise FACTORS task correlations")
    plt.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    plt.savefig(out_path, dpi=150)
    plt.close()

    print(f"Computed {len(correlations)} pairwise task correlations.")
    print(f"Saved histogram to {out_path}")


if __name__ == "__main__":
    main()
