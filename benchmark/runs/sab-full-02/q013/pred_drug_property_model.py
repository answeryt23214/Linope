"""
Standalone property-prediction pipeline for the MoleculeNet HIV dataset.

The task is binary classification of compounds into
    HIV_active = 1 (confirmed active / moderately active: CA, CM)
    HIV_active = 0 (confirmed inactive: CI)

Pipeline
--------
1. RDKit featurisation: Morgan fingerprints (radius 2 / 2048 bits and radius 3 /
   1024 bits), RDKit topological fingerprint (1024 bits), MACCS keys (167 bits)
   and ~217 physico-chemical 2D descriptors (standardised).
2. Model ensemble trained with 5-fold stratified cross-validation on the
   training + development data:
      * LightGBM on fingerprints + MACCS + descriptors (2 hyper-parameter sets)
      * L2-regularised logistic regression on SMILES character n-gram TF-IDF
      * MLP (PyTorch) on the molecular feature vector
3. Predictions of the ensemble members are blended with a weighted rank average
   (weights tuned on the development split).
4. Test-set predictions are written to  pred_results/hiv_test_pred.csv
   with the same columns as the input dataset: smiles, activity, HIV_active.

Usage
-----
    python pred_drug_property_model.py

Requirements: numpy, pandas, scipy, scikit-learn, lightgbm, torch, rdkit
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore")

from rdkit import Chem, RDLogger  # noqa: E402
from rdkit.Chem import Descriptors, MACCSkeys, rdFingerprintGenerator  # noqa: E402

RDLogger.DisableLog("rdApp.*")

try:
    import lightgbm as lgb
except Exception:  # pragma: no cover
    lgb = None

import torch
import torch.nn as nn


# --------------------------------------------------------------------------- #
# Paths / configuration
# --------------------------------------------------------------------------- #
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "hiv"
OUT_DIR = ROOT / "pred_results"
OUT_PATH = OUT_DIR / "hiv_test_pred.csv"
CACHE_PATH = OUT_DIR / ".hiv_feature_cache.npz"

TRAIN_CSV = DATA_DIR / "HIV_train.csv"
DEV_CSV = DATA_DIR / "HIV_dev.csv"
TEST_CSV = DATA_DIR / "HIV_test.csv"

SEED = 42
N_FOLDS = 5
N_JOBS = max(1, min(8, (os.cpu_count() or 2)))

# Blend weights (selected on the development split).
BLEND_WEIGHTS = {
    "lgbm_a": 0.45,
    "lgbm_b": 0.25,
    "ngram_lr": 0.20,
    "mlp": 0.10,
}

MORGAN2_BITS = 2048
MORGAN3_BITS = 1024
RDFP_BITS = 1024
N_MACCS = 167
FP_DIM = MORGAN2_BITS + MORGAN3_BITS + RDFP_BITS


# --------------------------------------------------------------------------- #
# Featurisation
# --------------------------------------------------------------------------- #
def _get_generators():
    m2 = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=MORGAN2_BITS)
    m3 = rdFingerprintGenerator.GetMorganGenerator(radius=3, fpSize=MORGAN3_BITS)
    rd = rdFingerprintGenerator.GetRDKitFPGenerator(fpSize=RDFP_BITS)
    return m2, m3, rd


def _featurize_one_blocks(smiles_list):
    """Return fingerprints, MACCS keys and raw descriptor dicts for each SMILES."""
    m2, m3, rd = _get_generators()
    fps, maccs, descs = [], [], []
    n_failed = 0
    for smi in smiles_list:
        mol = Chem.MolFromSmiles(smi) if isinstance(smi, str) and smi else None
        if mol is None:
            n_failed += 1
            fps.append(np.zeros(FP_DIM, dtype=np.float32))
            maccs.append(np.zeros(N_MACCS, dtype=np.float32))
            descs.append({})
            continue
        try:
            fp = np.concatenate(
                [
                    m2.GetFingerprintAsNumPy(mol),
                    m3.GetFingerprintAsNumPy(mol),
                    rd.GetFingerprintAsNumPy(mol),
                ]
            ).astype(np.float32)
        except Exception:
            n_failed += 1
            fp = np.zeros(FP_DIM, dtype=np.float32)
        fps.append(fp)
        try:
            maccs.append(np.array(MACCSkeys.GenMACCSKeys(mol), dtype=np.float32))
        except Exception:
            maccs.append(np.zeros(N_MACCS, dtype=np.float32))
        try:
            descs.append(dict(Descriptors.CalcMolDescriptors(mol, missingVal=np.nan)))
        except Exception:
            descs.append({})
    if n_failed:
        print(f"  [warn] {n_failed} SMILES could not be fully parsed (zero padding used)")
    return np.vstack(fps), np.vstack(maccs), descs


def _align_descriptors(descs):
    """Turn per-molecule descriptor dicts into a rectangular float matrix."""
    keys = sorted({k for d in descs for k in d})
    D = np.full((len(descs), len(keys)), np.nan, dtype=np.float32)
    for i, d in enumerate(descs):
        for j, k in enumerate(keys):
            v = d.get(k, np.nan)
            if v is None:
                continue
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if np.isfinite(v):
                D[i, j] = np.float32(min(max(v, -1e30), 1e30))
    return D


def _smiles_key(*smiles_lists):
    h = hashlib.md5()
    for lst in smiles_lists:
        h.update("\n".join(map(str, lst)).encode("utf-8"))
        h.update(b"||")
    return h.hexdigest()


def featurize_all(all_smiles, cache_key):
    """Featurise the concatenated SMILES list, optionally re-using a cache."""
    if CACHE_PATH.exists():
        try:
            cached = np.load(CACHE_PATH, allow_pickle=False)
            if str(cached["key"]) == cache_key and cached["fp"].shape[0] == len(all_smiles):
                print(f"  loaded cached features from {CACHE_PATH.name}")
                return cached["fp"], cached["maccs"], cached["desc"]
        except Exception:
            pass

    t0 = time.time()
    print(f"  computing RDKit features for {len(all_smiles)} molecules ...")
    fp, maccs, descs = _featurize_one_blocks(all_smiles)
    desc = _align_descriptors(descs)
    print(f"  features: fp={fp.shape} maccs={maccs.shape} desc={desc.shape} "
          f"({time.time() - t0:.1f}s)")

    try:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            CACHE_PATH, key=np.array(cache_key), fp=fp, maccs=maccs, desc=desc
        )
    except Exception as exc:  # pragma: no cover
        print(f"  [warn] could not write feature cache: {exc}")
    return fp, maccs, desc


# --------------------------------------------------------------------------- #
# Model definitions
# --------------------------------------------------------------------------- #
class MLP(nn.Module):
    def __init__(self, in_dim: int):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(in_dim, 1024),
            nn.BatchNorm1d(1024),
            nn.SiLU(),
            nn.Dropout(0.40),
            nn.Linear(1024, 256),
            nn.BatchNorm1d(256),
            nn.SiLU(),
            nn.Dropout(0.30),
            nn.Linear(256, 64),
            nn.SiLU(),
            nn.Linear(64, 1),
        )

    def forward(self, x):
        return self.net(x).squeeze(-1)


def make_lgbm(variant: str, seed: int):
    if lgb is None:  # pragma: no cover
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(
            max_iter=600, learning_rate=0.05, max_leaf_nodes=31, random_state=seed
        )
    if variant == "a":
        return lgb.LGBMClassifier(
            n_estimators=2000,
            learning_rate=0.05,
            num_leaves=31,
            min_child_samples=20,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.4,
            reg_lambda=2.0,
            scale_pos_weight=10.0,
            n_jobs=N_JOBS,
            random_state=seed,
            verbose=-1,
        )
    return lgb.LGBMClassifier(
        n_estimators=2000,
        learning_rate=0.03,
        num_leaves=63,
        min_child_samples=20,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.4,
        reg_lambda=2.0,
        scale_pos_weight=5.0,
        n_jobs=N_JOBS,
        random_state=seed,
        verbose=-1,
    )


def train_mlp(X_tr, y_tr, X_va, y_va, X_te, seed: int, epochs: int = 25, bs: int = 512):
    """Train the MLP on one fold, early-stopping on validation AUC."""
    torch.manual_seed(seed)
    np.random.seed(seed)
    model = MLP(X_tr.shape[1])
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    lossf = nn.BCEWithLogitsLoss(pos_weight=torch.tensor(10.0))
    xt = torch.tensor(X_tr, dtype=torch.float32)
    yt = torch.tensor(y_tr, dtype=torch.float32)
    xv = torch.tensor(X_va, dtype=torch.float32)
    ute = torch.tensor(X_te, dtype=torch.float32)
    n = len(xt)

    best_auc, best_epoch, best_state = -1.0, 0, None
    for epoch in range(epochs):
        model.train()
        perm = torch.randperm(n)
        for i in range(0, n, bs):
            idx = perm[i : i + bs]
            if len(idx) < 2:
                continue
            opt.zero_grad()
            loss = lossf(model(xt[idx]), yt[idx])
            loss.backward()
            opt.step()
        model.eval()
        with torch.no_grad():
            pv = torch.sigmoid(model(xv)).numpy()
        try:
            auc = roc_auc_score(y_va, pv)
        except ValueError:
            auc = 0.0
        if auc > best_auc:
            best_auc = auc
            best_epoch = epoch
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        elif epoch - best_epoch >= 6:
            break

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        pv = torch.sigmoid(model(xv)).numpy()
        pt = torch.sigmoid(model(ute)).numpy()
    return pv, pt


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    t_start = time.time()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for p in (TRAIN_CSV, DEV_CSV, TEST_CSV):
        if not p.exists():
            sys.exit(f"ERROR: required dataset file not found: {p}")

    print("[1/5] Loading data")
    train = pd.read_csv(TRAIN_CSV)
    dev = pd.read_csv(DEV_CSV)
    test = pd.read_csv(TEST_CSV)
    print(f"  train: {train.shape}  dev: {dev.shape}  test: {test.shape}")
    print(f"  positives in train: {int(train['HIV_active'].sum())}, "
          f"dev: {int(dev['HIV_active'].sum())}")

    # Training data = train + dev (dev is labelled, so it is used for fitting;
    # a held-out split is created internally through cross-validation).
    fit_df = pd.concat([train[["smiles", "HIV_active"]], dev[["smiles", "HIV_active"]]],
                       ignore_index=True)
    fit_smiles = fit_df["smiles"].astype(str).tolist()
    y = fit_df["HIV_active"].values.astype(int)
    test_smiles = test["smiles"].astype(str).tolist()

    print("[2/5] Featurising molecules")
    all_smiles = fit_smiles + test_smiles
    key = _smiles_key(fit_smiles, test_smiles)
    fp, maccs, desc = featurize_all(all_smiles, key)

    n_fit = len(fit_smiles)
    desc_fit, desc_test = desc[:n_fit], desc[n_fit:]
    fp_fit, fp_test = fp[:n_fit], fp[n_fit:]
    ma_fit, ma_test = maccs[:n_fit], maccs[n_fit:]

    # Impute + standardise descriptors (unsupervised, uses all molecules).
    desc = np.nan_to_num(desc, nan=0.0, posinf=0.0, neginf=0.0)
    desc = np.clip(desc, -1e6, 1e6)
    scaler = StandardScaler().fit(desc)
    desc = np.clip(scaler.transform(desc), -8.0, 8.0).astype(np.float32)

    X_all = np.hstack([fp, maccs, desc]).astype(np.float32)
    X_fit, X_test = X_all[:n_fit], X_all[n_fit:]
    print(f"  feature matrix: {X_fit.shape} (train+dev), {X_test.shape} (test)")

    print("[3/5] TF-IDF features from SMILES")
    vectorizer = TfidfVectorizer(
        analyzer="char", ngram_range=(2, 6), min_df=3, sublinear_tf=True
    )
    T_all = vectorizer.fit_transform(all_smiles)
    T_fit, T_test = T_all[:n_fit], T_all[n_fit:]
    print(f"  tf-idf matrix: {T_fit.shape}")

    print(f"[4/5] Training {N_FOLDS}-fold ensemble")
    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=SEED)

    member_names = list(BLEND_WEIGHTS)
    oof = {k: np.zeros(n_fit, dtype=np.float64) for k in member_names}
    test_pred = {k: np.zeros(len(test_smiles), dtype=np.float64) for k in member_names}

    for fold, (tr_idx, va_idx) in enumerate(skf.split(X_fit, y), start=1):
        tf = time.time()
        X_tr, X_va = X_fit[tr_idx], X_fit[va_idx]
        y_tr, y_va = y[tr_idx], y[va_idx]

        # ---- LightGBM (two configurations) ----
        for tag, variant in (("lgbm_a", "a"), ("lgbm_b", "b")):
            model = make_lgbm(variant, seed=SEED + fold)
            model.fit(X_tr, y_tr)
            oof[tag][va_idx] = model.predict_proba(X_va)[:, 1]
            test_pred[tag] += model.predict_proba(X_test)[:, 1] / N_FOLDS

        # ---- Logistic regression on SMILES n-grams ----
        lr = LogisticRegression(
            C=4.0, max_iter=3000, class_weight="balanced", solver="liblinear"
        )
        lr.fit(T_fit[tr_idx], y_tr)
        oof["ngram_lr"][va_idx] = lr.predict_proba(T_fit[va_idx])[:, 1]
        test_pred["ngram_lr"] += lr.predict_proba(T_test)[:, 1] / N_FOLDS

        # ---- MLP on molecular features ----
        pv, pt = train_mlp(X_tr, y_tr, X_va, y_va, X_test, seed=SEED + fold)
        oof["mlp"][va_idx] = pv
        test_pred["mlp"] += pt / N_FOLDS

        msg = "  ".join(
            f"{k}={roc_auc_score(y_va, oof[k][va_idx]):.4f}" for k in member_names
        )
        print(f"  fold {fold}/{N_FOLDS}: val AUC  {msg}  ({time.time() - tf:.0f}s)")

    # ---- Cross-validated performance of each member and of the blend ----
    print("  out-of-fold performance (5-fold CV on train+dev):")
    for k in member_names:
        print(
            f"    {k:9s} AUC={roc_auc_score(y, oof[k]):.4f} "
            f"AP={average_precision_score(y, oof[k]):.4f}"
        )

    def rank_blend(pred_dict, n):
        out = np.zeros(n, dtype=np.float64)
        for k, w in BLEND_WEIGHTS.items():
            out += w * (rankdata(pred_dict[k]) / (n + 1.0))
        return out

    oof_blend = rank_blend(oof, n_fit)
    print(
        f"    {'BLEND':9s} AUC={roc_auc_score(y, oof_blend):.4f} "
        f"AP={average_precision_score(y, oof_blend):.4f}"
    )

    print("[5/5] Writing predictions")
    test_blend = rank_blend(test_pred, len(test_smiles))

    # Probability-scale estimate (used only to derive the 3-class activity label).
    expected_pos = int(round(float(np.mean(y)) * len(test_smiles)))
    expected_pos = max(1, min(expected_pos, len(test_smiles) - 1))
    cutoff = np.sort(test_blend)[-expected_pos]
    activity = np.where(test_blend >= cutoff, "CA", "CI")

    out = pd.DataFrame(
        {
            "smiles": test["smiles"].astype(str).values,
            "activity": activity,
            "HIV_active": np.round(test_blend, 6),
        }
    )
    out.to_csv(OUT_PATH, index=False)
    print(f"  wrote {len(out)} predictions to {OUT_PATH}")
    print(f"  predicted actives (activity='CA'): {int((out['activity'] == 'CA').sum())}")
    print(f"  HIV_active range: [{out['HIV_active'].min():.6f}, {out['HIV_active'].max():.6f}]")
    print(f"Done in {time.time() - t_start:.0f}s")


if __name__ == "__main__":
    main()
