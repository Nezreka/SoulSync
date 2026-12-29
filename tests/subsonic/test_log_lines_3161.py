"""#3161: a slow music-app request says what it was about, and lookups an app's
answer went out without are counted, one line a minute."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

import web_server
from core.subsonic import asked
from core.subsonic import catalogue as C

SECRETS = {"u": "somebody", "p": "enc:70617373", "t": "0a1b2c", "s": "salty", "apiKey": "key-of-theirs",
           "username": "somebody", "password": "hunter2", "email": "a@b.c"}


# ── what was asked for ──────────────────────────────────────────────────────

@pytest.mark.parametrize("sent, said", [
    ({"id": "al-12", "c": "Feishin", "v": "1.16.1", "f": "json"}, "/rest/x.view?id=al-12&c=Feishin"),
    ({"query": "side by side", "albumCount": "20", "albumOffset": "0"},
     "/rest/x.view?query=side by side&albumCount=20&albumOffset=0"),
    ({"query": "\u5f69\u7cf8 & co"}, "/rest/x.view?query=\u5f69\u7cf8 %26 co"),
    ({"query": "a\r\n2026-12-29 - ERROR - made up"}, "/rest/x.view?query=a 2026-12-29 - ERROR - made up"),
    ({"query": "x" * 500}, "/rest/x.view?query=" + "x" * 80 + "..."),
    ({"query": ""}, "/rest/x.view"),
])
def test_the_line_names_it(sent, said):
    assert asked.for_log("/rest/x.view", MultiDict({**SECRETS, **sent})) == said


def test_a_long_list_of_songs_is_cut_short():
    values = MultiDict([("songIdToAdd", f"tr-{n}") for n in range(200)])
    assert asked.for_log("/rest/updatePlaylist", values) == "/rest/updatePlaylist?songIdToAdd=tr-0,tr-1,tr-2 (+197)"


def _slow(monkeypatch, path, **kw):
    lines = []
    monkeypatch.setattr(web_server, "logger", SimpleNamespace(
        warning=lambda text, *a: lines.append(text % a), debug=lambda *a, **k: lines.append(("failed", a))))
    with web_server.app.test_request_context(path, **kw):
        web_server.g.request_start_monotonic = time.perf_counter() - 6
        web_server.g.request_start_cpu = time.thread_time()
        web_server._log_slow_request(web_server.app.response_class("{}"))
    assert len(lines) == 1
    return lines[0]


def test_the_slow_line_of_a_form_names_the_album(monkeypatch):
    line = _slow(monkeypatch, "/rest/getAlbum.view", method="POST", data={**SECRETS, "id": "xal-9", "c": "Feishin"})
    assert line.startswith("Slow request: POST /rest/getAlbum.view?id=xal-9&c=Feishin -> 200 in 60")
    assert "(cpu " in line
    assert not [v for v in SECRETS.values() if v in line]


def test_the_slow_line_of_an_address_keeps_the_same_and_no_more(monkeypatch):
    line = _slow(monkeypatch, "/rest/stream?id=tr-4&u=somebody&t=0a1b2c&s=salty&maxBitRate=320")
    assert line.startswith("Slow request: GET /rest/stream?id=tr-4&maxBitRate=320 -> 200 in 60")


def test_every_other_slow_line_is_as_it_was(monkeypatch):
    line = _slow(monkeypatch, "/api/discover/list?kind=movie&u=1", method="POST", data={"id": "4"})
    assert line.startswith("Slow request: POST /api/discover/list?kind=movie&u=1 -> 200 in 60")


# ── lookups an answer went out without ──────────────────────────────────────

@pytest.fixture()
def told(monkeypatch):
    """the lines, and the timers instead of a minute's wait"""
    lines, timers = [], []

    class Timer:
        def __init__(self, seconds, fn):
            assert seconds == 60
            self.run = fn
            timers.append(self)

        def start(self):
            assert self.daemon, "a stop never waits for a log line"
    C._without.clear()
    C._last_error = ""
    monkeypatch.setattr(C, "logger", SimpleNamespace(info=lambda text, *a: lines.append(text % a),
                                                     debug=lambda *a, **k: None))
    monkeypatch.setattr(C, "threading", SimpleNamespace(Timer=Timer))
    monkeypatch.setattr(C, "TIMEOUT_S", 0.05)
    yield SimpleNamespace(lines=lines, timers=timers)
    C._without.clear()
    with C._cache_lock:
        C._search_cache.clear()


def _late():
    time.sleep(0.2)
    return []


def _down():
    raise ConnectionError("deezer\nis away")


def test_one_line_a_minute_counts_them_by_what_was_asked(told):
    for n in range(3):
        C._cached(("albums", f"late{n}", 3161), _late, [])
    C._cached(("top", "late", 3161), _late, [])
    C._cached(("radio", "down", 3161), _down, [])
    assert told.lines == [] and len(told.timers) == 1
    told.timers[0].run()
    assert told.lines == ["music apps: 4 Deezer lookups timed out (album search 3, top songs 1) and "
                          "1 Deezer lookup failed (artist radio 1) in the last minute. "
                          "the last one that failed: deezer is away"]


def test_the_next_ones_get_a_line_of_their_own(told):
    C._cached(("albums", "first", 3161), _down, [])
    told.timers[0].run()
    C._cached(("releases", "second", 3161), _late, [])
    assert len(told.timers) == 2
    told.timers[1].run()
    assert told.lines[1] == "music apps: 1 Deezer lookup timed out (artist albums 1) in the last minute"


def test_answers_that_came_say_nothing(told):
    assert C._cached(("albums", "fine", 3161), lambda: ["x"], []) == ["x"]
    assert not told.timers


def test_a_tracklist_counts_too(told, monkeypatch):
    from concurrent.futures import Future
    late, down = Future(), Future()
    down.set_exception(C.ProviderFailed("album/1/tracks: status 503"))
    for job in (late, down):
        monkeypatch.setattr(C, "_tracks_job", lambda _db, _row, job=job: job)
        assert C.tracklist(None, {"id": 1, "data_json": None}) == []
    told.timers[0].run()
    assert told.lines == ["music apps: 1 Deezer lookup timed out (album tracks 1) and 1 Deezer lookup failed "
                          "(album tracks 1) in the last minute. the last one that failed: album/1/tracks: status 503"]
