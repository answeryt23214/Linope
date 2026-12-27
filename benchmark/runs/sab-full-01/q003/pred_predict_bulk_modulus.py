#!/usr/bin/env python3
"""
Predict the bulk modulus (K_VRH) of inorganic crystalline compounds with a
random forest regressor.

Dataset (workspace root):
    benchmark/datasets/crystalline_compound/compound_elastic_properties_train.csv
    benchmark/datasets/crystalline_compound/compound_elastic_properties_test.csv

Columns: material_id, formula, space_group, structure (pymatgen str),
         elastic_anisotropy, G_VRH, K_VRH, poisson_ratio
The test file carries the same columns with K_VRH nulled out (zeros).

Output: pred_results/compound_bulk_modulus.csv  (material_id, K_VRH)

Modelling notes
---------------
* Descriptors come from three sources: the given elastic quantities
  (G_VRH, poisson_ratio, elastic_anisotropy), the crystal structure
  (lattice parameters, cell volume, volume per atom, density, nearest
  neighbour distances) and the chemistry (atomic-number / atomic-mass
  moments of the composition, crystal system from the space group).
* For an isotropic aggregate the elastic moduli are linked by
      K = 2 G (1 + nu) / (3 (1 - 2 nu)),
  which is used as a fixed global offset: the random forest is trained on the
  residual  K_VRH - K_offset  instead of the raw target.  The "direct" random
  forest (raw target) is also cross-validated and the better configuration is
  the one that is finally refitted on the full training set.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import KFold, cross_val_predict

RANDOM_STATE = 42
TARGET = "K_VRH"
OFFSET_FEATURE = "K_from_G_nu"

# --------------------------------------------------------------------------- #
# paths
# --------------------------------------------------------------------------- #
HERE = Path(__file__).resolve().parent


def _resolve(*candidates: str) -> Path:
    """Return the first candidate path (relative to the script dir) that exists."""
    for cand in candidates:
        p = HERE / cand
        if p.exists():
            return p
    return HERE / candidates[0]


TRAIN_CSV = _resolve(
    "benchmark/datasets/crystalline_compound/compound_elastic_properties_train.csv",
    "benchmark/datasets/crystalline_compound/crystalline_compound/compound_elastic_properties_train.csv",
)
TEST_CSV = _resolve(
    "benchmark/datasets/crystalline_compound/compound_elastic_properties_test.csv",
    "benchmark/datasets/crystalline_compound/crystalline_compound/compound_elastic_properties_test.csv",
)
OUT_CSV = HERE / "pred_results" / "compound_bulk_modulus.csv"

# --------------------------------------------------------------------------- #
# periodic-table data: atomic number and standard atomic weight
# --------------------------------------------------------------------------- #
ATOMIC_NUMBER = {
    "H": 1, "He": 2, "Li": 3, "Be": 4, "B": 5, "C": 6, "N": 7, "O": 8, "F": 9,
    "Ne": 10, "Na": 11, "Mg": 12, "Al": 13, "Si": 14, "P": 15, "S": 16,
    "Cl": 17, "Ar": 18, "K": 19, "Ca": 20, "Sc": 21, "Ti": 22, "V": 23,
    "Cr": 24, "Mn": 25, "Fe": 26, "Co": 27, "Ni": 28, "Cu": 29, "Zn": 30,
    "Ga": 31, "Ge": 32, "As": 33, "Se": 34, "Br": 35, "Kr": 36, "Rb": 37,
    "Sr": 38, "Y": 39, "Zr": 40, "Nb": 41, "Mo": 42, "Tc": 43, "Ru": 44,
    "Rh": 45, "Pd": 46, "Ag": 47, "Cd": 48, "In": 49, "Sn": 50, "Sb": 51,
    "Te": 52, "I": 53, "Xe": 54, "Cs": 55, "Ba": 56, "La": 57, "Ce": 58,
    "Pr": 59, "Nd": 60, "Pm": 61, "Sm": 62, "Eu": 63, "Gd": 64, "Tb": 65,
    "Dy": 66, "Ho": 67, "Er": 68, "Tm": 69, "Yb": 70, "Lu": 71, "Hf": 72,
    "Ta": 73, "W": 74, "Re": 75, "Os": 76, "Ir": 77, "Pt": 78, "Au": 79,
    "Hg": 80, "Tl": 81, "Pb": 82, "Bi": 83, "Po": 84, "At": 85, "Rn": 86,
    "Fr": 87, "Ra": 88, "Ac": 89, "Th": 90, "Pa": 91, "U": 92, "Np": 93,
    "Pu": 94, "Am": 95, "Cm": 96, "Bk": 97, "Cf": 98, "Es": 99, "Fm": 100,
    "Md": 101, "No": 102, "Lr": 103,
}

ATOMIC_MASS = {
    "H": 1.008, "He": 4.0026, "Li": 6.94, "Be": 9.0122, "B": 10.81, "C": 12.011,
    "N": 14.007, "O": 15.999, "F": 18.998, "Ne": 20.180, "Na": 22.990,
    "Mg": 24.305, "Al": 26.982, "Si": 28.085, "P": 30.974, "S": 32.06,
    "Cl": 35.45, "Ar": 39.948, "K": 39.098, "Ca": 40.078, "Sc": 44.956,
    "Ti": 47.867, "V": 50.942, "Cr": 51.996, "Mn": 54.938, "Fe": 55.845,
    "Co": 58.933, "Ni": 58.693, "Cu": 63.546, "Zn": 65.38, "Ga": 69.723,
    "Ge": 72.630, "As": 74.922, "Se": 78.971, "Br": 79.904, "Kr": 83.798,
    "Rb": 85.468, "Sr": 87.62, "Y": 88.906, "Zr": 91.224, "Nb": 92.906,
    "Mo": 95.95, "Tc": 98.0, "Ru": 101.07, "Rh": 102.91, "Pd": 106.42,
    "Ag": 107.87, "Cd": 112.41, "In": 114.82, "Sn": 118.71, "Sb": 121.76,
    "Te": 127.60, "I": 126.90, "Xe": 131.29, "Cs": 132.91, "Ba": 137.33,
    "La": 139.91, "Ce": 140.12, "Pr": 140.91, "Nd": 144.24, "Pm": 145.0,
    "Sm": 150.36, "Eu": 151.96, "Gd": 157.25, "Tb": 158.93, "Dy": 162.50,
    "Ho": 164.93, "Er": 167.26, "Tm": 168.93, "Yb": 173.05, "Lu": 174.97,
    "Hf": 178.49, "Ta": 180.95, "W": 183.84, "Re": 186.21, "Os": 190.23,
    "Ir": 192.22, "Pt": 195.08, "Au": 196.97, "Hg": 200.59, "Tl": 204.38,
    "Pb": 207.2, "Bi": 208.98, "Po": 209.0, "At": 210.0, "Rn": 222.0,
    "Fr": 223.0, "Ra": 226.0, "Ac": 227.0, "Th": 232.04, "Pa": 231.04,
    "U": 238.03, "Np": 237.0, "Pu": 244.0, "Am": 243.0, "Cm": 247.0,
    "Bk": 247.0, "Cf": 251.0, "Es": 252.0, "Fm": 257.0, "Md": 258.0,
    "No": 259.0, "Lr": 262.0,
}

# upper space-group number and name of each crystal system
CRYSTAL_SYSTEMS = (
    (2, "triclinic"),
    (15, "monoclinic"),
    (74, "orthorhombic"),
    (142, "tetragonal"),
    (167, "trigonal"),
    (194, "hexagonal"),
    (230, "cubic"),
)

FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)")
AMU_PER_ANGSTROM3_TO_G_CM3 = 1.66053906660


# --------------------------------------------------------------------------- #
# structure / formula parsing
# --------------------------------------------------------------------------- #
def parse_formula(formula: str) -> dict[str, float]:
    """Parse a chemical formula into {element: stoichiometry}."""
    comp: dict[str, float] = {}
    for el, num in FORMULA_TOKEN.findall(str(formula)):
        if el not in ATOMIC_MASS:
            continue
        comp[el] = comp.get(el, 0.0) + (float(num) if num else 1.0)
    return comp


def parse_structure(structure: str) -> dict:
    """Parse a pymatgen `str(structure)` dump into lattice + site information."""
    lines = str(structure).splitlines()
    abc = [float(x) for x in lines[2].split(":")[1].split()]
    angles = [float(x) for x in lines[3].split(":")[1].split()]

    species: list[str] = []
    coords: list[list[float]] = []
    header_idx = next(i for i, ln in enumerate(lines) if ln.strip().startswith("#"))
    for ln in lines[header_idx + 2:]:
        parts = ln.split()
        if len(parts) < 5:
            continue
        species.append(parts[1])
        try:
            coords.append([float(parts[2]), float(parts[3]), float(parts[4])])
        except ValueError:
            continue

    return {"abc": abc, "angles": angles, "species": species, "coords": coords}


def cell_volume(a: float, b: float, c: float,
                alpha: float, beta: float, gamma: float) -> float:
    """Volume of a general (triclinic) unit cell; angles in degrees."""
    ca, cb, cg = np.cos(np.deg2rad([alpha, beta, gamma]))
    term = 1.0 - ca**2 - cb**2 - cg**2 + 2.0 * ca * cb * cg
    return float(a * b * c * np.sqrt(max(term, 0.0)))


def lattice_matrix(a: float, b: float, c: float,
                   alpha: float, beta: float, gamma: float) -> np.ndarray:
    """Row-vector lattice matrix for a general triclinic cell."""
    ca, cb, cg = np.cos(np.deg2rad([alpha, beta, gamma]))
    sg = np.sqrt(max(1.0 - ca**2 - cb**2 - cg**2 + 2.0 * ca * cb * cg, 0.0))
    return np.array([
        [a, b * cg, c * cb],
        [0.0, b * np.sin(np.deg2rad(gamma)), c * (ca - cb * cg) / sg if sg > 0 else 0.0],
        [0.0, 0.0, c * sg],
    ])


def crystal_system(space_group: int) -> str:
    for upper, name in CRYSTAL_SYSTEMS:
        if int(space_group) <= upper:
            return name
    return "cubic"


def weighted_stats(values: np.ndarray, weights: np.ndarray) -> tuple[float, float]:
    """Composition-weighted mean and standard deviation."""
    w = weights / weights.sum()
    mean = float(np.sum(w * values))
    var = float(np.sum(w * (values - mean) ** 2))
    return mean, float(np.sqrt(max(var, 0.0)))


# --------------------------------------------------------------------------- #
# featurization
# --------------------------------------------------------------------------- #
def featurize(df: pd.DataFrame) -> pd.DataFrame:
    """Build the descriptor matrix used by the random forest."""
    rows = []
    for rec in df.itertuples(index=False):
        sg = int(rec.space_group)
        st = parse_structure(rec.structure)
        a, b, c = st["abc"]
        alpha, beta, gamma = st["angles"]
        vol = cell_volume(a, b, c, alpha, beta, gamma)
        n_sites = max(len(st["species"]), 1)

        comp = parse_formula(rec.formula)
        if not comp:  # fall back on the species listed in the structure
            comp = {el: 1.0 for el in dict.fromkeys(st["species"])}
        els = list(comp.keys())
        stoich = np.array([comp[e] for e in els], dtype=float)
        zs = np.array([ATOMIC_NUMBER.get(e, 0) for e in els], dtype=float)
        ms = np.array([ATOMIC_MASS.get(e, 0.0) for e in els], dtype=float)

        total_mass = float(np.sum(stoich * ms))               # amu per formula unit
        density = total_mass / vol * AMU_PER_ANGSTROM3_TO_G_CM3 if vol > 0 else np.nan

        mean_z, std_z = weighted_stats(zs, stoich)
        mean_m, std_m = weighted_stats(ms, stoich)

        # shortest interatomic contact (proxy for bonding stiffness)
        coords = np.asarray(st["coords"], dtype=float) if st["coords"] else np.zeros((0, 3))
        if len(coords) > 1:
            cart = coords @ lattice_matrix(a, b, c, alpha, beta, gamma).T
            d = np.linalg.norm(cart[:, None, :] - cart[None, :, :], axis=-1)
            np.fill_diagonal(d, np.inf)
            dmin = np.nanmin(d, axis=1)
            min_dist = float(np.nanmin(dmin))
            mean_dist = float(np.nanmean(dmin))
        else:
            min_dist = mean_dist = np.nan

        g = float(rec.G_VRH)
        nu = float(rec.poisson_ratio)
        aniso = float(rec.elastic_anisotropy)
        vol_per_atom = vol / n_sites

        rows.append({
            # ---- given elastic descriptors ----
            "G_VRH": g,
            "poisson_ratio": nu,
            "elastic_anisotropy": aniso,
            "log_elastic_anisotropy": np.log1p(max(aniso, 0.0)),
            # ---- engineered elastic relations (isotropic aggregate) ----
            "K_from_G_nu": 2.0 * g * (1.0 + nu) / (3.0 * (1.0 - 2.0 * nu)),
            "youngs_modulus": 2.0 * g * (1.0 + nu),
            "p_wave_modulus": 2.0 * g * (1.0 - nu) / (1.0 - 2.0 * nu),
            "K_over_G_ratio": 2.0 * (1.0 + nu) / (3.0 * (1.0 - 2.0 * nu)),
            "G_times_nu": g * nu,
            # ---- crystallographic / structural descriptors ----
            "space_group": sg,
            "volume": vol,
            "volume_per_atom": vol_per_atom,
            "a": a, "b": b, "c": c,
            "alpha": alpha, "beta": beta, "gamma": gamma,
            "a_over_b": a / b if b else np.nan,
            "c_over_a": c / a if a else np.nan,
            "n_sites": float(n_sites),
            "n_elements": float(len(els)),
            "density": density,
            "density_per_atom": density / n_sites if vol > 0 else np.nan,
            "total_mass": total_mass,
            "mean_atomic_number": mean_z,
            "std_atomic_number": std_z,
            "mean_atomic_mass": mean_m,
            "std_atomic_mass": std_m,
            "min_atomic_number": float(zs.min()) if len(zs) else np.nan,
            "max_atomic_number": float(zs.max()) if len(zs) else np.nan,
            "max_stoich_fraction": float(stoich.max() / stoich.sum()) if len(stoich) else np.nan,
            "min_dist": min_dist,
            "mean_min_dist": mean_dist,
            "min_dist_over_cube_root_vol": min_dist / vol ** (1.0 / 3.0) if vol > 0 else np.nan,
            # ---- couplings between elasticity and structure/chemistry ----
            "G_times_volume_per_atom": g * vol_per_atom,
            "G_times_density": g * density if np.isfinite(density) else np.nan,
            "G_over_min_dist": g / min_dist if np.isfinite(min_dist) and min_dist > 0 else np.nan,
            "G_times_mean_atomic_number": g * mean_z,
            "G_times_max_atomic_number": g * float(zs.max()) if len(zs) else np.nan,
            "nu_times_mean_atomic_number": nu * mean_z,
        })

    feat = pd.DataFrame(rows, index=df.index)

    # crystal system one-hot (cubic is the reference level)
    systems = df["space_group"].map(crystal_system)
    for name, _ in CRYSTAL_SYSTEMS[:-1]:
        feat[f"crystal_system_{name}"] = (systems == name).astype(float)

    return feat


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #
def build_model(n_estimators: int = 500, **overrides) -> RandomForestRegressor:
    params = dict(
        n_estimators=n_estimators,
        max_features=1.0,
        min_samples_leaf=1,
        min_samples_split=2,
        bootstrap=True,
        n_jobs=-1,
        random_state=RANDOM_STATE,
    )
    params.update(overrides)
    return RandomForestRegressor(**params)


def cv_predict(X: pd.DataFrame, y: np.ndarray, mode: str,
               n_splits: int = 5, **params) -> np.ndarray:
    """Cross-validated predictions of the full pipeline (mode = direct|offset)."""
    cv = KFold(n_splits=n_splits, shuffle=True, random_state=RANDOM_STATE)
    if mode == "offset":
        offset = X[OFFSET_FEATURE].to_numpy(dtype=float)
        resid = cross_val_predict(build_model(**params), X, y - offset, cv=cv, n_jobs=1)
        return offset + resid
    return cross_val_predict(build_model(**params), X, y, cv=cv, n_jobs=1)


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "rmse": float(root_mean_squared_error(y_true, y_pred)),
        "mae": float(mean_absolute_error(y_true, y_pred)),
        "r2": float(r2_score(y_true, y_pred)),
    }


def main() -> None:
    train = pd.read_csv(TRAIN_CSV)
    test = pd.read_csv(TEST_CSV)
    print(f"train: {train.shape} | test: {test.shape}")

    X_train = featurize(train).replace([np.inf, -np.inf], np.nan)
    X_test = featurize(test).replace([np.inf, -np.inf], np.nan)[X_train.columns]
    y_train = train[TARGET].to_numpy(dtype=float)
    print(f"descriptors: {X_train.shape[1]} | NaN in train: {int(X_train.isna().sum().sum())}"
          f" | NaN in test: {int(X_test.isna().sum().sum())}")

    # ---- light hyper-parameter scan over both formulations (3-fold) ----
    grid = [
        dict(max_features=0.33, min_samples_leaf=1),
        dict(max_features=0.5, min_samples_leaf=1),
        dict(max_features=1.0, min_samples_leaf=1),
        dict(max_features=0.5, min_samples_leaf=2),
        dict(max_features=1.0, min_samples_leaf=2),
    ]
    best = None
    for mode in ("direct", "offset"):
        for params in grid:
            p = cv_predict(X_train, y_train, mode, n_splits=3, n_estimators=200, **params)
            rmse = root_mean_squared_error(y_train, p)
            print(f"  [{mode:6s}] {params} -> 3-fold RMSE {rmse:.4f}")
            if best is None or rmse < best[0]:
                best = (rmse, mode, params)

    _, best_mode, best_params = best
    print(f"best configuration: mode={best_mode}, {best_params}")

    # ---- 5-fold cross-validated comparison of the two formulations ----
    reports = {}
    for mode in ("direct", "offset"):
        pred_cv = cv_predict(X_train, y_train, mode, n_splits=5,
                             n_estimators=500, **best_params)
        reports[mode] = metrics(y_train, pred_cv)
        print("5-fold CV [{:6s}] -> RMSE {:.4f} | MAE {:.4f} | R2 {:.8f}".format(
            mode, reports[mode]["rmse"], reports[mode]["mae"], reports[mode]["r2"]))

    # ---- refit the winning configuration on the whole training set ----
    model = build_model(n_estimators=500, **best_params)
    if best_mode == "offset":
        offset_train = X_train[OFFSET_FEATURE].to_numpy(dtype=float)
        model.fit(X_train, y_train - offset_train)
        pred = X_test[OFFSET_FEATURE].to_numpy(dtype=float) + model.predict(X_test)
    else:
        model.fit(X_train, y_train)
        pred = model.predict(X_test)

    pred = np.clip(pred, 0.0, None)  # bulk moduli are strictly positive

    top = sorted(zip(model.feature_importances_, X_train.columns), reverse=True)[:10]
    print("top-10 features:")
    for imp, name in top:
        print(f"  {name:<34s} {imp:.4f}")

    out = pd.DataFrame({"material_id": test["material_id"].to_numpy(), TARGET: pred})
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT_CSV, index=False)
    print(f"wrote {OUT_CSV}  ({len(out)} rows)")
    print(out.head().to_string(index=False))
    print(out[TARGET].describe().to_string())


if __name__ == "__main__":
    main()
