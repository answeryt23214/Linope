#!/usr/bin/env python3
"""Plot five-year consecutive temperature exceedances over North America.

For every grid cell, the program counts how many five-year windows in the
240-year record have all five annual-mean temperatures strictly above 280 K.
The resulting counts are plotted on a latitude-longitude map and saved to
``pred_results/temperature_statistic_vis.png``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MultipleLocator


THRESHOLD_K = 280.0
CONSECUTIVE_YEARS = 5


def _import_h5py():
    """Import h5py, also checking a local uv cache as a last-resort fallback."""
    try:
        import h5py

        return h5py
    except ModuleNotFoundError:
        cache_root = Path.home() / "AppData" / "Local" / "uv" / "cache" / "archive-v0"
        if cache_root.is_dir():
            for package_dir in sorted(cache_root.glob("*/h5py")):
                candidate = str(package_dir.parent)
                sys.path.insert(0, candidate)
                try:
                    import h5py

                    return h5py
                except ModuleNotFoundError:
                    sys.path.pop(0)
        raise


def load_temperature(data_path: Path):
    """Load annual temperature, latitude, and longitude from the NetCDF file."""
    try:
        import xarray as xr

        with xr.open_dataset(data_path) as ds:
            var_name = next(
                name
                for name in ("air_temperature", "temperature", "tas", "t2m")
                if name in ds.data_vars
            )
            da = ds[var_name]
            time_dim = next(
                dim for dim in da.dims if dim.lower() in {"time", "year", "years"}
            )
            lat_dim = next(
                dim for dim in da.dims if dim.lower() in {"latitude", "lat", "y"}
            )
            lon_dim = next(
                dim for dim in da.dims if dim.lower() in {"longitude", "lon", "x"}
            )
            da = da.transpose(time_dim, lat_dim, lon_dim)
            temperature = np.asarray(da.values, dtype=np.float64)
            latitude = np.asarray(ds[lat_dim].values, dtype=np.float64)
            longitude = np.asarray(ds[lon_dim].values, dtype=np.float64)
    except ModuleNotFoundError:
        h5py = _import_h5py()
        with h5py.File(data_path, "r") as ds:
            var_name = next(
                name
                for name in ("air_temperature", "temperature", "tas", "t2m")
                if name in ds
            )
            temperature = np.asarray(ds[var_name][...], dtype=np.float64)
            latitude = np.asarray(ds["latitude"][...], dtype=np.float64)
            longitude = np.asarray(ds["longitude"][...], dtype=np.float64)

    # Normalise coordinate orientation for plotting.
    if latitude[0] > latitude[-1]:
        latitude = latitude[::-1]
        temperature = temperature[:, ::-1, :]
    if longitude[0] > longitude[-1]:
        longitude = longitude[::-1]
        temperature = temperature[:, :, ::-1]

    # Keep longitudes in the familiar [-180, 180] range for North America.
    longitude = np.where(longitude > 180.0, longitude - 360.0, longitude)
    if longitude[0] > longitude[-1]:
        longitude = longitude[::-1]
        temperature = temperature[:, :, ::-1]

    return temperature, latitude, longitude


def count_consecutive_exceedances(
    temperature: np.ndarray,
    threshold: float = THRESHOLD_K,
    window: int = CONSECUTIVE_YEARS,
) -> np.ndarray:
    """Count five-year windows whose years all exceed the temperature threshold."""
    if temperature.ndim != 3:
        raise ValueError(f"Expected a (time, lat, lon) array, got shape {temperature.shape}")
    if temperature.shape[0] < window:
        return np.zeros(temperature.shape[1:], dtype=np.int32)

    exceeds = temperature > threshold
    windows = np.lib.stride_tricks.sliding_window_view(exceeds, window, axis=0)
    all_exceed = windows.all(axis=-1)
    return all_exceed.sum(axis=0, dtype=np.int32)


def make_figure(
    counts: np.ndarray,
    latitude: np.ndarray,
    longitude: np.ndarray,
    output_path: Path,
) -> None:
    """Create and save the North America occurrence-count map."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(10.2, 6.4), dpi=200, constrained_layout=True)
    mesh = ax.pcolormesh(
        longitude,
        latitude,
        counts,
        shading="nearest",
        cmap="YlOrRd",
        vmin=0,
        vmax=max(int(counts.max()), 1),
    )

    cbar = fig.colorbar(mesh, ax=ax, pad=0.025, shrink=0.92)
    cbar.set_label(
        f"Number of {CONSECUTIVE_YEARS}-year windows with T > {THRESHOLD_K:.0f} K",
        fontsize=10.5,
        labelpad=9,
    )
    cbar.ax.tick_params(labelsize=9)

    ax.set_title(
        "Five-Year Consecutive Temperature Exceedances over North America",
        fontsize=14,
        fontweight="bold",
        pad=22,
    )
    ax.text(
        0.5,
        1.008,
        "240 years of annual mean surface temperature  |  threshold: 280 K",
        transform=ax.transAxes,
        ha="center",
        va="bottom",
        fontsize=9.5,
        color="#444444",
    )

    ax.set_xlabel("Longitude (°E)", fontsize=10.5)
    ax.set_ylabel("Latitude (°N)", fontsize=10.5)
    ax.set_xlim(longitude.min(), longitude.max())
    ax.set_ylim(latitude.min(), latitude.max())
    ax.xaxis.set_major_locator(MultipleLocator(15))
    ax.yaxis.set_major_locator(MultipleLocator(10))
    ax.tick_params(axis="both", labelsize=9)
    ax.grid(True, linestyle=":", linewidth=0.6, color="white", alpha=0.55)

    for spine in ax.spines.values():
        spine.set_linewidth(0.9)
        spine.set_color("#333333")

    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    workspace = Path(__file__).resolve().parent
    data_path = (
        workspace
        / "benchmark"
        / "datasets"
        / "temperature_statistic"
        / "E1_north_america.nc"
    )
    output_path = workspace / "pred_results" / "temperature_statistic_vis.png"

    if not data_path.is_file():
        raise FileNotFoundError(f"Dataset not found: {data_path}")

    temperature, latitude, longitude = load_temperature(data_path)
    counts = count_consecutive_exceedances(temperature)
    make_figure(counts, latitude, longitude, output_path)

    print(f"Saved figure to: {output_path}")
    print(
        f"Count range: {counts.min()}–{counts.max()}; "
        f"grid cells with at least one occurrence: {(counts > 0).sum()}/{counts.size}"
    )


if __name__ == "__main__":
    main()
