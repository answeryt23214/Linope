#!/usr/bin/env python3
"""Leading EOF of 500 hPa geopotential height (winter, European/Atlantic sector).

Standard EOF analysis
---------------------
1. Read the DJF-mean geopotential height field ``z`` from
   ``benchmark/datasets/EOF_standard/hgt_djf.nc`` and select the 500 hPa level,
   the winter season (the file already contains DJF seasonal means) and the
   European / Atlantic sector (20-90 N, 80 W-40 E).
2. Remove the time mean at every grid point to get anomalies.
3. Weight the anomalies by sqrt(cos(latitude)) so that the domain integral is
   area weighted (equal-area, i.e. the "standard" convention for gridded EOFs).
4. Perform an SVD of the weighted anomaly matrix (time x space).
   - left singular vectors  = PC time series
   - right singular vectors = EOF patterns
   - singular values^2      = variance explained by each mode
5. Back-transform the leading EOF pattern to physical units [gpm] and plot it
   together with the corresponding principal component (PC1).

Output figure: ``pred_results/EOF_standard.png``
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

# --------------------------------------------------------------------------- #
# Paths / analysis settings
# --------------------------------------------------------------------------- #
WORKDIR = Path(__file__).resolve().parent
DATA_FILE = WORKDIR / "benchmark" / "datasets" / "EOF_standard" / "hgt_djf.nc"
OUT_PNG = WORKDIR / "pred_results" / "EOF_standard.png"

LEVEL_HPA = 500.0          # pressure surface
LAT_BOUNDS = (20.0, 90.0)  # European / Atlantic sector
LON_BOUNDS = (-80.0, 40.0)
SEASON = "DJF"
NMODE = 3                  # number of EOFs to diagnose


# --------------------------------------------------------------------------- #
# Data input
# --------------------------------------------------------------------------- #
def _open_nc(path: Path):
    """Open a NetCDF file, supporting classic (NetCDF3) and HDF5/NetCDF4 files."""

    # 1) scipy: classic NetCDF3 (what this dataset is stored as)
    try:
        from scipy.io import netcdf_file

        return netcdf_file(str(path), "r", mmap=False)
    except Exception:
        pass

    # 2) xarray (already converts to plain numpy arrays when .values is used)
    try:
        import xarray as xr

        return xr.open_dataset(str(path))
    except Exception:
        pass

    # 3) netCDF4
    try:
        import netCDF4

        return netCDF4.Dataset(str(path), "r")
    except Exception:
        pass

    # 4) h5py
    import h5py

    return h5py.File(str(path), "r")


def _get_var(nc, names):
    """Return (values, attributes) for the first available variable name."""
    for name in names:
        if name in nc.variables:
            var = nc.variables[name]
            vals = np.array(var[:], dtype="float64")
            attrs = {}
            for key in getattr(var, "_attributes", {}) or {}:
                attrs[key] = getattr(var, "_attributes")[key]
            # xarray / netCDF4 style attribute access
            for key in ("units", "standard_name", "long_name", "missing_value"):
                if key not in attrs:
                    try:
                        attrs[key] = getattr(var, key)
                    except Exception:
                        pass
            return vals, attrs
        if hasattr(nc, "get") and hasattr(nc, "keys") and name in nc:
            pass
    raise KeyError(f"none of {names} found in dataset")


def read_field(path: Path = DATA_FILE):
    """Read 500 hPa geopotential height over the European/Atlantic sector."""
    nc = _open_nc(path)
    try:
        lat = np.asarray(_get_var(nc, ["latitude", "lat"])[0]).ravel()
        lon = np.asarray(_get_var(nc, ["longitude", "lon"])[0]).ravel()
        if "pressure" in nc.variables:
            lev = np.asarray(_get_var(nc, ["pressure", "level", "plev"])[0]).ravel()
        elif "level" in nc.variables:
            lev = np.asarray(_get_var(nc, ["level"])[0]).ravel()
        else:
            lev = np.array([LEVEL_HPA])

        z, zattrs = _get_var(nc, ["z", "hgt", "z500", "geopotential_height"])

        if "time" in nc.variables:
            time = np.asarray(_get_var(nc, ["time"])[0], dtype="float64").ravel()
        else:
            time = np.arange(z.shape[0], dtype="float64")
        time_units = str(_get_var(nc, ["time"])[1].get("units", "")) if "time" in nc.variables else ""
    finally:
        try:
            nc.close()
        except Exception:
            pass

    # --- squeeze to (time, lat, lon) ------------------------------------- #
    if z.ndim == 4:
        ip = int(np.argmin(np.abs(lev - LEVEL_HPA)))
        z = z[:, ip, :, :]
    elif z.ndim != 3:
        raise ValueError(f"unexpected z field shape {z.shape}")

    # --- missing values --------------------------------------------------- #
    fill = zattrs.get("missing_value", None)
    if fill is not None:
        fill = float(np.asarray(fill).ravel()[0])
        z = np.where(np.abs(z) > 0.1 * fill, np.nan, z)
    z = np.where(np.abs(z) > 1e10, np.nan, z)

    # --- sector / hemisphere selection ------------------------------------ #
    lat_asc = lat[::-1] if lat[0] > lat[-1] else lat
    lon_wrap = np.where(lon > 180.0, lon - 360.0, lon)
    order_lon = np.argsort(lon_wrap)
    lon_s = lon_wrap[order_lon]
    z = z[:, :, order_lon]

    if lat[0] > lat[-1]:
        lat_s = lat[::-1]
        z = z[:, ::-1, :]
    else:
        lat_s = lat

    ilat = (lat_s >= LAT_BOUNDS[0] - 1e-6) & (lat_s <= LAT_BOUNDS[1] + 1e-6)
    ilon = (lon_s >= LON_BOUNDS[0] - 1e-6) & (lon_s <= LON_BOUNDS[1] + 1e-6)
    z = z[:, ilat, :][:, :, ilon]
    lat_s, lon_s = lat_s[ilat], lon_s[ilon]

    # --- date information (for the PC time axis) -------------------------- #
    years = _time_to_years(time, time_units, SEASON)

    # --- remove residual missing data ------------------------------------- #
    if not np.isfinite(z).all():
        mean_ = np.nanmean(z, axis=0)
        z = np.where(np.isfinite(z), z, mean_)

    return z, lat_s, lon_s, years


def _time_to_years(time: np.ndarray, units: str, season: str) -> np.ndarray:
    """Convert the 'hours since ...' time axis into integer years (DJF labels)."""
    try:
        unit_name, _, ref = units.partition("since")
        unit_name = unit_name.strip().lower()
        ref = ref.strip()
        ref_date = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%d-%m-%Y %H:%M:%S", "%m-%d-%Y %H:%M:%S", "%Y-%m-%d %H:%M:0.0"):
            try:
                ref_date = dt.datetime.strptime(ref, fmt)
                break
            except ValueError:
                continue
        if ref_date is None:  # last resort: assume year 1
            ref_date = dt.datetime(1, 1, 1)
        per_day = {"days": 1.0, "day": 1.0, "d": 1.0}.get(unit_name)
        if per_day is None:
            per_day = {"hours": 24.0, "hour": 24.0, "h": 24.0,
                       "minutes": 1440.0, "seconds": 86400.0}.get(unit_name, 24.0)
        stamps = [ref_date + dt.timedelta(days=float(t) / per_day) for t in time]
        # A DJF mean is stamped in the January of its winter; label by that year.
        return np.array([s.year for s in stamps])
    except Exception:
        return np.arange(1, time.size + 1)


# --------------------------------------------------------------------------- #
# EOF analysis
# --------------------------------------------------------------------------- #
def eof_analysis(field: np.ndarray, lat: np.ndarray, lon: np.ndarray, nmode: int = NMODE):
    """Standard (area-weighted) EOF analysis of a (time, lat, lon) field.

    Returns
    -------
    patterns : (nmode, lat, lon) EOF patterns in the units of the field, scaled
               as the regression map onto a unit-variance principal component
               (i.e. the amplitude of the mode for one standard deviation of PC).
    pcs      : (time, nmode) principal components normalised to unit variance.
    var_frac : (nmode,) fraction of total (weighted) variance explained.
    """
    nt = field.shape[0]
    nlat, nlon = field.shape[1], field.shape[2]

    # anomalies w.r.t. the time mean
    anom = field - field.mean(axis=0, keepdims=True)

    # area weighting: sigma_a * sqrt(cos(lat))
    wgrid = np.sqrt(np.cos(np.deg2rad(lat)))[:, None] * np.ones((1, nlon))
    wflat = wgrid.ravel()

    xw = anom.reshape(nt, nlat * nlon) * wflat

    # SVD of the weighted anomaly matrix: xw = U S V^T
    u, s, vt = np.linalg.svd(xw, full_matrices=False)
    var_frac = s ** 2 / np.sum(s ** 2)

    nmode = min(nmode, u.shape[1])
    pcs = u[:, :nmode] * np.sqrt(nt)  # unit-variance time series

    patterns = np.empty((nmode, nlat, nlon), dtype="float64")
    for k in range(nmode):
        # back-transform to physical space and physical units [gpm per 1 std of PC]
        pat = (s[k] * vt[k] / wflat) / np.sqrt(nt)
        patterns[k] = pat.reshape(nlat, nlon)

    # deterministic sign convention: the largest absolute loading is positive
    for k in range(nmode):
        idx = np.unravel_index(np.argmax(np.abs(patterns[k])), patterns[k].shape)
        if patterns[k][idx] < 0:
            patterns[k] *= -1.0
            pcs[:, k] *= -1.0

    return patterns, pcs, var_frac, s


# --------------------------------------------------------------------------- #
# Plotting
# --------------------------------------------------------------------------- #
def plot_eof(patterns, pcs, var_frac, lat, lon, years,
             path: Path = OUT_PNG, season: str = SEASON, level: float = LEVEL_HPA):
    path.parent.mkdir(parents=True, exist_ok=True)

    eof1 = patterns[0]
    pc1 = pcs[:, 0]

    fig = plt.figure(figsize=(12.0, 7.6))
    gs = fig.add_gridspec(2, 2, width_ratios=[2.35, 1.0], height_ratios=[1.25, 1.0],
                          hspace=0.32, wspace=0.24, left=0.07, right=0.965,
                          top=0.845, bottom=0.09)
    ax_map = fig.add_subplot(gs[:, 0])
    ax_pc = fig.add_subplot(gs[0, 1])
    ax_scree = fig.add_subplot(gs[1, 1])

    # ---------------- spatial pattern (leading EOF) ----------------------- #
    vmax = float(np.nanmax(np.abs(eof1)))
    step = 10.0
    for cand in (1.0, 2.0, 2.5, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0, 15.0, 20.0, 25.0, 40.0):
        if vmax / cand <= 10.0:
            step = cand
            break
    nst = int(np.ceil(vmax / step))
    levels = np.arange(-nst, nst + 0.5, 1) * step
    cf = ax_map.contourf(lon, lat, eof1, levels=levels, cmap="RdBu_r", extend="both")
    cs = ax_map.contour(lon, lat, eof1, levels=levels, colors="k", linewidths=0.5)
    ax_map.clabel(cs, levels=levels[1::2], fmt="%.0f", fontsize=7.5, inline=True)
    cb = fig.colorbar(cf, ax=ax_map, orientation="horizontal", pad=0.09,
                      fraction=0.055, aspect=38)
    cb.set_label("EOF1 amplitude (gpm per 1 std of PC1)", fontsize=9)

    ax_map.set_xlabel("Longitude (°E)", fontsize=10)
    ax_map.set_ylabel("Latitude (°N)", fontsize=10)
    ax_map.set_title(
        f"Leading EOF of {level:.0f} hPa geopotential height — {season} means "
        f"(20–90°N, 80°W–40°E)\n"
        f"EOF1 explains {100 * var_frac[0]:.1f}% of the total variance "
        f"({eof1.size} grid points, {pc1.size} winters)",
        fontsize=11, fontweight="bold", pad=8,
    )
    ax_map.set_xlim(lon.min(), lon.max())
    ax_map.set_ylim(lat.min(), lat.max())
    ax_map.grid(True, linestyle=":", linewidth=0.5, alpha=0.5)
    # reference cities give the map a geographic anchor
    for name, la, lo in [("Reykjavík", 64.1, -21.9), ("Lisbon", 38.7, -9.1),
                         ("Berlin", 52.5, 13.4), ("Moscow", 55.8, 37.6)]:
        if lon.min() <= lo <= lon.max() and lat.min() <= la <= lat.max():
            ax_map.plot(lo, la, marker="o", ms=3.2, color="k", alpha=0.75)
            ax_map.annotate(name, (lo, la), textcoords="offset points",
                            xytext=(3, 3), fontsize=7, alpha=0.8)

    # ---------------- PC1 time series ------------------------------------- #
    ax_pc.axhline(0.0, color="k", linewidth=0.7)
    ax_pc.bar(years, pc1, width=0.72, color=np.where(pc1 >= 0, "#c0392b", "#2166ac"),
              edgecolor="none")
    ax_pc.set_xlim(years.min() - 0.8, years.max() + 0.8)
    ax_pc.set_ylabel("PC1 (standardised)", fontsize=9)
    ax_pc.set_title("PC1 time series", fontsize=10.5, fontweight="bold")
    ax_pc.tick_params(labelsize=8)
    ax_pc.grid(True, linestyle=":", linewidth=0.5, alpha=0.5)

    # ---------------- scree plot (variance explained) --------------------- #
    nmax = min(10, len(var_frac))
    k = np.arange(1, nmax + 1)
    vf = 100 * var_frac[:nmax]
    ax_scree.bar(k, vf, color="#7f8c8d", edgecolor="none", width=0.6)
    ax_scree.set_xticks(k)
    ax_scree.set_xlabel("EOF mode rank", fontsize=9)
    ax_scree.set_ylabel("Variance explained (%)", fontsize=9)
    ax_scree.set_title("Scree spectrum (first 10 modes)", fontsize=10.5,
                       fontweight="bold")
    ax_scree.tick_params(labelsize=8)
    for kk, vv in zip(k, vf):
        ax_scree.text(kk, vv + 0.9, f"{vv:.0f}", ha="center", va="bottom", fontsize=7)
    ax_scree.set_ylim(0, vf[0] * 1.22)
    ax_scree.grid(True, axis="y", linestyle=":", linewidth=0.5, alpha=0.5)

    fig.suptitle("Standard (cos(lat)-weighted) EOF analysis of DJF 500 hPa height",
                 fontsize=13.5, fontweight="bold", y=0.975)

    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


# --------------------------------------------------------------------------- #
def main():
    field, lat, lon, years = read_field(DATA_FILE)
    print(f"field: {field.shape} (time, lat, lon) | lat {lat.min()}–{lat.max()}°N | "
          f"lon {lon.min()}–{lon.max()}°E | winters {years.min()}–{years.max()}")

    patterns, pcs, var_frac, svals = eof_analysis(field, lat, lon, NMODE)

    print("Variance explained by the first %d EOFs: %s"
          % (NMODE, ", ".join(f"{100 * v:.2f}%" for v in var_frac[:NMODE])))
    eof1 = patterns[0]
    print(f"EOF1 amplitude range: {eof1.min():.1f} … {eof1.max():.1f} gpm "
          f"(per 1 std of PC1)")
    ilat, ilon = np.unravel_index(np.argmax(np.abs(eof1)), eof1.shape)
    print(f"EOF1 absolute maximum at {lat[ilat]:.1f}°N, {lon[ilon]:.1f}°E "
          f"({eof1[ilat, ilon]:.1f} gpm)")

    out = plot_eof(patterns, pcs, var_frac, lat, lon, years, OUT_PNG)
    print(f"figure saved to: {out}")


if __name__ == "__main__":
    main()
