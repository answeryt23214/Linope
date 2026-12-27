"""Create a QC scatter plot from the violin single-cell dataset.

The plot shows, for every cell:
  x: total number of counts per cell
  y: number of genes with non-zero expression counts
  color: percentage of counts originating from mitochondrial genes
"""

from pathlib import Path
import sys

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def import_h5py():
    """Import h5py, falling back to the workspace-vendored copy if needed."""
    try:
        import h5py
        return h5py
    except ModuleNotFoundError:
        base_dir = Path(__file__).resolve().parent
        vendored = base_dir / "vendor" / "h5py_pkg"
        if vendored.is_dir():
            sys.path.insert(0, str(vendored))
            import h5py
            return h5py
        raise


def compute_qc_metrics(h5_path):
    """Compute per-cell total counts, detected genes, and mitochondrial percentage."""
    h5py = import_h5py()

    with h5py.File(h5_path, "r") as f:
        x_group = f["X"]
        if not isinstance(x_group, h5py.Group):
            # Dense matrix fallback (cells x genes).
            counts = np.asarray(x_group[...])
            mt_mask = np.asarray(f["var/mt"][...], dtype=bool)
            total_counts = counts.sum(axis=1, dtype=np.float64)
            n_genes = np.count_nonzero(counts, axis=1)
            mt_counts = counts[:, mt_mask].sum(axis=1, dtype=np.float64)
        else:
            # Sparse CSR matrix (cells x genes).
            data = x_group["data"]
            indices = x_group["indices"]
            indptr = np.asarray(x_group["indptr"][...], dtype=np.int64)
            mt_mask = np.asarray(f["var/mt"][...], dtype=bool)

            n_cells = len(indptr) - 1
            total_counts = np.zeros(n_cells, dtype=np.float64)
            n_genes = np.zeros(n_cells, dtype=np.int64)
            mt_counts = np.zeros(n_cells, dtype=np.float64)

            # Process cell blocks to keep memory use low.
            chunk_size = 2000
            for start in range(0, n_cells, chunk_size):
                end = min(start + chunk_size, n_cells)
                a = int(indptr[start])
                b = int(indptr[end])
                n_rows = end - start

                if b == a:
                    continue

                vals = np.asarray(data[a:b], dtype=np.float64)
                cols = np.asarray(indices[a:b], dtype=np.int64)
                row_counts = np.diff(indptr[start : end + 1]).astype(np.int64)
                row_ids = np.repeat(np.arange(n_rows, dtype=np.int64), row_counts)

                total_counts[start:end] = np.bincount(
                    row_ids, weights=vals, minlength=n_rows
                )
                detected = vals > 0
                n_genes[start:end] = np.bincount(
                    row_ids[detected], minlength=n_rows
                )

                mito = mt_mask[cols]
                if np.any(mito):
                    mt_counts[start:end] = np.bincount(
                        row_ids[mito],
                        weights=vals[mito],
                        minlength=n_rows,
                    )

    n_cells = len(total_counts)
    pct_mt = np.full(n_cells, np.nan, dtype=np.float64)
    positive = total_counts > 0
    pct_mt[positive] = 100.0 * mt_counts[positive] / total_counts[positive]
    return total_counts, n_genes, pct_mt


def main():
    base_dir = Path(__file__).resolve().parent
    input_path = base_dir / "benchmark" / "datasets" / "violin" / "violin.h5ad"
    output_path = base_dir / "pred_results" / "genes_scatter.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    total_counts, n_genes, pct_mt = compute_qc_metrics(input_path)

    fig, ax = plt.subplots(figsize=(8.5, 6.2), dpi=150)
    scatter = ax.scatter(
        total_counts,
        n_genes,
        c=pct_mt,
        cmap="viridis",
        s=12,
        alpha=0.75,
        linewidths=0,
        rasterized=False,
    )

    ax.set_xlabel("Total counts per cell", fontsize=12)
    ax.set_ylabel("Number of genes detected per cell", fontsize=12)
    ax.set_title(
        "Per-cell total counts, detected genes, and mitochondrial fraction",
        fontsize=13,
    )
    ax.grid(True, alpha=0.25, linewidth=0.5)

    colorbar = fig.colorbar(scatter, ax=ax, pad=0.02)
    colorbar.set_label("Mitochondrial counts (% of total counts)", fontsize=11)

    fig.tight_layout()
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)

    print(
        f"Saved {output_path} ({len(total_counts)} cells; "
        f"median counts={np.median(total_counts):.0f}, "
        f"median genes={np.median(n_genes):.0f}, "
        f"median mt%={np.nanmedian(pct_mt):.2f})"
    )


if __name__ == "__main__":
    main()
