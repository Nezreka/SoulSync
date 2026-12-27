"""Regression checks for concurrent conversion, cache pressure and diagnostics."""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from core.player import hls_cast as hls, song_convert as songs, timings


def test_simultaneous_prefetch_and_play_share_one_probe(monkeypatch):
    calls = []
    waiting = threading.Event()
    release = threading.Event()

    def probe(ffprobe, path):
        calls.append(path)
        waiting.set()
        assert release.wait(5)
        return songs.Facts(codec="aac")

    monkeypatch.setattr(songs, "_memo", {})
    monkeypatch.setattr(songs, "_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(songs, "_remembered", lambda *a: (None, None))
    monkeypatch.setattr(songs, "_remember", lambda *a: None)
    monkeypatch.setattr(songs, "probe", probe)
    with ThreadPoolExecutor(max_workers=8) as pool:
        reads = [pool.submit(songs._facts, "one", 100, 120, "a") for _ in range(8)]
        assert waiting.wait(5)
        release.set()
        assert [task.result().codec for task in reads] == ["aac"] * 8
    assert calls == ["one"]
    songs._facts("one", 100, 121, "b")
    assert calls == ["one", "one"]


def test_full_segment_cache_reuses_walk_and_spares_touched_files(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    monkeypatch.setattr(hls, "segment_cache_dir", lambda: root)
    monkeypatch.setattr(hls, "_segment_cache_cap_bytes", lambda: 32)
    monkeypatch.setattr(hls, "_store_root_tracked", None)
    monkeypatch.setattr(hls, "_store_total_bytes", None)
    monkeypatch.setattr(hls, "_store_oldest", [])
    source = tmp_path / "input"
    source.write_bytes(b"xx")
    for i in range(16):
        path = hls._store_path("abc", i)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"ts")
        os.utime(path, (1000 + i, 1000 + i))
    walks = []
    real = type(root).rglob

    def walk(path, pattern):
        walks.append(path)
        return real(path, pattern)

    monkeypatch.setattr(type(root), "rglob", walk)
    assert hls._store_put("abc", 16, source)
    assert not hls._store_path("abc", 0).exists()
    assert hls._store_get("abc", 1)
    for i in range(17, 26):
        assert hls._store_put("abc", i, source)
    assert hls._store_path("abc", 1).is_file()
    assert not hls._store_path("abc", 2).is_file()
    assert len(walks) <= 2
    assert hls.segment_cache_usage()["bytes"] == 32
    assert hls.clear_segment_cache() == 16
    assert not hls._store_oldest
    source.write_bytes(bytes(33))
    assert hls._store_put("abc", 1, source) is None
    assert hls.segment_cache_usage()["bytes"] == 0


def test_failed_segment_replacement_keeps_original_and_cleans_temp(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    monkeypatch.setattr(hls, "segment_cache_dir", lambda: root)
    monkeypatch.setattr(hls, "_segment_cache_cap_bytes", lambda: 32)
    monkeypatch.setattr(hls, "_store_root_tracked", None)
    monkeypatch.setattr(hls, "_store_total_bytes", None)
    monkeypatch.setattr(hls, "_store_oldest", [])
    source = tmp_path / "input"
    source.write_bytes(b"old")
    original = hls._store_put("abc", 0, source)
    source.write_bytes(b"replacement")

    def fail(src, dest):
        raise PermissionError("file busy")

    monkeypatch.setattr(hls.os, "replace", fail)
    assert hls._store_put("abc", 0, source) is None
    assert original.read_bytes() == b"old"
    assert not list(root.rglob("*.tmp"))
    assert hls._store_total_bytes == 3


def test_timings_are_bounded_and_contain_only_durations(monkeypatch):
    from collections import deque
    monkeypatch.setattr(timings, "_samples", {"song_wait": deque(maxlen=256)})
    monkeypatch.setattr(timings, "perf_counter", lambda: 100)
    for i in range(1, 301):
        timings.record("song_wait", 100 - i / 1000)
    assert timings.snapshot() == {"song_wait": {
        "samples": 256, "p50_ms": 172.0, "p95_ms": 288.0, "max_ms": 300.0,
    }}
