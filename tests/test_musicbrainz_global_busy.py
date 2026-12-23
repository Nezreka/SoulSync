"""a musicbrainz that is busy for everybody says how long to wait.

its 503 names the zone ("global") and asks for one second. every caller was
held 2s, then 4s, for each of them."""

from __future__ import annotations

import threading
import time

import pytest
import requests

import core.musicbrainz_client as mb


def _refusal(status=503, **headers):
    response = requests.Response()
    response.status_code = status
    response.url = "https://musicbrainz.org/ws/2/artist/x"
    response.headers.update(headers)
    return response


def _answer():
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"artists": []}'
    return response


@pytest.fixture
def ask(monkeypatch):
    """run one request against these answers: (caller's sleeps, shared holds)"""
    sleeps, holds = [], []
    monkeypatch.setattr(mb, "_wait_for_musicbrainz_slot", lambda *_a: None)
    # it's everybody's time module: a worker another test left running sleeps too
    me, real_sleep = threading.get_ident(), time.sleep
    monkeypatch.setattr(mb.time, "sleep",
                        lambda s: sleeps.append(s) if threading.get_ident() == me else real_sleep(s))
    monkeypatch.setattr(mb, "_record_musicbrainz_result",
                        lambda *_a, retry_delay=0, **_k: holds.append(retry_delay) if retry_delay else None)

    def run(*answers):
        client = mb.MusicBrainzClient()
        client.max_retries = 2
        left = list(answers)
        monkeypatch.setattr(client.session, "get", lambda *_a, **_k: left.pop(0))
        assert client._get("/artist").status_code == 200
        return sleeps, holds
    return run


GLOBAL = {"X-RateLimit-Zone": "global", "X-RateLimit-Who": "global", "Retry-After": "1"}
SEARCH = {"X-RateLimit-Zone": "search", "X-RateLimit-Who": "search-shed", "Retry-After": "1"}


@pytest.mark.parametrize("busy", [GLOBAL, SEARCH, {"X-RateLimit-Zone": "global", "Retry-After": "1"}],
                         ids=["server", "search index", "zone only"])
def test_a_server_busy_for_everybody_is_waited_for_as_long_as_it_asks(ask, busy):
    sleeps, holds = ask(_refusal(**busy), _refusal(**busy), _answer())
    assert holds == [1.0, 1.0]
    assert sleeps == [1.0, 2.0]


@pytest.mark.parametrize("headers", [
    {},
    {"X-RateLimit-Zone": "global"},
    {"X-RateLimit-Zone": "per-IP", "Retry-After": "1"},
    {"X-RateLimit-Zone": "search", "X-RateLimit-Who": "192.0.2.1", "Retry-After": "1"},
], ids=["no headers", "no wait given", "our own pace", "our own searches"])
def test_any_other_refusal_backs_off_as_before(ask, headers):
    sleeps, holds = ask(_refusal(**headers), _refusal(**headers), _answer())
    assert sleeps == holds == [2.0, 4.0]


def test_a_long_wait_the_server_asks_for_is_kept(ask):
    sleeps, holds = ask(_refusal(**{**GLOBAL, "Retry-After": "30"}), _answer())
    assert sleeps == holds == [30.0]


def test_a_429_is_ours_whatever_the_zone_says(ask):
    sleeps, holds = ask(_refusal(429, **GLOBAL), _answer())
    assert sleeps == holds == [2.0]
