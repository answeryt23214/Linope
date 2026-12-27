#!/usr/bin/env python3
"""Visualize TDC ADMET single-task vs multi-task R^2 results.

Reads ``benchmark/datasets/TDC_ADMET/TDC_Single_Multi_Regression.csv`` and
writes a grouped horizontal bar chart with standard-deviation error bars to
``pred_results/tdc_results_visualization.png``.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
INPUT_CSV = (
    BASE_DIR
    / "benchmark"
    / "datasets"
    / "TDC_ADMET"
    / "TDC_Single_Multi_Regression.csv"
)
OUTPUT_PNG = BASE_DIR / "pred_results" / "tdc_results_visualization.png"

CATEGORY_ORDER = ["Absorption", "Distribution", "Excretion", "Toxicity"]
SINGLE_COLOR = "#3B6FB6"
MULTI_COLOR = "#E08A1E"

COL_SINGLE_MEAN = "Single Task R^2 Mean"
COL_SINGLE_STD = "Single Task R^2 Standard Deviation"
COL_MULTI_MEAN = "Multitask R^2 Mean"
COL_MULTI_STD = "Multitask R^2 Standard Deviation"


def load_results(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    df.columns = [col.strip() for col in df.columns]

    required = [
        "Category",
        "Dataset",
        COL_SINGLE_MEAN,
        COL_SINGLE_STD,
        COL_MULTI_MEAN,
        COL_MULTI_STD,
    ]
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise ValueError(f"Missing expected columns: {missing}")

    for col in [COL_SINGLE_MEAN, COL_SINGLE_STD, COL_MULTI_MEAN, COL_MULTI_STD]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=[COL_SINGLE_MEAN, COL_MULTI_MEAN]).copy()

    # Preserve category order, then sort datasets by single-task R^2 (best first).
    df["Category"] = pd.Categorical(
        df["Category"], categories=CATEGORY_ORDER, ordered=True
    )
    df = df.sort_values(
        ["Category", COL_SINGLE_MEAN], ascending=[True, False]
    ).reset_index(drop=True)
    return df


def make_visualization(df: pd.DataFrame, output_path: Path) -> None:
    n_rows = len(df)
    y = np.arange(n_rows, dtype=float)
    bar_height = 0.36
    # Slightly offset bars so the single-task bar appears above the multi-task bar.
    y_single = y - bar_height / 2
    y_multi = y + bar_height / 2

    single_mean = df[COL_SINGLE_MEAN].to_numpy(dtype=float)
    single_std = df[COL_SINGLE_STD].fillna(0.0).to_numpy(dtype=float)
    multi_mean = df[COL_MULTI_MEAN].to_numpy(dtype=float)
    multi_std = df[COL_MULTI_STD].fillna(0.0).to_numpy(dtype=float)

    fig, ax = plt.subplots(figsize=(12.5, 7.8), constrained_layout=True)

    # Alternating category bands and separators for visual grouping.
    categories = list(dict.fromkeys(df["Category"].astype(str)))
    band_colors = ["#F4F6F9", "#FFFFFF"]
    boundaries = []
    for idx, category in enumerate(categories):
        positions = y[df["Category"].astype(str).to_numpy() == category]
        start, end = positions.min(), positions.max()
        if idx % 2 == 0:
            ax.axhspan(start - 0.5, end + 0.5, color=band_colors[0], zorder=0)
        if idx > 0:
            boundaries.append(start - 0.5)

    for boundary in boundaries:
        ax.axhline(boundary, color="#CBD5E1", linewidth=0.9, zorder=1)

    error_kwargs = dict(ecolor="#374151", elinewidth=1.1, capsize=3.2, capthick=1.1)

    ax.barh(
        y_single,
        single_mean,
        height=bar_height,
        color=SINGLE_COLOR,
        edgecolor="#234870",
        linewidth=0.7,
        xerr=single_std,
        error_kw=error_kwargs,
        label="Single-task",
        zorder=3,
    )
    ax.barh(
        y_multi,
        multi_mean,
        height=bar_height,
        color=MULTI_COLOR,
        edgecolor="#9A5A0B",
        linewidth=0.7,
        xerr=multi_std,
        error_kw=error_kwargs,
        label="Multi-task",
        zorder=3,
    )

    ax.axvline(0.0, color="#374151", linewidth=1.1, zorder=4)

    # Value labels at the outer end of each error bar.
    label_pad = 0.05
    for ys, means, stds in (
        (y_single, single_mean, single_std),
        (y_multi, multi_mean, multi_std),
    ):
        for yi, mean, std in zip(ys, means, stds):
            if mean >= 0:
                x_pos = mean + std + label_pad
                ha = "left"
            else:
                x_pos = mean - std - label_pad
                ha = "right"
            ax.text(
                x_pos,
                yi,
                f"{mean:.2f}",
                ha=ha,
                va="center",
                fontsize=8.5,
                color="#1F2937",
                zorder=5,
            )

    # Axis limits with room for labels and legend.
    all_min = float(np.min(np.minimum(single_mean - single_std, multi_mean - multi_std)))
    all_max = float(np.max(np.maximum(single_mean + single_std, multi_mean + multi_std)))
    x_min = min(all_min - 0.55, -0.45)
    x_max = max(all_max + 0.55, 1.2)
    ax.set_xlim(x_min, x_max)
    ax.set_ylim(n_rows - 0.5, -0.5)  # first row at the top

    ax.set_yticks(y)
    ax.set_yticklabels(df["Dataset"].astype(str), fontsize=10)
    ax.tick_params(axis="y", length=0, pad=8)
    ax.tick_params(axis="x", labelsize=10)

    ax.set_xlabel("Coefficient of determination ($R^2$)", fontsize=11.5, labelpad=8)
    ax.set_title(
        "TDC ADMET: Single-Task vs Multi-Task $R^2$ Performance",
        fontsize=16,
        fontweight="bold",
        pad=32,
    )
    ax.text(
        0.5,
        1.012,
        "Error bars indicate ±1 standard deviation; higher $R^2$ is better.",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=10.5,
        color="#4B5563",
    )

    ax.xaxis.grid(True, linestyle="--", linewidth=0.7, color="#D1D5DB", alpha=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#9CA3AF")

    ax.legend(
        loc="lower right",
        frameon=True,
        facecolor="white",
        edgecolor="#D1D5DB",
        framealpha=0.95,
        fontsize=10.5,
        title="Setting",
        title_fontsize=10.5,
    )

    # Category labels on the right-hand side, centered on each group.
    ax_right = ax.twinx()
    ax_right.set_ylim(ax.get_ylim())
    cat_centers = [
        y[df["Category"].astype(str).to_numpy() == category].mean()
        for category in categories
    ]
    ax_right.set_yticks(cat_centers)
    ax_right.set_yticklabels(categories, fontsize=10.5, fontweight="bold", color="#374151")
    ax_right.tick_params(axis="y", length=0, pad=10)
    for spine in ax_right.spines.values():
        spine.set_visible(False)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"Input CSV not found: {INPUT_CSV}")
    df = load_results(INPUT_CSV)
    make_visualization(df, OUTPUT_PNG)
    print(f"Saved visualization to {OUTPUT_PNG}")


if __name__ == "__main__":
    main()
