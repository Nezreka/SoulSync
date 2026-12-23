"""music at a friend's: the shared library's songs and nothing about the people
who live there; a visitor's own limits hold there; a song played there is a
play in the visitor's own history."""

from __future__ import annotations

import json

import pytest

web_server = pytest.importorskip("web_server")

from core.friends import limits as Lm  # noqa: E402
from core.friends import sharing as SH  # noqa: E402
from tests import lib2_seed as seed  # noqa: E402
from tests.test_friend_place import Answer, _client, friend  # noqa: E402,F401
from tests.test_friend_sharing import FRIEND, _ask, _share  # noqa: E402
from tests.test_friend_sharing import friend as linked  # noqa: E402,F401

V2 = "/api/library/v2"


@pytest.fixture
def songs():
    db = web_server.get_database()
    conn = db._get_connection()
    c = {}
    c["clean"] = seed.track(conn, "Friendly Band", "First Album", "Open Song", track_number=1, duration=200000)
    c["bad"] = seed.track(conn, "Friendly Band", "First Album", "Rude Song", track_number=2, explicit=1)
    c["missing"] = seed.track(conn, "Friendly Band", "First Album", "Not Here Yet", owned=False, track_number=3)
    c["wish"] = seed.track(conn, "Wished For Band", "Wanted Album", "Wanted Song", owned=False, monitored=1)
    c["mine"] = seed.track(conn, "Private Band", "Private Album", "Private Song")
    conn.execute("UPDATE lib2_track_files SET owner_profile_id = 77 WHERE track_id = ?", (c["mine"],))
    for name, artist, album in (("album", "Friendly Band", "First Album"), ("wish_album", "Wished For Band", "Wanted Album"),
                                ("mine_album", "Private Band", "Private Album")):
        c[name] = seed.album(conn, artist, album)
    for name, artist in (("artist", "Friendly Band"), ("wish_artist", "Wished For Band"), ("mine_artist", "Private Band")):
        c[name] = seed.artist(conn, artist)
    conn.execute("UPDATE lib2_albums SET album_type = 'album' WHERE id IN (?, ?, ?)",
                 (c["album"], c["wish_album"], c["mine_album"]))
    for album, artist in (("album", "artist"), ("wish_album", "wish_artist"), ("mine_album", "mine_artist")):
        conn.execute("INSERT INTO lib2_album_artists (album_id, artist_id) VALUES (?, ?)", (c[album], c[artist]))
    # one more by the same band that someone here only wants
    c["wanted_too"] = seed.album(conn, "Friendly Band", "Second Album", album_type="album", monitored=1)
    conn.execute("INSERT INTO lib2_album_artists (album_id, artist_id) VALUES (?, ?)", (c["wanted_too"], c["artist"]))
    conn.execute("UPDATE lib2_albums SET monitored = 1 WHERE id = ?", (c["wish_album"],))
    conn.commit()
    from core import library_scope
    was = library_scope.any_own_library_exists
    library_scope.any_own_library_exists = lambda *a, **k: True
    yield c
    library_scope.any_own_library_exists = was
    tracks = [c[k] for k in ("clean", "bad", "missing", "wish", "mine")]
    marks = ",".join("?" * len(tracks))
    conn.execute(f"DELETE FROM lib2_track_files WHERE track_id IN ({marks})", tracks)
    conn.execute(f"DELETE FROM lib2_tracks WHERE id IN ({marks})", tracks)
    albums = (c["album"], c["wish_album"], c["mine_album"], c["wanted_too"])
    conn.execute("DELETE FROM lib2_album_artists WHERE album_id IN (?, ?, ?, ?)", albums)
    conn.execute("DELETE FROM lib2_albums WHERE id IN (?, ?, ?, ?)", albums)
    conn.execute("DELETE FROM lib2_artists WHERE id IN (?, ?, ?)", (c["artist"], c["wish_artist"], c["mine_artist"]))
    conn.commit()
    conn.close()


def _keys(value):
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


PERSONAL = {"liked", "monitored", "wanted", "play_count", "last_played", "rating", "path", "provider_ids", "external_ids",
            "tracks_missing", "quality_profile", "locked", "owner_profile_id", "server_track_id", "file_id"}


def test_no_music_until_it_is_ticked(linked, songs):
    _share(libraries=[1])
    assert _ask(f"{V2}/songs").status_code == 403
    assert _ask(f"/api/player/playable/track/{songs['clean']}").status_code == 403
    assert _ask("/api/player/shared").get_json()["music"] is False
    _share(music=True)                       # music alone is a share too
    assert _ask(f"{V2}/songs?limit=500").status_code == 200
    got = _ask("/api/player/shared").get_json()
    assert (got["music"], got["movies"], got["tv"]) == (True, False, False)


def test_lists_hold_only_songs_that_are_here_and_shared(linked, songs):
    _share(music=True)
    listed = _ask(f"{V2}/songs?limit=500&search=Song").get_json()["songs"]
    names = {s["title"] for s in listed}
    assert {"Open Song", "Rude Song"} <= names
    assert not names & {"Not Here Yet", "Wanted Song", "Private Song"}
    albums = {a["title"] for a in _ask(f"{V2}/albums?limit=500").get_json()["albums"]}
    assert "First Album" in albums and not albums & {"Wanted Album", "Private Album"}
    artists = {a["name"] for a in _ask(f"{V2}/artists?limit=500").get_json()["artists"]}
    assert "Friendly Band" in artists and not artists & {"Wished For Band", "Private Band"}
    # asking for what someone here wants changes nothing
    sly = _ask(f"{V2}/albums?limit=500&monitored=monitored").get_json()["albums"]
    assert {a["title"] for a in sly} == albums


def test_the_pages_carry_nothing_about_anyone(linked, songs):
    _share(music=True)
    album = _ask(f"{V2}/albums/{songs['album']}?resolve=1").get_json()["album"]
    assert [t["title"] for t in album["tracks"]] == ["Open Song", "Rude Song"]
    assert album["track_count"] == album["tracks_present"] == 2
    artist = _ask(f"{V2}/artists/{songs['artist']}").get_json()["artist"]
    releases = [r["title"] for k in ("albums", "eps", "singles") for r in artist[k]]
    assert releases == ["First Album"] and artist["album_count"] == 1
    queue = _ask(f"{V2}/artists/{songs['artist']}/play-queue").get_json()["files"]
    assert {q["track_title"] for q in queue} == {"Open Song", "Rude Song"}
    for path in (f"{V2}/songs?limit=500", f"{V2}/albums?limit=500", f"{V2}/artists?limit=500",
                 f"{V2}/recent-albums", f"{V2}/quick-search?q=friendly", f"{V2}/albums/{songs['album']}",
                 f"{V2}/artists/{songs['artist']}", f"{V2}/artists/{songs['artist']}/play-queue"):
        r = _ask(path)
        assert r.status_code == 200, (path, r.data)
        assert not _keys(r.get_json()) & PERSONAL, path


def test_what_isnt_shared_isnt_there_by_its_number_either(linked, songs):
    _share(music=True)
    for path in (f"{V2}/albums/{songs['wish_album']}", f"{V2}/artists/{songs['wish_artist']}",
                 f"{V2}/albums/{songs['mine_album']}", f"{V2}/artists/{songs['mine_artist']}",
                 f"{V2}/artwork/album/{songs['mine_album']}", f"{V2}/artwork/artist/{songs['wish_artist']}",
                 f"/api/player/playable/track/{songs['mine']}", f"/api/player/stream/track/{songs['mine']}"):
        assert _ask(path).status_code in (403, 404), path


def test_nothing_personal_is_a_route(linked, songs):
    _share(music=True)
    for path in (f"/api/player/music/artist/{songs['artist']}/top", "/api/player/music/listening",
                 "/api/player/music-channels", f"/api/player/music/radio/{songs['clean']}", "/api/user-playlists",
                 f"/api/player/music/radio/album/{songs['album']}",
                 f"{V2}/artists/{songs['artist']}/your-plays", f"{V2}/artists/{songs['artist']}/history",
                 f"{V2}/artists/ids", f"{V2}/songs/ids", f"/api/player/music/album/{songs['album']}/more"):
        assert _ask(path).status_code == 404, path


def test_an_age_limit_hides_explicit_songs(linked, songs):
    _share(music=True, max_rating="PG")
    names = {s["title"] for s in _ask(f"{V2}/songs?limit=500&search=Song").get_json()["songs"]}
    assert "Open Song" in names and "Rude Song" not in names
    tracks = _ask(f"{V2}/albums/{songs['album']}").get_json()["album"]["tracks"]
    assert [t["title"] for t in tracks] == ["Open Song"]
    assert _ask(f"/api/player/playable/track/{songs['bad']}").status_code in (403, 404)


# ── the visitor's own limits ─────────────────────────────────────────────

ALL = {"movies.access": True, "tv.access": True, "music.access": True, "music.library": True, "video.library": True,
       "movies.max_rating": "any", "tv.max_rating": "follow", "music.hide_explicit": False}


@pytest.mark.parametrize("share,mine,want", [
    ("any", "PG", "PG"), ("PG", "any", "PG"), ("PG-13", "R", "PG-13"), ("R", "G", "G"), ("any", "any", "any"),
    ("R", "nonsense", "nonsense")])
def test_the_stricter_age_wins(share, mine, want):
    kid = Lm.of(is_admin=False, perms={**ALL, "movies.max_rating": mine}, clean=False)
    out = Lm.narrow({**ALL, "movies.max_rating": share}, json.dumps(kid))
    assert out["movies.max_rating"] == want
    from api.video.kids import cap_from_perms
    if want == "nonsense":
        assert cap_from_perms(out).movie == 0


def test_limits_only_take_away_and_unreadable_ones_let_nothing_through():
    assert Lm.narrow({**ALL, "tv.access": False}, json.dumps(Lm.of(is_admin=True, perms=None, clean=False)))["tv.access"] is False
    for raw in ("", "nope", "[]", "{}"):
        out = Lm.narrow(ALL, raw)
        assert not any(out[k] for k in ("movies.access", "tv.access", "music.access", "video.library", "music.library"))
        assert out["music.hide_explicit"] is True
    assert not any(Lm.of(is_admin=False, perms=None, clean=False)[k] for k in ("movies", "tv", "music"))


def test_a_kid_is_a_kid_at_a_friends_too(friend, songs):  # noqa: F811
    db = web_server.get_database()
    from core.friends import links as F
    from core.friends import place as P
    SH.save_share(db, F._identity().lookup_id, {**SH.NOTHING, "libraries": [1, 2], "music": True})
    fid = friend["row"]["id"]
    pid = db.create_profile(name="Friend music kid", allowed_sides="both")
    db.update_profile(pid, max_rating="PG", hide_explicit=True)
    P.set_visitors(db, fid, [1, pid])
    path = f"/api/friends/{fid}{V2}/songs?limit=500&search=Song"
    try:
        grown = {s["title"] for s in _client().get(path).get_json()["songs"]}
        kid = {s["title"] for s in _client(pid).get(path).get_json()["songs"]}
        assert "Rude Song" in grown and "Rude Song" not in kid and "Open Song" in kid
        sent = json.loads(friend["sent"][-1][1][Lm.HEADER])
        assert (sent["movie_age"], sent["tv_age"], sent["clean"]) == ("PG", "PG", True)
    finally:
        db.delete_profile(pid)


def test_an_answer_made_without_the_limits_is_not_passed_on(friend, monkeypatch):  # noqa: F811
    from core.friends import wire as W
    real = W.fetch

    def forgetful(*a, **k):
        resp, url = real(*a, **k)
        resp.headers = {n: v for n, v in resp.headers.items() if n.lower() != Lm.HEADER.lower()}
        return resp, url
    monkeypatch.setattr(W, "fetch", forgetful)
    r = _client().get(f"/api/friends/{friend['row']['id']}/api/player/libraries")
    assert (r.status_code, r.get_json()["error"]) == (502, "friend_out_of_date")


# ── a song played there ──────────────────────────────────────────────────

def test_a_play_is_yours_and_never_some_other_song_of_yours(friend, songs):  # noqa: F811
    db = web_server.get_database()
    url = f"/api/friends/{friend['row']['id']}/api/library/log-play"

    def play(title, artist, number):
        r = _client().post(url, json={"track": {"id": str(number), "lib2_track_id": number, "title": title,
                                                "artist": artist, "album": "X"}, "duration_ms": 1000})
        assert r.status_code == 200 and r.get_json()["play_id"], r.data
        with db._get_connection() as conn:
            return dict(conn.execute("SELECT title, artist, lib2_track_id, track_id FROM listening_history WHERE id = ?",
                                     (r.get_json()["play_id"],)).fetchone())
    # their song has the number of another song here
    row = play("Only Alex Has This", "Alex", songs["clean"])
    assert (row["title"], row["lib2_track_id"], row["track_id"]) == ("Only Alex Has This", None, None)
    # one you have too counts on your copy, whatever its number is there
    assert play("Open Song", "Friendly Band", 999999)["lib2_track_id"] == songs["clean"]
    assert not friend["sent"]
