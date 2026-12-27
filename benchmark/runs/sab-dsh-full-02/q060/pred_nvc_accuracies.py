#!/usr/bin/env python3
"""Evaluate syllogistic reasoning models and NVC rules against the MFA benchmark.

For every model in the benchmark, every NVC rule, and every one of the 64
canonical syllogisms, the script applies the rule to the model's prediction,
compares plain and rule-adjusted predictions with the most frequent answer
(MFA) produced by the human participants in Ragni2016.csv, and writes the
detailed results to pred_results/accuracies.csv.
"""

import csv
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATASET_DIR = BASE_DIR / "benchmark" / "datasets" / "nvc"
OUTPUT_PATH = BASE_DIR / "pred_results" / "accuracies.csv"

QUANTIFIER_TO_LETTER = {
    "All": "A",
    "Some": "I",
    "No": "E",
    "Some not": "O",
}

MODELS = [
    "PSYCOP",
    "Matching",
    "VerbalModels",
    "MMT",
    "Conversion",
    "PHM",
    "Atmosphere",
]

RULES = [
    "PartNeg",
    "EmptyStart",
    "FiguralRule",
    "NegativityRule",
    "ParticularityRule",
]


def encode_syllogism(task):
    """Return (syllogism_id, first_end_term, second_end_term) for a task.

    A task has the form ``Q1;s1;p1/Q2;s2;p2``.  The terms are the two end
    terms and the shared middle term.  The ccobra figure numbering used by
    the benchmark is: (middle position in P1, middle position in P2)
    (P, S) -> 1, (S, P) -> 2, (P, P) -> 3, (S, S) -> 4.
    """
    p1, p2 = task.split("/")
    q1, s1, p1_term = p1.split(";")
    q2, s2, p2_term = p2.split(";")

    shared = (set((s1, p1_term)) & set((s2, p2_term))).pop()

    pos1 = "S" if s1 == shared else "P"
    pos2 = "S" if s2 == shared else "P"
    figure = {
        ("P", "S"): 1,
        ("S", "P"): 2,
        ("P", "P"): 3,
        ("S", "S"): 4,
    }[(pos1, pos2)]

    syllogism_id = "{}{}{}".format(
        QUANTIFIER_TO_LETTER[q1],
        QUANTIFIER_TO_LETTER[q2],
        figure,
    )

    end_term_1 = p1_term if s1 == shared else s1
    end_term_2 = p2_term if s2 == shared else s2
    return syllogism_id, end_term_1, end_term_2


def encode_response(response, end_term_1, end_term_2):
    """Encode a human response in canonical form (e.g. ``Aac`` or ``NVC``)."""
    if response.strip() == "NVC":
        return "NVC"

    quantifier, subject, predicate = response.split(";")
    if subject == end_term_1 and predicate == end_term_2:
        order = "ac"
    else:
        order = "ca"
    return QUANTIFIER_TO_LETTER[quantifier] + order


def compute_mfa():
    """Compute the most frequent answer (MFA) for each syllogism."""
    responses = {}
    order = []
    counts = {}

    with (DATASET_DIR / "Ragni2016.csv").open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            syllogism_id, term1, term2 = encode_syllogism(row["task"])
            if syllogism_id not in counts:
                counts[syllogism_id] = Counter()
                order.append(syllogism_id)
            encoded = encode_response(row["response"], term1, term2)
            counts[syllogism_id][encoded] += 1

    for syllogism_id in order:
        responses[syllogism_id] = counts[syllogism_id].most_common(1)[0][0]

    return responses, order


def load_model_predictions():
    """Load plain predictions for all benchmark models."""
    predictions = {}
    models_dir = DATASET_DIR / "scripts" / "indiv_table" / "models"
    for model in MODELS:
        model_predictions = {}
        with (models_dir / "{}.csv".format(model)).open(
            newline="", encoding="utf-8"
        ) as fh:
            for row in csv.DictReader(fh):
                model_predictions[row["Syllogism"]] = row["Prediction"]
        predictions[model] = model_predictions
    return predictions


def is_negative(quantifier_letter):
    return quantifier_letter in ("E", "O")


def is_particular(quantifier_letter):
    return quantifier_letter in ("I", "O")


def rule_fires(rule, syllogism_id):
    """Return True if the NVC rule replaces the model prediction with NVC."""
    q1, q2, figure = syllogism_id[0], syllogism_id[1], int(syllogism_id[2])

    if rule == "PartNeg":
        return q1 != "A" and q2 != "A"
    if rule == "EmptyStart":
        return (
            (figure == 1 and q1 == "E")
            or (figure == 2 and q2 == "E")
        )
    if rule == "FiguralRule":
        return figure in (3, 4)
    if rule == "NegativityRule":
        return is_negative(q1) and is_negative(q2)
    if rule == "ParticularityRule":
        return is_particular(q1) and is_particular(q2)
    raise ValueError("Unknown rule: {}".format(rule))


def prediction_hit(prediction, truth):
    """Score a prediction set/category against the single MFA answer.

    If the prediction is a set of alternatives, the score is 1 / set size
    when the truth is included and 0 otherwise.  NVC is a single answer.
    """
    if prediction == "NVC":
        return 1.0 if truth == "NVC" else 0.0

    alternatives = prediction.split(";")
    if truth in alternatives:
        return 1.0 / len(alternatives)
    return 0.0


def main():
    truth, syllogism_order = compute_mfa()
    model_predictions = load_model_predictions()

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "model",
        "nvc",
        "task",
        "prediction",
        "plain_prediction",
        "truth",
        "improvement",
        "hit_model",
        "hit_nvc",
    ]

    rows = []
    for model in MODELS:
        for syllogism_id in syllogism_order:
            plain_prediction = model_predictions[model][syllogism_id]
            true_answer = truth[syllogism_id]
            hit_model = prediction_hit(plain_prediction, true_answer)

            for rule in RULES:
                if rule_fires(rule, syllogism_id):
                    prediction = "NVC"
                else:
                    prediction = plain_prediction

                hit_nvc = prediction_hit(prediction, true_answer)
                rows.append(
                    {
                        "model": model,
                        "nvc": rule,
                        "task": syllogism_id,
                        "prediction": prediction,
                        "plain_prediction": plain_prediction,
                        "truth": true_answer,
                        "improvement": hit_nvc - hit_model,
                        "hit_model": hit_model,
                        "hit_nvc": hit_nvc,
                    }
                )

    with OUTPUT_PATH.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print("Wrote {} rows to {}".format(len(rows), OUTPUT_PATH))


if __name__ == "__main__":
    main()
