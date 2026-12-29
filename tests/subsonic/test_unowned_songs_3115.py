"""a night with feishin and songs you don't own (#3115 to #3118)."""
from __future__ import annotations

import json
import time

import pytest
from flask import Response

from api import subsonic as S
from core.subsonic import on_the_fly as OTF
from database.music_database import MusicDatabase
from tests.subsonic.conftest import Seed
from tests.subsonic.test_on_the_fly_2422_2425 import _make_app, _make_auth
from tests.subsonic.test_on_the_fly_2460 import _setup_client


def _plays(mdb, row):
    return OTF.get_track(mdb, row["id"])["play_count"]


def _minutes_ago(mdb, row, seconds):
    with mdb._get_connection() as conn:
        conn.execute("UPDATE subsonic_otf_tracks SET last_played_at = ? WHERE id = ?",
                     (time.time() - seconds, row["id"]))
        conn.commit()


def test_a_finished_song_you_own_proves_the_app_scrobbles(tmp_path, monkeypatch):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "Feishin")
    seed = Seed(mdb)
    owned = seed.track(seed.album(seed.artist("MSR"), "Mystic Light Quest"), "Mystic Light Quest", duration=207000)
    b = OTF.register_track(mdb, title="Song B", artist="Someone", duration_ms=304000)

    c.post("/rest/scrobble.view", data={**auth, "id": f"tr-{owned}", "submission": "false"})
    assert not mdb.get_metadata(S._SCROBBLER_KEY)       # now playing alone proves nothing
    c.post("/rest/scrobble.view", data={**auth, "id": f"tr-{owned}", "submission": "true"})
    c.post("/rest/stream.view", data={**auth, "id": f"otf-{b['id']}"}, headers={"Range": "bytes=0-"})
    assert _plays(mdb, b) == 0


@pytest.mark.parametrize("seconds, plays", [(90, 1), (290, 1), (320, 2)])
def test_a_song_started_again_before_its_end_is_one_listen(tmp_path, monkeypatch, seconds, plays):
    mdb, auth, c = _setup_client(tmp_path, monkeypatch, "DumbPlayer")
    b = OTF.register_track(mdb, title="Song B", artist="Someone", duration_ms=304000)
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    _minutes_ago(mdb, b, seconds)
    c.get("/rest/stream", query_string={**auth, "id": f"otf-{b['id']}"})
    assert _plays(mdb, b) == plays


@pytest.fixture
def two_copies(tmp_path, monkeypatch):
    """a listen that begins on the link while the copy is being saved"""
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    song = OTF.register_track(mdb, title="Blind And Frozen", artist="Beast In Black", duration_ms=304000)
    OTF.clear_stream_cache()
    S._listen_links.clear()
    link = OTF.ResolvedOtfStream(url="https://cdn.example/a.m4a", content_type="audio/mp4", headers={}, suffix="m4a")
    monkeypatch.setattr(OTF, "resolve_stream", lambda db, r, **kw: link)
    monkeypatch.setattr(OTF, "start_background_cache", lambda db, r, **kw: True)
    alive = {"link": True}

    def proxy(url, headers=None, **kw):
        return Response(b"LINK", status=206) if alive["link"] else Response(b"", status=403)

    app = _make_app(mdb, {"music_apps.on_the_fly_enabled": True}, proxy_url=proxy)
    clients = {name: app.test_client() for name in ("Feishin", "Symfonium")}

    def ask(range_header, app_name="Feishin"):
        return clients[app_name].get("/rest/stream", query_string={**auth, "c": app_name, "id": f"otf-{song['id']}"},
                                     headers={"Range": range_header}).data

    def saved():
        copy = tmp_path / "copy.m4a"
        copy.write_bytes(b"COPY")
        with mdb._get_connection() as conn:
            conn.execute("UPDATE subsonic_otf_tracks SET file_path = ? WHERE id = ?", (str(copy), song["id"]))
            conn.commit()

    return ask, saved, alive


def test_a_paused_song_goes_on_from_where_it_came(two_copies):
    ask, saved, _alive = two_copies
    assert ask("bytes=0-") == b"LINK"
    saved()
    assert ask("bytes=163840-") == b"LINK"          # it stalled here
    assert ask("bytes=163840-", "Symfonium") == b"COPY"   # somebody else's listen
    assert ask("bytes=0-") == b"COPY"
    assert ask("bytes=99999-") == b"COPY"


def test_a_dead_link_gives_way_to_the_copy(two_copies):
    ask, saved, alive = two_copies
    ask("bytes=0-")
    saved()
    alive["link"] = False
    assert ask("bytes=163840-") == b"COPY"


def _mirror(mdb, pid, title, artist, artists):
    with mdb._get_connection() as conn:
        plid = conn.execute("INSERT INTO mirrored_playlists (source, source_playlist_id, name, profile_id) "
                            "VALUES ('spotify', ?, 'more tests', ?)", (f"p-{title}", pid)).lastrowid
        conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, album_name, "
                     "duration_ms, source_track_id, extra_data) VALUES (?, 1, ?, ?, '', 200000, ?, ?)",
                     (plid, title, artist, f"sp-{title}",
                      json.dumps({"matched_data": {"artists": [{"name": n} for n in artists]}})))
        conn.commit()


def _search(tmp_path, query, *, owned=(), playlist=(), catalogue=()):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    pid, auth = _make_auth(mdb)
    seed = Seed(mdb)
    for title, artist in owned:
        seed.track(seed.album(seed.artist(artist), title), title, duration=200000, path=f"/m/{title}.flac",
                   track_artist=artist)
    for title, artist, artists in playlist:
        _mirror(mdb, pid, title, artist, artists)
    found = [{"title": t, "artist": ", ".join(a), "artists": a, "duration_ms": 200000,
              "provider": "deezer", "provider_id": f"{t}-{a[0]}"} for t, a in catalogue]
    c = _make_app(mdb, {"music_apps.on_the_fly_enabled": True},
                  ext_search=lambda q, limit: found).test_client()
    songs = c.get("/rest/search3", query_string={**auth, "query": query}).get_json()
    return mdb, songs["subsonic-response"]["searchResult3"].get("song") or []


def test_a_song_you_own_with_a_guest_is_listed_once(tmp_path):
    _mdb, songs = _search(
        tmp_path, "RATATATA", owned=[("RATATATA", "BABYMETAL; Electric Callboy")],
        playlist=[("RATATATA", "BABYMETAL", ["BABYMETAL", "Electric Callboy"])],
        catalogue=[("Ratatata", ["BABYMETAL", "Electric Callboy"]), ("RATATATA", ["Somebody Else"])])
    assert [(s["id"][:2], s["artist"]) for s in songs] == [("tr", "BABYMETAL; Electric Callboy"), ("ot", "Somebody Else")]


def test_a_searched_playlist_song_keeps_its_guests(tmp_path):
    mdb, songs = _search(tmp_path, "千本桜",
                         playlist=[("千本桜", "KuroUsa(WhiteFlame)", ["KuroUsa(WhiteFlame)", "Hatsune Miku"])])
    row = OTF.get_track(mdb, int(songs[0]["id"].split("-")[1]))
    assert OTF.row_artists(row) == ["KuroUsa(WhiteFlame)", "Hatsune Miku"]


def test_a_missing_album_song_keeps_its_guest(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    _, auth = _make_auth(mdb)
    seed = Seed(mdb)
    starset, hyde = seed.artist("STARSET"), seed.artist("HYDE")
    album = seed.album(starset, "Vessels")
    seed.track(album, "Unbecoming", duration=200000, path="/m/1.flac")
    with mdb._get_connection() as conn:
        tid = conn.execute("INSERT INTO lib2_tracks (album_id, title, track_number, duration) "
                           "VALUES (?, 'Monster', 16, 250000)", (album,)).lastrowid
        conn.executemany("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, ?, ?)",
                         [(tid, hyde, "featured", 0), (tid, starset, "primary", 1)])
        conn.commit()
    c = _make_app(mdb, {"music_apps.on_the_fly_enabled": True,
                        "music_apps.show_missing_album_tracks": True}).test_client()
    songs = c.get("/rest/getAlbum", query_string={**auth, "id": f"al-{album}"}).get_json()["subsonic-response"]["album"]["song"]
    monster = next(s for s in songs if s["title"] == "Monster")
    assert monster["artist"] == "STARSET, HYDE"
    assert OTF.row_artists(OTF.get_track(mdb, int(monster["id"].split("-")[1]))) == ["STARSET", "HYDE"]
