#!/usr/bin/env python3
"""Visualize the chemical space of A2A receptor ligands.

The input is a TSV file with at least a SMILES column and an activity column
(pChEMBL values).  Molecular fingerprints are computed for every compound and
projected to two dimensions with t-SNE.  Points are coloured by their activity
value and the figure is saved as a PNG image.

The program uses RDKit Morgan fingerprints when RDKit is installed and falls
back to a self-contained SMILES graph / circular fingerprint implementation
otherwise, so it can run as a standalone script in minimal environments.
"""

from __future__ import annotations

import argparse
import math
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import Normalize
from sklearn.decomposition import PCA
from sklearn.manifold import TSNE


# ---------------------------------------------------------------------------
# Fingerprint generation
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"(\[[^\]]+\]|Br|Cl|Si|Se|As|se|as|H|B|C|N|O|P|S|F|I|"
    r"b|c|n|o|p|s|\(|\)|\.|=|#|:|-|\+|\\|/|%[0-9]{2}|[0-9]|\*)"
)
_ELEMENT_RE = re.compile(r"^([0-9]+)?([A-Z][a-z]?|[a-z]{1,2})")
_BOND_ORDER = {"-": 1, "/": 1, "\\": 1, "=": 2, "#": 3, ":": 4}


def _fnv1a(text: str) -> int:
    """Deterministic 32-bit FNV-1a hash of a string."""
    h = 2166136261
    for byte in text.encode("utf-8", errors="ignore"):
        h ^= byte
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def _parse_bracket_atom(token: str) -> tuple[str, bool, int, int]:
    """Parse a bracket atom such as [nH], [N+], [13CH3]."""
    body = token[1:-1]
    match = _ELEMENT_RE.match(body)
    if not match:
        return ("C", False, 0, 0)
    raw_element = match.group(2)
    element = raw_element.capitalize() if len(raw_element) > 1 else raw_element.upper()
    aromatic = raw_element.islower()
    rest = body[match.end():]

    charge = 0
    for sign, digits in re.findall(r"([+-])(\d*)", rest):
        amount = int(digits) if digits else 1
        charge += amount if sign == "+" else -amount

    h_match = re.search(r"H(\d*)", rest)
    h_count = 0
    if h_match:
        h_count = int(h_match.group(1)) if h_match.group(1) else 1
    return (element, aromatic, charge, h_count)


def _parse_smiles_graph(smiles: str):
    """Parse a SMILES string into atoms and bonds.

    Returns
    -------
    atoms : list[dict]
        Each atom has element, aromatic, charge, hcount and degree keys.
    bonds : list[tuple[int, int, int]]
        Bond records (i, j, order), where order 4 denotes aromatic.
    """
    atoms = []
    bonds = []
    adjacency = []
    prev = None
    pending_bond = None
    branch_stack = []
    ring_open = {}

    tokens = _TOKEN_RE.findall(smiles)
    for token in tokens:
        if token == "(":
            branch_stack.append(prev)
            continue
        if token == ")":
            if branch_stack:
                prev = branch_stack.pop()
            pending_bond = None
            continue
        if token == ".":
            prev = None
            pending_bond = None
            continue
        if token in _BOND_ORDER:
            pending_bond = _BOND_ORDER[token]
            continue
        if token.isdigit() or (
            token.startswith("%") and len(token) == 3 and token[1:].isdigit()
        ):
            ring_id = token[1:] if token.startswith("%") else token
            if prev is None:
                pending_bond = None
                continue
            if ring_id in ring_open:
                open_atom, open_bond = ring_open.pop(ring_id)
                order = pending_bond or open_bond
                if order is None:
                    order = (
                        4
                        if atoms[open_atom]["aromatic"] and atoms[prev]["aromatic"]
                        else 1
                    )
                bonds.append((open_atom, prev, order))
                adjacency[open_atom].append((prev, order))
                adjacency[prev].append((open_atom, order))
            else:
                ring_open[ring_id] = (prev, pending_bond)
            pending_bond = None
            continue
        if token == "*":
            continue

        # Atom token
        if token.startswith("["):
            element, aromatic, charge, h_count = _parse_bracket_atom(token)
        else:
            element = token.capitalize() if len(token) > 1 else token.upper()
            aromatic = token.islower()
            charge = 0
            # Rough implicit hydrogen count for common organic atoms.
            h_count = {
                "C": 3,
                "N": 2,
                "O": 1,
                "S": 1,
                "P": 2,
                "B": 2,
            }.get(element, 0) if not aromatic else 0

        atom_index = len(atoms)
        atoms.append(
            {
                "element": element,
                "aromatic": aromatic,
                "charge": charge,
                "hcount": h_count,
                "degree": 0,
            }
        )
        adjacency.append([])
        if prev is not None:
            order = pending_bond
            if order is None:
                order = (
                    4
                    if aromatic and atoms[prev]["aromatic"]
                    else 1
                )
            bonds.append((prev, atom_index, order))
            adjacency[prev].append((atom_index, order))
            adjacency[atom_index].append((prev, order))
        prev = atom_index
        pending_bond = None

    for i, neighbors in enumerate(adjacency):
        atoms[i]["degree"] = len(neighbors)
    return atoms, bonds, adjacency


def _custom_circular_fingerprint(
    smiles: str, n_bits: int = 2048, radius: int = 2
) -> np.ndarray:
    """Compute an ECFP-like circular fingerprint using only standard Python."""
    fp = np.zeros(n_bits, dtype=np.float32)
    try:
        atoms, _bonds, adjacency = _parse_smiles_graph(smiles)
    except Exception:
        atoms = []

    if not atoms:
        # Last-resort fallback: hashed SMILES character n-grams.
        for n in (2, 3, 4, 5):
            for i in range(max(0, len(smiles) - n + 1)):
                bit = _fnv1a(smiles[i:i + n]) % n_bits
                fp[bit] = 1.0
        return fp

    invariants = []
    for atom in atoms:
        invariant = (
            f"{atom['element']}|{int(atom['aromatic'])}|{atom['degree']}|"
            f"{atom['charge']}|{atom['hcount']}"
        )
        invariants.append(f"{_fnv1a(invariant):08x}")

    for current_radius in range(radius + 1):
        for invariant in invariants:
            bit = _fnv1a(f"{current_radius}|{invariant}") % n_bits
            fp[bit] = 1.0
        if current_radius == radius:
            break
        next_invariants = []
        for i, neighbors in enumerate(adjacency):
            neighborhood = sorted(
                (order, invariants[j]) for j, order in neighbors
            )
            descriptor = invariants[i] + "|" + ";".join(
                f"{order}:{neighbor_inv}" for order, neighbor_inv in neighborhood
            )
            next_invariants.append(f"{_fnv1a(descriptor):08x}")
        invariants = next_invariants
    return fp


def _rdkit_morgan_fingerprint(smiles: str, n_bits: int = 2048, radius: int = 2):
    """Compute a Morgan fingerprint with RDKit if it is available."""
    try:
        from rdkit import Chem
        from rdkit.Chem import AllChem
    except ImportError:
        return None

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    try:
        from rdkit.Chem import rdFingerprintGenerator

        generator = rdFingerprintGenerator.GetMorganGenerator(
            radius=radius, fpSize=n_bits
        )
        fingerprint = generator.GetFingerprint(mol)
    except Exception:
        fingerprint = AllChem.GetMorganFingerprintAsBitVect(
            mol, radius, nBits=n_bits
        )
    arr = np.zeros(n_bits, dtype=np.float32)
    for bit in fingerprint.GetOnBits():
        arr[int(bit)] = 1.0
    return arr


def compute_fingerprints(smiles_list, n_bits: int = 2048, radius: int = 2):
    """Build a fingerprint matrix for all SMILES.

    Uses RDKit Morgan fingerprints when available; otherwise uses the built-in
    circular fingerprint implementation.
    """
    rdkit_available = False
    try:
        import rdkit  # noqa: F401

        rdkit_available = True
    except ImportError:
        rdkit_available = False

    if rdkit_available:
        print("RDKit detected: using Morgan fingerprints.")
        rows = []
        valid_indices = []
        for idx, smiles in enumerate(smiles_list):
            fp = _rdkit_morgan_fingerprint(smiles, n_bits=n_bits, radius=radius)
            if fp is None:
                fp = _custom_circular_fingerprint(
                    smiles, n_bits=n_bits, radius=radius
                )
            rows.append(fp)
            valid_indices.append(idx)
        matrix = np.vstack(rows)
    else:
        print("RDKit not found: using built-in circular fingerprints.")
        matrix = np.vstack(
            [
                _custom_circular_fingerprint(s, n_bits=n_bits, radius=radius)
                for s in smiles_list
            ]
        )
    return matrix


# ---------------------------------------------------------------------------
# Data loading and plotting
# ---------------------------------------------------------------------------


def _extract_activity(df: pd.DataFrame) -> pd.Series:
    """Extract a numeric activity value per compound."""
    if "pchembl_value_Median" in df.columns:
        activity = pd.to_numeric(df["pchembl_value_Median"], errors="coerce")
        if activity.notna().any():
            return activity
    if "pchembl_value_Mean" in df.columns:
        activity = pd.to_numeric(df["pchembl_value_Mean"], errors="coerce")
        if activity.notna().any():
            return activity

    def _parse_value(value):
        if pd.isna(value):
            return np.nan
        numbers = re.findall(r"[-+]?\d*\.?\d+", str(value))
        if not numbers:
            return np.nan
        return float(np.mean([float(n) for n in numbers]))

    if "pchembl_value" in df.columns:
        return df["pchembl_value"].map(_parse_value)
    raise ValueError(
        "No activity column found (expected pchembl_value, "
        "pchembl_value_Median, or pchembl_value_Mean)."
    )


def load_data(input_path: Path) -> pd.DataFrame:
    """Load the TSV and keep rows with a valid SMILES and activity."""
    df = pd.read_csv(input_path, sep="\t", low_memory=False)
    smiles_column = None
    for candidate in ("SMILES", "smiles", "Smiles"):
        if candidate in df.columns:
            smiles_column = candidate
            break
    if smiles_column is None:
        raise ValueError("Input file does not contain a SMILES column.")

    df = df.copy()
    df["_smiles"] = df[smiles_column].astype(str).str.strip()
    df["_activity"] = _extract_activity(df)
    df = df[
        df["_smiles"].notna()
        & (df["_smiles"] != "")
        & (df["_smiles"].str.lower() != "nan")
        & df["_activity"].notna()
    ].copy()
    df = df.drop_duplicates(subset=["_smiles"]).reset_index(drop=True)
    return df


def compute_projection(fingerprints: np.ndarray, random_state: int = 42) -> np.ndarray:
    """Project fingerprints to 2D with t-SNE after PCA dimensionality reduction."""
    n_samples = fingerprints.shape[0]
    if n_samples < 3:
        coords = np.zeros((n_samples, 2), dtype=float)
        if n_samples > 1:
            coords[:, 0] = np.arange(n_samples)
        return coords

    # Reduce noise and speed up t-SNE, keeping up to 50 latent components.
    n_components = min(50, n_samples - 1, fingerprints.shape[1])
    pca_features = PCA(n_components=n_components, random_state=random_state).fit_transform(
        fingerprints
    )

    # Perplexity must be smaller than the number of samples.
    perplexity = min(30.0, max(5.0, (n_samples - 1) / 3.0))
    tsne = TSNE(
        n_components=2,
        perplexity=perplexity,
        learning_rate="auto",
        init="pca",
        metric="euclidean",
        random_state=random_state,
        max_iter=1000,
        verbose=0,
    )
    return tsne.fit_transform(pca_features)


def create_plot(df: pd.DataFrame, coords: np.ndarray, output_path: Path) -> None:
    """Create and save the chemical-space scatter plot."""
    activity = df["_activity"].to_numpy(dtype=float)
    vmin = float(np.nanmin(activity))
    vmax = float(np.nanmax(activity))
    if not math.isfinite(vmin) or not math.isfinite(vmax) or vmin == vmax:
        vmin, vmax = 0.0, 1.0
    norm = Normalize(vmin=vmin, vmax=vmax)

    fig, ax = plt.subplots(figsize=(10, 7.2), dpi=200)
    scatter = ax.scatter(
        coords[:, 0],
        coords[:, 1],
        c=activity,
        cmap="viridis",
        norm=norm,
        s=24,
        alpha=0.88,
        linewidths=0.25,
        edgecolors="white",
        rasterized=False,
    )

    cbar = fig.colorbar(scatter, ax=ax, pad=0.02, fraction=0.046)
    cbar.set_label("Activity (pChEMBL value)", fontsize=11)
    cbar.ax.tick_params(labelsize=9)

    n_active = int(np.sum(activity >= 7.0))
    n_inactive = int(len(activity) - n_active)
    fig.suptitle(
        "Chemical Space of A2A Receptor Ligands",
        fontsize=15,
        fontweight="bold",
        x=0.5,
        y=0.985,
    )
    fig.text(
        0.5,
        0.932,
        f"t-SNE projection of molecular fingerprints  |  "
        f"n = {len(activity):,} compounds  |  "
        f"pChEMBL \u2265 7: {n_active:,}, < 7: {n_inactive:,}",
        ha="center",
        va="top",
        fontsize=9.5,
        color="#444444",
    )

    ax.set_xlabel("t-SNE 1", fontsize=11)
    ax.set_ylabel("t-SNE 2", fontsize=11)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color("#bbbbbb")
    ax.spines["bottom"].set_color("#bbbbbb")
    ax.grid(False)
    fig.subplots_adjust(left=0.06, right=0.93, bottom=0.08, top=0.86)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    script_dir = Path(__file__).resolve().parent
    default_input = (
        script_dir
        / "benchmark"
        / "datasets"
        / "papyrus_vis"
        / "A2AR_LIGANDS.tsv"
    )
    if not default_input.exists():
        alt = (
            Path.cwd()
            / "benchmark"
            / "datasets"
            / "papyrus_vis"
            / "A2AR_LIGANDS.tsv"
        )
        if alt.exists():
            default_input = alt

    parser = argparse.ArgumentParser(
        description="Visualize chemical space of A2A receptor ligands."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=default_input,
        help="Input TSV file containing SMILES and activity values.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=script_dir / "pred_results" / "drugex_vis_pred.png",
        help="Destination PNG path.",
    )
    parser.add_argument(
        "--perplexity",
        type=float,
        default=30.0,
        help="t-SNE perplexity (default: 30).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for PCA and t-SNE (default: 42).",
    )
    args = parser.parse_args()

    print(f"Reading data from: {args.input}")
    df = load_data(args.input)
    print(f"Loaded {len(df):,} compounds with valid SMILES and activity.")
    if len(df) < 2:
        raise SystemExit("Not enough valid compounds to create a visualization.")

    print("Computing molecular fingerprints...")
    fingerprints = compute_fingerprints(df["_smiles"].tolist())

    print("Projecting chemical space to 2D with t-SNE...")
    if len(df) < 20:
        coords = compute_projection(fingerprints, random_state=args.seed)
    else:
        n_components = min(50, len(df) - 1, fingerprints.shape[1])
        pca_features = PCA(
            n_components=n_components, random_state=args.seed
        ).fit_transform(fingerprints)
        perplexity = min(args.perplexity, max(5.0, (len(df) - 1) / 3.0))
        coords = TSNE(
            n_components=2,
            perplexity=perplexity,
            learning_rate="auto",
            init="pca",
            metric="euclidean",
            random_state=args.seed,
            max_iter=1000,
            verbose=0,
        ).fit_transform(pca_features)

    output_path = Path(args.output)
    print(f"Saving visualization to: {output_path}")
    create_plot(df, coords, output_path)
    print("Done.")


if __name__ == "__main__":
    main()
