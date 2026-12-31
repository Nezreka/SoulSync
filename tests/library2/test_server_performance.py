"""Checks for the background ownership index and loudness queue."""
import sqlite3
from contextlib import closing

from core.library2 import loudness_worker, schema
from core.library2.sql_util import ANY_OWNER, owned_sql


def test_ownership_index_is_deferred_and_keeps_owner_and_path_rules():
    with closing(sqlite3.connect(":memory:")) as db:
        schema.ensure_library_v2_schema(db, run_backfills=False)
        name = "idx_lib2_track_files_live_owner"

        def present():
            return db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone()

        assert not present()
        schema.run_library_v2_backfills(db, should_stop=lambda: True)
        assert not present()
        schema.run_library_v2_backfills(db)
        assert present()
        statements = []
        db.set_trace_callback(statements.append)
        schema.run_library_v2_backfills(db)
        assert not any("ANALYZE " + name in s for s in statements)
        db.set_trace_callback(None)
        # Compare indexed and unindexed reads of the same rows.
        db.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO sample VALUES(?)", [(n,) for n in range(1, 6)])
        db.commit()
        db.execute("PRAGMA foreign_keys=OFF")
        for i, (path, state, owner) in enumerate((
            ("one", "active", None), ("two", "active", 2), ("   ", "active", 2),
            ("four", "deleted", None), ("five", "missing_confirmed", 2),
        ), 1):
            db.execute("INSERT INTO lib2_track_files(track_id, path, format, file_state, owner_profile_id) "
                       "VALUES (?, ?, 'flac', ?, ?)", (i, path, state, owner))
        for scope, expected in [(ANY_OWNER, [1, 2]), ("shared", [1]), (2, [2])]:
            predicate = owned_sql("track", "t", scope=scope)
            for hint in ("INDEXED BY " + name, "NOT INDEXED"):
                expr = predicate.replace("lib2_track_files owned_f", "lib2_track_files owned_f " + hint)
                assert [r[0] for r in db.execute(f"SELECT id FROM sample t WHERE {expr} ORDER BY id")] == expected


def test_a_library_without_numbers_gets_none_for_this_index_alone():
    """numbers for one index only made sqlite walk every file for one artist"""
    name = "idx_lib2_track_files_live_owner"

    def analysed(before):
        with closing(sqlite3.connect(":memory:")) as db:
            schema.ensure_library_v2_schema(db, run_backfills=False)
            db.execute("PRAGMA foreign_keys=OFF")
            db.executemany("INSERT INTO lib2_track_files(track_id, path, format) VALUES (?, ?, 'flac')",
                           [(i, f"/m/{i}.flac") for i in range(1, 40)])
            db.commit()
            if before:
                db.execute("ANALYZE")
            schema.run_library_v2_backfills(db)
            one = [row[3] for row in db.execute(
                "EXPLAIN QUERY PLAN SELECT 1 FROM lib2_artists e WHERE e.id = 1 AND "
                + owned_sql("artist", "e", scope=ANY_OWNER))]
            has = db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone() and \
                db.execute("SELECT 1 FROM sqlite_stat1 WHERE idx=?", (name,)).fetchone()
            return bool(has), [step for step in one if step.startswith("SCAN owned_f")]

    assert analysed(before=False) == (False, [])
    assert analysed(before=True)[0] is True


def test_artist_and_album_ownership_seek_files_even_before_the_first_library_analyze():
    # Empty index statistics at startup used to make a scan look cheap.
    with closing(sqlite3.connect(":memory:")) as db:
        schema.ensure_library_v2_schema(db)
        for entity, table in (("artist", "lib2_artists"), ("release_artist", "lib2_artists"),
                              ("album", "lib2_albums")):
            for scope in (ANY_OWNER, "shared", 2):
                predicate = owned_sql(entity, "e", scope=scope)
                sql = f"EXPLAIN QUERY PLAN SELECT 1 FROM {table} e WHERE e.id = ? AND {predicate}"
                plan = [r[3] for r in db.execute(sql, (1,))]
                assert not any("SCAN owned_f" in step for step in plan), (entity, plan)


def test_complete_loudness_measurements_skip_tag_parsing():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE lib2_tracks(id INTEGER PRIMARY KEY, album_id INTEGER);
            CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, track_id INTEGER, file_state TEXT,
                import_status TEXT, tags_json TEXT, is_primary INTEGER, path TEXT);
            CREATE TABLE lib2_track_analysis(file_id INTEGER PRIMARY KEY, source TEXT, track_gain REAL,
                album_gain REAL, analyzed_at REAL, attempts INTEGER);
            INSERT INTO lib2_tracks VALUES (1, 3), (2, 3);
            INSERT INTO lib2_track_files VALUES (1, 1, NULL, NULL, 'broken', 1, '/a'), (2, 2, NULL, NULL, '{}', 1, '/b');
            INSERT INTO lib2_track_analysis VALUES (1, 'ffmpeg', 0, 0, 0, 1), (2, 'ffmpeg', -3, -2, 0, 1);
        """)
        calls = []
        db.create_function("json_valid", 1, lambda v: calls.append(v) or 0)
        assert loudness_worker.next_backlog_file(db, 0) is None
        assert loudness_worker.next_album_without_gain(db, 0) is None
        assert not calls
        db.execute("UPDATE lib2_track_analysis SET album_gain=NULL WHERE file_id=1")
        assert loudness_worker.next_album_without_gain(db, 0) == 3
        assert calls == ["broken"]
