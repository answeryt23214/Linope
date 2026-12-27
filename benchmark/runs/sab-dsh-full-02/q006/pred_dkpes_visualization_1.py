"""Visualize DKPES signal inhibition distribution and its relationship with
Tanimoto similarity scores.

Outputs:
    pred_results/dkpes_molecular_analysis_pred.png
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats


# ---------------------------------------------------------------------------
# Paths and data loading
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "dkpes"
TRAIN_PATH = DATA_DIR / "dkpes_train.csv"
TEST_PATH = DATA_DIR / "dkpes_test.csv"
OUT_PATH = ROOT / "pred_results" / "dkpes_molecular_analysis_pred.png"

OUT_PATH.parent.mkdir(parents=True, exist_ok=True)


def load_dkpes() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load train and test splits, coercing numeric columns."""
    train = pd.read_csv(TRAIN_PATH)
    test = pd.read_csv(TEST_PATH)
    for df in (train, test):
        for col in ("Signal-inhibition", "ShapeTanimoto", "ColorTanimoto", "TanimotoCombo"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
    return train, test


def valid_inhibition(df: pd.DataFrame) -> pd.DataFrame:
    """Return rows with a measured signal-inhibition value.

    The test split uses -999 as a missing-label sentinel, so those rows are
    excluded from the inhibition analyses.
    """
    mask = df["Signal-inhibition"].notna() & (df["Signal-inhibition"] >= 0)
    return df.loc[mask].copy()


def add_regression(ax, x: np.ndarray, y: np.ndarray, color: str) -> tuple[float, float]:
    """Plot a linear fit and return (Pearson r, two-sided p-value)."""
    if len(x) < 2 or np.nanstd(x) == 0 or np.nanstd(y) == 0:
        return np.nan, np.nan
    result = stats.linregress(x, y)
    x_line = np.linspace(np.min(x), np.max(x), 200)
    y_line = result.slope * x_line + result.intercept
    ax.plot(x_line, y_line, color=color, lw=2.0, alpha=0.95, label="Linear fit")
    r, p = stats.pearsonr(x, y)
    ax.text(
        0.03,
        0.97,
        f"r = {r:.3f}, p = {p:.3f}\nslope = {result.slope:.3f}",
        transform=ax.transAxes,
        va="top",
        ha="left",
        fontsize=10,
        bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="#cccccc", alpha=0.9),
    )
    return r, p


def main() -> None:
    train, test = load_dkpes()
    train_valid = valid_inhibition(train)
    test_valid = valid_inhibition(test)

    # Prefer the training split; if it ever lacks labels, fall back to any
    # split that contains valid inhibition measurements.
    data = train_valid if len(train_valid) else valid_inhibition(pd.concat([train, test], ignore_index=True))

    if data.empty:
        raise ValueError("No valid Signal-inhibition values found in the DKPES dataset.")

    signal = data["Signal-inhibition"].to_numpy(dtype=float)

    plt.rcParams.update(
        {
            "font.size": 11,
            "axes.titlesize": 13,
            "axes.titleweight": "bold",
            "axes.labelsize": 11,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
        }
    )

    fig, axes = plt.subplots(1, 3, figsize=(17, 5.2), constrained_layout=True)

    # ------------------------------------------------------------------
    # Panel 1: Distribution of signal inhibition
    # ------------------------------------------------------------------
    ax = axes[0]
    bins = np.linspace(0.0, max(1.0, signal.max() * 1.05), 14)
    ax.hist(
        signal,
        bins=bins,
        density=True,
        color="#5B8FF9",
        edgecolor="white",
        alpha=0.82,
        label="Histogram",
    )

    if len(signal) > 1 and np.std(signal) > 0:
        xs = np.linspace(signal.min(), signal.max(), 300)
        kde = stats.gaussian_kde(signal, bw_method="scott")
        ax.plot(xs, kde(xs), color="#1F4E9C", lw=2.4, label="KDE")
        ax.axvline(signal.mean(), color="#E8684A", ls="--", lw=1.8, label=f"Mean = {signal.mean():.3f}")
        ax.axvline(np.median(signal), color="#2E8B57", ls=":", lw=1.8, label=f"Median = {np.median(signal):.3f}")

    ax.set_xlabel("Signal inhibition")
    ax.set_ylabel("Density")
    ax.set_title("A. Signal Inhibition Distribution")
    ax.set_xlim(0.0, max(1.0, signal.max() * 1.05))
    ax.grid(axis="y", alpha=0.25, linestyle="--")
    ax.legend(frameon=False, fontsize=9, loc="upper right")

    # ------------------------------------------------------------------
    # Panels 2 and 3: Relationship with Tanimoto similarity scores
    # ------------------------------------------------------------------
    scatter_specs = [
        (
            axes[1],
            "ShapeTanimoto",
            "Shape Tanimoto similarity",
            "B. Signal Inhibition vs. Shape Tanimoto",
            "#5AD8A6",
        ),
        (
            axes[2],
            "TanimotoCombo",
            "TanimotoCombo similarity score",
            "C. Signal Inhibition vs. TanimotoCombo",
            "#F6BD16",
        ),
    ]

    for ax, col, xlabel, title, color in scatter_specs:
        if col not in data.columns:
            ax.text(0.5, 0.5, f"Column '{col}' not available", ha="center", va="center", transform=ax.transAxes)
            ax.set_axis_off()
            continue
        sub = data[[col, "Signal-inhibition"]].dropna()
        x = sub[col].to_numpy(dtype=float)
        y = sub["Signal-inhibition"].to_numpy(dtype=float)
        ax.scatter(
            x,
            y,
            s=46,
            color=color,
            edgecolor="#333333",
            linewidth=0.5,
            alpha=0.85,
            label="Molecules",
        )
        add_regression(ax, x, y, "#C0392B" if col == "ShapeTanimoto" else "#6C3483")
        ax.set_xlabel(xlabel)
        ax.set_ylabel("Signal inhibition")
        ax.set_title(title)
        ax.grid(alpha=0.25, linestyle="--")
        ax.legend(frameon=False, fontsize=9, loc="lower left")

    fig.suptitle(
        f"DKPES: Signal Inhibition and Molecular Similarity Analysis "
        f"(n = {len(signal)} measured compounds)",
        fontsize=15,
        fontweight="bold",
    )
    fig.text(
        0.5,
        -0.02,
        f"Valid measurements: train = {len(train_valid)}, test = {len(test_valid)} "
        "(test Signal-inhibition is -999 / unlabeled and excluded).",
        ha="center",
        fontsize=9,
        color="#555555",
    )

    fig.savefig(OUT_PATH, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # Console summary
    print(f"Saved figure to: {OUT_PATH}")
    print(f"Valid signal-inhibition values used: {len(signal)}")
    print(
        "Distribution summary: "
        f"mean={signal.mean():.4f}, median={np.median(signal):.4f}, "
        f"std={signal.std(ddof=0):.4f}, min={signal.min():.4f}, max={signal.max():.4f}"
    )
    for col in ("ShapeTanimoto", "TanimotoCombo"):
        if col in data.columns:
            pair = data[[col, "Signal-inhibition"]].dropna()
            if len(pair) > 1:
                r, p = stats.pearsonr(pair[col], pair["Signal-inhibition"])
                rho, _ = stats.spearmanr(pair[col], pair["Signal-inhibition"])
                print(f"{col}: Pearson r={r:.4f} (p={p:.4f}), Spearman rho={rho:.4f}")


if __name__ == "__main__":
    main()
