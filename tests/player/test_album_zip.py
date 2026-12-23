"""an album as one zip: the real route over a real music library, opened again
with python's own zip reader. the same people may have it as the single files,
nothing is packed to disk first and no database connection is held meanwhile."""

from __future__ import annotations

import io
import zipfile

import pytest
from flask import Flask, g

import api.player_offline as api
from core.library2 import album_zip as Z
from core.player import downloads
from core.player import offline_jobs as J
from core.subsonic import library as L

JPEG = b"\xff\xd8\xff" + b"cover" * 20


@pytest.fixture
def mdb(tmp_path, monkeypatch):
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    d = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: d)
    invalidate_library_scope_cache()
    L.forget_snapshots()
    yield d
    L.forget_snapshots()
    invalidate_library_scope_cache()


@pytest.fixture
def pdb(tmp_path, monkeypatch):
    from database.player_database import PlayerDatabase
    J._reset_for_tests()
    d = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr(api, "player_db", lambda: d)
    downloads.set_permission(d, 2, True, 0)
    yield d
    J._reset_for_tests()


def _x(db, sql, params=()):
    with db._get_connection() as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid


@pytest.fixture
def album(mdb, tmp_path):
    """makes an album: rows of (disc, number, title, explicit, file bytes or None)"""
    made = {"n": 0}

    def make(artist="Mitski", title="Be the Cowboy", rows=()):
        ar = _x(mdb, "INSERT INTO lib2_artists (name) VALUES (?)", (artist,))
        al = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, ?)", (ar, title))
        for disc, number, name, explicit, data in rows:
            tid = _x(mdb, "INSERT INTO lib2_tracks (album_id, title, disc_number, track_number, duration, explicit) "
                          "VALUES (?, ?, ?, ?, 180000, ?)", (al, name, disc, number, explicit))
            made["n"] += 1
            path = tmp_path / "music" / str(al) / f"{made['n']}.FLAC"
            path.parent.mkdir(parents=True, exist_ok=True)
            if data is not None:
                path.write_bytes(data)
            _x(mdb, "INSERT INTO lib2_track_files (track_id, path, format, size, is_primary, file_state) "
                    "VALUES (?, ?, 'flac', 68, 1, 'active')", (tid, str(path)))
        return al
    return make


SONGS = [(1, 2, "Nobody", 0, b"two" * 200_000), (1, 1, "Geyser", 0, b"one" * 9)]


def _client(*, profile_id=2, admin=False, **perms):
    app = Flask(__name__)
    app.secret_key = "test"

    @app.before_request
    def _stamp():
        g.profile_id = profile_id
        g.is_admin = admin
        g.perms = None if admin else {"music.access": True, **perms}
        g.perms_source = "admin" if admin else "profile"

    app.register_blueprint(api.create_blueprint())
    return app.test_client()


def _zip(response) -> zipfile.ZipFile:
    assert response.status_code == 200, response.get_json()
    z = zipfile.ZipFile(io.BytesIO(response.data))
    assert z.testzip() is None
    return z


URL = "/api/player/offline/album/{}/zip"


# ── what is in it ────────────────────────────────────────────────────────

def test_the_songs_in_order_with_the_cover_in_the_albums_folder(mdb, pdb, album):
    from core.library2.artwork import artwork_file
    al = album(rows=SONGS)
    artwork_file(mdb, "album", al).write_bytes(JPEG)
    r = _client().get(URL.format(al))
    z = _zip(r)
    assert z.namelist() == ["Mitski - Be the Cowboy/01 Geyser.flac", "Mitski - Be the Cowboy/02 Nobody.flac",
                            "Mitski - Be the Cowboy/cover.jpg"]
    assert z.read("Mitski - Be the Cowboy/02 Nobody.flac") == b"two" * 200_000
    assert z.read("Mitski - Be the Cowboy/cover.jpg") == JPEG
    assert {i.compress_type for i in z.infolist()} == {zipfile.ZIP_STORED}
    assert r.mimetype == "application/zip" and int(r.headers["Content-Length"]) == len(r.data)


def test_the_folders_own_picture_when_none_is_kept(mdb, pdb, album, tmp_path):
    al = album(rows=SONGS)
    (tmp_path / "music" / str(al) / "cover.png").write_bytes(b"\x89PNG" + b"x" * 40)
    assert _zip(_client().get(URL.format(al))).namelist()[-1] == "Mitski - Be the Cowboy/cover.png"


def test_discs_are_told_apart_and_so_are_two_songs_of_one_name(mdb, pdb, album):
    al = album(rows=[(1, 1, "Intro", 0, b"a"), (2, 1, "Intro", 0, b"b"), (2, 1, "Intro", 0, b"c"),
                     (2, None, "Hidden", 0, b"d")])
    z = _zip(_client().get(URL.format(al)))
    assert sorted(n.split("/")[1] for n in z.namelist()) == [
        "1-01 Intro.flac", "2-01 Intro (2).flac", "2-01 Intro.flac", "Hidden.flac"]
    assert z.read("Mitski - Be the Cowboy/2-01 Intro (2).flac") == b"c"


def test_names_in_any_alphabet_and_never_a_way_out_of_the_folder(mdb, pdb, album):
    al = album("Björk", "音楽: \"Live\"", [(1, 1, "../../etc/Þ?", 0, b"a")])
    r = _client().get(URL.format(al))
    assert _zip(r).namelist() == ["Björk - 音楽 Live/01 etc Þ.flac"]
    said = r.headers["Content-Disposition"]
    assert said == ("attachment; filename=\"Bjrk - Live.zip\"; "
                    "filename*=UTF-8''Bj%C3%B6rk%20-%20%E9%9F%B3%E6%A5%BD%20Live.zip")
    assert Z.zip_headers("音楽", 1)["Content-Disposition"].startswith('attachment; filename="Album.zip"; ')


def test_the_check_says_what_it_would_be_and_sends_nothing(mdb, pdb, album, monkeypatch):
    al = album(rows=[*SONGS, (1, 3, "Gone", 0, None)])
    size = len(_client().get(URL.format(al)).data)
    monkeypatch.setattr(Z, "zip_stream", lambda *a: pytest.fail("streamed for a check"))
    assert _client().get(URL.format(al) + "?check=1").get_json() == {
        "success": True, "filename": "Mitski - Be the Cowboy.zip", "size_bytes": size, "songs": 2, "missing": 1}


# ── who may have it ──────────────────────────────────────────────────────

def test_a_member_whose_downloads_are_off_is_refused(mdb, pdb, album):
    al = album(rows=SONGS)
    downloads.set_permission(pdb, 2, False, 0)
    r = _client().get(URL.format(al))
    assert r.status_code == 403 and r.get_json()["error"] == "downloads_disabled"
    assert _client(admin=True, profile_id=1).get(URL.format(al)).status_code == 200


def test_signed_out_or_without_music_gets_nothing(mdb, pdb, album):
    al = album(rows=SONGS)
    assert _client(profile_id=None).get(URL.format(al)).status_code == 401
    r = _client(**{"music.access": False}).get(URL.format(al))
    assert r.status_code == 403 and r.get_json()["error"] == "not_allowed"


def test_songs_this_profile_may_not_play_are_left_out(mdb, pdb, album):
    al = album(rows=[*SONGS, (1, 3, "Rude", 1, b"bad words")])
    assert len(_zip(_client(admin=True, profile_id=1).get(URL.format(al))).namelist()) == 3
    # a member hides explicit songs unless allowed them
    assert [n.split("/")[1] for n in _zip(_client().get(URL.format(al))).namelist()] == [
        "01 Geyser.flac", "02 Nobody.flac"]


def test_an_album_outside_the_profiles_library_is_not_there(mdb, pdb, album, monkeypatch):
    from core.library.personal_library import TABLE, PersonalScope, ensure_table
    al = album(rows=SONGS)
    with mdb._get_connection() as conn:
        ensure_table(conn)
        conn.commit()
    monkeypatch.setattr("core.player.offline_catalog._music_scope", lambda: (PersonalScope(2), False))
    r = _client().get(URL.format(al))
    assert r.status_code == 404 and r.get_json()["error"] == "no_file"
    _x(mdb, f"INSERT INTO {TABLE} (profile_id, track_id) SELECT 2, id FROM lib2_tracks WHERE title = 'Geyser'")
    assert [n.split("/")[1] for n in _zip(_client().get(URL.format(al))).namelist()] == ["01 Geyser.flac"]
    assert _client().get(URL.format(999)).status_code == 404


def test_music_only_the_media_server_can_reach_goes_one_song_at_a_time(mdb, pdb, album, monkeypatch):
    from core.player.sources import music
    al = album(rows=[(1, 1, "Far", 0, None)])
    monkeypatch.setattr(music, "_server_stream", lambda conn, tid: "http://server/stream?token=secret")
    r = _client().get(URL.format(al))
    assert r.status_code == 409 and r.get_json()["error"] == "one_by_one"
    assert b"secret" not in r.data


# ── how it is sent ───────────────────────────────────────────────────────

def test_no_connection_is_held_and_no_song_opened_ahead(mdb, pdb, album, monkeypatch):
    al = album(rows=SONGS)
    held = {"now": 0}
    real = type(mdb)._get_connection

    class Counted:
        def __init__(self, inner):
            self.inner = inner

        def __enter__(self):
            held["now"] += 1
            return self.inner.__enter__()

        def __exit__(self, *exc):
            held["now"] -= 1
            return self.inner.__exit__(*exc)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    monkeypatch.setattr(type(mdb), "_get_connection", lambda self, *a, **k: Counted(real(self, *a, **k)))
    r = _client().get(URL.format(al), buffered=False)
    chunks = r.iter_encoded()
    first = next(chunks)
    assert held["now"] == 0
    # the first piece is the first song's own header, not a packed album
    assert first.startswith(b"PK\x03\x04") and len(first) < 200
    rest = list(chunks)
    assert held["now"] == 0 and sum(map(len, rest)) > 600_000
    assert max(map(len, rest)) <= 256 * 1024
    r.close()


def test_a_song_cut_short_on_the_way_breaks_the_download(tmp_path):
    entries = [Z.Entry("a/01.flac", 10, lambda: io.BytesIO(b"12345"))]
    with pytest.raises(OSError):
        list(Z.zip_stream(entries))


def test_a_song_that_grew_is_sent_as_it_was_measured():
    data = b"".join(Z.zip_stream([Z.Entry("a/01.flac", 5, lambda: io.BytesIO(b"123456789"))]))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None and z.read("a/01.flac") == b"12345"


@pytest.mark.parametrize("limit", [1000, 3000, 0xFFFFFFFF])
def test_sizes_past_four_gigabytes_use_the_wide_format(monkeypatch, limit):
    """the limit is lowered instead of sending four gigabytes: from it on the
    number moves to the 64 bit field, for one big file and for a late one"""
    monkeypatch.setattr(Z, "_LIMIT", limit)
    contents = {"a/1.flac": b"x" * 2000, "a/2.flac": b"y" * 1500, "a/3.flac": b"z" * 5, "a/empty.flac": b""}
    entries = [Z.Entry(name, len(data), lambda data=data: io.BytesIO(data), 1_700_000_000)
               for name, data in contents.items()]
    data = b"".join(Z.zip_stream(entries))
    assert len(data) == Z.zip_length(entries)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        assert {n: z.read(n) for n in z.namelist()} == contents
        assert z.infolist()[0].date_time[:2] == (2023, 11)
    assert (b"PK\x06\x06" in data) == (limit < 0xFFFFFFFF)
