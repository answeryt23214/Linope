#!/usr/bin/env python3
"""Map public-transit access and demographic need in Hamilton County, TN.

The script reads the supplied GeoJSON files, enriches census block groups with
poverty, population-density, and zero-vehicle indicators, overlays the existing
bus service area, and writes ``pred_results/transit_access.png``.

It is intentionally self-contained: only the Python standard library plus
NumPy, pandas, and Matplotlib are required.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LogNorm, Normalize, to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, PathPatch
from matplotlib.path import Path as MplPath


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "TransitAccessDemographic"
DEMOGRAPHICS_PATH = DATA_DIR / "HamiltonDemographics.geojson"
SERVICE_AREA_PATH = DATA_DIR / "BusServiceArea.geojson"
OUTPUT_PATH = BASE_DIR / "pred_results" / "transit_access.png"

# Local equirectangular projection centered on Hamilton County, TN.
LAT0 = 35.20
LON0 = -85.20
SQ_METERS_PER_SQ_MILE = 2_589_988.110336
MI_PER_DEG_LAT = 69.055
MI_PER_DEG_LON = 69.172 * math.cos(math.radians(LAT0))


def project_ring(ring: list[list[float]]) -> np.ndarray:
    """Project a GeoJSON ring (lon/lat) to local miles."""
    arr = np.asarray(ring, dtype=float)
    x = (arr[:, 0] - LON0) * MI_PER_DEG_LON
    y = (arr[:, 1] - LAT0) * MI_PER_DEG_LAT
    return np.column_stack((x, y))


def signed_area(ring: np.ndarray) -> float:
    """Return signed planar area of a ring."""
    x = ring[:, 0]
    y = ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def geometry_to_path(geometry: dict) -> MplPath:
    """Convert a GeoJSON Polygon/MultiPolygon to a compound Matplotlib Path.

    Exterior rings are forced counter-clockwise and interior rings clockwise,
    so holes render correctly under either non-zero or even-odd filling.
    """
    if geometry["type"] == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geometry["type"] == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        raise ValueError(f"Unsupported geometry type: {geometry['type']}")

    vertices: list[np.ndarray] = []
    codes: list[int] = []
    for polygon in polygons:
        for ring_index, ring in enumerate(polygon):
            pts = project_ring(ring)
            if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
                pts = pts[:-1]
            if len(pts) < 3:
                continue

            area = signed_area(pts)
            want_ccw = ring_index == 0
            if (area > 0) != want_ccw:
                pts = pts[::-1]

            closed = np.vstack((pts, pts[0]))
            vertices.append(closed)
            codes.extend(
                [MplPath.MOVETO]
                + [MplPath.LINETO] * (len(pts) - 1)
                + [MplPath.CLOSEPOLY]
            )

    if not vertices:
        raise ValueError("Geometry contains no valid rings")
    return MplPath(np.vstack(vertices), codes)


def point_in_ring(x: float, y: float, ring: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon test for a single ring."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_in_geometry(x: float, y: float, geometry: dict) -> bool:
    """Point-in-polygon test honoring interior rings (holes)."""
    if geometry["type"] == "Polygon":
        polygons = [geometry["coordinates"]]
    else:
        polygons = geometry["coordinates"]
    for polygon in polygons:
        if point_in_ring(x, y, polygon[0]) and not any(
            point_in_ring(x, y, hole) for hole in polygon[1:]
        ):
            return True
    return False


def load_layers() -> tuple[pd.DataFrame, list[dict], dict]:
    """Load demographic attributes, geometries, and the bus service area."""
    with DEMOGRAPHICS_PATH.open("r", encoding="utf-8") as handle:
        demographics = json.load(handle)
    with SERVICE_AREA_PATH.open("r", encoding="utf-8") as handle:
        service_area = json.load(handle)

    features = demographics["features"]
    df = pd.DataFrame([feature["properties"] for feature in features])
    geometries = [feature["geometry"] for feature in features]
    service_geometry = service_area["features"][0]["geometry"]
    return df, geometries, service_geometry


def enrich_data(df: pd.DataFrame, service_geometry: dict) -> pd.DataFrame:
    """Create interpretable rates, densities, composite index, and coverage flag."""
    df = df.copy()
    df["population"] = pd.to_numeric(
        df["populationtotals_TOTPOP_CY"], errors="coerce"
    ).fillna(0.0)
    df["poverty_households"] = pd.to_numeric(
        df["households_ACSHHBPOV"], errors="coerce"
    ).fillna(0.0)
    df["zero_vehicle_households"] = pd.to_numeric(
        df["AtRisk_ACSOVEH0"], errors="coerce"
    ).fillna(0.0)
    df["land_sqmi"] = (
        pd.to_numeric(df["AREALAND"], errors="coerce").fillna(0.0)
        / SQ_METERS_PER_SQ_MILE
    )

    positive_pop = df["population"] > 0
    positive_land = df["land_sqmi"] > 0

    # Rates per 1,000 residents avoid relying on total-household counts, which
    # are not present in the supplied source table.
    df["poverty_per_1k"] = np.where(
        positive_pop, df["poverty_households"] / df["population"] * 1000.0, np.nan
    )
    df["zero_vehicle_per_1k"] = np.where(
        positive_pop,
        df["zero_vehicle_households"] / df["population"] * 1000.0,
        np.nan,
    )
    df["population_density"] = np.where(
        positive_pop & positive_land,
        df["population"] / df["land_sqmi"],
        np.nan,
    )

    # Composite transit-need index: equal-weight mean of the percentile ranks
    # of poverty, population density, and zero-vehicle households.
    rank_columns = []
    for column in ["poverty_per_1k", "population_density", "zero_vehicle_per_1k"]:
        rank_column = f"{column}_pct_rank"
        df[rank_column] = df[column].rank(pct=True, method="average")
        rank_columns.append(rank_column)
    df["transit_need_index"] = df[rank_columns].mean(axis=1) * 100.0

    df["lon"] = pd.to_numeric(df["CENTLON"], errors="coerce")
    df["lat"] = pd.to_numeric(df["CENTLAT"], errors="coerce")
    df["in_service_area"] = [
        point_in_geometry(lon, lat, service_geometry)
        if pd.notna(lon) and pd.notna(lat)
        else False
        for lon, lat in zip(df["lon"], df["lat"])
    ]
    return df


def add_north_arrow(ax: plt.Axes) -> None:
    """Add a small north arrow to an axes."""
    ax.annotate(
        "N",
        xy=(0.945, 0.945),
        xytext=(0.945, 0.875),
        xycoords="axes fraction",
        textcoords="axes fraction",
        ha="center",
        va="bottom",
        fontsize=8.5,
        fontweight="bold",
        color="#303030",
        arrowprops=dict(
            arrowstyle="-|>",
            color="#303030",
            lw=1.0,
            shrinkA=0,
            shrinkB=2,
        ),
        zorder=20,
    )


def add_scale_bar(ax: plt.Axes, x0: float, y0: float, miles: float = 5.0) -> None:
    """Add a simple two-segment scale bar in map-mile coordinates."""
    half = miles / 2.0
    bar_height = 0.42
    ax.add_patch(
        plt.Rectangle(
            (x0 - 0.4, y0 - 0.25),
            miles + 0.8,
            1.35,
            facecolor="white",
            edgecolor="none",
            alpha=0.88,
            zorder=21,
        )
    )
    ax.add_patch(
        plt.Rectangle(
            (x0, y0), half, bar_height, facecolor="#222222",
            edgecolor="#222222", linewidth=0.5, zorder=22
        )
    )
    ax.add_patch(
        plt.Rectangle(
            (x0 + half, y0), half, bar_height, facecolor="white",
            edgecolor="#222222", linewidth=0.5, zorder=22
        )
    )
    for offset, label in [(0, "0"), (half, "2.5"), (miles, "5 mi")]:
        ax.text(
            x0 + offset,
            y0 + bar_height + 0.18,
            label,
            ha="center",
            va="bottom",
            fontsize=6.5,
            color="#222222",
            zorder=23,
        )


def add_metric_panel(
    ax: plt.Axes,
    df: pd.DataFrame,
    paths: list[MplPath],
    service_path: MplPath,
    column: str,
    cmap_name: str,
    norm,
    letter: str,
    title: str,
    subtitle: str,
    colorbar_label: str,
    colorbar_ticks: list[float],
    colorbar_ticklabels: list[str] | None = None,
    extend: str = "neither",
) -> None:
    """Draw one choropleth panel with the bus service area overlay."""
    cmap = plt.get_cmap(cmap_name).copy()
    cmap.set_bad("#d9d9d9")

    values = df[column].to_numpy(dtype=float)
    for path, value in zip(paths, values):
        if np.isfinite(value):
            facecolor = cmap(norm(value))
        else:
            facecolor = "#d9d9d9"
        ax.add_patch(
            PathPatch(
                path,
                facecolor=facecolor,
                edgecolor="white",
                linewidth=0.38,
                zorder=2,
            )
        )

    # Bus service area: translucent fill + strong boundary, preserving holes.
    ax.add_patch(
        PathPatch(
            service_path,
            facecolor=to_rgba("#1E88E5", 0.13),
            edgecolor="#0B4F9C",
            linewidth=1.55,
            zorder=8,
        )
    )

    ax.set_title(
        f"{letter}   {title}",
        loc="left",
        fontsize=12.2,
        fontweight="bold",
        color="#202020",
        pad=19,
    )
    ax.text(
        0.0,
        1.018,
        subtitle,
        transform=ax.transAxes,
        fontsize=8.4,
        color="#555555",
        ha="left",
        va="bottom",
    )

    scalar_map = plt.cm.ScalarMappable(cmap=cmap, norm=norm)
    scalar_map.set_array([])
    colorbar = ax.figure.colorbar(
        scalar_map,
        ax=ax,
        orientation="vertical",
        fraction=0.043,
        pad=0.016,
        shrink=0.78,
        extend=extend,
    )
    colorbar.set_ticks(colorbar_ticks)
    if colorbar_ticklabels is not None:
        colorbar.set_ticklabels(colorbar_ticklabels)
    colorbar.ax.tick_params(labelsize=7.3, length=2.5, width=0.5, colors="#444444")
    colorbar.outline.set_edgecolor("#b5b5b5")
    colorbar.outline.set_linewidth(0.5)
    colorbar.set_label(colorbar_label, fontsize=8.2, labelpad=7, color="#333333")


def make_figure() -> Path:
    """Build and save the four-panel transit-access figure."""
    df, geometries, service_geometry = load_layers()
    df = enrich_data(df, service_geometry)
    paths = [geometry_to_path(geometry) for geometry in geometries]
    service_path = geometry_to_path(service_geometry)

    all_vertices = np.vstack([path.vertices for path in paths] + [service_path.vertices])
    x_min, y_min = all_vertices.min(axis=0)
    x_max, y_max = all_vertices.max(axis=0)
    pad_x = 0.9
    pad_y = 0.9
    extent = (x_min - pad_x, x_max + pad_x, y_min - pad_y, y_max + pad_y)

    n_groups = len(df)
    total_population = int(df["population"].sum())
    served = df["in_service_area"]
    served_groups = int(served.sum())
    pop_share = df.loc[served, "population"].sum() / df["population"].sum() * 100
    poverty_share = (
        df.loc[served, "poverty_households"].sum()
        / df["poverty_households"].sum()
        * 100
    )
    zero_veh_share = (
        df.loc[served, "zero_vehicle_households"].sum()
        / df["zero_vehicle_households"].sum()
        * 100
    )

    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.facecolor": "#ffffff",
            "figure.facecolor": "#ffffff",
        }
    )

    fig = plt.figure(figsize=(14.4, 15.4), facecolor="white")
    grid = fig.add_gridspec(
        2,
        2,
        left=0.055,
        right=0.955,
        top=0.885,
        bottom=0.125,
        wspace=0.16,
        hspace=0.20,
    )

    fig.suptitle(
        "Transit Access and Demographic Need in Hamilton County, Tennessee",
        x=0.055,
        y=0.970,
        ha="left",
        fontsize=20.5,
        fontweight="bold",
        color="#161616",
    )
    fig.text(
        0.055,
        0.932,
        "Existing bus service area overlaid on census block-group indicators"
        f"   •   {n_groups} block groups   •   {total_population:,} residents",
        ha="left",
        va="top",
        fontsize=10.5,
        color="#555555",
    )
    fig.add_artist(
        Line2D(
            [0.055, 0.955],
            [0.912, 0.912],
            transform=fig.transFigure,
            color="#d0d0d0",
            linewidth=0.8,
        )
    )

    # Shared geographic framing for all panels.
    xtick_lons = [-85.4, -85.2, -85.0]
    ytick_lats = [35.0, 35.2, 35.4]
    xticks = [(lon - LON0) * MI_PER_DEG_LON for lon in xtick_lons]
    yticks = [(lat - LAT0) * MI_PER_DEG_LAT for lat in ytick_lats]

    panels = [
        dict(
            column="poverty_per_1k",
            cmap_name="YlOrRd",
            norm=Normalize(vmin=0, vmax=250, clip=True),
            letter="A",
            title="Poverty Pressure",
            subtitle="Households below poverty per 1,000 residents",
            colorbar_label="Households below poverty\nper 1,000 residents",
            colorbar_ticks=[0, 50, 100, 150, 200, 250],
            colorbar_ticklabels=["0", "50", "100", "150", "200", "250+"],
            extend="max",
        ),
        dict(
            column="population_density",
            cmap_name="YlGnBu",
            norm=LogNorm(vmin=25, vmax=25000, clip=True),
            letter="B",
            title="Population Density",
            subtitle="Residents per square mile (log color scale)",
            colorbar_label="Residents per sq mi\n(log scale)",
            colorbar_ticks=[30, 100, 300, 1000, 3000, 10000],
            colorbar_ticklabels=["30", "100", "300", "1,000", "3,000", "10,000"],
            extend="neither",
        ),
        dict(
            column="zero_vehicle_per_1k",
            cmap_name="BuPu",
            norm=Normalize(vmin=0, vmax=40, clip=True),
            letter="C",
            title="Vehicle Access Gap",
            subtitle="Zero-vehicle households per 1,000 residents",
            colorbar_label="Zero-vehicle households\nper 1,000 residents",
            colorbar_ticks=[0, 10, 20, 30, 40],
            colorbar_ticklabels=["0", "10", "20", "30", "40+"],
            extend="max",
        ),
        dict(
            column="transit_need_index",
            cmap_name="magma_r",
            norm=Normalize(vmin=0, vmax=100, clip=True),
            letter="D",
            title="Composite Transit Need",
            subtitle="Mean percentile rank of the three indicators (0–100)",
            colorbar_label="Composite need percentile\n(0–100)",
            colorbar_ticks=[0, 20, 40, 60, 80, 100],
            colorbar_ticklabels=None,
            extend="neither",
        ),
    ]

    axes_list: list[plt.Axes] = []
    for index, panel in enumerate(panels):
        row, col = divmod(index, 2)
        ax = fig.add_subplot(grid[row, col])
        axes_list.append(ax)

        add_metric_panel(
            ax=ax,
            df=df,
            paths=paths,
            service_path=service_path,
            column=panel["column"],
            cmap_name=panel["cmap_name"],
            norm=panel["norm"],
            letter=panel["letter"],
            title=panel["title"],
            subtitle=panel["subtitle"],
            colorbar_label=panel["colorbar_label"],
            colorbar_ticks=panel["colorbar_ticks"],
            colorbar_ticklabels=panel["colorbar_ticklabels"],
            extend=panel["extend"],
        )

        ax.set_xlim(extent[0], extent[1])
        ax.set_ylim(extent[2], extent[3])
        ax.set_aspect("equal", adjustable="box")
        ax.set_facecolor("#f7f8fa")
        ax.grid(True, color="#d4d8dd", linewidth=0.45, linestyle=":", zorder=0)
        ax.set_axisbelow(True)

        ax.set_xticks(xticks)
        ax.set_yticks(yticks)
        ax.set_xticklabels(
            [f"{abs(lon):.1f}°W" for lon in xtick_lons],
            fontsize=6.6,
            color="#606060",
        )
        ax.set_yticklabels(
            [f"{lat:.1f}°N" for lat in ytick_lats],
            fontsize=6.6,
            color="#606060",
        )
        ax.tick_params(length=2.2, width=0.5, color="#9a9a9a", pad=1.5)
        if row == 0:
            ax.tick_params(labelbottom=False)
        if col == 1:
            ax.tick_params(labelleft=False)
        for spine in ax.spines.values():
            spine.set_color("#b9bdc2")
            spine.set_linewidth(0.6)

        add_north_arrow(ax)

    # Scale bar on the first panel (upper-left outside the county outline).
    add_scale_bar(axes_list[0], x_min + 1.25, y_max - 2.05, miles=5.0)

    # Coverage finding strip below the maps, avoiding occlusion of the data.
    coverage_text = (
        "Bus-service-area coverage (centroid basis): "
        f"{served_groups} of {n_groups} block groups  •  "
        f"{pop_share:.1f}% of residents  •  "
        f"{poverty_share:.1f}% of households below poverty  •  "
        f"{zero_veh_share:.1f}% of zero-vehicle households"
    )
    fig.text(
        0.505,
        0.046,
        coverage_text,
        ha="center",
        va="center",
        fontsize=8.5,
        color="#173b61",
        bbox=dict(
            boxstyle="round,pad=0.42",
            facecolor="#edf5fd",
            edgecolor="#b7d3ee",
            linewidth=0.7,
        ),
    )

    # Shared legend below the panels.
    legend_handles = [
        Patch(
            facecolor=to_rgba("#1E88E5", 0.18),
            edgecolor="#0B4F9C",
            linewidth=1.4,
            label="Existing bus service area (0–10 min)",
        ),
        Patch(
            facecolor="#d9d9d9",
            edgecolor="#bdbdbd",
            linewidth=0.5,
            label="No population / not mapped",
        ),
    ]
    fig.legend(
        handles=legend_handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.067),
        ncol=2,
        frameon=False,
        fontsize=8.7,
        handlelength=1.5,
        columnspacing=2.3,
    )

    fig.text(
        0.055,
        0.010,
        "Source: Hamilton County, TN census block groups (n=278) and existing bus service area (0–10 min). "
        "Poverty and zero-vehicle household counts are normalized per 1,000 residents because total household counts are not in the source table.\n"
        "Composite need = equal-weight mean of percentile ranks for the three indicators. Coverage summary uses block-group centroids. "
        "Local equirectangular projection; scale bar = 5 miles.",
        ha="left",
        va="bottom",
        fontsize=7.2,
        color="#666666",
        linespacing=1.42,
    )

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(
        OUTPUT_PATH,
        dpi=200,
        bbox_inches="tight",
        pad_inches=0.18,
        facecolor="white",
    )
    plt.close(fig)
    return OUTPUT_PATH


if __name__ == "__main__":
    output = make_figure()
    print(f"Saved map to {output}")
