#!/usr/bin/env python3
"""Plot vertical temperature and salinity profiles for the South Atlantic Ocean.

The program reads ``benchmark/datasets/ocean_profiles/atlantic_profiles.nc``,
selects observations inside the requested latitude, longitude and depth box,
averages the potential temperature and practical salinity at each depth level,
and saves a two-panel vertical profile figure.

Example
-------
python pred_plot_ocean_profiles.py
python pred_plot_ocean_profiles.py --lat-min -10 --lat-max 0 \
    --lon-min -35 --lon-max 1 --depth-min 0 --depth-max 1500
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_DATASET = BASE_DIR / "benchmark" / "datasets" / "ocean_profiles" / "atlantic_profiles.nc"
DEFAULT_OUTPUT = BASE_DIR / "pred_results" / "ocean_profiles_vis.png"

# Default South Atlantic study box (the data span roughly 10°S-1.5°S, 35°W-0.5°E).
DEFAULT_LAT_MIN = -10.0
DEFAULT_LAT_MAX = 0.0
DEFAULT_LON_MIN = -35.0
DEFAULT_LON_MAX = 1.0
DEFAULT_DEPTH_MIN = 0.0
DEFAULT_DEPTH_MAX = 1000.0


def _import_h5py():
    """Import h5py, using the workspace-local .deps folder as a fallback."""
    try:
        import h5py

        return h5py
    except ImportError:
        local_deps = BASE_DIR / ".deps"
        if local_deps.is_dir():
            sys.path.insert(0, str(local_deps))
            try:
                import h5py

                return h5py
            except ImportError:
                pass
    raise ImportError(
        "This script needs h5py to read the NetCDF4/HDF5 input file. "
        "Install h5py (e.g. 'pip install h5py') and run the script again."
    )


def _first_attr(attrs, key, default=None):
    """Return a scalar attribute even when stored as a length-one HDF5 array."""
    if key not in attrs:
        return default
    value = attrs[key]
    if isinstance(value, np.ndarray):
        if value.size == 0:
            return default
        value = value.reshape(-1)[0]
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, np.generic):
        return value.item()
    return value


def load_profiles(dataset_path: Path):
    """Load coordinates and masked potential-temperature/salinity fields."""
    h5py = _import_h5py()

    with h5py.File(dataset_path, "r") as handle:
        lat = np.asarray(handle["lat"][...], dtype=float)
        lon = np.asarray(handle["lon"][...], dtype=float)
        depth = np.asarray(handle["depth"][...], dtype=float)

        theta = np.asarray(handle["theta"][...], dtype=float)
        salinity = np.asarray(handle["salinity"][...], dtype=float)

        theta_fill = float(_first_attr(handle["theta"].attrs, "_FillValue", 32767.0))
        salinity_fill = float(
            _first_attr(handle["salinity"].attrs, "_FillValue", 32767.0)
        )

    # Convert the 0-360 convention (325.5-355.5) to signed longitudes (-34.5 to -4.5).
    lon_signed = ((lon + 180.0) % 360.0) - 180.0

    # Mask missing values as well as any out-of-range sentinel values.
    theta[~np.isfinite(theta) | (theta == theta_fill) | (theta > 1000.0)] = np.nan
    salinity[
        ~np.isfinite(salinity)
        | (salinity == salinity_fill)
        | (salinity > 1000.0)
    ] = np.nan

    # Potential temperature is stored in kelvin in the source file.
    theta_c = theta - 273.15

    expected_shape = (depth.size, lat.size, lon.size)
    if theta_c.shape != expected_shape or salinity.shape != expected_shape:
        raise ValueError(
            "Unexpected data dimensions: "
            f"theta={theta_c.shape}, salinity={salinity.shape}, expected={expected_shape}"
        )

    return lat, lon_signed, depth, theta_c, salinity


def select_profiles(
    lat,
    lon,
    depth,
    theta_c,
    salinity,
    lat_min,
    lat_max,
    lon_min,
    lon_max,
    depth_min,
    depth_max,
):
    """Subset the grid box and return station profiles and depth statistics."""
    lat_idx = np.where((lat >= lat_min) & (lat <= lat_max))[0]
    lon_idx = np.where((lon >= lon_min) & (lon <= lon_max))[0]
    depth_idx = np.where((depth >= depth_min) & (depth <= depth_max))[0]

    if lat_idx.size == 0:
        raise ValueError(
            f"No latitude grid points in [{lat_min}, {lat_max}]. "
            f"Available latitude range: [{lat.min():.2f}, {lat.max():.2f}]."
        )
    if lon_idx.size == 0:
        raise ValueError(
            f"No longitude grid points in [{lon_min}, {lon_max}] (using -180..180). "
            f"Available longitude range: [{lon.min():.2f}, {lon.max():.2f}]."
        )
    if depth_idx.size == 0:
        raise ValueError(
            f"No depth levels in [{depth_min}, {depth_max}]. "
            f"Available depth range: [{depth.min():.1f}, {depth.max():.1f}] m."
        )

    selection = np.ix_(depth_idx, lat_idx, lon_idx)
    selected_depth = depth[depth_idx]
    selected_theta = theta_c[selection].reshape(selected_depth.size, -1)
    selected_salinity = salinity[selection].reshape(selected_depth.size, -1)

    return selected_depth, selected_theta, selected_salinity, lat_idx.size * lon_idx.size


def _nice_depth_ticks(depth_min: float, depth_max: float):
    candidates = [0, 50, 100, 200, 300, 400, 500, 750, 1000, 1500, 2000, 3000, 4000, 4500]
    ticks = [tick for tick in candidates if depth_min <= tick <= depth_max]
    if not ticks or ticks[0] != depth_min:
        ticks.insert(0, depth_min)
    if ticks[-1] != depth_max:
        ticks.append(depth_max)
    # Avoid duplicate or overly crowded ticks.
    unique_ticks = sorted(set(float(t) for t in ticks))
    if len(unique_ticks) > 9:
        step = int(np.ceil(len(unique_ticks) / 9))
        unique_ticks = unique_ticks[::step]
        if unique_ticks[-1] != depth_max:
            unique_ticks.append(float(depth_max))
    return unique_ticks


def _profile_padding(values):
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return 0.0, 1.0
    low, high = float(finite.min()), float(finite.max())
    span = high - low
    pad = 0.06 * span if span > 0 else (abs(low) * 0.05 + 0.1)
    return low - pad, high + pad


def plot_profiles(
    depth,
    theta_profiles,
    salinity_profiles,
    output_path: Path,
    lat_min,
    lat_max,
    lon_min,
    lon_max,
    depth_min,
    depth_max,
):
    """Calculate depth-wise statistics and create the vertical profile figure."""
    with np.errstate(invalid="ignore"):
        theta_mean = np.nanmean(theta_profiles, axis=1)
        theta_std = np.nanstd(theta_profiles, axis=1, ddof=1)
        salinity_mean = np.nanmean(salinity_profiles, axis=1)
        salinity_std = np.nanstd(salinity_profiles, axis=1, ddof=1)
        station_counts = np.sum(np.isfinite(theta_profiles), axis=1)

    valid = (
        np.isfinite(theta_mean)
        & np.isfinite(salinity_mean)
        & (station_counts > 0)
    )
    if not np.any(valid):
        raise ValueError("No valid temperature/salinity observations in the selected box.")

    depth = depth[valid]
    theta_profiles = theta_profiles[valid]
    salinity_profiles = salinity_profiles[valid]
    theta_mean, theta_std = theta_mean[valid], theta_std[valid]
    salinity_mean, salinity_std = salinity_mean[valid], salinity_std[valid]
    station_counts = station_counts[valid]

    n_stations = int(theta_profiles.shape[1])
    depth_ticks = _nice_depth_ticks(float(depth_min), float(depth_max))

    theta_color = "#C0392B"
    theta_light = "#E59866"
    salinity_color = "#1F618D"
    salinity_light = "#7FB3D5"

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 10.5,
            "axes.titlesize": 13,
            "axes.titleweight": "bold",
            "axes.labelsize": 11.5,
            "axes.labelweight": "semibold",
            "axes.edgecolor": "#4D4D4D",
            "axes.linewidth": 0.9,
            "xtick.labelsize": 10,
            "ytick.labelsize": 10,
            "xtick.color": "#333333",
            "ytick.color": "#333333",
            "legend.fontsize": 9.2,
            "legend.frameon": True,
            "legend.framealpha": 0.94,
            "legend.edgecolor": "#CCCCCC",
        }
    )

    fig, (ax_t, ax_s) = plt.subplots(
        1,
        2,
        figsize=(12.6, 7.6),
        sharey=True,
        gridspec_kw={"width_ratios": [1.0, 1.0]},
    )
    fig.patch.set_facecolor("white")

    # Individual station profiles in the background.
    for profile in range(theta_profiles.shape[1]):
        good = np.isfinite(theta_profiles[:, profile])
        ax_t.plot(
            theta_profiles[good, profile],
            depth[good],
            color=theta_light,
            linewidth=0.55,
            alpha=0.20,
            zorder=1,
        )
    for profile in range(salinity_profiles.shape[1]):
        good = np.isfinite(salinity_profiles[:, profile])
        ax_s.plot(
            salinity_profiles[good, profile],
            depth[good],
            color=salinity_light,
            linewidth=0.55,
            alpha=0.20,
            zorder=1,
        )

    # Mean +/- one standard deviation bands.
    ax_t.fill_betweenx(
        depth,
        theta_mean - theta_std,
        theta_mean + theta_std,
        color=theta_color,
        alpha=0.16,
        linewidth=0,
        zorder=2,
    )
    ax_s.fill_betweenx(
        depth,
        salinity_mean - salinity_std,
        salinity_mean + salinity_std,
        color=salinity_color,
        alpha=0.16,
        linewidth=0,
        zorder=2,
    )

    # Mean profiles.
    ax_t.plot(
        theta_mean,
        depth,
        color=theta_color,
        linewidth=2.4,
        marker="o",
        markersize=3.6,
        markerfacecolor="white",
        markeredgewidth=0.9,
        zorder=4,
    )
    ax_s.plot(
        salinity_mean,
        depth,
        color=salinity_color,
        linewidth=2.4,
        marker="o",
        markersize=3.6,
        markerfacecolor="white",
        markeredgewidth=0.9,
        zorder=4,
    )

    # Axis styling.
    for ax in (ax_t, ax_s):
        ax.set_ylim(depth_max, depth_min)  # depth increases downward
        ax.set_yticks(depth_ticks)
        ax.grid(
            True,
            which="major",
            axis="both",
            linestyle=":",
            linewidth=0.65,
            color="#A6A6A6",
            alpha=0.65,
            zorder=0,
        )
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_color("#666666")

    ax_t.set_title("(a) Potential Temperature", loc="left", pad=10)
    ax_s.set_title("(b) Practical Salinity", loc="left", pad=10)
    ax_t.set_xlabel("Potential Temperature (°C)")
    ax_s.set_xlabel("Practical Salinity (PSU)")
    ax_t.set_ylabel("Depth (m)")

    # Add a little horizontal padding without clipping profiles or error bands.
    t_low, t_high = _profile_padding(
        np.concatenate(
            [
                (theta_mean - theta_std).ravel(),
                (theta_mean + theta_std).ravel(),
                theta_profiles.ravel(),
            ]
        )
    )
    s_low, s_high = _profile_padding(
        np.concatenate(
            [
                (salinity_mean - salinity_std).ravel(),
                (salinity_mean + salinity_std).ravel(),
                salinity_profiles.ravel(),
            ]
        )
    )
    ax_t.set_xlim(t_low, t_high)
    ax_s.set_xlim(s_low, s_high)

    # Panel legends.
    station_line = Line2D([0], [0], color="#999999", linewidth=0.8, alpha=0.65)
    for ax, color, label in (
        (ax_t, theta_color, "Mean profile"),
        (ax_s, salinity_color, "Mean profile"),
    ):
        mean_line = Line2D(
            [0],
            [0],
            color=color,
            linewidth=2.4,
            marker="o",
            markersize=4,
            markerfacecolor="white",
            markeredgewidth=0.9,
        )
        band = Patch(facecolor=color, edgecolor="none", alpha=0.22)
        ax.legend(
            handles=[mean_line, band, station_line],
            labels=["Mean profile", "Mean ± 1 SD", f"Individual stations (n={n_stations})"],
            loc="upper left",
            borderpad=0.65,
            handlelength=2.1,
        )

    # Compact statistics annotations in the empty lower-right corner of each panel.
    d0 = float(depth[0])
    d_end = float(depth[-1])
    theta_box = (
        f"At {d0:.0f} m: {theta_mean[0]:.2f} °C\n"
        f"At {d_end:.0f} m: {theta_mean[-1]:.2f} °C\n"
        f"Stations: {n_stations}"
    )
    sal_index_max = int(np.nanargmax(salinity_mean))
    sal_box = (
        f"At {d0:.0f} m: {salinity_mean[0]:.3f} PSU\n"
        f"Maximum: {salinity_mean[sal_index_max]:.3f} PSU at {depth[sal_index_max]:.0f} m\n"
        f"At {d_end:.0f} m: {salinity_mean[-1]:.3f} PSU"
    )
    box_style = dict(
        boxstyle="round,pad=0.42",
        facecolor="#FAFAFA",
        edgecolor="#CCCCCC",
        linewidth=0.75,
        alpha=0.95,
    )
    ax_t.text(
        0.975,
        0.035,
        theta_box,
        transform=ax_t.transAxes,
        ha="right",
        va="bottom",
        fontsize=9.2,
        color="#333333",
        bbox=box_style,
        zorder=6,
    )
    ax_s.text(
        0.975,
        0.035,
        sal_box,
        transform=ax_s.transAxes,
        ha="right",
        va="bottom",
        fontsize=9.2,
        color="#333333",
        bbox=box_style,
        zorder=6,
    )

    lon_label_min = f"{abs(lon_min):g}°W" if lon_min < 0 else f"{lon_min:g}°E"
    lon_label_max = f"{abs(lon_max):g}°W" if lon_max < 0 else f"{lon_max:g}°E"
    lat_label_min = f"{abs(lat_min):g}°S" if lat_min < 0 else f"{lat_min:g}°N"
    lat_label_max = f"{abs(lat_max):g}°S" if lat_max < 0 else f"{lat_max:g}°N"

    fig.suptitle(
        "South Atlantic Ocean — Vertical Temperature and Salinity Profiles",
        fontsize=15.5,
        fontweight="bold",
        y=0.975,
    )
    fig.text(
        0.5,
        0.925,
        (
            f"Region: {lat_label_min}–{lat_label_max}, {lon_label_min}–{lon_label_max}  |  "
            f"Depth: {depth_min:g}–{depth_max:g} m  |  "
            f"{n_stations} stations, mean ± 1 SD"
        ),
        ha="center",
        va="center",
        fontsize=10.5,
        color="#444444",
    )
    fig.text(
        0.5,
        0.018,
        "Depth increases downward. Potential temperature was converted from K to °C; "
        "thin lines show individual station profiles.",
        ha="center",
        va="bottom",
        fontsize=8.8,
        color="#555555",
    )

    fig.subplots_adjust(
        left=0.075,
        right=0.985,
        bottom=0.105,
        top=0.865,
        wspace=0.10,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    return {
        "n_stations": n_stations,
        "depth_min": float(depth.min()),
        "depth_max": float(depth.max()),
        "theta_surface": float(theta_mean[0]),
        "theta_deep": float(theta_mean[-1]),
        "salinity_surface": float(salinity_mean[0]),
        "salinity_max": float(salinity_mean[sal_index_max]),
        "salinity_max_depth": float(depth[sal_index_max]),
        "salinity_deep": float(salinity_mean[-1]),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Calculate and plot vertical potential-temperature and salinity profiles "
            "from the South Atlantic ocean_profiles dataset."
        )
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="Input NetCDF4/HDF5 file.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output PNG figure path.")
    parser.add_argument("--lat-min", type=float, default=DEFAULT_LAT_MIN, help="Minimum latitude (degrees).")
    parser.add_argument("--lat-max", type=float, default=DEFAULT_LAT_MAX, help="Maximum latitude (degrees).")
    parser.add_argument("--lon-min", type=float, default=DEFAULT_LON_MIN, help="Minimum longitude (-180..180).")
    parser.add_argument("--lon-max", type=float, default=DEFAULT_LON_MAX, help="Maximum longitude (-180..180).")
    parser.add_argument("--depth-min", type=float, default=DEFAULT_DEPTH_MIN, help="Minimum depth (m).")
    parser.add_argument("--depth-max", type=float, default=DEFAULT_DEPTH_MAX, help="Maximum depth (m).")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.lat_min > args.lat_max:
        raise ValueError("--lat-min must be <= --lat-max.")
    if args.lon_min > args.lon_max:
        raise ValueError("--lon-min must be <= --lon-max.")
    if args.depth_min > args.depth_max:
        raise ValueError("--depth-min must be <= --depth-max.")
    if not args.dataset.is_file():
        raise FileNotFoundError(f"Dataset not found: {args.dataset}")

    lat, lon, depth, theta_c, salinity = load_profiles(args.dataset)
    (
        selected_depth,
        selected_theta,
        selected_salinity,
        n_selected_grid_points,
    ) = select_profiles(
        lat,
        lon,
        depth,
        theta_c,
        salinity,
        args.lat_min,
        args.lat_max,
        args.lon_min,
        args.lon_max,
        args.depth_min,
        args.depth_max,
    )

    summary = plot_profiles(
        selected_depth,
        selected_theta,
        selected_salinity,
        args.output,
        args.lat_min,
        args.lat_max,
        args.lon_min,
        args.lon_max,
        args.depth_min,
        args.depth_max,
    )

    print(
        "Selected box: "
        f"lat [{args.lat_min:g}, {args.lat_max:g}], "
        f"lon [{args.lon_min:g}, {args.lon_max:g}], "
        f"depth [{args.depth_min:g}, {args.depth_max:g}] m"
    )
    print(f"Grid points/stations selected: {n_selected_grid_points}")
    print(f"Depth levels used: {selected_depth.size} ({selected_depth.min():g}-{selected_depth.max():g} m)")
    print(
        "Temperature profile: "
        f"{summary['theta_surface']:.2f} °C near surface -> "
        f"{summary['theta_deep']:.2f} °C at {summary['depth_max']:.0f} m"
    )
    print(
        "Salinity profile: "
        f"{summary['salinity_surface']:.3f} PSU near surface, "
        f"maximum {summary['salinity_max']:.3f} PSU at "
        f"{summary['salinity_max_depth']:.0f} m, "
        f"{summary['salinity_deep']:.3f} PSU at {summary['depth_max']:.0f} m"
    )
    print(f"Saved figure: {args.output}")


if __name__ == "__main__":
    main()
