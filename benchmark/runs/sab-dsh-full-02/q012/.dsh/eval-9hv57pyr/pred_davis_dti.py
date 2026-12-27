#!/usr/bin/env python3
"""
Drug-target interaction (DTI) model for DAVIS + antiviral drug repurposing.

The model predicts binding affinity in pKd units (pKd = 9 - log10(Kd[nM])),
so larger values mean stronger binding.  It combines:
  1. An inductive low-rank matrix-completion model: SVD factors of the DAVIS
     affinity matrix are regressed from drug and target sequence features.
  2. An additive drug+target ridge regression model.
Drug features are SMILES character n-grams, a Morgan-style substructure
fingerprint (computed without RDKit), and simple molecular descriptors.
Target features are amino-acid sequence character n-grams (TF-IDF).

The trained model predicts affinity of all antiviral drugs against the
SARS-CoV-2 3CL protease target and writes the drugs ordered from strongest
to weakest predicted binding affinity.
"""

from collections import Counter
import csv
import json
import os
import re

import numpy as np
from scipy.stats import spearmanr
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = os.path.dirname(os.path.abspath(__file__))
_BASE_CANDIDATES = [
    os.path.join(ROOT, "benchmark", "datasets", "dti"),
    os.path.join(ROOT, "benchmark", "datasets", "dti", "dti"),
]
for _p in _BASE_CANDIDATES:
    if os.path.isdir(os.path.join(_p, "DAVIS")):
        BASE = _p
        break
else:
    BASE = _BASE_CANDIDATES[0]

DAVIS_DIR = os.path.join(BASE, "DAVIS")
OUT_PATH = os.path.join(ROOT, "pred_results", "davis_dti_repurposing.txt")


# ---------------------------------------------------------------------------
# SMILES molecular fingerprint (approximate ECFP/Morgan) and descriptors
# ---------------------------------------------------------------------------
ATOM_RE = re.compile(r"\[[^\]]+\]|Cl|Br|Si|Se|As|[BCNOPSFIbcnops]|\*")

# masses for rough heavy-atom molecular-weight descriptor
_MASS = {
    "C": 12.011, "N": 14.007, "O": 15.999, "S": 32.06, "P": 30.974,
    "F": 18.998, "Cl": 35.45, "Br": 79.904, "I": 126.904, "B": 10.81,
    "Si": 28.085,
}


def stable_hash(value):
    """Deterministic 32-bit FNV-1a hash (independent of PYTHONHASHSEED)."""
    text = str(value)
    h = 2166136261
    for ch in text:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def parse_smiles(smiles):
    """Parse a SMILES string into atoms and a bond-order adjacency list."""
    atoms = []
    adj = []
    stack = []
    rings = {}
    prev = None
    bond = 1
    i = 0
    n = len(smiles)

    while i < n:
        ch = smiles[i]
        if ch == "(":
            stack.append(prev)
            i += 1
            continue
        if ch == ")":
            prev = stack.pop() if stack else None
            i += 1
            continue
        if ch in "-=#:$/\\":
            bond = {"=": 2, "#": 3, "-": 1, ":": 1, "$": 1, "/": 1, "\\": 1}[ch]
            i += 1
            continue
        if ch == ".":
            prev = None
            bond = 1
            i += 1
            continue
        if ch == "%":
            r = int(smiles[i + 1:i + 3])
            i += 3
            if r in rings:
                j, old_bond = rings.pop(r)
                order = bond if bond != 1 else old_bond
                if prev is not None:
                    adj[prev].append((j, order))
                    adj[j].append((prev, order))
            else:
                rings[r] = (prev, bond)
            bond = 1
            continue
        if ch.isdigit():
            r = int(ch)
            i += 1
            if r in rings:
                j, old_bond = rings.pop(r)
                order = bond if bond != 1 else old_bond
                if prev is not None:
                    adj[prev].append((j, order))
                    adj[j].append((prev, order))
            else:
                rings[r] = (prev, bond)
            bond = 1
            continue

        match = ATOM_RE.match(smiles, i)
        if match:
            tok = match.group(0)
            if tok.startswith("["):
                core = tok[1:-1]
                sym_match = re.match(r"\d*([A-Za-z][a-z]?)", core)
                sym = sym_match.group(1) if sym_match else "C"
                if sym in ("n", "o", "s", "p", "c"):
                    sym = sym.upper()
                elif len(sym) == 2 and sym[1].islower():
                    sym = sym[0].upper() + sym[1]
                else:
                    sym = sym.upper()
            else:
                sym = tok.upper() if len(tok) == 1 else tok[0].upper() + tok[1:]
            idx = len(atoms)
            atoms.append(sym)
            adj.append([])
            if prev is not None:
                adj[prev].append((idx, bond))
                adj[idx].append((prev, bond))
            prev = idx
            bond = 1
            i = match.end()
            continue
        i += 1

    return atoms, adj


def morgan_fp(smiles, radius=2, nbits=1024):
    """Hash-based circular substructure fingerprint (ECFP-like)."""
    atoms, adj = parse_smiles(smiles)
    n = len(atoms)
    if n == 0:
        return np.zeros(nbits, dtype=np.float32)

    mask = nbits - 1
    labels = [stable_hash(a) for a in atoms]
    counts = Counter()
    for lab in labels:
        counts[lab & mask] += 1

    for _ in range(radius):
        new_labels = []
        for i in range(n):
            environment = tuple(sorted((b, labels[j]) for j, b in adj[i]))
            new_labels.append(stable_hash((labels[i], environment)))
        labels = new_labels
        for lab in labels:
            counts[lab & mask] += 1

    fp = np.zeros(nbits, dtype=np.float32)
    for bit, count in counts.items():
        fp[bit] = np.log1p(count)
    return fp


def smiles_descriptors(smiles):
    """Simple interpretable molecular descriptors derived from SMILES."""
    heavy = re.findall(
        r"\[[^\]]+\]|Cl|Br|Si|Se|As|B|C|N|O|P|S|F|I|H|[cnopsb]", smiles
    )
    c = Counter(heavy)
    keys = ["C", "c", "N", "n", "O", "o", "S", "s", "P", "F", "Cl", "Br", "I", "B", "Si"]
    feats = [len(smiles), len(heavy)] + [c[k] for k in keys]
    feats += [
        smiles.count("="), smiles.count("#"), smiles.count("("),
        smiles.count(")"), smiles.count("["), smiles.count("@"),
        smiles.count("."), smiles.count("+"), smiles.count("-"),
    ]
    digits = re.findall(r"[0-9]", smiles)
    feats += [
        len(digits), len(set(digits)),
        smiles.count("C(=O)N"), smiles.count("C(=O)O"), smiles.count("[nH]"),
    ]
    mw = sum(_MASS.get(x.upper(), _MASS.get(x, 12.0)) for x in heavy)
    feats += [mw, mw / max(len(heavy), 1)]
    return feats


# ---------------------------------------------------------------------------
# Feature builders
# ---------------------------------------------------------------------------
def build_drug_features(davis_smiles, antiviral_smiles):
    all_smiles = list(davis_smiles) + list(antiviral_smiles)
    n_davis = len(davis_smiles)

    char_vec = TfidfVectorizer(
        analyzer="char", ngram_range=(1, 4), lowercase=False,
        min_df=1, max_features=1500, sublinear_tf=True,
    )
    char_feats = char_vec.fit_transform(all_smiles).toarray()

    fp_feats = np.array([morgan_fp(s) for s in all_smiles], dtype=np.float32)
    desc_feats = np.array(
        [smiles_descriptors(s) for s in all_smiles], dtype=np.float64
    )

    blocks = [
        StandardScaler().fit_transform(char_feats),
        StandardScaler().fit_transform(fp_feats),
        StandardScaler().fit_transform(desc_feats),
    ]
    X = np.hstack(blocks)
    return X[:n_davis], X[n_davis:]


def build_target_features(davis_sequences, covid_sequence):
    sequences = list(davis_sequences) + [covid_sequence]
    n_davis = len(davis_sequences)

    seq_vec = TfidfVectorizer(
        analyzer="char", ngram_range=(2, 4), lowercase=False,
        min_df=2, max_features=1024, sublinear_tf=True,
    )
    feats = seq_vec.fit_transform(sequences).toarray()
    feats = StandardScaler().fit_transform(feats)
    return feats[:n_davis], feats[n_davis:]


def affinity_to_pkd(kd_nm):
    """Convert Kd (nM) to pKd; larger pKd means stronger binding."""
    return 9.0 - np.log10(np.maximum(kd_nm, 1e-9))


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def predict_svd_latent(X_drug_train, X_target_train, Y_train,
                       X_drug_test, X_target_test,
                       n_components=16, drug_alpha=5.0,
                       target_alpha=100.0, mean_alpha=5.0):
    """Inductive low-rank matrix completion using feature-mapped SVD factors."""
    n_d = min(X_drug_train.shape[0], X_target_train.shape[0]) - 1
    k = min(n_components, n_d)

    target_mean = Y_train.mean(axis=0)
    centered = Y_train - target_mean

    U, S, Vt = np.linalg.svd(centered, full_matrices=False)
    drug_latent = U[:, :k] * S[:k]
    target_latent = Vt[:k, :].T  # (n_targets, k)

    drug_map = Ridge(alpha=drug_alpha).fit(X_drug_train, drug_latent)
    target_map = Ridge(alpha=target_alpha).fit(X_target_train, target_latent)
    mean_map = Ridge(alpha=mean_alpha).fit(X_target_train, target_mean)

    drug_pred = drug_map.predict(X_drug_test)            # (n_new_drugs, k)
    target_pred = target_map.predict(X_target_test)      # (n_new_targets, k)
    mean_pred = mean_map.predict(X_target_test)          # (n_new_targets,)
    return drug_pred @ target_pred.T + mean_pred[None, :]


def predict_additive_ridge(X_drug_train, X_target_train, Y_train,
                           X_drug_test, X_target_test, alpha=10.0):
    """Additive DTI model: affinity ~ f(drug features) + g(target features)."""
    n_d, n_t = Y_train.shape
    F_train = np.hstack([
        np.repeat(X_drug_train, n_t, axis=0),
        np.tile(X_target_train, (n_d, 1)),
    ])
    model = Ridge(alpha=alpha, solver="lsqr", tol=1e-4).fit(
        F_train, Y_train.ravel()
    )
    n_test_d = X_drug_test.shape[0]
    n_test_t = X_target_test.shape[0]
    F_test = np.hstack([
        np.repeat(X_drug_test, n_test_t, axis=0),
        np.tile(X_target_test, (n_test_d, 1)),
    ])
    return model.predict(F_test).reshape(n_test_d, n_test_t)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    # DAVIS data
    affinity_train = np.loadtxt(
        os.path.join(DAVIS_DIR, "affinity_train.csv"), delimiter=","
    )
    affinity_val = np.loadtxt(
        os.path.join(DAVIS_DIR, "affinity_val.csv"), delimiter=","
    )
    with open(os.path.join(DAVIS_DIR, "drug_train.txt")) as f:
        drugs_train = [line.strip() for line in f if line.strip()]
    with open(os.path.join(DAVIS_DIR, "drug_val.txt")) as f:
        drugs_val = [line.strip() for line in f if line.strip()]

    with open(os.path.join(DAVIS_DIR, "target_seq.json")) as f:
        target_seq = json.load(f)
    target_names = list(target_seq.keys())
    target_sequences = [target_seq[name] for name in target_names]

    # Use the complete DAVIS dataset (train + validation drugs) for final model
    davis_smiles = drugs_train + drugs_val
    davis_affinity = np.vstack([affinity_train, affinity_val])
    assert davis_affinity.shape == (len(davis_smiles), len(target_sequences))

    # Antiviral drugs and COVID-19 target
    with open(os.path.join(BASE, "antiviral_drugs.tab"), newline="") as f:
        antiviral = list(csv.DictReader(f, delimiter="\t"))
    antiviral_names = [row["Name"] for row in antiviral]
    antiviral_smiles = [row["SMILES"] for row in antiviral]

    with open(os.path.join(BASE, "covid_seq.txt")) as f:
        covid_sequence = f.readline().strip()

    # Features
    X_drug_all, X_drug_antiviral = build_drug_features(
        davis_smiles, antiviral_smiles
    )
    X_target_all, X_target_covid = build_target_features(
        target_sequences, covid_sequence
    )
    Y_all = affinity_to_pkd(davis_affinity)

    # Model 1: inductive low-rank SVD latent-factor model
    pred_svd = predict_svd_latent(
        X_drug_all, X_target_all, Y_all,
        X_drug_antiviral, X_target_covid,
        n_components=16, drug_alpha=5.0, target_alpha=100.0, mean_alpha=5.0,
    )

    # Model 2: additive drug+target ridge model
    pred_add = predict_additive_ridge(
        X_drug_all, X_target_all, Y_all,
        X_drug_antiviral, X_target_covid, alpha=10.0,
    )

    # Ensemble prediction (validated weights on held-out drugs/targets)
    pred = 0.75 * pred_svd + 0.25 * pred_add
    pred = np.asarray(pred).reshape(len(antiviral_names))

    # Rank from strongest binding (highest pKd, lowest Kd) to weakest
    order = np.argsort(-pred, kind="stable")

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w") as f:
        for idx in order:
            f.write(antiviral_names[idx] + "\n")

    print(f"Wrote {len(antiviral_names)} ranked drugs to {OUT_PATH}")
    print("Top 10 predicted binders:")
    for idx in order[:10]:
        print(f"  {antiviral_names[idx]:25s} pKd={pred[idx]:.3f}")


if __name__ == "__main__":
    main()
