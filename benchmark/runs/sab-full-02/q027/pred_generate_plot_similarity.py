#!/usr/bin/env python3
"""Plot the distribution of 5-nearest-neighbor compound similarities for test
and train examples of the DILI visualization dataset.

For every train/test split given in ``mcnc_ttsplits_te.pkl``:
  * a test example's similarity is the average Tanimoto similarity to its 5
    nearest neighbours **within the corresponding training examples**;
  * a train example's similarity is the average Tanimoto similarity to its 5
    nearest neighbours within its own training set (the example itself is
    excluded, i.e. leave-one-out inside the training set).

The similarities of all test examples (pooled over the 10 splits) and of all
train examples (pooled over the 10 splits) are shown as overlaid distributions.
The figure is written to ``pred_results/similarity_plot.png``.
"""

from __future__ import annotations

import argparse
import pickle
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

K = 5  # number of nearest neighbours used for the average similarity


def resolve_dataset_dir(explicit: str | None = None) -> Path:
    """Locate the dili_visualization dataset directory."""
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"Dataset directory not found: {p}")
        return p

    here = Path(__file__).resolve().parent
    candidates = [
        here / "benchmark" / "datasets" / "dili_visualization",
        here / "dili_visualization",
        here / "benchmark" / "datasets" / "dili_visualization" / "dili_visualization",
        Path.cwd() / "benchmark" / "datasets" / "dili_visualization",
        Path.cwd() / "dili_visualization",
    ]
    for c in candidates:
        if c.is_dir() and (c / "tanimoto_similarities.txt").is_file():
            return c
    raise FileNotFoundError(
        "Could not find the dili_visualization dataset directory; "
        "pass it explicitly with --dataset-dir."
    )


def load_similarity_matrix(path: Path) -> np.ndarray:
    """Load the compound pairwise Tanimoto similarities as a dense matrix.

    The file contains ``i,j,value`` triplets with 1-based compound ids.
    """
    ids = set()
    pairs = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            a, b, v = line.split(",")
            i, j = int(a), int(b)
            ids.update((i, j))
            pairs.append((i, j, float(v)))

    n = max(ids)
    if len(ids) != n or min(ids) != 1:
        # fall back to a compact remapping if ids are not 1..n
        mapping = {cid: k for k, cid in enumerate(sorted(ids))}
        n = len(ids)
    else:
        mapping = None

    sim = np.zeros((n, n), dtype=np.float64)
    if mapping is None:
        for i, j, v in pairs:
            sim[i - 1, j - 1] = v
    else:
        for i, j, v in pairs:
            sim[mapping[i], mapping[j]] = v

    # make sure the matrix is symmetric and has unit diagonal
    sim = np.maximum(sim, sim.T)
    np.fill_diagonal(sim, 1.0)
    return sim


def analysis_compound_indices(
    dataset_dir: Path, matrix_size: int
) -> np.ndarray:
    """Return the 0-based matrix indices of the 401 analysed compounds.

    Only compounds labelled ``vMost-DILI-Concern`` or ``vNo-DILI-Concern`` are
    part of the binary analysis; the rows of the compounds table are aligned
    with the rows/columns of the similarity matrix.
    """
    csv_path = dataset_dir / "standardized_compounds_excl_ambiguous.csv"
    if csv_path.is_file():
        df = pd.read_csv(csv_path)
        labels = df["vDILIConcern"].astype(str).str.strip().values
        mask = np.isin(labels, ["vMost-DILI-Concern", "vNo-DILI-Concern"])
        rows = np.flatnonzero(mask)
        if rows.size:
            if rows.max() >= matrix_size:
                raise ValueError(
                    "Compound table has more rows than the similarity matrix."
                )
            return rows
    # fallback: the evaluation covers the first 401 compounds
    return np.arange(min(401, matrix_size))


def load_test_splits(path: Path) -> list[np.ndarray]:
    """Load the per-split test indices (0-based positions in the 401 subset)."""
    with path.open("rb") as fh:
        obj = pickle.load(fh)

    if isinstance(obj, dict):
        # keep deterministic ordering if stored as a mapping
        keys = sorted(obj.keys(), key=lambda k: (str(type(k)), k))
        splits = [np.asarray(obj[k]).ravel().astype(int) for k in keys]
    elif isinstance(obj, (list, tuple)):
        splits = [np.asarray(s).ravel().astype(int) for s in obj]
    else:
        arr = np.asarray(obj)
        splits = [arr.ravel().astype(int)]
    return [s for s in splits if s.size > 0]


def mean_topk_similarity(
    sub_sim: np.ndarray, query_pos: int, candidate_pos: np.ndarray, k: int
) -> float:
    """Average similarity of ``query_pos`` to its k nearest candidates."""
    cand = candidate_pos[candidate_pos != query_pos]
    if cand.size == 0:
        return np.nan
    sims = sub_sim[query_pos, cand]
    k_eff = min(k, cand.size)
    top = np.partition(sims, -k_eff)[-k_eff:]
    return float(np.mean(top))


def compute_similarities(
    sim_sub: np.ndarray, splits: list[np.ndarray], k: int = K
) -> tuple[np.ndarray, np.ndarray, list[tuple[np.ndarray, np.ndarray]]]:
    """Compute test and train 5-NN similarities for every split."""
    n = sim_sub.shape[0]
    all_test, all_train, per_split = [], [], []

    for test_idx in splits:
        test_pos = np.unique(test_idx[(test_idx >= 0) & (test_idx < n)])
        if test_pos.size == 0:
            continue
        train_pos = np.setdiff1d(np.arange(n), test_pos, assume_unique=True)

        test_sims = np.array(
            [mean_topk_similarity(sim_sub, t, train_pos, k) for t in test_pos]
        )
        train_sims = np.array(
            [mean_topk_similarity(sim_sub, t, train_pos, k) for t in train_pos]
        )

        all_test.append(test_sims)
        all_train.append(train_sims)
        per_split.append((test_sims, train_sims))

    return np.concatenate(all_test), np.concatenate(all_train), per_split


def make_plot(
    test_sims: np.ndarray,
    train_sims: np.ndarray,
    out_path: Path,
    k: int = K,
    bins: int = 20,
) -> None:
    """Plot the overlaid test/train similarity distributions."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    lo = np.nanmin([np.nanmin(test_sims), np.nanmin(train_sims)])
    hi = np.nanmax([np.nanmax(test_sims), np.nanmax(train_sims)])
    span = max(hi - lo, 1e-6)
    edges = np.linspace(lo - 0.01 * span, hi + 0.01 * span, bins + 1)

    fig, ax = plt.subplots(figsize=(8.0, 5.0), dpi=150)

    ax.hist(
        train_sims,
        bins=edges,
        density=True,
        color="#4C72B0",
        alpha=0.45,
        edgecolor="#2F4B7C",
        linewidth=0.8,
        label=f"Train examples (n={train_sims.size}, mean={np.nanmean(train_sims):.3f})",
    )
    ax.hist(
        test_sims,
        bins=edges,
        density=True,
        color="#DD8452",
        alpha=0.55,
        edgecolor="#A85F2E",
        linewidth=0.8,
        label=f"Test examples (n={test_sims.size}, mean={np.nanmean(test_sims):.3f})",
    )

    ax.axvline(
        np.nanmean(train_sims), color="#2F4B7C", linestyle="--", linewidth=1.2
    )
    ax.axvline(
        np.nanmean(test_sims), color="#A85F2E", linestyle="--", linewidth=1.2
    )

    ax.set_xlabel(f"Average Tanimoto similarity to {k} nearest training neighbours")
    ax.set_ylabel("Density")
    ax.set_title(
        f"Distribution of {k}-nearest-neighbour compound similarities\n"
        "(DILI visualization dataset, 10 train/test splits pooled)"
    )
    ax.grid(alpha=0.25, linestyle=":")
    ax.legend(loc="upper right", frameon=False)
    ax.set_xlim(edges[0], edges[-1])

    fig.tight_layout()
    fig.savefig(out_path, dpi=300, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset-dir",
        default=None,
        help="Path to the dili_visualization dataset directory.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output image path (default: pred_results/similarity_plot.png).",
    )
    parser.add_argument(
        "--k",
        type=int,
        default=K,
        help="Number of nearest neighbours (default: 5).",
    )
    parser.add_argument(
        "--bins",
        type=int,
        default=20,
        help="Number of histogram bins (default: 20).",
    )
    args = parser.parse_args()

    dataset_dir = resolve_dataset_dir(args.dataset_dir)
    root = Path(__file__).resolve().parent
    out_path = (
        Path(args.output).expanduser()
        if args.output
        else root / "pred_results" / "similarity_plot.png"
    )

    sim = load_similarity_matrix(dataset_dir / "tanimoto_similarities.txt")
    subset_idx = analysis_compound_indices(dataset_dir, sim.shape[0])
    sim_sub = sim[np.ix_(subset_idx, subset_idx)]

    splits = load_test_splits(dataset_dir / "mcnc_ttsplits_te.pkl")

    test_sims, train_sims, _ = compute_similarities(sim_sub, splits, k=args.k)

    make_plot(test_sims, train_sims, out_path, k=args.k, bins=args.bins)

    print(f"Compounds analysed : {subset_idx.size}")
    print(f"Splits             : {len(splits)}")
    print(
        f"Test  n={test_sims.size:4d}  mean={np.nanmean(test_sims):.4f} "
        f"std={np.nanstd(test_sims):.4f} "
        f"median={np.nanmedian(test_sims):.4f}"
    )
    print(
        f"Train n={train_sims.size:4d}  mean={np.nanmean(train_sims):.4f} "
        f"std={np.nanstd(train_sims):.4f} "
        f"median={np.nanmedian(train_sims):.4f}"
    )
    print(f"Saved plot         : {out_path}")


if __name__ == "__main__":
    main()
