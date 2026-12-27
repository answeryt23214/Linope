"""Causal UKF for bearing-only target tracking with a coordinated-turn model.

Reads inputs from ./data and writes:
  state_history.npy              [T+1, 4]
  covariance_history.npy         [T+1, 4, 4]
  measurement_outlier_prob.npy   [T]
"""

import json
import os

import numpy as np


def wrap_pi(a):
    """Wrap angle(s) to [-pi, pi)."""
    return (a + np.pi) % (2.0 * np.pi) - np.pi


def make_psd(P, jitter=1e-12):
    """Symmetrize and enforce positive semidefiniteness with tiny jitter."""
    P = 0.5 * (P + P.T)
    n = P.shape[0]
    for k in range(12):
        try:
            L = np.linalg.cholesky(P)
            return P, L
        except np.linalg.LinAlgError:
            P = P + np.eye(n) * (jitter * (10.0 ** k))
            P = 0.5 * (P + P.T)
    w, V = np.linalg.eigh(P)
    w = np.maximum(w, jitter)
    P = (V * w) @ V.T
    P = 0.5 * (P + P.T)
    return P, np.linalg.cholesky(P)


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base, "data")

    with open(os.path.join(data_dir, "task_info.json"), "r", encoding="utf-8") as f:
        info = json.load(f)

    dt = float(info.get("dt", 0.142))
    obs_x = float(info.get("observer_x", 0.0))
    obs_y = float(info.get("observer_y", 0.0))

    process_pos_std = 0.05
    process_vel_std = 0.3485
    bearing_std = 0.0471
    measurement_variance = 0.00221841

    turn_rate = 0.2455
    alpha = 0.001
    beta = 2.0
    kappa = 0.0
    outlier_gate_nis = 27.2907

    z_all = np.load(os.path.join(data_dir, "bearing_obs.npy")).astype(np.float64).reshape(-1)
    x = np.load(os.path.join(data_dir, "x0.npy")).astype(np.float64).reshape(4)
    P = np.load(os.path.join(data_dir, "P0.npy")).astype(np.float64).reshape(4, 4)
    T = int(info.get("T_steps", z_all.shape[0]))
    T = min(T, z_all.shape[0])

    n = 4
    lam = alpha * alpha * (n + kappa) - n
    c = n + lam
    Wm = np.full(2 * n + 1, 1.0 / (2.0 * c))
    Wc = np.full(2 * n + 1, 1.0 / (2.0 * c))
    Wm[0] = lam / c
    Wc[0] = lam / c + (1.0 - alpha * alpha + beta)

    Q = np.diag([
        process_pos_std ** 2,
        process_pos_std ** 2,
        process_vel_std ** 2,
        process_vel_std ** 2,
    ]) * dt
    R = measurement_variance

    theta = turn_rate * dt
    ct = np.cos(theta)
    st = np.sin(theta)
    tiny = 1e-8
    if abs(turn_rate) < tiny:
        A = dt * np.eye(2)
        Rot = np.eye(2)
    else:
        A = np.array([
            [st / turn_rate, -(1.0 - ct) / turn_rate],
            [(1.0 - ct) / turn_rate, st / turn_rate],
        ])
        Rot = np.array([[ct, -st], [st, ct]])

    def sigma_points(mean, cov):
        cov, L = make_psd(cov)
        spread = np.sqrt(c) * L
        pts = np.empty((2 * n + 1, n))
        pts[0] = mean
        for i in range(n):
            pts[1 + i] = mean + spread[:, i]
            pts[1 + n + i] = mean - spread[:, i]
        return pts, cov

    def propagate(pts):
        out = np.empty_like(pts)
        for i in range(pts.shape[0]):
            p = pts[i, 0:2]
            v = pts[i, 2:4]
            p_next = p + A @ v
            v_next = Rot @ v
            out[i] = np.concatenate([p_next, v_next])
        return out

    def measure(pts):
        return np.arctan2(pts[:, 1] - obs_y, pts[:, 0] - obs_x)

    state_history = np.zeros((T + 1, 4))
    covariance_history = np.zeros((T + 1, 4, 4))
    outlier_prob = np.zeros(T)

    P = 0.5 * (P + P.T)
    state_history[0] = x
    covariance_history[0] = P

    for k in range(T):
        # --- Predict ---
        pts, P = sigma_points(x, P)
        pts_pred = propagate(pts)

        x_pred = np.sum(Wm[:, None] * pts_pred, axis=0)
        dx = pts_pred - x_pred
        P_pred = (dx.T * Wc) @ dx + Q
        P_pred = 0.5 * (P_pred + P_pred.T)

        # --- Sigma points of prediction ---
        pts_u, P_pred = sigma_points(x_pred, P_pred)
        z_pts = measure(pts_u)

        sin_sum = np.sum(Wm * np.sin(z_pts))
        cos_sum = np.sum(Wm * np.cos(z_pts))
        z_pred = np.arctan2(sin_sum, cos_sum)

        dz = wrap_pi(z_pts - z_pred)
        S = float(np.sum(Wc * dz * dz) + R)
        S = max(S, 1e-12)

        y = float(wrap_pi(z_all[k] - z_pred))
        nis = y * y / S

        if nis > outlier_gate_nis:
            x = x_pred
            P = P_pred
            outlier_prob[k] = 0.99
            state_history[k + 1] = x
            covariance_history[k + 1] = P
            continue

        # --- Cross covariance and Kalman update ---
        dxu = pts_u - x_pred
        Pxz = (dxu.T * Wc) @ dz[:, None]
        K = Pxz / S

        x = x_pred + K[:, 0] * y
        P = P_pred - S * (K @ K.T)
        P = 0.5 * (P + P.T)
        P, _ = make_psd(P)

        outlier_prob[k] = 0.01
        state_history[k + 1] = x
        covariance_history[k + 1] = P

    np.save(os.path.join(base, "state_history.npy"), state_history)
    np.save(os.path.join(base, "covariance_history.npy"), covariance_history)
    np.save(os.path.join(base, "measurement_outlier_prob.npy"), outlier_prob)


if __name__ == "__main__":
    main()
