"""
Property prediction model for HIV activity.

The script trains a molecular property prediction model from the HIV dataset
provided in benchmark/datasets/hiv/ and writes test-set predictions to
pred_results/hiv_test_pred.csv.

Features used:
  * A pure-Python SMILES parser with Morgan-style circular fingerprints
    (radius 3, 4096 hashed bits).
  * Physicochemical / graph descriptors computed from the molecular graph.
  * Character n-gram TF-IDF features of SMILES strings.

Models used:
  * HistGradientBoostingClassifier on selected fingerprints + descriptors.
  * LogisticRegression on character n-gram TF-IDF features.
The final prediction is a probability ensemble of the two models, converted to
binary HIV activity labels (and activity categories) using a tuned threshold.
"""

import os

# Keep joblib/OMP single-threaded.  This avoids helper-process/pipe creation
# issues in restricted sandboxes and makes runs deterministic.
os.environ["LOKY_MAX_CPU_COUNT"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import re
import sys
import time
import warnings
from collections import Counter, deque
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_selection import SelectKBest, chi2
from sklearn.linear_model import LogisticRegression

warnings.filterwarnings("ignore")

# ---------------------------------------------------------------------------
# Pure-Python SMILES parser and molecular feature extraction
# ---------------------------------------------------------------------------

ATOMIC_NUM = {
    "H": 1, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9, "Si": 14, "P": 15,
    "S": 16, "Cl": 17, "Br": 35, "I": 53, "Na": 11, "K": 19, "Ca": 20,
    "Mg": 12, "Fe": 26, "Zn": 30, "Cu": 29, "Mn": 25, "Se": 34, "As": 33,
    "Sn": 50, "Pt": 78, "Au": 79, "Hg": 80, "Li": 3, "Al": 13, "Ba": 56,
    "Bi": 83, "Ag": 47, "Co": 27, "Ni": 28, "Cr": 24, "Cd": 48, "Sr": 38,
    "Cs": 55, "Rb": 37, "Ti": 22, "V": 23, "U": 92, "Gd": 64, "Tl": 81,
    "Pb": 82, "Tc": 43, "Ru": 44, "Rh": 45, "Pd": 46, "Ir": 77, "Os": 76,
    "Re": 75, "W": 74, "Ta": 73, "Mo": 42, "Zr": 40, "Y": 39, "Sb": 51,
    "Te": 52, "Xe": 54, "Kr": 36, "Ar": 18, "Ne": 10, "He": 2,
}

ATOMIC_W = {
    "H": 1.008, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999,
    "F": 18.998, "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45,
    "Br": 79.904, "I": 126.904, "Na": 22.99, "K": 39.098, "Ca": 40.078,
    "Mg": 24.305, "Fe": 55.845, "Zn": 65.38, "Cu": 63.546, "Mn": 54.938,
    "Se": 78.971, "As": 74.922, "Sn": 118.71, "Pt": 195.084, "Au": 196.967,
    "Hg": 200.59, "Li": 6.94, "Al": 26.982, "Ba": 137.327, "Bi": 208.98,
    "Ag": 107.868, "Co": 58.933, "Ni": 58.693, "Cr": 51.996, "Cd": 112.414,
    "Sr": 87.62, "Cs": 132.905, "Rb": 85.468, "Ti": 47.867, "V": 50.942,
    "U": 238.029, "Pb": 207.2, "Tl": 204.38, "Pd": 106.42, "Ru": 101.07,
    "Rh": 102.906, "Ir": 192.217, "Os": 190.23, "Re": 186.207, "W": 183.84,
    "Ta": 180.948, "Mo": 95.95, "Zr": 91.224, "Y": 88.906, "Sb": 121.76,
    "Te": 127.6,
}

AROM_MAP = {"b": "B", "c": "C", "n": "N", "o": "O", "p": "P", "s": "S",
            "se": "Se", "as": "As", "te": "Te"}

BOND_CODE = {1.0: 1, 2.0: 2, 3.0: 3, 1.5: 4, 4.0: 5}


def mix64(x):
    x &= 0xFFFFFFFFFFFFFFFF
    x ^= x >> 30
    x = (x * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    x ^= x >> 27
    x = (x * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    x ^= x >> 31
    return x


def parse_smiles(smiles):
    """Parse a SMILES string into atom tuples and an adjacency list."""
    atoms = []  # (element, aromatic, formal_charge, explicit_h)
    adj = []    # list of list of (neighbor_idx, bond_order)
    cur = None
    pending = None
    branch_stack = []
    ring_open = {}
    i = 0
    n = len(smiles)

    def add_atom(elem, arom, charge=0, hcount=0):
        nonlocal cur, pending
        idx = len(atoms)
        atoms.append((elem, arom, charge, hcount))
        adj.append([])
        if cur is not None:
            if pending is not None:
                bo = pending
            elif arom and atoms[cur][1]:
                bo = 1.5
            else:
                bo = 1.0
            adj[cur].append((idx, bo))
            adj[idx].append((cur, bo))
        cur = idx
        pending = None
        return idx

    while i < n:
        c = smiles[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c == "(":
            branch_stack.append(cur)
            i += 1
            continue
        if c == ")":
            if branch_stack:
                cur = branch_stack.pop()
            i += 1
            continue
        if c == ".":
            cur = None
            pending = None
            i += 1
            continue
        if c == "-":
            pending = 1.0
            i += 1
            continue
        if c == "=":
            pending = 2.0
            i += 1
            continue
        if c == "#":
            pending = 3.0
            i += 1
            continue
        if c == "$":
            pending = 4.0
            i += 1
            continue
        if c == ":":
            pending = 1.5
            i += 1
            continue
        if c in "/\\":
            if pending is None:
                pending = 1.0
            i += 1
            continue
        if c.isdigit() or c == "%":
            if c == "%" and i + 2 < n and smiles[i + 1:i + 3].isdigit():
                rnum = int(smiles[i + 1:i + 3])
                i += 3
            else:
                rnum = int(c)
                i += 1
            if cur is None:
                continue
            if rnum in ring_open:
                other, b0 = ring_open.pop(rnum)
                if pending is not None:
                    bo = pending
                elif b0 is not None:
                    bo = b0
                elif atoms[cur][1] and atoms[other][1]:
                    bo = 1.5
                else:
                    bo = 1.0
                adj[cur].append((other, bo))
                adj[other].append((cur, bo))
                pending = None
            else:
                ring_open[rnum] = (cur, pending)
                pending = None
            continue

        elem = None
        arom = False
        charge = 0
        hcount = 0
        if c == "[":
            j = smiles.find("]", i + 1)
            if j == -1:
                j = n
            tok = smiles[i + 1:j]
            i = j + 1
            m = re.match(r"^(\d*)(\*|[A-Za-z][a-z]?)(.*)$", tok)
            if not m:
                continue
            sym, rest = m.group(2), m.group(3)
            if sym == "*":
                elem = "C"
                arom = False
            elif sym[0].islower():
                if len(sym) == 2 and sym in AROM_MAP:
                    elem = AROM_MAP[sym]
                    arom = True
                elif sym[0] in AROM_MAP:
                    elem = AROM_MAP[sym[0]]
                    arom = True
                    rest = sym[1:] + rest
                else:
                    elem = sym.capitalize()
            else:
                elem = sym
            hm = re.search(r"H(\d*)", rest)
            if hm:
                hcount = int(hm.group(1)) if hm.group(1) else 1
            cm = re.search(r"([+-])(\d*)", rest)
            if cm:
                sign = 1 if cm.group(1) == "+" else -1
                if cm.group(2):
                    charge = sign * int(cm.group(2))
                else:
                    charge = sign * max(1, rest.count(cm.group(1)))
            if "++" in rest:
                charge = 2
            if "--" in rest:
                charge = -2
        elif c.isalpha():
            if smiles[i:i + 2] in ("Cl", "Br", "Si"):
                elem = smiles[i:i + 2]
                i += 2
            elif c in AROM_MAP:
                elem = AROM_MAP[c]
                arom = True
                i += 1
            else:
                elem = c.upper()
                i += 1
        else:
            i += 1
            continue
        if elem is None:
            continue
        add_atom(elem, arom, charge, hcount)

    return atoms, adj


def ring_atoms_bonds(atoms, adj):
    """Find atoms in rings and number of ring bonds using bridge detection."""
    n = len(atoms)
    disc = [-1] * n
    low = [0] * n
    parent = [-1] * n
    bridges = set()
    timer = [0]

    for root in range(n):
        if disc[root] != -1:
            continue
        stack = [(root, 0)]
        disc[root] = low[root] = timer[0]
        timer[0] += 1
        while stack:
            u, it = stack[-1]
            if it < len(adj[u]):
                v, _bo = adj[u][it]
                stack[-1] = (u, it + 1)
                if disc[v] == -1:
                    parent[v] = u
                    disc[v] = low[v] = timer[0]
                    timer[0] += 1
                    stack.append((v, 0))
                elif v != parent[u]:
                    if disc[v] < low[u]:
                        low[u] = disc[v]
            else:
                stack.pop()
                if parent[u] != -1:
                    p = parent[u]
                    if low[u] < low[p]:
                        low[p] = low[u]
                    if low[u] > disc[p]:
                        bridges.add((min(u, p), max(u, p)))

    ring_atoms = [False] * n
    ring_bonds = 0
    for u in range(n):
        for v, _bo in adj[u]:
            if u < v and (u, v) not in bridges:
                ring_atoms[u] = True
                ring_atoms[v] = True
                ring_bonds += 1
    return ring_atoms, ring_bonds


def featurize_one(smiles, nbits=4096, radius=3):
    """Return (fingerprint vector, descriptor vector) for one SMILES."""
    try:
        atoms, adj = parse_smiles(smiles)
    except Exception:
        atoms, adj = [], []

    n = len(atoms)
    ring_atoms, ring_bonds = ring_atoms_bonds(atoms, adj)
    fp_counts = Counter()

    elem_counts = Counter()
    bond_type_counts = Counter()
    deg_counts = Counter()
    mw = 0.0
    total_h = 0
    charges = 0
    arom_atoms = 0
    hbd = 0
    hba = 0
    rot_bonds = 0
    ring_atom_count = 0

    for idx, (elem, arom, charge, hcount) in enumerate(atoms):
        elem_counts[elem] += 1
        deg = len(adj[idx])
        bsum = sum(bo for _, bo in adj[idx])

        # Estimate implicit hydrogens for common organic elements.
        if elem == "C" or elem == "B":
            implicit_h = max(0, int(round(4 + charge - bsum)))
        elif elem == "N":
            if arom:
                implicit_h = 0
            else:
                implicit_h = max(0, int(round(3 + charge - bsum)))
        elif elem == "O":
            implicit_h = max(0, int(round(2 + charge - bsum)))
        elif elem == "S":
            implicit_h = max(0, int(round(2 + charge - min(bsum, 2))))
        elif elem == "P":
            implicit_h = max(0, int(round(3 + charge - bsum)))
        else:
            implicit_h = 0

        total_h_i = hcount if hcount > 0 else implicit_h
        total_h += total_h_i
        mw += ATOMIC_W.get(elem, 12.0) + total_h_i * 1.008
        charges += charge
        if arom:
            arom_atoms += 1
        if ring_atoms[idx]:
            ring_atom_count += 1
        if elem in ("N", "O") and (total_h_i > 0):
            hbd += 1
        if elem in ("N", "O") and not (charge > 0 and elem == "N"):
            hba += 1
        deg_counts[deg] += 1

        z = ATOMIC_NUM.get(elem, 6)
        inv = mix64(
            (z * 1000003)
            ^ (int(arom) * 97)
            ^ (deg * 31)
            ^ (int(round(bsum * 2)) * 7)
            ^ ((charge + 5) * 101)
            ^ (int(ring_atoms[idx]) * 17)
            ^ ((hcount + total_h_i) * 13)
        )
        cur_inv = {idx: inv}
        for r in range(radius + 1):
            for _a, v in cur_inv.items():
                fp_counts[(r, v)] += 1
            if r == radius:
                break
            nxt = {}
            for a, v in cur_inv.items():
                pairs = []
                for b, bo in adj[a]:
                    bc = BOND_CODE.get(bo, BOND_CODE.get(round(bo, 1), 1))
                    pairs.append((bc, cur_inv.get(b, 0)))
                pairs.sort()
                h = v
                for bc, bv in pairs:
                    h = mix64(h ^ (bc * 0x9E3779B97F4A7C15)
                              ^ mix64(bv + 0x85EBCA6B))
                nxt[a] = h
            cur_inv = nxt

    for u in range(n):
        for v, bo in adj[u]:
            if u < v:
                bond_type_counts[bo] += 1
                if (bo == 1.0 and not (ring_atoms[u] and ring_atoms[v])
                        and len(adj[u]) > 1 and len(adj[v]) > 1):
                    rot_bonds += 1

    n_components = 0
    seen = [False] * n
    for s in range(n):
        if not seen[s]:
            n_components += 1
            dq = deque([s])
            seen[s] = True
            while dq:
                u = dq.popleft()
                for v, _ in adj[u]:
                    if not seen[v]:
                        seen[v] = True
                        dq.append(v)

    n_heavy = n
    n_bonds = sum(bond_type_counts.values())
    n_rings = max(0, n_bonds - n_heavy + n_components) if n_heavy > 0 else 0

    # Approximate topological polar surface area (Ertl-like fragments).
    tpsa = 0.0
    for idx, (elem, arom, charge, hcount) in enumerate(atoms):
        deg = len(adj[idx])
        bsum = sum(bo for _, bo in adj[idx])
        if elem == "O":
            if hcount > 0 or (deg == 1 and bsum <= 1.0):
                tpsa += 20.23
            elif arom:
                tpsa += 13.14
            else:
                tpsa += 9.23 if deg == 2 else 12.0
        elif elem == "N":
            if arom:
                tpsa += 12.89 if hcount == 0 else 15.79
            elif charge > 0:
                tpsa += 27.64
            elif bsum == 3.0:
                tpsa += 12.36
            elif hcount > 0 or deg == 1:
                tpsa += 26.02
            else:
                tpsa += 12.03

    # Simple lipophilicity proxy.
    logp_proxy = 0.0
    for e, cnt in elem_counts.items():
        w = {"C": 0.5, "N": -1.0, "O": -1.0, "S": 0.3, "P": -0.5,
             "F": 0.3, "Cl": 0.8, "Br": 1.0, "I": 1.2, "H": 0.0}.get(e, 0.0)
        logp_proxy += cnt * w
    logp_proxy += 0.1 * ring_atom_count - 0.2 * hbd - 0.1 * hba + 0.2 * arom_atoms

    denom = max(n_heavy, 1)
    desc = [
        n_heavy, total_h, n_bonds, n_rings, ring_atom_count, ring_bonds,
        arom_atoms, n_heavy - arom_atoms,
        hbd, hba, rot_bonds, charges, mw, tpsa, logp_proxy,
        n_components,
        elem_counts.get("C", 0), elem_counts.get("N", 0),
        elem_counts.get("O", 0), elem_counts.get("S", 0),
        elem_counts.get("P", 0), elem_counts.get("F", 0),
        elem_counts.get("Cl", 0), elem_counts.get("Br", 0),
        elem_counts.get("I", 0), elem_counts.get("B", 0),
        elem_counts.get("Si", 0),
        bond_type_counts.get(1.0, 0), bond_type_counts.get(2.0, 0),
        bond_type_counts.get(3.0, 0), bond_type_counts.get(1.5, 0),
        bond_type_counts.get(4.0, 0),
        deg_counts.get(0, 0), deg_counts.get(1, 0), deg_counts.get(2, 0),
        deg_counts.get(3, 0), deg_counts.get(4, 0), deg_counts.get(5, 0),
        deg_counts.get(6, 0),
        arom_atoms / denom, ring_atom_count / denom,
        (elem_counts.get("N", 0) + elem_counts.get("O", 0)) / denom,
        mw / denom, hbd / denom, rot_bonds / denom,
        n_rings / denom, logp_proxy / denom,
        n_bonds + n_heavy, n_heavy * n_heavy,
    ]

    fp = np.zeros(nbits, dtype=np.float32)
    for (_r, v), cnt in fp_counts.items():
        fp[v % nbits] += cnt
        fp[(v >> 23) % nbits] += 0.5

    return fp, np.asarray(desc, dtype=np.float32)


def featurize_smiles_list(smiles_list, nbits=4096, radius=3):
    n_desc = len(featurize_one("C", nbits=nbits, radius=radius)[1])
    F = np.zeros((len(smiles_list), nbits), dtype=np.float32)
    D = np.zeros((len(smiles_list), n_desc), dtype=np.float32)
    for i, s in enumerate(smiles_list):
        fp, d = featurize_one(s, nbits=nbits, radius=radius)
        F[i] = fp
        D[i] = d
    return F, D


# ---------------------------------------------------------------------------
# Main training / prediction pipeline
# ---------------------------------------------------------------------------

def find_data_dir(base_dir: Path) -> Path:
    candidates = [
        base_dir / "benchmark" / "datasets" / "hiv",
        base_dir / "benchmark" / "datasets" / "hiv" / "hiv",
        Path.cwd() / "benchmark" / "datasets" / "hiv",
        Path.cwd() / "benchmark" / "datasets" / "hiv" / "hiv",
    ]
    for cand in candidates:
        if (cand / "HIV_train.csv").exists():
            return cand
    raise FileNotFoundError("Could not locate benchmark/datasets/hiv/HIV_train.csv")


def main():
    t0 = time.time()
    base_dir = Path(__file__).resolve().parent
    data_dir = find_data_dir(base_dir)

    train_df = pd.read_csv(data_dir / "HIV_train.csv")
    dev_df = pd.read_csv(data_dir / "HIV_dev.csv")
    test_df = pd.read_csv(data_dir / "HIV_test.csv")

    # Use all available labelled train + dev data for the final model.
    fit_df = pd.concat([train_df, dev_df], ignore_index=True)
    y_fit = fit_df["HIV_active"].astype(int).to_numpy()
    print(f"Training molecules: {len(fit_df)} "
          f"(active: {int(y_fit.sum())}); test molecules: {len(test_df)}")

    print("Extracting molecular fingerprints and descriptors...")
    F_fit, D_fit = featurize_smiles_list(fit_df["smiles"].astype(str).tolist())
    F_test, D_test = featurize_smiles_list(test_df["smiles"].astype(str).tolist())

    # --- Model 1: HistGradientBoosting on selected fingerprints + descriptors
    print("Training gradient boosting model...")
    X_fit_fp = np.log1p(F_fit)
    X_test_fp = np.log1p(F_test)
    selector = SelectKBest(chi2, k=1200).fit(X_fit_fp, y_fit)
    X_fit = np.hstack([selector.transform(X_fit_fp), D_fit])
    X_test = np.hstack([selector.transform(X_test_fp), D_test])

    hgb = HistGradientBoostingClassifier(
        max_iter=250,
        learning_rate=0.08,
        max_leaf_nodes=31,
        l2_regularization=1.0,
        max_bins=255,
        random_state=42,
        early_stopping=False,
    )
    hgb.fit(X_fit, y_fit)
    p_hgb = hgb.predict_proba(X_test)[:, 1]

    # --- Model 2: Logistic Regression on SMILES character n-grams
    print("Training character n-gram model...")
    vectorizer = TfidfVectorizer(
        analyzer="char",
        ngram_range=(2, 5),
        min_df=3,
        max_features=50000,
        sublinear_tf=True,
    )
    X_fit_ng = vectorizer.fit_transform(fit_df["smiles"].astype(str))
    X_test_ng = vectorizer.transform(test_df["smiles"].astype(str))
    lr = LogisticRegression(
        C=1.0,
        class_weight="balanced",
        max_iter=1000,
        solver="liblinear",
    )
    lr.fit(X_fit_ng, y_fit)
    p_ng = lr.predict_proba(X_test_ng)[:, 1]

    # --- Weighted probability ensemble and label decoding
    prob = 0.3 * p_ng + 0.7 * p_hgb
    threshold = 0.27
    pred_active = (prob > threshold).astype(int)
    pred_activity = np.where(pred_active == 1, "CM", "CI")

    out_df = pd.DataFrame({
        "smiles": test_df["smiles"].astype(str).to_numpy(),
        "activity": pred_activity,
        "HIV_active": pred_active,
    })

    out_dir = base_dir / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "hiv_test_pred.csv"
    out_df.to_csv(out_path, index=False)

    print(f"Predicted active molecules: {int(pred_active.sum())} / {len(out_df)} "
          f"({100.0 * pred_active.mean():.2f}%)")
    print(f"Saved predictions to: {out_path}")
    print(f"Elapsed time: {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
