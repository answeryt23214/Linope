#!/usr/bin/env python3
"""Compute the number of detected genes per cell and plot its distribution.

Reads ``benchmark/datasets/violin/violin.h5ad`` (an AnnData HDF5 file),
counts for each cell how many genes have a non-zero expression count,
and produces a violin plot overlaid with a strip plot of the same values.
The figure is saved to ``pred_results/violin.png``.

The program only depends on h5py, numpy, scipy and matplotlib so it can run
in a minimal environment without anndata/scanpy/seaborn.
"""

from __future__ import annotations

import os
from pathlib import Path

import h5py
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import sparse

H5AD_PATH = Path("benchmark/datasets/violin/violin.h5ad")
OUT_PATH = Path("pred_results/violin.png")


def _decode(arr: np.ndarray) -> np.ndarray:
    """Decode byte strings if needed."""
    if arr.dtype.kind == "S":
        return np.array([x.decode("utf-8") for x in arr])
    return arr


def read_h5ad_matrix(path: Path):
    """Return the expression matrix stored in ``X`` (or ``raw/X``) of an h5ad file.

    The result is a 2D scipy sparse matrix (or dense numpy array) with cells
    as rows and genes as columns, along with the cell/gene names.
    """
    with h5py.File(path, "r") as f:
        group = f
        if "X" in f:
            x = f["X"]
        elif "raw" in f and "X" in f["raw"]:
            x = f["raw"]["X"]
            group = f["raw"]
        else:
            raise KeyError("No expression matrix 'X' found in h5ad file")

        shape = tuple(int(v) for v in x.attrs.get("shape", ()))
        if isinstance(x, h5py.Dataset):
            matrix = x[:]
            if len(shape) == 0:
                shape = matrix.shape
        else:
            enc = x.attrs.get("encoding-type", b"")
            if isinstance(enc, bytes):
                enc = enc.decode("utf-8")
            data = x["data"][:]
            indices = x["indices"][:]
            indptr = x["indptr"][:]
            if enc == "csc_matrix":
                # transpose so that rows are cells
                matrix = sparse.csc_matrix((data, indices, indptr), shape=shape).T.tocsr()
            elif enc == "csr_matrix":
                matrix = sparse.csr_matrix((data, indices, indptr), shape=shape)
            else:
                # best effort: treat as csr
                matrix = sparse.csr_matrix((data, indices, indptr), shape=shape)

        # Cell names (obs index)
        cell_names = None
        if "obs" in group:
            obs = group["obs"]
            idx_key = obs.attrs.get("_index", b"_index")
            if isinstance(idx_key, bytes):
                idx_key = idx_key.decode("utf-8")
            if idx_key in obs:
                cell_names = _decode(obs[idx_key][:])
            elif "_index" in obs:
                cell_names = _decode(obs["_index"][:])
        if cell_names is None:
            n_obs = matrix.shape[0]
            cell_names = np.array([f"cell_{i}" for i in range(n_obs)])

    return matrix, cell_names


def genes_per_cell(matrix) -> np.ndarray:
    """Number of genes with a positive expression count for each cell."""
    if sparse.issparse(matrix):
        # Count strictly positive entries in each row (cell)
        counts = matrix.copy()
        counts.data = (counts.data > 0).astype(np.int64)
        counts.eliminate_zeros()
        return np.asarray(counts.sum(axis=1)).ravel().astype(np.int64)
    return (np.asarray(matrix) > 0).sum(axis=1).astype(np.int64)


def plot_violin_strip(counts: np.ndarray, out_path: Path) -> None:
    """Plot a violin plot of ``counts`` overlaid with a jittered strip plot."""
    counts = np.asarray(counts, dtype=float)
    n = counts.size
    rng = np.random.default_rng(0)

    fig, ax = plt.subplots(figsize=(6, 6))

    # Violin plot: distribution of detected genes per cell
    parts = ax.violinplot(
        [counts],
        positions=[0],
        widths=0.8,
        showmeans=True,
        showmedians=True,
        showextrema=True,
    )
    for body in parts["bodies"]:
        body.set_facecolor("#9ecae1")
        body.set_edgecolor("#08519c")
        body.set_alpha(0.65)
        body.set_linewidth(1.2)
    parts["cmeans"].set_color("#d62728")
    parts["cmedians"].set_color("#08306b")
    parts["cmins"].set_color("#08519c")
    parts["cmaxes"].set_color("#08519c")
    parts["cbars"].set_color("#08519c")

    # Strip (swarm-like jittered scatter) plot of the same data
    jitter = rng.uniform(-0.16, 0.16, size=n)
    ax.scatter(
        jitter,
        counts,
        s=2.5,
        color="#08306b",
        alpha=0.25,
        linewidths=0,
        zorder=3,
    )

    ax.set_xlim(-0.6, 0.6)
    ax.set_xticks([0])
    ax.set_xticklabels(["Cells"])
    ax.set_ylabel("Number of genes with nonzero expression count")
    ax.set_title("Distribution of detected genes per cell")
    ax.grid(axis="y", linestyle="--", alpha=0.3)
    ax.set_axisbelow(True)

    # Annotate median and mean for readability
    median = float(np.median(counts))
    mean = float(np.mean(counts))
    ax.text(
        0.28,
        median,
        f"median = {median:.0f}",
        va="center",
        ha="left",
        fontsize=9,
        color="#08306b",
    )
    ax.text(
        0.28,
        mean,
        f"mean = {mean:.1f}",
        va="center",
        ha="left",
        fontsize=9,
        color="#d62728",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def main() -> None:
    if not H5AD_PATH.exists():
        raise FileNotFoundError(f"Dataset not found: {H5AD_PATH}")

    matrix, cell_names = read_h5ad_matrix(H5AD_PATH)
    counts = genes_per_cell(matrix)

    assert counts.shape[0] == len(cell_names), (
        f"Cell count mismatch: {counts.shape[0]} vs {len(cell_names)}"
    )

    print(f"Cells: {counts.shape[0]}")
    print(
        "Detected genes per cell - "
        f"min={counts.min()}, median={np.median(counts):.1f}, "
        f"mean={counts.mean():.1f}, max={counts.max()}"
    )

    plot_violin_strip(counts, OUT_PATH)
    print(f"Saved plot to {OUT_PATH}")


if __name__ == "__main__":
    os.environ.setdefault("MPLBACKEND", "Agg")
    main()
