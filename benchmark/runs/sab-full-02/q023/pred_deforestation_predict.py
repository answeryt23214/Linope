"""
Predict the deforestation impact of a proposed road in Rondonia, Brazil.

Method
------
The proposed road (BR-421, status "Proposed") is buffered by 5.5 km - the
distance inside which road-driven deforestation is observed in the Brazilian
Amazon.  The resulting corridor is clipped to the state of Rondonia and the
parts that are already deforested or legally protected (protected forest) are
removed, which leaves the area of intact forest that becomes newly exposed to
deforestation pressure: the predicted risky area.

Outputs
-------
pred_results/predictedRiskyArea.png        final map visualisation
pred_results/predicted_risky_area.geojson  geometry of the predicted risky area
pred_results/rondonia_boundary.geojson     cached state boundary (CRS ESRI:102033)
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
import warnings

import geopandas as gpd
import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from pyproj import CRS  # noqa: E402
import shapely  # noqa: E402
from shapely.geometry import Polygon  # noqa: E402

warnings.filterwarnings("ignore")
try:  # keep non-ASCII log messages safe on Windows consoles
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DATA_DIR = os.path.join("benchmark", "datasets", "PredictDeforestation")
OUT_DIR = "pred_results"
OUT_PNG = os.path.join(OUT_DIR, "predictedRiskyArea.png")
OUT_GEOJSON = os.path.join(OUT_DIR, "predicted_risky_area.geojson")
BOUNDARY_CACHE = os.path.join(OUT_DIR, "rondonia_boundary.geojson")

BUFFER_M = 5500.0  # 5.5 km deforestation-risk buffer around the new road

# Public boundary sources for the state of Rondonia.
#  * geodata-br: municipality mesh of IBGE state code 11 (Rondonia) -> dissolve
#  * click_that_hood: Brazilian states -> keep sigla RO / codigo_ibg 11
BOUNDARY_SOURCES = [
    ("mun", "https://raw.githubusercontent.com/tbrugz/geodata-br/master/geojson/"
            "geojs-11-mun.json"),
    ("states", "https://raw.githubusercontent.com/codeforamerica/click_that_hood/"
               "master/public/data/brazil-states.geojson"),
]

# South America Albers Equal Area Conic (metres) - the projection already used
# by the planned-road layer; equal area, so buffered/measured areas are exact.
ANALYSIS_CRS = CRS.from_user_input("ESRI:102033")

t0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - t0:6.1f}s] {msg}", flush=True)


def clean(geoms):
    """Drop empty geometries and repair invalid ones (self-intersections)."""
    geoms = np.asarray(geoms, dtype=object)
    geoms = geoms[~shapely.is_empty(geoms) & ~shapely.is_missing(geoms)]
    if not shapely.is_valid(geoms).all():
        geoms = shapely.make_valid(geoms)
    return geoms


# --------------------------------------------------------------------------- #
# 1. Load the datasets
# --------------------------------------------------------------------------- #
os.makedirs(OUT_DIR, exist_ok=True)
log("Reading datasets ...")

roads = gpd.read_file(os.path.join(DATA_DIR, "roads.geojson"))
deforested = gpd.read_file(os.path.join(DATA_DIR, "deforestedArea.geojson"))
protected = gpd.read_file(os.path.join(DATA_DIR, "protectedForest.geojson"))
planned = gpd.read_file(os.path.join(DATA_DIR, "planned_road.geojson"))

for name, gdf in (
    ("roads", roads),
    ("deforestedArea", deforested),
    ("protectedForest", protected),
    ("planned_road", planned),
):
    log(f"  {name:<16} {len(gdf):>6} features | crs={gdf.crs.name if gdf.crs else None}")

# --------------------------------------------------------------------------- #
# 2. Common equal-area CRS in metres
# --------------------------------------------------------------------------- #
roads = roads.to_crs(ANALYSIS_CRS)
deforested = deforested.to_crs(ANALYSIS_CRS)
protected = protected.to_crs(ANALYSIS_CRS)
planned = planned.to_crs(ANALYSIS_CRS)


# --------------------------------------------------------------------------- #
# 3. Boundary of the state of Rondonia  (cache -> download -> data fallback)
# --------------------------------------------------------------------------- #
def load_state_boundary() -> gpd.GeoDataFrame:
    if os.path.exists(BOUNDARY_CACHE):
        try:
            gdf = gpd.read_file(BOUNDARY_CACHE)
            if len(gdf) and gdf.total_bounds[2] - gdf.total_bounds[0] < 1.5e6:
                log(f"State boundary loaded from cache: {BOUNDARY_CACHE}")
                return gdf.to_crs(ANALYSIS_CRS)
            log("  cached boundary looks wrong, re-downloading")
        except Exception as exc:  # pragma: no cover
            log(f"  cache unreadable ({exc}); re-downloading")

    for kind, url in BOUNDARY_SOURCES:
        try:
            log(f"  downloading state boundary ({kind}): {url}")
            with urllib.request.urlopen(url, timeout=45) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            feats = payload.get("features", [])
            if kind == "mun":  # municipality mesh of Rondonia -> dissolve
                keep = feats
            else:  # keep the Rondonia feature only
                keep = [
                    f for f in feats
                    if str(f.get("properties", {}).get("sigla", "")).upper() == "RO"
                    or str(f.get("properties", {}).get("codigo_ibg", "")).strip() == "11"
                ]
            if not keep:
                log("  no matching features in source")
                continue
            gdf = gpd.GeoDataFrame.from_features(keep, crs="EPSG:4326")
            geom = shapely.union_all(clean(gdf.geometry.values))
            out = gpd.GeoDataFrame(
                {"Name": ["Rondonia"]}, geometry=[geom], crs="EPSG:4326"
            ).to_crs(ANALYSIS_CRS)
            out.to_file(BOUNDARY_CACHE, driver="GeoJSON")
            log(f"  state boundary ready ({len(keep)} source features)")
            return out
        except Exception as exc:
            log(f"  source failed: {type(exc).__name__}: {exc}")

    # last resort: convex hull of every mapped layer
    log("  falling back to data-derived boundary (convex hull of all layers)")
    hull = shapely.convex_hull(
        shapely.union_all(
            np.concatenate(
                [
                    clean(roads.geometry.values),
                    clean(deforested.geometry.values),
                    clean(protected.geometry.values),
                    clean(planned.geometry.values),
                ]
            )
        )
    )
    return gpd.GeoDataFrame({"Name": ["Rondonia"]}, geometry=[hull], crs=ANALYSIS_CRS)


boundary = load_state_boundary()
boundary_geom = shapely.union_all(clean(boundary.geometry.values))
log(f"State boundary bounds (m): {np.round(boundary_geom.bounds, 0)}")
log(f"State area: {boundary_geom.area / 1e6:,.0f} km2")

# --------------------------------------------------------------------------- #
# 4. Already-deforested and protected forest (unioned, clipped to the state)
# --------------------------------------------------------------------------- #
log("Unioning deforested / protected layers ...")
defor_geom = shapely.union_all(clean(deforested.geometry.values))
prot_geom = shapely.union_all(clean(protected.geometry.values))

defor_in_state = defor_geom.intersection(boundary_geom)
prot_in_state = prot_geom.intersection(boundary_geom)
log(f"Deforested area inside the state : {defor_in_state.area / 1e6:,.0f} km2")
log(f"Protected forest inside the state : {prot_in_state.area / 1e6:,.0f} km2")

# --------------------------------------------------------------------------- #
# 5. 5.5 km road buffer  ->  predicted risky area
# --------------------------------------------------------------------------- #
log(f"Buffering the proposed road by {BUFFER_M / 1000:.1f} km ...")
planned_geom = shapely.union_all(clean(planned.geometry.values))
road_buffer = planned_geom.buffer(BUFFER_M, quad_segs=16)

buffer_state = road_buffer.intersection(boundary_geom)      # corridor in Rondonia
already_lost = shapely.union_all([defor_in_state, prot_in_state])
risky_geom = buffer_state.difference(already_lost)          # newly at risk
if risky_geom.is_empty:
    risky_geom = Polygon()
if not risky_geom.is_valid:
    risky_geom = risky_geom.buffer(0)

# ---- statistics ----------------------------------------------------------- #
planned_len_km = planned_geom.length / 1000.0
buffer_km2 = buffer_state.area / 1e6
risky_km2 = risky_geom.area / 1e6
defor_in_buffer = buffer_state.intersection(defor_in_state).area / 1e6
prot_in_buffer = buffer_state.intersection(prot_in_state).area / 1e6
intact_in_buffer = buffer_km2 - defor_in_buffer          # forest still standing

# comparison: how much of the corridor is already served by the existing network
existing_buffer = None
already_served_km2 = new_frontier_km2 = float("nan")
try:
    log("Buffering the existing road network (comparison) ...")
    existing_buffer = shapely.union_all(
        shapely.make_valid(
            shapely.buffer(clean(roads.geometry.values), BUFFER_M, quad_segs=4)
        )
    ).intersection(boundary_geom)
    already_served_km2 = buffer_state.intersection(existing_buffer).area / 1e6
    new_frontier_km2 = risky_geom.difference(existing_buffer).area / 1e6
except Exception as exc:  # pragma: no cover
    log(f"  existing-road buffer skipped: {exc}")
    existing_buffer = None

log("")
log("=" * 74)
log("PREDICTION SUMMARY - Rondonia, Brazil")
log("=" * 74)
log(f"Proposed road             : {planned['Name'].iloc[0]} "
    f"({planned['Status'].iloc[0]}), length {planned_len_km:,.0f} km")
log(f"Risk buffer around road   : {BUFFER_M / 1000:.1f} km "
    f"({2 * BUFFER_M / 1000:.1f} km wide corridor)")
log(f"Corridor inside Rondonia  : {buffer_km2:,.0f} km2")
log(f"  - already deforested    : {defor_in_buffer:,.0f} km2 "
    f"({100 * defor_in_buffer / buffer_km2:,.1f} %)")
log(f"  - protected forest      : {prot_in_buffer:,.0f} km2 "
    f"({100 * prot_in_buffer / buffer_km2:,.1f} %)")
log(f"  - still standing forest  : {intact_in_buffer:,.0f} km2 "
    f"({100 * intact_in_buffer / buffer_km2:,.1f} %)")
log(f"PREDICTED RISKY AREA      : {risky_km2:,.0f} km2 "
    f"({100 * risky_km2 / buffer_km2:,.1f} % of the corridor)")
if existing_buffer is not None:
    log(f"  - already within 5.5 km of an existing road : {already_served_km2:,.0f} km2")
    log(f"  - genuinely NEW deforestation frontier      : {new_frontier_km2:,.0f} km2")
log(f"Equivalently, the new road could endanger up to "
    f"{risky_km2 / buffer_km2 * 100:,.0f} % of the corridor's intact forest,")
log(f"i.e. about {risky_km2:,.0f} km2 - roughly "
    f"{risky_km2 / 237_576 * 100:,.1f} % of the whole state of Rondonia.")
log("=" * 74)

# persist the predicted risky area
if not risky_geom.is_empty:
    gpd.GeoDataFrame(
        {
            "road": [str(planned["Name"].iloc[0])],
            "status": [str(planned["Status"].iloc[0])],
            "buffer_km": [BUFFER_M / 1000.0],
            "area_km2": [round(risky_km2, 2)],
        },
        geometry=[risky_geom],
        crs=ANALYSIS_CRS,
    ).to_crs("EPSG:4326").to_file(OUT_GEOJSON, driver="GeoJSON")
    log(f"Risky-area geometry written to {OUT_GEOJSON}")

# --------------------------------------------------------------------------- #
# 6. Visualisation
# --------------------------------------------------------------------------- #
log("Plotting ...")

C_BOUNDARY = "#111111"
C_ROADS = "#4d4d4d"
C_DEFOR = "#f4a259"      # deforested area   (orange)
C_DEFOR_E = "#c9791f"
C_PROT = "#2e8b57"       # protected forest  (green)
C_PROT_E = "#1d5c39"
C_PLANNED = "#1f4ed8"    # proposed road     (blue)
C_BUFFER = "#ffe066"     # 5.5 km buffer     (yellow)
C_BUFFER_E = "#a97d00"
C_RISKY = "#d81b1b"      # predicted risky area (red)
C_RISKY_E = "#7f0d0d"

gdf_boundary = gpd.GeoSeries([boundary_geom], crs=ANALYSIS_CRS)
gdf_defor = gpd.GeoSeries([defor_in_state], crs=ANALYSIS_CRS)
gdf_prot = gpd.GeoSeries([prot_in_state], crs=ANALYSIS_CRS)
gdf_buffer = gpd.GeoSeries([road_buffer], crs=ANALYSIS_CRS)
gdf_risky = gpd.GeoSeries([risky_geom], crs=ANALYSIS_CRS)


def draw_layers(target):
    """Draw all thematic layers (bottom -> top) on the given axes."""
    target.set_xlabel("")
    target.set_ylabel("")
    gdf_boundary.plot(ax=target, facecolor="#fcfbf6", edgecolor="none", zorder=0)
    gdf_defor.plot(ax=target, facecolor=C_DEFOR, edgecolor=C_DEFOR_E,
                   linewidth=0.2, zorder=2)
    gdf_prot.plot(ax=target, facecolor=C_PROT, edgecolor=C_PROT_E,
                  linewidth=0.3, alpha=0.9, zorder=3)
    roads.plot(ax=target, color=C_ROADS, linewidth=0.35, alpha=0.75, zorder=4)
    gdf_buffer.plot(ax=target, facecolor=C_BUFFER, edgecolor=C_BUFFER_E,
                    linewidth=0.7, linestyle=(0, (4, 2)), alpha=0.6, zorder=5)
    if not risky_geom.is_empty:
        gdf_risky.plot(ax=target, facecolor=C_RISKY, edgecolor=C_RISKY_E,
                       linewidth=0.25, zorder=6)
    planned.plot(ax=target, color=C_PLANNED, linewidth=2.2, zorder=7)
    gdf_boundary.boundary.plot(ax=target, color=C_BOUNDARY, linewidth=1.6, zorder=8)
    target.set_xlabel("")
    target.set_ylabel("")


fig = plt.figure(figsize=(15.0, 11.5), dpi=150)
ax = fig.add_axes([0.04, 0.14, 0.66, 0.76])
draw_layers(ax)

minx, miny, maxx, maxy = boundary_geom.bounds
pad_x, pad_y = (maxx - minx) * 0.03, (maxy - miny) * 0.03
ax.set_xlim(minx - pad_x, maxx + pad_x)
ax.set_ylim(miny - pad_y, maxy + pad_y)
ax.set_aspect("equal")
ax.set_xticks([])
ax.set_yticks([])
for spine in ax.spines.values():
    spine.set_edgecolor("#999999")
    spine.set_linewidth(0.8)

ax.set_title(
    "Predicted deforestation risk of the proposed road BR-421 - Rondonia, Brazil",
    fontsize=17.5, fontweight="bold", pad=44,
)
ax.text(0.5, 1.014,
        f"5.5 km buffer around the planned road  |  predicted risky area = "
        f"{risky_km2:,.0f} km$^2$ of unprotected forest",
        transform=ax.transAxes, ha="center", va="bottom",
        fontsize=12, color="#333333")

# north arrow
ax.annotate("", xy=(0.965, 0.965), xytext=(0.965, 0.895), xycoords="axes fraction",
            arrowprops=dict(facecolor="black", width=4, headwidth=13))
ax.text(0.965, 0.972, "N", transform=ax.transAxes, ha="center", va="bottom",
        fontsize=12.5, fontweight="bold")

# scale bar (100 km)
scale_km = 100_000.0
x0 = minx - pad_x + (maxx - minx) * 0.045
y0 = miny - pad_y + (maxy - miny) * 0.05
ax.plot([x0, x0 + scale_km], [y0, y0], color="black", linewidth=5,
        solid_capstyle="butt", zorder=10)
ax.plot([x0 + scale_km / 2, x0 + scale_km], [y0, y0], color="white", linewidth=1.8,
        solid_capstyle="butt", zorder=11)
ax.plot([x0, x0 + 120], [y0, y0], color="black", linewidth=2, zorder=10)
ax.text(x0 + scale_km / 2, y0 + (maxy - miny) * 0.012, "100 km",
        ha="center", va="bottom", fontsize=9.5, zorder=12)

# ---- zoom inset on the road corridor -------------------------------------- #
b = planned_geom.bounds
inset_pad = 40_000.0
iax = fig.add_axes([0.045, 0.19, 0.245, 0.28])
draw_layers(iax)
iax.set_xlim(b[0] - inset_pad, b[2] + inset_pad)
iax.set_ylim(b[1] - inset_pad, b[3] + inset_pad)
iax.set_aspect("equal")
iax.set_xticks([])
iax.set_yticks([])
for spine in iax.spines.values():
    spine.set_edgecolor("#333333")
    spine.set_linewidth(1.2)
iax.set_title("Zoom: 5.5 km corridor around the planned road", fontsize=10.5, pad=5,
              bbox=dict(facecolor="white", edgecolor="none", alpha=0.9, pad=2.5))

# show on the overview map where the zoom window sits
from matplotlib.patches import Rectangle  # noqa: E402
ax.add_patch(Rectangle((b[0] - inset_pad, b[1] - inset_pad),
                       2 * inset_pad + (b[2] - b[0]), 2 * inset_pad + (b[3] - b[1]),
                       fill=False, edgecolor="#222222", linewidth=1.3,
                       linestyle=(0, (5, 3)), zorder=9))

# ---- legend --------------------------------------------------------------- #
handles = [
    Patch(facecolor="#fcfbf6", edgecolor="#cccccc",
          label="Remaining forest (not deforested, not protected)"),
    Line2D([], [], color=C_BOUNDARY, linewidth=2.2, label="Boundary of Rondonia"),
    Line2D([], [], color=C_ROADS, linewidth=1.3, label="Existing roads"),
    Patch(facecolor=C_DEFOR, edgecolor=C_DEFOR_E, label="Deforested area"),
    Patch(facecolor=C_PROT, edgecolor=C_PROT_E, label="Protected forest"),
    Line2D([], [], color=C_PLANNED, linewidth=3.2,
           label="Planned road (BR-421, proposed)"),
    Patch(facecolor=C_BUFFER, edgecolor=C_BUFFER_E, alpha=0.7, linestyle="--",
          label="5.5 km buffer around the planned road"),
    Patch(facecolor=C_RISKY, edgecolor=C_RISKY_E,
          label="Predicted risky area\n(buffer minus deforested & protected)"),
]
leg = fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.715, 0.885),
                 fontsize=10.5, frameon=True, title="Legend", title_fontsize=12,
                 borderpad=0.8, labelspacing=0.85, handlelength=2.4, handleheight=1.2)
leg.get_frame().set_edgecolor("#aaaaaa")

# ---- statistics panel ----------------------------------------------------- #
stats = (
    "Impact of the proposed road\n"
    "-----------------------------------------\n"
    f"Planned road length        : {planned_len_km:,.0f} km\n"
    f"Corridor inside Rondonia   : {buffer_km2:,.0f} km2\n"
    f"  already deforested       : {defor_in_buffer:,.0f} km2\n"
    f"  protected forest         : {prot_in_buffer:,.0f} km2\n"
    f"  still standing forest    : {intact_in_buffer:,.0f} km2\n"
    f"Predicted risky area       : {risky_km2:,.0f} km2\n"
    f"  = {100 * risky_km2 / buffer_km2:,.1f} % of the corridor"
)
if existing_buffer is not None:
    stats += (
        "\n"
        "Within 5.5 km of an\n"
        f"existing road              : {already_served_km2:,.0f} km2\n"
        f"New deforestation frontier : {new_frontier_km2:,.0f} km2"
    )
fig.text(0.715, 0.50, stats, fontsize=10.3, va="top", family="monospace",
         bbox=dict(boxstyle="round,pad=0.6", facecolor="#f5f5f5", edgecolor="#bbbbbb"))

fig.text(
    0.045, 0.045,
    "Data: benchmark/datasets/PredictDeforestation - roads.geojson, planned_road.geojson, "
    "deforestedArea.geojson, protectedForest.geojson   |   measurement CRS: South America "
    "Albers Equal Area Conic (ESRI:102033, metres)\n"
    "Method: the proposed road is buffered by 5.5 km; the corridor is clipped to the state of "
    "Rondonia and land that is already deforested or legally protected is excluded, giving the "
    "area of intact forest newly exposed to deforestation.",
    fontsize=8.6, color="#555555", va="bottom")

fig.savefig(OUT_PNG, dpi=150, facecolor="white", bbox_inches="tight")
plt.close(fig)
log(f"Figure saved to {OUT_PNG}")
