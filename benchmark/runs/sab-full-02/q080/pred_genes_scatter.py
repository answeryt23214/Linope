#!/usr/bin/env python3
"""Plot per-cell gene detection against total counts, colored by mitochondrial fraction."""

from pathlib import Path

import h5py
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent
INPUT_PATH = ROOT / "benchmark" / "datasets" / "violin" / "violin.h5ad"
OUTPUT_PATH = ROOT / "pred_results" / "genes_scatter.png"


def _row_sums(values: np.ndarray, indptr: np.ndarray) -> np.ndarray:
    """Sum the values belonging to each CSR row, including empty rows safely."""
    lengths = np.diff(indptr)
    sums = np.zeros(len(lengths), dtype=np.float64)
    nonempty = lengths > 0
    if np.any(nonempty):
        starts = indptr[:-1][nonempty]
        sums[nonempty] = np.add.reduceat(values.astype(np.float64), starts)
    return sums


def calculate_cell_qc(input_path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return total counts, detected genes, and mitochondrial count percentage per cell."""
    with h5py.File(input_path, "r") as handle:
        x = handle["X"]
        encoding = x.attrs.get("encoding-type", "")
        if isinstance(encoding, bytes):
            encoding = encoding.decode("utf-8")

        if "var" in handle and "mt" in handle["var"]:
            mt_mask = np.asarray(handle["var"]["mt"][:], dtype=bool)
        else:
            names = np.asarray(handle["var"]["_index"][:], dtype=str)
            mt_mask = np.array([name.upper().startswith("MT-") for name in names], dtype=bool)

        if isinstance(x, h5py.Dataset):
            matrix = np.asarray(x[:])
            if matrix.shape[0] != mt_mask.shape[0] and matrix.shape[1] == mt_mask.shape[0]:
                matrix = matrix.T
            total_counts = matrix.sum(axis=1, dtype=np.float64)
            genes_detected = np.count_nonzero(matrix, axis=1).astype(np.int64)
            mt_counts = matrix[:, mt_mask].sum(axis=1, dtype=np.float64)
        elif encoding == "csr_matrix":
            data = np.asarray(x["data"][:])
            indices = np.asarray(x["indices"][:])
            indptr = np.asarray(x["indptr"][:])
            total_counts = _row_sums(data, indptr)
            genes_detected = np.diff(indptr).astype(np.int64)
            mt_data = data * mt_mask[indices]
            mt_counts = _row_sums(mt_data, indptr)
        elif encoding == "csc_matrix":
            # In CSC storage, indptr describes the columns (cells).
            data = np.asarray(x["data"][:])
            indices = np.asarray(x["indices"][:])
            indptr = np.asarray(x["indptr"][:])
            total_counts = _row_sums(data, indptr)
            genes_detected = np.diff(indptr).astype(np.int64)
            mt_counts = _row_sums(data * mt_mask[indices], indptr)
        else:
            raise ValueError(f"Unsupported X encoding: {encoding!r}")

    pct_mito = np.divide(
        mt_counts * 100.0,
        total_counts,
        out=np.zeros_like(total_counts, dtype=np.float64),
        where=total_counts > 0,
    )
    return total_counts, genes_detected, pct_mito


def make_plot(
    total_counts: np.ndarray,
    genes_detected: np.ndarray,
    pct_mito: np.ndarray,
    output_path: Path,
) -> None:
    """Create and save the QC scatter plot."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(8.5, 6.3), dpi=180)
    scatter = ax.scatter(
        total_counts,
        genes_detected,
        c=pct_mito,
        cmap="viridis",
        vmin=0,
        vmax=100,
        s=7,
        alpha=0.65,
        linewidths=0,
        rasterized=True,
    )
    colorbar = fig.colorbar(scatter, ax=ax, pad=0.02)
    colorbar.set_label("Mitochondrial counts (% of total counts)")

    ax.set_xlabel("Total counts per cell")
    ax.set_ylabel("Number of genes detected")
    ax.set_title("Per-cell gene detection and mitochondrial fraction")
    ax.grid(True, color="0.9", linewidth=0.7)
    ax.set_axisbelow(True)

    fig.tight_layout()
    fig.savefig(output_path, dpi=220, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    total_counts, genes_detected, pct_mito = calculate_cell_qc(INPUT_PATH)
    make_plot(total_counts, genes_detected, pct_mito, OUTPUT_PATH)
    print(
        f"Plotted {len(total_counts):,} cells; "
        f"total counts range {total_counts.min():,.0f}-{total_counts.max():,.0f}, "
        f"genes range {genes_detected.min():,}-{genes_detected.max():,}, "
        f"mitochondrial percentage range {pct_mito.min():.2f}-{pct_mito.max():.2f}."
    )
    print(f"Saved {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
