"""Filter the Papyrus dataset according to the requested standards.

Filters applied:
1. Keep records with quality "Medium" or above ("High" or "Medium").
2. Keep proteins classified as ligand-gated ion channels or SLC superfamily
   of solute carriers.
3. Keep records whose activity type is Ki or KD.
4. Keep human and rat data.

The filtered DataFrame is saved with its original columns to
pred_results/papyrus_filtered.pkl.
"""

from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "papyrus"
UNFILTERED_PATH = DATA_DIR / "papyrus_unfiltered.pkl"
PROTEIN_SET_PATH = DATA_DIR / "papyrus_protein_set.pkl"
OUTPUT_PATH = BASE_DIR / "pred_results" / "papyrus_filtered.pkl"

ALLOWED_QUALITIES = {"high", "medium"}
ALLOWED_CLASSIFICATIONS = (
    "Ligand-gated ion channel",
    "SLC superfamily of solute carriers",
)
ALLOWED_ORGANISMS = ("Homo sapiens", "Rattus norvegicus")


def has_activity_type(series: pd.Series, activity_type: str) -> pd.Series:
    """Return True where a semicolon-separated type column contains '1'."""
    return series.fillna("").astype(str).apply(
        lambda value: "1" in [item.strip() for item in value.split(";")]
    )


def main() -> None:
    df = pd.read_pickle(UNFILTERED_PATH)
    protein_set = pd.read_pickle(PROTEIN_SET_PATH)

    original_columns = df.columns.tolist()

    # 1. Quality: Medium or above.
    quality = df["Quality"].fillna("").astype(str).str.strip().str.lower()
    df = df[quality.isin(ALLOWED_QUALITIES)]

    # Build target_id -> (Organism, Classification) lookup. Duplicate target_id
    # entries in the protein set share the same organism and classification.
    proteins = protein_set.drop_duplicates(subset=["target_id"]).set_index("target_id")
    organism = df["target_id"].map(proteins["Organism"])
    classification = df["target_id"].map(proteins["Classification"])

    # 2. Protein class must be ligand-gated ion channel or SLC superfamily.
    classification_text = classification.fillna("").astype(str)
    class_mask = pd.Series(False, index=df.index)
    for term in ALLOWED_CLASSIFICATIONS:
        class_mask |= classification_text.str.contains(
            term, case=False, regex=False
        )
    df = df[class_mask]

    # 3. Activity type must be Ki or KD.
    ki_mask = has_activity_type(df["type_Ki"], "Ki")
    kd_mask = has_activity_type(df["type_KD"], "KD")
    df = df[ki_mask | kd_mask]

    # 4. Organism must be human or rat.
    organism_text = organism.reindex(df.index).fillna("").astype(str)
    organism_mask = pd.Series(False, index=df.index)
    for term in ALLOWED_ORGANISMS:
        organism_mask |= organism_text.str.contains(term, case=False, regex=False)
    df = df[organism_mask]

    # Keep exactly the original column names and order.
    df = df[original_columns]

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_pickle(OUTPUT_PATH)
    print(f"Filtered dataset saved to {OUTPUT_PATH} ({len(df)} rows)")


if __name__ == "__main__":
    main()
