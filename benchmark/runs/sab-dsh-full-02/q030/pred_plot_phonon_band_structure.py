#!/usr/bin/env python3
"""Compute and plot the phonon band structure from a VASP phonon XML file.

The input file is the VASP finite-displacement / DFPT phonon output
``vasprun.dfpt.phonon.xml.gz``.  It contains a 2x2x2 supercell of diamond Si
(16 atoms = 8 primitive cells x 2 atoms) and the full supercell Hessian at
Gamma.  The supercell force constants are mapped back onto the 2-atom fcc
primitive cell using shortest periodic images, Fourier-interpolated along the
standard fcc high-symmetry path, and plotted in THz.
"""

from __future__ import annotations

import gzip
import itertools
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


# Conversion from sqrt(eV / (A^2 amu)) to THz.
_EV = 1.602176634e-19
_ANG = 1.0e-10
_AMU = 1.66053906660e-27
THZ_FACTOR = math.sqrt(_EV / (_ANG**2 * _AMU)) / (2.0 * math.pi) / 1.0e12
CM1_PER_THZ = 33.3564095


def load_phonon_xml(path: Path):
    """Read lattice, atomic positions/masses, and the dynmat Hessian."""
    with gzip.open(path, "rb") as fh:
        root = ET.fromstring(fh.read())

    structure = root.find('structure[@name="initialpos"]')
    if structure is None:
        structure = root.find("structure")

    basis = np.array(
        [
            [float(x) for x in v.text.split()]
            for v in structure.findall('crystal/varray[@name="basis"]/v')
        ],
        dtype=float,
    )
    positions = np.array(
        [
            [float(x) for x in v.text.split()]
            for v in structure.findall('varray[@name="positions"]/v')
        ],
        dtype=float,
    )

    # Atom masses from <atominfo><array name="atomtypes">.
    atomtypes = root.findall(
        'atominfo/array[@name="atomtypes"]/set/rc'
    )
    masses_by_type = []
    for rc in atomtypes:
        cols = rc.findall("c")
        masses_by_type.append(float(cols[2].text))

    atom_array = root.findall('atominfo/array[@name="atoms"]/set/rc')
    atom_type_indices = []
    for rc in atom_array:
        cols = rc.findall("c")
        atom_type_indices.append(int(cols[1].text) - 1)
    masses = np.array([masses_by_type[i] for i in atom_type_indices], dtype=float)

    hessian_node = root.find('calculation/dynmat/varray[@name="hessian"]')
    hessian = np.array(
        [[float(x) for x in row.text.split()] for row in hessian_node.findall("v")],
        dtype=float,
    )
    return basis, positions, masses, hessian


def build_primitive_mapping(basis, positions):
    """Map the 16-atom 2x2x2 supercell onto the 2-atom fcc primitive cell.

    Returns primitive direct lattice, primitive basis offsets, the central
    supercell atom for each primitive atom, and the lookup from
    (sublattice, primitive-cell index) to supercell atom index.
    """
    n_atoms = len(positions)
    if n_atoms != 16:
        raise ValueError(f"Expected the 16-atom Si supercell, found {n_atoms} atoms.")

    # The supercell vectors are twice the primitive fcc vectors in this file.
    primitive_basis = basis / 2.0

    # Fractional coordinates in the primitive basis.
    frac_prim = 2.0 * positions

    # Split into the two carbon/diamond-like sublattices, identified by their
    # fractional offset modulo one.
    offsets = []
    sub_of_atom = np.empty(n_atoms, dtype=int)
    cell_of_atom = np.empty((n_atoms, 3), dtype=int)
    for i, r in enumerate(frac_prim):
        cell = np.floor(r + 1.0e-7).astype(int)
        offset = np.round(r - cell, 8)
        match = None
        for s, existing in enumerate(offsets):
            if np.allclose(offset, existing, atol=1.0e-5):
                match = s
                break
        if match is None:
            offsets.append(offset)
            match = len(offsets) - 1
        sub_of_atom[i] = match
        cell_of_atom[i] = cell

    if len(offsets) != 2:
        raise ValueError(f"Expected 2 primitive sublattices, found {len(offsets)}.")

    tau = np.array(offsets, dtype=float)
    lookup = {}
    for i in range(n_atoms):
        key = (int(sub_of_atom[i]), tuple(int(v) for v in cell_of_atom[i]))
        lookup[key] = i

    # Central primitive atoms are at primitive-cell index (0, 0, 0).
    central = [lookup[(s, (0, 0, 0))] for s in range(2)]
    grid_cells = [
        (i, j, k) for i in range(2) for j in range(2) for k in range(2)
    ]
    return primitive_basis, tau, central, lookup, sub_of_atom, grid_cells


def build_fourier_force_constants(basis, positions, hessian):
    """Return blocks of the supercell Hessian with their real-space R vectors.

    For each pair (central atom of sublattice kappa at cell 0, supercell atom
    of sublattice kappa' at cell g), find all shortest periodic-image vectors
    in the supercell.  Each image is assigned the corresponding primitive-cell
    translation R.  If several images are equally short, the Hessian block is
    split equally between them.
    """
    primitive_basis, tau, central, lookup, sub_of_atom, grid_cells = (
        build_primitive_mapping(basis, positions)
    )

    n_atoms = len(positions)
    # Hessian blocks: block[i, j] is the 3x3 Cartesian block for atoms i, j.
    blocks = hessian.reshape(n_atoms, 3, n_atoms, 3).transpose(0, 2, 1, 3)

    # Supercell lattice translations sufficient for finding minimum images.
    image_shifts = [
        np.array(t, dtype=float)
        for t in itertools.product(range(-2, 3), repeat=3)
    ]
    tol = 1.0e-6

    # fc_map[(k1, k2, g)] = (3x3 block, list of integer R vectors)
    fc_map = {}
    for k1 in range(2):
        i0 = central[k1]
        for k2 in range(2):
            for g in grid_cells:
                j = lookup[(k2, g)]
                delta_super = positions[j] - positions[i0]

                best_dist = None
                best_shifts = []
                for shift in image_shifts:
                    d_frac_super = delta_super - shift
                    d_cart = d_frac_super @ basis
                    dist = float(np.linalg.norm(d_cart))
                    if best_dist is None or dist < best_dist - tol:
                        best_dist = dist
                        best_shifts = [shift]
                    elif abs(dist - best_dist) <= tol:
                        best_shifts.append(shift)

                r_vectors = []
                for shift in best_shifts:
                    d_frac_super = delta_super - shift
                    # Convert the displacement to primitive fractional coords.
                    delta_prim = 2.0 * d_frac_super
                    cell_translation = delta_prim - (tau[k2] - tau[k1])
                    r_vec = np.rint(cell_translation).astype(int)
                    if np.max(
                        np.abs(cell_translation - r_vec.astype(float))
                    ) > 1.0e-4:
                        raise RuntimeError(
                            "Could not assign an integer primitive-cell translation."
                        )
                    r_vectors.append(r_vec)

                fc_map[(k1, k2, g)] = (
                    blocks[i0, j],
                    r_vectors,
                )

    return primitive_basis, tau, central, grid_cells, fc_map


def dynamical_matrix(q, tau, central, grid_cells, fc_map):
    """Construct the 6x6 mass-weighted dynamical matrix at wave vector q.

    q is given in fractional coordinates of the primitive reciprocal lattice.
    The VASP Hessian is already mass-weighted and has the opposite sign to the
    physical dynamical matrix, so eigenvalues are negated when forming
    frequencies.
    """
    q = np.asarray(q, dtype=float)
    n_prim = len(central)
    matrix = np.zeros((3 * n_prim, 3 * n_prim), dtype=complex)

    for k1 in range(n_prim):
        for k2 in range(n_prim):
            block = np.zeros((3, 3), dtype=complex)
            for g in grid_cells:
                fc_block, r_vectors = fc_map[(k1, k2, g)]
                weight = 1.0 / len(r_vectors)
                for r_vec in r_vectors:
                    phase = np.exp(2j * np.pi * np.dot(q, r_vec))
                    block += weight * fc_block * phase
            matrix[
                3 * k1 : 3 * k1 + 3,
                3 * k2 : 3 * k2 + 3,
            ] = block

    # Remove tiny numerical anti-Hermitian noise from finite precision.
    return 0.5 * (matrix + matrix.conj().T)


def phonon_frequencies(q, tau, central, grid_cells, fc_map):
    """Return the six positive phonon frequencies in THz at q."""
    dynmat = dynamical_matrix(q, tau, central, grid_cells, fc_map)
    eigenvalues = np.linalg.eigvalsh(dynmat)
    omega_squared = np.maximum(-eigenvalues, 0.0)
    frequencies = np.sqrt(omega_squared) * THZ_FACTOR
    frequencies[frequencies < 1.0e-4] = 0.0
    return frequencies


def find_conventional_cubic_axes(primitive_basis):
    """Find three orthogonal conventional cubic axes of the fcc lattice."""
    lengths_sq = np.sum(primitive_basis**2, axis=1)
    primitive_len_sq = float(np.mean(lengths_sq))
    target_sq = 2.0 * primitive_len_sq

    candidates = []
    for n in itertools.product(range(-3, 4), repeat=3):
        if n == (0, 0, 0):
            continue
        vec = np.array(n, dtype=float) @ primitive_basis
        if abs(float(np.dot(vec, vec)) - target_sq) < 1.0e-4:
            candidates.append(vec)

    for comb in itertools.combinations(range(len(candidates)), 3):
        axes = np.array([candidates[i] for i in comb])
        if np.linalg.det(axes) <= 0.0:
            continue
        if all(
            abs(float(np.dot(axes[a], axes[b]))) < 1.0e-4
            for a in range(3)
            for b in range(a + 1, 3)
        ):
            return axes

    raise RuntimeError("Could not determine conventional cubic axes.")


def build_high_symmetry_path(primitive_basis):
    """Return high-symmetry labels and primitive-basis fractional k-points.

    Standard fcc path: Gamma-X-W-K-Gamma-L-U-W-L-K.
    """
    cubic_axes = find_conventional_cubic_axes(primitive_basis)
    cubic_a = float(np.linalg.norm(cubic_axes[0]))

    # Conventional reciprocal coordinates in units of 2*pi/a.
    path_conventional = [
        (r"$\Gamma$", (0.0, 0.0, 0.0)),
        ("X", (0.0, 1.0, 0.0)),
        ("W", (0.5, 1.0, 0.0)),
        ("K", (0.75, 0.75, 0.0)),
        (r"$\Gamma$", (0.0, 0.0, 0.0)),
        ("L", (0.5, 0.5, 0.5)),
        ("U", (0.25, 1.0, 0.25)),
        ("W", (0.5, 1.0, 0.0)),
        ("L", (0.5, 0.5, 0.5)),
        ("K", (0.75, 0.75, 0.0)),
    ]

    labels = []
    q_primitive = []
    for label, kc in path_conventional:
        kc_arr = np.asarray(kc, dtype=float)
        # k_cart / (2*pi) = (kc @ cubic_axes) / a^2
        # q_prim = (k_cart/(2*pi)) @ primitive_basis.T
        q = ((kc_arr @ cubic_axes) / cubic_a**2) @ primitive_basis.T
        labels.append(label)
        q_primitive.append(q)

    return labels, np.array(q_primitive, dtype=float)


def main():
    root_dir = Path(__file__).resolve().parent
    xml_path = (
        root_dir
        / "benchmark"
        / "datasets"
        / "materials_genomics"
        / "vasprun.dfpt.phonon.xml.gz"
    )
    output_path = root_dir / "pred_results" / "phonon_bandstructure.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    basis, positions, masses, hessian = load_phonon_xml(xml_path)

    primitive_basis, tau, central, grid_cells, fc_map = (
        build_fourier_force_constants(basis, positions, hessian)
    )

    labels, q_nodes = build_high_symmetry_path(primitive_basis)

    # Sample each segment on a fine grid.  The wave-vector coordinate is the
    # Cartesian reciprocal-space path length in A^-1.
    reciprocal_basis = 2.0 * np.pi * np.linalg.inv(primitive_basis).T
    n_points_per_segment = 140

    q_list = []
    x_list = []
    tick_positions = [0.0]
    distance = 0.0

    for seg in range(len(q_nodes) - 1):
        q_start = q_nodes[seg]
        q_end = q_nodes[seg + 1]
        seg_vector = q_end - q_start
        seg_length = float(np.linalg.norm(seg_vector @ reciprocal_basis))

        # Exclude the endpoint; it is included as the start of the next segment
        # or appended once at the very end.
        for t in np.linspace(0.0, 1.0, n_points_per_segment, endpoint=False):
            q = q_start + t * seg_vector
            q_list.append(q)
            x_list.append(distance + t * seg_length)

        distance += seg_length
        tick_positions.append(distance)

    # Append the final path endpoint.
    q_list.append(q_nodes[-1])
    x_list.append(distance)

    bands = np.array(
        [
            phonon_frequencies(q, tau, central, grid_cells, fc_map)
            for q in q_list
        ]
    )
    x = np.array(x_list, dtype=float)

    # Plot.
    fig, ax = plt.subplots(figsize=(9.0, 6.0), dpi=220)
    band_color = "#1f5aa6"
    for band_index in range(bands.shape[1]):
        ax.plot(
            x,
            bands[:, band_index],
            color=band_color,
            linewidth=1.7,
            solid_capstyle="round",
        )

    for tick in tick_positions[1:-1]:
        ax.axvline(tick, color="#4d4d4d", linewidth=0.8, alpha=0.85)
    ax.axhline(0.0, color="#4d4d4d", linewidth=0.8, linestyle="--", alpha=0.7)

    ax.set_xticks(tick_positions)
    ax.set_xticklabels(labels, fontsize=13)
    ax.set_xlim(0.0, distance)
    y_max = float(np.max(bands))
    ax.set_ylim(0.0, y_max * 1.08)
    ax.set_ylabel("Frequency (THz)", fontsize=12)
    ax.set_xlabel("Wave vector", fontsize=12)
    ax.set_title("Phonon Band Structure of Si", fontsize=14, pad=12)
    ax.grid(axis="y", color="#d9d9d9", linewidth=0.6, alpha=0.7)
    ax.tick_params(axis="y", labelsize=10)

    # Secondary axis in cm^-1.
    ax_cm = ax.twinx()
    y0, y1 = ax.get_ylim()
    ax_cm.set_ylim(y0 * CM1_PER_THZ, y1 * CM1_PER_THZ)
    ax_cm.set_ylabel(r"Frequency (cm$^{-1}$)", fontsize=12)
    ax_cm.tick_params(axis="y", labelsize=10)

    for spine in ax.spines.values():
        spine.set_linewidth(0.9)
    for spine in ax_cm.spines.values():
        spine.set_linewidth(0.9)

    fig.tight_layout()
    fig.savefig(output_path, dpi=220, bbox_inches="tight")
    plt.close(fig)

    print(f"Wrote {output_path}")
    print(f"Maximum phonon frequency: {y_max:.3f} THz")
    print(f"Path length: {distance:.3f} A^-1")


if __name__ == "__main__":
    main()
