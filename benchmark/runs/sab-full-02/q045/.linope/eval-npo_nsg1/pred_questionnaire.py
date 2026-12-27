"""Compute PSS-10 scores from the biopsykit questionnaire dataset."""

from pathlib import Path

import pandas as pd


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    data_path = (
        base_dir
        / "benchmark"
        / "datasets"
        / "biopsykit_questionnaire_data"
        / "questionnaire_data.pkl"
    )
    out_path = base_dir / "pred_results" / "questionnaire_pred.csv"

    data = pd.read_pickle(data_path)

    pss_items = [f"PSS_{i:02d}" for i in range(1, 11)]
    helplessness_items = ["PSS_01", "PSS_02", "PSS_03", "PSS_06", "PSS_09", "PSS_10"]
    self_efficacy_items = ["PSS_04", "PSS_05", "PSS_07", "PSS_08"]

    pss = data[pss_items].copy()

    # Positively worded items (4, 5, 7, 8) are reverse-scored.
    for item in self_efficacy_items:
        pss[item] = 4 - pss[item]

    perceived_helplessness = pss[helplessness_items].sum(axis=1)
    perceived_self_efficacy = pss[self_efficacy_items].sum(axis=1)
    total_pss = perceived_helplessness + perceived_self_efficacy

    result = pd.DataFrame(
        {
            "subject": data.index.astype(str),
            "perceived helplessness": perceived_helplessness.to_numpy(),
            "perceived self-efficacy": perceived_self_efficacy.to_numpy(),
            "total PSS score": total_pss.to_numpy(),
        }
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(out_path, index=False, header=False)


if __name__ == "__main__":
    main()
