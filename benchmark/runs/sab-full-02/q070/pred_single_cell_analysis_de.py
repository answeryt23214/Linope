#!/usr/bin/env python3
"""
Single-cell differential expression analysis with a VAE
=======================================================

Standalone pipeline (no anndata / scanpy / scvi-tools required, only
numpy + scipy + torch + h5py + matplotlib):

1.  Read the subsampled HCA AnnData file (``hca_subsampled_20k.h5ad``) directly
    from HDF5 with h5py (raw UMI counts, genes, ``obs['cell_type']``).
2.  Quality control (drop unassigned / doublet labels and empty cells),
    library-size normalisation + log1p and Seurat-style highly-variable-gene
    selection (binned dispersion, computed with a streaming pass so the dense
    matrix never has to be materialised for all 26k genes).
3.  Train a variational autoencoder on the raw counts of the selected genes
    (negative-binomial likelihood, softmax gene-rate decoder and an explicit
    library-size term -- i.e. the same generative model as scVI).  The KL term
    is linearly warmed up to avoid posterior collapse.
4.  Denoise every cell with the trained decoder (posterior mean gene rates,
    scaled to a 1e4 library size).
5.  One-vs-all differential expression (DE) test for every cell type:
    two-sided Welch t-test on the log1p denoised expression, log2 fold change
    on the normalised denoised expression, Benjamini-Hochberg FDR correction.
    The statistics are computed from streaming per-group summary statistics.
6.  Extract the top markers of every cell type from the DE results and save
    the marker / full DE tables.
7.  Dotplot of the top markers (dot size = fraction of cells expressing the
    gene, colour = z-scored mean log-normalised expression) with the cell types
    ordered by a hierarchical-clustering dendrogram, saved as a PNG figure.

Usage
-----
    python pred_single_cell_analysis_de.py
    python pred_single_cell_analysis_de.py --epochs 150 --n-hvg 4000

Outputs
-------
    pred_results/hca_cell_type_de.png            (required figure)
    pred_results/hca_cell_type_de_markers.csv    (top markers per cell type)
    pred_results/hca_cell_type_de_full.csv       (full 1-vs-all DE table)
    pred_results/hca_cell_type_de_stats.json     (run summary / metrics)
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import time
from pathlib import Path

import h5py
import numpy as np
import scipy.sparse as sp
from scipy import stats as sstats
from scipy.cluster.hierarchy import dendrogram, linkage
from scipy.spatial.distance import pdist

import torch
import torch.nn as nn

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import to_rgb  # noqa: E402

SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_INPUT = "benchmark/datasets/hca/hca_subsampled_20k.h5ad"
DEFAULT_OUTDIR = "pred_results"
DEFAULT_FIGURE = "pred_results/hca_cell_type_de.png"


# --------------------------------------------------------------------------- #
# 1. HDF5 / AnnData reading
# --------------------------------------------------------------------------- #
def _decode(values) -> np.ndarray:
    """Decode a numpy array of bytes/str into an object array of str."""
    out = []
    for v in values:
        if isinstance(v, (bytes, np.bytes_)):
            out.append(v.decode("utf-8"))
        else:
            out.append(str(v))
    return np.asarray(out, dtype=object)


def _read_dataframe(group: h5py.Group) -> dict:
    """Read an AnnData-encoded dataframe group into a dict of numpy arrays."""
    cols = group.attrs.get("column-order", [])
    cols = [c.decode() if isinstance(c, bytes) else str(c) for c in cols]
    index = _decode(group["_index"][:])
    out = {"_index": index}
    categories = group.get("__categories")
    for col in cols:
        if col not in group:
            continue
        values = group[col][:]
        if categories is not None and col in categories:
            cats = _decode(categories[col][:])
            values = cats[values.astype(np.int64)]
        out[col] = values
    return out


def read_h5ad(path: Path):
    """Minimal h5ad reader -> (csr counts, obs dict, var dict, uns dict)."""
    with h5py.File(path, "r") as handle:
        x = handle["X"]
        if isinstance(x, h5py.Dataset):  # dense matrix
            matrix = sp.csr_matrix(np.asarray(x[:], dtype=np.float32))
        else:
            shape = tuple(int(s) for s in x.attrs["shape"])
            matrix = sp.csr_matrix(
                (
                    x["data"][:].astype(np.float32),
                    x["indices"][:].astype(np.int32),
                    x["indptr"][:].astype(np.int64),
                ),
                shape=shape,
            )
        obs = _read_dataframe(handle["obs"])
        var = _read_dataframe(handle["var"])
        uns = {}
        if "uns" in handle:
            for key in handle["uns"]:
                obj = handle["uns"][key]
                if isinstance(obj, h5py.Dataset) and obj.dtype == object:
                    uns[key] = _decode(obj[:])
    return matrix, obs, var, uns


# --------------------------------------------------------------------------- #
# 2. Pre-processing / HVG selection
# --------------------------------------------------------------------------- #
def log_normalise(dense: np.ndarray, lib: np.ndarray, target_sum: float = 1e4):
    """Library-size normalisation (CP10K) followed by log1p, returned as float32."""
    dense = np.asarray(dense, dtype=np.float32)
    lib = np.maximum(np.asarray(lib, dtype=np.float32).reshape(-1, 1), 1.0)
    out = dense / lib * np.float32(target_sum)
    np.log1p(out, out=out)
    return out


def gene_mean_var_lognorm(counts: sp.csr_matrix, chunk: int = 2000):
    """Mean / variance of log1p(CP10K) expression per gene (streaming pass)."""
    n_cells, n_genes = counts.shape
    lib = np.asarray(counts.sum(axis=1)).ravel().astype(np.float64)
    total = np.zeros(n_genes, dtype=np.float64)
    total_sq = np.zeros(n_genes, dtype=np.float64)
    for start in range(0, n_cells, chunk):
        stop = min(start + chunk, n_cells)
        block = counts[start:stop].toarray().astype(np.float32)
        norm = log_normalise(block, lib[start:stop])
        total += norm.sum(axis=0, dtype=np.float64)
        total_sq += np.square(norm, dtype=np.float64).sum(axis=0)
    mean = total / n_cells
    var = np.maximum(total_sq / n_cells - mean**2, 0.0)
    return mean, var


def select_hvg(counts: sp.csr_matrix, n_top: int = 4000, min_cells: int = 10, n_bins: int = 20):
    """Seurat-style HVG selection: dispersion normalised within mean-expression bins."""
    n_genes = counts.shape[1]
    nnz_per_gene = np.asarray((counts > 0).sum(axis=0)).ravel()
    expressed = nnz_per_gene >= min_cells
    mean, var = gene_mean_var_lognorm(counts)
    with np.errstate(divide="ignore", invalid="ignore"):
        dispersion = np.where(mean > 0, var / np.maximum(mean, 1e-12), 0.0)

    idx = np.where(expressed)[0]
    if idx.size <= n_top:
        return idx

    edges = np.quantile(mean[idx], np.linspace(0, 1, n_bins + 1))
    edges[0], edges[-1] = -np.inf, np.inf
    bin_id = np.clip(np.searchsorted(edges[1:-1], mean[idx], side="right"), 0, n_bins - 1)
    norm_disp = np.zeros(idx.size, dtype=np.float64)
    for b in range(n_bins):
        sel = bin_id == b
        if sel.sum() < 2:
            continue
        d = dispersion[idx[sel]]
        norm_disp[sel] = (d - d.mean()) / (d.std() + 1e-12)

    order = np.argsort(-norm_disp)
    hvg = idx[order[:n_top]]
    return np.sort(hvg)  # keep the original genome order


# --------------------------------------------------------------------------- #
# 3. VAE (scVI-style negative binomial model) on raw counts
# --------------------------------------------------------------------------- #
class VAE(nn.Module):
    """Variational autoencoder with a negative-binomial count likelihood."""

    def __init__(self, n_genes: int, n_latent: int = 10, n_hidden: int = 128,
                 n_layers: int = 2, dropout_rate: float = 0.1):
        super().__init__()
        self.n_genes = n_genes
        self.n_latent = n_latent

        enc = [nn.Linear(n_genes, n_hidden), nn.BatchNorm1d(n_hidden), nn.ReLU(),
               nn.Dropout(dropout_rate)]
        for _ in range(n_layers - 1):
            enc += [nn.Linear(n_hidden, n_hidden), nn.BatchNorm1d(n_hidden), nn.ReLU(),
                    nn.Dropout(dropout_rate)]
        self.encoder = nn.Sequential(*enc)
        self.z_loc = nn.Linear(n_hidden, n_latent)
        self.z_log_var = nn.Linear(n_hidden, n_latent)

        dec = [nn.Linear(n_latent, n_hidden), nn.BatchNorm1d(n_hidden), nn.ReLU()]
        for _ in range(n_layers - 1):
            dec += [nn.Linear(n_hidden, n_hidden), nn.BatchNorm1d(n_hidden), nn.ReLU()]
        self.decoder = nn.Sequential(*dec)
        self.decoder_out = nn.Linear(n_hidden, n_genes)
        # per-gene inverse dispersion of the negative binomial
        self.log_theta = nn.Parameter(torch.zeros(n_genes))

    def encode(self, x):
        h = self.encoder(x)
        return self.z_loc(h), self.z_log_var(h)

    def decode_rates(self, z):
        """Gene expression rate (sums to one per cell) for latent codes z."""
        return torch.softmax(self.decoder_out(self.decoder(z)), dim=-1)

    def forward(self, x, libsize):
        loc, log_var = self.encode(x)
        std = torch.exp(0.5 * log_var)
        eps = torch.randn_like(std)
        z = loc + std * eps
        rates = self.decode_rates(z)
        return rates * libsize, rates, loc, log_var

    def loss(self, x, libsize, kl_weight: float = 1.0):
        mu, _rates, loc, log_var = self.forward(x, libsize)
        theta = torch.exp(torch.clamp(self.log_theta, -8.0, 8.0)).unsqueeze(0)
        mu = torch.clamp(mu, min=1e-9, max=1e7)
        theta = torch.clamp(theta, min=1e-9)
        nb_log_prob = (
            x * torch.log(mu / (mu + theta))
            + theta * torch.log(theta / (mu + theta))
            + torch.lgamma(x + theta)
            - torch.lgamma(theta)
            - torch.lgamma(x + 1.0)
        )
        nll = -nb_log_prob.sum(dim=1).mean()
        kl = 0.5 * (loc.pow(2) + log_var.exp() - 1.0 - log_var).sum(dim=1).mean()
        return nll + kl_weight * kl, nll, kl


def train_vae(counts: sp.csr_matrix, n_latent: int, epochs: int, batch_size: int,
              lr: float, kl_warmup: int, seed: int, log_every: int = 10):
    """Mini-batch training of the VAE on raw counts."""
    n_cells, n_genes = counts.shape
    lib = np.asarray(counts.sum(axis=1)).ravel().astype(np.float32)

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = VAE(n_genes, n_latent=n_latent)
    optimiser = torch.optim.Adam(model.parameters(), lr=lr, weight_decay=1e-5)
    history = []

    for epoch in range(1, epochs + 1):
        model.train()
        kl_weight = min(1.0, epoch / max(1, kl_warmup))
        order = rng.permutation(n_cells)
        tot_loss = tot_nll = tot_kl = 0.0
        n_batches = 0
        for start in range(0, n_cells, batch_size):
            idx = order[start:start + batch_size]
            if idx.size < 2:  # BatchNorm needs more than one observation
                continue
            xb = torch.from_numpy(np.asarray(counts[idx].todense(), dtype=np.float32))
            lib_b = torch.from_numpy(lib[idx]).unsqueeze(1)
            loss, nll, kl = model.loss(xb, lib_b, kl_weight)
            optimiser.zero_grad(set_to_none=True)
            loss.backward()
            optimiser.step()
            tot_loss += float(loss.detach())
            tot_nll += float(nll.detach())
            tot_kl += float(kl.detach())
            n_batches += 1
        history.append(
            {"epoch": epoch, "loss": tot_loss / n_batches, "nll": tot_nll / n_batches,
             "kl": tot_kl / n_batches}
        )
        if log_every and (epoch % log_every == 0 or epoch == 1 or epoch == epochs):
            print(f"  epoch {epoch:4d}/{epochs}  loss={tot_loss / n_batches:9.2f}  "
                  f"nll={tot_nll / n_batches:9.2f}  kl={tot_kl / n_batches:8.2f}  "
                  f"kl_weight={kl_weight:.2f}", flush=True)
    model.eval()
    return model, history


# --------------------------------------------------------------------------- #
# 4./5. Denoising + streaming one-vs-all DE summary statistics
# --------------------------------------------------------------------------- #
@torch.no_grad()
def collect_group_statistics(model: VAE, counts: sp.csr_matrix, labels: np.ndarray,
                            groups, batch_size: int = 512):
    """Streaming pass over the data collecting per-cell-type summary stats.

    Observed (log1p CP10K) and VAE-denoised (decoder rate scaled to CP10K)
    statistics are accumulated per cell type so the DE test can be evaluated
    group-vs-rest from sufficient statistics only.
    """
    model.eval()
    n_cells, n_genes = counts.shape
    n_groups = len(groups)
    lookup = {g: i for i, g in enumerate(groups)}
    gi = np.asarray([lookup[l] for l in labels], dtype=np.int64)
    lib_all = np.asarray(counts.sum(axis=1)).ravel().astype(np.float32)

    stats = {
        "n_cells": np.zeros(n_groups, dtype=np.int64),
        "obs_log_sum": np.zeros((n_groups, n_genes), dtype=np.float64),
        "obs_detected": np.zeros((n_groups, n_genes), dtype=np.float64),
        "den_sum": np.zeros((n_groups, n_genes), dtype=np.float64),
        "den_log_sum": np.zeros((n_groups, n_genes), dtype=np.float64),
        "den_log_sqsum": np.zeros((n_groups, n_genes), dtype=np.float64),
    }

    for start in range(0, n_cells, batch_size):
        stop = min(start + batch_size, n_cells)
        dense = np.asarray(counts[start:stop].todense(), dtype=np.float32)
        lib = lib_all[start:stop]
        obs_log = log_normalise(dense, lib)                      # observed, log1p CP10K
        loc, _ = model.encode(torch.from_numpy(dense))
        den = model.decode_rates(loc).numpy() * 1e4              # denoised, CP10K
        den_log = np.log1p(den)
        den_log_sq = np.square(den_log)

        for k in range(n_groups):
            mask = gi[start:stop] == k
            if not mask.any():
                continue
            stats["n_cells"][k] += int(mask.sum())
            stats["obs_log_sum"][k] += obs_log[mask].sum(axis=0, dtype=np.float64)
            stats["obs_detected"][k] += (dense[mask] > 0).sum(axis=0)
            stats["den_sum"][k] += den[mask].sum(axis=0, dtype=np.float64)
            stats["den_log_sum"][k] += den_log[mask].sum(axis=0, dtype=np.float64)
            stats["den_log_sqsum"][k] += den_log_sq[mask].sum(axis=0, dtype=np.float64)
    return stats


def bh_fdr(pvals: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg FDR correction."""
    p = np.asarray(pvals, dtype=np.float64)
    n = p.size
    order = np.argsort(p)
    ranked = p[order] * n / np.arange(1, n + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n, dtype=np.float64)
    out[order] = np.clip(ranked, 0.0, 1.0)
    return out


def one_vs_all_de(stats: dict, groups, genes: np.ndarray, eps: float = 1e-6):
    """One-vs-all Welch t-test + log2 fold change for every cell type."""
    n_groups = len(groups)
    n_tot = int(stats["n_cells"].sum())
    totals = {
        "den_sum": stats["den_sum"].sum(axis=0),
        "den_log_sum": stats["den_log_sum"].sum(axis=0),
        "den_log_sqsum": stats["den_log_sqsum"].sum(axis=0),
        "obs_log_sum": stats["obs_log_sum"].sum(axis=0),
        "obs_detected": stats["obs_detected"].sum(axis=0),
    }

    tables = {}
    for k, group in enumerate(groups):
        n1 = int(stats["n_cells"][k])
        n2 = n_tot - n1
        # mean / variance of the log1p denoised expression
        m1 = stats["den_log_sum"][k] / n1
        m2 = (totals["den_log_sum"] - stats["den_log_sum"][k]) / n2
        v1 = (stats["den_log_sqsum"][k] - n1 * m1**2) / max(n1 - 1, 1)
        v2 = ((totals["den_log_sqsum"] - stats["den_log_sqsum"][k]) - n2 * m2**2) / max(n2 - 1, 1)
        v1 = np.maximum(v1, 1e-12)
        v2 = np.maximum(v2, 1e-12)
        se2 = v1 / n1 + v2 / n2
        t_stat = (m1 - m2) / np.sqrt(se2)
        dof = se2**2 / ((v1 / n1) ** 2 / max(n1 - 1, 1) + (v2 / n2) ** 2 / max(n2 - 1, 1))
        pval = 2.0 * sstats.t.sf(np.abs(t_stat), np.maximum(dof, 1.0))
        pval = np.clip(np.nan_to_num(pval, nan=1.0), 1e-300, 1.0)

        # log2 fold change on the normalised denoised expression
        mu1 = stats["den_sum"][k] / n1
        mu2 = (totals["den_sum"] - stats["den_sum"][k]) / n2
        lfc = np.log2((mu1 + eps) / (mu2 + eps))

        padj = bh_fdr(pval)
        # combined ranking score (scanpy-like): significant + specific
        score = lfc * (-np.log10(pval))

        pct_in = stats["obs_detected"][k] / n1
        pct_out = (totals["obs_detected"] - stats["obs_detected"][k]) / n2
        mean_in = stats["obs_log_sum"][k] / n1
        mean_out = (totals["obs_log_sum"] - stats["obs_log_sum"][k]) / n2

        tables[group] = {
            "gene": genes,
            "lfc": lfc,
            "t_stat": t_stat,
            "pval": pval,
            "padj": padj,
            "score": score,
            "pct_in": pct_in,
            "pct_out": pct_out,
            "mean_in": mean_in,
            "mean_out": mean_out,
            "n_cells_in": n1,
            "n_cells_out": n2,
        }
    return tables


def extract_markers(de_tables: dict, groups, n_top: int = 5, min_lfc: float = 0.25,
                    max_padj: float = 0.05, min_pct_in: float = 0.10,
                    min_pct_diff: float = 0.05):
    """Top specific markers per cell type from the 1-vs-all DE results.

    Genes must be significantly up-regulated in the cell type (Welch t-test on the
    VAE-denoised expression, BH-FDR corrected, log2FC threshold) *and* be supported
    by the observed counts (detected in enough cells of the group, more often than
    in the rest of the cells).
    """
    markers = {}
    for group in groups:
        tab = de_tables[group]
        supported = ((tab["pct_in"] >= min_pct_in)
                     & (tab["pct_in"] - tab["pct_out"] >= min_pct_diff)
                     & (tab["mean_in"] > tab["mean_out"]))
        mask = (tab["lfc"] > min_lfc) & (tab["padj"] < max_padj) & supported
        if not mask.any():  # relax the significance thresholds, keep the support
            mask = (tab["lfc"] > 0) & supported
        if not mask.any():
            mask = tab["lfc"] > 0
        idx = np.where(mask)[0]
        order = idx[np.argsort(-tab["score"][idx])]
        markers[group] = [(str(tab["gene"][i]), float(tab["lfc"][i]), float(tab["padj"][i]),
                           float(tab["score"][i])) for i in order[:n_top]]
    return markers


# --------------------------------------------------------------------------- #
# 6. Dotplot with dendrogram over the cell types
# --------------------------------------------------------------------------- #
def cell_type_dendrogram(profiles: np.ndarray, labels):
    """Average-linkage clustering of cell-type expression profiles (correlation)."""
    n = profiles.shape[0]
    if n < 3:
        return None, np.arange(n)
    dist = pdist(profiles, metric="correlation")
    dist = np.nan_to_num(dist, nan=0.0)
    if not np.any(dist > 0):
        dist = dist + 1e-6
    z = linkage(dist, method="average")
    leaves = dendrogram(z, no_plot=True)["leaves"]
    return z, np.asarray(leaves)


def _darken(color, max_luminance: float = 0.55):
    """Darken a colour until it is readable on a white background."""
    try:
        rgb = to_rgb(color)
    except (ValueError, TypeError):
        return "black"
    luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    while luminance > max_luminance:
        rgb = tuple(max(c * 0.8, 0.15) for c in rgb)
        luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return rgb


def plot_dotplot(mean_expr, pct_expr, row_labels, gene_labels, gene_groups,
                 row_colors, gene_group_colors, out_path: Path, title: str,
                 size_legend=(0.25, 0.5, 0.75, 1.0)):
    """Dotplot: rows = cell types (dendrogram-ordered), columns = markers."""
    n_rows, n_genes = mean_expr.shape

    # hierarchical clustering of the cell types -> row (and marker group) order
    link, leaves = cell_type_dendrogram(mean_expr, row_labels)
    mean_expr = mean_expr[leaves]
    pct_expr = pct_expr[leaves]
    row_labels = [row_labels[i] for i in leaves]
    row_colors = [row_colors[i] for i in leaves]

    # keep markers grouped by their cell type, following the dendrogram order
    group_pos = {lab: i for i, lab in enumerate(row_labels)}
    col_order = sorted(range(n_genes),
                       key=lambda j: (group_pos.get(gene_groups[j], 99), j))
    mean_expr = mean_expr[:, col_order]
    pct_expr = pct_expr[:, col_order]
    gene_labels = [gene_labels[j] for j in col_order]
    gene_groups = [gene_groups[j] for j in col_order]

    # z-score the mean expression across cell types (per gene)
    z = mean_expr.astype(np.float64)
    mu = z.mean(axis=0, keepdims=True)
    sd = z.std(axis=0, keepdims=True)
    z = np.where(sd > 1e-12, (z - mu) / np.where(sd > 1e-12, sd, 1.0), 0.0)
    z = np.clip(z, -2.5, 2.5)

    # ---- figure layout (in inches so the label gutter is always large enough)
    pad_l, gap, dendro_w, label_w, side_w, pad_r = 0.20, 0.06, 1.00, 1.55, 1.45, 0.20
    dot_w = max(0.30 * n_genes, 3.0)
    top_in, bottom_in = 0.62, 1.75
    fig_w = pad_l + dendro_w + gap + label_w + dot_w + gap + side_w + pad_r
    fig_h = max(3.4, 0.40 * n_rows + top_in + bottom_in)
    axes_h = fig_h - top_in - bottom_in

    fig = plt.figure(figsize=(fig_w, fig_h), dpi=200)
    y0, h = bottom_in / fig_h, axes_h / fig_h
    ax_dend = fig.add_axes([pad_l / fig_w, y0, dendro_w / fig_w, h])
    x_dot = pad_l + dendro_w + gap + label_w
    ax = fig.add_axes([x_dot / fig_w, y0, dot_w / fig_w, h])
    x_side = x_dot + dot_w + gap
    ax_leg = fig.add_axes([(x_side + 0.05) / fig_w, y0 + 0.56 * h,
                           (side_w - 0.10) / fig_w, 0.44 * h])
    ax_cb = fig.add_axes([(x_side + 0.45) / fig_w, y0 + 0.12 * h,
                          0.14 / fig_w, 0.38 * h])

    # ---- dendrogram on the left, aligned with the dotplot rows -------------
    if link is not None:
        dendrogram(link, orientation="left", ax=ax_dend, no_labels=True,
                   color_threshold=0, above_threshold_color="black",
                   link_color_func=lambda _k: "black")
        ax_dend.set_ylim(10 * n_rows, 0)   # leaf k is drawn at y = 5 + 10k -> row k
        ax_dend.set_xlim(max(float(link[:, 2].max()), 1e-6), 0)
        for spine in ax_dend.spines.values():
            spine.set_visible(False)
        ax_dend.set_xticks([])
        ax_dend.set_yticks([])
    else:
        ax_dend.axis("off")

    # ---- dots -------------------------------------------------------------
    xs, ys = np.meshgrid(np.arange(n_genes), np.arange(n_rows))
    xs, ys = xs.ravel(), ys.ravel()
    ax.scatter(xs, ys, s=6.0 + 150.0 * pct_expr.ravel(), c=z.ravel(),
               cmap="viridis", vmin=-1.0, vmax=1.0,
               edgecolors="black", linewidths=0.25, zorder=3)

    ax.set_xlim(-0.6, n_genes - 0.4)
    ax.set_ylim(n_rows - 0.5, -0.5)        # row 0 at the top, like the dendrogram
    ax.set_xticks(np.arange(n_genes))
    ax.set_xticklabels(gene_labels, rotation=90, fontsize=8.5, fontstyle="italic")
    for tick, group in zip(ax.get_xticklabels(), gene_groups):
        tick.set_color(_darken(gene_group_colors.get(group, "black"), 0.45))
    ax.set_yticks(np.arange(n_rows))
    ax.set_yticklabels(row_labels, fontsize=9.5)
    for tick, color in zip(ax.get_yticklabels(), row_colors):
        tick.set_color(_darken(color))
        tick.set_fontweight("bold")
    ax.tick_params(axis="both", length=0)
    for spine_name in ("top", "right", "left", "bottom"):
        ax.spines[spine_name].set_visible(False)

    # thin separators between the marker blocks of different cell types
    boundaries = [j for j in range(1, n_genes) if gene_groups[j] != gene_groups[j - 1]]
    for b in boundaries:
        ax.axvline(b - 0.5, color="0.85", linewidth=0.6, zorder=1)
    ax.grid(axis="y", color="0.92", linewidth=0.6, zorder=0)

    # ---- dot-size legend --------------------------------------------------
    ax_leg.axis("off")
    ax_leg.set_xlim(0.0, 1.0)
    ax_leg.set_ylim(0.0, 1.0)
    ax_leg.text(0.0, 1.0, "fraction of cells\nexpressing", fontsize=8, va="top")
    for i, frac in enumerate(size_legend):
        y = 0.62 - 0.19 * i
        ax_leg.scatter([0.16], [y], s=6.0 + 150.0 * frac, c="0.45",
                       edgecolors="black", linewidths=0.4)
        ax_leg.text(0.42, y, f"{int(round(frac * 100))}%", fontsize=8, va="center")

    # ---- colour bar -------------------------------------------------------
    sm = plt.cm.ScalarMappable(cmap="viridis", norm=plt.Normalize(vmin=-1.0, vmax=1.0))
    sm.set_array([])
    cbar = fig.colorbar(sm, cax=ax_cb)
    cbar.set_label("mean log-norm expression\n(z-score, clipped)", fontsize=8)
    cbar.ax.tick_params(labelsize=7)

    fig.suptitle(title, fontsize=11.5, y=0.97)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return row_labels, gene_labels


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", default=DEFAULT_INPUT, help="input .h5ad file")
    p.add_argument("--outdir", default=DEFAULT_OUTDIR, help="output directory")
    p.add_argument("--figure", default=DEFAULT_FIGURE, help="output figure path")
    p.add_argument("--label-key", default="cell_type", help="obs column with cell types")
    p.add_argument("--drop-labels", default="NotAssigned,doublets",
                   help="comma separated labels excluded from the analysis")
    p.add_argument("--min-cells-per-type", type=int, default=10)
    p.add_argument("--n-hvg", type=int, default=4000, help="number of HVGs used by the VAE")
    p.add_argument("--min-cells", type=int, default=10, help="min cells a gene must be in")
    p.add_argument("--latent", type=int, default=10, help="latent dimension")
    p.add_argument("--epochs", type=int, default=120)
    p.add_argument("--batch-size", type=int, default=256)
    p.add_argument("--lr", type=float, default=1e-3)
    p.add_argument("--kl-warmup", type=int, default=30)
    p.add_argument("--n-top-markers", type=int, default=5)
    p.add_argument("--min-lfc", type=float, default=0.25)
    p.add_argument("--min-pct-in", type=float, default=0.10,
                   help="min fraction of cells of the group expressing a marker")
    p.add_argument("--min-pct-diff", type=float, default=0.05,
                   help="min difference in detection rate vs the rest of the cells")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 1))
    return p.parse_args(argv)


def resolve(path_str: str) -> Path:
    path = Path(path_str)
    return path if path.is_absolute() else (SCRIPT_DIR / path)


def main(argv=None):
    args = parse_args(argv)
    t0 = time.time()
    torch.set_num_threads(args.threads)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)

    in_path = resolve(args.input)
    out_dir = resolve(args.outdir)
    fig_path = resolve(args.figure)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---------------- load -------------------------------------------------
    print(f"[1/7] reading {in_path}")
    counts, obs, var, uns = read_h5ad(in_path)
    genes_all = np.asarray(var["_index"], dtype=str)
    labels_all = np.asarray(obs[args.label_key], dtype=str)
    print(f"      matrix: {counts.shape[0]} cells x {counts.shape[1]} genes, "
          f"{counts.nnz} non-zeros")

    drop = [s.strip() for s in args.drop_labels.split(",") if s.strip()]
    keep = ~np.isin(labels_all, drop)
    lib_all = np.asarray(counts.sum(axis=1)).ravel()
    keep &= lib_all > 0
    counts, labels = counts[keep].tocsr(), labels_all[keep]

    present, cell_counts = np.unique(labels, return_counts=True)
    groups = [g for g, n in zip(present, cell_counts) if n >= args.min_cells_per_type]
    keep2 = np.isin(labels, groups)
    counts, labels = counts[keep2].tocsr(), labels[keep2]
    groups = list(groups)
    print(f"      kept {counts.shape[0]} cells, {len(groups)} cell types:")
    for g in groups:
        print(f"        {g:<28s} {(labels == g).sum():6d}")

    # ---------------- HVG selection ---------------------------------------
    print(f"[2/7] selecting {args.n_hvg} highly variable genes")
    hvg = select_hvg(counts, n_top=args.n_hvg, min_cells=args.min_cells)
    counts_hvg = counts[:, hvg].tocsr()
    genes = genes_all[hvg]
    print(f"      {counts_hvg.shape[1]} genes kept for the VAE")

    # ---------------- train VAE -------------------------------------------
    print(f"[3/7] training VAE ({counts_hvg.shape[1]} genes, latent={args.latent}, "
          f"epochs={args.epochs})")
    model, history = train_vae(counts_hvg, n_latent=args.latent, epochs=args.epochs,
                               batch_size=args.batch_size, lr=args.lr,
                               kl_warmup=args.kl_warmup, seed=args.seed)
    print(f"      final ELBO loss: {history[-1]['loss']:.2f} "
          f"({time.time() - t0:.0f}s elapsed)")

    # ---------------- denoise + DE statistics ------------------------------
    print("[4/7] denoising cells with the VAE decoder and collecting group statistics")
    stats = collect_group_statistics(model, counts_hvg, labels, groups)

    print("[5/7] one-vs-all differential expression test per cell type")
    de_tables = one_vs_all_de(stats, groups, genes)

    # ---------------- markers ---------------------------------------------
    print(f"[6/7] extracting top {args.n_top_markers} markers per cell type")
    markers = extract_markers(de_tables, groups, n_top=args.n_top_markers,
                              min_lfc=args.min_lfc, min_pct_in=args.min_pct_in,
                              min_pct_diff=args.min_pct_diff)
    for group in groups:
        top = ", ".join(m[0] for m in markers[group])
        print(f"      {group:<28s} {top}")

    marker_rows = []
    for group in groups:
        # full stats for the selected markers
        tab = de_tables[group]
        gene_to_idx = {str(g): i for i, g in enumerate(tab["gene"])}
        for rank, (gene, lfc, padj, score) in enumerate(markers[group], start=1):
            i = gene_to_idx[gene]
            marker_rows.append({
                "cell_type": group, "rank": rank, "gene": gene,
                "lfc": tab["lfc"][i], "t_stat": tab["t_stat"][i],
                "pval": tab["pval"][i], "padj": tab["padj"][i], "score": tab["score"][i],
                "pct_in": tab["pct_in"][i], "pct_out": tab["pct_out"][i],
                "mean_lognorm_in": tab["mean_in"][i],
                "mean_lognorm_out": tab["mean_out"][i],
                "n_cells_in": tab["n_cells_in"], "n_cells_out": tab["n_cells_out"],
            })
    marker_csv = out_dir / (fig_path.stem + "_markers.csv")
    with open(marker_csv, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(marker_rows[0].keys()))
        writer.writeheader()
        for row in marker_rows:
            writer.writerow({k: (f"{v:.6g}" if isinstance(v, float) else v)
                             for k, v in row.items()})

    full_csv = out_dir / (fig_path.stem + "_full.csv")
    with open(full_csv, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["cell_type", "gene", "lfc", "t_stat", "pval", "padj", "score",
                         "pct_in", "pct_out", "mean_lognorm_in", "mean_lognorm_out"])
        for group in groups:
            tab = de_tables[group]
            for i in range(len(tab["gene"])):
                writer.writerow([group, tab["gene"][i], f"{tab['lfc'][i]:.6g}",
                                 f"{tab['t_stat'][i]:.6g}", f"{tab['pval'][i]:.6g}",
                                 f"{tab['padj'][i]:.6g}", f"{tab['score'][i]:.6g}",
                                 f"{tab['pct_in'][i]:.6g}", f"{tab['pct_out'][i]:.6g}",
                                 f"{tab['mean_in'][i]:.6g}",
                                 f"{tab['mean_out'][i]:.6g}"])

    # ---------------- dotplot ---------------------------------------------
    print("[7/7] building the dotplot (cell types ordered by dendrogram)")
    # deduplicate markers (a gene can be a marker of several cell types)
    gene_list, gene_group = [], []
    seen = set()
    for group in groups:
        for gene, _lfc, _padj, _score in markers[group]:
            if gene in seen:
                continue
            seen.add(gene)
            gene_list.append(gene)
            gene_group.append(group)
    gene_col = {g: i for i, g in enumerate(genes)}
    sel = np.array([gene_col[g] for g in gene_list])

    mean_expr = np.zeros((len(groups), len(gene_list)))
    pct_expr = np.zeros((len(groups), len(gene_list)))
    for k, group in enumerate(groups):
        tab = de_tables[group]
        mean_expr[k] = tab["mean_in"][sel]
        pct_expr[k] = tab["pct_in"][sel]

    # colours: use the dataset palette when available
    palette = uns.get(f"{args.label_key}_colors")
    category_order = None
    try:
        with h5py.File(in_path, "r") as handle:
            category_order = _decode(handle[f"obs/__categories/{args.label_key}"][:])
    except Exception:
        category_order = None
    color_map = {}
    if palette is not None and category_order is not None and len(palette) == len(category_order):
        color_map = {str(c): str(col) for c, col in zip(category_order, palette)}
    fallback = plt.cm.tab20(np.linspace(0, 1, max(len(groups), 2)))
    row_colors = [color_map.get(g, fallback[i % len(fallback)]) for i, g in enumerate(groups)]

    title = (f"VAE-based 1-vs-all differential expression: top {args.n_top_markers} markers "
             f"per cell type\n"
             f"HCA subsampled data — {counts_hvg.shape[0]} cells, {len(groups)} cell types, "
             f"{counts_hvg.shape[1]} HVGs, {args.epochs} VAE epochs")
    ordered_rows, ordered_genes = plot_dotplot(
        mean_expr, pct_expr, groups, gene_list, gene_group,
        row_colors, color_map, fig_path, title)
    print(f"      figure saved to {fig_path}")
    print(f"      cell types (dendrogram order): {', '.join(ordered_rows)}")

    summary = {
        "input": str(in_path),
        "figure": str(fig_path),
        "n_cells_analysed": int(counts_hvg.shape[0]),
        "n_genes_total": int(len(genes_all)),
        "n_genes_used": int(counts_hvg.shape[1]),
        "cell_types": {g: int((labels == g).sum()) for g in groups},
        "cell_type_dendrogram_order": list(ordered_rows),
        "markers": {g: [m[0] for m in markers[g]] for g in groups},
        "marker_gene_order_in_dotplot": list(ordered_genes),
        "vae": {"latent": args.latent, "epochs": args.epochs,
                "batch_size": args.batch_size, "lr": args.lr,
                "final_loss": history[-1]["loss"],
                "final_nll": history[-1]["nll"], "final_kl": history[-1]["kl"]},
        "de_test": {"method": "one-vs-all Welch t-test on log1p VAE-denoised expression",
                    "fold_change": "log2 ratio of mean normalised denoised expression",
                    "multiple_testing": "Benjamini-Hochberg FDR per cell type",
                    "min_lfc": args.min_lfc, "n_top_markers": args.n_top_markers},
        "outputs": {"markers_csv": str(marker_csv), "full_de_csv": str(full_csv)},
        "runtime_seconds": round(time.time() - t0, 1),
    }
    with open(out_dir / (fig_path.stem + "_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
