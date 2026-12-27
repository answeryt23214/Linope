"""Protein-protein interaction fingerprint similarity visualization.

Loads the small/large protein complex trajectory, computes per-frame
protein-protein interaction fingerprints with ProLIF, evaluates the Tanimoto
similarity between the fingerprint bit vectors of the first 10 trajectory
frames, and saves the resulting heatmap to
``pred_results/protein_protein_similarity_pred.png``.
"""

from __future__ import annotations

import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from rdkit import DataStructs

import MDAnalysis as mda
import prolif as plf


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TOP_PDB = os.path.join(BASE_DIR, "benchmark", "datasets", "protein_protein", "top.pdb")
TRAJ_XTC = os.path.join(BASE_DIR, "benchmark", "datasets", "protein_protein", "traj.xtc")
OUT_PNG = os.path.join(BASE_DIR, "pred_results", "protein_protein_similarity_pred.png")


def diverging_cmap() -> LinearSegmentedColormap:
    """Replicate seaborn.diverging_palette(300, 145, s=90, l=80, sep=30,
    center="dark", as_cmap=True) with pure matplotlib.

    Light purple -> dark grey/black center -> green, with the flat dark band
    around 0.5 controlled by ``sep=30`` (15/256 on each side of the center).
    """
    h_neg = (237 / 255, 178 / 255, 250 / 255)  # hue 300 endpoint
    center = (34 / 255, 34 / 255, 34 / 255)    # dark center
    h_pos = (64 / 255, 224 / 255, 151 / 255)   # hue 145 endpoint
    half_gap = 15 / 256
    return LinearSegmentedColormap.from_list(
        "diverging_300_145",
        [
            (0.0, h_neg),
            (0.5 - half_gap, center),
            (0.5 + half_gap, center),
            (1.0, h_pos),
        ],
        N=256,
    )


def compute_similarity_matrix(u, n_frames: int = 10) -> pd.DataFrame:
    small_protein_selection = u.select_atoms("resid 119:152")
    large_protein_selection = u.select_atoms(
        "protein and not group peptide", peptide=small_protein_selection
    )
    fp = plf.Fingerprint()
    fp.run(
        u.trajectory[:n_frames],
        small_protein_selection,
        large_protein_selection,
        progress=False,
    )
    df = fp.to_dataframe()
    bitvectors = fp.to_bitvectors()

    similarity_matrix = [
        DataStructs.BulkTanimotoSimilarity(bv, bitvectors) for bv in bitvectors
    ]
    return pd.DataFrame(similarity_matrix, index=df.index, columns=df.index)


def plot_heatmap(similarity_matrix: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(6, 6), dpi=200)
    cmap = diverging_cmap()

    try:
        import seaborn as sns

        sns.heatmap(
            similarity_matrix,
            ax=ax,
            square=True,
            cmap=cmap,
            vmin=0,
            vmax=1,
            center=0.5,
            xticklabels=5,
            yticklabels=5,
        )
    except ImportError:
        values = similarity_matrix.to_numpy(dtype=float)
        n_rows, n_cols = values.shape
        x_edges = np.arange(n_cols + 1)
        y_edges = np.arange(n_rows + 1)
        mesh = ax.pcolormesh(x_edges, y_edges, values, cmap=cmap, vmin=0, vmax=1)

        ax.set_xlim(0, n_cols)
        ax.set_ylim(n_rows, 0)
        ax.set_aspect("equal")

        ax.set_xticks(np.arange(n_cols) + 0.5)
        ax.set_yticks(np.arange(n_rows) + 0.5)
        ax.set_xticklabels(
            [str(label) if i % 5 == 0 else "" for i, label in enumerate(similarity_matrix.columns)]
        )
        ax.set_yticklabels(
            [str(label) if i % 5 == 0 else "" for i, label in enumerate(similarity_matrix.index)]
        )
        ax.tick_params(axis="both", which="both", length=0)
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.set_xlabel(similarity_matrix.columns.name or "Frame")
        ax.set_ylabel(similarity_matrix.index.name or "Frame")

        cbar = fig.colorbar(mesh, ax=ax)
        cbar.outline.set_visible(False)

    os.makedirs(os.path.dirname(OUT_PNG), exist_ok=True)
    plt.savefig(OUT_PNG)


def main() -> None:
    u = mda.Universe(TOP_PDB, TRAJ_XTC)
    similarity_matrix = compute_similarity_matrix(u, n_frames=10)
    plot_heatmap(similarity_matrix)


if __name__ == "__main__":
    main()
