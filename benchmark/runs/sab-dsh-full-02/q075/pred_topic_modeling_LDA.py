#!/usr/bin/env python3
"""Amortized Latent Dirichlet Allocation (LDA) on the PBMC 10K dataset.

The program is intentionally self-contained: it reads the h5ad file directly,
trains a 10-topic amortized variational LDA model with PyTorch, computes the
per-cell topic proportions, embeds those proportions with a UMAP-style fuzzy
simplicial set / force-directed layout, and writes the visualization to
``pred_results/topic_modeling_pred.png``.

Dependencies: numpy, scipy, scikit-learn, torch, matplotlib, h5py.
If ``umap-learn`` is installed it is used for the UMAP embedding; otherwise a
compact PyTorch implementation of UMAP's fuzzy graph construction and layout
optimization is used so the script has no hard dependency on umap-learn.
"""

from __future__ import annotations

import os
import random
import sys
from pathlib import Path

import numpy as np


# ---------------------------------------------------------------------------
# Make h5py importable in stripped-down Python environments.  The benchmark
# image ships h5py in an alternate virtual environment; appending that
# site-packages directory is harmless when h5py is already available.
# ---------------------------------------------------------------------------
def _ensure_h5py():
    try:
        import h5py  # noqa: F401
        return
    except ImportError:
        pass

    root = Path(__file__).resolve().parent
    candidates = []
    for ancestor in [root, *root.parents]:
        candidates.extend(
            [
                ancestor / ".venv" / "python" / "Lib" / "site-packages",
                ancestor / ".venv" / "dsh-python" / "Lib" / "site-packages",
            ]
        )
    for candidate in candidates:
        if candidate.is_dir():
            sys.path.append(str(candidate))
            try:
                import h5py  # noqa: F401
                return
            except ImportError:
                sys.path.pop()


try:
    import h5py
except ImportError:
    _ensure_h5py()
    import h5py

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

import torch
import torch.nn as nn
import torch.nn.functional as F
from sklearn.decomposition import PCA
from sklearn.decomposition import NMF
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import StandardScaler


# ---------------------------------------------------------------------------
# Data loading and preprocessing
# ---------------------------------------------------------------------------
def _decode(value) -> str:
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8")
    return str(value)


def load_pbmc_counts(path: Path, max_cells: int | None = None):
    """Read the dense count matrix, gene names and HVG mask from the h5ad."""
    with h5py.File(path, "r") as handle:
        x_dataset = handle["X"]
        if not isinstance(x_dataset, h5py.Dataset):
            raise TypeError("Expected a dense h5ad X matrix for the PBMC 10K file.")

        n_cells, n_genes = x_dataset.shape
        if max_cells is not None:
            n_cells = min(n_cells, int(max_cells))

        var = handle["var"][:]
        gene_names = np.asarray([_decode(v) for v in var["index"]], dtype=object)
        if "highly_variable" in var.dtype.names:
            hvg_mask = np.asarray(var["highly_variable"], dtype=bool)
        else:
            hvg_mask = np.ones(n_genes, dtype=bool)

        if hvg_mask.sum() < 100:
            hvg_mask = np.ones(n_genes, dtype=bool)

        selected = np.flatnonzero(hvg_mask)
        counts = np.empty((n_cells, selected.size), dtype=np.float32)

        # Read in row chunks to keep peak memory modest.
        chunk_size = 256
        for start in range(0, n_cells, chunk_size):
            stop = min(start + chunk_size, n_cells)
            block = x_dataset[start:stop, :]
            counts[start:stop] = np.asarray(block[:, selected], dtype=np.float32)

    return counts, gene_names[selected], hvg_mask


def preprocess_counts(counts: np.ndarray):
    """Library-size normalize + log1p + per-gene standardization for the encoder."""
    library_size = counts.sum(axis=1, keepdims=True)
    library_size = np.maximum(library_size, 1.0)
    log_normalized = np.log1p(counts / library_size * 1e4).astype(np.float32)

    scaler = StandardScaler()
    features = scaler.fit_transform(log_normalized).astype(np.float32)
    features = np.clip(features, -10.0, 10.0)
    return features.astype(np.float32)


def initialize_topic_distribution(
    counts: np.ndarray, n_topics: int = 10, seed: int = 42
) -> np.ndarray:
    """Data-driven warm start for the topic-gene matrix using NMF.

    A short NMF on log-normalized expression supplies ten distinct non-negative
    gene programs.  These break the symmetry between LDA topics at the start of
    amortized variational training, after which both the encoder and the topic
    distributions are optimized jointly with the LDA ELBO.
    """
    library_size = np.maximum(counts.sum(axis=1, keepdims=True), 1.0)
    log_normalized = np.log1p(counts / library_size * 1e4).astype(np.float32)
    nmf = NMF(
        n_components=n_topics,
        init="nndsvda",
        solver="mu",
        beta_loss="frobenius",
        max_iter=100,
        random_state=seed,
    )
    nmf.fit(log_normalized)
    beta_init = nmf.components_.astype(np.float32)
    beta_init = np.maximum(beta_init, 1e-8)
    beta_init /= beta_init.sum(axis=1, keepdims=True)
    return beta_init


# ---------------------------------------------------------------------------
# Amortized LDA model
# ---------------------------------------------------------------------------
class AmortizedLDA(nn.Module):
    """Amortized variational LDA.

    Generative model
        z_d ~ Dirichlet(alpha)                       (cell topic proportions)
        x_d | z_d, beta ~ Multinomial(N_d, z_d @ beta)
        beta_k = softmax(topic_gene_logits_k)         (topic-gene distributions)

    Amortized inference
        q(z_d | x_d) = Dirichlet(gamma_encoder(x_d))
    The encoder maps log-normalized expression to Dirichlet concentrations.
    The ELBO is E_q[log p(x | z, beta)] - KL(q(z) || p(z)); the multinomial
    likelihood is evaluated at the posterior mean topic proportions.
    """

    def __init__(
        self,
        n_genes: int,
        n_topics: int = 10,
        hidden_dims: tuple[int, ...] = (256, 128),
        cell_topic_prior: float = 0.1,
        initial_topic_beta: np.ndarray | None = None,
    ):
        super().__init__()
        self.n_genes = int(n_genes)
        self.n_topics = int(n_topics)
        self.cell_topic_prior = float(cell_topic_prior)

        layers: list[nn.Module] = []
        in_dim = self.n_genes
        for hidden in hidden_dims:
            layers.extend(
                [
                    nn.Linear(in_dim, hidden),
                    nn.LayerNorm(hidden),
                    nn.SiLU(),
                ]
            )
            in_dim = hidden
        layers.append(nn.Linear(in_dim, self.n_topics))
        self.encoder = nn.Sequential(*layers)

        # Point estimates of the topic-gene logits.  Small random initialization
        # keeps all topics initially distinct but close to uniform.
        if initial_topic_beta is not None:
            beta_init = np.asarray(initial_topic_beta, dtype=np.float32)
            beta_init = np.maximum(beta_init, 1e-8)
            beta_init = beta_init / beta_init.sum(axis=1, keepdims=True)
            topic_logits = np.log(beta_init)
            self.topic_gene_logits = nn.Parameter(torch.from_numpy(topic_logits))
        else:
            self.topic_gene_logits = nn.Parameter(
                torch.randn(self.n_topics, self.n_genes) * 0.02
            )
        self.register_buffer(
            "alpha",
            torch.full((self.n_topics,), self.cell_topic_prior, dtype=torch.float32),
        )

    def encode(self, features: torch.Tensor) -> torch.Tensor:
        raw = self.encoder(features)
        # Positive Dirichlet concentrations; floor avoids degenerate gamma.
        gamma = F.softplus(raw) + 1e-3
        return gamma

    def topic_distribution(self) -> torch.Tensor:
        """Topic-by-gene distribution beta (rows sum to one)."""
        return F.softmax(self.topic_gene_logits, dim=1)

    def forward(self, features: torch.Tensor, counts: torch.Tensor):
        gamma = self.encode(features)
        gamma_sum = gamma.sum(dim=1, keepdim=True)
        q_z = gamma / gamma_sum

        beta = self.topic_distribution()
        mixture = torch.matmul(q_z, beta).clamp_min(1e-10)
        log_likelihood = (counts * torch.log(mixture)).sum(dim=1)

        alpha = self.alpha.clamp_min(1e-6)
        alpha_sum = alpha.sum()
        kl = (
            torch.lgamma(gamma_sum.squeeze(1))
            - torch.lgamma(gamma).sum(dim=1)
            - torch.lgamma(alpha_sum)
            + torch.lgamma(alpha).sum()
            + ((gamma - alpha) * (torch.digamma(gamma) - torch.digamma(gamma_sum))).sum(dim=1)
        )
        elbo = (log_likelihood - kl).mean()
        return elbo, log_likelihood.mean(), kl.mean(), q_z


def train_amortized_lda(
    features: np.ndarray,
    counts: np.ndarray,
    n_topics: int = 10,
    epochs: int = 120,
    batch_size: int = 256,
    learning_rate: float = 2e-3,
    cell_topic_prior: float = 0.1,
    kl_warmup_epochs: int = 20,
    initial_topic_beta: np.ndarray | None = None,
    seed: int = 42,
    device: str | None = None,
):
    """Train AmortizedLDA and return (model, posterior topic proportions)."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    features_t = torch.from_numpy(features).to(device)
    counts_t = torch.from_numpy(counts).to(device)
    n_cells = features_t.shape[0]

    model = AmortizedLDA(
        n_genes=features.shape[1],
        n_topics=n_topics,
        cell_topic_prior=cell_topic_prior,
        initial_topic_beta=initial_topic_beta,
    ).to(device)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=learning_rate, weight_decay=1e-5
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=epochs, eta_min=1e-4
    )

    for epoch in range(epochs):
        model.train()
        permutation = torch.randperm(n_cells, device=device)
        epoch_loss = 0.0
        epoch_ll = 0.0
        epoch_kl = 0.0
        n_batches = 0

        # Mild KL warm-up lets the decoder find distinct topics before the
        # sparse Dirichlet prior strongly shapes the cell posteriors.
        if kl_warmup_epochs > 0:
            kl_weight = min(1.0, (epoch + 1) / float(kl_warmup_epochs))
        else:
            kl_weight = 1.0

        for start in range(0, n_cells, batch_size):
            idx = permutation[start:start + batch_size]
            x_batch = counts_t[idx]
            f_batch = features_t[idx]

            optimizer.zero_grad(set_to_none=True)
            _, log_likelihood, kl, _ = model(f_batch, x_batch)
            loss = -(log_likelihood - kl_weight * kl)

            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=5.0)
            optimizer.step()

            epoch_loss += float(loss.detach().cpu())
            epoch_ll += float(log_likelihood.detach().cpu())
            epoch_kl += float(kl.detach().cpu())
            n_batches += 1

        scheduler.step()
        if (epoch + 1) % 10 == 0 or epoch == 0 or epoch == epochs - 1:
            print(
                f"Epoch {epoch + 1:3d}/{epochs} | "
                f"loss={epoch_loss / n_batches:10.2f} | "
                f"loglik={epoch_ll / n_batches:10.2f} | "
                f"KL={epoch_kl / n_batches:7.3f}",
                flush=True,
            )

    model.eval()
    with torch.no_grad():
        gamma = model.encode(features_t)
        topic_proportions = gamma / gamma.sum(dim=1, keepdim=True)
        topic_proportions_np = topic_proportions.cpu().numpy().astype(np.float32)
        beta_np = model.topic_distribution().cpu().numpy().astype(np.float32)

    return model, topic_proportions_np, beta_np


# ---------------------------------------------------------------------------
# Self-contained UMAP fallback (fuzzy simplicial set + layout optimization)
# ---------------------------------------------------------------------------
def _find_ab_params(min_dist: float = 0.1, spread: float = 1.0):
    from scipy.optimize import curve_fit

    xv = np.linspace(0.0, spread * 3.0, 300)
    yv = np.where(xv < min_dist, 1.0, np.exp(-(xv - min_dist) / spread))

    def curve(x, a, b):
        return 1.0 / (1.0 + a * np.power(x, 2.0 * b))

    params, _ = curve_fit(curve, xv, yv, p0=[1.0, 1.0], maxfev=10000)
    return float(params[0]), float(params[1])


def _fuzzy_simplicial_set(
    features: np.ndarray,
    n_neighbors: int = 15,
    random_state: int = 42,
):
    from scipy import sparse

    n_samples = features.shape[0]
    k = min(n_neighbors + 1, n_samples)
    nbrs = NearestNeighbors(n_neighbors=k, metric="euclidean", n_jobs=1)
    nbrs.fit(features)
    distances, indices = nbrs.kneighbors(features)

    # Drop the self match (usually the first neighbor).
    is_self = indices == np.arange(n_samples)[:, None]
    keep = ~is_self
    # If the self match was not first, remove it and pad with the k-th row.
    if not np.all(keep.sum(axis=1) == k - 1):
        # Robust fallback: request one extra neighbor and remove self per row.
        nbrs = NearestNeighbors(n_neighbors=min(n_neighbors + 2, n_samples),
                                metric="euclidean", n_jobs=1)
        nbrs.fit(features)
        distances, indices = nbrs.kneighbors(features)
        rows, cols = [], []
        for row in range(n_samples):
            mask = indices[row] != row
            selected = np.flatnonzero(mask)[:n_neighbors]
            rows.append(row)
            cols.append(selected)
        neighbor_indices = np.zeros((n_samples, n_neighbors), dtype=np.int64)
        neighbor_dists = np.zeros((n_samples, n_neighbors), dtype=np.float64)
        for row in range(n_samples):
            sel = np.flatnonzero(indices[row] != row)[:n_neighbors]
            neighbor_indices[row] = indices[row, sel]
            neighbor_dists[row] = distances[row, sel]
        indices = neighbor_indices
        distances = neighbor_dists
    else:
        # Remove self column row-wise.
        neighbor_indices = np.empty((n_samples, n_neighbors), dtype=np.int64)
        neighbor_dists = np.empty((n_samples, n_neighbors), dtype=np.float64)
        for row in range(n_samples):
            mask = indices[row] != row
            sel = np.flatnonzero(mask)[:n_neighbors]
            neighbor_indices[row] = indices[row, sel]
            neighbor_dists[row] = distances[row, sel]
        indices = neighbor_indices
        distances = neighbor_dists

    distances = np.maximum(distances, 0.0)
    rho = distances[:, 0].copy()
    target = np.log2(max(n_neighbors, 2))

    # Binary search for each point's local bandwidth sigma_i.
    lo = np.full(n_samples, 1e-3, dtype=np.float64)
    hi = np.full(n_samples, 1e6, dtype=np.float64)
    for _ in range(64):
        mid = 0.5 * (lo + hi)
        kernel = np.exp(-np.maximum(distances - rho[:, None], 0.0) / mid[:, None])
        total = kernel.sum(axis=1)
        too_small = total < target
        lo = np.where(too_small, mid, lo)
        hi = np.where(too_small, hi, mid)
    sigma = 0.5 * (lo + hi)
    sigma = np.maximum(sigma, 1e-6)

    weights = np.exp(-np.maximum(distances - rho[:, None], 0.0) / sigma[:, None])
    rows = np.repeat(np.arange(n_samples), n_neighbors)
    cols = indices.ravel()
    graph = sparse.coo_matrix(
        (weights.ravel().astype(np.float32), (rows.astype(np.int32), cols.astype(np.int32))),
        shape=(n_samples, n_samples),
    ).tocsr()
    graph = graph + graph.T - graph.multiply(graph.T)
    graph.eliminate_zeros()
    return graph


def _spectral_init(graph, features: np.ndarray, random_state: int = 42) -> np.ndarray:
    n_samples = graph.shape[0]
    try:
        from sklearn.manifold import SpectralEmbedding

        init = SpectralEmbedding(
            n_components=2,
            affinity="precomputed",
            random_state=random_state,
            eigen_solver="arpack",
        ).fit_transform(graph)
        if not np.all(np.isfinite(init)):
            raise ValueError("non-finite spectral embedding")
    except Exception:
        init = PCA(n_components=2, random_state=random_state).fit_transform(features)

    init = init.astype(np.float64)
    init -= init.mean(axis=0, keepdims=True)
    scale = np.std(init)
    if not np.isfinite(scale) or scale < 1e-8:
        scale = 1.0
    return (init / scale * 2.5).astype(np.float32)


def _torch_umap_layout(
    graph,
    features: np.ndarray,
    min_dist: float = 0.1,
    n_epochs: int = 200,
    negative_sample_rate: int = 5,
    batch_size: int = 4096,
    learning_rate: float = 0.02,
    seed: int = 42,
) -> np.ndarray:
    torch.manual_seed(seed)
    np.random.seed(seed)

    coo = graph.tocoo()
    edge_i = coo.row.astype(np.int64)
    edge_j = coo.col.astype(np.int64)
    edge_w = coo.data.astype(np.float32)
    n_edges = edge_i.size
    n_samples = graph.shape[0]

    init = _spectral_init(graph, features, random_state=seed)
    embedding = torch.nn.Parameter(torch.from_numpy(init.astype(np.float32)))

    degree = np.asarray(graph.sum(axis=1)).ravel().astype(np.float64)
    negative_prob = np.power(np.maximum(degree, 1e-8), 0.75)
    negative_prob /= negative_prob.sum()

    a, b = _find_ab_params(min_dist=min_dist, spread=1.0)
    optimizer = torch.optim.Adam([embedding], lr=learning_rate)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=n_epochs, eta_min=learning_rate * 0.05
    )

    edge_i_t = torch.from_numpy(edge_i)
    edge_j_t = torch.from_numpy(edge_j)
    edge_w_t = torch.from_numpy(edge_w)

    for epoch in range(n_epochs):
        perm = torch.randperm(n_edges)
        for start in range(0, n_edges, batch_size):
            idx = perm[start:start + batch_size]
            if idx.numel() == 0:
                continue
            pi = edge_i_t[idx]
            pj = edge_j_t[idx]
            pw = edge_w_t[idx]

            # Attractive term: -w * log(sigmoid(logit)) = w * log(1 + a d^(2b)).
            diff = embedding[pi] - embedding[pj]
            d2 = (diff * diff).sum(dim=1).clamp_min(1e-8)
            pos_loss = pw * torch.log1p(a * torch.pow(d2, b))

            # Negative sampling for the repulsive term.
            neg_j = torch.from_numpy(
                np.random.choice(n_samples, size=idx.numel() * negative_sample_rate,
                                 replace=True, p=negative_prob)
            )
            neg_i = pi.repeat_interleave(negative_sample_rate)
            diff_n = embedding[neg_i] - embedding[neg_j]
            d2_n = (diff_n * diff_n).sum(dim=1).clamp_min(1e-8)
            neg_loss = torch.log1p(1.0 / (a * torch.pow(d2_n, b) + 1e-12))

            loss = (pos_loss.sum() + neg_loss.sum()) / max(idx.numel(), 1)

            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            optimizer.step()

        scheduler.step()

    result = embedding.detach().cpu().numpy().astype(np.float32)
    # Center and normalize the final layout for plotting.
    result -= result.mean(axis=0, keepdims=True)
    result /= max(float(np.std(result)), 1e-8)
    return result


def compute_umap_embedding(
    features: np.ndarray,
    n_neighbors: int = 15,
    min_dist: float = 0.1,
    random_state: int = 42,
    n_epochs: int = 200,
) -> np.ndarray:
    """Compute a 2-D UMAP embedding, using umap-learn when available."""
    try:
        import umap  # type: ignore

        reducer = umap.UMAP(
            n_neighbors=n_neighbors,
            min_dist=min_dist,
            metric="euclidean",
            random_state=random_state,
            n_components=2,
        )
        embedding = reducer.fit_transform(features)
        embedding = np.asarray(embedding, dtype=np.float32)
    except Exception:
        graph = _fuzzy_simplicial_set(
            features, n_neighbors=n_neighbors, random_state=random_state
        )
        embedding = _torch_umap_layout(
            graph,
            features,
            min_dist=min_dist,
            n_epochs=n_epochs,
            seed=random_state,
        )

    embedding -= embedding.mean(axis=0, keepdims=True)
    embedding /= max(float(np.std(embedding)), 1e-8)
    return embedding


# ---------------------------------------------------------------------------
# Visualization
# ---------------------------------------------------------------------------
def top_marker_genes(
    beta: np.ndarray,
    gene_names: np.ndarray,
    top_n: int = 3,
    min_abundance: float = 1e-3,
):
    """Find topic-enriched marker genes.

    Ranking by raw topic probability favors highly expressed housekeeping
    genes.  Ranking by fold enrichment over the average topic while requiring
    a minimum share of the topic (``min_abundance``) highlights cell-type
    markers while suppressing ultra-rare genes.
    """
    mean_beta = beta.mean(axis=0)
    markers = []
    for topic_idx in range(beta.shape[0]):
        enrichment = np.log(
            (beta[topic_idx] + 1e-8) / (mean_beta + 1e-8)
        )
        enrichment = np.where(beta[topic_idx] >= min_abundance, enrichment, -np.inf)
        order = np.argsort(enrichment)[::-1]
        if not np.isfinite(enrichment[order[0]]):
            order = np.argsort(beta[topic_idx])[::-1]
        chosen = []
        for idx in order:
            name = str(gene_names[idx])
            if name not in chosen:
                chosen.append(name)
            if len(chosen) >= top_n:
                break
        markers.append(chosen)
    return markers


def save_topic_figure(
    embedding: np.ndarray,
    topic_proportions: np.ndarray,
    beta: np.ndarray,
    gene_names: np.ndarray,
    output_path: Path,
    title: str = "Amortized LDA (10 topics) on PBMC 10K",
):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    n_cells, n_topics = topic_proportions.shape
    dominant_topic = topic_proportions.argmax(axis=1)
    dominant_prop = topic_proportions.max(axis=1)
    markers = top_marker_genes(beta, gene_names, top_n=3)

    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.titlesize": 11,
            "axes.labelsize": 9,
            "figure.titlesize": 16,
        }
    )

    # Layout: 3 rows x 4 columns = 12 panels.  Panel 1 is the dominant-topic
    # overview; panels 2-11 are per-topic proportion maps; panel 12 shows
    # the number of cells with each topic as their dominant topic.
    fig, axes = plt.subplots(3, 4, figsize=(19, 13), constrained_layout=True)
    axes = axes.ravel()

    # Palette for the 10 topics.
    cmap_topics = plt.get_cmap("tab10")
    overview_ax = axes[0]
    for k in range(n_topics):
        mask = dominant_topic == k
        overview_ax.scatter(
            embedding[mask, 0],
            embedding[mask, 1],
            s=4.0,
            color=cmap_topics(k % 10),
            alpha=0.65,
            linewidths=0,
            rasterized=True,
            label=f"T{k + 1}",
        )
    overview_ax.set_title("Dominant topic (argmax proportion)", fontweight="bold")
    overview_ax.set_xlabel("UMAP 1")
    overview_ax.set_ylabel("UMAP 2")
    overview_ax.legend(
        markerscale=2.5,
        fontsize=8,
        loc="best",
        frameon=False,
        ncol=2,
        handletextpad=0.2,
        columnspacing=0.7,
    )

    # Per-topic UMAPs colored by topic proportion.
    for k in range(n_topics):
        ax = axes[k + 1]
        values = topic_proportions[:, k]
        order = np.argsort(values)
        sc = ax.scatter(
            embedding[order, 0],
            embedding[order, 1],
            c=values[order],
            cmap="magma",
            s=3.5,
            alpha=0.75,
            linewidths=0,
            rasterized=True,
            vmin=0.0,
            vmax=max(float(np.quantile(values, 0.995)), 1e-4),
        )
        marker_text = ", ".join(markers[k])
        ax.set_title(
            f"Topic {k + 1}: {marker_text}\n"
            f"mean={values.mean():.3f}, max={values.max():.3f}",
            fontsize=9.5,
        )
        ax.set_xlabel("UMAP 1")
        ax.set_ylabel("UMAP 2")
        cbar = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.02)
        cbar.ax.tick_params(labelsize=7)
        cbar.set_label("proportion", fontsize=8)

    # Topic abundance summary.
    summary_ax = axes[11]
    counts = np.bincount(dominant_topic, minlength=n_topics)
    means = topic_proportions.mean(axis=0)
    y_pos = np.arange(n_topics)
    summary_ax.barh(y_pos, counts, color=[cmap_topics(k % 10) for k in range(n_topics)], alpha=0.85)
    for k in range(n_topics):
        summary_ax.text(
            counts[k] + max(counts) * 0.01,
            k,
            f"{counts[k]} ({means[k] * 100:.1f}%)",
            va="center",
            fontsize=8,
        )
    summary_ax.set_yticks(y_pos)
    summary_ax.set_yticklabels([f"T{k + 1}" for k in range(n_topics)])
    summary_ax.invert_yaxis()
    summary_ax.set_xlim(0, max(counts) * 1.35 + 1)
    summary_ax.set_xlabel("Cells with topic as dominant")
    summary_ax.set_title("Topic abundance", fontweight="bold")
    summary_ax.spines["top"].set_visible(False)
    summary_ax.spines["right"].set_visible(False)

    for ax in axes[:11]:
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.set_xticks([])
        ax.set_yticks([])

    fig.suptitle(
        f"{title}\n"
        f"{n_cells:,} cells  •  {n_topics} topics  •  "
        f"{topic_proportions.shape[1]} topic proportions per cell  •  UMAP of topic proportions",
        fontweight="bold",
    )
    fig.savefig(output_path, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    root = Path(__file__).resolve().parent
    dataset_path = root / "benchmark" / "datasets" / "pbmc" / "pbmc_10k_protein_v3.h5ad"
    output_path = root / "pred_results" / "topic_modeling_pred.png"

    if not dataset_path.exists():
        raise FileNotFoundError(f"Dataset not found: {dataset_path}")

    n_topics = 10
    seed = 42
    epochs = int(os.environ.get("LDA_EPOCHS", "120"))

    print(f"Loading PBMC 10K data from {dataset_path}", flush=True)
    counts, gene_names, hvg_mask = load_pbmc_counts(dataset_path)
    print(
        f"Loaded counts: {counts.shape[0]:,} cells x {counts.shape[1]:,} HVGs "
        f"(of {hvg_mask.size:,} genes)",
        flush=True,
    )

    features = preprocess_counts(counts)
    print("Initializing topic-gene distributions with NMF...", flush=True)
    initial_beta = initialize_topic_distribution(counts, n_topics=n_topics, seed=seed)
    print("Training amortized LDA with 10 topics...", flush=True)
    model, topic_proportions, beta = train_amortized_lda(
        features,
        counts,
        n_topics=n_topics,
        epochs=epochs,
        batch_size=256,
        learning_rate=2e-3,
        cell_topic_prior=0.1,
        kl_warmup_epochs=10,
        initial_topic_beta=initial_beta,
        seed=seed,
    )

    # Save per-cell topic proportions and topic-gene distributions alongside the
    # figure for reproducibility/inspection.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        output_path.parent / "lda_topic_results.npz",
        topic_proportions=topic_proportions,
        topic_gene_distribution=beta,
        genes=np.asarray([str(g) for g in gene_names]),
    )

    marker_table = top_marker_genes(beta, gene_names, top_n=5)
    usage = topic_proportions.argmax(axis=1)
    print("\nLearned topics (top marker genes by topic-gene probability):", flush=True)
    for k in range(n_topics):
        dominant_count = int((usage == k).sum())
        print(
            f"  Topic {k + 1:2d}: mean proportion={topic_proportions[:, k].mean():.4f} | "
            f"dominant cells={dominant_count:4d} | top genes: {', '.join(marker_table[k])}",
            flush=True,
        )

    print("\nComputing UMAP embedding of the topic proportions...", flush=True)
    # A square-root (Hellinger-type) variance-stabilizing transform keeps
    # low-abundance topics visible in the neighborhood graph; colors in the
    # figure always show the raw topic proportions.
    umap_features = np.sqrt(np.maximum(topic_proportions, 0.0)).astype(np.float32)
    embedding = compute_umap_embedding(
        umap_features,
        n_neighbors=15,
        min_dist=0.1,
        random_state=seed,
    )

    print(f"Saving figure to {output_path}", flush=True)
    save_topic_figure(
        embedding,
        topic_proportions,
        beta,
        gene_names,
        output_path,
        title="Amortized LDA (10 topics) on PBMC 10K",
    )
    print("Done.", flush=True)


if __name__ == "__main__":
    main()
