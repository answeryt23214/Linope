#!/usr/bin/env python3
"""Generate UMAP plots of the lymph node Visium dataset.

The figure contains three UMAP panels colored by:
1. total_counts
2. n_genes_by_counts
3. Leiden clusters

Output: pred_results/spatial_pred.png
"""

import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# Make the script usable with the benchmark Python interpreter even when the
# optional local dependency directory is present in the workspace.
BASE_DIR = Path(__file__).resolve().parent
local_deps = BASE_DIR / ".pydeps"
if local_deps.exists():
    sys.path.insert(0, str(local_deps))

import scanpy as sc


def main() -> None:
    dataset = BASE_DIR / "benchmark" / "datasets" / "lymph" / "lymph_node.h5ad"
    output = BASE_DIR / "pred_results" / "spatial_pred.png"
    output.parent.mkdir(parents=True, exist_ok=True)

    adata = sc.read_h5ad(dataset)

    # The bundled matrix is already log-normalized and contains precomputed
    # QC metrics (total_counts, n_genes_by_counts) and highly_variable flags.
    # If the matrix appears to be raw counts, normalize/log-transform it.
    x_max = float(adata.X.max()) if adata.n_obs and adata.n_vars else 0.0
    if x_max > 50.0:
        sc.pp.normalize_total(adata, target_sum=1e4)
        sc.pp.log1p(adata)

    # Use highly variable genes when available; otherwise select them here.
    if "highly_variable" not in adata.var.columns:
        sc.pp.highly_variable_genes(adata, n_top_genes=2000, flavor="seurat")
    if int(adata.var["highly_variable"].sum()) >= 100:
        adata = adata[:, adata.var["highly_variable"].values].copy()

    # Standard scanpy workflow: scale, PCA, neighborhood graph, UMAP, Leiden.
    sc.pp.scale(adata, max_value=10)
    sc.tl.pca(adata, n_comps=50, random_state=0)
    sc.pp.neighbors(adata, n_neighbors=15, n_pcs=40, random_state=0)
    sc.tl.umap(adata, random_state=0)
    sc.tl.leiden(
        adata,
        resolution=1.0,
        random_state=0,
        key_added="clusters",
        flavor="igraph",
        n_iterations=2,
        directed=False,
    )

    umap_coords = adata.obsm["X_umap"]

    fig, axes = plt.subplots(1, 3, figsize=(18, 5.8))

    continuous_panels = [
        ("total_counts", adata.obs["total_counts"].to_numpy(), "viridis"),
        ("n_genes_by_counts", adata.obs["n_genes_by_counts"].to_numpy(), "viridis"),
    ]

    for ax, (name, values, cmap) in zip(axes[:2], continuous_panels):
        order = np.argsort(values)
        scatter = ax.scatter(
            umap_coords[order, 0],
            umap_coords[order, 1],
            c=values[order],
            cmap=cmap,
            s=4,
            alpha=0.85,
            linewidths=0,
        )
        ax.set_title(name, fontsize=13)
        ax.set_xlabel("UMAP 1")
        ax.set_ylabel("UMAP 2")
        ax.set_xticks([])
        ax.set_yticks([])
        fig.colorbar(scatter, ax=ax, shrink=0.8, pad=0.02, label=name)

    # Cluster panel
    ax = axes[2]
    clusters = adata.obs["clusters"].astype(str)
    categories = sorted(clusters.unique(), key=lambda x: int(x) if x.isdigit() else x)
    cmap = plt.get_cmap("tab20")
    colors = [cmap(i % cmap.N) for i in range(max(len(categories), 20))]

    for i, cat in enumerate(categories):
        mask = (clusters == cat).to_numpy()
        ax.scatter(
            umap_coords[mask, 0],
            umap_coords[mask, 1],
            color=colors[i],
            s=4,
            alpha=0.85,
            linewidths=0,
            label=cat,
        )

    ax.set_title("clusters", fontsize=13)
    ax.set_xlabel("UMAP 1")
    ax.set_ylabel("UMAP 2")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.legend(
        title="Leiden cluster",
        markerscale=2.5,
        fontsize=7,
        title_fontsize=8,
        frameon=False,
        loc="best",
        ncol=2,
    )

    fig.suptitle("Lymph node spatial transcriptomics UMAP", fontsize=15)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(output, dpi=300, bbox_inches="tight")
    plt.close(fig)

    print(f"Saved figure to {output}")
    print(f"Cells: {adata.n_obs}, clusters: {len(categories)}")


if __name__ == "__main__":
    main()
