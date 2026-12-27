#!/usr/bin/env python3
"""Cluster the preprocessed PBMC68k dataset with Leiden and plot UMAP clusters."""

from pathlib import Path
import sys

# Use dependencies bundled in the workspace when the global environment
# does not provide scanpy/leidenalg.
ROOT = Path(__file__).resolve().parent
LOCAL_DEPS = ROOT / ".deps"
if LOCAL_DEPS.is_dir():
    sys.path.insert(0, str(LOCAL_DEPS))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import scanpy as sc


def find_dataset() -> Path:
    """Locate the PBMC68k reduced H5AD file."""
    candidates = [
        ROOT / "benchmark" / "datasets" / "pbmc68k" / "pbmc68k_reduced.h5ad",
        ROOT / "benchmark" / "datasets" / "pbmc68k" / "pbmc68k" / "pbmc68k_reduced.h5ad",
        Path("benchmark/datasets/pbmc68k/pbmc68k_reduced.h5ad"),
        Path("benchmark/datasets/pbmc68k/pbmc68k/pbmc68k_reduced.h5ad"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Could not find pbmc68k_reduced.h5ad")


def main() -> None:
    data_path = find_dataset()
    adata = sc.read_h5ad(data_path)
    print(f"Loaded {adata.n_obs} cells x {adata.n_vars} genes from {data_path}")

    # The dataset already contains a precomputed neighbor graph and UMAP
    # embedding. Compute neighbors only if the graph is unavailable.
    if "connectivities" not in adata.obsp or "distances" not in adata.obsp:
        rep = "X_pca" if "X_pca" in adata.obsm else None
        sc.pp.neighbors(adata, use_rep=rep)

    # Leiden community detection at the standard resolution.
    sc.tl.leiden(
        adata,
        resolution=1.0,
        random_state=0,
        key_added="leiden",
        flavor="leidenalg",
    )

    if "X_umap" not in adata.obsm:
        if "X_pca" not in adata.obsm:
            sc.pp.pca(adata, n_comps=50, random_state=0)
        sc.tl.umap(adata, random_state=0)

    clusters = adata.obs["leiden"].astype(str).to_numpy()
    coords = np.asarray(adata.obsm["X_umap"])
    cluster_names = sorted(
        np.unique(clusters),
        key=lambda x: (0, int(x)) if x.isdigit() else (1, x),
    )
    counts = {name: int(np.sum(clusters == name)) for name in cluster_names}
    print(f"Leiden clusters ({len(cluster_names)}): {counts}")

    # Visualize the Leiden clusters on the precomputed UMAP embedding.
    fig, ax = plt.subplots(figsize=(9.5, 7.0))
    cmap = plt.get_cmap("tab20")
    for idx, name in enumerate(cluster_names):
        mask = clusters == name
        ax.scatter(
            coords[mask, 0],
            coords[mask, 1],
            s=22,
            color=cmap(idx % 20),
            label=f"{name} (n={counts[name]})",
            alpha=0.85,
            linewidths=0,
            rasterized=False,
        )

    ax.set_title(
        f"PBMC68k UMAP with Leiden clustering\n"
        f"{adata.n_obs} cells, {adata.n_vars} highly variable genes, "
        f"{len(cluster_names)} clusters (resolution=1.0)",
        fontsize=13,
    )
    ax.set_xlabel("UMAP 1", fontsize=11)
    ax.set_ylabel("UMAP 2", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(alpha=0.15, linestyle="--", linewidth=0.5)
    ax.legend(
        title="Leiden cluster",
        loc="upper left",
        bbox_to_anchor=(1.02, 1.0),
        frameon=False,
        fontsize=9,
        title_fontsize=10,
        markerscale=1.4,
        handletextpad=0.3,
    )
    fig.tight_layout()

    out_path = ROOT / "pred_results" / "scatter_pred.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved figure to {out_path}")


if __name__ == "__main__":
    main()
