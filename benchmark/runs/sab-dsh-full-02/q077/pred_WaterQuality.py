#!/usr/bin/env python3
"""Spatial interpolation of dissolved oxygen in Chesapeake Bay.

This standalone script:
1. Loads point water-quality samples (DissolvedO2.geojson) and the bay
   boundary (Bay.geojson).
2. Uses near-surface dissolved-oxygen measurements (depth <= 2 m) and
   aggregates repeat visits to station-level means.
3. Fits spherical, exponential, and Gaussian semivariogram models and
   selects the ordinary-Kriging model by leave-one-out cross-validation.
4. Predicts dissolved oxygen over a 300 m grid, masks predictions to the
   bay polygon, and writes a publication-style map to
   pred_results/interploated_water_quality.png.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio.features
from matplotlib.colors import Normalize
from matplotlib.patches import FancyBboxPatch
from rasterio.transform import from_origin
from scipy.optimize import least_squares
from scipy.spatial.distance import cdist, pdist, squareform


# ---------------------------------------------------------------------------
# Paths and analysis settings
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "benchmark" / "datasets" / "WaterQuality"
SAMPLE_PATH = DATA_DIR / "DissolvedO2.geojson"
BAY_PATH = DATA_DIR / "Bay.geojson"
OUTPUT_PATH = BASE_DIR / "pred_results" / "interploated_water_quality.png"

MAX_SURFACE_DEPTH_M = 2.0
GRID_RESOLUTION_M = 300.0
VARIOGRAM_MAX_LAG_KM = 150.0
VARIOGRAM_BINS = 20
RANDOM_SEED = 42


# ---------------------------------------------------------------------------
# Data loading and preprocessing
# ---------------------------------------------------------------------------
def load_geojson(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def build_station_table(sample_geojson: dict) -> tuple[pd.DataFrame, dict]:
    """Extract valid near-surface DO samples and aggregate them by station."""
    rows = []
    for feature in sample_geojson.get("features", []):
        geom = feature.get("geometry") or {}
        if geom.get("type") != "Point":
            continue
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        props = feature.get("properties") or {}

        parameter = str(props.get("Parameter") or "").strip().upper()
        if parameter and parameter != "DO":
            continue

        try:
            value = float(props.get("MeasureValue"))
            depth = float(props.get("Depth"))
            x, y = float(coords[0]), float(coords[1])
        except (TypeError, ValueError):
            continue
        if not np.isfinite(value) or not np.isfinite(x) or not np.isfinite(y):
            continue
        if value < 0 or not np.isfinite(depth) or depth > MAX_SURFACE_DEPTH_M:
            continue

        station = props.get("Station") or f"{x:.2f},{y:.2f}"
        rows.append(
            {
                "Station": str(station),
                "x": x,
                "y": y,
                "value": value,
                "depth": depth,
            }
        )

    samples = pd.DataFrame(rows)
    if samples.empty:
        raise RuntimeError("No valid near-surface dissolved-oxygen samples were found.")

    stations = (
        samples.groupby("Station", as_index=False)
        .agg(
            x=("x", "mean"),
            y=("y", "mean"),
            value=("value", "mean"),
            value_sd=("value", "std"),
            n_samples=("value", "size"),
            mean_depth=("depth", "mean"),
        )
        .dropna(subset=["x", "y", "value"])
        .sort_values("Station")
        .reset_index(drop=True)
    )

    meta = {
        "n_observations": int(len(samples)),
        "n_stations": int(len(stations)),
        "depth_limit_m": MAX_SURFACE_DEPTH_M,
    }
    return stations, meta


# ---------------------------------------------------------------------------
# Variogram models and ordinary Kriging
# ---------------------------------------------------------------------------
def variogram_model(h: np.ndarray, model: str, nugget: float, psill: float, rng: float) -> np.ndarray:
    """Theoretical semivariogram gamma(h); distances and range in kilometres."""
    h = np.asarray(h, dtype=float)
    if model == "spherical":
        t = np.minimum(h / rng, 1.0)
        shape = 1.5 * t - 0.5 * t**3
    elif model == "exponential":
        shape = 1.0 - np.exp(-3.0 * h / rng)
    elif model == "gaussian":
        shape = 1.0 - np.exp(-3.0 * (h / rng) ** 2)
    else:
        raise ValueError(f"Unknown variogram model: {model}")
    return nugget + psill * shape


def empirical_variogram(
    coords_km: np.ndarray,
    values: np.ndarray,
    max_lag_km: float = VARIOGRAM_MAX_LAG_KM,
    n_bins: int = VARIOGRAM_BINS,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Binned empirical semivariogram and pairwise distance matrix."""
    n = len(values)
    dist_matrix = squareform(pdist(coords_km))
    iu = np.triu_indices(n, k=1)
    distances = dist_matrix[iu]
    semivariance = 0.5 * (values[iu[0]] - values[iu[1]]) ** 2

    upper = min(float(max_lag_km), float(distances.max()))
    edges = np.linspace(0.0, upper, n_bins + 1)
    bin_idx = np.digitize(distances, edges) - 1

    lag, gamma, count = [], [], []
    for b in range(n_bins):
        selected = bin_idx == b
        if np.any(selected):
            lag.append(float(distances[selected].mean()))
            gamma.append(float(semivariance[selected].mean()))
            count.append(int(selected.sum()))
    return np.asarray(lag), np.asarray(gamma), np.asarray(count), dist_matrix


def fit_variogram(
    lag: np.ndarray, gamma: np.ndarray, count: np.ndarray, model: str, variance: float
) -> np.ndarray:
    """Weighted least-squares fit of (nugget, partial sill, range)."""
    weights = np.sqrt(count) / np.maximum(lag, 1.0)

    def residuals(params: np.ndarray) -> np.ndarray:
        nugget, psill, rng = params
        return (variogram_model(lag, model, nugget, psill, rng) - gamma) * weights

    x0 = np.array([0.10, max(variance, 0.05), 40.0])
    lower = np.array([0.0, 1e-4, 5.0])
    upper = np.array([max(3.0, variance * 3.0), max(5.0, variance * 5.0), 300.0])
    result = least_squares(residuals, x0=x0, bounds=(lower, upper), max_nfev=3000)
    return result.x.astype(float)


def fit_models_and_select(
    coords_km: np.ndarray, values: np.ndarray
) -> tuple[dict, pd.DataFrame, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Fit candidate variograms and select the best one by LOOCV RMSE."""
    lag, gamma, count, dist_matrix = empirical_variogram(coords_km, values)
    variance = float(np.var(values))
    n = len(values)

    model_specs = [
        ("spherical", "Spherical"),
        ("exponential", "Exponential"),
        ("gaussian", "Gaussian"),
    ]
    fits: dict[str, dict] = {}
    cv_rows = []

    for model_key, model_label in model_specs:
        params = fit_variogram(lag, gamma, count, model_key, variance)
        nugget, psill, rng = params
        sill = nugget + psill
        cov = sill - variogram_model(dist_matrix, model_key, nugget, psill, rng)
        np.fill_diagonal(cov, sill)

        loo_predictions = np.empty(n, dtype=float)
        for i in range(n):
            keep = np.arange(n) != i
            k = n - 1
            system = np.zeros((k + 1, k + 1), dtype=float)
            system[:k, :k] = cov[np.ix_(keep, keep)]
            system[:k, k] = 1.0
            system[k, :k] = 1.0

            c0 = sill - variogram_model(
                dist_matrix[i, keep], model_key, nugget, psill, rng
            )
            rhs = np.r_[c0, 1.0]
            weights = np.linalg.solve(system, rhs)[:k]
            loo_predictions[i] = float(weights @ values[keep])

        errors = loo_predictions - values
        rmse = float(np.sqrt(np.mean(errors**2)))
        mae = float(np.mean(np.abs(errors)))
        r2 = float(1.0 - np.sum(errors**2) / np.sum((values - values.mean()) ** 2))

        fits[model_key] = {
            "key": model_key,
            "label": model_label,
            "nugget": float(nugget),
            "psill": float(psill),
            "sill": float(sill),
            "range_km": float(rng),
            "rmse": rmse,
            "mae": mae,
            "r2": r2,
            "loo_predictions": loo_predictions,
        }
        cv_rows.append(
            {
                "model": model_label,
                "nugget": nugget,
                "partial_sill": psill,
                "range_km": rng,
                "loocv_rmse": rmse,
                "loocv_mae": mae,
                "loocv_r2": r2,
            }
        )

    best_key = min(fits, key=lambda key: fits[key]["rmse"])
    best = fits[best_key]
    best["all_fits"] = fits
    cv_table = pd.DataFrame(cv_rows).sort_values("loocv_rmse").reset_index(drop=True)
    return best, cv_table, (lag, gamma, count)


def ordinary_kriging(
    station_xy_km: np.ndarray,
    station_values: np.ndarray,
    model: dict,
    target_xy_km: np.ndarray,
    chunk_size: int = 8192,
) -> tuple[np.ndarray, np.ndarray]:
    """Predict at target locations with ordinary Kriging and return (mean, variance)."""
    model_key = model["key"]
    nugget = model["nugget"]
    psill = model["psill"]
    rng = model["range_km"]
    sill = model["sill"]
    n = len(station_values)

    d_station = squareform(pdist(station_xy_km))
    cov = sill - variogram_model(d_station, model_key, nugget, psill, rng)
    np.fill_diagonal(cov, sill)

    system = np.zeros((n + 1, n + 1), dtype=float)
    system[:n, :n] = cov
    system[:n, n] = 1.0
    system[n, :n] = 1.0

    predictions = np.empty(len(target_xy_km), dtype=float)
    variances = np.empty(len(target_xy_km), dtype=float)

    for start in range(0, len(target_xy_km), chunk_size):
        stop = min(start + chunk_size, len(target_xy_km))
        targets = target_xy_km[start:stop]
        d_target = cdist(targets, station_xy_km)
        c0 = sill - variogram_model(d_target, model_key, nugget, psill, rng)

        rhs = np.vstack([c0.T, np.ones((1, len(targets)))])
        solution = np.linalg.solve(system, rhs)
        weights = solution[:n]
        lagrange = solution[n]

        predictions[start:stop] = station_values @ weights
        variances[start:stop] = sill - np.sum(weights * c0.T, axis=0) - lagrange

    return predictions, np.maximum(variances, 0.0)


# ---------------------------------------------------------------------------
# Grid masking and mapping
# ---------------------------------------------------------------------------
def build_prediction_surface(
    stations: pd.DataFrame, bay_geometry: dict, model: dict, resolution_m: float = GRID_RESOLUTION_M
) -> dict:
    """Create the prediction grid, mask it to the bay polygon, and Krige."""
    coords = bay_geometry["coordinates"]
    all_rings = [np.asarray(ring) for ring in coords]
    stacked = np.vstack(all_rings)
    minx, miny = stacked.min(axis=0)
    maxx, maxy = stacked.max(axis=0)

    width = int(np.ceil((maxx - minx) / resolution_m))
    height = int(np.ceil((maxy - miny) / resolution_m))
    transform = from_origin(minx, maxy, resolution_m, resolution_m)

    inside = rasterio.features.geometry_mask(
        [bay_geometry],
        out_shape=(height, width),
        transform=transform,
        invert=True,
        all_touched=True,
    )
    if not np.any(inside):
        raise RuntimeError("The bay polygon mask is empty.")

    x_centers = minx + (np.arange(width) + 0.5) * resolution_m
    y_centers = maxy - (np.arange(height) + 0.5) * resolution_m

    rows, cols = np.where(inside)
    target_xy_km = np.column_stack([x_centers[cols], y_centers[rows]]) / 1000.0
    station_xy_km = stations[["x", "y"]].to_numpy(dtype=float) / 1000.0
    station_values = stations["value"].to_numpy(dtype=float)

    predicted, variance = ordinary_kriging(
        station_xy_km, station_values, model, target_xy_km
    )

    surface = np.full((height, width), np.nan, dtype=float)
    variance_grid = np.full((height, width), np.nan, dtype=float)
    surface[rows, cols] = predicted
    variance_grid[rows, cols] = variance

    return {
        "surface": surface,
        "variance": variance_grid,
        "inside": inside,
        "extent": (
            float(minx / 1000.0),
            float((minx + width * resolution_m) / 1000.0),
            float((maxy - height * resolution_m) / 1000.0),
            float(maxy / 1000.0),
        ),
        "bounds_km": (minx / 1000.0, maxx / 1000.0, miny / 1000.0, maxy / 1000.0),
        "resolution_m": resolution_m,
        "pred_min": float(np.nanmin(surface)),
        "pred_max": float(np.nanmax(surface)),
        "pred_mean": float(np.nanmean(surface)),
        "n_cells": int(inside.sum()),
    }


def largest_polygon(geometry: dict) -> dict:
    """Return the largest polygon component of a Polygon/MultiPolygon geometry."""
    if geometry.get("type") == "Polygon":
        return geometry
    if geometry.get("type") != "MultiPolygon":
        raise ValueError(f"Unsupported bay geometry type: {geometry.get('type')}")

    def ring_area(ring: np.ndarray) -> float:
        x, y = ring[:, 0], ring[:, 1]
        return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))

    def polygon_area(poly_coords: list) -> float:
        outer = np.asarray(poly_coords[0], dtype=float)
        holes = [np.asarray(hole, dtype=float) for hole in poly_coords[1:]]
        return ring_area(outer) - sum(ring_area(hole) for hole in holes)

    main = max(geometry["coordinates"], key=polygon_area)
    return {"type": "Polygon", "coordinates": main}


def add_card(
    fig: plt.Figure,
    x: float,
    y: float,
    width: float,
    height: float,
    title: str,
    lines: list[tuple[str, str]],
    accent: str = "#2f6f8f",
) -> None:
    """Draw a rounded information card in figure coordinates."""
    card = FancyBboxPatch(
        (x, y),
        width,
        height,
        boxstyle="round,pad=0.006,rounding_size=0.012",
        transform=fig.transFigure,
        facecolor="#ffffff",
        edgecolor="#d6dfe4",
        linewidth=0.8,
        zorder=1,
    )
    fig.patches.append(card)
    fig.text(
        x + 0.017,
        y + height - 0.022,
        title.upper(),
        fontsize=7.7,
        fontweight="bold",
        color=accent,
        ha="left",
        va="top",
        zorder=3,
    )
    fig.lines.append(
        plt.Line2D(
            [x + 0.017, x + width - 0.017],
            [y + height - 0.044, y + height - 0.044],
            transform=fig.transFigure,
            color="#e2e8ec",
            linewidth=0.8,
            zorder=2,
        )
    )

    line_gap = (height - 0.065) / max(len(lines), 1)
    for i, (label, value) in enumerate(lines):
        yy = y + height - 0.060 - i * line_gap
        fig.text(
            x + 0.017,
            yy,
            label,
            fontsize=8.8,
            color="#52616b",
            ha="left",
            va="top",
            zorder=3,
        )
        fig.text(
            x + width - 0.017,
            yy,
            value,
            fontsize=8.8,
            fontweight="bold",
            color="#1c303c",
            ha="right",
            va="top",
            zorder=3,
        )


def make_map(
    stations: pd.DataFrame,
    meta: dict,
    model: dict,
    cv_table: pd.DataFrame,
    surface_info: dict,
    bay_geometry: dict,
    output_path: Path,
) -> None:
    """Render and save the final interpolated-water-quality map."""
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#8fa0aa",
            "axes.linewidth": 0.8,
            "xtick.color": "#40515b",
            "ytick.color": "#40515b",
            "text.color": "#1c303c",
        }
    )

    fig = plt.figure(figsize=(11, 15.2), dpi=180, facecolor="#f4f7f9")

    # Map axes: data aspect ratio is roughly 0.53, so keep a tall map panel.
    ax = fig.add_axes([0.045, 0.065, 0.615, 0.825])
    ax.set_facecolor("#fbfcfc")

    geom = bay_geometry
    bounds = surface_info["bounds_km"]
    xmin, xmax, ymin, ymax = bounds

    # Colormap: warm colours for lower oxygen, cool blues for higher oxygen.
    cmap = plt.get_cmap("RdYlBu").copy()
    cmap.set_bad((0.0, 0.0, 0.0, 0.0), alpha=0.0)

    vmin = np.floor(surface_info["pred_min"] * 2.0) / 2.0
    vmax = np.ceil(surface_info["pred_max"] * 2.0) / 2.0
    if vmax <= vmin:
        vmax = vmin + 1.0
    norm = Normalize(vmin=vmin, vmax=vmax)

    masked_surface = np.ma.masked_invalid(surface_info["surface"])
    image = ax.imshow(
        masked_surface,
        extent=surface_info["extent"],
        origin="upper",
        cmap=cmap,
        norm=norm,
        interpolation="bilinear",
        aspect="auto",
        zorder=2,
    )

    # Bay shoreline / boundary.
    for ring in geom["coordinates"]:
        arr = np.asarray(ring, dtype=float) / 1000.0
        arr = np.vstack([arr, arr[0]])
        ax.plot(
            arr[:, 0],
            arr[:, 1],
            color="#1d3441",
            linewidth=1.15,
            solid_joinstyle="round",
            zorder=5,
        )

    # Monitoring stations, sized by number of near-surface observations.
    station_xy = stations[["x", "y"]].to_numpy(dtype=float) / 1000.0
    counts = stations["n_samples"].to_numpy(dtype=float)
    max_count = float(counts.max()) if len(counts) else 1.0
    marker_sizes = 18.0 + 105.0 * np.sqrt(counts / max_count)
    ax.scatter(
        station_xy[:, 0],
        station_xy[:, 1],
        s=marker_sizes,
        facecolors="#1f3946",
        edgecolors="#ffffff",
        linewidths=0.75,
        alpha=0.96,
        zorder=7,
        label="Monitoring station",
    )

    # Light graticule and labelled UTM axes.
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal", adjustable="box")
    xticks = np.arange(np.ceil(xmin / 20.0) * 20.0, xmax + 0.1, 20.0)
    yticks = np.arange(np.ceil(ymin / 40.0) * 40.0, ymax + 0.1, 40.0)
    ax.set_xticks(xticks)
    ax.set_yticks(yticks)
    ax.grid(True, color="#e1e8eb", linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", labelsize=8.5, length=3.5, width=0.7)
    ax.set_xlabel("UTM Zone 18N easting (km)", fontsize=9.5, labelpad=7)
    ax.set_ylabel("UTM Zone 18N northing (km)", fontsize=9.5, labelpad=7)
    for spine in ax.spines.values():
        spine.set_color("#9fb0b9")
        spine.set_linewidth(0.9)

    # North arrow.
    ax.annotate(
        "",
        xy=(0.935, 0.972),
        xytext=(0.935, 0.925),
        xycoords="axes fraction",
        arrowprops=dict(
            facecolor="#1d3441", edgecolor="#1d3441", width=2.4, headwidth=9, headlength=11
        ),
        zorder=9,
    )
    ax.text(
        0.935, 0.977, "N", transform=ax.transAxes, ha="center", va="bottom",
        fontsize=9.5, fontweight="bold", color="#1d3441", zorder=9,
    )

    # Scale bar (50 km) in a small translucent box at lower left.
    span_km = xmax - xmin
    scale_len = 50.0 if span_km > 90 else 25.0
    sx = xmin + 0.045 * span_km
    sy = ymin + 0.035 * (ymax - ymin)
    ax.plot([sx, sx + scale_len], [sy, sy], color="#1d3441", lw=2.0, zorder=9,
            solid_capstyle="butt")
    ax.plot([sx, sx], [sy - 2.0, sy + 2.0], color="#1d3441", lw=1.2, zorder=9)
    ax.plot([sx + scale_len, sx + scale_len], [sy - 2.0, sy + 2.0], color="#1d3441",
            lw=1.2, zorder=9)
    ax.text(sx, sy + 4.0, "0", ha="center", va="bottom", fontsize=7.5, color="#1d3441",
            zorder=9, bbox=dict(facecolor="#fbfcfc", edgecolor="none", alpha=0.72, pad=0.5))
    ax.text(sx + scale_len, sy + 4.0, f"{scale_len:.0f} km", ha="center", va="bottom",
            fontsize=7.5, color="#1d3441", zorder=9,
            bbox=dict(facecolor="#fbfcfc", edgecolor="none", alpha=0.72, pad=0.5))

    # Header text.
    fig.text(
        0.050, 0.965, "Chesapeake Bay Dissolved Oxygen",
        fontsize=24, fontweight="bold", color="#15313f", ha="left", va="top",
    )
    fig.text(
        0.051, 0.936,
        "Ordinary Kriging interpolation of near-surface station measurements (≤ 2 m depth)",
        fontsize=11.2, color="#405864", ha="left", va="top",
    )
    fig.text(
        0.051, 0.915,
        f"2014–2015  •  {meta['n_stations']} monitoring stations  •  "
        f"{meta['n_observations']:,} samples  •  {surface_info['resolution_m']:.0f} m prediction grid  •  EPSG:32618",
        fontsize=8.7, color="#6a7c86", ha="left", va="top",
    )

    # Colorbar beside the map.
    cax = fig.add_axes([0.648, 0.315, 0.020, 0.435])
    cb = fig.colorbar(image, cax=cax, orientation="vertical")
    cb.ax.tick_params(labelsize=8.4, colors="#40515b", length=3, width=0.7)
    cb.outline.set_edgecolor("#8fa0aa")
    cb.outline.set_linewidth(0.7)
    cb.ax.set_title(
        "DO\n(mg/L)", fontsize=8.0, fontweight="bold", color="#334b57", pad=6, linespacing=1.2
    )

    # Right-hand information cards.
    card_x = 0.720
    card_w = 0.250

    add_card(
        fig, card_x, 0.742, card_w, 0.165, "Kriging model",
        [
            ("Method", "Ordinary Kriging"),
            ("Variogram", model["label"]),
            ("Nugget", f"{model['nugget']:.3f} (mg/L)²"),
            ("Partial sill", f"{model['psill']:.3f} (mg/L)²"),
            ("Range", f"{model['range_km']:.1f} km"),
        ],
    )
    add_card(
        fig, card_x, 0.605, card_w, 0.120, "Cross-validation",
        [
            ("LOOCV RMSE", f"{model['rmse']:.2f} mg/L"),
            ("LOOCV MAE", f"{model['mae']:.2f} mg/L"),
            ("LOOCV R²", f"{model['r2']:.2f}"),
        ],
        accent="#3c7a5a",
    )
    add_card(
        fig, card_x, 0.455, card_w, 0.132, "Surface & data",
        [
            ("Layer", "Near-surface (≤ 2 m)"),
            ("Stations", f"{meta['n_stations']}"),
            ("Samples", f"{meta['n_observations']:,}"),
            ("Mapping domain", "Bay.geojson (main)"),
        ],
        accent="#8c5a2b",
    )

    # Station-sample-size legend card.
    legend_card_y = 0.270
    legend_card_h = 0.165
    add_card(
        fig, card_x, legend_card_y, card_w, legend_card_h, "Stations",
        [("", "")],
    )
    legend_ax = fig.add_axes([card_x + 0.010, legend_card_y + 0.020, card_w - 0.035, 0.088])
    legend_ax.set_zorder(10)
    legend_ax.patch.set_alpha(0.0)
    legend_ax.set_axis_off()
    legend_ax.set_xlim(0, 1)
    legend_ax.set_ylim(0, 1)
    legend_counts = [50, 150, 300]
    legend_counts = [c for c in legend_counts if c <= max_count] or [int(max_count)]
    x_positions = np.linspace(0.20, 0.80, len(legend_counts))
    for xpos, cnt in zip(x_positions, legend_counts):
        size = 18.0 + 105.0 * np.sqrt(cnt / max_count)
        legend_ax.scatter(
            [xpos], [0.60], s=size, facecolors="#1f3946", edgecolors="#ffffff",
            linewidths=0.75, clip_on=False,
        )
        legend_ax.text(xpos, 0.15, f"{cnt}", ha="center", va="center", fontsize=7.8,
                       color="#52616b")
    fig.text(
        card_x + card_w / 2,
        legend_card_y + 0.019,
        "Marker size = number of near-surface samples",
        ha="center", va="bottom", fontsize=7.4, color="#6a7c86",
    )

    # Footer / source line.
    fig.text(
        0.051, 0.018,
        "Data: DissolvedO2.geojson and Bay.geojson (VADEQ / Chesapeake Bay monitoring).  "
        "Predictions are clipped to the bay boundary; pixel colours are interpolated station means.",
        fontsize=7.6, color="#788992", ha="left", va="bottom",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=180, facecolor=fig.get_facecolor(), bbox_inches=None)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    np.random.seed(RANDOM_SEED)

    print(f"Loading water-quality samples: {SAMPLE_PATH}")
    sample_geojson = load_geojson(SAMPLE_PATH)
    print(f"Loading bay boundary: {BAY_PATH}")
    bay_geojson = load_geojson(BAY_PATH)

    stations, meta = build_station_table(sample_geojson)
    print(
        f"Retained {meta['n_observations']:,} near-surface observations "
        f"(depth ≤ {meta['depth_limit_m']:.0f} m) across {meta['n_stations']} stations."
    )

    coords_km = stations[["x", "y"]].to_numpy(dtype=float) / 1000.0
    values = stations["value"].to_numpy(dtype=float)
    bay_geometry = largest_polygon(bay_geojson["features"][0]["geometry"])

    model, cv_table, _ = fit_models_and_select(coords_km, values)
    print("\nVariogram model comparison (LOOCV):")
    print(cv_table.to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    print(
        f"\nSelected model: {model['label']} ordinary Kriging "
        f"(nugget={model['nugget']:.3f}, psill={model['psill']:.3f}, "
        f"range={model['range_km']:.1f} km, LOOCV RMSE={model['rmse']:.3f} mg/L)."
    )

    surface_info = build_prediction_surface(stations, bay_geometry, model)
    print(
        f"Predicted {surface_info['n_cells']:,} bay grid cells "
        f"at {GRID_RESOLUTION_M:.0f} m resolution; "
        f"DO range {surface_info['pred_min']:.2f}–{surface_info['pred_max']:.2f} mg/L "
        f"(mean {surface_info['pred_mean']:.2f} mg/L)."
    )

    make_map(stations, meta, model, cv_table, surface_info, bay_geometry, OUTPUT_PATH)
    print(f"\nSaved map: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
