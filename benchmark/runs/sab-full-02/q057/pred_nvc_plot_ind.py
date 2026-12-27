"""Plot a heatmap of the number of persons associated with each model and rule.

Reads ``benchmark/datasets/nvc/ind_data_for_plot.csv`` and writes the heatmap to
``pred_results/indiv_table.png``.  Implemented with pandas + matplotlib only
(no seaborn required).
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import Normalize

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "benchmark" / "datasets" / "nvc" / "ind_data_for_plot.csv"
OUT_PATH = ROOT / "pred_results" / "indiv_table.png"


def main() -> None:
    df = pd.read_csv(DATA_PATH, sep=";")

    table = df.pivot(index="Model", columns="Rule", values="Num persons")
    table = table.sort_index(axis=0).sort_index(axis=1)
    values = table.to_numpy(dtype=float)

    fig, ax = plt.subplots(figsize=(10, 8))

    cmap = plt.get_cmap("YlGnBu")
    norm = Normalize(vmin=np.nanmin(values), vmax=np.nanmax(values))
    ax.imshow(values, cmap=cmap, norm=norm, aspect="auto", interpolation="nearest")

    # Annotate every cell, choosing text colour from the cell luminance so the
    # numbers stay readable on both light and dark cells (seaborn-style).
    for i in range(values.shape[0]):
        for j in range(values.shape[1]):
            val = values[i, j]
            r, g, b, _ = cmap(norm(val))
            luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
            colour = "white" if luminance < 0.45 else "black"
            ax.text(j, i, f"{int(round(val))}", ha="center", va="center",
                    color=colour, fontsize=11)

    ax.set_xticks(np.arange(len(table.columns)))
    ax.set_xticklabels(table.columns)
    ax.set_yticks(np.arange(len(table.index)))
    ax.set_yticklabels(table.index)

    ax.set_xlabel("Rule")
    ax.set_ylabel("Model")
    ax.set_title("Number of Persons Associated with Each Model and Rule")

    for spine in ax.spines.values():
        spine.set_visible(False)

    cbar = fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), ax=ax)
    cbar.outline.set_visible(False)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PATH, dpi=100)
    plt.close(fig)
    print(f"saved {OUT_PATH}")


if __name__ == "__main__":
    main()
