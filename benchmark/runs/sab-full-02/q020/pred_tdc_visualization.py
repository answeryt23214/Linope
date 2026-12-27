#!/usr/bin/env python3
"""Visualize R^2 results (single-task vs multi-task) on TDC ADMET regression benchmarks.

Reads:  benchmark/datasets/TDC_ADMET/TDC_Single_Multi_Regression.csv
Writes: pred_results/tdc_results_visualization.png

The figure has two panels sharing the same dataset axis:
  * top    - grouped bars with error bars (mean +/- std) for single-task and
             multi-task R^2, grouped / labelled by ADMET category
  * bottom - the multi-task minus single-task R^2 difference with propagated
             error bars, so small deltas stay readable next to the large
             negative R^2 values (VDss_Lombardo, Half_Life_Obach)
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

CSV_PATH = Path("benchmark/datasets/TDC_ADMET/TDC_Single_Multi_Regression.csv")
OUT_PATH = Path("pred_results/tdc_results_visualization.png")

COL_CATEGORY = "Category"
COL_DATASET = "Dataset"
COL_SINGLE_MEAN = "Single Task R^2 Mean"
COL_SINGLE_STD = "Single Task R^2 Standard Deviation"
COL_MULTI_MEAN = "Multitask R^2 Mean"
COL_MULTI_STD = "Multitask R^2 Standard Deviation"

CATEGORY_ORDER = ["Absorption", "Distribution", "Metabolism", "Excretion", "Toxicity"]

COLOR_SINGLE = "#3b6fb6"
COLOR_MULTI = "#e8804a"
COLOR_GAIN = "#2e8b57"
COLOR_LOSS = "#c0392b"


def load_rows(csv_path: Path) -> list[dict[str, object]]:
    """Read the single/multi-task regression table and coerce numeric fields."""
    rows: list[dict[str, object]] = []
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        for raw in csv.DictReader(fh):
            name = (raw.get(COL_DATASET) or "").strip()
            if not name:
                continue
            rows.append(
                {
                    "category": (raw.get(COL_CATEGORY) or "Other").strip(),
                    "dataset": name,
                    "single_mean": float(raw[COL_SINGLE_MEAN]),
                    "single_std": float(raw[COL_SINGLE_STD]),
                    "multi_mean": float(raw[COL_MULTI_MEAN]),
                    "multi_std": float(raw[COL_MULTI_STD]),
                }
            )
    if not rows:
        raise SystemExit(f"No data rows found in {csv_path}")
    return rows


def sort_rows(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    """Order datasets by ADMET category, keeping file order inside a category."""
    def key(item: tuple[int, dict[str, object]]) -> tuple[int, int]:
        idx, row = item
        cat = str(row["category"])
        cat_rank = CATEGORY_ORDER.index(cat) if cat in CATEGORY_ORDER else len(CATEGORY_ORDER)
        return (cat_rank, idx)

    return [row for _, row in sorted(enumerate(rows), key=key)]


def build_figure(rows: list[dict[str, object]], out_path: Path, show: bool = False) -> None:
    n = len(rows)
    x = np.arange(n, dtype=float)
    width = 0.38

    single_mean = np.array([r["single_mean"] for r in rows], dtype=float)
    single_std = np.array([r["single_std"] for r in rows], dtype=float)
    multi_mean = np.array([r["multi_mean"] for r in rows], dtype=float)
    multi_std = np.array([r["multi_std"] for r in rows], dtype=float)

    delta = multi_mean - single_mean
    delta_std = np.sqrt(single_std**2 + multi_std**2)

    labels = [str(r["dataset"]).replace("_", " ") for r in rows]
    categories = [str(r["category"]) for r in rows]

    fig, (ax_top, ax_bot) = plt.subplots(
        2,
        1,
        figsize=(16, 12),
        sharex=True,
        gridspec_kw={"height_ratios": [2.1, 1.15]},
    )
    fig.suptitle(
        "TDC ADMET Regression: Single-Task vs Multi-Task Performance (R$^2$)",
        fontsize=15,
        fontweight="bold",
        y=0.985,
    )

    # ---------------- top panel: grouped bars with error bars ----------------
    ax_top.bar(
        x - width / 2,
        single_mean,
        width,
        yerr=single_std,
        capsize=3.5,
        color=COLOR_SINGLE,
        edgecolor="black",
        linewidth=0.6,
        error_kw={"elinewidth": 1.1, "ecolor": "#202020", "capsize": 3.5},
        label="Single-task",
        zorder=3,
    )
    ax_top.bar(
        x + width / 2,
        multi_mean,
        width,
        yerr=multi_std,
        capsize=3.5,
        color=COLOR_MULTI,
        edgecolor="black",
        linewidth=0.6,
        error_kw={"elinewidth": 1.1, "ecolor": "#202020", "capsize": 3.5},
        label="Multi-task",
        zorder=3,
    )
    ax_top.axhline(0.0, color="black", linewidth=0.9, zorder=2)
    ax_top.set_ylabel("R$^2$ (mean $\\pm$ std)", fontsize=12)
    ax_top.set_title(
        "R$^2$ scores per dataset (error bars = standard deviation across splits/seeds)",
        fontsize=11.5,
        pad=26,
    )
    ax_top.legend(
        loc="lower left",
        frameon=True,
        fontsize=10.5,
        ncol=2,
        title="Model setting",
        title_fontsize=10.5,
    )
    ax_top.grid(axis="y", linestyle=":", alpha=0.45, zorder=0)

    lo = min(
        float(np.min(single_mean - single_std)),
        float(np.min(multi_mean - multi_std)),
    )
    hi = max(
        float(np.max(single_mean + single_std)),
        float(np.max(multi_mean + multi_std)),
    )
    span = hi - lo if hi > lo else 1.0
    ax_top.set_ylim(lo - 0.06 * span, hi + 0.22 * span)

    # category separators + category labels along the top of the panel
    boundaries = [0]
    for i in range(1, n):
        if categories[i] != categories[i - 1]:
            boundaries.append(i)
    boundaries.append(n)

    y_cat = hi + 0.145 * span
    for start, end in zip(boundaries[:-1], boundaries[1:]):
        cat = categories[start]
        center = (start + end - 1) / 2.0
        ax_top.text(
            center,
            y_cat,
            f"{cat}  (n={end - start})",
            ha="center",
            va="center",
            fontsize=10.5,
            fontweight="bold",
            color="#333333",
        )
        if start > 0:
            ax_top.axvline(start - 0.5, color="#888888", linestyle="--", linewidth=0.8, alpha=0.65)

    # value annotations
    for i in range(n):
        top_s = single_mean[i] + single_std[i]
        ax_top.text(
            x[i] - width / 2,
            top_s + 0.012 * span,
            f"{single_mean[i]:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.2,
            rotation=90,
            color="#1c3f6e",
        )
        top_m = multi_mean[i] + multi_std[i]
        ax_top.text(
            x[i] + width / 2,
            top_m + 0.012 * span,
            f"{multi_mean[i]:.3f}",
            ha="center",
            va="bottom",
            fontsize=8.2,
            rotation=90,
            color="#8f4a1c",
        )

    # ---------------- bottom panel: multi - single delta ----------------
    # The Half_Life_Obach / VDss_Lombardo deltas carry huge propagated stds;
    # clip those error bars so the panel keeps resolution for the small deltas.
    max_abs_delta = float(np.max(np.abs(delta)))
    lim = max_abs_delta * 2.8 if max_abs_delta > 0 else 0.1
    yerr_vis = np.minimum(delta_std, 0.35 * lim)
    clipped = delta_std > yerr_vis + 1e-12

    bar_colors = [COLOR_GAIN if d >= 0 else COLOR_LOSS for d in delta]
    ax_bot.bar(
        x,
        delta,
        0.62,
        yerr=yerr_vis,
        capsize=3.5,
        color=bar_colors,
        edgecolor="black",
        linewidth=0.6,
        error_kw={"elinewidth": 1.1, "ecolor": "#202020"},
        zorder=3,
    )
    ax_bot.axhline(0.0, color="black", linewidth=1.0, zorder=4)
    ax_bot.set_ylabel("$\\Delta R^2$\n(multi $-$ single)", fontsize=11)
    ax_bot.set_title(
        "Multi-task benefit: $\\Delta R^2$ = multi-task $-$ single-task "
        "(green = multi-task better, red = single-task better; error bars = propagated std, "
        "clipped to axis range where noted)",
        fontsize=11,
        pad=8,
    )
    ax_bot.grid(axis="y", linestyle=":", alpha=0.45, zorder=0)

    d_span = 2.0 * lim
    ax_bot.set_ylim(-lim, lim)

    for i in range(n):
        offset = 0.035 * d_span
        reach = abs(delta[i]) + yerr_vis[i]
        y_txt = reach + offset if delta[i] >= 0 else -(reach + offset)
        va = "bottom" if delta[i] >= 0 else "top"
        label = f"{delta[i]:+.3f}" + (f"  ($\\pm${delta_std[i]:.2f})" if clipped[i] else "")
        ax_bot.text(
            x[i],
            y_txt,
            label,
            ha="center",
            va=va,
            fontsize=8.8,
            fontweight="bold",
            color=COLOR_GAIN if delta[i] >= 0 else COLOR_LOSS,
        )
        if i > 0 and categories[i] != categories[i - 1]:
            ax_bot.axvline(i - 0.5, color="#888888", linestyle="--", linewidth=0.8, alpha=0.65)

    ax_bot.set_xticks(x)
    ax_bot.set_xticklabels(labels, rotation=32, ha="right", fontsize=9.5)
    ax_bot.set_xlim(-0.7, n - 0.3)
    ax_bot.set_xlabel("TDC ADMET dataset", fontsize=12)

    n_better = int(np.sum(delta > 0))
    fig.subplots_adjust(left=0.065, right=0.985, top=0.895, bottom=0.155, hspace=0.42)
    fig.text(
        0.5,
        0.022,
        f"Datasets: {n}   |   multi-task higher R$^2$: {n_better}/{n}   |   "
        f"mean $\\Delta R^2$ = {float(np.mean(delta)):+.4f}   |   "
        f"mean single-task R$^2$ = {float(np.mean(single_mean)):.4f}   |   "
        f"mean multi-task R$^2$ = {float(np.mean(multi_mean)):.4f}",
        ha="center",
        fontsize=10,
        color="#333333",
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight", facecolor="white")
    print(f"[ok] saved figure -> {out_path.resolve()}")
    print(f"[ok] datasets plotted: {n}")
    for row, d in zip(rows, delta):
        print(
            f"  {row['category']:<12} {row['dataset']:<30} "
            f"single={row['single_mean']:+.4f}±{row['single_std']:.4f}  "
            f"multi={row['multi_mean']:+.4f}±{row['multi_std']:.4f}  "
            f"delta={d:+.4f}"
        )
    if show:
        plt.show()
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=CSV_PATH, help="input CSV file")
    parser.add_argument("--out", type=Path, default=OUT_PATH, help="output PNG file")
    parser.add_argument("--show", action="store_true", help="also open an interactive window")
    args = parser.parse_args()

    rows = sort_rows(load_rows(args.csv))
    build_figure(rows, args.out, show=args.show)


if __name__ == "__main__":
    main()
