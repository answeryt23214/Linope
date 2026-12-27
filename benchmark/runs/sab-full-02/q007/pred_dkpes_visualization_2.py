#!/usr/bin/env python3
"""
Visualize the distribution of functional groups for the 10 most and 10 least
active molecules in the DKPES dataset.

Outputs
-------
pred_results/dkpes_molecular_activity_analysis_pred.png

Notes
-----
* The activity label is ``Signal-inhibition``.  Rows labelled ``-999`` are
  unlabelled (the whole dkpes_test.csv split carries the -999 sentinel), so only
  rows with a genuine measurement are used to rank molecules by activity.
* Functional groups are the 10 binary indicator columns.  ``Sulfate-Oxygens`` is
  a small integer count rather than a presence/absence flag, so it is reported
  separately in the lower-right panel.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch
from scipy.stats import fisher_exact

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

LABEL_COL = "Signal-inhibition"
ID_COL = "index"
SENTINEL = -999.0
TOP_N = 10
BOTTOM_N = 10

# Presence/absence functional-group descriptors
FUNCTIONAL_GROUPS = [
    "3-Keto",
    "3-Hydroxy",
    "12-Keto",
    "12-Hydroxy",
    "19-Methyl",
    "18-Methyl",
    "Sulfate-Ester",
    "C4-C5-DB",
    "C6-C7-DB",
    "Sulfur",
]
# Count-valued descriptor handled separately
COUNT_GROUP = "Sulfate-Oxygens"

COLOR_MOST = "#c0392b"
COLOR_LEAST = "#2874a6"
COLOR_NEUTRAL = "#b0bec5"
COLOR_ABSENT = (0.937, 0.945, 0.953)
COLOR_TEXT = "#37474f"
COLOR_MUTED = "#607d8b"

OUTPUT_RELPATH = Path("pred_results") / "dkpes_molecular_activity_analysis_pred.png"


# --------------------------------------------------------------------------- #
# Data loading
# --------------------------------------------------------------------------- #


def resolve_dataset(root: Path) -> tuple[Path, Path]:
    """Locate dkpes_train.csv / dkpes_test.csv below *root*."""
    search_roots = [root, Path.cwd()]
    candidates: list[Path] = []
    for base in search_roots:
        candidates.extend(
            [
                base / "benchmark" / "datasets" / "dkpes" / "dkpes",
                base / "benchmark" / "datasets" / "dkpes",
                base / "datasets" / "dkpes" / "dkpes",
                base / "datasets" / "dkpes",
                base / "dkpes" / "dkpes",
                base / "dkpes",
                base,
            ]
        )
    for d in candidates:
        train = d / "dkpes_train.csv"
        test = d / "dkpes_test.csv"
        if train.is_file() and test.is_file():
            return train, test

    # Last resort: recursive search below the workspace root.
    for train in sorted(root.rglob("dkpes_train.csv")):
        test = train.with_name("dkpes_test.csv")
        if test.is_file():
            return train, test

    raise FileNotFoundError(
        "Could not find dkpes_train.csv / dkpes_test.csv below "
        f"{root} (searched common dataset directories and recursively)."
    )


def load_activity_table(train_path: Path, test_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (all_rows, labeled_rows) with the sentinel activity values dropped."""
    frames = []
    for split, path in (("train", train_path), ("test", test_path)):
        df = pd.read_csv(path)
        df["__split__"] = split
        frames.append(df)
    all_rows = pd.concat(frames, ignore_index=True)

    activity = pd.to_numeric(all_rows[LABEL_COL], errors="coerce")
    valid = activity.notna() & ~np.isclose(activity, SENTINEL) & (activity >= 0)
    labeled = all_rows.loc[valid].copy()
    labeled[LABEL_COL] = activity[valid].astype(float)
    return all_rows, labeled


# --------------------------------------------------------------------------- #
# Statistics helpers
# --------------------------------------------------------------------------- #


def presence_rates(most: pd.DataFrame, least: pd.DataFrame) -> pd.DataFrame:
    """Frequency of each functional group in the two activity extremes + Fisher test."""
    rows = []
    for group in FUNCTIONAL_GROUPS:
        a = int((most[group] > 0).sum())
        b = int((least[group] > 0).sum())
        n_a, n_b = len(most), len(least)
        odds, pval = fisher_exact([[a, n_a - a], [b, n_b - b]], alternative="two-sided")
        rows.append(
            {
                "group": group,
                "most_count": a,
                "most_pct": 100.0 * a / n_a,
                "least_count": b,
                "least_pct": 100.0 * b / n_b,
                "delta_pct": 100.0 * (a / n_a - b / n_b),
                "odds_ratio": float(odds),
                "p_value": float(pval),
            }
        )
    return pd.DataFrame(rows)


def significance_stars(p: float) -> str:
    if p < 0.001:
        return "***"
    if p < 0.01:
        return "**"
    if p < 0.05:
        return "*"
    return "ns"


# --------------------------------------------------------------------------- #
# Plotting
# --------------------------------------------------------------------------- #


def plot_presence_rates(ax, stats: pd.DataFrame) -> None:
    """Panel A: functional-group frequency in the two activity extremes."""
    order = stats.sort_values("delta_pct")["group"].tolist()
    s = stats.set_index("group").loc[order]

    y = np.arange(len(order))
    h = 0.38

    ax.barh(
        y + h / 2,
        s["most_pct"].to_numpy(),
        height=h,
        color=COLOR_MOST,
        label=f"{TOP_N} most active",
        zorder=3,
    )
    ax.barh(
        y - h / 2,
        s["least_pct"].to_numpy(),
        height=h,
        color=COLOR_LEAST,
        label=f"{BOTTOM_N} least active",
        zorder=3,
    )

    # Value labels
    for yi, (mp, lp) in enumerate(zip(s["most_pct"], s["least_pct"])):
        ax.text(mp + 1.4, yi + h / 2, f"{mp:.0f}%", va="center", ha="left",
                fontsize=7.5, color=COLOR_MOST)
        ax.text(lp + 1.4, yi - h / 2, f"{lp:.0f}%", va="center", ha="left",
                fontsize=7.5, color=COLOR_LEAST)

    # Difference + Fisher exact annotation column (right margin)
    ann_x = 110.0
    for yi, (_, row) in enumerate(s.iterrows()):
        stars = significance_stars(row["p_value"])
        ax.text(
            ann_x,
            yi,
            f"Δ{row['delta_pct']:+4.0f} pp   p={row['p_value']:.3f} {stars:<3}",
            va="center",
            ha="left",
            fontsize=7.3,
            family="monospace",
            color=COLOR_TEXT,
            zorder=6,
        )
    ax.text(
        ann_x,
        len(order) - 0.30,
        "Δ (most−least), Fisher p",
        va="bottom",
        ha="left",
        fontsize=7.6,
        fontweight="bold",
        color=COLOR_MUTED,
        clip_on=False,
    )

    ax.axvline(100, color="#b71c1c", lw=0.8, ls=":", zorder=2)
    ax.set_yticks(y)
    ax.set_yticklabels(order, fontsize=9)
    ax.set_ylim(-0.6, len(order) - 0.2)
    ax.set_xlim(0, 148)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.set_xlabel(
        "Molecules carrying the functional group (%)\n"
        "Fisher exact test (two-sided), 10 vs. 10 molecules",
        fontsize=8.6,
        linespacing=1.5,
    )
    ax.set_title(
        "A. Functional-group frequency: most vs. least active molecules",
        fontsize=11.5,
        fontweight="bold",
        loc="left",
        pad=14,
    )
    ax.grid(axis="x", color="#e3e8ec", lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    # Legend sits in the empty middle band where bars are short.
    ax.legend(
        loc="center",
        bbox_to_anchor=(0.30, 0.56),
        fontsize=8.2,
        frameon=True,
        framealpha=0.96,
        edgecolor="#cfd8dc",
    )


def plot_composition_matrix(ax, most: pd.DataFrame, least: pd.DataFrame) -> None:
    """Panel B: per-molecule functional-group presence matrix."""
    block = pd.concat([most, least], ignore_index=True)
    mat = (block[FUNCTIONAL_GROUPS].to_numpy() > 0).astype(float)

    n_rows = mat.shape[0]
    img = np.empty((n_rows, mat.shape[1], 3), dtype=float)
    img[:, :, :] = np.asarray(COLOR_ABSENT)

    most_rgb = np.asarray(matplotlib.colors.to_rgb(COLOR_MOST))
    least_rgb = np.asarray(matplotlib.colors.to_rgb(COLOR_LEAST))
    for i in range(n_rows):
        rgb = most_rgb if i < len(most) else least_rgb
        img[i, mat[i] > 0] = rgb

    ax.imshow(img, aspect="auto", interpolation="nearest")

    n_cols = mat.shape[1]
    ax.set_xticks(np.arange(n_cols))
    ax.set_xticklabels(FUNCTIONAL_GROUPS, rotation=45, ha="right", fontsize=8.5)
    ax.set_yticks(np.arange(n_rows))
    ax.set_yticklabels(
        [
            f"{i + 1:>2}. {str(idx)[:18]:<18} {act:.3f}"
            for i, (idx, act) in enumerate(zip(block[ID_COL], block[LABEL_COL]))
        ],
        fontsize=7.4,
        family="monospace",
    )

    # Cell grid
    ax.set_xticks(np.arange(-0.5, n_cols, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, n_rows, 1), minor=True)
    ax.grid(which="minor", color="white", lw=1.6)
    ax.tick_params(which="minor", length=0)

    # Split between the two activity blocks
    ax.axhline(len(most) - 0.5, color="#263238", lw=2.2)
    # Colour brackets just outside the right edge of the matrix
    ax.plot(
        [n_cols - 0.35, n_cols - 0.35],
        [-0.45, len(most) - 0.6],
        color=COLOR_MOST,
        lw=3.0,
        solid_capstyle="butt",
        clip_on=False,
    )
    ax.plot(
        [n_cols - 0.35, n_cols - 0.35],
        [len(most) - 0.4, n_rows - 0.55],
        color=COLOR_LEAST,
        lw=3.0,
        solid_capstyle="butt",
        clip_on=False,
    )

    ax.set_title(
        "B. Functional-group composition of each selected molecule",
        fontsize=11.5,
        fontweight="bold",
        loc="left",
        pad=14,
    )
    ax.set_xlabel(
        "Functional group (filled cell = group present; grey = absent)\n"
        "Rows 1–10 = 10 most active (red), rows 11–20 = 10 least active (blue); "
        "label = rank. molecule ID  activity",
        fontsize=8.3,
        linespacing=1.5,
    )


def plot_activity_context(ax, labeled: pd.DataFrame, most: pd.DataFrame, least: pd.DataFrame) -> None:
    """Panel C: where the two extremes sit in the labelled activity distribution."""
    act_all = labeled[LABEL_COL].to_numpy()
    top_cut = most[LABEL_COL].min()
    bot_cut = least[LABEL_COL].max()

    ax.hist(
        act_all,
        bins=18,
        color=COLOR_NEUTRAL,
        edgecolor="white",
        zorder=2,
        label=f"all labelled molecules (n={len(act_all)})",
    )

    y_lim = 7.8
    ax.set_ylim(0, y_lim)
    ax.axvspan(act_all.min() - 0.02, bot_cut, color=COLOR_LEAST, alpha=0.13, zorder=1)
    ax.axvspan(top_cut, act_all.max() + 0.02, color=COLOR_MOST, alpha=0.13, zorder=1)
    ax.axvline(bot_cut, color=COLOR_LEAST, ls="--", lw=1.2, zorder=4)
    ax.axvline(top_cut, color=COLOR_MOST, ls="--", lw=1.2, zorder=4)

    # Rug marks along the top
    ax.plot(least[LABEL_COL], np.full(len(least), y_lim * 0.90), "|",
            color=COLOR_LEAST, ms=13, mew=2.0, zorder=5)
    ax.plot(most[LABEL_COL], np.full(len(most), y_lim * 0.90), "|",
            color=COLOR_MOST, ms=13, mew=2.0, zorder=5)

    ax.annotate(
        f"{BOTTOM_N} least active\n≤ {bot_cut:.3f}",
        xy=(bot_cut, y_lim * 0.28),
        xytext=(act_all.min() + 0.01, y_lim * 0.58),
        fontsize=8,
        color=COLOR_LEAST,
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color=COLOR_LEAST, lw=1.1),
    )
    ax.annotate(
        f"{TOP_N} most active\n≥ {top_cut:.3f}",
        xy=(top_cut, y_lim * 0.53),
        xytext=(top_cut + 0.05, y_lim * 0.70),
        fontsize=8,
        color=COLOR_MOST,
        fontweight="bold",
        arrowprops=dict(arrowstyle="->", color=COLOR_MOST, lw=1.1),
    )

    ax.set_xlabel("Signal-inhibition (activity)", fontsize=9.5)
    ax.set_ylabel("Number of molecules", fontsize=9.5)
    ax.set_title("C. Activity distribution and the two selected extremes",
                 fontsize=11.5, fontweight="bold", loc="left", pad=14)
    ax.grid(axis="y", color="#e3e8ec", lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.legend(loc="upper center", bbox_to_anchor=(0.58, 1.0), fontsize=8, frameon=False)


def plot_group_counts(ax, most: pd.DataFrame, least: pd.DataFrame) -> None:
    """Panel D: how many functional groups each extreme carries."""
    most_groups = most[FUNCTIONAL_GROUPS].sum(axis=1).to_numpy(dtype=float)
    least_groups = least[FUNCTIONAL_GROUPS].sum(axis=1).to_numpy(dtype=float)
    most_ox = most[COUNT_GROUP].to_numpy(dtype=float)
    least_ox = least[COUNT_GROUP].to_numpy(dtype=float)

    series = [
        (
            f"# functional groups\n(of {len(FUNCTIONAL_GROUPS)} binary groups)",
            most_groups,
            least_groups,
        ),
        (f"{COUNT_GROUP}\n(count per molecule)", most_ox, least_ox),
    ]

    x = np.arange(len(series))
    width = 0.34
    rng = np.random.default_rng(0)
    y_top = 0.0

    for offset, color, label, idx in (
        (-width / 2, COLOR_MOST, f"{TOP_N} most active", 1),
        (width / 2, COLOR_LEAST, f"{BOTTOM_N} least active", 2),
    ):
        means = [item[idx].mean() for item in series]
        sems = [item[idx].std(ddof=1) / np.sqrt(len(item[idx])) for item in series]

        ax.bar(
            x + offset,
            means,
            width=width,
            yerr=sems,
            color=color,
            alpha=0.92,
            capsize=4,
            label=label,
            zorder=3,
            error_kw=dict(lw=1.2, ecolor="#455a64"),
        )

        for xb, item, mean, sem in zip(x + offset, series, means, sems):
            vals = item[idx]
            jitter = rng.uniform(-width * 0.26, width * 0.26, size=len(vals))
            ax.plot(xb + jitter, vals, "o", color="white", mec=color, ms=4.2, mew=1.0, zorder=5)

            # Label above the tallest element of this bar (bar + error, or max point)
            label_y = max(mean + sem, vals.max()) + 0.22
            ax.text(xb, label_y, f"{mean:.2f} ± {sem:.2f}", ha="center", va="bottom",
                    fontsize=8, color=COLOR_TEXT, zorder=6)
            y_top = max(y_top, label_y + 0.45)

    ax.set_ylim(0, y_top)
    ax.set_xticks(x)
    ax.set_xticklabels([item[0] for item in series], fontsize=8.5)
    ax.set_ylabel("Mean value per molecule (± SEM)", fontsize=9.5)
    ax.set_title("D. Functional-group load per molecule",
                 fontsize=11.5, fontweight="bold", loc="left", pad=14)
    ax.grid(axis="y", color="#e3e8ec", lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.legend(loc="upper right", fontsize=8, frameon=False, ncol=2)


def build_figure(all_rows: pd.DataFrame, labeled: pd.DataFrame, stats: pd.DataFrame) -> plt.Figure:
    most = labeled.nlargest(TOP_N, LABEL_COL).reset_index(drop=True)
    least = labeled.nsmallest(BOTTOM_N, LABEL_COL).reset_index(drop=True)

    fig = plt.figure(figsize=(18, 12.5), layout="constrained")
    # Reserve the top band of the figure for the title block.
    fig.get_layout_engine().set(rect=(0.006, 0.008, 0.988, 0.862))

    gs = fig.add_gridspec(
        2,
        2,
        height_ratios=[1.0, 0.80],
        width_ratios=[1.06, 1.0],
    )
    ax_a = fig.add_subplot(gs[0, 0])
    ax_b = fig.add_subplot(gs[0, 1])
    ax_c = fig.add_subplot(gs[1, 0])
    ax_d = fig.add_subplot(gs[1, 1])

    plot_presence_rates(ax_a, stats)
    plot_composition_matrix(ax_b, most, least)
    plot_activity_context(ax_c, labeled, most, least)
    plot_group_counts(ax_d, most, least)

    n_unlabelled = len(all_rows) - len(labeled)
    fig.text(
        0.008,
        0.978,
        "DKPES: Functional-group distribution of the 10 most and 10 least active molecules",
        fontsize=15.5,
        fontweight="bold",
        ha="left",
        va="top",
    )
    fig.text(
        0.008,
        0.943,
        f"Activity label = '{LABEL_COL}' (higher → more active).  "
        f"Labelled molecules used for ranking: n={len(labeled)} (dkpes_train.csv); "
        f"{n_unlabelled} rows carry the missing-value sentinel {SENTINEL:.0f} "
        f"(all of dkpes_test.csv) and are excluded.\n"
        f"Most active: activity ≥ {most[LABEL_COL].min():.3f}.  "
        f"Least active: activity ≤ {least[LABEL_COL].max():.3f}.  "
        f"Functional groups = the {len(FUNCTIONAL_GROUPS)} presence/absence descriptors; "
        f"'{COUNT_GROUP}' is a count and is shown in panel D.",
        fontsize=8.8,
        color="#455a64",
        ha="left",
        va="top",
        linespacing=1.5,
    )

    return fig


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> None:
    root = Path(__file__).resolve().parent
    train_path, test_path = resolve_dataset(root)
    print(f"[info] train: {train_path}")
    print(f"[info] test : {test_path}")

    all_rows, labeled = load_activity_table(train_path, test_path)
    print(
        f"[info] rows total={len(all_rows)}  labelled={len(labeled)}  "
        f"unlabelled={len(all_rows) - len(labeled)}"
    )

    most = labeled.nlargest(TOP_N, LABEL_COL).reset_index(drop=True)
    least = labeled.nsmallest(BOTTOM_N, LABEL_COL).reset_index(drop=True)
    stats = presence_rates(most, least)

    print("\n=== 10 MOST ACTIVE ===")
    print(most[[ID_COL, LABEL_COL] + FUNCTIONAL_GROUPS].to_string(index=False))
    print("\n=== 10 LEAST ACTIVE ===")
    print(least[[ID_COL, LABEL_COL] + FUNCTIONAL_GROUPS].to_string(index=False))
    print("\n=== Functional-group frequency (most vs. least) ===")
    print(stats.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(
        "\nmean #functional groups: most={:.2f}  least={:.2f}".format(
            most[FUNCTIONAL_GROUPS].sum(axis=1).mean(),
            least[FUNCTIONAL_GROUPS].sum(axis=1).mean(),
        )
    )
    print(
        "mean {}: most={:.2f}  least={:.2f}".format(
            COUNT_GROUP, most[COUNT_GROUP].mean(), least[COUNT_GROUP].mean()
        )
    )

    fig = build_figure(all_rows, labeled, stats)

    out_path = root / OUTPUT_RELPATH
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, facecolor="white")
    plt.close(fig)
    print(f"\n[saved] {out_path}")


if __name__ == "__main__":
    main()
