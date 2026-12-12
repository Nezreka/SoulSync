"""Large-library memory and speed: provenance precheck, upgradable refresh window."""
import sqlite3
import time



def _conn():
    return sqlite3.connect(":memory:")


def test_download_basename_precheck_matches_like_semantics():
    from database.music_database import _download_basename_may_match, _download_basenames
    _download_basenames.clear()
    conn = _conn()
    conn.execute("CREATE TABLE track_downloads (id INTEGER PRIMARY KEY, file_path TEXT)")
    conn.execute("INSERT INTO track_downloads(file_path) VALUES ('/m/A/Song One.flac'), ('C:\\x\\Two.mp3')")
    cur = conn.cursor()
    assert _download_basename_may_match(cur, "song one.FLAC")
    assert _download_basename_may_match(cur, "Two.mp3")
    assert not _download_basename_may_match(cur, "Three.mp3")
    assert _download_basename_may_match(cur, "Thr_e.mp3")      # wildcard: LIKE decides
    conn.execute("INSERT INTO track_downloads(file_path) VALUES ('/m/Three.mp3')")
    assert _download_basename_may_match(cur, "Three.mp3")       # table changed: reread


def test_upgradable_refresh_waits_for_expensive_counts(monkeypatch):
    from core.library2 import artist_reader
    started = []
    monkeypatch.setattr(artist_reader, "_refresh_in_background", lambda key, owner: started.append(key))
    artist_reader._upgrade_cache.clear()
    now = time.monotonic()
    artist_reader._upgrade_cache[("db", "")] = {"at": now, "cost": 120.0}
    artist_reader._upgrade_cache[("db2", "")] = {"at": now, "cost": 0.1}
    artist_reader._upgrade_cache[("db3", "")] = {"at": now - 5000, "cost": 120.0}
    artist_reader.refresh_upgradable_counts()
    assert sorted(started) == [("db2", ""), ("db3", "")]
    artist_reader._upgrade_cache.clear()
