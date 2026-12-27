#!/usr/bin/env python3
"""Compute and plot the phonon DOS of Si from a VASP DFPT vasprun.xml.gz.

The DFPT calculation was performed for a 16-atom Si cell that is a 2 x 2 x 2
supercell of the 2-atom primitive cell.  The force constants are read from the
DFPT Hessian in ``vasprun.dfpt.phonon.xml.gz`` and used with Phonopy to sample
the primitive-cell Brillouin zone and obtain the total phonon DOS.
"""

from __future__ import annotations

import argparse
import gzip
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Use the workspace-local package directory when present (keeps the script
# runnable without modifying the system Python environment).
_LOCAL_DEPS = BASE_DIR / ".pydeps"
if _LOCAL_DEPS.is_dir():
    sys.path.insert(0, str(_LOCAL_DEPS))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from phonopy import Phonopy
from phonopy.interface.vasp import Vasprun
from phonopy.structure.atoms import PhonopyAtoms


DEFAULT_VASPRUN = (
    BASE_DIR
    / "benchmark"
    / "datasets"
    / "materials_genomics"
    / "vasprun.dfpt.phonon.xml.gz"
)
DEFAULT_OUTPUT = BASE_DIR / "pred_results" / "phonon_dos.png"


def read_structure_from_vasprun(
    path: Path,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Read lattice (rows are vectors), scaled positions, and symbols."""
    with gzip.open(path, "rb") as handle:
        root = ET.parse(handle).getroot()

    structure = root.find("structure[@name='finalpos']")
    if structure is None:
        structure = root.find("structure")
    if structure is None:
        raise RuntimeError("No <structure> found in vasprun file.")

    lattice = np.array(
        [
            [float(x) for x in row.text.split()]
            for row in structure.find("crystal/varray[@name='basis']")
        ],
        dtype=float,
    )
    positions = np.array(
        [
            [float(x) for x in row.text.split()]
            for row in structure.find("varray[@name='positions']")
        ],
        dtype=float,
    )

    symbols: list[str] = []
    atoms_array = root.find("atominfo/array[@name='atoms']/set")
    if atoms_array is None:
        raise RuntimeError("No atomic species information found in vasprun file.")
    for entry in atoms_array.findall("rc"):
        symbols.append(entry.findall("c")[0].text.strip())

    if len(symbols) != len(positions):
        raise RuntimeError("Atom count mismatch between structure and atominfo.")
    return lattice, positions, symbols


def read_force_constants_from_vasprun(
    path: Path,
) -> tuple[np.ndarray, list[str]]:
    """Read DFPT force constants in eV/Angstrom^2 from a VASP vasprun.xml.gz.

    Phonopy's VASP parser converts the mass-weighted DFPT Hessian into
    supercell force constants with shape (N, N, 3, 3).
    """
    with gzip.open(path, "rb") as handle:
        result = Vasprun(handle).read_force_constants()
    if isinstance(result, tuple):
        force_constants, elements = result
    else:
        force_constants = result
        elements = ["Si"]
    return np.asarray(force_constants, dtype=float), elements


def compute_phonon_dos(
    path: Path,
    mesh: tuple[int, int, int] = (31, 31, 31),
) -> tuple[np.ndarray, np.ndarray]:
    """Build the 2-atom Si primitive cell and compute its phonon DOS."""
    lattice, positions, symbols = read_structure_from_vasprun(path)
    force_constants, _ = read_force_constants_from_vasprun(path)

    n_atoms = len(positions)
    if force_constants.shape != (n_atoms, n_atoms, 3, 3):
        raise RuntimeError(
            f"Unexpected force-constant shape {force_constants.shape}; "
            f"expected {(n_atoms, n_atoms, 3, 3)}."
        )

    # The 16-atom DFPT cell is a 2 x 2 x 2 supercell of diamond Si.  Taking
    # half of each supercell lattice vector defines the 2-atom primitive cell:
    #   a_p = a_s / 2, b_p = b_s / 2, c_p = c_s / 2
    # and primitive fractional positions (0,0,0) and (3/4, 1/2, 3/4).
    primitive_matrix = 0.5 * np.eye(3)
    unitcell = PhonopyAtoms(
        symbols=symbols,
        cell=lattice,
        scaled_positions=positions,
    )

    phonon = Phonopy(
        unitcell,
        supercell_matrix=np.eye(3, dtype=int),
        primitive_matrix=primitive_matrix,
        symprec=1e-5,
    )

    if len(phonon.primitive) != 2:
        raise RuntimeError(
            f"Expected a 2-atom Si primitive cell, got {len(phonon.primitive)} atoms."
        )

    phonon.force_constants = force_constants

    # Dense Gamma-centered mesh with the tetrahedron method for a smooth DOS.
    phonon.run_mesh(list(mesh), is_gamma_center=True)
    phonon.run_total_dos(
        freq_min=0.0,
        freq_max=16.5,
        freq_pitch=0.01,
        use_tetrahedron_method=True,
    )

    total_dos = getattr(phonon, "total_dos", None)
    if (
        total_dos is not None
        and hasattr(total_dos, "frequency_points")
        and hasattr(total_dos, "dos")
    ):
        frequency_points = np.asarray(total_dos.frequency_points, dtype=float)
        dos = np.asarray(total_dos.dos, dtype=float)
    else:
        dos_dict = phonon.get_total_dos_dict()
        frequency_points = np.asarray(dos_dict["frequency_points"], dtype=float)
        dos = np.asarray(dos_dict["total_dos"], dtype=float)

    return frequency_points, dos


def plot_phonon_dos(
    frequency_points: np.ndarray,
    dos: np.ndarray,
    output_path: Path,
) -> None:
    """Save a publication-style phonon DOS figure."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(7.0, 4.5), dpi=200)
    ax.plot(
        frequency_points,
        dos,
        color="#1f5a99",
        linewidth=1.8,
        label="Phonopy total DOS (DFPT)",
    )
    ax.fill_between(
        frequency_points,
        dos,
        color="#6baed6",
        alpha=0.35,
        linewidth=0,
    )

    ax.set_xlim(0.0, 16.2)
    ax.set_ylim(0.0, float(np.max(dos)) * 1.08)
    ax.set_xlabel("Frequency (THz)", fontsize=12)
    ax.set_ylabel("DOS (states / THz / primitive cell)", fontsize=12)
    ax.set_title("Phonon density of states of diamond Si", fontsize=13)
    ax.grid(True, alpha=0.3, linestyle="--", linewidth=0.6)
    ax.legend(frameon=False, fontsize=10, loc="upper left")
    ax.tick_params(direction="in", top=True, right=True, labelsize=10)
    fig.tight_layout()
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compute and plot the Si phonon DOS from a DFPT vasprun file."
    )
    parser.add_argument(
        "--vasprun",
        type=Path,
        default=DEFAULT_VASPRUN,
        help="Path to vasprun.dfpt.phonon.xml.gz",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Output PNG path",
    )
    args = parser.parse_args()

    if not args.vasprun.is_file():
        raise FileNotFoundError(f"Input vasprun file not found: {args.vasprun}")

    frequency_points, dos = compute_phonon_dos(args.vasprun)
    plot_phonon_dos(frequency_points, dos, args.output)

    # The total phonon DOS integrates to 3 * N_atoms = 6 for the 2-atom
    # primitive cell.
    try:
        trapezoid = np.trapezoid
    except AttributeError:  # NumPy < 2.0
        trapezoid = np.trapz
    integrated_states = float(trapezoid(dos, frequency_points))
    print(f"Saved phonon DOS plot to: {args.output}")
    print(f"Frequency range: {frequency_points.min():.2f} - "
          f"{frequency_points.max():.2f} THz")
    print(f"Integrated DOS: {integrated_states:.3f} states/primitive cell")


if __name__ == "__main__":
    main()
