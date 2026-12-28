"""Bounded aggregate SQLite latency samples. No SQL, paths or caller identifiers."""
from collections import deque
from math import ceil
from threading import Lock
from time import perf_counter

_lock = Lock()
_samples = {name: deque(maxlen=256) for name in (
    "checkout", "open_gate", "open", "transaction", "checkpoint_passive", "checkpoint_truncate",
    "checkpoint_other",
)}


def record(stage, start):
    elapsed = (perf_counter() - start) * 1000
    with _lock:
        _samples[stage].append(elapsed)


def checkpoint(conn, mode):
    start = perf_counter()
    try:
        return conn.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
    finally:
        name = str(mode).lower()
        record("checkpoint_" + (name if name in ("passive", "truncate") else "other"), start)


def snapshot():
    with _lock:
        values = {k: list(v) for k, v in _samples.items() if v}
    result = {}
    for name, samples in values.items():
        samples.sort()
        n = len(samples)
        result[name] = {
            "samples": n,
            "p50_ms": round(samples[ceil(n * .50) - 1], 2),
            "p95_ms": round(samples[ceil(n * .95) - 1], 2),
            "max_ms": round(samples[-1], 2),
        }
    return result
