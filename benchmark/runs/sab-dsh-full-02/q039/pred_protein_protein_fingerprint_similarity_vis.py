"""Visualize frame-to-frame Tanimoto similarity of protein-protein interaction fingerprints.

The script loads the first 10 trajectory frames from the protein-protein dataset,
selects the small protein region (residues 119-152) and the remaining large protein,
computes ProLIF interaction fingerprints, and plots the pairwise Tanimoto
similarity matrix as a heatmap.
"""

from pathlib import Path
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import MDAnalysis as mda
import prolif as plf
from rdkit import DataStructs


# --- HUSL helpers used to reproduce seaborn's diverging_palette(300, 145, ...) ---
_M = [
    [3.240969941904521, -1.537383177570093, -0.498610760293],
    [-0.96924363628087, 1.87596750150772, 0.041555057407175],
    [0.055630079696993, -0.20397695888897, 1.056971514242878],
]
_M_INV = [
    [0.41239079926595, 0.35758433938387, 0.18048078840183],
    [0.21263900587151, 0.71516867876775, 0.072192315360733],
    [0.019330818715591, 0.11919477979462, 0.95053215224966],
]
_REF_U = 0.19783000664283
_REF_V = 0.46831999493879
_KAPPA = 903.2962962
_EPSILON = 0.0088564516


def _dot(row, vector):
    return sum(a * b for a, b in zip(row, vector))


def _from_linear(value):
    if value <= 0.0031308:
        return 12.92 * value
    return 1.055 * (value ** (1 / 2.4)) - 0.055


def _to_linear(value):
    if value <= 0.04045:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def _xyz_to_rgb(xyz):
    return [_from_linear(_dot(_M[i], xyz)) for i in range(3)]


def _rgb_to_xyz(rgb):
    linear = [_to_linear(c) for c in rgb]
    return [_dot(_M_INV[i], linear) for i in range(3)]


def _xyz_to_luv(xyz):
    x, y, z = xyz
    if y == 0:
        return [0.0, 0.0, 0.0]
    l = 116 * (y ** (1 / 3)) - 16 if y > _EPSILON else _KAPPA * y
    denom = x + 15 * y + 3 * z
    if denom == 0:
        u = v = 0.0
    else:
        u = 13 * l * ((4 * x / denom) - _REF_U)
        v = 13 * l * ((9 * y / denom) - _REF_V)
    return [l, u, v]


def _luv_to_xyz(luv):
    l, u, v = luv
    if l == 0:
        return [0.0, 0.0, 0.0]
    var_u = u / (13 * l) + _REF_U
    var_v = v / (13 * l) + _REF_V
    y = ((l + 16) / 116) ** 3 if l > 8 else l / _KAPPA
    x = -(9 * y * var_u) / ((var_u - 4) * var_v - var_u * var_v)
    z = (9 * y - 15 * var_v * y - var_v * x) / (3 * var_v)
    return [x, y, z]


def _luv_to_lch(luv):
    l, u, v = luv
    c = math.sqrt(u * u + v * v)
    if c < 1e-8:
        h = 0.0
    else:
        h = math.degrees(math.atan2(v, u))
        if h < 0:
            h += 360.0
    return [l, c, h]


def _lch_to_luv(lch):
    l, c, h = lch
    radians = math.radians(h)
    return [l, math.cos(radians) * c, math.sin(radians) * c]


def _get_bounds(l_value):
    sub1 = ((l_value + 16) ** 3) / 1560896
    sub2 = sub1 if sub1 > _EPSILON else l_value / _KAPPA
    for c in range(3):
        m1, m2, m3 = _M[c]
        for t in range(2):
            top1 = (284517 * m1 - 94839 * m3) * sub2
            top2 = (
                (838422 * m3 + 769860 * m2 + 731718 * m1) * l_value * sub2
                - 769860 * t * l_value
            )
            bottom = (632260 * m3 - 126452 * m2) * sub2 + 126452 * t
            yield top1 / bottom, top2 / bottom


def _max_chroma(l_value, hue):
    radians = math.radians(hue)
    lengths = []
    for slope, intercept in _get_bounds(l_value):
        length = intercept / (math.sin(radians) - slope * math.cos(radians))
        if length >= 0:
            lengths.append(length)
    return min(lengths)


def _husl_to_rgb(husl):
    hue, sat, l_value = husl
    if l_value > 99.9999999:
        lch = [100.0, 0.0, hue]
    elif l_value < 0.00000001:
        lch = [0.0, 0.0, hue]
    else:
        chroma = _max_chroma(l_value, hue) / 100 * sat
        lch = [l_value, chroma, hue]
    return _xyz_to_rgb(_luv_to_xyz(_lch_to_luv(lch)))


def _rgb_to_husl(rgb):
    l, c, h = _luv_to_lch(_xyz_to_luv(_rgb_to_xyz(rgb)))
    if l > 99.9999999 or l < 0.00000001:
        sat = 0.0
    else:
        sat = c / _max_chroma(l, h) * 100
    return [h, sat, l]


def _blend_palette(colors, n_colors):
    colors = np.asarray(colors, dtype=float)
    t = np.linspace(0.0, 1.0, n_colors)
    return colors[0] + (colors[1] - colors[0]) * t[:, None]


def _seaborn_diverging_cmap(h_neg=300, h_pos=145, s=90, l=80, sep=30):
    # Equivalent to seaborn.diverging_palette(..., center="dark", as_cmap=True).
    def dark_ramp(color_husl, n_colors, reverse=False):
        rgb = _husl_to_rgb(color_husl)
        hue, sat, _ = _rgb_to_husl(rgb)
        gray = _husl_to_rgb((hue, 0.15 * sat, 15))
        colors = [rgb, gray] if reverse else [gray, rgb]
        return _blend_palette(colors, n_colors)

    n_half = int(128 - (sep // 2))
    neg = dark_ramp((h_neg, s, l), n_half, reverse=True)
    pos = dark_ramp((h_pos, s, l), n_half, reverse=False)
    mid = np.full((sep, 3), 0.133)
    palette = np.concatenate([neg, mid, pos])
    return matplotlib.colors.ListedColormap(palette, name="diverging")


def compute_similarity_matrix(top_pdb, traj_xtc, n_frames=10):
    """Compute the frame-by-frame Tanimoto similarity matrix."""
    definition = plf.Fingerprint()
    universe = mda.Universe(str(top_pdb), str(traj_xtc))

    small_protein = universe.select_atoms("resid 119:152")
    large_protein = universe.select_atoms(
        "protein and not group peptide", peptide=small_protein
    )

    # n_jobs=1 keeps execution serial, which also works in restricted sandboxes.
    definition.run(
        universe.trajectory[:n_frames],
        small_protein,
        large_protein,
        n_jobs=1,
    )
    fingerprint_df = definition.to_dataframe()
    bitvectors = definition.to_bitvectors()

    values = []
    for bitvector in bitvectors:
        values.append(DataStructs.BulkTanimotoSimilarity(bitvector, bitvectors))
    return pd.DataFrame(
        values, index=fingerprint_df.index, columns=fingerprint_df.index
    )


def plot_similarity_heatmap(similarity_matrix, output_path):
    """Render the similarity matrix in a seaborn-style square heatmap."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(6, 6), dpi=200)
    ax = fig.add_axes([150 / 1200, 222 / 1200, 744 / 1200, 744 / 1200])
    cax = fig.add_axes([941 / 1200, 132 / 1200, 46 / 1200, 924 / 1200])

    cmap = _seaborn_diverging_cmap()
    image = ax.imshow(
        similarity_matrix.to_numpy(),
        cmap=cmap,
        vmin=0,
        vmax=1,
        interpolation="nearest",
        aspect="auto",
    )

    n_rows, n_cols = similarity_matrix.shape
    x_indices = np.arange(0, n_cols, 5)
    y_indices = np.arange(0, n_rows, 5)
    ax.set_xticks(x_indices)
    ax.set_xticklabels(
        [str(similarity_matrix.columns[i]) for i in x_indices]
    )
    ax.set_yticks(y_indices)
    ax.set_yticklabels([str(similarity_matrix.index[i]) for i in y_indices])
    ax.set_xlabel(similarity_matrix.columns.name or "")
    ax.set_ylabel(similarity_matrix.index.name or "")

    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(
        axis="both",
        which="major",
        direction="out",
        length=3.5,
        width=0.8,
        top=False,
        right=False,
    )

    colorbar = fig.colorbar(
        image,
        cax=cax,
        ticks=np.linspace(0.0, 1.0, 6),
        format=matplotlib.ticker.FormatStrFormatter("%.1f"),
    )
    colorbar.outline.set_visible(False)
    colorbar.ax.tick_params(
        which="major", direction="out", length=3.5, width=0.8
    )

    fig.savefig(output_path)
    plt.close(fig)


def main():
    base_dir = Path(__file__).resolve().parent
    dataset_dir = base_dir / "benchmark" / "datasets" / "protein_protein"
    output_path = (
        base_dir / "pred_results" / "protein_protein_similarity_pred.png"
    )

    similarity_matrix = compute_similarity_matrix(
        dataset_dir / "top.pdb",
        dataset_dir / "traj.xtc",
        n_frames=10,
    )
    plot_similarity_heatmap(similarity_matrix, output_path)


if __name__ == "__main__":
    main()
