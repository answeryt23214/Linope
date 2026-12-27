"""Run non-negative matrix factorization on the conscientiousness views."""

from pathlib import Path

import numpy as np
from sklearn.decomposition import NMF


def factorize(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Factorize ``matrix`` as W @ H.T with non-negative W and H."""
    matrix = np.asarray(matrix, dtype=np.float64)
    n_components = min(matrix.shape)

    model = NMF(
        n_components=n_components,
        init="nndsvda",
        solver="cd",
        beta_loss="frobenius",
        tol=1e-8,
        max_iter=10000,
        random_state=42,
    )
    W = model.fit_transform(matrix)
    H = model.components_.T
    return np.asarray(W, dtype=np.float64), np.asarray(H, dtype=np.float64)


def main() -> None:
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "jnmf_data"
    results_dir = root / "pred_results"
    results_dir.mkdir(parents=True, exist_ok=True)

    x_high = np.load(data_dir / "X1_conscientiousness.npy")
    x_low = np.load(data_dir / "X2_conscientiousness.npy")

    W_high, H_high = factorize(x_high)
    W_low, H_low = factorize(x_low)

    outputs = {
        "fit_result_conscientiousness_W_high.npy": W_high,
        "fit_result_conscientiousness_W_low.npy": W_low,
        "fit_result_conscientiousness_H_high.npy": H_high,
        "fit_result_conscientiousness_H_low.npy": H_low,
    }
    for filename, array in outputs.items():
        np.save(results_dir / filename, array)

    for label, x, W, H in (
        ("X1/high", x_high, W_high, H_high),
        ("X2/low", x_low, W_low, H_low),
    ):
        relative_error = np.linalg.norm(x - W @ H.T) / np.linalg.norm(x)
        print(f"{label}: W={W.shape}, H={H.shape}, relative error={relative_error:.3e}")


if __name__ == "__main__":
    main()
