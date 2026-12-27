"""Compute similarity between cognitive models and personality-trait patterns.

The model prediction CSV files contain syllogistic reasoning predictions for
seven cognitive theories.  Each prediction is expanded into a length-576 vector
(64 syllogisms x 9 possible responses), and its cosine similarity is computed
with the pre-computed high-conscientiousness and high-openness patterns.
"""

import os

import numpy as np
import pandas as pd


# Ordering used by the original cognitive-modeling data (ccobra conventions).
SYLLOGISMS = [f"{first}{second}{figure}"
              for first in "AIEO"
              for second in "AIEO"
              for figure in "1234"]

RESPONSES = [
    "Aac", "Aca",
    "Iac", "Ica",
    "Eac", "Eca",
    "Oac", "Oca",
    "NVC",
]

PROPERTIES = ["conscientiousness", "openness"]

MODEL_NAMES = [
    "Atmosphere",
    "Conversion",
    "Matching",
    "MMT",
    "PHM",
    "PSYCOP",
    "VerbalModels",
]

DATA_DIR = os.path.join("benchmark", "datasets", "CogSci_pattern_high_sim_data")
OUTPUT_PATH = os.path.join("pred_results", "CogSci_pattern_high_sim_data_pred.csv")


def encode_predictions(model_df):
    """Convert a model's syllogism predictions to a 576-dimensional vector."""
    model_vec = np.zeros(len(SYLLOGISMS) * len(RESPONSES), dtype=float)

    for i, syllogism in enumerate(SYLLOGISMS):
        matches = model_df.loc[model_df["Syllogism"] == syllogism, "Prediction"]
        predictions = matches.values[0].split(";")
        weight = 1.0 / len(predictions)
        for prediction in predictions:
            pred_idx = RESPONSES.index(prediction)
            model_vec[i * len(RESPONSES) + pred_idx] += weight

    return model_vec


def cosine_similarity(a, b):
    denominator = np.linalg.norm(a) * np.linalg.norm(b)
    if denominator == 0:
        return 0.0
    return float(np.dot(a, b) / denominator)


def main():
    model_dfs = {
        name: pd.read_csv(os.path.join(DATA_DIR, f"{name}.csv"))
        for name in MODEL_NAMES
    }
    model_vecs = {
        name: encode_predictions(model_df)
        for name, model_df in model_dfs.items()
    }

    high_models = {prop: {} for prop in PROPERTIES}

    for prop in PROPERTIES:
        pattern_path = os.path.join(DATA_DIR, f"fit_result_{prop}_W_high.npy")
        high_pattern = np.load(pattern_path)[:, 1]

        for model_name in MODEL_NAMES:
            high_models[prop][model_name] = cosine_similarity(
                high_pattern, model_vecs[model_name]
            )

    results_df = pd.DataFrame(high_models, columns=PROPERTIES)

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    results_df.to_csv(OUTPUT_PATH)


if __name__ == "__main__":
    main()
