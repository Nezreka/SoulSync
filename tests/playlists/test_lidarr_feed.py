"""a playlist as a list lidarr can follow (core/playlists/lidarr_feed.py).

lidarr adds whoever is on the list and may drop whoever leaves it, so the
cases that matter are the ones where something can't be read: that has to be
an error, never "nobody" and never "you own none of this".
"""

from __future__ import annotations

import sqlite3

import pytest
from flask import Flask, g

from core.playlists import lidarr_feed as feeds
from core.playlists import user_playlists as up
from core.security.session_profile import is_open_profile_path
from database.music_database import MusicDatabase

A, B, C, D = (f"{n}{n}{n}{n}{n}{n}{n}{n}-0000-4000-8000-000000000000" for n in "abcd")


class Brainz:
    """musicbrainz, with the real service's memory"""

    def __init__(self, db, ids=None):
        from core.musicbrainz_service import MusicBrainzService
        self.real = MusicBrainzService.__new__(MusicBrainzService)
        self.real.db = db
        self.ids, self.asked, self.down = ids or {}, [], False

    def _resolve_unambiguous_artist_mbid(self, name):
        self.asked.append(name)
        if self.down:
            raise ConnectionError("503")
        mbid = self.ids.get(name)
        self.real._save_to_cache("artist_recording_pin", name, None, mbid, None, 100 if mbid else 0)
        return mbid


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


def _song(title, artist):
    return {"track_name": title, "artist_name": artist, "album_name": "", "duration_ms": 200000}


@pytest.fixture()
def playlist(db):
    pid = up.create_playlist(db, 1, "Road trip")
    up.add_tracks(db, db.get_mirrored_playlist(pid), [
        _song("One", "Ann"), _song("Two", "Ben, Cat"), _song("Three", "Ann feat. Dan"), _song("Four", "Ella & Fay")])
    return pid


def _own(db, title, artist, mbid=None):
    """a song in the library, with a file"""
    with db._get_connection() as conn:
        aid = conn.execute("INSERT INTO lib2_artists (name, musicbrainz_id) VALUES (?, ?)", (artist, mbid)).lastrowid
        alid = conn.execute("INSERT INTO lib2_albums (title, primary_artist_id) VALUES ('Album', ?)", (aid,)).lastrowid
        tid = conn.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?, ?)", (title, alid)).lastrowid
        conn.execute("INSERT INTO lib2_track_files (track_id, path, file_state) VALUES (?, ?, 'active')",
                     (tid, f"/music/{title}.flac"))
        conn.commit()


# ── the link ─────────────────────────────────────────────────────────────

def test_the_link_is_made_kept_swapped_and_taken_away(db, playlist):
    assert feeds.get(db, playlist) is None
    first = feeds.save(db, playlist)
    assert first["songs"] == "missing" and len(first["token"]) >= 40
    feeds.note_read(db, playlist)
    changed = feeds.save(db, playlist, songs="all")
    assert changed["token"] == first["token"] and changed["songs"] == "all" and changed["read_at"]
    swapped = feeds.save(db, playlist, new_link=True)
    assert swapped["token"] != first["token"] and swapped["songs"] == "all" and swapped["read_at"] is None
    assert feeds.by_token(db, first["token"]) is None
    assert feeds.by_token(db, swapped["token"])["playlist_id"] == playlist
    feeds.remove(db, playlist)
    assert feeds.by_token(db, swapped["token"]) is None
    with pytest.raises(ValueError):
        feeds.save(db, playlist, songs="some")


def test_the_link_goes_with_its_playlist(db, playlist):
    token = feeds.save(db, playlist)["token"]
    assert db.delete_mirrored_playlist(playlist)
    assert feeds.by_token(db, token) is None


def test_an_existing_install_gets_the_table(tmp_path):
    path = str(tmp_path / "old.db")
    MusicDatabase(database_path=path)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE playlist_feeds")
        conn.commit()
    # migrations run once per path per process: forget this one so it upgrades again
    from database import music_database as mdb
    mdb._database_initialized_paths.clear()
    MusicDatabase(database_path=path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM playlist_feeds").fetchone()[0] == 0


def test_only_a_get_for_a_whole_link_is_open_before_sign_in():
    path = feeds.feed_path("x" * 43)
    assert is_open_profile_path(path, "GET")
    for other, method in ((path, "POST"), (path, "DELETE"), (feeds.feed_path("short"), "GET"), (path + "/more", "GET"),
                          (path.replace(".json", ""), "GET"), ("/api/playlist-feed/../profiles.json", "GET"),
                          (path + "\n", "GET"), ("/api/mirrored-playlists/1/lidarr-feed", "GET")):
        assert not is_open_profile_path(other, method), other


# ── who is on it ─────────────────────────────────────────────────────────

def test_only_songs_you_dont_have_count_unless_you_ask_for_all(db, playlist):
    assert feeds.wanted_credits(db, playlist, "missing") == ["Ann", "Ben, Cat", "Ann feat. Dan", "Ella & Fay"]
    _own(db, "One", "Ann")
    _own(db, "Three", "Ann")
    _own(db, "Two", "Ben")
    assert feeds.wanted_credits(db, playlist, "missing") == ["Ella & Fay"]
    assert len(feeds.wanted_credits(db, playlist, "all")) == 4


def test_a_library_that_cant_be_read_isnt_an_empty_one(db, playlist, monkeypatch):
    from core.subsonic.library import Library
    _own(db, "One", "Ann")

    def broken(self, wanted):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(Library, "find_tracks", broken)
    with pytest.raises(sqlite3.OperationalError):
        feeds.wanted_credits(db, playlist, "missing")
    # the playlist page still opens without it, and doesn't remember the half answer
    from core.player import playlists as pp
    rows = db.get_mirrored_playlist_tracks(playlist)
    ids, *_ = pp._matched(db, rows, scope=None, hide_explicit=False, playlist_id=playlist)
    assert ids == [None] * 4
    monkeypatch.undo()
    ids, *_ = pp._matched(db, rows, scope=None, hide_explicit=False, playlist_id=playlist)
    assert ids[0]


def test_a_playlist_that_cant_be_read_isnt_an_empty_one(db, playlist, monkeypatch):
    feed = feeds.save(db, playlist)
    with db._get_connection() as conn:
        conn.execute("ALTER TABLE mirrored_playlist_tracks RENAME COLUMN track_name TO gone")
        conn.commit()
    with pytest.raises(sqlite3.OperationalError):
        feeds.artists_for(db, Brainz(db), feed)


def test_a_credit_is_its_whole_name_first_then_the_first_one_named(db):
    brainz = Brainz(db, {"Ella & Fay": A, "Ben": B, "Cat": C, "Ann": D})
    credits = ["Ella & Fay", "Ben, Cat", "Ann feat. Dan", "Nobody"]
    before = feeds.resolve(db, credits)
    assert before == {"artists": [], "unknown": [], "waiting": credits}
    feeds.look_up(db, brainz, credits)
    found = feeds.resolve(db, credits)
    assert found["artists"] == [{"mbid": A, "name": "Ella & Fay"}, {"mbid": B, "name": "Ben"}, {"mbid": D, "name": "Ann"}]
    assert found["unknown"] == ["Nobody"] and found["waiting"] == []
    # everything is remembered: asking again asks nobody
    asked = len(brainz.asked)
    assert feeds.look_up(db, brainz, credits) == 0 and len(brainz.asked) == asked


def test_the_first_name_waits_until_the_whole_credit_is_answered(db):
    """"Ben" is known, but "Ben & Jerry" may be an act of its own"""
    brainz = Brainz(db, {"Ben": B})
    feeds.look_up(db, brainz, ["Ben"])
    assert feeds.resolve(db, ["Ben & Jerry"])["waiting"] == ["Ben & Jerry"]
    feeds.look_up(db, brainz, ["Ben & Jerry"])
    assert feeds.resolve(db, ["Ben & Jerry"])["artists"] == [{"mbid": B, "name": "Ben"}]


def test_the_librarys_own_ids_come_first_and_two_with_one_name_settle_nothing(db):
    _own(db, "x", "Ann", A)
    _own(db, "y", "ann", A)
    _own(db, "z", "Ben", B)
    _own(db, "w", "Ben", C)
    found = feeds.resolve(db, ["ANN", "Ben"])
    assert found["artists"] == [{"mbid": A, "name": "ANN"}] and found["waiting"] == ["Ben"]


def test_an_artist_once_found_never_drops_off_and_nobody_is_asked_again_after_a_month(db):
    brainz = Brainz(db, {"Ann": A})
    feeds.look_up(db, brainz, ["Ann", "Nobody"])
    with db._get_connection() as conn:
        conn.execute("UPDATE musicbrainz_cache SET last_updated = '2020-01-01 00:00:00'")
        conn.commit()
    found = feeds.resolve(db, ["Ann", "Nobody"])
    assert found["artists"] == [{"mbid": A, "name": "Ann"}] and found["waiting"] == ["Nobody"]


def test_an_outage_stops_the_asking_and_the_rest_keep_waiting(db):
    brainz = Brainz(db, {"Ann": A})
    brainz.down = True
    assert feeds.look_up(db, brainz, ["Ann", "Ben"]) == 0
    assert brainz.asked == ["Ann"]  # not a whole playlist of timeouts
    assert feeds.resolve(db, ["Ann", "Ben"])["waiting"] == ["Ann", "Ben"]


def test_one_lookup_at_a_time_per_playlist(db, monkeypatch):
    import threading
    hold, ran = threading.Event(), []

    def slow(_db, _service, credits):
        ran.append(list(credits))
        hold.wait(10)

    monkeypatch.setattr(feeds, "look_up", slow)
    assert feeds.look_up_soon(db, None, 7, ["Ann"])
    assert not feeds.look_up_soon(db, None, 7, ["Ann"])
    assert not feeds.look_up_soon(db, None, 8, [])
    hold.set()
    for t in threading.enumerate():
        if t.name == "playlist-feed-7":
            t.join(10)
    assert ran == [["Ann"]] and 7 not in feeds._looking


# ── the routes ───────────────────────────────────────────────────────────

@pytest.fixture()
def world(db, playlist, monkeypatch):
    import api.mirrored_playlists as mpl
    import core.musicbrainz_service as mbs
    who = {"id": 1, "admin": True}
    brainz = Brainz(db, {"Ann": A, "Ben": B, "Ella & Fay": C})
    monkeypatch.setattr(mpl, "get_database", lambda: db)
    monkeypatch.setattr(mpl, "get_current_profile_id", lambda: who["id"])
    monkeypatch.setattr(mpl, "_mirror_scope_profile_id", lambda: None if who["admin"] else who["id"])
    monkeypatch.setattr(mbs, "get_musicbrainz_service", lambda: brainz)
    # in this thread, so an answer is there when the next read asks
    monkeypatch.setattr(feeds, "look_up_soon", lambda d, s, pid, credits: feeds.look_up(d, s, credits))
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        g.is_admin = who["admin"]

    app.register_blueprint(mpl.create_blueprint())
    return {"client": app.test_client(), "who": who, "brainz": brainz, "url": f"/api/mirrored-playlists/{playlist}/lidarr-feed"}


def test_lidarr_reads_the_artists_and_the_page_says_so(world, db, playlist):
    c, url = world["client"], world["url"]
    assert c.get(url).get_json() == {"success": True, "on": False}
    made = c.post(url, json={}).get_json()
    assert made["on"] and made["waiting"] == 4 and made["read_at"] is None
    res = c.get(made["path"])
    assert res.status_code == 200 and res.headers["Cache-Control"] == "no-store"
    assert res.get_json() == [{"MusicBrainzId": A, "ArtistName": "Ann"}, {"MusicBrainzId": B, "ArtistName": "Ben"},
                              {"MusicBrainzId": C, "ArtistName": "Ella & Fay"}]
    after = c.get(url).get_json()
    assert after["artists"] == 3 and after["waiting"] == 0 and after["read_at"]
    # what you got leaves the list
    _own(db, "Four", "Ella & Fay")
    assert C not in res.get_json()[0].values() and [a["MusicBrainzId"] for a in c.get(made["path"]).get_json()] == [A, B]


def test_turning_it_off_and_a_wrong_link(world):
    c, url = world["client"], world["url"]
    path = c.post(url, json={}).get_json()["path"]
    assert c.get(feeds.feed_path("x" * 43)).status_code == 404
    assert c.delete(url).get_json() == {"success": True, "on": False}
    assert c.get(path).status_code == 404
    assert c.post(url, json={"songs": "nope"}).status_code == 400


def test_somebody_elses_playlist_has_no_link_for_you(world, db):
    c, url = world["client"], world["url"]
    world["who"].update(id=db.create_profile(name="sam"), admin=False)
    for call in (c.get, c.delete):
        assert call(url).status_code == 404
    assert c.post(url, json={}).status_code == 404


def test_a_list_that_cant_be_worked_out_is_an_error(world, monkeypatch):
    c, url = world["client"], world["url"]
    path = c.post(url, json={}).get_json()["path"]

    def broken(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(feeds, "wanted_credits", broken)
    assert c.get(path).status_code == 500 and c.get(url).status_code == 500


def test_a_blocked_artist_stays_off(world, monkeypatch):
    from core.discovery.blocked import BlockedArtists
    c, url = world["client"], world["url"]

    class Blocked:
        def blocks_artist(self, item):
            return item["name"] == "Ann" and item["mbid"] == A

    seen = []
    monkeypatch.setattr(BlockedArtists, "load", classmethod(lambda cls, d, pid: seen.append(pid) or Blocked()))
    path = c.post(url, json={}).get_json()["path"]
    assert [a["ArtistName"] for a in c.get(path).get_json()] == ["Ben", "Ella & Fay"]
    assert set(seen) == {1}
