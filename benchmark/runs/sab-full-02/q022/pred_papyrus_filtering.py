"""Filter the PAPYRUS dataset for the requested protein classes and species."""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
INPUT_DIR = ROOT / "benchmark" / "datasets" / "papyrus"
ACTIVITY_PATH = INPUT_DIR / "papyrus_unfiltered.pkl"
PROTEIN_PATH = INPUT_DIR / "papyrus_protein_set.pkl"
OUTPUT_PATH = ROOT / "pred_results" / "papyrus_filtered.pkl"

QUALITY_LEVELS = {"high", "medium"}
TARGET_CLASS_PATTERNS = (
    r"ligand-gated ion channels?",
    r"slc superfamily of solute carriers",
)
SPECIES_PREFIXES = ("Homo sapiens", "Rattus norvegicus")


def has_positive_activity_flag(series: pd.Series) -> pd.Series:
    """Return True when a semicolon-separated PAPYRUS flag list contains a 1."""
    return series.fillna("").astype(str).map(
        lambda value: any(token.strip() == "1" for token in value.split(";"))
    )


def main() -> None:
    activities = pd.read_pickle(ACTIVITY_PATH)
    proteins = pd.read_pickle(PROTEIN_PATH)

    # One protein record is sufficient for each target_id. Keep only proteins
    # whose organism and classification satisfy the requested criteria.
    proteins = proteins.drop_duplicates(subset="target_id").copy()
    classification = proteins["Classification"].fillna("").astype(str)
    organism = proteins["Organism"].fillna("").astype(str)

    class_mask = classification.str.contains(
        "|".join(TARGET_CLASS_PATTERNS), case=False, regex=True
    )
    species_mask = organism.map(
        lambda value: any(value.startswith(prefix) for prefix in SPECIES_PREFIXES)
    )
    valid_target_ids = set(proteins.loc[class_mask & species_mask, "target_id"])

    quality_mask = (
        activities["Quality"].fillna("").astype(str).str.strip().str.lower().isin(QUALITY_LEVELS)
    )
    target_mask = activities["target_id"].isin(valid_target_ids)
    activity_mask = has_positive_activity_flag(
        activities["type_Ki"]
    ) | has_positive_activity_flag(activities["type_KD"])

    filtered = activities.loc[quality_mask & target_mask & activity_mask].copy()

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    filtered.to_pickle(OUTPUT_PATH)

    print(f"Saved {len(filtered)} filtered rows to {OUTPUT_PATH}")
    print(f"Columns: {list(filtered.columns)}")


if __name__ == "__main__":
    main()
