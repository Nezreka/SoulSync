"""Offline, synthetic comparisons. Run python -m scripts.benchmark_concurrent."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from unittest.mock import patch

from core.listening_scope import SHARED_OWNER, STATS_CACHE_RANGES
from core.player import hls_cast
from core.player.guide import channels, service
from database import connection_pool, timings
from database.music_database import MusicDatabase
from database.video_database import VideoDatabase


def measure(fn, n=7):
    times = []
    for _ in range(n):
        start = perf_counter()
        result = fn()
        times.append(1000 * (perf_counter() - start))
    return result, round(median(times), 2)


def setup(folder):
    # No server boot, real library, or provider credentials required.
    music = object.__new__(MusicDatabase)
    path = str(folder / "music.db")
    music._get_connection = lambda: sqlite3.connect(path)
    music._listening_owner = lambda profile: SHARED_OWNER
    with closing(music._get_connection()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE listening_history(profile_id INTEGER, played_at TIMESTAMP)")
        conn.execute("CREATE INDEX played ON listening_history(played_at)")
        conn.executemany("INSERT INTO listening_history VALUES (?, datetime('now', ?))",
                         ((SHARED_OWNER, f"-{i * 17} minutes") for i in range(50000)))
        conn.execute("CREATE TABLE progress(id INTEGER PRIMARY KEY, position INTEGER)")
        conn.commit()
    video = VideoDatabase(database_path=str(folder / "video.db"))
    sid = video.upsert_show_tree("plex", {
        "server_id": "series", "title": "Series", "tmdb_id": 100,
        "seasons": [{"season_number": season, "server_id": f"s{season}", "episodes": [
            {"episode_number": n, "server_id": f"e{season}-{n}", "title": str(n),
             "runtime_minutes": 25, "file": {"relative_path": f"{season}-{n}.mkv"}}
            for n in range(1, 51)]} for season in range(1, 21)]})
    return music, video, sid


def compare(music, video, sid):
    old, before = measure(lambda: {r: music.get_listening_clock(r) for r in STATS_CACHE_RANGES})
    new, after = measure(music.get_listening_clocks)
    assert old == new and new["all"]["total"] == 50000
    print("50k listens, four clocks (ms)", before, after)
    full, before = measure(lambda: video.show_detail(sid))
    small, after = measure(lambda: video.show_detail(sid, guide=True))
    assert len(channels.marathon_items(small)) == 1000
    assert channels.marathon_items(small) == channels.marathon_items(full)
    assert channels.marathon_seasons(small) == channels.marathon_seasons(full)
    print("1k episodes, show detail vs guide (ms)", before, after)
    print("show JSON bytes", len(json.dumps(full)), len(json.dumps(small)))

    wire = {"songs": [{"track_id": i, "duration_ms": 210000, "artist": str(i % 127),
                       "album_id": i // 12, "title": f"Song {i}"} for i in range(20000)]}
    raw = json.dumps(wire).encode()
    _, before = measure(lambda: service._fingerprint(wire))
    _, after = measure(lambda: service.WireInput(wire, raw).revision)
    print("20k songs, fingerprint only (ms)", before, after)


def mixed(music, video, sid):
    start = Barrier(5, timeout=30)
    sample = bytes(range(256)) * 2048
    segment = hls_cast._store_path("abcdef", 0)
    segment.parent.mkdir(parents=True)
    segment.write_bytes(sample)

    def playback():
        start.wait()
        for _ in range(50):
            hit = hls_cast._store_get("abcdef", 0)
            assert hit is not None and hit.read_bytes() == sample

    def listen():
        start.wait()
        with closing(music._get_connection()) as conn:
            for _ in range(50):
                assert len(conn.execute("SELECT played_at FROM listening_history "
                                        "ORDER BY played_at DESC LIMIT 20").fetchall()) == 20

    def shows():
        start.wait()
        for _ in range(20):
            assert len(channels.marathon_items(video.show_detail(sid, guide=True))) == 1000

    def aggregate():
        start.wait()
        for _ in range(3):
            assert music.get_listening_clocks()["all"]["total"] == 50000

    def progress():
        start.wait()
        with closing(music._get_connection()) as conn:
            for i in range(50):
                with conn:
                    conn.execute("INSERT OR REPLACE INTO progress VALUES (1,?)", (i,))
                if i % 10 == 0:
                    timings.checkpoint(conn, "PASSIVE")
            assert conn.execute("SELECT position FROM progress").fetchone()[0] == 49

    with ThreadPoolExecutor(5) as pool:
        jobs = [pool.submit(fn) for fn in (listen, shows, aggregate, progress, playback)]
        for job in jobs:
            job.result()
    print("mixed workload complete", timings.snapshot())


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        try:
            inputs = setup(Path(tmp))
            compare(*inputs)
            with (patch.object(hls_cast, "segment_cache_dir", return_value=Path(tmp) / "segments"),
                  patch.object(hls_cast, "_segment_cache_cap_bytes", return_value=1024 * 1024)):
                mixed(*inputs)
        finally:
            connection_pool.discard(str(Path(tmp) / "video.db"))
