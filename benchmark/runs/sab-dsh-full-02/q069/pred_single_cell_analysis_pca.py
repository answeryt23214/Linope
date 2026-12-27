#!/usr/bin/env python3
"""Analyze the HCA heart cell atlas single-cell data with PCA and UMAP.

The program:
  1. loads the 20k-cell heart cell atlas h5ad file,
  2. filters out lowly expressed genes (detected in fewer than 3 cells),
  3. normalizes library sizes / log-transforms expression,
  4. computes the top 30 principal components on the expression data,
  5. builds a kNN graph and a UMAP embedding from those 30 PCs,
  6. saves the UMAP colored by cell type to
     pred_results/hca_cell_type_pca.png.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import eigsh


# ---------------------------------------------------------------------------
# Locate optional HDF5 reader (h5py is present in the benchmark environment)
# ---------------------------------------------------------------------------
def _import_h5py():
    try:
        import h5py  # type: ignore
        return h5py
    except ImportError:
        pass

    here = Path(__file__).resolve().parent
    bases = [here, Path.cwd()]
    for b in list(bases):
        bases.extend(list(b.parents))
    candidates = []
    for base in bases:
        candidates.extend(
            [
                base / ".venv" / "python" / "Lib" / "site-packages",
                base / "benchmark" / ".venv" / "python" / "Lib" / "site-packages",
                base / ".venv" / "Lib" / "site-packages",
            ]
        )
    seen = set()
    for cand in candidates:
        cand = cand.resolve()
        if cand in seen:
            continue
        seen.add(cand)
        if (cand / "h5py").is_dir():
            sys.path.insert(0, str(cand))
            import h5py  # type: ignore
            return h5py
    raise ImportError("h5py is required to read the .h5ad dataset")


h5py = _import_h5py()

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import torch  # noqa: E402


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def _decode(values):
    out = []
    for v in values:
        if isinstance(v, (bytes, np.bytes_)):
            out.append(v.decode("utf-8"))
        else:
            out.append(str(v))
    return out


def load_h5ad(path: Path):
    """Read X (CSR), cell type labels, and the cell-type palette."""
    with h5py.File(path, "r") as f:
        xg = f["X"]
        shape = tuple(int(s) for s in xg.attrs["shape"])
        data = xg["data"][:].astype(np.float32, copy=False)
        indices = xg["indices"][:].astype(np.int32, copy=False)
        indptr = xg["indptr"][:].astype(np.int64, copy=False)
        X = sp.csr_matrix((data, indices, indptr), shape=shape)

        obs = f["obs"]
        cell_type_codes = obs["cell_type"][:].astype(np.int64, copy=False)
        categories = _decode(f["obs/__categories/cell_type"][:])

        colors = None
        if "uns" in f and "cell_type_colors" in f["uns"]:
            colors = _decode(f["uns/cell_type_colors"][:])

        # Make sure X is canonical CSR before filtering/arithmetic.
        X.sum_duplicates()
        X.sort_indices()

    return X, categories, cell_type_codes, colors


# ---------------------------------------------------------------------------
# Preprocessing and PCA
# ---------------------------------------------------------------------------
def filter_lowly_expressed_genes(X: sp.csr_matrix, min_cells: int = 3):
    """Keep genes detected (non-zero) in at least `min_cells` cells."""
    gene_cell_counts = np.bincount(X.indices, minlength=X.shape[1])
    keep = gene_cell_counts >= min_cells
    X = X[:, keep].tocsr()
    return X, int(keep.sum()), int((~keep).sum())


def normalize_and_log(X: sp.csr_matrix, target_sum: float = 1e4):
    """Library-size normalize each cell and apply log1p on the sparse matrix."""
    X = X.astype(np.float32, copy=True)
    row_sums = np.asarray(X.sum(axis=1), dtype=np.float32).ravel()
    scale = np.where(row_sums > 0, target_sum / np.maximum(row_sums, 1e-12), 0.0)
    row_lengths = np.diff(X.indptr)
    X.data *= np.repeat(scale, row_lengths)
    np.log1p(X.data, out=X.data)
    return X


def pca_sparse_centered(
    X: sp.csr_matrix,
    n_components: int = 30,
    n_oversamples: int = 10,
    n_iter: int = 3,
    random_state: int = 0,
):
    """Randomized PCA (mean-centered) directly on a sparse expression matrix.

    Computes the leading singular triplets of X - 1*mu^T using only sparse
    matrix products, avoiding a multi-gigabyte dense copy of the matrix.
    Returns the cell scores (n_cells x n_components).
    """
    n, p = X.shape
    rng = np.random.default_rng(random_state)
    X = X.astype(np.float32, copy=False)
    mu = np.asarray(X.mean(axis=0), dtype=np.float32).ravel()
    l = min(n_components + n_oversamples, n, p)

    def center_matmul(V):  # (X - 1 mu^T) @ V, V: p x l
        out = X @ V
        out -= (mu @ V)[None, :]
        return out

    def center_rmatmul(U):  # (X - 1 mu^T)^T @ U, U: n x l
        out = X.T @ U
        out -= np.outer(mu, U.sum(axis=0))
        return out

    Omega = rng.standard_normal((p, l), dtype=np.float32)
    Y = center_matmul(Omega)
    Q, _ = np.linalg.qr(Y, mode="reduced")

    for _ in range(n_iter):
        Z = center_rmatmul(Q)
        Q, _ = np.linalg.qr(center_matmul(Z), mode="reduced")

    # B = Q^T (X - 1 mu^T), shape l x p
    B = center_rmatmul(Q).T
    Uhat, S, _ = np.linalg.svd(B, full_matrices=False)
    scores = Q @ (Uhat * S[None, :])
    return scores[:, :n_components].astype(np.float32)


# ---------------------------------------------------------------------------
# UMAP construction: kNN fuzzy graph + layout optimization
# ---------------------------------------------------------------------------
def knn_from_embedding(X: np.ndarray, n_neighbors: int = 15, batch_size: int = 1024):
    """Exact Euclidean kNN search using PyTorch in chunks (includes self)."""
    Xt = torch.from_numpy(np.ascontiguousarray(X, dtype=np.float32))
    n = Xt.shape[0]
    all_dist = np.empty((n, n_neighbors), dtype=np.float32)
    all_ind = np.empty((n, n_neighbors), dtype=np.int64)
    for start in range(0, n, batch_size):
        end = min(start + batch_size, n)
        d = torch.cdist(Xt[start:end], Xt)
        vals, idx = torch.topk(d, k=n_neighbors, largest=False, dim=1)
        all_dist[start:end] = vals.numpy()
        all_ind[start:end] = idx.numpy()
    return all_dist, all_ind


def fuzzy_simplicial_set(dist: np.ndarray, ind: np.ndarray, n_neighbors: int = 15):
    """Construct the symmetric fuzzy graph used by UMAP."""
    n = dist.shape[0]
    target = np.log2(float(n_neighbors))

    # rho: distance to the closest neighbour other than the point itself.
    is_self_first = ind[:, 0] == np.arange(n)
    rho = np.where(is_self_first, dist[:, 1], dist[:, 0]).astype(np.float64)
    dist64 = dist.astype(np.float64)

    lo = np.zeros(n, dtype=np.float64)
    hi = np.full(n, 1e6, dtype=np.float64)
    sigma = np.ones(n, dtype=np.float64)
    delta = np.maximum(dist64 - rho[:, None], 0.0)

    for _ in range(64):
        mid = 0.5 * (lo + hi)
        val = np.exp(-delta / mid[:, None]).sum(axis=1)
        too_big = val > target
        hi = np.where(too_big, mid, hi)
        lo = np.where(too_big, lo, mid)
        sigma = np.where(too_big, mid, sigma)

    sigma = np.maximum(sigma, 1e-8)
    weights = np.exp(-delta / sigma[:, None]).astype(np.float32)
    # Self-edges carry weight 1 in the fuzzy set, but do not affect layout.
    rows = np.repeat(np.arange(n, dtype=np.int64), n_neighbors)
    cols = ind.reshape(-1).astype(np.int64)
    A = sp.csr_matrix((weights.reshape(-1), (rows, cols)), shape=(n, n))
    A.sum_duplicates()
    W = A + A.T - A.multiply(A.T)
    W.eliminate_zeros()
    W = W.tocsr()
    return W


def spectral_layout(W: sp.csr_matrix, dim: int = 2, random_state: int = 0):
    """Spectral initialization of the UMAP layout from the fuzzy graph."""
    n = W.shape[0]
    deg = np.asarray(W.sum(axis=1)).ravel()
    deg = np.maximum(deg, 1e-8)
    inv_sqrt = sp.diags(1.0 / np.sqrt(deg))
    S = (inv_sqrt @ W @ inv_sqrt).tocsr()
    try:
        v0 = np.random.default_rng(random_state).standard_normal(n)
        vals, vecs = eigsh(S, k=dim + 1, which="LA", tol=1e-4, maxiter=1000, v0=v0)
        order = np.argsort(vals)[::-1]
        vecs = vecs[:, order[1 : dim + 1]]
        coords = vecs * (10.0 / max(np.max(np.abs(vecs)), 1e-8))
        # tiny deterministic jitter avoids exactly overlapping points
        coords += np.random.default_rng(random_state).normal(0, 1e-4, coords.shape)
    except Exception:
        coords = np.random.default_rng(random_state).normal(0, 1.0, (n, dim)) * 5.0
    return coords.astype(np.float32)


def umap_layout(
    X_pca: np.ndarray,
    n_neighbors: int = 15,
    n_epochs: int = 250,
    learning_rate: float = 0.02,
    negative_sample_rate: int = 5,
    random_state: int = 42,
):
    """Compute a 2-D UMAP-style embedding from PCA coordinates."""
    torch.manual_seed(random_state)
    np.random.seed(random_state)
    torch.set_num_threads(max(1, min(8, os.cpu_count() or 1)))

    dist, ind = knn_from_embedding(X_pca, n_neighbors=n_neighbors)
    W = fuzzy_simplicial_set(dist, ind, n_neighbors=n_neighbors)

    coo = W.tocoo()
    mask = coo.row < coo.col
    head = coo.row[mask].astype(np.int64)
    tail = coo.col[mask].astype(np.int64)
    weights = (2.0 * coo.data[mask]).astype(np.float32)
    weights = np.clip(weights, 1e-4, 1.0)

    init = spectral_layout(W, dim=2, random_state=random_state)
    Y = torch.tensor(init, dtype=torch.float32, requires_grad=True)

    head_t = torch.from_numpy(head)
    tail_t = torch.from_numpy(tail)
    w_t = torch.from_numpy(weights)
    n = Y.shape[0]
    m = head.shape[0]

    # UMAP curve parameters for min_dist=0.1, spread=1.0
    a = 1.576943460405378
    b = 0.8950608781227859
    eps = 1e-6
    opt = torch.optim.Adam([Y], lr=learning_rate)

    for epoch in range(n_epochs):
        opt.zero_grad()

        diff = Y[head_t] - Y[tail_t]
        d2 = (diff * diff).sum(dim=1).clamp_min(1e-12)
        d2b = torch.pow(d2, b)
        v_pos = 1.0 / (1.0 + a * d2b)
        loss_attr = -(w_t * torch.log(v_pos.clamp_min(eps))).mean()

        # Negative sampling for the repulsive (cross-entropy) term.
        neg = torch.randint(0, n, (m, negative_sample_rate), dtype=torch.long)
        diff_neg = Y[head_t][:, None, :] - Y[neg]
        d2_neg = (diff_neg * diff_neg).sum(dim=2).clamp_min(1e-12)
        v_neg = 1.0 / (1.0 + a * torch.pow(d2_neg, b))
        loss_neg = -torch.log((1.0 - v_neg).clamp_min(eps)).sum(dim=1).mean()

        loss = loss_attr + 0.5 * loss_neg
        loss.backward()
        opt.step()

        if epoch == int(0.7 * n_epochs):
            for group in opt.param_groups:
                group["lr"] = learning_rate * 0.5

    with torch.no_grad():
        emb = Y.detach().cpu().numpy().astype(np.float64)

    # Center the embedding around the origin.
    emb -= emb.mean(axis=0, keepdims=True)
    return emb


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------
def plot_umap(emb, categories, codes, colors, out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    n_cats = len(categories)
    if not colors or len(colors) != n_cats:
        palette = plt.get_cmap("tab20").colors
        colors = [palette[i % len(palette)] for i in range(n_cats)]

    fig, ax = plt.subplots(figsize=(11, 8), dpi=180)
    for idx, label in enumerate(categories):
        m = codes == idx
        if not np.any(m):
            continue
        ax.scatter(
            emb[m, 0],
            emb[m, 1],
            s=2.0,
            c=colors[idx],
            label=f"{label} ({int(m.sum())})",
            alpha=0.75,
            linewidths=0,
            rasterized=True,
        )
    ax.set_title("HCA heart cell atlas UMAP (top 30 PCs)", fontsize=13)
    ax.set_xlabel("UMAP1")
    ax.set_ylabel("UMAP2")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    ax.legend(
        title="Cell type",
        loc="center left",
        bbox_to_anchor=(1.01, 0.5),
        frameon=False,
        markerscale=3.0,
        fontsize=8,
    )
    fig.tight_layout()
    fig.savefig(out_path, dpi=180, bbox_inches="tight")
    plt.close(fig)


def main():
    t0 = time.time()
    script_dir = Path(__file__).resolve().parent

    dataset_path = script_dir / "benchmark" / "datasets" / "hca" / "hca_subsampled_20k.h5ad"
    if not dataset_path.exists():
        alternate = Path("benchmark/datasets/hca/hca_subsampled_20k.h5ad")
        if alternate.exists():
            dataset_path = alternate.resolve()
        else:
            raise FileNotFoundError(f"Could not find dataset at {dataset_path}")

    out_path = script_dir / "pred_results" / "hca_cell_type_pca.png"

    print(f"[1/5] Loading {dataset_path} ...", flush=True)
    X, categories, codes, colors = load_h5ad(dataset_path)
    print(f"      raw matrix: {X.shape[0]} cells x {X.shape[1]} genes", flush=True)

    print("[2/5] Filtering lowly expressed genes (min_cells=3) ...", flush=True)
    X, kept, removed = filter_lowly_expressed_genes(X, min_cells=3)
    print(f"      kept {kept} genes, removed {removed}", flush=True)

    print("      normalizing total counts and log1p ...", flush=True)
    X = normalize_and_log(X)

    print("[3/5] Computing top 30 PCA components ...", flush=True)
    X_pca = pca_sparse_centered(X, n_components=30, random_state=0)
    print(f"      PCA scores shape: {X_pca.shape} ({time.time() - t0:.1f}s)", flush=True)

    print("[4/5] Building neighbor graph and UMAP embedding ...", flush=True)
    emb = umap_layout(X_pca, n_neighbors=15, n_epochs=250, learning_rate=0.02)
    print(f"      embedding shape: {emb.shape} ({time.time() - t0:.1f}s)", flush=True)

    print(f"[5/5] Saving UMAP plot to {out_path} ...", flush=True)
    plot_umap(emb, categories, codes, colors, out_path)
    print(f"Done in {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
