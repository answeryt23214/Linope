"""Linear cross-subject EEG mapping: Subject 01 -> Subject 03 (THINGS-EEG2).

Fits a linear model on paired preprocessed EEG trials from Sub 01 and Sub 03
using ridge regression, then translates the Sub 01 test trials into predicted
Sub 03 EEG signals.

Data layout:
    train/sub01.npy : (17 channels, 16540 trials, 200 time points)
    train/sub03.npy : (17 channels, 16540 trials, 200 time points)
    test/sub01.npy  : (17 channels, 200 trials, 200 time points)

Output:
    pred_results/linear_sub01tosub03_pred.npy : (17, 200, 200)
"""

import os
import numpy as np

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_ROOT = os.path.join(SCRIPT_DIR, "benchmark", "datasets", "thingseeg2")
TRAIN_SUB01 = os.path.join(DATA_ROOT, "train", "sub01.npy")
TRAIN_SUB03 = os.path.join(DATA_ROOT, "train", "sub03.npy")
TEST_SUB01 = os.path.join(DATA_ROOT, "test", "sub01.npy")
OUT_DIR = os.path.join(SCRIPT_DIR, "pred_results")
OUT_PATH = os.path.join(OUT_DIR, "linear_sub01tosub03_pred.npy")

# Ridge regularisation strength, relative to the mean diagonal of X^T X.
RIDGE_ALPHA = 1.0
CHUNK_SIZE = 500


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    x_train = np.load(TRAIN_SUB01, mmap_mode="r")
    y_train = np.load(TRAIN_SUB03, mmap_mode="r")
    x_test = np.load(TEST_SUB01, mmap_mode="r")

    n_channels, n_train, n_time = x_train.shape
    if y_train.shape != x_train.shape:
        raise ValueError(f"Train shapes differ: {x_train.shape} vs {y_train.shape}")

    n_features = n_channels * n_time

    # Accumulate centered normal equations in chunks:
    #   G = X_c^T X_c, H = X_c^T Y_c, where X_c and Y_c are mean-centered.
    g = np.zeros((n_features, n_features), dtype=np.float64)
    h = np.zeros((n_features, n_features), dtype=np.float64)
    sum_x = np.zeros(n_features, dtype=np.float64)
    sum_y = np.zeros(n_features, dtype=np.float64)

    for start in range(0, n_train, CHUNK_SIZE):
        end = min(start + CHUNK_SIZE, n_train)
        # (channels, trials, time) -> (trials, channels * time)
        xb = np.asarray(x_train[:, start:end, :], dtype=np.float64)
        yb = np.asarray(y_train[:, start:end, :], dtype=np.float64)
        xb = xb.transpose(1, 0, 2).reshape(end - start, n_features)
        yb = yb.transpose(1, 0, 2).reshape(end - start, n_features)

        sum_x += xb.sum(axis=0)
        sum_y += yb.sum(axis=0)
        g += xb.T @ xb
        h += xb.T @ yb

    mean_x = sum_x / n_train
    mean_y = sum_y / n_train

    # Center the accumulated matrices.
    g -= n_train * np.outer(mean_x, mean_x)
    h -= n_train * np.outer(mean_x, mean_y)
    g = 0.5 * (g + g.T)

    scale = np.trace(g) / n_features
    if scale <= 0:
        scale = 1.0
    g.flat[:: n_features + 1] += RIDGE_ALPHA * scale

    # Solve (G + lambda I) W = H.
    weights = np.linalg.solve(g, h)

    # Predict Sub 03 EEG for the Sub 01 test trials.
    n_test = x_test.shape[1]
    xt = np.asarray(x_test, dtype=np.float64)
    xt = xt.transpose(1, 0, 2).reshape(n_test, n_features)
    pred = (xt - mean_x) @ weights + mean_y

    # (trials, channels * time) -> (channels, trials, time)
    pred = pred.reshape(n_test, n_channels, n_time).transpose(1, 0, 2)

    np.save(OUT_PATH, pred)
    print(f"Saved predicted Sub 03 EEG to {OUT_PATH}")
    print(f"Prediction shape: {pred.shape}, dtype: {pred.dtype}")


if __name__ == "__main__":
    main()
