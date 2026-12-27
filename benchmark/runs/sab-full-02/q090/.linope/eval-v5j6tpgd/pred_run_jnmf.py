"""Standalone non-negative matrix factorization for the JNMF dataset.

Loads X1 and X2 from benchmark/datasets/jnmf_data and factorizes each as
    X1 ~= W_high @ H_high.T
    X2 ~= W_low  @ H_low.T
with non-negative factor matrices, then stores the results in pred_results/.
"""

from pathlib import Path
import numpy as np


def nmf_multiplicative(X, rank, n_iter=3000, seed=0):
    """Fallback multiplicative-update NMF using only NumPy."""
    rng = np.random.default_rng(seed)
    eps = np.finfo(np.float64).eps
    W = rng.random((X.shape[0], rank), dtype=np.float64) + eps
    H = rng.random((X.shape[1], rank), dtype=np.float64) + eps
    for _ in range(n_iter):
        W *= (X @ H) / (W @ (H.T @ H) + eps)
        H *= (X.T @ W) / (H @ (W.T @ W) + eps)
    return W, H


def factorize(X, rank):
    """Factorize X ~= W @ H.T with non-negative W and H."""
    try:
        from sklearn.decomposition import NMF

        model = NMF(
            n_components=rank,
            init="nndsvda",
            solver="cd",
            max_iter=5000,
            tol=1e-7,
            random_state=0,
        )
        W = model.fit_transform(X)
        H = model.components_.T
    except Exception:
        W, H = nmf_multiplicative(X, rank)

    W = np.maximum(np.asarray(W, dtype=np.float64), 0.0)
    H = np.maximum(np.asarray(H, dtype=np.float64), 0.0)
    return W, H


def main():
    root = Path(__file__).resolve().parent
    data_dir = root / "benchmark" / "datasets" / "jnmf_data"
    out_dir = root / "pred_results"
    out_dir.mkdir(parents=True, exist_ok=True)

    X1 = np.load(data_dir / "X1_conscientiousness.npy")
    X2 = np.load(data_dir / "X2_conscientiousness.npy")

    # No latent rank is prescribed in the task; use a high but still reduced
    # rank for each matrix so the non-negative products closely approximate X.
    rank_high = max(1, min(X1.shape) - 1)
    rank_low = max(1, min(X2.shape) - 1)

    W_high, H_high = factorize(X1, rank_high)
    W_low, H_low = factorize(X2, rank_low)

    for name, arr in [
        ("W_high", W_high),
        ("H_high", H_high),
        ("W_low", W_low),
        ("H_low", H_low),
    ]:
        np.save(out_dir / f"fit_result_conscientiousness_{name}.npy", arr)

    for label, X, W, H in [
        ("X1", X1, W_high, H_high),
        ("X2", X2, W_low, H_low),
    ]:
        rel_err = np.linalg.norm(X - W @ H.T) / np.linalg.norm(X)
        print(f"{label}: W={W.shape}, H={H.shape}, relative_error={rel_err:.6f}")


if __name__ == "__main__":
    main()
