"""Plot a heatmap of the number of persons associated with each model and rule."""

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import Normalize


def main() -> None:
    base_dir = Path(__file__).resolve().parent
    data_path = base_dir / "benchmark" / "datasets" / "nvc" / "ind_data_for_plot.csv"
    output_path = base_dir / "pred_results" / "indiv_table.png"

    df = pd.read_csv(data_path, sep=";")
    table = df.pivot(index="Model", columns="Rule", values="Num persons")
    table = table.sort_index(axis=0).sort_index(axis=1)

    values = table.to_numpy(dtype=float)
    cmap = plt.get_cmap("YlGnBu")
    norm = Normalize(vmin=values.min(), vmax=values.max())

    fig, ax = plt.subplots(figsize=(10, 8))
    image = ax.pcolormesh(
        values,
        cmap=cmap,
        norm=norm,
        shading="flat",
    )
    ax.invert_yaxis()

    ax.set_xticks(np.arange(table.shape[1]) + 0.5)
    ax.set_xticklabels(table.columns)
    ax.set_yticks(np.arange(table.shape[0]) + 0.5)
    ax.set_yticklabels(table.index, rotation=90, va="center")

    ax.set_title("Number of Persons Associated with Each Model and Rule")
    ax.set_xlabel("Rule")
    ax.set_ylabel("Model")

    for row in range(table.shape[0]):
        for col in range(table.shape[1]):
            value = values[row, col]
            # Choose annotation color using the relative luminance of the cell.
            rgb = np.asarray(cmap(norm(value))[:3])
            linear_rgb = np.where(
                rgb <= 0.03928,
                rgb / 12.92,
                ((rgb + 0.055) / 1.055) ** 2.4,
            )
            luminance = float(
                linear_rgb @ np.array([0.2126, 0.7152, 0.0722])
            )
            text_color = ".15" if luminance > 0.408 else "w"
            ax.text(
                col + 0.5,
                row + 0.5,
                f"{int(value)}",
                ha="center",
                va="center",
                color=text_color,
                fontsize=10,
            )

    fig.colorbar(image, ax=ax)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path)
    plt.close(fig)


if __name__ == "__main__":
    main()
