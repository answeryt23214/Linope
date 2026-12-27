"""Compute Cold Face Test (CFT) parameters from the MIST3 heart-rate sheet.

The calculation follows the BioPsyKit CFT protocol defaults:
  * Baseline interval: [0, 60) seconds from the first heartbeat
  * CFT interval: [60, 180) seconds from the first heartbeat

The CFT onset is the third beat of the first bradycardic phase
(at least three consecutive beats below baseline) during the CFT interval.
"""

import json
from datetime import timedelta
from pathlib import Path

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parent
DATASET_PATH = ROOT / "benchmark" / "datasets" / "mist_hr" / "hr_sample_mist.xlsx"
OUTPUT_PATH = ROOT / "pred_results" / "cft_pred_results.json"

BASELINE_START_SEC = 0
BASELINE_DURATION_SEC = 60
CFT_DURATION_SEC = 120


def load_mist3_heart_rate(path: Path) -> list[tuple[object, float]]:
    """Load (time, heart_rate) rows from the MIST3 sheet."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    worksheet = workbook["MIST3"]
    rows = worksheet.iter_rows(values_only=True)
    header = next(rows)
    time_idx = header.index("time")
    hr_idx = header.index("Heart_Rate")

    data = []
    for row in rows:
        if row[time_idx] is None or row[hr_idx] is None:
            continue
        data.append((row[time_idx], float(row[hr_idx])))
    workbook.close()
    return data


def compute_cft_parameters(data: list[tuple[object, float]]) -> dict[str, float]:
    """Compute baseline HR, onset HR, and onset HR percentage."""
    first_time = data[0][0]
    baseline_end = first_time + timedelta(
        seconds=BASELINE_START_SEC + BASELINE_DURATION_SEC
    )
    cft_start = baseline_end
    cft_end = cft_start + timedelta(seconds=CFT_DURATION_SEC)

    baseline_values = [
        hr
        for time, hr in data
        if first_time + timedelta(seconds=BASELINE_START_SEC) <= time <= baseline_end
    ]
    if not baseline_values:
        raise ValueError("No heart-rate samples found in the baseline interval.")
    baseline_hr = sum(baseline_values) / len(baseline_values)

    cft_values = [
        hr for time, hr in data if cft_start <= time <= cft_end
    ]
    if not cft_values:
        raise ValueError("No heart-rate samples found in the CFT interval.")

    # Find consecutive runs of beats below baseline and keep runs of at least
    # three beats. The onset is the third beat of the first such run.
    bradycardic_beats = [hr < baseline_hr for hr in cft_values]
    onset_hr = None
    run_start = None
    for i, is_brady in enumerate(bradycardic_beats + [False]):
        if is_brady and run_start is None:
            run_start = i
        elif not is_brady and run_start is not None:
            if i - run_start >= 3:
                onset_hr = cft_values[run_start + 2]
                break
            run_start = None

    if onset_hr is None:
        raise ValueError(
            "No bradycardic phase with at least three consecutive beats found."
        )

    onset_hr_percent = (1.0 - onset_hr / baseline_hr) * 100.0
    return {
        "baseline_hr": float(baseline_hr),
        "onset_hr": float(onset_hr),
        "onset_hr_percent": float(onset_hr_percent),
    }


def main() -> None:
    data = load_mist3_heart_rate(DATASET_PATH)
    results = compute_cft_parameters(data)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
