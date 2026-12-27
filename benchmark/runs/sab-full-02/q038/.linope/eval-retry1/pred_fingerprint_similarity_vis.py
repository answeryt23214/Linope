#!/usr/bin/env python
"""Tanimoto similarity of protein-ligand interaction fingerprints across frames.

The script reads the protein-ligand trajectory stored in
``benchmark/datasets/ligand_protein/`` (``top.pdb`` + ``traj.xtc``), computes the
protein-ligand **interaction fingerprint** (IFP) of the selected ligand with the
protein for the first ``N_FRAMES`` trajectory frames using *prolif*, converts
every frame's fingerprint into a bit vector and finally compares all frames
pairwise with the **Tanimoto coefficient**

    T(A, B) = |A & B| / |A | B|

The resulting symmetric similarity matrix is drawn as an annotated heatmap and
written to ``pred_results/ligand_similarity_pred.png``.

Usage
-----
    python pred_fingerprint_similarity_vis.py
    python pred_fingerprint_similarity_vis.py --n-frames 10 --out pred_results/ligand_similarity_pred.png
"""

from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # head-less backend: only a png file is produced

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap

import MDAnalysis as mda
import prolif as plf

# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #
HERE = Path(__file__).resolve().parent
DATASET_DIR = HERE / "benchmark" / "datasets" / "ligand_protein"
TOPOLOGY = DATASET_DIR / "top.pdb"
TRAJECTORY = DATASET_DIR / "traj.xtc"
OUTPUT_PNG = HERE / "pred_results" / "ligand_similarity_pred.png"

#: number of trajectory frames that are fingerprinted / compared
N_FRAMES = 10

#: MDAnalysis selections
LIGAND_SELECTION = "resname LIG"
PROTEIN_SELECTION = "protein"


# --------------------------------------------------------------------------- #
# interaction fingerprint
# --------------------------------------------------------------------------- #
def compute_fingerprints(
    topology: Path,
    trajectory: Path,
    n_frames: int,
    ligand_selection: str = LIGAND_SELECTION,
    protein_selection: str = PROTEIN_SELECTION,
) -> tuple[list, list[int]]:
    """Run prolif and return one RDKit bit vector per analysed frame.

    Returns
    -------
    bitvectors:
        List of RDKit ``ExplicitBitVect`` interaction fingerprints.
    frame_indices:
        The actual trajectory frame indices the fingerprints belong to.
    """
    universe = mda.Universe(str(topology), str(trajectory))

    ligand = universe.select_atoms(ligand_selection)
    protein = universe.select_atoms(protein_selection)
    if ligand.n_atoms == 0:
        raise ValueError(f"ligand selection {ligand_selection!r} matched no atoms")
    if protein.n_atoms == 0:
        raise ValueError(f"protein selection {protein_selection!r} matched no atoms")

    n_available = len(universe.trajectory)
    n_frames = min(n_frames, n_available)
    print(
        f"[info] ligand: {ligand.n_atoms} atoms / {ligand.n_residues} residue(s); "
        f"protein: {protein.n_atoms} atoms / {protein.n_residues} residues"
    )
    print(f"[info] trajectory frames available: {n_available}, analysing: {n_frames}")

    fp = plf.Fingerprint()  # default interaction types (Hydrophobic, HBAcceptor, ...)
    fp.run(
        universe.trajectory[:n_frames],
        ligand,
        protein,
        progress=False,
        n_jobs=1,  # serial: avoids multiprocessing pools (not always allowed)
    )

    bitvectors = fp.to_bitvectors()
    if len(bitvectors) == 0:
        raise RuntimeError("prolif returned no fingerprint (no interaction detected)")

    frame_indices = list(range(len(bitvectors)))
    return bitvectors, frame_indices


# --------------------------------------------------------------------------- #
# Tanimoto similarity
# --------------------------------------------------------------------------- #
def bitvector_to_array(bitvector, n_bits: int) -> np.ndarray:
    """Convert an RDKit bit vector into a dense boolean array of length n_bits."""
    arr = np.zeros(n_bits, dtype=bool)
    on_bits = np.asarray(bitvector.GetOnBits(), dtype=int)
    on_bits = on_bits[on_bits < n_bits]
    arr[on_bits] = True
    return arr


def tanimoto_matrix(bitvectors: list) -> np.ndarray:
    """Pairwise Tanimoto similarity matrix between the given bit vectors."""
    # prolif pads the bit vectors to the size of the full interaction space,
    # but use the largest size found to stay on the safe side.
    n_bits = max(bv.GetNumBits() for bv in bitvectors)
    arrays = np.vstack([bitvector_to_array(bv, n_bits) for bv in bitvectors])

    n = arrays.shape[0]
    similarity = np.eye(n, dtype=float)
    for i in range(n):
        for j in range(i + 1, n):
            inter = np.count_nonzero(arrays[i] & arrays[j])
            union = np.count_nonzero(arrays[i] | arrays[j])
            value = inter / union if union else 0.0  # empty union -> undefined -> 0.0
            similarity[i, j] = similarity[j, i] = value

    n_on = arrays.sum(axis=1)
    print(f"[info] fingerprint size: {n_bits} bits")
    print("[info] interactions set per frame: " + ", ".join(str(v) for v in n_on))
    return similarity


# --------------------------------------------------------------------------- #
# plotting
# --------------------------------------------------------------------------- #
def plot_similarity(
    similarity: np.ndarray,
    frame_indices: list[int],
    out_png: Path,
    n_interactions: list[int] | None = None,
) -> Path:
    """Draw the annotated heatmap of the Tanimoto similarity matrix."""
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)

    labels = [f"Frame {i}" for i in frame_indices]
    if n_interactions is not None:
        labels = [
            f"Frame {i} ({k} IF)" for i, k in zip(frame_indices, n_interactions)
        ]

    cmap = LinearSegmentedColormap.from_list(
        "ifp_tanimoto", ["#ffffff", "#cfe8f3", "#7bbcd5", "#2b7bba", "#0b3c6b"]
    )

    fig, ax = plt.subplots(figsize=(8.2, 6.8), dpi=200)
    image = ax.imshow(
        similarity,
        cmap=cmap,
        vmin=0.0,
        vmax=1.0,
        interpolation="nearest",
    )

    ax.set_xticks(np.arange(len(labels)))
    ax.set_yticks(np.arange(len(labels)))
    ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xlabel("Trajectory frame")
    ax.set_ylabel("Trajectory frame")
    ax.set_title(
        "Tanimoto similarity of protein-ligand interaction fingerprints\n"
        f"(first {len(labels)} trajectory frames)",
        fontsize=11,
    )

    # annotate each cell with its similarity value
    for i in range(similarity.shape[0]):
        for j in range(similarity.shape[1]):
            value = similarity[i, j]
            ax.text(
                j,
                i,
                f"{value:.2f}",
                ha="center",
                va="center",
                fontsize=7,
                color="white" if value > 0.6 else "#1a1a1a",
            )

    # thin white grid between the cells
    ax.set_xticks(np.arange(-0.5, len(labels), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(labels), 1), minor=True)
    ax.grid(which="minor", color="white", linewidth=0.8)
    ax.tick_params(which="minor", length=0)

    cbar = fig.colorbar(image, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("Tanimoto similarity")

    off_diag = similarity[~np.eye(similarity.shape[0], dtype=bool)]
    mean_sim = float(off_diag.mean()) if off_diag.size else float("nan")
    fig.text(
        0.5,
        0.005,
        f"mean pairwise similarity = {mean_sim:.3f}",
        ha="center",
        va="bottom",
        fontsize=8,
        color="#444444",
    )

    fig.tight_layout(rect=(0, 0.02, 1, 1))
    fig.savefig(out_png, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return out_png


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Plot Tanimoto similarities between the protein-ligand interaction "
            "fingerprints of the first trajectory frames."
        )
    )
    parser.add_argument(
        "--topology", type=Path, default=TOPOLOGY, help="topology file (pdb)"
    )
    parser.add_argument(
        "--trajectory", type=Path, default=TRAJECTORY, help="trajectory file (xtc)"
    )
    parser.add_argument(
        "--n-frames",
        type=int,
        default=N_FRAMES,
        help="number of trajectory frames to fingerprint (default: 10)",
    )
    parser.add_argument(
        "--ligand-sel",
        default=LIGAND_SELECTION,
        help="MDAnalysis selection for the ligand",
    )
    parser.add_argument(
        "--protein-sel",
        default=PROTEIN_SELECTION,
        help="MDAnalysis selection for the protein",
    )
    parser.add_argument(
        "--out", type=Path, default=OUTPUT_PNG, help="output png file"
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="optionally also save the similarity matrix as csv",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    for path in (args.topology, args.trajectory):
        if not path.is_file():
            raise FileNotFoundError(f"required input file not found: {path}")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bitvectors, frame_indices = compute_fingerprints(
            args.topology,
            args.trajectory,
            args.n_frames,
            args.ligand_sel,
            args.protein_sel,
        )

    similarity = tanimoto_matrix(bitvectors)

    n_bits = max(bv.GetNumBits() for bv in bitvectors)
    arrays = np.vstack([bitvector_to_array(bv, n_bits) for bv in bitvectors])
    n_interactions = [int(v) for v in arrays.sum(axis=1)]

    out_png = plot_similarity(
        similarity, frame_indices, args.out, n_interactions=n_interactions
    )

    print("\nTanimoto similarity matrix (rows/cols = trajectory frames):")
    print(
        pd.DataFrame(
            similarity,
            index=[f"frame {i}" for i in frame_indices],
            columns=[f"frame {i}" for i in frame_indices],
        ).round(3).to_string()
    )

    if args.csv is not None:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            similarity,
            index=[f"frame {i}" for i in frame_indices],
            columns=[f"frame {i}" for i in frame_indices],
        ).to_csv(args.csv)
        print(f"[info] similarity matrix written to {args.csv}")

    print(f"\n[done] figure saved to {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
