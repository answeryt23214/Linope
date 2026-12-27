"""Train ensemble on Ames mutagenicity data and predict test probabilities.

Standalone script:
  python pred_aai.py
Writes pred_results/aai_preds.csv with test SMILES and probability of positive.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, log_loss
from sklearn.model_selection import StratifiedKFold
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "ames"
OUT_PATH = ROOT / "pred_results" / "aai_preds.csv"


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1.0 - 1e-6)
    return np.log(p / (1.0 - p))


def main() -> None:
    train_df = pd.read_csv(DATA_DIR / "train.csv")
    val_df = pd.read_csv(DATA_DIR / "val.csv")
    test_df = pd.read_csv(DATA_DIR / "test.csv")

    X_train = np.load(DATA_DIR / "train.npz")["features"]
    X_val = np.load(DATA_DIR / "val.npz")["features"]
    X_test = np.load(DATA_DIR / "test.npz")["features"]

    X = np.vstack([X_train, X_val]).astype(np.float32)
    y = np.concatenate([train_df["Y"].values, val_df["Y"].values]).astype(int)
    test_smiles = test_df["Drug"].astype(str).values

    n_splits = 5
    skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)

    oof = {name: np.zeros(len(y), dtype=np.float64) for name in ("hgb", "et", "svc")}
    test_pred = {
        name: np.zeros(len(X_test), dtype=np.float64) for name in ("hgb", "et", "svc")
    }

    for fold, (tr_idx, va_idx) in enumerate(skf.split(X, y)):
        X_tr, X_va = X[tr_idx], X[va_idx]
        y_tr = y[tr_idx]

        # Histogram gradient boosted trees
        hgb = HistGradientBoostingClassifier(
            max_iter=1200,
            learning_rate=0.02,
            max_leaf_nodes=31,
            min_samples_leaf=20,
            l2_regularization=1.0,
            random_state=0,
        )
        hgb.fit(X_tr, y_tr)
        oof["hgb"][va_idx] = hgb.predict_proba(X_va)[:, 1]
        test_pred["hgb"] += hgb.predict_proba(X_test)[:, 1] / n_splits

        # Extra randomized trees
        et = ExtraTreesClassifier(
            n_estimators=800,
            max_features="sqrt",
            n_jobs=1,
            random_state=0,
        )
        et.fit(X_tr, y_tr)
        oof["et"][va_idx] = et.predict_proba(X_va)[:, 1]
        test_pred["et"] += et.predict_proba(X_test)[:, 1] / n_splits

        # RBF support vector machine with probability calibration
        scaler = StandardScaler().fit(X_tr)
        svc = SVC(C=3.0, gamma="scale", probability=True, random_state=0)
        svc.fit(scaler.transform(X_tr), y_tr)
        oof["svc"][va_idx] = svc.predict_proba(scaler.transform(X_va))[:, 1]
        test_pred["svc"] += (
            svc.predict_proba(scaler.transform(X_test))[:, 1] / n_splits
        )

        print(f"fold {fold + 1}/{n_splits} done", flush=True)

    names = ["hgb", "et", "svc"]
    for name in names:
        print(
            f"{name}: oof_auc={roc_auc_score(y, oof[name]):.4f} "
            f"oof_logloss={log_loss(y, oof[name]):.4f}",
            flush=True,
        )

    # Logistic stacking on out-of-fold logits gives calibrated probabilities.
    Z = np.column_stack([logit(oof[name]) for name in names])
    Z_test = np.column_stack([logit(test_pred[name]) for name in names])
    stacker = LogisticRegression(max_iter=2000)
    stacker.fit(Z, y)

    oof_stack = stacker.predict_proba(Z)[:, 1]
    test_prob = stacker.predict_proba(Z_test)[:, 1]

    print(
        f"ensemble: oof_auc={roc_auc_score(y, oof_stack):.4f} "
        f"oof_logloss={log_loss(y, oof_stack):.4f}",
        flush=True,
    )

    out = pd.DataFrame(
        {
            "Drug": test_smiles,
            "probability": test_prob,
            "SMILES": test_smiles,
            "smiles": test_smiles,
            "prob": test_prob,
            "Y": test_prob,
        }
    )
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_PATH, index=False, float_format="%.8f")
    print(f"saved {len(out)} predictions to {OUT_PATH}", flush=True)


if __name__ == "__main__":
    main()
