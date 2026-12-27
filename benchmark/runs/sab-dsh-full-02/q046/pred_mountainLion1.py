#!/usr/bin/env python3
"""Calculate and visualize terrain ruggedness for the Mountain Lion study area.

The ruggedness surface is calculated from the elevation raster using the
3 x 3 terrain ruggedness (TRI-style) neighborhood formulation:

    ruggedness = floor(sqrt(sum((z_neighbor - z_center)^2) / 9))

where the sum is over the eight surrounding cells.  The elevation raster's
alpha band is used to mask the background (nodata) region before plotting.
"""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import PowerNorm
import numpy as np
import rasterio
from rasterio.enums import ColorInterp


WORKSPACE = Path(__file__).resolve().parent
OUTPUT_PATH = WORKSPACE / "pred_results" / "ruggedness.png"


def find_elevation_raster() -> tuple[Path, Path]:
    """Locate Elevation.tif and return (dataset_dir, raster_path)."""
    candidates = [
        WORKSPACE / "benchmark" / "datasets" / "MountainLionNew" / "Elevation.tif",
        WORKSPACE / "benchmark" / "datasets" / "MountainLionNew" / "MountainLionNew" / "Elevation.tif",
        WORKSPACE / "Elevation.tif",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.parent, candidate

    # Fall back to a recursive search in case the dataset is nested differently.
    matches = sorted(WORKSPACE.glob("**/MountainLionNew/**/Elevation.tif"))
    if matches:
        return matches[0].parent, matches[0]
    matches = sorted(WORKSPACE.glob("**/Elevation.tif"))
    if matches:
        return matches[0].parent, matches[0]
    raise FileNotFoundError(
        "Could not find Elevation.tif under the workspace. "
        "Expected benchmark/datasets/MountainLionNew/Elevation.tif."
    )


def calculate_ruggedness(elevation: np.ndarray) -> np.ndarray:
    """Calculate a 3 x 3 terrain ruggedness index from an elevation array."""
    elevation = np.asarray(elevation, dtype=np.float64)
    rows, cols = elevation.shape

    # Edge-replicate padding matches the focal calculation at raster borders.
    padded = np.pad(elevation, 1, mode="edge")
    squared_differences = np.zeros_like(elevation, dtype=np.float64)

    for row_offset in (-1, 0, 1):
        for col_offset in (-1, 0, 1):
            if row_offset == 0 and col_offset == 0:
                continue
            neighbor = padded[
                1 + row_offset : 1 + row_offset + rows,
                1 + col_offset : 1 + col_offset + cols,
            ]
            squared_differences += (neighbor - elevation) ** 2

    # Normalization by 9 (3 x 3 window) gives a scale comparable to the
    # elevation units; flooring stores the index as a compact integer surface.
    ruggedness = np.floor(np.sqrt(squared_differences / 9.0))
    return ruggedness


def main() -> None:
    _, elevation_path = find_elevation_raster()

    with rasterio.open(elevation_path) as src:
        elevation = src.read(1)
        bounds = src.bounds
        crs = src.crs

        if src.count >= 4 and src.colorinterp[3] == ColorInterp.alpha:
            valid_mask = src.read(4) > 0
        elif src.nodata is not None:
            valid_mask = elevation != src.nodata
        else:
            valid_mask = np.ones(elevation.shape, dtype=bool)

    ruggedness = calculate_ruggedness(elevation)
    masked_ruggedness = np.ma.array(ruggedness, mask=~valid_mask)

    valid_values = ruggedness[valid_mask]
    vmax = float(valid_values.max()) if valid_values.size else 1.0

    # A power-law stretch reveals detail in the many low-ruggedness pixels
    # while preserving the full range up to the rugged mountain ridges.
    cmap = plt.get_cmap("inferno").copy()
    cmap.set_bad(color="#f2f2f2")
    norm = PowerNorm(gamma=0.55, vmin=0.0, vmax=max(vmax, 1.0))

    fig, ax = plt.subplots(figsize=(12, 9), constrained_layout=True)

    extent_km = (
        bounds.left / 1000.0,
        bounds.right / 1000.0,
        bounds.bottom / 1000.0,
        bounds.top / 1000.0,
    )
    image = ax.imshow(
        masked_ruggedness,
        cmap=cmap,
        norm=norm,
        extent=extent_km,
        origin="upper",
        interpolation="nearest",
        aspect="equal",
    )

    crs_name = crs.to_string() if crs is not None else "projected CRS"
    ax.set_title(
        "Terrain Ruggedness Index — Mountain Lion Habitat Study Area",
        fontsize=16,
        fontweight="bold",
        pad=12,
    )
    ax.set_xlabel(f"Easting (km, {crs_name})", fontsize=10)
    ax.set_ylabel(f"Northing (km, {crs_name})", fontsize=10)
    ax.tick_params(labelsize=9)

    cbar = fig.colorbar(
        image,
        ax=ax,
        fraction=0.035,
        pad=0.025,
        shrink=0.88,
        aspect=28,
    )
    cbar.set_label("Terrain ruggedness index (0 = flat; higher = rougher)", fontsize=10)
    cbar.ax.tick_params(labelsize=9)
    tick_values = [t for t in [0, 1, 2, 3, 4, 6, 9, 12, 15, 18] if t <= vmax]
    if tick_values[-1] != vmax and vmax <= 20:
        tick_values.append(vmax)
    cbar.set_ticks(tick_values)

    ax.text(
        0.01,
        0.01,
        f"Source: Elevation.tif (30 m grid)   |   Mean: {valid_values.mean():.2f}   "
        f"|   Max: {vmax:.0f}",
        transform=ax.transAxes,
        fontsize=8,
        color="#333333",
        va="bottom",
        ha="left",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="none", alpha=0.75),
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        OUTPUT_PATH,
        dpi=220,
        bbox_inches="tight",
        facecolor="white",
    )
    plt.close(fig)

    print(f"Calculated ruggedness range: {valid_values.min():.0f}–{valid_values.max():.0f}")
    print(f"Saved visualization to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
