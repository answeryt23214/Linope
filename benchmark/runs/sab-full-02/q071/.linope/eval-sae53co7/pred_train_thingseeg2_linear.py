"""Train a linear cross-subject EEG mapping (Sub 01 -> Sub 03) for THINGS-EEG2.

The training data contain 10 repeated epochs per training condition, while the
test set contains one averaged epoch per test condition.  We therefore average
the 10 repetitions of each training condition for both subjects, then fit a
linear (kernel ridge) mapping from flattened Sub 01 EEG representations to
flattened Sub 03 EEG representations.  The fitted mapping is applied to the
Sub 01 test set to generate Sub 03 EEG signals.
"""

import os
import numpy as np


DATA_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "benchmark", "datasets", "thingseeg2",
)
OUT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "pred_results", "linear_sub01tosub03_pred.npy",
)

N_REPEATS = 10
RIDGE_ALPHA = 1.0


def main():
    # Original arrays: (17 channels, n_trials, 200 time points)
    sub01_train = np.load(os.path.join(DATA_DIR, "train", "sub01.npy"))
    sub03_train = np.load(os.path.join(DATA_DIR, "train", "sub03.npy"))
    sub01_test = np.load(os.path.join(DATA_DIR, "test", "sub01.npy"))

    # Move to (n_trials, channels, time)
    x_tr = np.transpose(sub01_train, (1, 0, 2))
    y_tr = np.transpose(sub03_train, (1, 0, 2))
    x_te = np.transpose(sub01_test, (1, 0, 2))

    channels, n_time = x_tr.shape[1], x_tr.shape[2]
    n_conditions = x_tr.shape[0] // N_REPEATS
    if n_conditions * N_REPEATS != x_tr.shape[0]:
        raise ValueError("Training trials are not divisible by N_REPEATS")

    # Average consecutive repeated trials for each condition.
    x_cond = x_tr.reshape(n_conditions, N_REPEATS, channels, n_time).mean(axis=1)
    y_cond = y_tr.reshape(n_conditions, N_REPEATS, channels, n_time).mean(axis=1)

    x_cond = x_cond.reshape(n_conditions, -1)  # (1654, 3400)
    y_cond = y_cond.reshape(n_conditions, -1)
    x_test = x_te.reshape(x_te.shape[0], -1)   # (200, 3400)
    n_test = x_te.shape[0]

    # Center and standardize input features using training statistics.
    x_mean = x_cond.mean(axis=0, keepdims=True)
    y_mean = y_cond.mean(axis=0, keepdims=True)
    x_std = x_cond.std(axis=0, keepdims=True) + 1e-20

    x_train_s = (x_cond - x_mean) / x_std
    x_test_s = (x_test - x_mean) / x_std
    y_train_c = y_cond - y_mean

    # Kernel ridge regression (linear kernel) in the sample space.
    kernel = x_train_s @ x_train_s.T
    kernel_scale = np.trace(kernel) / kernel.shape[0]
    dual = kernel + (RIDGE_ALPHA * kernel_scale) * np.eye(kernel.shape[0])
    alpha_coef = np.linalg.solve(dual, y_train_c)

    pred = (x_test_s @ x_train_s.T) @ alpha_coef + y_mean
    pred = pred.reshape(n_test, channels, n_time)

    # Restore original array layout: (channels, n_trials, time).
    pred = np.transpose(pred, (1, 0, 2))

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    np.save(OUT_PATH, pred)
    print(f"Saved predictions with shape {pred.shape} to {OUT_PATH}")


if __name__ == "__main__":
    main()
