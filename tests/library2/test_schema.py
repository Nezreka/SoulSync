"""Schema creation + idempotency for Library v2."""

from __future__ import annotations

import sqlite3

import pytest

from core.library2.schema import (
    _PROFILE_FINGERPRINT_INDEX_SQL,
    _PROFILE_FINGERPRINT_INDEXES,
    ensure_library_v2_schema,
)
from tests.lib2_seed import row_conn

_EXPECTED_TABLES = {
    "lib2_artists", "lib2_albums", "lib2_album_artists",
    "lib2_tracks", "lib2_track_artists", "lib2_track_files", "lib2_file_origins", "lib2_unmatched_matches",
    "lib2_manual_skips", "lib2_mirror_outbox", "lib2_monitor_rules",
    # #2046: reviewed and locked albums and artists
    "lib2_entity_locks", "lib2_lock_skips",
    "lib2_release_editions", "lib2_recordings", "lib2_release_tracks",
    "lib2_recording_review", "lib2_wanted_tracks", "lib2_external_id_history", "lib2_field_history",
    "lib2_entity_history", "lib2_metadata_overrides",
    "lib2_file_delete_operations", "lib2_file_delete_items",
    "lib2_ui_preferences", "lib2_maintenance_events", "lib2_bootstrap_state",
    # third #1062 review: P2C-1 settled album homes, and the run-once markers
    # (P2C-5) the schema now keeps itself
    "lib2_home_settled_files", "lib2_upgrade_repairs",
    "lib2_startup_passes",  # schema._pass_ran_recently
    "lib2_provider_attempts", "lib2_media_server_mappings", "lib2_library_roots",
    # Cached artist counts used only as the artist list's ORDER BY key.
    "lib2_artist_rollup",
    # Provider credit snapshots, linked when a guest artist joins (A04).
    "lib2_provider_credits",
    "lib2_credit_checks",
    # which page of a source is the artist's, weighed once
    "lib2_artist_page_reads",
    "lib2_artist_pages",
    "lib2_catalogue_redirects", "lib2_catalogue_provider_aliases",
    # The Songs tab's search index (upstream #1906 speed): the FTS5 table with
    # its shadow tables, the dirty queue and the build/count state.
    "lib2_song_search", "lib2_song_search_data", "lib2_song_search_idx",
    "lib2_song_search_content", "lib2_song_search_docsize", "lib2_song_search_config",
    "lib2_song_search_dirty", "lib2_song_search_state",
    # the artist grid's membership counter (core.library2.member_version)
    "lib2_member_state",
    # the recording-identity pass's marks and re-pointed release tracks
    # (review 5 W2-WE-2: it reads only what changed since its last pass)
    "lib2_recording_identity_state", "lib2_recording_identity_dirty",
    # music analysis (waveform, BPM, key, transitions, sonic similarity)
    "lib2_track_analysis",
    # #2549: version titles healed back, each with its undo
    "lib2_title_heals",
}


def _tables(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'lib2_%'"
    ).fetchall()
    return {r[0] for r in rows}


def test_creates_all_tables():
    conn = sqlite3.connect(":memory:")
    ensure_library_v2_schema(conn)
    assert _tables(conn) == _EXPECTED_TABLES


def test_ensures_app_wide_quality_profiles():
    """lib2 depends on the app-wide quality_profiles table (the same rows the
    wishlist/download pipeline resolves) — ensuring the lib2 schema must make
    it available for standalone (test-harness) use."""
    conn = row_conn(":memory:")
    ensure_library_v2_schema(conn)
    rows = conn.execute(
        "SELECT name, upgrade_policy FROM quality_profiles ORDER BY id"
    ).fetchall()
    assert [r["name"] for r in rows] == ["Balanced", "Upgrade until top quality"]
    assert rows[1]["upgrade_policy"] in ("until_cutoff", "until_top")


def test_idempotent_rerun():
    conn = sqlite3.connect(":memory:")
    ensure_library_v2_schema(conn)
    # Second run must not raise and must leave the schema unchanged.
    ensure_library_v2_schema(conn)
    assert _tables(conn) == _EXPECTED_TABLES
    idx = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name LIKE 'idx_lib2_%'"
    ).fetchone()[0]
    assert idx >= 16


def test_track_files_schema_carries_version_roles_and_retention_provenance():
    conn = sqlite3.connect(":memory:")
    ensure_library_v2_schema(conn)

    columns = {
        row[1]: row for row in conn.execute("PRAGMA table_info(lib2_track_files)")
    }
    assert {
        "primary_manual",
        "file_role",
        "derived_from_file_id",
        "acquired_quality_json",
        "retention_json",
    }.issubset(columns)
    assert columns["primary_manual"][4] == "0"
    assert columns["file_role"][4] == "'master'"


def test_migrates_old_artist_monitored_default_without_changing_values():
    conn = sqlite3.connect(":memory:")
    ensure_library_v2_schema(conn)
    conn.execute("INSERT INTO lib2_artists(name, monitored) VALUES('On', 1)")
    conn.execute("INSERT INTO lib2_artists(name, monitored) VALUES('Off', 0)")

    # Recreate the historical DEFAULT 1 shape while preserving row values.
    conn.execute(
        "ALTER TABLE lib2_artists ADD COLUMN monitored_old "
        "INTEGER NOT NULL DEFAULT 1"
    )
    conn.execute("UPDATE lib2_artists SET monitored_old=monitored")
    conn.execute("ALTER TABLE lib2_artists DROP COLUMN monitored")
    conn.execute(
        "ALTER TABLE lib2_artists RENAME COLUMN monitored_old TO monitored"
    )

    ensure_library_v2_schema(conn)

    assert dict(conn.execute(
        "SELECT name, monitored FROM lib2_artists ORDER BY name"
    ).fetchall()) == {"Off": 0, "On": 1}
    info = {
        column[1]: column for column in conn.execute(
            "PRAGMA table_info(lib2_artists)"
        )
    }
    assert info["monitored"][4] == "0"


def test_migrates_parallel_profile_table_to_app_wide():
    """Old installs carried a parallel lib2_quality_profiles table whose ids
    never reached the pipeline. Ensure remaps assignments by profile name onto
    the app-wide table and drops the old one."""
    conn = row_conn(":memory:")
    cur = conn.cursor()
    # Simulate the old install: parallel table with a custom profile id 7.
    cur.execute("""CREATE TABLE lib2_quality_profiles(
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)""")
    cur.executemany(
        "INSERT INTO lib2_quality_profiles(id, name) VALUES(?,?)",
        [(1, "Balanced"), (2, "Upgrade until top quality"),
         (7, "My Hi-Res"), (8, "Only In Old Library")])
    # The app-wide table has the same names but a different id for the custom one.
    from core.quality.schema import ensure_quality_profiles_schema
    ensure_quality_profiles_schema(conn)
    cur.execute(
        "INSERT INTO quality_profiles(id, name, ranked_targets) VALUES(4, 'My Hi-Res', '[]')")
    # lib2 rows that point at the OLD ids (same shape the real DDL creates,
    # so the ensure pass can build its indexes over this pre-existing table).
    cur.execute("""CREATE TABLE lib2_artists(
        id INTEGER PRIMARY KEY, name TEXT, sort_name TEXT, spotify_id TEXT,
        musicbrainz_id TEXT, legacy_artist_id INTEGER,
        quality_profile_id INTEGER NOT NULL DEFAULT 1)""")
    cur.execute("INSERT INTO lib2_artists(name, quality_profile_id) VALUES('A', 7)")
    cur.execute("INSERT INTO lib2_artists(name, quality_profile_id) VALUES('B', 2)")
    cur.execute("INSERT INTO lib2_artists(name, quality_profile_id) VALUES('C', 99)")
    cur.execute("INSERT INTO lib2_artists(name, quality_profile_id) VALUES('D', 8)")
    conn.commit()

    ensure_library_v2_schema(conn)

    rows = {r["name"]: r["quality_profile_id"]
            for r in conn.execute("SELECT name, quality_profile_id FROM lib2_artists")}
    assert rows["A"] == 4      # custom profile remapped by name
    assert rows["B"] == 2      # same-name same-id stays
    assert rows["C"] == 1      # dangling pointer → default
    migrated_id = conn.execute(
        "SELECT id FROM quality_profiles WHERE name='Only In Old Library'"
    ).fetchone()[0]
    assert migrated_id != 1
    assert rows["D"] == migrated_id
    provenance = {
        r["name"]: r["quality_profile_explicit"]
        for r in conn.execute(
            "SELECT name, quality_profile_explicit FROM lib2_artists"
        )
    }
    assert provenance == {"A": 1, "B": 1, "C": 0, "D": 1}
    assert conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name='lib2_quality_profiles'"
    ).fetchone()[0] == 0
    # Re-run is a no-op (table gone).
    ensure_library_v2_schema(conn)


def test_profile_remap_reads_every_row_with_its_original_id():
    """Two profiles whose ids swap (old Balanced=1 is app-wide 2 and the other
    way round): a loop of UPDATEs moved A 1→2 and then, as a row now holding 2,
    on to 1 — both artists ended on one profile and the old table was gone."""
    conn = row_conn(":memory:")
    ensure_library_v2_schema(conn)
    conn.execute("UPDATE quality_profiles SET name='Temporary' WHERE id=1")
    conn.execute("UPDATE quality_profiles SET name='Balanced' WHERE id=2")
    conn.execute("UPDATE quality_profiles SET name='Upgrade until top quality' WHERE id=1")
    conn.executescript("""
        CREATE TABLE lib2_quality_profiles(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        INSERT INTO lib2_quality_profiles VALUES(1, 'Balanced'), (2, 'Upgrade until top quality');
        INSERT INTO lib2_artists(name, quality_profile_id, quality_profile_explicit)
            VALUES('A', 1, 1), ('B', 2, 1);
    """)
    conn.commit()

    ensure_library_v2_schema(conn)

    names = dict(conn.execute(
        "SELECT a.name, q.name FROM lib2_artists a JOIN quality_profiles q ON q.id = a.quality_profile_id"))
    assert names == {"A": "Balanced", "B": "Upgrade until top quality"}
    ensure_library_v2_schema(conn)  # the second start is a no-op
    assert dict(conn.execute("SELECT name, quality_profile_id FROM lib2_artists")) == {"A": 2, "B": 1}


def test_foreign_keys_and_inserts():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_library_v2_schema(conn)
    cur = conn.cursor()
    cur.execute("INSERT INTO lib2_artists(name) VALUES('A')")
    aid = cur.lastrowid
    assert cur.execute(
        "SELECT monitored FROM lib2_artists WHERE id=?", (aid,)
    ).fetchone()[0] == 0
    artist_info = {
        column[1]: column for column in cur.execute("PRAGMA table_info(lib2_artists)")
    }
    assert artist_info["monitored"][4] == "0"
    cur.execute("INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Alb')", (aid,))
    alb = cur.lastrowid
    cur.execute("INSERT INTO lib2_tracks(album_id, title) VALUES(?, 'T')", (alb,))
    tid = cur.lastrowid
    cur.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?, '/x.flac')", (tid,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 1
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
        row = conn.execute(
            f"SELECT quality_profile_id FROM {table} LIMIT 1"
        ).fetchone()
        assert row[0] == 1
        info = {
            column[1]: column for column in conn.execute(
                f"PRAGMA table_info({table})")
        }
        assert info["quality_profile_id"][4] is None
        assert info["quality_profile_explicit"][3] == 1
        assert conn.execute(
            f"SELECT quality_profile_explicit FROM {table} LIMIT 1"
        ).fetchone()[0] == 0
        assert any(
            fk[2] == "quality_profiles" and fk[3] == "quality_profile_id"
            for fk in conn.execute(f"PRAGMA foreign_key_list({table})")
        )

    # Deleting the artist cascades to album/track (ON DELETE CASCADE).
    cur.execute("DELETE FROM lib2_artists WHERE id=?", (aid,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM lib2_tracks").fetchone()[0] == 0


def test_live_default_trigger_and_quality_reference_guards():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_library_v2_schema(conn)
    conn.execute("UPDATE quality_profiles SET is_default=0")
    conn.execute("UPDATE quality_profiles SET is_default=1 WHERE id=2")
    conn.execute("DELETE FROM quality_profiles WHERE id=1")

    artist_id = conn.execute(
        "INSERT INTO lib2_artists(name) VALUES('A')"
    ).lastrowid
    album_id = conn.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Album')",
        (artist_id,),
    ).lastrowid
    conn.execute(
        "INSERT INTO lib2_tracks(album_id, title) VALUES(?, 'Track')",
        (album_id,),
    )
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
        assert conn.execute(
            f"SELECT quality_profile_id FROM {table} LIMIT 1"
        ).fetchone()[0] == 2

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO lib2_artists(name, quality_profile_id) VALUES('Bad', 999)"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE lib2_artists SET quality_profile_id=NULL WHERE id=?",
            (artist_id,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="referenced by Library v2"):
        conn.execute("DELETE FROM quality_profiles WHERE id=2")


def test_default_profile_change_reprojects_only_inherited_rows():
    conn = row_conn(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_library_v2_schema(conn)
    artist_id = conn.execute("INSERT INTO lib2_artists(name) VALUES('A')").lastrowid
    album_id = conn.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Album')",
        (artist_id,),
    ).lastrowid
    track_id = conn.execute(
        """INSERT INTO lib2_tracks(
               album_id, title, quality_profile_id, quality_profile_explicit)
           VALUES(?, 'Track', 1, 1)""",
        (album_id,),
    ).lastrowid

    conn.execute("UPDATE quality_profiles SET is_default=0")
    conn.execute("UPDATE quality_profiles SET is_default=1 WHERE id=2")

    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_artists WHERE id=?", (artist_id,)
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_albums WHERE id=?", (album_id,)
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_tracks WHERE id=?", (track_id,)
    ).fetchone()[0] == 1

    from core.library2.profile_lookup import effective_quality_profile

    assert effective_quality_profile(conn, "artists", artist_id)["source"] == "global"
    assert effective_quality_profile(conn, "artists", artist_id)["id"] == 2
    assert effective_quality_profile(conn, "tracks", track_id)["source"] == "track"


def test_migrates_default_one_columns_without_losing_graph_data():
    conn = row_conn(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_library_v2_schema(conn)
    artist_id = conn.execute("INSERT INTO lib2_artists(name) VALUES('A')").lastrowid
    album_id = conn.execute(
        "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'Album')",
        (artist_id,),
    ).lastrowid
    track_id = conn.execute(
        "INSERT INTO lib2_tracks(album_id, title) VALUES(?, 'Track')",
        (album_id,),
    ).lastrowid
    conn.execute(
        "INSERT INTO lib2_album_artists(album_id, artist_id) VALUES(?, ?)",
        (album_id, artist_id),
    )
    conn.execute(
        "INSERT INTO lib2_track_artists(track_id, artist_id) VALUES(?, ?)",
        (track_id, artist_id),
    )

    conn.execute("DROP TRIGGER trg_quality_profiles_lib2_restrict")
    conn.execute("DROP TRIGGER trg_quality_profiles_lib2_default_insert")
    conn.execute("DROP TRIGGER trg_quality_profiles_lib2_default_update")
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
        for suffix in ("default", "insert", "update"):
            conn.execute(f"DROP TRIGGER trg_{table}_quality_profile_{suffix}")
        # the old shape predates the fingerprint indexes (review 5 W2-WE-5),
        # which would block this drop
        for index_name in _PROFILE_FINGERPRINT_INDEXES[table]:
            conn.execute(f"DROP INDEX {index_name}")
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN quality_profile_id_old "
            "INTEGER NOT NULL DEFAULT 1")
        conn.execute(
            f"UPDATE {table} SET quality_profile_id_old=quality_profile_id")
        conn.execute(f"ALTER TABLE {table} DROP COLUMN quality_profile_id")
        conn.execute(
            f"ALTER TABLE {table} RENAME COLUMN quality_profile_id_old "
            "TO quality_profile_id")
    # an install that has the fingerprint indexes on the old column: the
    # rebuild below has to drop them before DROP COLUMN
    for _table, index_sql in _PROFILE_FINGERPRINT_INDEX_SQL:
        conn.execute(index_sql)
    conn.execute("UPDATE lib2_artists SET quality_profile_id=999")
    conn.execute("UPDATE lib2_albums SET quality_profile_id=2")
    conn.execute("UPDATE quality_profiles SET is_default=0")
    conn.execute("UPDATE quality_profiles SET is_default=1 WHERE id=2")
    conn.execute("DELETE FROM quality_profiles WHERE id=1")
    conn.commit()

    ensure_library_v2_schema(conn)

    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_artists WHERE id=?", (artist_id,)
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_albums WHERE id=?", (album_id,)
    ).fetchone()[0] == 2
    assert conn.execute(
        "SELECT quality_profile_id FROM lib2_tracks WHERE id=?", (track_id,)
    ).fetchone()[0] == 2
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM lib2_album_artists").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lib2_track_artists").fetchone()[0] == 1
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
        info = {
            column[1]: column for column in conn.execute(
                f"PRAGMA table_info({table})")
        }
        assert info["quality_profile_id"][4] is None
        assert any(
            fk[2] == "quality_profiles" and fk[3] == "quality_profile_id"
            for fk in conn.execute(f"PRAGMA foreign_key_list({table})")
        )
        # and the fingerprint indexes are back on the rebuilt column
        for index_name in _PROFILE_FINGERPRINT_INDEXES[table]:
            assert conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                                (index_name,)).fetchone()


def test_release_kind_migration_preserves_ambiguous_existing_albums():
    from core.library2.release_kind import confirm_release_kind
    conn = row_conn(':memory:')
    ensure_library_v2_schema(conn)
    aid = conn.execute("INSERT INTO lib2_artists(name) VALUES('Artist')").lastrowid
    old = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'Old album')", (aid,)).lastrowid
    conn.execute('DROP TRIGGER trg_lib2_album_kind_insert')
    conn.execute('DROP TRIGGER trg_lib2_album_kind_update')
    conn.execute('ALTER TABLE lib2_albums DROP COLUMN album_type_known')
    ensure_library_v2_schema(conn)
    assert not confirm_release_kind(conn, old, 'single')
    assert conn.execute('SELECT album_type,album_type_known FROM lib2_albums WHERE id=?', (old,)).fetchone()[:] == ('album', 1)
    new = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,'Unknown new release')", (aid,)).lastrowid
    assert confirm_release_kind(conn, new, 'single')
    assert not confirm_release_kind(conn, new, 'ep')
    ensure_library_v2_schema(conn)
    assert conn.execute('SELECT album_type,album_type_known FROM lib2_albums WHERE id=?', (new,)).fetchone()[:] == ('single', 1)
