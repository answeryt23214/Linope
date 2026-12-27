"""Compute PSS-10 subscale and total scores from questionnaire data."""

import pickle
from pathlib import Path

import pandas as pd


def main():
    base_dir = Path(__file__).resolve().parent
    input_path = (
        base_dir
        / "benchmark"
        / "datasets"
        / "biopsykit_questionnaire_data"
        / "questionnaire_data.pkl"
    )
    output_path = base_dir / "pred_results" / "questionnaire_pred.csv"

    with open(input_path, "rb") as f:
        questionnaire_data = pickle.load(f)

    # PSS-10 item groups (1-based numbering):
    # Perceived helplessness: items 1, 2, 3, 6, 9, 10 (scored directly)
    # Perceived self-efficacy: items 4, 5, 7, 8 (reverse scored, 0-4 scale)
    helplessness_items = [1, 2, 3, 6, 9, 10]
    self_efficacy_items = [4, 5, 7, 8]

    helplessness = questionnaire_data[
        [f"PSS_{i:02d}" for i in helplessness_items]
    ].sum(axis=1)
    self_efficacy = sum(
        4 - questionnaire_data[f"PSS_{i:02d}"] for i in self_efficacy_items
    )
    total = helplessness + self_efficacy

    result = pd.DataFrame(
        {
            "subject": questionnaire_data.index,
            "perceived helplessness": helplessness.to_numpy(),
            "perceived self-efficacy": self_efficacy.to_numpy(),
            "total PSS score": total.to_numpy(),
        }
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_path, index=False, header=False)


if __name__ == "__main__":
    main()
