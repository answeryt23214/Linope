#!/usr/bin/env python3
"""
Public Transit Access Analysis - Hamilton County, Tennessee
==========================================================

Standalone analysis + cartographic output that maps the existing bus-stop
service area (``BusServiceArea.geojson``) against census block-group
demographics (``HamiltonDemographics.geojson``) to answer:

    * Where does the current bus service area sit relative to the people
      who most need transit (dense, low-income, zero-vehicle households)?
    * How much of each need group lives inside vs. outside the service area?
    * Which block groups are "high need + unserved" coverage gaps?

Enriched layers (all per census block group):
    * population density            (persons per km2 of land)
    * poverty burden                (households below poverty per 1,000 residents)
    * vehicle accessibility         (zero-vehicle households per 1,000 residents)
    * service-area coverage         (share of the block group inside the bus
                                     service area, plus area-apportioned counts)
    * composite transit-need score  (rank-percentile weighted blend)

Outputs:
    pred_results/transit_access.png              - 5-panel figure + key findings
    pred_results/transit_access_blockgroups.csv   - enriched block-group table
    pred_results/transit_access_summary.json      - headline statistics

Run:  python pred_transit_access.py
Requires: geopandas, pandas, numpy, matplotlib
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless rendering

import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import geopandas as gpd

# --------------------------------------------------------------------------
# Paths / constants
# --------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "TransitAccessDemographic"
BUS_FILE = DATA_DIR / "BusServiceArea.geojson"
DEMO_FILE = DATA_DIR / "HamiltonDemographics.geojson"

OUT_DIR = BASE_DIR / "pred_results"
OUT_FIG = OUT_DIR / "transit_access.png"
OUT_CSV = OUT_DIR / "transit_access_blockgroups.csv"
OUT_JSON = OUT_DIR / "transit_access_summary.json"

ANALYSIS_CRS = "EPSG:32616"  # UTM zone 16N - metres, correct areas & lengths
M2_PER_KM2 = 1e-6            # guard against zero-area geometries
SERVED_MIN_FRAC = 0.05       # >=5% of block-group area inside service area

BUS_LINE = "#0b3d91"         # service-area outline colour
BUS_FILL = (0.043, 0.239, 0.569, 0.10)
GAP_RED = "#c1121f"
SERVED_ORANGE = "#f0a03c"
COUNTY_LINE = "#3f3f3f"

# Composite need index weights (population density / poverty / no vehicle)
NEED_WEIGHTS = {"pop_density": 0.40, "poverty_rate": 0.30, "novehicle_rate": 0.30}
HIGH_NEED_QUANTILE = 0.80  # top 20% of the composite need score


def union_of(gdf: gpd.GeoDataFrame):
    """Dissolved geometry of a layer (version-safe across GeoPandas releases)."""
    if hasattr(gdf.geometry, "union_all"):
        return gdf.geometry.union_all()
    return gdf.geometry.unary_union


# --------------------------------------------------------------------------
# Data preparation
# --------------------------------------------------------------------------
def load_layers() -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Read both GeoJSON layers and project them to a metric CRS."""
    if not BUS_FILE.exists() or not DEMO_FILE.exists():
        raise FileNotFoundError(f"Missing input data in {DATA_DIR}")

    bus = gpd.read_file(BUS_FILE)
    blocks = gpd.read_file(DEMO_FILE)

    if bus.crs is None:
        bus = bus.set_crs("EPSG:4326")
    if blocks.crs is None:
        blocks = blocks.set_crs("EPSG:4326")

    bus = bus.to_crs(ANALYSIS_CRS)
    blocks = blocks.to_crs(ANALYSIS_CRS)

    bus = bus[bus.geometry.notna() & ~bus.geometry.is_empty].copy()
    blocks = blocks[blocks.geometry.notna() & ~blocks.geometry.is_empty].copy()

    # repair any self-intersecting polygons so overlay operations behave
    bus["geometry"] = bus.geometry.make_valid()
    blocks["geometry"] = blocks.geometry.make_valid()
    bus = bus[bus.geom_type.isin(["Polygon", "MultiPolygon"])]
    bus = bus.dissolve()  # single service-area footprint
    return bus, blocks


def enrich_demographics(blocks: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Build the demographic indicators for every census block group."""
    gdf = blocks.reset_index(drop=True).copy()
    gdf["bg_id"] = np.arange(len(gdf))

    gdf["land_km2"] = gdf.geometry.area * M2_PER_KM2
    gdf["population"] = pd.to_numeric(
        gdf.get("populationtotals_TOTPOP_CY"), errors="coerce"
    ).fillna(0.0)
    gdf["poverty_hh"] = pd.to_numeric(
        gdf.get("households_ACSHHBPOV"), errors="coerce"
    ).fillna(0.0)
    gdf["novehicle_hh"] = pd.to_numeric(
        gdf.get("AtRisk_ACSOVEH0"), errors="coerce"
    ).fillna(0.0)

    safe_area = gdf["land_km2"].where(gdf["land_km2"] > 0)
    safe_pop = gdf["population"].where(gdf["population"] > 0)

    # Layer 1 - population density (persons per km2 of land)
    gdf["pop_density"] = (gdf["population"] / safe_area).fillna(0.0)

    # Layer 2 - poverty burden: households below poverty per 1,000 residents.
    # (total household counts are not published in this extract, so residents
    #  are used as the exposure denominator.)
    gdf["poverty_rate"] = (gdf["poverty_hh"] / safe_pop * 1000.0).fillna(0.0)

    # Layer 3 - vehicle accessibility: zero-vehicle households per 1,000 residents
    gdf["novehicle_rate"] = (gdf["novehicle_hh"] / safe_pop * 1000.0).fillna(0.0)

    # density versions of the two household indicators (households per km2)
    gdf["poverty_hh_density"] = (gdf["poverty_hh"] / safe_area).fillna(0.0)
    gdf["novehicle_hh_density"] = (gdf["novehicle_hh"] / safe_area).fillna(0.0)
    return gdf


def apportion_service_area(
    gdf: gpd.GeoDataFrame, bus: gpd.GeoDataFrame
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Intersect block groups with the bus service area and apportion counts."""
    pieces = gpd.overlay(
        gdf[["bg_id", "geometry"]],
        bus[["geometry"]],
        how="intersection",
        keep_geom_type=True,
    )
    pieces["overlap_km2"] = pieces.geometry.area * M2_PER_KM2

    covered = pieces.groupby("bg_id")["overlap_km2"].sum()
    gdf["served_km2"] = gdf["bg_id"].map(covered).fillna(0.0)
    frac = gdf["served_km2"] / gdf["land_km2"].where(gdf["land_km2"] > 0)
    gdf["coverage_frac"] = frac.fillna(0.0).clip(0.0, 1.0)
    gdf["is_served"] = gdf["coverage_frac"] >= SERVED_MIN_FRAC

    # area-apportioned counts inside the service area
    for col in ("population", "poverty_hh", "novehicle_hh"):
        gdf[f"served_{col}"] = gdf[col] * gdf["coverage_frac"]
    return gdf, pieces


def add_need_index(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Composite transit-need score built from within-county rank percentiles."""
    score = pd.Series(0.0, index=gdf.index)
    for col, weight in NEED_WEIGHTS.items():
        pct = gdf[col].rank(method="average", pct=True)
        gdf[f"{col}_pct"] = pct
        score += weight * pct
    gdf["need_score"] = (score / sum(NEED_WEIGHTS.values())).round(4)
    cutoff = gdf["need_score"].quantile(HIGH_NEED_QUANTILE)
    gdf["need_tier"] = np.where(gdf["need_score"] >= cutoff, "high", "lower")
    gdf["coverage_gap"] = (gdf["need_tier"] == "high") & (~gdf["is_served"])
    return gdf


def summarise(
    gdf: gpd.GeoDataFrame, bus: gpd.GeoDataFrame, pieces: gpd.GeoDataFrame
) -> dict:
    """County-wide totals vs. what the existing bus service area reaches."""
    county_area = union_of(gdf).area * M2_PER_KM2
    service_area = union_of(bus).area * M2_PER_KM2

    totals = {
        "population": float(gdf["population"].sum()),
        "poverty_hh": float(gdf["poverty_hh"].sum()),
        "novehicle_hh": float(gdf["novehicle_hh"].sum()),
    }
    served = {
        "population": float(gdf["served_population"].sum()),
        "poverty_hh": float(gdf["served_poverty_hh"].sum()),
        "novehicle_hh": float(gdf["served_novehicle_hh"].sum()),
    }
    shares = {
        k: (served[k] / totals[k] * 100.0) if totals[k] > 0 else 0.0 for k in totals
    }

    high = gdf[gdf["need_tier"] == "high"]
    gap = gdf[gdf["coverage_gap"]]
    touched = int(pieces["bg_id"].nunique())
    fully = int((gdf["coverage_frac"] > 0.999).sum())
    partial = int(((gdf["coverage_frac"] >= SERVED_MIN_FRAC) & (gdf["coverage_frac"] <= 0.999)).sum())

    summary = {
        "county": "Hamilton County, Tennessee (FIPS 47065)",
        "block_groups": int(len(gdf)),
        "bus_service_area_name": " / ".join(
            sorted(set(bus.get("Name", pd.Series(dtype=str)).astype(str)))
        ) or "n/a",
        "county_land_area_km2": round(county_area, 2),
        "service_area_km2": round(service_area, 2),
        "service_area_share_of_county_pct": round(service_area / county_area * 100.0, 2),
        "people_per_km2_in_service_area": round(
            served["population"] / service_area if service_area else 0.0, 1
        ),
        "county_people_per_km2": round(totals["population"] / county_area, 1),
        "totals": {k: round(v, 1) for k, v in totals.items()},
        "inside_service_area": {k: round(v, 1) for k, v in served.items()},
        "pct_inside_service_area": {k: round(v, 1) for k, v in shares.items()},
        "block_groups_touched_by_service_area": touched,
        "block_groups_fully_inside_service_area": fully,
        "block_groups_partially_inside_service_area": partial,
        "block_groups_minor_overlap_only": touched - fully - partial,
        "block_groups_fully_outside_service_area": int(len(gdf)) - touched,
        "high_need_block_groups": int(len(high)),
        "high_need_block_groups_unserved": int(len(gap)),
        "high_need_unserved_population": round(float(gap["population"].sum()), 1),
        "high_need_unserved_poverty_hh": round(float(gap["poverty_hh"].sum()), 1),
        "high_need_unserved_novehicle_hh": round(float(gap["novehicle_hh"].sum()), 1),
        "median_pop_density": round(float(gdf["pop_density"].median()), 1),
        "median_poverty_rate_per_1000": round(float(gdf["poverty_rate"].median()), 1),
        "median_novehicle_rate_per_1000": round(float(gdf["novehicle_rate"].median()), 1),
    }
    return summary


# --------------------------------------------------------------------------
# Cartography helpers
# --------------------------------------------------------------------------
def service_area_layer(ax: plt.Axes, bus: gpd.GeoDataFrame) -> None:
    """Draw the bus service area with a light halo so it reads on any basemap."""
    bus.plot(
        ax=ax, facecolor=BUS_FILL, edgecolor=BUS_LINE, linewidth=2.0, zorder=7,
        path_effects=[pe.Stroke(linewidth=4.0, foreground="white", alpha=0.75), pe.Normal()],
    )


def style_map(ax: plt.Axes, county_outline: gpd.GeoSeries, title: str, subtitle: str) -> None:
    """Common frame styling for the thematic panels."""
    county_outline.boundary.plot(ax=ax, color=COUNTY_LINE, linewidth=1.0, zorder=6)
    ax.set_title(title, fontsize=13, fontweight="bold", loc="left", pad=20)
    ax.text(
        0.0, 1.008, subtitle, transform=ax.transAxes, fontsize=8.8, color="#444444",
        va="bottom", ha="left",
    )
    ax.set_axis_off()
    ax.set_aspect("equal")


def choropleth(
    ax: plt.Axes,
    gdf: gpd.GeoDataFrame,
    bus: gpd.GeoDataFrame,
    county_outline: gpd.GeoSeries,
    column: str,
    cmap: str,
    vmax: float,
    cbar_label: str,
    title: str,
    subtitle: str,
) -> None:
    """Continuous choropleth of one enriched block-group layer + service area."""
    norm = Normalize(vmin=0.0, vmax=vmax)
    gdf.plot(
        column=column, cmap=cmap, norm=norm, ax=ax, linewidth=0.25,
        edgecolor="#a9a9a9", zorder=1,
    )
    service_area_layer(ax, bus)
    style_map(ax, county_outline, title, subtitle)

    sm = ScalarMappable(norm=norm, cmap=cmap)
    sm.set_array([])
    cb = plt.colorbar(sm, ax=ax, fraction=0.034, pad=0.015, extend="max", shrink=0.80)
    cb.set_label(cbar_label, fontsize=8.5)
    cb.ax.tick_params(labelsize=7.5)
    cb.outline.set_linewidth(0.6)

    ax.legend(
        handles=[Patch(facecolor=(0.043, 0.239, 0.569, 0.35), edgecolor=BUS_LINE,
                       label="Existing bus service area")],
        loc="upper left", bbox_to_anchor=(0.0, 1.0), fontsize=8.4, frameon=True,
        framealpha=0.95, borderpad=0.5,
    )


def gap_panel(
    ax: plt.Axes,
    gdf: gpd.GeoDataFrame,
    bus: gpd.GeoDataFrame,
    county_outline: gpd.GeoSeries,
) -> None:
    """Priority panel: high-need block groups split by service coverage."""
    lower = gdf[gdf["need_tier"] != "high"]
    high_served = gdf[(gdf["need_tier"] == "high") & gdf["is_served"]]
    high_gap = gdf[(gdf["need_tier"] == "high") & (~gdf["is_served"])]

    lower.plot(ax=ax, color="#e9e9e9", edgecolor="#cfcfcf", linewidth=0.25, zorder=1)
    if len(high_served):
        high_served.plot(ax=ax, color=SERVED_ORANGE, edgecolor="#a86a20",
                         linewidth=0.4, zorder=2)
    if len(high_gap):
        high_gap.plot(ax=ax, color=GAP_RED, edgecolor="#4d060c", linewidth=0.6,
                      hatch="////", alpha=0.95, zorder=3)

    service_area_layer(ax, bus)
    style_map(
        ax, county_outline,
        "4. Transit need vs. service coverage",
        "High need = top 20% of a rank-percentile blend of the three layers",
    )

    handles = [
        Patch(facecolor=GAP_RED, hatch="////", edgecolor="#4d060c",
              label=f"High need, OUTSIDE service area ({len(high_gap)})"),
        Patch(facecolor=SERVED_ORANGE, edgecolor="#a86a20",
              label=f"High need, inside service area ({len(high_served)})"),
        Patch(facecolor="#e9e9e9", edgecolor="#cfcfcf",
              label=f"Lower-need block groups ({len(lower)})"),
        Patch(facecolor=(0.043, 0.239, 0.569, 0.35), edgecolor=BUS_LINE,
              label="Existing bus service area"),
    ]
    ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.0, 1.0),
              fontsize=8.4, frameon=True, framealpha=0.95)


def summary_panel(ax: plt.Axes, summary: dict) -> None:
    """Stacked-share bars: how much of each need group is inside the service area."""
    labels = ["Population", "Households\nbelow poverty", "Zero-vehicle\nhouseholds"]
    keys = ["population", "poverty_hh", "novehicle_hh"]
    inside = [summary["pct_inside_service_area"][k] for k in keys]
    outside = [100.0 - v for v in inside]
    counts_in = [summary["inside_service_area"][k] for k in keys]
    counts_all = [summary["totals"][k] for k in keys]

    y = np.arange(len(keys))[::-1]
    ax.barh(y, inside, color=BUS_LINE, height=0.56, label="Inside service area")
    ax.barh(y, outside, left=inside, color="#dcdcdc", height=0.56,
            edgecolor="#b0b0b0", label="Outside service area")

    for i, yy in enumerate(y):
        ax.text(inside[i] / 2, yy, f"{inside[i]:.1f}%", va="center", ha="center",
                color="white", fontsize=11, fontweight="bold")
        ax.text(98.5, yy, f"{counts_in[i]:,.0f} of {counts_all[i]:,.0f} inside",
                va="center", ha="right", fontsize=8.8, color="#555555")

    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=10)
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of the Hamilton County total (%) - area-apportioned to the "
                  "service-area footprint", fontsize=9.5)
    ax.set_title("5. Who the existing transit service area reaches", fontsize=13,
                 fontweight="bold", loc="left", pad=20)
    ax.text(0.0, 1.008,
            "Percent of each county-wide need group inside the bus service area",
            transform=ax.transAxes, fontsize=8.8, color="#444444", va="bottom")
    ax.legend(loc="lower right", bbox_to_anchor=(1.0, -0.02), fontsize=8.6,
              frameon=True, framealpha=0.95)
    ax.grid(axis="x", linestyle=":", linewidth=0.6, color="#bbbbbb", alpha=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)


def findings_panel(ax: plt.Axes, summary: dict) -> None:
    """Full-width key-findings text block, split into two readable columns."""
    s = summary
    ratio = s["people_per_km2_in_service_area"] / max(s["county_people_per_km2"], 1e-9)
    items = [
        ("1. Footprint vs. reach",
         f"the bus service area covers {s['service_area_km2']:,.0f} km2, "
         f"{s['service_area_share_of_county_pct']:.1f}% of the county's {s['county_land_area_km2']:,.0f} km2 of land, "
         f"yet holds {s['pct_inside_service_area']['population']:.1f}% of residents "
         f"({s['people_per_km2_in_service_area']:,.0f} vs. {s['county_people_per_km2']:,.0f} residents/km2 "
         f"county-wide, i.e. {ratio:.1f}x denser than the county average)."),
        ("2. Targeting need",
         f"the service area reaches {s['pct_inside_service_area']['poverty_hh']:.1f}% of households below poverty and "
         f"{s['pct_inside_service_area']['novehicle_hh']:.1f}% of zero-vehicle households, both above its "
         f"{s['pct_inside_service_area']['population']:.1f}% share of residents - existing supply is already "
         f"tilted toward high-need households."),
        ("3. Block-group coverage",
         f"{s['block_groups_fully_inside_service_area']} block groups lie fully inside the service area, "
         f"{s['block_groups_partially_inside_service_area']} partially (>=5% of their area) and "
         f"{s['block_groups_minor_overlap_only']} only touch its edge; "
         f"{s['block_groups_fully_outside_service_area']} of {s['block_groups']} have no coverage at all."),
        ("4. Coverage gaps",
         f"{s['high_need_block_groups_unserved']} of the {s['high_need_block_groups']} high-need block groups "
         f"(top 20% composite need score) fall outside the service area, holding "
         f"{s['high_need_unserved_population']:,.0f} residents, {s['high_need_unserved_poverty_hh']:,.0f} poverty households "
         f"and {s['high_need_unserved_novehicle_hh']:,.0f} zero-vehicle households - the priority candidates for "
         f"service extension."),
        ("5. County medians per block group",
         f"{s['median_pop_density']:,.0f} residents/km2, {s['median_poverty_rate_per_1000']:.0f} households below poverty "
         f"per 1,000 residents and {s['median_novehicle_rate_per_1000']:.0f} zero-vehicle households per 1,000 residents; "
         f"zero-vehicle households cluster in a minority of block groups rather than being spread evenly."),
        ("6. Method",
         "block groups were clipped against the service-area polygon (UTM 16N) and counts apportioned by intersected "
         "area; the composite need score blends the rank percentiles of the population-density, poverty and "
         "zero-vehicle layers (weights 0.40 / 0.30 / 0.30)."),
    ]

    ax.set_axis_off()
    ax.add_patch(
        plt.Rectangle((0.0, -0.02), 1.0, 1.14, transform=ax.transAxes, facecolor="#f7f7f2",
                      edgecolor="#c7c7c7", linewidth=0.9, zorder=-2, clip_on=False)
    )
    ax.text(0.008, 1.10, "KEY FINDINGS", transform=ax.transAxes, fontsize=9.6,
            va="top", ha="left", color=BUS_LINE, fontweight="bold", zorder=3)

    columns = [items[:3], items[3:]]
    xs = (0.008, 0.508)
    for x, col in zip(xs, columns):
        lines: list[str] = []
        for head, body in col:
            wrapped = textwrap.wrap(f"{head} - {body}", width=120)
            lines.extend([wrapped[0]] + ["   " + ln for ln in wrapped[1:]])
            lines.append("")
        while lines and lines[-1] == "":
            lines.pop()
        ax.text(x, 0.95, "\n".join(lines), transform=ax.transAxes, fontsize=9.1,
                va="top", ha="left", color="#1a1a1a", linespacing=1.55, zorder=3)

    ax.plot([0.5, 0.5], [0.06, 1.0], transform=ax.transAxes, color="#d5d5d5",
            linewidth=0.9, zorder=2)


# --------------------------------------------------------------------------
# Figure assembly
# --------------------------------------------------------------------------
def make_figure(gdf: gpd.GeoDataFrame, bus: gpd.GeoDataFrame, summary: dict) -> plt.Figure:
    county_outline = gpd.GeoSeries([union_of(gdf)], crs=gdf.crs)

    fig = plt.figure(figsize=(20.0, 15.9), dpi=140)
    fig.patch.set_facecolor("white")
    grid = fig.add_gridspec(
        3, 6, height_ratios=[1.15, 1.15, 0.80], hspace=0.30, wspace=0.16,
        left=0.028, right=0.978, top=0.898, bottom=0.055,
    )

    ax_dens = fig.add_subplot(grid[0, 0:2])
    ax_pov = fig.add_subplot(grid[0, 2:4])
    ax_veh = fig.add_subplot(grid[0, 4:6])
    ax_gap = fig.add_subplot(grid[1, 0:3])
    ax_sum = fig.add_subplot(grid[1, 3:6])
    ax_txt = fig.add_subplot(grid[2, 0:6])

    choropleth(
        ax_dens, gdf, bus, county_outline, column="pop_density", cmap="YlOrRd",
        vmax=float(gdf["pop_density"].quantile(0.97)),
        cbar_label="Residents per km2 of land",
        title="1. Population density",
        subtitle="Census block groups, Hamilton County TN - bus service area overlaid",
    )
    choropleth(
        ax_pov, gdf, bus, county_outline, column="poverty_rate", cmap="RdPu",
        vmax=float(gdf["poverty_rate"].quantile(0.97)),
        cbar_label="Households below poverty per 1,000 residents",
        title="2. Poverty burden",
        subtitle="Households below poverty (ACS) normalised by residents",
    )
    choropleth(
        ax_veh, gdf, bus, county_outline, column="novehicle_rate", cmap="YlGnBu",
        vmax=float(gdf["novehicle_rate"].quantile(0.97)),
        cbar_label="Zero-vehicle households per 1,000 residents",
        title="3. Accessibility to a vehicle",
        subtitle="Households with no vehicle available (ACS) normalised by residents",
    )

    gap_panel(ax_gap, gdf, bus, county_outline)
    summary_panel(ax_sum, summary)
    findings_panel(ax_txt, summary)

    fig.suptitle(
        "Public Transit Access in Hamilton County, Tennessee",
        fontsize=23, fontweight="bold", x=0.028, ha="left", y=0.977,
    )
    fig.text(
        0.028, 0.936,
        "Existing bus-stop service area (BusServiceArea) overlaid on enriched census "
        "block-group layers: population density, poverty and vehicle accessibility",
        fontsize=12.5, color="#3a3a3a", ha="left",
    )

    fig.legend(
        handles=[
            Line2D([], [], color=BUS_LINE, linewidth=2.0,
                   label="Existing bus service area boundary"),
            Patch(facecolor=(0.043, 0.239, 0.569, 0.28), edgecolor=BUS_LINE,
                  label="Bus service area footprint"),
            Line2D([], [], color=COUNTY_LINE, linewidth=1.0,
                   label="Hamilton County boundary"),
        ],
        loc="upper right", bbox_to_anchor=(0.978, 0.985), ncol=3, fontsize=9.8,
        frameon=True, framealpha=0.95, edgecolor="#c7c7c7",
    )

    fig.text(
        0.028, 0.030,
        "Source: benchmark/datasets/TransitAccessDemographic/ (BusServiceArea.geojson; "
        "HamiltonDemographics.geojson - US Census block groups, FIPS 47065). "
        "Analysis CRS: UTM 16N (EPSG:32616).",
        fontsize=8.5, color="#5a5a5a", ha="left",
    )
    fig.text(
        0.028, 0.011,
        "Counts inside the service area are area-apportioned by block-group intersection; household indicators use "
        "residents as the exposure denominator because total household counts are not present in this extract.",
        fontsize=8.5, color="#5a5a5a", ha="left",
    )
    return fig


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    bus, blocks = load_layers()
    gdf = enrich_demographics(blocks)
    gdf, pieces = apportion_service_area(gdf, bus)
    gdf = add_need_index(gdf)
    summary = summarise(gdf, bus, pieces)

    # enriched table (one row per census block group, no geometry column)
    table = gdf.drop(columns="geometry").copy()
    keep = [
        "bg_id", "GEOID", "NAME", "TRACT", "BLKGRP", "land_km2",
        "population", "poverty_hh", "novehicle_hh",
        "pop_density", "poverty_rate", "novehicle_rate",
        "poverty_hh_density", "novehicle_hh_density",
        "served_km2", "coverage_frac", "is_served",
        "served_population", "served_poverty_hh", "served_novehicle_hh",
        "need_score", "need_tier", "coverage_gap",
    ]
    table = table[[c for c in keep if c in table.columns]]
    table.round(4).to_csv(OUT_CSV, index=False)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)

    fig = make_figure(gdf, bus, summary)
    fig.savefig(OUT_FIG, dpi=140, facecolor="white")
    plt.close(fig)

    print("=== Hamilton County, TN - public transit access analysis ===")
    for k, v in summary.items():
        print(f"{k:>46}: {v}")
    print(f"\nFigure written : {OUT_FIG}")
    print(f"Table written  : {OUT_CSV}")
    print(f"Summary written: {OUT_JSON}")


if __name__ == "__main__":
    main()
