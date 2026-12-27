"""Compute and plot the phonon DOS of silicon from VASP DFPT results.

The VASP DFPT calculation in benchmark/datasets/materials_genomics/
vasprun.dfpt.phonon.xml.gz was performed for a 2x2x2 supercell of the
2-atom primitive cell of diamond-structure Si (16 atoms, space group Fd-3m).
This script:

1. Parses the structure and the mass-weighted DFPT Hessian from vasprun.xml.gz.
2. Defines the 2-atom Si primitive cell and rebuilds the 2x2x2 supercell
   relationship with Phonopy.
3. Aligns the force constants to Phonopy's supercell atom ordering.
4. Computes the phonon DOS on a Gamma-centered q-mesh with the tetrahedron
   method and saves a plot to pred_results/phonon_dos.png.
"""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from phonopy import Phonopy
from phonopy.interface.vasp import parse_force_constants
from phonopy.structure.atoms import PhonopyAtoms

WORKSPACE = Path(__file__).resolve().parent
DATASET_DIR = WORKSPACE / "benchmark" / "datasets" / "materials_genomics"
VASPRUN = DATASET_DIR / "vasprun.dfpt.phonon.xml.gz"
OUTPUT_FIGURE = WORKSPACE / "pred_results" / "phonon_dos.png"

SUPERCELL_MATRIX = [[2, 0, 0], [0, 2, 0], [0, 0, 2]]
MESH = [21, 21, 21]


def _parse_vasprun_structure(path: Path) -> PhonopyAtoms:
    """Read lattice, scaled positions and chemical symbols from vasprun.xml.gz."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as fh:
        root = ET.fromstring(fh.read())

    # Chemical symbols and counts from <atominfo><array name="atomtypes">
    symbols: list[str] = []
    for rc in root.findall("./atominfo/array[@name='atomtypes']/set/rc"):
        cols = [c.text.strip() for c in rc.findall("c")]
        count = int(cols[0])
        symbol = cols[1]
        symbols.extend([symbol] * count)

    structure = root.find("./structure[@name='initialpos']")
    if structure is None:
        structure = root.find("./structure")
    if structure is None:
        raise RuntimeError("No <structure> block found in vasprun.xml")

    lattice = np.array(
        [
            [float(x) for x in v.text.split()]
            for v in structure.findall("./crystal/varray[@name='basis']/v")
        ],
        dtype=float,
    )
    positions = np.array(
        [
            [float(x) for x in v.text.split()]
            for v in structure.findall("./varray[@name='positions']/v")
        ],
        dtype=float,
    )
    if len(symbols) != len(positions):
        symbols = ["Si"] * len(positions)
    return PhonopyAtoms(symbols=symbols, cell=lattice, scaled_positions=positions)


def _build_primitive_cell(supercell: PhonopyAtoms, supercell_matrix) -> PhonopyAtoms:
    """Derive the primitive cell when the input cell is a supercell of it.

    Here the DFPT cell is the 2x2x2 supercell of the Si primitive cell, so the
    primitive lattice is the supercell lattice divided by 2 (along each axis)
    and the primitive fractional coordinates are 2 * (supercell fractional
    coordinates) modulo 1.
    """
    smat = np.array(supercell_matrix, dtype=float)
    if not np.allclose(smat, np.diag(np.diag(smat))) or not np.all(
        np.diag(smat) == 2
    ):
        raise NotImplementedError("Primitive-cell builder expects a 2x2x2 supercell")

    primitive_lattice = supercell.cell / 2.0

    primitive_positions: list[np.ndarray] = []
    primitive_symbols: list[str] = []
    for symbol, pos in zip(supercell.symbols, supercell.scaled_positions):
        p = (2.0 * np.asarray(pos)) % 1.0
        # Remove numerical noise and duplicate periodic images
        p[np.isclose(p, 1.0, atol=1e-8)] = 0.0
        if not any(
            np.allclose(((p - q + 0.5) % 1.0) - 0.5, 0.0, atol=1e-5)
            for q in primitive_positions
        ):
            primitive_positions.append(p)
            primitive_symbols.append(symbol)

    return PhonopyAtoms(
        symbols=primitive_symbols,
        cell=primitive_lattice,
        scaled_positions=primitive_positions,
    )


def _align_force_constants(
    phonopy: Phonopy, xml_positions: np.ndarray, force_constants: np.ndarray
) -> np.ndarray:
    """Permute XML force constants into Phonopy's supercell atom order."""
    sc_positions = phonopy.supercell.scaled_positions
    if len(sc_positions) != len(xml_positions):
        raise RuntimeError(
            f"Atom count mismatch: Phonopy {len(sc_positions)} vs XML {len(xml_positions)}"
        )

    mapping: list[int] = []
    for p in sc_positions:
        diffs = np.max(
            np.abs(((xml_positions - p + 0.5) % 1.0) - 0.5), axis=1
        )
        idx = int(np.argmin(diffs))
        if diffs[idx] > 1e-4:
            raise RuntimeError("Failed to match Phonopy supercell atoms to XML atoms")
        mapping.append(idx)
    if sorted(mapping) != list(range(len(xml_positions))):
        raise RuntimeError("Supercell atom mapping is not a permutation")

    return force_constants[np.ix_(mapping, mapping)]


def _get_total_dos(phonopy: Phonopy) -> tuple[np.ndarray, np.ndarray]:
    """Extract total DOS arrays in a Phonopy-version-independent way."""
    phonopy.run_total_dos(use_tetrahedron_method=True)
    if hasattr(phonopy, "total_dos"):
        total_dos = phonopy.total_dos
        return (
            np.asarray(total_dos.frequency_points),
            np.asarray(total_dos.dos),
        )
    dos_dict = phonopy.get_total_dos_dict()
    return (
        np.asarray(dos_dict["frequency_points"]),
        np.asarray(dos_dict["total_dos"]),
    )


def _get_mesh_frequencies(phonopy: Phonopy) -> np.ndarray:
    """Extract mesh frequencies in a Phonopy-version-independent way."""
    phonopy.run_mesh(MESH, with_eigenvectors=False)
    if hasattr(phonopy, "mesh") and hasattr(phonopy.mesh, "frequencies"):
        return np.asarray(phonopy.mesh.frequencies)
    return np.asarray(phonopy.get_mesh_dict()["frequencies"])


def main() -> None:
    supercell = _parse_vasprun_structure(VASPRUN)
    primitive = _build_primitive_cell(supercell, SUPERCELL_MATRIX)

    print(
        f"Loaded {len(supercell)}-atom cell ({supercell.formula}); "
        f"primitive cell: {len(primitive)} atoms ({primitive.formula})"
    )
    print("Primitive lattice (Angstrom):\n", primitive.cell)

    fc_result = parse_force_constants(VASPRUN)
    if isinstance(fc_result, tuple):
        force_constants, elements = fc_result
    else:  # pragma: no cover - compatibility with older Phonopy releases
        force_constants, elements = fc_result, ["Si"]
    print(f"DFPT force constants shape: {force_constants.shape}, elements: {elements}")

    phonopy = Phonopy(
        primitive,
        supercell_matrix=SUPERCELL_MATRIX,
        primitive_matrix="P",
    )
    phonopy.force_constants = _align_force_constants(
        phonopy, supercell.scaled_positions, force_constants
    )
    phonopy.symmetrize_force_constants()

    mesh_frequencies = _get_mesh_frequencies(phonopy)
    print(
        "Mesh frequencies (THz): min = "
        f"{mesh_frequencies.min():.4f}, max = {mesh_frequencies.max():.4f}"
    )

    frequencies, dos = _get_total_dos(phonopy)

    positive = frequencies[frequencies >= -1e-3]
    trapezoid = getattr(np, "trapezoid", None) or np.trapz
    integral = trapezoid(dos, frequencies)
    print(
        "DOS frequency range (THz): "
        f"{positive.min():.3f} to {positive.max():.3f}; "
        f"integrated DOS = {integral:.4f} states (expected 6 for 2-atom Si primitive cell)"
    )

    OUTPUT_FIGURE.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(7, 4.5), dpi=150)
    ax.plot(frequencies, dos, color="#1f4e79", linewidth=1.6)
    ax.axhline(0.0, color="black", linewidth=0.6, alpha=0.4)
    ax.set_xlim(0.0, max(1.0, np.ceil(mesh_frequencies.max() * 1.05)))
    ax.set_ylim(bottom=0.0)
    ax.set_xlabel("Frequency (THz)")
    ax.set_ylabel("Phonon DOS (states / THz / primitive cell)")
    ax.set_title("Phonon density of states of Si (DFPT, 2-atom primitive cell)")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(OUTPUT_FIGURE)
    plt.close(fig)
    print(f"Saved DOS plot to {OUTPUT_FIGURE}")


if __name__ == "__main__":
    main()
