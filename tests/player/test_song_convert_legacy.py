"""the music side's own player (/stream/audio, /stream/library-audio) gets a
song a browser can't play converted too; music apps (subsonic's serve_file)
still get the file itself."""

from __future__ import annotations

import shutil
import subprocess
from uuid import uuid4

import pytest

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not (FFMPEG and shutil.which("ffprobe")), reason="needs ffmpeg")

web_server = pytest.importorskip("web_server")


@pytest.fixture
def alac(tmp_path, monkeypatch):
    from core.player import song_convert as SC
    from core.player import transcode as T
    monkeypatch.setattr(T, "ffmpeg_path", lambda: FFMPEG)
    SC.set_root(tmp_path / "cache")
    path = tmp_path / "Lossless Song.m4a"
    made = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                           "sine=duration=2", "-c:a", "alac", str(path)], capture_output=True, timeout=60)
    if made.returncode != 0:
        pytest.skip("this ffmpeg can't make alac")
    yield str(path)
    SC.set_root(None)


def test_the_music_player_gets_alac_as_flac(alac):
    db = web_server.get_database()
    pid = db.create_profile(name=f"listener_{uuid4().hex[:8]}")
    try:
        c = web_server.app.test_client()
        with c.session_transaction() as s:
            s.clear()
            s["profile_id"] = pid
        assert c.post("/api/library/play", json={"file_path": alac}).status_code == 200
        r = c.get("/stream/audio")
        assert r.status_code == 200 and r.mimetype == "audio/flac" and r.data[:4] == b"fLaC"
        ranged = c.get("/stream/audio", headers={"Range": "bytes=0-3"})
        assert ranged.status_code == 206 and ranged.data == b"fLaC"
    finally:
        db.delete_profile(pid)


def test_safari_gets_its_flac_in_an_mp4_here_too(alac, tmp_path):
    path = str(tmp_path / "Song.flac")
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", alac, path], check=True, timeout=60)
    with web_server.app.test_request_context("/stream/library-audio", headers={"Cookie": "ss_flac=mp4"}):
        r = web_server._serve_audio_file_with_range(path, for_browser=True)
        assert r.mimetype == "audio/mp4"
        # a music app's address never looks at the cookie
        assert web_server._serve_audio_file_with_range(path).mimetype == "audio/flac"
    with web_server.app.test_request_context("/stream/library-audio"):
        assert web_server._serve_audio_file_with_range(path, for_browser=True).mimetype == "audio/flac"


def test_music_apps_still_get_the_file(alac):
    with web_server.app.test_request_context("/rest/stream"):
        r = web_server._serve_audio_file_with_range(alac)
        r.direct_passthrough = False
        with open(alac, "rb") as fh:
            assert r.get_data() == fh.read()
