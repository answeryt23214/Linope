"""Compute pattern similarity between cognitive models and high trait patterns.

For each cognitive-model CSV, predictions are converted into a 64 x 9 response
pattern (uniform probability over each model's predicted conclusion set for a
syllogism), flattened to a 576-dimensional vector, and compared by cosine
similarity with the pre-computed high-conscientiousness and high-openness
patterns.  When a trait pattern file contains multiple pattern columns, the
similarity score is averaged over those columns.
"""

from pathlib import Path
import glob

import numpy as np
import pandas as pd


# Response categories in the order used by the pre-computed pattern arrays.
CONCLUSIONS = ["Aac", "Aca", "Iac", "Ica", "Eac", "Eca", "Oac", "Oca", "NVC"]
TRAITS = ["conscientiousness", "openness"]


def build_model_pattern(csv_path: Path) -> np.ndarray:
    """Convert a model-prediction CSV to a flattened 64 x 9 float pattern."""
    df = pd.read_csv(csv_path)
    n_syllogisms = len(df)
    onehot_sets = np.zeros((n_syllogisms, len(CONCLUSIONS)), dtype=float)

    for i, prediction in enumerate(df["Prediction"].fillna("")):
        labels = [t.strip() for t in str(prediction).split(";") if t.strip()]
        idx = [CONCLUSIONS.index(t) for t in labels if t in CONCLUSIONS]
        if idx:
            onehot_sets[i, idx] = 1.0 / len(idx)

    return onehot_sets.ravel()


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    na = np.linalg.norm(a)
    nb = np.linalg.norm(b)
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def load_trait_patterns(data_dir: Path) -> dict[str, np.ndarray]:
    patterns = {}
    for trait in TRAITS:
        path = data_dir / f"fit_result_{trait}_W_high.npy"
        arr = np.load(path)
        if arr.ndim == 1:
            arr = arr[:, None]
        patterns[trait] = arr
    return patterns


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "CogSci_pattern_high_sim_data"
    out_dir = root / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)

    trait_patterns = load_trait_patterns(data_dir)

    csv_files = sorted(glob.glob(str(data_dir / "*.csv")))
    rows = []
    for csv_file in csv_files:
        csv_path = Path(csv_file)
        model_name = csv_path.stem
        model_pattern = build_model_pattern(csv_path)

        scores = {"model": model_name}
        for trait in TRAITS:
            pattern = trait_patterns[trait]
            # Each column of the pre-computed trait file is a pattern vector.
            col_sims = [
                cosine_similarity(model_pattern, pattern[:, j])
                for j in range(pattern.shape[1])
            ]
            scores[trait] = float(np.mean(col_sims))
        rows.append(scores)

    result = pd.DataFrame(rows).set_index("model")[TRAITS]
    out_path = out_dir / "CogSci_pattern_high_sim_data_pred.csv"
    result.to_csv(out_path)
    print(result.to_string())
    print(f"\nSaved to {out_path}")


if __name__ == "__main__":
    main()
