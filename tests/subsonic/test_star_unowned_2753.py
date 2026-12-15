"""#2753: a heart on a song you don't own (otf-), as Feishin sends it. it
never showed, unstar took nothing back, Liked Songs refused a removal, and a
heart on the Liked Songs copy wished for it a second time with its artists
merged into one ("A, B, C")."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

import core.permission_store as PS
from core.playlists import user_playlists as up
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth

ON = {"music_apps.on_the_fly_enabled": True}
SPOTIFY_ID = "3Ltu1EsS0IiHNJcJYwfTkL"
ARTISTS = ["Konomi Suzuki", "Ashnikko", "Re:ZERO Music"]


def _wishes(mdb):
    with closing(mdb._get_connection()) as conn:
        rows = conn.execute("SELECT spotify_track_id, spotify_data FROM wishlist_tracks ORDER BY id").fetchall()
    return [(r[0], [a.get("name") for a in json.loads(r[1] or "{}").get("artists") or []]) for r in rows]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(PS, "music_rights", lambda db, p: {"mode": "download"})
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    s = Seed(mdb)
    s.track(s.album(s.artist("Owned"), "Owned", year=2020), "Owned", n=1, duration=1000, path="/x.flac")
    pid, auth = _make_auth(mdb)
    flask_app = _make_app(mdb, ON)

    def call(method, **data):
        with flask_app.test_client() as c:
            return c.post(f"/rest/{method}", data={**auth, **data}).get_json()["subsonic-response"]

    # a searched song with three credited artists, as the search registers it
    row = OTF.register_track(mdb, title="Recollect", artist=", ".join(ARTISTS), album="Recollect",
                             duration_ms=190965, spotify_id=SPOTIFY_ID, artists=ARTISTS)
    return mdb, pid, call, "otf-%d" % row["id"]


def _liked(call):
    pls = call("getPlaylists")["playlists"].get("playlist", [])
    liked = next(p for p in pls if p["name"].lower() == "liked songs")
    return liked["id"], call("getPlaylist", id=liked["id"])["playlist"].get("entry", [])


def test_the_heart_shows_everywhere_and_unstar_takes_it_back(app):
    mdb, _pid, call, sid = app
    call("star", id=sid)
    assert _wishes(mdb) == [(SPOTIFY_ID, ARTISTS)]
    assert call("getSong", id=sid)["song"].get("starred")
    assert [x["id"] for x in call("getStarred2")["starred2"].get("song", [])] == [sid]
    assert [x["id"] for x in call("getStarred")["starred"].get("song", [])] == [sid]
    _lid, entries = _liked(call)
    assert [(e["id"], bool(e.get("starred"))) for e in entries] == [(sid, True)]

    call("unstar", id=sid)
    assert call("getSong", id=sid)["song"].get("starred") is None
    assert call("getStarred2")["starred2"].get("song", []) == []
    assert _liked(call)[1] == []
    assert _wishes(mdb) == [], "the wish the heart made goes with it"


def test_the_liked_songs_copy_is_the_same_song(app):
    """the Liked Songs entry carries the song's id and artists: it opens as
    the same on-the-fly song, so a heart there is the same heart"""
    mdb, _pid, call, sid = app
    call("star", id=sid)
    _lid, entries = _liked(call)
    assert [e["id"] for e in entries] == [sid]
    stored = mdb.get_mirrored_playlist_tracks(up.liked_playlist(mdb, _pid)["id"])
    assert json.loads(stored[0]["extra_data"]) == {"origin": {"source": "spotify", "id": SPOTIFY_ID},
                                                   "artists": ARTISTS}
    call("star", id=entries[0]["id"])
    assert _wishes(mdb) == [(SPOTIFY_ID, ARTISTS)], "one wish, every artist on its own"
    assert len(_liked(call)[1]) == 1


def test_liked_songs_takes_a_removal_from_an_app(app):
    mdb, _pid, call, sid = app
    call("star", id=sid)
    lid, _entries = _liked(call)
    r = call("updatePlaylist", playlistId=lid, name="Something else")
    assert r["status"] == "failed", "never renamed"
    r = call("updatePlaylist", playlistId=lid, name="Liked Songs", songIndexToRemove="0")
    assert r["status"] == "ok", r
    assert _liked(call)[1] == []
    assert call("getSong", id=sid)["song"].get("starred") is None
    assert _wishes(mdb) == [], "taken out of Liked Songs is a heart taken back"
    r = call("deletePlaylist", id=lid)
    assert r["status"] == "failed", "Liked Songs is never deleted from an app"


def test_unstar_leaves_a_wish_made_elsewhere(app):
    mdb, pid, call, sid = app
    mdb.add_to_wishlist_detailed(
        spotify_track_data={"id": SPOTIFY_ID, "name": "Recollect", "artists": [{"name": a} for a in ARTISTS],
                            "album": {"name": "Recollect", "artists": [{"name": ARTISTS[0]}], "images": []}},
        failure_reason="wanted", source_type="manual", profile_id=pid, user_initiated=True)
    call("star", id=sid)
    call("unstar", id=sid)
    assert [w[0] for w in _wishes(mdb)] == [SPOTIFY_ID]


def test_unstar_leaves_a_wish_a_playlist_add_made(app):
    """added to a playlist first (that wishes for it too), then hearted and
    unhearted: the playlist still wants it"""
    mdb, _pid, call, sid = app
    created = call("createPlaylist", name="Mine")["playlist"]
    call("updatePlaylist", playlistId=created["id"], songIdToAdd=sid)
    call("star", id=sid)
    call("unstar", id=sid)
    assert [w[0] for w in _wishes(mdb)] == [SPOTIFY_ID]


def test_a_liked_entry_saved_by_name_only_is_the_song_it_was(app):
    """a song liked before its entry carried an id: Liked Songs opens it as
    the on-the-fly song it was liked from, not a new one with no id"""
    mdb, pid, call, sid = app
    up.like(mdb, pid, [{"name": "Recollect", "artist": ", ".join(ARTISTS), "album": "Recollect",
                        "duration_ms": 190965}])
    _lid, entries = _liked(call)
    assert [e["id"] for e in entries] == [sid]
    assert entries[0].get("starred"), "and shows its heart"
    call("star", id=sid)
    assert _wishes(mdb) == [(SPOTIFY_ID, ARTISTS)]


def test_a_playlist_entry_keeps_the_song_id_and_artists():
    track = up.clean_track({"name": "Recollect", "artist": "A, B", "source": "spotify",
                            "source_id": SPOTIFY_ID, "artists": ["A", {"name": "B"}, "A"]})
    assert track["extra_data"] == {"origin": {"source": "spotify", "id": SPOTIFY_ID}, "artists": ["A", "B"]}
    assert "extra_data" not in up.clean_track({"name": "Solo", "artist": "A", "artists": ["A"]})


def test_liked_songs_rows_are_matched_once_per_version(app, monkeypatch):
    """a liked song you don't own made the playlist cache miss on every
    request: every row matched against the library again, each time"""
    import api.subsonic as API
    mdb, _pid, call, sid = app
    call("star", id=sid)
    call("getAlbumList2", type="newest")
    seen = []
    real = API._row_track_id
    monkeypatch.setattr(API, "_row_track_id", lambda lib, r: seen.append(1) or real(lib, r))
    keys = []
    real_rows = API._playlist_rows_otf
    monkeypatch.setattr(API, "_playlist_rows_otf", lambda *a: keys.append(1) or real_rows(*a))
    call("getAlbumList2", type="newest")
    call("getSong", id=sid)
    assert seen == [] and keys == []


def test_listing_starred_songs_writes_nothing(app, monkeypatch):
    from core.subsonic import catalogue as C
    mdb, _pid, call, sid = app
    row = C.album_row_for(mdb, 77, name="Recollect", artist_name="Konomi Suzuki", artist_provider_id=88)
    OTF.link_ext_album(mdb, int(sid.split("-")[1]), int(row["id"]))
    call("star", id=sid)
    from api import subsonic as API
    monkeypatch.setattr(API, "_catalogue_on", lambda ctx: True)
    first = call("getStarred2")["starred2"]["song"]
    assert first[0]["albumId"] == "xal-%d" % row["id"]

    def no_writes(*a, **k):
        raise AssertionError("a write on a read")
    monkeypatch.setattr(C, "_remember", no_writes)
    again = call("getStarred2")
    assert again["status"] == "ok" and again["starred2"]["song"][0]["albumId"] == first[0]["albumId"]


def test_only_answers_with_songs_are_looked_through(app, monkeypatch):
    import api.subsonic as API
    _mdb, _pid, call, sid = app
    walked = []
    monkeypatch.setattr(API, "_mark_otf_stars", lambda ctx, out: walked.append(1))
    call("getAlbumList2", type="newest")
    call("getArtists")
    assert walked == []
    call("getSong", id=sid)
    assert walked == [1]


def test_a_heart_is_not_a_likely_match(app):
    """an owned "Recollect (Remastered)" already liked is not this song: the
    heart still goes in, and taking it back leaves the owned one liked"""
    mdb, _pid, call, sid = app
    s = Seed(mdb)
    tid = s.track(s.album(s.artist("Konomi Suzuki"), "Best Of", year=2021), "Recollect (Remastered)", n=1,
                  duration=191000, path="/music/recollect.flac")
    call("star", id="tr-%d" % tid)
    call("star", id=sid)
    assert call("getSong", id=sid)["song"].get("starred")
    call("unstar", id=sid)
    assert [e["id"] for e in _liked(call)[1]] == ["tr-%d" % tid]
    assert call("getSong", id=sid)["song"].get("starred") is None


def test_unstar_leaves_a_song_the_library_monitors(app):
    """its album monitored in the library: the wish stays and the track gets
    no "not wanted" rule that would beat the album's"""
    from contextlib import closing
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    mdb, pid, call, sid = app
    s = Seed(mdb)
    al = s.album(s.artist("Konomi Suzuki"), "Recollect", year=2020)
    with closing(mdb._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_tracks (album_id, title, track_number, disc_number, duration, spotify_id) "
                     "VALUES (?, 'Recollect', 1, 1, 190965, ?)", (al, SPOTIFY_ID))
        record_rule(conn, "album", al, True, PROVENANCE_USER, profile_id=pid)
        conn.commit()
    call("star", id=sid)
    call("unstar", id=sid)
    assert [w[0] for w in _wishes(mdb)] == [SPOTIFY_ID]
    with closing(mdb._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_monitor_rules WHERE entity_type = 'track' "
                            "AND monitored = 0").fetchone()[0] == 0


def test_a_song_put_in_liked_songs_is_a_heart(app):
    mdb, pid, call, sid = app
    up.liked_playlist(mdb, pid, create=True)
    lid, _ = _liked(call)
    call("updatePlaylist", playlistId=lid, songIdToAdd=sid)
    assert SPOTIFY_ID in [w[0] for w in _wishes(mdb)]
    entries = _liked(call)[1]
    idx = [e["id"] for e in entries].index(sid)
    call("updatePlaylist", playlistId=lid, songIndexToRemove=str(idx))
    assert SPOTIFY_ID not in [w[0] for w in _wishes(mdb)], "a removal takes it back, as an unstar does"
