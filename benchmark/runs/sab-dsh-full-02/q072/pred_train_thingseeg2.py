"""Train a subject-to-subject EEG translation model (Sub 01 -> Sub 03)
on the preprocessed THINGS-EEG2 data and generate Sub 03 test EEG from
the Sub 01 test EEG.

The preprocessed training arrays have shape (17 channels, 16540 trials, 200
time points), where each set of 10 consecutive trials is one repeated-image
block.  The test array has shape (17 channels, 200 trials, 200 time points)
and is already trial-averaged in the same manner.  We therefore first average
the training trials into 1654 clean blocks, then fit a regularized linear
cross-subject mapping in a smoothed, variance-normalized feature space.
Several regularized models with different temporal smoothing strengths are
averaged to reduce variance.  The final prediction is saved to
pred_results/eeg2eeg_sub01tosub03_pred.npy.
"""

from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d


N_CHANNELS = 17
N_TIME = 200
N_TRIALS_TRAIN = 16540
N_REPS = 10
N_BLOCKS = N_TRIALS_TRAIN // N_REPS

# Models are (clip_mad, input_sigma, target_sigma, ridge_alpha).
ENSEMBLE_MODELS = [
    (4.0, 10.0, 3.0, 0.5),
    (4.0, 12.0, 5.0, 0.6),
    (4.0, 6.0, 2.0, 0.4),
    (3.5, 10.0, 4.0, 0.7),
    (4.0, 15.0, 3.0, 0.8),
]

# Calibrated by 5-fold cross-validation on the training blocks.  A value just
# below 1 compensates for the residual shrinkage of ridge regression and
# minimizes expected test MSE.
FINAL_SCALE = 0.941


def load_block_averaged(path: Path) -> np.ndarray:
    """Average each contiguous block of 10 training trials.

    Returns an array of shape (N_CHANNELS, N_BLOCKS, N_TIME), float32.
    Chunked reading keeps memory usage modest.
    """
    arr = np.load(path, mmap_mode="r")
    if arr.shape != (N_CHANNELS, N_TRIALS_TRAIN, N_TIME):
        raise ValueError(f"Unexpected training shape for {path}: {arr.shape}")

    out = np.empty((N_CHANNELS, N_BLOCKS, N_TIME), dtype=np.float32)
    chunk_blocks = 128
    for start in range(0, N_BLOCKS, chunk_blocks):
        end = min(start + chunk_blocks, N_BLOCKS)
        chunk = np.asarray(
            arr[:, start * N_REPS : end * N_REPS, :], dtype=np.float32
        )
        out[:, start:end, :] = chunk.reshape(
            N_CHANNELS, end - start, N_REPS, N_TIME
        ).mean(axis=2)
    return out


def smooth_features(mat: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian smooth each channel's 200-point time series."""
    if sigma <= 0:
        return mat
    n = mat.shape[0]
    arr = mat.reshape(n, N_CHANNELS, N_TIME)
    arr = gaussian_filter1d(arr, sigma=sigma, axis=2, mode="nearest")
    return arr.reshape(n, -1)


def fit_and_predict(
    x_res: np.ndarray,
    y_res: np.ndarray,
    x_test_res: np.ndarray,
    clip_mad: float,
    sigma_x: float,
    sigma_y: float,
    alpha: float,
):
    """Fit one dual ridge model and return its raw-scale test residual."""
    # Robustly down-weight extreme artifact spikes in the Sub 01 signal.
    med = np.median(x_res, axis=0)
    mad = np.median(np.abs(x_res - med), axis=0) * 1.4826 + 1e-12
    x_clipped = np.clip(x_res, med - clip_mad * mad, med + clip_mad * mad)
    x_test_clipped = np.clip(
        x_test_res, med - clip_mad * mad, med + clip_mad * mad
    )

    x_train = smooth_features(x_clipped, sigma_x)
    y_train = smooth_features(y_res, sigma_y)
    x_test = smooth_features(x_test_clipped, sigma_x)

    # Per feature-time normalization in both train and test.
    scale_x = x_train.std(axis=0) + 1e-12
    x_train = x_train / scale_x
    x_test = x_test / scale_x

    mean_x = x_train.mean(axis=0)
    x_train -= mean_x
    x_test -= mean_x

    mean_y = y_train.mean(axis=0)
    y_train -= mean_y

    # Dual ridge solution: W = X^T (X X^T + lambda I)^-1 Y.
    gram = x_train @ x_train.T
    lam = alpha * np.trace(gram) / len(gram)
    gram.flat[:: len(gram) + 1] += lam
    coef = np.linalg.solve(gram, y_train)

    return x_test @ x_train.T @ coef + mean_y


def main() -> None:
    root = Path(__file__).resolve().parent
    dataset_dir = root / "benchmark" / "datasets" / "thingseeg2"
    out_path = root / "pred_results" / "eeg2eeg_sub01tosub03_pred.npy"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Load and block-average the paired training data.
    sub01_blocks = load_block_averaged(dataset_dir / "train" / "sub01.npy")
    sub03_blocks = load_block_averaged(dataset_dir / "train" / "sub03.npy")

    # Shape for fitting: (trials, channels * time).
    a_train = (
        sub01_blocks.transpose(1, 0, 2).reshape(N_BLOCKS, -1).astype(np.float64)
    )
    c_train = (
        sub03_blocks.transpose(1, 0, 2).reshape(N_BLOCKS, -1).astype(np.float64)
    )

    mean_sub01 = a_train.mean(axis=0)
    mean_sub03 = c_train.mean(axis=0)
    x_res = a_train - mean_sub01
    y_res = c_train - mean_sub03

    # Load the 200-block Sub 01 test set and remove the training Sub 01 mean.
    test01 = np.load(dataset_dir / "test" / "sub01.npy").astype(np.float64)
    if test01.shape != (N_CHANNELS, 200, N_TIME):
        raise ValueError(f"Unexpected test shape: {test01.shape}")
    x_test_res = (
        test01.transpose(1, 0, 2).reshape(test01.shape[1], -1) - mean_sub01
    )

    # Average the predictions of the diverse regularized mappings.
    pred_res = np.zeros_like(x_test_res)
    for clip_mad, sigma_x, sigma_y, alpha in ENSEMBLE_MODELS:
        pred_res += fit_and_predict(
            x_res,
            y_res,
            x_test_res,
            clip_mad,
            sigma_x,
            sigma_y,
            alpha,
        )
    pred_res /= len(ENSEMBLE_MODELS)

    # Add the learned Sub 03 baseline response and calibrate the residual scale.
    pred = mean_sub03[None, :] + FINAL_SCALE * pred_res
    pred = pred.reshape(test01.shape[1], N_CHANNELS, N_TIME).transpose(1, 0, 2)

    np.save(out_path, pred.astype(np.float64))
    print(f"Saved {out_path} with shape {pred.shape}, dtype {pred.dtype}")


if __name__ == "__main__":
    main()
