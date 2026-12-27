#!/usr/bin/env python3
"""Simulate and plot distributed glacier thickness change for RGI60-15.04847.

The script uses OGGM's random-climate model to run an idealized simulation from
2020 to 2060, starting from the 1999-centred climate period (1999 +/- 5 years)
with a +1.8 degC temperature bias.  Distributed ice thickness is compared for
2020, 2040 and 2060 in a three-panel map, using a fixed 0-300 m colour scale.
"""

from __future__ import annotations

import os
import sys
import tarfile
import shutil
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths and writable caches
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
RGI_ID = "RGI60-15.04847"
DATASET_TAR = (
    ROOT
    / "benchmark"
    / "datasets"
    / "ocean_glacier"
    / "per_glacier"
    / "RGI60-15"
    / "RGI60-15.04"
    / f"{RGI_ID}.tar.gz"
)
WORKDIR = ROOT / "oggm_workdir"
OUTPUT_FILE = (
    ROOT
    / "pred_results"
    / "oggm_plotting_glacier_area_and_thickness_change_pred.png"
)

# Keep all generated caches inside the workspace so the script also works in
# environments where the user home directory is not writable.
OGGM_HOME = ROOT / ".oggm_home"
MPL_DIR = ROOT / ".mplconfig"
for directory in (OGGM_HOME, MPL_DIR, WORKDIR, OUTPUT_FILE.parent):
    directory.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(OGGM_HOME)
os.environ["USERPROFILE"] = str(OGGM_HOME)
os.environ["MPLCONFIGDIR"] = str(MPL_DIR)

# If OGGM was installed into a local vendor directory for this workspace,
# make it importable before importing the library.
VENDOR_DIR = ROOT / ".packages"
if VENDOR_DIR.is_dir():
    sys.path.insert(0, str(VENDOR_DIR))

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize

import oggm
from oggm import cfg, utils, tasks
from oggm.core import flowline, gis


# ---------------------------------------------------------------------------
# Simulation / helper functions
# ---------------------------------------------------------------------------
def prepare_glacier_directory() -> oggm.GlacierDirectory:
    """Extract the supplied glacier archive and open its GlacierDirectory."""
    cfg.initialize(logging_level="WARNING")
    cfg.PATHS["working_dir"] = str(WORKDIR)
    # Single glacier simulation: multiprocessing is unnecessary and can cause
    # problems in restricted environments.
    if "use_multiprocessing" in cfg.PARAMS:
        cfg.PARAMS["use_multiprocessing"] = False

    base_dir = WORKDIR / "per_glacier"
    glacier_dir = base_dir / RGI_ID[:-6] / RGI_ID[:-3] / RGI_ID
    if glacier_dir.exists():
        shutil.rmtree(glacier_dir)
    glacier_dir.parent.mkdir(parents=True, exist_ok=True)

    with tarfile.open(DATASET_TAR, "r:gz") as tf:
        try:
            # Avoid restoring archive ownership/modes on modern Python.
            tf.extractall(glacier_dir.parent, filter="data")
        except TypeError:  # Python < 3.12 compatibility
            tf.extractall(glacier_dir.parent)

    return oggm.GlacierDirectory(RGI_ID, base_dir=str(base_dir))


def ensure_gridded_attributes(gdir: oggm.GlacierDirectory) -> None:
    """Make sure border-distance and slope-correction fields exist."""
    with utils.ncDataset(gdir.get_filepath("gridded_data")) as nc:
        needed = ("dis_from_border", "slope_factor", "glacier_mask", "topo")
        have_all = all(name in nc.variables for name in needed)
    if not have_all:
        gis.gridded_attributes(gdir)


def distribute_thickness_from_model(
    gdir: oggm.GlacierDirectory,
    fl,
    initial_fl,
    topo: np.ndarray,
    static_mask: np.ndarray,
    dis_from_border: np.ndarray,
    slope_factor: np.ndarray,
) -> np.ndarray:
    """Redistribute flowline ice thickness onto the glacier grid.

    This follows OGGM's ``distribute_thickness_per_altitude`` approach, but
    applies it to the dynamic model flowline and to the glacier area that is
    still occupied in the simulated year.  The highest-elevation part of the
    original glacier footprint is retained according to the modelled area.
    """
    dx = float(gdir.grid.dx)
    mask = static_mask.astype(bool)

    active = fl.thick > 0
    if not np.any(active):
        return np.full(topo.shape, np.nan, dtype=float)

    # Elevations of the flowline nodes are kept fixed at their initial
    # (inversion) elevation-band positions; only thickness evolves in time.
    elevations = np.asarray(initial_fl.surface_h)[active]
    thicknesses = np.asarray(fl.thick)[active]
    volumes = (np.asarray(fl.section) * fl.dx_meter)[active]
    model_volume = float(np.sum(volumes))
    model_area = float(fl.area_m2)

    # Active cells: keep the highest-elevation cells of the original mask,
    # with a cell count matching the modelled glacier area.
    rows, cols = np.nonzero(mask)
    n_cells = int(round(model_area / dx**2))
    n_cells = max(1, min(n_cells, len(rows)))
    order = np.argsort(topo[rows, cols])[::-1][:n_cells]
    sel_rows = rows[order]
    sel_cols = cols[order]

    thick_grid = np.full(topo.shape, np.nan, dtype=float)
    for row, col in zip(sel_rows, sel_cols):
        cell_elev = float(topo[row, col])
        start_h = 100.0
        while True:
            start_h += 10.0
            in_band = np.nonzero(np.abs(cell_elev - elevations) <= start_h)[0]
            if len(in_band) != 0:
                break
        thick_grid[row, col] = float(np.mean(thicknesses[in_band]))

    # Apply the same border-distance and slope corrections as OGGM's
    # distributed-thickness routine, then conserve the modelled volume.
    dis = np.asarray(dis_from_border, dtype=float) ** 0.25
    mean_dis = float(np.mean(dis[mask])) if np.any(mask) else 1.0
    if mean_dis > 0:
        dis = dis / mean_dis
    thick_grid = thick_grid * dis * np.asarray(slope_factor, dtype=float)
    thick_grid = np.where(np.isfinite(thick_grid),
                          np.maximum(thick_grid, 0.0), np.nan)

    grid_volume = float(np.nansum(thick_grid) * dx**2)
    if grid_volume > 0 and model_volume > 0:
        thick_grid *= model_volume / grid_volume
    return thick_grid


def main() -> None:
    print(f"[1/4] Preparing OGGM glacier directory for {RGI_ID} ...")
    gdir = prepare_glacier_directory()
    ensure_gridded_attributes(gdir)

    with utils.ncDataset(gdir.get_filepath("gridded_data")) as nc:
        x = np.asarray(nc.variables["x"][:], dtype=float)
        y = np.asarray(nc.variables["y"][:], dtype=float)
        topo = np.asarray(nc.variables["topo"][:], dtype=float)
        static_mask = np.asarray(nc.variables["glacier_mask"][:])
        dis_from_border = np.asarray(nc.variables["dis_from_border"][:],
                                     dtype=float)
        slope_factor = np.asarray(nc.variables["slope_factor"][:],
                                  dtype=float)

    print("[2/4] Running random-climate simulation (2020-2060, +1.8 degC) ...")
    suffix = "_random"
    tasks.run_random_climate(
        gdir,
        ys=2020,
        ye=2060,
        y0=1999,
        halfsize=5,
        temperature_bias=1.8,
        seed=42,
        output_filesuffix=suffix,
        store_model_geometry=True,
        store_fl_diagnostics=False,
    )

    # Model diagnostics time series for the simulated period.
    diag_fp = gdir.get_filepath("model_diagnostics", filesuffix=suffix)
    with utils.ncDataset(diag_fp) as nc:
        diag_years = np.asarray(nc.variables["time"][:], dtype=float)
        diag_area = np.asarray(nc.variables["area_m2"][:], dtype=float) * 1e-6
        diag_volume = (np.asarray(nc.variables["volume_m3"][:], dtype=float)
                       * 1e-9)

    geom_fp = gdir.get_filepath("model_geometry", filesuffix=suffix)
    initial_fl = gdir.read_pickle("model_flowlines")[0]
    target_years = [2020, 2040, 2060]
    thickness_maps = []
    area_by_year = {}
    volume_by_year = {}

    for year in target_years:
        fmod = flowline.FileModel(geom_fp)
        fmod.run_until(year)
        fl = fmod.fls[0]
        thickness_maps.append(
            distribute_thickness_from_model(
                gdir,
                fl,
                initial_fl,
                topo,
                static_mask,
                dis_from_border,
                slope_factor,
            )
        )
        area_by_year[year] = float(fmod.area_km2)
        volume_by_year[year] = float(fmod.volume_km3)

    # Use diagnostics as a cross-check/fallback for area and volume values.
    for year in target_years:
        idx = int(np.argmin(np.abs(diag_years - year)))
        if abs(diag_years[idx] - year) < 1e-3:
            area_by_year[year] = float(diag_area[idx])
            volume_by_year[year] = float(diag_volume[idx])

    print("[3/4] Plotting distributed thickness for 2020, 2040 and 2060 ...")
    # Crop to the glacier's original footprint plus a small surrounding margin.
    mask_rows, mask_cols = np.nonzero(static_mask > 0)
    pad = 14
    row0 = max(0, int(mask_rows.min()) - pad)
    row1 = min(topo.shape[0], int(mask_rows.max()) + pad + 1)
    col0 = max(0, int(mask_cols.min()) - pad)
    col1 = min(topo.shape[1], int(mask_cols.max()) + pad + 1)

    dx = float(gdir.grid.dx)
    dy = float(gdir.grid.dy)
    x_min = x[col0] - abs(dx) / 2.0
    x_max = x[col1 - 1] + abs(dx) / 2.0
    y_min = y[row1 - 1] - abs(dy) / 2.0
    y_max = y[row0] + abs(dy) / 2.0

    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.7),
                             constrained_layout=True)
    cmap = plt.get_cmap("viridis").copy()
    cmap.set_bad(alpha=0.0)
    norm = Normalize(vmin=0.0, vmax=300.0)
    image_last = None

    # Subtle shaded relief for context outside/under the glacier.
    terrain = topo[row0:row1, col0:col1]
    gy, gx = np.gradient(terrain, abs(dy), abs(dx))
    hillshade = np.pi / 4.0 - np.arctan2(-gx, gy)
    hillshade = np.sin(hillshade) * 0.5 + 0.5
    hillshade = np.clip(hillshade, 0.0, 1.0)

    area2020 = area_by_year[2020]
    for ax, year, thick_grid in zip(axes, target_years, thickness_maps):
        # Background terrain
        ax.imshow(
            terrain,
            extent=[x_min, x_max, y_min, y_max],
            origin="upper",
            cmap="Greys",
            vmin=np.nanmin(terrain),
            vmax=np.nanmax(terrain),
            alpha=0.35,
            interpolation="nearest",
        )
        ax.imshow(
            hillshade,
            extent=[x_min, x_max, y_min, y_max],
            origin="upper",
            cmap="gray",
            vmin=0.0,
            vmax=1.0,
            alpha=0.25,
            interpolation="bilinear",
        )
        image_last = ax.imshow(
            thick_grid[row0:row1, col0:col1],
            extent=[x_min, x_max, y_min, y_max],
            origin="upper",
            cmap=cmap,
            norm=norm,
            interpolation="nearest",
            zorder=3,
        )
        # Initial (2020) outline as a dashed reference in every panel.
        ax.contour(
            x[col0:col1],
            y[row0:row1][::-1],
            (static_mask[row0:row1, col0:col1])[::-1],
            levels=[0.5],
            colors=["#444444"],
            linewidths=0.9,
            linestyles="--",
            zorder=4,
        )
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(y_min, y_max)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_linewidth(0.8)
            spine.set_color("#555555")

        area = area_by_year[year]
        vol = volume_by_year[year]
        area_change = (area - area2020) / area2020 * 100.0
        if year == 2020:
            change_txt = "reference"
        else:
            change_txt = f"{area_change:+.0f}%"
        ax.set_title(
            f"{year}\n"
            f"Area: {area:.2f} km$^2$ ({change_txt})\n"
            f"Volume: {vol:.3f} km$^3$",
            fontsize=10.5,
            pad=8,
        )

    cbar = fig.colorbar(
        image_last,
        ax=list(axes),
        orientation="vertical",
        fraction=0.025,
        pad=0.02,
        ticks=np.arange(0, 301, 50),
        extend="neither",
    )
    cbar.set_label("Distributed ice thickness (m)", fontsize=10.5)
    cbar.ax.tick_params(labelsize=9.5)

    fig.suptitle(
        f"{RGI_ID} - Rikha Samba Glacier\n"
        "Distributed ice thickness under a random climate simulation "
        "(2020-2060; y0 = 1999, halfsize = 5, temperature bias = +1.8 $^\\circ$C)",
        fontsize=12.5,
    )
    fig.text(
        0.5,
        0.005,
        "Dashed grey line: initial 2020 glacier outline. "
        "Colour scale fixed at 0-300 m for all panels.",
        ha="center",
        va="bottom",
        fontsize=9,
        color="#333333",
    )

    print(f"[4/4] Saving plot to {OUTPUT_FILE} ...")
    fig.savefig(OUTPUT_FILE, dpi=220, bbox_inches="tight",
                facecolor="white")
    plt.close(fig)

    print("Simulation summary:")
    for year in target_years:
        thick = thickness_maps[target_years.index(year)]
        print(
            f"  {year}: area = {area_by_year[year]:.3f} km2, "
            f"volume = {volume_by_year[year]:.4f} km3, "
            f"max distributed thickness = {np.nanmax(thick):.1f} m"
        )
    print(f"Saved: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
