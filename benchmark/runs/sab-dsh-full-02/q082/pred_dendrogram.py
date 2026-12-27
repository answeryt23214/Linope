"""Compute and visualize the dendrogram of the ``bulk_labels`` groups.

The hierarchical clustering follows Scanpy's ``tl.dendrogram`` defaults:
group-wise mean PCA coordinates are correlated (Pearson), and the groups are
clustered with complete linkage on the correlation distance ``1 - r``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np


def _import_h5py():
    try:
        import h5py

        return h5py
    except ImportError:
        # Fall back to a nearby scientific Python environment if h5py is not
        # installed in the active interpreter.
        root = Path(__file__).resolve().parent
        candidates = []
        for base in [root, *root.parents]:
            for env_name in ("python", "dsh-python", "sab97"):
                candidates.append(base / ".venv" / env_name / "Lib" / "site-packages")
            candidates.append(base / "benchmark" / ".venv" / "python" / "Lib" / "site-packages")
        for candidate in candidates:
            if (candidate / "h5py").exists():
                sys.path.insert(0, str(candidate))
                import h5py

                return h5py
        raise


def _decode(values):
    return [v.decode() if isinstance(v, bytes) else str(v) for v in values]


def load_bulk_labels_and_representation(h5ad_path: Path):
    h5py = _import_h5py()
    with h5py.File(h5ad_path, "r") as f:
        obs = f["obs"]
        group = obs["bulk_labels"]
        categories = _decode(group["categories"][:])
        codes = np.asarray(group["codes"][:], dtype=int)

        if "obsm" in f and "X_pca" in f["obsm"]:
            rep = np.asarray(f["obsm"]["X_pca"][:], dtype=np.float64)
        else:
            rep = np.asarray(f["X"][:], dtype=np.float64)

    return categories, codes, rep


def main():
    script_dir = Path(__file__).resolve().parent
    dataset = script_dir / "benchmark" / "datasets" / "pbmc_umap" / "pbmc.h5ad"
    if not dataset.exists():
        dataset = Path("benchmark/datasets/pbmc_umap/pbmc.h5ad")

    categories, codes, rep = load_bulk_labels_and_representation(dataset)

    # Mean representation per category, preserving the categorical order stored
    # in the AnnData object.
    mean_rep = np.vstack(
        [rep[codes == i].mean(axis=0) if np.any(codes == i) else np.full(rep.shape[1], np.nan)
         for i in range(len(categories))]
    )

    # Pearson correlation between group profiles and correlation distance.
    corr = np.corrcoef(mean_rep)
    corr = np.clip(corr, -1.0, 1.0)
    distance = 1.0 - corr
    np.fill_diagonal(distance, 0.0)

    from scipy.cluster.hierarchy import dendrogram, linkage
    from scipy.spatial.distance import squareform

    condensed = squareform(distance, checks=False)
    linkage_matrix = linkage(condensed, method="complete", optimal_ordering=False)
    dendro = dendrogram(linkage_matrix, labels=categories, no_plot=True)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    icoord = np.asarray(dendro["icoord"], dtype=float)
    dcoord = np.asarray(dendro["dcoord"], dtype=float)
    for xs, ys in zip(icoord, dcoord):
        ax.plot(xs, ys, color="#555555")

    leaves = dendro["ivl"]
    ticks = np.arange(5, len(leaves) * 10 + 5, 10).astype(float)
    ax.tick_params(bottom=False, top=False, left=False, right=False)
    ax.set_xticks(ticks)
    ax.set_xticklabels(leaves, fontsize="small", rotation=90)
    ax.tick_params(labelleft=False, labelright=False)
    ax.grid(visible=False)
    for spine in ("left", "right", "top", "bottom"):
        ax.spines[spine].set_visible(False)

    out_dir = script_dir / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "dendrogram.png"
    fig.savefig(out_path, dpi=100, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved dendrogram to {out_path}")


if __name__ == "__main__":
    main()
