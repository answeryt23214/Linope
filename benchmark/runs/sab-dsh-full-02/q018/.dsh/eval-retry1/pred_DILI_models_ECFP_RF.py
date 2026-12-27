#!/usr/bin/env python3
"""Train ECFP + Random Forest models for DILI-concern prediction.

Three task configurations are constructed from the supplied training splits:
  * MCNC   : MC (positive) vs NC (negative)
  * MCLCNC : MC/LC (positive) vs NC (negative)
  * all    : MC/LC (positive) vs NC/sider-inactive (negative)

For each configuration, a 5-fold cross-validation hyperparameter search is
performed, the best model is refitted on that configuration's training data,
and predictions for the external test SMILES are written to
``pred_results/{data_conf}_RF.csv``.
"""

from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem import rdFingerprintGenerator
from rdkit.DataStructs import ConvertToNumpyArray
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GridSearchCV, StratifiedKFold

RDLogger.DisableLog("rdApp.*")
warnings.filterwarnings("ignore")

RANDOM_STATE = 42
ECFP_RADIUS = 2       # ECFP4
ECFP_N_BITS = 2048

POSITIVE_LABELS = {"vMost-DILI-Concern", "vLess-DILI-Concern"}
NEGATIVE_LABELS = {"vNo-DILI-Concern", "sider_inactive"}


def featurize_smiles(smiles_list, radius=ECFP_RADIUS, n_bits=ECFP_N_BITS):
    """Convert SMILES strings to ECFP bit-vector matrices using RDKit."""
    generator = rdFingerprintGenerator.GetMorganGenerator(
        radius=radius, fpSize=n_bits
    )
    features = np.zeros((len(smiles_list), n_bits), dtype=np.uint8)
    for i, smiles in enumerate(smiles_list):
        mol = Chem.MolFromSmiles(str(smiles)) if pd.notna(smiles) else None
        if mol is None:
            continue
        fp = generator.GetFingerprint(mol)
        ConvertToNumpyArray(fp, features[i])
    return features


def build_configurations(train_df, train_fp):
    """Build X/y arrays for MCNC, MCLCNC and all task configurations.

    Splits are 1-based inclusive row ranges of train.csv:
      MC (1-173), LC (174-433), NC (434-660), sider (661-923).
    """
    mc = train_df.iloc[0:173]
    lc = train_df.iloc[173:433]
    nc = train_df.iloc[433:660]
    sider = train_df.iloc[660:923]

    definitions = {
        "MCNC": (pd.concat([mc], axis=0), nc),
        "MCLCNC": (pd.concat([mc, lc], axis=0), nc),
        "all": (pd.concat([mc, lc], axis=0), pd.concat([nc, sider], axis=0)),
    }

    configs = {}
    for name, (pos_df, neg_df) in definitions.items():
        train_idx = np.concatenate(
            [pos_df.index.to_numpy(), neg_df.index.to_numpy()]
        )
        y = (
            train_df.loc[train_idx, "vDILIConcern"]
            .map(lambda v: 1 if v in POSITIVE_LABELS else 0)
            .to_numpy(dtype=int)
        )
        configs[name] = (train_fp[train_idx], y)
    return configs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Workspace root containing benchmark/datasets/dili and pred_results.",
    )
    args = parser.parse_args()
    base_dir = args.base_dir.resolve()

    data_dir = base_dir / "benchmark" / "datasets" / "dili"
    train_df = pd.read_csv(data_dir / "train.csv")
    test_df = pd.read_csv(data_dir / "test.csv")

    train_smiles = train_df["standardised_smiles"].astype(str).tolist()
    test_smiles = test_df["standardised_smiles"].astype(str).tolist()

    train_fp = featurize_smiles(train_smiles)
    test_fp = featurize_smiles(test_smiles)
    configs = build_configurations(train_df, train_fp)

    param_grid = {
        "n_estimators": [100, 300],
        "max_depth": [None, 20],
        "min_samples_leaf": [1, 2],
        "max_features": ["sqrt"],
    }

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
    output_dir = base_dir / "pred_results"
    output_dir.mkdir(parents=True, exist_ok=True)

    for data_conf, (X_train, y_train) in configs.items():
        rf = RandomForestClassifier(
            random_state=RANDOM_STATE,
            class_weight="balanced",
            n_jobs=1,
        )
        search = GridSearchCV(
            estimator=rf,
            param_grid=param_grid,
            scoring="roc_auc",
            cv=cv,
            n_jobs=1,
            refit=True,
            verbose=0,
        )
        search.fit(X_train, y_train)
        best_model = search.best_estimator_
        preds = best_model.predict(test_fp)
        labels = np.where(preds == 1, "DILI", "NoDILI")

        print(
            f"[{data_conf}] best CV ROC-AUC={search.best_score_:.4f} "
            f"params={search.best_params_}"
        )
        print(
            f"[{data_conf}] predicted DILI={int((preds == 1).sum())}, "
            f"NoDILI={int((preds == 0).sum())}"
        )

        out_path = output_dir / f"{data_conf}_RF.csv"
        pd.DataFrame(
            {
                "standardised_smiles": test_smiles,
                "label": labels,
            }
        ).to_csv(out_path, index=False)
        print(f"[{data_conf}] saved predictions to {out_path}")


if __name__ == "__main__":
    main()
