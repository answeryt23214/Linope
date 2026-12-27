"""Compute and visualize Euclidean distance from raster cells to the nearest road.

Input data are read from ``benchmark/datasets/MountainLionNew`` (relative to the
workspace root).  The road and mountain-lion habitat GeoJSON layers are
reprojected from WGS84 to the CRS of the reference elevation raster, roads are
rasterized at the reference grid resolution, and a Euclidean distance transform
is used to obtain the distance (in metres) from every cell centre to the
nearest road cell.  The resulting surface is rendered together with the
mountain-lion habitat boundaries and written to
``pred_results/distance_to_habitat.png``.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import rasterio
from matplotlib.colors import PowerNorm
from matplotlib.lines import Line2D
from matplotlib.path import Path as MplPath
from matplotlib.patches import PathPatch, Polygon
import matplotlib.patheffects as path_effects
from rasterio.crs import CRS
from rasterio.features import geometry_mask, rasterize
from rasterio.warp import transform, transform_geom
from scipy.ndimage import distance_transform_edt


BASE_DIR = Path(__file__).resolve().parent
DATASET_CANDIDATES = [
    BASE_DIR / "benchmark" / "datasets" / "MountainLionNew",
    BASE_DIR / "benchmark" / "datasets" / "MountainLionNew" / "MountainLionNew",
    BASE_DIR / "datasets" / "MountainLionNew",
    BASE_DIR / "datasets" / "MountainLionNew" / "MountainLionNew",
]
OUTPUT_PATH = BASE_DIR / "pred_results" / "distance_to_habitat.png"


def find_dataset_dir() -> Path:
    """Find the directory containing the MountainLionNew input files."""
    required = ("Elevation.tif", "road.geojson", "Mountain_Lion_Habitat.geojson")
    for candidate in DATASET_CANDIDATES:
        if all((candidate / name).is_file() for name in required):
            return candidate

    # Fall back to a recursive search so the script also works if the dataset
    # is nested slightly differently under the workspace.
    for elevation in BASE_DIR.rglob("Elevation.tif"):
        candidate = elevation.parent
        if all((candidate / name).is_file() for name in required):
            return candidate
    raise FileNotFoundError(
        "Could not locate Elevation.tif, road.geojson and "
        "Mountain_Lion_Habitat.geojson under the workspace."
    )


def _flatten_road_coordinates(
    road_features: list[dict],
) -> tuple[list[float], list[float], list[tuple[str, list[tuple[int, int]]]]]:
    """Flatten line coordinates and record slices for rebuilding geometries."""
    xs: list[float] = []
    ys: list[float] = []
    layout: list[tuple[str, list[tuple[int, int]]]] = []

    for feature in road_features:
        geom = feature.get("geometry")
        if not geom:
            continue
        geom_type = geom.get("type")
        coords = geom.get("coordinates")
        if not coords:
            continue

        parts: list[tuple[int, int]] = []
        if geom_type == "LineString":
            start = len(xs)
            for point in coords:
                xs.append(float(point[0]))
                ys.append(float(point[1]))
            parts.append((start, len(xs)))
        elif geom_type == "MultiLineString":
            for line in coords:
                start = len(xs)
                for point in line:
                    xs.append(float(point[0]))
                    ys.append(float(point[1]))
                parts.append((start, len(xs)))
        else:
            continue

        if parts:
            layout.append((geom_type, parts))

    return xs, ys, layout


def _transformed_road_shapes(
    layout: list[tuple[str, list[tuple[int, int]]]],
    xs: list[float],
    ys: list[float],
):
    """Yield rasterio (geometry, value) pairs after coordinate transformation."""
    for geom_type, parts in layout:
        if geom_type == "LineString":
            start, end = parts[0]
            coords = [(xs[i], ys[i]) for i in range(start, end)]
            yield {"type": "LineString", "coordinates": coords}, 1
        else:
            lines = [
                [(xs[i], ys[i]) for i in range(start, end)]
                for start, end in parts
            ]
            yield {"type": "MultiLineString", "coordinates": lines}, 1


def polygon_rings(geometry: dict) -> list[np.ndarray]:
    """Return exterior and interior rings from a Polygon/MultiPolygon geometry."""
    rings: list[np.ndarray] = []
    geom_type = geometry.get("type")
    coords = geometry.get("coordinates", [])
    if geom_type == "Polygon":
        polygons = [coords]
    elif geom_type == "MultiPolygon":
        polygons = coords
    else:
        return rings

    for polygon in polygons:
        for ring in polygon:
            if len(ring) >= 3:
                rings.append(np.asarray(ring, dtype=float))
    return rings


def geometry_patch(geometry: dict, scale: float = 1.0, **kwargs) -> PathPatch | Polygon:
    """Create a matplotlib patch for a polygon geometry (holes supported)."""
    geom_type = geometry.get("type")
    if geom_type == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geom_type == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        raise ValueError(f"Unsupported geometry type: {geom_type}")

    vertices: list[np.ndarray] = []
    codes: list[int] = []
    for polygon in polygons:
        for ring in polygon:
            ring_arr = np.asarray(ring, dtype=float) * scale
            if len(ring_arr) < 3:
                continue
            if not np.allclose(ring_arr[0], ring_arr[-1]):
                ring_arr = np.vstack([ring_arr, ring_arr[0]])
            vertices.append(ring_arr)
            ring_codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(ring_arr) - 2)
            ring_codes.append(MplPath.CLOSEPOLY)
            codes.extend(ring_codes)

    if not vertices:
        raise ValueError("Polygon geometry contains no valid rings")
    path = MplPath(np.vstack(vertices), codes)
    return PathPatch(path, **kwargs)


def main() -> None:
    dataset_dir = find_dataset_dir()
    elevation_path = dataset_dir / "Elevation.tif"
    road_path = dataset_dir / "road.geojson"
    habitat_path = dataset_dir / "Mountain_Lion_Habitat.geojson"

    with rasterio.open(elevation_path) as src:
        shape = (src.height, src.width)
        transform_affine = src.transform
        raster_crs = src.crs
        bounds = src.bounds
        resolution = src.res

    # ------------------------------------------------------------------
    # 1. Reproject and rasterize the vector roads onto the reference grid
    # ------------------------------------------------------------------
    with road_path.open("r", encoding="utf-8") as fh:
        road_geojson = json.load(fh)
    road_features = road_geojson.get("features", [])
    if not road_features:
        raise ValueError(f"No road features found in {road_path}")

    xs, ys, layout = _flatten_road_coordinates(road_features)
    if not xs:
        raise ValueError(f"No line coordinates found in {road_path}")

    src_crs = CRS.from_epsg(4326)  # GeoJSON coordinates are WGS84 longitude/latitude
    tx, ty = transform(src_crs, raster_crs, xs, ys)
    print(
        f"Transformed {len(road_features):,} road features "
        f"({len(tx):,} vertices) from WGS84 to {raster_crs.to_string()}."
    )

    road_mask = rasterize(
        _transformed_road_shapes(layout, list(tx), list(ty)),
        out_shape=shape,
        transform=transform_affine,
        fill=0,
        all_touched=False,
        dtype="uint8",
    ).astype(bool)

    road_cells = int(road_mask.sum())
    if road_cells == 0:
        raise RuntimeError("Road rasterization produced no road cells.")
    print(f"Rasterized roads occupy {road_cells:,} grid cells.")

    # ------------------------------------------------------------------
    # 2. Euclidean distance from each cell centre to the nearest road cell
    # ------------------------------------------------------------------
    # scipy's EDT measures distance from every non-zero cell to the nearest
    # zero cell.  Passing the inverse road mask therefore gives each cell's
    # Euclidean distance to the nearest road cell; sampling converts pixel
    # units to metres because the reference CRS is projected (UTM zone 11N).
    pixel_size_y = abs(float(resolution[1]))
    pixel_size_x = abs(float(resolution[0]))
    distance_m = distance_transform_edt(
        ~road_mask,
        sampling=(pixel_size_y, pixel_size_x),
    ).astype(np.float32)

    print(
        "Distance to nearest road (m): "
        f"min={float(distance_m.min()):.1f}, "
        f"median={float(np.median(distance_m)):.1f}, "
        f"mean={float(distance_m.mean()):.1f}, "
        f"max={float(distance_m.max()):.1f}"
    )

    # ------------------------------------------------------------------
    # 3. Read/reproject the mountain-lion habitat boundaries for context
    # ------------------------------------------------------------------
    with habitat_path.open("r", encoding="utf-8") as fh:
        habitat_geojson = json.load(fh)
    habitat_features = habitat_geojson.get("features", [])
    habitat_geometries = [
        transform_geom(src_crs, raster_crs, feat["geometry"])
        for feat in habitat_features
        if feat.get("geometry")
    ]
    if habitat_geometries:
        habitat_mask = geometry_mask(
            habitat_geometries,
            out_shape=shape,
            transform=transform_affine,
            invert=True,
            all_touched=True,
        )
        if habitat_mask.any():
            hab_dist = distance_m[habitat_mask]
            print(
                "Distance within mapped mountain-lion habitat (m): "
                f"min={float(hab_dist.min()):.1f}, "
                f"mean={float(hab_dist.mean()):.1f}, "
                f"max={float(hab_dist.max()):.1f}"
            )

    # ------------------------------------------------------------------
    # 4. Visualize and save the result
    # ------------------------------------------------------------------
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    distance_km = distance_m / 1000.0
    left, bottom, right, top = bounds
    extent_km = (left / 1000.0, right / 1000.0, bottom / 1000.0, top / 1000.0)
    vmax = max(1.0, float(np.ceil(distance_km.max())))

    fig, ax = plt.subplots(figsize=(12.5, 10.0), dpi=180)
    im = ax.imshow(
        distance_km,
        origin="upper",
        extent=extent_km,
        cmap="viridis",
        norm=PowerNorm(gamma=0.5, vmin=0.0, vmax=vmax),
        interpolation="bilinear",
        aspect="equal",
    )

    # Overlay habitat boundaries with a light halo for visibility.
    for geom in habitat_geometries:
        if geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        patch = geometry_patch(
            geom,
            scale=0.001,  # geometry is in metres; map axes are in kilometres
            facecolor="none",
            edgecolor="#ff3b30",
            linewidth=1.8,
            zorder=5,
        )
        patch.set_path_effects(
            [
                path_effects.Stroke(linewidth=3.4, foreground="white", alpha=0.9),
                path_effects.Normal(),
            ]
        )
        ax.add_patch(patch)

    cbar = fig.colorbar(im, ax=ax, fraction=0.036, pad=0.025, shrink=0.82)
    cbar.set_label("Euclidean distance to nearest road (km)", fontsize=11, labelpad=10)
    cbar.ax.tick_params(labelsize=9)

    ax.set_xlabel("Easting (km, NAD83 / UTM Zone 11N)", fontsize=10)
    ax.set_ylabel("Northing (km, NAD83 / UTM Zone 11N)", fontsize=10)
    ax.tick_params(labelsize=9)
    ax.grid(True, linestyle=":", linewidth=0.5, color="white", alpha=0.35)

    ax.set_title(
        "Euclidean Distance from the Nearest Road\n"
        "Mountain Lion Habitat Suitability",
        fontsize=16,
        fontweight="bold",
        pad=32,
    )
    ax.text(
        0.0,
        1.014,
        "Distance surface derived from vector road data; habitat patches outlined in red",
        transform=ax.transAxes,
        fontsize=9.5,
        color="#444444",
        ha="left",
        va="bottom",
    )

    legend_handles = [
        Line2D(
            [0],
            [0],
            color="#ff3b30",
            lw=2.0,
            label="Mountain lion habitat",
        )
    ]
    ax.legend(
        handles=legend_handles,
        loc="upper right",
        fontsize=9,
        frameon=True,
        facecolor="white",
        edgecolor="0.75",
        framealpha=0.9,
    )

    # Simple 10 km scale bar in the lower-right corner.
    map_width_km = (right - left) / 1000.0
    map_height_km = (top - bottom) / 1000.0
    scale_km = 10.0
    x1 = right / 1000.0 - 0.03 * map_width_km
    x0 = x1 - scale_km
    y0 = bottom / 1000.0 + 0.045 * map_height_km
    bar = ax.plot(
        [x0, x1],
        [y0, y0],
        color="black",
        linewidth=5,
        solid_capstyle="butt",
        zorder=6,
    )[0]
    bar.set_path_effects(
        [path_effects.Stroke(linewidth=8, foreground="white", alpha=0.95), path_effects.Normal()]
    )
    ax.text(
        (x0 + x1) / 2.0,
        y0 + 0.012 * map_height_km,
        f"{scale_km:g} km",
        ha="center",
        va="bottom",
        fontsize=9,
        fontweight="bold",
        color="black",
        zorder=7,
        path_effects=[path_effects.withStroke(linewidth=2.5, foreground="white")],
    )

    fig.subplots_adjust(left=0.07, right=0.94, top=0.90, bottom=0.08)
    fig.savefig(OUTPUT_PATH, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"Saved visualization to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
