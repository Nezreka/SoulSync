"""Per-server curation readers (Cremonies, phase 2).

Jellyfin and Navidrome differ in a way that shapes the whole feature:

* Jellyfin's ``UserData`` is per-user but an ADMIN key can read anyone's, so
  one credential covers the server.
* Subsonic scopes ``getStarred2`` and ratings to the AUTHENTICATED user with no
  admin impersonation, so reading another user's favourites needs their own
  password — which is exactly what Cremonies said. Playlists are the exception,
  since ``getPlaylists`` takes an admin-only ``username`` parameter.

No network: the request layer is stubbed. The recurring assertion is that a
failed read OMITS that user rather than recording them as empty, because empty
means "likes nothing" and would withdraw protection.
"""

from __future__ import annotations

import pytest

from types import SimpleNamespace

from core.jellyfin_client import JellyfinClient
from core.navidrome_client import NavidromeClient
from core.plex_client import PlexClient, _plex_track_path


# ── Navidrome ─────────────────────────────────────────────────────────────

@pytest.fixture
def nav(monkeypatch):
    client = NavidromeClient.__new__(NavidromeClient)
    client.base_url = "http://nav:4533"
    client.username = "admin"
    client.password = "adminpw"
    client.ensure_connection = lambda: True
    return client


def _nav_stub(responses, seen):
    def _make_request(endpoint, params=None, as_user=None):
        seen.append({"endpoint": endpoint, "params": params, "as_user": as_user})
        value = responses.get(endpoint)
        if isinstance(value, Exception):
            raise value
        return value
    return _make_request


def test_navidrome_reads_starred_for_the_configured_account(nav):
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {"song": [
            {"path": "Artist/Album/01 Track.flac", "userRating": 4},
        ]}},
        "getPlaylists": {"playlists": {"playlist": []}},
    }, seen)

    signals = nav.get_curation_signals()
    assert list(signals) == ["admin"]
    row = signals["admin"][0]
    assert row["favorite"] is True and row["rating"] == 4


def test_navidrome_uses_each_users_own_credentials_for_starred(nav):
    """Subsonic has no admin path to someone else's stars, so the request must
    authenticate AS that user."""
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {"song": [{"path": "A/B/c.flac"}]}},
        "getPlaylists": {"playlists": {"playlist": []}},
    }, seen)

    nav.get_curation_signals(users=[("alice", "alicepw"), ("bob", "bobpw")])
    starred_calls = [c for c in seen if c["endpoint"] == "getStarred2"]
    # the configured account is read too: listing other users used to drop the
    # admin's own stars from the protection
    assert [c["as_user"] for c in starred_calls] == [
        ("admin", "adminpw"), ("alice", "alicepw"), ("bob", "bobpw")]


def test_navidrome_reads_each_username_once(nav):
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {"song": [{"path": "A/B/c.flac"}]}},
        "getPlaylists": {"playlists": {"playlist": []}},
    }, seen)
    signals = nav.get_curation_signals(users=[("Admin", "adminpw"), ("alice", "a"), ("alice", "a")])
    assert sorted(signals) == ["admin", "alice"]


def test_navidrome_reads_playlists_as_admin_on_the_users_behalf(nav):
    """Playlists DO have an admin-only username parameter, so they must not
    burn the user's own credentials."""
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {}},
        "getPlaylists": {"playlists": {"playlist": [{"id": "p1"}]}},
        "getPlaylist": {"playlist": {"entry": [{"path": "A/B/c.flac"}]}},
    }, seen)

    signals = nav.get_curation_signals(users=[("alice", "alicepw")])
    playlist_call = next(c for c in seen if c["endpoint"] == "getPlaylists"
                         and c["params"] == {"username": "alice"})
    assert playlist_call["as_user"] is None, "used alice's credentials for an admin call"
    assert signals["alice"][0]["in_playlist"] is True


def test_navidrome_a_failed_user_is_omitted_not_emptied(nav):
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": RuntimeError("401"),
        "getPlaylists": RuntimeError("401"),
    }, seen)
    assert nav.get_curation_signals(users=[("alice", "pw")]) == {}


def test_navidrome_a_single_song_object_is_handled(nav):
    """Subsonic collapses a one-element list into a bare object."""
    seen = []
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {"song": {"path": "A/B/c.flac"}}},
        "getPlaylists": {"playlists": {"playlist": []}},
    }, seen)
    assert len(nav.get_curation_signals()["admin"]) == 1


def test_navidrome_auth_override_does_not_mutate_the_client(nav):
    """The identity must be per-call. Setting it on the shared client is how
    _apply_profile_library leaks one user's identity into every other
    caller — this must not repeat that."""
    before = (nav.username, nav.password)
    params = nav._generate_auth_params("alice", "alicepw")
    assert params["u"] == "alice"
    assert (nav.username, nav.password) == before


def test_navidrome_auth_defaults_to_the_configured_account(nav):
    assert nav._generate_auth_params()["u"] == "admin"


# ── Jellyfin ──────────────────────────────────────────────────────────────

@pytest.fixture
def jf():
    client = JellyfinClient.__new__(JellyfinClient)
    client.base_url = "http://jf:8096"
    client.user_id = "admin-id"
    client.music_library_id = None
    client.ensure_connection = lambda: True
    return client


def test_jellyfin_reads_every_users_favourites_with_one_admin_key(jf):
    jf.get_available_users = lambda: [{"id": "u1", "name": "alice"},
                                      {"id": "u2", "name": "bob"}]
    seen = []

    def _make_request(endpoint, params=None):
        seen.append(endpoint)
        return {"Items": [{
            "Path": "/music/Artist/Album/01 Track.flac",
            "UserData": {"IsFavorite": True, "Rating": 5},
        }]}

    jf._make_request = _make_request
    signals = jf.get_curation_signals()
    assert sorted(signals) == ["alice", "bob"]
    assert signals["alice"][0]["favorite"] is True
    assert any("/Users/u1/Items" in e for e in seen)
    assert any("/Users/u2/Items" in e for e in seen)


def test_jellyfin_skips_items_that_are_neither_favourited_nor_rated(jf):
    jf.get_available_users = lambda: [{"id": "u1", "name": "alice"}]
    jf._make_request = lambda endpoint, params=None: {"Items": [
        {"Path": "/music/a.flac", "UserData": {"IsFavorite": False}},
        {"Path": "/music/b.flac", "UserData": {"IsFavorite": True}},
    ]}
    signals = jf.get_curation_signals()
    assert [r["path"] for r in signals["alice"]] == ["/music/b.flac"]


def test_jellyfin_a_failed_user_is_omitted_not_emptied(jf):
    jf.get_available_users = lambda: [{"id": "u1", "name": "alice"}]

    def _boom(endpoint, params=None):
        raise RuntimeError("500")

    jf._make_request = _boom
    assert jf.get_curation_signals() == {}


def test_jellyfin_no_users_is_not_an_error(jf):
    jf.get_available_users = lambda: []
    assert jf.get_curation_signals() == {}


def test_jellyfin_user_enumeration_failure_returns_nothing(jf):
    def _boom():
        raise RuntimeError("no admin rights")

    jf.get_available_users = _boom
    assert jf.get_curation_signals() == {}


# ── Plex ──────────────────────────────────────────────────────────────────
#
# Single-user by necessity: Plex ratings belong to the account whose token the
# client holds, and reading a home/managed user's needs account switching that
# SoulSync has no support for. So this protects "tracks the owner rated", not
# "tracks anyone likes" — a smaller promise than the other two servers make.

def _plex_track(path, rating=None):
    part = SimpleNamespace(file=path)
    media = SimpleNamespace(parts=[part])
    return SimpleNamespace(media=[media], userRating=rating, ratingKey="1")


@pytest.fixture
def plex():
    client = PlexClient.__new__(PlexClient)
    client.ensure_connection = lambda: True
    client._can_query = lambda: True
    client.server = SimpleNamespace(friendlyName="Home", playlists=lambda: [])
    return client


def test_plex_path_helper_digs_out_the_file():
    assert _plex_track_path(_plex_track("/music/a.flac")) == "/music/a.flac"


def test_plex_path_helper_survives_a_half_loaded_object():
    assert _plex_track_path(SimpleNamespace()) == ""
    assert _plex_track_path(SimpleNamespace(media=[SimpleNamespace(parts=[])])) == ""


def test_plex_reports_ratings_halved_to_the_five_point_scale(plex):
    """Plex stores 0-10; the decision core works in 0-5, where 3 is the
    'above 2 stars' threshold."""
    plex._walk_tracks = lambda: [_plex_track("/music/a.flac", rating=8)]
    signals = plex.get_curation_signals()
    assert signals["Home"][0]["rating"] == 4.0


def test_plex_skips_unrated_tracks(plex):
    plex._walk_tracks = lambda: [_plex_track("/music/a.flac"),
                                _plex_track("/music/b.flac", rating=6)]
    paths = [r["path"] for r in plex.get_curation_signals()["Home"]]
    assert paths == ["/music/b.flac"]


def test_plex_marks_playlist_membership(plex):
    plex._walk_tracks = lambda: []
    plex.server = SimpleNamespace(
        friendlyName="Home",
        playlists=lambda: [SimpleNamespace(
            playlistType="audio",
            items=lambda: [_plex_track("/music/c.flac")])])
    row = plex.get_curation_signals()["Home"][0]
    assert row["in_playlist"] is True and row["path"] == "/music/c.flac"


def test_plex_names_the_playlists_people_made(plex):
    """a playlist's delete asks which ones hold the song. "All Music" holds
    them all and nobody put them there, so it is never named"""
    song = _plex_track("/music/c.flac")
    plex._walk_tracks = lambda: []
    plex.server = SimpleNamespace(friendlyName="Home", playlists=lambda: [
        SimpleNamespace(playlistType="audio", title="All Music", smart=True,
                        items=lambda: [song, _plex_track("/music/d.flac")]),
        SimpleNamespace(playlistType="audio", title="Mix", smart=False, items=lambda: [song])])
    rows = {r["path"]: r for r in plex.get_curation_signals()["Home"]}
    assert rows["/music/c.flac"]["playlists"] == ["Mix"]
    assert rows["/music/d.flac"]["playlists"] == [] and rows["/music/d.flac"]["in_playlist"] is True


def test_navidrome_names_the_playlists(nav):
    nav._make_request = _nav_stub({
        "getStarred2": {"starred2": {}},
        "getPlaylists": {"playlists": {"playlist": [{"id": "p1", "name": "Mix"}]}},
        "getPlaylist": {"playlist": {"entry": [{"path": "A/B/c.flac"}]}},
    }, [])
    assert nav.get_curation_signals()["admin"][0]["playlists"] == ["Mix"]


def test_plex_ignores_video_playlists(plex):
    plex._walk_tracks = lambda: []
    plex.server = SimpleNamespace(
        friendlyName="Home",
        playlists=lambda: [SimpleNamespace(
            playlistType="video",
            items=lambda: [_plex_track("/movies/x.mkv")])])
    assert plex.get_curation_signals()["Home"] == []


def test_plex_a_failed_rating_read_returns_nothing(plex):
    def _boom():
        raise RuntimeError("plex down")

    plex._walk_tracks = _boom
    assert plex.get_curation_signals() == {}


def test_plex_a_failed_playlist_read_keeps_the_ratings(plex):
    """Losing playlists must not lose the ratings already gathered."""
    plex._walk_tracks = lambda: [_plex_track("/music/a.flac", rating=10)]

    def _boom():
        raise RuntimeError("nope")

    plex.server = SimpleNamespace(friendlyName="Home", playlists=_boom)
    assert plex.get_curation_signals()["Home"][0]["rating"] == 5.0
