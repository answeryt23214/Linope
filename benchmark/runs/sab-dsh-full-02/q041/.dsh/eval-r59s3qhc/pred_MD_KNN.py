"""Train KNN models for DILI prediction on molecular-descriptor features.

For each training split definition (MCNC, MCLCNC, all), hyperparameters are
selected by stratified cross-validation on the corresponding training examples,
the best pipeline is refit on all examples of that split, and predictions for
the test compounds are written to:

    pred_results/MD_<data_split>_KNN.csv

Each output file is the original test table with an added ``label`` column
containing ``DILI`` or ``NoDILI``.
"""

from pathlib import Path
import warnings

import numpy as np
import pandas as pd
from sklearn.feature_selection import SelectKBest, VarianceThreshold, f_classif
from sklearn.model_selection import GridSearchCV, StratifiedKFold
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "dili_MD"
RESULT_DIR = BASE_DIR / "pred_results"

POSITIVE_LABELS = {"vMost-DILI-Concern", "vLess-DILI-Concern"}
NEGATIVE_LABELS = {"vNo-DILI-Concern", "sider_inactive"}

SPLIT_LABEL_SETS = {
    # Most-DILI-Concern vs No-DILI-Concern
    "MCNC": {"vMost-DILI-Concern", "vNo-DILI-Concern"},
    # Most-DILI-Concern + Less-DILI-Concern vs No-DILI-Concern
    "MCLCNC": {
        "vMost-DILI-Concern",
        "vLess-DILI-Concern",
        "vNo-DILI-Concern",
    },
    # All training compounds (sider_inactive treated as NoDILI)
    "all": {
        "vMost-DILI-Concern",
        "vLess-DILI-Concern",
        "vNo-DILI-Concern",
        "sider_inactive",
    },
}


def load_data():
    descriptors = pd.read_csv(DATA_DIR / "mol_descriptors_training.csv")
    metadata = pd.read_csv(
        DATA_DIR / "standardized_compounds_excl_ambiguous_cluster.csv"
    )
    test = pd.read_csv(DATA_DIR / "test.csv")

    feature_cols = [c for c in descriptors.columns if c != "Unnamed: 0"]
    X_train_all = descriptors[feature_cols].to_numpy(dtype=np.float64)
    X_test = test[feature_cols].to_numpy(dtype=np.float64)
    labels = metadata["vDILIConcern"].astype(str).to_numpy()

    if len(labels) != len(X_train_all):
        raise ValueError("Training descriptors and metadata have different lengths.")

    return X_train_all, labels, X_test, test


def build_pipeline():
    return Pipeline(
        [
            ("variance", VarianceThreshold()),
            ("scaler", StandardScaler()),
            ("selector", SelectKBest(score_func=f_classif)),
            ("knn", KNeighborsClassifier()),
        ]
    )


def train_and_predict(X_train, y_train, X_test):
    pipeline = build_pipeline()
    param_grid = {
        "selector__k": [25, 50, 100, 200, 400, "all"],
        "knn__n_neighbors": [3, 5, 7, 9, 11, 15, 21],
        "knn__weights": ["uniform", "distance"],
        "knn__metric": ["euclidean", "manhattan"],
    }

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    search = GridSearchCV(
        pipeline,
        param_grid=param_grid,
        scoring="accuracy",
        cv=cv,
        n_jobs=1,
        refit=True,
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        search.fit(X_train, y_train)
        y_pred = search.predict(X_test)

    return y_pred, search.best_params_, search.best_score_


def main():
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    X_train_all, labels, X_test, test_df = load_data()

    for split_name, allowed_labels in SPLIT_LABEL_SETS.items():
        mask = np.isin(labels, list(allowed_labels))
        X_train = X_train_all[mask]
        y_train = np.isin(labels[mask], list(POSITIVE_LABELS)).astype(int)

        if len(np.unique(y_train)) < 2:
            raise ValueError(f"Split {split_name} does not contain both classes.")

        y_pred, best_params, best_cv_score = train_and_predict(
            X_train, y_train, X_test
        )
        pred_labels = np.where(y_pred == 1, "DILI", "NoDILI")

        output = test_df.copy()
        output["label"] = pred_labels
        output_path = RESULT_DIR / f"MD_{split_name}_KNN.csv"
        output.to_csv(output_path, index=False)

        print(
            f"[{split_name}] n_train={len(X_train)} best_cv_accuracy="
            f"{best_cv_score:.4f} best_params={best_params} "
            f"pred_counts={dict(zip(*np.unique(pred_labels, return_counts=True)))} "
            f"-> {output_path}"
        )


if __name__ == "__main__":
    main()
