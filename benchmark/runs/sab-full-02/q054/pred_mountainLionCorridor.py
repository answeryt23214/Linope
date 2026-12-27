#!/usr/bin/env python3
"""
mountainLionCorridor.py
=======================

Build a comprehensive mountain lion (Puma concolor) habitat-suitability /
corridor cost surface for the Santa Monica Mountains - Los Padres - San Gabriel
region by integrating four weighted criteria:

    1. Ruggedness        (terrain roughness)          -> terrain/travel cost
    2. Road distance     (distance from roads)        -> human-avoidance cost
    3. Land cover        (NLCD class suitability)     -> habitat quality
    4. Protected status  (level of protection)        -> human-conflict risk

Every criterion is placed on one common 1-10 scale in which **10 = most
suitable / lowest resistance** and **1 = least suitable / highest resistance**.
The criteria are then combined with a weighted linear sum (a standard
multi-criteria evaluation / weighted overlay) and the resulting composite
surface is written out as:

    pred_results/mountainLionCorridor.png   <- required deliverable
    pred_results/mountainLionCorridor.tif   <- georeferenced copy (float32)
    pred_results/mountainLionCorridor_report.txt

In the PNG, brighter pixels = higher habitat suitability (= lower corridor
resistance); black (0) = nodata / excluded.

Polarity of the supplied reclassified layers
--------------------------------------------
`landcover_reclassified.tif` and `protected_status_reclassified.tif` are
supplied already re-ranked, and they are **cost** layers: small values mark
the best habitat.  This was verified empirically against the independent
`Mountain_Lion_Habitat.geojson` core polygons - the cores fall 6.8x more often
than the landscape average into land-cover rank 1 (Evergreen Forest) and 7.9x
more often into protected-status rank 3, while they never occur in the high
ranks.  Those layers are therefore inverted (suitability = 11 - rank) before
the weighted overlay.  `distance.tif` is a 0-10 road-distance rank where larger
means farther from a road and is used directly (farther = more suitable).

The host map's raw `ruggedness.tif` has no reclassification, so one is derived
here.  The habitat cores show a peaked response: they avoid perfectly flat
ground (ruggedness 0) and favour low-moderate relief (1-3), while extreme
ruggedness (>4) is a movement barrier.  The lookup table below encodes that.

Weights (sum = 1.00) reflect the relative influence of each factor on
mountain lion habitat selection and corridor permeability:

    land cover        0.35   (habitat type drives 2nd/3rd order selection)
    road distance     0.25   (roads are the dominant human-avoidance factor)
    protected status  0.20   (lower human-conflict risk inside reserves)
    ruggedness        0.20   (travel cost / escape terrain)

Usage
-----
    python pred_mountainLionCorridor.py [--dataset DIR] [--outdir DIR] [--no-validation]

Author: linope assistant
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import zlib

import numpy as np
import rasterio

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))

DATASET_CANDIDATES = [
    os.path.join("benchmark", "datasets", "MountainLionNew", "MountainLionNew"),
    os.path.join("benchmark", "datasets", "MountainLionNew"),
]

OUT_PNG = "mountainLionCorridor.png"
OUT_TIF = "mountainLionCorridor.tif"
OUT_TXT = "mountainLionCorridor_report.txt"

# Weights for the multi-criteria weighted overlay (must sum to 1.0).
WEIGHTS = {
    "landcover": 0.35,
    "road_distance": 0.25,
    "protected_status": 0.20,
    "ruggedness": 0.20,
}

# --- Criterion 1: ruggedness (raw values 0..18) -> suitability 1..10 -------
# Peaked response: flat ground is avoided, low-moderate relief is preferred,
# very rugged terrain is a barrier.
RUGGEDNESS_SUITABILITY = {
    0: 6,
    1: 9,
    2: 10,
    3: 8,
    4: 6,
    5: 5,
    6: 4,
    7: 3,
    8: 3,
    9: 2,
}
RUGGEDNESS_DEFAULT = 1  # anything >= 10

# --- Criterion 4: protected status -> suitability 1..10 -------------------
# Protected_Status codes: 1 = Very high, 2 = High, 3 = Medium, 4 = Not
# protected, 0 = unclassified, 255 = outside the protection assessment.
# The supplied reclassified layer already encodes this as a 1..10 cost rank:
#   0->1, 1->3, 2->6, 3->9, 4->10, 255->10
# and is handled generically below by inverting the rank.

NODATA_LANDCOVER = (0, 255)

# Suitability range of the composite surface.
S_LO, S_HI = 1.0, 10.0


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def find_dataset_dir(explicit=None):
    """Locate the dataset directory (accepts a flat or a nested layout)."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    for c in DATASET_CANDIDATES:
        candidates.append(os.path.join(HERE, c))
        candidates.append(c)
    for c in candidates:
        if c and os.path.isdir(c) and os.path.exists(os.path.join(c, "landCover.tif")):
            return os.path.abspath(c)
    raise SystemExit(
        "ERROR: could not locate the MountainLionNew dataset. "
        "Looked for landCover.tif under:\n  " + "\n  ".join(str(c) for c in candidates)
    )


def read_band(path, band=1):
    """Read a single band as float32 (nodata cells preserved as-is)."""
    with rasterio.open(path) as src:
        arr = src.read(band).astype("float32")
        profile = src.profile
    return arr, profile


def write_png_gray8(path, arr8):
    """Write an 8-bit greyscale PNG.  Uses Pillow when present, else a tiny
    pure-zlib encoder so the program stays self-contained."""
    h, w = arr8.shape
    try:
        from PIL import Image

        Image.fromarray(arr8, mode="L").save(path, optimize=True)
        return
    except Exception:
        pass

    raw = bytearray()
    for row in arr8:
        raw.append(0)  # filter type 0 (None)
        raw.extend(row.tobytes())

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)


def rank_to_suitability(rank, lo=S_LO, hi=S_HI):
    """Invert a 1..10 cost rank into a 1..10 suitability score.

    1 (best habitat) -> 10 (most suitable), 10 (worst) -> 1 (least suitable).
    """
    return lo + hi - np.clip(rank, lo, hi)


# --------------------------------------------------------------------------
# Criterion preparation
# --------------------------------------------------------------------------


def build_ruggedness_suitability(ruggedness):
    """Reclassify raw ruggedness (0..18) onto the 1..10 suitability scale."""
    r = np.rint(ruggedness).astype(np.int32)
    lut = np.full(256, RUGGEDNESS_DEFAULT, dtype=np.float32)
    for k, v in RUGGEDNESS_SUITABILITY.items():
        lut[k] = float(v)
    key = np.clip(r, 0, 255)
    out = lut[key]
    return out.astype(np.float32)


def build_road_distance_suitability(distance_rank):
    """`distance.tif` is a 0..10 road-distance rank (0 = on a road, 10 = far).

    Larger rank = farther from roads = more suitable, so it is linearly
    stretched from 0..10 onto the 1..10 suitability scale.
    """
    d = np.clip(distance_rank.astype(np.float32), 0.0, 10.0)
    return (S_LO + (d / 10.0) * (S_HI - S_LO)).astype(np.float32)


def build_landcover_suitability(lc_rank):
    """`landcover_reclassified.tif` is a 1..10 cost rank (forest = 1 ... water
    = 10).  Invert it; 0 and 255 are nodata."""
    out = rank_to_suitability(lc_rank)
    return out.astype(np.float32)


def build_protected_suitability(ps_rank):
    """`protected_status_reclassified.tif` is a 1..10 cost rank
    (well protected = 3 ... unprotected = 10).  Invert it."""
    out = rank_to_suitability(ps_rank)
    return out.astype(np.float32)


# --------------------------------------------------------------------------
# Validation against the independent habitat-core polygons
# --------------------------------------------------------------------------


def core_mask(dataset_dir, reference_profile, shape):
    """Rasterise Mountain_Lion_Habitat.geojson onto the analysis grid."""
    gj_path = os.path.join(dataset_dir, "Mountain_Lion_Habitat.geojson")
    if not os.path.exists(gj_path):
        return None
    try:
        from rasterio.features import rasterize
        from rasterio.warp import transform as wtransform
    except Exception:
        return None

    with open(gj_path, "r", encoding="utf-8") as fh:
        gj = json.load(fh)

    dst_crs = reference_profile["crs"].to_string()

    def project(geom):
        if geom["type"] == "Polygon":
            rings = []
            for ring in geom["coordinates"]:
                xs = [p[0] for p in ring]
                ys = [p[1] for p in ring]
                x, y = wtransform("EPSG:4326", dst_crs, xs, ys)
                rings.append([(float(a), float(b)) for a, b in zip(x, y)])
            return {"type": "Polygon", "coordinates": rings}
        if geom["type"] == "MultiPolygon":
            return {
                "type": "MultiPolygon",
                "coordinates": [project({"type": "Polygon", "coordinates": p})["coordinates"]
                                for p in geom["coordinates"]],
            }
        raise ValueError("unsupported geometry: " + geom["type"])

    shapes = [(project(f["geometry"]), 1) for f in gj["features"] if f.get("geometry")]
    if not shapes:
        return None
    return rasterize(
        shapes,
        out_shape=shape,
        transform=reference_profile["transform"],
        fill=0,
        dtype="uint8",
    ).astype(bool)


def rank_auc(pos, neg, max_samples=400000, seed=7):
    """Rank-based AUC (Mann-Whitney U) with subsampling for speed."""
    rng = np.random.default_rng(seed)
    if pos.size > max_samples:
        pos = rng.choice(pos, max_samples, replace=False)
    if neg.size > max_samples:
        neg = rng.choice(neg, max_samples, replace=False)
    if pos.size == 0 or neg.size == 0:
        return float("nan")
    allv = np.concatenate([pos, neg])
    order = allv.argsort(kind="mergesort")
    ranks = np.empty(allv.size, dtype=np.float64)
    ranks[order] = np.arange(1, allv.size + 1, dtype=np.float64)
    # average ties
    s = np.sort(allv)
    i = 0
    while i < s.size:
        j = i + 1
        while j < s.size and s[j] == s[i]:
            j += 1
        if j - i > 1:
            ranks[(allv == s[i])] = (i + 1 + j) / 2.0
        i = j
    r_pos = ranks[: pos.size].sum()
    u = r_pos - pos.size * (pos.size + 1) / 2.0
    return float(u / (pos.size * neg.size))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", default=None, help="path to the MountainLionNew folder")
    ap.add_argument("--outdir", default=None, help="output folder (default: pred_results)")
    ap.add_argument("--no-validation", action="store_true",
                    help="skip the habitat-core validation section")
    args = ap.parse_args(argv)

    dataset = find_dataset_dir(args.dataset)
    outdir = args.outdir or os.path.join(HERE, "pred_results")
    if not os.path.isabs(outdir):
        outdir = os.path.join(HERE, outdir)
    os.makedirs(outdir, exist_ok=True)

    print("Dataset :", dataset)
    print("Output  :", outdir)
    print()

    # ---------------- load the four criteria -----------------------------
    rugged_raw, profile = read_band(os.path.join(dataset, "ruggedness.tif"), 1)
    dist_raw, _ = read_band(os.path.join(dataset, "distance.tif"), 1)
    lc_raw, _ = read_band(os.path.join(dataset, "landcover_reclassified.tif"), 1)
    ps_raw, _ = read_band(os.path.join(dataset, "protected_status_reclassified.tif"), 1)

    shape = rugged_raw.shape
    for nm, arr in (("distance", dist_raw), ("landcover", lc_raw),
                    ("protected", ps_raw)):
        if arr.shape != shape:
            raise SystemExit("ERROR: grid mismatch for %s: %s vs %s"
                             % (nm, arr.shape, shape))

    # ruggedness comes from a 4-band file; only band 1 carries data
    if not np.any(rugged_raw):
        raise SystemExit("ERROR: ruggedness band 1 is empty")

    # ---------------- reclassify / harmonise to suitability 1..10 --------
    s_rugged = build_ruggedness_suitability(rugged_raw)
    s_road = build_road_distance_suitability(dist_raw)
    s_land = build_landcover_suitability(lc_raw)
    s_prot = build_protected_suitability(ps_raw)

    # ---------------- valid-data mask ------------------------------------
    # Land cover 0 / 255 mark background and nodata; those cells are excluded
    # from the corridor analysis entirely.
    valid = np.ones(shape, dtype=bool)
    for nd in NODATA_LANDCOVER:
        valid &= lc_raw != nd
    valid &= np.isfinite(rugged_raw) & np.isfinite(dist_raw) & np.isfinite(ps_raw)

    # ---------------- weighted overlay -----------------------------------
    total_w = sum(WEIGHTS.values())
    comp = (
        WEIGHTS["landcover"] * s_land
        + WEIGHTS["road_distance"] * s_road
        + WEIGHTS["protected_status"] * s_prot
        + WEIGHTS["ruggedness"] * s_rugged
    ) / total_w

    comp = np.clip(comp, S_LO, S_HI).astype(np.float32)
    comp = np.where(valid, comp, np.nan).astype(np.float32)

    # ---------------- report ---------------------------------------------
    lines = []
    W = lines.append
    W("Mountain lion corridor / habitat-suitability cost surface")
    W("=" * 62)
    W("")
    W("Dataset                      : %s" % dataset)
    W("Grid                         : %d cols x %d rows" % (shape[1], shape[0]))
    W("CRS                          : %s" % profile["crs"])
    W("Cell size                    : %.1f m" % abs(profile["transform"].a))
    W("Valid cells                  : %d (%.1f%% of grid)"
      % (int(valid.sum()), 100.0 * valid.mean()))
    W("")
    W("Scale: 1 = least suitable / highest resistance, 10 = most suitable")
    W("")
    W("Criteria (all harmonised to 1-10, 10 = most suitable)")
    W("-" * 62)
    W("  %-18s %-7s %s" % ("criterion", "weight", "source / transformation"))
    W("  %-18s %-7.2f %s" % ("land cover", WEIGHTS["landcover"],
                            "landcover_reclassified.tif, cost rank inverted"))
    W("  %-18s %-7.2f %s" % ("road distance", WEIGHTS["road_distance"],
                            "distance.tif (0-10) rescaled 1-10, farther = better"))
    W("  %-18s %-7.2f %s" % ("protected status", WEIGHTS["protected_status"],
                            "protected_status_reclassified.tif, rank inverted"))
    W("  %-18s %-7.2f %s" % ("ruggedness", WEIGHTS["ruggedness"],
                            "ruggedness.tif reclassified (peaked response)"))
    W("  %-18s %-7.2f" % ("total", total_w))
    W("")
    W("Ruggedness reclassification (raw -> suitability)")
    W("-" * 62)
    keys = sorted(RUGGEDNESS_SUITABILITY)
    W("  " + "  ".join("%d->%d" % (k, RUGGEDNESS_SUITABILITY[k]) for k in keys)
      + "  >=10->%d" % RUGGEDNESS_DEFAULT)
    W("")
    W("Composite surface statistics")
    W("-" * 62)
    v = comp[valid]
    qs = np.percentile(v, [0, 5, 25, 50, 75, 95, 100])
    W("  cells        : %d" % v.size)
    W("  min          : %.3f" % float(v.min()))
    W("  mean         : %.3f" % float(v.mean()))
    W("  max          : %.3f" % float(v.max()))
    W("  std          : %.3f" % float(v.std()))
    W("  percentiles  : 5%%=%.2f 25%%=%.2f 50%%=%.2f 75%%=%.2f 95%%=%.2f"
      % (qs[1], qs[2], qs[3], qs[4], qs[5]))
    W("")
    W("Criterion contribution (mean suitability inside the valid extent)")
    W("-" * 62)
    for label, arr in (
        ("land cover      ", s_land),
        ("road distance   ", s_road),
        ("protected status", s_prot),
        ("ruggedness      ", s_rugged),
    ):
        W("  %s  mean=%.3f  min=%.1f  max=%.1f"
          % (label, float(arr[valid].mean()), float(arr[valid].min()),
             float(arr[valid].max())))
    W("")

    # ---------------- validation against habitat cores -------------------
    if not args.no_validation:
        try:
            cm = core_mask(dataset, profile, shape)
        except Exception as exc:  # pragma: no cover
            cm = None
            print("validation skipped:", exc)
        if cm is not None and cm.any():
            inside = cm & valid
            outside = (~cm) & valid
            if inside.any() and outside.any():
                auc = rank_auc(comp[inside], comp[outside])
                W("Validation against Mountain_Lion_Habitat.geojson cores")
                W("-" * 62)
                W("  core cells               : %d" % int(inside.sum()))
                W("  mean composite in cores  : %.3f" % float(comp[inside].mean()))
                W("  mean composite elsewhere : %.3f" % float(comp[outside].mean()))
                W("  mean land cover rank     : %.3f (landscape %.3f)"
                  % (float(lc_raw[inside].mean()), float(lc_raw[outside].mean())))
                W("  mean protected rank      : %.3f (landscape %.3f)"
                  % (float(ps_raw[inside].mean()), float(ps_raw[outside].mean())))
                W("  AUC (cores vs landscape) : %.3f" % auc)
                W("")
                print("Validation: mean composite %.3f in cores vs %.3f elsewhere, AUC=%.3f"
                      % (float(comp[inside].mean()), float(comp[outside].mean()), auc))

    # ---------------- write the composite surface ------------------------
    # 8-bit greyscale PNG on the native analysis grid:
    #   brightness == habitat suitability (255 = 10, 0 = nodata)
    arr8 = np.zeros(shape, dtype=np.uint8)
    scaled = np.rint(comp[valid] / S_HI * 255.0)
    arr8[valid] = np.clip(scaled, 1, 255).astype(np.uint8)

    png_path = os.path.join(outdir, OUT_PNG)
    write_png_gray8(png_path, arr8)
    W("Outputs")
    W("-" * 62)
    W("  %s  (%d x %d, 8-bit greyscale PNG)"
      % (png_path, shape[1], shape[0]))
    W("    brightness = habitat suitability (0 = nodata, 255 = suitability 10)")

    # georeferenced float32 copy so the surface remains usable in a GIS
    tif_path = os.path.join(outdir, OUT_TIF)
    tif_profile = profile.copy()
    tif_profile.update(
        driver="GTiff", dtype="float32", count=1, nodata=-9999.0, compress="deflate"
    )
    for key in ("vrt_parameters", "blockxsize", "blockysize"):
        tif_profile.pop(key, None)
    with rasterio.open(tif_path, "w", **tif_profile) as dst:
        dst.write(np.where(valid, comp, -9999.0).astype(np.float32), 1)
        dst.update_tags(
            WEIGHT_LANDCOVER=str(WEIGHTS["landcover"]),
            WEIGHT_ROAD_DISTANCE=str(WEIGHTS["road_distance"]),
            WEIGHT_PROTECTED_STATUS=str(WEIGHTS["protected_status"]),
            WEIGHT_RUGGEDNESS=str(WEIGHTS["ruggedness"]),
            VALUE_SCALE="1=least suitable/highest resistance .. 10=most suitable",
            SOURCE="quadruple weighted overlay, see pred_mountainLionCorridor.py",
        )
    W("  %s  (float32 GeoTIFF, nodata -9999, suitability 1-10)" % tif_path)

    txt_path = os.path.join(outdir, OUT_TXT)
    with open(txt_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    print()
    print("\n".join(lines))
    print()
    print("Saved:", png_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
