#!/usr/bin/env python3
"""Generate individuals.csv for the NVC syllogistic reasoning benchmark.

For every participant in Ragni2016.csv, the script determines which NVC rule
gives the best fit for each syllogistic model.  A model-rule combination
predicts either NVC (if the rule is triggered by the syllogism) or the
model's predicted set of conclusions.  The per-task fit of an individual
response is the reciprocal size of the predicted conclusion set if the
response is contained in that set, and zero otherwise.

The output CSV contains one row per model-rule combination in the format:

    Model;Rule;Num persons
"""

import csv
from collections import defaultdict
from pathlib import Path


QUANTIFIER_CODES = {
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


def parse_task(task):
    """Return (syllogism_code, unique_term_premise1, unique_term_premise2)."""
    premise1, premise2 = task.split("/")
    q1, s1, p1 = premise1.split(";")
    q2, s2, p2 = premise2.split(";")

    terms1 = {s1, p1}
    terms2 = {s2, p2}
    middle = list(terms1 & terms2)[0]

    if p1 == middle and s2 == middle:
        figure = 1
    elif s1 == middle and p2 == middle:
        figure = 2
    elif p1 == middle and p2 == middle:
        figure = 3
    elif s1 == middle and s2 == middle:
        figure = 4
    else:
        raise ValueError("Cannot determine figure for task: %s" % task)

    u1 = s1 if s1 != middle else p1
    u2 = s2 if s2 != middle else p2
    code = QUANTIFIER_CODES[q1] + QUANTIFIER_CODES[q2] + str(figure)
    return code, u1, u2


def parse_response(response, u1, u2):
    """Encode a raw response using the s- and c-terms of the syllogism."""
    if response == "NVC":
        return "NVC"

    quantifier, subject, predicate = response.split(";")

    def term_label(term):
        if term == u1:
            return "a"
        if term == u2:
            return "c"
        raise ValueError("Response term %r not in %r / %r" % (term, u1, u2))

    return (
        QUANTIFIER_CODES[quantifier]
        + term_label(subject)
        + term_label(predicate)
    )


def rule_triggers(rule, syllogism):
    """Return True if the NVC rule overrides the model prediction."""
    q1, q2 = syllogism[0], syllogism[1]
    figure = int(syllogism[2])

    if rule == "PartNeg":
        return q1 != "A" and q2 != "A"
    if rule == "EmptyStart":
        return (figure == 1 and q1 == "E") or (figure == 2 and q2 == "E")
    if rule == "FiguralRule":
        return figure in (3, 4)
    if rule == "NegativityRule":
        return q1 in ("E", "O") and q2 in ("E", "O")
    if rule == "ParticularityRule":
        return q1 in ("I", "O") and q2 in ("I", "O")
    raise ValueError("Unknown rule: %s" % rule)


def load_model_predictions(models_dir):
    predictions = {}
    for model in MODELS:
        model_predictions = {}
        with open(models_dir / (model + ".csv"), newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                model_predictions[row["Syllogism"]] = set(
                    row["Prediction"].split(";")
                )
        predictions[model] = model_predictions
    return predictions


def load_individual_responses(dataset_dir):
    """Load each participant's responses in trial-sequence order."""
    responses_by_id = defaultdict(list)

    with open(dataset_dir / "Ragni2016.csv", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            syllogism, u1, u2 = parse_task(row["task"])
            response_code = parse_response(row["response"], u1, u2)
            participant_id = row["id"]
            sequence = int(row["sequence"])
            responses_by_id[participant_id].append(
                (sequence, syllogism, response_code)
            )

    ordered_responses = {}
    for participant_id, entries in responses_by_id.items():
        entries.sort(key=lambda entry: entry[0])
        ordered_responses[participant_id] = [
            (syllogism, response_code)
            for _, syllogism, response_code in entries
        ]
    return ordered_responses


def build_predictions(model_predictions):
    """Build the predicted response set for every model-rule combination."""
    combined = {}
    for model in MODELS:
        for rule in RULES:
            combo_predictions = {}
            for syllogism, model_set in model_predictions[model].items():
                if rule_triggers(rule, syllogism):
                    combo_predictions[syllogism] = {"NVC"}
                else:
                    combo_predictions[syllogism] = model_set
            combined[(model, rule)] = combo_predictions
    return combined


def compute_counts(ordered_responses, combined_predictions):
    counts = {(model, rule): 0 for model in MODELS for rule in RULES}

    for entries in ordered_responses.values():
        # For each model, find the rule(s) with the best fit score.
        for model in MODELS:
            rule_scores = {}
            for rule in RULES:
                predictions = combined_predictions[(model, rule)]
                score = 0.0
                for syllogism, response_code in entries:
                    predicted_set = predictions[syllogism]
                    if response_code in predicted_set:
                        score += 1.0 / len(predicted_set)
                rule_scores[rule] = score

            best_score = max(rule_scores.values())
            for rule in RULES:
                if rule_scores[rule] == best_score:
                    counts[(model, rule)] += 1

    return counts


def main():
    root_dir = Path(__file__).resolve().parent
    dataset_dir = root_dir / "benchmark" / "datasets" / "nvc"
    models_dir = dataset_dir / "scripts" / "indiv_table" / "models"
    output_dir = root_dir / "pred_results"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "individuals.csv"

    model_predictions = load_model_predictions(models_dir)
    ordered_responses = load_individual_responses(dataset_dir)
    combined_predictions = build_predictions(model_predictions)
    counts = compute_counts(ordered_responses, combined_predictions)

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter=";", lineterminator="\n")
        writer.writerow(["Model", "Rule", "Num persons"])
        for model in MODELS:
            for rule in RULES:
                writer.writerow([model, rule, counts[(model, rule)]])

    print("Wrote %s" % output_path)


if __name__ == "__main__":
    main()
