"""Generate radar plots comparing cognitive models' similarities to personality traits."""

import os

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

DATA_PATH = os.path.join(
    "benchmark", "datasets", "CogSci_pattern_high_sim_plot_data",
    "CogSci_pattern_high_sim_plot.csv",
)
OUTPUT_PATH = os.path.join(
    "pred_results", "CogSci_pattern_high_sim_plot_pred.png"
)


def main():
    df = pd.read_csv(DATA_PATH, index_col=0)
    models = list(df.index)
    traits = list(df.columns)
    num_vars = len(models)

    angles = np.linspace(0, 2 * np.pi, num_vars, endpoint=False).tolist()
    angles_closed = angles + [angles[0]]

    colors = plt.cm.tab10(np.linspace(0, 1, len(models)))

    fig, axes = plt.subplots(
        1, 2, figsize=(14, 7), subplot_kw={"projection": "polar"}
    )

    for ax, trait, color in zip(axes, traits, ["#1f77b4", "#ff7f0e"]):
        values = df[trait].values.tolist()
        values_closed = values + [values[0]]

        ax.set_theta_offset(np.pi / 2)
        ax.set_theta_direction(-1)

        ax.plot(
            angles_closed, values_closed, color=color, linewidth=2,
            label=trait.capitalize(),
        )
        ax.fill(angles_closed, values_closed, color=color, alpha=0.2)

        ax.set_xticks(angles)
        ax.set_xticklabels(models, fontsize=11)
        ax.set_ylim(0, max(1.0, max(values) * 1.1))
        ax.set_yticks(np.arange(0.0, 0.81, 0.2))
        ax.set_yticklabels(["0.0", "0.2", "0.4", "0.6", "0.8"], fontsize=9)
        ax.set_title(
            f"Similarity to {trait.capitalize()}", fontsize=15, pad=25
        )
        ax.grid(True, alpha=0.5)

    fig.suptitle(
        "Cognitive Model Similarity Patterns", fontsize=18, fontweight="bold"
    )
    fig.tight_layout(rect=[0, 0, 1, 0.95])

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=300, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
