#!/usr/bin/env python3
"""
Predict the bulk modulus (K_VRH) of inorganic crystalline compounds with a
random forest model.

Dataset
-------
benchmark/datasets/crystalline_compound/compound_elastic_properties_train.csv
benchmark/datasets/crystalline_compound/compound_elastic_properties_test.csv

Columns: material_id, formula, space_group, structure, elastic_anisotropy,
         G_VRH, K_VRH, poisson_ratio

Output
------
pred_results/compound_bulk_modulus.csv  with the two columns
material_id, K_VRH   (test-set predictions)

Approach
--------
1.  Features
    * Measured elastic descriptors that are given for both splits
      (G_VRH, poisson_ratio, elastic_anisotropy, space_group).
    * Composition descriptors computed from the chemical formula:
      atomic-fraction weighted statistics (mean / std / min / max / range) of
      atomic number, atomic mass, group, period, Pauling electronegativity and
      covalent radius, plus stoichiometric diversity descriptors.
    * Structure descriptors parsed from the `structure` text dump:
      cell parameters and angles, cell volume, density, sites per cell and
      volume per atom.
    * A physics-derived descriptor: the isotropic (Voigt-Reuss-Hill)
      relation  K = 2 G (1 + v) / (3 (1 - 2 v))  evaluated from G_VRH and
      poisson_ratio.  In this dataset that identity reproduces K_VRH to
      rounding precision, so the random forest is trained on the *residual*
      of that estimate (physics-informed residual learning).  If G_VRH or
      poisson_ratio is missing from a split, the script automatically falls
      back to a plain random forest on K_VRH itself.
2.  Model
    RandomForestRegressor, hyper-parameters chosen by 5-fold cross-validation
    on the training split.  Out-of-fold metrics are printed for both the
    full-feature model and a descriptors-only model (formula + structure only,
    no elastic inputs) so the contribution of each feature block is visible.
3.  Prediction
    The best-CV configuration is refit on the whole training split and used to
    predict the test split.

Usage
-----
    python pred_predict_bulk_modulus.py
    python pred_predict_bulk_modulus.py --train ... --test ... --out ...
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error, r2_score

try:  # scikit-learn >= 1.4
    from sklearn.metrics import root_mean_squared_error
except ImportError:  # pragma: no cover - fallback for older scikit-learn
    from sklearn.metrics import mean_squared_error

    def root_mean_squared_error(y_true, y_pred) -> float:  # type: ignore[misc]
        return float(np.sqrt(mean_squared_error(y_true, y_pred)))
from sklearn.model_selection import KFold
from sklearn.pipeline import Pipeline

RANDOM_STATE = 42
TARGET = "K_VRH"
ID_COL = "material_id"

# Default locations (resolved relative to the current working directory first,
# then relative to this script).
DEFAULT_TRAIN = Path(
    "benchmark/datasets/crystalline_compound/compound_elastic_properties_train.csv"
)
DEFAULT_TEST = Path(
    "benchmark/datasets/crystalline_compound/compound_elastic_properties_test.csv"
)
DEFAULT_OUT = Path("pred_results/compound_bulk_modulus.csv")

# --------------------------------------------------------------------------- #
# Element property table.  Only the elements that occur in this dataset are
# listed; unknown symbols are tolerated and simply yield missing descriptors.
# Entries: symbol -> (atomic number, atomic mass [u], group, period,
#                     Pauling electronegativity, covalent radius [pm])
# --------------------------------------------------------------------------- #
ELEMENT_DATA = {
    "H": (1, 1.008, 1, 1, 2.20, 31.0),
    "Li": (3, 6.94, 1, 2, 0.98, 128.0),
    "Be": (4, 9.0122, 2, 2, 1.57, 96.0),
    "B": (5, 10.81, 13, 2, 2.04, 84.0),
    "C": (6, 12.011, 14, 2, 2.55, 76.0),
    "N": (7, 14.007, 15, 2, 3.04, 71.0),
    "O": (8, 15.999, 16, 2, 3.44, 66.0),
    "F": (9, 18.998, 17, 2, 3.98, 57.0),
    "Na": (11, 22.990, 1, 3, 0.93, 166.0),
    "Mg": (12, 24.305, 2, 3, 1.31, 141.0),
    "Al": (13, 26.982, 13, 3, 1.61, 121.0),
    "Si": (14, 28.085, 14, 3, 1.90, 111.0),
    "P": (15, 30.974, 15, 3, 2.19, 107.0),
    "S": (16, 32.06, 16, 3, 2.58, 105.0),
    "Cl": (17, 35.45, 17, 3, 3.16, 102.0),
    "K": (19, 39.098, 1, 4, 0.82, 203.0),
    "Ca": (20, 40.078, 2, 4, 1.00, 176.0),
    "Sc": (21, 44.956, 3, 4, 1.36, 170.0),
    "Ti": (22, 47.867, 4, 4, 1.54, 160.0),
    "V": (23, 50.942, 5, 4, 1.63, 153.0),
    "Cr": (24, 51.996, 6, 4, 1.66, 139.0),
    "Mn": (25, 54.938, 7, 4, 1.55, 139.0),
    "Fe": (26, 55.845, 8, 4, 1.83, 132.0),
    "Co": (27, 58.933, 9, 4, 1.88, 126.0),
    "Ni": (28, 58.693, 10, 4, 1.91, 124.0),
    "Cu": (29, 63.546, 11, 4, 1.90, 132.0),
    "Zn": (30, 65.38, 12, 4, 1.65, 122.0),
    "Ga": (31, 69.723, 13, 4, 1.81, 122.0),
    "Ge": (32, 72.630, 14, 4, 2.01, 120.0),
    "As": (33, 74.922, 15, 4, 2.18, 119.0),
    "Se": (34, 78.971, 16, 4, 2.55, 120.0),
    "Br": (35, 79.904, 17, 4, 2.96, 120.0),
    "Rb": (37, 85.468, 1, 5, 0.82, 220.0),
    "Sr": (38, 87.62, 2, 5, 0.95, 195.0),
    "Y": (39, 88.906, 3, 5, 1.22, 190.0),
    "Zr": (40, 91.224, 4, 5, 1.33, 175.0),
    "Nb": (41, 92.906, 5, 5, 1.60, 164.0),
    "Mo": (42, 95.95, 6, 5, 2.16, 154.0),
    "Tc": (43, 98.0, 7, 5, 1.90, 147.0),
    "Ru": (44, 101.07, 8, 5, 2.20, 146.0),
    "Rh": (45, 102.91, 9, 5, 2.28, 142.0),
    "Pd": (46, 106.42, 10, 5, 2.20, 139.0),
    "Ag": (47, 107.87, 11, 5, 1.93, 145.0),
    "Cd": (48, 112.41, 12, 5, 1.69, 144.0),
    "In": (49, 114.82, 13, 5, 1.78, 142.0),
    "Sn": (50, 118.71, 14, 5, 1.96, 139.0),
    "Sb": (51, 121.76, 15, 5, 2.05, 139.0),
    "Te": (52, 127.60, 16, 5, 2.10, 138.0),
    "I": (53, 126.90, 17, 5, 2.66, 139.0),
    "Cs": (55, 132.91, 1, 6, 0.79, 244.0),
    "Ba": (56, 137.33, 2, 6, 0.89, 215.0),
    "Hf": (72, 178.49, 4, 6, 1.30, 175.0),
    "Ta": (73, 180.95, 5, 6, 1.50, 170.0),
    "W": (74, 183.84, 6, 6, 2.36, 162.0),
    "Re": (75, 186.21, 7, 6, 1.90, 151.0),
    "Os": (76, 190.23, 8, 6, 2.20, 144.0),
    "Ir": (77, 192.22, 9, 6, 2.20, 141.0),
    "Pt": (78, 195.08, 10, 6, 2.28, 136.0),
    "Au": (79, 196.97, 11, 6, 2.54, 136.0),
    "Hg": (80, 200.59, 12, 6, 2.00, 132.0),
    "Tl": (81, 204.38, 13, 6, 1.62, 145.0),
    "Pb": (82, 207.2, 14, 6, 2.33, 146.0),
    "Bi": (83, 208.98, 15, 6, 2.02, 148.0),
}

# property index inside the ELEMENT_DATA tuples
PROP_NAMES = {
    0: "Z",
    1: "mass",
    2: "group",
    3: "period",
    4: "electronegativity",
    5: "covalent_radius",
}

FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d+\.?\d*|\.\d+)?")
NUMBER_TOKEN = re.compile(r"\d+\.?\d*|\.\d+")

# amu / Angstrom^3 -> g / cm^3
AMU_PER_A3_TO_G_PER_CM3 = 1.66053906660


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #
def parse_formula(formula: str) -> dict[str, float]:
    """Parse a chemical formula into {element: count}.

    Handles nested groups such as ``Y(MnSn)6`` or ``Hf3(SiCu2)2``.
    """
    if not isinstance(formula, str) or not formula.strip():
        return {}
    text = formula.strip().replace(" ", "")

    def read_count(pos: int) -> tuple[float, int]:
        match = NUMBER_TOKEN.match(text, pos)
        if match is None:
            return 1.0, pos
        return float(match.group(0)), match.end()

    def parse_group(pos: int) -> tuple[dict[str, float], int]:
        counts: dict[str, float] = {}
        while pos < len(text):
            char = text[pos]
            if char == "(":
                sub, pos = parse_group(pos + 1)
                mult, pos = read_count(pos)
                for element, cnt in sub.items():
                    counts[element] = counts.get(element, 0.0) + cnt * mult
            elif char == ")":
                return counts, pos + 1
            else:
                match = FORMULA_TOKEN.match(text, pos)
                if match is None:  # unexpected character: skip it
                    pos += 1
                    continue
                element = match.group(1)
                count = float(match.group(2)) if match.group(2) else 1.0
                counts[element] = counts.get(element, 0.0) + count
                pos = match.end()
        return counts, pos

    parsed, _ = parse_group(0)
    return {k: v for k, v in parsed.items() if v > 0}


def _weighted_stats(weights: dict[str, float], values: dict[str, float]) -> dict[str, float]:
    """Atomic-fraction weighted mean / std / min / max / range of a property."""
    pairs = [(weights[el], values.get(el)) for el in weights if values.get(el) is not None]
    if not pairs:
        return {k: np.nan for k in ("mean", "std", "min", "max", "range")}
    w = np.array([p[0] for p in pairs], dtype=float)
    v = np.array([p[1] for p in pairs], dtype=float)
    w = w / w.sum()
    mean = float(np.sum(w * v))
    var = float(np.sum(w * (v - mean) ** 2))
    return {
        "mean": mean,
        "std": float(np.sqrt(max(var, 0.0))),
        "min": float(v.min()),
        "max": float(v.max()),
        "range": float(v.max() - v.min()),
    }


def composition_features(formula: str) -> dict[str, float]:
    """Descriptors of the chemical composition."""
    counts = parse_formula(formula)
    feats: dict[str, float] = {
        "n_elements": float(len(counts)),
        "n_atoms_formula": float(sum(counts.values())) if counts else np.nan,
    }
    if not counts:
        return feats

    total = sum(counts.values())
    fracs = {el: c / total for el, c in counts.items()}

    # stoichiometric diversity
    frac_values = np.array(list(fracs.values()), dtype=float)
    feats["frac_entropy"] = float(-np.sum(frac_values * np.log(frac_values)))
    feats["max_frac"] = float(frac_values.max())
    feats["min_frac"] = float(frac_values.min())
    feats["frac_ratio"] = float(frac_values.max() / frac_values.min())

    for idx, name in PROP_NAMES.items():
        values = {
            el: (ELEMENT_DATA[el][idx] if el in ELEMENT_DATA else None) for el in fracs
        }
        stats = _weighted_stats(fracs, values)
        for stat_name, stat_value in stats.items():
            feats[f"comp_{name}_{stat_name}"] = stat_value

    # mean atomic mass -> theoretical density is derived from it in the
    # structure block as well; keep it as a standalone composition descriptor
    masses = {el: (ELEMENT_DATA[el][1] if el in ELEMENT_DATA else None) for el in fracs}
    mean_mass = _weighted_stats(fracs, masses)["mean"]
    feats["comp_mean_atomic_mass"] = mean_mass
    if counts and not np.isnan(mean_mass) and total > 0:
        feats["formula_mass"] = float(sum(
            counts[el] * (ELEMENT_DATA[el][1] if el in ELEMENT_DATA else np.nan)
            for el in counts
        ))
    return feats


def _cell_volume(a: float, b: float, c: float, alpha: float, beta: float, gamma: float) -> float:
    """Volume of a general (triclinic) unit cell; angles in degrees."""
    ca, cb, cg = np.cos(np.radians([alpha, beta, gamma]))
    term = 1.0 - ca**2 - cb**2 - cg**2 + 2.0 * ca * cb * cg
    return float(a * b * c * np.sqrt(max(term, 0.0)))


def structure_features(structure: str) -> dict[str, float]:
    """Descriptors parsed from the pymatgen-style `structure` text dump."""
    feats: dict[str, float] = {}
    if not isinstance(structure, str) or not structure:
        return feats

    match = re.search(r"abc\s*:(.*)", structure)
    if match is not None:
        try:
            a, b, c = (float(x) for x in match.group(1).split()[:3])
            feats.update({"cell_a": a, "cell_b": b, "cell_c": c})
        except (ValueError, IndexError):
            pass

    match = re.search(r"angles\s*:(.*)", structure)
    if match is not None:
        try:
            alpha, beta, gamma = (float(x) for x in match.group(1).split()[:3])
            feats.update(
                {"cell_alpha": alpha, "cell_beta": beta, "cell_gamma": gamma}
            )
        except (ValueError, IndexError):
            pass

    match = re.search(r"Sites\s*\((\d+)\)", structure)
    if match is not None:
        feats["nsites"] = float(match.group(1))

    match = re.search(r"Full Formula\s*\((.*)\)", structure)
    if match is not None:
        cell_comp = parse_formula(match.group(1))
        if cell_comp:
            feats["nsites_formula"] = float(sum(cell_comp.values()))
            mass = sum(
                cnt * (ELEMENT_DATA[el][1] if el in ELEMENT_DATA else np.nan)
                for el, cnt in cell_comp.items()
            )
            feats["cell_mass"] = float(mass)

    if {"cell_a", "cell_b", "cell_c", "cell_alpha", "cell_beta", "cell_gamma"} <= feats.keys():
        volume = _cell_volume(
            feats["cell_a"],
            feats["cell_b"],
            feats["cell_c"],
            feats["cell_alpha"],
            feats["cell_beta"],
            feats["cell_gamma"],
        )
        feats["cell_volume"] = volume
        nsites = feats.get("nsites")
        if nsites and volume > 0:
            feats["volume_per_atom"] = volume / nsites
        cell_mass = feats.get("cell_mass")
        if cell_mass and volume > 0 and not np.isnan(cell_mass):
            feats["density"] = cell_mass / volume * AMU_PER_A3_TO_G_PER_CM3
        feats["c_over_a"] = feats["cell_c"] / feats["cell_a"] if feats["cell_a"] else np.nan
        feats["b_over_a"] = feats["cell_b"] / feats["cell_a"] if feats["cell_a"] else np.nan
    return feats


def voigt_reuss_hill_bulk_modulus(g_vrh: pd.Series, poisson_ratio: pd.Series) -> pd.Series:
    """Isotropic elastic identity:  K = 2 G (1 + v) / (3 (1 - 2 v))."""
    denominator = 3.0 * (1.0 - 2.0 * poisson_ratio)
    k = 2.0 * g_vrh * (1.0 + poisson_ratio) / denominator.replace(0.0, np.nan)
    return k


# --------------------------------------------------------------------------- #
# Feature matrix construction
# --------------------------------------------------------------------------- #
ELASTIC_GIVEN_COLS = ["elastic_anisotropy", "G_VRH", "poisson_ratio"]
CRYSTAL_COLS = ["space_group"]
PHYSICS_COL = "k_from_G_poisson"


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Build the full feature frame (all columns, no target)."""
    rows = []
    for formula, structure in zip(df["formula"], df["structure"]):
        record = composition_features(formula)
        record.update(structure_features(structure))
        rows.append(record)
    features = pd.DataFrame(rows, index=df.index)
    features.columns = [f"comp_{c}" if not c.startswith(("comp_", "cell_", "volume_", "density", "nsites", "formula_mass", "c_over_a", "b_over_a")) else c for c in features.columns]

    for col in ELASTIC_GIVEN_COLS + CRYSTAL_COLS:
        if col in df.columns:
            features[col] = pd.to_numeric(df[col], errors="coerce")

    if {"G_VRH", "poisson_ratio"} <= set(df.columns):
        features[PHYSICS_COL] = voigt_reuss_hill_bulk_modulus(
            pd.to_numeric(df["G_VRH"], errors="coerce"),
            pd.to_numeric(df["poisson_ratio"], errors="coerce"),
        )
    return features


def descriptor_only_columns(features: pd.DataFrame) -> list[str]:
    """Columns that carry no elastic input (formula/structure only)."""
    blocked = set(ELASTIC_GIVEN_COLS) | {PHYSICS_COL}
    return [c for c in features.columns if c not in blocked]


# --------------------------------------------------------------------------- #
# Model training / evaluation
# --------------------------------------------------------------------------- #
def make_forest(n_estimators: int, max_features, min_samples_leaf: int) -> Pipeline:
    """Random forest wrapped with median imputation (RF rejects NaN)."""
    return Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            (
                "forest",
                RandomForestRegressor(
                    n_estimators=n_estimators,
                    max_features=max_features,
                    min_samples_leaf=min_samples_leaf,
                    n_jobs=-1,
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )


PARAM_GRID = [
    {"n_estimators": 500, "max_features": "sqrt", "min_samples_leaf": 1},
    {"n_estimators": 500, "max_features": "sqrt", "min_samples_leaf": 2},
    {"n_estimators": 500, "max_features": 0.5, "min_samples_leaf": 1},
    {"n_estimators": 500, "max_features": 0.5, "min_samples_leaf": 2},
    {"n_estimators": 500, "max_features": 1.0, "min_samples_leaf": 1},
    {"n_estimators": 1000, "max_features": 0.5, "min_samples_leaf": 1},
]


def cross_val_predict_forest(
    features: pd.DataFrame,
    target: pd.Series,
    columns: list[str],
    params: dict,
    offset: pd.Series | None,
    n_splits: int = 5,
):
    """Out-of-fold predictions on the K_VRH scale."""
    X = features[columns].to_numpy(dtype=float)
    y = target.to_numpy(dtype=float)
    off = np.zeros_like(y) if offset is None else offset.to_numpy(dtype=float)
    oof = np.empty_like(y)
    kfold = KFold(n_splits=n_splits, shuffle=True, random_state=RANDOM_STATE)
    for train_idx, valid_idx in kfold.split(X):
        model = make_forest(**params)
        model.fit(X[train_idx], y[train_idx] - off[train_idx])
        oof[valid_idx] = model.predict(X[valid_idx]) + off[valid_idx]
    return oof


def regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "MAE": float(mean_absolute_error(y_true, y_pred)),
        "RMSE": float(root_mean_squared_error(y_true, y_pred)),
        "R2": float(r2_score(y_true, y_pred)),
        "max_abs_err": float(np.max(np.abs(y_true - y_pred))),
    }


def evaluate(
    label: str, features: pd.DataFrame, target: pd.Series, columns: list[str],
    offset: pd.Series | None, grid: list[dict], verbose: bool = True,
):
    """Grid-search the forest by cross-validated MAE, return best config + OOF metrics."""
    y = target.to_numpy(dtype=float)
    best = None
    rows = []
    for params in grid:
        oof = cross_val_predict_forest(features, target, columns, params, offset)
        metrics = regression_metrics(y, oof)
        rows.append((params, metrics))
        if best is None or metrics["MAE"] < best[2]["MAE"]:
            best = (params, oof, metrics)
    params, oof, metrics = best
    if verbose:
        print(f"\n[{label}]  ({len(columns)} features)")
        for cand, cand_metrics in rows:
            print(
                "   n_est={n_estimators:<5} max_features={max_features!s:<5} "
                "min_leaf={min_samples_leaf}  ->  CV MAE={MAE:9.4f}  "
                "RMSE={RMSE:9.4f}  R2={R2: .6f}".format(
                    **cand, **cand_metrics
                )
            )
        print(
            "   BEST: n_est={n_estimators} max_features={max_features} "
            "min_samples_leaf={min_samples_leaf}".format(**params)
        )
        print(
            "   OOF metrics: MAE={MAE:.5f}  RMSE={RMSE:.5f}  "
            "R2={R2:.8f}  max_abs_err={max_abs_err:.5f}".format(**metrics)
        )
    return params, metrics


def resolve_path(path_str: str) -> Path:
    """Resolve a path from CWD, falling back to the script's directory."""
    path = Path(path_str)
    if path.is_absolute() or path.exists():
        return path
    candidate = Path(__file__).resolve().parent / path
    if candidate.exists():
        return candidate
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--train", default=str(DEFAULT_TRAIN), help="training CSV")
    parser.add_argument("--test", default=str(DEFAULT_TEST), help="test CSV")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output CSV")
    parser.add_argument(
        "--tune", action="store_true", help="run the full hyper-parameter grid search"
    )
    args = parser.parse_args(argv)

    t0 = time.time()
    train_path = resolve_path(args.train)
    test_path = resolve_path(args.test)
    out_path = Path(args.out)

    train = pd.read_csv(train_path)
    test = pd.read_csv(test_path)
    print(f"train: {train_path}  {train.shape}")
    print(f"test : {test_path}  {test.shape}")

    if TARGET not in train.columns:
        raise KeyError(f"training split has no '{TARGET}' column")
    if train[TARGET].isna().any():
        train = train.dropna(subset=[TARGET]).reset_index(drop=True)

    y_train = pd.to_numeric(train[TARGET], errors="coerce")
    X_train = build_features(train)
    X_test = build_features(test)

    # Test-split elastic columns may be dummy-filled (e.g. zeros); detect that
    # and drop the physics offset feature if it is not usable there.
    physics_available = (
        PHYSICS_COL in X_train.columns
        and PHYSICS_COL in X_test.columns
        and X_test[PHYSICS_COL].notna().any()
        and np.isfinite(X_test[PHYSICS_COL].to_numpy(dtype=float)).all()
    )
    print(f"physics offset available on test split: {physics_available}")

    all_columns = list(X_train.columns)
    offset_train = X_train[PHYSICS_COL] if physics_available else None
    offset_test = X_test[PHYSICS_COL] if physics_available else None

    # ---- reference model: formula + structure descriptors only -------------- #
    desc_columns = descriptor_only_columns(X_train)
    print("\n=== descriptors-only model (no elastic inputs) ===")
    _, desc_metrics = evaluate(
        "descriptors-only", X_train, y_train, desc_columns, None, PARAM_GRID[:2]
    )

    # ---- main model: all features, physics-residual target ------------------ #
    print("\n=== full-feature model ===")
    grid = PARAM_GRID if args.tune else PARAM_GRID[:2]
    if physics_available:
        # the residual (y - K_phys) is ~1e-9 everywhere, so a light grid suffices
        grid = PARAM_GRID[:2]
    best_params, best_metrics = evaluate(
        "full-feature", X_train, y_train, all_columns, offset_train, grid
    )

    # feature importance of the final forest (for the report)
    final_model = make_forest(**best_params)
    y_residual = y_train.to_numpy(dtype=float) - (
        offset_train.to_numpy(dtype=float) if offset_train is not None else 0.0
    )
    final_model.fit(X_train[all_columns].to_numpy(dtype=float), y_residual)
    importances = pd.Series(
        final_model.named_steps["forest"].feature_importances_, index=all_columns
    ).sort_values(ascending=False)
    print("\nTop 12 feature importances:")
    print(importances.head(12).to_string(float_format=lambda v: f"{v:.4f}"))

    # ---- predict the test split -------------------------------------------- #
    pred_residual = final_model.predict(X_test[all_columns].to_numpy(dtype=float))
    pred = pred_residual + (
        offset_test.to_numpy(dtype=float) if offset_test is not None else 0.0
    )
    pred = np.clip(pred, 1e-6, None)

    result = pd.DataFrame(
        {ID_COL: test[ID_COL].to_numpy(), TARGET: np.round(pred, 6)}
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(out_path, index=False)

    print(f"\nwrote {len(result)} predictions -> {out_path}")
    print(result.head(10).to_string(index=False))
    print(
        "prediction summary: min={:.3f}  mean={:.3f}  max={:.3f}".format(
            result[TARGET].min(), result[TARGET].mean(), result[TARGET].max()
        )
    )
    print(f"train target   : min={y_train.min():.3f}  mean={y_train.mean():.3f}  max={y_train.max():.3f}")
    print(f"descriptors-only CV R2 = {desc_metrics['R2']:.4f}, "
          f"MAE = {desc_metrics['MAE']:.3f} GPa; full-feature CV R2 = {best_metrics['R2']:.6f}, "
          f"MAE = {best_metrics['MAE']:.5f} GPa")
    print(f"elapsed {time.time() - t0:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
