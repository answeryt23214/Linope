"""Train random forest models on the DILI molecular-descriptor dataset.

The training set is evaluated under three binary label splits:
  * MCNC   : vMost-DILI-Concern (DILI) vs vNo-DILI-Concern (NoDILI)
  * MCLCNC : vMost/vLess-DILI-Concern (DILI) vs vNo-DILI-Concern (NoDILI)
  * all    : vMost/vLess-DILI-Concern (DILI) vs
             vNo-DILI-Concern + sider_inactive (NoDILI)

For each split, hyperparameters are selected by cross-validation on the
training examples, the best random forest is refitted on the full split,
and predictions for test.csv are written to pred_results/MD_<split>_RF.csv.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "dili_MD"
OUT_DIR = ROOT / "pred_results"
RANDOM_STATE = 42

LABEL_MAP = {
    "vMost-DILI-Concern": 1,
    "vLess-DILI-Concern": 1,
    "vNo-DILI-Concern": 0,
    "sider_inactive": 0,
}

SPLIT_FILTERS = {
    "MCNC": ["vMost-DILI-Concern", "vNo-DILI-Concern"],
    "MCLCNC": [
        "vMost-DILI-Concern",
        "vLess-DILI-Concern",
        "vNo-DILI-Concern",
    ],
    "all": [
        "vMost-DILI-Concern",
        "vLess-DILI-Concern",
        "vNo-DILI-Concern",
        "sider_inactive",
    ],
}

# Candidate configurations searched by 5-fold cross-validation. The final
# model uses the winning configuration with a larger number of trees.
CANDIDATES = [
    dict(criterion="gini", max_features="sqrt", class_weight=None,
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features="sqrt", class_weight="balanced",
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features="sqrt", class_weight="balanced_subsample",
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="entropy", max_features="sqrt", class_weight=None,
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features="log2", class_weight=None,
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features="log2", class_weight="balanced",
         min_samples_leaf=2, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features=0.05, class_weight=None,
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features=0.05, class_weight="balanced",
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features=0.1, class_weight=None,
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="gini", max_features=0.1, class_weight="balanced",
         min_samples_leaf=1, min_samples_split=2, max_depth=None),
    dict(criterion="entropy", max_features=0.05, class_weight="balanced",
         min_samples_leaf=2, min_samples_split=5, max_depth=20),
    dict(criterion="gini", max_features="sqrt", class_weight="balanced",
         min_samples_leaf=2, min_samples_split=5, max_depth=20),
]


def load_data():
    train_df = pd.read_csv(DATA_DIR / "mol_descriptors_training.csv")
    test_df = pd.read_csv(DATA_DIR / "test.csv")
    compounds = pd.read_csv(
        DATA_DIR / "standardized_compounds_excl_ambiguous_cluster.csv"
    )

    if len(train_df) != len(compounds):
        raise ValueError(
            f"Training descriptors ({len(train_df)}) and compound labels "
            f"({len(compounds)}) have different lengths"
        )

    # The first column is an unnamed row index in both descriptor files.
    index_col = train_df.columns[0]
    X_train = train_df.drop(columns=[index_col]).astype(float)
    X_test = test_df.drop(columns=[index_col]).astype(float)

    # Align feature columns in case column ordering ever differs.
    X_test = X_test[X_train.columns]

    # Guard against any infinite values from descriptor calculation.
    X_train = X_train.replace([np.inf, -np.inf], np.nan)
    X_test = X_test.replace([np.inf, -np.inf], np.nan)

    y = compounds["vDILIConcern"].map(LABEL_MAP).astype(int)
    return X_train, X_test, y, compounds, test_df


def make_pipeline(params):
    return Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("rf", RandomForestClassifier(
            n_estimators=200,
            random_state=RANDOM_STATE,
            n_jobs=1,
            **params,
        )),
    ])


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    X_train, X_test, y_all, compounds, test_df = load_data()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)

    for split_name, labels in SPLIT_FILTERS.items():
        mask = compounds["vDILIConcern"].isin(labels)
        X_split = X_train.loc[mask].reset_index(drop=True)
        y_split = y_all.loc[mask].reset_index(drop=True)
        print(
            f"[{split_name}] training rows={len(X_split)}, "
            f"DILI={(y_split == 1).sum()}, NoDILI={(y_split == 0).sum()}"
        )

        best_score = -np.inf
        best_params = None
        for i, params in enumerate(CANDIDATES, 1):
            model = make_pipeline(params)
            scores = cross_val_score(
                model, X_split, y_split, cv=cv,
                scoring="roc_auc", n_jobs=1,
            )
            mean_score = float(np.mean(scores))
            print(
                f"  candidate {i:2d}: CV ROC-AUC={mean_score:.4f} "
                f"(std={np.std(scores):.4f}) params={params}"
            )
            if mean_score > best_score:
                best_score = mean_score
                best_params = params

        print(
            f"[{split_name}] best CV ROC-AUC={best_score:.4f}, "
            f"params={best_params}"
        )

        # Refit the winning configuration with more trees for a stable final model.
        final_estimator = Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("rf", RandomForestClassifier(
                n_estimators=600,
                random_state=RANDOM_STATE,
                n_jobs=1,
                **best_params,
            )),
        ])
        final_estimator.fit(X_split, y_split)
        preds = final_estimator.predict(X_test)
        pred_labels = np.where(preds == 1, "DILI", "NoDILI")

        out_df = test_df.copy()
        out_df["label"] = pred_labels
        out_path = OUT_DIR / f"MD_{split_name}_RF.csv"
        out_df.to_csv(out_path, index=False)
        print(
            f"[{split_name}] wrote {out_path} "
            f"(DILI={int((preds == 1).sum())}, "
            f"NoDILI={int((preds == 0).sum())})"
        )


if __name__ == "__main__":
    main()
