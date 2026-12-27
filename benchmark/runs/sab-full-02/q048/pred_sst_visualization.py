"""
Leading Empirical Orthogonal Function (EOF) of winter-time sea surface
temperature anomalies in the central and northern Pacific.

Data
----
benchmark/datasets/sea_surface_temperature/sst_anom.nc
    sst(time, latitude, longitude)  [degC]  NDJFM (Nov-Mar) mean SST anomalies
    50 winters spanning Nov 1962 - Mar 2012
    latitude    : 22.5S - 62.5N   (5 deg spacing)  -> central + northern Pacific
    longitude   : 117.5E - 262.5E (97.5W) (5 deg spacing)

Method
------
1.  Mask land / missing grid points (missing_value = 1e20).
2.  Remove the temporal mean of every grid point (anomalies about their own
    1962-2012 winter mean).
3.  Area weight each grid point with sqrt(cos(latitude)) so that the
    converging meridians of the regular lat-lon grid do not overweight the
    high latitudes.
4.  Singular value decomposition  Xw = U S V^T  of the (time x space)
    anomaly matrix -> EOFs = rows of V^T, principal components = U * S,
    explained variance fraction = S^2 / sum(S^2).
5.  EOF1 is scaled to physical units (degC per one standard deviation of
    PC1):  pattern = V1 * S1 / sqrt(N_time)   (equivalent to the regression
    map of the SST anomalies onto the normalised PC1).
    Sign convention: the pattern is oriented so that its spatial mean over
    the ocean is positive (i.e. positive PC1 = basin-wide warm anomalies).

Output
------
pred_results/sst_visualization_pred.png  : EOF1 map + PC1 time series
"""

from __future__ import annotations

import os
import sys

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import TwoSlopeNorm
import matplotlib.patches as mpatches

HERE = os.path.dirname(os.path.abspath(__file__))
DATASET = os.path.join(
    HERE, "benchmark", "datasets", "sea_surface_temperature", "sst_anom.nc"
)
OUTDIR = os.path.join(HERE, "pred_results")
OUTFILE = os.path.join(OUTDIR, "sst_visualization_pred.png")

# ----------------------------------------------------------------------------
# 0. analysis domain: central and northern Pacific
# ----------------------------------------------------------------------------
LAT_MIN, LAT_MAX = -25.0, 65.0        # covers the whole basin in the file
LON_MIN, LON_MAX = 110.0, 265.0       # 110E ... 95W  (Pacific, 0-360 convention)
MISSING_THRESHOLD = 1.0e10            # |value| above this -> missing
LAND_COLOR = "#d9d9d9"                # fill used for land / undefined cells


# ----------------------------------------------------------------------------
# 1. read the netCDF file (no xarray / netCDF4 needed)
# ----------------------------------------------------------------------------
def _pad(s):
    """Bytes -> str for netCDF char attributes."""
    if isinstance(s, bytes):
        return s.decode("utf-8", "replace")
    return str(s)


def read_dataset(path):
    """Return (time_days, time_units, lat, lon, sst(time, lat, lon)) as floats."""
    # --- preferred: xarray, if it happens to be installed -------------------
    try:
        import xarray as xr

        ds = xr.open_dataset(path)
        var = "sst" if "sst" in ds else list(ds.data_vars)[0]
        da = ds[var]
        lat = np.asarray(da["latitude"].values, float)
        lon = np.asarray(da["longitude"].values, float)
        tvals = np.asarray(da["time"].values, float)
        sst = np.asarray(da.values, float)
        units = _pad(da["time"].attrs.get("units", "days since 1800-1-1 00:00:00"))
        return tvals, units, lat, lon, sst
    except Exception:
        pass

    # --- general fallback: scipy.io.netcdf_file (classic netCDF-3) ----------
    try:
        from scipy.io import netcdf_file

        with netcdf_file(path, "r", mmap=False) as f:
            lat = np.asarray(f.variables["latitude"][:], float).ravel()
            lon = np.asarray(f.variables["longitude"][:], float).ravel()
            tvals = np.asarray(f.variables["time"][:], float).ravel()
            sst = np.asarray(f.variables["sst"][:], float)
            units = _pad(
                f.variables["time"]._attributes.get(
                    "units", b"days since 1800-1-1 00:00:00"
                )
            )
            mv = f.variables["sst"]._attributes.get("missing_value", None)
            if mv is not None:
                try:
                    sst[np.isclose(sst, float(np.asarray(mv).ravel()[0]))] = np.nan
                except Exception:
                    pass
        return tvals, units, lat, lon, sst
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Cannot read {path}: {exc}")


def read_dataset_dispatch(path):
    tvals, units, lat, lon, sst = read_dataset(path)
    sst = np.array(sst, dtype=float, copy=True)
    sst[~np.isfinite(sst)] = np.nan
    sst[np.abs(sst) > MISSING_THRESHOLD] = np.nan
    return tvals, units, lat, lon, sst


def winter_labels(tvals, units, n):
    """Winter (Nov-Mar) centre years, derived from the time axis if possible."""
    try:
        import datetime as dt

        base = dt.datetime(1800, 1, 1)
        if "since" in units.lower():
            ref = units.lower().split("since")[1].strip().split()[0]
            y, m, d = [int(p) for p in (ref.split("-") + ["1", "1"])[:3]]
            base = dt.datetime(y, m, d)
        dates = [base + dt.timedelta(days=float(v)) for v in tvals]
        return [d.year for d in dates], f"{dates[0].year}/{dates[0].month:02d}-" \
                                      f"{dates[-1].year}/{dates[-1].month:02d}"
    except Exception:
        return list(range(1, n + 1)), "winter index"


# ----------------------------------------------------------------------------
# 2. EOF analysis
# ----------------------------------------------------------------------------
def leading_eof(sst, lat, lon):
    """Area-weighted EOF1 of the (time, lat, lon) anomaly field."""
    valid = np.isfinite(sst).all(axis=0)          # grid points always ice/land free
    nlat, nlon = valid.shape

    X = sst[:, valid]                             # (ntime, npoints)
    X = X - X.mean(axis=0, keepdims=True)         # anomalies about their own mean

    # area weight sqrt(cos(lat)) ; weights as a (ntime, npoints) factor
    w2d = np.sqrt(np.cos(np.deg2rad(lat)))[:, None] * np.ones((1, nlon))
    w = w2d[valid]
    Xw = X * w

    U, S, Vt = np.linalg.svd(Xw, full_matrices=False)
    ntime = X.shape[0]
    var_frac = S ** 2 / np.sum(S ** 2)

    # un-weight the spatial pattern, scale to degC per 1 std of the PC
    eof1 = Vt[0] / w * (S[0] / np.sqrt(ntime))
    pc1 = U[:, 0] * S[0]                          # expansion coefficient
    pc1 = pc1 / pc1.std(ddof=1)                   # normalised to unit variance

    if np.nanmean(eof1) < 0:                      # deterministic sign convention
        eof1, pc1 = -eof1, -pc1

    eof1_map = np.full((nlat, nlon), np.nan)
    eof1_map[valid] = eof1
    return eof1_map, pc1, var_frac


# ----------------------------------------------------------------------------
# 3. plotting
# ----------------------------------------------------------------------------
def plot(eof1_map, pc1, var_frac, lat, lon, years, span, outfile):
    os.makedirs(os.path.dirname(outfile), exist_ok=True)

    cmap = plt.get_cmap("RdBu_r").copy()
    cmap.set_bad(LAND_COLOR)                       # land / missing cells
    vmax = np.nanmax(np.abs(eof1_map))
    norm = TwoSlopeNorm(vmin=-vmax, vcenter=0.0, vmax=vmax)
    levels = np.linspace(-vmax, vmax, 25)

    lon2d, lat2d = np.meshgrid(lon, lat)

    fig = plt.figure(figsize=(13.0, 7.6), dpi=180)
    gs = fig.add_gridspec(
        2, 1, height_ratios=[2.55, 1.0], hspace=0.42,
        left=0.075, right=0.90, top=0.90, bottom=0.075,
    )
    ax = fig.add_subplot(gs[0])
    axp = fig.add_subplot(gs[1])

    # --- panel (a): EOF1 spatial pattern -----------------------------------
    ax.set_facecolor(LAND_COLOR)   # masked cells show up as land / no data
    cf = ax.contourf(lon2d, lat2d, eof1_map, levels=levels, norm=norm,
                     cmap=cmap, extend="both", zorder=2)
    cs = ax.contour(lon2d, lat2d, eof1_map, levels=levels[::4], colors="k",
                    linewidths=0.35, alpha=0.45, zorder=3)
    ax.clabel(cs, inline=True, fontsize=6.5, fmt="%.2f")

    ax.set_xlim(lon.min() - 2.5, lon.max() + 2.5)
    ax.set_ylim(lat.min() - 2.5, lat.max() + 2.5)
    ax.set_xticks([120, 150, 180, 210, 240, 262.5])
    ax.set_xticklabels(["120°E", "150°E", "180°", "150°W", "120°W", "97.5°W"],
                       fontsize=9)
    ax.set_yticks([-20, -10, 0, 10, 20, 30, 40, 50, 60])
    ax.set_yticklabels(["20°S", "10°S", "0°", "10°N", "20°N", "30°N", "40°N",
                        "50°N", "60°N"], fontsize=9)
    ax.set_xlabel("Longitude", fontsize=10)
    ax.set_ylabel("Latitude", fontsize=10)
    ax.set_title(
        "Leading EOF (EOF1) of winter (NDJFM) SST anomalies — "
        "central & northern Pacific\n"
        f"area-weighted (√cosφ) SVD of {len(years)} winters ({span}); "
        f"explained variance = {100 * var_frac[0]:.1f}%",
        fontsize=12.5, fontweight="bold", pad=10,
    )
    ax.grid(True, linewidth=0.3, color="0.6", alpha=0.35)

    cax = fig.add_axes([0.915, 0.36, 0.017, 0.5])
    cb = fig.colorbar(cf, cax=cax)
    cb.set_label("EOF1 amplitude (°C per 1 σ of PC1)", fontsize=10)
    cb.ax.tick_params(labelsize=8.5)

    ax.legend(
        handles=[mpatches.Patch(facecolor=LAND_COLOR, edgecolor="0.45",
                                label="land / no data")],
        loc="upper right", fontsize=8.5, framealpha=1.0, edgecolor="0.45",
    )

    # --- panel (b): principal component 1 ----------------------------------
    x = np.asarray(years, float)
    axp.axhline(0, color="0.4", lw=0.8)
    axp.plot(x, pc1, color="#1f6fb4", lw=1.5, marker="o", ms=3)
    axp.fill_between(x, 0, pc1, where=pc1 >= 0, color="#c0392b", alpha=0.22)
    axp.fill_between(x, 0, pc1, where=pc1 < 0, color="#2e6da4", alpha=0.22)
    # 5-year running mean
    if len(pc1) >= 5:
        k = 5
        sm = np.convolve(pc1, np.ones(k) / k, mode="same")
        axp.plot(x[k // 2 : -(k // 2)], sm[k // 2 : -(k // 2)], color="k",
                 lw=1.6, label="5-winter running mean")
        axp.legend(loc="upper left", fontsize=8.5, framealpha=0.9)
    axp.set_xlim(x.min() - 0.5, x.max() + 0.5)
    axp.set_xlabel("Winter (year of January)", fontsize=10)
    axp.set_ylabel("PC1 (normalised, σ)", fontsize=10)
    axp.set_title("Principal component 1 (normalised expansion coefficient)",
                  fontsize=11, fontweight="bold")
    axp.grid(True, linewidth=0.3, color="0.6", alpha=0.35)
    axp.tick_params(labelsize=9)

    fig.savefig(outfile, dpi=180, facecolor="white")
    plt.close(fig)
    return outfile


# ----------------------------------------------------------------------------
# 4. main
# ----------------------------------------------------------------------------
def main():
    if not os.path.exists(DATASET):
        sys.exit(f"dataset not found: {DATASET}")

    tvals, units, lat, lon, sst = read_dataset_dispatch(DATASET)

    # restrict to the central and northern Pacific domain
    ok_lat = (lat >= LAT_MIN) & (lat <= LAT_MAX)
    ok_lon = (lon >= LON_MIN) & (lon <= LON_MAX)
    lat, lon = lat[ok_lat], lon[ok_lon]
    sst = sst[:, ok_lat, :][:, :, ok_lon]

    years, span = winter_labels(tvals, units, sst.shape[0])

    eof1_map, pc1, var_frac = leading_eof(sst, lat, lon)

    print(f"dataset          : {DATASET}")
    print(f"time             : {sst.shape[0]} winters  ({span})")
    print(f"grid             : {len(lat)} lat x {len(lon)} lon "
          f"({lat.min():.1f} to {lat.max():.1f}, "
          f"{lon.min():.1f} to {lon.max():.1f})")
    print(f"ocean grid points: {int(np.isfinite(eof1_map).sum())} / {eof1_map.size}")
    print("explained variance (first 5 modes): "
          + ", ".join(f"{100 * v:.2f}%" for v in var_frac[:5]))
    print(f"EOF1 amplitude   : {np.nanmin(eof1_map):+.3f} .. "
          f"{np.nanmax(eof1_map):+.3f} degC per 1 sigma of PC1")
    print(f"PC1              : std = {pc1.std(ddof=1):.2f}, "
          f"min = {pc1.min():+.2f}, max = {pc1.max():+.2f}")

    out = plot(eof1_map, pc1, var_frac, lat, lon, years, span, OUTFILE)
    print(f"saved figure     : {out}")


if __name__ == "__main__":
    main()
