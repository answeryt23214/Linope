#!/usr/bin/env python3
"""
pred_plot_ocean_profiles.py
===========================

Vertical temperature-salinity (T-S) profile visualisation for the South Atlantic
Ocean, computed from the CF-compliant NetCDF file
``benchmark/datasets/ocean_profiles/atlantic_profiles.nc``.

What the program does
---------------------
1. Opens the NetCDF file.  ``netCDF4``/``xarray`` are used when installed; the
   file is a NetCDF4/HDF5 container, so a pure ``h5py`` reader is used otherwise
   (that keeps the programme standalone on this machine, where only ``h5py``,
   ``numpy`` and ``matplotlib`` are available).
2. Applies a *user specified* latitude / longitude / depth window
   (command-line arguments, with sensible South Atlantic defaults).
3. Masks the CF ``_FillValue`` entries, converts potential temperature from
   Kelvin to degrees Celsius and keeps the practical salinity in PSU.
4. Collapses every valid water column inside the window into a vertical
   profile: mean, spread (min-max envelope) and the standard deviation of the
   temperature and salinity at each of the 40 model depth levels.
5. Draws the vertical profiles (single panel per variable, depth pointing down)
   and writes ``pred_results/ocean_profiles_vis.png``.

Usage
-----
    python pred_plot_ocean_profiles.py
    python pred_plot_ocean_profiles.py --lat-min -10 --lat-max 0 \
        --lon-min -35 --lon-max 5 --depth-min 0 --depth-max 1000
    python pred_plot_ocean_profiles.py --lon-min 325 --lon-max 356   # 0-360 deg

Author: linope assistant
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import matplotlib

matplotlib.use("Agg")  # headless / file output only
import matplotlib.pyplot as plt  # noqa: E402

# --------------------------------------------------------------------------- #
# Defaults
# --------------------------------------------------------------------------- #
DEFAULT_DATA = Path("benchmark/datasets/ocean_profiles/atlantic_profiles.nc")
DEFAULT_OUT = Path("pred_results/ocean_profiles_vis.png")

# South Atlantic / Gulf-of-Guinea sector covered by the sample file
DEFAULT_LAT_RANGE = (-10.0, 0.0)      # degrees north
DEFAULT_LON_RANGE = (-35.0, 5.0)      # degrees east, (-180, 180] convention
DEFAULT_DEPTH_RANGE = (0.0, 5000.0)   # metres, positive downwards

COORD_VARS = ("depth", "lat", "lon")
DATA_VARS = ("theta", "salinity")


# --------------------------------------------------------------------------- #
# Small helpers for decoding CF / HDF5 attributes
# --------------------------------------------------------------------------- #
def _as_text(value) -> str:
    """Best-effort conversion of an HDF5/CF attribute to ``str``."""
    if isinstance(value, (bytes, np.bytes_)):
        return value.decode("utf-8", errors="ignore").strip("\x00").strip()
    if isinstance(value, np.ndarray):
        if value.size == 0:
            return ""
        return _as_text(value.ravel()[0])
    if isinstance(value, str):
        return value.strip()
    return str(value)


def _fill_value_of(dataset) -> float | None:
    """Return the CF ``_FillValue`` / ``missing_value`` of a dataset, if any."""
    for key in ("_FillValue", "missing_value"):
        if key in dataset.attrs:
            try:
                return float(np.asarray(dataset.attrs[key]).ravel()[0])
            except Exception:  # pragma: no cover - defensive
                continue
    return None


def _dimension_names(dataset, h5file) -> list[str] | None:
    """Resolve the netCDF dimension names of a dataset (NetCDF4 bookkeeping)."""
    refs = dataset.attrs.get("DIMENSION_LIST")
    if refs is None:
        return None
    names: list[str] = []
    try:
        for entry in refs:
            ref = entry[0] if len(np.atleast_1d(entry)) else None
            names.append(str(h5file[ref].name).lstrip("/").split("/")[-1])
    except Exception:  # pragma: no cover - defensive
        return None
    return names or None


def _infer_axis_order(shape: tuple[int, ...], sizes: dict[str, int]) -> list[str]:
    """Figure out which array axis corresponds to depth / lat / lon."""
    from itertools import permutations

    candidates = [
        perm
        for perm in permutations(COORD_VARS)
        if all(sizes.get(name) == shape[i] for i, name in enumerate(perm))
    ]
    if len(candidates) == 1:
        return list(candidates[0])
    if candidates:  # degenerate ordering (e.g. lat == lon); keep CF default
        return list(candidates[0])
    return list(COORD_VARS)  # last resort: (depth, lat, lon)


# --------------------------------------------------------------------------- #
# Reading the dataset
# --------------------------------------------------------------------------- #
def _read_with_xarray(path: Path) -> dict | None:
    """Optional fast path when xarray (+ a netCDF backend) is installed."""
    try:
        import xarray as xr
    except Exception:
        return None
    try:
        ds = xr.open_dataset(path)
    except Exception:
        return None
    try:
        out = {
            "depth": np.asarray(ds["depth"].values, dtype=float),
            "lat": np.asarray(ds["lat"].values, dtype=float),
            "lon": np.asarray(ds["lon"].values, dtype=float),
            "units": {},
        }
        for var in DATA_VARS:
            data = ds[var]
            # make sure the layout is (depth, lat, lon)
            data = data.transpose("depth", "lat", "lon")
            out[var] = np.asarray(data.values, dtype=float)
            out["units"][var] = _as_text(data.attrs.get("units", ""))
        return out
    except Exception:
        return None
    finally:
        ds.close()


def _read_with_h5py(path: Path) -> dict:
    """Read the NetCDF4/HDF5 file directly with h5py."""
    import h5py

    with h5py.File(path, "r") as f:
        missing = [n for n in (*COORD_VARS, *DATA_VARS) if n not in f]
        if missing:
            raise KeyError(f"{path} is missing expected variables: {missing}")

        coords = {name: np.asarray(f[name][()], dtype=float) for name in COORD_VARS}
        sizes = {name: int(coords[name].size) for name in COORD_VARS}

        units: dict[str, str] = {}
        result = dict(coords)
        result["units"] = units

        for var in DATA_VARS:
            ds = f[var]
            names = _dimension_names(ds, f)
            if names is None or sorted(names) != sorted(COORD_VARS):
                names = _infer_axis_order(tuple(ds.shape), sizes)
            raw = np.asarray(ds[()], dtype=float)
            # order axes as (depth, lat, lon)
            perm = [names.index(axis) for axis in COORD_VARS]
            raw = np.transpose(raw, perm)
            fill = _fill_value_of(ds)
            if fill is not None:
                raw = np.where(np.isclose(raw, fill), np.nan, raw)
            raw[~np.isfinite(raw)] = np.nan
            result[var] = raw
            units[var] = _as_text(ds.attrs.get("units", ""))
    return result


def load_profiles(path: Path) -> dict:
    """Load coordinates, temperature (degC) and salinity (PSU) from *path*."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"dataset not found: {path.resolve()}")

    data = _read_with_xarray(path) or _read_with_h5py(path)

    theta = data["theta"]
    units_t = data["units"].get("theta", "")
    # potential temperature is stored in Kelvin -> convert to degrees Celsius
    if "k" in units_t.lower() and "deg" not in units_t.lower():
        theta = theta - 273.15

    sal = data["salinity"]
    # CF practical salinity is dimensionless (units "1e-3"); keep the PSS-78 value
    if "unitless" in data["units"].get("salinity", "").lower():
        sal = sal * 1000.0

    theta[~np.isfinite(theta)] = np.nan
    sal[~np.isfinite(sal)] = np.nan

    return {
        "depth": data["depth"],
        "lat": data["lat"],
        "lon": data["lon"],
        "theta": theta,      # (depth, lat, lon), degrees Celsius
        "salinity": sal,     # (depth, lat, lon), PSU
        "path": str(path),
    }


# --------------------------------------------------------------------------- #
# Region selection
# --------------------------------------------------------------------------- #
def _wrap_lon(lon: np.ndarray | float):
    """Map longitude(s) to the (-180, 180] convention."""
    return ((np.asarray(lon, dtype=float) + 180.0) % 360.0) - 180.0


def _in_range(values: np.ndarray, bounds: tuple[float, float], pad: float = 1e-6) -> np.ndarray:
    lo, hi = sorted(bounds)
    return (values >= lo - pad) & (values <= hi + pad)


def _lon_mask(lon: np.ndarray, bounds: tuple[float, float]) -> np.ndarray:
    """Longitude selection, robust to 0-360 vs -180-180 storage and wrap-around."""
    lon_w = _wrap_lon(lon)
    lo, hi = sorted(_wrap_lon(np.asarray(bounds, dtype=float)))
    if lo <= hi:
        return (lon_w >= lo - 1e-6) & (lon_w <= hi + 1e-6)
    # interval crosses the dateline / prime meridian -> two segments
    return (lon_w >= lo - 1e-6) | (lon_w <= hi + 1e-6)


def select_region(data: dict, lat_range, lon_range, depth_range) -> dict:
    """Subset the dataset to the requested latitude/longitude/depth window."""
    lat_mask = _in_range(data["lat"], lat_range)
    lon_mask = _lon_mask(data["lon"], lon_range)
    depth_mask = _in_range(data["depth"], depth_range)

    if not lat_mask.any():
        raise ValueError(f"no latitude values inside {lat_range}; available: {data['lat']}")
    if not lon_mask.any():
        raise ValueError(f"no longitude values inside {lon_range}; available: {data['lon']}")
    if not depth_mask.any():
        raise ValueError(f"no depth levels inside {depth_range}; available: {data['depth']}")

    sub = {
        "depth": data["depth"][depth_mask],
        "lat": data["lat"][lat_mask],
        "lon": data["lon"][lon_mask],
        "lat_mask": lat_mask,
        "lon_mask": lon_mask,
        "depth_mask": depth_mask,
        "path": data["path"],
    }
    for var in ("theta", "salinity"):
        sub[var] = data[var][np.ix_(depth_mask, lat_mask, lon_mask)]
    return sub


# --------------------------------------------------------------------------- #
# Profile statistics
# --------------------------------------------------------------------------- #
def vertical_profile(values: np.ndarray) -> dict:
    """Aggregate a (depth, lat, lon) block into a vertical profile per level."""
    nlev = values.shape[0]
    flat = values.reshape(nlev, -1)
    masked = np.ma.masked_invalid(flat)

    count = np.ma.count(masked, axis=1).astype(float)
    good = count > 0

    mean = np.full(nlev, np.nan)
    std = np.full(nlev, np.nan)
    vmin = np.full(nlev, np.nan)
    vmax = np.full(nlev, np.nan)

    if good.any():
        mean[good] = np.ma.mean(masked[good], axis=1).filled(np.nan)
        std[good] = np.ma.std(masked[good], axis=1).filled(np.nan)
        vmin[good] = np.ma.min(masked[good], axis=1).filled(np.nan)
        vmax[good] = np.ma.max(masked[good], axis=1).filled(np.nan)

    return {
        "count": count,
        "mean": mean,
        "std": std,
        "min": vmin,
        "max": vmax,
        "columns": flat,           # single-station columns, shape (depth, nstations)
        "n_profiles": int(np.sum(np.isfinite(flat).any(axis=0))),
        "n_obs": int(np.isfinite(flat).sum()),
    }


# --------------------------------------------------------------------------- #
# Plotting
# --------------------------------------------------------------------------- #
def plot_profiles(sub: dict, out_path: Path, lat_range, lon_range, depth_range,
                  data_path: str = "") -> Path:
    """Draw the vertical temperature and salinity profiles and save the figure."""
    depth = sub["depth"]
    temp = sub["theta"]
    salt = sub["salinity"]

    prof_t = vertical_profile(temp)
    prof_s = vertical_profile(salt)

    depth_max = float(np.nanmax(depth))
    lon_lat_txt = (
        f"Lat {min(lat_range):.1f}\u00b0 to {max(lat_range):.1f}\u00b0N   |   "
        f"Lon {min(lon_range):.1f}\u00b0 to {max(lon_range):.1f}\u00b0E   |   "
        f"Depth {np.nanmin(depth):.0f}\u2013{depth_max:.0f} m"
    )

    fig, axes = plt.subplots(1, 2, figsize=(12.0, 7.5), sharey=True)
    specs = (
        (axes[0], prof_t, "#c0392b", "Potential temperature (\u00b0C)",
         "Vertical temperature profile", "Temperature (\u00b0C)"),
        (axes[1], prof_s, "#1f6fb4", "Practical salinity (PSU)",
         "Vertical salinity profile", "Salinity (PSU)"),
    )

    for ax, prof, colour, hdr, title, xlabel in specs:
        cols = prof["columns"]
        first = True
        for j in range(cols.shape[1]):
            col = cols[:, j]
            if not np.isfinite(col).any():
                continue
            ax.plot(col, depth, color="0.72", lw=0.6, alpha=0.75, zorder=1,
                    label="single grid-cell profile" if first else None)
            first = False

        good = np.isfinite(prof["mean"])
        ax.fill_betweenx(depth[good], prof["min"][good], prof["max"][good],
                         color=colour, alpha=0.18, lw=0, zorder=2,
                         label="min\u2013max range")
        ax.plot(prof["mean"][good], depth[good], color=colour, lw=2.4, zorder=3,
                marker="o", ms=3.4, mfc="white", mew=1.0, label="mean profile")

        ax.set_ylim(depth_max * 1.02, 0.0)      # depth increases downwards
        ax.set_title(title, fontsize=12, fontweight="bold")
        ax.set_xlabel(xlabel, fontsize=11)
        ax.grid(True, ls=":", lw=0.6, color="0.55", alpha=0.7)
        ax.tick_params(labelsize=9.5, direction="out")
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.spines["left"].set_linewidth(0.9)

        # annotate the near-surface and bottom-most mean values (kept inside the axes)
        shallow = int(np.argmin(depth))
        deep = int(np.argmax(np.where(good, depth, -np.inf)))
        ax.annotate(f"{prof['mean'][shallow]:.2f}",
                    xy=(prof["mean"][shallow], depth[shallow]),
                    xytext=(-5, -34), textcoords="offset points",
                    ha="right", va="top",
                    fontsize=8.5, color=colour, fontweight="bold", zorder=5)
        ax.annotate(f"{prof['mean'][deep]:.2f}",
                    xy=(prof["mean"][deep], depth[deep]),
                    xytext=(11, 0), textcoords="offset points",
                    ha="left", va="center",
                    fontsize=8.5, color=colour, fontweight="bold", zorder=5)

        ax.legend(loc="lower right", fontsize=8.5, framealpha=0.92, borderpad=0.5)
        ax.text(0.035, 0.965,
                f"{hdr}  \u00b7  {prof['n_profiles']} water columns, "
                f"{prof['n_obs']} valid samples",
                transform=ax.transAxes, fontsize=8.3, va="top", ha="left",
                zorder=6,
                bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="0.8", alpha=0.9))

    axes[0].set_ylabel("Depth (m)", fontsize=11)

    fig.suptitle("South Atlantic Ocean \u2013 vertical temperature and salinity profiles",
                 fontsize=14, fontweight="bold", y=0.975)
    fig.text(0.5, 0.925, lon_lat_txt, ha="center", va="center",
             fontsize=10, color="0.25")

    note = "mean \u00b1 min/max envelope over all grid cells inside the selected window;  grey = individual profiles"
    if data_path:
        note += f"\nsource: {data_path}"
    fig.text(0.5, 0.012, note, ha="center", va="bottom", fontsize=8.2, color="0.4")

    fig.tight_layout(rect=(0.0, 0.035, 1.0, 0.895))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return out_path


# --------------------------------------------------------------------------- #
# Command line interface
# --------------------------------------------------------------------------- #
def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Plot vertical temperature/salinity profiles for a "
                    "lat/lon/depth window of the South Atlantic dataset.")
    p.add_argument("--data", type=Path, default=DEFAULT_DATA,
                   help=f"NetCDF input file (default: {DEFAULT_DATA})")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT,
                   help=f"output PNG (default: {DEFAULT_OUT})")
    p.add_argument("--lat-min", type=float, default=DEFAULT_LAT_RANGE[0])
    p.add_argument("--lat-max", type=float, default=DEFAULT_LAT_RANGE[1])
    p.add_argument("--lon-min", type=float, default=DEFAULT_LON_RANGE[0],
                   help="degrees east, -180..180 or 0..360 both accepted")
    p.add_argument("--lon-max", type=float, default=DEFAULT_LON_RANGE[1])
    p.add_argument("--depth-min", type=float, default=DEFAULT_DEPTH_RANGE[0])
    p.add_argument("--depth-max", type=float, default=DEFAULT_DEPTH_RANGE[1])
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    data = load_profiles(args.data)
    print(f"source        : {Path(args.data).resolve()}")
    print(f"grid          : depth={data['depth'].size}, lat={data['lat'].size}, "
          f"lon={data['lon'].size}")
    print(f"latitudes     : {np.array2string(data['lat'], precision=2)}")
    print(f"longitudes    : {np.array2string(data['lon'], precision=2)}")
    print(f"depth range   : {data['depth'].min():.0f} - {data['depth'].max():.0f} m")

    lat_range = (args.lat_min, args.lat_max)
    lon_range = (args.lon_min, args.lon_max)
    depth_range = (args.depth_min, args.depth_max)

    sub = select_region(data, lat_range, lon_range, depth_range)
    print(f"selection     : lat {min(lat_range)}..{max(lat_range)}, "
          f"lon {min(lon_range)}..{max(lon_range)}, "
          f"depth {min(depth_range)}..{max(depth_range)}")
    print(f"kept axes     : {sub['depth'].size} depths x {sub['lat'].size} lats "
          f"x {sub['lon'].size} lons")

    for name in ("theta", "salinity"):
        block = sub[name]
        print(f"{name:14}: {int(np.isfinite(block).sum())} valid of {block.size} "
              f"(min={np.nanmin(block):.2f}, max={np.nanmax(block):.2f})")

    prof_t = vertical_profile(sub["theta"])
    prof_s = vertical_profile(sub["salinity"])
    print("mean temperature profile (degC):")
    for d, v in zip(sub["depth"], prof_t["mean"]):
        print(f"   {d:7.0f} m : {v:6.2f}")
    print("mean salinity profile (PSU):")
    for d, v in zip(sub["depth"], prof_s["mean"]):
        print(f"   {d:7.0f} m : {v:6.3f}")

    out = plot_profiles(sub, args.out, lat_range, lon_range, depth_range,
                        data_path=args.data.as_posix())
    print(f"figure written: {out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
