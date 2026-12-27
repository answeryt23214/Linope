"""Plot the distribution of 5-nearest-neighbour Tanimoto similarities for the
test and training examples of the DILI binary classification subset.

For each cross-validation split in ``mcnc_ttsplits_te.pkl``:
  * test similarity  = mean Tanimoto similarity of a test compound to its 5
    nearest neighbours in the corresponding training set;
  * train similarity = mean Tanimoto similarity of a training compound to its 5
    nearest neighbours in the training set (excluding the compound itself).

The resulting test and training distributions are saved to
``pred_results/similarity_plot.png``.
"""

from pathlib import Path
import pickle

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def main():
    base_dir = Path(__file__).resolve().parent
    data_dir = base_dir / "benchmark" / "datasets" / "dili_visualization"

    compounds_path = data_dir / "standardized_compounds_excl_ambiguous.csv"
    similarities_path = data_dir / "tanimoto_similarities.txt"
    splits_path = data_dir / "mcnc_ttsplits_te.pkl"
    output_path = base_dir / "pred_results" / "similarity_plot.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # The pkl test indices refer to the 401-compound binary DILI subset
    # (vMost-DILI-Concern and vNo-DILI-Concern) in the order in which those
    # compounds appear in the standardized compounds table.
    compounds = pd.read_csv(compounds_path)
    binary_mask = compounds["vDILIConcern"].isin(
        ["vMost-DILI-Concern", "vNo-DILI-Concern"]
    )
    binary_rows = np.flatnonzero(binary_mask.to_numpy())  # 0-based CSV rows

    # Pairwise similarities are 1-based (indices 1..975).  For the binary
    # subset (rows <= 660) matrix index = CSV row index + 1.
    sim_data = np.loadtxt(similarities_path, delimiter=",")
    idx_a = sim_data[:, 0].astype(int)
    idx_b = sim_data[:, 1].astype(int)
    values = sim_data[:, 2]
    matrix_size = int(max(idx_a.max(), idx_b.max()))
    similarity_matrix = np.zeros((matrix_size + 1, matrix_size + 1), dtype=float)
    similarity_matrix[idx_a, idx_b] = values
    similarity_matrix[idx_b, idx_a] = values

    matrix_indices = binary_rows + 1
    subset_sim = similarity_matrix[np.ix_(matrix_indices, matrix_indices)]

    with open(splits_path, "rb") as fh:
        test_splits = pickle.load(fh)

    n_examples = subset_sim.shape[0]
    all_indices = np.arange(n_examples)
    n_neighbors = 5

    test_similarities = []
    train_similarities = []

    for split in test_splits:
        test_idx = np.asarray(split, dtype=int)
        train_idx = np.setdiff1d(all_indices, test_idx)

        # Test examples: 5 nearest neighbours inside the training set.
        test_to_train = subset_sim[np.ix_(test_idx, train_idx)]
        top5_test = np.sort(test_to_train, axis=1)[:, -n_neighbors:]
        test_similarities.append(top5_test.mean(axis=1))

        # Training examples: 5 nearest neighbours inside the training set,
        # excluding each training example itself.
        train_to_train = subset_sim[np.ix_(train_idx, train_idx)].copy()
        np.fill_diagonal(train_to_train, -np.inf)
        top5_train = np.sort(train_to_train, axis=1)[:, -n_neighbors:]
        train_similarities.append(top5_train.mean(axis=1))

    test_similarities = np.concatenate(test_similarities)
    train_similarities = np.concatenate(train_similarities)

    # Plot density histograms on a shared x-axis.
    lo = float(min(test_similarities.min(), train_similarities.min()))
    hi = float(max(test_similarities.max(), train_similarities.max()))
    bins = np.linspace(lo, hi, 45)

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.hist(
        train_similarities,
        bins=bins,
        density=True,
        alpha=0.55,
        color="#1f77b4",
        edgecolor="white",
        linewidth=0.5,
        label=f"Train (5-NN, median={np.median(train_similarities):.2f})",
    )
    ax.hist(
        test_similarities,
        bins=bins,
        density=True,
        alpha=0.55,
        color="#ff7f0e",
        edgecolor="white",
        linewidth=0.5,
        label=f"Test (5-NN, median={np.median(test_similarities):.2f})",
    )
    ax.axvline(np.median(train_similarities), color="#1f77b4", linestyle="--", linewidth=1.2)
    ax.axvline(np.median(test_similarities), color="#ff7f0e", linestyle="--", linewidth=1.2)

    ax.set_xlabel("Average Tanimoto similarity to 5 nearest training neighbours")
    ax.set_ylabel("Density")
    ax.set_title("Distribution of 5-NN Tanimoto Similarities: Test vs Train")
    ax.legend(frameon=False)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()

    fig.savefig(output_path, dpi=300)
    plt.close(fig)

    print(f"Test examples: {len(test_similarities)} (mean={test_similarities.mean():.3f})")
    print(f"Train examples: {len(train_similarities)} (mean={train_similarities.mean():.3f})")
    print(f"Saved plot to {output_path}")


if __name__ == "__main__":
    main()
