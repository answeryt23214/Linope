#!/usr/bin/env python3
"""Charge density difference for LiMoS2 + F -> LiMoS2_F.

Reads the three VASP CHGCAR files for the two constituents (A = F,
B = LiMoS2) and the combined system (AB = LiMoS2_F), computes

    Delta rho = rho(AB) - rho(A) - rho(B),

writes the result in VASP CHGCAR format, and plots the planar-averaged
charge density difference along the z axis (averaged over x and y).

The CHGCAR charge-density values are stored as rho * V_cell, so the
planar average is converted to physical units (e / Angstrom^3) by
dividing by the unit-cell volume.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def read_chgcar(path: Path):
    """Read a VASP CHGCAR file.

    Returns
    -------
    header_lines : list[str]
        Lines up to and including the FFT grid-dimensions line.
    grid : tuple[int, int, int]
        (nx, ny, nz) FFT grid dimensions.
    density : ndarray, shape (nx * ny * nz,)
        Charge density values in CHGCAR storage order (x fastest,
        then y, then z, i.e. z is the slow index).
    """
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()

    # Locate the FFT grid line: three positive integers after the
    # coordinate block (the lattice lines contain floats).
    grid_idx = None
    grid = None
    for i, line in enumerate(lines):
        parts = line.split()
        if len(parts) != 3:
            continue
        if all(p.isdigit() for p in parts):
            dims = tuple(int(p) for p in parts)
            if all(d > 1 for d in dims):
                grid_idx = i
                grid = dims
                break
    if grid_idx is None or grid is None:
        raise ValueError(f"Could not find FFT grid dimensions in {path}")

    nx, ny, nz = grid
    n_values = nx * ny * nz
    values = []
    for line in lines[grid_idx + 1:]:
        parts = line.split()
        if not parts:
            continue
        if parts[0].lower().startswith("augmentation"):
            break
        try:
            values.extend(float(p) for p in parts)
        except ValueError:
            # Stop before non-numeric sections such as augmentation data.
            break
        if len(values) >= n_values:
            break

    if len(values) < n_values:
        raise ValueError(
            f"{path}: expected {n_values} grid values, found {len(values)}"
        )

    return lines[:grid_idx + 1], grid, np.asarray(values[:n_values], dtype=np.float64)


def lattice_from_header(header_lines):
    """Extract the 3x3 lattice matrix (Angstrom) from CHGCAR header lines."""
    scale = float(header_lines[1].split()[0])
    lattice = np.array(
        [[float(x) for x in header_lines[i].split()[:3]] for i in range(2, 5)],
        dtype=np.float64,
    )
    return lattice * scale


def write_chgcar_diff(path: Path, header_lines, grid, delta):
    """Write a charge-density-difference file in VASP CHGCAR format."""
    nx, ny, nz = grid
    out_header = list(header_lines)
    out_header[0] = "charge density difference (AB - A - B)"

    lines = list(out_header)
    flat = delta.ravel()
    for start in range(0, flat.size, 5):
        chunk = flat[start:start + 5]
        lines.append("".join(f"{v: .11E}".rjust(19) for v in chunk))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    script_dir = Path(__file__).resolve().parent
    default_data_dir = script_dir / "benchmark" / "datasets" / "materials_genomics"
    default_out_dir = script_dir / "pred_results"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=default_data_dir,
        help="Directory containing F_CHGCAR, LiMoS2_CHGCAR and LiMoS2_F_CHGCAR.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=default_out_dir,
        help="Directory for the output charge density file and plot.",
    )
    parser.add_argument(
        "--diff-file",
        type=Path,
        default=None,
        help="Output CHGCAR-format difference file "
             "(default: <out-dir>/CHGCAR_diff).",
    )
    args = parser.parse_args()

    data_dir = args.data_dir.resolve()
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Constituent A = F, constituent B = LiMoS2, combined AB = LiMoS2 + F.
    f_header, f_grid, f_density = read_chgcar(data_dir / "F_CHGCAR")
    b_header, b_grid, b_density = read_chgcar(data_dir / "LiMoS2_CHGCAR")
    ab_header, ab_grid, ab_density = read_chgcar(data_dir / "LiMoS2_F_CHGCAR")

    if not (f_grid == b_grid == ab_grid):
        raise ValueError(
            f"CHGCAR grids do not match: F={f_grid}, LiMoS2={b_grid}, "
            f"LiMoS2_F={ab_grid}"
        )

    delta = ab_density - f_density - b_density

    # Write charge density difference in CHGCAR format.
    diff_path = args.diff_file
    if diff_path is None:
        diff_path = out_dir / "CHGCAR_diff"
    else:
        diff_path = diff_path.resolve()
    write_chgcar_diff(diff_path, ab_header, ab_grid, delta)

    # Cell geometry from the combined system.
    lattice = lattice_from_header(ab_header)
    volume = abs(float(np.linalg.det(lattice)))
    a_vec, b_vec, c_vec = lattice
    area_ab = float(np.linalg.norm(np.cross(a_vec, b_vec)))
    c_length = volume / area_ab if area_ab > 0 else float(np.linalg.norm(c_vec))

    nx, ny, nz = ab_grid
    # z is the slow index: each z plane contains nx * ny grid points.
    delta_grid = delta.reshape((nz, ny * nx))
    # Mean over the xy plane, convert rho*V -> rho (e / Angstrom^3).
    planar_avg = delta_grid.mean(axis=1) / volume
    z = np.arange(nz) * (c_length / nz)

    # Plot planar-averaged charge density difference along z.
    fig, ax = plt.subplots(figsize=(8.0, 5.0))
    ax.plot(z, planar_avg, color="#1f4e9c", linewidth=1.8,
            label=r"$\Delta\rho(z)$ planar average")
    ax.axhline(0.0, color="0.35", linewidth=0.9, linestyle="--")
    ax.fill_between(z, planar_avg, 0.0, where=planar_avg >= 0,
                    color="#d62728", alpha=0.25, interpolate=True)
    ax.fill_between(z, planar_avg, 0.0, where=planar_avg < 0,
                    color="#2ca02c", alpha=0.25, interpolate=True)
    ax.set_xlabel("z (Å)")
    ax.set_ylabel(r"Planar-averaged $\Delta\rho$ (e/Å$^3$)")
    ax.set_title(r"Charge density difference: $\rho$(LiMoS$_2$+F) "
                 r"$-$ $\rho$(LiMoS$_2$) $-$ $\rho$(F)")
    ax.set_xlim(0.0, c_length)
    ax.grid(True, alpha=0.25)
    ax.legend(loc="best", frameon=True)
    fig.tight_layout()

    plot_path = out_dir / "charge_density_difference.png"
    fig.savefig(plot_path, dpi=300)
    plt.close(fig)

    print(f"Grid: {nx} x {ny} x {nz} (z is slow index)")
    print(f"Cell volume: {volume:.6f} Å^3")
    print(f"Integrated density difference: {delta.mean():.6e} e")
    print(f"Wrote CHGCAR difference: {diff_path}")
    print(f"Wrote plot: {plot_path}")


if __name__ == "__main__":
    main()
