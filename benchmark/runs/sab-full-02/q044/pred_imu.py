#!/usr/bin/env python3
"""
pred_imu.py -- Actigraphic analysis of wrist-worn IMU (accelerometer + gyroscope)
data recorded during a night's sleep, to estimate three sleep endpoints:

    * sleep_onset          : time the subject fell asleep (start of the main sleep period)
    * wake_onset           : time the subject woke up  (start of the final awakening)
    * total_sleep_duration : duration spent asleep between the two endpoints

Output
------
pred_results/imu_pred.json with (at least) the keys
    "sleep_onset", "wake_onset", "total_sleep_duration"

Method (standard actigraphy-style "wake detection", e.g. Cole-Kripke / Sadeh family)
-----------------------------------------------------------------------------------
1. The raw signals are aggregated into 30 s epochs (the conventional actigraphy
   epoch).  For every epoch the activity intensity is quantified with
       - the standard deviation of the accelerometer magnitude  (movement energy)
       - the standard deviation of the gyroscope magnitude       (rotation energy)
   Both standard deviations are ~0 while the subject lies still and rise by 1-3
   orders of magnitude during a body movement (posture shift, scraping, getting
   up), which makes them a very clean and sensor-scale independent activity index.
2. A robust, data driven "movement threshold" is derived from the noise floor of
   the night itself:  thr = median + k * MAD  (median absolute deviation), so the
   detector auto-calibrates to the sensor noise and to the sampling device.
   An epoch is flagged as *active* when either index is above its threshold.
3. Active epochs are grouped into movement bouts, and bouts separated by less than
   GAP_TOLERANCE (5 min) of quiet are merged into one cluster of wakefulness
   (short quiet gaps inside an awake cluster are just lying still while awake).
4. wake_onset  = start of the last such cluster that runs into the end of the
   recording (i.e. the final, sustained awakening; a cluster must contain at
   least MIN_WAKE_ACTIVE active epochs / MIN_WAKE_SPAN minutes so that a single
   isolated twitch at the very end of the recording is not taken as awakening).
5. sleep_onset = start of the first sufficiently long quiet (sleep) run of the
   recording; when the recording starts while the subject is already motionless
   this correctly resolves to the first usable sample of the recording (i.e. the
   subject was already asleep before the logger was started).
6. total_sleep_duration = wake_onset - sleep_onset (time in bed asleep), and the
   wake-after-sleep-onset (WASO) time is reported as additional information.

Usage
-----
    python pred_imu.py
    python pred_imu.py --data benchmark/datasets/sleep_imu_data/sleep_data.pkl \
                       --out  pred_results/imu_pred.json
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
from pathlib import Path

import warnings

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=DeprecationWarning)

# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #
DEFAULT_DATA = "benchmark/datasets/sleep_imu_data/sleep_data.pkl"
DEFAULT_OUT = "pred_results/imu_pred.json"

EPOCH_SECONDS = 30          # actigraphy epoch length (seconds)
EPOCH = pd.Timedelta(seconds=EPOCH_SECONDS)
MAD_K = 6.0          # threshold = median + MAD_K * MAD  (robust noise floor)
MIN_QUIET_RUN_MIN = 10.0   # a quiet run must last >= 10 min to count as sleep
GAP_TOL_MIN = 5.0          # quiet gaps < 5 min do not interrupt an awake cluster
MIN_WAKE_ACTIVE_EPOCHS = 4    # at least 2 min of movement ...
MIN_WAKE_SPAN_MIN = 10.0      # ... spread over at least 10 min => real awakening


# --------------------------------------------------------------------------- #
# loading
# --------------------------------------------------------------------------- #
def load_imu(path: str | os.PathLike) -> pd.DataFrame:
    """Load the pickled IMU data and return a DataFrame indexed by a DatetimeIndex."""
    with open(path, "rb") as fh:
        obj = pickle.load(fh)

    if isinstance(obj, pd.DataFrame):
        df = obj
    elif isinstance(obj, dict):                      # dict of DataFrames / arrays
        frames = [v for v in obj.values() if isinstance(v, pd.DataFrame)]
        if not frames:
            raise ValueError("no DataFrame found in the pickled object")
        df = pd.concat(frames).sort_index()
    elif isinstance(obj, (list, tuple)):
        df = pd.concat([o for o in obj if isinstance(o, pd.DataFrame)]).sort_index()
    else:
        raise ValueError(f"unsupported pickled object: {type(obj)!r}")

    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]

    # make sure we have a DatetimeIndex
    if not isinstance(df.index, pd.DatetimeIndex):
        time_col = next((c for c in df.columns
                         if c in ("time", "timestamp", "datetime", "date")), None)
        if time_col is not None:
            df.index = pd.to_datetime(df.pop(time_col))
        else:
            raise ValueError("no datetime index / time column found")
    if df.index.tz is not None:
        df.index = df.index.tz_convert(df.index.tz)  # no-op, keeps local time & offset
    df = df[~df.index.duplicated(keep="first")].sort_index()
    df = df.select_dtypes(include=[np.number])
    return df


def pick_columns(df: pd.DataFrame):
    """Return (acc columns, gyro columns) present in the frame."""
    acc = [c for c in df.columns if c.startswith("acc") or c.startswith("a_")]
    gyr = [c for c in df.columns if c.startswith("gyr") or c.startswith("g_")
           or "gyro" in c]
    if len(acc) < 3 or len(gyr) < 3:
        # fall back on column order: first three = gyro, last three = acc
        cols = list(df.columns)
        if len(cols) >= 6:
            gyr, acc = cols[:3], cols[3:6]
        else:
            raise ValueError(f"cannot identify acc/gyro columns: {cols}")
    return acc[:3], gyr[:3]


# --------------------------------------------------------------------------- #
# epoch features
# --------------------------------------------------------------------------- #
def epoch_features(df: pd.DataFrame) -> pd.DataFrame:
    acc_c, gyr_c = pick_columns(df)
    acc_mag = np.linalg.norm(df[acc_c].to_numpy(dtype=float), axis=1)
    gyr_mag = np.linalg.norm(df[gyr_c].to_numpy(dtype=float), axis=1)

    sig = pd.DataFrame({"acc_mag": acc_mag, "gyr_mag": gyr_mag}, index=df.index)
    res = pd.DataFrame({
        "acc_std": sig["acc_mag"].resample(EPOCH).std(),
        "gyr_std": sig["gyr_mag"].resample(EPOCH).std(),
        "gyr_mean": sig["gyr_mag"].resample(EPOCH).mean(),
        "n_samples": sig["acc_mag"].resample(EPOCH).count(),
    })
    return res.dropna()


def robust_threshold(values: pd.Series, k: float = MAD_K) -> float:
    """median + k * 1.4826 * MAD  (auto-calibrated noise floor)."""
    v = np.asarray(values, dtype=float)
    med = np.median(v)
    mad = np.median(np.abs(v - med))
    sigma = 1.4826 * mad
    thr = med + k * sigma
    if not np.isfinite(thr) or thr <= 0:
        thr = med * 3.0
    return float(max(thr, 1e-9))


def detect_active(feat: pd.DataFrame) -> pd.Series:
    """Boolean per epoch: True = movement / wake-ish activity."""
    thr_acc = robust_threshold(feat["acc_std"])
    thr_gyr = robust_threshold(feat["gyr_std"])
    active = (feat["acc_std"] > thr_acc) | (feat["gyr_std"] > thr_gyr)
    return active.fillna(False)


# --------------------------------------------------------------------------- #
# movement bouts / clusters
# --------------------------------------------------------------------------- #
def to_clusters(active: pd.Series, gap_tol_min: float) -> list[dict]:
    """Group active epochs into clusters, merging gaps shorter than gap_tol_min."""
    times = active.index
    idx = np.flatnonzero(active.to_numpy())
    if idx.size == 0:
        return []
    epoch_len = EPOCH
    clusters: list[dict] = []
    cur_start = cur_end = times[idx[0]]
    n_act = 1
    for j in idx[1:]:
        t = times[j]
        gap = t - (cur_end + epoch_len)          # quiet gap between the bouts
        if gap <= pd.Timedelta(minutes=gap_tol_min):
            cur_end = t
            n_act += 1
        else:
            clusters.append({"start": cur_start,
                             "end": cur_end + epoch_len,
                             "n_active": n_act})
            cur_start = cur_end = t
            n_act = 1
    clusters.append({"start": cur_start,
                     "end": cur_end + epoch_len,
                     "n_active": n_act})
    return clusters


# --------------------------------------------------------------------------- #
# endpoints
# --------------------------------------------------------------------------- #
def compute_endpoints(df: pd.DataFrame, verbose: bool = True) -> dict:
    feat = epoch_features(df)
    active = detect_active(feat)
    thr_acc = robust_threshold(feat["acc_std"])
    thr_gyr = robust_threshold(feat["gyr_std"])

    t_start = df.index[0]
    t_end = df.index[-1]
    clusters = to_clusters(active, GAP_TOL_MIN)

    if verbose:
        print(f"data: {t_start} -> {t_end}  "
              f"({(t_end - t_start).total_seconds()/3600:.2f} h, "
              f"{len(feat)} epochs of {EPOCH})")
        print(f"noise floor thresholds: acc_std>{thr_acc:.4f}, gyr_std>{thr_gyr:.4f}")
        print(f"active epochs: {int(active.sum())}/{len(active)}, "
              f"movement clusters: {len(clusters)}")

    # ---- wake onset -------------------------------------------------------
    # walk backwards from the end of the recording: the terminal cluster of
    # wakefulness (bouts chained by quiet gaps <= GAP_TOL_MIN) is the awakening.
    wake_onset = None
    if clusters:
        last = clusters[-1]
        span_min = (last["end"] - last["start"]).total_seconds() / 60.0
        engaged = (last["n_active"] >= MIN_WAKE_ACTIVE_EPOCHS and
                   span_min >= MIN_WAKE_SPAN_MIN)
        # the terminal cluster must actually contain the end of the recording
        # (within a tolerance) to be interpreted as the awakening
        near_end = (t_end - last["end"]).total_seconds() / 60.0 <= 2.0 * GAP_TOL_MIN
        if engaged and near_end:
            wake_onset = last["start"]
    if wake_onset is None:
        # fall back: first sustained disturbance in the last third of the night
        for c in clusters:
            span = (c["end"] - c["start"]).total_seconds() / 60.0
            if c["start"] > t_start + (t_end - t_start) / 3 \
                    and span >= MIN_WAKE_SPAN_MIN:
                wake_onset = c["start"]
        if wake_onset is None:
            wake_onset = t_start + (t_end - t_start) * 0.95  # very last resort

    # ---- sleep onset ------------------------------------------------------
    # first quiet (sleep) run that lasts at least MIN_QUIET_RUN_MIN inside the
    # interval [t_start, wake_onset)
    quiet = ~active
    quiet = quiet[quiet.index < wake_onset]
    min_epochs = int(round(MIN_QUIET_RUN_MIN * 60 / EPOCH_SECONDS))
    sleep_onset = None
    run_len = 0
    for t, q in quiet.items():
        if q:
            if run_len == 0:
                run_start = t
            run_len += 1
            if run_len >= min_epochs:
                sleep_onset = run_start
                break
        else:
            run_len = 0
    if sleep_onset is None:
        sleep_onset = t_start
    if sleep_onset < t_start:
        sleep_onset = t_start

    # ---- durations --------------------------------------------------------
    total_seconds = (wake_onset - sleep_onset).total_seconds()

    # wake after sleep onset (movement inside the sleep period)
    waso_mask = active[(active.index >= sleep_onset) & (active.index < wake_onset)]
    waso_seconds = float(waso_mask.sum()) * EPOCH_SECONDS
    nb = to_clusters(waso_mask, GAP_TOL_MIN)
    nb = [c for c in nb if c["start"] < wake_onset]
    if verbose:
        print(f"movement clusters inside the sleep period: {len(nb)}")
        print(f"WASO (epochs flagged active): {waso_seconds/60:.1f} min")
        print(f"sleep_onset = {sleep_onset}")
        print(f"wake_onset  = {wake_onset}")
        print(f"total_sleep_duration = {total_seconds:.1f} s "
              f"= {total_seconds/3600:.3f} h")

    return {
        "sleep_onset": sleep_onset,
        "wake_onset": wake_onset,
        "total_seconds": float(total_seconds),
        "sleep_seconds_excl_waso": float(total_seconds - waso_seconds),
        "waso_seconds": waso_seconds,
        "n_movements": len(nb),
        "thr_acc": thr_acc,
        "thr_gyr": thr_gyr,
    }


def _iso(ts: pd.Timestamp) -> str:
    return ts.floor("s").isoformat()


def _hms(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m {s:02d}s"


# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default=DEFAULT_DATA, help="path to sleep_data.pkl")
    ap.add_argument("--out", default=DEFAULT_OUT, help="output JSON path")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    df = load_imu(args.data)
    res = compute_endpoints(df, verbose=not args.quiet)

    payload = {
        # ---- required keys -------------------------------------------------
        "sleep_onset": _iso(res["sleep_onset"]),
        "wake_onset": _iso(res["wake_onset"]),
        "total_sleep_duration": round(res["total_seconds"], 1),  # seconds
        # ---- convenience / documentation -----------------------------------
        "total_sleep_duration_unit": "seconds",
        "total_sleep_duration_seconds": round(res["total_seconds"], 1),
        "total_sleep_duration_minutes": round(res["total_seconds"] / 60.0, 1),
        "total_sleep_duration_hours": round(res["total_seconds"] / 3600.0, 3),
        "total_sleep_duration_formatted": _hms(res["total_seconds"]),
        "total_sleep_duration_excl_waso_seconds": round(
            res["sleep_seconds_excl_waso"], 1),
        "waso_seconds": round(res["waso_seconds"], 1),
        "n_movements_during_sleep": res["n_movements"],
        "method": ("30 s actigraphy epochs; activity = std of |acc| and std of |gyr|; "
                   "robust median+6*MAD threshold; wake onset = start of the "
                   "terminal sustained movement cluster; sleep onset = start of the "
                   "first >=10 min quiet run; total_sleep_duration = "
                   "wake_onset - sleep_onset"),
        "timezone": str(df.index.tz) if df.index.tz is not None else "naive",
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
        fh.write("\n")

    if not args.quiet:
        print(f"\nwritten: {out}")
        print(json.dumps({k: payload[k] for k in
                          ("sleep_onset", "wake_onset",
                           "total_sleep_duration",
                           "total_sleep_duration_formatted")},
                         indent=2))


if __name__ == "__main__":
    main()
