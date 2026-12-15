"""A finding whose file is gone must not sit in the list for ever.

Findings store their own snapshot of a path. Nothing ever closed one whose file
had since been moved, replaced or deleted, so a scan's stale momentary view
stayed on screen with a Fix button that could only ever fail — the reported case
was three Corrupt Audio findings naming files that no longer existed.

The one thing a sweep must never do is retire findings because THIS process
cannot see the library (a Docker install whose catalogue holds the media
server's paths would lose every finding it has). So a finding is retired only
when its containing folder is right there and the file is not: the folder is the
proof that we are looking at the real library.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from core.repair_worker import RepairWorker


class _Db:
    def __init__(self, conn):
        self._conn = conn

    def _get_connection(self):
        return self._conn


class _KeepOpen(sqlite3.Connection):
    def close(self):  # noqa: A003 - the test inspects the DB afterwards
        pass


@pytest.fixture()
def worker(tmp_path):
    conn = sqlite3.connect(":memory:", factory=_KeepOpen)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL, finding_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            status TEXT NOT NULL DEFAULT 'pending',
            entity_type TEXT, entity_id TEXT, file_path TEXT,
            title TEXT NOT NULL, description TEXT,
            details_json TEXT DEFAULT '{}', user_action TEXT,
            resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_error TEXT,
            fix_claimed_at TIMESTAMP  -- ours: the fix claim
        )
    """)
    # ours: the catalogue's files are Library v2 rows
    conn.execute("CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, "
                 "path TEXT, file_state TEXT DEFAULT 'active')")
    conn.commit()
    w = RepairWorker.__new__(RepairWorker)
    w.db = _Db(conn)
    w.transfer_folder = str(tmp_path)
    w._config_manager = None
    w._bulk_fix_lock = threading.Lock()
    w.should_stop = False
    return w


def _add(worker, path, *, job_id="audio_corruption_detector",
         finding_type="corrupt_audio", status="pending"):
    cur = worker.db._conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, status, entity_type, "
        "entity_id, file_path, title) VALUES (?,?,?,'track','7',?, 'x')",
        (job_id, finding_type, status, str(path)))
    worker.db._conn.commit()
    return cur.lastrowid


def _row(worker, fid):
    return worker.db._conn.execute(
        "SELECT status, user_action FROM repair_findings WHERE id=?", (fid,)).fetchone()


def test_a_finding_whose_file_is_gone_is_retired(worker, tmp_path):
    album = tmp_path / "AC_DC" / "Back In Black"
    album.mkdir(parents=True)                       # the folder is still there
    fid = _add(worker, album / "02 - Shoot to Thrill.flac")   # the file is not

    assert worker.retire_vanished_findings("audio_corruption_detector") == 1
    assert tuple(_row(worker, fid)) == ("resolved", "obsolete")


def test_a_finding_whose_file_is_present_is_kept(worker, tmp_path):
    album = tmp_path / "AC_DC" / "Back In Black"
    album.mkdir(parents=True)
    track = album / "02 - Shoot to Thrill.flac"
    track.write_bytes(b"audio")
    fid = _add(worker, track)

    assert worker.retire_vanished_findings("audio_corruption_detector") == 0
    assert _row(worker, fid)["status"] == "pending"


def test_an_unreachable_library_retires_nothing(worker, tmp_path):
    """A Docker/NAS install stores the media server's paths. Neither the file
    nor its folder is visible here — that is not evidence the file is gone."""
    fid = _add(worker, "/music/AC_DC/Back In Black/02 - Shoot to Thrill.flac")

    assert worker.retire_vanished_findings("audio_corruption_detector") == 0
    assert _row(worker, fid)["status"] == "pending"


def test_other_jobs_are_left_alone(worker, tmp_path):
    album = tmp_path / "X" / "Y"
    album.mkdir(parents=True)
    mine = _add(worker, album / "gone.flac")
    theirs = _add(worker, album / "gone.flac", job_id="dead_file_cleaner",
                  finding_type="dead_file")

    assert worker.retire_vanished_findings("audio_corruption_detector") == 1
    assert _row(worker, mine)["status"] == "resolved"
    assert _row(worker, theirs)["status"] == "pending"


def test_resolved_and_dismissed_history_is_untouched(worker, tmp_path):
    album = tmp_path / "X" / "Y"
    album.mkdir(parents=True)
    done = _add(worker, album / "gone.flac", status="resolved")
    hidden = _add(worker, album / "gone.flac", status="dismissed")

    worker.retire_vanished_findings("audio_corruption_detector")

    assert _row(worker, done)["status"] == "resolved"
    assert _row(worker, hidden)["status"] == "dismissed"


def test_a_finding_without_a_path_is_not_a_candidate(worker):
    fid = _add(worker, "")
    assert worker.retire_vanished_findings("audio_corruption_detector") == 0
    assert _row(worker, fid)["status"] == "pending"


# ── some findings are ABOUT a path that isn't there ──────────────────────────
#
# The sweep runs after the scan that just created these, scoped to that same
# job. Two finding types would be wiped the instant they were raised:
#
#   dead_file    names the missing file of a track that still has a DB row.
#                that absence IS the finding.
#   empty_folder names a DIRECTORY, and os.path.isfile() of a directory is
#                False.
#
# Both jobs would report "N findings created" and then show an empty list.

def test_a_dead_file_finding_survives_its_own_sweep(worker, tmp_path):
    album = tmp_path / "Artist" / "Album"
    album.mkdir(parents=True)
    (album / "01 - still here.flac").write_bytes(b"audio")
    fid = _add(worker, album / "02 - gone.flac",
               job_id="dead_file_cleaner", finding_type="dead_file")

    assert worker.retire_vanished_findings("dead_file_cleaner") == 0
    assert _row(worker, fid)["status"] == "pending"


def test_an_empty_folder_finding_survives_its_own_sweep(worker, tmp_path):
    folder = tmp_path / "Artist" / "Empty Album"
    folder.mkdir(parents=True)
    fid = _add(worker, folder,
               job_id="empty_folder_cleaner", finding_type="empty_folder")

    assert worker.retire_vanished_findings("empty_folder_cleaner") == 0
    assert _row(worker, fid)["status"] == "pending"


def test_a_directory_that_really_went_away_is_still_retired(worker, tmp_path):
    """The exclusion is about the finding TYPE, not about giving directories a
    free pass: a folder finding whose folder was removed is still stale."""
    parent = tmp_path / "Artist"
    parent.mkdir()
    fid = _add(worker, parent / "Removed Album", job_id="orphan_file_detector",
               finding_type="orphan_file")

    assert worker.retire_vanished_findings("orphan_file_detector") == 1
    assert _row(worker, fid)["status"] == "resolved"


def test_the_sweep_is_scoped_to_the_job_that_just_ran(worker, tmp_path):
    """Rewritten: the original version added the other job's finding and then
    swept a THIRD job id, so it passed without ever exercising a self-sweep."""
    album = tmp_path / "X" / "Y"
    album.mkdir(parents=True)
    mine = _add(worker, album / "gone.flac", job_id="audio_corruption_detector",
                finding_type="corrupt_audio")
    theirs = _add(worker, album / "gone.flac", job_id="short_preview_track",
                  finding_type="short_preview_track")

    assert worker.retire_vanished_findings("audio_corruption_detector") == 1
    assert _row(worker, mine)["status"] == "resolved"
    assert _row(worker, theirs)["status"] == "pending"


def test_orphan_finding_is_retired_after_file_enters_catalogue(worker, tmp_path):
    track = tmp_path / "Artist" / "Album" / "01 - Song.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector",
               finding_type="orphan_file")

    assert worker.retire_tracked_orphan_findings() == 0
    worker.db._conn.execute(
        "INSERT INTO lib2_track_files (path) VALUES (?)", ("/music/Artist/Album/01 - Song.flac",))
    worker.db._conn.commit()

    assert worker.retire_tracked_orphan_findings() == 1
    assert tuple(_row(worker, fid)) == ("resolved", "already_tracked")
    assert track.exists()
    assert worker.retire_tracked_orphan_findings() == 0


@pytest.mark.parametrize("action", ["delete", "staging"])
def test_orphan_fix_never_changes_file_that_is_now_tracked(worker, tmp_path, action):
    track = tmp_path / "Artist" / "Album" / "01 - Song.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector",
               finding_type="orphan_file")
    worker.db._conn.execute(
        "INSERT INTO lib2_track_files (path) VALUES (?)", ("/music/Artist/Album/01 - Song.flac",))
    worker.db._conn.commit()

    result = worker.fix_finding(fid, fix_action=action)

    assert result["action"] == "already_tracked"
    assert track.read_bytes() == b"audio"
    assert tuple(_row(worker, fid)) == ("resolved", "already_tracked")


def test_orphan_fix_fails_closed_when_catalogue_cannot_be_read(worker, tmp_path):
    track = tmp_path / "Artist" / "Album" / "01 - Song.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector",
               finding_type="orphan_file")
    worker.db._conn.execute("DROP TABLE lib2_track_files")

    result = worker.fix_finding(fid, fix_action="delete")

    assert result["success"] is False
    assert track.read_bytes() == b"audio"
    assert _row(worker, fid)["status"] == "pending"


def test_untracked_orphan_can_still_be_moved_to_staging(worker, tmp_path):
    track = tmp_path / "Artist" / "Album" / "01 - Untracked.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector",
               finding_type="orphan_file")
    worker._resolve_path = lambda path: str(tmp_path / "Staging")

    result = worker.fix_finding(fid, fix_action="staging")

    assert result["action"] == "moved_to_staging"
    assert (tmp_path / "Staging" / track.name).read_bytes() == b"audio"
    assert not track.exists()


def test_same_filename_in_another_album_does_not_retire_or_delete_orphan(worker, tmp_path):
    track = tmp_path / "Artist" / "Album" / "01 - Intro.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector",
               finding_type="orphan_file")
    worker.db._conn.execute(
        "INSERT INTO lib2_track_files (path) VALUES (?)",
        ("/music/Other Artist/Other Album/01 - Intro.flac",),
    )
    worker.db._conn.commit()

    assert worker.retire_tracked_orphan_findings() == 0
    result = worker.fix_finding(fid, fix_action="delete")

    assert result["success"] is False
    assert result["needs_confirm"] is True
    assert result["library_paths"] == ["/music/Other Artist/Other Album/01 - Intro.flac"]
    assert track.read_bytes() == b"audio"
    assert _row(worker, fid)["status"] == "pending"


def _same_name_orphan(worker, tmp_path):
    track = tmp_path / "Artist" / "Album" / "01 - Intro.flac"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"audio")
    fid = _add(worker, track, job_id="orphan_file_detector", finding_type="orphan_file")
    worker.db._conn.execute("INSERT INTO lib2_track_files (path) VALUES (?)",
                            ("/music/Artist/Album (Deluxe)/01 - Intro.flac",))
    worker.db._conn.commit()
    return track, fid


def test_a_same_name_orphan_deletes_once_the_user_says_yes(worker, tmp_path):
    # lake (docker + navidrome): leftover transfer copies of tracks already in
    # the library. both buttons refused with no way past.
    track, fid = _same_name_orphan(worker, tmp_path)

    result = worker.fix_finding(fid, fix_action="delete_confirmed")

    assert result["action"] == "deleted_file"
    assert not track.exists()
    assert _row(worker, fid)["status"] == "resolved"


def test_a_same_name_orphan_can_be_moved_to_staging(worker, tmp_path):
    # staging keeps the file, nothing to confirm
    track, fid = _same_name_orphan(worker, tmp_path)
    worker._resolve_path = lambda path: str(tmp_path / "Staging")

    result = worker.fix_finding(fid, fix_action="staging")

    assert result["action"] == "moved_to_staging"
    assert (tmp_path / "Staging" / track.name).read_bytes() == b"audio"


def test_a_scoped_run_checks_only_its_own_files(worker, tmp_path):
    """a three-file run after an import walked every pending finding of the
    job on disk (45k for Re-tag), holding the queue for over half an hour"""
    (tmp_path / "a").mkdir()
    mine = tmp_path / "a" / "mine.flac"          # gone, in scope
    other = tmp_path / "a" / "other.flac"        # gone, not in scope
    mine_id, other_id = _add(worker, mine), _add(worker, other)
    assert worker.retire_vanished_findings(
        "audio_corruption_detector", only_paths=[str(mine)]) == 1
    status = dict(worker.db._conn.execute("SELECT id, status FROM repair_findings").fetchall())
    assert status[mine_id] == "resolved" and status[other_id] == "pending"
