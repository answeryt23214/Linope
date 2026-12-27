#!/usr/bin/env python
"""Plot the flowline mass balance of glacier RGI60-11.00001 for 2005 and 2010.

The script uses OGGM's ``MultipleFlowlineMassBalance`` model to compute the
annual mass balance (in mm w.e. per year) along the model flowline of
RGI60-11.00001 for the years 2005 and 2010 and plots it against elevation
(in m a.s.l.).

The glacier directory is looked up in ``benchmark/datasets/ocean_glacier``
(extracting the per-glacier tarball if only the archive is available).
If OGGM is not installed in the current Python environment, the script
falls back to a pure numpy/h5py implementation of OGGM's monthly
temperature-index mass-balance model using the very same glacier files
(climate_historical.nc, model_flowlines.pkl, mb_calib.json, ...).

Output:
    pred_results/plotting_flowline_mb_elevation_pred.png
"""

import gzip
import json
import os
import pickle
import sys
import tarfile
import types

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

RGI_ID = "RGI60-11.00001"
YEARS = [2005, 2010]
OUT_PNG = os.path.join("pred_results", "plotting_flowline_mb_elevation_pred.png")

HERE = os.path.dirname(os.path.abspath(__file__))

# Default OGGM global mass-balance parameters (see mb_calib.json)
DEFAULT_MB_PARAMS = {
    "temp_default_gradient": -0.0065,
    "temp_all_solid": 0.0,
    "temp_all_liq": 2.0,
    "temp_melt": -1.0,
}
# 365-day no-leap calendar (the calendar used by OGGM)
DAYS_IN_MONTH = np.array(
    [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31], dtype=float
)


# --------------------------------------------------------------------------
# Locate / extract the glacier directory
# --------------------------------------------------------------------------
def find_glacier_dir():
    """Return the path of the unpacked glacier directory for RGI60-11.00001."""
    dataset_dir = os.path.join(HERE, "benchmark", "datasets", "ocean_glacier")
    direct = [
        os.path.join(dataset_dir, RGI_ID),
        os.path.join(HERE, RGI_ID),
    ]
    for cand in direct:
        if os.path.isdir(cand) and os.path.exists(
            os.path.join(cand, "climate_historical.nc")
        ):
            return cand

    # Otherwise look for the per-glacier tarball and extract it
    tar_candidates = [
        os.path.join(
            dataset_dir, "per_glacier", "RGI60-11", "RGI60-11.00", RGI_ID + ".tar.gz"
        ),
        os.path.join(dataset_dir, "per_glacier", RGI_ID + ".tar.gz"),
    ]
    for tar_path in tar_candidates:
        if os.path.exists(tar_path):
            work_dir = os.path.join(HERE, "oggm_working_dir")
            os.makedirs(work_dir, exist_ok=True)
            extracted = os.path.join(work_dir, RGI_ID)
            if not os.path.isdir(extracted):
                with tarfile.open(tar_path, "r:gz") as tf:
                    tf.extractall(work_dir)
            if os.path.isdir(extracted):
                return extracted
            # tarball may not contain the top-level directory
            return work_dir

    raise FileNotFoundError(
        "Could not find the glacier directory or tarball for %s" % RGI_ID
    )


# --------------------------------------------------------------------------
# OGGM-based computation
# --------------------------------------------------------------------------
def compute_curves_with_oggm(gdir_path):
    """Compute MB curves using OGGM's MultipleFlowlineMassBalance."""
    from oggm import cfg, utils, workflow

    base_dir = os.path.dirname(os.path.abspath(gdir_path))
    rgi_id = os.path.basename(os.path.abspath(gdir_path))

    cfg.initialize(logging_level="WARNING")
    cfg.PARAMS["use_multiprocessing"] = False
    working_dir = os.path.join(HERE, "oggm_working_dir")
    os.makedirs(working_dir, exist_ok=True)
    cfg.PATHS["working_dir"] = working_dir

    gdir = utils.GlacierDirectory(rgi_id, base_dir=base_dir)

    # Make sure the present-time (model) flowlines are initialized
    if not os.path.exists(gdir.get_filepath("model_flowlines")):
        workflow.init_present_time_glacier(gdir)

    fls = gdir.read_pickle("model_flowlines")

    try:
        from oggm.core.massbalance import MultipleFlowlineMassBalance
    except Exception:  # pragma: no cover - very old OGGM layout
        from oggm.core import massbalance as _mb

        MultipleFlowlineMassBalance = _mb.MultipleFlowlineMassBalance

    try:
        mb_mod = MultipleFlowlineMassBalance(
            gdir, fls=fls, use_inversion_flowlines=False
        )
    except TypeError:
        mb_mod = MultipleFlowlineMassBalance(gdir, fls=fls)

    heights = np.asarray(fls[0].surface_h, dtype=float)
    curves = {}
    for year in YEARS:
        try:
            mb = mb_mod.get_annual_mb(heights, year=year, fl_id=0)
        except TypeError:
            mb = mb_mod.get_annual_mb(heights, year=year)
        # get_annual_mb returns m w.e. per year -> convert to mm w.e. per year
        curves[year] = np.asarray(mb, dtype=float) * 1000.0
    return heights, curves


# --------------------------------------------------------------------------
# Pure-python fallback (no OGGM installation required)
# --------------------------------------------------------------------------
class _PickleStub(object):
    """Placeholder object used to unpickle OGGM flowline objects without OGGM."""

    def __init__(self, *args, **kwargs):
        self.__dict__["_args"] = args

    def __setstate__(self, state):
        if isinstance(state, dict):
            self.__dict__.update(state)
        else:
            self.__dict__["_state"] = state

    def __reduce__(self):
        return (self.__class__, ())

    def __getattr__(self, item):
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        if item == "_args":
            raise AttributeError(item)
        return lambda *a, **k: _PickleStub()


_STUB_CACHE = {}


def _make_stub_class(module, name):
    key = (module, name)
    if key not in _STUB_CACHE:
        _STUB_CACHE[key] = type(name, (_PickleStub,), {"__module__": module})
    return _STUB_CACHE[key]


class _StubUnpickler(pickle.Unpickler):
    """Unpickler that maps OGGM/shapely/salem objects onto generic stubs."""

    _REAL = ("numpy", "builtins", "collections", "copyreg", "datetime",
             "_codecs", "codecs")

    def find_class(self, module, name):
        if module.split(".")[0] in self._REAL:
            return super(_StubUnpickler, self).find_class(module, name)
        return _make_stub_class(module, name)


def _load_flowline_pickle(path):
    """Read an OGGM pickled flowline file (optionally gzip-compressed)."""
    with open(path, "rb") as fh:
        magic = fh.read(2)
    if magic == b"\x1f\x8b":
        with gzip.open(path, "rb") as fh:
            obj = _StubUnpickler(fh).load()
    else:
        with open(path, "rb") as fh:
            obj = _StubUnpickler(fh).load()
    if isinstance(obj, (list, tuple)):
        return list(obj)
    return [obj]


def _read_netcdf_1d(path, names):
    """Read 1-D variables from a NetCDF4 (HDF5) file with h5py."""
    try:
        import h5py
    except ImportError:  # pragma: no cover
        from scipy.io import netcdf_file

        with netcdf_file(path, "r", mmap=False) as nc:
            out = {k: np.array(nc.variables[k][()], dtype=float) for k in names}
            attrs = {
                "ref_hgt": float(nc.variables["ref_hgt"][()])
                if "ref_hgt" in nc.variables
                else float(nc._attributes.get("ref_hgt", 0.0))
            }
        return out, attrs

    out = {}
    attrs = {}
    with h5py.File(path, "r") as h5:
        for name in names:
            out[name] = np.array(h5[name][()], dtype=float)
        for key in ("ref_hgt", "yr_0", "yr_1"):
            if key in h5.attrs:
                val = np.atleast_1d(h5.attrs[key])
                attrs[key] = float(val[0])
    return out, attrs


def _monthly_mb(year, heights, temp_year, prcp_year, ref_hgt, params):
    """OGGM-style monthly temperature-index mass balance (mm w.e. per year)."""
    gradient = params["temp_default_gradient"]
    t_solid = params["temp_all_solid"]
    t_liq = params["temp_all_liq"]
    t_melt = params["temp_melt"]
    melt_f = params["melt_f"]
    prcp_fac = params["prcp_fac"]
    temp_bias = params["temp_bias"]
    bias = params.get("bias", 0.0) or 0.0

    # monthly temperature at the requested elevations: (12, n_heights)
    temp = (temp_year + temp_bias)[:, None] + gradient * (
        heights[None, :] - ref_hgt
    )
    prcp = prcp_year[:, None] * np.ones_like(temp)

    # solid precipitation fraction (1 below temp_all_solid, 0 above temp_all_liq)
    if t_liq == t_solid:
        solid = (temp <= t_solid).astype(float)
    else:
        solid = np.clip((t_liq - temp) / (t_liq - t_solid), 0.0, 1.0)

    acc = prcp * solid * prcp_fac
    melt = melt_f * np.clip(temp - t_melt, 0.0, None) * DAYS_IN_MONTH[:, None]
    annual_mm = (acc - melt).sum(axis=0) + bias
    return annual_mm


def compute_curves_fallback(gdir_path):
    """Compute MB curves directly from the OGGM glacier files."""
    climate_path = os.path.join(gdir_path, "climate_historical.nc")
    data, attrs = _read_netcdf_1d(climate_path, ["temp", "prcp", "time"])
    ref_hgt = attrs.get("ref_hgt", 0.0)

    temp = data["temp"].reshape(-1, 12)
    prcp = data["prcp"].reshape(-1, 12)
    time = data["time"]
    # OGGM climate files start in January of the first year
    try:
        import datetime

        origin = datetime.date(1801, 1, 1)
        first = origin + datetime.timedelta(days=int(round(time[0])))
        year0 = first.year
    except Exception:  # pragma: no cover
        year0 = int(attrs.get("yr_0", 1901))

    # Mass-balance calibration parameters
    params = dict(DEFAULT_MB_PARAMS)
    params.update({"melt_f": 4.5, "prcp_fac": 1.0, "temp_bias": 0.0, "bias": 0.0})
    calib_path = os.path.join(gdir_path, "mb_calib.json")
    if os.path.exists(calib_path):
        with open(calib_path, "r") as fh:
            calib = json.load(fh)
        params.update(calib.get("mb_global_params", {}))
        for key in ("melt_f", "prcp_fac", "temp_bias", "bias"):
            if calib.get(key) is not None:
                params[key] = float(calib[key])

    # Flowline geometry
    fls = _load_flowline_pickle(os.path.join(gdir_path, "model_flowlines.pkl"))
    fl = fls[0]
    heights = getattr(fl, "_surface_h", None)
    if heights is None:
        heights = getattr(fl, "surface_h", None)
    heights = np.asarray(heights, dtype=float)

    curves = {}
    for year in YEARS:
        idx = int(year) - int(year0)
        if idx < 0 or idx >= temp.shape[0]:
            raise ValueError("Year %s not available in climate file" % year)
        curves[year] = _monthly_mb(
            year, heights, temp[idx], prcp[idx], ref_hgt, params
        )
    return heights, curves


def compute_curves(gdir_path):
    """Use OGGM if available, otherwise use the numpy fallback."""
    try:
        import oggm  # noqa: F401

        return compute_curves_with_oggm(gdir_path)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, (FileNotFoundError,)):
            raise
        print(
            "OGGM not usable (%s: %s); using built-in monthly MB "
            "implementation." % (type(exc).__name__, exc)
        )
        return compute_curves_fallback(gdir_path)


# --------------------------------------------------------------------------
# Plotting
# --------------------------------------------------------------------------
def make_plot(heights, curves):
    fig, ax = plt.subplots(figsize=(8, 5.5))

    order = np.argsort(heights)
    hs = heights[order]
    for year in YEARS:
        mb = curves[year][order]
        ax.plot(hs, mb, label="%d" % year, linewidth=2.0)

    ax.set_xlabel("Elevation (m a.s.l.)")
    ax.set_ylabel("Mass balance (mm w.e. per year)")
    ax.set_title(
        "RGI60-11.00001 flowline mass balance: 2005 vs 2010\n"
        "(MultipleFlowlineMassBalance)"
    )
    ax.legend(title="Year", loc="lower right")
    ax.grid(True, alpha=0.3)
    fig.tight_layout()

    out_path = os.path.join(HERE, OUT_PNG)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    return out_path


def main():
    gdir_path = find_glacier_dir()
    print("Glacier directory:", gdir_path)
    heights, curves = compute_curves(gdir_path)
    out = make_plot(heights, curves)
    print("Saved plot to:", out)
    for year in YEARS:
        mb = curves[year]
        print(
            "  %d: MB range %.1f .. %.1f mm w.e./yr over %d m .. %d m elevation"
            % (year, mb.min(), mb.max(), heights.min(), heights.max())
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
