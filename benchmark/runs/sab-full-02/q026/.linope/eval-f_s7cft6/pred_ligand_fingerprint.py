#!/usr/bin/env python3
"""Generate a ligand-protein interaction fingerprint CSV with ProLIF.

The script reads ``benchmark/datasets/ligand_protein/top.pdb`` and
``traj.xtc``, computes interactions between the selected ligand and protein
for the first ten trajectory frames, flattens each interaction into a name
combining ligand, protein, interaction type, and frame index, and stores its
binary status in the ``Y`` column.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import MDAnalysis as mda
import pandas as pd
import prolif as plf


def parse_args() -> argparse.Namespace:
    workspace = Path(__file__).resolve().parent
    default_dataset = workspace / "benchmark" / "datasets" / "ligand_protein"
    default_output = workspace / "pred_results" / "ligand_fingerprint_pred.csv"

    parser = argparse.ArgumentParser(
        description="Generate ligand-protein interaction fingerprints with ProLIF."
    )
    parser.add_argument(
        "--top",
        type=Path,
        default=default_dataset / "top.pdb",
        help="Path to the topology PDB file.",
    )
    parser.add_argument(
        "--traj",
        type=Path,
        default=default_dataset / "traj.xtc",
        help="Path to the trajectory XTC file.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_output,
        help="Destination CSV file.",
    )
    parser.add_argument(
        "--n-frames",
        type=int,
        default=10,
        help="Number of initial trajectory frames to analyze (default: 10).",
    )
    parser.add_argument(
        "--ligand-selection",
        default="resname LIG",
        help="MDAnalysis selection string for the ligand (default: 'resname LIG').",
    )
    parser.add_argument(
        "--protein-selection",
        default="protein",
        help="MDAnalysis selection string for the protein (default: 'protein').",
    )
    return parser.parse_args()


def generate_fingerprint(
    top_path: Path,
    traj_path: Path,
    output_path: Path,
    n_frames: int = 10,
    ligand_selection: str = "resname LIG",
    protein_selection: str = "protein",
) -> pd.DataFrame:
    """Compute and save a long-form ligand-protein interaction fingerprint."""
    universe = mda.Universe(str(top_path), str(traj_path))

    ligand = universe.select_atoms(ligand_selection)
    protein = universe.select_atoms(protein_selection)
    if ligand.n_atoms == 0:
        raise ValueError(f"No ligand atoms matched selection: {ligand_selection!r}")
    if protein.n_atoms == 0:
        raise ValueError(f"No protein atoms matched selection: {protein_selection!r}")

    frame_count = min(int(n_frames), len(universe.trajectory))
    if frame_count <= 0:
        raise ValueError("The trajectory does not contain any frames.")

    fingerprint = plf.Fingerprint(interactions="all")
    fingerprint.run(
        universe.trajectory[:frame_count],
        ligand,
        protein,
        progress=False,
        n_jobs=1,
    )

    # ProLIF returns a DataFrame indexed by frame with MultiIndex columns:
    # (ligand residue, protein residue, interaction type).
    fp_df = fingerprint.to_dataframe(drop_empty=True, dtype=bool)

    records: list[dict[str, object]] = []
    for frame in fp_df.index:
        row = fp_df.loc[frame]
        for column, status in row.items():
            lig_id, prot_id, interaction = column
            name = f"{lig_id}_{prot_id}_{interaction}_{int(frame)}"
            records.append({"name": name, "Y": int(bool(status))})

    result = pd.DataFrame(records, columns=["name", "Y"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_path, index=False)
    return result


def main() -> None:
    args = parse_args()
    result = generate_fingerprint(
        top_path=args.top,
        traj_path=args.traj,
        output_path=args.output,
        n_frames=args.n_frames,
        ligand_selection=args.ligand_selection,
        protein_selection=args.protein_selection,
    )
    print(f"Wrote {len(result)} fingerprint entries to {args.output}")


if __name__ == "__main__":
    main()
