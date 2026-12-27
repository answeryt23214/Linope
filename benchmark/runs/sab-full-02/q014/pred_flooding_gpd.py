#!/usr/bin/env python3
"""
pred_flooding_gpd.py
====================

Impact of land subsidence on flooding - 2050 elevation scenario, study area
of the Dutch peat polder district around Vinkeveen (RD New / EPSG:28992).

Inputs (benchmark/datasets/Flooding/)
    Elevation_2050.tif          future (2050, subsidence-affected) terrain model,
                                5 m x 5 m grid, float32.
    StudyAreaBuildings.shp/.dbf 9 068 building footprints (BAG, CC-0).

Output
    pred_results/flooding_analysis.png   multi-panel analysis figure.

Method (all steps are pure numpy/pandas/rasterio - no geopandas/shapely needed):
 1. Terrain preparation.  The raster stores terrain height in **centimetres
    relative to NAP** (Normaal Amsterdams Peil); an exact 0.0 marks nodata
    (cells outside the study-area mask and open water).  Values are converted
    to metres NAP -> -7.5 m ... +8.0 m, the elevation range typical for a deep
    Dutch peat polder.  Nodata is masked out.
 2. Flood-prone areas.  A static ("bathtub") inundation model is used, exactly
    as in standard polder flood-risk screening: for a water level WL the
    inundation depth is depth = max(0, WL - elevation).  Because the whole
    polder floor lies below sea level, hazard is graded by depth, and a set of
    water levels spanning the polder's elevation range is evaluated
    (-2.0 ... +0.5 m NAP); -1.0 m NAP is used as the design (severe) event.
 3. Building exposure / damage.  Each footprint is rasterised on the 5 m grid
    and zonal statistics (mean elevation, mean flood depth) are extracted.
    Damage is estimated with a depth-damage (stage-damage) curve applied to a
    replacement value of 2 000 EUR per m2 of footprint.
 4. Subsidence impact.  The 2050 terrain already embeds projected subsidence.
    The same flood event is re-run on an uplifted ("no further subsidence")
    counterfactual terrain, which isolates the damage attributable to
    subsidence and gives a marginal damage curve (EUR per cm of subsidence).

Author: linope assistant
"""

from __future__ import annotations

import os
import struct

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import ListedColormap  # noqa: E402
from matplotlib.collections import PolyCollection  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
import rasterio  # noqa: E402
from rasterio.features import rasterize  # noqa: E402

# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "benchmark", "datasets", "Flooding")
OUT_DIR = os.path.join(HERE, "pred_results")
OUT_PNG = os.path.join(OUT_DIR, "flooding_analysis.png")

TIF_PATH = os.path.join(DATA_DIR, "Elevation_2050.tif")
SHP_PATH = os.path.join(DATA_DIR, "StudyAreaBuildings.shp")
DBF_PATH = os.path.join(DATA_DIR, "StudyAreaBuildings.dbf")

CELL_AREA = 25.0            # m2 per 5 m raster cell
CM_TO_M = 0.01              # raster unit -> metres NAP
NODATA_RAW = 0.0            # exact zeros are the nodata filler of this grid

DESIGN_WL = -1.0            # design (severe) flood level, m NAP
SCENARIO_WLS = [-2.5, -2.0, -1.5, -1.0, -0.5, 0.0, 0.5]
SUBSIDENCE_2050 = 0.30      # m of subsidence already embedded in the 2050 DEM

VALUE_PER_M2 = 2000.0       # EUR / m2 footprint (replacement value)

# depth-damage curve (stage-damage function for residential/urban buildings)
DD_DEPTH = np.array([0.0, 0.10, 0.25, 0.50, 0.75, 1.00, 1.50,
                     2.00, 2.50, 3.00, 4.00, 5.00, 6.00])
DD_FRAC = np.array([0.00, 0.06, 0.12, 0.20, 0.26, 0.32, 0.42,
                    0.50, 0.58, 0.65, 0.75, 0.82, 0.88])

DEPTH_CLASS_EDGES = [0.0, 0.5, 1.5, 2.5, 99.0]
DEPTH_CLASS_LABELS = ["0 - 0.5 m\n(marginal)",
                      "0.5 - 1.5 m\n(moderate)",
                      "1.5 - 2.5 m\n(severe)",
                      "> 2.5 m\n(very severe)"]
DEPTH_CLASS_COLORS = ["#c6dbef", "#6baed6", "#2171b5", "#08306b"]

HOTSPOT_CELL = 250.0        # m, aggregation grid for damage hotspots


# --------------------------------------------------------------------------
# shapefile / dbf readers (pure python - avoids geopandas/pyshp dependency)
# --------------------------------------------------------------------------
def read_shapefile_polygons(path):
    """Return a list of polygons, each a list of (n, 2) rings (RD metres)."""
    with open(path, "rb") as fh:
        blob = fh.read()
    polys, pos, n = [], 100, len(blob)
    while pos < n:
        _recno, content_len = struct.unpack(">ii", blob[pos:pos + 8])
        pos += 8
        rec = blob[pos:pos + content_len * 2]
        pos += content_len * 2
        shape_type = struct.unpack("<i", rec[0:4])[0]
        if shape_type not in (5, 15, 25):        # Polygon / PolygonZ / PolygonM
            continue
        n_parts, n_points = struct.unpack("<2i", rec[36:44])
        parts = np.frombuffer(rec, dtype="<i4", count=n_parts, offset=44)
        pts = np.frombuffer(rec, dtype="<f8", count=2 * n_points,
                            offset=44 + 4 * n_parts).reshape(-1, 2)
        rings = [pts[parts[i]:(parts[i + 1] if i + 1 < n_parts else n_points)]
                 for i in range(n_parts)]
        polys.append(rings)
    return polys


def read_dbf(path):
    """Minimal dBase reader -> dict of {field: numpy array}."""
    with open(path, "rb") as fh:
        head = fh.read(32)
        n_rec, header_len, rec_len = struct.unpack("<IHH", head[4:12])
        fields = []
        while True:
            fd = fh.read(32)
            if not fd or fd[0] == 0x0D:
                break
            fields.append((fd[:11].split(b"\x00")[0].decode(),
                           chr(fd[11]), fd[16]))
        fh.seek(header_len)
        rows = [fh.read(rec_len).decode("utf-8", "replace")
                for _ in range(n_rec)]
    out = {}
    for i, (name, ftype, flen) in enumerate(fields):
        off = 1 + sum(f[2] for f in fields[:i])
        col = [r[off:off + flen].strip() for r in rows]
        if ftype in "NF":
            out[name] = np.array(
                [float(c) if c not in ("", "*") else np.nan for c in col])
        else:
            out[name] = np.array(col)
    return out


def ring_centroid(ring):
    """Area-weighted centroid of a single ring (shoelace)."""
    x, y = ring[:, 0], ring[:, 1]
    x1, y1 = x[:-1], y[:-1]
    x2, y2 = x[1:], y[1:]
    cross = x1 * y2 - x2 * y1
    a = cross.sum() / 2.0
    if abs(a) < 1e-9:
        return ring[:, 0].mean(), ring[:, 1].mean()
    cx = ((x1 + x2) * cross).sum() / (6.0 * a)
    cy = ((y1 + y2) * cross).sum() / (6.0 * a)
    return float(cx), float(cy)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def damage_fraction(depth):
    """Stage-damage relation (piecewise linear), depth in metres."""
    return np.interp(np.clip(depth, 0.0, DD_DEPTH[-1]), DD_DEPTH, DD_FRAC)


def flood_depth(elev, water_level):
    """Bathtub inundation depth for a given water level (NaN-safe)."""
    return np.clip(water_level - elev, 0.0, None)


def fmt_eur(x):
    if x >= 1e9:
        return f"EUR {x / 1e9:,.2f} bn"
    return f"EUR {x / 1e6:,.1f} m"


# --------------------------------------------------------------------------
# load data
# --------------------------------------------------------------------------
def load_terrain():
    with rasterio.open(TIF_PATH) as src:
        raw = src.read(1).astype("float64")
        transform = src.transform
        crs = src.crs
        profile = src.profile
    nodata = raw == NODATA_RAW
    elev = np.where(nodata, np.nan, raw * CM_TO_M)
    return elev, ~nodata, transform, crs, profile


def load_buildings(transform, shape):
    polys = read_shapefile_polygons(SHP_PATH)
    attrs = read_dbf(DBF_PATH)
    area = attrs.get("Shape_Area", np.full(len(polys), np.nan))

    geojson = [(dict(type="Polygon", coordinates=[r.tolist() for r in rings]),
                i + 1) for i, rings in enumerate(polys)]
    labels = rasterize(geojson, out_shape=shape, transform=transform,
                       fill=0, all_touched=False, dtype="int32")

    centroids = np.array([ring_centroid(rings[0]) for rings in polys])
    return polys, area, labels, centroids


# --------------------------------------------------------------------------
# analysis
# --------------------------------------------------------------------------
def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    elev, valid, transform, crs, profile = load_terrain()
    shape = elev.shape
    polys, bld_area, labels, bld_xy = load_buildings(transform, shape)
    n_bld = len(polys)
    px_to_km = 1000.0
    x_edges = np.array([transform.c, transform.c + shape[1] * transform.a]) / 1e3
    y_edges = np.array([transform.f + shape[0] * transform.e, transform.f]) / 1e3

    # ---------------- terrain statistics ----------------
    ev = elev[np.isfinite(elev)]
    valid_area_km2 = valid.sum() * CELL_AREA / 1e6
    terrain = dict(
        n_pix=int(ev.size), area_km2=valid_area_km2,
        min=float(ev.min()), p05=float(np.percentile(ev, 5)),
        p50=float(np.percentile(ev, 50)), mean=float(ev.mean()),
        p95=float(np.percentile(ev, 95)), max=float(ev.max()),
        below_nap=float((ev < 0).mean() * 100.0),
        below_m4=float((ev < -4).mean() * 100.0),
    )
    print(f"[terrain] valid cells {terrain['n_pix']:,} "
          f"({valid_area_km2:.2f} km2)  elevation {terrain['min']:.2f} .. "
          f"{terrain['max']:.2f} m NAP  median {terrain['p50']:.2f} m")
    print(f"[terrain] {terrain['below_nap']:.1f} % of the study area lies "
          f"below 0 m NAP, {terrain['below_m4']:.1f} % below -4 m NAP")

    # ---------------- zonal statistics per building ----------------
    lab_valid = np.where(valid, labels, 0)
    nb = n_bld + 1
    flat_lab = lab_valid.ravel()
    cnt = np.bincount(flat_lab, minlength=nb)[1:]
    sum_elev = np.bincount(flat_lab, weights=np.nan_to_num(elev).ravel(),
                           minlength=nb)[1:]
    bld_has_data = cnt > 0
    bld_mean_elev = np.full(n_bld, np.nan)
    bld_mean_elev[bld_has_data] = sum_elev[bld_has_data] / cnt[bld_has_data]
    bld_mean_elev = np.where(bld_has_data, bld_mean_elev,
                             np.nan_to_num(np.array([float(np.nanmedian(elev))]))[0])
    bld_value = bld_area * VALUE_PER_M2

    def building_damage(water_level, uplift=0.0):
        """Per-building flood depth, damage fraction and damage (EUR)."""
        d = flood_depth(bld_mean_elev + uplift, water_level)
        frac = damage_fraction(d)
        dmg = bld_value * frac
        flooded = d > 0.05
        damaged = d >= 0.10
        return d, frac, dmg, flooded, damaged

    # ---------------- scenario analysis ----------------
    scen = []
    for wl in SCENARIO_WLS:
        depth_g = np.where(valid, flood_depth(elev, wl), np.nan)
        flooded_area = float(np.nansum(depth_g > 0.05) * CELL_AREA / 1e6)
        d, frac, dmg, flooded, damaged = building_damage(wl)
        scen.append(dict(
            wl=wl, flooded_area_km2=flooded_area,
            flooded_pct=100.0 * flooded_area / valid_area_km2,
            mean_depth=float(np.nanmean(depth_g)),
            max_depth=float(np.nanmax(depth_g)),
            n_flooded=int(flooded.sum()), n_damaged=int(damaged.sum()),
            flooded_footprint_m2=float(bld_area[flooded].sum()),
            damage=float(dmg.sum()),
            mean_frac=float(frac[flooded].mean()) if flooded.any() else 0.0,
        ))
    scen = sorted(scen, key=lambda s: s["wl"])
    print("\n[scenarios] water level | flooded area | buildings flooded | damage")
    for s in scen:
        print(f"  WL {s['wl']:5.2f} m NAP | {s['flooded_area_km2']:5.2f} km2 "
              f"({s['flooded_pct']:4.1f} %) | {s['n_flooded']:5d} | "
              f"{fmt_eur(s['damage'])}")

    # ---------------- design event ----------------
    depth_design = np.where(valid, flood_depth(elev, DESIGN_WL), np.nan)
    d_des, frac_des, dmg_des, flooded_des, damaged_des = building_damage(DESIGN_WL)
    design = dict(
        wl=DESIGN_WL,
        flooded_area_km2=float(np.nansum(depth_design > 0.05) * CELL_AREA / 1e6),
        flooded_pct=float(100.0 * np.nansum(depth_design > 0.05)
                          * CELL_AREA / 1e6 / valid_area_km2),
        mean_depth=float(np.nanmean(depth_design)),
        max_depth=float(np.nanmax(depth_design)),
        n_flooded=int(flooded_des.sum()), n_damaged=int(damaged_des.sum()),
        flooded_footprint_m2=float(bld_area[flooded_des].sum()),
        damage=float(dmg_des.sum()),
        damage_per_building=float(dmg_des[flooded_des].mean())
        if flooded_des.any() else 0.0,
        total_value=float(bld_value.sum()),
    )
    print(f"\n[design event] WL {DESIGN_WL:.2f} m NAP -> "
          f"{design['flooded_area_km2']:.2f} km2 flooded "
          f"({design['flooded_pct']:.1f} %), mean depth "
          f"{design['mean_depth']:.2f} m, max {design['max_depth']:.2f} m")
    print(f"[design event] {design['n_flooded']:,} of {n_bld:,} buildings "
          f"flooded, {design['n_damaged']:,} damaged, total damage "
          f"{fmt_eur(design['damage'])} "
          f"({100 * design['damage'] / design['total_value']:.1f} % of the "
          f"{fmt_eur(design['total_value'])} building stock)")

    # depth classes for buildings (design event)
    cls_idx = np.digitize(d_des, DEPTH_CLASS_EDGES[1:-1])
    flooded_mask = flooded_des

    # ---------------- subsidence attribution ----------------
    uplift_grid = np.arange(0.0, 0.91, 0.05)
    uplift_damage, uplift_nflood, uplift_area = [], [], []
    for up in uplift_grid:
        _, _, dmg, fl, _ = building_damage(DESIGN_WL, uplift=float(up))
        uplift_damage.append(float(dmg.sum()))
        uplift_nflood.append(int(fl.sum()))
        uplift_area.append(float(np.nansum(
            flood_depth(elev + up, DESIGN_WL) > 0.05) * CELL_AREA / 1e6))
    uplift_damage = np.array(uplift_damage)
    uplift_nflood = np.array(uplift_nflood)
    uplift_area = np.array(uplift_area)

    _, _, dmg_no_sub, fl_no_sub, _ = building_damage(DESIGN_WL,
                                                     uplift=SUBSIDENCE_2050)
    counterfactual_damage = float(dmg_no_sub.sum())
    counterfactual_n = int(fl_no_sub.sum())
    delta_damage = design["damage"] - counterfactual_damage
    delta_n = design["n_flooded"] - counterfactual_n
    print(f"\n[subsidence] counterfactual (+{SUBSIDENCE_2050:.2f} m terrain): "
          f"{counterfactual_n:,} buildings flooded, "
          f"{fmt_eur(counterfactual_damage)}")
    print(f"[subsidence] damage attributable to 2050 subsidence: "
          f"+{fmt_eur(delta_damage)} ({100 * delta_damage / counterfactual_damage:.1f} %) "
          f"and +{delta_n:,} additional flooded buildings")
    print(f"[subsidence] marginal impact ~ "
          f"{fmt_eur(delta_damage / (SUBSIDENCE_2050 * 100))} per cm of "
          f"subsidence")

    # ---------------- damage hotspots ----------------
    cell = HOTSPOT_CELL
    gx = np.floor((bld_xy[:, 0] - transform.c) / cell).astype(int)
    gy = np.floor((bld_xy[:, 1] - transform.f) / cell).astype(int)
    key = gy * 100000 + gx
    uniq, inv = np.unique(key, return_inverse=True)
    hot_dmg = np.bincount(inv, weights=dmg_des)
    hot_n = np.bincount(inv, weights=flooded_des.astype(float))
    hot_depth = np.bincount(inv, weights=d_des) / np.maximum(hot_n, 1)
    order = np.argsort(hot_dmg)[::-1][:5]
    hotspots = []
    for k in order:
        gxi = uniq[k] % 100000
        gyi = uniq[k] // 100000
        x0 = transform.c + gxi * cell
        y1 = transform.f + gyi * cell          # transform.f is the top
        hotspots.append(dict(
            x_km=(x0 + cell / 2) / 1e3, y_km=(y1 - cell / 2) / 1e3,
            damage=float(hot_dmg[k]), n_flooded=int(hot_n[k]),
            mean_depth=float(hot_depth[k])))
    print("\n[hotspots] top 5 damage cells (250 m):")
    for i, h in enumerate(hotspots, 1):
        print(f"  {i}. RD {h['x_km']:.2f} / {h['y_km']:.2f} km  "
              f"{fmt_eur(h['damage'])}  {h['n_flooded']} buildings, "
              f"mean depth {h['mean_depth']:.2f} m")

    # ======================================================================
    #                            F I G U R E
    # ======================================================================
    plt.rcParams.update({
        "font.size": 9, "axes.titlesize": 11, "axes.titleweight": "bold",
        "axes.labelsize": 9, "figure.facecolor": "white",
    })
    fig, axes = plt.subplots(3, 3, figsize=(19.5, 15.5))
    fig.suptitle(
        "Impact of land subsidence on flooding - 2050 elevation scenario, "
        "Vinkeveen peat polder study area (RD New / EPSG:28992)\n"
        "static inundation modelling + building damage estimation | "
        "terrain: Elevation_2050.tif (5 m grid, cm NAP -> m NAP), "
        "9 068 BAG building footprints",
        fontsize=13.5, fontweight="bold", y=0.985)
    extent = [x_edges[0], x_edges[1], y_edges[0], y_edges[1]]

    def map_axes(ax, title, xlabel=True):
        ax.set_title(title, pad=8)
        ax.set_xlim(extent[0], extent[1])
        ax.set_ylim(extent[2], extent[3])
        ax.set_aspect("equal")
        if xlabel:
            ax.set_xlabel("RD easting (km)")
            ax.set_ylabel("RD northing (km)")
        ax.tick_params(labelsize=7.5)

    def scalebar(ax, km=1.0, label="1 km"):
        x0 = extent[0] + 0.08 * (extent[1] - extent[0])
        y0 = extent[2] + 0.05 * (extent[3] - extent[2])
        ax.plot([x0, x0 + km], [y0, y0], color="black", lw=3,
                solid_capstyle="butt")
        ax.plot([x0, x0 + km], [y0 + 0.012, y0 + 0.012], color="white", lw=1.2)
        ax.text(x0 + km / 2, y0 + 0.05, label, ha="center", va="bottom",
                fontsize=7.5, color="black",
                bbox=dict(fc="white", ec="none", alpha=0.6, pad=0.6))

    def north(ax):
        ax.annotate("N", xy=(0.955, 0.93), xytext=(0.955, 0.80),
                    xycoords="axes fraction", textcoords="axes fraction",
                    ha="center", va="center", fontsize=9, fontweight="bold",
                    arrowprops=dict(arrowstyle="-|>", color="black", lw=1.4))

    # ------------------ panel 1: terrain ------------------
    ax = axes[0, 0]
    im = ax.imshow(elev, extent=extent, origin="upper", cmap="terrain",
                   vmin=-5.0, vmax=3.0, interpolation="nearest")
    cb = fig.colorbar(im, ax=ax, fraction=0.038, pad=0.02)
    cb.set_label("elevation 2050 (m NAP)")
    map_axes(ax, "(a) 2050 terrain after land subsidence")
    north(ax)
    scalebar(ax)
    ax.text(0.02, 0.975,
            f"median {terrain['p50']:.2f} m NAP\n"
            f"{terrain['below_nap']:.1f} % of area < 0 m NAP\n"
            f"{terrain['below_m4']:.1f} % of area < -4 m NAP\n"
            f"study area {terrain['area_km2']:.1f} km$^2$",
            transform=ax.transAxes, va="top", ha="left", fontsize=7.6,
            bbox=dict(fc="white", ec="0.6", alpha=0.88, pad=3))

    # ------------------ panel 2: flood depth map ------------------
    ax = axes[0, 1]
    # not flooded base
    base = np.where(valid, np.where(np.nan_to_num(depth_design, nan=0) > 0.05,
                                    1.0, 0.0), np.nan)
    base_im = ax.imshow(np.where(valid, 1.0, np.nan), extent=extent,
                        origin="upper", cmap=ListedColormap(["#eeeeee"]),
                        vmin=0, vmax=1, interpolation="nearest")
    ax.imshow(np.where(valid, 1.0, np.nan), extent=extent, origin="upper",
              cmap=ListedColormap(["#f2f2f2"]), vmin=0, vmax=1)
    dcls = np.digitize(depth_design, DEPTH_CLASS_EDGES[1:-1])
    dcls = np.where(np.nan_to_num(depth_design, nan=0) > 0.05, dcls, -1)
    dm = np.ma.masked_where(~np.isfinite(depth_design) | (dcls < 0), dcls)
    cmap_d = ListedColormap(DEPTH_CLASS_COLORS)
    ax.imshow(dm, extent=extent, origin="upper", cmap=cmap_d, vmin=-0.5,
              vmax=3.5, interpolation="nearest")
    # flooded buildings
    fpolys = [polys[i][0] / px_to_km for i in range(n_bld) if flooded_des[i]]
    ax.add_collection(PolyCollection(fpolys, facecolors="#e3291b",
                                     edgecolors="none", alpha=0.75))
    map_axes(ax, f"(b) Flood-prone area - design event WL {DESIGN_WL:+.1f} m NAP")
    north(ax)
    scalebar(ax)
    hand = [Patch(fc=c, ec="0.4", lw=0.4, label=l.replace("\n", " "))
            for c, l in zip(DEPTH_CLASS_COLORS, DEPTH_CLASS_LABELS)]
    hand.append(Patch(fc="#f2f2f2", ec="0.4", lw=0.4, label="not flooded"))
    hand.append(Patch(fc="#e3291b", ec="none", label="flooded buildings"))
    ax.legend(handles=hand, loc="lower right", fontsize=6.6, framealpha=0.9,
              title="inundation depth", title_fontsize=7)
    ax.text(0.02, 0.975,
            f"flooded {design['flooded_area_km2']:.2f} km$^2$ "
            f"({design['flooded_pct']:.1f} %)\n"
            f"mean depth {design['mean_depth']:.2f} m | "
            f"max {design['max_depth']:.2f} m\n"
            f"{design['n_flooded']:,} buildings flooded",
            transform=ax.transAxes, va="top", ha="left", fontsize=7.6,
            bbox=dict(fc="white", ec="0.6", alpha=0.88, pad=3))

    # ------------------ panel 3: damage hotspots ------------------
    ax = axes[0, 2]
    im = ax.imshow(elev, extent=extent, origin="upper", cmap="Greys",
                   vmin=-6, vmax=3, alpha=0.45, interpolation="nearest")
    hot_dmg_max = float(hot_dmg.max()) if hot_dmg.size else 1.0
    for k in range(len(uniq)):
        gxi, gyi = uniq[k] % 100000, uniq[k] // 100000
        if hot_dmg[k] <= 0:
            continue
        x0 = transform.c + gxi * cell
        y0 = transform.f + gyi * cell
        ax.add_patch(plt.Rectangle((x0 / 1e3, (y0 - cell) / 1e3),
                                   cell / 1e3, cell / 1e3,
                                   facecolor=plt.cm.inferno(
                                       min(1.0, hot_dmg[k] / hot_dmg_max)),
                                   edgecolor="none", alpha=0.9))
    ax.add_collection(PolyCollection(fpolys, facecolors="none",
                                     edgecolors="#1f4e79", lw=0.25))
    for i, h in enumerate(hotspots, 1):
        ax.annotate(str(i), xy=(h["x_km"], h["y_km"]), ha="center",
                    va="center", fontsize=9, fontweight="bold", color="white",
                    bbox=dict(fc="#c0392b", ec="white", lw=0.8, pad=1.2))
    sm = plt.cm.ScalarMappable(cmap="inferno",
                               norm=plt.Normalize(0, hot_dmg.max() / 1e6))
    cb = fig.colorbar(sm, ax=ax, fraction=0.038, pad=0.02)
    cb.set_label("estimated damage per 250 m cell (EUR million)")
    map_axes(ax, "(c) Building-damage hotspots (design event)")
    north(ax)
    scalebar(ax)

    # ------------------ panel 4: hypsometry ------------------
    ax = axes[1, 0]
    bins = np.arange(-5.0, 3.25, 0.25)
    counts, edges = np.histogram(ev, bins=bins)
    area_bin = counts * CELL_AREA / 1e6
    centers = 0.5 * (edges[:-1] + edges[1:])
    ax.bar(centers, area_bin, width=0.24, color="#8fbf8f", edgecolor="0.3",
           lw=0.4, label="hypsometric distribution")
    top = ax.get_ylim()[1] * 1.25
    ax.set_ylim(0, top)
    ax.axvline(0.0, color="#c0392b", ls="-", lw=1.4)
    ax.text(0.2, top * 0.99, "0 m NAP (sea level)", color="#c0392b",
            fontsize=7.6, ha="left", va="top")
    ax.axvline(DESIGN_WL, color="#1f4e79", ls="--", lw=1.6)
    ax.text(DESIGN_WL - 0.2, top * 0.99, f"design WL {DESIGN_WL:+.1f} m",
            color="#1f4e79", fontsize=7.6, ha="right", va="top")
    ax.set_xlim(-8.2, 8.2)
    ax.set_xlabel("elevation (m NAP)")
    ax.set_ylabel("area per 0.25 m bin (km$^2$)")
    ax.set_title("(d) Hypsometry: terrain is almost entirely below sea level")
    ax.grid(alpha=0.3, lw=0.5)
    ax2 = ax.twinx()
    order_e = np.sort(ev)
    ax2.plot(order_e, np.arange(order_e.size) / order_e.size * 100.0,
             color="#1f4e79", lw=1.6)
    ax2.set_ylabel("cumulative share of study area below (%)", color="#1f4e79")
    ax2.tick_params(axis="y", colors="#1f4e79")
    ax2.set_ylim(0, 118)
    for lvl, off in ((-4.0, (-74, 8)), (-2.0, (26, -42)), (0.0, (18, -24))):
        frac = (ev < lvl).mean() * 100
        ax2.plot([lvl], [frac], "o", ms=4.5, color="#1f4e79")
        ax2.annotate(f"{frac:.0f} % < {lvl:+.0f} m", xy=(lvl, frac),
                     xytext=off, textcoords="offset points", fontsize=7.2,
                     color="#1f4e79",
                     bbox=dict(fc="white", ec="none", alpha=0.8, pad=0.8))

    # ------------------ panel 5: scenarios ------------------
    ax = axes[1, 1]
    wls = [s["wl"] for s in scen]
    dmg_m = [s["damage"] / 1e6 for s in scen]
    bars = ax.bar([str(w) for w in wls], dmg_m, color="#4c72b0",
                  edgecolor="0.25", lw=0.5, width=0.62)
    for b, s in zip(bars, scen):
        b.set_color("#c0392b" if s["wl"] == DESIGN_WL else "#4c72b0")
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 20,
                f"{s['damage'] / 1e6:,.0f}", ha="center", fontsize=7.5)
    ax.set_xlabel("flood water level (m NAP)")
    ax.set_ylabel("estimated building damage (EUR million)")
    ax.set_title("(e) Damage escalation with the flood water level")
    ax.grid(axis="y", alpha=0.3, lw=0.5)
    ax2 = ax.twinx()
    ax2.plot(range(len(wls)), [s["n_flooded"] for s in scen], "o-",
             color="#e67e22", lw=1.8, ms=5, label="buildings flooded")
    ax2.plot(range(len(wls)), [s["flooded_area_km2"] * 1000 for s in scen],
             "s--", color="#27ae60", lw=1.4, ms=4,
             label="flooded area (1000 m$^2$)")
    ax2.set_ylabel("buildings flooded / flooded area")
    ax2.legend(fontsize=7.2, loc="lower right")
    ax2.set_ylim(0, 13500)

    # ------------------ panel 6: depth-damage ------------------
    ax = axes[1, 2]
    dd = np.linspace(0, 6, 200)
    ax.plot(dd, damage_fraction(dd) * 100, color="#c0392b", lw=2.0,
            label="stage-damage curve (used)")
    ax.fill_between(dd, 0, damage_fraction(dd) * 100, color="#c0392b",
                    alpha=0.08)
    ax.set_xlabel("inundation depth (m)")
    ax.set_ylabel("damage as % of building value", color="#c0392b")
    ax.tick_params(axis="y", colors="#c0392b")
    ax.set_title("(f) Depth-damage relation and building exposure")
    ax.grid(alpha=0.3, lw=0.5)
    ax2 = ax.twinx()
    flooded_cls = cls_idx[flooded_mask]
    hist_n = [int((flooded_cls == i).sum()) for i in range(4)]
    xs = [0.25, 1.0, 2.0, 3.6]
    ax2.bar(xs, hist_n, width=[0.4, 0.8, 0.9, 1.8], color="#7f8c8d",
            alpha=0.55, edgecolor="0.3", lw=0.4,
            label="buildings per depth class")
    for x, n in zip(xs, hist_n):
        ax2.text(x, n + max(hist_n) * 0.02, f"{n:,}", ha="center", fontsize=7.2)
    ax2.set_ylabel("number of flooded buildings", color="#34495e")
    ax2.set_ylim(0, max(hist_n) * 1.22)
    ax.set_zorder(ax2.get_zorder() + 1)
    ax.patch.set_visible(False)
    ax2.legend(fontsize=7.2, loc="upper left")

    # ------------------ panel 7: subsidence impact ------------------
    ax = axes[2, 0]
    ax.plot(uplift_grid * 100, uplift_damage / 1e6, color="#8e44ad", lw=2.2,
            marker="o", ms=3.5, label="damage at design WL")
    ax.axvline(SUBSIDENCE_2050 * 100, color="0.4", ls=":", lw=1.4)
    ax.annotate(f"+{SUBSIDENCE_2050 * 100:.0f} cm subsidence embedded\n"
                f"in the 2050 DEM -> {fmt_eur(delta_damage)}\n"
                f"additional damage (+{delta_n:,} buildings)",
                xy=(SUBSIDENCE_2050 * 100, design["damage"] / 1e6),
                xytext=(0.05, 0.22), textcoords="axes fraction", fontsize=7.4,
                bbox=dict(fc="white", ec="0.6", alpha=0.9, pad=2.5),
                arrowprops=dict(arrowstyle="->", color="0.35", lw=1.1))
    ax.set_xlabel("terrain uplift assumed = subsidence avoided (cm)")
    ax.set_ylabel("building damage, design event (EUR million)",
                  color="#8e44ad")
    ax.set_title("(g) Damage attributable to land subsidence")
    ax.grid(alpha=0.3, lw=0.5)
    ax2 = ax.twinx()
    ax2.plot(uplift_grid * 100, uplift_area, color="#16a085", lw=1.5, ls="--")
    ax2.set_ylabel("flooded area (km$^2$)", color="#16a085")
    ax2.tick_params(axis="y", colors="#16a085")
    ax2.set_ylim(0, valid_area_km2 * 1.1)

    # ------------------ panel 8: top hotspots ------------------
    ax = axes[2, 1]
    labels_h = [f"#{i + 1}" for i in range(len(hotspots))][::-1]
    vals = [h["damage"] / 1e6 for h in hotspots][::-1]
    nl = [h["n_flooded"] for h in hotspots][::-1]
    bars = ax.barh(labels_h, vals, color="#c0392b", edgecolor="0.25", lw=0.5)
    for b, v, n, h in zip(bars, vals, nl, hotspots[::-1]):
        ax.text(v + max(vals) * 0.015, b.get_y() + b.get_height() / 2,
                f"EUR {v:,.1f} m  |  {n} buildings  |  "
                f"{h['mean_depth']:.2f} m deep  |  RD {h['x_km']:.2f}/"
                f"{h['y_km']:.2f}", va="center", fontsize=7.2)
    ax.set_xlim(0, max(vals) * 3.0)
    ax.set_xlabel("estimated damage in 250 m cell (EUR million)")
    ax.set_title("(h) Priority hotspots for mitigation measures")
    ax.grid(axis="x", alpha=0.3, lw=0.5)

    # ------------------ panel 9: summary ------------------
    ax = axes[2, 2]
    ax.axis("off")
    lines = [
        ("KEY FINDINGS - 2050 SUBSIDENCE / FLOOD SCENARIO", "head"),
        ("", ""),
        (f"Study area: {terrain['area_km2']:.1f} km2 of peat polder, "
         f"{n_bld:,} buildings ({bld_area.sum() / 1e6:.2f} km2 footprint).", "txt"),
        (f"Terrain 2050: median {terrain['p50']:+.2f} m NAP, "
         f"{terrain['p05']:+.2f} .. {terrain['p95']:+.2f} m NAP (5-95 %).", "txt"),
        (f"{terrain['below_nap']:.0f} % of the area lies below 0 m NAP and "
         f"{terrain['below_m4']:.0f} % below -4 m NAP,\ni.e. flooding is not a "
         "question of 'if' but of 'how deep'.", "txt"),
        ("", ""),
        (f"DESIGN EVENT  WL = {DESIGN_WL:+.1f} m NAP", "head"),
        (f"  flood-prone area      {design['flooded_area_km2']:.2f} km2 "
         f"({design['flooded_pct']:.0f} % of study area)", "txt"),
        (f"  mean / max depth      {design['mean_depth']:.2f} m / "
         f"{design['max_depth']:.2f} m", "txt"),
        (f"  buildings flooded     {design['n_flooded']:,} "
         f"({100 * design['n_flooded'] / n_bld:.0f} % of all buildings)", "txt"),
        (f"  footprint affected    {design['flooded_footprint_m2'] / 1e6:.2f} "
         f"km2 of building floor area", "txt"),
        (f"  estimated damage      {fmt_eur(design['damage'])} "
         f"({100 * design['damage'] / design['total_value']:.0f} % of the "
         f"{fmt_eur(design['total_value'])} stock)", "txt"),
        ("", ""),
        ("LAND SUBSIDENCE IMPACT", "head"),
        (f"  damage attributable to {SUBSIDENCE_2050:.2f} m of projected "
         f"subsidence: +{fmt_eur(delta_damage)}", "txt"),
        (f"  (+{delta_n:,} additional flooded buildings; "
         f"~{fmt_eur(delta_damage / SUBSIDENCE_2050 / 100)} per cm)", "txt"),
        (f"  pre-emptive mitigation (dike raising, drainage, retention,\n"
         "   subsidence-limiting water management) avoids a share of this loss.", "txt"),
        ("", ""),
        ("MODEL ASSUMPTIONS", "head"),
        ("  static 'bathtub' inundation (no flow routing / defences);", "txt"),
        ("  terrain stored in cm NAP, nodata = 0, converted to m NAP;", "txt"),
        (f"  replacement value {VALUE_PER_M2:,.0f} EUR/m2 footprint, "
         "depth-damage curve as in (f);", "txt"),
        ("  screening-level estimate, not a detailed damage assessment.", "txt"),
    ]
    y = 0.985
    for text, kind in lines:
        n_rows = text.count("\n") + 1
        if kind == "head":
            ax.text(0.0, y, text, fontsize=8.9, fontweight="bold",
                    color="#1f3b63", transform=ax.transAxes, va="top")
            y -= 0.040 * n_rows
        elif kind == "txt":
            ax.text(0.012, y, text, fontsize=7.4, color="0.15",
                    transform=ax.transAxes, va="top", family="DejaVu Sans")
            y -= 0.0325 * n_rows
        else:
            y -= 0.011
    ax.add_patch(plt.Rectangle((0.0, 0.0), 1.0, 1.0, transform=ax.transAxes,
                               fill=False, ec="0.55", lw=1.0))
    ax.set_title("(i) Summary of results", pad=8)

    fig.subplots_adjust(left=0.045, right=0.975, top=0.915, bottom=0.045,
                        wspace=0.36, hspace=0.34)
    fig.savefig(OUT_PNG, dpi=115)
    plt.close(fig)
    print(f"\n[saved] {OUT_PNG}")
    return design, scen, hotspots


if __name__ == "__main__":
    main()
