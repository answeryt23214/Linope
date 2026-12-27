"""Plot OGGM annual specific mass balance for RGI60-11.00001 (1960-2020).

The mass balance is computed with OGGM's MultipleFlowlineMassBalance model,
using the pre-processed glacier directory shipped under
``benchmark/datasets/ocean_glacier``.  The resulting time series is saved to
``pred_results/plotting_surface_mass_pred.png``.
"""

import os
import pathlib
import shutil
import tarfile

# Keep OGGM/Salem cache and configuration files inside the workspace.
_LOCAL_HOME = pathlib.Path(__file__).resolve().parent / ".oggm_home"
_LOCAL_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_LOCAL_HOME)
os.environ["USERPROFILE"] = str(_LOCAL_HOME)
os.environ["APPDATA"] = str(_LOCAL_HOME)
os.environ["SALEM_CACHE"] = str(_LOCAL_HOME / "salem_cache")
os.environ["MPLCONFIGDIR"] = str(_LOCAL_HOME / "matplotlib")

import numpy as np  # noqa: E402
import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from oggm import cfg, workflow  # noqa: E402
from oggm.core import massbalance  # noqa: E402


RGI_ID = "RGI60-11.00001"
YEAR_START = 1960
YEAR_END = 2020

HERE = pathlib.Path(__file__).resolve().parent
WORKING_DIR = HERE / "benchmark" / "datasets" / "ocean_glacier"
OUT_FILE = HERE / "pred_results" / "plotting_surface_mass_pred.png"


def _extract_tar(tar_file, dest_dir):
    """Extract a tarball, stripping a single common top-level directory."""
    dest_dir = pathlib.Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_file, "r:*") as tf:
        members = [m for m in tf.getmembers() if m.isfile()]
        names = [m.name.replace("\\", "/") for m in members]
        tops = {name.split("/")[0] for name in names}
        strip = len(tops) == 1 and all("/" in name for name in names)
        for member, name in zip(members, names):
            if strip:
                name = name.split("/", 1)[1]
            target = dest_dir.joinpath(*name.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)


def prepare_glacier_directory():
    """Return an initialized glacier directory for RGI60-11.00001."""
    cfg.initialize(logging_level="WARNING")
    cfg.PARAMS["use_multiprocessing"] = False
    cfg.PARAMS["use_tar_shapefiles"] = False
    cfg.PATHS["working_dir"] = str(WORKING_DIR)

    gdir_dir = (WORKING_DIR / "per_glacier" / RGI_ID[:-6] / RGI_ID[:-3] /
                RGI_ID)
    tar_file = gdir_dir.parent / (gdir_dir.name + ".tar.gz")
    if not (gdir_dir / "climate_historical.nc").is_file():
        _extract_tar(tar_file, gdir_dir)
    if not (gdir_dir / "outlines.shp").is_file():
        _extract_tar(gdir_dir / "outlines.tar.gz", gdir_dir)

    gdirs = workflow.init_glacier_directories([RGI_ID])
    return gdirs[0]


def compute_specific_mb(gdir):
    """Annual specific MB (mm w.e. yr-1) from MultipleFlowlineMassBalance."""
    mb_model = massbalance.MultipleFlowlineMassBalance(gdir)

    requested_years = np.arange(YEAR_START, YEAR_END + 1, dtype=int)
    years = np.array(
        [year for year in requested_years if mb_model.is_year_valid(year)],
        dtype=int,
    )
    mb = np.asarray(mb_model.get_specific_mb(year=years), dtype=float)
    return years, mb


def make_plot(years, mb, out_file):
    fig, ax = plt.subplots(figsize=(8, 6))
    ax.plot(years, mb, color="#1f77b4", linewidth=1.5)
    ax.set_xlim(YEAR_START, YEAR_END)
    ax.set_xticks(np.arange(YEAR_START, YEAR_END + 1, 10))
    ax.set_xlabel("Year")
    ax.set_ylabel("Specific MB (mm w.e.)")
    fig.tight_layout()

    out_file = pathlib.Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_file, dpi=150)
    plt.close(fig)


def main():
    gdir = prepare_glacier_directory()
    years, mb = compute_specific_mb(gdir)
    make_plot(years, mb, OUT_FILE)

    print("glacier: {}".format(gdir.rgi_id))
    print("plotted years: {}-{} ({} annual values)".format(
        int(years[0]), int(years[-1]), len(mb)))
    print("mean specific MB: {:.1f} mm w.e. yr-1".format(np.nanmean(mb)))
    print("saved: {}".format(OUT_FILE))


if __name__ == "__main__":
    main()
