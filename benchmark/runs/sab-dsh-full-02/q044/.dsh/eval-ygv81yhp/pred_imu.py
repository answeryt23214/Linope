"""Estimate sleep endpoints from wrist-worn IMU data.

The program reads ``sleep_data.pkl`` (a pandas DataFrame indexed by time with
3-axis gyroscope and accelerometer columns), detects sustained movement and
quiescence bouts, and writes sleep onset, wake onset, and total sleep duration
to ``pred_results/imu_pred.json``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd


def _contiguous_runs(mask: np.ndarray):
    """Return (start, end_exclusive, length) for True runs in a 1-D mask."""
    if len(mask) == 0:
        return []
    padded = np.concatenate(([False], mask.astype(bool), [False]))
    diff = np.diff(padded.astype(np.int8))
    starts = np.flatnonzero(diff == 1)
    ends = np.flatnonzero(diff == -1)
    return [(int(s), int(e), int(e - s)) for s, e in zip(starts, ends)]


def estimate_sleep_endpoints(df: pd.DataFrame) -> dict:
    """Detect sleep onset and wake onset from IMU activity."""
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("DataFrame index must be a DatetimeIndex")

    df = df.sort_index()
    acc = df[["acc_x", "acc_y", "acc_z"]].to_numpy(dtype=np.float64)
    gyr = df[["gyr_x", "gyr_y", "gyr_z"]].to_numpy(dtype=np.float64)

    acc_mag = np.linalg.norm(acc, axis=1)
    gyr_mag = np.linalg.norm(gyr, axis=1)

    # A sample is considered active when angular velocity is clearly above the
    # stationary sensor bias/noise floor, or acceleration departs strongly from
    # normal gravity. This rejects brief micro-movements during sleep while
    # retaining posture changes and waking activity.
    active_sample = (gyr_mag > 10.0) | (acc_mag > 15.0) | (acc_mag < 2.0)

    # Aggregate to one-second epochs using max activity within each second.
    active = (
        pd.Series(active_sample, index=df.index)
        .resample("1s")
        .max()
        .fillna(False)
        .astype(bool)
    )
    times = active.index
    is_active = active.to_numpy()
    is_quiet = ~is_active

    active_runs = _contiguous_runs(is_active)
    quiet_runs = _contiguous_runs(is_quiet)

    # Merge active bursts separated by short pauses (<=15 s) when measuring the
    # significance of a movement bout.
    merged_active = []
    for start, end, length in active_runs:
        if merged_active and start - merged_active[-1][1] <= 15:
            merged_active[-1] = (merged_active[-1][0], end, end - merged_active[-1][0])
        else:
            merged_active.append((start, end, length))

    def has_preceding_burst(quiet_start: int, min_burst_sec: int = 5) -> bool:
        for start, end, length in merged_active:
            if end <= quiet_start and quiet_start - end <= 30 and length >= min_burst_sec:
                return True
        return False

    # Sleep onset: beginning of the first substantial quiet bout that follows a
    # distinct posture/movement transition. The opening quiescent segment is
    # treated as pre-sleep rest/settling rather than automatically as sleep.
    sleep_idx = None
    for start, end, length in quiet_runs:
        if length < 15 * 60:
            continue
        if start == 0:
            continue
        if has_preceding_burst(start):
            sleep_idx = start
            break

    if sleep_idx is None:
        # Fallback: first quiet bout of at least 30 minutes.
        for start, end, length in quiet_runs:
            if length >= 30 * 60:
                sleep_idx = start
                break
    if sleep_idx is None:
        sleep_idx = 0

    # Wake onset: first active epoch after the final sustained quiet bout that
    # precedes the terminal waking activity.
    wake_idx = None
    long_quiet = [r for r in quiet_runs if r[2] >= 5 * 60 and r[0] > sleep_idx]
    for start, end, length in reversed(long_quiet):
        # Find the next active run after this quiet run.
        following_active = [r for r in active_runs if r[0] >= end]
        if not following_active:
            continue
        candidate = following_active[0][0]
        # Require the post-quiet activity to be more than a short twitch.
        tail_active = is_active[candidate:]
        # Terminal wake contains substantial activity in the remaining record.
        if tail_active.sum() >= 60:
            wake_idx = candidate
            break

    if wake_idx is None:
        # Fallback: start of the last active run.
        wake_idx = active_runs[-1][0] if active_runs else len(times) - 1

    sleep_onset = pd.Timestamp(times[sleep_idx])
    wake_onset = pd.Timestamp(times[wake_idx])
    duration_seconds = float((wake_onset - sleep_onset).total_seconds())
    if duration_seconds < 0:
        duration_seconds = 0.0

    return {
        "sleep_onset": sleep_onset.isoformat(),
        "wake_onset": wake_onset.isoformat(),
        "total_sleep_duration": round(duration_seconds, 3),
    }


def main() -> None:
    root = Path(__file__).resolve().parent
    data_path = root / "benchmark" / "datasets" / "sleep_imu_data" / "sleep_data.pkl"
    out_path = root / "pred_results" / "imu_pred.json"

    with open(data_path, "rb") as f:
        df = pd.read_pickle(f)

    result = estimate_sleep_endpoints(df)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
