#!/usr/bin/env python3
"""Heatmap of NVC (No Valid Conclusion) predictions of cognitive models
and of the human Most Frequent Answer (MFA) across the 64 syllogisms.

Data (benchmark/datasets/nvc/):
  * scripts/indiv_table/models/*.csv  - prediction set of every model for the
                                        64 syllogisms (NVC is part of a
                                        prediction set if the model predicts it)
  * Ragni2016.csv                     - human data (139 participants x 64
                                        syllogistic items); used to derive the
                                        Most Frequent Answer (MFA) of every
                                        syllogism
  * accuracies_data_for_plot.csv      - reference table (model x NVC-rule),
                                        used to cross-validate the derived MFA
                                        (its `truth` column is the MFA)

Output: pred_results/nvc_heatmap.png
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import ListedColormap

# ---------------------------------------------------------------------------
# Syllogistic encoding (CCOBRA conventions)
# ---------------------------------------------------------------------------

QUANTIFIER_CODE = {"All": "A", "Some": "I", "Some not": "O", "No": "E"}

# Figure number of a syllogism, keyed by the position ("s"ubject / "p"redicate)
# of the middle term in premise 1 and premise 2.
MIDDLE_TERM_FIGURE = {
    ("p", "s"): 1,
    ("s", "p"): 2,
    ("p", "p"): 3,
    ("s", "s"): 4,
}

MODEL_ORDER = [
    "Atmosphere",
    "Conversion",
    "Matching",
    "MMT",
    "PHM",
    "PSYCOP",
    "VerbalModels",
]

MFA_LABEL = "MFA (humans)"


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def find_dataset_dir() -> Path:
    """Locate benchmark/datasets/nvc relative to the script / working dir."""
    roots = [Path(__file__).resolve().parent, Path.cwd(), *Path(__file__).resolve().parents]
    for root in roots:
        candidate = root / "benchmark" / "datasets" / "nvc"
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        "Could not locate 'benchmark/datasets/nvc' starting from "
        f"{Path(__file__).resolve().parent}"
    )


def output_dir() -> Path:
    """pred_results/ next to this script (falling back to the working dir)."""
    root = Path(__file__).resolve().parent
    if not (root / "pred_results").exists() and (Path.cwd() / "pred_results").exists():
        root = Path.cwd()
    out = root / "pred_results"
    out.mkdir(parents=True, exist_ok=True)
    return out


# ---------------------------------------------------------------------------
# Syllogism parsing / response encoding
# ---------------------------------------------------------------------------


def parse_syllogism(task: str):
    """Parse a task string 'Quant;subj;pred/Quant;subj;pred'.

    Returns (code, term_a, term_c) where

      * code      = e.g. 'AA1'  (premise-1 quantifier, premise-2 quantifier,
                                 figure)
      * term_a    = end term of premise 1 (the term that is not the middle
                    term), used as 'a' in encoded responses like 'Aac'
      * term_c    = end term of premise 2, used as 'c' in encoded responses
    """
    prem1, prem2 = task.split("/")
    q1, s1, p1 = prem1.split(";")
    q2, s2, p2 = prem2.split(";")

    shared = set([s1, p1]) & set([s2, p2])
    if len(shared) != 1:
        raise ValueError(f"Premises do not share exactly one term: {task!r}")
    middle = shared.pop()

    pos1 = "s" if s1 == middle else "p"
    pos2 = "s" if s2 == middle else "p"
    figure = MIDDLE_TERM_FIGURE[(pos1, pos2)]

    term_a = p1 if pos1 == "s" else s1  # end term of premise 1
    term_c = p2 if pos2 == "s" else s2  # end term of premise 2

    code = f"{QUANTIFIER_CODE[q1]}{QUANTIFIER_CODE[q2]}{figure}"
    return code, term_a, term_c


def encode_response(response: str, term_a: str, term_c: str) -> str:
    """Encode a human response of one item to a noun-free response code.

    NVC stays 'NVC'; conclusions become e.g. 'Aac' (All a are c) or 'Ica'
    (Some c are a).
    """
    if response == "NVC":
        return "NVC"
    quant, subj, pred = response.split(";")
    q = QUANTIFIER_CODE.get(quant, "?")
    if subj == term_a and pred == term_c:
        direction = "ac"
    elif subj == term_c and pred == term_a:
        direction = "ca"
    else:
        raise ValueError(f"Response {response!r} does not relate {term_a!r} and {term_c!r}")
    return f"{q}{direction}"


# ---------------------------------------------------------------------------
# Human data -> Most Frequent Answer (MFA) per syllogism
# ---------------------------------------------------------------------------


def compute_mfa(humans: pd.DataFrame) -> pd.DataFrame:
    """Most Frequent Answer (plurality mode) for each of the 64 syllogisms."""
    task_cache = {task: parse_syllogism(task) for task in humans["task"].unique()}

    codes = [task_cache[t][0] for t in humans["task"]]
    encoded = [
        encode_response(resp, task_cache[t][1], task_cache[t][2])
        for t, resp in zip(humans["task"], humans["response"])
    ]

    df = pd.DataFrame({"syllogism": codes, "answer": encoded, "is_nvc": np.array(encoded) == "NVC"})

    # plurality answer per syllogism (deterministic tie-break via sorting)
    counts = df.groupby(["syllogism", "answer"]).size().rename("n").reset_index()
    counts = counts.sort_values(["syllogism", "n", "answer"], ascending=[True, False, True])
    mfa = counts.drop_duplicates("syllogism").set_index("syllogism")["answer"]

    n_items = df.groupby("syllogism").size()
    n_nvc = df.groupby("syllogism")["is_nvc"].sum()
    mfa_count = counts.drop_duplicates("syllogism").set_index("syllogism")["n"]

    out = pd.DataFrame(
        {
            "mfa": mfa,
            "n_items": n_items,
            "n_nvc_responses": n_nvc,
            "nvc_rate": n_nvc / n_items,
            "mfa_share": mfa_count / n_items,
        }
    )
    out["mfa_is_nvc"] = out["mfa"] == "NVC"
    return out.sort_index()


# ---------------------------------------------------------------------------
# Model predictions
# ---------------------------------------------------------------------------


def load_model_predictions(dataset: Path, syllogisms) -> pd.DataFrame:
    """Matrix (models x syllogisms) with the prediction set as strings."""
    models_dir = dataset / "scripts" / "indiv_table" / "models"
    preds = {}

    if models_dir.is_dir():
        for csv_path in sorted(models_dir.glob("*.csv")):
            table = pd.read_csv(csv_path)
            series = table.set_index("Syllogism")["Prediction"].astype(str)
            missing = [s for s in syllogisms if s not in series.index]
            if missing:
                raise ValueError(f"{csv_path.name}: missing syllogisms {missing}")
            preds[csv_path.stem] = series.reindex(syllogisms)

    if not preds:  # fallback: use the prepared plotting table
        acc = pd.read_csv(dataset / "accuracies_data_for_plot.csv")
        plain = acc.groupby(["model", "task"])["plain_prediction"].first().unstack()
        for model in plain.index:
            preds[model] = plain.loc[model].reindex(syllogisms).astype(str)

    ordered = [m for m in MODEL_ORDER if m in preds] + [m for m in preds if m not in MODEL_ORDER]
    if not ordered:
        raise ValueError("No model predictions found")
    return pd.DataFrame({m: preds[m] for m in ordered})


# ---------------------------------------------------------------------------
# Plot
# ---------------------------------------------------------------------------


def draw_heatmap(matrix: pd.DataFrame, out_path: Path, n_models: int) -> None:
    values = matrix.to_numpy().astype(int)
    n_rows, n_cols = values.shape

    cmap = ListedColormap(["#f2f2f2", "#c0392b"])

    fig, ax = plt.subplots(figsize=(20.0, 5.6), dpi=200)
    im = ax.imshow(values, cmap=cmap, vmin=0, vmax=1, aspect="auto", interpolation="nearest")

    # cell grid (thin white) and syllogism-block grid (thicker white)
    ax.set_xticks(np.arange(-0.5, n_cols, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, n_rows, 1), minor=True)
    ax.grid(which="minor", color="white", linewidth=0.6)
    for x in np.arange(3.5, n_cols, 4):  # between quantifier pairs
        ax.axvline(x, color="white", linewidth=2.2)

    # separate the human MFA row from the model rows
    ax.axhline(n_models - 0.5, color="#2c3e50", linewidth=1.6)

    ax.set_xticks(np.arange(n_cols))
    ax.set_xticklabels(matrix.columns, rotation=90, fontsize=8)
    ax.set_yticks(np.arange(n_rows))
    ax.set_yticklabels(
        [f"{name}" for name in matrix.index],
        fontsize=10,
    )
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.tick_params(which="major", length=0, pad=2)
    ax.tick_params(which="minor", length=0)

    # quantifier-pair labels above the syllogism blocks
    for start in range(0, n_cols, 4):
        label = matrix.columns[start][:2]
        ax.text(
            start + 1.5,
            1.015,
            label,
            transform=ax.get_xaxis_transform(),
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
            color="#2c3e50",
        )

    # number of NVC predictions per row, right of the heatmap
    ax.text(
        n_cols - 0.25,
        -0.95,
        "NVC\ncount",
        ha="left",
        va="bottom",
        fontsize=8.5,
        color="#2c3e50",
    )
    for i, name in enumerate(matrix.index):
        ax.text(
            n_cols - 0.25,
            i,
            f"{int(matrix.iloc[i].sum()):2d}/64",
            ha="left",
            va="center",
            fontsize=9,
            color="#2c3e50",
        )

    ax.set_xlabel("Syllogism (premise quantifiers and figure)", fontsize=11, labelpad=8)
    ax.set_ylabel("Model / benchmark", fontsize=11, labelpad=6)
    ax.set_title(
        "NVC (No Valid Conclusion) predictions of cognitive models vs. the human "
        "Most Frequent Answer (MFA)\n"
        "1 (red) = NVC is part of the model's predicted conclusions / NVC is the most "
        "frequent human answer (Ragni 2016, 139 participants x 64 syllogisms)",
        fontsize=12,
        pad=46,
    )

    cbar = fig.colorbar(im, ax=ax, ticks=[0, 1], fraction=0.018, pad=0.045)
    cbar.ax.set_yticklabels(["0\nno NVC", "1\nNVC"], fontsize=9)
    cbar.outline.set_linewidth(0.6)

    fig.savefig(out_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    dataset = find_dataset_dir()
    print(f"Dataset directory : {dataset}")

    # ---- model predictions -------------------------------------------------
    models_csv = pd.read_csv(dataset / "scripts" / "indiv_table" / "models" / "PSYCOP.csv")
    syllogisms = sorted(models_csv["Syllogism"].astype(str).unique())
    predictions = load_model_predictions(dataset, syllogisms)
    print(f"Models            : {', '.join(predictions.columns)}")
    print(f"Syllogisms        : {len(syllogisms)}")

    # ---- MFA from the human data ------------------------------------------
    humans = pd.read_csv(dataset / "Ragni2016.csv")
    print(f"Human data        : {humans['id'].nunique()} participants, {len(humans)} responses")
    mfa = compute_mfa(humans)
    missing = [s for s in syllogisms if s not in mfa.index]
    if missing:
        raise ValueError(f"MFA undefined for syllogisms {missing}")
    mfa = mfa.reindex(syllogisms)

    # cross-validate the derived MFA against the prepared plotting table
    acc_path = dataset / "accuracies_data_for_plot.csv"
    if acc_path.is_file():
        acc = pd.read_csv(acc_path)
        truth = acc.groupby("task")["truth"].first().reindex(syllogisms)
        agree = float((truth == mfa["mfa"]).mean())
        print(f"MFA vs. 'truth' column of accuracies_data_for_plot.csv: {agree * 100:.1f} % agreement")
        if agree < 1.0:
            diff = truth[truth != mfa["mfa"]]
            print("  differing syllogisms:", ", ".join(f"{k} (truth={v})" for k, v in diff.items()))

    # ---- assemble the binary NVC matrix -----------------------------------
    model_has_nvc = predictions.apply(lambda col: col.str.contains("NVC", regex=False))
    matrix = model_has_nvc.copy()
    matrix.columns = [m for m in predictions.columns]
    matrix.index = syllogisms

    frames = [matrix.T.astype(int)]
    mfa_row = pd.DataFrame(
        mfa["mfa_is_nvc"].astype(int).to_numpy()[None, :],
        index=[MFA_LABEL],
        columns=syllogisms,
    )
    heat = pd.concat(frames + [mfa_row]).astype(int)[syllogisms]
    heat.index.name = None

    # ---- summary ----------------------------------------------------------
    print("\nNVC predictions per row:")
    for name in heat.index:
        n = int(heat.loc[name].sum())
        agreement = float((heat.loc[name] == heat.loc[MFA_LABEL]).mean())
        print(f"  {name:<20s} {n:2d}/64 syllogisms with NVC   agreement with MFA: {agreement * 100:5.1f} %")
    print(f"\nMFA is NVC for {int(mfa['mfa_is_nvc'].sum())} / {len(syllogisms)} syllogisms")
    print(
        "Mean human NVC response rate: "
        f"{mfa['nvc_rate'].mean() * 100:.1f} %  (range {mfa['nvc_rate'].min() * 100:.1f} % - "
        f"{mfa['nvc_rate'].max() * 100:.1f} %)"
    )

    # ---- figure -----------------------------------------------------------
    out_path = output_dir() / "nvc_heatmap.png"
    draw_heatmap(heat, out_path, n_models=len(predictions.columns))
    print(f"\nSaved heatmap to  : {out_path}")


if __name__ == "__main__":
    main()
