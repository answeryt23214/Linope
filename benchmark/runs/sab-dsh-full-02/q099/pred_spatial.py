#!/usr/bin/env python3
"""Generate a three-panel UMAP figure for the lymph node spatial dataset.

The figure shows UMAP embeddings colored by:
  1. total_counts
  2. n_genes_by_counts
  3. Leiden clusters

Output: pred_results/spatial_pred.png
"""

from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Optional workspace-local dependencies (useful when running the script in an
# isolated environment where the scientific stack is not installed globally).
_DEPENDENCIES = ROOT / ".deps"
if _DEPENDENCIES.is_dir():
    sys.path.insert(0, str(_DEPENDENCIES))

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.lines import Line2D
from matplotlib.colors import Normalize
from scipy import sparse


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=ROOT / "benchmark" / "datasets" / "lymph" / "lymph_node.h5ad",
        help="Path to the input .h5ad dataset.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "pred_results" / "spatial_pred.png",
        help="Path for the output PNG figure.",
    )
    parser.add_argument(
        "--resolution",
        type=float,
        default=1.0,
        help="Leiden clustering resolution.",
    )
    parser.add_argument(
        "--n-pcs",
        type=int,
        default=30,
        help="Number of principal components for the neighbor graph and UMAP.",
    )
    parser.add_argument(
        "--n-neighbors",
        type=int,
        default=15,
        help="Number of neighbors for the UMAP graph.",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="DPI of the saved figure.",
    )
    return parser.parse_args()


def _matrix_max(matrix) -> float:
    if sparse.issparse(matrix):
        return float(matrix.max())
    return float(np.max(matrix))


def preprocess_and_embed(adata, resolution: float, n_pcs: int, n_neighbors: int):
    """Preprocess expression data, then compute PCA, UMAP, and Leiden clusters."""
    import scanpy as sc

    # Keep the existing log-normalized matrix when present. Otherwise normalize
    # raw counts and apply log1p so the downstream PCA is well behaved.
    if "log1p" not in adata.uns and _matrix_max(adata.X) > 50:
        sc.pp.normalize_total(adata, target_sum=1e4)
        sc.pp.log1p(adata)

    if "highly_variable" not in adata.var.columns:
        sc.pp.highly_variable_genes(adata, n_top_genes=2000)

    hvg = adata.var["highly_variable"].to_numpy(dtype=bool)
    if not hvg.any():
        raise ValueError("No highly variable genes were found in the dataset.")
    work = adata[:, hvg].copy()

    sc.pp.scale(work, max_value=10)
    n_comps = min(n_pcs, work.n_obs - 1, work.n_vars - 1)
    sc.tl.pca(work, n_comps=n_comps, random_state=0)

    # Exact sklearn kNN is fast for a few thousand spots and avoids compiling
    # the approximate-neighbor backend on every fresh run.
    try:
        sc.pp.neighbors(
            work,
            n_neighbors=n_neighbors,
            n_pcs=n_comps,
            transformer="sklearn",
            random_state=0,
        )
    except TypeError:
        sc.pp.neighbors(work, n_neighbors=n_neighbors, n_pcs=n_comps, random_state=0)

    sc.tl.umap(work, random_state=0)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            sc.tl.leiden(
                work,
                resolution=resolution,
                flavor="igraph",
                n_iterations=2,
                directed=False,
                rng=0,
                key_added="clusters",
            )
        except Exception:
            sc.tl.leiden(
                work,
                resolution=resolution,
                random_state=0,
                key_added="clusters",
            )

    return work


def make_figure(adata, output_path: Path, dpi: int) -> None:
    """Plot the three UMAP panels in a single figure and save it as PNG."""
    umap = np.asarray(adata.obsm["X_umap"])
    clusters = adata.obs["clusters"].astype(str)
    cluster_order = sorted(clusters.unique(), key=lambda value: (len(value), value))
    cluster_codes = pd.Categorical(clusters, categories=cluster_order, ordered=True)
    n_clusters = len(cluster_order)

    fig, axes = plt.subplots(
        1,
        3,
        figsize=(19.5, 6.1),
        constrained_layout=True,
        facecolor="white",
    )

    # Shared UMAP styling.
    for ax in axes:
        ax.set_facecolor("white")
        ax.set_xlabel("UMAP 1", fontsize=11)
        ax.set_ylabel("UMAP 2", fontsize=11)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_color("#BBBBBB")
            spine.set_linewidth(0.8)

    continuous_settings = [
        ("total_counts", axes[0], "viridis"),
        ("n_genes_by_counts", axes[1], "magma"),
    ]
    for column, ax, cmap_name in continuous_settings:
        values = adata.obs[column].to_numpy(dtype=float)
        low, high = np.nanpercentile(values, [1, 99])
        if not np.isfinite(low) or not np.isfinite(high) or low == high:
            low, high = float(np.nanmin(values)), float(np.nanmax(values))
        norm = Normalize(vmin=low, vmax=high)
        scatter = ax.scatter(
            umap[:, 0],
            umap[:, 1],
            c=values,
            cmap=cmap_name,
            norm=norm,
            s=5,
            linewidths=0,
            alpha=0.95,
            rasterized=False,
        )
        ax.set_title(column, fontsize=14, fontweight="bold", pad=12)
        cbar = fig.colorbar(scatter, ax=ax, shrink=0.82, pad=0.025, aspect=28)
        cbar.set_label(column, fontsize=10)
        cbar.ax.tick_params(labelsize=8)
        cbar.outline.set_edgecolor("#BBBBBB")

    # Categorical cluster panel.
    ax = axes[2]
    palette = plt.get_cmap("tab20").colors[:n_clusters]
    if n_clusters > 20:
        palette = plt.get_cmap("turbo")(np.linspace(0.0, 1.0, n_clusters))
    cluster_colors = np.asarray(palette)
    point_colors = cluster_colors[cluster_codes.codes]
    ax.scatter(
        umap[:, 0],
        umap[:, 1],
        c=point_colors,
        s=5,
        linewidths=0,
        alpha=0.95,
        rasterized=False,
    )

    # Label each cluster at its median position on the embedding.
    for code, label in enumerate(cluster_order):
        mask = cluster_codes.codes == code
        center = np.median(umap[mask], axis=0)
        ax.text(
            center[0],
            center[1],
            label,
            ha="center",
            va="center",
            fontsize=8.5,
            fontweight="bold",
            color="#111111",
            bbox=dict(
                boxstyle="round,pad=0.22",
                facecolor="white",
                edgecolor=cluster_colors[code],
                linewidth=1.2,
                alpha=0.88,
            ),
            zorder=5,
        )

    ax.set_title("clusters", fontsize=14, fontweight="bold", pad=12)

    # Legend to the right of the cluster panel.
    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            linestyle="",
            markersize=7,
            markerfacecolor=cluster_colors[i],
            markeredgecolor=cluster_colors[i],
            label=label,
        )
        for i, label in enumerate(cluster_order)
    ]
    ax.legend(
        handles=handles,
        title="Cluster",
        title_fontsize=10,
        fontsize=8.5,
        frameon=False,
        loc="center left",
        bbox_to_anchor=(1.01, 0.5),
        handletextpad=0.6,
        labelspacing=0.75,
        borderaxespad=0.0,
    )

    fig.suptitle(
        "Lymph node UMAP: sequencing depth, detected genes, and clusters",
        fontsize=16,
        fontweight="bold",
        y=1.02,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    args = parse_args()
    import scanpy as sc

    if not args.input.is_file():
        raise FileNotFoundError(f"Input dataset not found: {args.input}")

    adata = sc.read_h5ad(args.input)

    for column in ("total_counts", "n_genes_by_counts"):
        if column not in adata.obs.columns:
            if sparse.issparse(adata.X):
                adata.obs[column] = np.asarray(adata.X.sum(axis=1)).ravel()
            else:
                adata.obs[column] = np.asarray(adata.X.sum(axis=1)).ravel()

    embedded = preprocess_and_embed(
        adata,
        resolution=args.resolution,
        n_pcs=args.n_pcs,
        n_neighbors=args.n_neighbors,
    )

    make_figure(embedded, args.output, dpi=args.dpi)
    print(f"Saved {args.output}")
    print(
        f"Cells: {embedded.n_obs}, HVGs used: {embedded.n_vars}, "
        f"clusters: {embedded.obs['clusters'].nunique()}"
    )


if __name__ == "__main__":
    main()
