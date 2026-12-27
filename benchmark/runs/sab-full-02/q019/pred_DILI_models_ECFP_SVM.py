#!/usr/bin/env python
"""Train ECFP + SVM models for Drug-Induced Liver Injury (DILI) prediction.

The training data are split into four groups by row number (1-based):
    MC    : 1-173
    LC    : 174-433
    NC    : 434-660
    sider : 661-923

Three binary task configurations are built from these groups:
    MCNC   : MC (positive) vs NC (negative)
    MCLCNC : MC + LC (positive) vs NC (negative)
    all    : MC + LC (positive) vs NC + sider-inactive (negative)

vDILIConcern labels are mapped as:
    vMost-DILI-Concern, vLess-DILI-Concern -> positive (1, DILI)
    vNo-DILI-Concern, sider_inactive        -> negative (0, NoDILI)

For every configuration, an RBF-kernel SVM is tuned with stratified
cross-validation (ECFP/Morgan fingerprints as features). The best estimator
is refitted on all training examples of the configuration and used to
predict the compounds in test.csv.

Outputs:
    pred_results/{data_conf}_SVM.csv
with columns ``standardised_smiles`` and ``label`` (DILI / NoDILI).
"""

from pathlib import Path
import sys

import numpy as np
import pandas as pd
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem
from sklearn.model_selection import GridSearchCV, StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

RDLogger.DisableLog("rdApp.*")

ROOT = Path(__file__).resolve().parent
RADIUS = 2
N_BITS = 2048


def find_dataset_file(name: str) -> Path:
    """Locate train.csv / test.csv under the expected dataset directories."""
    candidates = [
        ROOT / "benchmark" / "datasets" / "dili" / name,
        ROOT / "benchmark" / "datasets" / "dili" / "dili" / name,
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(
        f"Could not find {name}; looked in: {', '.join(str(p) for p in candidates)}"
    )


def smiles_to_ecfp(smiles: str) -> np.ndarray:
    """Convert a SMILES string into a binary ECFP bit vector."""
    mol = Chem.MolFromSmiles(str(smiles)) if pd.notna(smiles) else None
    if mol is None:
        # Invalid SMILES: return an all-zero fingerprint so that rows stay aligned.
        return np.zeros(N_BITS, dtype=np.float32)
    fp = AllChem.GetMorganFingerprintAsBitVect(
        mol, radius=RADIUS, nBits=N_BITS, useChirality=True
    )
    arr = np.zeros((N_BITS,), dtype=np.float32)
    fp_bits = np.frombuffer(fp.ToBitString().encode("ascii"), dtype=np.uint8) - 48
    arr[:] = fp_bits.astype(np.float32)
    return arr


def featurize(smiles_series: pd.Series) -> np.ndarray:
    """Featurize all SMILES, reusing fingerprints for duplicate structures."""
    cache = {}
    rows = []
    for smiles in smiles_series:
        if smiles not in cache:
            cache[smiles] = smiles_to_ecfp(smiles)
        rows.append(cache[smiles])
    return np.vstack(rows)


def label_from_concern(concern: str) -> int:
    """Map vDILIConcern to binary DILI concern."""
    if concern in ("vMost-DILI-Concern", "vLess-DILI-Concern"):
        return 1
    if concern in ("vNo-DILI-Concern", "sider_inactive"):
        return 0
    raise ValueError(f"Unknown vDILIConcern value: {concern}")


def make_splits(train: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Split the training dataframe into MC/LC/NC/sider by 1-based row range."""
    # Ranges are 1-based and inclusive: MC 1-173, LC 174-433,
    # NC 434-660, sider 661-923.
    ranges = {
        "MC": (1, 173),
        "LC": (174, 433),
        "NC": (434, 660),
        "sider": (661, 923),
    }
    row_number = np.arange(1, len(train) + 1)
    splits = {}
    for name, (start, end) in ranges.items():
        mask = (row_number >= start) & (row_number <= end)
        splits[name] = train.loc[mask].copy()
    return splits


def build_configurations(
    splits: dict[str, pd.DataFrame],
) -> dict[str, tuple[pd.DataFrame, pd.DataFrame]]:
    """Create MCNC, MCLCNC, and all configurations as (pos_df, neg_df)."""
    configs = {
        "MCNC": (
            pd.concat([splits["MC"]], ignore_index=True),
            pd.concat([splits["NC"]], ignore_index=True),
        ),
        "MCLCNC": (
            pd.concat([splits["MC"], splits["LC"]], ignore_index=True),
            pd.concat([splits["NC"]], ignore_index=True),
        ),
        "all": (
            pd.concat([splits["MC"], splits["LC"]], ignore_index=True),
            pd.concat([splits["NC"], splits["sider"]], ignore_index=True),
        ),
    }
    return configs


def train_and_predict(
    pos_df: pd.DataFrame,
    neg_df: pd.DataFrame,
    test_smiles: pd.Series,
    data_conf: str,
) -> pd.DataFrame:
    """Cross-validate, tune, refit and predict for one task configuration."""
    train_df = pd.concat([pos_df, neg_df], ignore_index=True)
    # Labels are derived from vDILIConcern (MC/LC -> 1, NC/sider -> 0).
    y = train_df["vDILIConcern"].map(label_from_concern).to_numpy(dtype=int)
    X_train = featurize(train_df["standardised_smiles"])
    X_test = featurize(test_smiles)

    print(
        f"[{data_conf}] training rows={len(train_df)} "
        f"(positive={int(y.sum())}, negative={int((y == 0).sum())}), "
        f"features={X_train.shape[1]}"
    )

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    # SVM with RBF kernel; scaling is harmless for binary fingerprints and
    # keeps the pipeline well-defined. Hyperparameters searched by 5-fold CV.
    pipe = Pipeline(
        [
            ("scaler", StandardScaler(with_mean=False)),
            (
                "svm",
                SVC(kernel="rbf", class_weight="balanced", random_state=42),
            ),
        ]
    )
    param_grid = {
        "svm__C": [0.1, 1.0, 10.0, 100.0],
        "svm__gamma": ["scale", 0.01, 0.001, 0.0001],
    }
    search = GridSearchCV(
        pipe,
        param_grid=param_grid,
        scoring="roc_auc",
        cv=cv,
        n_jobs=-1,
        refit=True,
        verbose=0,
    )
    search.fit(X_train, y)
    print(
        f"[{data_conf}] best params={search.best_params_} "
        f"cv roc_auc={search.best_score_:.4f}"
    )

    best_estimator = search.best_estimator_
    y_pred = best_estimator.predict(X_test)
    labels = np.where(y_pred == 1, "DILI", "NoDILI")

    out = pd.DataFrame(
        {
            "standardised_smiles": test_smiles.to_numpy(),
            "label": labels,
        }
    )
    return out


def main() -> int:
    train_path = find_dataset_file("train.csv")
    test_path = find_dataset_file("test.csv")

    train = pd.read_csv(train_path)
    test = pd.read_csv(test_path)

    splits = make_splits(train)
    for name, df in splits.items():
        print(
            f"Split {name}: n={len(df)}, labels="
            f"{df['vDILIConcern'].value_counts().to_dict()}"
        )

    configs = build_configurations(splits)
    test_smiles = test["standardised_smiles"]

    out_dir = ROOT / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)

    for data_conf, (pos_df, neg_df) in configs.items():
        result = train_and_predict(pos_df, neg_df, test_smiles, data_conf)
        out_path = out_dir / f"{data_conf}_SVM.csv"
        result.to_csv(out_path, index=False)
        print(f"[{data_conf}] saved {len(result)} predictions to {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
