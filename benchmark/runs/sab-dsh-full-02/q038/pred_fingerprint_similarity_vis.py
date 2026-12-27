#!/usr/bin/env python3
"""Plot Tanimoto similarities between protein-ligand interaction fingerprints.

The interaction fingerprints are computed with ProLIF for the first 10 frames of
the ligand-protein trajectory, and pairwise Tanimoto similarities between the
resulting bit vectors are shown as a heatmap.
"""

from pathlib import Path

import matplotlib.pyplot as plt
import MDAnalysis as mda
import numpy as np
import pandas as pd
import prolif as plf
from matplotlib.colors import LinearSegmentedColormap
from rdkit import DataStructs

try:
    import seaborn as sns
except ImportError:  # pragma: no cover - seaborn is optional at runtime
    sns = None


def _diverging_colormap():
    """Fallback approximation of seaborn's diverging palette used below."""
    stops = [
        (0.00, "#e5acf1"),
        (0.05, "#d09ddb"),
        (0.10, "#b98cc3"),
        (0.15, "#a27baa"),
        (0.20, "#8e6c95"),
        (0.25, "#775b7c"),
        (0.30, "#624c66"),
        (0.35, "#4c3d50"),
        (0.40, "#362c38"),
        (0.45, "#222222"),
        (0.50, "#222222"),
        (0.55, "#222724"),
        (0.60, "#263a30"),
        (0.65, "#29503e"),
        (0.70, "#2c644a"),
        (0.75, "#307a57"),
        (0.80, "#338d63"),
        (0.85, "#37a371"),
        (0.90, "#3ab77d"),
        (0.95, "#3dcc8a"),
        (1.00, "#40e097"),
    ]
    return LinearSegmentedColormap.from_list(
        "prolif_tanimoto_diverging", stops, N=256
    )


def main():
    base_dir = Path(__file__).resolve().parent
    topology = base_dir / "benchmark" / "datasets" / "ligand_protein" / "top.pdb"
    trajectory = base_dir / "benchmark" / "datasets" / "ligand_protein" / "traj.xtc"
    output_path = base_dir / "pred_results" / "ligand_similarity_pred.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Build protein-ligand interaction fingerprints for the first 10 frames.
    fp = plf.Fingerprint()
    u = mda.Universe(str(topology), str(trajectory))
    ligand_selection = u.select_atoms("resname LIG")
    protein_selection = u.select_atoms("protein")
    try:
        fp.run(
            u.trajectory[:10],
            ligand_selection,
            protein_selection,
            n_jobs=1,
            progress=False,
        )
    except TypeError:
        # Compatibility with ProLIF versions lacking n_jobs/progress kwargs.
        fp.run(u.trajectory[:10], ligand_selection, protein_selection)

    df = fp.to_dataframe()

    # Pairwise Tanimoto similarity between interaction-fingerprint bit vectors.
    bitvectors = fp.to_bitvectors()
    similarity_matrix = []
    for bv in bitvectors:
        similarity_matrix.append(DataStructs.BulkTanimotoSimilarity(bv, bitvectors))
    similarity_matrix = pd.DataFrame(
        similarity_matrix, index=df.index, columns=df.index
    )

    # Display the similarity matrix as a square heatmap.
    fig, ax = plt.subplots(figsize=(6, 6), dpi=200)
    if sns is not None:
        colormap = sns.diverging_palette(
            300, 145, s=90, l=80, sep=30, center="dark", as_cmap=True
        )
        sns.heatmap(
            similarity_matrix,
            ax=ax,
            square=True,
            cmap=colormap,
            vmin=0,
            vmax=1,
            center=0.5,
            xticklabels=5,
            yticklabels=5,
        )
    else:
        colormap = _diverging_colormap()
        image = ax.imshow(
            similarity_matrix.values,
            cmap=colormap,
            vmin=0,
            vmax=1,
            aspect="equal",
            interpolation="nearest",
        )
        tick_positions = list(range(0, len(similarity_matrix.index), 5))
        ax.set_xticks(tick_positions)
        ax.set_yticks(tick_positions)
        ax.set_xticklabels([str(similarity_matrix.index[i]) for i in tick_positions])
        ax.set_yticklabels([str(similarity_matrix.index[i]) for i in tick_positions])
        ax.set_xlabel("Frame")
        ax.set_ylabel("Frame")
        colorbar = fig.colorbar(image, ax=ax, fraction=0.046, pad=0.04)
        colorbar.set_ticks(np.linspace(0, 1, 6))
        fig.subplots_adjust(left=0.17, right=0.88, bottom=0.17, top=0.94)
        fig.set_size_inches(6, 6)

    plt.savefig(str(output_path))
    plt.close(fig)


if __name__ == "__main__":
    main()
