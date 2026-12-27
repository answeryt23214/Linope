"""Time series of OGGM mass balance for glacier RGI60-11.00001 (1960-2020).

The glacier directory is the pre-processed OGGM data shipped in
``benchmark/datasets/ocean_glacier`` (``per_glacier/RGI60-11/RGI60-11.00/
RGI60-11.00001.tar.gz``).  The mass balance is computed with the
``MultipleFlowlineMassBalance`` model: one temperature-index mass-balance
model per elevation-band flowline, using the calibrated parameters stored in
``mb_calib.json`` of the glacier directory, applied to the model flowlines of
the glacier.

Output: ``pred_results/plotting_surface_mass_pred.png``
"""

import os
import pathlib
import shutil
import tarfile

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def _ensure_oggm_home():
    """OGGM creates ``~/.oggm`` when imported; fall back to a local dir."""
    try:
        (pathlib.Path.home() / ".oggm").mkdir(parents=True, exist_ok=True)
        return
    except Exception:  # pragma: no cover - only for read-only home dirs
        pass
    local = pathlib.Path(__file__).resolve().parent / ".oggm_home"
    local.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(local)
    os.environ["USERPROFILE"] = str(local)
    os.environ["APPDATA"] = str(local)


_ensure_oggm_home()

from oggm import cfg, workflow  # noqa: E402
from oggm.core import massbalance  # noqa: E402

RGI_ID = "RGI60-11.00001"
YEAR_START = 1960
YEAR_END = 2020

HERE = os.path.dirname(os.path.abspath(__file__))
WORKING_DIR = os.path.join(HERE, "benchmark", "datasets", "ocean_glacier")
OUT_FILE = os.path.join(HERE, "pred_results",
                        "plotting_surface_mass_pred.png")


def _extract_tar(tar_file, dest_dir):
    """Extract a tarball into ``dest_dir``.

    A common top level folder (``<rgi_id>/``) is stripped so that the files
    end up directly in ``dest_dir``.
    """
    dest_dir = os.path.abspath(dest_dir)
    os.makedirs(dest_dir, exist_ok=True)
    with tarfile.open(tar_file) as tf:
        members = [m for m in tf.getmembers() if m.isfile()]
        names = [m.name.replace("\\", "/") for m in members]
        tops = {n.split("/")[0] for n in names}
        strip = len(tops) == 1 and all("/" in n for n in names)
        for member, name in zip(members, names):
            if strip:
                name = name.split("/", 1)[1]
            target = os.path.join(dest_dir, *name.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with tf.extractfile(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def prepare_gdir():
    """Open the pre-processed glacier directory (extracting tars if needed)."""
    cfg.initialize(logging_level="WARNING")
    cfg.PARAMS["use_multiprocessing"] = False
    # The extracted outline shapefile is read directly (GDAL's ``tar://``
    # handler is not reliable on every platform).
    cfg.PARAMS["use_tar_shapefiles"] = False
    cfg.PATHS["working_dir"] = WORKING_DIR

    gdir_dir = os.path.join(WORKING_DIR, "per_glacier", RGI_ID[:-6],
                            RGI_ID[:-3], RGI_ID)
    if not os.path.isfile(os.path.join(gdir_dir, "climate_historical.nc")):
        _extract_tar(gdir_dir + ".tar.gz", gdir_dir)
    if not os.path.isfile(os.path.join(gdir_dir, "outlines.shp")):
        _extract_tar(os.path.join(gdir_dir, "outlines.tar.gz"), gdir_dir)

    gdirs = workflow.init_glacier_directories([RGI_ID])
    return gdirs[0]


def compute_mass_balance(gdir, years):
    """Annual specific MB [mm w.e. yr-1] from MultipleFlowlineMassBalance."""
    mb_model = massbalance.MultipleFlowlineMassBalance(gdir)
    # The climate time series of the glacier directory ends in 2019: only
    # compute the years covered by the data.
    years = np.asarray([y for y in years if mb_model.is_year_valid(y)],
                       dtype=int)
    mb = np.asarray(mb_model.get_specific_mb(year=years), dtype=float)
    return years, mb


def make_plot(years, mb, out_file):
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(years, mb, color="#1f77b4", lw=1.6, marker="o", ms=3.5,
            label="Annual specific MB (MultipleFlowlineMassBalance)")
    ax.axhline(0.0, color="k", lw=0.8, ls="--")
    ax.set_xlim(YEAR_START, YEAR_END)
    ax.set_xticks(np.arange(YEAR_START, YEAR_END + 1, 10))
    ax.set_xlabel("Year")
    ax.set_ylabel("Specific mass balance (mm w.e. yr$^{-1}$)")
    ax.set_title(
        "OGGM glacier mass balance - {}\n"
        "MultipleFlowlineMassBalance ({} - {})".format(
            RGI_ID, int(years.min()), int(years.max())))
    ax.grid(alpha=0.3, lw=0.6)
    ax.legend(loc="lower left", frameon=False)
    fig.tight_layout()
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    fig.savefig(out_file, dpi=150)
    plt.close(fig)


def main():
    gdir = prepare_gdir()
    requested = np.arange(YEAR_START, YEAR_END + 1)
    years, mb = compute_mass_balance(gdir, requested)
    make_plot(years, mb, OUT_FILE)

    print("glacier: {} (area {:.3f} km2)".format(gdir.rgi_id,
                                                 gdir.rgi_area_km2))
    print("requested years: {}-{}".format(YEAR_START, YEAR_END))
    print("plotted years: {}-{} ({} values)".format(years[0], years[-1],
                                                    len(mb)))
    print("mean specific MB: {:.1f} mm w.e. yr-1".format(np.nanmean(mb)))
    print("saved: {}".format(OUT_FILE))


if __name__ == "__main__":
    main()
