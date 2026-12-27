#!/usr/bin/env python
"""
pred_mountainLion3.py
=====================

Standardize the categorical land cover and protected-status rasters of the
Mountain Lion habitat dataset onto a single common ordinal scale so that both
layers can be combined in the habitat analysis.

Inputs (benchmark/datasets/MountainLionNew/):
    landCover.tif          NLCD-style categorical land cover (uint8)
    Protected_Status.tif   categorical protection level        (uint8)

Outputs (pred_results/):
    landCover_reclassified.tif
    protected_status_reclassified.tif

Both outputs keep the exact grid (CRS, affine transform, 30 m cell size,
3062 x 2494 cells) and data type (uint8) of the source rasters; only the
attribute values are remapped, so the results are pixel-aligned with
Elevation.tif, ruggedness.tif, distance.tif and the habitat polygons.

Method
------
Reclassification is done with a 256-entry lookup table (LUT) applied to the
integer raster array, which is mathematically identical to a GDAL/ArcGIS
"Reclassify" call but runs fully in memory and is exactly reproducible.

The common scale is the integer range 0-10 where every land cover class and
every protection class receives a harmonized ordinal score, plus:

    0   -> background / outside the study frame (land cover class 0)
    255 -> internal NoData of the land cover grid

Usage
-----
    python pred_mountainLion3.py
"""

from __future__ import annotations

import os
import sys
from typing import Dict, Iterable, Tuple

import numpy as np

try:
    import rasterio
except ImportError as exc:  # pragma: no cover
    sys.stderr.write(
        "ERROR: rasterio is required (pip install rasterio): %s\n" % exc
    )
    raise SystemExit(1)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "pred_results")

# The dataset folder is shipped either flattened or inside a nested
# "MountainLionNew/" directory, so several candidate locations are probed.
DATASET_CANDIDATES = (
    os.path.join("benchmark", "datasets", "MountainLionNew", "MountainLionNew"),
    os.path.join("benchmark", "datasets", "MountainLionNew"),
    os.path.join("datasets", "MountainLionNew", "MountainLionNew"),
    os.path.join("datasets", "MountainLionNew"),
    "MountainLionNew",
    ".",
)

# --------------------------------------------------------------------------- #
# Reclassification tables (common 0-10 ordinal scale)
# --------------------------------------------------------------------------- #

# NLCD land cover classes -> harmonized class code.
LANDCOVER_RECLASS: Dict[int, int] = {
    0: 0,     # background / no data in source grid
    11: 10,   # Open Water
    21: 8,    # Developed, Open Space
    22: 7,    # Developed, Low Intensity
    23: 8,    # Developed, Medium Intensity
    24: 9,    # Developed, High Intensity
    31: 6,    # Barren Land
    41: 2,    # Deciduous Forest
    42: 1,    # Evergreen Forest
    43: 2,    # Mixed Forest
    52: 3,    # Shrub/Scrub
    71: 3,    # Herbaceous
    81: 4,    # Hay/Pasture
    82: 6,    # Cultivated Crops
    90: 4,    # Woody Wetlands
    95: 4,    # Emergent Herbaceous Wetlands
    255: 255,  # NoData
}

LANDCOVER_LABELS: Dict[int, str] = {
    0: "Background",
    1: "Evergreen Forest",
    2: "Deciduous / Mixed Forest",
    3: "Shrub-Scrub / Herbaceous",
    4: "Hay-Pasture / Wetlands",
    6: "Barren / Cultivated",
    7: "Developed, Low Intensity",
    8: "Developed, Open Space / Medium Intensity",
    9: "Developed, High Intensity",
    10: "Open Water",
    255: "NoData",
}

# Protection level -> harmonized class code.
# Source codes come from Protected_Status.tif.vat.dbf:
#   1 = Very high, 2 = High, 3 = Medium, 4 = Not protected
PROTECTED_RECLASS: Dict[int, int] = {
    0: 1,     # unlabelled / outside the protection inventory
    1: 3,     # Very high protection
    2: 6,     # High protection
    3: 9,     # Medium protection
    4: 10,    # Not protected
    255: 10,  # NoData cells are folded into "not protected"
}

PROTECTED_LABELS: Dict[int, str] = {
    1: "Unlabelled / outside inventory",
    3: "Very high protection",
    6: "High protection",
    9: "Medium protection",
    10: "Not protected / NoData",
}

LANDCOVER_NODATA = 255  # value used for any unexpected land cover code
PROTECTED_NODATA = 10   # value used for any unexpected protection code


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def find_dataset_dir() -> str:
    """Return the first existing dataset directory (absolute path)."""
    for candidate in DATASET_CANDIDATES:
        path = candidate if os.path.isabs(candidate) else os.path.join(SCRIPT_DIR, candidate)
        if os.path.isfile(os.path.join(path, "landCover.tif")) and os.path.isfile(
            os.path.join(path, "Protected_Status.tif")
        ):
            return os.path.abspath(path)
    raise FileNotFoundError(
        "Could not locate the MountainLionNew dataset directory. "
        "Looked for 'landCover.tif' and 'Protected_Status.tif' in: %s"
        % ", ".join(DATASET_CANDIDATES)
    )


def build_lut(mapping: Dict[int, int], fill_value: int, dtype: str = "uint8") -> np.ndarray:
    """Build a 256-entry lookup table from a {source: target} mapping."""
    info = np.iinfo(np.dtype(dtype))
    lut = np.full(256, fill_value, dtype=np.dtype(dtype))
    for src, dst in mapping.items():
        if not (0 <= src <= 255 and info.min <= dst <= info.max):
            raise ValueError("Value out of range for a %s LUT: %r -> %r" % (dtype, src, dst))
        lut[src] = dst
    return lut


def reclassify_raster(
    src_path: str,
    dst_path: str,
    mapping: Dict[int, int],
    fill_value: int,
) -> Tuple[np.ndarray, dict]:
    """Apply a categorical reclassification table to a raster and write the result.

    Returns the reclassified array and the raster profile of the source.
    """
    with rasterio.open(src_path) as src:
        profile = src.profile.copy()
        band = src.read(1)

        if band.dtype != np.uint8:
            raise ValueError("Unexpected data type %s in %s" % (band.dtype, src_path))

        lut = build_lut(mapping, fill_value, dtype="uint8")
        out = lut[band]

        # Everything but the attribute values is inherited from the source so
        # the output stays on the identical grid.
        profile.update(
            driver="GTiff",
            dtype="uint8",
            count=1,
            nodata=None,
            tiled=True,
            blockxsize=128,
            blockysize=128,
            compress=None,
        )
        profile.pop("photometric", None)

        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        with rasterio.open(dst_path, "w", **profile) as dst:
            dst.write(out, 1)
            dst.update_tags(AREA_OR_POINT="Area")

    return out, profile


def summarize(name: str, array: np.ndarray, labels: Dict[int, str], pixel_area_m2: float) -> None:
    """Print a short class-frequency table (pixels + area in km2)."""
    values, counts = np.unique(array, return_counts=True)
    total = array.size
    print("  %s  (%d classes, %d cells)" % (name, len(values), total))
    print("    %-6s %-40s %12s %10s %8s" % ("code", "label", "cells", "km2", "%"))
    for value, count in zip(values, counts):
        area_km2 = count * pixel_area_m2 / 1.0e6
        print(
            "    %-6d %-40s %12d %10.2f %7.2f%%"
            % (value, labels.get(int(value), "unlabelled"), count, area_km2,
               100.0 * count / total)
        )


def grid_signature(path: str) -> dict:
    """Small helper used to assert that both outputs share one common grid."""
    with rasterio.open(path) as ds:
        return {
            "shape": (ds.height, ds.width),
            "crs": ds.crs.to_string() if ds.crs else None,
            "transform": tuple(ds.transform)[:6],
            "res": (abs(ds.transform.a), abs(ds.transform.e)),
            "dtype": ds.dtypes[0],
        }


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def main() -> int:
    dataset_dir = find_dataset_dir()
    print("Dataset directory : %s" % dataset_dir)
    print("Output directory  : %s" % OUTPUT_DIR)

    jobs = (
        (
            "landCover.tif",
            "landCover_reclassified.tif",
            LANDCOVER_RECLASS,
            LANDCOVER_NODATA,
            LANDCOVER_LABELS,
        ),
        (
            "Protected_Status.tif",
            "protected_status_reclassified.tif",
            PROTECTED_RECLASS,
            PROTECTED_NODATA,
            PROTECTED_LABELS,
        ),
    )

    written = []
    for src_name, dst_name, mapping, fill_value, labels in jobs:
        src_path = os.path.join(dataset_dir, src_name)
        dst_path = os.path.join(OUTPUT_DIR, dst_name)

        if not os.path.isfile(src_path):
            raise FileNotFoundError(src_path)

        array, profile = reclassify_raster(src_path, dst_path, mapping, fill_value)

        pixel_area = abs(profile["transform"].a * profile["transform"].e)
        print("\n%s  ->  %s" % (src_name, dst_name))
        summarize(dst_name, array, labels, pixel_area)
        written.append(dst_path)

    # Sanity check: both standardized layers must live on the same common grid.
    sig_a, sig_b = (grid_signature(p) for p in written)
    if sig_a != sig_b:
        raise RuntimeError(
            "Reclassified layers are not on the same grid:\n  %s\n  %s" % (sig_a, sig_b)
        )

    print("\nCommon grid (identical for both outputs):")
    print("  shape     : %s" % (sig_a["shape"],))
    print("  crs       : %s" % sig_a["crs"])
    print("  cell size : %s m" % (sig_a["res"][0],))
    print("  dtype     : %s" % sig_a["dtype"])
    print("\nDone. Wrote:")
    for path in written:
        print("  %s" % path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
