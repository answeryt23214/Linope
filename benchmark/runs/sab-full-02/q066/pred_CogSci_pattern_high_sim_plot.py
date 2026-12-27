"""Radar plots comparing cognitive models' similarity to personality traits
(conscientiousness and openness).

Reads the benchmark CSV and renders two polar subplots, one per trait, saving
the figure to pred_results/CogSci_pattern_high_sim_plot_pred.png.
"""

import os

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

DATA_PATH = os.path.join(
    "benchmark",
    "datasets",
    "CogSci_pattern_high_sim_plot_data",
    "CogSci_pattern_high_sim_plot.csv",
)
OUT_PATH = os.path.join("pred_results", "CogSci_pattern_high_sim_plot_pred.png")

# Trait columns as they appear in the dataset.
TRAITS = [
    ("conscientiousness", "Conscientiousness"),
    ("openness", "Openness"),
]


def load_data(path):
    df = pd.read_csv(path, index_col=0)
    df.index = df.index.astype(str).str.strip()
    return df


def radar_axes(ax, labels, values, title, color):
    n = len(labels)
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False)
    values_closed = np.concatenate([values, values[:1]])
    angles_closed = np.concatenate([angles, angles[:1]])

    ax.set_theta_offset(np.pi / 2.0)
    ax.set_theta_direction(-1)

    ax.plot(angles_closed, values_closed, color=color, linewidth=2.0,
            label=title.lower())
    ax.fill(angles_closed, values_closed, color=color, alpha=0.25)

    ax.scatter(angles, values, color=color, s=30, zorder=3)

    ax.set_xticks(angles)
    ax.set_xticklabels(labels, fontsize=10)
    ax.tick_params(axis="x", pad=10)

    ax.set_ylim(0.0, 1.0)
    ax.set_yticks([0.2, 0.4, 0.6, 0.8, 1.0])
    ax.set_yticklabels(["0.2", "0.4", "0.6", "0.8", "1.0"], fontsize=8, color="0.4")
    ax.set_rlabel_position(90.0 / n)

    ax.grid(True, linestyle="--", linewidth=0.6, color="0.7")
    ax.spines["polar"].set_alpha(0.6)
    ax.set_title(title, fontsize=14, fontweight="bold", pad=24)

    for ang, val, lab in zip(angles, values, labels):
        ax.annotate(
            f"{val:.2f}",
            xy=(ang, val),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
            color="0.25",
        )


def main():
    df = load_data(DATA_PATH)
    labels = list(df.index)
    colors = ["#1f77b4", "#d62728"]

    fig, axes = plt.subplots(
        1, 2, figsize=(13, 6.5), subplot_kw={"projection": "polar"}
    )

    for ax, (col, title), color in zip(axes, TRAITS, colors):
        values = np.asarray(df[col].to_numpy(dtype=float))
        radar_axes(ax, labels, values, title, color)

    fig.suptitle(
        "Similarity of Cognitive Models to Personality Traits",
        fontsize=16,
        fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0, 1, 0.95))

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    fig.savefig(OUT_PATH, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved figure to {OUT_PATH}")


if __name__ == "__main__":
    main()
