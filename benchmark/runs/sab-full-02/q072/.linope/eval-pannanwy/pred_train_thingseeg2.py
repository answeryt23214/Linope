"""
EEG2EEG subject-to-subject neural representation translation for THINGS-EEG2.

Train a spatio-temporal regularized linear EEG2EEG model that maps preprocessed
EEG responses of Subject 01 to those of Subject 03, then translate the Subject 01
test trials into Subject 03 test EEG signals.

Pipeline
--------
1. Load paired training trials (Sub 01 -> Sub 03) and the Sub 01 test trials.
2. Standardize every input (channel, time) feature using training statistics and
   center target signals by the Sub 03 training mean ERP.
3. Fit a full spatio-temporal ridge regression model.  The weight matrix jointly
   learns cross-subject spatial mixing and temporal filtering over the 200-sample
   epoch.
4. Estimate the out-of-fold prediction/target covariance with 5-fold
   cross-validation and calibrate the amplitude of the trial-specific residual
   prediction on the (cleaner, repetition-averaged) test trials.  Target-test
   noise is independent of the prediction, so the least-squares optimal scale is
   Cov(pred, target) / Var(pred); the target covariance is estimated out-of-fold
   from the paired training data while the prediction variance is measured on
   the actual test inputs.
5. Save the translated Sub 03 test EEG to
   pred_results/eeg2eeg_sub01tosub03_pred.npy.
"""

import os
import time
import numpy as np


# ----------------------------------------------------------------------------- #
# Configuration
# ----------------------------------------------------------------------------- #
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT_DIR, "benchmark", "datasets", "thingseeg2")
TRAIN_SUB01 = os.path.join(DATA_DIR, "train", "sub01.npy")
TRAIN_SUB03 = os.path.join(DATA_DIR, "train", "sub03.npy")
TEST_SUB01 = os.path.join(DATA_DIR, "test", "sub01.npy")
OUT_DIR = os.path.join(ROOT_DIR, "pred_results")
OUT_PATH = os.path.join(OUT_DIR, "eeg2eeg_sub01tosub03_pred.npy")

RIDGE_ALPHA = 0.3        # relative ridge regularization strength
N_OOF_FOLDS = 5          # folds used to estimate out-of-fold covariance
RANDOM_SEED = 0


# ----------------------------------------------------------------------------- #
# Helpers
# ----------------------------------------------------------------------------- #
def load_eeg(path):
    """Load a (channels, trials, time) array -> (trials, channels, time) float64."""
    arr = np.load(path, mmap_mode="r")
    # Expected layout: (C, N, T).  Keep memory compact during the transpose.
    return np.asarray(arr, dtype=np.float32).transpose(1, 0, 2).copy()


def ridge_fit_from_gram(G, B, alpha):
    """Return ridge weights W = (G + lambda I)^-1 B, lambda scaled to trace(G)."""
    d = G.shape[0]
    lam = alpha * np.trace(G) / d
    A = G + lam * np.eye(d, dtype=np.float64)
    return np.linalg.solve(A, B)


# ----------------------------------------------------------------------------- #
# Main
# ----------------------------------------------------------------------------- #
def main():
    t_start = time.time()
    print("[1/6] Loading data ...", flush=True)

    X_train = load_eeg(TRAIN_SUB01)   # (N_train, C, T)
    Y_train = load_eeg(TRAIN_SUB03)   # (N_train, C, T)
    X_test = load_eeg(TEST_SUB01)     # (N_test,  C, T)

    n_train, n_chan, n_time = X_train.shape
    n_test = X_test.shape[0]
    d = n_chan * n_time
    print(f"    train: {X_train.shape}, test: {X_test.shape}", flush=True)

    # Flatten (channel, time) into feature / target dimensions.
    Xf = X_train.reshape(n_train, d).astype(np.float64)
    Yf = Y_train.reshape(n_train, d).astype(np.float64)
    Xtf = X_test.reshape(n_test, d).astype(np.float64)
    del X_train, Y_train

    # -------------------------------------------------------------------------
    # [2/6] Fit training statistics and standardized/centered matrices
    # -------------------------------------------------------------------------
    print("[2/6] Preprocessing and building Gram matrices ...", flush=True)
    mu_x = Xf.mean(axis=0, keepdims=True)
    sx = Xf.std(axis=0, keepdims=True) + 1e-8
    mu_y = Yf.mean(axis=0, keepdims=True)

    Xs = (Xf - mu_x) / sx          # standardized input, centered
    Yc = Yf - mu_y                  # centered target (Sub 03)
    Xts = (Xtf - mu_x) / sx         # standardized test input
    del Xf, Yf, Xtf

    G_full = Xs.T @ Xs              # (D, D)
    B_full = Xs.T @ Yc              # (D, D)
    print(f"    Gram matrices done in {time.time() - t_start:.1f}s", flush=True)

    # -------------------------------------------------------------------------
    # [3/6] Full-data ridge EEG2EEG model
    # -------------------------------------------------------------------------
    print(f"[3/6] Fitting EEG2EEG ridge model (alpha={RIDGE_ALPHA}) ...", flush=True)
    W_full = ridge_fit_from_gram(G_full, B_full, RIDGE_ALPHA)

    # Standardized-space prediction on the test set (still centered output).
    pred_test_resid = Xts @ W_full
    var_test_pred = float(np.mean(pred_test_resid * pred_test_resid))
    print(f"    test prediction variance (centered): {var_test_pred:.4e}", flush=True)
    del W_full

    # -------------------------------------------------------------------------
    # [4/6] Out-of-fold estimate of covariance between prediction and target
    # -------------------------------------------------------------------------
    print(f"[4/6] Estimating out-of-fold prediction/target covariance "
          f"({N_OOF_FOLDS} folds) ...", flush=True)
    rng = np.random.RandomState(RANDOM_SEED)
    perm = rng.permutation(n_train)
    folds = np.array_split(perm, N_OOF_FOLDS)

    cov_sum = 0.0
    sq_err_sum = 0.0
    target_sq_sum = 0.0
    pred_sq_sum = 0.0

    for fi, val_idx in enumerate(folds):
        Xv = Xs[val_idx]
        Yv = Yc[val_idx]

        # Gram of the held-out fold; subtract from full Gram to obtain train-fold Gram.
        G_val = Xv.T @ Xv
        B_val = Xv.T @ Yv
        G_fold = G_full - G_val
        B_fold = B_full - B_val
        del G_val, B_val

        W_fold = ridge_fit_from_gram(G_fold, B_fold, RIDGE_ALPHA)
        Pv = Xv @ W_fold
        del W_fold

        cov_sum += float(np.sum(Pv * Yv))
        sq_err_sum += float(np.sum((Pv - Yv) ** 2))
        target_sq_sum += float(np.sum(Yv * Yv))
        pred_sq_sum += float(np.sum(Pv * Pv))
        print(f"    fold {fi + 1}/{N_OOF_FOLDS} done ({time.time() - t_start:.1f}s)",
              flush=True)

    total_elems = float(n_train * d)
    cov_oof = cov_sum / total_elems
    mse_oof = sq_err_sum / total_elems
    target_var = target_sq_sum / total_elems
    pred_var = pred_sq_sum / total_elems
    oof_corr = cov_oof / (np.sqrt(pred_var * target_var) + 1e-30)
    print(f"    OOF residual MSE={mse_oof:.4e}, corr={oof_corr:.4f}, "
          f"cov={cov_oof:.4e}", flush=True)

    # -------------------------------------------------------------------------
    # [5/6] Amplitude calibration for the cleaner test inputs
    # -------------------------------------------------------------------------
    # The conditional signal covariance is stationary between the paired training
    # trials and the test trials; the test-input prediction variance is lower
    # because test trials are averaged over many more repetitions.  Scaling the
    # residual prediction to Cov/Var(pred_test) recovers the optimal test-time
    # regression amplitude (both for MSE and correlation).
    residual_scale = cov_oof / (var_test_pred + 1e-30)
    # Safety clamp: data-driven estimate should be near 1-2.
    residual_scale = float(np.clip(residual_scale, 0.5, 3.0))
    print(f"[5/6] Calibrated residual scale: {residual_scale:.4f}", flush=True)

    pred_std = mu_y + residual_scale * pred_test_resid
    pred = pred_std.reshape(n_test, n_chan, n_time).transpose(1, 0, 2)
    # -> (C, N_test, T) = (17, 200, 200)

    # -------------------------------------------------------------------------
    # [6/6] Save output
    # -------------------------------------------------------------------------
    os.makedirs(OUT_DIR, exist_ok=True)
    np.save(OUT_PATH, pred.astype(np.float64))
    print(f"[6/6] Saved translated Sub 03 EEG to:\n      {OUT_PATH}", flush=True)
    print(f"      shape={pred.shape}, dtype={pred.dtype}, "
          f"std={pred.std():.4e}, min={pred.min():.4e}, max={pred.max():.4e}",
          flush=True)
    print(f"Done in {time.time() - t_start:.1f}s", flush=True)


if __name__ == "__main__":
    main()
