"""the match window said "No results" about an artist discogs and last.fm have:
no token was set, the search was never answered (#3185)."""

from __future__ import annotations

import pytest
import requests

from core import lookup_failures
from core.library import search_or_say_why as why
from core.library.search_or_say_why import CouldNotSearch, search_or_say_why


def _asking(response=None, hits=None, raises=None):
    """a client that turns every failure into an empty list, like ours do"""
    def search(_service, _entity, _query):
        if raises:
            raise raises
        if response is not None:
            session = requests.Session()
            session.mount("https://", _Answers(response))
            try:
                session.get("https://source.test/search")
            except requests.RequestException:
                pass
        return hits or []
    return search


class _Answers(requests.adapters.HTTPAdapter):
    def __init__(self, response):
        super().__init__()
        self.response = response


@pytest.fixture(autouse=True)
def _the_wire(monkeypatch):
    """what goes over the net, under the hook that listens"""
    lookup_failures._install()

    def send(adapter, _request, **_kw):
        if isinstance(adapter.response, Exception):
            raise adapter.response
        answer = requests.Response()
        answer.status_code, body = adapter.response
        answer._content = body
        answer.url = "https://source.test/search"
        return answer

    monkeypatch.setattr(lookup_failures, "_send", send)


def _why(service, search, configured=True):
    with pytest.raises(CouldNotSearch) as caught:
        search_or_say_why(search, service, "artist", "I Marc 4", configured=lambda _s: configured)
    return caught.value.why


@pytest.mark.parametrize(("answer", "reason"), [
    ((401, b"{}"), why.REFUSED), ((403, b"{}"), why.REFUSED), ((429, b"{}"), why.BUSY),
    ((502, b""), why.UNREACHABLE), (requests.ConnectionError("no route"), why.UNREACHABLE),
])
def test_a_search_that_failed_says_why(answer, reason):
    assert _why("discogs", _asking(answer)) == reason


@pytest.mark.parametrize("service", ["discogs", "lastfm", "genius", "tidal", "qobuz"])
def test_a_service_without_its_key_is_not_set_up(service):
    assert _why(service, _asking((401, b"{}")), configured=False) == why.NOT_SET_UP
    assert _why(service, _asking(raises=ValueError("worker not initialized")), configured=False) == why.NOT_SET_UP


def test_really_nothing_stays_an_empty_list():
    assert search_or_say_why(_asking((200, b"{}")), "discogs", "artist", "x", configured=lambda _s: True) == []
    assert search_or_say_why(_asking((404, b"{}")), "discogs", "artist", "x", configured=lambda _s: True) == []


def test_a_pasted_id_is_found_without_a_key():
    hit = {"id": "120", "name": "I Marc 4"}
    assert search_or_say_why(_asking((200, b"{}"), hits=[hit]), "discogs", "artist", "[a120]",
                             configured=lambda _s: False) == [hit]


def test_itunes_has_no_key_to_refuse():
    assert _why("itunes", _asking((403, b""))) == why.BUSY


def test_deezers_quota_comes_as_a_200():
    assert _why("deezer", _asking((200, b'{"error": {"type": "Exception", "code": 4}}'))) == why.BUSY


def test_an_error_of_our_own_is_not_dressed_up():
    with pytest.raises(KeyError):
        search_or_say_why(_asking(raises=KeyError("name")), "discogs", "artist", "x", configured=lambda _s: True)


def test_the_sentence_names_the_service_and_where_to_go():
    said = str(CouldNotSearch("lastfm", why.NOT_SET_UP))
    assert said.startswith("Last.fm isn't set up yet") and "Settings > Connections" in said


def test_last_fm_wants_pro_and_says_so(monkeypatch):
    from core import lastfm_client
    monkeypatch.setattr(lastfm_client, "_configured_key", lambda: "k" * 32)
    monkeypatch.setattr(lastfm_client, "key_rejection", lambda key, writes=False: {"code": 33})
    assert "Pro subscription" in str(CouldNotSearch("lastfm", why.REFUSED))


def test_an_answered_retry_takes_the_reason_back():
    with lookup_failures.watch_lookup_failures() as asked:
        asked.failed("a", lookup_failures.BUSY)
        assert asked.why == lookup_failures.BUSY
        asked.failed("b", lookup_failures.REFUSED)
        assert asked.why == lookup_failures.REFUSED and lookup_failures.was_refused()
        asked.answered("b")
        asked.answered("a")
        assert asked.why == "" and asked.count == 0
    assert not lookup_failures.was_refused()


@pytest.mark.parametrize("make", [
    lambda: __import__("core.discogs_client", fromlist=["x"]).DiscogsClient(token=""),
    lambda: __import__("core.genius_client", fromlist=["x"]).GeniusClient(access_token=""),
    lambda: __import__("core.lastfm_client", fromlist=["x"]).LastFMClient(api_key=""),
])
def test_the_clients_tell_of_a_missing_key(make, monkeypatch):
    client = make()
    if hasattr(client, "token"):
        client.token = ""
    find = getattr(client, "search_artists", None) or client.search_artist
    with lookup_failures.watch_lookup_failures() as asked:
        assert not find("I Marc 4 nobody cached")
    assert asked.why == lookup_failures.REFUSED


def test_the_route_answers_with_the_reason():
    import web_server
    from unittest.mock import patch
    with patch.object(web_server, "_search_service", _asking((401, b"{}"))), \
            patch.object(web_server, "_is_service_configured", lambda _s: False):
        got = web_server.app.test_client().post("/api/library/search-service", json={
            "service": "discogs", "entity_type": "artist", "query": "I Marc 4"})
    body = got.get_json()
    assert got.status_code == 200 and body["success"] is False
    assert body["why"] == "not_set_up" and body["service"] == "discogs"
    assert "isn't set up yet" in body["error"]
