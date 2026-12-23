"""before a song is deleted: which playlists have it. yours by name, other
people's as a number, and only when the playlist really loses the song."""

from __future__ import annotations

import pytest
from flask import Flask

from core.playlists import collab, holding as H
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "music.db"))


@pytest.fixture()
def lib(db):
    """Alright on two albums by the same artist, and three single songs"""
    ids = {}
    with db._get_connection() as conn:
        kendrick = seed_artist(conn, server_id="a1", name="Kendrick Lamar")
        other = seed_artist(conn, server_id="a2", name="Somebody Else")
        ids["artist"] = kendrick
        for album, title, artist in (("TPAB", "Alright", kendrick), ("TPAB", "Momma", kendrick),
                                     ("Best", "Alright", kendrick), ("DAMN", "Humble", kendrick),
                                     ("X", "Momma", other)):
            key = f"{album}/{artist}"
            if key not in ids:
                ids[key] = ids[album] = seed_album(conn, server_id=key, title=album, artist_id=artist)
            ids[f"{album}:{title}"] = seed_track(conn, server_id=f"{key}/{title}", title=title, album_id=ids[key],
                                                 artist_id=artist, file_path=f"/m/{key}/{title}.flac", file_size=9)
        conn.commit()
    return ids


def _mirror(db, name, *songs, who=1, **more):
    return db.mirror_playlist(source="spotify", source_playlist_id=f"{who}-{name}", name=name, profile_id=who, tracks=[
        {"track_name": t, "artist_name": a, "source_track_id": f"s-{t}"} for t, a in songs], **more)


def _names(got):
    return [(p["name"], p["songs"]) for p in got["playlists"]]


def test_the_playlists_with_the_song_most_first(db, lib):
    k = "Kendrick Lamar"
    _mirror(db, "One", ("HUMBLE", k), ("Other", k))
    _mirror(db, "Both", ("Humble", "Kendrick Lamar, Zacari"), ("Momma", k))
    _mirror(db, "None", ("Momma", "Somebody Else"), ("Humble", "A Cover Band"))
    got = H.holding(db, 1, track_ids=[lib["DAMN:Humble"], lib["TPAB:Momma"]])
    assert _names(got) == [("Both", 2), ("One", 1)]
    assert (got["total"], got["others"], got["partial"]) == (2, 0, False)


def test_a_song_with_another_copy_isnt_lost(db, lib):
    _mirror(db, "Mix", ("Alright", "Kendrick Lamar"))
    assert _names(H.holding(db, 1, track_ids=[lib["TPAB:Alright"]])) == []
    both = [lib["TPAB:Alright"], lib["Best:Alright"]]
    assert _names(H.holding(db, 1, track_ids=both)) == [("Mix", 1)]
    # a copy with no file left plays nothing
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE track_id = ?", (lib["Best:Alright"],))
        conn.commit()
    assert _names(H.holding(db, 1, track_ids=both[:1])) == [("Mix", 1)]


def test_an_album_and_an_artist(db, lib):
    k = "Kendrick Lamar"
    _mirror(db, "Mix", ("Alright", k), ("Momma", k), ("Humble", k), ("Momma", "Somebody Else"))
    assert _names(H.holding(db, 1, album_ids=[lib["TPAB"]])) == [("Mix", 1)]
    assert _names(H.holding(db, 1, artist_ids=[lib["artist"]])) == [("Mix", 3)]


def test_a_song_matched_by_hand_under_another_title(db, lib):
    _mirror(db, "Mix", ("Humble (live at the Forum)", "K. Dot"))
    assert H.holding(db, 1, track_ids=[lib["DAMN:Humble"]])["total"] == 0
    db.save_manual_library_match(1, "spotify", "s-Humble (live at the Forum)", lib["DAMN:Humble"])
    assert _names(H.holding(db, 1, track_ids=[lib["DAMN:Humble"]])) == [("Mix", 1)]


def test_other_peoples_are_only_counted(db, lib):
    kim, sam = db.create_profile(name="kim"), db.create_profile(name="sam")
    song = ("Humble", "Kendrick Lamar")
    _mirror(db, "Mine", song)
    _mirror(db, "Kims secret", song, who=kim)
    pid = up.create_playlist(db, sam, "Shared")
    up.add_tracks(db, db.get_mirrored_playlist(pid), [{"track_name": song[0], "artist_name": song[1]}], actor=sam)
    collab.add_member(db, db.get_mirrored_playlist(pid), sam, 1, "viewer")
    _mirror(db, "Requests", song, is_request_list=True)
    got = H.holding(db, 1, track_ids=[lib["DAMN:Humble"]])
    assert sorted(n for n, _ in _names(got)) == ["Mine", "Shared"]
    assert (got["total"], got["others"]) == (2, 1)


def test_your_own_name_for_it(db, lib):
    pk = _mirror(db, "Upstream", ("Humble", "Kendrick Lamar"))
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET custom_name = 'Gym' WHERE id = ?", (pk,))
        conn.commit()
    assert H.holding(db, 1, track_ids=[lib["DAMN:Humble"]])["playlists"] == [{"id": pk, "name": "Gym", "songs": 1}]


def test_a_huge_delete_stays_bounded_and_says_at_least(db, lib, monkeypatch):
    _mirror(db, "Mix", ("Alright", "Kendrick Lamar"), ("Momma", "Kendrick Lamar"))
    monkeypatch.setattr(H, "MAX_SONGS", 1)
    got = H.holding(db, 1, artist_ids=[lib["artist"]])
    assert got["partial"] is True and got["total"] == 1


def test_every_lookup_uses_an_index(db, lib):
    _mirror(db, "Mix", ("Humble", "Kendrick Lamar"))
    db.save_manual_library_match(1, "spotify", "s-Humble", lib["DAMN:Humble"])
    seen = []
    with db._get_connection() as conn:
        conn.set_trace_callback(seen.append)
        try:
            for where in ("t.id", "t.album_id", "al.primary_artist_id"):
                assert H._songs(conn, where, [1])
            H._staying(conn, ["humble"], set())
            assert len(list(H._rows(conn, ["humble"], {("kendrick lamar", "humble")}, [lib["DAMN:Humble"]]))) == 2
        finally:
            conn.set_trace_callback(None)
        reads = [q for q in seen if q.lstrip().upper().startswith("SELECT")]
        assert len(reads) == 7, reads
        for q in reads:
            plan = [str(r[3]) for r in conn.execute("EXPLAIN QUERY PLAN " + q)]
            assert not [step for step in plan if step.startswith("SCAN")], (q, plan)


@pytest.fixture()
def http(db):
    """the library routes, and who is asking"""
    from api.library_v2 import register_library_v2_routes
    who = {"id": 1}
    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: db, config_get=lambda _k, default=None: default,
                               config_manager=None, profile_id_getter=lambda: who["id"])
    return app.test_client(), who


URL = "/api/library/v2/playlists-holding"


def test_the_route_is_for_whoever_may_delete(db, lib, http):
    client, who = http
    _mirror(db, "Mix", ("Humble", "Kendrick Lamar"))
    ask = {"track_ids": [lib["DAMN:Humble"]]}
    got = client.post(URL, json=ask)
    assert (got.status_code, got.get_json()["playlists"][0]["name"]) == (200, "Mix")
    who["id"] = db.create_profile(name="kim")
    assert client.post(URL, json=ask).status_code == 403


@pytest.mark.parametrize("body", [{}, {"track_ids": []}, {"track_ids": "1"}, {"album_ids": ["1"]},
                                  {"track_ids": [True]}])
def test_the_route_wants_ids(http, body):
    assert http[0].post(URL, json=body).status_code == 400
