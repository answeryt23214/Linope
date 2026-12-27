#!/usr/bin/env python3
"""Analyze resting-state ECG and respiration (RSP) recordings.

The script processes a 5-minute, 100-Hz resting-state recording with
NeuroKit2, computes interval-related heart-rate variability (HRV) and
respiratory-rate variability (RRV) metrics, prints the results, and saves
clean visualization of the processed signals.

Outputs
-------
pred_results/bio_ecg_plot.png
pred_results/bio_rsp_plot.png
pred_results/bio_interval_results.json
pred_results/bio_interval_results.csv
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import neurokit2 as nk


DATA_FILENAME = "bio_resting_5min_100hz.csv"


# ---------------------------------------------------------------------------
# Path and metric helpers
# ---------------------------------------------------------------------------
def resolve_input_file(explicit: str | None, base_dir: Path) -> Path:
    """Locate the resting-state dataset from common workspace layouts."""
    candidates: list[Path] = []
    if explicit:
        candidates.extend([Path(explicit), base_dir / explicit])

    candidates.extend(
        [
            base_dir / "benchmark" / "datasets" / "biosignals" / DATA_FILENAME,
            base_dir
            / "benchmark"
            / "datasets"
            / "biosignals"
            / "biosignals"
            / DATA_FILENAME,
            Path.cwd() / "benchmark" / "datasets" / "biosignals" / DATA_FILENAME,
            Path.cwd()
            / "benchmark"
            / "datasets"
            / "biosignals"
            / "biosignals"
            / DATA_FILENAME,
            Path.cwd() / DATA_FILENAME,
        ]
    )

    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.expanduser().resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved

    searched = "\n".join(f"  - {p}" for p in candidates)
    raise FileNotFoundError(
        f"Could not find {DATA_FILENAME}. Searched:\n{searched}"
    )


def infer_sampling_rate(path: Path, override: int | None = None) -> int:
    """Use an explicit rate, otherwise infer it from a filename like *_100hz.csv."""
    if override is not None:
        if override <= 0:
            raise ValueError("Sampling rate must be positive.")
        return int(override)

    match = re.search(r"_(\d+)\s*hz", path.name, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))
    return 100


def sanitize_value(value: Any) -> Any:
    """Convert NumPy/pandas values to JSON-safe Python values."""
    if value is None:
        return None
    if isinstance(value, (np.floating, float)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if pd.isna(value):
        return None
    return value


def sanitize_row(row: pd.Series) -> dict[str, Any]:
    return {str(key): sanitize_value(value) for key, value in row.items()}


def format_number(value: Any, digits: int = 4) -> str:
    value = sanitize_value(value)
    if value is None:
        return "NaN"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def print_metric_block(
    title: str, metrics: pd.Series, priority_keys: list[str]
) -> None:
    print(f"\n{title}")
    shown: set[str] = set()
    for key in priority_keys:
        if key in metrics.index:
            print(f"  {key}: {format_number(metrics[key])}")
            shown.add(key)

    remaining = [key for key in metrics.index if key not in shown]
    if remaining:
        print("  All interval-related metrics:")
        for key in remaining:
            print(f"    {key}: {format_number(metrics[key])}")


# ---------------------------------------------------------------------------
# Processing and plotting
# ---------------------------------------------------------------------------
def analyze_signals(
    data: pd.DataFrame, sampling_rate: int
) -> tuple[
    pd.DataFrame,
    dict[str, Any],
    pd.DataFrame,
    pd.DataFrame,
    dict[str, Any],
    pd.DataFrame,
]:
    """Process ECG and RSP signals and compute interval-related metrics."""
    if "ECG" not in data.columns:
        raise ValueError("Input data must contain an 'ECG' column.")
    if "RSP" not in data.columns:
        raise ValueError("Input data must contain an 'RSP' column.")

    ecg_signal = pd.to_numeric(data["ECG"], errors="coerce")
    rsp_signal = pd.to_numeric(data["RSP"], errors="coerce")
    if ecg_signal.isna().all() or rsp_signal.isna().all():
        raise ValueError("ECG and RSP columns must contain numeric samples.")
    ecg_signal = ecg_signal.interpolate(limit_direction="both")
    rsp_signal = rsp_signal.interpolate(limit_direction="both")

    ecg_df, ecg_info = nk.ecg_process(ecg_signal, sampling_rate=sampling_rate)
    ecg_results = nk.ecg_intervalrelated(ecg_df, sampling_rate=sampling_rate)

    rsp_df, rsp_info = nk.rsp_process(rsp_signal, sampling_rate=sampling_rate)
    rsp_results = nk.rsp_intervalrelated(rsp_df, sampling_rate=sampling_rate)

    return ecg_df, ecg_info, ecg_results, rsp_df, rsp_info, rsp_results


def plot_processed_ecg(
    ecg_df: pd.DataFrame,
    ecg_info: dict[str, Any],
    ecg_results: pd.DataFrame,
    sampling_rate: int,
    output_path: Path,
) -> None:
    """Plot full ECG, a zoomed beat view, and instantaneous heart rate."""
    t = np.arange(len(ecg_df), dtype=float) / sampling_rate
    raw = ecg_df["ECG_Raw"].to_numpy(dtype=float)
    clean = ecg_df["ECG_Clean"].to_numpy(dtype=float)
    rate = ecg_df["ECG_Rate"].to_numpy(dtype=float)

    peaks = np.asarray(
        ecg_info.get("ECG_R_Peaks", np.empty(0, dtype=int)), dtype=int
    )
    peaks = peaks[(peaks >= 0) & (peaks < len(ecg_df))]

    mean_hr = float(ecg_results.iloc[0].get("ECG_Rate_Mean", np.nan))
    sdnn = float(ecg_results.iloc[0].get("HRV_SDNN", np.nan))
    rmssd = float(ecg_results.iloc[0].get("HRV_RMSSD", np.nan))
    rate_std = float(np.nanstd(rate))

    duration = float(t[-1]) if len(t) else 0.0
    zoom_end = min(20.0, duration)
    zoom_mask = t <= zoom_end
    peak_zoom_mask = (t[peaks] <= zoom_end) if len(peaks) else np.array([], bool)

    fig = plt.figure(figsize=(14, 9.6), constrained_layout=True)
    grid = fig.add_gridspec(3, 1, height_ratios=[1.35, 1.05, 1.0])

    ax_full = fig.add_subplot(grid[0])
    ax_full.plot(t, raw, color="#aeb7c4", lw=0.55, alpha=0.55, label="Raw ECG")
    ax_full.plot(t, clean, color="#174a7e", lw=0.75, label="Cleaned ECG")
    if len(peaks):
        ax_full.scatter(
            t[peaks],
            clean[peaks],
            s=10,
            color="#e07a1f",
            edgecolors="none",
            alpha=0.85,
            label="Detected R-peaks",
            zorder=4,
        )
    ax_full.set_xlim(0, duration)
    ax_full.set_ylabel("Amplitude")
    ax_full.set_title(
        f"ECG processed signal — full recording ({duration:.1f} s, "
        f"mean HR {mean_hr:.2f} bpm)",
        loc="left",
        fontweight="bold",
    )
    ax_full.grid(alpha=0.22, linewidth=0.6)
    ax_full.legend(loc="upper right", ncol=3, frameon=True, fontsize=9)

    ax_zoom = fig.add_subplot(grid[1])
    ax_zoom.plot(
        t[zoom_mask],
        raw[zoom_mask],
        color="#aeb7c4",
        lw=1.0,
        alpha=0.65,
        label="Raw ECG",
    )
    ax_zoom.plot(
        t[zoom_mask],
        clean[zoom_mask],
        color="#174a7e",
        lw=1.5,
        label="Cleaned ECG",
    )
    if len(peaks):
        zoom_peaks = peaks[peak_zoom_mask]
        ax_zoom.scatter(
            t[zoom_peaks],
            clean[zoom_peaks],
            s=52,
            color="#e07a1f",
            edgecolors="white",
            linewidths=0.7,
            label="R-peaks",
            zorder=5,
        )
    ax_zoom.set_xlim(0, zoom_end)
    ax_zoom.set_xlabel("Time (s)")
    ax_zoom.set_ylabel("Amplitude")
    ax_zoom.set_title(
        f"Zoomed ECG with detected R-peaks (first {zoom_end:.0f} s)",
        loc="left",
        fontweight="bold",
    )
    ax_zoom.grid(alpha=0.25, linewidth=0.6)
    ax_zoom.legend(loc="upper right", ncol=3, frameon=True, fontsize=9)

    ax_rate = fig.add_subplot(grid[2])
    ax_rate.plot(
        t,
        rate,
        color="#c43c55",
        lw=1.2,
        label="Instantaneous heart rate",
    )
    if np.isfinite(mean_hr):
        ax_rate.axhline(
            mean_hr,
            color="#222222",
            ls="--",
            lw=1.3,
            label=f"Mean = {mean_hr:.2f} bpm",
        )
        if np.isfinite(rate_std) and rate_std > 0:
            ax_rate.fill_between(
                [0, duration],
                mean_hr - rate_std,
                mean_hr + rate_std,
                color="#c43c55",
                alpha=0.12,
                label="Mean ± 1 SD",
            )
    ax_rate.set_xlim(0, duration)
    ax_rate.set_xlabel("Time (s)")
    ax_rate.set_ylabel("Heart rate (bpm)")
    ax_rate.set_title(
        f"Heart-rate variability: SDNN {sdnn:.2f} ms, RMSSD {rmssd:.2f} ms",
        loc="left",
        fontweight="bold",
    )
    ax_rate.grid(alpha=0.25, linewidth=0.6)
    ax_rate.legend(loc="upper right", ncol=3, frameon=True, fontsize=9)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_processed_rsp(
    rsp_df: pd.DataFrame,
    rsp_info: dict[str, Any],
    rsp_results: pd.DataFrame,
    sampling_rate: int,
    output_path: Path,
) -> None:
    """Plot full RSP, a zoomed breathing view, and instantaneous RSP rate."""
    t = np.arange(len(rsp_df), dtype=float) / sampling_rate
    raw = rsp_df["RSP_Raw"].to_numpy(dtype=float)
    clean = rsp_df["RSP_Clean"].to_numpy(dtype=float)
    rate = rsp_df["RSP_Rate"].to_numpy(dtype=float)

    peaks = np.asarray(rsp_info.get("RSP_Peaks", np.empty(0, dtype=int)), dtype=int)
    troughs = np.asarray(
        rsp_info.get("RSP_Troughs", np.empty(0, dtype=int)), dtype=int
    )
    peaks = peaks[(peaks >= 0) & (peaks < len(rsp_df))]
    troughs = troughs[(troughs >= 0) & (troughs < len(rsp_df))]

    mean_rsp = float(rsp_results.iloc[0].get("RSP_Rate_Mean", np.nan))
    sdbb = float(rsp_results.iloc[0].get("RRV_SDBB", np.nan))
    rmssd = float(rsp_results.iloc[0].get("RRV_RMSSD", np.nan))
    rate_std = float(np.nanstd(rate))

    duration = float(t[-1]) if len(t) else 0.0
    zoom_end = min(60.0, duration)
    zoom_mask = t <= zoom_end
    peak_zoom_mask = (t[peaks] <= zoom_end) if len(peaks) else np.array([], bool)
    trough_zoom_mask = (
        (t[troughs] <= zoom_end) if len(troughs) else np.array([], bool)
    )

    fig = plt.figure(figsize=(14, 9.6), constrained_layout=True)
    grid = fig.add_gridspec(3, 1, height_ratios=[1.35, 1.05, 1.0])

    ax_full = fig.add_subplot(grid[0])
    ax_full.plot(t, raw, color="#aeb7c4", lw=0.8, alpha=0.6, label="Raw RSP")
    ax_full.plot(t, clean, color="#0b6e69", lw=1.0, label="Cleaned RSP")
    if len(peaks):
        ax_full.scatter(
            t[peaks],
            clean[peaks],
            s=12,
            color="#d94b3d",
            edgecolors="none",
            alpha=0.85,
            label="Inspiration peaks",
            zorder=4,
        )
    if len(troughs):
        ax_full.scatter(
            t[troughs],
            clean[troughs],
            s=11,
            marker="v",
            color="#f1a33c",
            edgecolors="none",
            alpha=0.75,
            label="Expiration troughs",
            zorder=4,
        )
    ax_full.set_xlim(0, duration)
    ax_full.set_ylabel("Amplitude")
    ax_full.set_title(
        f"Respiration processed signal — full recording ({duration:.1f} s, "
        f"mean rate {mean_rsp:.2f} breaths/min)",
        loc="left",
        fontweight="bold",
    )
    ax_full.grid(alpha=0.22, linewidth=0.6)
    ax_full.legend(loc="upper right", ncol=4, frameon=True, fontsize=9)

    ax_zoom = fig.add_subplot(grid[1])
    ax_zoom.plot(
        t[zoom_mask],
        raw[zoom_mask],
        color="#aeb7c4",
        lw=1.1,
        alpha=0.7,
        label="Raw RSP",
    )
    ax_zoom.plot(
        t[zoom_mask],
        clean[zoom_mask],
        color="#0b6e69",
        lw=1.7,
        label="Cleaned RSP",
    )
    if len(peaks):
        zoom_peaks = peaks[peak_zoom_mask]
        ax_zoom.scatter(
            t[zoom_peaks],
            clean[zoom_peaks],
            s=48,
            color="#d94b3d",
            edgecolors="white",
            linewidths=0.7,
            label="Inspiration peaks",
            zorder=5,
        )
    if len(troughs):
        zoom_troughs = troughs[trough_zoom_mask]
        ax_zoom.scatter(
            t[zoom_troughs],
            clean[zoom_troughs],
            s=44,
            marker="v",
            color="#f1a33c",
            edgecolors="white",
            linewidths=0.7,
            label="Expiration troughs",
            zorder=5,
        )
    ax_zoom.set_xlim(0, zoom_end)
    ax_zoom.set_xlabel("Time (s)")
    ax_zoom.set_ylabel("Amplitude")
    ax_zoom.set_title(
        f"Zoomed respiration with detected cycle landmarks (first {zoom_end:.0f} s)",
        loc="left",
        fontweight="bold",
    )
    ax_zoom.grid(alpha=0.25, linewidth=0.6)
    ax_zoom.legend(loc="upper right", ncol=4, frameon=True, fontsize=9)

    ax_rate = fig.add_subplot(grid[2])
    ax_rate.plot(
        t,
        rate,
        color="#8a3b9c",
        lw=1.2,
        label="Instantaneous respiratory rate",
    )
    if np.isfinite(mean_rsp):
        ax_rate.axhline(
            mean_rsp,
            color="#222222",
            ls="--",
            lw=1.3,
            label=f"Mean = {mean_rsp:.2f} breaths/min",
        )
        if np.isfinite(rate_std) and rate_std > 0:
            ax_rate.fill_between(
                [0, duration],
                mean_rsp - rate_std,
                mean_rsp + rate_std,
                color="#8a3b9c",
                alpha=0.12,
                label="Mean ± 1 SD",
            )
    ax_rate.set_xlim(0, duration)
    ax_rate.set_xlabel("Time (s)")
    ax_rate.set_ylabel("Respiratory rate (breaths/min)")
    ax_rate.set_title(
        f"Respiratory-rate variability: SDBB {sdbb:.2f} ms, "
        f"RMSSD {rmssd:.2f} ms",
        loc="left",
        fontweight="bold",
    )
    ax_rate.grid(alpha=0.25, linewidth=0.6)
    ax_rate.legend(loc="upper right", ncol=3, frameon=True, fontsize=9)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Process resting-state ECG and RSP data and compute HRV/RRV metrics."
        )
    )
    parser.add_argument(
        "--input",
        default=None,
        help=(
            "Path to bio_resting_5min_100hz.csv. By default the file is "
            "located under benchmark/datasets/biosignals/."
        ),
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Output directory (default: <workspace>/pred_results).",
    )
    parser.add_argument(
        "--sampling-rate",
        type=int,
        default=None,
        help="Sampling rate in Hz (default: inferred from filename, or 100).",
    )
    args = parser.parse_args()

    base_dir = Path(__file__).resolve().parent
    input_path = resolve_input_file(args.input, base_dir)
    sampling_rate = infer_sampling_rate(input_path, args.sampling_rate)
    output_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else base_dir / "pred_results"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    data = pd.read_csv(input_path)
    duration_s = len(data) / sampling_rate

    (
        ecg_df,
        ecg_info,
        ecg_results,
        rsp_df,
        rsp_info,
        rsp_results,
    ) = analyze_signals(data, sampling_rate)

    ecg_plot_path = output_dir / "bio_ecg_plot.png"
    rsp_plot_path = output_dir / "bio_rsp_plot.png"
    plot_processed_ecg(
        ecg_df, ecg_info, ecg_results, sampling_rate, ecg_plot_path
    )
    plot_processed_rsp(
        rsp_df, rsp_info, rsp_results, sampling_rate, rsp_plot_path
    )

    ecg_row = ecg_results.iloc[0]
    rsp_row = rsp_results.iloc[0]

    ecg_priority = [
        "ECG_Rate_Mean",
        "HRV_MeanNN",
        "HRV_SDNN",
        "HRV_RMSSD",
        "HRV_SDSD",
        "HRV_pNN50",
        "HRV_pNN20",
        "HRV_CVNN",
        "HRV_CVSD",
        "HRV_SD1",
        "HRV_SD2",
        "HRV_LF",
        "HRV_HF",
        "HRV_LFHF",
    ]
    rsp_priority = [
        "RSP_Rate_Mean",
        "RRV_MeanBB",
        "RRV_SDBB",
        "RRV_RMSSD",
        "RRV_SDSD",
        "RRV_CVBB",
        "RRV_CVSD",
        "RRV_SD1",
        "RRV_SD2",
        "RRV_LF",
        "RRV_HF",
        "RRV_LFHF",
        "RRV_ApEn",
        "RRV_SampEn",
    ]

    print("=" * 72)
    print("Resting-state ECG / RSP interval analysis")
    print("=" * 72)
    print(f"Dataset:        {input_path}")
    print(f"Sampling rate:  {sampling_rate} Hz")
    print(f"Samples:        {len(data)}")
    print(f"Duration:       {duration_s:.2f} s ({duration_s / 60.0:.2f} min)")
    print(f"ECG landmarks:  {len(np.asarray(ecg_info.get('ECG_R_Peaks', [])))} R-peaks")
    print(f"RSP landmarks:  {len(np.asarray(rsp_info.get('RSP_Peaks', [])))} cycles")

    print_metric_block(
        "ECG / heart-rate variability (HRV)", ecg_row, ecg_priority
    )
    print_metric_block(
        "RSP / respiratory-rate variability (RRV)", rsp_row, rsp_priority
    )

    results_payload = {
        "dataset": str(input_path),
        "sampling_rate_hz": int(sampling_rate),
        "sample_count": int(len(data)),
        "duration_seconds": float(duration_s),
        "ECG": {
            "mean_rate_bpm": sanitize_value(ecg_row.get("ECG_Rate_Mean")),
            "n_r_peaks": int(len(np.asarray(ecg_info.get("ECG_R_Peaks", [])))),
            "interval_metrics": sanitize_row(ecg_row),
        },
        "RSP": {
            "mean_rate_breaths_per_min": sanitize_value(
                rsp_row.get("RSP_Rate_Mean")
            ),
            "n_respiratory_cycles": int(
                len(np.asarray(rsp_info.get("RSP_Peaks", [])))
            ),
            "interval_metrics": sanitize_row(rsp_row),
        },
    }

    json_path = output_dir / "bio_interval_results.json"
    with json_path.open("w", encoding="utf-8") as handle:
        json.dump(results_payload, handle, indent=2)

    csv_path = output_dir / "bio_interval_results.csv"
    csv_rows = []
    for system, row in (("ECG", ecg_row), ("RSP", rsp_row)):
        for metric, value in row.items():
            csv_rows.append(
                {
                    "signal": system,
                    "metric": metric,
                    "value": sanitize_value(value),
                }
            )
    pd.DataFrame(csv_rows).to_csv(csv_path, index=False)

    print("\nSaved files:")
    print(f"  {ecg_plot_path}")
    print(f"  {rsp_plot_path}")
    print(f"  {json_path}")
    print(f"  {csv_path}")


if __name__ == "__main__":
    main()
