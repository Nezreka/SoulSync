"""YouTube trailer resolution, LRU + negative cache, disk cache, retry, and 1080p remux (§11)."""

from __future__ import annotations

from collections import OrderedDict
import pytest

from core.player import trailer_stream as TS


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(TS, "_CACHE", OrderedDict())
    monkeypatch.setattr(TS, "trailer_cache_dir", lambda: tmp_path / "trailers")
    monkeypatch.setattr(TS, "_cookie_opts_safe", lambda: {})


def test_pick_stream_prefers_1080p_avc1_mp4a_adaptive_and_rejects_vp9_only_adaptive():
    info_1080 = {
        "formats": [
            {"url": "https://cdn/720p.mp4", "vcodec": "avc1.64001f", "acodec": "mp4a.40.2",
             "height": 720, "ext": "mp4", "protocol": "https"},
            {"url": "https://cdn/1080v_avc.mp4", "vcodec": "avc1.640028", "acodec": "none",
             "height": 1080, "ext": "mp4", "protocol": "https", "fps": 24},
            {"url": "https://cdn/1080v_vp9.webm", "vcodec": "vp09.00.40", "acodec": "none",
             "height": 1080, "ext": "webm", "protocol": "https"},
            {"url": "https://cdn/audio_aac.m4a", "vcodec": "none", "acodec": "mp4a.40.2",
             "ext": "m4a", "abr": 128, "protocol": "https"},
        ]
    }
    url, ctype, _hdrs, adaptive = TS._pick_stream(info_1080)
    assert url == "https://cdn/720p.mp4" and ctype == "video/mp4"
    assert adaptive == ("https://cdn/1080v_avc.mp4", "https://cdn/audio_aac.m4a")

    # VP9-only adaptive is NEVER chosen for the mp4 cache; falls back cleanly to progressive 720p
    info_vp9 = {
        "formats": [
            {"url": "https://cdn/720p.mp4", "vcodec": "avc1.64001f", "acodec": "mp4a.40.2",
             "height": 720, "ext": "mp4", "protocol": "https"},
            {"url": "https://cdn/1080v_vp9.webm", "vcodec": "vp09.00.40", "acodec": "none",
             "height": 1080, "ext": "webm", "protocol": "https"},
            {"url": "https://cdn/audio_aac.m4a", "vcodec": "none", "acodec": "mp4a.40.2",
             "ext": "m4a", "abr": 128, "protocol": "https"},
        ]
    }
    url2, _ctype2, _hdrs2, adaptive2 = TS._pick_stream(info_vp9)
    assert url2 == "https://cdn/720p.mp4" and adaptive2 is None


def test_lru_eviction_negative_cache_and_forget(monkeypatch):
    monkeypatch.setattr(TS, "_CACHE_MAX", 3)
    calls = []

    class _Ydl:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download=False):
            key = url.split("v=")[-1]
            calls.append((key, dict(self.opts)))
            if key == "badkey123":
                raise RuntimeError("age restricted")
            return {"url": f"https://cdn/{key}.mp4", "ext": "mp4", "title": key}

    # Negative cache suppresses repeated extraction of failing key
    assert TS.resolve_trailer("badkey123", ydl_factory=_Ydl) is None
    assert TS.resolve_trailer("badkey123", ydl_factory=_Ydl) is None
    assert [k for k, _ in calls] == ["badkey123"]
    # forget() allows immediate re-try
    TS.forget("badkey123")
    assert TS.resolve_trailer("badkey123", ydl_factory=_Ydl) is None
    assert len(calls) == 2

    # LRU keeps warm entries instead of wholesale clear()
    TS.clear_cache()
    calls.clear()
    assert TS.resolve_trailer("key_aaaa", ydl_factory=_Ydl) is not None
    assert TS.resolve_trailer("key_bbbb", ydl_factory=_Ydl) is not None
    assert TS.resolve_trailer("key_cccc", ydl_factory=_Ydl) is not None
    # Touch key_aaaa so key_bbbb becomes the oldest
    assert TS.resolve_trailer("key_aaaa", ydl_factory=_Ydl) is not None
    assert TS.resolve_trailer("key_dddd", ydl_factory=_Ydl) is not None
    assert "key_aaaa" in TS._CACHE and "key_bbbb" not in TS._CACHE


def test_proxy_trailer_retries_on_403_and_serves_second_play_from_disk_cache(monkeypatch):
    pytest.importorskip("flask")
    from flask import Flask
    import api.player_playlists as PP

    app = Flask(__name__)
    resolved_seq = [
        TS.ResolvedTrailer("dQw4w9WgXcQ", "https://cdn/stale.mp4", "video/mp4", {}),
        TS.ResolvedTrailer("dQw4w9WgXcQ", "https://cdn/fresh.mp4", "video/mp4", {}),
    ]
    forgotten = []
    monkeypatch.setattr(TS, "resolve_trailer", lambda key: resolved_seq.pop(0) if resolved_seq else None)
    monkeypatch.setattr(TS, "forget", lambda key: forgotten.append(key))

    gets = []

    class _Resp:
        def __init__(self, status, body=b""):
            self.status_code = status
            self.headers = {"Content-Type": "video/mp4", "Content-Length": str(len(body))} if body else {}
            self._body = body

        def iter_content(self, chunk_size=65536):
            if self._body:
                yield self._body

        def close(self):
            pass

    def fake_get(url, headers=None, stream=True, timeout=None):
        gets.append(url)
        if "stale" in url:
            return _Resp(403)
        return _Resp(200, b"TRAILER-MP4-BYTES")

    monkeypatch.setattr(PP.requests, "get", fake_get)

    # First play: hits stale 403 -> forgets -> re-resolves -> retries fresh 200 -> tees to disk cache
    with app.test_request_context("/api/player/trailer/dQw4w9WgXcQ/stream"):
        r1 = PP._proxy_trailer("dQw4w9WgXcQ")
        body1 = b"".join(r1.response)
    assert r1.status_code == 200 and body1 == b"TRAILER-MP4-BYTES"
    assert forgotten == ["dQw4w9WgXcQ"]
    assert gets == ["https://cdn/stale.mp4", "https://cdn/fresh.mp4"]

    # Second play: served straight from disk cache with ZERO upstream calls and Range 206 support
    with app.test_request_context("/api/player/trailer/dQw4w9WgXcQ/stream", headers={"Range": "bytes=0-6"}):
        r2 = PP._proxy_trailer("dQw4w9WgXcQ")
        r2.direct_passthrough = False
        body2 = r2.get_data()
        r2.close()
    assert r2.status_code == 206 and body2 == b"TRAILER"
    assert len(gets) == 2  # untouched upstream!
