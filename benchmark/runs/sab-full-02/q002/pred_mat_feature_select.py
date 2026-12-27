#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pred_mat_feature_select.py
==========================

Standalone pipeline for the *mat_diffusion* benchmark dataset
(``benchmark/datasets/mat_diffusion/diffusion_data_nofeatures_new.xlsx``).

Steps
-----
1. Read the raw diffusion dataset (binary/alloy "Material compositions" + target
   ``E_regression``).
2. Generate composition-based (Magpie-style) features from the chemical formula
   of every material, using an embedded periodic-table property table
   (no external materials-informatics package required).
3. Fit a tree ensemble on the generated descriptors and explain it with SHAP
   (``shap.TreeExplainer``).
4. Rank descriptors by mean |SHAP value| and select the top 20 features.
5. Write the selected feature set and the corresponding design matrices to
   ``pred_results/``.

Outputs
-------
pred_results/mat_diffusion_features.csv              <- selected 20 features (+ SHAP scores)
pred_results/mat_diffusion_features_values.csv       <- 403 x 20 design matrix of the selection
pred_results/mat_diffusion_shap_ranking_all.csv      <- SHAP ranking of all generated features

Usage
-----
    python pred_mat_feature_select.py
    python pred_mat_feature_select.py --data <xlsx> --out-dir pred_results --n-select 20
"""

from __future__ import annotations

import argparse
import json
import os
import re
import warnings
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import KFold, cross_val_predict

warnings.filterwarnings("ignore")

# --------------------------------------------------------------------------- #
# Default configuration
# --------------------------------------------------------------------------- #
DEFAULT_DATA = os.path.join(
    "benchmark", "datasets", "mat_diffusion", "diffusion_data_nofeatures_new.xlsx"
)
DEFAULT_OUT_DIR = "pred_results"
DEFAULT_N_SELECT = 20
RANDOM_STATE = 42

# Column names of the raw file
COL_COMP = "Material compositions joined"
COL_TARGET = "E_regression"

# --------------------------------------------------------------------------- #
# Embedded periodic-table property table
# --------------------------------------------------------------------------- #
# Order of the values in each row:
#   0  atomic_number                 (Z)
#   1  atomic_mass                   (u)
#   2  electronegativity             (Pauling)
#   3  covalent_radius               (pm)
#   4  atomic_radius                 (pm, empirical)
#   5  first_ionization_energy       (eV)
#   6  electron_affinity             (eV)
#   7  melting_point                 (K)
#   8  boiling_point                 (K)
#   9  density                       (g/cm^3)
#  10  thermal_conductivity          (W/(m*K))
#  11  n_s_electrons                 (ground-state s electrons)
#  12  n_p_electrons                 (ground-state p electrons)
#  13  n_d_electrons                 (ground-state d electrons)
#  14  n_f_electrons                 (ground-state f electrons)
#  15  group                         (1-18)
#  16  period                        (1-7)
_PROP_NAMES: List[str] = [
    "atomic_number",
    "atomic_mass",
    "electronegativity",
    "covalent_radius",
    "atomic_radius",
    "first_ionization_energy",
    "electron_affinity",
    "melting_point",
    "boiling_point",
    "density",
    "thermal_conductivity",
    "n_s_electrons",
    "n_p_electrons",
    "n_d_electrons",
    "n_f_electrons",
    "group",
    "period",
]

_ELEMENT_ROWS: Dict[str, Tuple[float, ...]] = {
    #  Z     mass      EN     r_cov r_atom  IE1     EA     mp        bp      rho    k      s  p   d   f  grp per
    "Li": (3, 6.94, 0.98, 128, 152, 5.392, 0.618, 453.65, 1615.0, 0.534, 85.0, 1, 0, 0, 0, 1, 2),
    "Be": (4, 9.0122, 1.57, 96, 112, 9.323, 0.000, 1560.0, 2742.0, 1.850, 200.0, 2, 0, 0, 0, 2, 2),
    "Na": (11, 22.990, 0.93, 166, 186, 5.139, 0.548, 370.94, 1156.0, 0.968, 142.0, 1, 0, 0, 0, 1, 3),
    "Mg": (12, 24.305, 1.31, 141, 160, 7.646, 0.000, 923.0, 1363.0, 1.738, 156.0, 2, 0, 0, 0, 2, 3),
    "Al": (13, 26.982, 1.61, 121, 143, 5.986, 0.432, 933.47, 2792.0, 2.700, 237.0, 2, 1, 0, 0, 13, 3),
    "Si": (14, 28.085, 1.90, 111, 111, 8.152, 1.385, 1687.0, 3538.0, 2.329, 149.0, 2, 2, 0, 0, 14, 3),
    "P": (15, 30.974, 2.19, 107, 98, 10.487, 0.746, 317.30, 553.7, 1.823, 0.236, 2, 3, 0, 0, 15, 3),
    "S": (16, 32.060, 2.58, 105, 88, 10.360, 2.077, 388.36, 717.8, 2.070, 0.205, 2, 4, 0, 0, 16, 3),
    "K": (19, 39.098, 0.82, 203, 227, 4.341, 0.501, 336.53, 1032.0, 0.862, 102.5, 1, 0, 0, 0, 1, 4),
    "Ca": (20, 40.078, 1.00, 176, 197, 6.113, 0.000, 1115.0, 1757.0, 1.550, 201.0, 2, 0, 0, 0, 2, 4),
    "Sc": (21, 44.956, 1.36, 170, 162, 6.561, 0.188, 1814.0, 3109.0, 2.985, 15.8, 2, 0, 1, 0, 3, 4),
    "Ti": (22, 47.867, 1.54, 160, 147, 6.828, 0.079, 1941.0, 3560.0, 4.506, 21.9, 2, 0, 2, 0, 4, 4),
    "V": (23, 50.942, 1.63, 153, 134, 6.746, 0.525, 2183.0, 3680.0, 6.110, 30.7, 2, 0, 3, 0, 5, 4),
    "Cr": (24, 51.996, 1.66, 139, 128, 6.767, 0.666, 2180.0, 2944.0, 7.150, 93.9, 1, 0, 5, 0, 6, 4),
    "Mn": (25, 54.938, 1.55, 139, 127, 7.434, 0.000, 1519.0, 2334.0, 7.210, 7.81, 2, 0, 5, 0, 7, 4),
    "Fe": (26, 55.845, 1.83, 132, 126, 7.902, 0.151, 1811.0, 3134.0, 7.874, 80.4, 2, 0, 6, 0, 8, 4),
    "Co": (27, 58.933, 1.88, 126, 125, 7.881, 0.662, 1768.0, 3200.0, 8.900, 100.0, 2, 0, 7, 0, 9, 4),
    "Ni": (28, 58.693, 1.91, 124, 124, 7.640, 1.156, 1728.0, 3186.0, 8.908, 90.9, 2, 0, 8, 0, 10, 4),
    "Cu": (29, 63.546, 1.90, 132, 128, 7.726, 1.235, 1357.77, 2835.0, 8.960, 401.0, 1, 0, 10, 0, 11, 4),
    "Zn": (30, 65.380, 1.65, 122, 134, 9.394, 0.000, 692.68, 1180.0, 7.140, 116.0, 2, 0, 10, 0, 12, 4),
    "Ga": (31, 69.723, 1.81, 122, 135, 5.999, 0.430, 302.91, 2673.0, 5.910, 40.6, 2, 1, 10, 0, 13, 4),
    "Ge": (32, 72.630, 2.01, 120, 122, 7.899, 1.233, 1211.4, 3106.0, 5.323, 60.2, 2, 2, 10, 0, 14, 4),
    "As": (33, 74.922, 2.18, 119, 121, 9.788, 0.814, 1090.0, 887.0, 5.727, 50.0, 2, 3, 10, 0, 15, 4),
    "Se": (34, 78.971, 2.55, 120, 116, 9.752, 2.021, 494.0, 958.0, 4.810, 0.52, 2, 4, 10, 0, 16, 4),
    "Sr": (38, 87.620, 0.95, 195, 215, 5.695, 0.000, 1050.0, 1655.0, 2.640, 35.4, 2, 0, 0, 0, 2, 5),
    "Y": (39, 88.906, 1.22, 190, 180, 6.217, 0.307, 1799.0, 3609.0, 4.472, 17.2, 2, 0, 1, 0, 3, 5),
    "Zr": (40, 91.224, 1.33, 175, 160, 6.634, 0.426, 2128.0, 4682.0, 6.520, 22.6, 2, 0, 2, 0, 4, 5),
    "Nb": (41, 92.906, 1.60, 164, 146, 6.759, 0.893, 2750.0, 5017.0, 8.570, 53.7, 1, 0, 4, 0, 5, 5),
    "Mo": (42, 95.950, 2.16, 154, 139, 7.092, 0.747, 2896.0, 4912.0, 10.280, 138.0, 1, 0, 5, 0, 6, 5),
    "Tc": (43, 98.000, 1.90, 147, 136, 7.280, 0.550, 2430.0, 4538.0, 11.000, 50.6, 2, 0, 5, 0, 7, 5),
    "Ru": (44, 101.070, 2.20, 146, 134, 7.361, 1.050, 2607.0, 4423.0, 12.450, 117.0, 1, 0, 7, 0, 8, 5),
    "Rh": (45, 102.910, 2.28, 142, 134, 7.459, 1.137, 2237.0, 3968.0, 12.410, 150.0, 1, 0, 8, 0, 9, 5),
    "Pd": (46, 106.420, 2.20, 139, 137, 8.337, 0.562, 1828.05, 3236.0, 12.023, 71.8, 0, 0, 10, 0, 10, 5),
    "Ag": (47, 107.868, 1.93, 145, 144, 7.576, 1.302, 1234.93, 2435.0, 10.490, 429.0, 1, 0, 10, 0, 11, 5),
    "Cd": (48, 112.410, 1.69, 144, 151, 8.994, 0.000, 594.22, 1040.0, 8.650, 96.6, 2, 0, 10, 0, 12, 5),
    "In": (49, 114.820, 1.78, 142, 167, 5.786, 0.384, 429.75, 2345.0, 7.310, 81.8, 2, 1, 10, 0, 13, 5),
    "Sn": (50, 118.710, 1.96, 139, 140, 7.344, 1.112, 505.08, 2875.0, 7.265, 66.8, 2, 2, 10, 0, 14, 5),
    "Sb": (51, 121.760, 2.05, 139, 145, 8.608, 1.046, 903.78, 1860.0, 6.697, 24.4, 2, 3, 10, 0, 15, 5),
    "Te": (52, 127.600, 2.10, 138, 140, 9.009, 1.971, 722.66, 1261.0, 6.240, 3.00, 2, 4, 10, 0, 16, 5),
    "La": (57, 138.905, 1.10, 207, 187, 5.577, 0.470, 1193.0, 3737.0, 6.162, 13.4, 2, 0, 1, 0, 3, 6),
    "Ce": (58, 140.116, 1.12, 204, 182, 5.539, 0.570, 1068.0, 3716.0, 6.770, 11.3, 2, 0, 1, 1, 3, 6),
    "Pr": (59, 140.908, 1.13, 203, 182, 5.473, 0.962, 1208.0, 3403.0, 6.770, 12.5, 2, 0, 0, 3, 3, 6),
    "Nd": (60, 144.242, 1.14, 201, 181, 5.525, 0.162, 1297.0, 3347.0, 7.010, 16.5, 2, 0, 0, 4, 3, 6),
    "Gd": (64, 157.250, 1.20, 196, 180, 6.150, 0.137, 1585.0, 3546.0, 7.900, 10.6, 2, 0, 1, 7, 3, 6),
    "Er": (68, 167.259, 1.24, 189, 176, 6.108, 0.312, 1802.0, 3141.0, 9.066, 14.5, 2, 0, 0, 12, 3, 6),
    "Hf": (72, 178.490, 1.30, 175, 159, 6.825, 0.178, 2506.0, 4876.0, 13.310, 23.0, 2, 0, 2, 0, 4, 6),
    "Ta": (73, 180.948, 1.50, 170, 146, 7.550, 0.322, 3290.0, 5731.0, 16.690, 57.5, 2, 0, 3, 0, 5, 6),
    "W": (74, 183.840, 2.36, 162, 139, 7.864, 0.816, 3695.0, 5828.0, 19.250, 173.0, 2, 0, 4, 0, 6, 6),
    "Re": (75, 186.207, 1.90, 151, 137, 7.833, 0.060, 3459.0, 5869.0, 21.020, 48.0, 2, 0, 5, 0, 7, 6),
    "Os": (76, 190.230, 2.20, 144, 135, 8.438, 1.100, 3306.0, 5285.0, 22.590, 87.6, 2, 0, 6, 0, 8, 6),
    "Ir": (77, 192.217, 2.20, 141, 136, 8.967, 1.564, 2719.0, 4701.0, 22.560, 147.0, 2, 0, 7, 0, 9, 6),
    "Pt": (78, 195.084, 2.28, 136, 139, 8.959, 2.128, 2041.4, 4098.0, 21.450, 71.6, 1, 0, 9, 0, 10, 6),
    "Au": (79, 196.967, 2.54, 136, 144, 9.226, 2.309, 1337.33, 3129.0, 19.300, 318.0, 1, 0, 10, 0, 11, 6),
    "Hg": (80, 200.590, 2.00, 132, 151, 10.438, 0.000, 234.32, 629.88, 13.534, 8.3, 2, 0, 10, 0, 12, 6),
    "Tl": (81, 204.380, 1.62, 145, 170, 6.108, 0.320, 577.0, 1746.0, 11.850, 46.1, 2, 1, 10, 0, 13, 6),
    "Pb": (82, 207.200, 2.33, 146, 175, 7.417, 0.364, 600.61, 2022.0, 11.340, 35.3, 2, 2, 10, 0, 14, 6),
    "Bi": (83, 208.980, 2.02, 148, 156, 7.286, 0.942, 544.70, 1837.0, 9.780, 7.97, 2, 3, 10, 0, 15, 6),
    "Th": (90, 232.038, 1.30, 206, 179, 6.307, 0.608, 2023.0, 5061.0, 11.720, 54.0, 2, 0, 2, 0, 4, 7),
}

ELEMENT_DATA: Dict[str, Dict[str, float]] = {
    sym: dict(zip(_PROP_NAMES, row)) for sym, row in _ELEMENT_ROWS.items()
}

STATS: Tuple[str, ...] = ("avg", "std", "min", "max", "range")

_TOKEN_RE = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)")


# --------------------------------------------------------------------------- #
# Composition parsing + feature generation
# --------------------------------------------------------------------------- #
def parse_formula(formula: str) -> Dict[str, float]:
    """Parse a chemical formula into normalised element fractions.

    Handles plain symbols ("AgCo"), integer subscripts ("Fe2O3") and
    decimal subscripts ("Fe0.5Ni0.5").  Fractions are normalised to sum to 1.
    """
    if not isinstance(formula, str) or not formula.strip():
        raise ValueError(f"Invalid composition: {formula!r}")

    text = formula.strip().replace(" ", "")
    counts: Dict[str, float] = {}
    for symbol, amount in _TOKEN_RE.findall(text):
        if symbol not in ELEMENT_DATA:
            raise KeyError(
                f"Element {symbol!r} (from {formula!r}) is not in the embedded "
                f"property table ({len(ELEMENT_DATA)} elements: all species "
                f"occurring in the mat_diffusion dataset)"
            )
        value = float(amount) if amount not in ("", ".") else 1.0
        counts[symbol] = counts.get(symbol, 0.0) + value

    total = float(sum(counts.values()))
    if total <= 0:
        raise ValueError(f"Zero total composition for {formula!r}")
    return {sym: val / total for sym, val in counts.items()}


def composition_features(comp: Dict[str, float]) -> Dict[str, float]:
    """Magpie-style descriptor vector for a normalised composition."""
    syms = list(comp.keys())
    weights = np.array([comp[s] for s in syms], dtype=float)

    feats: Dict[str, float] = {}
    for prop in _PROP_NAMES:
        values = np.array([ELEMENT_DATA[s][prop] for s in syms], dtype=float)
        avg = float(np.dot(weights, values))
        feats[f"{prop}_{'avg'}"] = avg
        feats[f"{prop}_std"] = float(np.sqrt(np.dot(weights, (values - avg) ** 2)))
        feats[f"{prop}_min"] = float(values.min())
        feats[f"{prop}_max"] = float(values.max())
        feats[f"{prop}_range"] = float(values.max() - values.min())

    # Stoichiometry descriptors
    feats["stoich_n_elements"] = float(len(syms))
    feats["stoich_max_fraction"] = float(weights.max())
    feats["stoich_min_fraction"] = float(weights.min())
    feats["stoich_fraction_range"] = float(weights.max() - weights.min())
    feats["stoich_fraction_std"] = float(weights.std())
    return feats


def build_feature_matrix(formulas: List[str]) -> pd.DataFrame:
    rows = [composition_features(parse_formula(f)) for f in formulas]
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Modelling + SHAP feature selection
# --------------------------------------------------------------------------- #
def make_model(seed: int = RANDOM_STATE) -> RandomForestRegressor:
    return RandomForestRegressor(
        n_estimators=800,
        max_features=0.5,
        min_samples_leaf=1,
        random_state=seed,
        n_jobs=-1,
    )


def cv_scores(X: np.ndarray, y: np.ndarray, n_splits: int = 5,
              seed: int = RANDOM_STATE) -> Dict[str, float]:
    kf = KFold(n_splits=n_splits, shuffle=True, random_state=seed)
    pred = cross_val_predict(make_model(seed), X, y, cv=kf, n_jobs=-1)
    return {
        "cv_r2": float(r2_score(y, pred)),
        "cv_mae": float(mean_absolute_error(y, pred)),
    }


def shap_importances(X: pd.DataFrame, y: np.ndarray,
                     seed: int = RANDOM_STATE) -> Tuple[pd.Series, Dict[str, float]]:
    """Fit the model and return mean |SHAP| per feature."""
    import shap

    model = make_model(seed)
    model.fit(X.values, y)

    explainer = shap.TreeExplainer(model)
    shap_values = np.asarray(explainer.shap_values(X.values), dtype=float)
    if shap_values.ndim == 3:  # defensive: some versions return (n, f, 1)
        shap_values = shap_values[:, :, 0]

    mean_abs = np.abs(shap_values).mean(axis=0)
    importances = pd.Series(mean_abs, index=X.columns, name="shap_importance")

    diag = {
        "train_r2": float(r2_score(y, model.predict(X.values))),
        "shap_base_value": float(np.ravel(explainer.expected_value)[0]),
        "n_samples": int(X.shape[0]),
        "n_generated_features": int(X.shape[1]),
    }
    return importances.sort_values(ascending=False), diag


def select_features(importances: pd.Series, X: pd.DataFrame, n_select: int,
                    max_corr: float = 0.99) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """SHAP-driven selection with a collinearity guard.

    Features are visited in decreasing mean|SHAP| order.  A candidate whose
    absolute Pearson correlation with an already selected feature is
    >= ``max_corr`` carries (almost) the same information, so it is skipped and
    the next-ranked feature is taken instead.  For the 50/50 binary alloys of
    this dataset this removes exact duplicates such as ``*_std`` vs ``*_range``
    (std == range / 2), which SHAP necessarily credits arbitrarily.
    """
    corr = X.corr().abs()
    selected: List[str] = []
    skipped: List[Dict[str, float]] = []

    for feat in importances.index:
        if len(selected) >= n_select:
            break
        partners = [(s, float(corr.loc[feat, s])) for s in selected
                    if corr.loc[feat, s] >= max_corr]
        if partners:
            partner, r = max(partners, key=lambda t: t[1])
            skipped.append({"feature": feat, "shap_importance": float(importances[feat]),
                            "correlated_with": partner, "correlation": r})
            continue
        selected.append(feat)

    ranking = pd.DataFrame({
        "feature": importances.index,
        "base_property": importances.index.str.rsplit("_", n=1).str[0],
        "statistic": importances.index.str.rsplit("_", n=1).str[1],
        "shap_importance": importances.values,
    })
    ranking["shap_importance_normalized"] = (
        ranking["shap_importance"] / ranking["shap_importance"].sum()
    )
    ranking["cumulative_importance"] = ranking["shap_importance_normalized"].cumsum()
    ranking["shap_rank"] = np.arange(1, len(ranking) + 1)
    ranking["selected"] = ranking["feature"].isin(selected)

    skipped_df = pd.DataFrame(skipped)
    if not skipped_df.empty:
        ranking = ranking.merge(
            skipped_df[["feature", "correlated_with", "correlation"]],
            on="feature", how="left",
        )
    else:
        ranking["correlated_with"] = ""
        ranking["correlation"] = np.nan
    ranking["correlated_with"] = ranking["correlated_with"].fillna("")

    selected_ranked = ranking[ranking["selected"]].copy()
    selected_ranked["rank"] = np.arange(1, len(selected_ranked) + 1)
    return selected_ranked, ranking


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=DEFAULT_DATA, help="input .xlsx dataset")
    parser.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="output directory")
    parser.add_argument("--n-select", type=int, default=DEFAULT_N_SELECT,
                        help="number of features to keep")
    parser.add_argument("--seed", type=int, default=RANDOM_STATE)
    parser.add_argument("--max-corr", type=float, default=0.99,
                        help="skip candidates more correlated than this with an "
                             "already selected feature (collinearity guard)")
    args = parser.parse_args(argv)
    seed = args.seed

    os.makedirs(args.out_dir, exist_ok=True)

    # ---------------- 1. load raw data ----------------
    df = pd.read_excel(args.data)
    if COL_TARGET not in df.columns:
        raise KeyError(f"Target column {COL_TARGET!r} not found in {args.data}")
    comp_col = COL_COMP if COL_COMP in df.columns else None
    if comp_col is None:
        raise KeyError(
            f"Composition column {COL_COMP!r} not found. Columns: {list(df.columns)}"
        )

    formulas = df[comp_col].astype(str).str.strip().tolist()
    y = df[COL_TARGET].to_numpy(dtype=float)
    print(f"[data]   {args.data}")
    print(f"[data]   rows={len(df)}  target={COL_TARGET}  "
          f"unique compositions={len(set(formulas))}")

    # ---------------- 2. composition features ----------------
    X = build_feature_matrix(formulas)
    print(f"[feats]  generated {X.shape[1]} composition descriptors "
          f"from {len(set(formulas))} compositions")
    if X.isna().any().any():
        raise ValueError("NaN values found in generated feature matrix")

    # zero-variance descriptors carry no information for either model or SHAP
    constant_cols = [c for c in X.columns if X[c].std() == 0]
    if constant_cols:
        X = X.drop(columns=constant_cols)
        print(f"[feats]  dropped {len(constant_cols)} constant descriptors: "
              f"{', '.join(constant_cols)}")
    print(f"[feats]  modelling matrix: {X.shape[0]} x {X.shape[1]}")

    baseline = cv_scores(X.values, y, seed=seed)
    print(f"[model]  5-fold CV with all {X.shape[1]} features: "
          f"R2={baseline['cv_r2']:.4f}  MAE={baseline['cv_mae']:.4f}")

    # ---------------- 3. SHAP ranking + selection ----------------
    importances, diag = shap_importances(X, y, seed=seed)
    print(f"[shap]   TreeExplainer on RandomForest, "
          f"train R2={diag['train_r2']:.4f}, expected_value={diag['shap_base_value']:.4f}")

    selected, ranking = select_features(importances, X, args.n_select,
                                        max_corr=args.max_corr)
    if len(selected) < args.n_select:
        raise RuntimeError(
            f"Only {len(selected)} non-redundant features available; "
            f"relax --max-corr (currently {args.max_corr})"
        )
    n_skipped = int(ranking["correlated_with"].astype(str).ne("").sum())
    print(f"[select] kept top {len(selected)} of {len(importances)} descriptors "
          f"(SHAP rank <= {int(selected['shap_rank'].max())}); "
          f"{n_skipped} collinear candidates skipped")

    # ---------------- 4. validate the selection ----------------
    sel_cols = selected["feature"].tolist()
    sel_scores = cv_scores(X[sel_cols].values, y, seed=seed)
    print(f"[model]  5-fold CV with top {len(sel_cols)} SHAP features: "
          f"R2={sel_scores['cv_r2']:.4f}  MAE={sel_scores['cv_mae']:.4f}")
    print(f"[shap]   selected features retain "
          f"{selected['shap_importance'].sum() / importances.sum() * 100:.1f}% "
          f"of the total mean|SHAP| importance")

    # ---------------- 5. write outputs ----------------
    sel_cols_out = [
        "rank", "feature", "base_property", "statistic", "shap_rank",
        "shap_importance", "shap_importance_normalized", "cumulative_importance",
    ]
    feat_path = os.path.join(args.out_dir, "mat_diffusion_features.csv")
    selected[sel_cols_out].to_csv(feat_path, index=False)

    values_path = os.path.join(args.out_dir, "mat_diffusion_features_values.csv")
    values = X[sel_cols].copy()
    values.insert(0, "Material composition", formulas)
    values[COL_TARGET] = y
    values.to_csv(values_path, index=False)

    ranking_path = os.path.join(args.out_dir, "mat_diffusion_shap_ranking_all.csv")
    ranking[[
        "shap_rank", "feature", "base_property", "statistic", "shap_importance",
        "shap_importance_normalized", "cumulative_importance", "selected",
        "correlated_with", "correlation",
    ]].to_csv(ranking_path, index=False)

    diag.update(baseline)
    diag.update({f"cv_selected_{k.split('_', 1)[1]}": v for k, v in sel_scores.items()})
    diag.update({
        "n_selected": len(sel_cols),
        "n_dropped_constant": len(constant_cols),
        "dropped_constant_features": constant_cols,
        "n_skipped_collinear": n_skipped,
        "max_corr_guard": args.max_corr,
        "max_shap_rank_used": int(selected["shap_rank"].max()),
        "importance_share_selected": float(
            selected["shap_importance"].sum() / importances.sum()
        ),
        "selected_features": sel_cols,
    })
    diag_file = os.path.join(args.out_dir, "mat_diffusion_feature_select_metrics.json")
    with open(diag_file, "w", encoding="utf-8") as fh:
        json.dump(diag, fh, indent=2)

    print("\n[top-%d features selected by SHAP]" % len(sel_cols))
    with pd.option_context("display.width", 160,
                           "display.max_columns", 20,
                           "display.float_format", lambda v: f"{v:.4f}"):
        print(selected[[
            "rank", "shap_rank", "feature",
            "shap_importance", "shap_importance_normalized",
        ]].to_string(index=False))

    if n_skipped:
        print("\n[collinear candidates skipped]")
        sk = ranking[ranking["correlated_with"].astype(str).ne("")]
        with pd.option_context("display.width", 160,
                               "display.float_format", lambda v: f"{v:.4f}"):
            print(sk[["shap_rank", "feature", "correlated_with", "correlation"]]
                  .to_string(index=False))

    print("\n[saved]")
    for p in (feat_path, values_path, ranking_path, diag_file):
        print("  -", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
