#!/usr/bin/env python3
"""Filter hit compounds by PAINS/Brenk alerts and similarity to active training compounds."""

from pathlib import Path
import csv
import sys

try:
    from rdkit import Chem, DataStructs
    from rdkit.Chem import FilterCatalog, rdFingerprintGenerator
except ModuleNotFoundError:
    # Support a workspace-local RDKit installation if the system environment lacks it.
    local_deps = Path(__file__).resolve().parent / ".deps"
    if local_deps.is_dir():
        sys.path.insert(0, str(local_deps))
    from rdkit import Chem, DataStructs
    from rdkit.Chem import FilterCatalog, rdFingerprintGenerator


def resolve_dataset_dir(base_dir: Path) -> Path:
    candidates = [
        base_dir / "benchmark" / "datasets" / "compound_filter",
        base_dir / "benchmark" / "datasets" / "compound_filter" / "compound_filter",
    ]
    for candidate in candidates:
        if (candidate / "hits.csv").is_file() and (candidate / "train.csv").is_file():
            return candidate
    raise FileNotFoundError("Could not locate compound_filter/hits.csv and train.csv")


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    dataset_dir = resolve_dataset_dir(base_dir)

    with (dataset_dir / "train.csv").open("r", encoding="utf-8-sig", newline="") as f:
        train_rows = list(csv.DictReader(f))
    with (dataset_dir / "hits.csv").open("r", encoding="utf-8-sig", newline="") as f:
        hit_rows = list(csv.DictReader(f))

    filter_params = FilterCatalog.FilterCatalogParams()
    filter_params.AddCatalog(FilterCatalog.FilterCatalogParams.FilterCatalogs.PAINS)
    filter_params.AddCatalog(FilterCatalog.FilterCatalogParams.FilterCatalogs.BRENK)
    catalog = FilterCatalog.FilterCatalog(filter_params)

    fp_generator = rdFingerprintGenerator.GetMorganGenerator(radius=2, fpSize=2048)

    active_fps = []
    for row in train_rows:
        activity = str(row.get("ACTIVITY", "")).strip()
        try:
            is_active = float(activity) == 1.0
        except ValueError:
            is_active = activity.lower() in {"active", "true", "yes"}
        if not is_active:
            continue
        mol = Chem.MolFromSmiles(row["SMILES"])
        if mol is not None:
            active_fps.append(fp_generator.GetFingerprint(mol))

    kept_smiles = []
    for row in hit_rows:
        smiles = row["SMILES"]
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            continue
        if catalog.HasMatch(mol):
            continue
        fp = fp_generator.GetFingerprint(mol)
        if active_fps:
            max_similarity = max(
                DataStructs.BulkTanimotoSimilarity(fp, active_fps)
            )
            if max_similarity >= 0.5:
                continue
        kept_smiles.append(smiles)

    output_path = base_dir / "pred_results" / "compound_filter_results.txt"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as f:
        for smiles in kept_smiles:
            f.write(smiles + "\n")

    print(f"Kept {len(kept_smiles)} compounds; wrote {output_path}")


if __name__ == "__main__":
    main()
