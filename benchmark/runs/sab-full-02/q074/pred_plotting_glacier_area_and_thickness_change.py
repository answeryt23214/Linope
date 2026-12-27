#!/usr/bin/env python3
"""Simulate and plot glacier area/thickness change with OGGM.

Glacier: RGI60-15.04847
Simulation: random climate, 2020-2060, climate baseline centred on 1999
Climate sampling half-size: 5 years, temperature bias: +1.8 degC

The script extracts the supplied OGGM pre-processed glacier archive, runs
OGGM's random-climate flowline model, redistributes the simulated flowline
thickness onto the 2-D glacier grid for 2020, 2040 and 2060, and saves a
three-panel comparison figure.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tarfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
RGI_ID = "RGI60-15.04847"
SIM_START_YEAR = 2020
SIM_END_YEAR = 2060
CLIMATE_BASE_YEAR = 1999
HALFSIZE = 5
TEMPERATURE_BIAS = 1.8
RANDOM_SEED = 42
MAX_THICKNESS = 300.0
PLOT_YEARS = (2020, 2040, 2060)

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_PATH = (
    BASE_DIR
    / "pred_results"
    / "oggm_plotting_glacier_area_and_thickness_change_pred.png"
)
DATASET_ARCHIVE = (
    BASE_DIR
    / "benchmark"
    / "datasets"
    / "ocean_glacier"
    / "per_glacier"
    / "RGI60-15"
    / "RGI60-15.04"
    / f"{RGI_ID}.tar.gz"
)
WORK_DIR = BASE_DIR / ".oggm_work"
OGGM_HOME = BASE_DIR / ".oggm_home"

# Make OGGM's cache/config paths point to a writable workspace location.
OGGM_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(OGGM_HOME)
os.environ["USERPROFILE"] = str(OGGM_HOME)

# In this benchmark workspace OGGM is provided in a local dependency folder.
# Prefer an already-installed OGGM, but fall back to the local folder if needed.
if importlib.util.find_spec("oggm") is None:
    local_deps = BASE_DIR / ".oggm_deps313"
    if local_deps.is_dir():
        sys.path.insert(0, str(local_deps))
    else:
        raise ModuleNotFoundError(
            "OGGM is not installed, and the local fallback dependency directory "
            f"'{local_deps}' was not found."
        )

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
import numpy as np
import salem  # needed when unpickling OGGM flowline objects
import xarray as xr
from oggm import cfg, tasks, utils
from oggm.sandbox import distribute_2d


def extract_glacier_archive(archive: Path, glacier_dir: Path) -> None:
    """Extract regular files from the supplied tar archive with normal permissions.

    OGGM's pre-processed glacier directory has the structure
    per_glacier/RGI60-15/RGI60-15.04/RGI60-15.04847/.  Directory members are
    created explicitly with normal permissions because Windows' tar
    implementation otherwise creates directories with restrictive modes.
    """
    if not archive.is_file():
        raise FileNotFoundError(f"Glacier archive not found: {archive}")

    glacier_dir.mkdir(parents=True, exist_ok=True)
    glacier_root = glacier_dir.resolve()

    with tarfile.open(archive, "r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue

            parts = Path(member.name).parts
            if not parts:
                continue
            # The archive contains one top-level directory named after the RGI id.
            if parts[0] == RGI_ID:
                relative = Path(*parts[1:])
            else:
                relative = Path(*parts)
            if not relative.parts:
                continue

            target = (glacier_dir / relative).resolve()
            if glacier_root not in target.parents:
                raise ValueError(f"Unsafe path in archive: {member.name}")

            target.parent.mkdir(parents=True, exist_ok=True)
            source = tar.extractfile(member)
            if source is None:
                continue
            with source, open(target, "wb") as destination:
                shutil.copyfileobj(source, destination)


def main() -> None:
    # Prepare a clean OGGM working directory and extract the pre-processed glacier.
    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    glacier_dir = (
        WORK_DIR / "per_glacier" / "RGI60-15" / "RGI60-15.04" / RGI_ID
    )
    extract_glacier_archive(DATASET_ARCHIVE, glacier_dir)

    # OGGM configuration. initialize_minimal avoids downloading global sample data.
    cfg.initialize_minimal(logging_level="WARNING")
    cfg.PATHS["working_dir"] = str(WORK_DIR)
    cfg.PARAMS["use_multiprocessing"] = False
    cfg.PARAMS["store_fl_diagnostics"] = True
    cfg.PARAMS["store_model_geometry"] = True

    gdir = utils.GlacierDirectory(RGI_ID)

    # Random-climate glacier simulation over 2020-2060.  The climatological
    # sampling pool is centred on 1999 and spans +/- 5 years (1994-2004).
    tasks.run_random_climate(
        gdir,
        ys=SIM_START_YEAR,
        ye=SIM_END_YEAR,
        y0=CLIMATE_BASE_YEAR,
        halfsize=HALFSIZE,
        temperature_bias=TEMPERATURE_BIAS,
        seed=RANDOM_SEED,
        output_filesuffix="_random",
        store_fl_diagnostics=True,
        store_model_geometry=True,
    )

    # Create the 2-D distributed thickness representation of the simulation.
    # These steps follow OGGM's distribute_2d workflow for elevation-band glaciers.
    distribute_2d.add_smoothed_glacier_topo(gdir)
    tasks.distribute_thickness_per_altitude(gdir)
    distribute_2d.assign_points_to_band(gdir)
    distribute_2d.distribute_thickness_from_simulation(
        gdir,
        input_filesuffix="_random",
        output_filesuffix="_random",
    )

    sim_file = gdir.get_filepath("gridded_simulation", filesuffix="_random")
    with xr.open_dataset(sim_file) as ds:
        ds = ds.load()

    cell_area_m2 = float(gdir.grid.dx) ** 2
    thickness_da = ds["simulated_thickness"]
    glacier_mask = ds["glacier_mask"].values.astype(bool)

    # Extract the three requested years and their area/thickness statistics.
    selected = []
    stats = []
    finite_union = np.zeros(glacier_mask.shape, dtype=bool)
    for year in PLOT_YEARS:
        thick = thickness_da.sel(time=year).values.astype(float)
        valid = np.isfinite(thick) & (thick > 0.0)
        area_km2 = valid.sum() * cell_area_m2 / 1.0e6
        mean_thickness_m = float(np.nanmean(thick[valid])) if valid.any() else 0.0
        volume_km3 = np.nansum(thick) * cell_area_m2 / 1.0e9
        stats.append((year, area_km2, mean_thickness_m, volume_km3))
        selected.append(thick)
        finite_union |= valid

    # Crop the map around the glacier (including the initial extent) with a margin.
    region = glacier_mask | finite_union
    rows, cols = np.where(region)
    pad = 8
    row0 = max(0, rows.min() - pad)
    row1 = min(glacier_mask.shape[0], rows.max() + pad + 1)
    col0 = max(0, cols.min() - pad)
    col1 = min(glacier_mask.shape[1], cols.max() + pad + 1)

    x_values = ds["x"].values[col0:col1]
    y_values = ds["y"].values[row0:row1]
    x_km = (x_values - x_values.min()) / 1000.0
    y_km = (y_values - y_values.min()) / 1000.0
    dx_km = abs(float(ds["x"].values[1] - ds["x"].values[0])) / 1000.0
    dy_km = abs(float(ds["y"].values[0] - ds["y"].values[1])) / 1000.0
    extent = [
        float(x_km.min() - dx_km / 2.0),
        float(x_km.max() + dx_km / 2.0),
        float(y_km.min() - dy_km / 2.0),
        float(y_km.max() + dy_km / 2.0),
    ]

    xx, yy = np.meshgrid(x_km, y_km)
    mask_crop = glacier_mask[row0:row1, col0:col1].astype(float)

    # Shared colour scale with a maximum thickness of 300 m.
    cmap = plt.get_cmap("viridis").copy()
    cmap.set_bad(color="#f2f2f2")
    norm = Normalize(vmin=0.0, vmax=MAX_THICKNESS, clip=True)

    fig, axes = plt.subplots(
        1,
        len(PLOT_YEARS),
        figsize=(11.5, 7.0),
        sharex=False,
        sharey=False,
    )
    fig.patch.set_facecolor("white")

    image = None
    for ax, year, thick, (_, area_km2, mean_thickness_m, volume_km3) in zip(
        axes, PLOT_YEARS, selected, stats
    ):
        thick_crop = np.ma.masked_invalid(thick[row0:row1, col0:col1])
        image = ax.imshow(
            thick_crop,
            origin="upper",
            extent=extent,
            cmap=cmap,
            norm=norm,
            interpolation="nearest",
            aspect="equal",
        )

        # Initial outline shown for reference, making glacier retreat visible.
        ax.contour(
            xx,
            yy,
            mask_crop,
            levels=[0.5],
            colors="black",
            linewidths=0.7,
            linestyles="--",
            alpha=0.6,
        )

        ax.set_xlim(extent[0], extent[1])
        ax.set_ylim(extent[2], extent[3])
        ax.set_facecolor("#f2f2f2")
        ax.set_xlabel("Distance east (km)", fontsize=10)
        if ax is axes[0]:
            ax.set_ylabel("Distance north (km)", fontsize=10)
        ax.tick_params(labelsize=9)
        ax.set_title(
            f"{year}\nArea: {area_km2:.2f} km²  |  Mean thickness: {mean_thickness_m:.1f} m",
            fontsize=10.5,
            pad=8,
        )
        for spine in ax.spines.values():
            spine.set_linewidth(0.8)
            spine.set_color("#555555")

    fig.suptitle(
        "Glacier area and thickness change — RGI60-15.04847\n"
        "OGGM random-climate simulation (2020–2060; 1999 baseline ±5 yr; ΔT = +1.8 °C)",
        fontsize=14.5,
        fontweight="bold",
        y=0.975,
    )

    fig.subplots_adjust(
        left=0.075,
        right=0.985,
        top=0.815,
        bottom=0.205,
        wspace=0.18,
    )
    cbar_ax = fig.add_axes([0.23, 0.085, 0.54, 0.026])
    colorbar = fig.colorbar(image, cax=cbar_ax, orientation="horizontal")
    colorbar.set_label("Distributed ice thickness (m)", fontsize=11)
    colorbar.set_ticks(np.linspace(0.0, MAX_THICKNESS, 7))
    colorbar.ax.tick_params(labelsize=9)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUTPUT_PATH, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)

    print("OGGM simulation and distributed thickness completed for", RGI_ID)
    print("Year | Area (km2) | Mean thickness (m) | Volume (km3)")
    for year, area_km2, mean_thickness_m, volume_km3 in stats:
        print(
            f"{year} | {area_km2:10.3f} | {mean_thickness_m:18.2f} | {volume_km3:12.5f}"
        )
    print("Saved figure to:", OUTPUT_PATH)


if __name__ == "__main__":
    main()

