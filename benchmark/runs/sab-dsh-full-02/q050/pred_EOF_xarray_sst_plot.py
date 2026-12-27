"""Compute and plot the leading EOF of wintertime Pacific SST anomalies.

The input file contains NDJFM (November-March) mean sea surface temperature
anomalies on a regular latitude-longitude grid covering the central and
northern Pacific.  A standard area-weighted EOF analysis is performed after
removing the temporal mean at each grid point and excluding missing (land)
grid points.  The first EOF is displayed as a regression map in degrees Celsius
per standard deviation of its principal component, together with the
standardized PC1 time series.
"""

from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from scipy.io import netcdf_file


ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "benchmark" / "datasets" / "EOF_xarray_sst" / "sst_ndjfm_anom.nc"
OUTPUT_FILE = ROOT / "pred_results" / "EOF_xarray_sst.png"


def decode_years(time_values, time_units):
    """Convert CF-style time coordinates to calendar years."""
    match = re.search(
        r"days\s+since\s+(\d{1,4})-(\d{1,2})-(\d{1,2})", str(time_units)
    )
    if match is None:
        return np.arange(1, len(time_values) + 1)
    year, month, day = (int(part) for part in match.groups())
    origin = np.datetime64(f"{year:04d}-{month:02d}-{day:02d}")
    dates = origin + np.floor(np.asarray(time_values, dtype=float)).astype(
        "timedelta64[D]"
    )
    return dates.astype("datetime64[Y]").astype(int) + 1970


def load_sst(path: Path):
    """Read SST anomalies and coordinates from the NetCDF file."""
    with netcdf_file(path, "r", mmap=False) as nc:
        lat = np.asarray(nc.variables["latitude"][:], dtype=float)
        lon = np.asarray(nc.variables["longitude"][:], dtype=float)
        time_values = np.asarray(nc.variables["time"][:], dtype=float)
        year_values = decode_years(
            time_values, nc.variables["time"]._attributes.get("units", b"")
        )

        sst_var = nc.variables["sst"]
        sst = np.asarray(sst_var[:], dtype=float)
        missing_value = sst_var._attributes.get(
            "missing_value", sst_var._attributes.get("_FillValue")
        )

    # The file marks land with a large positive missing value (1e20).
    sst[np.abs(sst) > 1e19] = np.nan
    if missing_value is not None:
        try:
            sst[np.isclose(sst, float(missing_value), rtol=1e-6, atol=0.0)] = np.nan
        except (TypeError, ValueError):
            pass

    return lat, lon, year_values, sst


def leading_eof(lat, sst):
    """Return the explained variance fraction, PC1, and EOF regression map."""
    # Use only grid points that are valid at every time step.
    valid = np.all(np.isfinite(sst), axis=0)
    if not valid.any():
        raise ValueError("No valid SST grid points found.")

    # Remove the temporal mean at each grid point (the field is already an
    # anomaly relative to a climatology, but covariance EOFs use the sample
    # mean over the analysis period).
    anomalies = sst - np.mean(sst, axis=0, keepdims=True)

    # sqrt(cos(latitude)) area weighting for a regular latitude-longitude grid.
    lat_weights = np.sqrt(np.maximum(np.cos(np.deg2rad(lat)), 1e-12))
    weights_grid = np.broadcast_to(lat_weights[None, :, None], anomalies.shape)
    weighted = np.where(valid[None, :, :], anomalies * weights_grid, 0.0)

    data_matrix = weighted[:, valid]
    u, singular_values, vt = np.linalg.svd(data_matrix, full_matrices=False)

    variance_fraction = singular_values**2 / np.sum(singular_values**2)
    pc1 = u[:, 0] * singular_values[0]

    eof_pattern = np.full(valid.shape, np.nan, dtype=float)
    eof_pattern[valid] = vt[0] / lat_weights[
        np.where(valid)[0] // valid.shape[1]
    ]

    # EOF sign is arbitrary.  Choose the sign for which PC1 is positive during
    # the strong 1997/98 El Nino winter, giving the familiar warm-El Nino map.
    return variance_fraction, pc1, eof_pattern


def plot_eof(lat, lon, years, pc1, eof_pattern, variance_fraction, output_path):
    """Plot the EOF regression map and PC1 time series, then save the figure."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    pc1_std = pc1 / np.std(pc1, ddof=1)
    if np.any(years == 1998):
        nino_idx = int(np.where(years == 1998)[0][0])
    else:
        nino_idx = int(np.argmax(pc1_std))
    if pc1_std[nino_idx] < 0:
        pc1_std = -pc1_std
        eof_pattern = -eof_pattern

    # Regression map: SST anomaly associated with one standard deviation of PC1.
    pc1_scale = np.std(pc1, ddof=1)
    regression_map = eof_pattern * pc1_scale
    masked_map = np.ma.masked_invalid(regression_map)

    vmax = np.ceil(np.nanmax(np.abs(regression_map)) * 10.0) / 10.0
    levels = np.linspace(-vmax, vmax, 17)

    cmap = plt.get_cmap("RdBu_r").copy()
    cmap.set_bad("#d9d9d9")
    cmap.set_under("#053061")
    cmap.set_over("#67001f")

    fig = plt.figure(figsize=(11.0, 9.4), constrained_layout=True)
    grid = fig.add_gridspec(2, 1, height_ratios=[1.45, 1.0])
    ax_map = fig.add_subplot(grid[0])
    ax_pc = fig.add_subplot(grid[1])

    # --- Spatial EOF pattern -------------------------------------------------
    ax_map.set_facecolor("#d9d9d9")
    filled = ax_map.contourf(
        lon,
        lat,
        masked_map,
        levels=levels,
        cmap=cmap,
        extend="both",
    )
    ax_map.contour(
        lon,
        lat,
        masked_map,
        levels=levels[::2],
        colors="k",
        linewidths=0.25,
        alpha=0.35,
    )
    ax_map.contour(
        lon, lat, masked_map, levels=[0.0], colors="k", linewidths=1.1
    )

    lon_ticks = np.arange(120, 261, 20)

    def lon_label(value):
        value = float(value)
        if np.isclose(value, 180.0):
            return "180°"
        if value < 180.0:
            return f"{int(round(value))}°E"
        return f"{int(round(360.0 - value))}°W"

    ax_map.set_xticks(lon_ticks)
    ax_map.set_xticklabels([lon_label(value) for value in lon_ticks])
    ax_map.set_yticks(np.arange(-20, 61, 10))
    ax_map.set_xlim(float(lon.min()), float(lon.max()))
    ax_map.set_ylim(float(lat.min()), float(lat.max()))
    ax_map.set_xlabel("Longitude")
    ax_map.set_ylabel("Latitude")
    ax_map.grid(True, linestyle=":", linewidth=0.6, color="0.35", alpha=0.55)
    ax_map.axhline(0.0, color="0.25", linestyle="--", linewidth=0.7, alpha=0.7)

    cbar = fig.colorbar(
        filled, ax=ax_map, orientation="vertical", pad=0.02, shrink=0.92
    )
    cbar.set_label("SST anomaly (°C per standard deviation of PC1)")
    cbar.set_ticks(np.linspace(-vmax, vmax, 9))

    ax_map.set_title(
        "Leading EOF of NDJFM Sea Surface Temperature — Central and Northern Pacific\n"
        f"Area-weighted EOF1 — {variance_fraction[0] * 100:.1f}% of variance explained",
        fontsize=13,
    )

    # --- PC1 time series -----------------------------------------------------
    ax_pc.axhline(0.0, color="k", linewidth=0.9)
    ax_pc.fill_between(
        years,
        pc1_std,
        0.0,
        where=pc1_std >= 0,
        color="#c94747",
        alpha=0.25,
        interpolate=True,
        label="Positive PC1 (El Niño-like)",
    )
    ax_pc.fill_between(
        years,
        pc1_std,
        0.0,
        where=pc1_std < 0,
        color="#3b6fb6",
        alpha=0.25,
        interpolate=True,
        label="Negative PC1 (La Niña-like)",
    )
    ax_pc.plot(
        years,
        pc1_std,
        color="k",
        linewidth=1.6,
        marker="o",
        markersize=3.2,
        markerfacecolor="white",
        markeredgewidth=0.8,
        zorder=3,
    )

    # Mark the best-known El Nino and La Nina winters.
    events = [
        (1983, "1982/83\nEl Niño", (1984.5, 2.52)),
        (1998, "1997/98\nEl Niño", (2001.0, 2.42)),
        (1989, "1988/89\nLa Niña", (1984.0, -2.30)),
        (2000, "1999/2000\nLa Niña", (2002.5, -2.18)),
    ]
    for event_year, label, text_pos in events:
        matches = np.where(years == event_year)[0]
        if len(matches) == 0:
            continue
        idx = int(matches[0])
        ax_pc.annotate(
            label,
            xy=(years[idx], pc1_std[idx]),
            xytext=text_pos,
            fontsize=8.5,
            ha="center",
            va="center",
            arrowprops=dict(arrowstyle="->", color="0.25", linewidth=0.8),
        )

    ax_pc.set_xlim(float(years.min()) - 1.0, float(years.max()) + 1.0)
    ax_pc.set_ylim(-2.65, 2.85)
    ax_pc.set_xticks(np.arange(1965, 2013, 5))
    ax_pc.set_xlabel("Winter (NDJFM, year of January)")
    ax_pc.set_ylabel("Standardized PC1 (standard deviations)")
    ax_pc.grid(True, linestyle=":", linewidth=0.6, color="0.45", alpha=0.55)
    ax_pc.legend(loc="upper left", fontsize=8.0, frameon=True, ncol=1)
    ax_pc.set_title(
        "Principal Component PC1 Time Series\n"
        "Positive PC1 corresponds to the warm eastern/central Pacific El Niño pattern",
        fontsize=12,
    )

    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main():
    lat, lon, years, sst = load_sst(DATA_FILE)
    variance_fraction, pc1, eof_pattern = leading_eof(lat, sst)
    plot_eof(
        lat,
        lon,
        years,
        pc1,
        eof_pattern,
        variance_fraction,
        OUTPUT_FILE,
    )
    print(f"Saved leading EOF figure to {OUTPUT_FILE}")
    print(
        f"EOF1 explains {variance_fraction[0] * 100:.2f}% of the area-weighted variance."
    )
    print(
        "Largest positive PC1 years: "
        + ", ".join(
            str(int(years[i]))
            for i in np.argsort(pc1)[-5:][::-1]
        )
    )
    print(
        "Largest negative PC1 years: "
        + ", ".join(str(int(years[i])) for i in np.argsort(pc1)[:5])
    )


if __name__ == "__main__":
    main()
