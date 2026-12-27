"""Generate composition-based material features and select the top 20 with SHAP.

Dataset: benchmark/datasets/mat_diffusion/diffusion_data_nofeatures_new.xlsx
Output:  pred_results/mat_diffusion_features.csv
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import shap
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.model_selection import KFold, cross_val_score

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "benchmark" / "datasets" / "mat_diffusion" / "diffusion_data_nofeatures_new.xlsx"
OUT_PATH = ROOT / "pred_results" / "mat_diffusion_features.csv"

# Elemental property table.
# Fields: atomic_number, atomic_mass (u), atomic_radius (pm, empirical),
# covalent_radius (pm), electronegativity (Pauling), first_ionization_energy (eV),
# electron_affinity (eV), melting_point (K), boiling_point (K), density (g/cm^3),
# thermal_conductivity (W/m/K), specific_heat (J/g/K), group, period.
ELEMENT_DATA: dict[str, tuple[float, ...]] = {
    "Ag": (47, 107.8682, 144, 145, 1.93, 7.576, 1.302, 1234.93, 2435, 10.49, 429, 0.235, 11, 5),
    "Al": (13, 26.9815, 143, 121, 1.61, 5.986, 0.433, 933.47, 2743, 2.70, 237, 0.897, 13, 3),
    "As": (33, 74.9216, 125, 119, 2.18, 9.789, 0.814, 1090, 887, 5.727, 50, 0.329, 15, 4),
    "Au": (79, 196.9666, 144, 136, 2.54, 9.226, 2.309, 1337.33, 3129, 19.30, 318, 0.129, 11, 6),
    "Be": (4, 9.0122, 112, 96, 1.57, 9.323, 0.0, 1560, 2742, 1.85, 200, 1.825, 2, 2),
    "Bi": (83, 208.9804, 150, 148, 2.02, 7.286, 0.942, 544.55, 1837, 9.78, 8, 0.122, 15, 6),
    "Ca": (20, 40.078, 194, 176, 1.00, 6.113, 0.0245, 1115, 1757, 1.55, 201, 0.647, 2, 4),
    "Cd": (48, 112.414, 151, 144, 1.69, 8.994, -0.725, 594.22, 1040, 8.65, 97, 0.230, 12, 5),
    "Ce": (58, 140.116, 183, 163, 1.12, 5.539, 0.628, 1068, 3716, 6.77, 11, 0.192, 3, 6),
    "Co": (27, 58.9332, 125, 126, 1.88, 7.881, 0.662, 1768, 3200, 8.90, 100, 0.421, 9, 4),
    "Cr": (24, 51.9961, 128, 139, 1.66, 6.767, 0.666, 2180, 2944, 7.15, 93.9, 0.449, 6, 4),
    "Cu": (29, 63.546, 128, 132, 1.90, 7.726, 1.235, 1357.77, 2835, 8.96, 401, 0.385, 11, 4),
    "Er": (68, 167.259, 176, 189, 1.24, 6.108, 0.312, 1802, 3141, 9.07, 14.5, 0.168, 3, 6),
    "Fe": (26, 55.845, 126, 132, 1.83, 7.902, 0.151, 1811, 3134, 7.874, 80.4, 0.449, 8, 4),
    "Ga": (31, 69.723, 135, 122, 1.81, 5.999, 0.43, 302.9146, 2673, 5.91, 40.6, 0.371, 13, 4),
    "Gd": (64, 157.25, 180, 196, 1.20, 6.150, 0.137, 1585, 3546, 7.90, 10.6, 0.236, 3, 6),
    "Ge": (32, 72.630, 122, 120, 2.01, 7.899, 1.233, 1211.4, 3106, 5.323, 60.2, 0.320, 14, 4),
    "Hf": (72, 178.49, 159, 175, 1.30, 6.825, 0.0, 2506, 4876, 13.31, 23.0, 0.144, 4, 6),
    "Hg": (80, 200.592, 151, 132, 2.00, 10.438, 0.0, 234.32, 629.88, 13.534, 8.3, 0.140, 12, 6),
    "In": (49, 114.818, 167, 142, 1.78, 5.786, 0.3, 429.75, 2345, 7.31, 81.8, 0.233, 13, 5),
    "Ir": (77, 192.217, 136, 141, 2.20, 8.967, 1.564, 2719, 4403, 22.56, 147, 0.131, 9, 6),
    "K": (19, 39.0983, 227, 203, 0.82, 4.341, 0.501, 336.53, 1032, 0.862, 102.5, 0.757, 1, 4),
    "La": (57, 138.9055, 187, 207, 1.10, 5.577, 0.470, 1193, 3737, 6.162, 13.4, 0.195, 3, 6),
    "Li": (3, 6.94, 152, 128, 0.98, 5.392, 0.618, 453.65, 1615, 0.534, 84.8, 3.582, 1, 2),
    "Mg": (12, 24.305, 160, 141, 1.31, 7.646, 0.0, 923, 1363, 1.738, 156, 1.023, 2, 3),
    "Mn": (25, 54.938, 127, 139, 1.55, 7.434, 0.0, 1519, 2334, 7.21, 7.81, 0.479, 7, 4),
    "Mo": (42, 95.95, 139, 154, 2.16, 7.092, 0.747, 2896, 4912, 10.28, 138, 0.251, 6, 5),
    "Na": (11, 22.9898, 186, 166, 0.93, 5.139, 0.548, 370.87, 1156, 0.968, 142, 1.228, 1, 3),
    "Nb": (41, 92.9064, 145, 164, 1.60, 6.759, 0.893, 2750, 5017, 8.57, 53.7, 0.265, 5, 5),
    "Nd": (60, 144.242, 182, 201, 1.14, 5.525, 0.162, 1297, 3347, 7.01, 16.5, 0.190, 3, 6),
    "Ni": (28, 58.6934, 124, 124, 1.91, 7.640, 1.156, 1728, 3186, 8.908, 90.9, 0.444, 10, 4),
    "Os": (76, 190.23, 135, 144, 2.20, 8.438, 1.1, 3306, 5285, 22.59, 87.6, 0.130, 8, 6),
    "P": (15, 30.9738, 100, 107, 2.19, 10.487, 0.747, 317.3, 553.7, 1.823, 0.236, 0.769, 15, 3),
    "Pb": (82, 207.2, 175, 146, 2.33, 7.417, 0.357, 600.61, 2022, 11.34, 35.3, 0.129, 14, 6),
    "Pd": (46, 106.42, 137, 139, 2.20, 8.337, 0.562, 1828.05, 3236, 12.023, 71.8, 0.246, 10, 5),
    "Pr": (59, 140.9077, 183, 203, 1.13, 5.473, 0.109, 1208, 3793, 6.77, 12.5, 0.193, 3, 6),
    "Pt": (78, 195.084, 139, 136, 2.28, 8.959, 2.125, 2041.4, 4098, 21.45, 71.6, 0.133, 10, 6),
    "Re": (75, 186.207, 137, 151, 1.90, 7.833, 0.06, 3459, 5869, 21.02, 48.0, 0.137, 7, 6),
    "Rh": (45, 102.9055, 134, 142, 2.28, 7.459, 1.137, 2237, 3968, 12.41, 150, 0.243, 9, 5),
    "Ru": (44, 101.07, 134, 146, 2.20, 7.361, 1.05, 2607, 4423, 12.45, 117, 0.238, 8, 5),
    "S": (16, 32.06, 100, 105, 2.58, 10.36, 2.077, 388.36, 717.87, 2.07, 0.205, 0.71, 16, 3),
    "Sb": (51, 121.76, 145, 140, 2.05, 8.608, 1.047, 903.78, 1860, 6.697, 24.4, 0.207, 15, 5),
    "Sc": (21, 44.9559, 162, 170, 1.36, 6.561, 0.188, 1814, 3109, 2.985, 15.8, 0.568, 3, 4),
    "Se": (34, 78.971, 115, 120, 2.55, 9.752, 2.021, 453, 958, 4.81, 0.519, 0.321, 16, 4),
    "Si": (14, 28.085, 111, 111, 1.90, 8.152, 1.389, 1687, 3538, 2.329, 149, 0.705, 14, 3),
    "Sn": (50, 118.710, 145, 139, 1.96, 7.344, 1.112, 505.08, 2875, 7.265, 66.8, 0.228, 14, 5),
    "Sr": (38, 87.62, 219, 195, 0.95, 5.695, 0.052, 1050, 1655, 2.64, 35.4, 0.301, 2, 5),
    "Ta": (73, 180.9479, 146, 170, 1.50, 7.550, 0.322, 3290, 5731, 16.69, 57.5, 0.140, 5, 6),
    "Tc": (43, 98.0, 136, 147, 1.90, 7.28, 0.55, 2430, 4538, 11.5, 50.6, 0.21, 7, 5),
    "Te": (52, 127.60, 140, 138, 2.10, 9.01, 1.971, 722.66, 1261, 6.24, 2.35, 0.202, 16, 5),
    "Th": (90, 232.0377, 180, 206, 1.30, 6.307, 0.608, 2115, 5061, 11.72, 54.0, 0.113, 3, 7),
    "Ti": (22, 47.867, 147, 160, 1.54, 6.828, 0.079, 1941, 3560, 4.506, 21.9, 0.523, 4, 4),
    "Tl": (81, 204.38, 170, 145, 1.62, 6.108, 0.377, 577, 1746, 11.85, 46.1, 0.129, 13, 6),
    "V": (23, 50.9415, 134, 153, 1.63, 6.746, 0.525, 2183, 3680, 6.11, 30.7, 0.489, 5, 4),
    "W": (74, 183.84, 139, 162, 2.36, 7.864, 0.816, 3695, 5828, 19.25, 173, 0.132, 6, 6),
    "Y": (39, 88.9058, 180, 190, 1.22, 6.217, 0.307, 1799, 3609, 4.472, 17.2, 0.298, 3, 5),
    "Zn": (30, 65.38, 134, 122, 1.65, 9.394, 0.0, 692.68, 1180, 7.14, 116, 0.388, 12, 4),
    "Zr": (40, 91.224, 160, 175, 1.33, 6.634, 0.426, 2128, 4682, 6.52, 22.6, 0.278, 4, 5),
}

PROPERTY_NAMES = [
    "atomic_number",
    "atomic_mass",
    "atomic_radius",
    "covalent_radius",
    "electronegativity",
    "ionization_energy",
    "electron_affinity",
    "melting_point",
    "boiling_point",
    "density",
    "thermal_conductivity",
    "specific_heat",
    "group",
    "period",
]

FORMULA_RE = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)")


def parse_composition(formula: str) -> dict[str, float]:
    """Parse a chemical formula string into normalized elemental fractions."""
    counts: dict[str, float] = {}
    for symbol, count_str in FORMULA_RE.findall(str(formula).replace(" ", "")):
        count = float(count_str) if count_str else 1.0
        counts[symbol] = counts.get(symbol, 0.0) + count
    if not counts:
        raise ValueError(f"Could not parse composition: {formula!r}")
    total = sum(counts.values())
    return {el: cnt / total for el, cnt in counts.items()}


def composition_features(formula: str) -> dict[str, float]:
    """Compute composition-weighted elemental descriptors for one material."""
    comp = parse_composition(formula)
    missing = [el for el in comp if el not in ELEMENT_DATA]
    if missing:
        raise KeyError(f"No elemental data for: {sorted(set(missing))} in {formula!r}")

    fractions = np.array([comp[el] for el in comp], dtype=float)
    elements = list(comp.keys())
    props = np.array([ELEMENT_DATA[el] for el in elements], dtype=float)  # (n_elem, n_prop)

    feats: dict[str, float] = {}

    # Composition-level statistics.
    n_elem = len(elements)
    entropy = float(-np.sum(fractions * np.log(fractions)))
    feats["n_elements"] = float(n_elem)
    feats["mixing_entropy"] = entropy
    feats["max_atomic_fraction"] = float(np.max(fractions))
    feats["min_atomic_fraction"] = float(np.min(fractions))
    feats["atomic_fraction_range"] = float(np.max(fractions) - np.min(fractions))

    for j, prop_name in enumerate(PROPERTY_NAMES):
        values = props[:, j]
        mean = float(np.sum(fractions * values))
        variance = float(np.sum(fractions * (values - mean) ** 2))
        std = float(np.sqrt(max(variance, 0.0)))
        mad = float(np.sum(fractions * np.abs(values - mean)))
        vmin = float(np.min(values))
        vmax = float(np.max(values))

        feats[f"{prop_name}_mean"] = mean
        feats[f"{prop_name}_std"] = std
        feats[f"{prop_name}_mad"] = mad
        feats[f"{prop_name}_min"] = vmin
        feats[f"{prop_name}_max"] = vmax
        feats[f"{prop_name}_range"] = vmax - vmin

    # Dimensionless mismatch descriptors.
    eps = 1e-12
    mean_radius = feats["atomic_radius_mean"]
    feats["atomic_radius_mismatch"] = feats["atomic_radius_range"] / (abs(mean_radius) + eps)
    mean_cov_radius = feats["covalent_radius_mean"]
    feats["covalent_radius_mismatch"] = feats["covalent_radius_range"] / (abs(mean_cov_radius) + eps)
    mean_mass = feats["atomic_mass_mean"]
    feats["atomic_mass_mismatch"] = feats["atomic_mass_range"] / (abs(mean_mass) + eps)

    return feats


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    if "Material compositions joined" in df.columns:
        formulas = df["Material compositions joined"].astype(str)
    elif {"Material compositions 1", "Material compositions 2"}.issubset(df.columns):
        formulas = df["Material compositions 1"].astype(str) + df["Material compositions 2"].astype(str)
    else:
        raise ValueError("No composition column found in dataset.")

    rows = [composition_features(f) for f in formulas]
    X = pd.DataFrame(rows)
    X = X.replace([np.inf, -np.inf], np.nan).fillna(0.0)
    # Drop any constant features as they carry no information.
    varying = [c for c in X.columns if X[c].nunique(dropna=False) > 1]
    return X[varying]


def select_features_shap(X: pd.DataFrame, y: pd.Series, n_select: int = 20) -> tuple[list[str], pd.DataFrame]:
    """Rank features by mean absolute SHAP value and return the top n_select."""
    cv = KFold(n_splits=5, shuffle=True, random_state=42)

    candidates = {
        "gradient_boosting": GradientBoostingRegressor(
            n_estimators=300, learning_rate=0.05, max_depth=3, subsample=0.9, random_state=42
        ),
        "random_forest": RandomForestRegressor(
            n_estimators=300, max_features="sqrt", min_samples_leaf=1, random_state=42, n_jobs=1
        ),
    }

    best_name = None
    best_model = None
    best_score = -np.inf
    for name, model in candidates.items():
        scores = cross_val_score(model, X, y, cv=cv, scoring="r2")
        mean_r2 = float(np.mean(scores))
        print(f"CV R2 ({name}): {mean_r2:.4f}")
        if mean_r2 > best_score:
            best_score = mean_r2
            best_name = name
            best_model = model

    print(f"Using model for SHAP explanation: {best_name} (CV R2 = {best_score:.4f})")
    best_model.fit(X, y)

    # TreeExplainer gives exact TreeSHAP values for tree ensembles.
    explainer = shap.TreeExplainer(best_model)
    shap_values = explainer.shap_values(X)
    if isinstance(shap_values, list):
        shap_values = shap_values[0]
    shap_values = np.asarray(shap_values)
    if shap_values.ndim == 3:
        shap_values = shap_values[..., 0]

    importance = pd.Series(
        np.mean(np.abs(shap_values), axis=0),
        index=X.columns,
        name="mean_abs_shap",
    ).sort_values(ascending=False)

    ranking = importance.to_frame()
    ranking["rank"] = np.arange(1, len(ranking) + 1)
    selected = list(importance.head(n_select).index)
    return selected, ranking


def main() -> None:
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Dataset not found: {DATA_PATH}")

    df = pd.read_excel(DATA_PATH)
    target_col = "E_regression"
    if target_col not in df.columns:
        raise ValueError(f"Target column {target_col!r} not found. Columns: {list(df.columns)}")

    y = pd.to_numeric(df[target_col], errors="coerce")
    valid = y.notna()
    df = df.loc[valid].reset_index(drop=True)
    y = y.loc[valid].reset_index(drop=True)

    X = build_features(df)
    print(f"Generated {X.shape[1]} composition-based features for {X.shape[0]} samples.")

    selected, ranking = select_features_shap(X, y, n_select=20)
    print("\nSHAP feature ranking (top 25):")
    print(ranking.head(25).to_string())
    print("\nSelected 20 features:")
    for i, feat in enumerate(selected, 1):
        print(f"{i:2d}. {feat}")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    X_selected = X[selected].copy()
    X_selected.to_csv(OUT_PATH, index=False)
    print(f"\nSaved selected features to: {OUT_PATH}")
    print(f"Output shape: {X_selected.shape}")


if __name__ == "__main__":
    main()
