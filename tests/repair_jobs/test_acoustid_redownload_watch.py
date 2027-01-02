"""An automatic AcoustID re-download heard as the same other song again keeps
the original: the song's fingerprints are off in AcoustID, not the file. A
download heard as yet another song, or a track that got a file meanwhile,
changes nothing."""

import os
import sqlite3

from core.library import deleted_quarantine as dq
from core.library2.schema import ensure_library_v2_schema
from core.repair_jobs import acoustid_redownload_watch as watch

HEARD = "Other Song (Night Mix)"
MISMATCH = (f"Audio mismatch: file identified as '{HEARD}' by 'Some Band', "
            f"expected 'Right Song (Long Mix)' by 'Some Band'")


def _setup(tmp_path, size=4):
    transfer = str(tmp_path / "music")
    original = os.path.join(transfer, "Some Band", "Album", "02 - Right Song (Long Mix).mp3")
    os.makedirs(os.path.dirname(original))
    with open(original, "wb") as f:
        f.write(b"x" * size)
    conn = sqlite3.connect(tmp_path / "lib.db")
    ensure_library_v2_schema(conn, run_backfills=False)
    conn.execute("""CREATE TABLE IF NOT EXISTS repair_findings (
        id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT, status TEXT,
        user_action TEXT, resolved_at TIMESTAMP, updated_at TIMESTAMP)""")
    artist = conn.execute("INSERT INTO lib2_artists (name) VALUES ('Some Band')").lastrowid
    album = conn.execute("INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'Album')",
                         (artist,)).lastrowid
    track = conn.execute("INSERT INTO lib2_tracks (album_id, title) VALUES (?, 'Right Song')",
                         (album,)).lastrowid
    file_id = conn.execute(
        "INSERT INTO lib2_track_files (track_id, path, size, file_state, is_primary)"
        " VALUES (?, ?, ?, 'active', 1)", (track, original, size)).lastrowid
    conn.execute("INSERT INTO repair_findings (id, job_id, finding_type, status, user_action)"
                 " VALUES (7, 'acoustid_scanner', 'acoustid_mismatch', 'resolved', 'redownload')")
    # what the Re-download fix does: the file to the deleted-files folder,
    # the row retired, the re-download written down
    dq.quarantine_mover(transfer, "acoustid_mismatch")(original)
    conn.execute("UPDATE lib2_track_files SET file_state='deleted', is_primary=0 WHERE id=?",
                 (file_id,))
    watch.record(conn, finding_id=7, track_id=track, expected_title="Right Song (Long Mix)",
                 expected_artist="Some Band", heard_title=HEARD, original_path=original,
                 transfer_folder=transfer)
    return conn, original, file_id, track


def _state(conn, file_id):
    return conn.execute("SELECT file_state FROM lib2_track_files WHERE id=?",
                        (file_id,)).fetchone()[0]


def _finding(conn):
    return conn.execute("SELECT status, user_action FROM repair_findings WHERE id=7").fetchone()


def test_heard_as_the_same_other_song_again_keeps_the_original(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    back = watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band feat. Guest", message=MISMATCH)
    assert back == [original]
    assert os.path.isfile(original)
    assert _state(conn, file_id) == "active"
    assert _finding(conn) == ("dismissed", watch.DISMISS_ACTION)
    # written down once: a second quarantined copy finds nothing more to do
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=MISMATCH) == []


def test_heard_as_yet_another_song_changes_nothing(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    other = "Audio mismatch: file identified as 'Third Tune' by 'Some Band'"
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=other) == []
    assert not os.path.exists(original)
    assert _state(conn, file_id) == "deleted"
    assert _finding(conn) == ("resolved", "redownload")


def test_the_heard_title_inside_the_expected_one_is_not_heard_the_same(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    # the message quotes the expected title, which holds the heard one
    msg = ("Audio mismatch: file identified as 'Third Tune' by 'Some Band', "
           f"expected 'Right Song (Long Mix) vs {HEARD}' by 'Some Band'")
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=msg) == []
    assert not os.path.exists(original)


def test_other_wordings_of_the_verifier_are_understood(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    msg = (f"Version mismatch: expected (remix) but file is (extended) — matched "
           f"'{HEARD.upper()}' by 'Some Band'")
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=msg) == [original]
    assert os.path.isfile(original)


def test_another_song_quarantined_changes_nothing(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    assert watch.keep_original_if_heard_same(
        conn, title="Different Song", artist="Some Band", message=MISMATCH) == []
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Another Band", message=MISMATCH) == []
    assert not os.path.exists(original)


def test_a_track_that_got_a_file_meanwhile_is_left_alone(tmp_path):
    conn, original, file_id, track = _setup(tmp_path)
    conn.execute("INSERT INTO lib2_track_files (track_id, path, size, file_state, is_primary)"
                 " VALUES (?, '/m/new.flac', 9, 'active', 1)", (track,))
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=MISMATCH) == []
    assert not os.path.exists(original)
    assert _state(conn, file_id) == "deleted"


def test_another_version_of_the_song_changes_nothing(tmp_path):
    conn, original, file_id, _ = _setup(tmp_path)
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Live)", artist="Some Band", message=MISMATCH) == []
    assert not os.path.exists(original)


def test_the_same_song_wanted_for_another_album_still_needs_its_file(tmp_path):
    """the original comes back, but this download was for another track: it
    isn't done, and the next source gets its turn"""
    conn, original, file_id, track = _setup(tmp_path)
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song (Long Mix)", artist="Some Band", message=MISMATCH,
        track_id=track + 1) == []
    assert os.path.isfile(original) and _state(conn, file_id) == "active"


def test_the_track_a_download_is_for(tmp_path):
    assert watch._wanted_track({"source_info": '{"lib2_track_id": 7}'}) == 7
    assert watch._wanted_track({"source_info": {"lib2_track_id": "7"}}) == 7
    assert watch._wanted_track({"name": "Right Song"}) is None
    assert watch._wanted_track(None) is None


def test_no_watch_table_is_nothing_to_do(tmp_path):
    conn = sqlite3.connect(tmp_path / "empty.db")
    assert watch.keep_original_if_heard_same(
        conn, title="Right Song", artist="Some Band", message=MISMATCH) == []


def test_the_automatic_redownload_is_written_down(tmp_path, monkeypatch):
    """the repair worker's side: each automatic re-download leaves a watch"""
    from core.library2 import paths
    from tests.repair_jobs.test_acoustid_clear_redownload import _worker
    # _worker puts its own in its place, and only its own file puts it back
    monkeypatch.setattr(paths, "resolve_lib2_path", paths.resolve_lib2_path)
    worker, fixed = _worker(tmp_path, {'auto_redownload_clear': True})
    worker.transfer_folder = str(tmp_path / "music")
    assert worker._redownload_clear_cases('acoustid_scanner') == 2
    conn = worker.db._get_connection()
    rows = conn.execute(f"SELECT finding_id, expected_title, heard_title, original_path"
                        f" FROM {watch.TABLE} ORDER BY finding_id").fetchall()
    assert [r[0] for r in rows] == [1, 6]
    assert rows[0][1] and rows[0][2] and rows[0][1] != rows[0][2]
    assert rows[0][3].endswith('.m4a')



def _import(tmp_path, monkeypatch, verdict, message, actual=256.3):
    """post_process_matched_download through AcoustID with its verdict"""
    import sys
    import types
    from core.imports import pipeline as import_pipeline
    from core.imports.file_integrity import IntegrityResult

    class StopHere(Exception):
        pass
    src = tmp_path / "13 - Right Song.flac"
    src.write_bytes(b"fLaC")
    checks = {"actual_length_s": actual, "expected_length_s": 257.0, "length_tolerance_s": 3.0}
    monkeypatch.setattr(import_pipeline, "check_audio_integrity",
                        lambda *_a, **_kw: IntegrityResult(ok=True, checks=checks))
    monkeypatch.setattr(import_pipeline, "detect_broken_audio", lambda *_a, **_kw: None)
    monkeypatch.setattr(import_pipeline, "_resolve_context_quality_profile",
                        lambda ctx: {"acoustid_required": False})
    monkeypatch.setattr(import_pipeline, "get_audio_quality_string", lambda fp, **_k: "FLAC")
    monkeypatch.setattr(import_pipeline, "check_quality_target", lambda fp, ctx: None)
    triggers = []
    monkeypatch.setattr(import_pipeline, "move_to_quarantine",
                        lambda fp, ctx, reason, eng, trigger=None: triggers.append(trigger) or "/q/x")
    monkeypatch.setattr(import_pipeline, "_mark_task_quarantined", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry", lambda *a, **k: False)
    monkeypatch.setattr(import_pipeline, "_journal_pipeline_check", lambda _c, **e: True)

    def stop(*_a, **_k):
        triggers.append("imported")
        raise StopHere()
    monkeypatch.setattr(import_pipeline, "build_simple_download_destination", stop)
    FAIL = types.SimpleNamespace(value="fail")
    result = FAIL if verdict == "fail" else types.SimpleNamespace(value=verdict)

    class Verifier:
        def quick_check_available(self):
            return True, ""

        def verify_audio_file(self, *_a, **_k):
            return result, message
    monkeypatch.setitem(sys.modules, "core.acoustid_verification", types.SimpleNamespace(
        AcoustIDVerification=Verifier, VerificationResult=types.SimpleNamespace(FAIL=FAIL)))
    runtime = types.SimpleNamespace(automation_engine=None, on_download_completed=None,
                                    web_scan_manager=None, repair_worker=None)
    context = {"track_info": {"name": "Right Song", "artists": [{"name": "Some Band"}],
                              "duration_ms": 257000},
               "original_search_result": {"title": "Right Song"},
               "search_result": {"is_simple_download": True},
               "task_id": None, "batch_id": None, "_download_username": "someuser"}
    try:
        import_pipeline.post_process_matched_download("ctx", context, str(src), runtime)
    except StopHere:
        pass
    return triggers


def test_the_import_reports_a_download_heard_as_another_song(tmp_path, monkeypatch):
    """the pipeline's side: a mismatch quarantine is reported, a doubt is not"""
    seen = []
    monkeypatch.setattr(watch, "note_quarantined_download",
                        lambda title, artist, message, track_info=None:
                        seen.append((title, artist, message, track_info["name"])) or [])
    assert _import(tmp_path, monkeypatch, "fail", MISMATCH) == ["acoustid"]
    assert seen == [("Right Song", "Some Band", MISMATCH, "Right Song")]
    seen.clear()
    # a longer file AcoustID could not confirm is a doubt, not a hearing
    assert _import(tmp_path, monkeypatch, "skip", "not found", actual=264.3) == ["acoustid_unverified"]
    assert seen == []


# ── the download task: the original back ends it, no next candidate ─────────

def _task_outcome(monkeypatch, context):
    from unittest.mock import patch

    import core.imports.pipeline as import_pipeline
    import core.runtime_state as runtime_state
    saved = dict(runtime_state.download_tasks)
    runtime_state.download_tasks.clear()
    runtime_state.download_tasks['t1'] = {'task_id': 't1', 'batch_id': 'b1',
                                          'status': 'downloading', 'track_info': {'name': 'Right Song'}}
    calls, retries, wished = [], [], []
    monkeypatch.setattr(import_pipeline, "_requeue_quarantined_task_for_retry",
                        lambda t, b, trigger: retries.append(trigger) or True)
    monkeypatch.setattr(import_pipeline, "_remember_quarantine", lambda *a, **k: None)
    monkeypatch.setattr(import_pipeline, "check_and_remove_from_wishlist",
                        lambda ctx, **kw: wished.append(kw.get('published_path')) or True)
    runtime = types_ns(automation_engine=None, web_scan_manager=None, repair_worker=None,
                       on_download_completed=lambda b, t, success: calls.append(success))
    try:
        with patch.object(import_pipeline, 'post_process_matched_download', lambda *a, **kw: None):
            import_pipeline.post_process_matched_download_with_verification(
                'ctx', context, '/fake/source.flac', 't1', 'b1', runtime)
        status = runtime_state.download_tasks['t1']['status']
    finally:
        runtime_state.download_tasks.clear()
        runtime_state.download_tasks.update(saved)
    return status, calls, retries, wished


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


def test_the_original_back_ends_the_task_and_settles_the_wishlist(monkeypatch):
    status, calls, retries, wished = _task_outcome(monkeypatch, {
        'task_id': 't1', 'batch_id': 'b1', '_acoustid_quarantined': True,
        '_acoustid_failure_msg': MISMATCH, '_acoustid_original_back': '/music/a.mp3'})
    assert retries == [] and status == 'completed' and calls == [True]
    assert wished == ['/music/a.mp3']


def test_without_the_original_back_the_next_candidate_is_tried(monkeypatch):
    status, calls, retries, wished = _task_outcome(monkeypatch, {
        'task_id': 't1', 'batch_id': 'b1', '_acoustid_quarantined': True,
        '_acoustid_failure_msg': MISMATCH})
    assert retries == ['acoustid'] and wished == []


# ── the wishlist drops the re-download: the song is owned under another row ──

def test_a_redownload_the_wishlist_dropped_as_owned_keeps_the_original(tmp_path):
    """the same album filed twice: the wishlist finds the other copy and takes
    the re-download out before anything is downloaded, so AcoustID never hears
    a new copy. The re-download is undone, and the finding set aside so the
    next turn doesn't re-download it again"""
    conn, original, file_id, track = _setup(tmp_path)
    back = watch.keep_original_if_owned_elsewhere(
        conn, title="Right Song (Long Mix)", artist="Some Band", track_id=track)
    assert back == [original] and os.path.isfile(original)
    assert _state(conn, file_id) == "active"
    assert _finding(conn) == ("dismissed", watch.NOT_TRIED_ACTION)
    assert watch.keep_original_if_owned_elsewhere(
        conn, title="Right Song (Long Mix)", artist="Some Band", track_id=track) == []


def test_the_wishlist_row_names_its_track(tmp_path):
    conn, original, file_id, track = _setup(tmp_path)
    # another track with a look-alike name: not this re-download
    assert watch.keep_original_if_owned_elsewhere(
        conn, title="Right Song (Long Mix)", artist="Some Band", track_id=track + 1) == []
    assert not os.path.exists(original)
    # the row for this track, whatever its title reads
    assert watch.keep_original_if_owned_elsewhere(
        conn, title="Right Song - Long Mix", artist="Some Band", track_id=track) == [original]


def test_a_row_that_does_not_name_its_track_changes_nothing(tmp_path):
    """a title alone could be another profile's copy of the song"""
    conn, original, file_id, track = _setup(tmp_path)
    for title in ("Right Song (Long Mix)", "Some Other Tune"):
        assert watch.keep_original_if_owned_elsewhere(
            conn, title=title, artist="Some Band") == []
    assert not os.path.exists(original) and _state(conn, file_id) == "deleted"


def test_a_track_with_a_file_again_is_not_undone(tmp_path):
    conn, original, file_id, track = _setup(tmp_path)
    conn.execute("INSERT INTO lib2_track_files (track_id, path, size, file_state, is_primary)"
                 " VALUES (?, '/m/new.flac', 9, 'active', 1)", (track,))
    assert watch.keep_original_if_owned_elsewhere(
        conn, title="Right Song (Long Mix)", artist="Some Band", track_id=track) == []
    assert not os.path.exists(original)


def _library(tmp_path):
    from types import SimpleNamespace
    return SimpleNamespace(_get_connection=lambda: sqlite3.connect(str(tmp_path / "lib.db")))


def _wish(track):
    return {"name": "Right Song (Long Mix)", "artists": [{"name": "Some Band"}], "id": "sp-1",
            "album": "Album", "source_info": {"lib2_track_id": track}}


def test_a_song_matched_by_hand_brings_the_original_back(tmp_path, monkeypatch):
    """the user's own match takes the wish out before the library is asked"""
    import logging
    from types import SimpleNamespace
    from core.library import manual_library_match as mlm
    from core.wishlist.processing import _check_one_owned
    conn, original, file_id, track = _setup(tmp_path)
    conn.commit()
    monkeypatch.setattr(mlm, "get_match_for_track", lambda *_a, **_k: {"library_track_id": 5})
    monkeypatch.setattr(mlm, "match_is_live", lambda *_a, **_k: True)
    service = SimpleNamespace(mark_track_download_result=lambda *_a, **_k: True)
    assert _check_one_owned(service, _library(tmp_path), mlm, 1, _wish(track), "plex",
                            logger=logging.getLogger("test"), log_prefix="[t]") == "removed"
    assert os.path.isfile(original) and _state(conn, file_id) == "active"


def test_the_cleanup_after_a_library_scan_brings_the_original_back(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import core.wishlist.library_match as library_match
    import core.wishlist.service as rows
    import core.wishlist_service as service
    import database.music_database as music_database
    from core.downloads.cleanup import cleanup_wishlist_after_db_update
    conn, original, file_id, track = _setup(tmp_path)
    conn.commit()
    library = _library(tmp_path)
    library.get_all_profiles = lambda: [{"id": 1}]
    taken = []
    monkeypatch.setattr(music_database, "MusicDatabase", lambda: library)
    monkeypatch.setattr(music_database, "get_database", lambda: library)
    monkeypatch.setattr(rows, "wishlist_rows_for_sweep", lambda *_a: [_wish(track)])
    monkeypatch.setattr(service, "get_wishlist_service", lambda: SimpleNamespace(
        mark_track_download_result=lambda wish, **_k: taken.append(wish) or True))
    monkeypatch.setattr(library_match, "find_owned_match", lambda *_a, **_k: (
        SimpleNamespace(file_path="/m/Other Copy/02 - Right Song.mp3"), 1.0, "Some Band"))
    cleanup_wishlist_after_db_update(SimpleNamespace(get_active_media_server=lambda: "plex"))
    assert taken == ["sp-1"]
    assert os.path.isfile(original) and _state(conn, file_id) == "active"


def test_the_wishlist_sweep_brings_the_original_back(tmp_path, monkeypatch):
    import logging
    from types import SimpleNamespace
    from core.library import manual_library_match as mlm
    from core.wishlist import library_match
    from core.wishlist.processing import _check_one_owned
    conn, original, file_id, track = _setup(tmp_path)
    conn.commit()
    db_path = str(tmp_path / "lib.db")
    music_db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(db_path))
    monkeypatch.setattr(library_match, "find_owned_match", lambda *_a, **_k: (
        SimpleNamespace(file_path="/m/Other Copy/02 - Right Song.mp3"), 1.0, "Some Band"))
    monkeypatch.setattr(mlm, "get_match_for_track", lambda *_a, **_k: None)
    import core.sync.owned_placement as placement
    monkeypatch.setattr(placement, "refused", lambda *_a, **_k: False)
    import core.library2.owned_elsewhere as owned_elsewhere
    monkeypatch.setattr(owned_elsewhere, "remember", lambda *_a, **_k: True)
    service = SimpleNamespace(mark_track_download_result=lambda *_a, **_k: True)
    outcome = _check_one_owned(
        service, music_db, mlm, 1,
        {"name": "Right Song (Long Mix)", "artists": [{"name": "Some Band"}], "id": "sp-1",
         "album": "Album", "source_info": {"lib2_track_id": track}},
        "navidrome", logger=logging.getLogger("test"), log_prefix="[t]")
    assert outcome == "removed"
    assert os.path.isfile(original)
    check = sqlite3.connect(db_path)
    assert _state(check, file_id) == "active"
    assert _finding(check) == ("dismissed", watch.NOT_TRIED_ACTION)
