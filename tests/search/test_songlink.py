"""song.link / album.link: one lookup names the release on the services
SoulSync reads, then the normal link handling takes over. No network here:
song.link's answer is injected."""

from __future__ import annotations

import pytest

from core.search import by_id, odesli
from tests.imports.test_album_link_2203 import _Client, _only
from tests.search.test_search_by_id import _FakeClient, _resolver_from

SPOTIFY_TRACK = "0VjIjW4GlUZAMYd2vXMi3b"

ANSWER = {
    "entityUniqueId": "SPOTIFY_SONG::" + SPOTIFY_TRACK,
    "linksByPlatform": {
        "youtube": {"url": "https://www.youtube.com/watch?v=4NRXx6U8ABQ"},
        "deezer": {"url": "https://www.deezer.com/track/908604612"},
        "appleMusic": {"url": "https://geo.music.apple.com/us/album/_/1499378108?i=1499378615&mt=1&app=music"},
        "spotify": {"url": "https://open.spotify.com/track/" + SPOTIFY_TRACK},
        "tidal": {"url": "https://listen.tidal.com/track/134858527"},
    },
}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    odesli._reset_for_tests()
    # nothing in these tests may reach song.link for real
    monkeypatch.setattr(odesli, "_fetch", lambda url: pytest.fail("network"))
    yield
    odesli._reset_for_tests()


@pytest.mark.parametrize("text,is_one", [
    ("https://song.link/s/" + SPOTIFY_TRACK, True),
    ("https://album.link/i/1499378108", True),
    ("song.link/us/i/1499378615", True),
    ("https://odesli.co/abc123", True),
    ("https://www.song.link/s/x", True),
    ("https://open.spotify.com/track/" + SPOTIFY_TRACK, False),
    ("songs I like on song.link", False),
    ("https://notsong.link/s/x", False),
    ("", False),
    (None, False),
])
def test_what_counts_as_a_share_link(text, is_one):
    assert odesli.is_share_link(text) is is_one


def test_links_come_back_in_the_order_soulsync_tries_them():
    assert odesli.links_from_answer(ANSWER) == [
        "https://open.spotify.com/track/" + SPOTIFY_TRACK,
        "https://geo.music.apple.com/us/album/_/1499378108?i=1499378615&mt=1&app=music",
        "https://www.deezer.com/track/908604612",
        "https://listen.tidal.com/track/134858527",
    ]
    assert odesli.links_from_answer({}) == [] and odesli.links_from_answer(None) == []


def test_an_answer_is_kept_and_a_failed_lookup_is_not():
    asked = []

    def fetch(url):
        asked.append(url)
        return ANSWER if len(asked) > 1 else None   # the first lookup fails

    link = "https://song.link/s/" + SPOTIFY_TRACK
    assert odesli.expand(link, fetch=fetch) == []      # failed: not kept
    assert odesli.expand(link, fetch=fetch)[0].startswith("https://open.spotify.com")
    assert odesli.expand(link, fetch=fetch)            # kept: not asked a third time
    assert len(asked) == 2


def test_a_lookup_that_raises_is_a_miss():
    def boom(url):
        raise TimeoutError("slow")
    assert odesli.expand("https://song.link/s/x", fetch=boom) == []


def test_ordinary_text_is_never_sent():
    assert odesli.expand("radiohead creep", fetch=lambda u: pytest.fail("sent")) == []


# ── search by link ───────────────────────────────────────────────────────────

def test_search_by_link_opens_a_song_link(monkeypatch):
    monkeypatch.setattr(odesli, "_fetch", lambda url: ANSWER)
    client = _FakeClient(track={"id": SPOTIFY_TRACK, "name": "Blinding Lights",
                                "artists": ["The Weeknd"], "album": {"name": "After Hours"}})
    res = by_id.resolve_identifier("https://song.link/s/" + SPOTIFY_TRACK, deps=None,
                                   client_resolver=_resolver_from({"spotify": client}))
    assert res["available"] is True and res["source"] == "spotify"
    assert res["tracks"][0]["name"] == "Blinding Lights"
    assert client.track_calls == [SPOTIFY_TRACK]


def test_search_by_link_falls_to_the_next_service(monkeypatch):
    # spotify isn't set up here: apple music answers
    monkeypatch.setattr(odesli, "_fetch", lambda url: ANSWER)
    apple = _FakeClient(track={"id": "1499378615", "name": "Blinding Lights", "artists": ["The Weeknd"]})
    res = by_id.resolve_identifier("https://song.link/s/" + SPOTIFY_TRACK, deps=None,
                                   client_resolver=_resolver_from({"itunes": apple}))
    assert res["available"] is True and res["source"] == "itunes"
    assert apple.track_calls == ["1499378615"]


def test_search_by_link_says_so_when_song_link_has_nothing(monkeypatch):
    monkeypatch.setattr(odesli, "_fetch", lambda url: {"linksByPlatform": {}})
    res = by_id.resolve_identifier("https://song.link/s/x", deps=None,
                                   client_resolver=_resolver_from({}))
    assert res["available"] is False and "song.link" in res["message"]


# ── album link matching ──────────────────────────────────────────────────────

def test_an_album_link_page_finds_its_release(monkeypatch):
    from core.imports import album_link
    monkeypatch.setattr(odesli, "_fetch", lambda url: {"linksByPlatform": {
        "tidal": {"url": "https://listen.tidal.com/album/134858526"},
        "deezer": {"url": "https://www.deezer.com/album/135542532"},
    }})
    deezer = _Client(album={"id": "135542532", "name": "After Hours"})
    out = album_link.lookup_album_link("https://album.link/d/135542532",
                                       client_for=_only("deezer", deezer))
    # tidal can't be looked up for a release here, deezer can
    assert out["source"] == "deezer" and out["albums"][0]["name"] == "After Hours"


def test_an_album_link_page_with_nothing_usable_says_so(monkeypatch):
    from core.imports import album_link
    monkeypatch.setattr(odesli, "_fetch", lambda url: {"linksByPlatform": {
        "tidal": {"url": "https://listen.tidal.com/album/1"}}})
    out = album_link.lookup_album_link("https://album.link/x", client_for=lambda s: None)
    assert out["albums"] == [] and "song.link" in out["message"]


def test_ordinary_text_is_still_not_a_link():
    from core.imports import album_link
    assert album_link.lookup_album_link("after hours deluxe") is None
