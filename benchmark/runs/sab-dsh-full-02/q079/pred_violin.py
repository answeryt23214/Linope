#!/usr/bin/env python3
"""Compute detected genes per cell from violin.h5ad and plot violin + strip."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "benchmark/datasets/violin/violin.h5ad"
OUTPUT_PATH = BASE_DIR / "pred_results/violin.png"


def _count_positive_rows(values: np.ndarray, indptr: np.ndarray) -> np.ndarray:
    """Count positive entries in each CSR row for a block of rows."""
    positive = values > 0
    cumulative = np.empty(positive.size + 1, dtype=np.int64)
    cumulative[0] = 0
    np.cumsum(positive, dtype=np.int64, out=cumulative[1:])

    offset = indptr[0]
    row_starts = indptr[:-1] - offset
    row_stops = indptr[1:] - offset
    return cumulative[row_stops] - cumulative[row_starts]


def _detected_genes_with_h5py(h5ad_path: Path) -> np.ndarray:
    """Read the expression matrix with h5py."""
    import h5py

    with h5py.File(h5ad_path, "r") as handle:
        x = handle["X"]

        if isinstance(x, h5py.Group):
            shape = tuple(int(value) for value in x.attrs["shape"])
            n_cells = shape[0]
            indptr = x["indptr"][:].astype(np.int64)
            data = x["data"]

            genes_per_cell = np.empty(n_cells, dtype=np.int64)
            batch_size = 2048

            # Work through the CSR data in batches to keep memory usage low.
            for start in range(0, n_cells, batch_size):
                end = min(start + batch_size, n_cells)
                data_start = int(indptr[start])
                data_end = int(indptr[end])

                genes_per_cell[start:end] = _count_positive_rows(
                    data[data_start:data_end], indptr[start:end + 1]
                )

            return genes_per_cell

        # Fallback for a dense expression matrix.
        values = x[:]
        return np.count_nonzero(values > 0, axis=1).astype(np.int64)


def _detected_genes_with_rasterio(h5ad_path: Path) -> np.ndarray:
    """Read the expression matrix through GDAL's HDF5 driver via rasterio."""
    import warnings

    import rasterio
    from rasterio.errors import NotGeoreferencedWarning
    from rasterio.windows import Window

    resolved = h5ad_path.resolve().as_posix()
    indptr_uri = f'HDF5:"{resolved}"://X/indptr'
    data_uri = f'HDF5:"{resolved}"://X/data'

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", NotGeoreferencedWarning)

        with rasterio.open(indptr_uri) as indptr_ds:
            indptr = indptr_ds.read(1).reshape(-1).astype(np.int64)

        n_cells = indptr.size - 1
        genes_per_cell = np.empty(n_cells, dtype=np.int64)
        batch_size = 2048

        with rasterio.open(data_uri) as data_ds:
            for start in range(0, n_cells, batch_size):
                end = min(start + batch_size, n_cells)
                data_start = int(indptr[start])
                data_end = int(indptr[end])
                window = Window(
                    col_off=data_start,
                    row_off=0,
                    width=data_end - data_start,
                    height=1,
                )
                values = data_ds.read(1, window=window).reshape(-1)
                genes_per_cell[start:end] = _count_positive_rows(
                    values, indptr[start:end + 1]
                )

    return genes_per_cell


def detected_genes_per_cell(h5ad_path: Path) -> np.ndarray:
    """Return the number of genes with positive expression in each cell."""
    try:
        return _detected_genes_with_h5py(h5ad_path)
    except ImportError:
        try:
            return _detected_genes_with_rasterio(h5ad_path)
        except ImportError as error:
            raise ImportError(
                "Reading an .h5ad file requires either h5py or rasterio."
            ) from error


def make_plot(genes_per_cell: np.ndarray, output_path: Path) -> None:
    """Create a violin plot overlaid with a jittered strip plot."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    rng = np.random.default_rng(42)
    jitter = rng.uniform(-0.13, 0.13, size=genes_per_cell.size)

    fig, ax = plt.subplots(figsize=(7, 6), dpi=200)

    violin = ax.violinplot(
        [genes_per_cell],
        positions=[0],
        widths=0.7,
        showmeans=True,
        showmedians=True,
        showextrema=False,
        points=200,
    )

    for body in violin["bodies"]:
        body.set_facecolor("#8ecae6")
        body.set_edgecolor("#1d3557")
        body.set_linewidth(1.5)
        body.set_alpha(0.65)

    for key in ("cmeans", "cmedians"):
        if key in violin:
            violin[key].set_color("#1d3557")
            violin[key].set_linewidth(1.5)

    ax.scatter(
        jitter,
        genes_per_cell,
        s=5,
        color="#023047",
        alpha=0.35,
        linewidths=0,
        zorder=3,
    )

    ax.set_xlim(-0.55, 0.55)
    ax.set_xticks([0])
    ax.set_xticklabels(["All cells"])
    ax.set_ylabel("Number of detected genes per cell")
    ax.set_title("Distribution of detected genes per cell")
    ax.grid(axis="y", linestyle="--", alpha=0.25)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    fig.tight_layout()
    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    genes_per_cell = detected_genes_per_cell(DATA_PATH)
    make_plot(genes_per_cell, OUTPUT_PATH)
    print(
        f"Computed detected genes for {genes_per_cell.size:,} cells "
        f"(median = {np.median(genes_per_cell):.0f}); saved to {OUTPUT_PATH}"
    )


if __name__ == "__main__":
    main()
