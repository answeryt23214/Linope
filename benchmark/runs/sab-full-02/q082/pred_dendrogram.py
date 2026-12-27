#!/usr/bin/env python3
"""Plot the hierarchical clustering dendrogram of ``bulk_labels``.

This reproduces Scanpy's default ``sc.tl.dendrogram`` / ``sc.pl.dendrogram``
workflow for the PBMC dataset without requiring Scanpy itself:

* group means are computed in the PCA representation (``obsm/X_pca``);
* between-group Pearson correlations are converted to distances (1 - r);
* groups are clustered with complete-linkage hierarchical clustering;
* the resulting dendrogram is drawn with category labels.
"""

from __future__ import annotations

from pathlib import Path

import h5py
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.cluster.hierarchy import dendrogram, linkage
from scipy.spatial.distance import squareform


BASE_DIR = Path(__file__).resolve().parent
INPUT_PATH = BASE_DIR / "benchmark" / "datasets" / "pbmc_umap" / "pbmc.h5ad"
OUTPUT_PATH = BASE_DIR / "pred_results" / "dendrogram.png"


def _as_strings(values: np.ndarray) -> list[str]:
    """Decode HDF5 string values into regular Python strings."""
    out: list[str] = []
    for value in values:
        if isinstance(value, (bytes, np.bytes_)):
            out.append(value.decode("utf-8"))
        else:
            out.append(str(value))
    return out


def _read_dense_dataset(dataset: h5py.Dataset | h5py.Group) -> np.ndarray:
    """Read either a dense H5AD matrix or a CSR-encoded sparse matrix."""
    if isinstance(dataset, h5py.Dataset):
        return np.asarray(dataset[:], dtype=np.float64)

    shape = tuple(int(x) for x in dataset.attrs["shape"])
    data = np.asarray(dataset["data"][:], dtype=np.float64)
    indices = np.asarray(dataset["indices"][:], dtype=np.int64)
    indptr = np.asarray(dataset["indptr"][:], dtype=np.int64)
    dense = np.zeros(shape, dtype=np.float64)
    for row in range(shape[0]):
        start, stop = indptr[row], indptr[row + 1]
        dense[row, indices[start:stop]] = data[start:stop]
    return dense


def load_group_data(
    path: Path,
    groupby: str = "bulk_labels",
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """Load group labels and the per-cell representation used by Scanpy."""
    with h5py.File(path, "r") as h5:
        categories = _as_strings(h5[f"obs/{groupby}/categories"][:])
        codes = np.asarray(h5[f"obs/{groupby}/codes"][:], dtype=np.int64)

        n_vars = int(h5["X"].shape[1])
        # Scanpy's default: use X_pca when there are more than 50 variables
        # and a PCA representation is available; otherwise use X.
        if n_vars > 50 and "obsm/X_pca" in h5:
            representation = np.asarray(h5["obsm/X_pca"][:], dtype=np.float64)
        else:
            representation = _read_dense_dataset(h5["X"])

    return categories, codes, representation


def compute_linkage(categories: list[str], codes: np.ndarray, representation: np.ndarray) -> np.ndarray:
    """Compute complete-linkage clustering of category mean profiles."""
    group_means = []
    for idx in range(len(categories)):
        mask = codes == idx
        if not np.any(mask):
            raise ValueError(f"Category {categories[idx]!r} contains no observations")
        group_means.append(representation[mask].mean(axis=0))
    group_means_array = np.vstack(group_means)

    # Pearson correlation between group-mean profiles across PCA components.
    correlation = np.corrcoef(group_means_array, rowvar=True)
    correlation = np.clip(correlation, -1.0, 1.0)
    correlation = (correlation + correlation.T) / 2.0
    np.fill_diagonal(correlation, 1.0)

    distance_matrix = 1.0 - correlation
    np.fill_diagonal(distance_matrix, 0.0)
    condensed = squareform(distance_matrix, checks=False)

    return linkage(condensed, method="complete", optimal_ordering=False)


def plot_dendrogram(categories: list[str], linkage_matrix: np.ndarray, output_path: Path) -> None:
    """Render the dendrogram in the style of ``scanpy.pl.dendrogram``."""
    info = dendrogram(
        linkage_matrix,
        labels=categories,
        no_plot=True,
    )

    fig, ax = plt.subplots(figsize=(6.4, 4.8))
    icoord = np.asarray(info["icoord"])
    dcoord = np.asarray(info["dcoord"])

    for xs, ys in zip(icoord, dcoord):
        ax.plot(xs, ys, color="#555555")

    leaves = info["ivl"]
    orig_ticks = np.arange(5, len(leaves) * 10 + 5, 10, dtype=float)

    ax.tick_params(bottom=False, top=False, left=False, right=False)
    ax.set_xticks(orig_ticks)
    ax.set_xticklabels(leaves, fontsize="small", rotation=90)
    ax.tick_params(labelleft=False, labelright=False)
    ax.grid(False)

    for spine in ax.spines.values():
        spine.set_visible(False)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        output_path,
        dpi=300,
        bbox_inches="tight",
        facecolor="white",
        pad_inches=0.1,
    )
    plt.close(fig)


def main() -> None:
    categories, codes, representation = load_group_data(INPUT_PATH, "bulk_labels")
    linkage_matrix = compute_linkage(categories, codes, representation)
    plot_dendrogram(categories, linkage_matrix, OUTPUT_PATH)
    print(f"Saved dendrogram to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
