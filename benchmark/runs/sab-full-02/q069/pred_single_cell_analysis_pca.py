#!/usr/bin/env python3
"""Single-cell analysis of the heart cell atlas (HCA) dataset.

The task: for the cell samples in the HCA dataset, filter out lowly expressed
genes, then plot the UMAP of the expression data computed from the top 30 PCA
components, coloured by cell type, and save it as
``pred_results/hca_cell_type_pca.png``.

The full scanpy / umap-learn stack is *not* available in this environment, so
this standalone program re-implements the canonical scanpy pipeline with only
numpy + scipy + scikit-learn + h5py + matplotlib:

    1. read the ``.h5ad`` file directly with h5py (no anndata needed)
    2. ``sc.pp.filter_genes(min_cells=3)``      -> drop lowly expressed genes
    3. ``sc.pp.normalize_total(1e4)`` + ``sc.pp.log1p``
    4. PCA (30 components) on the log-normalised expression matrix
       (randomised SVD with implicit centring of the sparse matrix)
    5. kNN graph (k = 15) on the 30 PCA components + fuzzy simplicial set
    6. UMAP embedding of that graph (spectral init + SGD on the UMAP
       cross-entropy, min_dist = 0.5, spread = 1.0, 200 epochs)
    7. UMAP scatter plot coloured by ``cell_type``

Usage:  python pred_single_cell_analysis_pca.py
"""

from __future__ import annotations

import os
import time

import numpy as np
import h5py
from scipy import sparse
from scipy.sparse.linalg import eigsh
from scipy.optimize import curve_fit

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(HERE, "benchmark", "datasets", "hca", "hca_subsampled_20k.h5ad")
OUT_PATH = os.path.join(HERE, "pred_results", "hca_cell_type_pca.png")

COLOR_KEY = "cell_type"      # obs column used for colouring
RANDOM_STATE = 0

MIN_CELLS = 3                # sc.pp.filter_genes(min_cells=3)
TARGET_SUM = 1e4             # sc.pp.normalize_total(target_sum=1e4)
N_PCS = 30                   # "top 30 PCA components"

N_NEIGHBORS = 15             # sc.pp.neighbors(n_neighbors=15)
MIN_DIST = 0.5               # scanpy sc.tl.umap default
SPREAD = 1.0
N_EPOCHS = 200               # umap default for n_obs > 10k
NEG_SAMPLE_RATE = 5
REPULSION_GAMMA = 1.0


def log(msg: str, t0: float | None = None) -> None:
    stamp = time.strftime("%H:%M:%S")
    if t0 is None:
        print(f"[{stamp}] {msg}", flush=True)
    else:
        print(f"[{stamp}] {msg} ({time.time() - t0:.1f}s)", flush=True)


# --------------------------------------------------------------------------- #
# 1. reading the .h5ad file
# --------------------------------------------------------------------------- #
def _decode(values) -> list[str]:
    out = []
    for v in values:
        if isinstance(v, (bytes, np.bytes_)):
            out.append(v.decode("utf-8"))
        else:
            out.append(str(v))
    return out


def load_h5ad(path: str):
    """Read a scanpy .h5ad file (sparse CSR X + categorical obs column)."""
    with h5py.File(path, "r") as f:
        grp = f["X"]
        shape = tuple(int(s) for s in grp.attrs["shape"])
        X = sparse.csr_matrix(
            (grp["data"][:], grp["indices"][:], grp["indptr"][:]),
            shape=shape,
            dtype=np.float32,
        )
        var_names = _decode(f["var"]["_index"][:])
        obs_names = _decode(f["obs"]["_index"][:])

        obs = f["obs"]
        node = obs[COLOR_KEY]
        if isinstance(node, h5py.Group):           # categorical written with categories inside
            cats = _decode(node["categories"][:])
            codes = node["codes"][:]
        else:                                       # standard anndata layout
            cats = _decode(f["obs"]["__categories"][COLOR_KEY][:])
            codes = node[:]

        labels = np.array(cats, dtype=object)[codes]

        colors = None
        if "uns" in f and f"{COLOR_KEY}_colors" in f["uns"]:
            colors = _decode(f["uns"][f"{COLOR_KEY}_colors"][:])

    return X, var_names, obs_names, labels, cats, colors


# --------------------------------------------------------------------------- #
# 2. filtering + normalisation
# --------------------------------------------------------------------------- #
def filter_lowly_expressed_genes(X: sparse.csr_matrix, min_cells: int = MIN_CELLS):
    """sc.pp.filter_genes(adata, min_cells=min_cells) -> keep genes in >= min_cells cells."""
    Xc = X.tocsc()
    n_cells_per_gene = np.diff(Xc.indptr)
    keep = n_cells_per_gene >= min_cells
    return X[:, keep].tocsr(), keep


def normalize_total(X: sparse.csr_matrix, target_sum: float = TARGET_SUM):
    """sc.pp.normalize_total: scale each cell to target_sum counts."""
    assert sparse.isspmatrix_csr(X)
    totals = np.asarray(X.sum(axis=1)).ravel().astype(np.float64)
    scale = np.divide(target_sum, totals, out=np.zeros_like(totals), where=totals > 0)
    row_nnz = np.diff(X.indptr)
    X = X.copy()
    X.data = (X.data * np.repeat(scale, row_nnz)).astype(np.float32)
    return X


def log1p(X: sparse.csr_matrix):
    """sc.pp.log1p: natural log of (1 + x) on the non-zero entries."""
    X = X.copy()
    X.data = np.log1p(X.data).astype(np.float32)
    return X


# --------------------------------------------------------------------------- #
# 3. PCA on the (centred) sparse expression matrix -- randomised SVD
# --------------------------------------------------------------------------- #
def pca_sparse(
    X: sparse.csr_matrix,
    n_components: int = N_PCS,
    n_oversamples: int = 10,
    n_iter: int = 4,
    random_state: int = RANDOM_STATE,
):
    """Randomised PCA of a sparse matrix using implicit centring.

    X_c = X - 1 * mu^T is never materialised: products with X_c and X_c^T are
    computed from products with the sparse X plus low-rank corrections.
    Returns (scores, components, singular_values).
    """
    n, p = X.shape
    mu = np.asarray(X.mean(axis=0)).ravel().astype(np.float64)
    rng = np.random.RandomState(random_state)
    k = int(min(n_components + n_oversamples, min(n, p)))

    def xc_mat(mat):        # (X - 1 mu^T) @ mat
        return np.asarray(X.dot(mat)) - np.outer(np.ones(n), mu.dot(mat))

    def xct_mat(mat):       # (X - 1 mu^T)^T @ mat
        return np.asarray(X.T.dot(mat)) - np.outer(mu, mat.sum(axis=0))

    # randomised range finder with power iterations
    omega = rng.normal(size=(p, k))
    Y = xc_mat(omega)
    Q, _ = np.linalg.qr(Y)
    for _ in range(n_iter):
        Z = xct_mat(Q)
        Z, _ = np.linalg.qr(Z)
        Y = xc_mat(Z)
        Q, _ = np.linalg.qr(Y)

    # B = Q^T X_c  (k x p) -> small SVD gives the right singular vectors
    B = np.asarray(X.T.dot(Q)).T - np.outer(Q.sum(axis=0), mu)
    Ub, s, Vt = np.linalg.svd(B, full_matrices=False)

    scores = (Q.dot(Ub)[:, :n_components] * s[:n_components]).astype(np.float32)
    components = Vt[:n_components].astype(np.float32)
    return scores, components, s[:n_components]


# --------------------------------------------------------------------------- #
# 4. exact kNN in PCA space (chunked BLAS)
# --------------------------------------------------------------------------- #
def compute_knn(scores: np.ndarray, n_neighbors: int = N_NEIGHBORS, chunk: int = 2000):
    """Brute-force Euclidean kNN including the point itself as first neighbour."""
    n = scores.shape[0]
    sq = np.einsum("ij,ij->i", scores, scores)
    k = n_neighbors + 1
    all_idx = np.empty((n, k), dtype=np.int64)
    all_dist = np.empty((n, k), dtype=np.float32)
    scores_t = np.ascontiguousarray(scores.T)
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        d2 = (sq[start:end, None] + sq[None, :] - 2.0 * (scores[start:end] @ scores_t)).astype(
            np.float32
        )
        np.maximum(d2, 0.0, out=d2)
        part = np.argpartition(d2, k - 1, axis=1)[:, :k]
        part_d = np.take_along_axis(d2, part, axis=1)
        order = np.argsort(part_d, axis=1)
        all_idx[start:end] = np.take_along_axis(part, order, axis=1)
        all_dist[start:end] = np.sqrt(np.take_along_axis(part_d, order, axis=1))
    return all_dist, all_idx


# --------------------------------------------------------------------------- #
# 5. fuzzy simplicial set (UMAP neighbourhood graph)
# --------------------------------------------------------------------------- #
def smooth_knn_dist(distances: np.ndarray, n_neighbors: int, bandwidth: float = 1.0,
                    n_iter: int = 64):
    """Per-point sigma from binary search (umap.umap_.smooth_knn_dist).

    ``distances``: (n, n_neighbors) sorted distances to the nearest neighbours
    (self excluded).  Returns smooth distances (rho) and sigmas.
    """
    target = np.log2(n_neighbors) * bandwidth
    n = distances.shape[0]
    rho = distances[:, 0].astype(np.float64).copy()
    lo = np.zeros(n, dtype=np.float64)
    hi = np.full(n, np.inf, dtype=np.float64)
    mid = np.ones(n, dtype=np.float64)

    d = distances[:, 1:].astype(np.float64)
    for _ in range(n_iter):
        shifted = d - rho[:, None]
        psum = np.sum(np.where(shifted > 0.0, np.exp(-np.maximum(shifted, 0.0) / mid[:, None]), 1.0),
                      axis=1)
        too_high = psum > target
        hi = np.where(too_high, mid, hi)
        lo = np.where(too_high, lo, mid)
        mid = np.where(np.isinf(hi), mid * 2.0, (lo + hi) / 2.0)
    sigma = mid
    return rho, sigma


def fuzzy_simplicial_set(distances, indices, rho, sigma, n_neighbors):
    """Membership strengths + probabilistic t-conorm symmetrisation."""
    n = distances.shape[0]
    rows = np.repeat(np.arange(n), n_neighbors)
    cols = indices[:, 1:].ravel()                       # drop the self neighbour
    d = distances[:, 1:].astype(np.float64) - rho[:, None]
    vals = np.exp(-np.maximum(d, 0.0) / sigma[:, None])
    W = sparse.coo_matrix((vals.ravel(), (rows, cols)), shape=(n, n)).tocsr()
    W.sum_duplicates()
    P = (W + W.T - W.multiply(W.T)).tocsr()             # fuzzy union
    P.eliminate_zeros()
    return P


# --------------------------------------------------------------------------- #
# 6. UMAP embedding
# --------------------------------------------------------------------------- #
def fit_ab_params(spread: float = SPREAD, min_dist: float = MIN_DIST):
    """Fit a, b of the UMAP output kernel 1 / (1 + a x^(2b))."""

    def curve(x, a, b):
        return 1.0 / (1.0 + a * np.power(x, 2.0 * b))

    xv = np.linspace(0.0, spread * 3.0, 300)[1:]
    yv = np.where(xv < min_dist, 1.0, np.exp(-(xv - min_dist) / spread))
    (a, b), _ = curve_fit(curve, xv, yv, p0=(1.5, 0.9), maxfev=10000)
    return float(a), float(b)


def spectral_layout(P: sparse.csr_matrix, dim: int = 2, random_state: int = RANDOM_STATE):
    """Spectral initialisation from the normalised graph Laplacian."""
    n = P.shape[0]
    deg = np.asarray(P.sum(axis=1)).ravel()
    deg[deg <= 0] = 1.0
    d_inv_sqrt = sparse.diags(1.0 / np.sqrt(deg))
    A = (d_inv_sqrt @ P @ d_inv_sqrt).astype(np.float32)
    v0 = np.random.RandomState(random_state).uniform(-1.0, 1.0, size=n).astype(np.float32)
    vals, vecs = eigsh(A, k=dim + 1, which="LA", tol=1e-4, maxiter=5000, v0=v0)
    order = np.argsort(vals)[::-1]
    vecs = vecs[:, order][:, 1:dim + 1]                 # drop the trivial eigenvector
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    emb = vecs / norms * 10.0
    rng = np.random.RandomState(random_state)
    emb = emb + rng.normal(scale=1e-4, size=emb.shape) * 10.0
    return emb.astype(np.float32)


def umap_sgd(P: sparse.csr_matrix, init: np.ndarray, a: float, b: float,
             n_epochs: int = N_EPOCHS, neg_sample_rate: int = NEG_SAMPLE_RATE,
             gamma: float = REPULSION_GAMMA, random_state: int = RANDOM_STATE,
             chunk: int = 100000):
    """Optimise the UMAP embedding with attractive/repulsive SGD (vectorised)."""
    coo = P.tocoo()
    edges_i = coo.row.astype(np.int64)
    edges_j = coo.col.astype(np.int64)
    edges_w = coo.data.astype(np.float32)
    n_edges = edges_i.shape[0]
    n = init.shape[0]

    rng = np.random.RandomState(random_state)
    emb = init.astype(np.float32).copy()
    a = np.float32(a)
    b = np.float32(b)

    for epoch in range(n_epochs):
        alpha = np.float32(1.0 - epoch / n_epochs)
        perm = rng.permutation(n_edges)
        for start in range(0, n_edges, chunk):
            idx = perm[start:start + chunk]
            i = edges_i[idx]
            j = edges_j[idx]
            w = edges_w[idx]

            # ---- attraction ------------------------------------------------
            diff = emb[i] - emb[j]
            d2 = np.einsum("ij,ij->i", diff, diff)
            d2c = np.maximum(d2, 1e-12)
            grad_coeff = (-2.0 * a * b * np.power(d2c, b - 1.0)) / (a * np.power(d2c, b) + 1.0)
            grad_coeff = np.where(d2 > 0.0, grad_coeff, 0.0)
            grad = np.clip(grad_coeff[:, None] * diff, -4.0, 4.0)
            grad = grad * w[:, None] * alpha
            emb[:, 0] += np.bincount(i, weights=grad[:, 0], minlength=n).astype(np.float32)
            emb[:, 1] += np.bincount(i, weights=grad[:, 1], minlength=n).astype(np.float32)
            emb[:, 0] -= np.bincount(j, weights=grad[:, 0], minlength=n).astype(np.float32)
            emb[:, 1] -= np.bincount(j, weights=grad[:, 1], minlength=n).astype(np.float32)

            # ---- repulsion (negative sampling) -----------------------------
            head = np.repeat(np.arange(i.shape[0], dtype=np.int64), neg_sample_rate)
            hi = i[head]
            neg = rng.randint(0, n, size=head.shape[0])
            diff2 = emb[hi] - emb[neg]
            d2n = np.einsum("ij,ij->i", diff2, diff2)
            grad_coeff2 = (2.0 * gamma * b) / ((0.001 + d2n) * (a * np.power(d2n, b) + 1.0))
            grad2 = np.clip(grad_coeff2[:, None] * diff2, -4.0, 4.0) * alpha
            emb[:, 0] += np.bincount(hi, weights=grad2[:, 0], minlength=n).astype(np.float32)
            emb[:, 1] += np.bincount(hi, weights=grad2[:, 1], minlength=n).astype(np.float32)

        if (epoch + 1) % 25 == 0:
            log(f"  UMAP epoch {epoch + 1}/{n_epochs}")

    return emb


# --------------------------------------------------------------------------- #
# 7. plotting
# --------------------------------------------------------------------------- #
def plot_umap(emb: np.ndarray, labels: np.ndarray, categories: list[str],
              colors: list[str] | None, out_path: str):
    if colors is None or len(colors) != len(categories):
        cmap = plt.get_cmap("tab20")
        colors = ["#%02x%02x%02x" % tuple(int(255 * c) for c in cmap(i)[:3])
                  for i in range(len(categories))]
    palette = dict(zip(categories, colors))
    fallback = plt.get_cmap("tab20")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fig, ax = plt.subplots(figsize=(8.0, 6.5))
    for k, cat in enumerate(categories):
        mask = labels == cat
        if not mask.any():
            continue
        ax.scatter(
            emb[mask, 0], emb[mask, 1],
            s=3.0,
            c=palette.get(cat, "#%02x%02x%02x" % tuple(int(255 * c) for c in fallback(k)[:3])),
            label=cat,
            linewidths=0,
            alpha=0.9,
        )

    # robust axis limits: a handful of stray points should not squash the layout
    for axis, setter in ((0, ax.set_xlim), (1, ax.set_ylim)):
        lo, hi = np.percentile(emb[:, axis], [0.1, 99.9])
        pad = 0.08 * max(hi - lo, 1e-6)
        setter(lo - pad, hi + pad)

    ax.set_xlabel("UMAP1")
    ax.set_ylabel("UMAP2")
    ax.set_title("HCA cell types — UMAP on top 30 PCA components")
    ax.legend(
        loc="center left", bbox_to_anchor=(1.01, 0.5), frameon=False,
        markerscale=4.0, fontsize=8, title="cell_type", title_fontsize=9,
    )
    fig.tight_layout()
    fig.savefig(out_path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    log(f"Figure saved to {out_path}")


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    log(f"Reading {DATA_PATH}")
    X, var_names, obs_names, labels, categories, colors = load_h5ad(DATA_PATH)
    n_cells, n_genes = X.shape
    log(f"Loaded {n_cells} cells x {n_genes} genes (started {time.time() - t0:.1f}s ago)")

    t = time.time()
    X, keep = filter_lowly_expressed_genes(X, min_cells=MIN_CELLS)
    log(f"Gene filtering (expressed in >= {MIN_CELLS} cells): "
        f"{n_genes} -> {int(keep.sum())} genes", t)

    t = time.time()
    X = normalize_total(X, target_sum=TARGET_SUM)
    X = log1p(X)
    log("Normalised total counts (1e4) and log1p-transformed", t)

    t = time.time()
    scores, components, svals = pca_sparse(X, n_components=N_PCS, random_state=RANDOM_STATE)
    log(f"PCA: {N_PCS} components on expression data "
        f"(explained variance of PC1..PC30 = "
        f"{(svals ** 2).sum() / max(np.asarray(X.multiply(X).sum()), 1.0):.3f})", t)

    t = time.time()
    dist, idx = compute_knn(scores, n_neighbors=N_NEIGHBORS)
    rho, sigma = smooth_knn_dist(dist[:, 1:].astype(np.float64), N_NEIGHBORS)
    P = fuzzy_simplicial_set(dist, idx, rho, sigma, N_NEIGHBORS)
    log(f"kNN graph ({N_NEIGHBORS} neighbours) built: {P.nnz} directed edges", t)

    t = time.time()
    a, b = fit_ab_params(SPREAD, MIN_DIST)
    log(f"UMAP kernel parameters: a={a:.4f}, b={b:.4f} (min_dist={MIN_DIST}, spread={SPREAD})", t)

    t = time.time()
    try:
        init = spectral_layout(P, dim=2, random_state=RANDOM_STATE)
        log("Spectral initialisation done", t)
    except Exception as exc:                                  # pragma: no cover
        log(f"Spectral init failed ({exc}); using random initialisation")
        rng = np.random.RandomState(RANDOM_STATE)
        init = (rng.normal(scale=10.0, size=(P.shape[0], 2))).astype(np.float32)

    t = time.time()
    log("Optimising UMAP embedding ...")
    emb = umap_sgd(P, init, a, b, n_epochs=N_EPOCHS,
                   neg_sample_rate=NEG_SAMPLE_RATE, gamma=REPULSION_GAMMA,
                   random_state=RANDOM_STATE)
    log("UMAP embedding finished", t)

    plot_umap(emb, labels, categories, colors, OUT_PATH)
    log(f"All done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
