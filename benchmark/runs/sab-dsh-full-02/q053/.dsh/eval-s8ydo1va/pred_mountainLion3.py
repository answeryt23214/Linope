"""Standardize land cover and protected status rasters for mountain lion habitat analysis.

Both categorical rasters are reclassified with a nearest-neighbor lookup onto a
common 1-10 suitability/status scale while preserving the input grid geometry.
Outputs are written to pred_results/.
"""

from pathlib import Path
import sys

import numpy as np
import rasterio


# landCover.tif (NLCD class codes) -> common 1-10 scale
LAND_COVER_MAP = {
    0: 0,       # Background / no data
    11: 10,     # Open Water
    21: 8,      # Developed, Open Space
    22: 7,      # Developed, Low Intensity
    23: 8,      # Developed, Medium Intensity
    24: 9,      # Developed, High Intensity
    31: 6,      # Barren Land
    41: 2,      # Deciduous Forest
    42: 1,      # Evergreen Forest
    43: 2,      # Mixed Forest
    52: 3,      # Shrub/Scrub
    71: 3,      # Herbaceous
    81: 4,      # Hay/Pasture
    82: 6,      # Cultivated Crops
    90: 4,      # Woody Wetlands
    95: 4,      # Emergent Herbaceous Wetlands
    255: 255,   # Background / outside study area
}

# Protected_Status.tif -> common 1-10 scale
PROTECTED_STATUS_MAP = {
    0: 1,       # Unclassified / very high protection
    1: 3,       # 1 - Very high
    2: 6,       # 2 - High
    3: 9,       # 3 - Medium
    4: 10,      # 4 - Not protected
    255: 10,    # Background / outside study area
}


def reclassify_raster(src_path: Path, dst_path: Path, mapping: dict) -> None:
    """Reclassify a single-band categorical raster using a lookup table."""
    with rasterio.open(src_path) as src:
        data = src.read(1)
        profile = src.profile.copy()

    # Build a 256-entry lookup table for uint8 categorical values.
    lookup = np.arange(256, dtype=np.uint8)
    for src_val, dst_val in mapping.items():
        lookup[src_val] = dst_val

    reclassified = lookup[data]

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    profile.update(dtype="uint8", count=1, nodata=None)
    with rasterio.open(dst_path, "w", **profile) as dst:
        dst.write(reclassified, 1)
        dst.update_tags(AREA_OR_POINT="Area")


def main() -> None:
    root = Path(__file__).resolve().parent
    dataset_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        root / "benchmark" / "datasets" / "MountainLionNew"
    )
    if not dataset_dir.exists():
        # Also support execution from a working directory containing benchmark/
        alt = Path.cwd() / "benchmark" / "datasets" / "MountainLionNew"
        if alt.exists():
            dataset_dir = alt

    out_dir = root / "pred_results"

    reclassify_raster(
        dataset_dir / "landCover.tif",
        out_dir / "landCover_reclassified.tif",
        LAND_COVER_MAP,
    )
    reclassify_raster(
        dataset_dir / "Protected_Status.tif",
        out_dir / "protected_status_reclassified.tif",
        PROTECTED_STATUS_MAP,
    )


if __name__ == "__main__":
    main()
