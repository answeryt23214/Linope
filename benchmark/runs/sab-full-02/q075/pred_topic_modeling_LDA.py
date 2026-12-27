#!/usr/bin/env python
"""
Amortized Latent Dirichlet Allocation (LDA) on the PBMC 10K dataset
===================================================================

Pipeline
--------
1. Load the PBMC 10K (10x Genomics, 5' + protein v3) counts from the ``.h5ad``
   file (read directly with ``h5py`` so that no optional dependency such as
   ``anndata``/``scanpy`` is required).
2. Train an *amortized* LDA model (10 topics) with PyTorch:

       encoder   q(theta | x) = Dirichlet(alpha_phi(x))    (amortized inference)
       decoder   p(w | theta) = Multinomial(N, theta B)    (B = topic-word matrix)

   * the encoder is a small MLP that maps log-normalised expression of a cell
     onto the concentration parameters ``alpha`` of a Dirichlet posterior,
   * the decoder is a multinomial (bag-of-words) likelihood, i.e. the classic
     LDA observation model, with ``beta_k = softmax(topics_k)`` being the
     topic-word distribution of topic ``k``,
   * training maximises the ELBO  =  E_q[log p(w | theta, B)] - KL(q || p),
     with the analytic KL between two Dirichlet distributions and the prior
     ``theta ~ Dirichlet(1)``.  Inference is *amortized*: after training the
     topic proportions of all cells are obtained with a single encoder pass.
3. Compute per-cell topic proportions ``theta`` (10 dims, rows sum to 1).
4. Embed the topic proportions with UMAP (``umap-learn`` if installed,
   otherwise a self-contained numpy/torch implementation of UMAP) and draw
   the topic-proportion plot.

Outputs
-------
pred_results/topic_modeling_pred.png   (main figure: UMAP of topic proportions)
pred_results/topic_proportions.csv     (per-cell topic proportions)
pred_results/lda_topics.json           (top genes per topic + training loss)

Usage
-----
    python pred_topic_modeling_LDA.py
    python pred_topic_modeling_LDA.py --n_topics 10 --epochs 120
"""

from __future__ import annotations

import argparse
import json
import os
import time

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import eigsh

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import h5py  # noqa: E402
import torch  # noqa: E402
import torch.nn as nn  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from sklearn.neighbors import NearestNeighbors  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA = os.path.join(
    HERE, "benchmark", "datasets", "pbmc", "pbmc_10k_protein_v3.h5ad"
)
DEFAULT_OUTDIR = os.path.join(HERE, "pred_results")

# ----------------------------------------------------------------------------
# 1. data loading
# ----------------------------------------------------------------------------


def load_counts(path: str):
    """Read the dense (cells x genes) count matrix from an ``.h5ad`` file."""
    with h5py.File(path, "r") as handle:
        x = handle["X"]
        if isinstance(x, h5py.Group):  # sparse storage (csr / csc)
            n_obs, n_var = x.attrs["shape"]
            data = x["data"][:]
            indices = x["indices"][:]
            indptr = x["indptr"][:]
            encoding = x.attrs.get("encoding-type", b"csr_matrix")
            if isinstance(encoding, bytes):
                encoding = encoding.decode()
            mat = sp.csr_matrix((data, indices, indptr), shape=(n_obs, n_var))
            if encoding.startswith("csc"):
                mat = mat.tocsr()
            counts = mat.toarray().astype(np.float32)
        else:  # dense array
            counts = np.asarray(x[:]).astype(np.float32)

        var = handle["var"][:]
        gene_names = [
            g.decode() if isinstance(g, (bytes, np.bytes_)) else str(g)
            for g in var["index"][:]
        ]
    counts = np.nan_to_num(counts, nan=0.0, posinf=0.0, neginf=0.0)
    counts[counts < 0] = 0.0
    return counts, gene_names


def filter_genes(counts: np.ndarray, gene_names, min_cells: int = 3):
    """Drop genes detected in fewer than ``min_cells`` cells."""
    n_cells_detected = (counts > 0).sum(axis=0)
    keep = n_cells_detected >= min_cells
    keep &= counts.sum(axis=0) > 0
    idx = np.where(keep)[0]
    return counts[:, idx], [gene_names[i] for i in idx]


# ----------------------------------------------------------------------------
# 2. amortized LDA model
# ----------------------------------------------------------------------------


class AmortizedLDA(nn.Module):
    """Amortized variational LDA (Dirichlet posterior + multinomial decoder)."""

    def __init__(self, n_genes: int, n_topics: int = 10, hidden: int = 128):
        super().__init__()
        self.n_genes = n_genes
        self.n_topics = n_topics
        self.encoder = nn.Sequential(
            nn.Linear(n_genes, hidden),
            nn.LayerNorm(hidden),
            nn.Softplus(),
            nn.Linear(hidden, n_topics),
        )
        # free topic-word logits -> beta_k = softmax(topics_k)
        self.topic_logits = nn.Parameter(torch.randn(n_topics, n_genes) * 0.02)
        # symmetric Dirichlet prior concentration (scalar)
        self.register_buffer("prior_alpha", torch.ones(n_topics))

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _dirichlet_kl(alpha: torch.Tensor, prior: torch.Tensor) -> torch.Tensor:
        """KL( Dir(alpha) || Dir(prior) ), vectorised over cells."""
        a0 = alpha.sum(dim=-1)
        p0 = prior.sum()
        kl = (
            torch.lgamma(a0)
            - torch.lgamma(torch.as_tensor(p0, dtype=a0.dtype))
            - torch.lgamma(alpha).sum(dim=-1)
            + torch.lgamma(prior).sum()
            + ((alpha - prior) * (torch.digamma(alpha) - torch.digamma(a0)[:, None])).sum(
                dim=-1
            )
        )
        return kl.clamp_min(0.0)

    def normalize_input(self, counts: torch.Tensor, target_sum: float = 1e4) -> torch.Tensor:
        """log1p library-size normalised counts (encoder input)."""
        totals = counts.sum(dim=-1, keepdim=True).clamp_min(1e-8)
        return torch.log1p(counts / totals * target_sum)

    def encode(self, counts: torch.Tensor):
        """Return Dirichlet concentration ``alpha`` and its mean ``theta``."""
        feats = self.normalize_input(counts)
        alpha = F.softplus(self.encoder(feats)) + 1e-2
        theta = alpha / alpha.sum(dim=-1, keepdim=True)
        return alpha, theta

    def topic_word(self) -> torch.Tensor:
        """Topic-word distributions beta, shape (n_topics, n_genes)."""
        return F.softmax(self.topic_logits, dim=-1)

    # -- loss ------------------------------------------------------------
    def loss(self, counts: torch.Tensor):
        alpha, theta = self.encode(counts)
        log_words = torch.log(self.topic_word().clamp_min(1e-12))  # (K, G)
        # per-cell gene probabilities: p_g = sum_k theta_k beta_kg
        log_p = torch.logsumexp(
            torch.log(theta.clamp_min(1e-12))[:, :, None] + log_words[None, :, :], dim=1
        )
        nll = -(counts * log_p).sum(dim=-1)  # multinomial negative log likelihood
        kl = self._dirichlet_kl(alpha, self.prior_alpha)  # (n_cells,)
        return nll.mean() + kl.mean(), nll.mean().detach(), kl.mean().detach()


def nmf_topic_warmstart(counts: np.ndarray, n_topics: int, max_iter: int = 80, seed: int = 0):
    """Warm start the topic-word distributions with KL-NMF.

    ``counts ~ W @ H`` with a Kullback-Leibler divergence objective is the
    *non-amortized* version of the LDA / multinomial topic model, so ``H`` is a
    good initialisation for the topics and ``W`` a good initial guess for the
    topic proportions.  This avoids the well-known "topic collapse" of
    variational topic models trained from a random decoder initialisation.
    """
    from sklearn.decomposition import NMF

    nmf = NMF(
        n_components=n_topics,
        init="random",
        solver="mu",
        beta_loss="kullback-leibler",
        max_iter=max_iter,
        random_state=seed,
        tol=1e-3,
    )
    w = nmf.fit_transform(counts)
    h = nmf.components_
    beta = h / np.maximum(h.sum(axis=1, keepdims=True), 1e-12)
    w = w / np.maximum(w.sum(axis=1, keepdims=True), 1e-12)
    return beta.astype(np.float32), w.astype(np.float32)


def train_lda(model, counts_t, epochs=120, batch_size=256, lr=1e-3, seed=0, log_every=20):
    torch.manual_seed(seed)
    optimiser = torch.optim.Adam(model.parameters(), lr=lr)
    n_cells = counts_t.shape[0]
    rng = np.random.default_rng(seed)
    history = []
    model.train()
    for epoch in range(1, epochs + 1):
        order = rng.permutation(n_cells)
        tot, tot_nll, tot_kl, nb = 0.0, 0.0, 0.0, 0
        for start in range(0, n_cells, batch_size):
            idx = torch.as_tensor(order[start : start + batch_size], dtype=torch.long)
            batch = counts_t[idx]
            optimiser.zero_grad(set_to_none=True)
            loss, nll, kl = model.loss(batch)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimiser.step()
            tot += float(loss.detach())
            tot_nll += float(nll)
            tot_kl += float(kl)
            nb += 1
        history.append((epoch, tot / nb, tot_nll / nb, tot_kl / nb))
        if epoch % log_every == 0 or epoch == 1 or epoch == epochs:
            print(
                f"  epoch {epoch:4d}  loss {tot / nb:10.2f}  "
                f"-ELBO_rec {tot_nll / nb:10.2f}  KL {tot_kl / nb:8.3f}",
                flush=True,
            )
    return history


@torch.no_grad()
def infer_topic_proportions(model, counts_t, batch_size=1024):
    """Amortized inference: one encoder pass gives theta for every cell."""
    model.eval()
    thetas = []
    for start in range(0, counts_t.shape[0], batch_size):
        batch = counts_t[start : start + batch_size]
        _, theta = model.encode(batch)
        thetas.append(theta.numpy())
    return np.concatenate(thetas, axis=0)


# ----------------------------------------------------------------------------
# 3. UMAP (use umap-learn when available, otherwise a built-in implementation)
# ----------------------------------------------------------------------------


def _smooth_knn_dist(knn_dists, n_neighbors, n_iter=64, bandwidth=1.0):
    """UMAP's smooth kNN distance: per-point rho and sigma (binary search)."""
    target = np.log2(n_neighbors) * bandwidth
    rho = knn_dists[:, 1].copy()  # local_connectivity = 1 -> nearest true neighbour
    lo = np.zeros(knn_dists.shape[0])
    hi = np.full(knn_dists.shape[0], np.inf)
    mid = np.ones(knn_dists.shape[0])
    d = knn_dists[:, 1:]
    for _ in range(n_iter):
        psum = np.sum(np.exp(-np.maximum(d - rho[:, None], 0.0) / mid[:, None]), axis=1)
        too_high = psum > target
        lo = np.where(too_high, mid, lo)
        hi = np.where(too_high, hi, mid)
        mid = np.where(np.isinf(hi), mid * 2.0, (lo + hi) / 2.0)
    return rho, mid


def fuzzy_simplicial_set(data, n_neighbors=15, metric="euclidean", seed=0):
    """Build UMAP's fuzzy topological representation (sparse symmetric graph)."""
    n = data.shape[0]
    nn = NearestNeighbors(n_neighbors=n_neighbors, metric=metric)
    nn.fit(data)
    knn_dists, knn_idx = nn.kneighbors(data)
    rho, sigma = _smooth_knn_dist(knn_dists, n_neighbors)
    rows = np.repeat(np.arange(n), n_neighbors - 1)
    cols = knn_idx[:, 1:].ravel()
    vals = np.exp(
        -np.maximum(knn_dists[:, 1:] - rho[:, None], 0.0) / sigma[:, None]
    ).ravel()
    vals = np.clip(vals, 0.0, 1.0)
    graph = sp.coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsr()
    # fuzzy union:  A + A^T - A * A^T
    graph = graph + graph.T - graph.multiply(graph.T)
    graph.setdiag(0.0)
    graph.eliminate_zeros()
    return graph.tocsr()


def spectral_layout(graph, n_components=2, seed=0):
    """Spectral embedding of the fuzzy graph, used as UMAP initialisation."""
    n = graph.shape[0]
    deg = np.asarray(graph.sum(axis=1)).ravel()
    dinv = 1.0 / np.sqrt(np.maximum(deg, 1e-12))
    norm_adj = sp.diags(dinv) @ graph @ sp.diags(dinv)
    rng = np.random.default_rng(seed)
    v0 = rng.standard_normal(n)
    k = min(n_components + 1, n - 2)
    vals, vecs = eigsh(norm_adj, k=k, which="LA", v0=v0, tol=1e-4, maxiter=10000)
    order = np.argsort(vals)[::-1]
    vecs = vecs[:, order][:, 1 : n_components + 1]
    # deterministic sign convention
    signs = np.sign(vecs[np.abs(vecs).argmax(axis=0), np.arange(vecs.shape[1])])
    signs[signs == 0] = 1.0
    vecs = vecs * signs
    vecs = vecs / np.maximum(np.abs(vecs).max(axis=0), 1e-12)
    return np.ascontiguousarray(vecs, dtype=np.float32)


def _fit_ab(min_dist=0.1, spread=1.0):
    """Fit UMAP's a, b parameters of 1 / (1 + a x^(2b))."""
    x = np.linspace(0.0, spread * 3.0, 300)
    target = np.where(x < min_dist, 1.0, np.exp(-(x - min_dist) / spread))
    a, b = 1.0, 1.0
    for _ in range(200):  # simple alternating Gauss-Newton on a, b
        f = 1.0 / (1.0 + a * np.power(x, 2 * b))
        r = f - target
        jac_a = -np.power(x, 2 * b) / (1.0 + a * np.power(x, 2 * b)) ** 2
        jac_b = -a * 2 * np.log(np.maximum(x, 1e-12)) * np.power(x, 2 * b) / (
            1.0 + a * np.power(x, 2 * b)
        ) ** 2
        jac = np.stack([jac_a, jac_b], axis=1)
        step, *_ = np.linalg.lstsq(jac, -r, rcond=None)
        a = max(a + float(step[0]), 1e-3)
        b = max(b + float(step[1]), 1e-3)
        if np.abs(step).max() < 1e-10:
            break
    return float(a), float(b)


def umap_embed(
    data,
    n_neighbors=15,
    min_dist=0.1,
    spread=1.0,
    n_components=2,
    n_epochs=500,
    negative_sample_rate=5,
    learning_rate=0.01,
    seed=0,
):
    """Self-contained UMAP: fuzzy graph + cross-entropy optimisation (Adam)."""
    torch.manual_seed(seed)
    graph = fuzzy_simplicial_set(data, n_neighbors=n_neighbors, seed=seed)
    n = graph.shape[0]
    coo = sp.triu(graph, k=1).tocoo()
    head = torch.as_tensor(coo.row, dtype=torch.long)
    tail = torch.as_tensor(coo.col, dtype=torch.long)
    weights = torch.as_tensor(coo.data.copy(), dtype=torch.float32)
    n_edges = head.numel()

    a, b = _fit_ab(min_dist=min_dist, spread=spread)
    init = spectral_layout(graph, n_components=n_components, seed=seed) * 10.0
    z = torch.nn.Parameter(torch.as_tensor(init, dtype=torch.float32))
    opt = torch.optim.Adam([z], lr=learning_rate)

    gen = torch.Generator().manual_seed(seed)
    n_neg = negative_sample_rate
    for epoch in range(n_epochs):
        opt.zero_grad(set_to_none=True)
        # --- attractive term
        diff = z[head] - z[tail]
        d2 = torch.clamp((diff**2).sum(dim=1), min=1e-6)
        f_attr = 1.0 / (1.0 + a * torch.pow(d2, b))
        loss = -(weights * torch.log(f_attr.clamp_min(1e-12))).sum()
        # --- repulsive term (negative sampling)
        neg = torch.randint(0, n, (n_edges, n_neg), generator=gen)
        d2_neg = torch.clamp(
            ((z[head][:, None, :] - z[neg]) ** 2).sum(dim=2), min=1e-6
        )
        f_neg = 1.0 / (1.0 + a * torch.pow(d2_neg, b))
        loss = loss - torch.log((1.0 - f_neg).clamp_min(1e-12)).sum()
        loss.backward()
        opt.step()
        if epoch == 0 or (epoch + 1) % 100 == 0:
            print(
                f"  umap epoch {epoch + 1:4d}  loss {float(loss.detach()) / n_edges:9.3f}",
                flush=True,
            )
    return z.detach().numpy(), (a, b)


def run_umap(data, n_neighbors=15, min_dist=0.1, seed=0):
    """Prefer umap-learn; fall back to the built-in implementation."""
    try:
        import umap  # type: ignore

        print("  using umap-learn", umap.__version__, flush=True)
        reducer = umap.UMAP(
            n_neighbors=n_neighbors,
            min_dist=min_dist,
            n_components=2,
            metric="euclidean",
            random_state=seed,
        )
        return np.asarray(reducer.fit_transform(data))
    except Exception as exc:  # pragma: no cover - depends on environment
        print(f"  umap-learn unavailable ({type(exc).__name__}); "
              f"using built-in UMAP implementation", flush=True)
        emb, (a, b) = umap_embed(data, n_neighbors=n_neighbors, min_dist=min_dist, seed=seed)
        print(f"  fitted UMAP curve parameters a={a:.4f}, b={b:.4f}", flush=True)
        return emb


# ----------------------------------------------------------------------------
# 4. plotting
# ----------------------------------------------------------------------------


def _equal_aspect_box(ax, embedding):
    """Keep the embedding aspect ratio intact, add a small margin."""
    lo = embedding.min(axis=0)
    hi = embedding.max(axis=0)
    span = np.maximum(hi - lo, 1e-9)
    pad = 0.05 * span.max()
    ax.set_xlim(lo[0] - pad, hi[0] + pad)
    ax.set_ylim(lo[1] - pad, hi[1] + pad)
    ax.set_aspect("equal", adjustable="box")


def plot_topic_proportions(embedding, theta, out_png, loss_history=None):
    n_cells, n_topics = theta.shape
    dominant = theta.argmax(axis=1)

    ncols_panels = min(5, n_topics)
    nrows_panels = int(np.ceil(n_topics / ncols_panels))
    fig = plt.figure(figsize=(3.6 * ncols_panels, 5.4 + 3.3 * nrows_panels))
    outer = fig.add_gridspec(
        nrows_panels + 1,
        ncols_panels,
        height_ratios=[1.6] + [1.0] * nrows_panels,
        hspace=0.22,
        wspace=0.18,
    )

    # --- main panel: dominant topic per cell --------------------------------
    ax = fig.add_subplot(outer[0, :])
    cmap = plt.get_cmap("tab10" if n_topics <= 10 else "tab20")
    colors = cmap(np.arange(n_topics) % cmap.N)
    for k in range(n_topics):
        mask = dominant == k
        ax.scatter(
            embedding[mask, 0],
            embedding[mask, 1],
            s=2.5,
            color=colors[k],
            label=f"topic {k} (n={int(mask.sum())})",
            linewidths=0,
            rasterized=True,
        )
    ax.set_title(
        f"Amortized LDA ({n_topics} topics) on PBMC 10K — UMAP of topic proportions\n"
        "(cells coloured by dominant topic)",
        fontsize=12,
        loc="left",
    )
    ax.set_xlabel("UMAP1")
    ax.set_ylabel("UMAP2")
    ax.legend(
        markerscale=4,
        fontsize=8,
        loc="center left",
        bbox_to_anchor=(1.005, 0.5),
        frameon=False,
        ncol=1,
    )
    ax.set_xticks([])
    ax.set_yticks([])
    _equal_aspect_box(ax, embedding)
    ax.set_anchor("W")

    # --- per-topic panels ---------------------------------------------------
    for k in range(n_topics):
        r, c = divmod(k, ncols_panels)
        axk = fig.add_subplot(outer[1 + r, c])
        vals = theta[:, k]
        vmax = float(np.percentile(vals, 99)) if np.any(vals > 0) else 1.0
        order = np.argsort(vals)  # draw high proportions on top
        sc = axk.scatter(
            embedding[order, 0],
            embedding[order, 1],
            c=vals[order],
            s=1.5,
            cmap="viridis",
            vmin=0.0,
            vmax=max(vmax, 1e-6),
            linewidths=0,
            rasterized=True,
        )
        axk.set_title(f"topic {k}  (mean {vals.mean():.3f})", fontsize=9)
        axk.set_xticks([])
        axk.set_yticks([])
        _equal_aspect_box(axk, embedding)
        plt.colorbar(sc, ax=axk, fraction=0.046, pad=0.02).ax.tick_params(labelsize=6)

    fig.suptitle(
        "Topic proportions per cell (amortized LDA, 10 topics, PBMC 10K)",
        fontsize=14,
        y=0.995,
    )
    fig.subplots_adjust(left=0.04, right=0.93, top=0.875, bottom=0.04)
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    fig.savefig(out_png, dpi=150)
    plt.close(fig)
    print(f"  saved figure -> {out_png}", flush=True)


# ----------------------------------------------------------------------------
# 5. main
# ----------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(description="Amortized LDA topic modelling on PBMC 10K")
    parser.add_argument("--data", default=DEFAULT_DATA, help="path to pbmc_10k_protein_v3.h5ad")
    parser.add_argument("--outdir", default=DEFAULT_OUTDIR)
    parser.add_argument("--out_png", default=None)
    parser.add_argument("--n_topics", type=int, default=10)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--batch_size", type=int, default=256)
    parser.add_argument("--lr", type=float, default=2e-3)
    parser.add_argument("--hidden", type=int, default=128)
    parser.add_argument("--min_cells", type=int, default=3)
    parser.add_argument("--nmf_warmstart", action="store_true", default=True,
                        help="initialise topics with KL-NMF (default: on)")
    parser.add_argument("--no_nmf_warmstart", dest="nmf_warmstart", action="store_false")
    parser.add_argument("--nmf_iter", type=int, default=20)
    parser.add_argument("--n_neighbors", type=int, default=15)
    parser.add_argument("--min_dist", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 1))
    args = parser.parse_args()

    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)

    out_png = args.out_png or os.path.join(args.outdir, "topic_modeling_pred.png")
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)

    t0 = time.time()
    print("[1/5] loading PBMC 10K data ...", flush=True)
    counts, gene_names = load_counts(args.data)
    counts, gene_names = filter_genes(counts, gene_names, min_cells=args.min_cells)
    print(f"  counts matrix: {counts.shape[0]} cells x {counts.shape[1]} genes "
          f"(total counts {counts.sum():.3e})", flush=True)

    counts_t = torch.from_numpy(np.ascontiguousarray(counts))

    print(f"[2/5] training amortized LDA with {args.n_topics} topics "
          f"({args.epochs} epochs, batch {args.batch_size}) ...", flush=True)
    torch.manual_seed(args.seed)
    model = AmortizedLDA(counts_t.shape[1], n_topics=args.n_topics, hidden=args.hidden)
    if args.nmf_warmstart:
        t_nmf = time.time()
        beta_init, _ = nmf_topic_warmstart(
            counts, args.n_topics, max_iter=args.nmf_iter, seed=args.seed
        )
        with torch.no_grad():
            model.topic_logits.copy_(
                torch.log(torch.from_numpy(beta_init).clamp_min(1e-8))
            )
        print(f"  topic warm start (KL-NMF) done in {time.time() - t_nmf:.1f}s", flush=True)
    history = train_lda(
        model,
        counts_t,
        epochs=args.epochs,
        batch_size=args.batch_size,
        lr=args.lr,
        seed=args.seed,
    )
    print(f"  training done in {time.time() - t0:.1f}s", flush=True)

    print("[3/5] inferring topic proportions (amortized encoder pass) ...", flush=True)
    theta = infer_topic_proportions(model, counts_t)
    theta = theta / np.maximum(theta.sum(axis=1, keepdims=True), 1e-12)
    print(f"  topic proportions: {theta.shape}, mean per topic "
          f"{np.round(theta.mean(axis=0), 3).tolist()}", flush=True)
    dominant = theta.argmax(axis=1)
    print("  cells per dominant topic: "
          f"{np.bincount(dominant, minlength=args.n_topics).tolist()}", flush=True)

    # persist proportions + topic top genes
    np.savetxt(
        os.path.join(os.path.dirname(os.path.abspath(out_png)), "topic_proportions.csv"),
        theta,
        delimiter=",",
        header=",".join(f"topic_{k}" for k in range(args.n_topics)),
        comments="",
        fmt="%.6f",
    )
    beta = model.topic_word().detach().numpy()
    top_genes = {
        f"topic_{k}": [gene_names[i] for i in np.argsort(beta[k])[::-1][:10]]
        for k in range(args.n_topics)
    }
    with open(
        os.path.join(os.path.dirname(os.path.abspath(out_png)), "lda_topics.json"), "w"
    ) as fh:
        json.dump(
            {"top_genes": top_genes, "loss_history": [
                {"epoch": e, "loss": l, "rec_nll": r, "kl": k} for e, l, r, k in history
            ]},
            fh,
            indent=2,
        )

    print(f"[4/5] computing UMAP embedding of the topic proportions ...", flush=True)
    embedding = run_umap(
        theta.astype(np.float32),
        n_neighbors=args.n_neighbors,
        min_dist=args.min_dist,
        seed=args.seed,
    )

    print("[5/5] plotting ...", flush=True)
    plot_topic_proportions(embedding, theta, out_png, loss_history=history)
    print(f"All done in {time.time() - t0:.1f}s.", flush=True)


if __name__ == "__main__":
    main()
