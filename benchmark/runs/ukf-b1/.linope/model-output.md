# ASI-Bench 机器人跟踪 B1 · 六轮模型输出

任务 `robotics.ukf_bearing_only_tracking` · `seed31415` · `deepseek-flash`

共 6 轮、9 次工具调用。下文按时间列出全部对外正文和工具参数。每轮的「原始记录」可直接打开本机归档。第 6 轮的 Python 源码按原有换行展示。

[结构化输出](model-output.json) · [第 6 轮](#turn6) · [内核最终返回](answer.json) · [评分报告](score.json)

## 任务入口

测试脚本先启动调度器，然后用 `load tool 3 with model` 提交题目。第 2 轮模型启动写入进程，第 6 轮才调用写入工具。两次操作的参数不同。

<a id="turn1"></a>

## 第 1 轮 · 查询进程

[原始记录](file_system/records/batch_656ab907e272d958/00000000/rec_e9a21422fd131108.json) · `tool_calls` · 输入 2896 tokens，输出 30 tokens

> 我会先查看工作区及可用工具。

### process_list  ·  `call_00_ET_LtTl3LYUQBcbT48ntjZj4397`

```json
{}
```

<a id="turn2"></a>

## 第 2 轮 · 启动读文件、写文件和代码执行进程

[原始记录](file_system/records/batch_805376db4fad4e22/00000000/rec_0322c15f0cb54846.json) · `tool_calls` · 输入 2994 tokens，输出 176 tokens

### process_start  ·  `call_00_R1qhhlMXeqVkpjLqhZzc9369`

```json
{
  "capability": "tools.read"
}
```

### process_start  ·  `call_01_zOjXDYIegRMygKzly1fP9277`

```json
{
  "capability": "tools.write"
}
```

内核向模型返回的启动结果

```json
{
  "processes": [
    {
      "capability": "tools.write",
      "instance_id": "fe8ae6be3fddbbe6fd2e7e9d850176fb-5",
      "pid": 5
    }
  ]
}
```

### process_start  ·  `call_02_crTGljB40ZGqWfuBwXvH7931`

```json
{
  "capability": "tools.run_code"
}
```

<a id="turn3"></a>

## 第 3 轮 · 读取任务配置并尝试运行代码

[原始记录](file_system/records/batch_05401ef2231e2170/00000000/rec_1ee8688c34299b78.json) · `tool_calls` · 输入 4019 tokens，输出 182 tokens

### read  ·  `call_00_ET_pE6Z1EzCbUCRRdOWqxuv3554`

```json
{
  "file_path": "data/task_info.json",
  "pid": 4,
  "with_model": true
}
```

### run_code  ·  `call_01_ET_iAfhiY32NwnHHLA14Hkg2984`

```json
{
  "code": "const r = await tools.run_code({pid:6, with_model:false, code:\"\", description:\"noop\"});\n",
  "description": "Check workspace layout and data files",
  "pid": 6,
  "with_model": true
}
```

<a id="turn4"></a>

## 第 4 轮 · 启动 PowerShell 进程

[原始记录](file_system/records/batch_2ee3d368aa27bf8a/00000000/rec_2f61f14bdd19a83e.json) · `tool_calls` · 输入 4704 tokens，输出 105 tokens

### process_start  ·  `call_00_hYA8huJIz0Kyr25EAFb89967`

```json
{
  "capability": "tools.pwsh"
}
```

<a id="turn5"></a>

## 第 5 轮 · 检查目录和输入数组

[原始记录](file_system/records/batch_312225b670758831/00000000/rec_97ef71dbf074ce2a.json) · `tool_calls` · 输入 5207 tokens，输出 203 tokens

### pwsh  ·  `call_00_ET_fRnCVBnXtoTribMEUyXC1714`

```json
{
  "command": "Get-ChildItem -Force | Select-Object Mode,Length,Name; Write-Output '---'; Get-ChildItem data | Select-Object Length,Name; Write-Output '---'; python -c \"import numpy as np; z=np.load('data/bearing_obs.npy'); print(z.shape, z.dtype, z[:6]); x0=np.load('data/x0.npy'); P0=np.load('data/P0.npy'); print(x0.shape, x0, P0.shape); print(P0)\"",
  "description": "Inspect workspace and data arrays",
  "pid": 7,
  "with_model": true
}
```

<a id="turn6"></a>

## 第 6 轮 · 请求写入分析程序

[原始记录](file_system/history/objects/a17beed282f166088ec58c7026f3d58ce3feddeaa7bd1e68705e4f26c8c7b7b2.json) · `tool_calls` · 输入 5661 tokens，输出 3498 tokens

> 现在我会按规定的 UKF 实现写入 `analysis.py`。

### write  ·  `call_00_HZcaRx72cfLD3fp3Fu706238`

本次实际传递的参数只有 `pid`、`with_model`、`content`。下方逐项列出。文件名只出现在模型正文中，调用参数缺少 `file_path`。

**pid**  `5`　　**with_model**  `false`

**content**  ·  6392 个字符

```python
"""Robust bearing-only UKF for a coordinated-turn target.

Reads data/ and writes:
  state_history.npy               [T+1, 4]
  covariance_history.npy          [T+1, 4, 4]
  measurement_outlier_prob.npy    [T]

Uses only numpy + the standard library. Run with no CLI arguments.
"""

import json
import os

import numpy as np

# ----------------------------------------------------------------------
# Configuration (values fixed by the task statement)
# ----------------------------------------------------------------------
DT = 0.142
OMEGA = 0.2455
PROCESS_POS_STD = 0.05
PROCESS_VEL_STD = 0.3485
BEARING_STD = 0.0471
R_MEAS = 0.00221841
ALPHA = 0.001
BETA = 2.0
KAPPA = 0.0
OUTLIER_GATE_NIS = 27.2907
OBSERVER_X = 0.0
OBSERVER_Y = 0.0

DATA_DIR = "data"
N = 4  # state dimension


def wrap_pi(a):
    """Wrap angle(s) to (-pi, pi]."""
    return (np.asarray(a) + np.pi) % (2.0 * np.pi) - np.pi


def motion(x):
    """Coordinated-turn state transition for a single state vector."""
    omega = OMEGA
    dt = DT
    theta = omega * dt
    c, s = np.cos(theta), np.sin(theta)

    px, py, vx, vy = x
    if abs(omega) < 1e-12:
        p_next = np.array([px + dt * vx, py + dt * vy])
        v_next = np.array([vx, vy])
    else:
        A = np.array([[s / omega, -(1.0 - c) / omega],
                      [(1.0 - c) / omega, s / omega]])
        p = np.array([px, py]) + A @ np.array([vx, vy])
        Rot = np.array([[c, -s], [s, c]])
        v_next = Rot @ np.array([vx, vy])
        p_next = p
    return np.array([p_next[0], p_next[1], v_next[0], v_next[1]])


def measurement(x):
    """Bearing measurement function h(x)."""
    return np.arctan2(x[1] - OBSERVER_Y, x[0] - OBSERVER_X)


def unscented_weights():
    n = N
    lam = ALPHA ** 2 * (n + KAPPA) - n
    Wm = np.full(2 * n + 1, 1.0 / (2.0 * (n + lam)))
    Wc = np.full(2 * n + 1, 1.0 / (2.0 * (n + lam)))
    Wm[0] = lam / (n + lam)
    Wc[0] = lam / (n + lam) + (1.0 - ALPHA ** 2 + BETA)
    return lam, Wm, Wc


def make_sigma_points(mean, cov, lam):
    """Scaled unscented sigma points via Cholesky of (n+lam)*P."""
    n = N
    P = 0.5 * (cov + cov.T)
    scale = (n + lam) * P
    # Ensure the scaled covariance is positive semidefinite.
    jitter = 0.0
    L = None
    for _ in range(12):
        try:
            L = np.linalg.cholesky(scale + jitter * np.eye(n))
            break
        except np.linalg.LinAlgError:
            # try progressively larger jitter (relative to problem scale)
            base = max(1.0, float(np.max(np.abs(np.diag(scale)))))
            jitter = 1e-12 * base if jitter == 0.0 else jitter * 10.0
    if L is None:
        # Last resort: eigen-decomposition based square root.
        w, V = np.linalg.eigh(scale)
        w = np.clip(w, 0.0, None)
        L = V @ np.diag(np.sqrt(w))

    mean = np.asarray(mean, dtype=float).reshape(n)
    sigmas = np.empty((2 * n + 1, n))
    sigmas[0] = mean
    for i in range(n):
        d = L[:, i]
        sigmas[1 + i] = mean + d
        sigmas[1 + n + i] = mean - d
    return sigmas


def psd_symmetrize(P, floor=1e-12):
    """Symmetrize and project to PSD (small eigenvalue floor)."""
    P = 0.5 * (P + P.T)
    w, V = np.linalg.eigh(P)
    if np.min(w) < floor:
        w = np.clip(w, floor, None)
        P = V @ np.diag(w) @ V.T
        P = 0.5 * (P + P.T)
    return P


def main():
    # ------------------------------------------------------------------
    # Load inputs
    # ------------------------------------------------------------------
    info_path = os.path.join(DATA_DIR, "task_info.json")
    if os.path.exists(info_path):
        with open(info_path, "r") as f:
            info = json.load(f)
    else:
        info = {}

    bearing = np.load(os.path.join(DATA_DIR, "bearing_obs.npy")).astype(float).reshape(-1)
    x0 = np.load(os.path.join(DATA_DIR, "x0.npy")).astype(float).reshape(N)
    P0 = np.load(os.path.join(DATA_DIR, "P0.npy")).astype(float).reshape(N, N)

    T = bearing.shape[0]

    lam, Wm, Wc = unscented_weights()

    Q = np.diag([PROCESS_POS_STD ** 2, PROCESS_POS_STD ** 2,
                 PROCESS_VEL_STD ** 2, PROCESS_VEL_STD ** 2]) * DT
    R = R_MEAS

    state_hist = np.zeros((T + 1, N))
    cov_hist = np.zeros((T + 1, N, N))
    outlier_prob = np.zeros(T)

    x = x0.copy()
    P = psd_symmetrize(P0.copy())

    state_hist[0] = x
    cov_hist[0] = P

    for k in range(T):
        # ---------------- Predict ----------------
        sig = make_sigma_points(x, P, lam)
        sig_f = np.empty_like(sig)
        for i in range(sig.shape[0]):
            sig_f[i] = motion(sig[i])

        x_pred = Wm @ sig_f
        dX = sig_f - x_pred
        P_pred = (dX * Wc[:, None]).T @ dX + Q
        P_pred = psd_symmetrize(P_pred)

        # ---------------- Update ----------------
        # Regenerate sigma points around the predicted moments.
        sig_p = make_sigma_points(x_pred, P_pred, lam)

        z_sig = np.empty(sig_p.shape[0])
        for i in range(sig_p.shape[0]):
            z_sig[i] = measurement(sig_p[i])

        # Circular mean of predicted measurements.
        sin_sum = float(np.sum(Wm * np.sin(z_sig)))
        cos_sum = float(np.sum(Wm * np.cos(z_sig)))
        z_pred = float(np.arctan2(sin_sum, cos_sum))

        dz = wrap_pi(z_sig - z_pred)
        S = float(np.sum(Wc * dz * dz)) + R
        if not np.isfinite(S) or S <= 0.0:
            S = R

        y = float(wrap_pi(bearing[k] - z_pred))
        nis = (y * y) / S

        if nis > OUTLIER_GATE_NIS:
            # Transient false return: skip the measurement update.
            x = x_pred
            P = P_pred
            outlier_prob[k] = 1.0
        else:
            # Cross-covariance between state and measurement.
            dXp = sig_p - x_pred
            Pxz = (dXp * Wc[:, None]).T @ dz  # (N,)
            K = Pxz / S
            x = x_pred + K * y
            P = P_pred - np.outer(K, K) * S
            P = psd_symmetrize(P)
            outlier_prob[k] = 0.0

        state_hist[k + 1] = x
        cov_hist[k + 1] = P

    # ------------------------------------------------------------------
    # Save outputs
    # ------------------------------------------------------------------
    np.save("state_history.npy", state_hist)
    np.save("covariance_history.npy", cov_hist)
    np.save("measurement_outlier_prob.npy", outlier_prob)


if __name__ == "__main__":
    main()
```

## 内核最终返回

```json
{
  "tool_results": [
    {
      "result": {
        "error": "Missing parameter: file_path"
      },
      "tool_call_id": "call_00_HZcaRx72cfLD3fp3Fu706238"
    }
  ]
}
```

本轮只有一次工具调用。参数校验未通过，写入未执行。`with_model=false` 使这次错误只发给调用端，模型没有收到修正机会。

## 第 6 轮收到的工具声明

[本轮输入记录](file_system/history/objects/cc080c9181892cea8fa64b5b6c9645b6e48abdac24fe58e479be5a4a0b9d2e64.json)

```json
{
  "description": "tools.write (file_path, content): Create or fully replace a UTF-8 text file.",
  "name": "write",
  "parameters": {
    "properties": {
      "content": {
        "description": "Full UTF-8 text content to write.",
        "type": "string"
      },
      "file_path": {
        "description": "Path to write, resolved by the filesystem backend.",
        "type": "string"
      },
      "pid": {
        "description": "从 process_list 或启动结果中选择的就绪进程号",
        "minimum": 1,
        "type": "integer"
      },
      "with_model": {
        "description": "需要查看工具结果并继续任务时填 true。false 不回传实际结果。",
        "type": "boolean"
      }
    },
    "required": [
      "pid",
      "with_model",
      "file_path",
      "content"
    ],
    "type": "object"
  }
}
```
