"""Every change of a catalogue field is written down, with who did it, and can
be taken back. No writer can go past it, whatever connection it uses."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing

import pytest

from core.library2 import field_history
from core.library2.field_history import (
    adopt_backup, before, carry, changes, note_source, refused, revert, runs, written_by,
)
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    database = MusicDatabase(str(tmp_path / "music.db"))
    with closing(database._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_artists(id, name, name_key) VALUES(1, 'Mira Holt', 'mira holt')")
        conn.execute("INSERT INTO lib2_albums(id, primary_artist_id, title, year, release_date, stable_id)"
                     " VALUES(1, 1, 'Harbour', 2013, '2013-06-24', 'al-1')")
        conn.executemany("INSERT INTO lib2_tracks(id, album_id, title, duration, stable_id) VALUES(?,1,?,?,?)",
                         [(1, "Low Tide", 244000, "t-1"), (2, "Undertow", 201000, "t-2")])
        conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(1, '/music/low.flac')")
        conn.commit()
    return database


def _title(db, track_id=1):
    with closing(db._get_connection()) as conn:
        return conn.execute("SELECT title FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()[0]


def _retag(db, run="repair:7", title="Low Tide (Kestrel Remix)", duration=201000):
    """what the re-tag did that night: another recording's title and length"""
    with written_by("repair:library_retag", run), closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET title=?, duration=? WHERE id=1", (title, duration))
        note_source(conn, "itunes")
        conn.commit()


def test_a_change_says_what_it_was_and_who_did_it(db):
    _retag(db)
    with closing(db._get_connection()) as conn:
        by_field = {row["field"]: row for row in changes(conn, entity_type="track", entity_ids=[1])}
    title = by_field["title"]
    assert (title["old_value"], title["new_value"]) == ("Low Tide", "Low Tide (Kestrel Remix)")
    assert (title["writer"], title["run_id"], title["source"]) == ("repair:library_retag", "repair:7", "itunes")
    assert by_field["duration"]["old_value"] == 244000, "a number stays a number"
    assert title["change_id"] == by_field["duration"]["change_id"], "one commit"
    assert "_retag" in title["trail"], "the code that wrote it"


def test_a_write_that_changes_nothing_is_no_change(db):
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET title=title, copyright='' WHERE id=1")
        conn.commit()
        assert changes(conn, entity_type="track", entity_ids=[1]) == []


@pytest.mark.parametrize("commit", ["commit", "with", "sql", "script"])
def test_every_way_to_commit_gets_a_name(db, commit):
    with written_by("someone"), closing(db._get_connection()) as conn:
        if commit == "with":
            with conn:
                conn.execute("UPDATE lib2_tracks SET title='B' WHERE id=1")
        else:
            conn.execute("UPDATE lib2_tracks SET title='B' WHERE id=1")
            if commit == "commit":
                conn.commit()
            elif commit == "sql":
                conn.execute("COMMIT")
            else:
                conn.executescript("SELECT 1;")
    with closing(db._get_connection()) as conn:
        assert [row["writer"] for row in changes(conn)] == ["someone"]


def test_a_writer_nobody_told_about_is_found_by_its_code(db):
    def some_worker():
        with closing(db._get_connection()) as conn:
            conn.execute("UPDATE lib2_tracks SET title='B' WHERE id=1")
            conn.commit()

    thread = threading.Thread(target=some_worker)
    thread.start()
    thread.join()
    with closing(db._get_connection()) as conn:
        assert changes(conn)[0]["writer"] == "tests.library2.test_field_history"


def test_a_web_request_is_named_with_its_person(db):
    from flask import Flask, g
    app = Flask(__name__)

    @app.route("/rename")
    def rename():
        g.profile_id = 3
        with closing(db._get_connection()) as conn:
            conn.execute("UPDATE lib2_tracks SET title='By hand' WHERE id=1")
            conn.commit()

        def later():
            with closing(db._get_connection()) as conn:
                conn.execute("UPDATE lib2_tracks SET title='By hand, later' WHERE id=1")
                conn.commit()
        thread = threading.Thread(target=carry(later))
        thread.start()
        thread.join()
        return "ok"

    app.test_client().get("/rename")
    with closing(db._get_connection()) as conn:
        assert [(row["writer"], row["by_profile"]) for row in changes(conn)] == [("api:rename", 3)] * 2


def test_a_connection_from_outside_cannot_write_past_it(db):
    with closing(sqlite3.connect(str(db.database_path))) as raw:
        raw.execute("UPDATE lib2_tracks SET title='Outside' WHERE id=2")
        raw.execute("DROP TRIGGER trg_lib2_field_history_no_update")
        raw.execute("UPDATE lib2_field_history SET occurred_at=datetime('now', '-1 hour')")
        raw.commit()
    _retag(db)
    with closing(db._get_connection()) as conn:
        outside = changes(conn, entity_type="track", entity_ids=[2])[0]
    assert (outside["old_value"], outside["new_value"]) == ("Undertow", "Outside")
    assert outside["writer"] is None, "not the next writer's"


def test_changes_from_outside_are_not_looked_at_again_by_every_commit(db):
    # nobody signs them. left open, each commit after went through all of them
    with closing(sqlite3.connect(str(db.database_path))) as outside:
        outside.execute("INSERT INTO lib2_field_history(entity_type, entity_id, field, new_value, stamped, occurred_at)"
                        " VALUES('track', 2, 'title', 'Undertow!', 0, datetime('now', '-1 hour'))")
        outside.commit()
    _retag(db)
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_field_history WHERE stamped=0").fetchone()[0] == 0
        theirs = changes(conn, entity_type="track", entity_ids=[2])[0]
        ours = changes(conn, entity_type="track", entity_ids=[1])[0]
    assert (theirs["writer"], theirs["run_id"], theirs["new_value"]) == (None, None, "Undertow!")
    assert ours["writer"] == "repair:library_retag"


def test_the_journal_cannot_be_rewritten(db):
    with closing(sqlite3.connect(str(db.database_path))) as raw:
        raw.execute("UPDATE lib2_tracks SET title='Outside' WHERE id=2")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            raw.execute("UPDATE lib2_field_history SET old_value='x'")
    _retag(db)
    with closing(db._get_connection()) as conn:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE lib2_field_history SET old_value='x'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM lib2_field_history")


def test_the_ids_say_who_too(db):
    with written_by("repair:some_match", "repair:9"), closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET spotify_id='sp-1' WHERE id=1")
        conn.commit()
    with closing(db._get_connection()) as conn:
        row = conn.execute("SELECT writer, run_id FROM lib2_external_id_history WHERE new_value='sp-1'").fetchone()
        assert tuple(row) == ("repair:some_match", "repair:9")


def test_an_older_id_history_takes_the_new_columns(db):
    from core.library2.identity_history import ensure_external_id_history_schema
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript("""
            CREATE TABLE lib2_external_id_history (id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT,
                entity_id INTEGER, namespace TEXT, event_type TEXT, old_value TEXT, new_value TEXT,
                change_source TEXT, context_json TEXT, occurred_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            INSERT INTO lib2_external_id_history(entity_type, entity_id, namespace, new_value) VALUES('track',1,'isrc','x');
        """)
        ensure_external_id_history_schema(conn.cursor())
        assert conn.execute("SELECT stamped, writer FROM lib2_external_id_history").fetchone() == (1, None)


# ── taking it back ───────────────────────────────────────────────────────────

def test_a_whole_run_goes_back(db):
    _retag(db)
    with written_by("the user"), closing(db._get_connection()) as conn:
        done = revert(conn, run_id="repair:7")
        conn.commit()
        assert {c["field"] for c in done["reverted"]} == {"title", "duration"}
        assert done["tracks"] == [1], "its file may follow"
        assert tuple(conn.execute("SELECT title, duration FROM lib2_tracks WHERE id=1").fetchone()) == ("Low Tide", 244000)
        # and that is a change like any other
        assert changes(conn, entity_type="track", entity_ids=[1])[0]["reverts"]
        assert revert(conn, run_id="repair:7")["reverted"] == [], "once is enough"


def test_a_run_that_wrote_twice_goes_back_to_before_it(db):
    _retag(db, title="Low Tide (Live)")
    _retag(db, title="Low Tide (Kestrel Remix)")
    with closing(db._get_connection()) as conn:
        assert len(revert(conn, run_id="repair:7", fields=["title"])["reverted"]) == 1
        conn.commit()
        assert revert(conn, run_id="repair:7", fields=["title"])["changed_since"] == []
    assert _title(db) == "Low Tide"


def test_undoing_it_again_leaves_what_was_typed_in_since(db):
    _retag(db, title="Low Tide (Live)")
    _retag(db)
    with closing(db._get_connection()) as conn:
        revert(conn, run_id="repair:7")
        conn.commit()
        assert all(row["reverted"] for row in changes(conn, run_id="repair:7")), "both of its titles"
        # a person wants the first of the two after all
        conn.execute("UPDATE lib2_tracks SET title='Low Tide (Live)' WHERE id=1")
        conn.commit()
        assert revert(conn, run_id="repair:7")["reverted"] == []
    assert _title(db) == "Low Tide (Live)"


def test_what_somebody_changed_since_is_left_alone(db):
    _retag(db)
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET title='Low Tide (My Edit)' WHERE id=1")
        conn.commit()
        done = revert(conn, run_id="repair:7")
        conn.commit()
    assert [c["field"] for c in done["changed_since"]] == ["title"]
    assert [c["field"] for c in done["reverted"]] == ["duration"]
    assert _title(db) == "Low Tide (My Edit)"


def test_only_some_of_a_run(db):
    _retag(db)
    with closing(db._get_connection()) as conn:
        done = revert(conn, run_id="repair:7", only=lambda change: change["field"] == "title")
        assert [c["field"] for c in done["reverted"]] == ["title"]


def test_a_year_goes_back_with_its_date(db):
    with written_by("job", "repair:8"), closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_albums SET year=2026, release_date='2026-01-28', date_source='itunes' WHERE id=1")
        conn.commit()
        done = revert(conn, run_id="repair:8", fields=["year"])
        conn.commit()
        assert {c["field"] for c in done["reverted"]} == {"year", "release_date", "date_source"}
        assert tuple(conn.execute("SELECT year, release_date, date_source FROM lib2_albums").fetchone()) == (
            2013, "2013-06-24", None)
        assert done["tracks"] == [1], "the album's songs on disk"


def test_looking_first_changes_nothing(db):
    _retag(db)
    with closing(db._get_connection()) as conn:
        assert len(revert(conn, run_id="repair:7", dry_run=True)["reverted"]) == 2
    assert _title(db) == "Low Tide (Kestrel Remix)"


def test_a_relation_is_shown_and_never_moved(db):
    with written_by("job", "repair:8"), closing(db._get_connection()) as conn:
        conn.execute("INSERT INTO lib2_artists(id, name, name_key) VALUES(2, 'Other', 'other')")
        conn.execute("UPDATE lib2_albums SET primary_artist_id=2 WHERE id=1")
        conn.commit()
        assert [c["field"] for c in revert(conn, run_id="repair:8")["relations"]] == ["primary_artist_id"]
        assert conn.execute("SELECT primary_artist_id FROM lib2_albums").fetchone()[0] == 2


def test_a_locked_album_is_not_rolled_back_by_a_job(db):
    from core.library2 import locks
    with written_by("job", "repair:8"), closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_albums SET title='Port' WHERE id=1")
        conn.execute("INSERT INTO lib2_entity_locks(entity_type, entity_id, scopes) VALUES('album', 1, 'metadata')")
        conn.commit()
        with locks.automation():
            assert len(revert(conn, run_id="repair:8")["locked"]) == 1
        with locks.user_action():
            assert len(revert(conn, run_id="repair:8")["reverted"]) == 1


def test_a_value_taken_back_is_not_written_again(db):
    _retag(db)
    with closing(db._get_connection()) as conn:
        assert not refused(conn, "track", 1, "title", "Low Tide (Kestrel Remix)")
        revert(conn, run_id="repair:7")
        conn.commit()
        assert refused(conn, "track", 1, "title", "Low Tide (Kestrel Remix)")
        assert not refused(conn, "track", 1, "title", "Low Tide")
        assert not refused(conn, "track", 1, "title", "Low Tide (Live)")
        # the person changed their mind and took the rollback back
        last = changes(conn, entity_type="track", entity_ids=[1], fields=["title"])[0]
        revert(conn, change_ids=[last["id"]])
        conn.commit()
        assert not refused(conn, "track", 1, "title", "Low Tide (Kestrel Remix)")


def test_every_earlier_value(db):
    _retag(db, title="B")
    _retag(db, title="C")
    with closing(db._get_connection()) as conn:
        assert before(conn, "track", 1, "title") == ["B", "Low Tide"]


# ── runs ─────────────────────────────────────────────────────────────────────

def test_the_runs_with_what_they_did(db):
    _retag(db)
    with written_by("repair:library_retag", "repair:8"), closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_albums SET label='Saltworks' WHERE id=1")
        conn.commit()
    with closing(db._get_connection()) as conn:
        newest, night = runs(conn)
    assert (newest["run_id"], newest["changes"], newest["filled"]) == ("repair:8", 1, 1)
    assert (night["changes"], night["entities"], night["filled"]) == (2, 1, 0)
    assert {f["field"] for f in night["fields"]} == {"title", "duration"}


def test_a_fix_inside_a_bulk_run_is_part_of_it(db):
    with written_by("repair:all", "bulk-fix:1"), written_by("repair:library_retag", "finding:44") as writer:
        assert (writer.name, writer.run_id) == ("repair:library_retag", "bulk-fix:1")


# ── the time before ──────────────────────────────────────────────────────────

def _backup(db, tmp_path):
    path = tmp_path / "backup.db"
    with closing(sqlite3.connect(str(db.database_path))) as raw, closing(sqlite3.connect(str(path))) as copy:
        raw.backup(copy)
    return str(path)


def _before_the_journal(db, sql):
    """a write from when nothing was written down"""
    with closing(sqlite3.connect(str(db.database_path))) as raw:
        names = [r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE name LIKE 'trg_lib2_fieldhist_%'")]
        for name in names:
            raw.execute(f"DROP TRIGGER {name}")
        raw.execute(sql)
        field_history.ensure_field_history_schema(raw.cursor())
        raw.commit()


def test_a_backup_becomes_the_history_before_the_journal(db, tmp_path):
    path = _backup(db, tmp_path)
    _before_the_journal(db, "UPDATE lib2_tracks SET title='Low Tide (Kestrel Remix)', duration=201000 WHERE id=1")
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET duration=202000 WHERE id=1")  # the journal knows this one
        conn.commit()
        found = adopt_backup(conn, path, label="22 Dec")
        conn.commit()
        assert (found["run_id"], found["changes"]) == ("backup:22 Dec", 2)
        assert adopt_backup(conn, path, label="22 Dec")["already"]
        done = revert(conn, run_id="backup:22 Dec")
        conn.commit()
    assert [c["field"] for c in done["reverted"]] == ["title"]
    assert [(c["field"], c["after"], c["now"]) for c in done["changed_since"]] == [("duration", 201000, 202000)]
    assert _title(db) == "Low Tide"


def test_a_backup_of_another_library_says_nothing_about_this_one(db, tmp_path):
    path = _backup(db, tmp_path)
    with closing(sqlite3.connect(path)) as other:
        for (name,) in other.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            other.execute(f"DROP TRIGGER {name}")
        other.execute("UPDATE lib2_tracks SET title='Not this song', stable_id=stable_id || '-other'")
        other.commit()
    with closing(db._get_connection()) as conn:
        assert adopt_backup(conn, path)["changes"] == 0


def test_a_repair_job_signs_what_it_changes(db, monkeypatch):
    """through the worker's own way of running a job"""
    from core.repair_jobs.base import JobResult
    from core.repair_worker import RepairWorker

    class _Renames:
        job_id, display_name, auto_fix, writes_library_files = "library_retag", "Library Re-tag", False, False
        default_settings = {}

        def scan(self, context):
            with closing(context.db._get_connection()) as conn:
                conn.execute("UPDATE lib2_tracks SET title='LOW TIDE' WHERE id=1")
                conn.commit()
            return JobResult(scanned=1)

    worker = RepairWorker(db)
    worker._jobs = {"library_retag": _Renames()}
    monkeypatch.setattr(worker, "_record_job_start", lambda _job_id: 41)
    monkeypatch.setattr(worker, "_record_job_end", lambda *_a, **_k: None, raising=False)
    monkeypatch.setattr(worker, "get_job_config", lambda _job_id: {"settings": {}})
    worker._run_job("library_retag", forced=True)
    with closing(db._get_connection()) as conn:
        change = changes(conn, entity_type="track", entity_ids=[1])[0]
    assert (change["writer"], change["run_id"], change["new_value"]) == ("repair:library_retag", "repair:41", "LOW TIDE")
