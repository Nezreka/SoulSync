"""Regression tests for #2456: Tidal track matching must prefer the matched
album's tracklist and reject wrong-artist search hits so unrelated artists
are never stamped into lib2_track_artists; primary artists sort ahead of
featured credits; and changing/clearing Tidal/MB artist IDs unlinks stale
featured credits. How a search names the artists of its hits:
tests/test_tidal_search_request.py."""
from __future__ import annotations

import json
from types import SimpleNamespace

from core.library2.provider_credits import link_credited_artists
from core.library2.queries import _track_artists, _track_artists_many
from core.tidal_worker import TidalWorker
from database.music_database import MusicDatabase


def _seed_album_with_track(mdb: MusicDatabase, *, tidal_album_id: str | None = None):
    with mdb._get_connection() as conn:
        fred_v_id = conn.execute(
            "INSERT INTO lib2_artists(name, name_key, external_ids) VALUES(?,?,?)",
            ("Fred V", "fred v", json.dumps({"tidal": "111"})),
        ).lastrowid
        duo_id = conn.execute(
            "INSERT INTO lib2_artists(name, name_key, external_ids) VALUES(?,?,?)",
            ("Fred V & Grafix", "fred v & grafix", json.dumps({"tidal": "222"})),
        ).lastrowid
        andro_id = conn.execute(
            "INSERT INTO lib2_artists(name, name_key, external_ids) VALUES(?,?,?)",
            ("Andromedik", "andromedik", json.dumps({"tidal": "333"})),
        ).lastrowid
        ext = json.dumps({"tidal": tidal_album_id}) if tidal_album_id else "{}"
        album_id = conn.execute(
            "INSERT INTO lib2_albums(title, primary_artist_id, external_ids) VALUES(?,?,?)",
            ("Oxygen", duo_id, ext),
        ).lastrowid
        track_id = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, disc_number) VALUES(?,?,?,?)",
            (album_id, "Like The Sun", 5, 1),
        ).lastrowid
        conn.execute(
            "INSERT INTO lib2_track_artists(track_id, artist_id, role, position) "
            "VALUES(?, ?, 'primary', 0)",
            (track_id, duo_id),
        )
        conn.commit()
    return {
        "fred_v": fred_v_id,
        "duo": duo_id,
        "andromedik": andro_id,
        "album_id": album_id,
        "track_id": track_id,
    }


def test_tidal_worker_uses_matched_album_tracklist_before_global_search_2456(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    ids = _seed_album_with_track(mdb, tidal_album_id="292189451")

    global_search_called = []

    class _StubClient:
        def get_album_tracks(self, album_id):
            assert str(album_id) == "292189451"
            return [
                SimpleNamespace(id="9001", name="Ignite", track_number=1),
                SimpleNamespace(id="9005", name="Like The Sun", track_number=5),
            ]

        def find_tracks(self, artist, title):
            global_search_called.append((artist, title))
            return []

        def get_track(self, track_id):
            assert str(track_id) == "9005"
            return {"id": "9005", "title": "Like The Sun", "duration": "PT3M47S",
                    "artists": [{"id": "222", "name": "Fred V & Grafix"}]}

    worker = TidalWorker(mdb, client=_StubClient())
    worker._process_track(
        ids["track_id"],
        "Like The Sun",
        "Fred V & Grafix",
        {"type": "track", "id": ids["track_id"], "name": "Like The Sun", "artist": "Fred V & Grafix"},
    )
    assert global_search_called == []
    with mdb._get_connection() as conn:
        ext = json.loads(
            conn.execute("SELECT external_ids FROM lib2_tracks WHERE id=?", (ids["track_id"],)).fetchone()[0]
        )
        assert ext["tidal"] == "9005"
        artists = [a["name"] for a in _track_artists(conn, ids["track_id"])]
    assert artists == ["Fred V & Grafix"]


def test_tidal_worker_rejects_wrong_artist_on_search_fallback_2456(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    ids = _seed_album_with_track(mdb, tidal_album_id=None)

    class _StubClient:
        def find_tracks(self, artist, title):
            # a song of the same title, by one half of the duo and somebody else
            return [{
                "id": "WRONG999",
                "title": "Like The Sun",
                "artists": [{"id": "111", "name": "Fred V"}, {"id": "333", "name": "Andromedik"}],
            }]

        def get_track(self, track_id):
            raise AssertionError("a search hit is whole already")

    worker = TidalWorker(mdb, client=_StubClient())
    worker._process_track(
        ids["track_id"],
        "Like The Sun",
        "Fred V & Grafix",
        {"type": "track", "id": ids["track_id"], "name": "Like The Sun", "artist": "Fred V & Grafix"},
    )
    assert worker.stats["not_found"] == 1
    assert worker.stats["matched"] == 0
    with mdb._get_connection() as conn:
        ext = json.loads(
            conn.execute("SELECT external_ids FROM lib2_tracks WHERE id=?", (ids["track_id"],)).fetchone()[0]
        )
        assert "tidal" not in ext
        artists = [a["name"] for a in _track_artists(conn, ids["track_id"])]
    assert artists == ["Fred V & Grafix"]


def test_the_duos_own_song_is_found_behind_somebody_elses_2456(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    ids = _seed_album_with_track(mdb)
    others, duo = ([{"id": "111", "name": "Fred V"}, {"id": "333", "name": "Andromedik"}],
                   [{"id": "222", "name": "Fred V & Grafix"}])

    worker = TidalWorker(mdb, client=SimpleNamespace(get_track=None, find_tracks=lambda artist, title: [
        {"id": "WRONG999", "title": "Like The Sun", "artists": others},
        {"id": "9005", "title": "Like the sun", "artists": duo, "artist": duo[0]}]))
    worker._process_track(
        ids["track_id"], "Like The Sun", "Fred V & Grafix",
        {"type": "track", "id": ids["track_id"], "name": "Like The Sun", "artist": "Fred V & Grafix"})
    assert worker.stats["matched"] == 1
    with mdb._get_connection() as conn:
        assert json.loads(conn.execute("SELECT external_ids FROM lib2_tracks WHERE id=?",
                                       (ids["track_id"],)).fetchone()[0])["tidal"] == "9005"
        assert [a["name"] for a in _track_artists(conn, ids["track_id"])] == ["Fred V & Grafix"]


def test_primary_artist_sorts_before_featured_credits_at_position_zero_2456(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    ids = _seed_album_with_track(mdb)
    with mdb._get_connection() as conn:
        # Fred V has a lower artist_id than Fred V & Grafix and is inserted at position=0
        link_credited_artists(
            conn,
            "track",
            ids["track_id"],
            "tidal",
            [{"id": "111", "name": "Fred V"}, {"id": "333", "name": "Andromedik"}],
        )
        conn.commit()
        single = [a["name"] for a in _track_artists(conn, ids["track_id"])]
        many = [a["name"] for a in _track_artists_many(conn, [ids["track_id"]])[ids["track_id"]]]
    assert single == ["Fred V & Grafix", "Fred V", "Andromedik"]
    assert many == ["Fred V & Grafix", "Fred V", "Andromedik"]


def test_changing_tidal_artist_id_unlinks_stale_featured_credits_2456(tmp_path):
    mdb = MusicDatabase(str(tmp_path / "m.db"))
    ids = _seed_album_with_track(mdb)
    with mdb._get_connection() as conn:
        link_credited_artists(
            conn,
            "track",
            ids["track_id"],
            "tidal",
            [{"id": "222", "name": "Fred V & Grafix"}, {"id": "333", "name": "Andromedik"}],
        )
        conn.commit()
        assert "Andromedik" in [a["name"] for a in _track_artists(conn, ids["track_id"])]

        # Correcting Andromedik's Tidal ID automatically unlinks the stale featured credit
        conn.execute(
            "UPDATE lib2_artists SET external_ids=? WHERE id=?",
            (json.dumps({"tidal": "444"}), ids["andromedik"]),
        )
        conn.commit()
        assert [a["name"] for a in _track_artists(conn, ids["track_id"])] == ["Fred V & Grafix"]
