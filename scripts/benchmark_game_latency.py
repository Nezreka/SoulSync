"""Compare camera-measured input-to-photon latency on matched setups.

Run python -m scripts.benchmark_game_latency trials.csv. See
Support/STREAMING-BENCHMARKS.md for the recording and scoring protocol.
"""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import TextIO

CLIENTS = {"pc": "moonlight", "playstation": "chiaki", "emulator": "direct"}
COLUMNS = ("setup", "source", "client", "camera_fps", "press_frame", "response_frame")
MIN_TRIALS = 30


def _stats(samples: list[float]) -> dict:
    ordered = sorted(samples)
    return {
        "trials": len(samples),
        "median_ms": statistics.median(samples),
        "p95_ms": ordered[math.ceil(0.95 * len(samples)) - 1],
        "p99_ms": ordered[math.ceil(0.99 * len(samples)) - 1],
    }


def compare(file: TextIO) -> list[dict]:
    reader = csv.DictReader(file)
    if not reader.fieldnames or set(reader.fieldnames) != set(COLUMNS):
        raise ValueError(f"expected columns {', '.join(COLUMNS)}")
    groups = defaultdict(lambda: defaultdict(list))
    for line, row in enumerate(reader, 2):
        if None in row or any(v is None or not v.strip() for v in row.values()):
            raise ValueError(f"row {line} has missing or extra data")
        setup, source, client = (row[field].strip() for field in COLUMNS[:3])
        if source not in CLIENTS or client not in ("soulsync", CLIENTS[source]):
            raise ValueError(f"row {line} has an incompatible client or source")
        try:
            fps = float(row["camera_fps"])
            start = int(row["press_frame"])
            end = int(row["response_frame"])
        except ValueError as exc:
            raise ValueError(f"invalid camera measurement on row {line}") from exc
        if not math.isfinite(fps) or fps <= 0 or start < 0 or end < start:
            raise ValueError(f"invalid camera measurement on row {line}")
        groups[setup, source, fps][client].append((end - start) * 1000 / fps)

    if not groups:
        raise ValueError("no camera measurements")
    results = []
    for (setup, source, fps), samples in sorted(groups.items()):
        native = CLIENTS[source]
        if set(samples) != {"soulsync", native}:
            raise ValueError(f"{setup} needs both soulsync and {native} at {fps:g} camera fps")
        ours, theirs = _stats(samples["soulsync"]), _stats(samples[native])
        result = {
            "setup": setup,
            "source": source,
            "camera_frame_ms": 1000 / fps,
            "comparison": native,
            "soulsync": ours,
            "baseline": theirs,
            "small_sample": min(ours["trials"], theirs["trials"]) < MIN_TRIALS,
            "p99_small_sample": min(ours["trials"], theirs["trials"]) < 100,
            "p99_difference_ms": ours["p99_ms"] - theirs["p99_ms"],
            "median_difference_ms": ours["median_ms"] - theirs["median_ms"],
            "p95_difference_ms": ours["p95_ms"] - theirs["p95_ms"],
        }
        results.append(result)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path)
    args = parser.parse_args()
    try:
        with args.trials.open(encoding="utf-8-sig", newline="") as file:
            print(json.dumps(compare(file), indent=2, allow_nan=False))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
