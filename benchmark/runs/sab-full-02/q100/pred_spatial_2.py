"""Standalone program: spatial visualization of total_counts, n_genes_by_counts and clusters.

Reads benchmark/datasets/lymph/lymph_node.h5ad (via h5py so no scanpy/anndata needed),
computes clusters with a standard normalization -> PCA(SVD) -> KMeans pipeline when no
cluster labels are present, and saves a single figure with three spatial scatter panels
to pred_results/spatial_2_pred.png.
"""
import os
import numpy as np
import h5py
from scipy import sparse
from sklearn.decomposition import TruncatedSVD
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

HERE = os.path.dirname(os.path.abspath(__file__))
DATASET = os.path.join(HERE, "benchmark", "datasets", "lymph", "lymph_node.h5ad")
OUT = os.path.join(HERE, "pred_results", "spatial_2_pred.png")


def _decode(arr):
    return [x.decode("utf-8") if isinstance(x, (bytes, np.bytes_)) else str(x) for x in arr]


def load_h5ad(path):
    with h5py.File(path, "r") as f:
        # obs columns
        obs = {}
        for k in f["obs"].keys():
            if k == "_index":
                continue
            ds = f["obs"][k]
            if isinstance(ds, h5py.Dataset):
                vals = ds[:]
                if vals.dtype.kind in ("S", "O"):
                    vals = _decode(vals)
                obs[k] = vals
        # obsm/spatial
        spatial = np.asarray(f["obsm"]["spatial"][:], dtype=float)
        # X as CSR
        Xg = f["X"]
        shape = tuple(int(s) for s in Xg.attrs["shape"])
        X = sparse.csr_matrix(
            (Xg["data"][:], Xg["indices"][:], Xg["indptr"][:]), shape=shape
        )
    return X, obs, spatial


def compute_clusters(X, n_clusters=8, n_pcs=50, seed=0):
    # library-size normalize to 1e4 and log1p
    X = X.astype(np.float32)
    row_sums = np.asarray(X.sum(axis=1)).ravel()
    row_sums[row_sums == 0] = 1.0
    X = sparse.diags(1e4 / row_sums) @ X
    X = X.tocsr()
    X.data = np.log1p(X.data)

    svd = TruncatedSVD(n_components=n_pcs, random_state=seed)
    emb = svd.fit_transform(X)
    emb = StandardScaler().fit_transform(emb)

    km = KMeans(n_clusters=n_clusters, n_init=10, random_state=seed)
    labels = km.fit_predict(emb)
    return labels


def main():
    X, obs, spatial = load_h5ad(DATASET)
    total_counts = np.asarray(obs["total_counts"], dtype=float)
    n_genes = np.asarray(obs["n_genes_by_counts"], dtype=float)

    # Use existing cluster column if present, otherwise compute clusters
    cluster_col = None
    for key in ("clusters", "cluster", "leiden", "louvain"):
        if key in obs:
            cluster_col = key
            break
    if cluster_col is not None:
        clusters = np.asarray(obs[cluster_col])
    else:
        clusters = compute_clusters(X, n_clusters=8, n_pcs=50, seed=0)

    x, y = spatial[:, 0], spatial[:, 1]

    fig, axes = plt.subplots(1, 3, figsize=(21, 7))

    # 1) total_counts
    s1 = axes[0].scatter(x, y, c=total_counts, cmap="viridis", s=10, linewidths=0)
    axes[0].set_title("total_counts", fontsize=16)
    fig.colorbar(s1, ax=axes[0], shrink=0.75, label="total_counts")

    # 2) n_genes_by_counts
    s2 = axes[1].scatter(x, y, c=n_genes, cmap="magma", s=10, linewidths=0)
    axes[1].set_title("n_genes_by_counts", fontsize=16)
    fig.colorbar(s2, ax=axes[1], shrink=0.75, label="n_genes_by_counts")

    # 3) clusters
    labels = np.asarray(clusters)
    uniq = sorted(set(labels.tolist()), key=lambda v: str(v))
    cmap = plt.get_cmap("tab10")
    color_map = {u: cmap(i % 10) for i, u in enumerate(uniq)}
    colors = [color_map[v] for v in labels]
    axes[2].scatter(x, y, c=colors, s=10, linewidths=0)
    axes[2].set_title("clusters", fontsize=16)
    handles = [
        Line2D([0], [0], marker="o", color="w", markerfacecolor=color_map[u],
               markersize=10, label=str(u))
        for u in uniq
    ]
    axes[2].legend(handles=handles, loc="center left", bbox_to_anchor=(1.0, 0.5),
                   frameon=False, title="cluster")

    for ax in axes:
        ax.set_aspect("equal")
        ax.invert_yaxis()  # image coordinate convention (y increases downwards)
        ax.set_xlabel("spatial x")
        ax.set_ylabel("spatial y")
        ax.set_title(ax.get_title(), fontsize=16)

    fig.suptitle("Lymph node spatial coordinates", fontsize=18)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    fig.savefig(OUT, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print("saved", OUT)


if __name__ == "__main__":
    main()
