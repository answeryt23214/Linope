"""Cell counting on BBBC002 (Drosophila Kc167 DAPI images).

The programme trains a lightweight blob-counting model on the labelled training
split of BBBC002 and writes one count per test image to
``pred_results/cell-count_pred.csv``.

Method
------
Every image is analysed with a scale-specific blob detector:

* a response image is built with either a Laplacian-of-Gaussian (LoG) or a
  Gaussian-smoothed intensity filter,
* local maxima of the response (with a minimum separation) are candidate
  nuclei,
* a per-group decision threshold on the peak response selects real nuclei.

For each experimental group (the RNAi/condition token in the file name), the
detector scale is fixed according to the characteristic nucleus size of that
group and its decision threshold is learned on the training images by
minimising the mean absolute error against the average of the two human
annotators.  Brightness-normalised thresholds (fractions of an image
percentile) are used where staining intensity varies between images.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi


ROOT = Path(__file__).resolve().parent
DATASET = ROOT / "benchmark" / "datasets" / "BBBC002"
TRAIN_DIR = DATASET / "train"
TEST_DIR = DATASET / "test"
OUTPUT = ROOT / "pred_results" / "cell-count_pred.csv"

# Fixed detector configuration per experimental group:
# (mode, sigma, minimum peak separation, normalisation)
GROUP_CONFIG = {
    "48": ("log", 8.0, 4, "p995"),
    "340": ("log", 7.0, 3, "p995"),
    "Anillin": ("log", 10.0, 8, "p99"),
    "mad2": ("log", 6.0, 4, "abs"),
    "nodsRNA": ("intensity", 4.0, 3, "abs"),
}

FRACTION_GRID = np.concatenate(
    [np.arange(0.02, 1.01, 0.01), np.arange(1.02, 4.01, 0.04)]
)
ABSOLUTE_GRID = np.arange(4.0, 81.0, 0.5)


def read_counts_file(path: Path) -> list[tuple[str, float]]:
    """Return (image_name, average_human_count) rows from a BBBC002 table."""
    rows: list[tuple[str, float]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        header = next(reader)
        ncols = len(header)
        for row in reader:
            if not row or not row[0].strip():
                continue
            name = row[0].strip()
            if name.endswith(".TIF") or name.endswith(".tif"):
                name = name[:-4]
            if ncols >= 3 and len(row) >= 3:
                vals = [float(row[1]), float(row[2])]
                label = float(np.mean(vals))
            elif len(row) >= 2:
                label = float(row[1])
            else:
                label = float("nan")
            rows.append((name, label))
    return rows


def group_name(image_name: str) -> str:
    """Extract the condition token from e.g. CPvalid1_Anillin_40x_Tiles_..."""
    parts = image_name.split("_")
    if len(parts) >= 2:
        return parts[1]
    return "default"


def peak_response(image: np.ndarray, mode: str, sigma: float, sep: int) -> np.ndarray:
    """Return sorted response values of local maxima in a detector response."""
    if mode == "log":
        response = -ndi.gaussian_laplace(image, sigma) * (sigma ** 2)
    elif mode == "intensity":
        response = ndi.gaussian_filter(image, sigma)
    elif mode == "dog":
        response = ndi.gaussian_filter(image, sigma) - ndi.gaussian_filter(
            image, sigma * 1.6
        )
    else:
        raise ValueError(f"Unknown detector mode: {mode}")

    size = 2 * int(sep) + 1
    local_max = ndi.maximum_filter(response, size=size)
    candidate = response == local_max
    labels, n = ndi.label(candidate)
    if n == 0:
        return np.empty(0, dtype=np.float32)
    # One representative response per connected plateau of maxima.
    reps = ndi.maximum(response, labels, index=np.arange(1, n + 1))
    return np.sort(np.asarray(reps, dtype=np.float64))


def image_stat(image: np.ndarray, norm: str) -> float:
    if norm == "p99":
        return float(np.percentile(image, 99))
    if norm == "p995":
        return float(np.percentile(image, 99.5))
    if norm == "p999":
        return float(np.percentile(image, 99.9))
    if norm == "max":
        return float(image.max())
    if norm == "top":
        return float(np.sort(image.ravel())[-500:].mean())
    raise ValueError(f"Unknown normalisation: {norm}")


def load_image(directory: Path, name: str) -> np.ndarray:
    path = directory / "drosophila_kc167_1_images" / (name + ".TIF")
    return np.asarray(Image.open(path), dtype=np.float32)


def train_and_predict() -> list[int]:
    train_rows = read_counts_file(TRAIN_DIR / "BBBC002_v1_counts.txt")
    test_rows = read_counts_file(TEST_DIR / "BBBC002_v1_counts.txt")

    # --- Training: learn the decision threshold of every group -------------
    group_train: dict[str, list[tuple[np.ndarray, float]]] = {}
    for name, label in train_rows:
        group_train.setdefault(group_name(name), []).append(
            (load_image(TRAIN_DIR, name), label)
        )

    thresholds: dict[str, float] = {}
    for grp, items in group_train.items():
        mode, sigma, sep, norm = GROUP_CONFIG.get(
            grp, ("log", 8.0, 4, "abs")
        )
        peak_values = []
        scales = []
        for image, _ in items:
            peaks = peak_response(image, mode, sigma, sep)
            if norm == "abs":
                peak_values.append(peaks)
                scales.append(1.0)
            else:
                st = image_stat(image, norm)
                peak_values.append(peaks)
                scales.append(st)
        labels = np.array([label for _, label in items], dtype=np.float64)
        grid = ABSOLUTE_GRID if norm == "abs" else FRACTION_GRID

        best_mae = None
        best_threshold = float(grid[0])
        for th in grid:
            preds = np.array(
                [
                    int(np.sum(peaks > th * scale))
                    for peaks, scale in zip(peak_values, scales)
                ],
                dtype=np.float64,
            )
            mae = float(np.mean(np.abs(preds - labels)))
            if best_mae is None or mae < best_mae:
                best_mae = mae
                best_threshold = float(th)
        thresholds[grp] = best_threshold

    # --- Prediction on the test split --------------------------------------
    predictions: list[int] = []
    for name, _ in test_rows:
        grp = group_name(name)
        mode, sigma, sep, norm = GROUP_CONFIG.get(grp, ("log", 8.0, 4, "abs"))
        if grp in thresholds:
            th = thresholds[grp]
        else:
            # Fallback: use any learned threshold from the closest/default group.
            th = next(iter(thresholds.values()), 15.0)
        image = load_image(TEST_DIR, name)
        peaks = peak_response(image, mode, sigma, sep)
        if norm == "abs":
            cutoff = th
        else:
            cutoff = th * image_stat(image, norm)
        count = int(np.sum(peaks > cutoff))
        predictions.append(count)
    return predictions


def main() -> None:
    predictions = train_and_predict()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["count"])
        for value in predictions:
            writer.writerow([int(value)])
    print(f"Wrote {len(predictions)} predictions to {OUTPUT}")


if __name__ == "__main__":
    main()
