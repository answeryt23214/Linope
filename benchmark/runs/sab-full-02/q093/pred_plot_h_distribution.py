"""Plot the H-matrix data distributions for the conscientiousness JNMF fits.

Three subplots (left to right): "high", "common", "low".
- high   = second column of fit_result_conscientiousness_H_high.npy
- low    = second column of fit_result_conscientiousness_H_low.npy
- common = concatenation of the FIRST columns of H_high and H_low
All values are rescaled so that the largest value among all of them is 1.0.
Output figure: pred_results/H_distribution_conscientiousness.png
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# ---------------------------------------------------------------------------
# Paths (resolved relative to the script location = workspace root)
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "benchmark" / "datasets" / "jnmf_visualization"
OUT_PATH = ROOT / "pred_results" / "H_distribution_conscientiousness.png"

H_HIGH_PATH = DATA_DIR / "fit_result_conscientiousness_H_high.npy"
H_LOW_PATH = DATA_DIR / "fit_result_conscientiousness_H_low.npy"

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------
H_high = np.load(H_HIGH_PATH)
H_low = np.load(H_LOW_PATH)

high_vals = np.asarray(H_high[:, 1]).ravel()
low_vals = np.asarray(H_low[:, 1]).ravel()
common_vals = np.concatenate(
    [np.asarray(H_high[:, 0]).ravel(), np.asarray(H_low[:, 0]).ravel()]
)

# ---------------------------------------------------------------------------
# Global rescaling: largest value among all series -> 1.0
# ---------------------------------------------------------------------------
global_max = float(
    max(np.max(high_vals), np.max(low_vals), np.max(common_vals))
)
high_vals = high_vals / global_max
low_vals = low_vals / global_max
common_vals = common_vals / global_max

# ---------------------------------------------------------------------------
# Plot
# ---------------------------------------------------------------------------
series = [
    ("high", high_vals, "#1f77b4"),
    ("common", common_vals, "#2ca02c"),
    ("low", low_vals, "#d62728"),
]

fig, axes = plt.subplots(1, 3, figsize=(15, 4.5), sharey=True)

n_bins = 20
bin_edges = np.linspace(0.0, 1.0, n_bins + 1)

for ax, (title, vals, color) in zip(axes, series):
    ax.hist(vals, bins=bin_edges, color=color, alpha=0.75, edgecolor="black")
    ax.set_title(f"{title} (n={vals.size})")
    ax.set_xlabel("Rescaled value")
    ax.set_xlim(0.0, 1.0)
    ax.grid(True, alpha=0.3)

axes[0].set_ylabel("Frequency")

fig.suptitle("H matrix value distributions (conscientiousness), rescaled to max = 1.0")
fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94))

OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUT_PATH, dpi=150)
plt.close(fig)

print(f"global max (before rescaling): {global_max:.6f}")
for title, vals, _ in series:
    print(f"{title:>7s}: n={vals.size:3d}, min={vals.min():.4f}, "
          f"max={vals.max():.4f}, mean={vals.mean():.4f}")
print(f"saved figure to {OUT_PATH}")
