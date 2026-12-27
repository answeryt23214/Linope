#!/usr/bin/env python3
"""Single-cell VAE embedding, 1-vs-all differential expression, and marker dotplot.

This standalone script:
  1. Reads the HCA subsampled h5ad file directly with h5py (no AnnData/Scanpy dependency).
  2. Removes doublet/NotAssigned cells, filters genes (min total counts = 3),
     library-size normalizes to 10,000 counts per cell, and applies log1p.
  3. Trains a Gaussian VAE on the most dispersed genes and uses the learned latent
     representation to hierarchically organize cell types for a dendrogram.
  4. Runs a 1-vs-all Welch t-test with Benjamini-Hochberg FDR correction for each
     cell type and extracts the top three group-specific marker genes per cell type.
  5. Draws a Scanpy-style marker dotplot (Blues colormap, var-standardized mean
     expression, percent-expressing dot size, dendrogram, and cell-type brackets)
     and saves it to pred_results/hca_cell_type_de.png.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
# h5py is vendored in .pydeps in this benchmark environment.
for _dep_dir in (BASE_DIR / ".pydeps", Path.cwd() / ".pydeps"):
    if _dep_dir.exists():
        sys.path.insert(0, str(_dep_dir))

import h5py
import matplotlib

matplotlib.use("Agg")
import matplotlib.gridspec as gridspec
import matplotlib.pyplot as plt
import numpy as np
import scipy.sparse as sp
from matplotlib import colormaps, patches
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.path import Path as MplPath
from scipy import stats
from scipy.cluster.hierarchy import dendrogram, linkage, optimal_leaf_ordering
from scipy.spatial.distance import pdist

import torch
import torch.nn as nn


# -----------------------------------------------------------------------------
# Data loading and preprocessing
# -----------------------------------------------------------------------------
def _decode(values):
    out = []
    for v in values:
        if isinstance(v, (bytes, np.bytes_)):
            out.append(v.decode("utf-8"))
        else:
            out.append(str(v))
    return np.asarray(out, dtype=object)


def load_h5ad_counts(path: Path):
    """Read the CSR count matrix and cell_type annotations from the h5ad file."""
    with h5py.File(path, "r") as f:
        grp = f["X"]
        shape = tuple(int(v) for v in grp.attrs["shape"])
        data = grp["data"][:]
        indices = grp["indices"][:]
        indptr = grp["indptr"][:]
        counts = sp.csr_matrix((data, indices, indptr), shape=shape, dtype=np.float32)

        genes = _decode(f["var/_index"][:])
        cat_names = _decode(f["obs/__categories/cell_type"][:])
        cell_codes = f["obs/cell_type"][:].astype(np.int64)

    return counts, genes, cat_names, cell_codes


def preprocess(counts, genes, cat_names, cell_codes, dropout_types=("doublets", "NotAssigned")):
    """Remove unwanted cell types, filter genes, and normalize/log-transform."""
    drop_codes = {int(np.where(cat_names == c)[0][0]) for c in dropout_types if c in set(cat_names)}
    keep_cells = ~np.isin(cell_codes, list(drop_codes))
    counts = counts[keep_cells].tocsr()
    cell_codes = cell_codes[keep_cells]

    cats = [str(c) for c in cat_names if str(c) not in dropout_types]
    cat_to_idx = {c: i for i, c in enumerate(cats)}
    labels = np.asarray([cat_to_idx[str(cat_names[c])] for c in cell_codes], dtype=np.int64)

    # Gene filtering equivalent to scanpy.pp.filter_genes(..., min_counts=3).
    gene_sums = np.asarray(counts.sum(axis=0)).ravel()
    gene_keep = gene_sums >= 3
    counts = counts[:, gene_keep].tocsr()
    genes = genes[gene_keep]

    # Preserve raw-count mean/variance for dispersion-based HVG selection.
    raw_mean = np.asarray(counts.mean(axis=0)).ravel().astype(np.float64)
    raw_var = np.asarray(counts.power(2).mean(axis=0)).ravel().astype(np.float64) - raw_mean**2
    raw_var = np.maximum(raw_var, 0.0)

    row_sums = np.asarray(counts.sum(axis=1)).ravel().astype(np.float64)
    scale = 10000.0 / np.maximum(row_sums, 1e-8)
    linear = counts.multiply(scale[:, None]).tocsr().astype(np.float32)
    log_norm = linear.copy()
    log_norm.data = np.log1p(log_norm.data).astype(np.float32)

    return log_norm, linear, genes, cats, labels, raw_mean, raw_var


# -----------------------------------------------------------------------------
# VAE
# -----------------------------------------------------------------------------
class GaussianVAE(nn.Module):
    def __init__(self, n_genes: int, hidden: int = 128, latent: int = 10):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Linear(n_genes, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
        )
        self.mu = nn.Linear(hidden, latent)
        self.logvar = nn.Linear(hidden, latent)
        self.decoder = nn.Sequential(
            nn.Linear(latent, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
            nn.Linear(hidden, n_genes),
        )

    def forward(self, x):
        h = self.encoder(x)
        mu = self.mu(h)
        logvar = self.logvar(h).clamp(-8.0, 8.0)
        z = mu + torch.randn_like(mu) * torch.exp(0.5 * logvar)
        recon = self.decoder(z)
        return recon, mu, logvar

    def encode(self, x):
        h = self.encoder(x)
        return self.mu(h), self.logvar(h).clamp(-8.0, 8.0)


def train_vae(log_norm, raw_mean, raw_var, epochs: int = 8, batch_size: int = 256, seed: int = 0):
    """Train the VAE on the 1,500 most dispersed genes and return latent embeddings."""
    torch.set_num_threads(min(4, max(1, torch.get_num_threads())))
    torch.manual_seed(seed)
    np.random.seed(seed)

    dispersion = np.log((raw_var + 1e-12) / (raw_mean + 1e-12))
    hvg_idx = np.argsort(-dispersion)[:1500]
    hvg_idx.sort()
    x_hvg = log_norm[:, hvg_idx].toarray().astype(np.float32)
    n_cells, n_genes = x_hvg.shape

    model = GaussianVAE(n_genes=n_genes, hidden=128, latent=10)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    data_tensor = torch.from_numpy(x_hvg)

    last_loss = None
    for epoch in range(epochs):
        model.train()
        perm = torch.randperm(n_cells)
        epoch_loss = 0.0
        for start in range(0, n_cells, batch_size):
            idx = perm[start : start + batch_size]
            xb = data_tensor[idx]
            optimizer.zero_grad()
            recon, mu, logvar = model(xb)
            rec_loss = ((recon - xb) ** 2).sum(dim=1).mean() / n_genes
            kl_loss = (-0.5 * (1.0 + logvar - mu**2 - logvar.exp()).sum(dim=1)).mean() / n_genes
            loss = rec_loss + 0.001 * kl_loss
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.item()) * len(idx)
        last_loss = epoch_loss / n_cells
        print(f"  VAE epoch {epoch + 1:02d}/{epochs}  loss={last_loss:.5f}", flush=True)

    model.eval()
    mus = []
    with torch.no_grad():
        for start in range(0, n_cells, 512):
            mu, _ = model.encode(data_tensor[start : start + 512])
            mus.append(mu.numpy())
    latent = np.vstack(mus)
    return latent, hvg_idx, last_loss


# -----------------------------------------------------------------------------
# Differential expression and marker selection
# -----------------------------------------------------------------------------
def bh_fdr(p_values: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg FDR adjustment."""
    p = np.asarray(p_values, dtype=np.float64)
    order = np.argsort(p)
    ranked = p[order] * p.size / np.arange(1, p.size + 1, dtype=np.float64)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty_like(ranked)
    out[order] = np.clip(ranked, 0.0, 1.0)
    return out


def group_statistics(log_norm, linear, genes, cats, labels):
    """Compute per-cell-type means, variances, detection fractions, and linear means."""
    n_cells = log_norm.shape[0]
    n_genes = log_norm.shape[1]
    k = len(cats)
    mean_log = np.zeros((k, n_genes), dtype=np.float32)
    var_log = np.zeros((k, n_genes), dtype=np.float32)
    mean_lin = np.zeros((k, n_genes), dtype=np.float32)
    frac = np.zeros((k, n_genes), dtype=np.float32)

    for i in range(k):
        mask = labels == i
        sub = log_norm[mask]
        sub_lin = linear[mask]
        m = np.asarray(sub.mean(axis=0)).ravel().astype(np.float32)
        m2 = np.asarray(sub.power(2).mean(axis=0)).ravel().astype(np.float32)
        mean_log[i] = m
        var_log[i] = np.maximum(m2 - m**2, 0.0)
        mean_lin[i] = np.asarray(sub_lin.mean(axis=0)).ravel().astype(np.float32)
        frac[i] = np.asarray((sub > 0).mean(axis=0)).ravel().astype(np.float32)

    return mean_log, var_log, mean_lin, frac


def differential_expression(mean_log, var_log, mean_lin, frac, genes, cats, labels,
                            n_markers: int = 3):
    """Run 1-vs-all Welch t-tests and extract top group-specific markers per cell type."""
    cell_counts = np.bincount(labels, minlength=len(cats)).astype(np.float64)
    n_cells = float(cell_counts.sum())

    total_log_sum = mean_log.sum(axis=0).astype(np.float64)
    total_var_sum = var_log.sum(axis=0).astype(np.float64)
    total_lin_sum = mean_lin.sum(axis=0).astype(np.float64)

    marker_sets = {}
    de_tables = {}

    for i, cell_type in enumerate(cats):
        ng = cell_counts[i]
        nr = n_cells - ng
        mean_g = mean_log[i].astype(np.float64)
        mean_r = (total_log_sum - mean_g * ng) / nr
        var_g = var_log[i].astype(np.float64)
        var_r = np.maximum((total_var_sum - var_g * ng) / nr, 0.0)

        se2 = var_g / ng + var_r / nr
        t_stat = (mean_g - mean_r) / np.sqrt(se2 + 1e-12)
        denom_df = (var_g / ng) ** 2 / max(ng - 1, 1) + (var_r / nr) ** 2 / max(nr - 1, 1)
        df = (se2**2) / (denom_df + 1e-12)
        p_val = 2.0 * stats.t.sf(np.abs(t_stat), df)
        p_val = np.where(np.isfinite(p_val), p_val, 1.0)
        p_adj = bh_fdr(p_val)

        lin_g = mean_lin[i].astype(np.float64)
        lin_r = (total_lin_sum - lin_g * ng) / nr
        log2_fc = np.log2((lin_g + 0.05) / (np.maximum(lin_r, 0.0) + 0.05))

        # Specificity versus the most similar other cell type.
        other_lin = np.delete(mean_lin, i, axis=0).astype(np.float64)
        max_other = other_lin.max(axis=0)
        specificity = np.log((lin_g + 0.05) / (np.maximum(max_other, 0.0) + 0.05))

        detection = frac[i].astype(np.float64)
        # Balance effect size, statistical evidence, specificity and detectability.
        marker_score = (
            np.clip(specificity, 0.0, None)
            * np.sqrt(np.clip(t_stat, 0.0, None))
            * np.minimum(detection / 0.30, 1.0)
        )

        valid = (
            (detection > 0.10)
            & (t_stat > 0.0)
            & (log2_fc > 0.0)
            & (p_adj < 0.05)
            & np.isfinite(marker_score)
        )
        if valid.sum() < n_markers:
            valid = (
                (detection > 0.10)
                & (t_stat > 0.0)
                & (log2_fc > 0.0)
                & np.isfinite(marker_score)
            )

        order = np.argsort(-np.where(valid, marker_score, -np.inf))[:n_markers]
        marker_sets[cell_type] = [str(genes[j]) for j in order]
        de_tables[cell_type] = {
            "genes": genes,
            "t_stat": t_stat,
            "p_adj": p_adj,
            "log2_fc": log2_fc,
            "specificity": specificity,
            "detection": detection,
            "score": marker_score,
        }

    return marker_sets, de_tables


# -----------------------------------------------------------------------------
# Dendrogram and dotplot
# -----------------------------------------------------------------------------
def build_dendrogram(latent, labels, cats):
    """Cluster cell types in VAE latent space (mean + std) with cosine distance."""
    k = len(cats)
    reps = []
    for i in range(k):
        z = latent[labels == i]
        reps.append(np.concatenate([z.mean(axis=0), z.std(axis=0)]))
    reps = np.asarray(reps)
    condensed = pdist(reps, metric="cosine")
    z_linkage = linkage(condensed, method="weighted")
    z_linkage = optimal_leaf_ordering(z_linkage, condensed)
    info = dendrogram(z_linkage, labels=cats, no_plot=True)
    return z_linkage, info


def draw_dotplot(
    marker_sets,
    cats,
    genes,
    mean_log,
    frac,
    dendro_info,
    out_path: Path,
):
    """Render a Scanpy-style dotplot with var scaling and dendrogram-ordered groups."""
    order_labels = [str(x) for x in dendro_info["ivl"]]
    cat_to_idx = {c: i for i, c in enumerate(cats)}
    group_order = [cat_to_idx[c] for c in order_labels]
    gene_to_idx = {str(g): j for j, g in enumerate(genes)}

    # Reorder genes by the dendrogram cell-type order; three markers per group.
    row_genes = []
    row_groups = []
    pos = 0
    for c in order_labels:
        markers = marker_sets[c]
        for g in markers:
            row_genes.append(g)
        row_groups.append((pos, pos + len(markers) - 1, c))
        pos += len(markers)

    mat_mean = np.zeros((len(row_genes), len(group_order)), dtype=np.float32)
    mat_frac = np.zeros_like(mat_mean)
    for r, g in enumerate(row_genes):
        gi = gene_to_idx[g]
        for c_idx, gi_cat in enumerate(group_order):
            mat_mean[r, c_idx] = mean_log[gi_cat, gi]
            mat_frac[r, c_idx] = frac[gi_cat, gi]

    # standard_scale="var": min-max scale each gene across cell types.
    row_min = mat_mean.min(axis=1, keepdims=True)
    row_max = mat_mean.max(axis=1, keepdims=True)
    mat_scaled = np.divide(
        mat_mean - row_min,
        row_max - row_min,
        out=np.zeros_like(mat_mean),
        where=(row_max - row_min) > 1e-12,
    )

    # Match classic Scanpy DotPlot geometry (swap_axes=True).
    n_rows, n_cols = mat_scaled.shape
    category_width = 0.35
    category_height = 0.37
    group_extra_size = 0.80
    legends_width = 1.50

    mainplot_height = n_rows * category_width + group_extra_size
    mainplot_width = n_cols * category_height
    fig_height = mainplot_height + 1.0
    fig_width = mainplot_width + legends_width

    plt.rcParams["figure.dpi"] = 100
    fig = plt.figure(figsize=(fig_width, fig_height))
    wspace = 0.7 / fig_width
    outer_gs = gridspec.GridSpec(
        1,
        2,
        wspace=wspace,
        width_ratios=[mainplot_width + group_extra_size, legends_width],
    )

    var_groups_height = category_height
    spacer_height = fig_height - var_groups_height - mainplot_height
    main_gs = gridspec.GridSpecFromSubplotSpec(
        3,
        2,
        wspace=0,
        hspace=0,
        subplot_spec=outer_gs[0, 0],
        width_ratios=[mainplot_width - group_extra_size, var_groups_height],
        height_ratios=[spacer_height, group_extra_size, mainplot_height],
    )
    main_ax = fig.add_subplot(main_gs[2, 0])
    dendro_ax = fig.add_subplot(main_gs[1, 0], sharex=main_ax)
    gene_group_ax = fig.add_subplot(main_gs[2, 1], sharey=main_ax)

    # Dots: size = fraction expressing, color = scaled mean expression.
    y_grid, x_grid = np.indices(mat_scaled.shape)
    x = x_grid.flatten() + 0.5
    y = y_grid.flatten() + 0.5
    frac_flat = mat_frac.flatten().astype(np.float64)
    dot_max = np.ceil(frac_flat.max() * 10.0) / 10.0
    dot_min = 0.0
    clipped = np.clip(frac_flat, dot_min, dot_max)
    if dot_min != 0.0 or dot_max != 1.0:
        clipped = (clipped - dot_min) / (dot_max - dot_min)
    dot_sizes = clipped**1.5 * 200.0

    cmap = colormaps.get_cmap("Blues")
    norm = Normalize(vmin=0.0, vmax=1.0)
    main_ax.scatter(
        x,
        y,
        s=dot_sizes,
        color=cmap(norm(mat_scaled.flatten())),
        linewidth=0.2,
        edgecolor="black",
    )

    main_ax.set_yticks(np.arange(n_rows) + 0.5)
    main_ax.set_yticklabels(row_genes, fontsize="small")
    main_ax.set_xticks(np.arange(n_cols) + 0.5)
    main_ax.set_xticklabels(order_labels, rotation=90, ha="center", fontsize="small")
    main_ax.set_ylim(n_rows + 0.5, -0.5)
    main_ax.set_xlim(-0.3, n_cols + 0.3)
    main_ax.grid(False)

    # Dendrogram on top.
    icoord = np.asarray(dendro_info["icoord"], dtype=float)
    dcoord = np.asarray(dendro_info["dcoord"], dtype=float)
    for xs, ys in zip(icoord, dcoord):
        xs_new = (xs - 5.0) / 10.0 + 0.5
        dendro_ax.plot(xs_new, ys, color="#555555", linewidth=1.0)
    dendro_ax.tick_params(
        bottom=False, top=False, left=False, right=False,
        labelbottom=False, labeltop=False, labelleft=False, labelright=False,
    )
    for spine in dendro_ax.spines.values():
        spine.set_visible(False)

    # Brackets and abbreviated labels for the marker-gene groups.
    left = [pos[0] + 0.2 for pos in row_groups]
    right = [pos[1] + 0.7 for pos in row_groups]
    verts = []
    codes = []
    for lft, rgt in zip(left, right):
        verts.extend([(0.0, lft), (0.4, lft), (0.4, rgt), (0.0, rgt)])
        codes.extend([MplPath.MOVETO, MplPath.LINETO, MplPath.LINETO, MplPath.LINETO])
    gene_group_ax.add_patch(
        patches.PathPatch(MplPath(verts, codes), facecolor="none", lw=1.5)
    )
    for (_, _, label), lft, rgt in zip(row_groups, left, right):
        diff = rgt - lft
        short = f"{label[: int(diff * 2)]}." if diff * 2 < len(label) else label
        gene_group_ax.text(
            1.1,
            (lft + rgt) / 2.0,
            short,
            ha="right",
            va="center",
            rotation=270,
            fontsize="small",
        )
    gene_group_ax.set_xlim(0.0, 1.2)
    gene_group_ax.axis("off")

    # Legend area: size legend above horizontal colorbar, both near the bottom.
    legend_ax = fig.add_subplot(outer_gs[0, 1])
    legend_ax.axis("off")
    size_legend_height = 2.5 * 0.27
    cbar_legend_height = 2.5 * 0.08
    legend_spacer_height = 2.5 * 0.30
    top_spacer_height = max(
        fig_height - size_legend_height - cbar_legend_height - legend_spacer_height, 0.0
    )
    legend_gs = legend_ax.get_subplotspec().subgridspec(
        4,
        1,
        height_ratios=[
            top_spacer_height,
            size_legend_height,
            legend_spacer_height,
            cbar_legend_height,
        ],
    )

    # Dot-size legend.
    size_ax = fig.add_subplot(legend_gs[1])
    diff = dot_max - dot_min
    if 0.3 < diff <= 0.6:
        step = 0.1
    elif diff <= 0.3:
        step = 0.05
    else:
        step = 0.2
    size_range = np.arange(dot_max, dot_min, step * -1)[::-1]
    if dot_min != 0.0 or dot_max != 1.0:
        size_values = (size_range - dot_min) / (dot_max - dot_min)
    else:
        size_values = size_range
    legend_sizes = size_values**1.5 * 200.0
    size_ax.scatter(
        np.arange(len(legend_sizes)) + 0.5,
        np.zeros(len(legend_sizes)),
        s=legend_sizes,
        color="gray",
        edgecolor="black",
        linewidth=0.2,
        zorder=100,
    )
    size_ax.set_xticks(np.arange(len(legend_sizes)) + 0.5)
    size_ax.set_xticklabels(
        [f"{int(np.round(v * 100))}" for v in size_range], fontsize="small"
    )
    size_ax.tick_params(axis="y", left=False, labelleft=False, labelright=False)
    for spine in ("right", "top", "left", "bottom"):
        size_ax.spines[spine].set_visible(False)
    size_ax.grid(False)
    ymax = size_ax.get_ylim()[1]
    size_ax.set_ylim(-1.05 - 200.0 * 0.003, 4.0)
    size_ax.set_title("Fraction of cells\nin group (%)", y=ymax + 0.45, fontsize="small")
    xmin, xmax = size_ax.get_xlim()
    size_ax.set_xlim(xmin - 0.15, xmax + 0.5)

    # Colorbar legend.
    cbar_ax = fig.add_subplot(legend_gs[3])
    mappable = ScalarMappable(norm=norm, cmap=cmap)
    plt.colorbar(mappable, cax=cbar_ax, orientation="horizontal")
    cbar_ax.set_title("Mean expression\nin group", fontsize="small")
    cbar_ax.tick_params(labelsize="small")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)


# -----------------------------------------------------------------------------
def main():
    dataset_path = BASE_DIR / "benchmark" / "datasets" / "hca" / "hca_subsampled_20k.h5ad"
    output_path = BASE_DIR / "pred_results" / "hca_cell_type_de.png"

    print(f"Loading {dataset_path} ...", flush=True)
    counts, genes, cat_names, cell_codes = load_h5ad_counts(dataset_path)
    print(f"  raw matrix: {counts.shape[0]} cells x {counts.shape[1]} genes", flush=True)

    log_norm, linear, genes, cats, labels, raw_mean, raw_var = preprocess(
        counts, genes, cat_names, cell_codes
    )
    print(
        f"  after filtering: {log_norm.shape[0]} cells x {log_norm.shape[1]} genes, "
        f"{len(cats)} cell types",
        flush=True,
    )

    print("Training VAE on 1,500 dispersed genes ...", flush=True)
    latent, _, vae_loss = train_vae(log_norm, raw_mean, raw_var, epochs=8)

    print("Computing 1-vs-all differential expression ...", flush=True)
    mean_log, var_log, mean_lin, frac = group_statistics(
        log_norm, linear, genes, cats, labels
    )
    marker_sets, _ = differential_expression(
        mean_log, var_log, mean_lin, frac, genes, cats, labels, n_markers=3
    )
    for c in cats:
        print(f"  {c}: {', '.join(marker_sets[c])}", flush=True)

    print("Building VAE latent dendrogram and dotplot ...", flush=True)
    _, dendro_info = build_dendrogram(latent, labels, cats)
    print("  cell type order: " + " | ".join(str(x) for x in dendro_info["ivl"]), flush=True)
    draw_dotplot(marker_sets, cats, genes, mean_log, frac, dendro_info, output_path)
    print(f"Saved figure to {output_path} (final VAE loss={vae_loss:.5f})", flush=True)


if __name__ == "__main__":
    main()
