"""Fast catalogue reads must preserve server and ownership boundaries."""
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from core.analysis import features, music_analysis, sonic
from core.library2 import schema, sql_util
from core.library_scope import library_scope
from database.music_database import MusicDatabase
from tests import lib2_seed as seed


@pytest.fixture
def db(tmp_path, monkeypatch):
    d = MusicDatabase(str(tmp_path / "read.db"))
    monkeypatch.setattr("core.library_scope.any_own_library_exists", lambda: True)
    monkeypatch.setattr("core.library_scope.SCOPE_PARKED", False)
    monkeypatch.setattr(sql_util, "_secondary_prefixes", lambda: [])
    return d


def test_owner_partition_and_cache_keys(db):
    with closing(db._get_connection()) as c, c:
        for i, owner in enumerate([None, 2, 3]):
            name = f"Artist {i}"
            seed.artist(c, name, genres=f'["Genre {i}"]', server_source="plex")
            for n in range(i + 1):
                tid = seed.track(c, name, f"Album {i}", str(n), server_source="plex",
                                 album_cols={"server_source": "plex"})
                c.execute("UPDATE lib2_track_files SET owner_profile_id=? WHERE track_id=?", (owner, tid))
            c.execute("INSERT INTO lib2_track_files(track_id,path,owner_profile_id,is_primary) "
                      "VALUES (?, ?, ?, 0)", (tid, f"/also/{tid}", owner))
            seed.track(c, name, f"Album {i}", "Missing", owned=False, server_source="plex", play_count=8)
    for i, owner in enumerate([None, 2, 3]):
        assert db.get_statistics_for_server("plex", owner_profile_id=owner) == {
            "artists": 1, "albums": 1, "tracks": i + 1}
        with library_scope(owner if owner is not None else "shared"):
            albums = db.get_neglected_albums()
            assert [(a["name"], a["tracks"]) for a in albums] == [(f"Album {i}", i + 1)]
            genres = db.get_genre_own_vs_play()
            assert [g["genre"] for g in genres] == [f"Genre {i}"]


def test_server_artist_union_does_not_double_count_or_drop_mappings(db):
    with closing(db._get_connection()) as c, c:
        for i, source in enumerate(["plex", "other", None, "plex"]):
            name = f"Artist {i}"
            aid = seed.artist(c, name, server_source=source)
            seed.track(c, name, "Album", "Title", owned=i != 3, server_source=source)
            if i < 2:
                c.execute("INSERT INTO lib2_media_server_mappings "
                          "(entity_type,entity_id,server_source,server_id) VALUES ('artist',?,'plex',?)",
                          (aid, str(i)))
        for server in ("plex", "other", "soulsync", "absent"):
            def artist_ids(bulk):
                sql, params = sql_util.on_server_sql("artist", "a", server, bulk_artists=bulk)
                return sorted(r[0] for r in c.execute("SELECT a.id FROM lib2_artists a WHERE " + sql, params))
            assert artist_ids(True) == artist_ids(False)
    assert db.get_statistics_for_server("plex")["artists"] == 2


def test_analysis_indexes_deferred_on_existing_tables_and_idempotent():
    with closing(sqlite3.connect(":memory:")) as c:
        c.executescript("""
            CREATE TABLE sonic_embeddings(track_id INTEGER PRIMARY KEY, feature_version INTEGER, vector_blob BLOB);
            CREATE TABLE lib2_music_analysis(track_id INTEGER PRIMARY KEY, feature_version INTEGER,
                                            error TEXT, attempts INTEGER);
            INSERT INTO sonic_embeddings VALUES(1, 3, zeroblob(64));
            INSERT INTO lib2_music_analysis VALUES(1, 3, NULL, 0), (2, 3, 'bad', 5);
        """)
        schema.ensure_analysis_indexes(c.cursor(), empty_only=True)
        assert not c.execute("PRAGMA index_list(sonic_embeddings)").fetchall()
        created = []
        schema.ensure_analysis_indexes(c.cursor(), on_created=lambda: created.append(1),
                                       should_stop=lambda: bool(created))
        assert len(created) == 1
        for _ in range(2):
            schema.ensure_analysis_indexes(c.cursor(), on_created=lambda: created.append(1))
        assert len(created) == 3
        for sql, index in (
            ("SELECT COUNT(*) FROM sonic_embeddings WHERE feature_version>=3", "idx_sonic_feature_version"),
            ("SELECT COUNT(*) FROM lib2_music_analysis WHERE error IS NULL AND feature_version>=3",
             "idx_analysis_success_version"),
            ("SELECT COUNT(*) FROM lib2_music_analysis WHERE error IS NOT NULL AND attempts>=3",
             "idx_analysis_failure_attempts"),
        ):
            assert c.execute(sql).fetchone()[0] == 1
            assert any(index in r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql))


def test_vectors_are_aligned_across_versions_and_keep_original_math(db):
    music_analysis.ensure_tables(db)
    rng = np.random.default_rng(42)
    matrix = rng.standard_normal((400, 64)).astype("<f4")
    matrix[:, 0] = 0
    matrix[0, 2] = 500
    with closing(db._get_connection()) as c, c:
        c.executemany("INSERT INTO sonic_embeddings(track_id, vector_json, vector_blob, updated_at, "
                      "feature_version) VALUES (?, '[]', ?, 0, ?)",
                      [(i, row.tobytes(), features.FEATURE_VERSION + i % 2)
                       for i, row in reversed(list(enumerate(matrix, start=1)))])
        c.execute("INSERT INTO sonic_embeddings(track_id, vector_json, vector_blob, updated_at, "
                  "feature_version) VALUES (501,'[]',zeroblob(2),0,0)")
    projection = np.eye(matrix.shape[1], dtype=np.float32)
    index = sonic.build(db, projection=projection)
    expected = np.clip((matrix - matrix.mean(0)) / (matrix.std(0) + 1e-6), -sonic.CLIP, sonic.CLIP)
    expected /= np.linalg.norm(expected, axis=1, keepdims=True) + 1e-9
    np.testing.assert_array_equal(index.ids, np.arange(1, len(matrix) + 1))
    np.testing.assert_array_equal(index.vecs, expected)
    assert np.isnan(index.bpm).all() and (index.artist == -1).all()
    with closing(db._get_connection()) as c, c:
        c.execute("UPDATE sonic_embeddings SET vector_blob=zeroblob(8) WHERE track_id=7")
    with pytest.raises(ValueError, match="fingerprint size"):
        sonic.build(db)


def test_playlist_analysis_looks_up_files_from_songs(db):
    from core.analysis import worker

    music_analysis.ensure_tables(db)
    with closing(db._get_connection()) as c, c:
        class Capture:
            def execute(self, sql, params):
                if "mirrored_playlist_tracks" in sql:
                    self.plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + sql, params)]
                return c.execute(sql, params)

        queries = Capture()
        assert not worker.wanted_files(queries)
        assert any("SEARCH f " in op and "track_id=?" in op for op in queries.plan)
        assert not any(op.startswith("SCAN f ") for op in queries.plan)
