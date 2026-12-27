#!/usr/bin/env python3
"""
Spatial modelling of water quality: geostatistical interpolation of dissolved
oxygen (DO) across the Chesapeake Bay.

Workflow
--------
1.  Load the point water-quality samples (DissolvedO2.geojson) and the study
    area outline (Bay.geojson).  Both layers are stored in UTM zone 18N
    (EPSG:32618), i.e. metric projected coordinates.
2.  Clean the samples and aggregate the many repeated casts at each monitoring
    station into one value per station (near-surface DO, depth <= 1 m).
    This yields one observation per spatial location, which is what the
    geostatistical model assumes.
3.  Describe the spatial structure with an empirical semi-variogram and fit a
    parametric variogram model (exponential / spherical, weighted least
    squares).
4.  Interpolate the station values onto a regular grid covering the bay with
    *ordinary Kriging* implemented from scratch (semivariogram formulation,
    solved through the augmented Kriging system), and obtain the Kriging
    prediction standard deviation as an uncertainty surface.
5.  Validate with leave-one-out cross-validation (Kriging vs. IDW) and render
    the interpolated surface to
    ``pred_results/interploated_water_quality.png``.

Only numpy / scipy / pandas / matplotlib are used (no geopandas, shapely or
pykrige dependency), so the script is fully standalone.
"""

from __future__ import annotations

import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import BoundaryNorm, Normalize
from matplotlib.collections import LineCollection
from scipy.optimize import least_squares
from scipy.spatial.distance import cdist, pdist, squareform

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
DATA_DIR = os.path.join("benchmark", "datasets", "WaterQuality")
DO_FILE = os.path.join(DATA_DIR, "DissolvedO2.geojson")
BAY_FILE = os.path.join(DATA_DIR, "Bay.geojson")

OUT_DIR = "pred_results"
OUT_PNG = os.path.join(OUT_DIR, "interploated_water_quality.png")

SURFACE_MAX_DEPTH = 1.0  # metres; "near-surface" layer used for the aggregation
GRID_STEP = 950.0  # metres; resolution of the interpolation grid
N_VARIOGRAM_BINS = 18
MIN_VALID_DO, MAX_VALID_DO = 0.0, 25.0  # mg/L, simple quality screen
RANDOM_STATE = 0


# --------------------------------------------------------------------------- #
# 1. Data I/O
# --------------------------------------------------------------------------- #
def load_sample_points(path: str) -> pd.DataFrame:
    """Read the GeoJSON point layer into a tidy DataFrame."""
    with open(path, "r", encoding="utf-8") as fh:
        gj = json.load(fh)

    records = []
    for feature in gj["features"]:
        props = feature["properties"]
        geom = feature["geometry"]
        if geom is None or geom["type"] != "Point":
            continue
        x, y = geom["coordinates"][:2]
        records.append(
            {
                "station": props.get("Station"),
                "depth": props.get("Depth"),
                "layer": props.get("Layer"),
                "parameter": props.get("Parameter"),
                "value": props.get("MeasureValue"),
                "unit": props.get("Unit"),
                "sample_date_ms": props.get("SampleDate"),
                "lat": props.get("Latitude"),
                "lon": props.get("Longitude"),
                "x": float(x),
                "y": float(y),
            }
        )

    df = pd.DataFrame(records)
    crs = gj.get("crs", {}).get("properties", {}).get("name", "unknown")
    print(f"[1] Loaded {len(df):,} point samples from {os.path.basename(path)} (CRS: {crs})")
    return df


def load_polygon_rings(path: str) -> list[np.ndarray]:
    """Return the list of closed rings (Nx2 arrays) of a (Multi)Polygon layer."""
    with open(path, "r", encoding="utf-8") as fh:
        gj = json.load(fh)

    rings: list[np.ndarray] = []
    for feature in gj["features"]:
        geom = feature.get("geometry")
        if geom is None:
            continue
        if geom["type"] == "Polygon":
            polygons = [geom["coordinates"]]
        elif geom["type"] == "MultiPolygon":
            polygons = geom["coordinates"]
        else:  # pragma: no cover - the dataset only holds polygons
            continue
        for polygon in polygons:
            for ring in polygon:
                arr = np.asarray(ring, dtype=float)
                if not np.allclose(arr[0], arr[-1]):
                    arr = np.vstack([arr, arr[0]])
                rings.append(arr)

    print(f"[1] Loaded {len(rings)} polygon ring(s) from {os.path.basename(path)}")
    return rings


# --------------------------------------------------------------------------- #
# 2. Cleaning and station aggregation
# --------------------------------------------------------------------------- #
def clean_and_aggregate(df: pd.DataFrame) -> pd.DataFrame:
    """Screen invalid records and collapse repeated casts into station means."""
    n_raw = len(df)
    df = df.copy()

    df["depth"] = pd.to_numeric(df["depth"], errors="coerce")
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["sample_date_ms"] = pd.to_numeric(df["sample_date_ms"], errors="coerce")

    # keep only dissolved-oxygen concentration records with a usable value
    par = df["parameter"].astype(str).str.strip().str.upper()
    df = df.loc[par.eq("DO")]
    df = df.dropna(subset=["value", "x", "y"])
    df = df.loc[df["value"].between(MIN_VALID_DO, MAX_VALID_DO)]
    df = df.drop_duplicates(subset=["station", "sample_date_ms", "depth", "value"])

    # near-surface (<= 1 m) samples describe the well-mixed surface water
    surface = df.loc[df["depth"].isna() | (df["depth"] <= SURFACE_MAX_DEPTH)]
    if surface["station"].nunique() < 0.8 * df["station"].nunique():
        surface = df  # fall back to the whole water column if data are sparse

    stations = (
        surface.groupby("station")
        .agg(
            do_mg_l=("value", "mean"),
            do_std=("value", "std"),
            n_samples=("value", "size"),
            x=("x", "first"),
            y=("y", "first"),
        )
        .reset_index()
    )

    # a station may appear with two coordinates -> collapse on rounded coords
    stations["x_r"] = stations["x"].round(1)
    stations["y_r"] = stations["y"].round(1)
    stations = (
        stations.groupby(["x_r", "y_r"], as_index=False)
        .agg(
            do_mg_l=("do_mg_l", "mean"),
            n_samples=("n_samples", "sum"),
            n_station_ids=("station", "size"),
            x=("x", "mean"),
            y=("y", "mean"),
        )
        .drop(columns=["x_r", "y_r"])
    )
    stations = stations.sort_values(["y", "x"]).reset_index(drop=True)

    print(
        f"[2] {n_raw:,} raw records -> {len(surface):,} near-surface DO samples "
        f"(depth <= {SURFACE_MAX_DEPTH} m) -> {len(stations)} unique stations"
    )
    print(
        "    station-mean DO (mg/L): "
        f"min={stations['do_mg_l'].min():.2f}, "
        f"mean={stations['do_mg_l'].mean():.2f}, "
        f"max={stations['do_mg_l'].max():.2f}, "
        f"sd={stations['do_mg_l'].std(ddof=1):.2f}"
    )
    return stations


# --------------------------------------------------------------------------- #
# 3. Variogram
# --------------------------------------------------------------------------- #
def variogram_model(params: np.ndarray, kind: str):
    """Return a callable h -> semi-variance (with gamma(0) = 0)."""
    nugget, psill, rng = params

    if kind == "exponential":
        def gamma(h):
            h = np.asarray(h, dtype=float)
            g = nugget + psill * (1.0 - np.exp(-3.0 * h / rng))
            return np.where(h <= 0.0, 0.0, g)

    elif kind == "spherical":
        def gamma(h):
            h = np.asarray(h, dtype=float)
            r = np.minimum(h / rng, 1.0)
            g = nugget + psill * (1.5 * r - 0.5 * r ** 3)
            return np.where(h <= 0.0, 0.0, g)

    else:  # pragma: no cover
        raise ValueError(f"unknown variogram kind: {kind}")

    return gamma


def empirical_variogram(xy: np.ndarray, z: np.ndarray, n_bins: int, max_lag: float):
    """Binned (classical) estimator of the semi-variance."""
    d = pdist(xy)
    sv = 0.5 * pdist(z[:, None]) ** 2

    keep = d <= max_lag
    d, sv = d[keep], sv[keep]

    edges = np.linspace(0.0, max_lag, n_bins + 1)
    idx = np.clip(np.digitize(d, edges) - 1, 0, n_bins - 1)

    lags, gammas, counts = [], [], []
    for b in range(n_bins):
        sel = idx == b
        n_b = int(sel.sum())
        if n_b < 5:
            continue
        lags.append(d[sel].mean())
        gammas.append(sv[sel].mean())
        counts.append(n_b)

    return np.asarray(lags), np.asarray(gammas), np.asarray(counts, dtype=float)


def fit_variogram(xy: np.ndarray, z: np.ndarray):
    """Fit exponential and spherical models; keep the better weighted fit."""
    max_lag = 0.5 * float(pdist(xy).max())
    lags, gammas, counts = empirical_variogram(xy, z, N_VARIOGRAM_BINS, max_lag)
    var_z = float(np.var(z))

    weights = np.sqrt(counts)
    best = None
    for kind in ("exponential", "spherical"):
        def residuals(p):  # noqa: E306
            return weights * (variogram_model(p, kind)(lags) - gammas)

        x0 = np.array([max(gammas.min() * 0.5, 1e-3), max(var_z, 1e-3), max_lag / 2.0])
        lower = np.array([0.0, 1e-4, 0.05 * max_lag])
        upper = np.array([3.0 * var_z + 1e-3, 5.0 * var_z + 1e-3, 1.5 * max_lag])
        x0 = np.clip(x0, lower + 1e-6, upper - 1e-6)

        res = least_squares(residuals, x0, bounds=(lower, upper), loss="soft_l1", max_nfev=5000)
        sse = float(np.sum(res.fun ** 2))
        cand = {"kind": kind, "params": res.x, "wsse": sse, "max_lag": max_lag}
        if best is None or sse < best["wsse"]:
            best = cand

    best["lags"] = lags
    best["gammas"] = gammas
    best["counts"] = counts
    best["gamma"] = variogram_model(best["params"], best["kind"])

    nugget, psill, rng = best["params"]
    print(
        f"[3] Variogram: {best['kind']} model | nugget={nugget:.3f}, "
        f"partial sill={psill:.3f}, sill={nugget + psill:.3f}, range={rng:.1f} km "
        f"(bins used: {len(lags)}, max lag {max_lag:.1f} km)"
    )
    return best


# --------------------------------------------------------------------------- #
# 4. Ordinary Kriging (semivariogram formulation)
# --------------------------------------------------------------------------- #
def ordinary_kriging(xy: np.ndarray, z: np.ndarray, targets: np.ndarray, gamma, chunk: int = 4000):
    """Ordinary Kriging predictions and Kriging variance at `targets`.

    The augmented Kriging system

        [ Gamma  1 ] [ w ]   [ gamma_0 ]
        [ 1^T    0 ] [mu ] = [    1    ]

    is factorised once for the sample configuration; each target then only
    requires a matrix-vector product with the pre-computed inverse.
    """
    n = len(z)
    K = np.ones((n + 1, n + 1))
    K[n, n] = 0.0
    K[:n, :n] = gamma(squareform(pdist(xy)))

    try:
        K_inv = np.linalg.inv(K)
    except np.linalg.LinAlgError:  # pragma: no cover
        K_inv = np.linalg.pinv(K)

    m = len(targets)
    pred = np.empty(m)
    kvar = np.empty(m)

    for start in range(0, m, chunk):
        tgt = targets[start : start + chunk]
        g0 = gamma(cdist(tgt, xy))
        r = np.ones((len(tgt), n + 1))
        r[:, :n] = g0
        sol = r @ K_inv.T
        w, mu = sol[:, :n], sol[:, n]
        pred[start : start + len(tgt)] = w @ z
        kvar[start : start + len(tgt)] = np.einsum("ij,ij->i", w, g0) + mu

    return pred, np.maximum(kvar, 0.0)


def idw_predict(xy: np.ndarray, z: np.ndarray, targets: np.ndarray, power: float = 2.0, k: int = 8):
    """Inverse-distance-weighted interpolation (used as a baseline)."""
    d = cdist(targets, xy)
    k = min(k, d.shape[1])
    idx = np.argpartition(d, k - 1, axis=1)[:, :k]
    dk = np.take_along_axis(d, idx, axis=1)
    zk = z[idx]
    with np.errstate(divide="ignore"):
        w = 1.0 / np.maximum(dk, 1e-9) ** power
    return (w * zk).sum(axis=1) / w.sum(axis=1)


def cross_validate(xy: np.ndarray, z: np.ndarray, gamma, idw_power: float = 2.0, idw_k: int = 8):
    """Leave-one-out cross-validation for Kriging and IDW."""
    n = len(z)
    D = squareform(pdist(xy))
    G = gamma(D)

    krig_hat = np.empty(n)
    for i in range(n):
        keep = np.ones(n, dtype=bool)
        keep[i] = False
        K = np.ones((keep.sum() + 1, keep.sum() + 1))
        K[:-1, :-1] = G[np.ix_(keep, keep)]
        K[-1, -1] = 0.0
        r = np.ones(keep.sum() + 1)
        r[:-1] = G[i, keep]
        sol = np.linalg.solve(K, r)
        krig_hat[i] = sol[:-1] @ z[keep]

    idw_hat = np.empty(n)
    for i in range(n):
        keep = np.ones(n, dtype=bool)
        keep[i] = False
        d = D[i, keep]
        zk = z[keep]
        kk = min(idw_k, d.size)
        order = np.argsort(d)[:kk]
        w = 1.0 / np.maximum(d[order], 1e-9) ** idw_power
        idw_hat[i] = np.sum(w * zk[order]) / np.sum(w)

    return krig_hat, idw_hat


def score(observed: np.ndarray, predicted: np.ndarray) -> dict:
    err = predicted - observed
    sst = float(np.sum((observed - observed.mean()) ** 2))
    return {
        "rmse": float(np.sqrt(np.mean(err ** 2))),
        "mae": float(np.mean(np.abs(err))),
        "r2": 1.0 - float(np.sum(err ** 2)) / sst if sst > 0 else float("nan"),
        "bias": float(np.mean(err)),
        "corr": float(np.corrcoef(observed, predicted)[0, 1]),
    }


# --------------------------------------------------------------------------- #
# 5. Grid + polygon masking
# --------------------------------------------------------------------------- #
def polygon_mask(xs: np.ndarray, ys: np.ndarray, rings: list[np.ndarray]) -> np.ndarray:
    """Boolean mask (ny, nx) of grid centres inside the polygon (even-odd rule).

    Implemented scanline-by-scanline: for each grid row the horizontal
    intersections of all polygon edges are computed once and sorted, then the
    inside/outside parity of every grid column follows from a binary search.
    """
    ex1, ey1, ex2, ey2 = [], [], [], []
    for ring in rings:
        ex1.append(ring[:-1, 0])
        ey1.append(ring[:-1, 1])
        ex2.append(ring[1:, 0])
        ey2.append(ring[1:, 1])
    ex1, ey1, ex2, ey2 = (np.concatenate(a) for a in (ex1, ey1, ex2, ey2))

    dy = ey2 - ey1
    valid = np.abs(dy) > 1e-12
    ex1, ey1, ex2, ey2, dy = (a[valid] for a in (ex1, ey1, ex2, ey2, dy))

    mask = np.zeros((len(ys), len(xs)), dtype=bool)
    for j, y in enumerate(ys):
        cross = (ey1 > y) != (ey2 > y)
        if not cross.any():
            continue
        xint = ex1[cross] + (y - ey1[cross]) * (ex2[cross] - ex1[cross]) / dy[cross]
        xint.sort()
        n_right = xint.size - np.searchsorted(xint, xs, side="right")
        mask[j] = (n_right % 2) == 1
    return mask


# --------------------------------------------------------------------------- #
# 6. Plotting
# --------------------------------------------------------------------------- #
def plot_results(
    stations: pd.DataFrame,
    rings: list[np.ndarray],
    xs: np.ndarray,
    ys: np.ndarray,
    surf: np.ndarray,
    surf_sd: np.ndarray,
    mask: np.ndarray,
    vario: dict,
    cv: dict,
    out_png: str,
):
    """Render the interpolated surface and diagnostics to a PNG file."""
    # low DO -> warm colours, high DO -> cool colours
    cmap = plt.get_cmap("RdYlBu").copy()
    cmap.set_bad(alpha=0.0)
    cmap_sd = plt.get_cmap("magma_r").copy()
    cmap_sd.set_bad(alpha=0.0)

    lon = stations["x"].to_numpy() / 1000.0
    lat = stations["y"].to_numpy() / 1000.0
    z = stations["do_mg_l"].to_numpy()

    X, Y = np.meshgrid(xs / 1000.0, ys / 1000.0)
    surf_m = np.ma.masked_where(~mask, surf)
    sd_m = np.ma.masked_where(~mask, surf_sd)

    vmin, vmax = np.nanpercentile(surf, 1), np.nanpercentile(surf, 99)
    norm = Normalize(vmin=vmin, vmax=vmax)

    fig = plt.figure(figsize=(17.0, 11.0))
    gs = fig.add_gridspec(
        2, 3, width_ratios=[1.0, 1.0, 0.92], height_ratios=[1.0, 1.0],
        wspace=0.30, hspace=0.30,
    )
    ax_map = fig.add_subplot(gs[:, 0])
    ax_sd = fig.add_subplot(gs[:, 1])
    ax_var = fig.add_subplot(gs[0, 2])
    ax_cv = fig.add_subplot(gs[1, 2])

    # ---------------- main panel: Kriged surface ----------------
    mesh = ax_map.pcolormesh(X, Y, surf_m, cmap=cmap, norm=norm, shading="auto", rasterized=True)
    levels = np.arange(np.floor(vmin * 4) / 4, vmax + 0.25, 0.25)
    levels = levels[(levels > vmin) & (levels < vmax)]
    cs = ax_map.contour(X, Y, surf_m, levels=levels, colors="k", linewidths=0.45,
                        alpha=0.55, zorder=2)
    ax_map.clabel(cs, fmt="%.2f", fontsize=7, inline=True, inline_spacing=2)

    ax_map.scatter(lon, lat, c=z, cmap=cmap, norm=norm, s=28, linewidths=0.6,
                   edgecolors="black", zorder=3, label=f"Sampling stations (n={len(z)})")
    cb = fig.colorbar(mesh, ax=ax_map, orientation="horizontal", fraction=0.050,
                      pad=0.055, shrink=0.9, aspect=32)
    cb.set_label("Dissolved oxygen (mg/L)", fontsize=10)
    cb.ax.tick_params(labelsize=8.5)
    ax_map.set_title(
        "Ordinary Kriging of near-surface dissolved oxygen\n"
        f"(depth \u2264 {SURFACE_MAX_DEPTH:.0f} m, station means, Chesapeake Bay)",
        fontsize=12.5,
    )
    ax_map.set_xlabel("Easting (km, UTM 18N)")
    ax_map.set_ylabel("Northing (km, UTM 18N)")
    ax_map.legend(loc="lower left", fontsize=9, framealpha=0.92)

    # ---------------- second panel: Kriging standard deviation ----------------
    sd_lo = float(np.nanpercentile(surf_sd, 1))
    sd_hi = float(np.nanpercentile(surf_sd, 99))
    mesh_sd = ax_sd.pcolormesh(X, Y, sd_m, cmap=cmap_sd, vmin=sd_lo, vmax=sd_hi,
                               shading="auto", rasterized=True)
    cb_sd = fig.colorbar(mesh_sd, ax=ax_sd, orientation="horizontal", fraction=0.050,
                         pad=0.055, shrink=0.9, aspect=32)
    cb_sd.set_label("Kriging prediction std. dev. (mg/L)", fontsize=10)
    cb_sd.ax.tick_params(labelsize=8.5)
    ax_sd.set_title("Kriging uncertainty (prediction std. dev.)", fontsize=12.5)
    ax_sd.set_xlabel("Easting (km, UTM 18N)")
    ax_sd.set_ylabel("Northing (km, UTM 18N)")

    # ---------------- third panel: variogram ----------------
    nugget, psill, rng = vario["params"]
    h = np.linspace(0.0, vario["max_lag"], 400)
    ax_var.plot(h, vario["gamma"](h), color="#1f77b4", lw=2.2,
                label=f"{vario['kind']} fit\nnugget={nugget:.2f}, sill={nugget + psill:.2f}, "
                      f"range={rng:.0f} km")
    ax_var.scatter(vario["lags"], vario["gammas"], s=18 + 40 * vario["counts"] / vario["counts"].max(),
                   color="#d62728", edgecolors="black", linewidths=0.5, zorder=3,
                   label="empirical semi-variance")
    ax_var.axhline(nugget + psill, ls=":", color="gray", lw=1.0)
    ax_var.axvline(rng, ls=":", color="gray", lw=1.0)
    ax_var.set_title("Semi-variogram of station-mean DO", fontsize=12.5)
    ax_var.set_xlabel("Lag distance (km)")
    ax_var.set_ylabel("Semi-variance ((mg/L)\u00b2)")
    ax_var.legend(fontsize=8.5, loc="lower right", framealpha=0.9)
    ax_var.grid(alpha=0.25)

    # ---------------- fourth panel: cross-validation ----------------
    ok_hat, idw_hat = cv["kriging_hat"], cv["idw_hat"]
    lim = [np.floor(min(z.min(), ok_hat.min(), idw_hat.min()) * 2) / 2 - 0.2,
           np.ceil(max(z.max(), ok_hat.max(), idw_hat.max()) * 2) / 2 + 0.2]
    ax_cv.plot(lim, lim, color="gray", ls="--", lw=1.0, label="1:1 line")
    ax_cv.scatter(z, ok_hat, s=30, color="#1f77b4", edgecolors="black", linewidths=0.4,
                  label=f"Kriging  RMSE={cv['kriging']['rmse']:.3f}, "
                        f"R\u00b2={cv['kriging']['r2']:.2f}")
    ax_cv.scatter(z, idw_hat, s=30, marker="^", color="#ff7f0e", edgecolors="black",
                  linewidths=0.4, alpha=0.85,
                  label=f"IDW  RMSE={cv['idw']['rmse']:.3f}, "
                        f"R\u00b2={cv['idw']['r2']:.2f}")
    ax_cv.set_xlim(lim)
    ax_cv.set_ylim(lim)
    ax_cv.set_title("Leave-one-out cross-validation", fontsize=12.5)
    ax_cv.set_xlabel("Observed DO (mg/L)")
    ax_cv.set_ylabel("Predicted DO (mg/L)")
    ax_cv.legend(fontsize=8.5, loc="upper left", framealpha=0.9)
    ax_cv.grid(alpha=0.25)

    # outlines of the study area on both maps
    segments = [np.column_stack([ring[:, 0] / 1000.0, ring[:, 1] / 1000.0]) for ring in rings]
    for ax in (ax_map, ax_sd):
        ax.add_collection(LineCollection(segments, colors="black", linewidths=0.9, zorder=4))
        ax.set_aspect("equal", adjustable="box")

    fig.suptitle(
        "Spatial interpolation of water quality \u2013 dissolved oxygen, Chesapeake Bay (2014\u20132015)",
        fontsize=15.5, fontweight="bold", y=0.985,
    )
    fig.text(
        0.5, 0.012,
        f"Data: {DO_FILE.replace(os.sep, '/')} (n={len(stations)} stations) and "
        f"{BAY_FILE.replace(os.sep, '/')} outline | "
        "Method: ordinary Kriging on station means, exponential/spherical variogram, "
        f"{GRID_STEP:.0f} m grid | Output: {out_png}",
        ha="center", fontsize=8.5, color="#333333",
    )

    os.makedirs(os.path.dirname(out_png), exist_ok=True)
    fig.savefig(out_png, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print(f"[6] Figure saved -> {out_png}")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> None:
    np.random.seed(RANDOM_STATE)

    samples = load_sample_points(DO_FILE)
    rings = load_polygon_rings(BAY_FILE)
    stations = clean_and_aggregate(samples)

    # work in kilometres for numerical conditioning
    xy = stations[["x", "y"]].to_numpy() / 1000.0
    z = stations["do_mg_l"].to_numpy()

    # --- variogram -------------------------------------------------------- #
    vario = fit_variogram(xy, z)
    gamma = vario["gamma"]

    # --- interpolation grid inside the bay -------------------------------- #
    allxy = np.vstack(rings)
    xmin, ymin = allxy.min(axis=0)
    xmax, ymax = allxy.max(axis=0)
    xs = np.arange(xmin + GRID_STEP / 2, xmax, GRID_STEP)
    ys = np.arange(ymin + GRID_STEP / 2, ymax, GRID_STEP)
    mask = polygon_mask(xs, ys, rings)
    print(
        f"[4] Grid: {len(xs)} x {len(ys)} cells ({GRID_STEP:.0f} m) over the bay "
        f"bounding box; {int(mask.sum()):,} cells inside the water body"
    )

    XX, YY = np.meshgrid(xs, ys)
    inside = np.column_stack([XX[mask], YY[mask]]) / 1000.0

    pred_inside, var_inside = ordinary_kriging(xy, z, inside, gamma)
    surf = np.full(mask.shape, np.nan)
    surf_sd = np.full(mask.shape, np.nan)
    surf[mask] = pred_inside
    surf_sd[mask] = np.sqrt(var_inside)
    print(
        f"[5] Kriged surface: DO range {np.nanmin(surf):.2f} - {np.nanmax(surf):.2f} mg/L; "
        f"mean prediction std. dev. {np.nanmean(surf_sd):.2f} mg/L"
    )

    # --- validation ------------------------------------------------------- #
    krig_hat, idw_hat = cross_validate(xy, z, gamma)
    cv = {
        "kriging_hat": krig_hat,
        "idw_hat": idw_hat,
        "kriging": score(z, krig_hat),
        "idw": score(z, idw_hat),
    }
    print(
        "[5] Leave-one-out cross-validation  |  "
        f"Kriging: RMSE={cv['kriging']['rmse']:.3f}  MAE={cv['kriging']['mae']:.3f}  "
        f"R2={cv['kriging']['r2']:.3f}  (r={cv['kriging']['corr']:.3f})  |  "
        f"IDW(k=8, p=2): RMSE={cv['idw']['rmse']:.3f}  R2={cv['idw']['r2']:.3f}"
    )

    plot_results(stations, rings, xs, ys, surf, surf_sd, mask, vario, cv, OUT_PNG)

    # small companion artefact: the interpolated grid itself
    os.makedirs(OUT_DIR, exist_ok=True)
    grid_csv = os.path.join(OUT_DIR, "interpolated_water_quality_grid.csv")
    gx, gy = np.meshgrid(xs, ys)
    pd.DataFrame(
        {"x": gx[mask], "y": gy[mask], "do_kriging_mg_l": pred_inside,
         "do_kriging_sd_mg_l": np.sqrt(var_inside)}
    ).to_csv(grid_csv, index=False, float_format="%.4f")
    print(f"[6] Interpolated grid saved -> {grid_csv}")
    print("Done.")


if __name__ == "__main__":
    main()
