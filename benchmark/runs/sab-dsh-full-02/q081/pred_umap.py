#!/usr/bin/env python3
"""Create a UMAP overview of PBMC marker genes, UMI counts, and bulk labels.

The script reads the AnnData file directly with h5py (no scanpy dependency) and
writes a single multi-panel figure to ``pred_results/umap.png``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

try:
    import h5py
except ImportError:  # allow running in the benchmark's minimal environment
    _local_deps = Path(__file__).resolve().parent / ".pydeps"
    if _local_deps.exists():
        sys.path.append(str(_local_deps))
    import h5py


def _decode(value):
    """Decode bytes from HDF5 into a normal Python string."""
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _strings(dataset):
    return np.array([_decode(v) for v in dataset[:]], dtype=object)


def _read_obs_column(obs_group, name):
    """Read a plain or categorical AnnData obs column."""
    obj = obs_group[name]
    if isinstance(obj, h5py.Group):
        categories = _strings(obj["categories"])
        codes = obj["codes"][:]
        if np.any(codes < 0):
            # AnnData uses -1 for missing categorical values.
            out = np.empty(len(codes), dtype=object)
            for i, code in enumerate(codes):
                out[i] = categories[code] if code >= 0 else "NA"
            return out
        return categories[codes]
    return obj[:]


def _read_matrix(node, n_obs, n_vars):
    """Read a dense or CSR/CSC AnnData matrix into a dense float32 array."""
    if isinstance(node, h5py.Group) and all(k in node for k in ("data", "indices", "indptr")):
        data = node["data"][:]
        indices = node["indices"][:]
        indptr = node["indptr"][:]
        size = n_obs * n_vars
        out = np.zeros(size, dtype=np.float32)
        # The file stores a CSR matrix (cells x genes).
        rows = np.repeat(np.arange(n_obs), np.diff(indptr))
        out[rows * n_vars + indices] = data
        return out.reshape(n_obs, n_vars)
    return np.asarray(node[:], dtype=np.float32)


def load_h5ad(path):
    """Load the fields needed for plotting from an h5ad file."""
    with h5py.File(path, "r") as f:
        n_obs = len(f["obs"]["index"])
        umap = np.asarray(f["obsm"]["X_umap"][:], dtype=float)

        # Use normalized/log1p values from raw when available; otherwise fall back to X.
        if "raw" in f and "X" in f["raw"]:
            matrix_node = f["raw"]["X"]
            var_node = f["raw"]["var"]
        else:
            matrix_node = f["X"]
            var_node = f["var"]

        genes = _strings(var_node["index"])
        n_vars = len(genes)
        expression = _read_matrix(matrix_node, n_obs, n_vars)

        obs = f["obs"]
        n_counts = np.asarray(obs["n_counts"][:], dtype=float)
        bulk_labels = _read_obs_column(obs, "bulk_labels")

        bulk_colors = None
        bulk_categories = None
        try:
            bulk_colors_node = f["obs"]["bulk_labels"]
            if isinstance(bulk_colors_node, h5py.Group):
                bulk_categories = _strings(bulk_colors_node["categories"])
        except (KeyError, TypeError):
            pass
        try:
            raw_colors = f["uns"]["bulk_labels_colors"]
            if isinstance(raw_colors, h5py.Group):
                categories = _strings(raw_colors["categories"])
                bulk_colors = categories[raw_colors["codes"][:]]
            else:
                bulk_colors = _strings(raw_colors)
        except (KeyError, TypeError):
            pass

    return {
        "umap": umap,
        "genes": genes,
        "expression": expression,
        "n_counts": n_counts,
        "bulk_labels": np.asarray(bulk_labels, dtype=object),
        "bulk_colors": bulk_colors,
        "bulk_categories": bulk_categories,
    }


def make_figure(data, output_path):
    umap = data["umap"]
    genes = data["genes"]
    expression = data["expression"]
    n_counts = data["n_counts"]
    bulk_labels = data["bulk_labels"]
    gene_to_idx = {gene: i for i, gene in enumerate(genes)}

    # Two widely used markers for each lineage requested in the prompt.
    marker_panels = [
        ("T-cell", "CD3D"),
        ("T-cell", "CD3E"),
        ("B-cell", "MS4A1"),
        ("B-cell", "CD79A"),
        ("Plasma cell", "MZB1"),
        ("Plasma cell", "IGJ"),
        ("Monocyte", "LYZ"),
        ("Monocyte", "FCGR3A"),
        ("Dendritic", "FCER1A"),
        ("Dendritic", "CLEC10A"),
    ]
    missing = [gene for _, gene in marker_panels if gene not in gene_to_idx]
    if missing:
        raise ValueError(f"Marker gene(s) not present in the dataset: {missing}")

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9,
            "axes.titlesize": 10,
            "axes.labelsize": 8,
            "xtick.labelsize": 7,
            "ytick.labelsize": 7,
        }
    )

    ncols, nrows = 4, 3
    fig, axes = plt.subplots(nrows, ncols, figsize=(18, 13), constrained_layout=False)
    fig.patch.set_facecolor("white")

    point_size = 11
    base_alpha = 0.88
    axis_lims = (
        (umap[:, 0].min() - 0.8, umap[:, 0].max() + 0.8),
        (umap[:, 1].min() - 0.8, umap[:, 1].max() + 0.8),
    )

    def style_umap_axis(ax, xlabel=True, ylabel=True):
        ax.set_xlim(*axis_lims[0])
        ax.set_ylim(*axis_lims[1])
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_aspect("equal", adjustable="box")
        for spine in ax.spines.values():
            spine.set_color("#d0d0d0")
            spine.set_linewidth(0.7)
        if xlabel:
            ax.set_xlabel("UMAP1", labelpad=2)
        if ylabel:
            ax.set_ylabel("UMAP2", labelpad=2)

    # ------------------------------------------------------------------
    # Marker gene expression panels
    # ------------------------------------------------------------------
    lineage_colors = {
        "T-cell": "#1f77b4",
        "B-cell": "#2ca02c",
        "Plasma cell": "#9467bd",
        "Monocyte": "#d62728",
        "Dendritic": "#ff7f0e",
    }

    for panel_idx, (lineage, gene) in enumerate(marker_panels):
        ax = axes[panel_idx // ncols, panel_idx % ncols]
        expr = expression[:, gene_to_idx[gene]]
        vmax = max(float(np.percentile(expr, 99.5)), 1e-6)
        sc = ax.scatter(
            umap[:, 0],
            umap[:, 1],
            c=expr,
            s=point_size,
            cmap="viridis",
            vmin=0.0,
            vmax=vmax,
            alpha=base_alpha,
            linewidths=0,
            rasterized=False,
        )
        ax.set_title(
            f"{gene}  ·  {lineage} marker",
            color=lineage_colors.get(lineage, "#222222"),
            fontweight="bold",
            pad=6,
        )
        style_umap_axis(ax)
        cbar = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.025)
        cbar.set_label("log1p expression", fontsize=7, labelpad=2)
        cbar.ax.tick_params(labelsize=6.5, width=0.6, length=2)
        cbar.outline.set_linewidth(0.5)

    # ------------------------------------------------------------------
    # UMI counts per cell
    # ------------------------------------------------------------------
    ax_counts = axes[2, 2]
    counts_sc = ax_counts.scatter(
        umap[:, 0],
        umap[:, 1],
        c=n_counts,
        s=point_size,
        cmap="plasma",
        alpha=base_alpha,
        linewidths=0,
        rasterized=False,
    )
    ax_counts.set_title("UMI counts per cell (n_counts)", fontweight="bold", pad=6)
    style_umap_axis(ax_counts)
    cbar_counts = fig.colorbar(counts_sc, ax=ax_counts, fraction=0.046, pad=0.025)
    cbar_counts.set_label("UMI counts", fontsize=7, labelpad=2)
    cbar_counts.ax.tick_params(labelsize=6.5, width=0.6, length=2)
    cbar_counts.outline.set_linewidth(0.5)

    # ------------------------------------------------------------------
    # Bulk labels per cell (categorical)
    # ------------------------------------------------------------------
    ax_bulk = axes[2, 3]
    if data["bulk_categories"] is not None:
        category_order = [
            cat for cat in data["bulk_categories"] if np.any(bulk_labels == cat)
        ]
    else:
        category_order = sorted(set(bulk_labels.tolist()))

    # Preserve the dataset's category order and colors where possible.
    if data["bulk_categories"] is not None and data["bulk_colors"] is not None:
        n_colors = min(len(data["bulk_categories"]), len(data["bulk_colors"]))
        color_map = {
            data["bulk_categories"][i]: data["bulk_colors"][i] for i in range(n_colors)
        }
    else:
        tab10 = plt.get_cmap("tab10")
        color_map = {cat: tab10(i % 10) for i, cat in enumerate(category_order)}

    # Draw in category order so every cell is visible and the legend is stable.
    for cat in category_order:
        mask = bulk_labels == cat
        ax_bulk.scatter(
            umap[mask, 0],
            umap[mask, 1],
            c=[color_map.get(cat, "#7f7f7f")],
            s=point_size,
            alpha=base_alpha,
            linewidths=0,
            rasterized=False,
        )
    ax_bulk.set_title("Bulk labels per cell", fontweight="bold", pad=6)
    style_umap_axis(ax_bulk)

    handles = [
        Line2D(
            [0],
            [0],
            marker="o",
            color="none",
            markerfacecolor=color_map.get(cat, "#7f7f7f"),
            markeredgewidth=0,
            markersize=6,
            label=cat,
        )
        for cat in category_order
    ]
    ax_bulk.legend(
        handles=handles,
        title="Bulk label",
        title_fontsize=8,
        fontsize=7.4,
        loc="center left",
        bbox_to_anchor=(1.03, 0.5),
        frameon=False,
        handletextpad=0.4,
        labelspacing=0.45,
        borderaxespad=0.0,
    )

    fig.suptitle(
        f"PBMC UMAP: marker gene expression, UMI counts, and bulk labels (n = {len(umap)} cells)",
        fontsize=17,
        fontweight="bold",
        y=0.995,
    )

    fig.subplots_adjust(left=0.04, right=0.91, top=0.94, bottom=0.05, wspace=0.26, hspace=0.28)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight", pad_inches=0.25, facecolor="white")
    plt.close(fig)


def main():
    root = Path(__file__).resolve().parent
    default_input = root / "benchmark" / "datasets" / "pbmc_umap" / "pbmc.h5ad"
    default_output = root / "pred_results" / "umap.png"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=default_input, help="Path to pbmc.h5ad")
    parser.add_argument("--output", type=Path, default=default_output, help="Output PNG path")
    args = parser.parse_args()

    data = load_h5ad(args.input)
    make_figure(data, args.output)
    print(f"Saved UMAP figure to {args.output}")


if __name__ == "__main__":
    main()
