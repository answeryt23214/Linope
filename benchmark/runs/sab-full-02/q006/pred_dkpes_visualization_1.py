#!/usr/bin/env python3
"""
DKPES: distribution of signal inhibition values and their relationship with
the Tanimoto similarity score.

Input
-----
benchmark/datasets/dkpes/dkpes_train.csv
benchmark/datasets/dkpes/dkpes_test.csv

Output
------
pred_results/dkpes_molecular_analysis_pred.png

Modelling notes
---------------
* ``Signal-inhibition`` is the bioactivity label of the DKPES (deoxyketo
  plastid enzyme / steroid-like) benchmark and lives on a [0, 1] scale.
* The files use ``-999`` as a *missing value* placeholder.  Every row of
  ``dkpes_test.csv`` carries -999, i.e. the test labels are not available, so
  those rows are counted and reported but never drawn as real inhibition
  values (plotting them would fabricate a huge artificial spike at -999).
* "Tanimoto similarity score" is the combined shape + colour Tanimoto score
  ``TanimotoCombo``; its two components ``ShapeTanimoto`` and ``ColorTanimoto``
  are analysed as well, so the relationship is shown for the composite score
  and for each of its parts.

The program is fully standalone: `python pred_dkpes_visualization_1.py`.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy import stats  # noqa: E402

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = SCRIPT_DIR / "benchmark" / "datasets" / "dkpes"
DEFAULT_OUT = SCRIPT_DIR / "pred_results" / "dkpes_molecular_analysis_pred.png"

TARGET_COL = "Signal-inhibition"
MISSING_THRESHOLD = -900.0  # -999 is the missing-value sentinel in DKPES

# The Tanimoto similarity scores shipped with the dataset.
TANIMOTO_COLS = ["TanimotoCombo", "ShapeTanimoto", "ColorTanimoto"]
TANIMOTO_LABELS = {
    "TanimotoCombo": "TanimotoCombo\n(combined shape + colour)",
    "ShapeTanimoto": "ShapeTanimoto",
    "ColorTanimoto": "ColorTanimoto",
}


# --------------------------------------------------------------------------- #
# Data loading
# --------------------------------------------------------------------------- #
def load_dkpes(data_dir: Path) -> pd.DataFrame:
    """Load the DKPES splits, tag them, and flag the missing labels."""
    frames = []
    for split, fname in (("train", "dkpes_train.csv"), ("test", "dkpes_test.csv")):
        path = data_dir / fname
        if not path.exists():
            raise FileNotFoundError(
                f"Missing DKPES split '{path}'. Expected the dataset under "
                f"'{data_dir}'."
            )
        df = pd.read_csv(path)
        df["split"] = split
        frames.append(df)

    data = pd.concat(frames, ignore_index=True)

    for col in [TARGET_COL, *TANIMOTO_COLS]:
        if col not in data.columns:
            raise KeyError(
                f"Column '{col}' not found in the DKPES CSVs. "
                f"Available columns: {list(data.columns)}"
            )
        data[col] = pd.to_numeric(data[col], errors="coerce")

    # -999 (and any other non-physical negative) marks an unavailable label.
    data["label_missing"] = (
        data[TARGET_COL].isna() | (data[TARGET_COL] <= MISSING_THRESHOLD)
    )
    data.loc[data["label_missing"], TARGET_COL] = np.nan
    return data


def summarise(data: pd.DataFrame) -> None:
    """Print a compact console summary of what is being plotted."""
    labelled = data.loc[~data["label_missing"]]
    missing = data.loc[data["label_missing"]]

    print("=" * 74)
    print("DKPES dataset overview")
    print("=" * 74)
    print(f"rows total            : {len(data)}")
    for split in ("train", "test"):
        sub = data[data["split"] == split]
        print(
            f"  {split:<5} rows          : {len(sub)} "
            f"({int((~sub['label_missing']).sum())} with a valid label)"
        )
    print(f"valid signal inhibition: {len(labelled)}")
    print(f"missing labels (-999)   : {len(missing)}")
    print()
    if labelled.empty:
        raise ValueError("No valid Signal-inhibition values to visualise.")

    s = labelled[TARGET_COL]
    print("Signal-inhibition distribution (valid labels only)")
    print(f"  mean   = {s.mean():.4f}   std = {s.std(ddof=1):.4f}")
    print(f"  median = {s.median():.4f}   IQR = {s.quantile(0.75) - s.quantile(0.25):.4f}")
    print(f"  min    = {s.min():.4f}   max = {s.max():.4f}")
    print()
    print("Relationship with the Tanimoto similarity scores")
    for col in TANIMOTO_COLS:
        pair = labelled[[TARGET_COL, col]].dropna()
        pear = stats.pearsonr(pair[TARGET_COL], pair[col])
        spear = stats.spearmanr(pair[TARGET_COL], pair[col])
        print(
            f"  {col:<15} n={len(pair):<3} Pearson r={pear.statistic:+.3f} "
            f"(p={pear.pvalue:.3g})  Spearman rho={spear.statistic:+.3f}"
        )
    print("=" * 74)


# --------------------------------------------------------------------------- #
# Plotting helpers
# --------------------------------------------------------------------------- #
def _kde_curve(values: np.ndarray, grid: np.ndarray) -> np.ndarray | None:
    """Gaussian KDE curve, or None when it cannot be estimated."""
    if values.size < 3 or not np.ptp(values) > 0:
        return None
    try:
        return stats.gaussian_kde(values)(grid)
    except np.linalg.LinAlgError:
        return None


def plot_inhibition_distribution(ax, values: pd.Series) -> None:
    """Histogram + KDE of the signal inhibition values."""
    v = values.to_numpy(dtype=float)
    lo, hi = v.min(), v.max()
    span = max(hi - lo, 1e-6)
    edges = np.histogram_bin_edges(v, bins="auto")
    if len(edges) - 1 < 10:
        edges = np.histogram_bin_edges(v, bins=10)
    elif len(edges) - 1 > 30:
        edges = np.histogram_bin_edges(v, bins=30)

    ax.hist(
        v,
        bins=edges,
        color="#4C72B0",
        alpha=0.78,
        edgecolor="white",
        linewidth=1.1,
        label=f"signal inhibition (n={v.size})",
    )

    # Signal inhibition is a [0, 1] response: keep the KDE inside the data domain.
    g_lo = lo - 0.08 * span if lo < 0 else max(0.0, lo - 0.08 * span)
    g_hi = hi + 0.08 * span if hi > 1 else min(1.0, hi + 0.08 * span)
    grid = np.linspace(g_lo, g_hi, 400)
    dens = _kde_curve(v, grid)
    if dens is not None:
        bin_width = edges[1] - edges[0]
        ax.plot(
            grid,
            dens * v.size * bin_width,
            color="#1B2A49",
            linewidth=2.2,
            label="Gaussian KDE",
        )

    mean, median = float(np.mean(v)), float(np.median(v))
    ax.axvline(mean, color="#C44E52", linestyle="--", linewidth=1.8,
               label=f"mean = {mean:.3f}")
    ax.axvline(median, color="#DD8452", linestyle="-.", linewidth=1.8,
               label=f"median = {median:.3f}")

    ax.set_xlabel("Signal inhibition", fontsize=11)
    ax.set_ylabel("Number of molecules", fontsize=11)
    ax.set_title("(a) Distribution of signal inhibition values", fontsize=12.5,
                 fontweight="bold", loc="left")
    ax.grid(axis="y", alpha=0.28, linestyle=":")
    ax.set_axisbelow(True)
    ax.legend(frameon=True, fontsize=8.5, loc="upper right")
    ax.text(
        0.015,
        0.965,
        f"mean = {mean:.3f}\nstd = {v.std(ddof=1):.3f}\n"
        f"median = {median:.3f}\nIQR = {np.percentile(v, 75) - np.percentile(v, 25):.3f}",
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=8.5,
        family="monospace",
        bbox=dict(boxstyle="round,pad=0.38", facecolor="#F5F5F5",
                  edgecolor="#BBBBBB", alpha=0.92),
    )


def plot_inhibition_vs_tanimoto(ax, labelled: pd.DataFrame, col: str, tag: str,
                                color: str) -> None:
    """Scatter of signal inhibition against one Tanimoto score, with a fit."""
    pair = labelled[[TARGET_COL, col]].dropna()
    x = pair[col].to_numpy(dtype=float)   # Tanimoto score
    y = pair[TARGET_COL].to_numpy(dtype=float)  # signal inhibition

    ax.scatter(x, y, s=52, color=color, alpha=0.8, edgecolor="white",
               linewidth=0.8, zorder=3, label="labelled molecules")

    pear = stats.pearsonr(x, y)
    spear = stats.spearmanr(x, y)

    if x.size >= 2 and np.ptp(x) > 0:
        slope, intercept = np.polyfit(x, y, 1)
        xs = np.linspace(x.min(), x.max(), 200)
        yhat = slope * xs + intercept
        ax.plot(xs, yhat, color="#1B2A49", linewidth=2.2, zorder=4,
                label="least-squares fit")
        resid = y - (slope * x + intercept)
        dof = max(x.size - 2, 1)
        s_err = float(np.sqrt(np.sum(resid ** 2) / dof))
        sxx = float(np.sum((x - x.mean()) ** 2))
        tcrit = stats.t.ppf(0.975, dof)
        band = tcrit * s_err * np.sqrt(1.0 / x.size + (xs - x.mean()) ** 2 / sxx)
        ax.fill_between(xs, yhat - band, yhat + band, color="#1B2A49", alpha=0.13,
                        zorder=2, label="95% CI of the fit")
        fit_txt = f"y = {slope:+.3f}x {intercept:+.3f}"
    else:
        fit_txt = "fit unavailable"

    ax.text(
        0.02,
        0.97,
        f"n = {x.size}\n"
        f"Pearson r = {pear.statistic:+.3f}  (p = {pear.pvalue:.3g})\n"
        f"Spearman rho = {spear.statistic:+.3f}\n"
        f"{fit_txt}",
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=8.5,
        family="monospace",
        bbox=dict(boxstyle="round,pad=0.38", facecolor="#F5F5F5",
                  edgecolor="#BBBBBB", alpha=0.92),
    )

    ax.set_xlabel(TANIMOTO_LABELS.get(col, col), fontsize=11)
    ax.set_ylabel("Signal inhibition", fontsize=11)
    ax.set_title(f"({tag}) Signal inhibition vs {TANIMOTO_LABELS.get(col, col).splitlines()[0]}",
                 fontsize=12.5, fontweight="bold", loc="left")
    ax.grid(alpha=0.28, linestyle=":")
    ax.set_axisbelow(True)
    ax.legend(frameon=True, fontsize=8.5, loc="lower right")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def build_figure(data: pd.DataFrame, out_path: Path) -> Path:
    labelled = data.loc[~data["label_missing"]].copy()
    n_missing = int(data["label_missing"].sum())

    fig, axes = plt.subplots(2, 2, figsize=(14.5, 10.5))
    fig.patch.set_facecolor("white")

    plot_inhibition_distribution(axes[0, 0], labelled[TARGET_COL])

    colors = {"TanimotoCombo": "#4C72B0",
              "ShapeTanimoto": "#55A868",
              "ColorTanimoto": "#C44E52"}
    for ax, tag, col in zip(
        (axes[0, 1], axes[1, 0], axes[1, 1]),
        ("b", "c", "d"),
        TANIMOTO_COLS,
    ):
        plot_inhibition_vs_tanimoto(ax, labelled, col, tag, colors[col])

    fig.suptitle(
        "DKPES molecular analysis: signal inhibition distribution and its "
        "relationship with Tanimoto similarity",
        fontsize=15.5,
        fontweight="bold",
        y=0.985,
    )
    fig.text(
        0.5,
        0.005,
        f"DKPES benchmark (dkpes_train.csv + dkpes_test.csv): {len(data)} molecules, "
        f"{len(labelled)} with a valid signal-inhibition label; "
        f"{n_missing} rows carry the -999 missing-label sentinel "
        "(all of dkpes_test.csv) and are excluded from the plots.",
        ha="center",
        va="bottom",
        fontsize=9,
        color="#444444",
    )
    fig.tight_layout(rect=(0.0, 0.028, 1.0, 0.955))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Visualise DKPES signal inhibition and its relation to "
                    "Tanimoto similarity scores."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR,
                        help="Directory holding dkpes_train.csv and dkpes_test.csv")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="Path of the output PNG figure")
    args = parser.parse_args()

    data = load_dkpes(args.data_dir)
    summarise(data)
    out = build_figure(data, args.out)
    print(f"Saved figure -> {out}")


if __name__ == "__main__":
    main()
