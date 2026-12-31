"""Bounded server-side preparation timings for the admin debug report.

Each stage records the last 256 observations in milliseconds in this
process. No media names, URLs, users, or session keys are retained.
"""
from collections import deque
from math import ceil
from threading import Lock
from time import perf_counter

_lock = Lock()
_samples = {name: deque(maxlen=256) for name in (
    "track_resolve", "track_response", "song_probe", "song_slot", "song_ffmpeg", "song_hit", "song_wait",
    "guide_inputs", "guide_fingerprint", "guide_schedule", "guide_build", "channel_build", "channel_timeout",
    "hls_hit", "hls_miss", "hls_session", "hls_wait", "hls_store",
)}


def record(stage: str, start: float) -> None:
    elapsed = (perf_counter() - start) * 1000
    with _lock:
        _samples[stage].append(elapsed)


def snapshot() -> dict:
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
