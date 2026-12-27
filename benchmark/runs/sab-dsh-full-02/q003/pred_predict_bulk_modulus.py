"""Train a random forest model to predict bulk modulus (K_VRH).

Dataset: benchmark/datasets/crystalline_compound/
Output:  pred_results/compound_bulk_modulus.csv
"""

import os
import re

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

TRAIN_PATH = os.path.join(
    "benchmark", "datasets", "crystalline_compound",
    "compound_elastic_properties_train.csv",
)
TEST_PATH = os.path.join(
    "benchmark", "datasets", "crystalline_compound",
    "compound_elastic_properties_test.csv",
)
OUTPUT_PATH = os.path.join("pred_results", "compound_bulk_modulus.csv")

# Atomic number and atomic mass for common elements (fallback values are used
# for any element not listed).
ATOMIC_NUMBER = {
    "H": 1, "He": 2, "Li": 3, "Be": 4, "B": 5, "C": 6, "N": 7, "O": 8,
    "F": 9, "Ne": 10, "Na": 11, "Mg": 12, "Al": 13, "Si": 14, "P": 15,
    "S": 16, "Cl": 17, "Ar": 18, "K": 19, "Ca": 20, "Sc": 21, "Ti": 22,
    "V": 23, "Cr": 24, "Mn": 25, "Fe": 26, "Co": 27, "Ni": 28, "Cu": 29,
    "Zn": 30, "Ga": 31, "Ge": 32, "As": 33, "Se": 34, "Br": 35, "Kr": 36,
    "Rb": 37, "Sr": 38, "Y": 39, "Zr": 40, "Nb": 41, "Mo": 42, "Tc": 43,
    "Ru": 44, "Rh": 45, "Pd": 46, "Ag": 47, "Cd": 48, "In": 49, "Sn": 50,
    "Sb": 51, "Te": 52, "I": 53, "Xe": 54, "Cs": 55, "Ba": 56, "La": 57,
    "Ce": 58, "Pr": 59, "Nd": 60, "Pm": 61, "Sm": 62, "Eu": 63, "Gd": 64,
    "Tb": 65, "Dy": 66, "Ho": 67, "Er": 68, "Tm": 69, "Yb": 70, "Lu": 71,
    "Hf": 72, "Ta": 73, "W": 74, "Re": 75, "Os": 76, "Ir": 77, "Pt": 78,
    "Au": 79, "Hg": 80, "Tl": 81, "Pb": 82, "Bi": 83, "Po": 84, "At": 85,
    "Rn": 86, "Fr": 87, "Ra": 88, "Ac": 89, "Th": 90, "Pa": 91, "U": 92,
}

ATOMIC_MASS = {
    "H": 1.008, "He": 4.003, "Li": 6.94, "Be": 9.012, "B": 10.81,
    "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Ne": 20.180,
    "Na": 22.990, "Mg": 24.305, "Al": 26.982, "Si": 28.085, "P": 30.974,
    "S": 32.06, "Cl": 35.45, "Ar": 39.948, "K": 39.098, "Ca": 40.078,
    "Sc": 44.956, "Ti": 47.867, "V": 50.942, "Cr": 51.996, "Mn": 54.938,
    "Fe": 55.845, "Co": 58.933, "Ni": 58.693, "Cu": 63.546, "Zn": 65.38,
    "Ga": 69.723, "Ge": 72.630, "As": 74.922, "Se": 78.971, "Br": 79.904,
    "Kr": 83.798, "Rb": 85.468, "Sr": 87.62, "Y": 88.906, "Zr": 91.224,
    "Nb": 92.906, "Mo": 95.95, "Tc": 98.0, "Ru": 101.07, "Rh": 102.91,
    "Pd": 106.42, "Ag": 107.87, "Cd": 112.41, "In": 114.82, "Sn": 118.71,
    "Sb": 121.76, "Te": 127.60, "I": 126.90, "Xe": 131.29, "Cs": 132.91,
    "Ba": 137.33, "La": 138.91, "Ce": 140.12, "Pr": 140.91, "Nd": 144.24,
    "Pm": 145.0, "Sm": 150.36, "Eu": 151.96, "Gd": 157.25, "Tb": 158.93,
    "Dy": 162.50, "Ho": 164.93, "Er": 167.26, "Tm": 168.93, "Yb": 173.05,
    "Lu": 174.97, "Hf": 178.49, "Ta": 180.95, "W": 183.84, "Re": 186.21,
    "Os": 190.23, "Ir": 192.22, "Pt": 195.08, "Au": 196.97, "Hg": 200.59,
    "Tl": 204.38, "Pb": 207.2, "Bi": 208.98, "Po": 209.0, "At": 210.0,
    "Rn": 222.0, "Fr": 223.0, "Ra": 226.0, "Ac": 227.0, "Th": 232.04,
    "Pa": 231.04, "U": 238.03,
}


def parse_formula(formula):
    """Parse a chemical formula into counts of (element, amount)."""
    counts = {}
    for element, amount in re.findall(r"([A-Z][a-z]?)(\d*\.?\d*)", str(formula)):
        if not element:
            continue
        counts[element] = counts.get(element, 0.0) + (float(amount) if amount else 1.0)
    return counts


def parse_structure(structure):
    """Extract lattice and site-count descriptors from a pymatgen text string."""
    text = str(structure)
    abc = re.search(r"abc\s*:\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", text)
    angles = re.search(
        r"angles\s*:\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", text
    )
    sites = re.search(r"Sites\s*\((\d+)\)", text)
    a, b, c = (float(x) for x in abc.groups()) if abc else (0.0, 0.0, 0.0)
    alpha, beta, gamma = (
        (float(x) for x in angles.groups()) if angles else (90.0, 90.0, 90.0)
    )
    rad = np.deg2rad([alpha, beta, gamma])
    ca, cb, cg = np.cos(rad)
    volume = a * b * c * np.sqrt(max(0.0, 1 - ca**2 - cb**2 - cg**2 + 2 * ca * cb * cg))
    return {
        "lattice_a": a,
        "lattice_b": b,
        "lattice_c": c,
        "lattice_volume": volume,
        "n_sites": float(sites.group(1)) if sites else 0.0,
    }


def build_features(df):
    """Create numeric features available at prediction time."""
    features = pd.DataFrame(index=df.index)

    # Given elastic descriptors and symmetry.
    features["elastic_anisotropy"] = pd.to_numeric(df["elastic_anisotropy"], errors="coerce")
    features["G_VRH"] = pd.to_numeric(df["G_VRH"], errors="coerce")
    features["poisson_ratio"] = pd.to_numeric(df["poisson_ratio"], errors="coerce")
    features["space_group"] = pd.to_numeric(df["space_group"], errors="coerce")

    # Physical relation K = 2G(1+nu) / (3(1-2nu)).
    features["K_from_G_nu"] = (
        2.0 * features["G_VRH"] * (1.0 + features["poisson_ratio"])
        / (3.0 * (1.0 - 2.0 * features["poisson_ratio"]))
    )

    lattice = df["structure"].apply(parse_structure).apply(pd.Series)
    for col in lattice.columns:
        features[col] = lattice[col]
    features["volume_per_site"] = features["lattice_volume"] / features["n_sites"].replace(0, np.nan)

    comp = df["formula"].apply(parse_formula)
    features["n_elements"] = comp.apply(len)
    features["n_atoms_formula"] = comp.apply(lambda d: sum(d.values()))
    features["mean_atomic_number"] = comp.apply(
        lambda d: np.average(
            [ATOMIC_NUMBER.get(el, 0) for el in d],
            weights=list(d.values()),
        ) if d else 0.0
    )
    features["max_atomic_number"] = comp.apply(
        lambda d: max((ATOMIC_NUMBER.get(el, 0) for el in d), default=0)
    )
    features["mean_atomic_mass"] = comp.apply(
        lambda d: np.average(
            [ATOMIC_MASS.get(el, 0.0) for el in d],
            weights=list(d.values()),
        ) if d else 0.0
    )
    features["max_atomic_mass"] = comp.apply(
        lambda d: max((ATOMIC_MASS.get(el, 0.0) for el in d), default=0.0)
    )
    features["total_atomic_mass"] = comp.apply(
        lambda d: sum(ATOMIC_MASS.get(el, 0.0) * n for el, n in d.items())
    )
    features["mass_density_proxy"] = (
        features["total_atomic_mass"] / features["lattice_volume"].replace(0, np.nan)
    )

    return features.replace([np.inf, -np.inf], np.nan).fillna(0.0)


def main():
    train_df = pd.read_csv(TRAIN_PATH)
    test_df = pd.read_csv(TEST_PATH)

    X_train = build_features(train_df)
    y_train = pd.to_numeric(train_df["K_VRH"], errors="coerce")
    valid = y_train.notna()
    X_train, y_train = X_train.loc[valid], y_train.loc[valid]
    X_test = build_features(test_df)

    # Quick validation on a held-out split of the training data.
    X_tr, X_val, y_tr, y_val = train_test_split(
        X_train, y_train, test_size=0.2, random_state=42
    )
    val_model = RandomForestRegressor(
        n_estimators=400,
        max_features=0.7,
        min_samples_leaf=1,
        random_state=42,
        n_jobs=1,
    )
    y_tr_res = y_tr - X_tr["K_from_G_nu"]
    y_val_phys = X_val["K_from_G_nu"]
    val_model.fit(X_tr, y_tr_res)
    val_pred = y_val_phys + val_model.predict(X_val)
    print(
        "Validation RMSE: {:.4f}, MAE: {:.4f}, R2: {:.4f}".format(
            np.sqrt(mean_squared_error(y_val, val_pred)),
            mean_absolute_error(y_val, val_pred),
            r2_score(y_val, val_pred),
        )
    )

    # Refit on the full training set, modeling the residual from the
    # G-VRH / Poisson-ratio relation for the bulk modulus.
    model = RandomForestRegressor(
        n_estimators=500,
        max_features=0.7,
        min_samples_leaf=1,
        random_state=42,
        n_jobs=1,
    )
    model.fit(X_train, y_train - X_train["K_from_G_nu"])
    predictions = X_test["K_from_G_nu"] + model.predict(X_test)

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    result = pd.DataFrame(
        {
            "material_id": test_df["material_id"],
            "K_VRH": predictions,
        }
    )
    result.to_csv(OUTPUT_PATH, index=False)
    print(f"Saved {len(result)} predictions to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
