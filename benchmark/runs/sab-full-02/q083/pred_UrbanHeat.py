#!/usr/bin/env python3
"""
pred_UrbanHeat.py
=================
Urban heat island analysis with Kriging interpolation (standalone).

Pipeline
--------
1.  Load the point air-temperature observations (``Temperature.geojson``) and the
    census block-group polygons (``block.geojson``) from
    ``benchmark/datasets/UrbanHeat``.  Both layers are stored in the same
    projected CRS (EPSG:6610, metres), so all geometry work is done in metres.
2.  Characterise spatial autocorrelation: build the empirical semivariogram of
    the 139 temperature samples, fit a theoretical variogram model
    (spherical / exponential / gaussian) by weighted least squares and pick the
    best fitting model.  A leave-one-out cross validation reports the
    interpolation accuracy (RMSE / MAE / bias / R^2).
3.  Ordinary Kriging predicts a continuous urban temperature surface over a
    regular ~150 m grid covering the city, together with the kriging variance
    (a measure of how well each location is constrained by the samples).
4.  Zonal statistics: every census block group receives the mean of the
    interpolated temperature surface across the grid cells that fall inside it
    -> the choropleth attribute.
5.  The demographic layer (total population, population over 65, over-65
    density) is joined in order to (a) map the elderly share, (b) hatch the
    densest elderly block groups, (c) rank "elderly heat vulnerability"
    hotspots and (d) show a bivariate scatter of block-group temperature vs.
    elderly share with population-weighted exposure statistics.  Note that the
    bundled ``Block_Groups_Over65Density`` field is proportional to the 65+
    *share* (share x 1e6) and therefore redundant with the choropleth colour;
    the script derives a true density (residents aged 65+ per km2) from the
    population count and the polygon area instead.
6.  The final figure is saved to ``pred_results/interpolated_urban_heat.png``.

Only numpy / scipy / matplotlib are required -- the Kriging solver, the GeoJSON
polygon handling and the zonal statistics are implemented here directly, so the
script runs in a bare scientific Python environment.

Usage
-----
    python pred_UrbanHeat.py [--out pred_results/interpolated_urban_heat.png]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Tuple

import numpy as np

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PatchCollection
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, PathPatch
from matplotlib.path import Path
from scipy.optimize import least_squares
from scipy.spatial import ConvexHull
from scipy.spatial.distance import cdist
from scipy.stats import linregress

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "benchmark", "datasets", "UrbanHeat")
TEMP_FILE = os.path.join(DATA_DIR, "Temperature.geojson")
BLOCK_FILE = os.path.join(DATA_DIR, "block.geojson")
DEFAULT_OUT = os.path.join(HERE, "pred_results", "interpolated_urban_heat.png")

GRID_CELL_SIZE = 150.0        # metres -> resolution of the kriging surface
N_LAGS = 14                   # number of empirical variogram bins
MAX_LAG_FRACTION = 0.65       # use pair distances up to 65 % of the max distance
VARIOGRAM_MODELS = ("spherical", "exponential", "gaussian")


# --------------------------------------------------------------------------- #
# 1. Data loading
# --------------------------------------------------------------------------- #
def load_geojson(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


@dataclass
class TemperatureData:
    """Point temperature observations."""

    coords: np.ndarray                  # (n, 2) projected x, y  [metres]
    values: np.ndarray                  # (n,)   temperature       [deg F]
    lat: np.ndarray                     # (n,)   latitude          [deg]
    lon: np.ndarray                     # (n,)   longitude         [deg]
    ids: List[str]                      # station ids


@dataclass
class BlockGroup:
    """One census block group with its geometry and demographic attributes."""

    oid: int
    polygons: List[List[np.ndarray]]    # [polygon][ring] -> (m, 2) array
    path: Path                          # compound matplotlib path (holes aware)
    total_pop: float
    pop_over_65: float
    over65_density: float
    area: float
    centroid: np.ndarray = field(default_factory=lambda: np.zeros(2))

    @property
    def over65_share(self) -> float:
        return self.pop_over_65 / self.total_pop if self.total_pop > 0 else 0.0


def load_temperature(path: str) -> TemperatureData:
    fc = load_geojson(path)
    coords, values, lat, lon, ids = [], [], [], [], []
    for feat in fc["features"]:
        geom = feat["geometry"]
        if geom["type"] != "Point":
            continue
        props = feat["properties"]
        coords.append(geom["coordinates"][:2])
        values.append(props["TemperatureF"])
        lat.append(props["LATITUDE"])
        lon.append(props["LONGITUDE"])
        ids.append(str(props.get("SID", props.get("OBJECTID"))))
    return TemperatureData(
        coords=np.asarray(coords, dtype=float),
        values=np.asarray(values, dtype=float),
        lat=np.asarray(lat, dtype=float),
        lon=np.asarray(lon, dtype=float),
        ids=ids,
    )


def signed_area(ring: np.ndarray) -> float:
    x, y = ring[:, 0], ring[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def ring_to_path(ring: np.ndarray, ccw: bool) -> Path:
    """Convert one closed GeoJSON ring into a matplotlib Path, fixing orientation."""
    verts = np.asarray(ring, dtype=float)[:, :2]
    if not np.allclose(verts[0], verts[-1]):
        verts = np.vstack([verts, verts[:1]])
    # enforce orientation so that holes are punched out with the nonzero rule
    if (signed_area(verts) > 0.0) != ccw:
        verts = verts[::-1]
    codes = np.full(len(verts), Path.LINETO, dtype=np.uint8)
    codes[0] = Path.MOVETO
    codes[-1] = Path.CLOSEPOLY
    return Path(verts, codes)


def _iter_polygons(geom: dict) -> List[List[np.ndarray]]:
    if geom["type"] == "Polygon":
        return [[np.asarray(r, dtype=float) for r in geom["coordinates"]]]
    if geom["type"] == "MultiPolygon":
        return [
            [np.asarray(r, dtype=float) for r in polygon]
            for polygon in geom["coordinates"]
        ]
    return []


def load_block_groups(path: str) -> List[BlockGroup]:
    fc = load_geojson(path)
    blocks: List[BlockGroup] = []
    for feat in fc["features"]:
        props = feat["properties"]
        polygons = _iter_polygons(feat["geometry"])
        if not polygons:
            continue
        sub_paths = []
        for polygon in polygons:
            for k, ring in enumerate(polygon):
                sub_paths.append(ring_to_path(ring, ccw=(k == 0)))
        compound = Path.make_compound_path(*sub_paths)

        outer = np.vstack([p[0] for p in polygons])
        blocks.append(
            BlockGroup(
                oid=int(props.get("OBJECTID", len(blocks) + 1)),
                polygons=polygons,
                path=compound,
                total_pop=float(props.get("Block_Groups_TOTPOP10", 0.0) or 0.0),
                pop_over_65=float(props.get("Block_Groups_PopOver65", 0.0) or 0.0),
                over65_density=float(props.get("Block_Groups_Over65Density", 0.0) or 0.0),
                area=float(props.get("Shape_Area", 0.0) or 0.0),
                centroid=np.array([outer[:, 0].mean(), outer[:, 1].mean()]),
            )
        )
    return blocks


# --------------------------------------------------------------------------- #
# 2. Variogram modelling
# --------------------------------------------------------------------------- #
def gamma_model(h: np.ndarray, params: Sequence[float], kind: str) -> np.ndarray:
    """Theoretical semivariogram gamma(h); gamma(0) = 0 (exact interpolator)."""
    nugget, psill, rng = (float(p) for p in params)
    h = np.asarray(h, dtype=float)
    hr = h / max(rng, 1e-12)
    if kind == "spherical":
        a = np.minimum(hr, 1.0)
        g = nugget + psill * (1.5 * a - 0.5 * a ** 3)
    elif kind == "exponential":
        g = nugget + psill * (1.0 - np.exp(-3.0 * hr))          # 3h/a -> practical range a
    elif kind == "gaussian":
        g = nugget + psill * (1.0 - np.exp(-3.0 * hr ** 2))
    else:  # pragma: no cover
        raise ValueError(f"unknown variogram model: {kind}")
    return np.where(h <= 0.0, 0.0, g)


def empirical_variogram(
    coords: np.ndarray, values: np.ndarray, n_lags: int = N_LAGS,
    max_frac: float = MAX_LAG_FRACTION, min_pairs: int = 8,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Classical (Matheron) empirical semivariogram over equal-width lag bins."""
    d = cdist(coords, coords)
    iu = np.triu_indices(len(coords), k=1)
    dist = d[iu]
    semivar = 0.5 * (values[:, None] - values[None, :]) ** 2
    semivar = semivar[iu]

    edges = np.linspace(0.0, dist.max() * max_frac, n_lags + 1)
    lags, gammas, counts = [], [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = (dist >= lo) & (dist < hi)
        n = int(sel.sum())
        if n < min_pairs:
            continue
        lags.append(dist[sel].mean())
        gammas.append(semivar[sel].mean())
        counts.append(n)
    return np.asarray(lags), np.asarray(gammas), np.asarray(counts, dtype=float)


def fit_variogram(
    lags: np.ndarray, gammas: np.ndarray, counts: np.ndarray, variance: float,
    kind: str,
) -> Tuple[np.ndarray, float]:
    """Weighted least-squares fit of (nugget, partial sill, range)."""
    weights = counts / counts.sum()
    sqrt_w = np.sqrt(weights)

    def residuals(p: np.ndarray) -> np.ndarray:
        return sqrt_w * (gamma_model(lags, p, kind) - gammas)

    lb = np.array([0.0, 1e-8, max(lags.min() * 0.5, 1.0)])
    ub = np.array([2.0 * variance, 5.0 * variance, 3.0 * lags.max()])

    best = None
    for sill0 in (variance, 0.65 * variance, 1.4 * variance):
        for rng0 in (0.25, 0.5, 0.9):
            x0 = np.array([0.05 * sill0, 0.95 * sill0, rng0 * lags.max()])
            x0 = np.clip(x0, lb + 1e-9, ub - 1e-9)
            try:
                sol = least_squares(residuals, x0, bounds=(lb, ub), max_nfev=8000)
            except Exception:                                    # pragma: no cover
                continue
            if best is None or sol.cost < best.cost:
                best = sol
    if best is None:                                             # pragma: no cover
        params = np.array([0.05 * variance, 0.95 * variance, lags.max()])
        rmse = float(np.sqrt(np.mean(residuals(params) ** 2)))
        return params, rmse
    rmse = float(np.sqrt(np.mean(best.fun ** 2)))
    return best.x, rmse


# --------------------------------------------------------------------------- #
# 3. Ordinary Kriging
# --------------------------------------------------------------------------- #
def kriging_matrix(coords: np.ndarray, params: Sequence[float], kind: str) -> np.ndarray:
    """Augmented ordinary-kriging matrix [[Gamma, 1], [1^T, 0]]."""
    n = len(coords)
    gamma = gamma_model(cdist(coords, coords), params, kind)
    A = np.empty((n + 1, n + 1), dtype=float)
    A[:n, :n] = gamma
    A[:n, n] = 1.0
    A[n, :n] = 1.0
    A[n, n] = 0.0
    return A


def invert_kriging_matrix(A: np.ndarray) -> np.ndarray:
    """Invert the OK matrix, adding a tiny ridge if it is near singular."""
    n = A.shape[0] - 1
    cond = np.linalg.cond(A)
    if not np.isfinite(cond) or cond > 1e12:
        A = A.copy()
        A[np.arange(n), np.arange(n)] += 1e-8 * np.nanmax(np.abs(A))
    try:
        return np.linalg.inv(A)
    except np.linalg.LinAlgError:                                # pragma: no cover
        return np.linalg.pinv(A)


def ordinary_kriging_predict(
    sample_coords: np.ndarray, sample_values: np.ndarray, targets: np.ndarray,
    params: Sequence[float], kind: str, A_inv: np.ndarray | None = None,
    chunk: int = 20000,
) -> Tuple[np.ndarray, np.ndarray]:
    """Ordinary Kriging predictions and kriging variances at ``targets``."""
    n = len(sample_coords)
    if A_inv is None:
        A_inv = invert_kriging_matrix(kriging_matrix(sample_coords, params, kind))

    preds = np.empty(len(targets), dtype=float)
    variances = np.empty(len(targets), dtype=float)
    for start in range(0, len(targets), chunk):
        block = targets[start:start + chunk]
        # b = [gamma(x_i, x_0), 1]            -> shape (m, n + 1)
        b = np.empty((len(block), n + 1), dtype=float)
        b[:, :n] = gamma_model(cdist(block, sample_coords), params, kind)
        b[:, n] = 1.0
        lam = b @ A_inv.T                                     # lambda^T = b^T A^{-1}
        preds[start:start + chunk] = lam[:, :n] @ sample_values
        variances[start:start + chunk] = np.einsum("ij,ij->i", lam, b)
    return preds, variances


def leave_one_out_cv(
    coords: np.ndarray, values: np.ndarray, params: Sequence[float], kind: str
) -> Dict[str, float]:
    """Leave-one-out cross validation of the kriging model."""
    n = len(coords)
    preds = np.empty(n, dtype=float)
    for i in range(n):
        keep = np.ones(n, dtype=bool)
        keep[i] = False
        A_inv = invert_kriging_matrix(kriging_matrix(coords[keep], params, kind))
        b = np.append(gamma_model(cdist(coords[i:i + 1], coords[keep])[0], params, kind), 1.0)
        lam = A_inv @ b
        preds[i] = lam[:-1] @ values[keep]
    err = preds - values
    ss_res = float(np.sum(err ** 2))
    ss_tot = float(np.sum((values - values.mean()) ** 2))
    return {
        "rmse": float(np.sqrt(np.mean(err ** 2))),
        "mae": float(np.mean(np.abs(err))),
        "bias": float(np.mean(err)),
        "r2": 1.0 - ss_res / ss_tot,
        "max_abs_err": float(np.max(np.abs(err))),
        "preds": preds,
    }


# --------------------------------------------------------------------------- #
# 4. Zonal statistics (interpolated surface -> census block groups)
# --------------------------------------------------------------------------- #
def block_bounds(blk: BlockGroup) -> Tuple[float, float, float, float]:
    """Axis-aligned bounding box (xmin, ymin, xmax, ymax) from the ring vertices."""
    v = blk.path.vertices
    return (float(v[:, 0].min()), float(v[:, 1].min()),
            float(v[:, 0].max()), float(v[:, 1].max()))


def rasterize_block_ids(
    blocks: Sequence[BlockGroup], X: np.ndarray, Y: np.ndarray
) -> np.ndarray:
    """Assign each grid node the index of the block group containing it (-1 = none)."""
    ids = np.full(X.shape, -1, dtype=np.int32)
    for i, blk in enumerate(blocks):
        xmin, ymin, xmax, ymax = block_bounds(blk)
        cand = (X >= xmin) & (X <= xmax) & (Y >= ymin) & (Y <= ymax)
        if not cand.any():
            continue
        rows, cols = np.nonzero(cand)
        pts = np.column_stack([X[rows, cols], Y[rows, cols]])
        inside = blk.path.contains_points(pts, radius=1e-9)
        free = ids[rows, cols] == -1
        sel = inside & free
        if sel.any():
            ids[rows[sel], cols[sel]] = i
    return ids


def zonal_statistics(
    blocks: Sequence[BlockGroup], ids: np.ndarray, surface: np.ndarray,
    variances: np.ndarray, sample_coords: np.ndarray, sample_values: np.ndarray,
    params: Sequence[float], kind: str, A_inv: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Mean interpolated temperature, mean kriging variance and coverage per block."""
    n = len(blocks)
    mean_t = np.full(n, np.nan)
    mean_v = np.full(n, np.nan)
    coverage = np.zeros(n, dtype=float)
    cell_area = GRID_CELL_SIZE ** 2

    flat_ids = ids.ravel()
    flat_surf = surface.ravel()
    flat_var = variances.ravel()
    for i, blk in enumerate(blocks):
        sel = flat_ids == i
        cells = int(sel.sum())
        if cells > 0:
            mean_t[i] = float(flat_surf[sel].mean())
            mean_v[i] = float(np.sqrt(np.maximum(flat_var[sel], 0.0)).mean())
            coverage[i] = min(1.0, cells * cell_area / blk.area) if blk.area > 0 else 1.0

    # blocks too small to contain a 150 m grid node -> sample the surface at
    # local representative points instead
    missing = np.where(~np.isfinite(mean_t))[0]
    if len(missing):
        rep_pts, owner = [], []
        for i in missing:
            blk = blocks[i]
            cand = [blk.centroid]
            for polygon in blk.polygons:
                cand.append(polygon[0][:, :2].mean(axis=0))
                cand.extend(polygon[0][: min(8, len(polygon[0])), :2])
            cand = np.asarray(cand, dtype=float)
            rep_pts.append(cand)
            owner.extend([i] * len(cand))
        rep_pts = np.vstack(rep_pts)
        owner = np.asarray(owner)
        preds, pvars = ordinary_kriging_predict(
            sample_coords, sample_values, rep_pts, params, kind, A_inv
        )
        for i in missing:
            sel = owner == i
            mean_t[i] = float(preds[sel].mean())
            mean_v[i] = float(np.sqrt(np.maximum(pvars[sel], 0.0)).mean())
            coverage[i] = 0.0
    return mean_t, mean_v, coverage, np.asarray(missing)


# --------------------------------------------------------------------------- #
# 5. Figure
# --------------------------------------------------------------------------- #
def make_figure(
    blocks: Sequence[BlockGroup], temp: TemperatureData, X: np.ndarray, Y: np.ndarray,
    surface_masked: np.ndarray, block_temp: np.ndarray, block_var: np.ndarray,
    block_cov: np.ndarray, variogram: Dict[str, object], cv: Dict[str, float],
    hotspots: np.ndarray, out_path: str, hull_frac: float = float("nan"),
) -> None:
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 10.5,
        "axes.titlesize": 13,
        "axes.titleweight": "bold",
        "hatch.linewidth": 0.8,
    })

    # ---------------- derived demographic fields ---------------- #
    elder_share = np.array([b.over65_share for b in blocks]) * 100.0     # percent
    pop65 = np.array([b.pop_over_65 for b in blocks])
    totpop = np.array([b.total_pop for b in blocks])
    # The bundled Block_Groups_Over65Density attribute is proportional to the
    # 65+ *share* (share x 1e6), i.e. redundant with the choropleth colour, so a
    # true spatial density is derived from the population and the polygon area.
    elder_density = np.array([
        b.pop_over_65 / (b.area / 1e6) if b.area > 0 else np.nan for b in blocks
    ])
    mean_sd = float(np.nanmean(block_var))
    pop_w = float(np.sum(pop65 * block_temp) / np.sum(pop65))
    un_w = float(np.mean(block_temp))

    temp_cmap = plt.get_cmap("YlOrRd")
    elder_cmap = LinearSegmentedColormap.from_list(
        "elder", ["#f7f4fb", "#c9b8e8", "#8e6ec8", "#5b3fa0", "#2d1a5e"]
    )
    vmin, vmax = np.nanmin(block_temp), np.nanmax(block_temp)
    norm_t = Normalize(vmin=vmin, vmax=vmax)
    evmin, evmax = float(np.nanmin(elder_share)), float(np.nanmax(elder_share))
    norm_e = Normalize(vmin=0.0, vmax=evmax)

    # one PathPatch per block group (compound paths keep holes intact)
    patches = [PathPatch(b.path) for b in blocks]

    fig = plt.figure(figsize=(21.5, 13.8), facecolor="white")
    outer = fig.add_gridspec(
        2, 2, width_ratios=[1.30, 1.0], height_ratios=[1.12, 0.88],
        left=0.025, right=0.975, top=0.868, bottom=0.045,
        wspace=0.10, hspace=0.17,
    )
    ax_main = fig.add_subplot(outer[:, 0])
    ax_eld = fig.add_subplot(outer[0, 1])
    bottom = outer[1, 1].subgridspec(1, 2, width_ratios=[1.15, 1.0], wspace=0.32)
    ax_sc = fig.add_subplot(bottom[0, 0])
    ax_vg = fig.add_subplot(bottom[0, 1])

    xmin, xmax = X.min(), X.max()
    ymin, ymax = Y.min(), Y.max()
    pad_x, pad_y = 0.02 * (xmax - xmin), 0.02 * (ymax - ymin)

    def style_map(ax: plt.Axes) -> None:
        ax.set_xlim(xmin - pad_x, xmax + pad_x)
        ax.set_ylim(ymin - pad_y, ymax + pad_y)
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_color("#9a9a9a")
            spine.set_linewidth(0.8)
        ax.set_facecolor("#f6f6f4")

    # ======================= A. main choropleth map ======================= #
    pc = PatchCollection(patches, cmap=temp_cmap, norm=norm_t,
                         edgecolor="white", linewidth=0.45, zorder=2)
    pc.set_array(block_temp)
    ax_main.add_collection(pc)
    style_map(ax_main)

    levels = np.linspace(np.nanmin(surface_masked), np.nanmax(surface_masked), 13)
    cs = ax_main.contour(X, Y, surface_masked, levels=levels, colors="#40231a",
                         linewidths=0.5, alpha=0.32, zorder=3)
    try:
        ax_main.clabel(cs, levels=levels[2:-1:3], fmt="%.0f°F", fontsize=7,
                       inline=True, inline_spacing=3)
    except Exception:                                            # pragma: no cover
        pass

    ax_main.scatter(
        temp.coords[:, 0], temp.coords[:, 1], c=temp.values, cmap=temp_cmap,
        norm=norm_t, s=27, edgecolor="black", linewidth=0.55, zorder=6,
        label=f"Temperature sample (n={len(temp.values)})",
    )

    # hottest block-group label + kriging-variance note
    hottest = int(np.nanargmax(block_temp))
    coolest = int(np.nanargmin(block_temp))
    for idx, tag, dy in ((hottest, "hottest", 1), (coolest, "coolest", -1)):
        cx, cy = blocks[idx].centroid
        ax_main.annotate(
            f"{tag}: {block_temp[idx]:.1f}°F",
            xy=(cx, cy), xytext=(cx, cy + dy * 0.055 * (ymax - ymin)),
            ha="center", fontsize=9, fontweight="bold", zorder=8,
            bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#444444",
                      lw=0.7, alpha=0.92),
            arrowprops=dict(arrowstyle="-", color="#444444", lw=0.9),
        )

    cbar = fig.colorbar(pc, ax=ax_main, fraction=0.035, pad=0.012, shrink=0.78)
    cbar.set_label("Mean interpolated surface temperature per block group (°F)",
                   fontsize=11, labelpad=9)
    cbar.ax.tick_params(labelsize=9)

    ax_main.set_title(
        "A  Ordinary-Kriging temperature surface — block-group choropleth", pad=12
    )

    vg = variogram
    stats_txt = (
        f"Kriging model: {vg['kind']}   "
        f"nugget={vg['params'][0]:.2f}  psill={vg['params'][1]:.2f}  "
        f"range={vg['params'][2] / 1000:.1f} km\n"
        f"Leave-one-out CV:  RMSE={cv['rmse']:.2f} °F   MAE={cv['mae']:.2f} °F   "
        f"bias={cv['bias']:+.2f} °F   R²={cv['r2']:.3f}\n"
        f"Block-group mean temperature: {vmin:.2f}–{vmax:.2f} °F "
        f"(spread {vmax - vmin:.2f} °F)   |   grid {X.shape[1]}×{X.shape[0]} @ "
        f"{GRID_CELL_SIZE:.0f} m\n"
        f"Mean kriging SD per block group: {mean_sd:.2f} °F   |   "
        f"{hull_frac * 100:.0f}% of the city's grid nodes lie inside the sample "
        f"convex hull (elsewhere the surface extrapolates)"
    )
    ax_main.text(
        0.012, 0.988, stats_txt, transform=ax_main.transAxes, va="top", ha="left",
        fontsize=9.2, zorder=9, linespacing=1.45,
        bbox=dict(boxstyle="round,pad=0.45", fc="white", ec="#777777", lw=0.8,
                  alpha=0.93),
    )
    ax_main.legend(
        handles=[Line2D([], [], marker="o", linestyle="none", markersize=6,
                        markerfacecolor="#e8892b", markeredgecolor="black",
                        label=f"Temperature sample (n={len(temp.values)})"),
                 Patch(facecolor="#f6f6f4", edgecolor="#b5b5b5",
                       label="outside block groups (water / no data)"),
                 Line2D([], [], color="#40231a", lw=0.8, alpha=0.55,
                        label="kriging surface contours")],
        loc="lower right", fontsize=8.6, framealpha=0.93,
    )

    # ==================== B. elderly population panel ==================== #
    pce = PatchCollection(patches, cmap=elder_cmap, norm=norm_e,
                          edgecolor="white", linewidth=0.45, zorder=2)
    pce.set_array(elder_share)
    ax_eld.add_collection(pce)
    style_map(ax_eld)

    q75 = float(np.nanpercentile(elder_density, 75))
    dense_idx = [i for i in range(len(blocks)) if elder_density[i] >= q75]
    hatch = PatchCollection([patches[i] for i in dense_idx], facecolor="none",
                            edgecolor="#0d5b53", hatch="///", linewidth=0.0,
                            alpha=1.0, zorder=5)
    ax_eld.add_collection(hatch)

    cs_e = ax_eld.contour(X, Y, surface_masked, levels=levels[1:-1], colors="#b3121f",
                          linewidths=0.65, alpha=0.6, zorder=4)
    try:
        ax_eld.clabel(cs_e, levels=levels[4:-1:3], fmt="%.0f°F", fontsize=6.5,
                      inline=True, inline_spacing=3)
    except Exception:                                            # pragma: no cover
        pass

    # outline the ten most vulnerable block groups
    for rank, i in enumerate(hotspots[:10]):
        ax_eld.add_patch(PathPatch(blocks[i].path, facecolor="none",
                                   edgecolor="#101010" if rank < 3 else "#3a3a3a",
                                   linewidth=1.25 if rank < 3 else 0.65, zorder=7))
        if rank < 3:  # pin the three most vulnerable block groups
            cx, cy = blocks[i].centroid
            ax_eld.plot([cx], [cy], marker="o", ms=3.6, mfc="#ffd400",
                        mec="#101010", mew=0.7, zorder=8)
            ax_eld.annotate(f"BG {blocks[i].oid}", (cx, cy),
                            textcoords="offset points", xytext=(5, 5),
                            fontsize=7.4, fontweight="bold", color="#101010",
                            zorder=9,
                            bbox=dict(boxstyle="round,pad=0.15", fc="white",
                                      ec="none", alpha=0.75))

    top = hotspots[0]
    ax_eld.text(
        0.012, 0.018,
        f"65+ residents: {int(pop65.sum()):,} of {int(totpop.sum()):,} "
        f"({100 * pop65.sum() / totpop.sum():.1f}%)\n"
        f"65+-weighted mean temperature: {pop_w:.2f} °F "
        f"(unweighted {un_w:.2f} °F)\n"
        f"most vulnerable block group BG {blocks[top].oid}: "
        f"{block_temp[top]:.1f} °F and {elder_share[top]:.1f}% aged 65+",
        transform=ax_eld.transAxes, fontsize=8.1, va="bottom", ha="left",
        linespacing=1.4, zorder=9,
        bbox=dict(boxstyle="round,pad=0.4", fc="white", ec="#777777", lw=0.8,
                  alpha=0.93),
    )

    cbar_e = fig.colorbar(pce, ax=ax_eld, fraction=0.038, pad=0.012, shrink=0.85)
    cbar_e.set_label("Population aged 65+ (% of block-group population)",
                     fontsize=10, labelpad=8)
    cbar_e.ax.tick_params(labelsize=9)
    ax_eld.set_title(
        "B  Elderly residents (65+) by block group\n"
        "colour = 65+ share (%)   hatch = top-quartile 65+ density\n"
        "red contours = kriging heat surface   black = top-10 hotspots",
        pad=8, fontsize=9.6,
    )

    # =================== C. temperature vs elderly share =================== #
    sizes = 18 + 190 * (pop65 / max(pop65.max(), 1.0))
    sc = ax_sc.scatter(block_temp, elder_share, s=sizes, c=elder_share,
                       cmap=elder_cmap, norm=norm_e, edgecolor="#3d3d3d",
                       linewidth=0.5, alpha=0.9, zorder=3)
    reg = linregress(block_temp, elder_share)
    xs = np.linspace(vmin, vmax, 50)
    ax_sc.plot(xs, reg.intercept + reg.slope * xs, color="#b3121f", lw=1.6, zorder=4,
               label=f"OLS fit: slope={reg.slope:+.2f} %/°F, r={reg.rvalue:+.3f}, "
                     f"p={reg.pvalue:.2g}")
    ax_sc.axvline(un_w, color="#555555", ls="--", lw=1.1,
                  label=f"unweighted mean = {un_w:.2f} °F")
    ax_sc.axvline(pop_w, color="#0b6b5f", ls=":", lw=1.6,
                  label=f"65+ weighted mean = {pop_w:.2f} °F")

    # label the three hottest block groups
    for i in hotspots[:3]:
        ax_sc.annotate(f"BG {blocks[i].oid}", (block_temp[i], elder_share[i]),
                       textcoords="offset points", xytext=(6, 6), fontsize=8,
                       color="#1c1c1c")

    ax_sc.set_xlim(vmin - 0.7, vmax + 0.7)
    ax_sc.set_ylim(-4.0, float(np.nanmax(elder_share)) * 1.32)
    ax_sc.set_xlabel("Mean interpolated temperature (°F)", fontsize=10.5)
    ax_sc.set_ylabel("Population aged 65+ (%)", fontsize=10.5)
    ax_sc.set_title("C  Block groups: heat vs. elderly share", fontsize=11.5)
    ax_sc.grid(alpha=0.25, lw=0.5)
    ax_sc.legend(fontsize=7.6, loc="upper left", framealpha=0.9)
    ax_sc.text(0.985, 0.03,
               "marker size ∝ population aged 65+", transform=ax_sc.transAxes,
               ha="right", va="bottom", fontsize=7.6, color="#444444", style="italic")

    # ======================= D. variogram diagnostics ======================= #
    ax_vg.scatter(vg["lags"] / 1000.0, vg["gammas"], s=np.sqrt(vg["counts"]) * 1.6,
                  c="#5b3fa0", edgecolor="white", linewidth=0.6, zorder=3,
                  label="empirical semivariance")
    hh = np.linspace(0, vg["lags"].max() * 1.05, 200)
    ax_vg.plot(hh / 1000.0, gamma_model(hh, vg["params"], vg["kind"]), color="#b3121f",
               lw=2.0, zorder=4,
               label=f"{vg['kind']} fit (nugget={vg['params'][0]:.2f}, "
                     f"sill={vg['params'][0] + vg['params'][1]:.2f}, "
                     f"range={vg['params'][2] / 1000:.1f} km)")
    for kind, rmse in vg["model_rmse"].items():
        if kind != vg["kind"]:
            ax_vg.plot(hh / 1000.0, gamma_model(hh, vg["all_params"][kind], kind),
                       color="#9a9a9a", lw=0.9, ls="--", alpha=0.75,
                       label=f"{kind} (WLS RMSE {rmse:.2f})")
    ax_vg.set_xlabel("Lag distance (km)", fontsize=10)
    ax_vg.set_ylabel("Semivariance (°F²)", fontsize=10)
    ax_vg.set_title("D  Semivariogram model selection", fontsize=11.5)
    ax_vg.grid(alpha=0.25, lw=0.5)
    ax_vg.legend(fontsize=7.4, loc="lower right", framealpha=0.9)
    ax_vg.text(0.03, 0.96,
               f"LOO RMSE = {cv['rmse']:.2f} °F\nLOO R²  = {cv['r2']:.3f}\n"
               f"(point markers ∝ pair count)",
               transform=ax_vg.transAxes, va="top", fontsize=8.4,
               bbox=dict(boxstyle="round,pad=0.35", fc="white", ec="#aaaaaa", lw=0.7))

    # ============================== titles ============================== #
    fig.suptitle(
        "Urban Heat Island Analysis — Kriging interpolation of point air "
        "temperature, block-group choropleth and elderly population overlay",
        fontsize=17.0, fontweight="bold", y=0.975,
    )
    fig.text(
        0.5, 0.936,
        f"Dataset: UrbanHeat | {len(temp.values)} temperature stations | "
        f"{len(blocks)} census block groups (EPSG:6610) | "
        f"interpolated surface {np.nanmin(surface_masked):.1f}–"
        f"{np.nanmax(surface_masked):.1f} °F | "
        f"population aged 65+: {int(pop65.sum()):,} of {int(totpop.sum()):,} residents "
        f"({100 * pop65.sum() / totpop.sum():.1f}%)",
        ha="center", fontsize=11, color="#3b3b3b",
    )

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    fig.savefig(out_path, dpi=200, facecolor="white")
    plt.close(fig)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=DEFAULT_OUT, help="output PNG path")
    args = parser.parse_args()

    # keep console output printable on legacy (non-UTF-8) terminals
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                                            # pragma: no cover
        pass

    print("[1/7] loading data ...")
    temp = load_temperature(TEMP_FILE)
    blocks = load_block_groups(BLOCK_FILE)
    print(f"      {len(temp.values)} temperature samples, {len(blocks)} block groups")
    print(f"      temperature: {temp.values.min():.2f}-{temp.values.max():.2f} deg F "
          f"(mean {temp.values.mean():.2f} deg F)")

    print("[2/7] building empirical semivariogram ...")
    lags, gammas, counts = empirical_variogram(temp.coords, temp.values)
    variance = float(np.var(temp.values))
    print(f"      {len(lags)} lag bins, sample variance {variance:.3f} degF^2")

    print("[3/7] fitting theoretical variogram models (WLS) ...")
    fits: Dict[str, Tuple[np.ndarray, float]] = {}
    for kind in VARIOGRAM_MODELS:
        params, rmse = fit_variogram(lags, gammas, counts, variance, kind)
        fits[kind] = (params, rmse)
        print(f"      {kind:<12s} nugget={params[0]:7.3f}  psill={params[1]:7.3f}  "
              f"range={params[2] / 1000:6.2f} km   WLS RMSE={rmse:6.3f}")
    best_kind = min(fits, key=lambda k: fits[k][1])
    best_params = fits[best_kind][0]
    print(f"      -> selected model: {best_kind}")

    print("[4/7] leave-one-out cross validation ...")
    cv = leave_one_out_cv(temp.coords, temp.values, best_params, best_kind)
    print(f"      RMSE={cv['rmse']:.3f} deg F  MAE={cv['mae']:.3f} deg F  "
          f"bias={cv['bias']:+.3f} deg F  R^2={cv['r2']:.3f}  "
          f"max|err|={cv['max_abs_err']:.3f} deg F")

    print("[5/7] predicting the kriging surface ...")
    all_xy = np.vstack([p for b in blocks for poly in b.polygons for p in poly])
    xmin, ymin = all_xy.min(axis=0) - 300.0
    xmax, ymax = all_xy.max(axis=0) + 300.0
    nx = int(np.ceil((xmax - xmin) / GRID_CELL_SIZE))
    ny = int(np.ceil((ymax - ymin) / GRID_CELL_SIZE))
    xs = xmin + (np.arange(nx) + 0.5) * (xmax - xmin) / nx
    ys = ymin + (np.arange(ny) + 0.5) * (ymax - ymin) / ny
    X, Y = np.meshgrid(xs, ys)

    A_inv = invert_kriging_matrix(kriging_matrix(temp.coords, best_params, best_kind))
    preds, variances = ordinary_kriging_predict(
        temp.coords, temp.values, np.column_stack([X.ravel(), Y.ravel()]),
        best_params, best_kind, A_inv=A_inv,
    )
    grid = preds.reshape(X.shape)
    var_grid = variances.reshape(X.shape)
    print(f"      grid {ny}x{nx} ({nx * ny:,} nodes) -> surface "
          f"{grid.min():.2f}-{grid.max():.2f} deg F, mean {grid.mean():.2f} deg F")

    print("[6/7] zonal statistics over census block groups ...")
    block_ids = rasterize_block_ids(blocks, X, Y)
    inside = block_ids >= 0
    surface_masked = np.where(inside, grid, np.nan)
    covered = float(np.mean(inside))
    hull = ConvexHull(temp.coords)
    hull_path = Path(np.vstack([temp.coords[hull.vertices], temp.coords[hull.vertices][:1]]))
    pts_in = np.column_stack([X[inside], Y[inside]])
    hull_share = (float(hull_path.contains_points(pts_in).mean())
                  if len(pts_in) else float("nan"))
    print(f"      {covered * 100:.1f}% of grid nodes inside the city's block groups; "
          f"{hull_share * 100:.1f}% of them within the sample convex hull")

    block_temp, block_var, block_cov, missing = zonal_statistics(
        blocks, block_ids, grid, var_grid, temp.coords, temp.values,
        best_params, best_kind, A_inv,
    )
    block_temp = np.asarray(block_temp, dtype=float)
    n_fallback = len(missing)
    print(f"      block-group mean temperature: {np.nanmin(block_temp):.2f}-"
          f"{np.nanmax(block_temp):.2f} deg F (median {np.nanmedian(block_temp):.2f} deg F)")
    print(f"      blocks too small for a grid node, sampled at representative "
          f"points: {n_fallback}")

    # elderly-heat vulnerability ranking
    elder_share = np.array([b.over65_share for b in blocks]) * 100.0
    pop65 = np.array([b.pop_over_65 for b in blocks])
    totpop = np.array([b.total_pop for b in blocks])
    z = lambda a: (a - np.nanmean(a)) / (np.nanstd(a) or 1.0)
    vuln = z(block_temp) + z(elder_share)
    hotspots = np.argsort(-vuln)
    pop_weighted = float(np.sum(pop65 * block_temp) / np.sum(pop65))
    print(f"      unweighted mean block-group temperature {np.nanmean(block_temp):.3f} deg F; "
          f"population-65+-weighted {pop_weighted:.3f} deg F")

    reg = linregress(block_temp, elder_share)
    print(f"      temperature vs elderly share: r={reg.rvalue:+.3f}, "
          f"p={reg.pvalue:.3g}, slope={reg.slope:+.3f} %/deg F")

    print("      top elderly-heat vulnerability hotspots "
          "(z(temp) + z(% aged 65+)):")
    print("        rank  BG_OBJECTID  mean_temp_F  elder_%   pop65+   total_pop")
    for rank, i in enumerate(hotspots[:10], start=1):
        print(f"        {rank:>4}  {blocks[i].oid:>11}  {block_temp[i]:>10.2f}  "
              f"{elder_share[i]:>7.2f}  {int(pop65[i]):>6}  {int(totpop[i]):>9}")

    print("[7/7] rendering figure ...")
    variogram_info = {
        "kind": best_kind,
        "params": best_params,
        "lags": lags,
        "gammas": gammas,
        "counts": counts,
        "model_rmse": {k: v[1] for k, v in fits.items()},
        "all_params": {k: v[0] for k, v in fits.items()},
    }
    make_figure(
        blocks=blocks, temp=temp, X=X, Y=Y, surface_masked=surface_masked,
        block_temp=block_temp, block_var=block_var, block_cov=block_cov,
        variogram=variogram_info, cv=cv, hotspots=hotspots, out_path=args.out,
        hull_frac=hull_share,
    )
    print(f"      saved -> {args.out}")
    print("done.")


if __name__ == "__main__":
    main()
