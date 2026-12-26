"""what a song's file is comes with it: in the playable answer, and on the
bytes of a song that's loaded ahead. the player's quality chip was made for
these and never got them, so it said "FLAC" and never "FLAC 24/96"."""

from __future__ import annotations

import json
import sqlite3

import pytest
from flask import Flask

from core.player import playable as P
from core.player.playable import Source


@pytest.fixture
def client(monkeypatch, tmp_path):
    import api.player_stream as S
    from core.player import transcode as T
    f = tmp_path / "song.flac"
    f.write_bytes(bytes(range(256)) * 8)
    ids = {"hires": 1, "lossy": 2, "unknown": 3, "elsewhere": None}
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: Source(
        "file", "audio/flac", path=str(f), duration=200.0, private={"file_id": ids[i], "track_id": 1}))
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    monkeypatch.setattr(S, "_track_loudness", lambda source, bump=False: None)
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE lib2_track_files(id, format, bitrate, sample_rate, bit_depth, size, quality_tier)")
    conn.executemany("INSERT INTO lib2_track_files VALUES (?,?,?,?,?,?,?)", [
        (1, "flac", 2900, 96000, 24, 70_000_000, "lossless_hi"), (2, "mp3", 320, 44100, None, 8_000_000, "lossy_high"),
        (3, None, None, None, None, None, None)])
    monkeypatch.setattr("database.music_database.get_database",
                        lambda: type("Db", (), {"_get_connection": lambda self: conn})())
    app = Flask(__name__)
    app.register_blueprint(S.create_blueprint())
    return app.test_client()


HIRES = {"format": "FLAC", "bitrate_kbps": 2900, "sample_rate": 96000, "bit_depth": 24,
         "size_bytes": 70_000_000, "quality_tier": "lossless_hi", "lossless": True}


def test_playable_says_what_the_file_is(client):
    assert client.get("/api/player/playable/track/hires").get_json()["audio"] == HIRES
    lossy = client.get("/api/player/playable/track/lossy").get_json()["audio"]
    assert lossy["format"] == "MP3" and lossy["bitrate_kbps"] == 320 and lossy["lossless"] is False


def test_nothing_known_is_nothing_said(client):
    for name in ("unknown", "elsewhere"):
        body = client.get(f"/api/player/playable/track/{name}").get_json()
        assert body["success"] and body["audio"] is None


def test_a_song_loaded_ahead_brings_it_along(client):
    res = client.get("/api/player/stream/track/hires")
    assert json.loads(res.headers["X-Song-Facts"]) == HIRES and "X-Song-Kbps" not in res.headers
    assert "X-Song-Facts" not in client.get("/api/player/stream/track/unknown").headers
    # a piece of it, while it plays, doesn't ask the library every time
    part = client.get("/api/player/stream/track/hires", headers={"Range": "bytes=0-9"})
    assert part.status_code == 206 and "X-Song-Facts" not in part.headers
