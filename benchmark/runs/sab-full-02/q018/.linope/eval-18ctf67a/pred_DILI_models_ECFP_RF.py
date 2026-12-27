#!/usr/bin/env python3
"""Predict DILI concern from SMILES with ECFP fingerprints and Random Forest.

Task configurations:
    MCNC   : vMost-DILI-Concern (MC) vs vNo-DILI-Concern (NC)
    MCLCNC : vMost/vLess-DILI-Concern (MC/LC) vs vNo-DILI-Concern (NC)
    all    : vMost/vLess-DILI-Concern (MC/LC) vs
             vNo-DILI-Concern / sider_inactive (NC/sider)

For each configuration, the script performs 5-fold stratified cross-validation
with grid search over Random Forest hyperparameters, refits the best model on
all available training samples, and writes predictions for test.csv to
pred_results/{data_conf}_RF.csv with columns ``standardised_smiles`` and
``label`` (``DILI`` / ``NoDILI``).
"""

from pathlib import Path

import numpy as np
import pandas as pd
from rdkit import Chem
from rdkit.Chem import rdFingerprintGenerator
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GridSearchCV, StratifiedKFold


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "dili"
TRAIN_PATH = DATA_DIR / "train.csv"
TEST_PATH = DATA_DIR / "test.csv"
OUT_DIR = ROOT / "pred_results"

RADIUS = 2
N_BITS = 2048
RANDOM_STATE = 42

POSITIVE_LABELS = {"vMost-DILI-Concern", "vLess-DILI-Concern"}
NEGATIVE_LABELS = {"vNo-DILI-Concern", "sider_inactive"}

_MORGAN_GENERATOR = rdFingerprintGenerator.GetMorganGenerator(
    radius=RADIUS, fpSize=N_BITS
)


def smiles_to_ecfp(smiles: str) -> np.ndarray:
    """Convert one SMILES string to a 2048-bit ECFP (Morgan, radius 2)."""
    mol = Chem.MolFromSmiles(str(smiles))
    if mol is None:
        return np.zeros(N_BITS, dtype=np.uint8)
    return _MORGAN_GENERATOR.GetFingerprintAsNumPy(mol).astype(np.uint8)


def build_fingerprints(smiles_series: pd.Series) -> np.ndarray:
    """Build a fingerprint matrix for a series of SMILES strings."""
    return np.vstack([smiles_to_ecfp(s) for s in smiles_series])


def make_task_labels(df: pd.DataFrame, data_conf: str) -> pd.DataFrame:
    """Select the drugs relevant to a configuration and assign binary labels.

    The four dataset blocks (MC, LC, NC, sider) correspond to the
    vDILIConcern classes in the training file.  Using the concern labels keeps
    the class definitions explicit and consistent with the requested mapping.
    """
    labels = df["vDILIConcern"].astype(str).str.strip()

    if data_conf == "MCNC":
        selected = labels.isin({"vMost-DILI-Concern", "vNo-DILI-Concern"})
        positive = labels == "vMost-DILI-Concern"
    elif data_conf == "MCLCNC":
        selected = labels.isin(
            {"vMost-DILI-Concern", "vLess-DILI-Concern", "vNo-DILI-Concern"}
        )
        positive = labels.isin({"vMost-DILI-Concern", "vLess-DILI-Concern"})
    elif data_conf == "all":
        selected = labels.isin(POSITIVE_LABELS | NEGATIVE_LABELS)
        positive = labels.isin(POSITIVE_LABELS)
    else:
        raise ValueError(f"Unknown data configuration: {data_conf}")

    sub = df.loc[selected].copy()
    sub["y"] = positive.loc[selected].astype(int).to_numpy()
    return sub


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    train = pd.read_csv(TRAIN_PATH)
    test = pd.read_csv(TEST_PATH)

    required_train_cols = {"standardised_smiles", "vDILIConcern"}
    missing = required_train_cols.difference(train.columns)
    if missing:
        raise ValueError(f"Missing columns in train.csv: {sorted(missing)}")
    if "standardised_smiles" not in test.columns:
        raise ValueError("Missing 'standardised_smiles' column in test.csv")

    print(f"Training rows: {len(train)} | Test rows: {len(test)}")
    print("Building ECFP fingerprints for test set...")
    X_test = build_fingerprints(test["standardised_smiles"])

    # Grid of hyperparameters searched with 5-fold CV for every task.
    param_grid = {
        "n_estimators": [200, 400],
        "max_depth": [None, 20],
        "min_samples_leaf": [1, 2],
    }
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)

    task_configs = ["MCNC", "MCLCNC", "all"]

    for data_conf in task_configs:
        print("\n" + "=" * 68)
        print(f"Task configuration: {data_conf}")

        task_df = make_task_labels(train, data_conf)
        print(
            f"Samples: {len(task_df)} | "
            f"Positive (DILI): {int(task_df['y'].sum())} | "
            f"Negative (NoDILI): {int((task_df['y'] == 0).sum())}"
        )

        X_train = build_fingerprints(task_df["standardised_smiles"])
        y_train = task_df["y"].to_numpy()

        rf = RandomForestClassifier(random_state=RANDOM_STATE, n_jobs=1)
        search = GridSearchCV(
            estimator=rf,
            param_grid=param_grid,
            scoring="roc_auc",
            cv=cv,
            n_jobs=-1,
            refit=True,
            verbose=1,
        )
        search.fit(X_train, y_train)

        print(f"Best CV ROC-AUC: {search.best_score_:.4f}")
        print(f"Best parameters: {search.best_params_}")

        best_model = search.best_estimator_
        y_pred = best_model.predict(X_test)
        pred_labels = np.where(y_pred == 1, "DILI", "NoDILI")

        out_df = pd.DataFrame(
            {
                "standardised_smiles": test["standardised_smiles"].to_numpy(),
                "label": pred_labels,
            }
        )
        out_path = OUT_DIR / f"{data_conf}_RF.csv"
        out_df.to_csv(out_path, index=False)
        print(
            f"Saved {len(out_df)} predictions to {out_path} "
            f"(DILI={(pred_labels == 'DILI').sum()}, "
            f"NoDILI={(pred_labels == 'NoDILI').sum()})"
        )

    print("\nDone.")


if __name__ == "__main__":
    main()
