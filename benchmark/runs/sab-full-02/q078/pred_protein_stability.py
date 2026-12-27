#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pred_protein_stability.py
=========================

Predict the change in melting temperature (``deltaTm``, degrees Celsius) of a
protein caused by a single point mutation, using the Pucci protein-stability
dataset.

Pipeline
--------
1. Parse every PDB file in ``benchmark/datasets/pucci/PDBs`` to recover the
   wild-type (wt) amino-acid sequence of the requested chain, the C-alpha /
   C-beta coordinates and a Shrake-Rupley solvent-accessible surface area
   (SASA) for every residue.
2. Build the mutated sequence by substituting the wild-type residue found at
   the position given by the ``RESN`` column with the ``RESmut`` residue.
3. Encode the wt / mutant sequences as a local one-hot sequence window, global
   composition descriptors and physico-chemical substitution descriptors, and
   combine them with the burial descriptors and the tabular experimental
   context that is available for the test set.
4. Train a multi-branch neural network (1-D convolutional sequence branch +
   dense context branch) with PyTorch on the training data, and write the test
   predictions to ``pred_results/pucci-proteins_test_pred.csv``.

Usage
-----
    python pred_protein_stability.py                # train + predict test set
    python pred_protein_stability.py --eval-dev     # also report dev metrics
"""

from __future__ import annotations

import argparse
import math
import os
import random
import re
import warnings
from collections import OrderedDict

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

warnings.filterwarnings("ignore")

# --------------------------------------------------------------------------- #
# Paths / constants
# --------------------------------------------------------------------------- #
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "benchmark", "datasets", "pucci")
PDB_DIR = os.path.join(DATA_DIR, "PDBs")
OUT_DIR = os.path.join(HERE, "pred_results")
OUT_FILE = os.path.join(OUT_DIR, "pucci-proteins_test_pred.csv")

TRAIN_CSV = os.path.join(DATA_DIR, "pucci-proteins_train.csv")
DEV_CSV = os.path.join(DATA_DIR, "pucci-proteins_dev.csv")
TEST_CSV = os.path.join(DATA_DIR, "pucci-proteins_test.csv")

COL_TARGET = "\u0394Tmexp"            # ΔTmexp
COL_DG = "\u0394\u0394Gexp(T)"        # ΔΔGexp(T)
COL_DH = "\u0394\u0394Hmexp"          # ΔΔHmexp
COL_HWT = "\u0394Hmexp [wt]"          # ΔHmexp [wt]
COL_CPWT = "\u0394CPexp [wt]"         # ΔCPexp [wt]
COL_DCP = "\u0394\u0394CPexp"         # ΔΔCPexp
COL_RESOL = "R (\u00c5)"              # R (Å)

# --------------------------------------------------------------------------- #
# Amino-acid tables
# --------------------------------------------------------------------------- #
AA_ORDER = "ACDEFGHIKLMNPQRSTVWY"
GAP = "-"
N_CLASSES = len(AA_ORDER) + 1
AA_TO_IDX = {a: i for i, a in enumerate(AA_ORDER)}
AA_TO_IDX[GAP] = len(AA_ORDER)

THREE_TO_ONE = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C",
    "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I",
    "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P",
    "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V",
    # modified residues found in PDB files
    "MSE": "M", "SEC": "C", "PYL": "K", "CSO": "C", "CME": "C",
    "SEP": "S", "TPO": "T", "PTR": "Y", "MLY": "K", "KCX": "K",
    "HYP": "P", "CSD": "C", "OCS": "C", "CAS": "C", "ALY": "K",
}

HYDROPATHY = {
    "A": 1.8, "R": -4.5, "N": -3.5, "D": -3.5, "C": 2.5, "Q": -3.5,
    "E": -3.5, "G": -0.4, "H": -3.2, "I": 4.5, "L": 3.8, "K": -3.9,
    "M": 1.9, "F": 2.8, "P": -1.6, "S": -0.8, "T": -0.7, "W": -0.9,
    "Y": -1.3, "V": 4.2, GAP: 0.0,
}
VOLUME = {
    "A": 88.6, "R": 173.4, "N": 114.1, "D": 111.1, "C": 108.5, "Q": 143.8,
    "E": 138.4, "G": 60.1, "H": 153.2, "I": 166.7, "L": 166.7, "K": 168.6,
    "M": 162.9, "F": 189.9, "P": 112.7, "S": 89.0, "T": 116.1, "W": 227.8,
    "Y": 193.6, "V": 140.0, GAP: 0.0,
}
POLARITY = {
    "A": 8.1, "R": 10.5, "N": 11.6, "D": 13.0, "C": 5.5, "Q": 10.5,
    "E": 12.3, "G": 9.0, "H": 10.4, "I": 5.2, "L": 4.9, "K": 11.3,
    "M": 5.7, "F": 5.2, "P": 8.0, "S": 9.2, "T": 8.6, "W": 5.4,
    "Y": 6.2, "V": 5.9, GAP: 0.0,
}
COMPOSITION = {
    "A": 0.00, "R": 0.65, "N": 1.33, "D": 1.38, "C": 2.75, "Q": 0.89,
    "E": 0.92, "G": 0.74, "H": 0.58, "I": 0.00, "L": 0.00, "K": 0.33,
    "M": 0.00, "F": 0.00, "P": 0.39, "S": 1.42, "T": 0.71, "W": 0.13,
    "Y": 0.20, "V": 0.00, GAP: 0.00,
}
CHARGE = {a: 0.0 for a in AA_ORDER}
CHARGE.update({"D": -1.0, "E": -1.0, "K": 1.0, "R": 1.0, "H": 0.1})
CHARGE[GAP] = 0.0
HELIX = {
    "A": 1.42, "R": 0.98, "N": 0.67, "D": 1.01, "C": 0.70, "Q": 1.11,
    "E": 1.51, "G": 0.57, "H": 1.00, "I": 1.08, "L": 1.21, "K": 1.16,
    "M": 1.45, "F": 1.13, "P": 0.57, "S": 0.77, "T": 0.83, "W": 1.08,
    "Y": 0.69, "V": 1.06, GAP: 1.0,
}
SHEET = {
    "A": 0.83, "R": 0.93, "N": 0.89, "D": 0.54, "C": 1.19, "Q": 1.10,
    "E": 0.37, "G": 0.75, "H": 0.87, "I": 1.60, "L": 1.30, "K": 0.74,
    "M": 1.05, "F": 1.38, "P": 0.55, "S": 0.75, "T": 1.19, "W": 1.37,
    "Y": 1.47, "V": 1.70, GAP: 1.0,
}
TURN = {
    "A": 0.66, "R": 0.95, "N": 1.56, "D": 1.46, "C": 1.19, "Q": 0.98,
    "E": 0.74, "G": 1.56, "H": 0.95, "I": 0.47, "L": 0.59, "K": 1.01,
    "M": 0.60, "F": 0.60, "P": 1.52, "S": 1.43, "T": 0.96, "W": 0.96,
    "Y": 1.14, "V": 0.50, GAP: 1.0,
}
# maximal accessible surface area (Tien et al. 2013) used to get RSA
MAX_ASA = {
    "A": 129.0, "R": 274.0, "N": 195.0, "D": 193.0, "C": 167.0, "Q": 225.0,
    "E": 223.0, "G": 104.0, "H": 224.0, "I": 197.0, "L": 201.0, "K": 236.0,
    "M": 224.0, "F": 240.0, "P": 159.0, "S": 155.0, "T": 172.0, "W": 285.0,
    "Y": 263.0, "V": 174.0, GAP: 160.0,
}
# van der Waals radii of the heavy atoms
ATOM_RADIUS = {"C": 1.70, "N": 1.55, "O": 1.52, "S": 1.80, "P": 1.80,
               "SE": 1.90, "F": 1.47, "CL": 1.75, "BR": 1.85, "I": 1.98}

AROMATIC = set("FWYH")
HYDROPHOBIC = set("AVILMFWC")
POLAR = set("STNQ")
CHARGED = set("DEKRH")

PROP_TABLES = [HYDROPATHY, VOLUME, POLARITY, CHARGE, HELIX, SHEET, TURN]

WINDOW = 7
WINDOW_LEN = 2 * WINDOW + 1
EXP_TECH_GROUPS = ["CD", "DSC", "FL-CD", "FL-DSC", "FL", "Abs", "OTHER"]

MODIFIED_RESNAMES = {
    "MSE", "SEC", "PYL", "CSO", "CME", "SEP", "TPO", "PTR",
    "MLY", "KCX", "HYP", "CSD", "OCS", "CAS", "ALY",
}

PROBE_RADIUS = 1.4
N_SPHERE_POINTS = 92


def _sphere_points(n: int = N_SPHERE_POINTS) -> np.ndarray:
    """Golden-spiral points on the unit sphere."""
    idx = np.arange(n, dtype=np.float64) + 0.5
    phi = np.arccos(1.0 - 2.0 * idx / n)
    theta = np.pi * (1.0 + 5.0 ** 0.5) * idx
    return np.stack([np.cos(theta) * np.sin(phi),
                     np.sin(theta) * np.sin(phi),
                     np.cos(phi)], axis=1)


SPHERE_POINTS = _sphere_points()


# --------------------------------------------------------------------------- #
# Utilities
# --------------------------------------------------------------------------- #
def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def to_num(value) -> float:
    """Convert entries such as ``'-'``, ``'[7.0]'`` or ``'3.8(b)'`` to float."""
    if value is None:
        return np.nan
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value).strip()
    if text in ("", "-", "nan", "NaN", "NA", "None"):
        return np.nan
    match = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)
    if match is None:
        return np.nan
    try:
        return float(match.group(0))
    except ValueError:
        return np.nan


def one_letter(resname) -> str:
    return THREE_TO_ONE.get(str(resname).strip().upper(), "X")


def exp_tech_group(raw) -> str:
    text = str(raw).strip().upper().replace(" ", "")
    if text == "CD":
        return "CD"
    if text == "DSC":
        return "DSC"
    if text in ("FL-CD", "CD-FL"):
        return "FL-CD"
    if text in ("FL-DSC", "DSC-FL"):
        return "FL-DSC"
    if text.startswith("FL"):
        return "FL"
    if text.startswith("ABS"):
        return "Abs"
    return "OTHER"


# --------------------------------------------------------------------------- #
# PDB parsing: wild-type sequence, geometry and SASA
# --------------------------------------------------------------------------- #
def parse_pdb(path: str):
    """Parse a PDB file.

    Returns
    -------
    chains : OrderedDict[str, list[dict]]
        Ordered per-chain residue records with ``resseq``, ``resname`` and the
        indices of the residue's heavy atoms inside the structure-wide atom
        arrays.
    coords : np.ndarray (n_atoms, 3)
    radii  : np.ndarray (n_atoms,)
    """
    order = OrderedDict()
    info = OrderedDict()
    coords, radii = [], []

    with open(path, "r", errors="replace") as handle:
        for line in handle:
            rec = line[:6]
            if rec == "ATOM  ":
                pass
            elif rec == "HETATM":
                if line[17:20].strip().upper() not in MODIFIED_RESNAMES:
                    continue
            else:
                continue
            if line[16] not in (" ", "A", "1"):
                continue
            resname = line[17:20].strip().upper()
            if resname not in THREE_TO_ONE:
                continue
            element = line[76:78].strip().upper()
            if element == "H":
                continue
            chain = line[21]
            try:
                resseq = int(line[22:26])
                xyz = (float(line[30:38]), float(line[38:46]), float(line[46:54]))
            except ValueError:
                continue
            key = (chain, resseq, line[26])
            if key not in info:
                info[key] = {
                    "resseq": resseq,
                    "resname": resname,
                    "atom_idx": [],
                    "ca": None,
                    "cb": None,
                }
                order.setdefault(chain, []).append(key)
            if not element:
                element = line[12:16].strip()[:1].upper()
            radius = ATOM_RADIUS.get(element, 1.70)
            idx = len(coords)
            coords.append(xyz)
            radii.append(radius)
            info[key]["atom_idx"].append(idx)
            atom = line[12:16].strip()
            if atom == "CA" and info[key]["ca"] is None:
                info[key]["ca"] = xyz
            elif atom == "CB" and info[key]["cb"] is None:
                info[key]["cb"] = xyz

    if not coords:
        return OrderedDict(), np.zeros((0, 3)), np.zeros((0,))

    coords_arr = np.asarray(coords, dtype=np.float64)
    radii_arr = np.asarray(radii, dtype=np.float64)

    chains = OrderedDict()
    for chain, keys in order.items():
        residues = [info[k] for k in keys if info[k]["ca"] is not None]
        if residues:
            chains[chain] = residues
    return chains, coords_arr, radii_arr


def structure_sasa(coords: np.ndarray, radii: np.ndarray,
                   probe: float = PROBE_RADIUS,
                   points: np.ndarray = SPHERE_POINTS) -> np.ndarray:
    """Shrake-Rupley solvent accessible surface area for every atom.

    All atoms of a structure are processed together: the occluding atom pairs
    are found with a KD-tree and the sphere points are swept one at a time so
    that memory stays O(number of contacting pairs).
    """
    from scipy.spatial import cKDTree

    n = len(coords)
    if n == 0:
        return np.zeros(0)
    radius = radii + probe
    tree = cKDTree(coords)
    pairs = tree.query_pairs(float(2.0 * radius.max()) + 1e-6, output_type="ndarray")
    if pairs.size == 0:
        return 4.0 * math.pi * radius ** 2

    # query_pairs returns each unordered pair once -> expand to both orders
    first = np.concatenate([pairs[:, 0], pairs[:, 1]])
    second = np.concatenate([pairs[:, 1], pairs[:, 0]])
    dist = np.linalg.norm(coords[first] - coords[second], axis=1)
    keep = dist < (radius[first] + radius[second])
    first, second = first[keep], second[keep]

    occluded = np.zeros((n, len(points)), dtype=bool)
    if first.size:
        base = coords[first]
        occluder = coords[second]
        radius_first = radius[first][:, None]
        radius_second_sq = (radius[second] ** 2)
        for k in range(len(points)):
            probe_point = base + points[k] * radius_first
            d2 = ((probe_point - occluder) ** 2).sum(axis=1)
            hit = d2 < radius_second_sq
            if hit.any():
                occluded[first[hit], k] = True

    free = (~occluded).sum(axis=1)
    return 4.0 * math.pi * radius ** 2 * free / float(len(points))


def load_pdb_library(pdb_dir: str) -> dict:
    """Parse all PDB files, pre-compute geometry and per-residue SASA."""
    library = {}
    if not os.path.isdir(pdb_dir):
        return library
    for fname in sorted(os.listdir(pdb_dir)):
        if not fname.lower().endswith(".pdb"):
            continue
        entity = os.path.splitext(fname)[0]
        try:
            chains, coords, radii = parse_pdb(os.path.join(pdb_dir, fname))
        except Exception:  # pragma: no cover - defensive
            continue
        if not chains:
            continue
        entry = {}
        atom_sasa = None
        for chain, residues in chains.items():
            seq = "".join(one_letter(r["resname"]) for r in residues)
            pos_of_resseq = {}
            for i, r in enumerate(residues):
                pos_of_resseq.setdefault(r["resseq"], i)
            ca = np.asarray([r["ca"] for r in residues], dtype=np.float64)
            centroid = ca.mean(axis=0)
            rg = float(np.sqrt(np.mean(np.sum((ca - centroid) ** 2, axis=1))))
            dmat = np.linalg.norm(ca[:, None, :] - ca[None, :, :], axis=2)
            cn10_all = np.sum(dmat <= 10.0, axis=1) - 1.0

            if atom_sasa is None:
                atom_sasa = structure_sasa(coords, radii)
            sasa = np.array([float(atom_sasa[np.asarray(r["atom_idx"], dtype=int)].sum())
                             for r in residues], dtype=np.float64)
            maxasa = np.array([MAX_ASA.get(one_letter(r["resname"]), 160.0)
                               for r in residues], dtype=np.float64)
            rsa = np.clip(sasa / maxasa, 0.0, 1.5)

            entry[chain] = {
                "seq": seq,
                "residues": residues,
                "pos_of_resseq": pos_of_resseq,
                "ca": ca,
                "cb": [r["cb"] for r in residues],
                "atom_idx": [r["atom_idx"] for r in residues],
                "centroid": centroid,
                "rg": max(rg, 1e-6),
                "dmat": dmat,
                "cn10_all": cn10_all,
                "sasa": sasa,
                "rsa": rsa,
                "rsa_mean": float(np.mean(rsa)),
            }
        if entry:
            library[entity] = entry
    return library


def structural_descriptors(chain_info: dict, position: int) -> list:
    """Burial / packing descriptors for one residue of one chain."""
    n_res = len(chain_info["residues"])
    if position is None or position < 0 or position >= n_res:
        return [0.0] * 14

    dist = chain_info["dmat"][position]
    nbr = np.delete(dist, position)
    cn8 = float(np.sum(nbr <= 8.0))
    cn10 = float(np.sum(nbr <= 10.0))
    cn12 = float(np.sum(nbr <= 12.0))
    mean_cn10 = float(np.mean(chain_info["cn10_all"]))
    cn10_rel = cn10 / (mean_cn10 + 1e-6)

    rsa = float(chain_info["rsa"][position])
    sasa = float(chain_info["sasa"][position])
    rsa_rel = rsa / (chain_info["rsa_mean"] + 1e-6)
    burial = 1.0 - min(max(rsa, 0.0), 1.0)

    cb_pos = chain_info["cb"][position]
    if cb_pos is not None:
        cb_arr = np.asarray([c for c in chain_info["cb"] if c is not None],
                            dtype=np.float64)
        cb10 = float(np.sum(np.linalg.norm(cb_arr - np.asarray(cb_pos), axis=1)
                            <= 10.0) - 1.0)
        cb10_8 = float(np.sum(np.linalg.norm(cb_arr - np.asarray(cb_pos), axis=1)
                              <= 8.0) - 1.0)
        has_cb = 1.0
    else:
        cb10, cb10_8, has_cb = 0.0, 0.0, 0.0
    cb10_rel = cb10 / (mean_cn10 + 1e-6)

    ca = chain_info["ca"]
    dist_centroid_rel = float(
        np.linalg.norm(ca[position] - chain_info["centroid"]) / chain_info["rg"]
    )
    # local hydrodynamic-ish radius and neighbour mean burial
    lo, hi = max(0, position - 4), min(n_res, position + 5)
    nbr_rsa_mean = float(np.mean(chain_info["rsa"][lo:hi]))

    return [cn8, cn10, cn12, cn10_rel, cb10, cb10_8, cb10_rel, has_cb,
            rsa, rsa_rel, burial, math.log1p(max(sasa, 0.0)),
            dist_centroid_rel, nbr_rsa_mean]


# --------------------------------------------------------------------------- #
# Sequence encoding
# --------------------------------------------------------------------------- #
def window_onehot(sequence: str, center: int) -> np.ndarray:
    """One-hot encoding of a +-WINDOW residue stretch centred on ``center``."""
    mat = np.zeros((WINDOW_LEN, N_CLASSES), dtype=np.float32)
    if not sequence or center is None or not (0 <= center < len(sequence)):
        mat[:, AA_TO_IDX[GAP]] = 1.0
        return mat
    for k in range(WINDOW_LEN):
        idx = center + k - WINDOW
        ch = sequence[idx] if 0 <= idx < len(sequence) else GAP
        mat[k, AA_TO_IDX.get(ch, AA_TO_IDX[GAP])] = 1.0
    return mat


def composition_features(sequence: str) -> list:
    n = max(len(sequence), 1)
    counts = {a: sequence.count(a) for a in AA_ORDER}
    return [
        (sum(counts[a] for a in HYDROPHOBIC) - sum(counts[a] for a in POLAR)) / n,
        sum(CHARGE[a] * counts[a] for a in AA_ORDER) / n,
        sum(HYDROPATHY[a] * counts[a] for a in AA_ORDER) / n,
        sum(VOLUME[a] * counts[a] for a in AA_ORDER) / (n * 100.0),
        sum(counts[a] for a in HYDROPHOBIC) / n,
        sum(counts[a] for a in POLAR) / n,
        sum(counts[a] for a in AROMATIC) / n,
        counts["P"] / n,
        counts["G"] / n,
        counts["C"] / n,
    ]


def window_composition(sequence: str, center: int, half: int = 4) -> list:
    if not sequence or center is None or not (0 <= center < len(sequence)):
        return [0.0] * 6
    sub = sequence[max(0, center - half): min(len(sequence), center + half + 1)]
    n = max(len(sub), 1)
    return [
        sum(HYDROPATHY[a] for a in sub) / n,
        sum(VOLUME[a] for a in sub) / (n * 100.0),
        sum(abs(CHARGE[a]) for a in sub) / n,
        sum(1 for a in sub if a in AROMATIC) / n,
        sum(1 for a in sub if a == "P") / n,
        sum(1 for a in sub if a == "G") / n,
    ]


def substitution_features(wt: str, mut: str) -> list:
    """Physico-chemical descriptors of the wild-type -> mutant substitution."""
    wt = wt if wt in AA_ORDER else GAP
    mut = mut if mut in AA_ORDER else GAP
    feats = []
    for table in PROP_TABLES:
        w, m = table[wt], table[mut]
        feats.extend([w, m, m - w])
    feats.extend([
        1.0 if wt in AROMATIC else 0.0,
        1.0 if mut in AROMATIC else 0.0,
        1.0 if wt == "P" else 0.0,
        1.0 if mut == "P" else 0.0,
        1.0 if wt == "G" else 0.0,
        1.0 if mut == "G" else 0.0,
        1.0 if wt in CHARGED else 0.0,
        1.0 if mut in CHARGED else 0.0,
    ])
    grantham = math.sqrt(
        1.833 * (COMPOSITION[wt] - COMPOSITION[mut]) ** 2
        + 0.1018 * (POLARITY[wt] - POLARITY[mut]) ** 2
        + 0.000399 * (VOLUME[wt] - VOLUME[mut]) ** 2
    )
    feats.append(grantham / 100.0)
    feats.append(abs(VOLUME[mut] - VOLUME[wt]) / 100.0)
    feats.append(abs(CHARGE[mut] - CHARGE[wt]))
    return feats


N_POS_FEATS = 4 + 14 + 10 + 6   # position + structure + composition + window
N_SUB_FEATS = len(PROP_TABLES) * 3 + 8 + 3


# --------------------------------------------------------------------------- #
# Feature assembly
# --------------------------------------------------------------------------- #
def sequence_block(df: pd.DataFrame, library: dict) -> dict:
    """Wild-type / mutant sequence encodings for every row of ``df``."""
    n = len(df)
    entities = [str(v).strip() for v in df["PDBid"].values]
    chains = [str(v).strip() for v in df["Chain"].values]
    resseqs = df["RESN"].values
    wt_res = [one_letter(v) for v in df["RESwt"].values]
    mut_res = [one_letter(v) for v in df["RESmut"].values]

    dense = np.zeros((n, N_POS_FEATS + N_SUB_FEATS), dtype=np.float64)
    wt_win = np.zeros((n, WINDOW_LEN, N_CLASSES), dtype=np.float32)
    mut_win = np.zeros((n, WINDOW_LEN, N_CLASSES), dtype=np.float32)
    wt_seqs, mut_seqs = [], []
    n_found = 0

    for i in range(n):
        chain_info = library.get(entities[i], {}).get(chains[i])
        wt_aa, mut_aa = wt_res[i], mut_res[i]
        row_feats = None
        if chain_info is not None:
            seq = chain_info["seq"]
            try:
                resseq = int(resseqs[i])
            except (TypeError, ValueError):
                resseq = -1
            pos = chain_info["pos_of_resseq"].get(resseq)
            if pos is None and 1 <= resseq <= len(seq):
                pos = resseq - 1
            if pos is not None and 0 <= pos < len(seq):
                pdb_aa = seq[pos]
                if pdb_aa != "X":
                    wt_aa = pdb_aa
                if wt_aa == "X":
                    wt_aa = GAP
                if mut_aa == "X":
                    mut_aa = GAP
                mut_seq = seq[:pos] + mut_aa + seq[pos + 1:]
                wt_win[i] = window_onehot(seq, pos)
                mut_win[i] = window_onehot(mut_seq, pos)
                wt_seqs.append(seq)
                mut_seqs.append(mut_seq)
                n_found += 1
                n_res = len(seq)
                row_feats = (
                    [1.0, pos / max(n_res - 1, 1),
                     min(pos, n_res - 1 - pos) / max(n_res - 1, 1),
                     math.log1p(n_res)]
                    + structural_descriptors(chain_info, pos)
                    + composition_features(seq)
                    + window_composition(seq, pos)
                )
        if row_feats is None:
            wt_seqs.append("")
            mut_seqs.append("")
            row_feats = [0.0] * N_POS_FEATS
        dense[i] = np.asarray(row_feats + substitution_features(wt_aa, mut_aa),
                              dtype=np.float64)

    return {"dense": dense, "wt_win": wt_win, "mut_win": mut_win,
            "wt_seqs": wt_seqs, "mut_seqs": mut_seqs, "n_found": n_found}


def context_block(df: pd.DataFrame, tm_lookup: dict, prior_tm: float = 65.0):
    """Tabular experimental context that is available for train/dev/test."""
    n = len(df)

    nres = pd.to_numeric(df["Nres"], errors="coerce").values.astype(np.float64)
    nres_med = float(np.nanmedian(nres)) if np.isfinite(nres).any() else 150.0
    nres_log = np.log1p(np.where(np.isfinite(nres), nres, nres_med))
    resol = pd.to_numeric(df[COL_RESOL], errors="coerce").values.astype(np.float64)
    temp = np.array([to_num(v) for v in df["T"].values], dtype=np.float64)
    ph = np.array([to_num(v) for v in df["pH"].values], dtype=np.float64)
    dg = np.array([to_num(v) for v in df[COL_DG].values], dtype=np.float64)
    hwt = np.array([to_num(v) for v in df[COL_HWT].values], dtype=np.float64)
    dh = np.array([to_num(v) for v in df[COL_DH].values], dtype=np.float64)
    cpwt = np.array([to_num(v) for v in df[COL_CPWT].values], dtype=np.float64)
    dcp = np.array([to_num(v) for v in df[COL_DCP].values], dtype=np.float64)

    # wild-type melting temperature: masked in the test file, recovered for
    # every protein from the training split
    tmwt = np.array(
        [tm_lookup.get(str(p).strip(), np.nan) for p in df["PDBid"].values],
        dtype=np.float64,
    )
    tmwt_filled = np.where(np.isfinite(tmwt), tmwt, prior_tm)

    temp_c = np.where(np.isfinite(temp), temp, 25.0)
    temp_k = temp_c + 273.15
    tm_k = tmwt_filled + 273.15
    h = np.where(np.isfinite(hwt) & (np.abs(hwt) > 1e-3), hwt, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        # two-state thermodynamic estimate: dTm ~ ddG(T) * Tm^2 / (dH * T)
        phys = dg * tm_k ** 2 / (h * temp_k)
        phys_ratio = dg / (np.abs(h) + 1e-6)
    phys = np.where(np.isfinite(phys), phys, np.nan)
    phys_ratio = np.where(np.isfinite(phys_ratio), phys_ratio, np.nan)
    # always-available fallback estimate (assumes a typical unfolding enthalpy)
    phys_simple = -dg * tm_k ** 2 / temp_k / 300.0

    block = np.column_stack([
        nres_log, resol, temp, ph, dg, hwt, dh, cpwt, dcp,
        tmwt_filled, np.isfinite(tmwt).astype(float),
        phys, phys_ratio, phys_simple,
    ]).astype(np.float64)

    miss = np.column_stack([
        ~np.isfinite(resol), ~np.isfinite(temp), ~np.isfinite(ph),
        ~np.isfinite(dg), ~np.isfinite(hwt), ~np.isfinite(dh),
        ~np.isfinite(cpwt), ~np.isfinite(dcp), ~np.isfinite(phys),
        ~np.isfinite(tmwt),
    ]).astype(np.float64)

    tech = np.zeros((n, len(EXP_TECH_GROUPS)), dtype=np.float64)
    for i, v in enumerate(df["Exp.Tech."].values):
        tech[i, EXP_TECH_GROUPS.index(exp_tech_group(v))] = 1.0

    return {"dense": np.hstack([block, miss, tech]),
            "keys_protein": [str(v).strip() for v in df["PDBid"].values],
            "keys_site": [f"{str(a).strip()}|{int(b)}"
                          for a, b in zip(df["PDBid"].values, df["RESN"].values)]}


class Standardizer:
    def fit(self, x: np.ndarray) -> "Standardizer":
        safe = np.where(np.isfinite(x), x, np.nan)
        with np.errstate(all="ignore"):
            self.mean = np.nanmean(safe, axis=0)
            self.std = np.nanstd(safe, axis=0)
        self.mean = np.where(np.isfinite(self.mean), self.mean, 0.0)
        self.std = np.where(np.isfinite(self.std) & (self.std > 1e-6), self.std, 1.0)
        return self

    def transform(self, x: np.ndarray) -> np.ndarray:
        z = (x - self.mean) / self.std
        z = np.where(np.isfinite(z), z, 0.0)
        return np.clip(z, -12.0, 12.0).astype(np.float32)


def build_matrix(df: pd.DataFrame, library: dict, tm_lookup: dict):
    seq = sequence_block(df, library)
    ctx = context_block(df, tm_lookup)
    window = np.concatenate(
        [np.transpose(seq["wt_win"], (0, 2, 1)), np.transpose(seq["mut_win"], (0, 2, 1))],
        axis=1,
    ).astype(np.float32)
    return {
        "window": window,
        "dense_raw": np.hstack([seq["dense"], ctx["dense"]]),
        "keys_protein": ctx["keys_protein"],
        "keys_site": ctx["keys_site"],
        "wt_seqs": seq["wt_seqs"],
        "mut_seqs": seq["mut_seqs"],
        "n_found": seq["n_found"],
    }


# --------------------------------------------------------------------------- #
# Target encoding of protein / mutation-site identity
# --------------------------------------------------------------------------- #
def target_encode(train_keys, train_y, query_keys, prior, smoothing):
    sums, counts = {}, {}
    for k, y in zip(train_keys, train_y):
        sums[k] = sums.get(k, 0.0) + float(y)
        counts[k] = counts.get(k, 0) + 1
    out = np.empty(len(query_keys), dtype=np.float64)
    cnt = np.empty(len(query_keys), dtype=np.float64)
    for i, k in enumerate(query_keys):
        c = counts.get(k, 0)
        s = sums.get(k, 0.0)
        out[i] = (s + smoothing * prior) / (c + smoothing)
        cnt[i] = c
    return out, cnt


def target_encoding_columns(fit_p, fit_s, fit_y, q_p, q_s, prior,
                            smoothing_p=8.0, smoothing_s=8.0):
    enc_p, cnt_p = target_encode(fit_p, fit_y, q_p, prior, smoothing_p)
    enc_s, cnt_s = target_encode(fit_s, fit_y, q_s, prior, smoothing_s)
    return np.column_stack([enc_p, np.log1p(cnt_p), enc_s, np.log1p(cnt_s)])


def oof_target_encoding(keys_p, keys_s, y, n_folds=5, seed=0,
                        smoothing_p=8.0, smoothing_s=8.0):
    n = len(y)
    prior = float(np.mean(y))
    folds = np.arange(n) % n_folds
    np.random.RandomState(seed).shuffle(folds)
    out = np.zeros((n, 4), dtype=np.float64)
    for f in range(n_folds):
        tr = np.where(folds != f)[0]
        te = np.where(folds == f)[0]
        if te.size == 0:
            continue
        out[te] = target_encoding_columns(
            [keys_p[i] for i in tr], [keys_s[i] for i in tr], y[tr],
            [keys_p[i] for i in te], [keys_s[i] for i in te],
            prior, smoothing_p, smoothing_s,
        )
    return out


# --------------------------------------------------------------------------- #
# Model
# --------------------------------------------------------------------------- #
class ProteinStabilityNet(nn.Module):
    """1-D convolution over wt/mutant sequence windows + dense context MLP."""

    def __init__(self, n_dense: int, n_classes: int = N_CLASSES,
                 window_len: int = WINDOW_LEN, hidden: int = 128,
                 dropout: float = 0.2):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(2 * n_classes, 64, kernel_size=5, padding=2),
            nn.BatchNorm1d(64), nn.ReLU(),
            nn.Conv1d(64, 96, kernel_size=5, padding=2),
            nn.BatchNorm1d(96), nn.ReLU(),
            nn.Conv1d(96, 96, kernel_size=3, padding=1),
            nn.BatchNorm1d(96), nn.ReLU(),
        )
        self.seq_proj = nn.Sequential(
            nn.Linear(2 * 96, hidden), nn.BatchNorm1d(hidden), nn.ReLU(),
            nn.Dropout(dropout),
        )
        self.dense_proj = nn.Sequential(
            nn.Linear(n_dense, hidden), nn.BatchNorm1d(hidden), nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden // 2), nn.BatchNorm1d(hidden // 2), nn.ReLU(),
        )
        self.head = nn.Sequential(
            nn.Linear(hidden + hidden // 2, 96), nn.ReLU(), nn.Dropout(dropout),
            nn.Linear(96, 1),
        )

    def forward(self, win, dense):
        x = self.conv(win)
        pooled = torch.cat([x.max(dim=2).values, x.mean(dim=2)], dim=1)
        seq_emb = self.seq_proj(pooled)
        ctx_emb = self.dense_proj(dense)
        return self.head(torch.cat([seq_emb, ctx_emb], dim=1)).squeeze(-1)


def train_one(win, dense, y, seed, epochs=20, batch_size=64, lr=1.2e-3,
              weight_decay=1e-4, dropout=0.2, hidden=128, noise=0.0):
    set_seed(seed)
    win_t = torch.tensor(win, dtype=torch.float32)
    dense_t = torch.tensor(dense, dtype=torch.float32)
    y_t = torch.tensor(y, dtype=torch.float32)
    n = len(y_t)

    model = ProteinStabilityNet(dense.shape[1], hidden=hidden, dropout=dropout)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(epochs, 1))
    loss_fn = nn.SmoothL1Loss(beta=1.0)

    order = np.arange(n)
    for epoch in range(epochs):
        model.train()
        rng = np.random.RandomState(seed * 100003 + epoch)
        rng.shuffle(order)
        for start in range(0, n, batch_size):
            batch = order[start:start + batch_size]
            if len(batch) < 2:
                continue
            opt.zero_grad()
            xb = dense_t[batch]
            if noise > 0.0:
                xb = xb + noise * torch.randn_like(xb)
            loss = loss_fn(model(win_t[batch], xb), y_t[batch])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()
    model.eval()
    return model


@torch.no_grad()
def predict_one(model, win, dense):
    model.eval()
    win_t = torch.tensor(win, dtype=torch.float32)
    dense_t = torch.tensor(dense, dtype=torch.float32)
    chunks = []
    for start in range(0, len(dense_t), 256):
        chunks.append(model(win_t[start:start + 256],
                            dense_t[start:start + 256]).numpy())
    return np.concatenate(chunks)


# --------------------------------------------------------------------------- #
# Fit / predict driver
# --------------------------------------------------------------------------- #
def fit_and_predict(fit_df: pd.DataFrame, target_frames: dict, library: dict,
                    tm_lookup: dict, seeds=(0, 1, 2, 3, 4, 5, 6, 7), epochs=20,
                    verbose=True) -> dict:
    y = pd.to_numeric(fit_df[COL_TARGET], errors="coerce").values.astype(np.float64)
    prior = float(np.mean(y))

    fit_mat = build_matrix(fit_df, library, tm_lookup)
    query_mats = {name: build_matrix(df, library, tm_lookup)
                  for name, df in target_frames.items()}
    if verbose:
        print(f"    sequences recovered: {fit_mat['n_found']}/{len(fit_df)} (fit), "
              + ", ".join(f"{k}: {v['n_found']}/{len(target_frames[k])}"
                          for k, v in query_mats.items()))

    te_fit = oof_target_encoding(fit_mat["keys_protein"], fit_mat["keys_site"],
                                 y, n_folds=5, seed=0)
    dense_fit_raw = np.hstack([fit_mat["dense_raw"], te_fit])
    scaler = Standardizer().fit(dense_fit_raw)
    dense_fit = scaler.transform(dense_fit_raw)

    queries = {}
    for name, mat in query_mats.items():
        te_q = target_encoding_columns(
            fit_mat["keys_protein"], fit_mat["keys_site"], y,
            mat["keys_protein"], mat["keys_site"], prior,
        )
        queries[name] = (mat["window"],
                         scaler.transform(np.hstack([mat["dense_raw"], te_q])))

    preds = {name: [] for name in queries}
    for seed in seeds:
        model = train_one(fit_mat["window"], dense_fit, y, seed=seed,
                          epochs=epochs)
        for name, (w, d) in queries.items():
            preds[name].append(predict_one(model, w, d))
        if verbose:
            print(f"    trained seed {seed}")
    return {name: np.mean(np.stack(v), axis=0) for name, v in preds.items()}


# --------------------------------------------------------------------------- #
# Reporting helpers
# --------------------------------------------------------------------------- #
def report(name: str, y_true, y_pred) -> dict:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    metrics = {
        "rmse": float(np.sqrt(np.mean((y_true - y_pred) ** 2))),
        "mae": float(np.mean(np.abs(y_true - y_pred))),
        "pearson": float(np.corrcoef(y_true, y_pred)[0, 1]),
        "spearman": float(pd.Series(y_true).corr(pd.Series(y_pred),
                                                 method="spearman")),
    }
    print(f"  [{name}] n={len(y_true)} RMSE={metrics['rmse']:.3f} "
          f"MAE={metrics['mae']:.3f} Pearson={metrics['pearson']:.4f} "
          f"Spearman={metrics['spearman']:.4f}")
    return metrics


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def load_split(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, index_col=0)
    df.columns = [c.strip() for c in df.columns]
    return df


def make_tm_lookup(frames) -> dict:
    lookup = {}
    for df in frames:
        if df is None:
            continue
        vals = pd.to_numeric(df["Tmexp [wt]"], errors="coerce")
        for entity, value in zip(df["PDBid"].values, vals.values):
            if np.isfinite(value) and value > 0:
                lookup.setdefault(str(entity).strip(), float(value))
    return lookup


def main():
    parser = argparse.ArgumentParser(
        description="Train a neural network on the Pucci dataset and "
                    "predict deltaTm for single point mutations.")
    parser.add_argument("--eval-dev", action="store_true",
                        help="train on the train split and report dev metrics")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()

    torch.set_num_threads(max(1, args.threads))

    print("Loading PDB structures (sequences, geometry, SASA) ...")
    library = load_pdb_library(PDB_DIR)
    print(f"  parsed {len(library)} structures")

    train_df = load_split(TRAIN_CSV)
    dev_df = load_split(DEV_CSV)
    test_df = load_split(TEST_CSV)
    print(f"  train={len(train_df)} dev={len(dev_df)} test={len(test_df)}")

    seeds = tuple(range(args.seeds))

    if args.eval_dev:
        print("\n=== dev evaluation (fit on the train split only) ===")
        tm_lookup = make_tm_lookup([train_df])
        res = fit_and_predict(train_df, {"dev": dev_df}, library, tm_lookup,
                              seeds=seeds, epochs=args.epochs)
        report("dev", pd.to_numeric(dev_df[COL_TARGET], errors="coerce").values,
               res["dev"])

    print("\n=== final model (fit on train + dev) ===")
    fit_df = pd.concat([train_df, dev_df], ignore_index=True)
    tm_lookup = make_tm_lookup([train_df, dev_df])
    res = fit_and_predict(fit_df, {"test": test_df}, library, tm_lookup,
                          seeds=seeds, epochs=args.epochs)

    pred = np.asarray(res["test"], dtype=float)
    os.makedirs(OUT_DIR, exist_ok=True)
    out = pd.DataFrame({"deltaTm": pred})
    out.to_csv(OUT_FILE, index=False)
    print(f"\nSaved {len(out)} predictions to {OUT_FILE}")
    print(out["deltaTm"].describe().to_string())


if __name__ == "__main__":
    main()
