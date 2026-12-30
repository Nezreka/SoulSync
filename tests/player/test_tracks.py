"""a video's tracks: read from the file and the subtitles beside it,
subtitles as WebVTT (made once), and the converter switching audio and
burning in picture subtitles."""

from __future__ import annotations

import pytest
from flask import Flask

from core.player import tracks as K
from core.player import transcode as T
from core.player.playable import Source

PROBE = {"streams": [
    {"index": 0, "codec_type": "video", "codec_name": "h264"},
    {"index": 1, "codec_type": "audio", "codec_name": "eac3", "channels": 6, "channel_layout": "5.1",
     "tags": {"language": "eng", "title": "Surround"}, "disposition": {"default": 1}},
    {"index": 2, "codec_type": "audio", "codec_name": "aac", "channels": 2, "tags": {"language": "jpn"}},
    {"index": 3, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"},
     "disposition": {"forced": 1}},
    {"index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"LANGUAGE": "und"}},
]}


def test_the_probe_becomes_tracks():
    t = K.parse_probe(PROBE)
    assert [(a["index"], a["language"], a["channels"], a["plays"]) for a in t["audio"]] == [
        (0, "eng", 6, False), (1, "jpn", 2, True)]
    assert t["audio"][0]["title"] == "Surround" and t["audio"][0]["default"] is True
    assert [(x["id"], x["kind"], x["language"], x["forced"]) for x in t["subtitles"]] == [
        ("s0", "text", "eng", True), ("s1", "image", None, False)]


def test_subtitle_files_beside_the_video(tmp_path):
    video = tmp_path / "Movie (2020).mkv"
    video.write_bytes(b"")
    for name in ("Movie (2020).en.srt", "Movie (2020).es.forced.srt", "Movie (2020).srt",
                 "Movie (2020) Extras.en.srt", "Other.en.srt", "Movie (2020).nfo"):
        (tmp_path / name).write_text("x")
    found = K.sidecars(str(video))
    assert [(x["language"], x["forced"]) for x in found] == [("en", False), ("es", True), (None, False)]
    assert all(x["external"] and x["kind"] == "text" for x in found)
    assert "path" not in str(K.public({"audio": [], "subtitles": found})["subtitles"])


def test_webvtt_is_made_once(tmp_path, monkeypatch):
    runs = []

    class Done:
        returncode = 0
        stdout = b"WEBVTT\n\n00:00.000 --> 00:01.000\nhello\n"
        stderr = b""

    monkeypatch.setattr(K.subprocess, "run", lambda cmd, **k: runs.append(cmd) or Done())
    a = K.to_vtt("ffmpeg", "/m/a.mkv", 2, ("file", "/m/a.mkv", 1, 1), tmp_path)
    b = K.to_vtt("ffmpeg", "/m/a.mkv", 2, ("file", "/m/a.mkv", 1, 1), tmp_path)
    assert a == b and a.startswith("WEBVTT") and len(runs) == 1
    assert runs[0][runs[0].index("-map") + 1] == "0:s:2"

    class Failed:
        returncode = 1
        stdout = b""
        stderr = b"Subtitle codec 94213 is not supported"

    monkeypatch.setattr(K.subprocess, "run", lambda cmd, **k: Failed())
    with pytest.raises(RuntimeError):
        K.to_vtt("ffmpeg", "/m/b.mkv", 0, "other", tmp_path)


def test_the_converter_switches_audio_and_burns_in_pictures():
    cpu = ("libx264", "CPU", [], "")
    jpn = T.plan("h264", "aac", audio=1)
    cmd = T.command("ffmpeg", "x", jpn, 0, cpu)
    assert "0:a:1?" in cmd and cmd[cmd.index("-c:v") + 1] == "copy" and cmd[cmd.index("-c:a") + 1] == "copy"
    burn = T.plan("h264", "aac", burn=1)
    assert burn.copy_video is False and "drawn in" in burn.reasons[0]
    bcmd = T.command("ffmpeg", "x", burn, 0, cpu)
    graph = bcmd[bcmd.index("-filter_complex") + 1]
    assert graph.startswith("[0:v:0][0:s:1]overlay=eof_action=pass,") and graph.endswith("[v]")
    assert bcmd[bcmd.index("-map") + 1] == "[v]" and "-vf" not in bcmd


@pytest.fixture
def client(monkeypatch, tmp_path):
    import api.player_tracks as R
    import core.player.playable as P
    src = Source("file", "video/x-matroska", path=str(tmp_path / "a.mkv"), extra={"file_id": 3})
    monkeypatch.setattr(P, "resolve", lambda t, i, part=None: src)
    tracks = K.parse_probe(PROBE)
    tracks["subtitles"].append({"id": "x0", "language": "fr", "kind": "text", "external": True,
                                "path": "/secret/a.fr.srt", "codec": "srt"})
    monkeypatch.setattr(R, "source_tracks", lambda s: (tracks, "/m/a.mkv", "ffmpeg", "k"))
    made = []
    monkeypatch.setattr(K, "to_vtt", lambda ff, source, stream, key: made.append((source, stream)) or "WEBVTT\n")
    app = Flask(__name__)
    app.register_blueprint(R.create_blueprint())
    c = app.test_client()
    c.made = made
    return c


def test_track_routes(client):
    body = client.get("/api/player/tracks/movie/1").get_json()
    assert [a["language"] for a in body["audio"]] == ["eng", "jpn"]
    assert "/secret" not in str(body)
    assert "file_id" in body, "a player that got another copy reads that one's tracks"
    sub = client.get("/api/player/subtitle/movie/1?sub=s0")
    assert sub.status_code == 200 and sub.mimetype == "text/vtt"
    assert client.get("/api/player/subtitle/movie/1?sub=x0").status_code == 200
    assert client.made == [("/m/a.mkv", 0), ("/secret/a.fr.srt", None)]
    assert client.get("/api/player/subtitle/movie/1?sub=s1").get_json()["error"] == "image"
    assert client.get("/api/player/subtitle/movie/1?sub=s9").status_code == 404
    assert client.get("/api/player/tracks/track/1").status_code == 400


def test_lyrics_by_track_id_finds_the_file_itself(client, monkeypatch, tmp_path):
    """the player asks by track id; the server reads the song's facts and
    hands the lyrics lookup the file on this machine (never a client path)"""
    import api.stats as stats
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "lib.db"))
    with db._get_connection() as conn:
        ar = conn.execute("INSERT INTO lib2_artists (name) VALUES ('Mitski')").lastrowid
        al = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'Be the Cowboy')",
                          (ar,)).lastrowid
        tid = conn.execute("INSERT INTO lib2_tracks (album_id, title, duration) VALUES (?, 'Geyser', 143000)",
                           (al,)).lastrowid
        conn.commit()
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    asked = []
    kw = []
    monkeypatch.setattr(stats, "lyrics_answer", lambda *a, **k: asked.append(a) or kw.append(k) or (
        {"success": True, "synced": "[00:01.00] hi", "plain": "hi", "source": "sidecar"}, 200))
    body = client.get(f"/api/player/lyrics/track/{tid}").get_json()
    assert body["synced"] == "[00:01.00] hi"
    assert asked == [("Geyser", "Mitski", "Be the Cowboy", 143, str(tmp_path / "a.mkv"))]
    # the lyrics wave asks every source, by isrc when the song has one
    assert kw[0]["multi_source"] is True and kw[0]["isrc"] is None
    assert kw[0]["source_override"] is None and kw[0]["skip_cache"] is False


def test_lyrics_for_a_track_this_profile_cant_play(client, monkeypatch):
    import core.player.playable as P

    def refuse(*a, **k):
        raise P.Refused(404, "not_found", "That track isn't in your library.")
    monkeypatch.setattr(P, "resolve", refuse)
    res = client.get("/api/player/lyrics/track/5")
    assert res.status_code == 404 and res.get_json()["error"] == "not_found"


def test_the_probe_says_when_the_picture_is_interlaced():
    def video(order):
        return K.parse_probe({"streams": [{"codec_type": "video", "codec_name": "h264", "field_order": order}]})["video"][0]
    assert video("tt")["interlaced"] is True
    assert video("bb")["interlaced"] is True
    assert "interlaced" not in video("progressive")
    assert "interlaced" not in video(None)


def test_the_probe_keeps_the_pixel_format():
    # the plan reads the picture's pixel format out of the probed facts —
    # the 10-bit and 4:2:2 calls hang on it (transcode._too_deep,
    # hwaccel.can_decode) — so the parsed video entry keeps what the
    # probe asked for, and says None when the header didn't
    def video(fmt):
        st = {"codec_type": "video", "codec_name": "h264", "bits_per_raw_sample": "10"}
        if fmt is not None:
            st["pix_fmt"] = fmt
        return K.parse_probe({"streams": [st]})["video"][0]
    assert video("yuv420p10le")["pix_fmt"] == "yuv420p10le"
    assert video("yuv422p")["pix_fmt"] == "yuv422p"
    assert video(None)["pix_fmt"] is None


def test_bit_depth_reads_semiplanar_and_endianless_pixel_formats():
    for fmt, want in (
        ("yuv420p", 8), ("nv12", 8), ("gbrp", 8), ("yuyv422", 8),
        ("yuv420p9le", 9), ("yuv420p10le", 10), ("yuv420p10be", 10), ("yuv420p10", 10),
        ("p010le", 10), ("p016le", 16), ("p210le", 10), ("p410le", 10),
        ("gbrp10le", 10), ("yuv422p12le", 12), ("gray10le", 10), (None, None),
    ):
        st = {"codec_type": "video", "codec_name": "hevc"}
        if fmt is not None:
            st["pix_fmt"] = fmt
        assert K._bit_depth(st) == want, fmt


def test_probe_cache_uses_lru_eviction_and_splits_relay_timeout(monkeypatch):
    from collections import OrderedDict
    timeouts = []
    monkeypatch.setattr(K, "_probe_cache", OrderedDict())
    monkeypatch.setattr(K, "_PROBE_CACHE_MAX", 10)

    def fake_run(cmd, **kw):
        timeouts.append((cmd[-1], kw["timeout"]))
        return type("R", (), {"stdout": '{"streams": [{"codec_type": "video", "codec_name": "h264"}]}'})()

    monkeypatch.setattr(K.subprocess, "run", fake_run)
    K.probe("ffprobe", "/local/hot.mkv", ("k", 0))
    for i in range(1, 10):
        K.probe("ffprobe", f"/local/f{i}.mkv", ("k", i))
    # Touch key 0 so it becomes hottest (most recently used)
    assert K.cached(("k", 0)) is not None
    # Insert 11th item -> evicts oldest (key 1), keeps hot key 0!
    K.probe("ffprobe", "http://plex:32400/stream/10", ("k", 10))
    assert K.cached(("k", 0)) is not None
    assert K.cached(("k", 1)) is None
    assert timeouts[0] == ("/local/hot.mkv", K.PROBE_LOCAL_TIMEOUT)
    assert timeouts[-1] == ("http://plex:32400/stream/10", K.PROBE_RELAY_TIMEOUT)


def test_media_files_video_facts_migration_and_db_first_read(tmp_path, monkeypatch):
    import sqlite3
    import api.player_stream as PS
    from core.player.playable import Source
    from database.video_database import VideoDatabase

    # Build DB at schema BEFORE the 4 new columns, then run VideoDatabase migration
    db_path = tmp_path / "video.db"
    vdb = VideoDatabase(str(db_path))
    with vdb._get_connection() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(media_files)")}
    assert {"bit_depth", "pix_fmt", "interlaced", "video_bitrate_kbps"} <= cols
    # Simulate an older DB lacking the columns by verifying _COLUMN_MIGRATIONS runs idempotently
    old_path = tmp_path / "old_video.db"
    c = sqlite3.connect(str(old_path))
    c.execute(
        "CREATE TABLE media_files (id INTEGER PRIMARY KEY, movie_id INTEGER, episode_id INTEGER, "
        "video_id INTEGER, relative_path TEXT NOT NULL, size_bytes INTEGER, added_at TEXT)"
    )
    c.execute("INSERT INTO media_files (id, movie_id, relative_path, size_bytes) VALUES (1, 1, 'a.mkv', 1000)")
    c.commit()
    c.close()
    migrated = VideoDatabase(str(old_path))
    with migrated._get_connection() as conn:
        row = conn.execute("SELECT bit_depth, pix_fmt, interlaced, video_bitrate_kbps FROM media_files WHERE id=1").fetchone()
    assert tuple(row) == (None, None, None, None)

    # DB-first read in _video_facts skips ffprobe completely when persisted facts are present
    monkeypatch.setattr("api.player_tracks.source_probe", lambda s: (_ for _ in ()).throw(AssertionError("should not probe")))
    src = Source("file", "video/x-matroska", path="/m/a.mkv", duration=120.0,
                 private={"video_codec": "mpeg2video", "bit_depth": 8, "pix_fmt": "yuv420p",
                          "interlaced": True, "video_bitrate_kbps": 12000})
    facts = PS._video_facts(src)
    assert facts == {"codec": "mpeg2video", "bit_depth": 8, "pix_fmt": "yuv420p",
                     "interlaced": True, "bitrate_kbps": 12000}
