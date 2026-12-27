"""Compute and plot the leading EOF of DJF 500-hPa geopotential height.

The input file contains winter (DJF) seasonal-mean geopotential height on the
500 hPa pressure surface over the Euro-Atlantic sector.  A standard,
area-weighted EOF analysis is performed on the temporal anomalies.  The first
EOF is shown as a regression map in geopotential metres per standard deviation
of the corresponding principal component.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from scipy.io import netcdf_file

DATA_FILE = Path("benchmark/datasets/EOF_standard/hgt_djf.nc")
OUTPUT_FILE = Path("pred_results/EOF_standard.png")


def load_field(path: Path):
    """Read 500 hPa geopotential height and coordinates from the NetCDF file."""
    with netcdf_file(path, "r", mmap=False) as nc:
        lat = np.asarray(nc.variables["latitude"][:], dtype=float)
        lon = np.asarray(nc.variables["longitude"][:], dtype=float)
        pressure = np.asarray(nc.variables["pressure"][:], dtype=float)
        z = np.ma.filled(nc.variables["z"][:], np.nan).astype(float)

    # Select the 500 hPa level (the file contains just this one pressure level).
    level_index = int(np.argmin(np.abs(pressure - 500.0)))
    field = z[:, level_index, :, :]  # (time, latitude, longitude)

    if np.isnan(field).any():
        time_mean = np.nanmean(field, axis=0, keepdims=True)
        field = np.where(np.isnan(field), time_mean, field)

    return lat, lon, field


def leading_eof(lat, field):
    """Return the variance fraction and regression map of the first EOF."""
    # Remove the climatological seasonal-mean field at each grid point.
    anomalies = field - field.mean(axis=0, keepdims=True)

    # Area weighting for a regular latitude-longitude grid.
    weights = np.sqrt(np.maximum(np.cos(np.deg2rad(lat)), 0.0))
    weighted = anomalies * weights[None, :, None]
    data_matrix = weighted.reshape(weighted.shape[0], -1)

    # SVD of the anomaly matrix gives principal components and EOF patterns.
    u, singular_values, vt = np.linalg.svd(data_matrix, full_matrices=False)
    variance_fraction = singular_values**2 / np.sum(singular_values**2)
    first_variance = variance_fraction[0]

    # Unweight the EOF pattern and scale it as a regression map: the
    # geopotential-height anomaly associated with one standard deviation of
    # the first principal component.
    safe_weights = np.maximum(weights, 1e-12)
    eof_pattern = vt[0].reshape(field.shape[1:]) / safe_weights[:, None]
    pc_std = singular_values[0] / np.sqrt(field.shape[0] - 1)
    regression_map = eof_pattern * pc_std

    return first_variance, regression_map


def plot_eof(lat, lon, regression_map, variance_fraction, output_path: Path):
    """Plot the leading EOF as a filled contour map and save the figure."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    vmax = np.ceil(np.max(np.abs(regression_map)) / 10.0) * 10.0
    levels = np.linspace(-vmax, vmax, 15)

    fig, ax = plt.subplots(figsize=(10.5, 6.2), constrained_layout=True)

    filled = ax.contourf(
        lon,
        lat,
        regression_map,
        levels=levels,
        cmap="RdBu_r",
        extend="both",
    )
    ax.contour(
        lon,
        lat,
        regression_map,
        levels=levels,
        colors="k",
        linewidths=0.25,
        alpha=0.25,
    )
    ax.contour(
        lon,
        lat,
        regression_map,
        levels=[0.0],
        colors="k",
        linewidths=1.1,
    )

    ax.set_xlim(lon.min(), lon.max())
    ax.set_ylim(lat.min(), lat.max())
    ax.set_xticks(np.arange(-80, 41, 20))
    ax.set_yticks(np.arange(20, 91, 10))
    ax.set_xlabel("Longitude (°E)")
    ax.set_ylabel("Latitude (°N)")
    ax.grid(True, linestyle=":", linewidth=0.6, color="grey", alpha=0.65)

    cbar = fig.colorbar(filled, ax=ax, orientation="vertical", pad=0.02, shrink=0.92)
    cbar.set_label("Geopotential height anomaly (gpm per std of PC1)")

    ax.set_title(
        "Leading EOF of 500 hPa Geopotential Height (DJF, Euro-Atlantic Sector)\n"
        f"Area-weighted EOF1 — {variance_fraction * 100:.1f}% of variance explained",
        fontsize=13,
    )

    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main():
    lat, lon, field = load_field(DATA_FILE)
    variance_fraction, regression_map = leading_eof(lat, field)
    plot_eof(lat, lon, regression_map, variance_fraction, OUTPUT_FILE)
    print(f"Saved leading EOF figure to {OUTPUT_FILE}")
    print(f"Variance explained by EOF1: {variance_fraction * 100:.2f}%")


if __name__ == "__main__":
    main()
