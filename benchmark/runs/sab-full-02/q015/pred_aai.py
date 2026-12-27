"""Train a toxicity (AMES) classifier and write test predictions.

The program uses the pre-computed RDKit descriptor features shipped with the
dataset together with Morgan count/bit fingerprints and MACCS keys generated
from the SMILES strings.  An ensemble of gradient-boosted trees (LightGBM)
and random/extra-trees models is used to predict the probability that a drug
is positive (mutagenic/toxic).
"""
import os
import warnings

import numpy as np
import pandas as pd

from rdkit import Chem, RDLogger
from rdkit.Chem import MACCSkeys, rdFingerprintGenerator

from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
from sklearn.metrics import roc_auc_score

import lightgbm as lgb

warnings.filterwarnings("ignore")
RDLogger.DisableLog("rdApp.*")


def load_split(data_dir, split):
    df = pd.read_csv(os.path.join(data_dir, split + ".csv"))
    npz_path = os.path.join(data_dir, split + ".npz")
    if os.path.exists(npz_path):
        feats = np.load(npz_path)["features"].astype(np.float32)
    else:
        feats = np.zeros((len(df), 0), dtype=np.float32)
    return df, feats


def build_fingerprints(smiles_list, mgen2, mgen3):
    rows = []
    for smi in smiles_list:
        mol = Chem.MolFromSmiles(str(smi))
        if mol is None:
            rows.append(np.zeros(2048 + 2048 + 167 + 1, dtype=np.float32))
            continue
        m2 = mgen2.GetFingerprintAsNumPy(mol).astype(np.float32)
        m3 = mgen3.GetFingerprintAsNumPy(mol).astype(np.float32)
        maccs = np.array(MACCSkeys.GenMACCSKeys(mol), dtype=np.float32)
        rows.append(np.concatenate([m2, m3, maccs, [1.0]]))
    return np.vstack(rows)


def main():
    data_dir = os.path.join("benchmark", "datasets", "ames")

    train_df, train_feat = load_split(data_dir, "train")
    val_df, val_feat = load_split(data_dir, "val")
    test_df, test_feat = load_split(data_dir, "test")

    # Additional fingerprint features derived directly from the SMILES.
    mgen2 = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=2048)
    mgen3 = rdFingerprintGenerator.GetMorganGenerator(radius=3, fpSize=2048)

    train_fp = build_fingerprints(train_df["Drug"], mgen2, mgen3)
    val_fp = build_fingerprints(val_df["Drug"], mgen2, mgen3)
    test_fp = build_fingerprints(test_df["Drug"], mgen2, mgen3)

    X_train = np.hstack([train_feat, train_fp])
    X_val = np.hstack([val_feat, val_fp])
    X_test = np.hstack([test_feat, test_fp])
    y_train = train_df["Y"].astype(int).values
    y_val = val_df["Y"].astype(int).values

    # Combined training data used for the final models.
    X_all = np.vstack([X_train, X_val])
    y_all = np.concatenate([y_train, y_val])

    lgb_configs = [
        dict(num_leaves=31, learning_rate=0.03, feature_fraction=0.7,
             bagging_fraction=0.8, min_child_samples=20, lambda_l2=1.0),
        dict(num_leaves=63, learning_rate=0.02, feature_fraction=0.5,
             bagging_fraction=0.8, min_child_samples=10, lambda_l2=3.0),
        dict(num_leaves=15, learning_rate=0.04, feature_fraction=0.35,
             bagging_fraction=0.7, min_child_samples=30, lambda_l2=10.0),
    ]
    seeds = [42, 2024]

    test_probs = []
    val_probs_for_selection = []

    # LightGBM ensemble.  Use validation data for early stopping, then refit
    # on train+val for the final test predictions.
    for cfg in lgb_configs:
        for seed in seeds:
            model = lgb.LGBMClassifier(
                objective="binary",
                metric="auc",
                n_estimators=1500,
                bagging_freq=1,
                verbose=-1,
                n_jobs=-1,
                random_state=seed,
                **cfg,
            )
            model.fit(
                X_train,
                y_train,
                eval_set=[(X_val, y_val)],
                eval_metric="auc",
                callbacks=[lgb.early_stopping(100, verbose=False)],
            )
            best_iter = model.best_iteration_ or model.n_estimators
            val_probs_for_selection.append(model.predict_proba(X_val)[:, 1])

            final_model = lgb.LGBMClassifier(
                objective="binary",
                n_estimators=max(50, int(best_iter * 1.10)),
                bagging_freq=1,
                verbose=-1,
                n_jobs=-1,
                random_state=seed,
                **cfg,
            )
            final_model.fit(X_all, y_all)
            test_probs.append(final_model.predict_proba(X_test)[:, 1])

    # Random forest and extremely randomized trees on the full training data.
    rf = RandomForestClassifier(
        n_estimators=800,
        max_features="sqrt",
        min_samples_leaf=1,
        n_jobs=-1,
        random_state=42,
    )
    rf.fit(X_all, y_all)
    test_probs.append(rf.predict_proba(X_test)[:, 1])

    et = ExtraTreesClassifier(
        n_estimators=800,
        max_features="sqrt",
        min_samples_leaf=1,
        n_jobs=-1,
        random_state=42,
    )
    et.fit(X_all, y_all)
    test_probs.append(et.predict_proba(X_test)[:, 1])

    # Average the predicted probabilities.  All models output probabilities
    # in [0, 1], and averaging them yields a well-behaved probability score.
    y_pred = np.mean(np.vstack(test_probs), axis=0)
    y_pred = np.clip(y_pred, 1e-6, 1.0 - 1e-6)

    # Report the early-stopped models' validation AUC for information.
    if val_probs_for_selection:
        val_auc = roc_auc_score(y_val, np.mean(np.vstack(val_probs_for_selection), axis=0))
        print("Validation AUC (base models): {:.4f}".format(val_auc))

    out_dir = "pred_results"
    os.makedirs(out_dir, exist_ok=True)
    out_df = pd.DataFrame(
        {
            "Drug_ID": test_df["Drug_ID"],
            "Drug": test_df["Drug"],
            "Y": y_pred,
        }
    )
    out_path = os.path.join(out_dir, "aai_preds.csv")
    out_df.to_csv(out_path, index=False)
    print("Saved predictions to", out_path)


if __name__ == "__main__":
    main()
