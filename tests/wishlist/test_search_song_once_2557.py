"""#2557: a song added from search went on the wishlist twice.

a search hit with no album id goes in under the bare song id. the library
then names that release lib2-album:<stable id>, and its mirror queued the
same song again under that key."""
from contextlib import closing

import pytest


def _wishlist_after_album_monitor(tmp_path, monkeypatch, track):
    import database.music_database as mdbmod
    from database.music_database import MusicDatabase
    from core.library2.materialize import materialize_from_spotify_track
    from core.library2.mirror_outbox import drain, enqueue_projected_tracks
    from core.library2.monitor_rules import PROVENANCE_CASCADE, PROVENANCE_USER, record_rule, record_rules
    from core.library2.wanted import recompute_wanted_for_entity

    mdb = MusicDatabase(str(tmp_path / "m.db"))
    monkeypatch.setattr(mdbmod, "get_database", lambda *a, **k: mdb)
    assert mdb.add_to_wishlist(track, source_type="album", profile_id=1, user_initiated=True)
    with closing(mdb._get_connection()) as conn:
        res = materialize_from_spotify_track(
            conn, {**track, "artists": [{"name": "Ella Langley", "id": None}]}, profile_id=1)
        album_id = res["album_id"]
        # what the album's wishlist heart does
        conn.execute("UPDATE lib2_albums SET monitored=1 WHERE id=?", (album_id,))
        record_rule(conn, "album", album_id, True, PROVENANCE_USER, profile_id=1)
        tids = [r[0] for r in conn.execute("SELECT id FROM lib2_tracks WHERE album_id=?", (album_id,))]
        conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE album_id=?", (album_id,))
        record_rules(conn, "track", tids, True, PROVENANCE_CASCADE, profile_id=1)
        recompute_wanted_for_entity(conn, "albums", album_id, profile_id=1)
        ids = enqueue_projected_tracks(conn, tids, profile_id=1, user_initiated=True)
        conn.commit()
    drain(mdb, ids=ids)
    with closing(mdb._get_connection()) as conn:
        return [r[0] for r in conn.execute("SELECT spotify_track_id FROM wishlist_tracks")]


@pytest.mark.parametrize("album", [
    {"name": "Choosin' Texas", "id": None, "images": [], "album_type": "single", "total_tracks": 1},
    {"name": "Choosin' Texas", "id": "302127", "images": [], "album_type": "single"},
])
def test_a_search_song_and_its_album_are_one_wishlist_row(tmp_path, monkeypatch, album):
    track = {"id": "3135556", "name": "Choosin' Texas", "source": "deezer",
             "artists": ["Ella Langley"], "album": album, "duration_ms": 200000}
    assert len(_wishlist_after_album_monitor(tmp_path, monkeypatch, track)) == 1


def test_a_different_release_of_the_song_still_gets_its_own_row(tmp_path, monkeypatch):
    from database.music_database import MusicDatabase
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    base = {"id": "3135556", "name": "Choosin' Texas", "artists": ["Ella Langley"]}
    assert mdb.add_to_wishlist({**base, "album": {"name": "Choosin' Texas", "id": None}}, profile_id=1)
    assert mdb.add_to_wishlist({**base, "album": {"name": "Dandelion", "id": "999"}}, profile_id=1)
    with closing(mdb._get_connection()) as conn:
        rows = sorted(r[0] for r in conn.execute("SELECT spotify_track_id FROM wishlist_tracks"))
    assert rows == ["3135556", "3135556::999"]
