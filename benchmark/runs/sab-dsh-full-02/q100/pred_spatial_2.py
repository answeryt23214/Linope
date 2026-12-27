"""Visualize spatial transcriptomics data in three panels.

The script reads ``benchmark/datasets/lymph/lymph_node.h5ad`` and produces a
single figure containing spatial scatter plots colored by ``total_counts``,
``n_genes_by_counts``, and expression-derived clusters.  The output is saved to
``pred_results/spatial_2_pred.png``.
"""

from __future__ import annotations

import sys
import re
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from scipy.sparse import csr_matrix
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.neighbors import kneighbors_graph
from sklearn.preprocessing import StandardScaler


def _import_h5py():
    """Import h5py, with a fallback to a sibling benchmark environment."""
    try:
        import h5py  # type: ignore

        return h5py
    except ImportError:
        pass

    script_dir = Path(__file__).resolve().parent
    candidates = []
    for parent in [script_dir, *script_dir.parents]:
        for py_env in ("python", "dsh-python"):
            candidates.append(
                parent / ".venv" / py_env / "Lib" / "site-packages"
            )
            candidates.append(
                parent / ".venv" / py_env / "lib" / "python3.13" / "site-packages"
            )
    for candidate in candidates:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            try:
                import h5py  # type: ignore

                return h5py
            except ImportError:
                sys.path.remove(str(candidate))

    raise ImportError(
        "h5py is required to read the .h5ad dataset. Install h5py or run this "
        "script with a Python environment that provides it."
    )


def _decode_strings(values):
    """Decode a numpy/h5py array of byte or unicode strings to str objects."""
    arr = np.asarray(values)
    if arr.dtype.kind in ("S", "O"):
        return np.array(
            [
                item.decode("utf-8") if isinstance(item, (bytes, np.bytes_)) else str(item)
                for item in arr
            ],
            dtype=object,
        )
    return arr


def _read_obs_column(h5py, handle, column):
    """Read an AnnData obs column, including categorical encodings."""
    obj = handle["obs"][column]
    if isinstance(obj, h5py.Group) and "categories" in obj and "codes" in obj:
        categories = _decode_strings(obj["categories"][:])
        codes = obj["codes"][:]
        return np.array(
            [categories[code] if code >= 0 else "NA" for code in codes],
            dtype=object,
        )
    return _decode_strings(obj[:])


def _find_cluster_column(h5py, handle):
    """Return an existing cluster-like obs column name, if one is present."""
    preferred = (
        "clusters",
        "cluster",
        "leiden",
        "louvain",
        "cell_type",
        "celltype",
        "annotation",
    )
    available = list(handle["obs"].keys())
    lower_to_actual = {name.lower(): name for name in available}
    for name in preferred:
        if name in lower_to_actual:
            return lower_to_actual[name]
    for name in available:
        if any(token in name.lower() for token in ("cluster", "leiden", "louvain")):
            return name
    return None


def _compute_clusters(h5py, handle, n_obs):
    """Derive clusters from the expression matrix using PCA + Louvain/k-means."""
    x_group = handle["X"]
    encoding = x_group.attrs.get("encoding-type", b"")
    if isinstance(encoding, bytes):
        encoding = encoding.decode("utf-8", errors="ignore")

    if encoding != "csr_matrix":
        raise ValueError(f"Unsupported X encoding: {encoding!r}")

    shape = tuple(int(v) for v in x_group.attrs["shape"])
    x = csr_matrix(
        (
            x_group["data"][:].astype(np.float32),
            x_group["indices"][:],
            x_group["indptr"][:],
        ),
        shape=shape,
    )

    if "var" in handle and "highly_variable" in handle["var"]:
        hvg_mask = np.asarray(handle["var"]["highly_variable"][:]).astype(bool)
    else:
        hvg_mask = np.ones(shape[1], dtype=bool)

    if hvg_mask.sum() >= 2:
        x_hvg = x[:, hvg_mask].toarray().astype(np.float32)
    else:
        x_hvg = x.toarray().astype(np.float32)

    # Drop genes with no variation before scaling/PCA.
    variable = np.nanstd(x_hvg, axis=0) > 0
    if variable.sum() >= 2:
        x_hvg = x_hvg[:, variable]

    x_scaled = StandardScaler().fit_transform(x_hvg)
    n_components = max(2, min(30, n_obs - 1, x_scaled.shape[1]))
    embedding = PCA(n_components=n_components, random_state=0).fit_transform(x_scaled)
    embedding = embedding[:, : min(20, embedding.shape[1])]

    labels = None
    try:
        import networkx as nx

        graph = kneighbors_graph(
            embedding,
            n_neighbors=min(15, max(1, n_obs - 1)),
            mode="connectivity",
            include_self=False,
        )
        graph = graph.maximum(graph.T)
        nx_graph = nx.from_scipy_sparse_array(graph)
        communities = nx.community.louvain_communities(
            nx_graph, resolution=1.0, seed=42
        )
        if len(communities) >= 2:
            labels = np.empty(n_obs, dtype=int)
            sorted_communities = sorted(communities, key=len, reverse=True)
            for idx, community in enumerate(sorted_communities):
                labels[list(community)] = idx
    except Exception as exc:  # pragma: no cover - fallback for optional graph libs
        print(f"Louvain clustering unavailable ({exc}); using k-means instead.")

    if labels is None:
        n_clusters = min(10, max(2, n_obs))
        labels = KMeans(
            n_clusters=n_clusters, random_state=42, n_init=10
        ).fit_predict(embedding)

    return np.array([f"Cluster {label + 1}" for label in labels], dtype=object)


def _get_background_image(h5py, handle, spatial_coords):
    """Load the histology image and scale factors for the spatial overlay."""
    try:
        spatial_group = handle["uns"]["spatial"]
    except KeyError:
        return None, None

    for library_id in spatial_group.keys():
        library = spatial_group[library_id]
        for image_key, scale_key in (
            ("hires", "tissue_hires_scalef"),
            ("lowres", "tissue_lowres_scalef"),
        ):
            if (
                "images" in library
                and image_key in library["images"]
                and "scalefactors" in library
                and scale_key in library["scalefactors"]
            ):
                image = library["images"][image_key][:]
                scale = float(library["scalefactors"][scale_key][()])
                return np.asarray(image), scale
    return None, None


def _plot_spatial(
    ax,
    coords,
    values,
    *,
    title,
    continuous=True,
    background=None,
    background_scale=None,
):
    """Draw one spatial scatter panel, optionally over a histology image."""
    if background is not None and background_scale is not None:
        height, width = background.shape[:2]
        ax.imshow(
            background,
            extent=(0, width, height, 0),
            origin="upper",
            alpha=0.65,
            interpolation="bilinear",
            zorder=0,
        )
        plot_coords = coords * background_scale
    else:
        plot_coords = coords

    if continuous:
        values = np.asarray(values, dtype=float)
        finite = np.isfinite(values)
        norm = matplotlib.colors.Normalize(
            vmin=float(np.nanmin(values[finite])),
            vmax=float(np.nanmax(values[finite])),
        )
        scatter = ax.scatter(
            plot_coords[:, 0],
            plot_coords[:, 1],
            c=values,
            cmap="viridis",
            norm=norm,
            s=9,
            linewidths=0,
            alpha=0.9,
            zorder=2,
        )
        colorbar = ax.figure.colorbar(scatter, ax=ax, fraction=0.046, pad=0.02, shrink=0.82)
        colorbar.set_label(title, fontsize=10)
        colorbar.ax.tick_params(labelsize=8)
    else:
        categories = np.asarray(values, dtype=object)
        def natural_key(value):
            return [
                int(part) if part.isdigit() else part.lower()
                for part in re.split(r"(\d+)", str(value))
            ]

        unique_categories = sorted(
            dict.fromkeys(categories.tolist()), key=natural_key
        )
        n_categories = len(unique_categories)
        if n_categories <= 10:
            base_cmap = plt.get_cmap("tab10")
            colors = [base_cmap(i) for i in range(n_categories)]
        else:
            base_cmap = plt.get_cmap("tab20")
            colors = [base_cmap(i % 20) for i in range(n_categories)]

        for idx, category in enumerate(unique_categories):
            mask = categories == category
            ax.scatter(
                plot_coords[mask, 0],
                plot_coords[mask, 1],
                c=[colors[idx]],
                s=9,
                linewidths=0,
                alpha=0.9,
                label=str(category),
                zorder=2,
            )
        legend = ax.legend(
            title="clusters",
            loc="center left",
            bbox_to_anchor=(1.01, 0.5),
            frameon=False,
            fontsize=8,
            title_fontsize=9,
            markerscale=1.6,
            handletextpad=0.3,
        )
        for handle in legend.legend_handles:
            handle.set_sizes([35])

    ax.set_title(title, fontsize=14, pad=10)
    ax.set_aspect("equal")
    if background is not None:
        ax.set_axis_off()
    else:
        ax.set_xlabel("spatial x", fontsize=10)
        ax.set_ylabel("spatial y", fontsize=10)
        ax.tick_params(labelsize=8)


def main():
    script_dir = Path(__file__).resolve().parent
    dataset_path = script_dir / "benchmark" / "datasets" / "lymph" / "lymph_node.h5ad"
    if not dataset_path.exists():
        dataset_path = Path.cwd() / "benchmark" / "datasets" / "lymph" / "lymph_node.h5ad"
    if not dataset_path.exists():
        raise FileNotFoundError(f"Dataset not found: {dataset_path}")

    output_path = script_dir / "pred_results" / "spatial_2_pred.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    h5py = _import_h5py()
    with h5py.File(dataset_path, "r") as handle:
        total_counts = np.asarray(_read_obs_column(h5py, handle, "total_counts"), dtype=float)
        n_genes = np.asarray(
            _read_obs_column(h5py, handle, "n_genes_by_counts"), dtype=float
        )
        spatial_coords = np.asarray(handle["obsm"]["spatial"][:], dtype=float)

        cluster_column = _find_cluster_column(h5py, handle)
        if cluster_column is not None:
            cluster_labels = _read_obs_column(h5py, handle, cluster_column)
        else:
            cluster_labels = _compute_clusters(h5py, handle, spatial_coords.shape[0])

        background, background_scale = _get_background_image(
            h5py, handle, spatial_coords
        )

    fig, axes = plt.subplots(1, 3, figsize=(21, 7.2), constrained_layout=True)
    fig.patch.set_facecolor("white")

    panel_specs = [
        (total_counts, "total_counts", True),
        (n_genes, "n_genes_by_counts", True),
        (cluster_labels, "clusters", False),
    ]

    for ax, (values, title, continuous) in zip(axes, panel_specs):
        _plot_spatial(
            ax,
            spatial_coords,
            values,
            title=title,
            continuous=continuous,
            background=background,
            background_scale=background_scale,
        )

    fig.savefig(output_path, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved spatial visualization to {output_path}")


if __name__ == "__main__":
    main()
