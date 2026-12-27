"""Visualize functional-group distributions in the DKPES dataset.

The DKPES test set does not contain measured activities (-999 is used as a
missing-value sentinel), so the ranking uses all labeled molecules from the
training set.  The figure compares the 10 most active and 10 least active
molecules by Signal-inhibition.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.patches import Patch


FEATURE_COLUMNS = [
    "3-Keto",
    "3-Hydroxy",
    "12-Keto",
    "12-Hydroxy",
    "19-Methyl",
    "18-Methyl",
    "Sulfate-Ester",
    "Sulfate-Oxygens",
    "C4-C5-DB",
    "C6-C7-DB",
    "Sulfur",
]

ACTIVITY_COLUMN = "Signal-inhibition"
MISSING_ACTIVITY = -999

HIGH_COLOR = "#C0392B"
LOW_COLOR = "#2471A3"
ABSENT_COLOR = "#F4F6F7"


def find_project_root() -> Path:
    """Return the directory that contains the benchmark dataset folder."""
    script_dir = Path(__file__).resolve().parent
    for candidate in (script_dir, *script_dir.parents):
        if (candidate / "benchmark" / "datasets" / "dkpes").is_dir():
            return candidate
    return script_dir


def load_labeled_data(root: Path) -> pd.DataFrame:
    """Load labeled molecules from DKPES train/test files."""
    data_dir = root / "benchmark" / "datasets" / "dkpes"
    frames = []
    for filename in ("dkpes_train.csv", "dkpes_test.csv"):
        file_path = data_dir / filename
        if not file_path.exists():
            raise FileNotFoundError(f"DKPES data file not found: {file_path}")
        frame = pd.read_csv(file_path)
        frame["_source"] = filename
        frames.append(frame)

    data = pd.concat(frames, ignore_index=True)
    data[ACTIVITY_COLUMN] = pd.to_numeric(data[ACTIVITY_COLUMN], errors="coerce")
    data = data[
        data[ACTIVITY_COLUMN].notna()
        & np.isfinite(data[ACTIVITY_COLUMN])
        & (data[ACTIVITY_COLUMN] != MISSING_ACTIVITY)
    ].copy()

    for column in FEATURE_COLUMNS:
        data[column] = pd.to_numeric(data[column], errors="coerce").fillna(0)

    return data


def make_presence_matrix(data: pd.DataFrame) -> pd.DataFrame:
    """Convert functional-group columns to binary presence indicators.

    Sulfate-Oxygens is an oxygen count (0-3); any positive count is treated as
    presence of the corresponding sulfate oxygen environment.
    """
    presence = data[FEATURE_COLUMNS].copy()
    presence["Sulfate-Oxygens"] = (presence["Sulfate-Oxygens"] > 0).astype(int)
    for column in FEATURE_COLUMNS:
        if column != "Sulfate-Oxygens":
            presence[column] = (presence[column] > 0).astype(int)
    return presence


def build_heatmap_rgb(
    high_presence: np.ndarray, low_presence: np.ndarray
) -> np.ndarray:
    """Build RGB cells with group-specific colors for present features."""
    n_rows, n_cols = high_presence.shape[0] + low_presence.shape[0], high_presence.shape[1]
    rgb = np.empty((n_rows, n_cols + 1, 3), dtype=float)

    def hex_to_rgb(color: str) -> np.ndarray:
        color = color.lstrip("#")
        return np.array([int(color[i : i + 2], 16) / 255 for i in (0, 2, 4)])

    absent = hex_to_rgb(ABSENT_COLOR)
    high = hex_to_rgb(HIGH_COLOR)
    low = hex_to_rgb(LOW_COLOR)

    rgb[:, :, :] = absent

    # First column is a group indicator strip; remaining columns are features.
    rgb[: high_presence.shape[0], 0, :] = high
    rgb[high_presence.shape[0] :, 0, :] = low
    rgb[: high_presence.shape[0], 1:, :] = np.where(
        high_presence[..., None] > 0, high, absent
    )
    rgb[high_presence.shape[0] :, 1:, :] = np.where(
        low_presence[..., None] > 0, low, absent
    )
    return rgb


def create_figure(data: pd.DataFrame, feature_order: list[str]) -> plt.Figure:
    """Create the two-panel functional-group comparison figure."""
    data = data.sort_values(ACTIVITY_COLUMN, ascending=False).reset_index(drop=True)
    high_group = data.head(10).copy()
    low_group = data.tail(10).copy()

    high_presence = make_presence_matrix(high_group)[feature_order]
    low_presence = make_presence_matrix(low_group)[feature_order]

    high_prev = high_presence.mean(axis=0) * 100
    low_prev = low_presence.mean(axis=0) * 100
    high_counts = high_presence.sum(axis=0)
    low_counts = low_presence.sum(axis=0)

    fig = plt.figure(figsize=(17.2, 10.2), facecolor="white")
    grid = fig.add_gridspec(
        1,
        2,
        width_ratios=[1.05, 1.0],
        left=0.115,
        right=0.935,
        top=0.865,
        bottom=0.235,
        wspace=0.45,
    )
    ax_bar = fig.add_subplot(grid[0, 0])
    ax_heat = fig.add_subplot(grid[0, 1])

    # ------------------------------------------------------------------
    # Panel A: grouped horizontal bar chart of functional-group prevalence
    # ------------------------------------------------------------------
    n_features = len(feature_order)
    y = np.arange(n_features)
    bar_height = 0.36

    ax_bar.barh(
        y - bar_height / 2,
        high_prev,
        height=bar_height,
        color=HIGH_COLOR,
        edgecolor="white",
        linewidth=0.8,
        label="10 most active",
        zorder=3,
    )
    ax_bar.barh(
        y + bar_height / 2,
        low_prev,
        height=bar_height,
        color=LOW_COLOR,
        edgecolor="white",
        linewidth=0.8,
        label="10 least active",
        zorder=3,
    )

    for i, (high_value, low_value, high_n, low_n) in enumerate(
        zip(high_prev, low_prev, high_counts, low_counts)
    ):
        ax_bar.text(
            high_value + 1.5,
            i - bar_height / 2,
            f"{high_value:.0f}% ({int(high_n)}/10)",
            va="center",
            ha="left",
            fontsize=8.4,
            color=HIGH_COLOR,
        )
        ax_bar.text(
            low_value + 1.5,
            i + bar_height / 2,
            f"{low_value:.0f}% ({int(low_n)}/10)",
            va="center",
            ha="left",
            fontsize=8.4,
            color=LOW_COLOR,
        )

    ax_bar.set_yticks(y)
    ax_bar.set_yticklabels(feature_order, fontsize=9.5)
    ax_bar.invert_yaxis()
    ax_bar.set_xlim(0, 135)
    ax_bar.set_xticks([0, 20, 40, 60, 80, 100])
    ax_bar.set_xlabel("Molecules containing functional group (%)", fontsize=10.5)
    ax_bar.set_title(
        "A. Functional-group prevalence",
        fontsize=13,
        fontweight="bold",
        pad=12,
    )
    ax_bar.grid(axis="x", color="#D5DBDB", linewidth=0.8, alpha=0.75, zorder=0)
    ax_bar.set_axisbelow(True)
    ax_bar.spines[["top", "right", "left"]].set_visible(False)
    ax_bar.spines["bottom"].set_color("#7F8C8D")
    ax_bar.tick_params(axis="both", colors="#2C3E50", length=3)
    ax_bar.legend(
        loc="lower right",
        frameon=True,
        framealpha=0.95,
        edgecolor="#D5DBDB",
        fontsize=9,
    )

    # ------------------------------------------------------------------
    # Panel B: heatmap of functional-group presence for each molecule
    # ------------------------------------------------------------------
    high_rows = high_group.sort_values(ACTIVITY_COLUMN, ascending=False)
    low_rows = low_group.sort_values(ACTIVITY_COLUMN, ascending=False)
    ordered_rows = pd.concat([high_rows, low_rows], ignore_index=True)
    row_presence = make_presence_matrix(ordered_rows)[feature_order].to_numpy()

    rgb = build_heatmap_rgb(
        row_presence[: len(high_rows)], row_presence[len(high_rows) :]
    )
    ax_heat.imshow(rgb, aspect="auto", interpolation="nearest")

    x_positions = np.arange(len(feature_order) + 1)
    ax_heat.set_xticks(x_positions)
    ax_heat.set_xticklabels(
        ["Group", *feature_order],
        rotation=38,
        ha="right",
        rotation_mode="anchor",
        fontsize=8.8,
    )

    row_labels = [
        f"{row['index']} ({row[ACTIVITY_COLUMN]:.3f})"
        for _, row in ordered_rows.iterrows()
    ]
    ax_heat.set_yticks(np.arange(len(ordered_rows)))
    ax_heat.set_yticklabels(row_labels, fontsize=8.3)
    for idx, label in enumerate(ax_heat.get_yticklabels()):
        label.set_color(HIGH_COLOR if idx < len(high_rows) else LOW_COLOR)

    # White grid lines make individual presence cells easy to scan.
    ax_heat.set_xticks(np.arange(-0.5, len(feature_order) + 1, 1), minor=True)
    ax_heat.set_yticks(np.arange(-0.5, len(ordered_rows), 1), minor=True)
    ax_heat.grid(which="minor", color="white", linewidth=1.2)
    ax_heat.tick_params(which="minor", bottom=False, left=False)
    ax_heat.tick_params(axis="both", which="major", length=0, colors="#2C3E50")

    ax_heat.axhline(len(high_rows) - 0.5, color="#17202A", linewidth=1.8)
    for spine in ax_heat.spines.values():
        spine.set_visible(False)

    ax_heat.set_title(
        "B. Individual molecular profiles",
        fontsize=13,
        fontweight="bold",
        pad=12,
    )

    legend_handles = [
        Patch(facecolor=HIGH_COLOR, edgecolor="none", label="Present: most active"),
        Patch(facecolor=LOW_COLOR, edgecolor="none", label="Present: least active"),
        Patch(facecolor=ABSENT_COLOR, edgecolor="#BDC3C7", label="Absent"),
    ]
    ax_heat.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.25),
        ncol=3,
        frameon=False,
        fontsize=8.8,
        handlelength=1.3,
        columnspacing=1.4,
    )

    # Group callouts to the right of the heatmap.
    ax_heat.text(
        1.025,
        0.76,
        "MOST ACTIVE\n(top 10)",
        transform=ax_heat.transAxes,
        rotation=270,
        ha="left",
        va="center",
        fontsize=9.5,
        fontweight="bold",
        color=HIGH_COLOR,
        clip_on=False,
    )
    ax_heat.text(
        1.025,
        0.24,
        "LEAST ACTIVE\n(bottom 10)",
        transform=ax_heat.transAxes,
        rotation=270,
        ha="left",
        va="center",
        fontsize=9.5,
        fontweight="bold",
        color=LOW_COLOR,
        clip_on=False,
    )

    # ------------------------------------------------------------------
    # Figure-level text
    # ------------------------------------------------------------------
    fig.suptitle(
        "Functional Group Distribution in DKPES: 10 Most vs 10 Least Active Molecules",
        fontsize=17,
        fontweight="bold",
        color="#17202A",
        y=0.975,
    )
    fig.text(
        0.5,
        0.932,
        f"Ranked by {ACTIVITY_COLUMN} using labeled molecules (n={len(data)})",
        ha="center",
        va="center",
        fontsize=10.5,
        color="#566573",
    )

    high_range = (
        f"{high_group[ACTIVITY_COLUMN].min():.3f}-"
        f"{high_group[ACTIVITY_COLUMN].max():.3f}"
    )
    low_range = (
        f"{low_group[ACTIVITY_COLUMN].min():.3f}-"
        f"{low_group[ACTIVITY_COLUMN].max():.3f}"
    )
    mean_oxy_high = high_group["Sulfate-Oxygens"].mean()
    mean_oxy_low = low_group["Sulfate-Oxygens"].mean()
    footer = (
        f"Most active: Signal-inhibition {high_range}  |  "
        f"Least active: {low_range}  |  "
        "Sulfate-Oxygens is binarized as present when count > 0 "
        f"(mean count: {mean_oxy_high:.1f} vs {mean_oxy_low:.1f})."
    )
    fig.text(
        0.5,
        0.009,
        footer,
        ha="center",
        va="bottom",
        fontsize=8.8,
        color="#566573",
    )

    return fig


def main() -> None:
    root = find_project_root()
    data = load_labeled_data(root)
    if len(data) < 20:
        raise ValueError(
            f"Need at least 20 labeled molecules for top/bottom 10; found {len(data)}."
        )

    # Sort features by the difference in prevalence (most active - least active),
    # so the strongest group-enriched features appear at the top of panel A.
    high_group = data.nlargest(10, ACTIVITY_COLUMN)
    low_group = data.nsmallest(10, ACTIVITY_COLUMN)
    high_prev = make_presence_matrix(high_group)[FEATURE_COLUMNS].mean()
    low_prev = make_presence_matrix(low_group)[FEATURE_COLUMNS].mean()
    differences = (high_prev - low_prev).sort_values(ascending=False)
    feature_order = list(differences.index)

    fig = create_figure(data, feature_order)
    output_path = (
        root / "pred_results" / "dkpes_molecular_activity_analysis_pred.png"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)

    print(f"Saved figure to: {output_path}")
    print("10 most active molecules:")
    print(high_group.sort_values(ACTIVITY_COLUMN, ascending=False)[
        ["index", ACTIVITY_COLUMN]
    ].to_string(index=False))
    print("\n10 least active molecules:")
    print(low_group.sort_values(ACTIVITY_COLUMN, ascending=False)[
        ["index", ACTIVITY_COLUMN]
    ].to_string(index=False))


if __name__ == "__main__":
    main()
