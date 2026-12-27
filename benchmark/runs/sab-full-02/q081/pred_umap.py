#!/usr/bin/env python3
"""UMAP scatter plots for a PBMC single-cell dataset.

The script draws, on the UMAP embedding stored in the .h5ad file:

* one panel per popular cell-type marker gene (T-cell, B-cell, plasma,
  monocyte and dendritic markers),
* one panel with the number of UMI counts per cell,
* one panel with the bulk cell-type labels per cell.

Everything is combined into a single figure saved to
``pred_results/umap.png``.

Only ``h5py`` + ``numpy`` + ``scipy`` + ``matplotlib`` are required, so the
program runs without ``anndata``/``scanpy`` being installed.  The .h5ad file is
read directly with ``h5py``.
"""

from __future__ import annotations

import argparse
import os
from typing import Dict, List, Optional

import h5py
import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import scipy.sparse as sp  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, Normalize  # noqa: E402

# --------------------------------------------------------------------------- #
# Marker gene panel definition (grouped by cell type)
# --------------------------------------------------------------------------- #
CELL_TYPE_MARKERS: Dict[str, List[str]] = {
    "T-cell": ["CD3D", "CD3E", "IL7R", "CD8A"],
    "B-cell": ["MS4A1", "CD79A", "CD79B"],
    "Plasma": ["MZB1", "IGJ", "IGLL5"],
    "Monocyte": ["LYZ", "CST3", "C1QA", "FCGR3A"],
    "Dendritic": ["FCER1A", "IRF8"],
}

DEFAULT_INPUT = os.path.join("benchmark", "datasets", "pbmc_umap", "pbmc.h5ad")
DEFAULT_OUTPUT = os.path.join("pred_results", "umap.png")


# --------------------------------------------------------------------------- #
# Minimal .h5ad reader (no anndata/scanpy dependency)
# --------------------------------------------------------------------------- #
def _decode(value) -> str:
    """Decode bytes coming out of an HDF5 file into a plain string."""
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _decode_array(values) -> np.ndarray:
    """Decode a 1-D array of strings into an object array of ``str``."""
    return np.array([_decode(v) for v in values], dtype=object)


def _read_sparse(node: h5py.Group) -> sp.csr_matrix:
    """Read an AnnData sparse matrix group into a csr_matrix."""
    data = np.asarray(node["data"][:])
    indices = np.asarray(node["indices"][:])
    indptr = np.asarray(node["indptr"][:])
    shape = tuple(int(x) for x in node.attrs["shape"])
    return sp.csr_matrix((data, indices, indptr), shape=shape)


def _read_matrix(node) -> np.ndarray:
    """Read a dense dataset or a sparse group as a dense numpy array."""
    if isinstance(node, h5py.Dataset):
        return np.asarray(node[...], dtype=np.float64)
    return _read_sparse(node).toarray().astype(np.float64)


def _read_dataframe(group: h5py.Group):
    """Read an AnnData-encoded dataframe (obs/var).

    Returns a ``(columns, categories)`` tuple where ``columns`` maps column
    names to numpy arrays and ``categories`` maps categorical column names to
    the stored category order (needed to reuse the stored colour palette).
    """
    columns: Dict[str, np.ndarray] = {}
    categories_order: Dict[str, List[str]] = {}
    index_key = _decode(group.attrs.get("_index", "index"))
    if index_key in group:
        columns[index_key] = _decode_array(group[index_key][:])
    for name in group.keys():
        if name in (index_key, "_index"):
            continue
        node = group[name]
        if isinstance(node, h5py.Group):
            # Categorical column: {categories, codes}
            if "categories" in node and "codes" in node:
                categories = _decode_array(node["categories"][:])
                codes = np.asarray(node["codes"][:]).astype(int)
                columns[name] = np.array(
                    [categories[c] if 0 <= c < len(categories) else "NA" for c in codes],
                    dtype=object,
                )
                categories_order[name] = [str(c) for c in categories]
        elif isinstance(node, h5py.Dataset):
            values = node[:]
            if values.dtype.kind in "SOU":
                columns[name] = _decode_array(values)
            else:
                columns[name] = np.asarray(values)
    return columns, categories_order


class H5adData:
    """Small container holding everything we need from a .h5ad file."""

    def __init__(self, path: str):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Dataset not found: {path}")

        with h5py.File(path, "r") as handle:
            self.X = _read_matrix(handle["X"])

            var_names = None
            if "var" in handle and "index" in handle["var"]:
                var_names = _decode_array(handle["var"]["index"][:])
            elif "var" in handle:
                var_names = np.array(
                    [f"gene_{i}" for i in range(self.X.shape[1])], dtype=object
                )
            self.var_names = np.asarray(var_names, dtype=object)

            self.obs, self.obs_categories = _read_dataframe(handle["obs"])

            self.obsm: Dict[str, np.ndarray] = {}
            if "obsm" in handle:
                for key in handle["obsm"].keys():
                    node = handle["obsm"][key]
                    if isinstance(node, h5py.Dataset):
                        self.obsm[key] = np.asarray(node[...], dtype=np.float64)

            # raw.X usually holds the log-normalised counts (naive expression).
            self.raw_X: Optional[np.ndarray] = None
            self.raw_var_names: Optional[np.ndarray] = None
            if "raw" in handle:
                raw = handle["raw"]
                if "X" in raw:
                    self.raw_X = _read_matrix(raw["X"])
                if "var" in raw and "index" in raw["var"]:
                    self.raw_var_names = _decode_array(raw["var"]["index"][:])

            # Colours stored by scanpy for categorical obs columns.
            self.uns_colors: Dict[str, List[str]] = {}
            if "uns" in handle:
                for key in handle["uns"].keys():
                    if key.endswith("_colors"):
                        node = handle["uns"][key]
                        if isinstance(node, h5py.Dataset):
                            self.uns_colors[key] = [
                                _decode(v) for v in node[:]
                            ]

    # -- accessors ---------------------------------------------------------
    def gene_index(self, gene: str) -> Optional[int]:
        """Index of ``gene`` in the expression matrix, or None if absent."""
        if self.raw_var_names is not None and gene in set(self.raw_var_names):
            return int(np.where(self.raw_var_names == gene)[0][0])
        if gene in set(self.var_names):
            return int(np.where(self.var_names == gene)[0][0])
        return None

    def gene_expression(self, gene: str) -> Optional[np.ndarray]:
        """Expression vector of a gene.

        Uses ``raw.X`` (log1p-normalised) when available, because the main
        ``X`` matrix of such datasets is usually scaled to zero mean, which
        makes marker plots hard to interpret.
        """
        idx = self.gene_index(gene)
        if idx is None:
            return None
        matrix = self.raw_X if self.raw_X is not None else self.X
        if idx >= matrix.shape[1]:
            matrix = self.X
        return np.asarray(matrix[:, idx], dtype=np.float64).ravel()


# --------------------------------------------------------------------------- #
# Plot helpers
# --------------------------------------------------------------------------- #
N_UMAP_EXTRAS = 2  # n_counts panel + bulk-labels panel


def _zero_grey_cmap(base_name: str = "YlOrRd", grey: str = "#d9d9d9"):
    """Sequential colormap whose lowest values are drawn in light grey."""
    base = plt.get_cmap(base_name)(np.linspace(0.0, 1.0, 256))
    base[:16] = matplotlib.colors.to_rgba(grey)
    return LinearSegmentedColormap.from_list(f"{base_name}_zero_grey", base)


def _style_axis(ax, title: str, xlabel: bool = False, ylabel: bool = False) -> None:
    ax.set_title(title, fontsize=11)
    ax.set_xticks([])
    ax.set_yticks([])
    if xlabel:
        ax.set_xlabel("UMAP 1", fontsize=9)
    if ylabel:
        ax.set_ylabel("UMAP 2", fontsize=9)
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(0.6)
        spine.set_color("#888888")


def _scatter_continuous(ax, umap, values, title, cmap, vmin=None, vmax=None,
                        cbar_label=None, point_size=9.0):
    """Scatter a continuous value on the UMAP embedding (high values on top)."""
    values = np.asarray(values, dtype=np.float64).ravel()
    order = np.argsort(values, kind="stable")  # draw low values first
    vmin = float(np.nanmin(values)) if vmin is None else vmin
    vmax = float(np.nanmax(values)) if vmax is None else vmax
    if vmax <= vmin:
        vmax = vmin + 1e-9

    scatter = ax.scatter(
        umap[order, 0],
        umap[order, 1],
        c=values[order],
        cmap=cmap,
        norm=Normalize(vmin=vmin, vmax=vmax),
        s=point_size,
        linewidths=0.0,
        rasterized=True,
    )
    cbar = ax.figure.colorbar(scatter, ax=ax, shrink=0.82, pad=0.02, aspect=18)
    cbar.ax.tick_params(labelsize=7)
    if cbar_label:
        cbar.set_label(cbar_label, fontsize=8)
    _style_axis(ax, title)
    return scatter


def _scatter_marker(ax, umap, values, title, point_size=9.0):
    """Scatter expression of a marker gene; non-expressing cells in grey."""
    values = np.asarray(values, dtype=np.float64).ravel()
    masked = np.ma.masked_where(values <= 0.0, values)
    cmap = _zero_grey_cmap("YlOrRd")
    cmap.set_bad("#d0d0d0")

    order = np.argsort(values, kind="stable")
    scatter = ax.scatter(
        umap[order, 0],
        umap[order, 1],
        c=masked[order],
        cmap=cmap,
        norm=Normalize(vmin=0.0, vmax=max(float(values.max()), 1e-9)),
        s=point_size,
        linewidths=0.0,
        rasterized=True,
    )
    cbar = ax.figure.colorbar(scatter, ax=ax, shrink=0.82, pad=0.02, aspect=18)
    cbar.ax.tick_params(labelsize=7)
    _style_axis(ax, title)
    return scatter


def _scatter_categorical(ax, umap, labels, title, colors=None, legend_anchor=(1.03, 1.0)):
    """Scatter a categorical label vector with a discrete legend.

    ``colors`` may be a mapping ``{category: color}`` (preferred, it keeps the
    palette stored in the dataset aligned with the category names) or a plain
    sequence interpreted in the dataset's category order.
    """
    labels = np.asarray([str(v) for v in labels], dtype=object)
    categories = sorted(set(labels.tolist()))

    palette: Dict[str, object] = {}
    if isinstance(colors, dict) and colors:
        for i, category in enumerate(categories):
            palette[category] = colors.get(category, plt.get_cmap("tab20")(i % 20))
    else:
        cmap = plt.get_cmap("tab20")
        for i, category in enumerate(categories):
            palette[category] = cmap(i % 20)

    for category in categories:
        mask = labels == category
        ax.scatter(
            umap[mask, 0],
            umap[mask, 1],
            s=9.0,
            c=[palette[category]],
            linewidths=0.0,
            label=f"{category} (n={int(mask.sum())})",
            rasterized=True,
        )

    _style_axis(ax, title)
    ax.legend(
        loc="upper left",
        bbox_to_anchor=legend_anchor,
        frameon=False,
        fontsize=7.5,
        markerscale=1.6,
        handletextpad=0.4,
        labelspacing=0.4,
        borderaxespad=0.0,
        title="bulk labels",
        title_fontsize=8.5,
    )
    return categories


# --------------------------------------------------------------------------- #
# Main plotting routine
# --------------------------------------------------------------------------- #
def build_figure(data: H5adData, output: str, labels_key: str = "bulk_labels",
                 counts_key: str = "n_counts", umap_key: str = "X_umap",
                 dpi: int = 150) -> str:
    # ---- embedding -------------------------------------------------------
    if umap_key not in data.obsm:
        candidates = [k for k in data.obsm if "umap" in k.lower()]
        if not candidates:
            raise KeyError(
                f"No UMAP embedding found in obsm (available: {sorted(data.obsm)})"
            )
        umap_key = candidates[0]
    umap = np.asarray(data.obsm[umap_key], dtype=np.float64)
    if umap.shape[1] < 2:
        raise ValueError(f"Embedding {umap_key} is not 2-dimensional: {umap.shape}")
    umap = umap[:, :2]

    # ---- panels ----------------------------------------------------------
    panels = []  # list of (title, kind, payload)
    missing: List[str] = []
    for cell_type, genes in CELL_TYPE_MARKERS.items():
        for gene in genes:
            values = data.gene_expression(gene)
            if values is None:
                missing.append(gene)
                continue
            panels.append((f"{gene}  [{cell_type}]", "marker", values))

    marker_count = len(panels)

    # UMI counts per cell
    if counts_key not in data.obs:
        raise KeyError(
            f"obs column '{counts_key}' not found (available: {sorted(data.obs)})"
        )
    panels.append(("UMI counts per cell (n_counts)", "counts",
                   np.asarray(data.obs[counts_key], dtype=np.float64)))

    # bulk labels per cell
    if labels_key not in data.obs:
        raise KeyError(
            f"obs column '{labels_key}' not found (available: {sorted(data.obs)})"
        )
    panels.append((f"Bulk labels per cell ({labels_key})", "labels",
                   np.asarray(data.obs[labels_key], dtype=object)))

    n_panels = len(panels)
    ncols = 5
    nrows = int(np.ceil(n_panels / ncols))
    fig, axes = plt.subplots(
        nrows, ncols, figsize=(4.3 * ncols, 4.0 * nrows), squeeze=False
    )
    flat_axes = axes.ravel()

    for idx, (title, kind, payload) in enumerate(panels):
        ax = flat_axes[idx]
        if kind == "marker":
            _scatter_marker(ax, umap, payload, title)
        elif kind == "counts":
            _scatter_continuous(
                ax, umap, payload, title, cmap="viridis", cbar_label="n_counts"
            )
        else:
            stored_colors = data.uns_colors.get(f"{labels_key}_colors")
            categories = data.obs_categories.get(labels_key, [])
            color_map = None
            if stored_colors and categories and len(stored_colors) >= len(categories):
                color_map = dict(zip(categories, stored_colors))
            _scatter_categorical(ax, umap, payload, title, colors=color_map)

    # hide unused axes (keep room free for the label legend)
    for ax in flat_axes[n_panels:]:
        ax.set_visible(False)

    fig.suptitle(
        "PBMC UMAP: marker gene expression, UMI counts and bulk labels "
        f"({umap.shape[0]} cells, {marker_count} marker genes)",
        fontsize=15,
        y=0.995,
    )
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.985), h_pad=1.6, w_pad=1.2)

    out_dir = os.path.dirname(os.path.abspath(output))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    fig.savefig(output, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    if missing:
        print("Skipped markers not present in the dataset: " + ", ".join(missing))
    print(f"Saved figure with {n_panels} panels to {output}")
    print(f"  embedding: obsm['{umap_key}']  shape={umap.shape}")
    print(f"  marker panels: {marker_count}")
    return output


def resolve_input(path: str) -> str:
    """Resolve the dataset path relative to CWD or to this script's folder."""
    if os.path.isfile(path):
        return path
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(here, path)
    if os.path.isfile(candidate):
        return candidate
    return path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="UMAP marker / QC / label plots for the PBMC dataset."
    )
    parser.add_argument("--input", default=DEFAULT_INPUT,
                        help="path to the .h5ad file")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="path of the output figure")
    parser.add_argument("--labels", default="bulk_labels",
                        help="obs column with the bulk cell-type labels")
    parser.add_argument("--counts", default="n_counts",
                        help="obs column with the UMI counts per cell")
    parser.add_argument("--umap", default="X_umap",
                        help="obsm key with the UMAP embedding")
    parser.add_argument("--dpi", type=int, default=150, help="figure dpi")
    args = parser.parse_args()

    data = H5adData(resolve_input(args.input))
    print(f"Loaded {args.input}: X={data.X.shape}, "
          f"raw={'yes' if data.raw_X is not None else 'no'}, "
          f"obs columns={len(data.obs)}")
    build_figure(
        data,
        args.output,
        labels_key=args.labels,
        counts_key=args.counts,
        umap_key=args.umap,
        dpi=args.dpi,
    )


if __name__ == "__main__":
    main()
