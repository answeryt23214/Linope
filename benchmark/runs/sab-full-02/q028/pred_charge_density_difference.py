#!/usr/bin/env python3
"""
Charge density difference analysis for a two-constituent system.

    Delta rho(r) = rho_AB(r) - rho_A(r) - rho_B(r)

For the dataset  benchmark/datasets/materials_genomics/ :
    AB = LiMoS2_F_CHGCAR   (LiMoS2 slab + adsorbed/interface F layer)
    A  = LiMoS2_CHGCAR     (bare LiMoS2 slab)
    B  = F_CHGCAR          (F layer alone)
all three being VASP CHGCAR files computed on the SAME cell (a = 9.4867 A,
hexagonal, c = 35 A) and on the SAME FFT grid (54 x 36 x 192).

What the program does
---------------------
1. Parses the three CHGCAR files (lattice, species, positions, FFT grid and
   the total-charge density block; the "augmentation occupancies" section is
   skipped).
2. Verifies that the three grids / cells are identical and that the AB
   structure is the union of A and B (rigid superposition).
3. Builds Delta rho on the grid and writes it back as a CHGCAR-format file.
4. Computes the planar average along z,
        Delta rho_bar(z) = 1/(Nx*Ny) * sum_{x,y} Delta rho(x,y,z)
   and plots it versus z -> pred_results/charge_density_difference.png

Units / conventions (important)
-------------------------------
VASP stores the charge-density array as  n(r) * Omega  (Omega = cell volume),
so that the plain average of the stored numbers equals the number of
electrons in the cell:      N_elec = mean(stored) = sum(stored)/N_grid.
This is confirmed by the data: mean(F_CHGCAR) = 42.000 = 6 x 7,
mean(LiMoS2_CHGCAR) = 217.0, mean(LiMoS2_F_CHGCAR) = 259.0 = 217 + 42.
Hence the physical density in e/Ang^3 is
        rho(r) = stored(r) / Omega ,
        integral rho dV = mean(stored)  [electrons].
The difference is built in the stored (n*Omega) representation, which is the
representation written back to the CHGCAR-format difference file, and is
divided by Omega for the physical e/Ang^3 densities used in the plot.
Sanity check: integral Delta rho dV must be ~0 (charge is conserved when the
three calculations use identical grids and pseudopotentials).

Grid ordering in CHGCAR: Fortran-written, x fastest,
    stored.reshape((Nz, Ny, Nx))[iz, iy, ix] = n(x_ix, y_iy, z_iz)*Omega ,
i.e. the outer loop is over z, which is exactly what a planar average along z
requires.

Usage
-----
    python pred_charge_density_difference.py
    python pred_charge_density_difference.py --dataset benchmark/datasets/materials_genomics \
        --outdir pred_results
"""

from __future__ import annotations

import argparse
import os
import re
import sys

import numpy as np

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# ----------------------------------------------------------------------------
# CHGCAR parsing
# ----------------------------------------------------------------------------
# matches 1.234, 1.234E+01, 1.234e-01, 1.234D+01 ... (also handles values that
# are glued together because VASP writes them with a fixed field width)
FLOAT_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[EeDd][-+]?\d+)?")


def _f(tok: str) -> float:
    """Fortran/C float."""
    return float(tok.replace("D", "E").replace("d", "e"))


def read_chgcar(path: str) -> dict:
    """Parse a VASP CHGCAR file.

    Returns a dict with: comment, lattice (3x3, Angstrom), volume, species,
    counts, frac_coords, cart_coords, dims (nx, ny, nz), data (stored
    n(r)*Omega values, shape (nx*ny*nz,)), nelect (mean of stored).
    """
    with open(path, "r", errors="replace") as fh:
        lines = fh.read().splitlines()

    comment = lines[0].strip()
    scale = _f(lines[1].split()[0])
    lattice = np.array([[_f(x) for x in lines[i].split()[:3]] for i in (2, 3, 4)],
                       dtype=float)
    if scale < 0:                       # negative scale = target cell volume
        lattice *= (abs(scale) / abs(np.linalg.det(lattice))) ** (1.0 / 3.0)
    else:
        lattice *= scale

    species = lines[5].split()
    counts = [int(x) for x in lines[6].split()]
    natoms = sum(counts)
    if len(species) != len(counts):
        raise ValueError(f"{path}: inconsistent species/counts lines")

    iline = 7
    if lines[iline].strip()[:1] in ("S", "s"):        # "Selective dynamics"
        iline += 1
    coord_mode = lines[iline].strip()
    if coord_mode[:1] not in ("D", "d", "C", "c", "K", "k"):
        raise ValueError(f"{path}: cannot find coordinate mode, got {coord_mode!r}")
    cartesian = coord_mode[:1] in ("C", "c", "K", "k")
    iline += 1

    coords = np.array([[_f(x) for x in lines[iline + k].split()[:3]]
                       for k in range(natoms)], dtype=float)
    iline += natoms
    if cartesian:
        cart_coords = coords
        frac_coords = coords @ np.linalg.inv(lattice)
    else:
        frac_coords = coords
        cart_coords = coords @ lattice

    # skip blank lines -> FFT grid dimensions
    while iline < len(lines) and lines[iline].strip() == "":
        iline += 1
    dims = [int(x) for x in lines[iline].split()[:3]]
    iline += 1
    nx, ny, nz = dims
    ngrid = nx * ny * nz

    # collect the charge density block (total charge); stop as soon as ngrid
    # values are available (the following "augmentation occupancies" section,
    # and any spin/magnetization block, are deliberately ignored)
    values = []
    while iline < len(lines) and len(values) < ngrid:
        chunk = lines[iline].strip()
        if chunk:
            if chunk[:1].isalpha():          # numeric block ended early
                break
            values.extend(_f(m) for m in FLOAT_RE.findall(chunk))
        iline += 1
    if len(values) < ngrid:
        raise ValueError(f"{path}: found only {len(values)} of {ngrid} "
                         f"charge-density values (grid {nx}x{ny}x{nz})")

    data = np.asarray(values[:ngrid], dtype=float)
    return {
        "path": path,
        "comment": comment,
        "lattice": lattice,
        "volume": abs(float(np.linalg.det(lattice))),
        "species": species,
        "counts": counts,
        "frac_coords": frac_coords,
        "cart_coords": cart_coords,
        "dims": (nx, ny, nz),
        "data": data,
        "nelect": float(data.mean()),
    }


# ----------------------------------------------------------------------------
# CHGCAR writing (for the difference file)
# ----------------------------------------------------------------------------
def write_chgcar(path: str, ref: dict, data: np.ndarray, comment: str) -> None:
    """Write a CHGCAR-format file using the geometry of `ref`."""
    nx, ny, nz = ref["dims"]
    if data.size != nx * ny * nz:
        raise ValueError("data size does not match grid")
    # scale factor 1.0 -> lattice vectors printed in Angstrom directly
    with open(path, "w") as fh:
        fh.write(f"{comment}\n")
        fh.write("   1.00000000000000     \n")
        for vec in ref["lattice"]:
            fh.write("  {:14.8f} {:14.8f} {:14.8f}\n".format(*vec))
        fh.write("   " + "   ".join(ref["species"]) + " \n")
        fh.write("   " + "   ".join(f"{c:3d}" for c in ref["counts"]) + " \n")
        fh.write("Direct\n")
        for xyz in ref["frac_coords"]:
            fh.write("  {:11.6f} {:11.6f} {:11.6f}\n".format(*xyz))
        fh.write(" \n")
        fh.write(f"{nx:5d}{ny:5d}{nz:5d}\n")
        flat = data.reshape(-1)
        for i in range(0, flat.size, 5):
            fh.write("".join(" {:17.11E}".format(v) for v in flat[i:i + 5]) + "\n")


# ----------------------------------------------------------------------------
# geometry helpers
# ----------------------------------------------------------------------------
def axis_heights(lattice: np.ndarray, frac_coords: np.ndarray, nz: int) -> np.ndarray:
    """Cartesian z (Angstrom) of each FFT plane along the 3rd lattice vector."""
    frac_z = np.arange(nz) / float(nz)
    return frac_z * np.linalg.norm(lattice[2])


def planar_average_z(data: np.ndarray, dims) -> np.ndarray:
    """In-plane average of the (x fastest) CHGCAR grid along z."""
    nx, ny, nz = dims
    return data.reshape((nz, ny, nx)).mean(axis=(1, 2))


def match_positions(sub: dict, sup: dict, tol: float = 1e-3) -> int:
    """Count atoms of `sub` that have a partner in `sup` (fractional, PBC)."""
    d = sub["frac_coords"][:, None, :] - sup["frac_coords"][None, :, :]
    d -= np.round(d)
    dist = np.linalg.norm(d @ sup["lattice"], axis=2)
    return int((dist.min(axis=1) < tol).sum())


def species_atom_z(ref: dict) -> list:
    """List of (element, z_cart) for every atom, used for plot markers."""
    out = []
    i = 0
    for sp, n in zip(ref["species"], ref["counts"]):
        for _ in range(n):
            out.append((sp, float(ref["cart_coords"][i, 2])))
            i += 1
    return out


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def main(argv=None) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=os.path.join(
        here, "benchmark", "datasets", "materials_genomics"),
        help="directory containing the three CHGCAR files")
    ap.add_argument("--file-ab", default="LiMoS2_F_CHGCAR", help="combined system")
    ap.add_argument("--file-a", default="LiMoS2_CHGCAR", help="constituent A")
    ap.add_argument("--file-b", default="F_CHGCAR", help="constituent B")
    ap.add_argument("--outdir", default=os.path.join(here, "pred_results"))
    ap.add_argument("--diff-file", default="charge_density_difference_CHGCAR")
    ap.add_argument("--plot-file", default="charge_density_difference.png")
    ap.add_argument("--profile-file", default="charge_density_difference_z.dat")
    args = ap.parse_args(argv)

    os.makedirs(args.outdir, exist_ok=True)

    # ---------------- read the three densities ----------------------------
    ab = read_chgcar(os.path.join(args.dataset, args.file_ab))
    a = read_chgcar(os.path.join(args.dataset, args.file_a))
    b = read_chgcar(os.path.join(args.dataset, args.file_b))
    for tag, d in (("AB", ab), ("A", a), ("B", b)):
        print(f"[read] {tag:2s} = {os.path.basename(d['path']):22s} "
              f"grid {d['dims'][0]}x{d['dims'][1]}x{d['dims'][2]}  "
              f"N_elec = {d['nelect']:.6f}  V = {d['volume']:.3f} A^3  "
              f"species = {dict(zip(d['species'], d['counts']))}")

    # ---------------- consistency checks ---------------------------------
    if not (ab["dims"] == a["dims"] == b["dims"]):
        raise SystemExit("ERROR: the three CHGCAR files use different FFT grids")
    for tag, d in (("A", a), ("B", b)):
        if not np.allclose(d["lattice"], ab["lattice"], atol=1e-6):
            raise SystemExit(f"ERROR: lattice of {tag} differs from AB")
    nA, nB = len(a["frac_coords"]), len(b["frac_coords"])
    mA, mB = match_positions(a, ab), match_positions(b, ab)
    print(f"[check] cell and grid identical for AB, A, B  -> rigid superposition valid")
    print(f"[check] atoms of A found in AB: {mA}/{nA};  atoms of B found in AB: "
          f"{mB}/{nB}")
    if mA != nA or mB != nB:
        print("[warn ] AB is not an exact rigid superposition of A and B; the "
              "difference density may contain relaxation artefacts.")

    # ---------------- charge density difference --------------------------
    # stored representation: n(r) * Omega;  difference is linear in this form
    diff_stored = ab["data"] - a["data"] - b["data"]
    omega = ab["volume"]
    diff_rho = diff_stored / omega            # e / Angstrom^3

    # net charge (electrons) of the difference: should vanish
    net_charge = float(diff_stored.mean())    # = integral Delta rho dV
    print(f"[diff ] integral Delta rho dV = {net_charge:+.6f} e  (expected ~ 0)")
    print(f"[diff ] Delta rho range: {diff_rho.min():+.4f} ... {diff_rho.max():+.4f} e/A^3")

    # ---------------- write the difference file --------------------------
    diff_path = os.path.join(args.outdir, args.diff_file)
    comment = ("charge density difference  rho(LiMoS2_F) - rho(LiMoS2) - rho(F); "
               "values in CHGCAR convention rho*V (divide by V "
               f"= {omega:.4f} A^3 for e/A^3)")
    write_chgcar(diff_path, ab, diff_stored, comment)
    print(f"[out  ] difference file written: {diff_path}")

    # ---------------- planar average along z -----------------------------
    z = axis_heights(ab["lattice"], ab["frac_coords"], ab["dims"][2])  # Angstrom
    prof_diff = planar_average_z(diff_rho, ab["dims"])                 # e/A^3
    prof_ab = planar_average_z(ab["data"] / omega, ab["dims"])
    prof_a = planar_average_z(a["data"] / omega, ab["dims"])
    prof_b = planar_average_z(b["data"] / omega, ab["dims"])
    dz = z[1] - z[0]

    # diagnostics: the in-plane integral of Delta rho times the cell area must
    # reproduce the (vanishing) net charge of the difference density
    trapezoid = getattr(np, "trapezoid", None) or np.trapz
    area = omega / float(np.linalg.norm(ab["lattice"][2]))   # cell area (A^2)
    integral_z = float(trapezoid(prof_diff, z))              # e/A^2
    print(f"[z    ] grid spacing dz = {dz:.4f} A, {len(z)} planes, "
          f"z in [0, {z[-1]:.3f}] A")
    print(f"[z    ] planar-averaged Delta rho: min {prof_diff.min():+.5f}, "
          f"max {prof_diff.max():+.5f} e/A^3")
    print(f"[z    ] int Delta rho_bar(z) dz = {integral_z:+.6e} e/A^2  "
          f"-> x cell area {area:.2f} A^2 = {integral_z * area:+.6e} e "
          f"(net charge, ~ 0)")

    prof_path = os.path.join(args.outdir, args.profile_file)
    with open(prof_path, "w") as fh:
        fh.write("# Planar-averaged charge density difference along z\n")
        fh.write("# Delta rho = rho(%s) - rho(%s) - rho(%s)\n"
                 % (args.file_ab, args.file_a, args.file_b))
        fh.write("# z(Ang)   drho_bar(e/Ang^3)   rho_AB_bar   rho_A_bar   rho_B_bar\n")
        for vals in zip(z, prof_diff, prof_ab, prof_a, prof_b):
            fh.write("{:10.5f} {:16.8e} {:14.6e} {:14.6e} {:14.6e}\n".format(*vals))
    print(f"[out  ] z profile written: {prof_path}")

    # ---------------- plot ------------------------------------------------
    plot_path = os.path.join(args.outdir, args.plot_file)
    fig, ax = plt.subplots(figsize=(8.0, 5.0), dpi=200)
    ax.axhline(0.0, color="0.35", lw=0.8, ls="--", zorder=1)
    ax.plot(z, prof_diff, color="#1f4fd8", lw=2.0, zorder=3,
            label=r"$\Delta\bar{\rho}(z)$")
    ax.fill_between(z, 0.0, prof_diff, where=prof_diff >= 0,
                    color="#e05252", alpha=0.30, zorder=2, lw=0)
    ax.fill_between(z, 0.0, prof_diff, where=prof_diff < 0,
                    color="#3b8ee0", alpha=0.30, zorder=2, lw=0)

    # atom plane markers
    colors = {"Mo": "#8a2be2", "S": "#d4a017", "Li": "#2e8b57", "F": "#c0392b"}
    seen = set()
    ylo, yhi = ax.get_ylim()
    for el, zc in species_atom_z(ab):
        c = colors.get(el, "0.5")
        lab = f"{el} planes" if el not in seen else None
        ax.axvline(zc, color=c, lw=0.7, ls=":", alpha=0.55, zorder=0, label=lab)
        seen.add(el)
    span = max(abs(ylo), abs(yhi)) if yhi > ylo else 1.0
    ax.set_ylim(-1.15 * span, 1.15 * span)

    ax.set_xlim(0, z[-1])
    ax.set_xlabel("z (Angstrom)")
    ax.set_ylabel(r"planar-averaged $\Delta\rho$ (e/Ang$^3$)")
    ax.set_title("Charge density difference  "
                 r"$\Delta\rho = \rho_{\mathrm{LiMoS_2+F}}-\rho_{\mathrm{LiMoS_2}}-\rho_{\mathrm{F}}$",
                 fontsize=11)
    ax.grid(alpha=0.25, lw=0.5)
    ax.text(0.985, 0.965,
            "grid %dx%dx%d\n" % ab["dims"] +
            r"$\int \Delta\rho\,dV$ = %+.2e e" % net_charge,
            transform=ax.transAxes, ha="right", va="top", fontsize=8.5,
            bbox=dict(fc="white", ec="0.7", alpha=0.85))
    ax.legend(loc="upper right", bbox_to_anchor=(0.995, 0.80), fontsize=8.5,
              framealpha=0.9)
    fig.tight_layout()
    fig.savefig(plot_path)
    plt.close(fig)
    print(f"[out  ] plot written: {plot_path}")
    print("[done ]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
