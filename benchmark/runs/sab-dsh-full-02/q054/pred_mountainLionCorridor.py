#!/usr/bin/env python3
"""Build and visualize a composite mountain lion corridor cost surface."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import rasterio


def find_dataset_dir():
    """Locate the MountainLionNew dataset directory."""
    root = Path(__file__).resolve().parent
    candidates = (
        root / "benchmark" / "datasets" / "MountainLionNew",
        root / "benchmark" / "datasets" / "MountainLionNew" / "MountainLionNew",
        Path("benchmark") / "datasets" / "MountainLionNew",
        Path("benchmark") / "datasets" / "MountainLionNew" / "MountainLionNew",
    )
    for candidate in candidates:
        if (candidate / "distance.tif").is_file():
            return candidate
    raise FileNotFoundError("Could not locate the MountainLionNew dataset directory.")


def read_band(path):
    with rasterio.open(path) as src:
        return src.read(1)


def main():
    dataset = find_dataset_dir()

    distance = read_band(dataset / "distance.tif")
    ruggedness = read_band(dataset / "ruggedness.tif")
    land_cover = read_band(dataset / "landcover_reclassified.tif")
    protected_status = read_band(dataset / "protected_status_reclassified.tif")

    # Weighted multi-criteria overlay: road distance (1.0), ruggedness (1.25),
    # protected status (1.0), and land cover (1.25), normalized by total weight.
    weighted_sum = (
        1.0 * distance
        + 1.25 * ruggedness
        + 1.0 * protected_status
        + 1.25 * land_cover
    ) / 4.5

    out_dir = Path("pred_results")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "mountainLionCorridor.png"

    fig, ax = plt.subplots(figsize=(12, 12))
    ax.imshow(weighted_sum, cmap="viridis", vmin=0, vmax=10)
    plt.colorbar(ax.images[0], ax=ax, label="Value")
    plt.title("Raster Visualization with Viridis Colormap")
    plt.xlabel("X")
    plt.ylabel("Y")
    plt.savefig(out_path)
    plt.close(fig)


if __name__ == "__main__":
    main()
