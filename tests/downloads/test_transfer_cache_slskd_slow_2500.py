"""#2500 on the music side: the shared transfer cache behind the downloads
page. a failed slskd read (a timeout under lots of transfers) used to cache
a lookup with no soulseek downloads in it, so every one lost its live state;
and every status poll queued behind the one refresh holding the lock.
"""
from __future__ import annotations

import threading

import pytest

web_server = pytest.importorskip("web_server")


class _Slsk:
    base_url = "http://slskd"


class _Orch:
    def __init__(self, answers):
        self.answers = list(answers)
        self.engine = None

    def client(self, name):
        return _Slsk() if name == "soulseek" else None

    async def _make_request(self, method, endpoint):
        return self.answers.pop(0)


def _slskd(username, filename, pct):
    return [{"username": username, "directories": [{"files": [
        {"filename": filename, "state": "InProgress", "percentComplete": pct}]}]}]


@pytest.fixture()
def cache(monkeypatch):
    c = {"data": {}, "last_update": 0, "update_lock": threading.Lock(),
         "cache_duration": 0.75, "slskd": {}, "slskd_at": 0}
    monkeypatch.setattr(web_server, "transfer_data_cache", c)
    monkeypatch.setattr(web_server, "_status_cache", {"soulseek": {"connected": True}})
    real_get = web_server.config_manager.get
    monkeypatch.setattr(web_server.config_manager, "get",
                        lambda k, d=None: "soulseek" if k == "download_source.mode" else real_get(k, d))
    return c


def _key(u, f):
    return web_server._make_context_key(u, f)


def test_a_failed_slskd_read_keeps_the_last_answer(cache, monkeypatch):
    monkeypatch.setattr(web_server, "download_orchestrator", _Orch([_slskd("peer", "a.flac", 40), None]))
    first = web_server.get_cached_transfer_data()
    assert first[_key("peer", "a.flac")]["percentComplete"] == 40
    cache["last_update"] = 0                      # the cache is due a refresh
    second = web_server.get_cached_transfer_data()
    assert _key("peer", "a.flac") in second, "a timed-out read dropped every soulseek download"


def test_an_old_answer_isnt_kept_forever(cache, monkeypatch):
    monkeypatch.setattr(web_server, "download_orchestrator", _Orch([_slskd("peer", "a.flac", 40), None]))
    web_server.get_cached_transfer_data()
    cache["last_update"] = 0
    cache["slskd_at"] -= web_server._SLSKD_STALE_OK_SECONDS + 1
    assert _key("peer", "a.flac") not in web_server.get_cached_transfer_data()


def test_a_poll_during_a_refresh_gets_the_last_answer_without_waiting(cache):
    cache["data"] = {"k": {"percentComplete": 10}}
    cache["update_lock"].acquire()                # a slow refresh is under way
    try:
        assert web_server.get_cached_transfer_data() == {"k": {"percentComplete": 10}}
    finally:
        cache["update_lock"].release()
