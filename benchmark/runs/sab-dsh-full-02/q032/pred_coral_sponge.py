"""Raster analysis of bathymetry-derived slope and aspect for coral and sponge
observations around Catalina Island.

The program:
1. Reads the Catalina bathymetry GeoTIFF (NAD83 / California Albers, EPSG:3310).
2. Derives a slope raster (degrees) and an aspect raster (degrees clockwise
   from north, downslope direction) using Horn's 3x3 finite-difference method.
3. Samples elevation, slope and aspect at every observation point in the
   Catalina coral/sponge GeoJSON and writes those fields back into the vector
   database (updated in place, with an additional copy in pred_results/).
4. Computes the mean slope and mean aspect for each coral/sponge vernacular
   name and saves a bar-chart summary to pred_results/CoralandSponge.png.

Run from any directory:  python pred_coral_sponge.py
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform as warp_transform

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "CoralSponge"
RASTER_PATH = DATA_DIR / "CatalinaBathymetry.tif"
GEOJSON_PATH = DATA_DIR / "CoralandSpongeCatalina.geojson"
OUT_DIR = BASE_DIR / "pred_results"
OUT_DIR.mkdir(parents=True, exist_ok=True)
UPDATED_GEOJSON_COPY = OUT_DIR / "CoralandSpongeCatalina_updated.geojson"
SUMMARY_CSV = OUT_DIR / "vernacular_mean_slope_aspect.csv"
FIGURE_PATH = OUT_DIR / "CoralandSponge.png"


# ---------------------------------------------------------------------------
# Raster analysis
# ---------------------------------------------------------------------------
def compute_slope_aspect(elevation: np.ndarray, transform) -> tuple[np.ndarray, np.ndarray]:
    """Return slope (degrees) and aspect (degrees, clockwise from north).

    Horn's 3x3 window is used for both derivatives.  Cell size is taken from
    the geotransform (projected metres).  Aspect is the downslope azimuth:
    0 = north, 90 = east, 180 = south, 270 = west.  Flat cells get aspect 0.
    """
    cell_x = abs(float(transform.a))
    cell_y = abs(float(transform.e))
    if cell_x == 0 or cell_y == 0:
        raise ValueError("Raster transform has a zero cell size.")

    z = elevation.astype(np.float64)
    padded = np.pad(z, 1, mode="edge")
    z1 = padded[:-2, :-2]  # NW
    z2 = padded[:-2, 1:-1]  # N
    z3 = padded[:-2, 2:]  # NE
    z4 = padded[1:-1, :-2]  # W
    z6 = padded[1:-1, 2:]  # E
    z7 = padded[2:, :-2]  # SW
    z8 = padded[2:, 1:-1]  # S
    z9 = padded[2:, 2:]  # SE

    # East-west derivative (positive toward east)
    dz_dx = ((z3 + 2.0 * z6 + z9) - (z1 + 2.0 * z4 + z7)) / (8.0 * cell_x)
    # North-south derivative (positive toward north, row index increases south)
    dz_dy_north = ((z1 + 2.0 * z2 + z3) - (z7 + 2.0 * z8 + z9)) / (8.0 * cell_y)

    slope_rad = np.arctan(np.hypot(dz_dx, dz_dy_north))
    slope_deg = np.degrees(slope_rad)

    # Downslope vector is (-dz/dx, -dz/dy_north); azimuth clockwise from north.
    aspect_deg = np.degrees(np.arctan2(-dz_dx, -dz_dy_north)) % 360.0
    aspect_deg[(np.hypot(dz_dx, dz_dy_north) == 0.0)] = 0.0
    return slope_deg, aspect_deg


# ---------------------------------------------------------------------------
# Vector database update
# ---------------------------------------------------------------------------
def update_geojson_database(
    geojson_path: Path,
    raster_path: Path,
    slope: np.ndarray,
    aspect: np.ndarray,
) -> pd.DataFrame:
    """Sample rasters at every point and write slope/aspect back to GeoJSON."""
    with rasterio.open(raster_path) as src:
        elevation = src.read(1)
        transform = src.transform
        raster_crs = src.crs
        row_count, col_count = elevation.shape

        with open(geojson_path, "r", encoding="utf-8") as fh:
            geojson = json.load(fh)

        features = geojson.get("features", [])
        lons, lats = [], []
        for feat in features:
            geom = feat.get("geometry") or {}
            coords = geom.get("coordinates")
            if not coords or len(coords) < 2:
                lons.append(np.nan)
                lats.append(np.nan)
            else:
                lons.append(float(coords[0]))
                lats.append(float(coords[1]))

        valid = np.isfinite(lons) & np.isfinite(lats)
        xs = np.full(len(features), np.nan)
        ys = np.full(len(features), np.nan)
        if valid.any():
            tx, ty = warp_transform(
                "EPSG:4326",
                raster_crs,
                [lons[i] for i in range(len(features)) if valid[i]],
                [lats[i] for i in range(len(features)) if valid[i]],
            )
            xs[valid] = tx
            ys[valid] = ty

        records = []
        for i, feat in enumerate(features):
            props = feat.setdefault("properties", {})
            if not (np.isfinite(xs[i]) and np.isfinite(ys[i])):
                props["elevation"] = None
                props["slope"] = None
                props["aspect"] = None
                records.append(props)
                continue

            col = int(np.floor((xs[i] - transform.c) / transform.a))
            row = int(np.floor((ys[i] - transform.f) / transform.e))
            if 0 <= row < row_count and 0 <= col < col_count:
                elev_val = float(elevation[row, col])
                slope_val = float(slope[row, col])
                aspect_val = float(aspect[row, col])
                props["elevation"] = round(elev_val, 4)
                props["slope"] = round(slope_val, 4)
                props["aspect"] = round(aspect_val, 4)
            else:
                props["elevation"] = None
                props["slope"] = None
                props["aspect"] = None
            records.append(props)

    # Update the input database in place and keep a copy alongside the outputs.
    with open(geojson_path, "w", encoding="utf-8") as fh:
        json.dump(geojson, fh, ensure_ascii=False)
    with open(UPDATED_GEOJSON_COPY, "w", encoding="utf-8") as fh:
        json.dump(geojson, fh, ensure_ascii=False)

    return pd.DataFrame(records)


# ---------------------------------------------------------------------------
# Aggregation and visualization
# ---------------------------------------------------------------------------
def summarize_by_vernacular(df: pd.DataFrame) -> pd.DataFrame:
    """Mean slope/aspect per coral & sponge vernacular name (fish excluded)."""
    work = df.copy()
    work["slope"] = pd.to_numeric(work.get("slope"), errors="coerce")
    work["aspect"] = pd.to_numeric(work.get("aspect"), errors="coerce")
    work["VernacularNameCategory"] = work.get("VernacularNameCategory", pd.Series(dtype=str))

    # Keep coral/sponge groups; the dataset's 'fish' records are not coral/sponge.
    work = work[work["VernacularNameCategory"].notna()]
    work = work[work["VernacularNameCategory"].astype(str).str.strip().str.lower() != "fish"]
    work = work.dropna(subset=["slope", "aspect"])

    def circular_mean_deg(series: pd.Series) -> float:
        radians = np.radians(series.to_numpy(dtype=float))
        if len(radians) == 0:
            return np.nan
        return float(np.degrees(np.arctan2(np.sin(radians).mean(), np.cos(radians).mean())) % 360.0)

    summary = (
        work.groupby("VernacularNameCategory")
        .agg(
            n=("slope", "size"),
            mean_slope=("slope", "mean"),
            std_slope=("slope", "std"),
            mean_aspect=("aspect", "mean"),
            std_aspect=("aspect", "std"),
            circular_mean_aspect=("aspect", circular_mean_deg),
        )
        .reset_index()
        .sort_values("mean_slope", ascending=False)
        .reset_index(drop=True)
    )
    return summary


def make_figure(summary: pd.DataFrame, out_path: Path) -> None:
    """Create a two-panel horizontal bar chart of mean slope and aspect."""
    if summary.empty:
        raise RuntimeError("No coral/sponge records available to plot.")

    labels = [
        f"{row.VernacularNameCategory} (n={int(row.n):,})"
        for row in summary.itertuples()
    ]
    y = np.arange(len(summary))
    slope = summary["mean_slope"].to_numpy(dtype=float)
    slope_std = summary["std_slope"].fillna(0.0).to_numpy(dtype=float)
    aspect = summary["mean_aspect"].to_numpy(dtype=float)

    # Taller figure when there are many categories.
    fig_height = max(8.5, 0.62 * len(summary) + 2.2)
    fig, (ax_slope, ax_aspect) = plt.subplots(
        1, 2, figsize=(16, fig_height), sharey=True, dpi=200
    )

    # --- Mean slope -------------------------------------------------------
    ax_slope.barh(
        y,
        slope,
        xerr=slope_std,
        color="#2E6DA4",
        edgecolor="#173F5F",
        linewidth=0.7,
        height=0.68,
        error_kw=dict(ecolor="#555555", elinewidth=1.0, capsize=2.5),
        label="Mean slope ± 1 SD",
        zorder=3,
    )
    ax_slope.set_yticks(y)
    ax_slope.set_yticklabels(labels, fontsize=9.5)
    ax_slope.invert_yaxis()
    ax_slope.set_xlabel("Mean slope (degrees)", fontsize=11)
    ax_slope.set_title("Mean Slope by Vernacular Name", fontsize=13, fontweight="bold")
    ax_slope.grid(axis="x", linestyle="--", alpha=0.45, zorder=0)
    ax_slope.set_axisbelow(True)
    x_max = float(np.nanmax(slope + slope_std)) if len(slope) else 1.0
    ax_slope.set_xlim(0, max(x_max * 1.22, 1.0))
    for yi, val, sd in zip(y, slope, slope_std):
        ax_slope.text(
            val + sd + x_max * 0.02,
            yi,
            f"{val:.2f}°",
            va="center",
            fontsize=8.5,
            color="#173F5F",
        )

    # --- Mean aspect ------------------------------------------------------
    ax_aspect.barh(
        y,
        aspect,
        color="#D9822B",
        edgecolor="#8C4B12",
        linewidth=0.7,
        height=0.68,
        zorder=3,
    )
    ax_aspect.set_xlabel("Mean aspect (degrees clockwise from north)", fontsize=11)
    ax_aspect.set_title("Mean Aspect by Vernacular Name", fontsize=13, fontweight="bold")
    ax_aspect.set_xlim(0, 360)
    ax_aspect.set_xticks([0, 45, 90, 135, 180, 225, 270, 315, 360])
    ax_aspect.grid(axis="x", linestyle="--", alpha=0.45, zorder=0)
    ax_aspect.set_axisbelow(True)
    for yi, val in zip(y, aspect):
        ax_aspect.text(
            min(val + 5.0, 355.0),
            yi,
            f"{val:.1f}°",
            va="center",
            ha="left" if val < 300 else "right",
            fontsize=8.5,
            color="#6E3A0A",
        )

    # Compass quadrant hints on the aspect axis.
    ax_aspect.text(
        0.5,
        -0.105,
        "0°/360° = N, 90° = E, 180° = S, 270° = W",
        transform=ax_aspect.transAxes,
        ha="center",
        va="top",
        fontsize=8.5,
        color="#555555",
    )

    fig.suptitle(
        "Catalina Island Coral & Sponge Distribution: Mean Slope and Aspect by Vernacular Name",
        fontsize=15,
        fontweight="bold",
        y=0.985,
    )
    fig.text(
        0.5,
        0.955,
        "Bathymetry-derived terrain (Horn 3×3, 88.03 m cells, EPSG:3310); "
        "slope/aspect sampled at observation points; fish records excluded",
        ha="center",
        va="top",
        fontsize=9.5,
        color="#444444",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 0.935))
    fig.subplots_adjust(wspace=0.08, bottom=0.10)
    fig.savefig(out_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> None:
    with rasterio.open(RASTER_PATH) as src:
        elevation = src.read(1)
        transform = src.transform

    slope, aspect = compute_slope_aspect(elevation, transform)

    # Update the GeoJSON database with sampled slope/aspect (and elevation).
    df = update_geojson_database(GEOJSON_PATH, RASTER_PATH, slope, aspect)

    summary = summarize_by_vernacular(df)
    summary.to_csv(SUMMARY_CSV, index=False)
    make_figure(summary, FIGURE_PATH)

    print(f"Updated database: {GEOJSON_PATH}")
    print(f"Updated copy:     {UPDATED_GEOJSON_COPY}")
    print(f"Summary table:    {SUMMARY_CSV}")
    print(f"Figure:           {FIGURE_PATH}")
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
