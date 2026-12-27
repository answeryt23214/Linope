#!/usr/bin/env python
"""Predict Drug-Induced Liver Injury (DILI) concern with ECFP fingerprints + SVM.

The script builds three task configurations from the DILI benchmark training data:
  - MCNC:   MC (rows 1-173) vs NC (rows 434-660)
  - MCLCNC: MC+LC (rows 1-433) vs NC (rows 434-660)
  - all:    MC+LC (rows 1-433) vs NC+sider (rows 434-923)

For each configuration a 5-fold stratified cross-validation grid search over
SVM hyperparameters (RBF kernel) is performed, and the best estimator is used
to predict the test SMILES.  Predictions are written to:
    pred_results/{data_conf}_SVM.csv
with columns: standardised_smiles,label
where label is 'DILI' or 'NoDILI'.

RDKit is used for ECFP (Morgan radius 2, 2048-bit) fingerprint generation when
available.  A small pure-Python SMILES/Morgan fingerprint fallback is included
so the program remains runnable in environments without RDKit.
"""

import os
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from sklearn.model_selection import GridSearchCV, StratifiedKFold
from sklearn.svm import SVC

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "dili"
OUT_DIR = BASE_DIR / "pred_results"

POSITIVE_LABELS = {"vMost-DILI-Concern", "vLess-DILI-Concern"}
NEGATIVE_LABELS = {"vNo-DILI-Concern", "sider_inactive"}

# Row ranges use 1-based positions inclusive and are converted to 0-based
# half-open slices below.
DATA_CONFIGS: Dict[str, Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]] = {
    # name: (positive row ranges, negative row ranges)
    "MCNC": ([(0, 173)], [(433, 660)]),
    "MCLCNC": ([(0, 433)], [(433, 660)]),
    "all": ([(0, 433)], [(433, 923)]),
}


# ---------------------------------------------------------------------------
# ECFP (Morgan fingerprint) generation
# ---------------------------------------------------------------------------
def _try_import_rdkit():
    try:
        from rdkit import Chem  # type: ignore
        from rdkit.Chem import rdFingerprintGenerator  # type: ignore

        return Chem, rdFingerprintGenerator
    except Exception:
        # Also support an optional workspace-local RDKit installation.
        local_rdkit = BASE_DIR / ".tmp_rdkit"
        if local_rdkit.is_dir() and str(local_rdkit) not in sys.path:
            sys.path.insert(0, str(local_rdkit))
            try:
                from rdkit import Chem  # type: ignore
                from rdkit.Chem import rdFingerprintGenerator  # type: ignore

                return Chem, rdFingerprintGenerator
            except Exception:
                pass
        return None, None


class _PurePythonFingerprinter:
    """Minimal SMILES parser and Morgan-like circular fingerprinter."""

    _ORGANIC = {
        "B": 5, "C": 6, "N": 7, "O": 8, "P": 15, "S": 16, "F": 9,
        "Cl": 17, "Br": 35, "I": 53,
    }
    _AROMATIC = {"b": 5, "c": 6, "n": 7, "o": 8, "p": 15, "s": 16}
    _VALENCE = {5: 3, 6: 4, 7: 3, 8: 2, 9: 1, 15: 3, 16: 2, 17: 1, 35: 1, 53: 1}

    def __init__(self, radius: int = 2, fp_size: int = 2048):
        self.radius = radius
        self.fp_size = fp_size

    @staticmethod
    def _mix(*values: int) -> int:
        h = 0x811C9DC5
        for value in values:
            v = int(value) & 0xFFFFFFFF
            for _ in range(4):
                h ^= v & 0xFF
                h = (h * 0x01000193) & 0xFFFFFFFF
                v >>= 8
        h ^= h >> 16
        h = (h * 0x85EBCA6B) & 0xFFFFFFFF
        h ^= h >> 13
        h = (h * 0xC2B2AE35) & 0xFFFFFFFF
        h ^= h >> 16
        return h

    def parse_smiles(self, smiles: str):
        atoms: List[dict] = []
        bonds: List[Tuple[int, int, int]] = []  # (u, v, bond order code)
        ring_open: Dict[int, Tuple[int, int]] = {}
        stack: List[int] = []
        current = None
        pending_bond = None
        i = 0
        n = len(smiles)

        def bond_code(char):
            if char == "=":
                return 2
            if char == "#":
                return 3
            if char == ":":
                return 4
            if char in "-/\\":
                return 1
            return None

        while i < n:
            ch = smiles[i]
            if ch == "[":
                j = smiles.find("]", i + 1)
                if j < 0:
                    j = n - 1
                token = smiles[i + 1:j]
                i = j + 1
                # Parse element symbol (skip isotope digits and chirality).
                k = 0
                while k < len(token) and token[k].isdigit():
                    k += 1
                if k < len(token) and token[k] in "@":
                    k += 1
                if k < len(token) and token[k].isalpha():
                    if k + 1 < len(token) and token[k:k + 2] in ("Cl", "Br"):
                        sym = token[k:k + 2]
                        k += 2
                    else:
                        sym = token[k]
                        k += 1
                else:
                    sym = "C"
                aromatic = sym.islower()
                elem = sym.capitalize()
                atomic_num = self._AROMATIC.get(sym, self._ORGANIC.get(elem, 6))
                # Explicit H count.
                h_count = 0
                m = k
                while m < len(token):
                    if token[m] == "H":
                        m += 1
                        start = m
                        while m < len(token) and token[m].isdigit():
                            m += 1
                        h_count += int(token[start:m]) if m > start else 1
                    else:
                        m += 1
                charge = 0
                m = k
                while m < len(token):
                    if token[m] == "+":
                        charge += 1
                        m += 1
                        while m < len(token) and token[m].isdigit():
                            m += 1
                    elif token[m] == "-":
                        charge -= 1
                        m += 1
                        while m < len(token) and token[m].isdigit():
                            m += 1
                    else:
                        m += 1
                atom = {
                    "z": atomic_num, "aromatic": aromatic, "charge": charge,
                    "explicit_h": h_count, "bracket": True,
                }
            elif ch in "BCNOPSFI":
                if ch == "C" and i + 1 < n and smiles[i + 1] == "l":
                    sym = "Cl"
                    i += 2
                elif ch == "B" and i + 1 < n and smiles[i + 1] == "r":
                    sym = "Br"
                    i += 2
                else:
                    sym = ch
                    i += 1
                atom = {
                    "z": self._ORGANIC.get(sym, 6),
                    "aromatic": False,
                    "charge": 0,
                    "explicit_h": 0,
                    "bracket": False,
                }
            elif ch in self._AROMATIC:
                atom = {
                    "z": self._AROMATIC[ch],
                    "aromatic": True,
                    "charge": 0,
                    "explicit_h": 0,
                    "bracket": False,
                }
                i += 1
            elif ch == "(":
                stack.append(current)
                i += 1
                continue
            elif ch == ")":
                if stack:
                    current = stack.pop()
                i += 1
                continue
            elif ch == ".":
                current = None
                pending_bond = None
                i += 1
                continue
            elif ch in "-=#:/\\":
                pending_bond = bond_code(ch)
                i += 1
                continue
            elif ch.isdigit() or ch == "%":
                if ch == "%":
                    ring_id = int(smiles[i + 1:i + 3])
                    i += 3
                else:
                    ring_id = int(ch)
                    i += 1
                if current is not None:
                    if ring_id in ring_open:
                        other, bcode = ring_open.pop(ring_id)
                        code = pending_bond or bcode
                        if code is None:
                            code = 4 if (atoms[current]["aromatic"] and
                                         atoms[other]["aromatic"]) else 1
                        bonds.append((other, current, code))
                    else:
                        ring_open[ring_id] = (current, pending_bond)
                pending_bond = None
                continue
            else:
                i += 1
                continue

            idx = len(atoms)
            atoms.append(atom)
            if current is not None:
                code = pending_bond
                if code is None:
                    code = 4 if (atoms[current]["aromatic"] and
                                 atoms[idx]["aromatic"]) else 1
                bonds.append((current, idx, code))
            current = idx
            pending_bond = None

        # Compute adjacency and ring membership.
        adj: List[List[Tuple[int, int]]] = [[] for _ in atoms]
        for u, v, code in bonds:
            if u < len(atoms) and v < len(atoms):
                adj[u].append((v, code))
                adj[v].append((u, code))
        # Simple cycle membership check: an edge is in a ring if its endpoints
        # remain connected without traversing that edge.
        ring_atoms = set()
        for u, v, _ in bonds:
            if u >= len(atoms) or v >= len(atoms):
                continue
            stack2 = [u]
            seen = {u}
            found = False
            while stack2:
                node = stack2.pop()
                for nxt, _ in adj[node]:
                    if (node == u and nxt == v) or (node == v and nxt == u):
                        continue
                    if nxt == v:
                        found = True
                        break
                    if nxt not in seen:
                        seen.add(nxt)
                        stack2.append(nxt)
                if found:
                    break
            if found:
                ring_atoms.add(u)
                ring_atoms.add(v)

        invariants = []
        for idx, atom in enumerate(atoms):
            degree = len(adj[idx])
            bond_order_sum = sum(1.5 if c == 4 else c for _, c in adj[idx])
            if atom["bracket"]:
                total_h = atom["explicit_h"]
            else:
                valence = self._VALENCE.get(atom["z"], 4)
                if atom["aromatic"]:
                    valence = max(valence, 3)
                    bond_order_sum = min(bond_order_sum, valence)
                total_h = max(0, int(round(valence - bond_order_sum)))
            invariant = self._mix(
                atom["z"], degree, total_h, atom["charge"],
                int(atom["aromatic"]), int(idx in ring_atoms),
            )
            invariants.append(invariant)
        return adj, invariants

    def get_fingerprint(self, smiles: str) -> np.ndarray:
        fp = np.zeros(self.fp_size, dtype=np.float32)
        if not isinstance(smiles, str) or not smiles:
            return fp
        try:
            adj, inv = self.parse_smiles(smiles)
        except Exception:
            return fp
        if not inv:
            return fp
        order_codes = {4: 1, 1: 2, 2: 3, 3: 4}
        for r in range(self.radius + 1):
            for inv_id in inv:
                fp[self._mix(inv_id, r) % self.fp_size] = 1.0
            if r == self.radius:
                break
            new_inv = []
            for idx, inv_id in enumerate(inv):
                neigh = sorted(
                    (order_codes.get(code, 2), inv[nbr])
                    for nbr, code in adj[idx]
                )
                h = self._mix(inv_id, len(neigh))
                for code, nbr_inv in neigh:
                    h = self._mix(h, code, nbr_inv)
                new_inv.append(h)
            inv = new_inv
        return fp


def make_ecfp_features(smiles_list, radius: int = 2, fp_size: int = 2048):
    Chem, rdFingerprintGenerator = _try_import_rdkit()
    if Chem is not None and rdFingerprintGenerator is not None:
        generator = rdFingerprintGenerator.GetMorganGenerator(
            radius=radius, fpSize=fp_size
        )
        feats = []
        for smi in smiles_list:
            mol = Chem.MolFromSmiles(smi)
            if mol is None:
                feats.append(np.zeros(fp_size, dtype=np.float32))
            else:
                feats.append(
                    generator.GetFingerprintAsNumPy(mol).astype(np.float32)
                )
        return np.asarray(feats, dtype=np.float32)

    fpgen = _PurePythonFingerprinter(radius=radius, fp_size=fp_size)
    return np.asarray(
        [fpgen.get_fingerprint(smi) for smi in smiles_list], dtype=np.float32
    )


# ---------------------------------------------------------------------------
# Data preparation and model training
# ---------------------------------------------------------------------------
def select_rows(ranges: List[Tuple[int, int]], n_rows: int) -> np.ndarray:
    indices = []
    for start, end in ranges:
        indices.extend(range(start, min(end, n_rows)))
    return np.asarray(indices, dtype=int)


def label_from_concern(value: str) -> int:
    if value in POSITIVE_LABELS:
        return 1
    if value in NEGATIVE_LABELS:
        return 0
    raise ValueError(f"Unknown vDILIConcern value: {value!r}")


def build_dataset(train_df: pd.DataFrame, data_conf: str):
    pos_ranges, neg_ranges = DATA_CONFIGS[data_conf]
    pos_idx = select_rows(pos_ranges, len(train_df))
    neg_idx = select_rows(neg_ranges, len(train_df))
    idx = np.concatenate([pos_idx, neg_idx])
    subset = train_df.iloc[idx].copy()

    # Labels follow the vDILIConcern mapping specified for the benchmark.
    y = subset["vDILIConcern"].map(label_from_concern).to_numpy(dtype=int)
    X = make_ecfp_features(subset["standardised_smiles"].astype(str).tolist())
    return X, y, subset


def main():
    train_path = DATA_DIR / "train.csv"
    test_path = DATA_DIR / "test.csv"

    train_df = pd.read_csv(train_path)
    test_df = pd.read_csv(test_path)

    test_smiles = test_df["standardised_smiles"].astype(str).tolist()
    X_test = make_ecfp_features(test_smiles)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    param_grid = {
        "C": [0.1, 1.0, 10.0, 100.0],
        "gamma": ["scale", 0.001, 0.005, 0.01, 0.05],
    }
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)

    for data_conf in ("MCNC", "MCLCNC", "all"):
        X_train, y_train, _ = build_dataset(train_df, data_conf)

        search = GridSearchCV(
            estimator=SVC(kernel="rbf", class_weight="balanced"),
            param_grid=param_grid,
            scoring="f1",
            cv=cv,
            n_jobs=1,
            refit=True,
        )
        search.fit(X_train, y_train)
        best_model = search.best_estimator_
        y_pred = best_model.predict(X_test)
        labels = ["DILI" if int(pred) == 1 else "NoDILI" for pred in y_pred]

        out_df = pd.DataFrame(
            {"standardised_smiles": test_smiles, "label": labels}
        )
        out_path = OUT_DIR / f"{data_conf}_SVM.csv"
        out_df.to_csv(out_path, index=False)
        print(
            f"[{data_conf}] best_params={search.best_params_} "
            f"cv_f1={search.best_score_:.4f} -> {out_path}"
        )


if __name__ == "__main__":
    main()
