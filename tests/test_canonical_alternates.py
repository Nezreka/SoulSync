"""Tests for #767-2 alternate-edition fetching: the pure same-release name
matcher, and the production default_fetch_alternates wired over fake source APIs."""

from __future__ import annotations

from types import SimpleNamespace

import core.metadata.canonical_resolver as cr
from core.metadata.canonical_resolver import (
    _release_name_key,
    _same_release,
    default_fetch_alternates,
)


# ── pure same-release name matching ───────────────────────────────────────────

def test_release_name_key_strips_editions_and_punctuation():
    assert _release_name_key("Scatterbrain") == "scatterbrain"
    assert _release_name_key("Scatterbrain (Deluxe Edition)") == "scatterbrain"
    assert _release_name_key("Scatterbrain - Single") == "scatterbrain"
    assert _release_name_key("Scatterbrain [Remastered]") == "scatterbrain"
    assert _release_name_key("Scatterbrain (Expanded)") == "scatterbrain"


def test_same_release_matches_editions_of_one_album():
    assert _same_release("Scatterbrain", "Scatterbrain (Deluxe)")
    assert _same_release("Scatterbrain - Single", "Scatterbrain (Deluxe Edition)")
    assert _same_release("The Wall", "The Wall [Remastered]")


def test_same_release_rejects_different_albums():
    assert not _same_release("Scatterbrain", "Brain Scatter")
    assert not _same_release("Yellow", "Parachutes")
    assert not _same_release("", "Anything")  # empty key never matches


# ── production fetcher over fake source APIs ──────────────────────────────────

SINGLE = [{"name": "Scatterbrain", "track_number": 1, "duration_ms": 129_000}]
DELUXE = [{"name": "Intro", "track_number": 1, "duration_ms": 200_000}] + [
    {"name": f"Track {i}", "track_number": i + 1, "duration_ms": 180_000}
    for i in range(1, 10)
]


def _install_fake_apis(monkeypatch, *, artist_albums, tracklists, album_meta=None):
    """Patch the album_tracks module functions default_fetch_alternates imports."""
    import core.metadata.album_tracks as at

    monkeypatch.setattr(at, "get_album_for_source",
                        lambda s, aid: (album_meta or {}).get(aid), raising=True)
    monkeypatch.setattr(at, "get_artist_albums_for_source",
                        lambda s, a_id, a_name, **kw: artist_albums, raising=True)
    # default_fetch_alternates pulls per-edition tracklists via default_fetch_tracklist,
    # which calls get_album_tracks_for_source in the metadata_service module.
    monkeypatch.setattr(
        "core.metadata_service.get_album_tracks_for_source",
        lambda s, aid: tracklists.get(aid), raising=True,
    )


def test_default_fetch_alternates_finds_the_single(monkeypatch):
    artist_albums = [
        {"id": "sp_deluxe", "name": "Scatterbrain (Deluxe)"},
        {"id": "sp_single", "name": "Scatterbrain - Single"},
        {"id": "other", "name": "A Different Album"},
    ]
    tracklists = {"sp_deluxe": DELUXE, "sp_single": SINGLE, "other": SINGLE}
    _install_fake_apis(monkeypatch, artist_albums=artist_albums, tracklists=tracklists)

    out = default_fetch_alternates(
        "spotify", "sp_deluxe",
        artist_id="art1", artist_name="The Band", album_title="Scatterbrain",
    )
    ids = {e["album_id"] for e in out}
    assert ids == {"sp_deluxe", "sp_single"}      # the unrelated album is excluded
    single = next(e for e in out if e["album_id"] == "sp_single")
    assert len(single["tracks"]) == 1 and single["tracks"][0]["duration_ms"] == 129_000


def test_default_fetch_alternates_discovers_artist_from_album_meta(monkeypatch):
    # No artist context supplied -> it must call get_album_for_source to learn it.
    album_meta = {"sp_deluxe": {"title": "Scatterbrain", "artist_id": "art1", "artist": "The Band"}}
    artist_albums = [{"id": "sp_single", "name": "Scatterbrain (Single)"}]
    tracklists = {"sp_single": SINGLE}
    _install_fake_apis(monkeypatch, artist_albums=artist_albums,
                       tracklists=tracklists, album_meta=album_meta)

    out = default_fetch_alternates("spotify", "sp_deluxe")
    assert [e["album_id"] for e in out] == ["sp_single"]


def test_musicbrainz_alternates_search_name_when_local_artist_has_no_mbid(monkeypatch):
    import core.metadata.album_tracks as at

    calls = []

    def search_artists(name, **kwargs):
        calls.append(("search", name))
        return [{"id": "8e3bb70b-cb74-4296-9bbd-ae00050fd4ca", "name": name}]

    def artist_albums(artist_id, **kwargs):
        calls.append(("albums", artist_id))
        return [{"id": "alternate", "name": "Scatterbrain (Single)"}]

    client = SimpleNamespace(search_artists=search_artists, get_artist_albums=artist_albums)
    monkeypatch.setattr(at.metadata_registry, "get_client_for_source", lambda source: client)
    monkeypatch.setattr(
        "core.metadata_service.get_album_tracks_for_source",
        lambda source, album_id: SINGLE if album_id == "alternate" else None,
    )

    out = default_fetch_alternates(
        "musicbrainz", "linked", artist_id="", artist_name="The Band",
        album_title="Scatterbrain",
    )
    assert [item["album_id"] for item in out] == ["alternate"]
    assert calls == [
        ("search", "The Band"),
        ("albums", "8e3bb70b-cb74-4296-9bbd-ae00050fd4ca"),
    ]


def test_default_fetch_alternates_empty_when_no_artist(monkeypatch):
    _install_fake_apis(monkeypatch, artist_albums=[], tracklists={})
    out = default_fetch_alternates("spotify", "x", album_title="Scatterbrain")
    assert out == []  # no artist id/name and no album meta -> nothing to search


def test_default_fetch_alternates_caps_editions(monkeypatch):
    # 10 same-release editions, cap is 6.
    artist_albums = [{"id": f"e{i}", "name": "Scatterbrain (Version %d)" % i} for i in range(10)]
    tracklists = {f"e{i}": SINGLE for i in range(10)}
    _install_fake_apis(monkeypatch, artist_albums=artist_albums, tracklists=tracklists)
    out = default_fetch_alternates(
        "spotify", "e0", artist_id="a", album_title="Scatterbrain", max_editions=6,
    )
    assert len(out) == 6


# ── one run over many albums of an artist ─────────────────────────────────────

def test_a_run_asks_for_an_artists_albums_once(monkeypatch):
    import core.metadata.album_tracks as at
    asked, answer = [], [[]]
    _install_fake_apis(monkeypatch, artist_albums=[], tracklists={"s1": SINGLE, "d1": DELUXE})
    monkeypatch.setattr(at, "get_artist_albums_for_source",
                        lambda s, a_id, a_name, **kw: asked.append((s, a_id)) or answer[0])
    lists = cr.ArtistAlbumLists(keep=2)

    def alternates(title, artist_id="a1", source="itunes"):
        found = default_fetch_alternates(source, "x", artist_id=artist_id, artist_name="Artist",
                                         album_title=title, list_artist_albums=lists)
        return [f["album_id"] for f in found]

    assert alternates("Scatterbrain") == []            # nothing: maybe a failed answer
    answer[0] = [{"id": "s1", "name": "Scatterbrain"}, {"id": "d1", "name": "Other (Deluxe)"}]
    assert alternates("Scatterbrain") == ["s1"] and alternates("Other") == ["d1"]
    assert asked == [("itunes", "a1")] * 2             # asked again after the empty one, then kept
    alternates("Other", source="musicbrainz")          # another service's list is its own
    alternates("Other", artist_id="a2")
    assert len(asked) == 4
    alternates("Other")                                # the oldest one made room
    assert len(asked) == 5
