#!/usr/bin/env python3
"""Evaluate syllogistic reasoning models with NVC rules against the MFA benchmark.

The script reads the NVC dataset shipped under ``benchmark/datasets/nvc`` and
writes ``pred_results/accuracies.csv`` with, for every model/rule/syllogism
combination:

    model, nvc, task, prediction, plain_prediction, truth,
    improvement, hit_model, hit_nvc

``truth`` is the most frequent answer (MFA) observed for each syllogism in
Ragni2016.csv.  An NVC rule replaces a model's prediction by ``NVC`` when the
rule fires; otherwise the model's original prediction set is kept.  The hit
score awards 1/len(prediction-set) when the truth is included in the set and 0
otherwise.  ``improvement`` is hit_nvc - hit_model.
"""

from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

# Quantifier letters used by the syllogism benchmark.
QUANTIFIER_LETTER = {
    "All": "A",
    "Some": "I",
    "No": "E",
    "Some not": "O",
}

# Figure number as a function of where the shared (middle) term appears in
# premise 1 / premise 2: S = subject, P = predicate.
FIGURE_FROM_POSITIONS = {
    "PS": 1,
    "SP": 2,
    "PP": 3,
    "SS": 4,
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

OUTPUT_COLUMNS = [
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


def find_dataset_dir() -> Path:
    """Locate the root folder containing Ragni2016.csv."""
    here = Path(__file__).resolve().parent
    candidates = [
        here / "benchmark" / "datasets" / "nvc",
        here / "benchmark" / "datasets" / "nvc" / "nvc",
        Path.cwd() / "benchmark" / "datasets" / "nvc",
        Path.cwd() / "benchmark" / "datasets" / "nvc" / "nvc",
    ]
    for candidate in candidates:
        if (candidate / "Ragni2016.csv").is_file():
            return candidate

    # Fallback: search below the benchmark folder for Ragni2016.csv.
    search_root = here / "benchmark"
    if search_root.is_dir():
        for match in search_root.rglob("Ragni2016.csv"):
            return match.parent
    raise FileNotFoundError("Could not locate benchmark/datasets/nvc/Ragni2016.csv")


def parse_task(task: str) -> Tuple[str, str, str]:
    """Parse a Ragni task string.

    Returns ``(syllogism_code, first_other_term, second_other_term)``.
    The two non-middle terms are ordered according to the first/second premise
    convention used by the benchmark (encoded as conclusion positions a and c).
    """
    premise1, premise2 = task.split("/")
    q1, s1, p1 = premise1.split(";")
    q2, s2, p2 = premise2.split(";")

    terms1 = {s1, p1}
    terms2 = {s2, p2}
    shared = terms1 & terms2
    if len(shared) != 1:
        raise ValueError(f"Task does not have a unique middle term: {task!r}")
    middle = next(iter(shared))

    other1 = p1 if s1 == middle else s1
    other2 = p2 if s2 == middle else s2
    pos1 = "S" if s1 == middle else "P"
    pos2 = "S" if s2 == middle else "P"

    figure = FIGURE_FROM_POSITIONS[pos1 + pos2]
    code = QUANTIFIER_LETTER[q1] + QUANTIFIER_LETTER[q2] + str(figure)
    return code, other1, other2


def encode_response(response: str, other1: str, other2: str) -> str:
    """Encode a Ragni response in the benchmark's compact notation."""
    response = response.strip()
    if response == "NVC":
        return "NVC"

    quantifier, subject, predicate = response.split(";")
    letter = QUANTIFIER_LETTER[quantifier]
    if subject == other1 and predicate == other2:
        return letter + "ac"
    if subject == other2 and predicate == other1:
        return letter + "ca"

    # Should not occur in the benchmark; keep a deterministic representation.
    return response


def compute_mfa_truths(ragni_path: Path) -> Tuple[Dict[str, str], List[str]]:
    """Compute the most frequent answer for every syllogism."""
    counts: Dict[str, Counter] = defaultdict(Counter)
    task_order: List[str] = []
    seen = set()

    with ragni_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            task = row.get("task", "")
            response = row.get("response", "")
            if not task or not response:
                continue
            code, other1, other2 = parse_task(task)
            if code not in seen:
                seen.add(code)
                task_order.append(code)
            encoded = encode_response(response, other1, other2)
            counts[code][encoded] += 1

    truths: Dict[str, str] = {}
    for code, counter in counts.items():
        if not counter:
            continue
        # Highest frequency; tie-break deterministically by encoded answer.
        truths[code] = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    return truths, task_order


def load_models(models_dir: Path) -> Tuple[List[str], Dict[str, Dict[str, str]]]:
    """Load model prediction files (Syllogism, Prediction)."""
    available = {path.stem: path for path in models_dir.glob("*.csv")}
    model_names = [name for name in MODEL_ORDER if name in available]
    # Include any additional model files not in the preferred order.
    model_names.extend(sorted(name for name in available if name not in model_names))

    models: Dict[str, Dict[str, str]] = {}
    for name in model_names:
        predictions: Dict[str, str] = {}
        with available[name].open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                syllogism = (row.get("Syllogism") or "").strip()
                prediction = (row.get("Prediction") or "").strip()
                if syllogism:
                    predictions[syllogism] = prediction
        models[name] = predictions
    return model_names, models


def decode_task_parts(task: str) -> Tuple[str, str, int]:
    return task[0], task[1], int(task[2])


def rule_fires(rule: str, task: str) -> bool:
    """Return whether an NVC rule predicts NVC for the given syllogism."""
    q1, q2, figure = decode_task_parts(task)
    is_negative = lambda q: q in ("E", "O")  # No / Some not
    is_particular = lambda q: q in ("I", "O")  # Some / Some not

    if rule == "EmptyStart":
        return (figure == 1 and q1 == "E") or (figure == 2 and q2 == "E")
    if rule == "FiguralRule":
        return figure in (3, 4)
    if rule == "NegativityRule":
        return is_negative(q1) and is_negative(q2)
    if rule == "PartNeg":
        return q1 != "A" and q2 != "A"
    if rule == "ParticularityRule":
        return is_particular(q1) and is_particular(q2)
    raise ValueError(f"Unknown NVC rule: {rule!r}")


def hit_score(prediction: str, truth: str) -> float:
    """Return 1/|prediction set| if it contains the truth, else 0."""
    if not prediction:
        return 0.0
    tokens = [token.strip() for token in prediction.split(";") if token.strip()]
    if truth in tokens:
        return 1.0 / len(tokens)
    return 0.0


def evaluate(
    truths: Dict[str, str],
    task_order: Iterable[str],
    model_names: List[str],
    models: Dict[str, Dict[str, str]],
) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    tasks = list(task_order)

    for model_name in model_names:
        model_predictions = models[model_name]
        for task in tasks:
            if task not in truths:
                continue
            plain_prediction = model_predictions.get(task, "")
            truth = truths[task]
            model_hit = hit_score(plain_prediction, truth)

            for rule in RULE_ORDER:
                final_prediction = "NVC" if rule_fires(rule, task) else plain_prediction
                nvc_hit = hit_score(final_prediction, truth)
                improvement = nvc_hit - model_hit
                rows.append(
                    {
                        "model": model_name,
                        "nvc": rule,
                        "task": task,
                        "prediction": final_prediction,
                        "plain_prediction": plain_prediction,
                        "truth": truth,
                        "improvement": improvement,
                        "hit_model": model_hit,
                        "hit_nvc": nvc_hit,
                    }
                )
    return rows


def main() -> None:
    dataset_dir = find_dataset_dir()
    ragni_path = dataset_dir / "Ragni2016.csv"
    models_dir = dataset_dir / "scripts" / "indiv_table" / "models"

    truths, task_order = compute_mfa_truths(ragni_path)
    model_names, models = load_models(models_dir)
    rows = evaluate(truths, task_order, model_names, models)

    output_dir = Path(__file__).resolve().parent / "pred_results"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "accuracies.csv"

    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} rows to {output_path}")


if __name__ == "__main__":
    main()
