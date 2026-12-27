#!/usr/bin/env python3
"""Generate pred_results/individuals.csv for the NVC dataset.

For every participant and every model, the participant's responses are
scored against each of the five rules combined with that model:

* if a rule triggers on an item, the combined prediction is ``NVC``;
* otherwise the model's prediction set is used.

The score is the sum over the 64 items of ``1 / len(prediction_set)`` when
the participant's response is contained in the prediction set (and 0
otherwise).  The rule(s) achieving the maximum score for a model are the
best-fitting rules for that participant, and each such (model, rule) pair
receives one associated person.  Counts are written to
``pred_results/individuals.csv`` in ``Model;Rule;Num persons`` format.
"""

import csv
from pathlib import Path

QUANT_MAP = {
    "All": "A",
    "Some": "I",
    "No": "E",
    "Some not": "O",
}

# Figure numbering used by the syllogism encoding.  Positions are the
# 1-based positions of the middle term in premise 1 and premise 2.
FIG_MAP = {
    (2, 1): 1,
    (2, 2): 3,
    (1, 1): 4,
    (1, 2): 2,
}

MODEL_ORDER = [
    "PSYCOP",
    "Matching",
    "VerbalModels",
    "MMT",
    "Conversion",
    "PHM",
    "Atmosphere",
]

RULE_ORDER = [
    "PartNeg",
    "EmptyStart",
    "FiguralRule",
    "NegativityRule",
    "ParticularityRule",
]


def is_negative(quantifier):
    return quantifier in ("No", "Some not")


def is_particular(quantifier):
    return quantifier in ("Some", "Some not")


def rule_fires(rule, q1, q2, figure):
    """Return True if the rule overrides the model prediction with NVC."""
    if rule == "PartNeg":
        return q1 != "All" and q2 != "All"
    if rule == "EmptyStart":
        return (
            (figure == 1 and is_negative(q1) and not is_particular(q1))
            or (figure == 2 and is_negative(q2) and not is_particular(q2))
        )
    if rule == "FiguralRule":
        return figure in (3, 4)
    if rule == "NegativityRule":
        return is_negative(q1) and is_negative(q2)
    if rule == "ParticularityRule":
        return is_particular(q1) and is_particular(q2)
    raise ValueError("Unknown rule: %s" % rule)


def parse_task(task):
    """Parse a task string and return (syllogism_code, figure, q1, q2, outer1)."""
    p1, p2 = task.split("/")
    q1, t1a, t1b = p1.split(";")
    q2, t2a, t2b = p2.split(";")
    p1_terms = [t1a, t1b]
    p2_terms = [t2a, t2b]

    middle_terms = set(p1_terms) & set(p2_terms)
    if len(middle_terms) != 1:
        raise ValueError("Could not identify unique middle term in: %s" % task)
    middle = next(iter(middle_terms))

    pos1 = p1_terms.index(middle) + 1
    pos2 = p2_terms.index(middle) + 1
    figure = FIG_MAP[(pos1, pos2)]
    code = QUANT_MAP[q1] + QUANT_MAP[q2] + str(figure)
    outer1 = [t for t in p1_terms if t != middle][0]
    return code, figure, q1, q2, outer1


def find_dataset_dir(start_dir):
    candidates = [
        Path.cwd() / "benchmark" / "datasets" / "nvc",
        start_dir / "benchmark" / "datasets" / "nvc",
        start_dir.parent / "benchmark" / "datasets" / "nvc",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()
    raise FileNotFoundError(
        "Could not find benchmark/datasets/nvc relative to the workspace"
    )


def load_model_predictions(dataset_dir):
    model_dir = dataset_dir / "scripts" / "indiv_table" / "models"
    models = {}
    for model in MODEL_ORDER:
        prediction_path = model_dir / (model + ".csv")
        with prediction_path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            predictions = {}
            for row in reader:
                syllogism = row["Syllogism"].strip()
                options = [p.strip() for p in row["Prediction"].split(";")]
                predictions[syllogism] = options
        models[model] = predictions
    return models


def load_participants(dataset_dir):
    data_path = dataset_dir / "Ragni2016.csv"
    participants = {}
    item_features = {}

    with data_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            code, figure, q1, q2, outer1 = parse_task(row["task"])
            item_features[code] = (q1, q2, figure)

            response = row["response"]
            if response == "NVC":
                canonical_response = "NVC"
            else:
                response_quantifier, subject, predicate = response.split(";")
                canonical_response = QUANT_MAP[response_quantifier] + (
                    "ac" if subject == outer1 else "ca"
                )

            pid = row["id"]
            participants.setdefault(pid, []).append(
                (code, canonical_response)
            )

    return participants, item_features


def build_combined_predictions(models, item_features):
    combined = {}
    for model in MODEL_ORDER:
        for rule in RULE_ORDER:
            per_rule = {}
            for code, model_options in models[model].items():
                q1, q2, figure = item_features[code]
                if rule_fires(rule, q1, q2, figure):
                    per_rule[code] = ["NVC"]
                else:
                    per_rule[code] = model_options
            combined[(model, rule)] = per_rule
    return combined


def compute_counts(participants, combined):
    counts = {
        (model, rule): 0
        for model in MODEL_ORDER
        for rule in RULE_ORDER
    }

    for items in participants.values():
        for model in MODEL_ORDER:
            rule_scores = {}
            for rule in RULE_ORDER:
                predictions = combined[(model, rule)]
                score = 0.0
                for code, response in items:
                    options = predictions[code]
                    if response in options:
                        score += 1.0 / len(options)
                rule_scores[rule] = score

            best_score = max(rule_scores.values())
            for rule in RULE_ORDER:
                if rule_scores[rule] == best_score:
                    counts[(model, rule)] += 1

    return counts


def write_counts(counts, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        writer.writerow(["Model", "Rule", "Num persons"])
        for model in MODEL_ORDER:
            for rule in RULE_ORDER:
                writer.writerow([model, rule, counts[(model, rule)]])


def main():
    start_dir = Path(__file__).resolve().parent
    dataset_dir = find_dataset_dir(start_dir)
    models = load_model_predictions(dataset_dir)
    participants, item_features = load_participants(dataset_dir)
    combined = build_combined_predictions(models, item_features)
    counts = compute_counts(participants, combined)
    output_path = start_dir / "pred_results" / "individuals.csv"
    write_counts(counts, output_path)
    print("Wrote %s" % output_path)


if __name__ == "__main__":
    main()
