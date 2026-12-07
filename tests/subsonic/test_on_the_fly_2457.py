"""Regression tests for #2457: OTF fast-start yt-dlp client selection,
site-required availability delay, and dropping cached stream URLs when
a proxied stream breaks off or ends early."""
from __future__ import annotations

import time

import pytest
from flask import Flask

from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth


class _CapturingYDL:
    def __init__(self, opts, *, entries=None, detail=None, seen=None):
        self.opts = dict(opts)
        self._entries = entries or []
        self._detail = detail or {}
        if seen is not None:
            seen.append(dict(opts))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def extract_info(self, query, download=False):
        if str(query).startswith("ytsearch"):
            return {"entries": self._entries}
        return self._detail


def test_resolve_stream_does_not_force_youtube_clients_2457(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    OTF.clear_stream_cache()
    row = OTF.register_track(mdb, title="Real Song", artist="Real Artist", duration_ms=200000)

    seen_opts = []
    entries = [
        {
            "id": "abc12345678",
            "title": "Real Song",
            "channel": "Real Artist - Topic",
            "duration": 200,
        }
    ]
    detail = {
        "webpage_url": "https://www.youtube.com/watch?v=abc12345678",
        "formats": [
            {
                "url": "https://cdn.example/audio.webm",
                "protocol": "https",
                "acodec": "opus",
                "vcodec": "none",
                "ext": "webm",
                "abr": 160,
                "filesize": 4_000_000,
            }
        ],
    }

    resolved = OTF.resolve_stream(
        mdb,
        row,
        ydl_factory=lambda opts: _CapturingYDL(opts, entries=entries, detail=detail, seen=seen_opts),
    )
    assert resolved is not None
    assert resolved.url == "https://cdn.example/audio.webm"
    assert len(seen_opts) == 2
    for opts in seen_opts:
        assert "extractor_args" not in opts


def test_resolve_stream_honors_site_required_available_at_2457(tmp_path, monkeypatch):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    OTF.clear_stream_cache()
    row = OTF.register_track(mdb, title="Delayed Song", artist="Real Artist", duration_ms=200000)

    now_ts = 1_700_000_000.0
    slept = []
    monkeypatch.setattr(OTF.time, "time", lambda: now_ts)
    monkeypatch.setattr(OTF.time, "sleep", lambda sec: slept.append(sec))

    entries = [
        {
            "id": "def12345678",
            "title": "Delayed Song",
            "channel": "Real Artist - Topic",
            "duration": 200,
        }
    ]
    detail = {
        "webpage_url": "https://www.youtube.com/watch?v=def12345678",
        "formats": [
            {
                "url": "https://cdn.example/delayed.webm",
                "protocol": "https",
                "acodec": "opus",
                "vcodec": "none",
                "ext": "webm",
                "abr": 160,
                "available_at": now_ts + 6.0,
            }
        ],
    }

    resolved = OTF.resolve_stream(
        mdb,
        row,
        ydl_factory=lambda opts: _CapturingYDL(opts, entries=entries, detail=detail),
    )
    assert resolved is not None
    assert slept == [pytest.approx(6.0, abs=0.05)]


class _FakeUpstream:
    def __init__(self, chunks, *, content_length=None, raise_after=None):
        self._chunks = list(chunks)
        self._raise_after = raise_after
        self.status_code = 200
        self.headers = {"Content-Type": "audio/webm"}
        if content_length is not None:
            self.headers["Content-Length"] = str(content_length)
        self.closed = False

    def iter_content(self, chunk_size=65536):
        for i, chunk in enumerate(self._chunks):
            yield chunk
            if self._raise_after is not None and i == self._raise_after:
                raise ConnectionResetError("upstream reset")

    def close(self):
        self.closed = True


def test_proxy_clears_cache_on_truncated_or_failed_stream_but_not_seek_2457(monkeypatch):
    import web_server

    app = Flask(__name__)

    # 1. Truncated stream (fewer bytes than Content-Length) triggers on_error
    errors = []
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"abc"], content_length=100),
    )
    with app.test_request_context("/rest/stream"):
        resp = web_server._proxy_stream_url_with_range(
            "https://cdn.example/a.webm", on_error=lambda: errors.append("truncated")
        )
        body = b"".join(resp.response)
    assert body == b"abc"
    assert errors == ["truncated"]

    # 2. Upstream exception mid-stream triggers on_error
    errors.clear()
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"abc", b"def"], content_length=6, raise_after=0),
    )
    with app.test_request_context("/rest/stream"):
        resp = web_server._proxy_stream_url_with_range(
            "https://cdn.example/a.webm", on_error=lambda: errors.append("reset")
        )
        with pytest.raises(ConnectionResetError):
            b"".join(resp.response)
    assert errors == ["reset"]

    # 3. Normal full delivery does NOT trigger on_error
    errors.clear()
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"abcdef"], content_length=6),
    )
    with app.test_request_context("/rest/stream"):
        resp = web_server._proxy_stream_url_with_range(
            "https://cdn.example/a.webm", on_error=lambda: errors.append("ok")
        )
        body = b"".join(resp.response)
    assert body == b"abcdef"
    assert errors == []

    # 4. Client disconnect/seek (generator closed early) does NOT trigger on_error
    errors.clear()
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"abc", b"def"], content_length=6),
    )
    with app.test_request_context("/rest/stream"):
        resp = web_server._proxy_stream_url_with_range(
            "https://cdn.example/a.webm", on_error=lambda: errors.append("seek")
        )
        it = iter(resp.response)
        assert next(it) == b"abc"
        resp.close()
    assert errors == []


def test_direct_otf_stream_drops_cached_url_when_proxy_breaks_2457(tmp_path, monkeypatch):
    import web_server

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    OTF.clear_stream_cache()
    row = OTF.register_track(mdb, title="Breaking Stream", artist="Someone", duration_ms=120000)
    resolved = OTF.ResolvedOtfStream(
        url="https://cdn.example/broken.webm",
        content_type="audio/webm",
        headers={},
        suffix="webm",
        bitrate=130,
    )
    with OTF._stream_cache_lock:
        OTF._stream_cache[int(row["id"])] = (time.monotonic(), resolved)

    monkeypatch.setattr(OTF, "resolve_stream", lambda db, r, **kw: resolved)
    monkeypatch.setattr(OTF, "start_background_cache", lambda db, r, **kw: True)
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"partial"], content_length=1000),
    )

    app = _make_app(
        mdb,
        {"music_apps.on_the_fly_enabled": True},
        proxy_url=web_server._proxy_stream_url_with_range,
    )
    c = app.test_client()
    r = c.get("/rest/stream", query_string={**auth, "id": f"otf-{row['id']}"})
    assert r.status_code == 200
    assert r.data == b"partial"
    with OTF._stream_cache_lock:
        assert int(row["id"]) not in OTF._stream_cache


def test_the_registered_hook_passes_on_error_through_2463(tmp_path, monkeypatch):
    """the hook web_server registers with the subsonic api, not a stand-in: a
    link that breaks off midway must leave the stream cache"""
    import web_server

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    OTF.clear_stream_cache()
    row = OTF.register_track(mdb, title="Breaking Midway", artist="Someone", duration_ms=120000)
    resolved = OTF.ResolvedOtfStream(
        url="https://cdn.example/midway.webm",
        content_type="audio/webm",
        headers={},
        suffix="webm",
        bitrate=130,
    )
    with OTF._stream_cache_lock:
        OTF._stream_cache[int(row["id"])] = (time.monotonic(), resolved)

    monkeypatch.setattr(OTF, "resolve_stream", lambda db, r, **kw: resolved)
    monkeypatch.setattr(OTF, "start_background_cache", lambda db, r, **kw: True)
    monkeypatch.setattr(
        web_server.requests,
        "get",
        lambda *a, **kw: _FakeUpstream([b"partial"], content_length=1000),
    )

    app = _make_app(
        mdb,
        {"music_apps.on_the_fly_enabled": True},
        proxy_url=web_server._subsonic_proxy_url,
    )
    r = app.test_client().get("/rest/stream", query_string={**auth, "id": f"otf-{row['id']}"})
    assert r.status_code == 200
    assert r.data == b"partial"
    with OTF._stream_cache_lock:
        assert int(row["id"]) not in OTF._stream_cache
