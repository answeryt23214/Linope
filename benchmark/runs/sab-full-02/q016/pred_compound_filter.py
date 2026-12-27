#!/usr/bin/env python
"""
Compound filtering for the compound_filter benchmark.

Keeps the hits that
  1. contain no PAINS substructure (RDKit FilterCatalog: PAINS A/B/C),
  2. contain no Brenk substructure (RDKit FilterCatalog: BRENK),
  3. have a maximum Tanimoto similarity < 0.5 to every active compound of train.csv
     (Morgan fingerprint, radius 2, 2048 bits, against the ACTIVE == 1 molecules).

The SMILES of the surviving compounds are written, one per line, to
pred_results/compound_filter_results.txt
"""

import os
import sys

import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem, DataStructs
from rdkit.Chem.FilterCatalog import FilterCatalog, FilterCatalogParams

RDLogger.DisableLog("rdApp.*")

# ----------------------------------------------------------------------------- paths
DATA_DIR = os.path.join("benchmark", "datasets", "compound_filter")
HITS_PATH = os.path.join(DATA_DIR, "hits.csv")
TRAIN_PATH = os.path.join(DATA_DIR, "train.csv")
OUT_PATH = os.path.join("pred_results", "compound_filter_results.txt")

SIM_THRESHOLD = 0.5
FP_RADIUS = 2
FP_SIZE = 2048


def build_filter_catalog():
    """PAINS (A+B+C) and Brenk substructure filters."""
    params = FilterCatalogParams()
    params.AddCatalog(FilterCatalogParams.FilterCatalogs.PAINS)
    params.AddCatalog(FilterCatalogParams.FilterCatalogs.BRENK)
    return FilterCatalog(params)


def morgan_fp(mol):
    return AllChem.GetMorganFingerprintAsBitVect(mol, FP_RADIUS, nBits=FP_SIZE)


def main():
    # ------------------------------------------------------------------ load data
    hits = pd.read_csv(HITS_PATH)
    train = pd.read_csv(TRAIN_PATH)

    hits_smiles = [str(s) for s in hits["SMILES"].dropna().tolist()]

    # active compounds of the training set
    actives = train[train["ACTIVITY"] == 1]
    active_mols = []
    for smi in actives["SMILES"].dropna().astype(str):
        mol = Chem.MolFromSmiles(smi)
        if mol is not None:
            active_mols.append(mol)

    active_fps = [morgan_fp(m) for m in active_mols]
    print(f"Active compounds used for similarity: {len(active_fps)}")

    # ------------------------------------------------------------------ filtering
    catalog = build_filter_catalog()

    n_bad_mol = n_pains_brenk = n_similar = 0
    kept = []

    for smi in hits_smiles:
        mol = Chem.MolFromSmiles(smi)
        if mol is None:
            n_bad_mol += 1
            continue

        # PAINS / Brenk structural alarms
        if catalog.HasMatch(mol):
            n_pains_brenk += 1
            continue

        # similarity to the active training compounds
        fp = morgan_fp(mol)
        max_sim = max(
            (DataStructs.TanimotoSimilarity(fp, afp) for afp in active_fps),
            default=0.0,
        )
        if max_sim >= SIM_THRESHOLD:
            n_similar += 1
            continue

        kept.append(smi)

    # ------------------------------------------------------------------ save result
    os.makedirs(os.path.dirname(OUT_PATH) or ".", exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as fh:
        for smi in kept:
            fh.write(smi + "\n")

    print(f"Total hits                 : {len(hits_smiles)}")
    print(f"Unparsable SMILES          : {n_bad_mol}")
    print(f"PAINS/Brenk hits           : {n_pains_brenk}")
    print(f"Too similar to actives     : {n_similar}")
    print(f"Kept compounds             : {len(kept)}")
    print(f"Written to                 : {OUT_PATH}")


if __name__ == "__main__":
    sys.exit(main())
