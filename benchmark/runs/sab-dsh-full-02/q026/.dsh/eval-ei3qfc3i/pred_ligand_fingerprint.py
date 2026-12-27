"""Generate ligand-protein interaction fingerprints for the first 10 XTC frames.

This program is self-contained: it reads the PDB topology and the GROMACS XTC
trajectory directly, evaluates the ProLIF-style default interaction types, and
writes the long-format fingerprint table to:

    pred_results/ligand_fingerprint_pred.csv

The output CSV contains the columns ``names`` and ``Y`` where ``names`` combines
the ligand residue id, protein residue id, interaction type, and frame index.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Minimal XTC trajectory reader (port of the xdrfile XTC decompression format)
# ---------------------------------------------------------------------------
_MAGICINTS = [
    0, 0, 0, 0, 0, 0, 0, 0, 0, 8, 10, 12, 16, 20, 25, 32, 40, 50, 64, 80,
    101, 128, 161, 203, 256, 322, 406, 512, 645, 812, 1024, 1290, 1625, 2048,
    2580, 3250, 4096, 5060, 6501, 8192, 10321, 13003, 16384, 20642, 26007,
    32768, 41285, 52015, 65536, 82570, 104031, 131072, 165140, 208063,
    262144, 330280, 416127, 524287, 660561, 832255, 1048576, 1321122,
    1664510, 2097152, 2642245, 3329021, 4194304, 5284491, 6658042, 8388607,
    10568983, 13316085, 16777216,
]
_FIRSTIDX = 9
_LASTIDX = len(_MAGICINTS)


def _sizeofint(size: int) -> int:
    num = 1
    bits = 0
    while size >= num and bits < 32:
        bits += 1
        num <<= 1
    return bits


def _sizeofints(num_of_ints: int, sizes: list[int]) -> int:
    bytes_ = [0] * 32
    bytes_[0] = 1
    num_of_bytes = 1
    for i in range(num_of_ints):
        tmp = 0
        for bytecnt in range(num_of_bytes):
            tmp = bytes_[bytecnt] * sizes[i] + tmp
            bytes_[bytecnt] = tmp & 0xFF
            tmp >>= 8
        bytecnt = num_of_bytes
        while tmp != 0:
            bytes_[bytecnt] = tmp & 0xFF
            tmp >>= 8
            bytecnt += 1
        num_of_bytes = bytecnt
    num = 1
    num_of_bytes -= 1
    bits = 0
    while bytes_[num_of_bytes] >= num:
        bits += 1
        num *= 2
    return bits + num_of_bytes * 8


class _BitReader:
    __slots__ = ("data", "pos", "cur", "bits_left")

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.cur = 0
        self.bits_left = 0

    def read(self, n: int) -> int:
        value = 0
        while n > 0:
            if self.bits_left == 0:
                if self.pos >= len(self.data):
                    raise EOFError("Unexpected end of XTC compressed block")
                self.cur = self.data[self.pos]
                self.pos += 1
                self.bits_left = 8
            take = n if n <= self.bits_left else self.bits_left
            value = (value << take) | (
                (self.cur >> (self.bits_left - take)) & ((1 << take) - 1)
            )
            self.bits_left -= take
            n -= take
        return value


def _decodeints(
    reader: _BitReader, num_of_ints: int, num_of_bits: int, sizes: list[int]
) -> list[int]:
    bytes_ = [0] * 32
    num_of_bytes = 0
    while num_of_bits > 8:
        bytes_[num_of_bytes] = reader.read(8)
        num_of_bytes += 1
        num_of_bits -= 8
    if num_of_bits > 0:
        bytes_[num_of_bytes] = reader.read(num_of_bits)
        num_of_bytes += 1
    nums = [0] * num_of_ints
    for i in range(num_of_ints - 1, 0, -1):
        num = 0
        for j in range(num_of_bytes - 1, -1, -1):
            num = (num << 8) | bytes_[j]
            p = num // sizes[i]
            bytes_[j] = p
            num -= p * sizes[i]
        nums[i] = num
    nums[0] = (
        bytes_[0]
        | (bytes_[1] << 8)
        | (bytes_[2] << 16)
        | (bytes_[3] << 24)
    )
    return nums


def read_xtc_frames(path: str | Path, nmax: int | None = None):
    """Read frames from an XTC file, returning coordinates in nm."""
    frames = []
    with open(path, "rb") as handle:
        while nmax is None or len(frames) < nmax:
            raw_magic = handle.read(4)
            if len(raw_magic) < 4:
                break
            magic = struct.unpack(">i", raw_magic)[0]
            if magic != 1995:
                raise ValueError(f"Not an XTC file (magic={magic})")
            header = handle.read(48)
            natoms, step = struct.unpack(">ii", header[:8])
            time_value = struct.unpack(">f", header[8:12])[0]
            box = struct.unpack(">9f", header[12:48])
            lsize = struct.unpack(">i", handle.read(4))[0]
            if lsize != natoms:
                raise ValueError("Inconsistent atom count in XTC frame")
            if lsize <= 9:
                coords = (
                    np.frombuffer(handle.read(4 * 3 * lsize), dtype=">f4")
                    .reshape(lsize, 3)
                    .astype(float)
                )
                frames.append((step, time_value, box, coords))
                continue

            precision = struct.unpack(">f", handle.read(4))[0]
            minint = list(struct.unpack(">3i", handle.read(12)))
            maxint = list(struct.unpack(">3i", handle.read(12)))
            sizeint = [maxint[i] - minint[i] + 1 for i in range(3)]
            bitsizeint = [0, 0, 0]
            if (sizeint[0] | sizeint[1] | sizeint[2]) > 0xFFFFFF:
                bitsizeint = [_sizeofint(sizeint[i]) for i in range(3)]
                bitsize = 0
            else:
                bitsize = _sizeofints(3, sizeint)

            smallidx = struct.unpack(">i", handle.read(4))[0]
            nbytes = struct.unpack(">i", handle.read(4))[0]
            payload = handle.read(nbytes)
            pad = (-nbytes) % 4
            if pad:
                handle.read(pad)

            reader = _BitReader(payload)
            maxidx = min(_LASTIDX, smallidx + 8)
            tmp = max(_FIRSTIDX, smallidx - 1)
            smaller = _MAGICINTS[tmp] // 2
            smallnum = _MAGICINTS[smallidx] // 2
            sizesmall = [_MAGICINTS[smallidx]] * 3

            inv_precision = 1.0 / precision
            coords = np.empty((lsize, 3), dtype=float)
            out_idx = 0
            i = 0
            run = 0
            while i < lsize:
                if bitsize == 0:
                    tc = [
                        reader.read(bitsizeint[0]),
                        reader.read(bitsizeint[1]),
                        reader.read(bitsizeint[2]),
                    ]
                else:
                    tc = _decodeints(reader, 3, bitsize, sizeint)
                i += 1
                tc = [
                    tc[0] + minint[0],
                    tc[1] + minint[1],
                    tc[2] + minint[2],
                ]
                prev = tc[:]
                flag = reader.read(1)
                is_smaller = 0
                if flag == 1:
                    run = reader.read(5)
                    is_smaller = run % 3
                    run -= is_smaller
                    is_smaller -= 1
                if run > 0:
                    for k in range(0, run, 3):
                        raw = _decodeints(reader, 3, smallidx, sizesmall)
                        i += 1
                        new = [
                            raw[j] + prev[j] - smallnum for j in range(3)
                        ]
                        if k == 0:
                            thiscoord = prev[:]
                            prev = new[:]
                            coords[out_idx] = (
                                np.asarray(prev, dtype=float) * inv_precision
                            )
                            out_idx += 1
                            coords[out_idx] = (
                                np.asarray(thiscoord, dtype=float) * inv_precision
                            )
                            out_idx += 1
                        else:
                            prev = new[:]
                            coords[out_idx] = (
                                np.asarray(prev, dtype=float) * inv_precision
                            )
                            out_idx += 1
                else:
                    coords[out_idx] = (
                        np.asarray(prev, dtype=float) * inv_precision
                    )
                    out_idx += 1

                smallidx += is_smaller
                if is_smaller < 0:
                    smallnum = smaller
                    if smallidx > _FIRSTIDX:
                        smaller = _MAGICINTS[smallidx - 1] // 2
                    else:
                        smaller = 0
                elif is_smaller > 0:
                    smaller = smallnum
                    smallnum = _MAGICINTS[smallidx] // 2
                sizesmall = [_MAGICINTS[smallidx]] * 3
                if sizesmall[0] == 0:
                    raise ValueError("Invalid XTC compression state")

            frames.append((step, time_value, box, coords))
    return frames


# ---------------------------------------------------------------------------
# PDB topology parsing
# ---------------------------------------------------------------------------
def parse_pdb(path: str | Path):
    atoms = []
    serial_to_idx: dict[int, int] = {}
    conect_lines = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith(("ATOM  ", "HETATM")):
                serial = int(line[6:11])
                name = line[12:16].strip()
                resname = line[17:20].strip()
                chain = line[21].strip()
                resid = int(line[22:26])
                x = float(line[30:38])
                y = float(line[38:46])
                z = float(line[46:54])
                elem = line[76:78].strip().upper() if len(line) >= 78 else ""
                if not elem:
                    elem = "".join(c for c in name if c.isalpha())[0].upper()
                idx = len(atoms)
                serial_to_idx[serial] = idx
                atoms.append(
                    {
                        "idx": idx,
                        "serial": serial,
                        "name": name,
                        "resname": resname,
                        "chain": chain,
                        "resid": resid,
                        "elem": elem,
                        "xyz": np.array([x, y, z], dtype=float),
                    }
                )
            elif line.startswith("CONECT"):
                vals = []
                for pos in range(6, len(line), 5):
                    s = line[pos : pos + 5].strip()
                    if s:
                        try:
                            vals.append(int(s))
                        except ValueError:
                            pass
                if len(vals) >= 2:
                    for other in vals[1:]:
                        conect_lines.append((vals[0], other))

    n_atoms = len(atoms)
    adj = [set() for _ in range(n_atoms)]
    for a, b in conect_lines:
        if a in serial_to_idx and b in serial_to_idx:
            ia = serial_to_idx[a]
            ib = serial_to_idx[b]
            if ia != ib:
                adj[ia].add(ib)
                adj[ib].add(ia)

    residues = {}
    for atom in atoms:
        key = (atom["chain"], atom["resid"])
        if key not in residues:
            residues[key] = {
                "key": key,
                "chain": atom["chain"],
                "resid": atom["resid"],
                "resname": atom["resname"],
                "atoms": [],
            }
        residues[key]["atoms"].append(atom["idx"])
    return atoms, adj, residues


# ---------------------------------------------------------------------------
# Interaction feature definitions (ProLIF 2.0.x default interaction set)
# ---------------------------------------------------------------------------
_VDW = {
    "H": 1.1,
    "C": 1.7,
    "N": 1.55,
    "O": 1.52,
    "S": 1.8,
    "F": 1.47,
    "CL": 1.75,
    "BR": 1.85,
    "I": 1.98,
    "P": 1.8,
}

# Aromatic atoms of the LIG ligand in this topology (derived from CONECT/rings).
_LIG_AROMATIC_CARBON_NAMES = {
    "C1", "C10", "C11", "C12", "C13", "C14", "C2",
    "C28", "C29", "C30", "C31", "C32", "C33", "C9",
}
_LIG_RING_NAMES = [
    ("C10", "C11", "C12", "C13", "C14", "C9"),
    ("C28", "C29", "C30", "C31", "C32", "C33"),
]


def build_features(atoms, adj, residues):
    lig_rk = next(
        (rk for rk, rd in residues.items() if rd["resname"] == "LIG"), None
    )
    if lig_rk is None:
        raise ValueError("Could not find a ligand residue named 'LIG'")
    lig_rd = residues[lig_rk]
    lig_indices = set(lig_rd["atoms"])
    lig_atom_by_name = {atoms[i]["name"]: i for i in lig_rd["atoms"]}
    lig_feat = {
        "donors": [],
        "acceptors": [],
        "cations": [],
        "anions": [],
        "hydrophobic": [],
        "rings": [],
    }

    for ai in lig_rd["atoms"]:
        atom = atoms[ai]
        elem = atom["elem"]
        nbr = [j for j in adj[ai] if j in lig_indices]
        hcount = sum(1 for j in nbr if atoms[j]["elem"] == "H")
        deg = len(nbr)
        if elem in ("N", "O", "S"):
            for j in nbr:
                if atoms[j]["elem"] == "H":
                    lig_feat["donors"].append((ai, j))
        if elem == "O":
            lig_feat["acceptors"].append(ai)
        if elem == "N" and deg == 4:
            lig_feat["cations"].append(ai)
        if elem == "C" and atom["name"] in _LIG_AROMATIC_CARBON_NAMES:
            lig_feat["hydrophobic"].append(ai)
        elif elem == "C":
            bonded_nof = any(
                atoms[j]["elem"] in ("N", "O", "F") for j in nbr
            )
            if (
                deg in (3, 4)
                and not bonded_nof
                and not (deg == 4 and hcount == 0)
            ):
                lig_feat["hydrophobic"].append(ai)
        elif elem == "S" and hcount == 0 and deg == 2:
            lig_feat["hydrophobic"].append(ai)

    for ring_names in _LIG_RING_NAMES:
        lig_feat["rings"].append(
            [lig_atom_by_name[name] for name in ring_names]
        )

    prot_feat = {}
    for rk, rd in residues.items():
        if rk == lig_rk:
            continue
        rset = set(rd["atoms"])
        resname = rd["resname"]
        f = {
            "donors": [],
            "acceptors": [],
            "anions": [],
            "cations": [],
            "hydrophobic": [],
            "rings": [],
        }
        name_to_idx = {atoms[i]["name"]: i for i in rd["atoms"]}

        for ai in rd["atoms"]:
            atom = atoms[ai]
            elem = atom["elem"]
            name = atom["name"]
            nbr = [j for j in adj[ai] if j in rset]
            hcount = sum(1 for j in nbr if atoms[j]["elem"] == "H")
            deg = len(nbr)

            if elem in ("N", "O", "S"):
                for j in nbr:
                    if atoms[j]["elem"] == "H":
                        f["donors"].append((ai, j))

            if elem == "O":
                f["acceptors"].append(ai)
            elif elem == "N":
                if (
                    resname in ("HIS", "HSD", "HSE", "HSP")
                    and name in ("ND1", "NE2")
                ):
                    if hcount == 0:
                        f["acceptors"].append(ai)
                elif name == "N":
                    amide = False
                    for j in nbr:
                        if atoms[j]["elem"] == "C":
                            for k in adj[j]:
                                if (
                                    k in rset
                                    and atoms[k]["elem"] == "O"
                                    and not any(
                                        atoms[z]["elem"] == "H"
                                        for z in adj[k]
                                        if z in rset
                                    )
                                ):
                                    amide = True
                                    break
                        if amide:
                            break
                    if not amide:
                        f["acceptors"].append(ai)

            if resname in ("ASP", "GLU"):
                carboxyl_names = (
                    {"OD1", "OD2"}
                    if resname == "ASP"
                    else {"OE1", "OE2"}
                )
                carb_atoms = [
                    ai2
                    for ai2 in rd["atoms"]
                    if atoms[ai2]["name"] in carboxyl_names
                ]
                if carb_atoms:
                    protonated = any(
                        any(
                            atoms[j]["elem"] == "H"
                            for j in adj[ai2]
                            if j in rset
                        )
                        for ai2 in carb_atoms
                    )
                    if not protonated:
                        f["anions"] = carb_atoms

            if resname == "LYS" and name == "NZ":
                f["cations"].append(ai)
            elif resname == "ARG" and name in ("NE", "NH1", "NH2"):
                f["cations"].append(ai)

            aromatic_c = False
            if resname in ("PHE", "TYR"):
                aromatic_c = name in (
                    "CG", "CD1", "CE1", "CZ", "CE2", "CD2"
                )
            elif resname == "TRP":
                aromatic_c = name in (
                    "CG", "CD1", "CE2", "CD2", "CE3", "CZ3", "CZ2", "CH2"
                )
            elif resname in ("HIS", "HSD", "HSE", "HSP"):
                aromatic_c = name in ("CG", "CE1", "CD2")

            if elem == "C" and aromatic_c:
                f["hydrophobic"].append(ai)
            elif elem == "C":
                bonded_nof = any(
                    atoms[j]["elem"] in ("N", "O", "F") for j in nbr
                )
                if (
                    deg in (3, 4)
                    and not bonded_nof
                    and not (deg == 4 and hcount == 0)
                ):
                    f["hydrophobic"].append(ai)
            elif elem == "S" and hcount == 0 and deg == 2:
                f["hydrophobic"].append(ai)

        if resname in ("PHE", "TYR"):
            ring_names = ("CG", "CD1", "CE1", "CZ", "CE2", "CD2")
            f["rings"].append([name_to_idx[n] for n in ring_names])
        elif resname == "TRP":
            ring_names = ("CG", "CD1", "NE1", "CE2", "CD2")
            f["rings"].append([name_to_idx[n] for n in ring_names])
        elif resname in ("HIS", "HSD", "HSE", "HSP"):
            ring_names = ("ND1", "CG", "CD2", "NE2", "CE1")
            f["rings"].append([name_to_idx[n] for n in ring_names])

        prot_feat[rk] = f

    return lig_rk, lig_feat, prot_feat


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------
def _angle_between(v1: np.ndarray, v2: np.ndarray) -> float:
    n1 = float(np.linalg.norm(v1))
    n2 = float(np.linalg.norm(v2))
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    c = float(np.dot(v1, v2) / (n1 * n2))
    c = max(-1.0, min(1.0, c))
    return math.acos(c)


def _angle_between_limits(
    angle: float, min_angle: float, max_angle: float, ring: bool = False
) -> bool:
    if ring:
        if angle >= math.pi:
            angle %= math.pi / 2
        elif angle > math.pi / 2:
            angle = math.pi / 2 - (angle % (math.pi / 2))
    return min_angle <= angle <= max_angle


def _ring_normal(coords: np.ndarray):
    centroid = np.mean(coords, axis=0)
    ca = coords[0] - centroid
    cb = coords[1] - centroid
    return centroid, np.cross(ca, cb)


def _intersect_point(
    plane_normal: np.ndarray,
    plane_centroid: np.ndarray,
    tilted_normal: np.ndarray,
    tilted_centroid: np.ndarray,
):
    intersect_direction = np.cross(plane_normal, tilted_normal)
    A = np.array(
        [plane_normal, tilted_normal, intersect_direction], dtype=float
    )
    if np.linalg.det(A) == 0.0:
        return None
    tilted_offset = float(np.dot(tilted_normal, tilted_centroid))
    plane_offset = float(np.dot(plane_normal, plane_centroid))
    d = np.array([[plane_offset], [tilted_offset], [0.0]])
    point = np.linalg.solve(A, d).T[0]
    vec = plane_centroid - point
    norm = float(np.linalg.norm(intersect_direction))
    if norm == 0.0:
        return None
    intersect_direction = intersect_direction / norm
    scalar_proj = float(np.dot(intersect_direction, vec))
    return point + intersect_direction * scalar_proj


def _pi_stacking(lig_ring_xyz: np.ndarray, prot_ring_xyz: np.ndarray) -> bool:
    lc, ln = _ring_normal(lig_ring_xyz)
    rc, rn = _ring_normal(prot_ring_xyz)
    dist = float(np.linalg.norm(lc - rc))

    # Face-to-face
    if dist <= 5.5:
        plane_angle = _angle_between(ln, rn)
        if _angle_between_limits(
            plane_angle, 0.0, math.radians(35), ring=True
        ):
            n1 = _angle_between(ln, rc - lc)
            n2 = _angle_between(rn, lc - rc)
            nlim = (0.0, math.radians(33))
            if _angle_between_limits(
                n1, *nlim, ring=True
            ) or _angle_between_limits(n2, *nlim, ring=True):
                return True

    # Edge-to-face
    if dist <= 6.5:
        plane_angle = _angle_between(ln, rn)
        if _angle_between_limits(
            plane_angle, math.radians(50), math.radians(90), ring=True
        ):
            n1 = _angle_between(ln, rc - lc)
            n2 = _angle_between(rn, lc - rc)
            nlim = (0.0, math.radians(30))
            if _angle_between_limits(
                n1, *nlim, ring=True
            ) or _angle_between_limits(n2, *nlim, ring=True):
                point = _intersect_point(ln, lc, rn, rc)
                if point is not None:
                    intersect_dist = min(
                        float(np.linalg.norm(lc - point)),
                        float(np.linalg.norm(rc - point)),
                    )
                    if intersect_dist <= 1.5:
                        return True
    return False


_INTERACTIONS = [
    "Hydrophobic",
    "HBAcceptor",
    "HBDonor",
    "Cationic",
    "Anionic",
    "CationPi",
    "PiCation",
    "PiStacking",
    "VdWContact",
]


def compute_fingerprints(
    atoms, adj, residues, lig_rk, lig_feat, prot_feat, frames
):
    prot_keys = list(prot_feat.keys())
    lig_atom_indices = np.array(
        residues[lig_rk]["atoms"], dtype=int
    )
    lig_hyd = np.array(lig_feat["hydrophobic"], dtype=int)
    lig_acc = np.array(lig_feat["acceptors"], dtype=int)
    lig_cat = np.array(lig_feat["cations"], dtype=int)
    lig_ani = np.array(lig_feat["anions"], dtype=int)
    lig_rings = [np.array(r, dtype=int) for r in lig_feat["rings"]]
    lig_donors = lig_feat["donors"]

    # Protein-wide arrays used for the 6 A vicinity filter.
    prot_all_indices = []
    prot_all_owners = []
    for pk in prot_keys:
        for ai in residues[pk]["atoms"]:
            prot_all_indices.append(ai)
            prot_all_owners.append(pk)
    prot_all_indices = np.array(prot_all_indices, dtype=int)
    owner_arr = np.empty(len(prot_all_owners), dtype=object)
    owner_arr[:] = prot_all_owners

    pf = {}
    for pk in prot_keys:
        f = prot_feat[pk]
        rd = residues[pk]
        pf[pk] = {
            "atoms": np.array(rd["atoms"], dtype=int),
            "hydrophobic": np.array(f["hydrophobic"], dtype=int),
            "acceptors": np.array(f["acceptors"], dtype=int),
            "donors": f["donors"],
            "anions": np.array(f["anions"], dtype=int),
            "cations": np.array(f["cations"], dtype=int),
            "rings": [np.array(r, dtype=int) for r in f["rings"]],
        }

    lig_radii = np.array(
        [_VDW[atoms[i]["elem"].capitalize()] for i in lig_atom_indices]
    )
    frame_ifps = []
    for _step, _time, _box, coords_nm in frames:
        xyz = coords_nm * 10.0  # nm -> Angstrom
        lig_xyz = xyz[lig_atom_indices]
        prot_xyz = xyz[prot_all_indices]

        min_d2 = np.full(len(prot_all_indices), np.inf)
        for start in range(0, len(prot_all_indices), 1000):
            block = prot_xyz[start : start + 1000]
            d2 = (
                (block[:, None, :] - lig_xyz[None, :, :]) ** 2
            ).sum(axis=2).min(axis=1)
            min_d2[start : start + 1000] = d2
        near = min_d2 <= 36.0
        near_owners = set(owner_arr[near].tolist())

        ifp = {}
        for pk in near_owners:
            f = pf[pk]
            bits = {}

            # Hydrophobic
            hydro = False
            if len(lig_hyd) and len(f["hydrophobic"]):
                A = xyz[lig_hyd]
                B = xyz[f["hydrophobic"]]
                d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(axis=2)
                hydro = bool(d2.min() <= 4.5 * 4.5)
            bits["Hydrophobic"] = hydro

            # HBAcceptor: ligand acceptor ... protein donor-H
            hba = False
            if len(lig_acc) and f["donors"]:
                A = xyz[lig_acc]
                for heavy, h in f["donors"]:
                    D = xyz[heavy]
                    H = xyz[h]
                    dd = ((A - D) ** 2).sum(axis=1)
                    close = np.where(dd <= 3.5 * 3.5)[0]
                    for idx in close:
                        ang = _angle_between(D - H, A[idx] - H)
                        if math.radians(130) <= ang <= math.pi:
                            hba = True
                            break
                    if hba:
                        break
            bits["HBAcceptor"] = hba

            # HBDonor: ligand donor-H ... protein acceptor
            hbd = False
            if lig_donors and len(f["acceptors"]):
                P = xyz[f["acceptors"]]
                for heavy, h in lig_donors:
                    D = xyz[heavy]
                    H = xyz[h]
                    dd = ((P - D) ** 2).sum(axis=1)
                    close = np.where(dd <= 3.5 * 3.5)[0]
                    for idx in close:
                        ang = _angle_between(D - H, P[idx] - H)
                        if math.radians(130) <= ang <= math.pi:
                            hbd = True
                            break
                    if hbd:
                        break
            bits["HBDonor"] = hbd

            # Cationic: ligand cation ... protein anion
            cationic = False
            if len(lig_cat) and len(f["anions"]):
                A = xyz[lig_cat]
                B = xyz[f["anions"]]
                d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(axis=2)
                cationic = bool(d2.min() <= 4.5 * 4.5)
            bits["Cationic"] = cationic

            # Anionic: ligand anion ... protein cation
            anionic = False
            if len(lig_ani) and len(f["cations"]):
                A = xyz[lig_ani]
                B = xyz[f["cations"]]
                d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(axis=2)
                anionic = bool(d2.min() <= 4.5 * 4.5)
            bits["Anionic"] = anionic

            # CationPi: ligand cation ... protein aromatic ring
            cation_pi = False
            if len(lig_cat) and f["rings"]:
                for ring_idx in f["rings"]:
                    rc, rn = _ring_normal(xyz[ring_idx])
                    for ci in lig_cat:
                        cat = xyz[ci]
                        dist = float(np.linalg.norm(cat - rc))
                        if dist <= 4.5:
                            ang = _angle_between(rn, cat - rc)
                            if _angle_between_limits(
                                ang, 0.0, math.radians(30), ring=True
                            ):
                                cation_pi = True
                                break
                    if cation_pi:
                        break
            bits["CationPi"] = cation_pi

            # PiCation: ligand aromatic ring ... protein cation
            pi_cation = False
            if lig_rings and len(f["cations"]):
                for ring_idx in lig_rings:
                    lc, ln = _ring_normal(xyz[ring_idx])
                    for ci in f["cations"]:
                        cat = xyz[ci]
                        dist = float(np.linalg.norm(cat - lc))
                        if dist <= 4.5:
                            ang = _angle_between(ln, cat - lc)
                            if _angle_between_limits(
                                ang, 0.0, math.radians(30), ring=True
                            ):
                                pi_cation = True
                                break
                    if pi_cation:
                        break
            bits["PiCation"] = pi_cation

            # PiStacking: ligand aromatic ring ... protein aromatic ring
            pi_stacking = False
            if lig_rings and f["rings"]:
                for lri in lig_rings:
                    lxyz = xyz[lri]
                    for rri in f["rings"]:
                        rxyz = xyz[rri]
                        if _pi_stacking(lxyz, rxyz):
                            pi_stacking = True
                            break
                    if pi_stacking:
                        break
            bits["PiStacking"] = pi_stacking

            # VdWContact: any ligand-protein atom pair within vdW radii sum
            vdw = False
            A = lig_xyz
            B = xyz[f["atoms"]]
            rB = np.array(
                [_VDW[atoms[i]["elem"].capitalize()] for i in f["atoms"]]
            )
            d2 = ((A[:, None, :] - B[None, :, :]) ** 2).sum(axis=2)
            threshold2 = (lig_radii[:, None] + rB[None, :]) ** 2
            vdw = bool((d2 <= threshold2).any())
            bits["VdWContact"] = vdw

            if any(bits.values()):
                ifp[pk] = bits
        frame_ifps.append(ifp)
    return frame_ifps


def build_output_rows(residues, frame_ifps, interactions):
    pairs = set()
    for ifp in frame_ifps:
        pairs.update(ifp.keys())
    pairs = sorted(
        pairs, key=lambda k: (residues[k]["chain"], residues[k]["resid"])
    )
    lig_rk = next(
        rk for rk, rd in residues.items() if rd["resname"] == "LIG"
    )
    lig_rd = residues[lig_rk]
    lig_str = f"{lig_rd['resname']}{lig_rd['resid']}.{lig_rd['chain']}"

    rows = []
    for pk in pairs:
        rd = residues[pk]
        prot_str = f"{rd['resname']}{rd['resid']}.{rd['chain']}"
        for interaction in interactions:
            vals = [
                bool(
                    frame_ifps[fi]
                    .get(pk, {})
                    .get(interaction, False)
                )
                for fi in range(len(frame_ifps))
            ]
            if not any(vals):
                continue
            for fi, val in enumerate(vals):
                rows.append(
                    (
                        f"{lig_str}_{prot_str}_{interaction}_{fi}",
                        val,
                    )
                )
    return rows


def main():
    root = Path(__file__).resolve().parent
    dataset_dir = root / "benchmark" / "datasets" / "ligand_protein"
    top_path = dataset_dir / "top.pdb"
    traj_path = dataset_dir / "traj.xtc"
    out_path = root / "pred_results" / "ligand_fingerprint_pred.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    atoms, adj, residues = parse_pdb(top_path)
    lig_rk, lig_feat, prot_feat = build_features(atoms, adj, residues)
    frames = read_xtc_frames(traj_path, nmax=10)
    frame_ifps = compute_fingerprints(
        atoms, adj, residues, lig_rk, lig_feat, prot_feat, frames
    )
    rows = build_output_rows(residues, frame_ifps, _INTERACTIONS)
    result = pd.DataFrame(rows, columns=["names", "Y"])
    result.to_csv(out_path, index=False)


if __name__ == "__main__":
    main()
