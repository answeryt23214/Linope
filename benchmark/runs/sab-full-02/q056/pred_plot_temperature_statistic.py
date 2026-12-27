#!/usr/bin/env python
"""
Occurrences of 5 consecutive years with annual mean surface temperature > 280 K
===============================================================================

Input data
    benchmark/datasets/temperature_statistic/E1_north_america.nc
    North America, 240 years of annual-mean surface air temperature (K),
    grid 37 (lat) x 49 (lon), calendar 360_day, annual steps.

Analysis
    1. Build the exceedance mask  B(t, y, x) = T(t, y, x) > 280 K.
    2. A "5 consecutive year occurrence" is a 5-year sliding window
       [t, t+1, t+2, t+3, t+4] in which every year exceeds 280 K:
           W(t, y, x) = AND_{k=0..4} B(t+k, y, x),  t = 0 .. n_year-5
    3. Number of occurrences per grid cell   = sum_t W(t, y, x)
       Number of occurrences per ending year = sum_{y,x} W(t, y, x)
    (maximal runs of >= 5 consecutive exceedance years are counted as well)

Output figure
    pred_results/temperature_statistic_vis.png

The module only needs numpy + matplotlib (h5py / netCDF4 / xarray are used
opportunistically to read the NetCDF file, whichever is installed).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm
from matplotlib.gridspec import GridSpec

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
THRESHOLD_K = 280.0       # temperature threshold (Kelvin)
RUN_LENGTH = 5            # number of consecutive years required
VAR_NAME = "air_temperature"

ROOT = Path(__file__).resolve().parent
DATA_FILE = ROOT / "benchmark" / "datasets" / "temperature_statistic" / "E1_north_america.nc"
OUT_DIR = ROOT / "pred_results"
OUT_FILE = OUT_DIR / "temperature_statistic_vis.png"


# --------------------------------------------------------------------------- #
# Data loading (xarray -> netCDF4 -> h5py, whichever is available)
# --------------------------------------------------------------------------- #
def _decode(value):
    """Decode bytes returned by h5py into str."""
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8", errors="ignore")
    if isinstance(value, np.ndarray) and value.shape == ():
        return _decode(value[()])
    return value


def load_temperature(nc_path):
    """Return (temperature[n_time, n_lat, n_lon] in K, lat, lon, time, units, calendar)."""
    nc_path = str(nc_path)

    # --- option 1: xarray -------------------------------------------------- #
    try:
        import xarray as xr

        with xr.open_dataset(nc_path) as ds:
            da = ds[VAR_NAME]
            temp = np.asarray(da.values, dtype=np.float64)
            lat = np.asarray(ds["latitude"].values, dtype=np.float64)
            lon = np.asarray(ds["longitude"].values, dtype=np.float64)
            time = np.asarray(ds["time"].values, dtype=np.float64)
            units = str(ds["time"].attrs.get("units", "hours since 1970-01-01 00:00:00"))
            calendar = str(ds["time"].attrs.get("calendar", "standard"))
        return temp, lat, lon, time, units, calendar
    except Exception:
        pass

    # --- option 2: netCDF4 ------------------------------------------------- #
    try:
        import netCDF4

        with netCDF4.Dataset(nc_path) as ds:
            var = ds.variables[VAR_NAME]
            temp = np.asarray(var[:], dtype=np.float64)
            lat = np.asarray(ds.variables["latitude"][:], dtype=np.float64)
            lon = np.asarray(ds.variables["longitude"][:], dtype=np.float64)
            tvar = ds.variables["time"]
            time = np.asarray(tvar[:], dtype=np.float64)
            units = str(getattr(tvar, "units", "hours since 1970-01-01 00:00:00"))
            calendar = str(getattr(tvar, "calendar", "standard"))
        return temp, lat, lon, time, units, calendar
    except Exception:
        pass

    # --- option 3: h5py (NetCDF4 / HDF5 files) ----------------------------- #
    import h5py

    with h5py.File(nc_path, "r") as f:
        temp = np.asarray(f[VAR_NAME][:], dtype=np.float64)
        lat = np.asarray(f["latitude"][:], dtype=np.float64)
        lon = np.asarray(f["longitude"][:], dtype=np.float64)
        time = np.asarray(f["time"][:], dtype=np.float64)
        units = _decode(f["time"].attrs.get("units", "hours since 1970-01-01 00:00:00")).strip()
        calendar = _decode(f["time"].attrs.get("calendar", "standard")).strip()

    return temp, lat, lon, time, units, calendar


def time_to_year(time_values, units, calendar):
    """Convert CF time values to integer calendar years (rounded to nearest)."""
    unit_scale = {
        "seconds": 1.0 / 86400.0,
        "minutes": 1.0 / 1440.0,
        "hours": 1.0 / 24.0,
        "days": 1.0,
    }
    if "since" in units:
        unit_str, ref_str = units.split("since", 1)
        unit = unit_str.strip().lower()
        ref_year = int(ref_str.strip().split("-")[0])
    else:
        unit, ref_year = "days", 0
    days = time_values * unit_scale.get(unit, 1.0)
    year_length = 360.0 if "360" in str(calendar) else 365.2425
    return np.floor(ref_year + days / year_length + 0.5).astype(int)


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
def consecutive_windows(mask, length=RUN_LENGTH):
    """Boolean array of sliding windows of `length` years that are entirely True.

    mask : bool array (n_time, ...)  ->  result (n_time - length + 1, ...)
    """
    n_time = mask.shape[0]
    windows = np.ones((n_time - length + 1,) + mask.shape[1:], dtype=bool)
    for k in range(length):
        windows &= mask[k: n_time - length + 1 + k]
    return windows


def count_maximal_events(mask_1d, min_length=RUN_LENGTH):
    """Return (number of maximal True runs with length >= min_length, longest run)."""
    padded = np.concatenate(([False], mask_1d, [False]))
    changes = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(changes == 1)
    ends = np.flatnonzero(changes == -1)
    lengths = ends - starts
    events = lengths[lengths >= min_length]
    if events.size == 0:
        return 0, 0
    return int(events.size), int(events.max())


def make_bins(vmax, max_possible):
    """Discrete colour bins for the per-cell occurrence count."""
    if vmax > 12:
        edges = [-0.5, 0.5, 4.5, 19.5, 59.5, 119.5, 179.5, 235.5, vmax + 0.5]
        edges = sorted(set(e for e in edges if e <= vmax + 0.4) | {vmax + 0.5})
    else:
        edges = list(np.arange(-0.5, vmax + 1.6, 1.0))
    labels = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        a, b = int(np.ceil(lo)), int(np.floor(hi))
        lab = f"{a}" if a == b else f"{a}-{b}"
        if a <= max_possible <= b:
            lab += " (all)"
        labels.append(lab)
    return edges, labels


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"Dataset not found: {DATA_FILE}")

    temp, lat, lon, time, units, calendar = load_temperature(DATA_FILE)
    if temp.ndim != 3:
        raise ValueError(f"Unexpected air_temperature shape: {temp.shape}")

    years = time_to_year(time, units, calendar)
    n_year, n_lat, n_lon = temp.shape
    n_windows_per_cell = n_year - RUN_LENGTH + 1

    print(f"Dataset  : {DATA_FILE}")
    print(f"Variable : {VAR_NAME}  shape={temp.shape}  units=K")
    print(f"Years    : {years[0]}-{years[-1]}  ({n_year} annual values, "
          f"time units: '{units}', calendar: {calendar})")
    print(f"Grid     : lat {lat.min():.2f}..{lat.max():.2f} N, "
          f"lon {lon.min():.2f}..{lon.max():.2f} E  ({n_lat} x {n_lon} cells)")
    print(f"T range  : {np.nanmin(temp):.2f} .. {np.nanmax(temp):.2f} K "
          f"(domain-mean {np.nanmean(temp):.2f} K)")

    # ---- 1) exceedance mask and 5-consecutive-year windows ---------------- #
    mask = temp > THRESHOLD_K
    windows = consecutive_windows(mask, RUN_LENGTH)          # (n_year-4, lat, lon)
    per_cell = windows.sum(axis=0).astype(int)               # occurrences per grid cell
    per_year = windows.sum(axis=(1, 2)).astype(int)          # occurrences ending in a year
    end_years = years[RUN_LENGTH - 1:]

    total_windows = int(windows.sum())
    cells_with_occurrence = int((per_cell > 0).sum())
    total_events, longest_event = 0, 0
    for i in range(n_lat):
        for j in range(n_lon):
            n_ev, longest = count_maximal_events(mask[:, i, j], RUN_LENGTH)
            total_events += n_ev
            longest_event = max(longest_event, longest)

    domain_mean = temp.mean(axis=(1, 2))

    print()
    print(f"Threshold: T > {THRESHOLD_K:.0f} K for {RUN_LENGTH} consecutive years "
          f"({n_windows_per_cell} possible 5-year windows per grid cell)")
    print(f"Total 5-year occurrences (all cells)   : {total_windows}")
    print(f"Grid cells with >= 1 occurrence        : {cells_with_occurrence} "
          f"of {n_lat * n_lon} ({100.0 * cells_with_occurrence / (n_lat * n_lon):.1f}%)")
    print(f"Occurrences per grid cell              : min={per_cell.min()}  "
          f"max={per_cell.max()}  mean={per_cell.mean():.1f}")
    print(f"Distinct 5+ year events (maximal runs) : {total_events}")
    print(f"Longest exceedance run                 : {longest_event} years")
    print(f"Occurrences per ending year            : min={per_year.min()}  "
          f"max={per_year.max()}  mean={per_year.mean():.1f}")
    print(f"Domain-mean annual temperature         : {domain_mean.min():.2f} .. "
          f"{domain_mean.max():.2f} K  (always > {THRESHOLD_K:.0f} K: "
          f"{bool((domain_mean > THRESHOLD_K).all())})")

    # ---- 2) figure --------------------------------------------------------- #
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    lon_plot = np.where(lon > 180.0, lon - 360.0, lon)
    lon_order = np.argsort(lon_plot)
    lon_plot = lon_plot[lon_order]
    per_cell_plot = per_cell[:, lon_order]
    if lat[0] > lat[-1]:                     # ensure increasing latitude
        lat_plot = lat[::-1]
        per_cell_plot = per_cell_plot[::-1, :]
    else:
        lat_plot = lat

    plt.rcParams.update({
        "font.size": 11,
        "axes.titlesize": 13,
        "axes.labelsize": 12,
        "figure.dpi": 130,
    })

    fig = plt.figure(figsize=(15, 10.5))
    gs = GridSpec(2, 2, figure=fig, height_ratios=[1.35, 1.0],
                  hspace=0.34, wspace=0.22, left=0.07, right=0.965,
                  top=0.905, bottom=0.07)

    # --- panel (a): map of occurrences per grid cell ------------------------ #
    ax_map = fig.add_subplot(gs[0, :])
    vmax = max(int(per_cell.max()), 1)
    edges, bin_labels = make_bins(vmax, n_windows_per_cell)
    cmap = plt.get_cmap("YlOrRd", len(edges) - 1)
    norm = BoundaryNorm(edges, cmap.N)
    mesh = ax_map.pcolormesh(lon_plot, lat_plot, per_cell_plot,
                             cmap=cmap, norm=norm, shading="nearest")
    centers = 0.5 * (np.asarray(edges[:-1]) + np.asarray(edges[1:]))
    cbar = fig.colorbar(mesh, ax=ax_map, pad=0.015, fraction=0.028, ticks=centers)
    cbar.ax.set_yticklabels(bin_labels)
    cbar.ax.tick_params(labelsize=9)
    cbar.set_label(f"Occurrences of {RUN_LENGTH} consecutive years\n"
                   f"with T > {THRESHOLD_K:.0f} K (per grid cell)")
    ax_map.set_xlabel("Longitude (degrees east; 225-315 E shown as -135..-45)")
    ax_map.set_ylabel("Latitude (degrees north)")
    ax_map.set_title(
        f"(a) Occurrences of {RUN_LENGTH} consecutive years with T > {THRESHOLD_K:.0f} K "
        f"per grid cell ({years[0]}-{years[-1]}, {n_year} years)",
        pad=10)
    ax_map.set_xticks(np.arange(-135, -44, 15))
    ax_map.set_yticks(np.arange(15, 61, 5))
    ax_map.grid(True, color="0.8", linewidth=0.4, linestyle=":")
    ax_map.set_xlim(lon_plot.min(), lon_plot.max())
    ax_map.set_ylim(lat_plot.min(), lat_plot.max())

    summary = (
        f"Threshold: T > {THRESHOLD_K:.0f} K for {RUN_LENGTH} consecutive years\n"
        f"Total 5-year occurrences (all cells): {total_windows:,}\n"
        f"Cells with >= 1 occurrence: {cells_with_occurrence} / {n_lat * n_lon}\n"
        f"Distinct 5+ year events: {total_events:,}\n"
        f"Longest run: {longest_event} years"
    )
    ax_map.text(0.012, 0.035, summary, transform=ax_map.transAxes,
                ha="left", va="bottom", fontsize=10, family="monospace",
                bbox=dict(boxstyle="round,pad=0.5", facecolor="white",
                          edgecolor="0.5", alpha=0.9))

    # --- panel (b): domain-mean annual temperature -------------------------- #
    ax_ts = fig.add_subplot(gs[1, 0])
    ax_ts.plot(years, domain_mean, color="#1f4e79", lw=1.8,
               label="Domain-mean annual T")
    ax_ts.axhline(THRESHOLD_K, color="#c0392b", ls="--", lw=1.5,
                  label=f"Threshold {THRESHOLD_K:.0f} K")
    ax_ts.fill_between(years, 0, 1, where=(domain_mean > THRESHOLD_K),
                       transform=ax_ts.get_xaxis_transform(),
                       color="#c0392b", alpha=0.07)
    y_lo = min(float(domain_mean.min()), THRESHOLD_K) - 2.5
    y_hi = float(domain_mean.max()) + 2.0
    ax_ts.set_ylim(y_lo, y_hi)
    ax_ts.set_xlim(years[0], years[-1])
    ax_ts.set_xlabel("Year")
    ax_ts.set_ylabel("Temperature (K)")
    ax_ts.set_title("(b) Domain-mean annual surface temperature")
    ax_ts.grid(True, color="0.85", linewidth=0.5, linestyle=":")
    ax_ts.legend(loc="lower right", fontsize=9, framealpha=0.9)

    # --- panel (c): per-year occurrences over the domain -------------------- #
    ax_bar = fig.add_subplot(gs[1, 1])
    ax_bar.fill_between(end_years, 0, per_year, color="#e67e22", alpha=0.35)
    ax_bar.plot(end_years, per_year, color="#d35400", lw=1.6)
    ax_bar.set_xlim(years[0], years[-1])
    ax_bar.set_ylim(0, max(int(per_year.max()) * 1.15, 10))
    ax_bar.set_xlabel(f"Year (last year of the {RUN_LENGTH}-year window)")
    ax_bar.set_ylabel(f"Grid cells with T > {THRESHOLD_K:.0f} K for\n"
                      f"{RUN_LENGTH} consecutive years (count)")
    ax_bar.set_title(f"(c) Occurrences per year (grid cells out of {n_lat * n_lon})")
    ax_bar.grid(True, axis="y", color="0.85", linewidth=0.5, linestyle=":")

    fig.suptitle(
        f"North America annual mean surface temperature ({years[0]}-{years[-1]}, "
        f"{n_year} years): occurrences of {RUN_LENGTH} consecutive years above "
        f"{THRESHOLD_K:.0f} K",
        fontsize=15, fontweight="bold", y=0.975)

    fig.savefig(OUT_FILE, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"\nFigure saved: {OUT_FILE}")


if __name__ == "__main__":
    main()
