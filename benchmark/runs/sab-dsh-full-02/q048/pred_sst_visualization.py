#!/usr/bin/env python3
"""Compute and plot the leading EOF of winter Pacific SST anomalies.

The input file contains NDJFM (winter) mean sea surface temperature
anomalies on a regular latitude-longitude grid.  The leading empirical
orthogonal function (EOF) is obtained from an area-weighted SVD of the
time-centered anomaly field.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from scipy.io import netcdf_file


def load_sst_data(path):
    """Load SST anomalies and their coordinates from the NetCDF file."""
    nc = netcdf_file(str(path), "r", mmap=False)
    try:
        sst = np.array(nc.variables["sst"].data, dtype=np.float64)
        lat = np.array(nc.variables["latitude"].data, dtype=np.float64)
        lon = np.array(nc.variables["longitude"].data, dtype=np.float64)
    finally:
        nc.close()
    return sst, lat, lon


def leading_eof(field, lat):
    """Return the leading area-weighted EOF pattern and variance fraction.

    The returned pattern is expressed as the covariance between the
    normalized leading principal component and the original anomaly field,
    so it has the same physical units as the input field.
    """
    n_time, n_lat, n_lon = field.shape

    # Treat very large values / non-finite values as missing (land) data.
    valid = np.isfinite(field) & (np.abs(field) < 1.0e19)
    ocean_mask = np.all(valid, axis=0)
    if not np.any(ocean_mask):
        raise ValueError("No valid ocean grid points were found in the data.")

    # Center each grid point in time and area-weight by sqrt(cos(latitude))
    # before carrying out the SVD.
    x = field[:, ocean_mask]
    x = x - x.mean(axis=0, keepdims=True)
    lat_per_point = np.repeat(lat, ocean_mask.sum(axis=1))
    weights = np.sqrt(np.cos(np.deg2rad(lat_per_point)))
    xw = x * weights[np.newaxis, :]

    _, singular_values, vt = np.linalg.svd(xw, full_matrices=False)
    variance_fraction = singular_values**2 / np.sum(singular_values**2)

    # EOF pattern in original anomaly units (ddof=0, matching common EOF
    # conventions).  Divide out the area weights used for the SVD.
    ddof = 0
    pattern = (vt[0] / weights) * singular_values[0] / np.sqrt(n_time - ddof)

    # Choose a deterministic sign: the largest-magnitude loading is positive.
    if pattern[np.argmax(np.abs(pattern))] < 0:
        pattern = -pattern

    eof_map = np.full((n_lat, n_lon), np.nan, dtype=np.float64)
    eof_map[ocean_mask] = pattern
    return eof_map, ocean_mask, float(variance_fraction[0])


def plot_eof(eof_map, ocean_mask, lat, lon, variance_fraction, output_path):
    """Plot the leading EOF on a latitude-longitude map."""
    # Cell edges for drawing the land mask / coastline boundary.
    dlat = np.median(np.diff(lat))
    dlon = np.median(np.diff(lon))
    lat_edges = np.concatenate(([lat[0] - dlat / 2], lat + dlat / 2))
    lon_edges = np.concatenate(([lon[0] - dlon / 2], lon + dlon / 2))
    land_mask = ~ocean_mask

    fig, ax = plt.subplots(figsize=(10.2, 5.9), dpi=200)

    max_abs = float(np.nanmax(np.abs(eof_map)))
    vmax = np.ceil(max_abs * 10.0) / 10.0
    levels = np.linspace(-vmax, vmax, 25)

    cf = ax.contourf(
        lon,
        lat,
        eof_map,
        levels=levels,
        cmap="RdBu_r",
        antialiased=True,
        zorder=2,
    )
    ax.contour(
        lon,
        lat,
        eof_map,
        levels=[0.0],
        colors="k",
        linewidths=0.7,
        zorder=3,
    )

    # Fill land grid cells in light gray and outline the coast.
    ax.pcolormesh(
        lon_edges,
        lat_edges,
        np.ma.masked_where(~land_mask, land_mask.astype(float)),
        cmap=ListedColormap(["#e9e9e9"]),
        shading="flat",
        zorder=4,
    )
    if np.any(land_mask):
        ax.contour(
            lon_edges[:-1] + dlon / 2,
            lat_edges[:-1] + dlat / 2,
            land_mask.astype(float),
            levels=[0.5],
            colors="#666666",
            linewidths=0.45,
            zorder=5,
        )

    ax.set_xlim(lon_edges[0], lon_edges[-1])
    ax.set_ylim(lat_edges[0], lat_edges[-1])
    ax.set_xticks(np.arange(120, 261, 20))
    ax.set_yticks(np.arange(-20, 61, 20))
    ax.set_xlabel("Longitude (°E)", fontsize=11)
    ax.set_ylabel("Latitude (°N)", fontsize=11)
    ax.set_title(
        "Leading EOF of Winter (NDJFM) SST Anomalies in the Central and Northern Pacific\n"
        f"Area-weighted EOF 1 — {variance_fraction * 100.0:.1f}% of variance explained",
        fontsize=12.5,
        pad=10,
    )
    ax.grid(True, color="0.75", linewidth=0.35, linestyle=":", alpha=0.55, zorder=1)

    cbar = fig.colorbar(cf, ax=ax, orientation="vertical", pad=0.02, fraction=0.035)
    cbar.set_label("SST anomaly amplitude (°C)", fontsize=10.5)
    cbar.ax.tick_params(labelsize=9)

    fig.tight_layout()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)


def main():
    project_root = Path(__file__).resolve().parent
    dataset = (
        project_root
        / "benchmark"
        / "datasets"
        / "sea_surface_temperature"
        / "sst_anom.nc"
    )
    output_path = project_root / "pred_results" / "sst_visualization_pred.png"

    sst, lat, lon = load_sst_data(dataset)
    eof_map, ocean_mask, variance_fraction = leading_eof(sst, lat)
    plot_eof(eof_map, ocean_mask, lat, lon, variance_fraction, output_path)

    print(
        f"Leading EOF computed: variance explained = {variance_fraction * 100:.2f}%, "
        f"pattern range = [{np.nanmin(eof_map):.3f}, {np.nanmax(eof_map):.3f}] °C"
    )
    print(f"Saved figure to {output_path}")


if __name__ == "__main__":
    main()
