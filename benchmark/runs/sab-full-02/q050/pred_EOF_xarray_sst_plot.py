#!/usr/bin/env python
"""Leading EOF analysis of winter (NDJFM) Pacific SST anomalies.

Loads ``benchmark/datasets/EOF_xarray_sst/sst_ndjfm_anom.nc``, applies
square-root cosine latitude weighting, computes the leading empirical
orthogonal function / principal component, and saves the normalized PC1
time series to ``pred_results/EOF_xarray_sst.png``.
"""

import os
from datetime import datetime, timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

DATA_PATH = "benchmark/datasets/EOF_xarray_sst/sst_ndjfm_anom.nc"
OUT_PATH = "pred_results/EOF_xarray_sst.png"


def compute_pc1_xarray_eofs():
    """Use xarray + eofs when available (matches the reference formulation)."""
    import xarray as xr
    from eofs.xarray import Eof

    ds = xr.open_dataset(DATA_PATH)
    sst = ds["sst"]

    # Square-root of cosine latitude area weights.
    coslat = np.cos(np.deg2rad(sst.coords["latitude"].values))
    wgts = np.sqrt(coslat)[..., np.newaxis]
    solver = Eof(sst, weights=wgts)

    # Leading PC normalized to unit variance.
    pc1 = solver.pcs(npcs=1, pcscaling=1)
    time = pc1.coords[pc1.dims[0]].values
    pc_vals = np.asarray(pc1[:, 0].values, dtype=float)
    return time, pc_vals


def compute_pc1_numpy_fallback():
    """Pure NumPy/SciPy implementation of the weighted EOF calculation.

    This is numerically equivalent to the xarray/eofs calculation (SVD of
    the weighted, time-mean-removed anomaly field) and is used when xarray
    or eofs is not installed in the runtime environment.
    """
    try:
        from scipy.io import netcdf_file
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "This script needs either xarray+eofs or scipy to read the NetCDF file."
        ) from exc

    nc = netcdf_file(DATA_PATH, "r", mmap=False)
    try:
        time_raw = nc.variables["time"][:].astype(float)
        lat = nc.variables["latitude"][:].astype(float)
        lon = nc.variables["longitude"][:].astype(float)
        sst = nc.variables["sst"][:].astype(float)
    finally:
        nc.close()

    # Missing values over land are stored as a large fill value.
    missing = (sst > 1.0e19) | ~np.isfinite(sst)
    valid = ~missing[0]  # land mask is constant in time

    lat2d, lon2d = np.meshgrid(lat, lon, indexing="ij")
    lat_valid = lat2d[valid]

    # Time-mean anomalies at every ocean grid point.
    data = sst[:, valid]
    data = data - data.mean(axis=0, keepdims=True)

    # Square-root of cosine latitude weighting.
    weights = np.sqrt(np.cos(np.deg2rad(lat_valid)))
    data_weighted = data * weights[np.newaxis, :]

    # Leading singular triplet; PC1 is U[:, 0] * s[0].
    u, s, _ = np.linalg.svd(data_weighted, full_matrices=False)
    pc = u[:, 0] * s[0]

    # Normalize the PC time series to unit variance.
    pc = pc / pc.std(ddof=1)

    # Make the sign physically meaningful: El Nino winters are positive.
    tropical_east = valid & (lat2d >= -5) & (lat2d <= 5) & (lon2d >= 190) & (lon2d <= 240)
    if tropical_east.any():
        nino_index = sst[:, tropical_east].mean(axis=1)
        if np.corrcoef(pc, nino_index)[0, 1] < 0:
            pc = -pc

    # Decode CF time coordinate "days since 1800-1-1 00:00:00".
    epoch = datetime(1800, 1, 1)
    dates = [epoch + timedelta(days=float(d)) for d in time_raw]
    return dates, pc


def main():
    try:
        time, pc = compute_pc1_xarray_eofs()
    except (ImportError, ModuleNotFoundError):
        time, pc = compute_pc1_numpy_fallback()

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)

    plt.figure()
    plt.plot(time, pc, color="b", linewidth=2)
    ax = plt.gca()
    ax.axhline(0, color="k")
    ax.set_ylim(-3, 3)
    ax.set_xlabel("Year")
    ax.set_ylabel("Normalized Units")
    ax.set_title("PC1 Time Series", fontsize=16)
    plt.savefig(OUT_PATH)
    plt.close()


if __name__ == "__main__":
    main()
