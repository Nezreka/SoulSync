"""Repair jobs read only the albums changed since their last run, with a
whole pass every full_pass_days (core/library2/album_changes.py)."""
import sqlite3
import time

import pytest

from core.library2 import album_changes
from core.library2.album_changes import AlbumChanges, changes_for_run



@pytest.fixture(autouse=True)
def _fresh_signatures(monkeypatch):
    # these tests change rows between runs and expect the next run to see it;
    # reuse across runs has its own tests (test_album_signature_reuse.py)
    from core.library2 import album_changes as _ac
    monkeypatch.setattr(_ac, "SIGNATURE_REUSE_S", 0.0)

class _DB:
    def __init__(self, path):
        self.path = path

    def _get_connection(self):
        return sqlite3.connect(self.path)


@pytest.fixture
def db(tmp_path):
    d = _DB(str(tmp_path / "lib.db"))
    conn = d._get_connection()
    conn.executescript("""
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT, image_url TEXT, updated_at TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER, title TEXT,
                                  tracklist_attempts INTEGER, updated_at TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT,
                                  track_number INTEGER, play_count INTEGER, updated_at TEXT);
        CREATE TABLE lib2_track_artists (track_id INTEGER, artist_id INTEGER, role TEXT, position INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
                                       tags_json TEXT, file_state TEXT, owner_profile_id INTEGER,
                                       missing_scan_count INTEGER, updated_at TEXT);
    """)
    conn.execute("INSERT INTO lib2_artists VALUES (1, 'A', NULL, 'x')")
    for album in (10, 20, 30):
        conn.execute("INSERT INTO lib2_albums VALUES (?, 1, ?, 0, 'x')", (album, f"Album {album}"))
        for n in (1, 2):
            tid = album + n
            conn.execute("INSERT INTO lib2_tracks VALUES (?, ?, ?, ?, 0, 'x')", (tid, album, f"T{n}", n))
            conn.execute("INSERT INTO lib2_track_artists VALUES (?, 1, 'main', 0)", (tid,))
            conn.execute("INSERT INTO lib2_track_files VALUES (?, ?, ?, '{\"t\": 1}', 'active', NULL, 0, 'x')",
                         (tid * 10, tid, f"/m/{album}/{n}.flac"))
    conn.commit()
    conn.close()
    return d


def _run(db, now, **kw):
    c = AlbumChanges(db, "track_number_repair", {"dry_run": True}, now=now, **kw)
    return c


def _exec(db, sql, args=()):
    conn = db._get_connection()
    conn.execute(sql, args)
    conn.commit()
    conn.close()


def test_first_run_is_whole_then_only_changed_albums(db):
    first = _run(db, 1000)
    assert first.full and first.album_count is None and first.total_albums == 3
    first.record_run(now=1000)

    nothing = _run(db, 2000)
    assert not nothing.full and nothing.album_count == 0
    assert not any(nothing.wanted(a) for a in (10, 20, 30))

    _exec(db, "UPDATE lib2_track_files SET tags_json='{\"t\": 2}' WHERE id=110")
    changed = _run(db, 3000)
    assert changed.album_count == 1 and changed.wanted(10) and not changed.wanted(20)


def test_noise_columns_do_not_count_as_changes(db):
    _run(db, 1000).record_run(now=1000)
    _exec(db, "UPDATE lib2_track_files SET updated_at='y', missing_scan_count=3")
    _exec(db, "UPDATE lib2_tracks SET play_count=9, updated_at='y'")
    _exec(db, "UPDATE lib2_albums SET tracklist_attempts=4, updated_at='y'")
    _exec(db, "UPDATE lib2_artists SET image_url='http://x', updated_at='y'")
    assert _run(db, 2000).album_count == 0


def test_album_row_credits_and_lead_artist_name_count(db):
    _run(db, 1000).record_run(now=1000)
    _exec(db, "UPDATE lib2_albums SET title='New' WHERE id=20")
    _exec(db, "INSERT INTO lib2_track_artists VALUES (31, 2, 'feat', 1)")
    run = _run(db, 2000)
    assert {a for a in (10, 20, 30) if run.wanted(a)} == {20, 30}
    run.record_run(now=2000)
    _exec(db, "UPDATE lib2_artists SET name='A2' WHERE id=1")
    assert _run(db, 3000).album_count == 3


def test_new_album_and_removed_file_are_changes(db):
    _run(db, 1000).record_run(now=1000)
    _exec(db, "INSERT INTO lib2_albums VALUES (40, 1, 'Album 40', 0, 'x')")
    _exec(db, "INSERT INTO lib2_tracks VALUES (41, 40, 'T1', 1, 0, 'x')")
    _exec(db, "INSERT INTO lib2_track_files VALUES (410, 41, '/m/40/1.flac', '{}', 'active', NULL, 0, 'x')")
    _exec(db, "UPDATE lib2_track_files SET file_state='deleted' WHERE id=220")
    run = _run(db, 2000)
    assert run.wanted(40) and run.wanted(20) and not run.wanted(10)


def test_unread_tags_keep_an_album_unjudged(db):
    _exec(db, "UPDATE lib2_track_files SET tags_json=NULL WHERE id=310")
    _run(db, 1000).record_run(now=1000)
    # the job may not have reached the never-read file within its budget
    again = _run(db, 2000)
    assert again.album_count == 1 and again.wanted(30)


def test_window_forces_whole_pass(db):
    _run(db, 2000).record_run(now=2000)
    assert not _run(db, 2000 + 29 * 86400).full
    # a changed-only run does not move the window
    _run(db, 2000 + 10 * 86400).record_run(now=2000 + 10 * 86400)
    late = _run(db, 2000 + 30 * 86400)
    assert late.full and late.album_count is None


def test_a_whole_pass_cut_short_goes_on_where_it_was(db):
    first = _run(db, 1000)
    first.checked([10], now=1100)          # restart after the first chunk
    again = _run(db, 2000)
    assert again.full and again.reason.startswith("resuming")
    assert {a for a in (10, 20, 30) if again.wanted(a)} == {20, 30}
    # an album judged before the cut and changed since is judged again
    _exec(db, "UPDATE lib2_tracks SET title='Z' WHERE id=11")
    third = _run(db, 3000)
    assert {a for a in (10, 20, 30) if third.wanted(a)} == {10, 20, 30}
    third.record_run(now=3000)
    assert not _run(db, 4000).full and _run(db, 4000).album_count == 0


def test_a_changed_only_run_cut_short_keeps_what_it_did(db):
    _run(db, 1000).record_run(now=1000)
    _exec(db, "UPDATE lib2_tracks SET title='Z' WHERE id IN (11, 21)")
    run = _run(db, 2000)
    assert run.album_count == 2
    run.checked([10], now=2100)            # cut short
    assert {a for a in (10, 20, 30) if _run(db, 3000).wanted(a)} == {20}


def test_a_new_window_ignores_the_old_passes_checks(db):
    _run(db, 1000).record_run(now=1000)
    late = _run(db, 1000 + 31 * 86400)     # starts a new whole pass
    assert late.full and late.album_count is None
    again = _run(db, 1000 + 31 * 86400 + 60)   # cut short before any chunk
    assert again.full and again.album_count == 3


def test_settings_change_forces_whole_pass(db):
    _run(db, 1000).record_run(now=1000)
    other = AlbumChanges(db, "track_number_repair", {"dry_run": False}, now=2000)
    assert other.full and other.reason == "settings changed"


def test_saving_the_form_unchanged_is_no_settings_change(db, monkeypatch):
    """Save Settings sends every field of the job, its defaults included."""
    from core.repair_jobs.library_retag import LibraryRetagJob

    monkeypatch.setattr(album_changes, "CHANGED_ONLY_MIN_FILES", 0)

    class _Cfg:
        def __init__(self, **settings):
            self.settings = settings

        def get(self, key, default=None):
            return self.settings

    def run(**settings):
        return changes_for_run(db, _Cfg(**settings), "library_retag")

    run(cover_art="skip").record_run()
    form = {**LibraryRetagJob.default_settings, "cover_art": "skip", "full_pass_days": 90}
    assert run(**form).reason == "changed albums only"
    # and back: a pass kept with every field written out
    conn = db._get_connection()
    conn.execute("UPDATE lib2_job_passes SET settings=?",
                 (album_changes.settings_key({k: v for k, v in form.items() if k != "full_pass_days"}),))
    conn.commit()
    conn.close()
    assert run(cover_art="skip").reason == "changed albums only"
    # a real change still is one
    assert run(**{**form, "mode": "fill_missing"}).reason == "settings changed"


def test_changes_for_run_only_for_listed_unscoped_jobs(db, monkeypatch):
    class _Cfg:
        def __init__(self, settings):
            self.settings = settings

        def get(self, key, default=None):
            return self.settings

    monkeypatch.setattr(album_changes, "CHANGED_ONLY_MIN_FILES", 0)
    assert changes_for_run(db, _Cfg({}), "orphan_file_detector") is None
    assert changes_for_run(db, _Cfg({}), "track_number_repair", {"file_paths": ["/m/x"]}) is None
    assert changes_for_run(db, _Cfg({"full_pass_days": 0}), "track_number_repair") is None
    assert changes_for_run(db, _Cfg({}), "track_number_repair", {"library": 1}) is not None


def test_a_broken_database_means_a_whole_pass():
    class _Broken:
        def _get_connection(self):
            raise RuntimeError("no db")

    c = AlbumChanges(_Broken(), "track_number_repair", {})
    assert c.full and c.wanted(123)
    c.record_run()  # never raises


def test_chunks_skip_unchanged_albums(db, monkeypatch):
    from core.library2 import maintenance_subjects as ms
    _run(db, time.time()).record_run()
    _exec(db, "UPDATE lib2_tracks SET title='X' WHERE id=21")
    run = _run(db, time.time())
    monkeypatch.setattr("core.library2.sql_util.owner_clause", lambda **k: "")
    plan = ms._album_file_chunks(db, include_missing=False, changes=run)
    assert plan == [[210, 220]]
    run.record_run()
    assert ms._album_file_chunks(db, include_missing=False,
                                 changes=AlbumChanges(db, "track_number_repair", {"dry_run": True})) == []
    # a scoped run ignores the record
    got = list(ms.active_file_subject_chunks(db, None, allowed_paths={"/m/10/1.flac"},
                                             changes=run, read=lambda *a, **k: []))
    assert got == [[]] or got == []


def test_small_libraries_keep_whole_passes(db, monkeypatch):
    """below the size floor every run judges every album, as before: a
    changed-only run would leave an album judged while a source was down
    alone until the next whole pass"""
    class _Cfg:
        def __init__(self, floor=None):
            self.floor = floor

        def get(self, key, default=None):
            if key == "repair.changed_only_min_files" and self.floor is not None:
                return self.floor
            return default

    assert changes_for_run(db, _Cfg(), "track_number_repair") is None
    assert changes_for_run(db, _Cfg(floor=10**9), "track_number_repair") is None
    assert changes_for_run(db, _Cfg(floor=1), "track_number_repair") is not None
    assert changes_for_run(db, _Cfg(floor=0), "track_number_repair") is not None
    monkeypatch.setattr(album_changes, "CHANGED_ONLY_MIN_FILES", 1)
    assert changes_for_run(db, _Cfg(), "track_number_repair") is not None


# -- the signature after the job judged an album (Library Re-tag) --------------
# a job that writes tags changes the album's own signature; kept with the
# signature the run started with, a restart judged every album it had fixed
# again. given the files it judged, the run keeps the album's signature as it
# is once judged, unless the album's files changed in the meantime.

def test_an_album_the_job_rewrote_is_not_judged_again_after_a_restart(db):
    run = _run(db, 1000)
    _exec(db, "UPDATE lib2_track_files SET tags_json='{\"t\": 9}' WHERE id=110")   # the job's write
    run.checked([10, 20], now=1100, judged_files={10: {110, 120}, 20: {210, 220}})
    again = _run(db, 2000)
    assert again.reason.startswith("resuming")
    assert {a for a in (10, 20, 30) if again.wanted(a)} == {30}


def test_a_file_added_while_the_chunk_ran_is_judged_again(db):
    run = _run(db, 1000)
    _exec(db, "INSERT INTO lib2_tracks VALUES (23, 20, 'T3', 3, 0, 'x')")
    _exec(db, "INSERT INTO lib2_track_files VALUES (230, 23, '/m/20/3.flac', '{}', 'active', NULL, 0, 'x')")
    run.checked([20], now=1100, judged_files={20: {210, 220}})
    assert _run(db, 2000).wanted(20)


def test_a_file_read_by_the_job_lets_the_album_be_recorded(db):
    _exec(db, "UPDATE lib2_track_files SET tags_json=NULL WHERE id=310")
    run = _run(db, 1000)
    _exec(db, "UPDATE lib2_track_files SET tags_json='{\"t\": 1}' WHERE id=310")   # read by the job
    run.checked([30], now=1100, judged_files={30: {310, 320}})
    assert not _run(db, 2000).wanted(30)


def test_without_judged_files_the_start_signature_is_kept(db):
    run = _run(db, 1000)
    _exec(db, "UPDATE lib2_track_files SET tags_json='{\"t\": 9}' WHERE id=110")
    run.checked([10], now=1100)
    assert _run(db, 2000).wanted(10)


def test_one_album_signature_equals_the_whole_library_one(db):
    whole = album_changes.album_signatures(db._get_connection())
    files = {}
    some = album_changes.album_signatures(db._get_connection(), album_ids=[20, 30], files_out=files)
    assert some == {20: whole[20], 30: whole[30]}
    assert files == {20: {210, 220}, 30: {310, 320}}
