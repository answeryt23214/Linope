"""Multitask neural model for ClinTox FDA-approval and toxicity prediction.

The program parses the SMILES strings itself (no RDKit dependency), builds
descriptor and molecular-fingerprint features, trains a shared-trunk multitask
wide-and-deep neural network with cross-validation, and writes probabilities
for the two positive labels to pred_results/clintox_test_pred.csv.
"""

import math
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from scipy.optimize import minimize
from sklearn.metrics import average_precision_score, log_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold


ATOMIC_NUM = {
    "H": 1, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9, "Ne": 10,
    "Na": 11, "Mg": 12, "Al": 13, "Si": 14, "P": 15, "S": 16, "Cl": 17,
    "Ar": 18, "K": 19, "Ca": 20, "Sc": 21, "Ti": 22, "V": 23, "Cr": 24,
    "Mn": 25, "Fe": 26, "Co": 27, "Ni": 28, "Cu": 29, "Zn": 30, "Ga": 31,
    "Ge": 32, "As": 33, "Se": 34, "Br": 35, "Kr": 36, "Rb": 37, "Sr": 38,
    "Y": 39, "Zr": 40, "Nb": 41, "Mo": 42, "Tc": 43, "Ru": 44, "Rh": 45,
    "Pd": 46, "Ag": 47, "Cd": 48, "In": 49, "Sn": 50, "Sb": 51, "Te": 52,
    "I": 53, "Xe": 54, "Cs": 55, "Ba": 56, "La": 57, "Ce": 58, "Pr": 59,
    "Nd": 60, "Pm": 61, "Sm": 62, "Eu": 63, "Gd": 64, "Tb": 65, "Dy": 66,
    "Ho": 67, "Er": 68, "Tm": 69, "Yb": 70, "Lu": 71, "Hf": 72, "Ta": 73,
    "W": 74, "Re": 75, "Os": 76, "Ir": 77, "Pt": 78, "Au": 79, "Hg": 80,
    "Tl": 81, "Pb": 82, "Bi": 83, "Po": 84, "At": 85, "Rn": 86, "Fr": 87,
    "Ra": 88, "Ac": 89, "Th": 90, "Pa": 91, "U": 92,
}
MASS = {
    "H": 1.008, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999,
    "F": 18.998, "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45,
    "Br": 79.904, "I": 126.904, "Na": 22.99, "Mg": 24.305, "K": 39.098,
    "Ca": 40.078, "Fe": 55.845, "Zn": 65.38, "Se": 78.971, "As": 74.922,
}
VALENCES = {
    "B": (3,), "C": (4,), "N": (3, 5), "O": (2,), "P": (3, 5),
    "S": (2, 4, 6), "F": (1,), "Cl": (1,), "Br": (1,), "I": (1,),
    "H": (1,), "Si": (4,),
}


def _mix(*vals):
    h = 2166136261
    for v in vals:
        if isinstance(v, (tuple, list)):
            for x in v:
                h = ((h ^ (int(x) & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
        else:
            h = ((h ^ (int(v) & 0xFFFFFFFF)) * 16777619) & 0xFFFFFFFF
    return h & 0xFFFFFFFF


def _parse_bracket(token):
    inner = token[1:-1]
    isotope = 0
    m = re.match(r"(\d+)(.*)", inner)
    if m:
        isotope = int(m.group(1))
        inner = m.group(2)
    m = re.match(r"([A-Z][a-z]?|[a-z]{1,2})(.*)", inner)
    if not m:
        return {"symbol": "C", "aromatic": False, "charge": 0, "h": 0,
                "bracket": True, "isotope": isotope}
    raw_sym, rest = m.group(1), m.group(2)
    aromatic = raw_sym.islower()
    if aromatic:
        if raw_sym == "se":
            symbol = "Se"
        elif raw_sym == "as":
            symbol = "As"
        else:
            symbol = raw_sym.upper()
    else:
        symbol = raw_sym
    rest = re.sub(r"^@(?:@|TH\d|AL\d|SP\d|TB\d|OH\d)?", "", rest)
    h = 0
    m = re.match(r"H(\d*)", rest)
    if m:
        h = int(m.group(1)) if m.group(1) else 1
        rest = rest[m.end():]
    charge = 0
    pos = rest.find("+")
    neg = rest.find("-")
    if pos != -1 and (neg == -1 or pos < neg):
        tail = rest[pos:]
        m = re.match(r"\++(\d*)", tail)
        if m:
            charge = int(m.group(1)) if m.group(1) else len(
                m.group(0).rstrip("0123456789"))
    elif neg != -1:
        tail = rest[neg:]
        m = re.match(r"-+(\d*)", tail)
        if m:
            charge = -(int(m.group(1)) if m.group(1) else len(
                m.group(0).rstrip("0123456789")))
    return {"symbol": symbol, "aromatic": aromatic, "charge": charge,
            "h": h, "bracket": True, "isotope": isotope}


def parse_smiles(smiles):
    atoms = []
    adj = []
    bonds = []

    def add_atom(atom):
        idx = len(atoms)
        atom = dict(atom)
        atom.setdefault("charge", 0)
        atom.setdefault("isotope", 0)
        atom.setdefault("h", None)
        atom.setdefault("bracket", False)
        atoms.append(atom)
        adj.append([])
        return idx

    def add_bond(a, b, order):
        if a is None or b is None or a == b:
            return
        bi = len(bonds)
        bonds.append([a, b, order])
        adj[a].append((b, bi))
        adj[b].append((a, bi))

    def default_order(a, b):
        if atoms[a]["aromatic"] and atoms[b]["aromatic"]:
            return 1.5
        return 1.0

    i = 0
    n = len(smiles)
    prev = None
    branch_stack = []
    ring_open = {}
    pending = None
    while i < n:
        ch = smiles[i]
        if ch == "[":
            j = smiles.find("]", i + 1)
            if j == -1:
                j = n - 1
            atom = _parse_bracket(smiles[i:j + 1])
            idx = add_atom(atom)
            if prev is not None:
                order = pending if pending is not None else default_order(prev, idx)
                add_bond(prev, idx, order)
            prev = idx
            pending = None
            i = j + 1
        elif ch in "-=#:$/\\":
            if ch == "-":
                pending = 1.0
            elif ch == "=":
                pending = 2.0
            elif ch == "#":
                pending = 3.0
            elif ch == ":":
                pending = 1.5
            else:
                pending = 1.0
            i += 1
        elif ch == "(":
            branch_stack.append(prev)
            i += 1
        elif ch == ")":
            if branch_stack:
                prev = branch_stack.pop()
            pending = None
            i += 1
        elif ch == ".":
            prev = None
            pending = None
            i += 1
        elif ch == "%" or (ch.isdigit() and prev is not None) or (
                ch.isdigit() and prev is None and ch == "0"):
            if ch == "%":
                num = int(smiles[i + 1:i + 3])
                i += 3
            else:
                num = int(ch)
                i += 1
            if num in ring_open:
                a, stored = ring_open.pop(num)
                if prev is not None:
                    order = pending if pending is not None else (
                        stored if stored is not None else default_order(a, prev))
                    add_bond(a, prev, order)
            else:
                ring_open[num] = (prev, pending)
            pending = None
        else:
            if i + 1 < n and smiles[i:i + 2] in ("Cl", "Br"):
                sym_raw = smiles[i:i + 2]
                i += 2
                aromatic = False
            elif i + 1 < n and smiles[i:i + 2] in ("se", "as"):
                sym_raw = smiles[i:i + 2]
                i += 2
                aromatic = True
            else:
                sym_raw = ch
                i += 1
                aromatic = ch.islower()
            symbol = sym_raw.capitalize() if aromatic else sym_raw
            atom = {"symbol": symbol, "aromatic": aromatic, "charge": 0,
                    "h": None, "bracket": False, "isotope": 0}
            idx = add_atom(atom)
            if prev is not None:
                order = pending if pending is not None else default_order(prev, idx)
                add_bond(prev, idx, order)
            prev = idx
            pending = None

    for idx, a in enumerate(atoms):
        if a["bracket"]:
            if a["h"] is None:
                a["h"] = 0
            continue
        bsum = sum(bonds[bi][2] for _, bi in adj[idx])
        if a["aromatic"]:
            if a["symbol"] == "C":
                a["h"] = max(0, 4 - int(round(bsum)))
            elif a["symbol"] == "B":
                a["h"] = max(0, 3 - int(round(bsum)))
            else:
                a["h"] = 0
        else:
            vals = VALENCES.get(a["symbol"], ())
            if vals:
                target = None
                for v in vals:
                    if v + 0.01 >= bsum:
                        target = v
                        break
                if target is None:
                    target = vals[-1]
                a["h"] = max(0, int(round(target - bsum)))
                if a["charge"] > 0:
                    a["h"] = max(0, a["h"] - a["charge"])
                elif a["charge"] < 0:
                    a["h"] = max(0, a["h"] + a["charge"])
            else:
                a["h"] = 0
    return atoms, bonds, adj


def analyze_mol(atoms, bonds, adj):
    n = len(atoms)
    comp = [-1] * n
    ncomp = 0
    for s in range(n):
        if comp[s] != -1:
            continue
        stack = [s]
        comp[s] = ncomp
        while stack:
            v = stack.pop()
            for u, _ in adj[v]:
                if comp[u] == -1:
                    comp[u] = ncomp
                    stack.append(u)
        ncomp += 1

    sys.setrecursionlimit(10000)
    tin = [-1] * n
    low = [0] * n
    timer = 0
    bridges = set()
    is_ring_bond = [False] * len(bonds)

    def dfs(v, pe):
        nonlocal timer
        tin[v] = low[v] = timer
        timer += 1
        for u, bi in adj[v]:
            if bi == pe:
                continue
            if tin[u] != -1:
                low[v] = min(low[v], tin[u])
            else:
                dfs(u, bi)
                low[v] = min(low[v], low[u])
                if low[u] > tin[v]:
                    bridges.add(bi)

    for s in range(n):
        if tin[s] == -1:
            dfs(s, -1)
    for bi in range(len(bonds)):
        if bi not in bridges:
            is_ring_bond[bi] = True
    ring_atom = [False] * n
    for bi, (a, b, _) in enumerate(bonds):
        if is_ring_bond[bi]:
            ring_atom[a] = True
            ring_atom[b] = True
    return {
        "comp": comp, "ncomp": ncomp, "is_ring_bond": is_ring_bond,
        "ring_atom": ring_atom, "degree": [len(adj[i]) for i in range(n)],
    }


def circular_fp(atoms, bonds, adj, info, n_fp=4096, radius=3):
    n = len(atoms)
    fp = np.zeros(n_fp, dtype=np.float32)
    if n == 0:
        return fp
    inv = []
    for i, a in enumerate(atoms):
        inv.append(_mix(
            ATOMIC_NUM.get(a["symbol"], 0), info["degree"][i],
            a["h"] or 0, a["charge"] + 8, int(a["aromatic"]),
            int(info["ring_atom"][i]), a.get("isotope", 0)))
    for r in range(radius + 1):
        for v in range(n):
            fp[_mix(inv[v], r, 17) % n_fp] += 1.0
        if r == radius:
            break
        new_inv = [0] * n
        for v in range(n):
            nbrs = [(int(round(bonds[bi][2] * 2)), inv[u])
                    for u, bi in adj[v]]
            nbrs.sort()
            h = _mix(inv[v], len(nbrs), 31)
            for ob, ih in nbrs:
                h = _mix(h, ob, ih, 131)
            new_inv[v] = h
        inv = new_inv
    return fp


def path_fp(atoms, bonds, adj, info, n_fp=1024, max_len=4, max_paths=4000):
    n = len(atoms)
    fp = np.zeros(n_fp, dtype=np.float32)
    if n == 0:
        return fp
    labels = [
        _mix(ATOMIC_NUM.get(a["symbol"], 0), info["degree"][i],
             a["h"] or 0, a["charge"] + 8, int(a["aromatic"]),
             int(info["ring_atom"][i]))
        for i, a in enumerate(atoms)
    ]
    count = 0

    def dfs(v, depth, visited, h):
        nonlocal count
        if count >= max_paths:
            return
        for u, bi in adj[v]:
            if u in visited:
                continue
            order = int(round(bonds[bi][2] * 2))
            nh = _mix(h, order, labels[u], 53)
            count += 1
            fp[_mix(nh, depth + 1, 97) % n_fp] += 1.0
            if depth + 1 < max_len and count < max_paths:
                visited.add(u)
                dfs(u, depth + 1, visited, nh)
                visited.remove(u)

    for s in range(n):
        if count >= max_paths:
            break
        dfs(s, 0, {s}, labels[s])
    return fp


def char_fp(smiles, n_fp=2048, nmin=2, nmax=5):
    fp = np.zeros(n_fp, dtype=np.float32)
    s = smiles.replace("@", "").replace("/", "").replace("\\", "")
    L = len(s)
    for n in range(nmin, nmax + 1):
        if L < n:
            continue
        for i in range(L - n + 1):
            h = 2166136261
            for ch in s[i:i + n]:
                h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
            fp[h % n_fp] += 1.0
    return fp


def descriptors(atoms, bonds, adj, info, smiles):
    n = len(atoms)
    deg = info["degree"]
    ring_atom = info["ring_atom"]
    counts = defaultdict(int)
    for a in atoms:
        counts[a["symbol"]] += 1
    nH = sum((a["h"] or 0) for a in atoms)
    mw = sum(MASS.get(a["symbol"], 0.0) for a in atoms) + nH * MASS["H"]
    ar_atoms = sum(1 for a in atoms if a["aromatic"])
    ar_bonds = sum(1 for (_, _, o) in bonds if abs(o - 1.5) < 1e-6)
    ring_bonds = sum(1 for x in info["is_ring_bond"] if x)
    n_rings = max(0, len(bonds) - n + info["ncomp"])
    charges = [a["charge"] for a in atoms]
    pos_charge = sum(max(0, c) for c in charges)
    neg_charge = sum(max(0, -c) for c in charges)
    n_pos = sum(1 for c in charges if c > 0)
    n_neg = sum(1 for c in charges if c < 0)
    hbd = sum(1 for a in atoms if a["symbol"] in ("N", "O", "S")
              and (a["h"] or 0) > 0)
    hba = sum(1 for a in atoms if a["symbol"] in ("N", "O")
              and a["charge"] <= 0)
    rot = 0
    for bi, (a, b, o) in enumerate(bonds):
        if abs(o - 1.0) < 1e-6 and not info["is_ring_bond"][bi]:
            if deg[a] > 1 and deg[b] > 1:
                if atoms[a]["symbol"] != "H" and atoms[b]["symbol"] != "H":
                    rot += 1
    n_double = sum(1 for (_, _, o) in bonds if abs(o - 2.0) < 1e-6)
    n_triple = sum(1 for (_, _, o) in bonds if abs(o - 3.0) < 1e-6)
    n_single = sum(1 for (_, _, o) in bonds if abs(o - 1.0) < 1e-6)
    c_sp3 = c_sp2 = c_arom = 0
    for i, a in enumerate(atoms):
        if a["symbol"] != "C":
            continue
        if a["aromatic"]:
            c_arom += 1
        else:
            orders = [bonds[bi][2] for _, bi in adj[i]]
            if any(o > 1.0 for o in orders):
                c_sp2 += 1
            else:
                c_sp3 += 1
    tpsa = 0.0
    for i, a in enumerate(atoms):
        sym = a["symbol"]
        if sym not in ("N", "O", "S"):
            continue
        h = a["h"] or 0
        ar = a["aromatic"]
        if sym == "O":
            if a["charge"] < 0:
                tpsa += 23.0
            elif h > 0:
                tpsa += 20.2
            elif any(bonds[bi][2] >= 1.9 for _, bi in adj[i]):
                tpsa += 17.1
            elif ar:
                tpsa += 13.1
            else:
                tpsa += 9.2
        elif sym == "N":
            if ar:
                tpsa += 12.9 if h == 0 else 15.8
            elif a["charge"] > 0:
                tpsa += 27.6 if h == 0 else 24.0
            elif h == 0:
                tpsa += 3.2 if deg[i] <= 2 else 8.0
            else:
                tpsa += 12.0 + 6.0 * max(0, h - 1)
        else:
            tpsa += 8.0
    logp = 0.0
    for a in atoms:
        sym = a["symbol"]
        ar = a["aromatic"]
        if sym == "C":
            logp += 0.25 if ar else 0.45
        elif sym == "N":
            logp -= 0.8
        elif sym == "O":
            logp -= 0.7
        elif sym in ("S", "P"):
            logp += 0.2
        elif sym == "F":
            logp += 0.4
        elif sym == "Cl":
            logp += 0.7
        elif sym == "Br":
            logp += 0.9
        elif sym == "I":
            logp += 1.1
        else:
            logp -= 0.2
    logp -= 0.15 * pos_charge + 0.15 * neg_charge
    c_eq_o = s_eq_o = p_eq_o = c_eq_n = 0
    c_oh = ether = ester_o = amide = sulfonamide = nitro = nitrile = 0
    for bi, (a, b, o) in enumerate(bonds):
        sa, sb = atoms[a]["symbol"], atoms[b]["symbol"]
        if abs(o - 2.0) < 1e-6:
            if (sa == "C" and sb == "O") or (sa == "O" and sb == "C"):
                c_eq_o += 1
            if (sa == "C" and sb == "N") or (sa == "N" and sb == "C"):
                c_eq_n += 1
            if (sa == "S" and sb == "O") or (sa == "O" and sb == "S"):
                s_eq_o += 1
            if (sa == "P" and sb == "O") or (sa == "O" and sb == "P"):
                p_eq_o += 1
        if abs(o - 3.0) < 1e-6:
            if (sa == "C" and sb == "N") or (sa == "N" and sb == "C"):
                nitrile += 1
    nitro = sum(
        1 for i, a in enumerate(atoms) if a["symbol"] == "N"
        and sum(1 for u, _ in adj[i] if atoms[u]["symbol"] == "O") >= 2)
    for i, a in enumerate(atoms):
        if a["symbol"] == "O":
            if (a["h"] or 0) > 0:
                c_oh += 1
            else:
                single_nb = []
                carbonyl_c = []
                for u, bi in adj[i]:
                    o = bonds[bi][2]
                    if atoms[u]["symbol"] == "C" and abs(o - 2.0) > 1e-6:
                        single_nb.append(u)
                    if atoms[u]["symbol"] == "C":
                        if any(bonds[bj][2] >= 1.9 and atoms[v]["symbol"] == "O"
                               for v, bj in adj[u] if v != i):
                            carbonyl_c.append(u)
                if len(single_nb) >= 2 and not carbonyl_c:
                    ether += 1
                if carbonyl_c and len(single_nb) >= 1:
                    ester_o += 1
        if a["symbol"] == "N":
            has_carbonyl = False
            has_so2 = False
            for u, bi in adj[i]:
                o = bonds[bi][2]
                if atoms[u]["symbol"] == "C" and abs(o - 2.0) > 1e-6:
                    if any(bonds[bj][2] >= 1.9 and atoms[v]["symbol"] == "O"
                           for v, bj in adj[u] if v != i):
                        has_carbonyl = True
                if atoms[u]["symbol"] == "S":
                    if sum(1 for v, bj in adj[u]
                           if atoms[v]["symbol"] == "O"
                           and bonds[bj][2] >= 1.9) >= 2:
                        has_so2 = True
            if has_carbonyl:
                amide += 1
            if has_so2:
                sulfonamide += 1
    ar_adj = defaultdict(list)
    for bi, (a, b, o) in enumerate(bonds):
        if atoms[a]["aromatic"] and atoms[b]["aromatic"] and info["is_ring_bond"][bi]:
            ar_adj[a].append(b)
            ar_adj[b].append(a)
    ar_ring_systems = ar_ring_atoms = 0
    seen = set()
    for s in range(n):
        if s in seen or not atoms[s]["aromatic"] or not ring_atom[s]:
            continue
        stack = [s]
        seen.add(s)
        comp_atoms = []
        while stack:
            v = stack.pop()
            comp_atoms.append(v)
            for u in ar_adj[v]:
                if u not in seen:
                    seen.add(u)
                    stack.append(u)
        if len(comp_atoms) >= 3:
            ar_ring_systems += 1
            ar_ring_atoms += len(comp_atoms)
    ali_adj = defaultdict(list)
    for bi, (a, b, o) in enumerate(bonds):
        if info["is_ring_bond"][bi] and not (
                atoms[a]["aromatic"] and atoms[b]["aromatic"]):
            ali_adj[a].append(b)
            ali_adj[b].append(a)
    ali_ring_systems = 0
    seen = set()
    for s in range(n):
        if s in seen or not ring_atom[s] or atoms[s]["aromatic"]:
            continue
        stack = [s]
        seen.add(s)
        comp_atoms = []
        while stack:
            v = stack.pop()
            comp_atoms.append(v)
            for u in ali_adj[v]:
                if u not in seen:
                    seen.add(u)
                    stack.append(u)
        if len(comp_atoms) >= 3:
            ali_ring_systems += 1
    comp_sizes = defaultdict(int)
    for c in info["comp"]:
        comp_sizes[c] += 1
    max_comp = max(comp_sizes.values()) if comp_sizes else 0
    n_frags = info["ncomp"]
    n_chiral = smiles.count("@")
    n_branches = smiles.count("(")
    n_dots = smiles.count(".")

    def cnt(sym):
        return float(counts.get(sym, 0))

    feats = [
        n, nH, nH / max(1, n), n, mw, mw / 100.0,
        len(bonds), len(bonds) / max(1, n), n_rings, ring_bonds,
        sum(ring_atom) / max(1, n), ar_atoms, ar_atoms / max(1, n),
        ar_bonds, ar_ring_systems, ar_ring_atoms, ali_ring_systems,
        pos_charge, neg_charge, n_pos, n_neg, sum(abs(c) for c in charges),
        hbd, hba, hbd + hba, rot, n_double, n_triple, n_single,
        c_sp3, c_sp2, c_arom, c_sp3 / max(1, c_sp3 + c_sp2 + c_arom),
        (c_sp3 + c_sp2 + c_arom) / max(1, n),
        ar_atoms / max(1, n), tpsa, tpsa / 100.0, logp, logp / 5.0,
        c_eq_o, s_eq_o, p_eq_o, c_eq_n, c_oh, ether, ester_o, amide,
        sulfonamide, nitro, nitrile,
        max_comp, max_comp / max(1, n), n_frags, int(n_frags > 1),
        n_chiral, n_branches, n_dots, len(smiles),
        len(smiles) / max(1, n), len(smiles) - n,
        cnt("C") / max(1, n), cnt("N") / max(1, n), cnt("O") / max(1, n),
        cnt("S") / max(1, n), cnt("P") / max(1, n), cnt("F") / max(1, n),
        cnt("Cl") / max(1, n), cnt("Br") / max(1, n), cnt("I") / max(1, n),
        cnt("B") / max(1, n),
        cnt("N"), cnt("O"), cnt("S"), cnt("P"), cnt("F"), cnt("Cl"),
        cnt("Br"), cnt("I"), cnt("B"),
        (cnt("N") + cnt("O")) / max(1, n),
        (cnt("F") + cnt("Cl") + cnt("Br") + cnt("I")) / max(1, n),
    ]
    return np.asarray(feats, dtype=np.float32)


def featurize_one(smiles):
    atoms, bonds, adj = parse_smiles(smiles)
    info = analyze_mol(atoms, bonds, adj)
    return (
        descriptors(atoms, bonds, adj, info, smiles),
        circular_fp(atoms, bonds, adj, info),
        char_fp(smiles),
        path_fp(atoms, bonds, adj, info),
    )


def featurize_dataset(smiles_list):
    ds, cs, hs, ps = [], [], [], []
    for smiles in smiles_list:
        d, c, h, p = featurize_one(smiles)
        ds.append(d)
        cs.append(c)
        hs.append(h)
        ps.append(p)
    return (
        np.vstack(ds).astype(np.float32),
        np.vstack(cs).astype(np.float32),
        np.vstack(hs).astype(np.float32),
        np.vstack(ps).astype(np.float32),
    )


def _l2_rows(a):
    norm = np.linalg.norm(a, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    return a / norm


def build_features(D, C, H, P, stats=None):
    d = np.arcsinh(D)
    if stats is None:
        mean = d.mean(axis=0)
        std = d.std(axis=0)
        std[std < 1e-6] = 1.0
        stats = (mean, std)
    else:
        mean, std = stats
    d = np.clip((d - mean) / std, -5.0, 5.0) / math.sqrt(max(1, D.shape[1]))
    c = _l2_rows(np.log1p(C))
    h = _l2_rows(np.log1p(H))
    p = _l2_rows(np.log1p(P))
    X = np.hstack([d, c, h, p]).astype(np.float32)
    return X, stats


class MultiTaskWideDeep(nn.Module):
    """Shared descriptor trunk with wide linear and deep nonlinear task heads."""

    def __init__(self, d_in, deep_dim, hidden=(32, 16), dropout=0.4,
                 deep_scale=0.2, n_tasks=2):
        super().__init__()
        self.deep_dim = deep_dim
        self.deep_scale = deep_scale
        self.n_tasks = n_tasks
        layers = []
        prev = deep_dim
        for hsz in hidden:
            layers.extend([
                nn.Linear(prev, hsz),
                nn.BatchNorm1d(hsz),
                nn.GELU(),
                nn.Dropout(dropout),
            ])
            prev = hsz
        self.trunk = nn.Sequential(*layers)
        self.deep_heads = nn.ModuleList([
            nn.Sequential(nn.Dropout(dropout * 0.5), nn.Linear(prev, 1))
            for _ in range(n_tasks)
        ])
        self.wide_heads = nn.ModuleList([
            nn.Linear(d_in, 1) for _ in range(n_tasks)
        ])

    def forward(self, x):
        z = self.trunk(x[:, :self.deep_dim])
        outs = []
        for t in range(self.n_tasks):
            out = self.wide_heads[t](x) + self.deep_scale * self.deep_heads[t](z)
            outs.append(out)
        return torch.cat(outs, dim=1)


def _sigmoid_np(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def train_multitask_model(Xtr, ytr, Xva, yva, Xte, seed=0,
                          epochs=120, patience=35, eval_every=2,
                          batch_size=64, lr=1e-3, weight_decay=2e-2):
    torch.manual_seed(seed)
    np.random.seed(seed)
    d_in = Xtr.shape[1]
    deep_dim = 81
    model = MultiTaskWideDeep(d_in, deep_dim=deep_dim)
    opt = torch.optim.AdamW(model.parameters(), lr=lr,
                            weight_decay=weight_decay)
    Xt = torch.from_numpy(Xtr)
    yt = torch.from_numpy(ytr.astype(np.float32))
    Xv = torch.from_numpy(Xva)
    Xe = torch.from_numpy(Xte)
    n = len(Xt)
    best_metric = -1.0
    best_epoch = 0
    last_improve = 0
    best_state = None
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(n)
        for start in range(0, n, batch_size):
            idx = perm[start:start + batch_size]
            opt.zero_grad()
            logits = model(Xt[idx])
            loss = F.binary_cross_entropy_with_logits(logits, yt[idx])
            loss.backward()
            opt.step()
        if (ep + 1) % eval_every == 0 or ep == epochs - 1:
            model.eval()
            with torch.no_grad():
                val_logits = model(Xv).numpy()
            probs = _sigmoid_np(val_logits)
            aucs = []
            for t in range(ytr.shape[1]):
                if len(np.unique(yva[:, t])) > 1:
                    aucs.append(roc_auc_score(yva[:, t], probs[:, t]))
                else:
                    aucs.append(0.5)
            metric = float(np.mean(aucs))
            if metric > best_metric:
                best_metric = metric
                best_epoch = ep + 1
                last_improve = ep + 1
                best_state = {
                    k: v.detach().clone() for k, v in model.state_dict().items()
                }
            if ep + 1 - last_improve >= patience:
                break
    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        val_logits = model(Xv).numpy()
        test_logits = model(Xe).numpy()
    return val_logits, test_logits, best_epoch


def fit_platt(logits, y):
    """Fit a tiny 1-D logistic calibration map and return (a, b)."""
    logits = np.asarray(logits, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)

    def objective(params):
        a, b = params
        z = a * logits + b
        loss = np.mean(np.logaddexp(0.0, z) - y * z)
        return loss + 1e-6 * (a * a + b * b)

    res = minimize(objective, np.array([1.0, 0.0]), method="BFGS")
    a, b = float(res.x[0]), float(res.x[1])
    if not np.isfinite(a) or a <= 1e-4:
        return 1.0, 0.0
    return a, b


def find_paths(root):
    train = root / "benchmark" / "datasets" / "clintox" / "clintox_train.csv"
    test = root / "benchmark" / "datasets" / "clintox" / "clintox_test.csv"
    if not train.exists() or not test.exists():
        cwd = Path.cwd()
        train = cwd / "benchmark" / "datasets" / "clintox" / "clintox_train.csv"
        test = cwd / "benchmark" / "datasets" / "clintox" / "clintox_test.csv"
    return train, test


def main():
    root = Path(__file__).resolve().parent
    train_path, test_path = find_paths(root)
    train_df = pd.read_csv(train_path)
    test_df = pd.read_csv(test_path)
    smiles_train = train_df["smiles"].astype(str).tolist()
    smiles_test = test_df["smiles"].astype(str).tolist()
    y = train_df[["FDA_APPROVED", "CT_TOX"]].values.astype(np.int64)

    threads = max(1, min(8, os.cpu_count() or 1))
    try:
        torch.set_num_threads(threads)
    except Exception:
        pass

    print("Featurizing molecular graphs from SMILES...", flush=True)
    Dtr, Ctr, Htr, Ptr = featurize_dataset(smiles_train)
    Dte, Cte, Hte, Pte = featurize_dataset(smiles_test)

    repeat_seeds = [42, 2024]
    n_splits = 5
    test_logits_models = []
    oof_logits_repeats = []
    all_best_epochs = []
    for repeat_seed in repeat_seeds:
        skf = StratifiedKFold(
            n_splits=n_splits, shuffle=True, random_state=repeat_seed)
        strat = y[:, 0] * 2 + y[:, 1]
        oof_logits = np.zeros((len(y), 2), dtype=np.float64)
        for fold, (trn, val) in enumerate(skf.split(y, strat)):
            Xtr, stats = build_features(
                Dtr[trn], Ctr[trn], Htr[trn], Ptr[trn], stats=None)
            Xva, _ = build_features(
                Dtr[val], Ctr[val], Htr[val], Ptr[val], stats=stats)
            Xte, _ = build_features(Dte, Cte, Hte, Pte, stats=stats)
            val_logits, test_logits, best_ep = train_multitask_model(
                Xtr, y[trn], Xva, y[val], Xte,
                seed=repeat_seed * 100 + fold)
            oof_logits[val] = val_logits
            test_logits_models.append(test_logits)
            all_best_epochs.append(best_ep)
            print(
                f"repeat={repeat_seed} fold={fold} best_epoch={best_ep}",
                flush=True)
        oof_probs = _sigmoid_np(oof_logits)
        print(
            f"OOF repeat={repeat_seed}: "
            f"FDA_AUC={roc_auc_score(y[:, 0], oof_probs[:, 0]):.4f} "
            f"CT_TOX_AUC={roc_auc_score(y[:, 1], oof_probs[:, 1]):.4f}",
            flush=True)
        oof_logits_repeats.append(oof_logits)

    # Platt-scale each task using out-of-fold logits from the trained folds.
    calibrators = []
    stacked_oof = np.vstack(oof_logits_repeats)
    stacked_y = np.tile(y, (len(repeat_seeds), 1))
    for t, name in enumerate(["FDA_APPROVED", "CT_TOX"]):
        a, b = fit_platt(stacked_oof[:, t], stacked_y[:, t])
        calibrators.append((a, b))
        cal_oof = _sigmoid_np(a * stacked_oof[:, t] + b)
        print(
            f"OOF calibrated {name}: "
            f"AUC={roc_auc_score(stacked_y[:, t], cal_oof):.4f} "
            f"AP={average_precision_score(stacked_y[:, t], cal_oof):.4f} "
            f"logloss={log_loss(stacked_y[:, t], cal_oof):.4f}",
            flush=True)

    test_probs = np.zeros((len(smiles_test), 2), dtype=np.float64)
    for logits in test_logits_models:
        for t in range(2):
            a, b = calibrators[t]
            test_probs[:, t] += _sigmoid_np(a * logits[:, t] + b)
    test_probs /= len(test_logits_models)
    test_probs = np.clip(test_probs, 1e-7, 1.0 - 1e-7)

    out_dir = root / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "clintox_test_pred.csv"
    out_df = pd.DataFrame({
        "smiles": smiles_test,
        "FDA_APPROVED": test_probs[:, 0],
        "CT_TOX": test_probs[:, 1],
    })
    out_df.to_csv(out_path, index=False, float_format="%.8f")
    print(
        f"Wrote {len(out_df)} test predictions to {out_path}\n"
        f"FDA_APPROVED mean probability: {test_probs[:, 0].mean():.4f}\n"
        f"CT_TOX mean probability: {test_probs[:, 1].mean():.4f}",
        flush=True)


if __name__ == "__main__":
    main()
