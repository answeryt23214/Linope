#!/usr/bin/env python3
"""Calculate and plot the phonon band structure from VASP DFPT output.

The input is a VASP DFPT ``vasprun.dfpt.phonon.xml.gz`` file containing the
force-constant (dynamical-matrix) Hessian of a supercell.  For diamond Si the
DFPT supercell is a 2x2x2 supercell of the two-atom primitive cell.  The
supercell force constants are Fourier transformed to the primitive cell to
obtain the phonon dispersion along the standard FCC high-symmetry path.

Output: pred_results/phonon_bandstructure.png
"""

from __future__ import annotations

import gzip
import itertools
import os
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# Conversion from sqrt(eV / (Angstrom^2 * amu)) to THz
THZ_CONVERSION = 15.633302

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_XML = str(
    BASE_DIR
    / "benchmark"
    / "datasets"
    / "materials_genomics"
    / "vasprun.dfpt.phonon.xml.gz"
)
OUTPUT_PNG = str(BASE_DIR / "pred_results" / "phonon_bandstructure.png")


def parse_phonon_xml(path: str):
    """Read lattice, atomic positions, masses and dynamical-matrix Hessian."""
    with gzip.open(path, "rb") as fh:
        root = ET.parse(fh).getroot()

    # Use the final relaxed structure (same as initial for this DFPT run)
    structures = root.findall("structure")
    structure = structures[-1]

    crystal = structure.find("crystal")
    basis = crystal.find("varray[@name='basis']")
    lattice = np.array(
        [[float(x) for x in v.text.split()] for v in basis.findall("v")],
        dtype=float,
    )

    pos_elem = structure.find("varray[@name='positions']")
    positions_frac = np.array(
        [[float(x) for x in v.text.split()] for v in pos_elem.findall("v")],
        dtype=float,
    )
    # Keep them wrapped into [0, 1)
    positions_frac = positions_frac % 1.0

    # Atomic masses and species
    atominfo = root.find("atominfo")
    atoms_array = atominfo.find("array[@name='atoms']")
    atom_symbols = []
    atom_type_ids = []
    for rc in atoms_array.findall("set/rc"):
        fields = [(c.text or "").strip() for c in rc.findall("c")]
        atom_symbols.append(fields[0])
        atom_type_ids.append(int(fields[1]))

    types_array = atominfo.find("array[@name='atomtypes']")
    type_data = []
    for rc in types_array.findall("set/rc"):
        fields = [(c.text or "").strip() for c in rc.findall("c")]
        type_data.append(
            {
                "count": int(fields[0]),
                "symbol": fields[1],
                "mass": float(fields[2]),
            }
        )

    masses = np.array([type_data[tid - 1]["mass"] for tid in atom_type_ids])

    # DFPT Hessian (mass-weighted dynamical matrix, VASP writes -D)
    dynmat = root.find(".//dynmat")
    hessian_elem = dynmat.find("varray[@name='hessian']")
    hessian = np.array(
        [[float(x) for x in v.text.split()] for v in hessian_elem.findall("v")],
        dtype=float,
    )

    n_atoms = positions_frac.shape[0]
    if hessian.shape != (3 * n_atoms, 3 * n_atoms):
        raise ValueError(
            f"Unexpected Hessian shape {hessian.shape} for {n_atoms} atoms"
        )

    # VASP's Hessian has a sign convention giving negative eigenvalues for
    # stable phonon modes; the physical mass-weighted dynamical matrix is -H.
    dyn_sc = -hessian.reshape(n_atoms, 3, n_atoms, 3)

    return lattice, positions_frac, masses, atom_symbols, dyn_sc


def translation_maps_structure(lattice, positions_frac, atom_symbols, t_frac):
    """Check whether a fractional translation maps the structure onto itself."""
    n = len(positions_frac)
    shifted = (positions_frac + t_frac) % 1.0
    for i in range(n):
        ok = False
        for j in range(n):
            if atom_symbols[i] != atom_symbols[j]:
                continue
            diff = shifted[i] - positions_frac[j]
            diff -= np.rint(diff)
            if np.linalg.norm(diff @ lattice) < 1e-3:
                ok = True
                break
        if not ok:
            return False
    return True


def find_primitive_cell(lattice, positions_frac, atom_symbols):
    """For a diagonal 2x2x2 (or n1 x n2 x n3) supercell find primitive cell.

    Returns primitive lattice, primitive fractional basis positions
    (in primitive lattice coordinates), basis keys for supercell atoms,
    translation indices of supercell atoms, and representative atom indices.
    """
    n_atoms = positions_frac.shape[0]

    # Find the smallest supercell subdivision along each supercell axis
    divisors = []
    for axis in range(3):
        found = 1
        # A pure lattice translation along this supercell axis may be A/n for
        # the largest n that maps all atoms onto equivalent atoms.
        for n in range(2, 9):
            t = np.zeros(3)
            t[axis] = 1.0 / n
            if translation_maps_structure(lattice, positions_frac, atom_symbols, t):
                found = n
        divisors.append(found)
    divisors = np.array(divisors, dtype=int)

    if np.prod(divisors) <= 1:
        # No reduction found: treat the cell itself as primitive
        divisors = np.ones(3, dtype=int)

    prim_lattice = lattice / divisors[:, None]
    n_cells = int(np.prod(divisors))

    # Express supercell fractional coordinates in primitive lattice coordinates
    prim_coords = positions_frac * divisors[None, :]

    # Identify basis atoms modulo primitive lattice translations
    basis_positions = []
    basis_keys = []
    translation_indices = []

    def coord_key(frac):
        frac_mod = frac % 1.0
        # Handle values very close to 1
        frac_mod[np.isclose(frac_mod, 1.0, atol=1e-5)] = 0.0
        return tuple(np.round(frac_mod, 4))

    for i in range(n_atoms):
        p = prim_coords[i]
        frac_mod = p % 1.0
        frac_mod[np.isclose(frac_mod, 1.0, atol=1e-5)] = 0.0
        key = coord_key(frac_mod)
        if key not in basis_positions:
            basis_positions.append(key)
        basis_keys.append(key)
        translation_indices.append(tuple(np.rint(p - frac_mod).astype(int)))

    # Representative supercell atom for each primitive basis atom at cell (0,0,0)
    unique_keys = []
    for key in basis_keys:
        if key not in unique_keys:
            unique_keys.append(key)
    rep_indices = []
    for key in unique_keys:
        rep = None
        for i in range(n_atoms):
            if basis_keys[i] == key and translation_indices[i] == (0, 0, 0):
                rep = i
                break
        if rep is None:
            # Fall back to first atom of this basis type
            rep = next(i for i in range(n_atoms) if basis_keys[i] == key)
        rep_indices.append(rep)

    # Map each basis key to a sublattice index
    key_to_sublattice = {key: idx for idx, key in enumerate(unique_keys)}
    sublattice_of_atom = np.array([key_to_sublattice[k] for k in basis_keys])

    # Check number of cells
    if len(unique_keys) * n_cells != n_atoms:
        # Still proceed; but this is expected for a perfect supercell
        pass

    return (
        prim_lattice,
        np.array(unique_keys, dtype=float),
        rep_indices,
        sublattice_of_atom,
        divisors,
    )


def find_smallest_vectors(lattice, atom_pos_frac, ref_pos_frac, tol=1e-4):
    """All shortest vectors from ref atom to periodic images of atom_pos."""
    n_max = 2
    candidates = []
    min_dist = np.inf
    for n1, n2, n3 in itertools.product(range(-n_max, n_max + 1), repeat=3):
        shift = np.array([n1, n2, n3], dtype=float)
        vec_frac = atom_pos_frac + shift - ref_pos_frac
        vec_cart = vec_frac @ lattice
        dist = np.linalg.norm(vec_cart)
        if dist < min_dist - 1e-8:
            min_dist = dist
            candidates = [vec_cart]
        elif abs(dist - min_dist) <= tol:
            candidates.append(vec_cart)
    return np.array(candidates)


def build_dynamical_matrix(q_cart, dyn_sc, primitive_data, shortest_vectors):
    """Construct the primitive-cell dynamical matrix at Cartesian q (rad/A)."""
    prim_lattice, prim_basis, rep_indices, sublattice_of_atom, _ = primitive_data
    n_prim = len(rep_indices)
    D = np.zeros((3 * n_prim, 3 * n_prim), dtype=complex)

    for i, rep in enumerate(rep_indices):
        for k in range(dyn_sc.shape[0]):
            j = sublattice_of_atom[k]
            vecs = shortest_vectors[i][k]
            phases = np.exp(1j * (vecs @ q_cart))
            phase = phases.mean()
            D[3 * i : 3 * i + 3, 3 * j : 3 * j + 3] += (
                dyn_sc[rep, :, k, :] * phase
            )

    # Enforce Hermiticity numerically
    D = 0.5 * (D + D.conj().T)
    return D


def find_cubic_conventional_axes(prim_lattice):
    """Find orthogonal conventional cubic lattice vectors from an FCC primitive basis."""
    lengths = np.linalg.norm(prim_lattice, axis=1)
    target = np.sqrt(2.0) * np.mean(lengths)

    combos = []
    for c in itertools.product(range(-2, 3), repeat=3):
        if not any(c):
            continue
        v = np.array(c, dtype=float) @ prim_lattice
        if abs(np.linalg.norm(v) - target) < 1e-2:
            combos.append((c, v))

    for i in range(len(combos)):
        for j in range(i + 1, len(combos)):
            if abs(np.dot(combos[i][1], combos[j][1])) > 1e-3:
                continue
            for k in range(j + 1, len(combos)):
                if (
                    abs(np.dot(combos[i][1], combos[k][1])) < 1e-3
                    and abs(np.dot(combos[j][1], combos[k][1])) < 1e-3
                ):
                    C = np.array([combos[i][1], combos[j][1], combos[k][1]])
                    if np.linalg.det(C) < 0:
                        C[2] *= -1
                    return C

    raise RuntimeError("Could not identify conventional cubic axes")


def main():
    xml_path = DEFAULT_XML
    out_path = OUTPUT_PNG
    if len(os.sys.argv) > 1:
        xml_path = os.sys.argv[1]
    if len(os.sys.argv) > 2:
        out_path = os.sys.argv[2]

    lattice, positions_frac, masses, atom_symbols, dyn_sc = parse_phonon_xml(
        xml_path
    )
    print(f"Read {xml_path}: {len(positions_frac)} atoms, symbols={set(atom_symbols)}")

    (
        prim_lattice,
        prim_basis,
        rep_indices,
        sublattice_of_atom,
        divisors,
    ) = find_primitive_cell(lattice, positions_frac, atom_symbols)
    prim_data = (
        prim_lattice,
        prim_basis,
        rep_indices,
        sublattice_of_atom,
        divisors,
    )
    print(f"Supercell divisors: {divisors.tolist()}")
    print(f"Primitive cell: {len(rep_indices)} atoms, basis={prim_basis.tolist()}")

    # Precompute shortest vectors from each primitive representative to every
    # supercell atom (periodic images under the supercell lattice)
    shortest_vectors = []
    for rep in rep_indices:
        ref_pos = positions_frac[rep]
        vec_for_k = []
        for k in range(positions_frac.shape[0]):
            vecs = find_smallest_vectors(lattice, positions_frac[k], ref_pos)
            vec_for_k.append(vecs)
        shortest_vectors.append(vec_for_k)

    # Conventional cubic cell for high-symmetry k-points
    cubic_lattice = find_cubic_conventional_axes(prim_lattice)
    a_cubic = np.linalg.norm(cubic_lattice[0])
    recip_cubic = 2.0 * np.pi * np.linalg.inv(cubic_lattice).T
    print(f"Conventional cubic lattice constant: {a_cubic:.4f} A")

    # Standard FCC high-symmetry points in conventional reciprocal coordinates
    # (units 2*pi/a)
    special_points = {
        "G": np.array([0.0, 0.0, 0.0]),
        "X": np.array([0.0, 1.0, 0.0]),
        "W": np.array([1.0, 0.5, 0.0]),
        "K": np.array([0.75, 0.75, 0.0]),
        "L": np.array([0.5, 0.5, 0.5]),
        "U": np.array([1.0, 0.25, 0.25]),
    }
    labels = ["Γ", "X", "W", "K", "Γ", "L", "U", "W", "L", "K"]
    point_names = ["G", "X", "W", "K", "G", "L", "U", "W", "L", "K"]

    # Break path into segments, 60 points per segment
    n_per_seg = 60
    q_path = []
    q_dist = []
    tick_positions = []
    cumulative = 0.0

    for seg in range(len(point_names) - 1):
        f_start = special_points[point_names[seg]]
        f_end = special_points[point_names[seg + 1]]
        q_start = f_start @ recip_cubic
        q_end = f_end @ recip_cubic
        seg_dist = np.linalg.norm(q_end - q_start)
        # include start point only for first segment, always include end
        ts = np.linspace(0.0, 1.0, n_per_seg + 1)
        if seg == 0:
            ts = ts
        else:
            ts = ts[1:]
        for t in ts:
            q = q_start + t * (q_end - q_start)
            d = cumulative + t * seg_dist
            q_path.append(q)
            q_dist.append(d)
        tick_positions.append(cumulative)
        cumulative += seg_dist
    tick_positions.append(cumulative)

    q_path = np.array(q_path)
    q_dist = np.array(q_dist)

    # Compute phonon frequencies along the path
    n_branches = 3 * len(rep_indices)
    frequencies = np.zeros((len(q_path), n_branches))
    for iq, q in enumerate(q_path):
        D = build_dynamical_matrix(q, dyn_sc, prim_data, shortest_vectors)
        eigvals = np.linalg.eigvalsh(D)
        # Negative eigenvalues would be imaginary modes; represent them as
        # negative frequencies.
        freqs = np.sign(eigvals) * np.sqrt(np.abs(eigvals)) * THZ_CONVERSION
        frequencies[iq] = freqs

    # Print Gamma-point frequencies as sanity check
    gamma_idx = int(np.argmin(q_dist))
    print(
        "Gamma-point frequencies (THz):",
        np.round(frequencies[gamma_idx], 4).tolist(),
    )

    # Plot
    Path(os.path.dirname(out_path)).mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 11})
    fig, ax = plt.subplots(figsize=(7.5, 5.5))

    for branch in range(n_branches):
        ax.plot(q_dist, frequencies[:, branch], color="#1f4e9c", lw=1.4)

    ax.axhline(0.0, color="k", lw=0.8, ls="--", alpha=0.7)
    for xpos in tick_positions:
        ax.axvline(xpos, color="k", lw=0.6, alpha=0.5)

    ax.set_xticks(tick_positions)
    ax.set_xticklabels(labels)
    ax.set_xlim(q_dist[0], q_dist[-1])
    ax.set_ylabel("Frequency (THz)")
    ax.set_xlabel("Wave vector")
    ax.set_title("Phonon Band Structure (Si, VASP DFPT)")

    ymax = max(np.max(frequencies), 1.0)
    ax.set_ylim(-0.05 * ymax, ymax * 1.08)
    ax.grid(False)
    fig.tight_layout()
    fig.savefig(out_path, dpi=300)
    plt.close(fig)
    print(f"Saved plot to {out_path}")


if __name__ == "__main__":
    main()
