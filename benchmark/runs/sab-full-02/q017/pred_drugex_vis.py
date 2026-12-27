#!/usr/bin/env python
"""Visualise the chemical space of A2A-receptor ligands.

The script reads a TSV file with SMILES strings and their activity values
(pChEMBL values against the A2A receptor, target P29274), featurises the
molecules with Morgan fingerprints, projects the fingerprint space onto two
dimensions with t-SNE (using a Tanimoto/Jaccard distance matrix) and colours
every data point according to its activity value.

Usage
-----
    python pred_drugex_vis.py
    python pred_drugex_vis.py --input benchmark/datasets/papyrus_vis/A2AR_LIGANDS.tsv \
                              --output pred_results/drugex_vis_pred.png
"""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")  # non-interactive backend, the figure is only saved
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402
from matplotlib.cm import ScalarMappable  # noqa: E402

from rdkit import Chem, DataStructs, RDLogger  # noqa: E402
from rdkit.Chem import rdFingerprintGenerator  # noqa: E402

RDLogger.DisableLog("rdApp.*")

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
DEFAULT_INPUT = os.path.join(
    "benchmark", "datasets", "papyrus_vis", "A2AR_LIGANDS.tsv"
)
DEFAULT_OUTPUT = os.path.join("pred_results", "drugex_vis_pred.png")

SMILES_COLUMN = "SMILES"
ACTIVITY_COLUMN = "pchembl_value"  # fallback: pchembl_value_Mean
FP_RADIUS = 2          # Morgan fingerprint radius (ECFP4-like)
FP_SIZE = 2048         # number of bits
RANDOM_STATE = 42


# --------------------------------------------------------------------------
# Data loading
# --------------------------------------------------------------------------
def load_dataset(path: str) -> pd.DataFrame:
    """Load the TSV file and keep the SMILES / activity columns."""
    if not os.path.isfile(path):
        sys.exit(f"[ERROR] input file not found: {path}")

    df = pd.read_csv(path, sep="\t", low_memory=False)
    if SMILES_COLUMN not in df.columns:
        sys.exit(f"[ERROR] column '{SMILES_COLUMN}' missing from {path}")

    activity_col = ACTIVITY_COLUMN
    if activity_col not in df.columns:
        if "pchembl_value_Mean" in df.columns:
            activity_col = "pchembl_value_Mean"
        else:
            sys.exit(
                f"[ERROR] no activity column ('{ACTIVITY_COLUMN}' / "
                "'pchembl_value_Mean') found in the dataset"
            )

    data = df[[SMILES_COLUMN, activity_col]].copy()
    data.columns = ["smiles", "activity"]
    data["smiles"] = data["smiles"].astype(str).str.strip()
    data["activity"] = pd.to_numeric(data["activity"], errors="coerce")

    n_total = len(data)
    data = data.dropna(subset=["smiles", "activity"])
    data = data[data["smiles"] != ""]
    print(f"[info] {n_total} rows read from {path}")
    print(f"[info] using activity column '{activity_col}'")
    print(f"[info] {len(data)} rows with valid SMILES and activity value")

    # One entry per unique molecule; average repeated measurements.
    n_unique = data["smiles"].nunique()
    if n_unique != len(data):
        print(f"[info] {len(data) - n_unique} duplicated SMILES averaged")
        data = (
            data.groupby("smiles", as_index=False)["activity"].mean()
        )
    return data.reset_index(drop=True)


# --------------------------------------------------------------------------
# Featurisation
# --------------------------------------------------------------------------
def featurise(smiles_list):
    """Convert SMILES to Morgan fingerprints; invalid molecules are dropped."""
    generator = rdFingerprintGenerator.GetMorganGenerator(
        radius=FP_RADIUS, fpSize=FP_SIZE
    )

    mols, fps, kept_idx = [], [], []
    for i, smi in enumerate(smiles_list):
        mol = Chem.MolFromSmiles(smi)
        if mol is None:
            continue
        mols.append(mol)
        kept_idx.append(i)

    if not mols:
        sys.exit("[ERROR] no molecule could be parsed from SMILES")

    fps = generator.GetFingerprints(mols, numThreads=0)
    n_invalid = len(smiles_list) - len(fps)
    if n_invalid:
        print(f"[warn] {n_invalid} SMILES could not be parsed and were skipped")
    print(f"[info] {len(fps)} Morgan fingerprints "
          f"(radius={FP_RADIUS}, {FP_SIZE} bits)")
    return fps, np.asarray(kept_idx)


def tanimoto_distance_matrix(fps) -> np.ndarray:
    """Full pairwise Tanimoto *distance* matrix (1 - similarity)."""
    n = len(fps)
    dist = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        sims = DataStructs.BulkTanimotoSimilarity(fps[i], fps)
        dist[i] = 1.0 - np.asarray(sims, dtype=np.float64)
    np.fill_diagonal(dist, 0.0)
    dist = np.clip((dist + dist.T) / 2.0, 0.0, 1.0)  # enforce symmetry
    return dist


# --------------------------------------------------------------------------
# 2D projection
# --------------------------------------------------------------------------
def project_2d(dist: np.ndarray, method: str = "tsne",
               random_state: int = RANDOM_STATE) -> np.ndarray:
    """Project the distance matrix to two dimensions."""
    method = method.lower()
    if method == "tsne":
        from sklearn.manifold import TSNE

        # Pre-compute an exact 2D initialisation with PCA-like MDS so that the
        # t-SNE layout preserves the global Tanimoto structure.
        from sklearn.manifold import MDS

        n = dist.shape[0]
        init = "pca" if n <= 2000 else "random"
        tsne = TSNE(
            n_components=2,
            metric="precomputed",
            init=init,
            perplexity=min(30.0, max(5.0, (n - 1) / 3.0)),
            learning_rate="auto",
            max_iter=1500,
            early_exaggeration=12.0,
            random_state=random_state,
            verbose=1,
        )
        coords = tsne.fit_transform(dist)
    elif method == "pca":
        from sklearn.decomposition import PCA

        coords = PCA(n_components=2, random_state=random_state).fit_transform(dist)
    else:
        sys.exit(f"[ERROR] unknown projection method: {method}")

    print(f"[info] 2D projection computed ({method})")
    return np.asarray(coords, dtype=np.float64)


# --------------------------------------------------------------------------
# Plotting
# --------------------------------------------------------------------------
def plot_chemical_space(coords: np.ndarray, activity: np.ndarray,
                        output_path: str, method: str = "t-SNE") -> None:
    """Scatter plot of the 2D projection coloured by activity."""
    out_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(out_dir, exist_ok=True)

    vmin, vmax = float(np.min(activity)), float(np.max(activity))
    norm = Normalize(vmin=vmin, vmax=vmax)

    fig, ax = plt.subplots(figsize=(9.5, 8.0), dpi=200)
    sc = ax.scatter(
        coords[:, 0],
        coords[:, 1],
        c=activity,
        cmap="viridis",
        norm=norm,
        s=18,
        alpha=0.85,
        linewidths=0.0,
        edgecolors="none",
    )

    cbar = fig.colorbar(ScalarMappable(norm=norm, cmap="viridis"), ax=ax)
    cbar.set_label("Activity  (pChEMBL value, $-\\log_{10}$ M)", fontsize=12)
    cbar.ax.tick_params(labelsize=10)

    ax.set_title(
        "Chemical space of A2A receptor ligands\n"
        f"{method} projection of Morgan fingerprints "
        f"({len(activity)} compounds, coloured by activity)",
        fontsize=13,
    )
    ax.set_xlabel(f"{method} dimension 1", fontsize=11)
    ax.set_ylabel(f"{method} dimension 2", fontsize=11)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_alpha(0.4)
    ax.grid(False)

    fig.tight_layout()
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"[info] figure saved to {output_path}")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Visualise the chemical space of A2A receptor ligands."
    )
    parser.add_argument("--input", default=DEFAULT_INPUT,
                        help="input TSV file with SMILES and activity")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="output PNG file")
    parser.add_argument("--method", default="tsne", choices=["tsne", "pca"],
                        help="2D projection method (default: tsne)")
    parser.add_argument("--seed", type=int, default=RANDOM_STATE,
                        help="random seed")
    args = parser.parse_args()

    data = load_dataset(args.input)
    fps, kept_idx = featurise(data["smiles"].tolist())
    data = data.iloc[kept_idx].reset_index(drop=True)

    dist = tanimoto_distance_matrix(fps)
    coords = project_2d(dist, method=args.method, random_state=args.seed)

    activity = data["activity"].to_numpy(dtype=float)
    plot_chemical_space(
        coords,
        activity,
        args.output,
        method="t-SNE" if args.method == "tsne" else "PCA",
    )

    print("\n=== Summary ===")
    print(f"compounds plotted : {len(activity)}")
    print(f"activity range    : {activity.min():.2f} - {activity.max():.2f} "
          f"(mean {activity.mean():.2f})")
    print(f"output file       : {os.path.abspath(args.output)}")


if __name__ == "__main__":
    main()
