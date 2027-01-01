"""Phase 1 of the tools BIC arc — the finding/run lifecycle contract.

Four things the maintenance system got wrong, each of which showed up as a
user complaint about findings being unworkable:

1. Once a finding was resolved or dismissed, the dedup suppressed that
   problem for that entity FOREVER — a file that went dead again, art that
   got stripped again, was never reported a second time. And a pending row's
   snapshot could never be refreshed, so people acted on weeks-old details.
2. Every run recorded status 'completed', crash or not, and a process that
   died mid-scan left its row 'running' with a NULL finished_at — which the
   scheduler reads as "never run", so that job jumped the queue forever.
3. One `fix_action` string was forwarded across a mixed selection, but the
   string means different things per handler ('delete' deletes files for
   three types; for duplicates it is the id of the track to KEEP).
4. Severity 'error' — corrupt audio, the most urgent class in the system —
   was missing from the per-job severity buckets.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from core.repair_worker import DESTRUCTIVE_FINDING_TYPES, RepairWorker



@pytest.fixture(autouse=True)
def _one_shared_library(monkeypatch):
    """these tests are about one library. an earlier test on the same worker
    can leave profiles with libraries of their own in the shared test
    database, and the findings/reorganize queries then filter by library
    against tables these fixtures don't build."""
    import core.library_scope as library_scope
    monkeypatch.setattr(library_scope, "SCOPE_PARKED", True)
    library_scope.invalidate_library_scope_cache()
    yield
    library_scope.invalidate_library_scope_cache()

class _NonClosingConn(sqlite3.Connection):
    """The worker closes connections in `finally`; keep ours alive for asserts."""

    def close(self):  # noqa: A003 - matching sqlite3's API on purpose
        pass


class _Db:
    def __init__(self, conn):
        self._conn = conn

    def _get_connection(self):
        return self._conn


@pytest.fixture()
def worker():
    conn = sqlite3.connect(":memory:", factory=_NonClosingConn)
    conn.execute("""
        CREATE TABLE repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            finding_type TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'info',
            status TEXT NOT NULL DEFAULT 'pending',
            entity_type TEXT,
            entity_id TEXT,
            file_path TEXT,
            title TEXT NOT NULL,
            description TEXT,
            details_json TEXT DEFAULT '{}',
            user_action TEXT,
            resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_error TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE repair_job_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            started_at TIMESTAMP NOT NULL,
            finished_at TIMESTAMP,
            duration_seconds REAL,
            items_scanned INTEGER DEFAULT 0,
            findings_created INTEGER DEFAULT 0,
            auto_fixed INTEGER DEFAULT 0,
            errors INTEGER DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'running',
            error_text TEXT
        )
    """)
    conn.commit()
    w = RepairWorker.__new__(RepairWorker)   # no __init__: no threads, no config
    w.db = _Db(conn)
    # __init__ never ran, so the bulk-fix machinery it would have built is
    # seeded here — the guard under test lives inside that lock.
    w._bulk_fix_lock = threading.Lock()
    w._bulk_fix_thread = None
    w._bulk_fix_stop_event = threading.Event()
    w._bulk_fix_state = {}
    w.should_stop = False
    return w


def _raise(worker, **over):
    kwargs = dict(job_id='dead_file_cleaner', finding_type='dead_file',
                  severity='warning', entity_type='track', entity_id='t1',
                  file_path='/music/a.flac', title='Dead file',
                  description='gone', details={'v': 1})
    kwargs.update(over)
    return worker._create_finding(**kwargs)


def _rows(worker):
    return worker.db._conn.execute(
        "SELECT id, status, description, details_json FROM repair_findings ORDER BY id").fetchall()


# ── recurrence ───────────────────────────────────────────────────────────────

def test_first_raise_inserts_pending(worker):
    assert _raise(worker) is True
    rows = _rows(worker)
    assert len(rows) == 1 and rows[0][1] == 'pending'


def test_pending_rescan_refreshes_the_snapshot_instead_of_skipping(worker):
    _raise(worker)
    # Same problem, newer facts. The row must carry the NEW details — acting
    # on a stale snapshot was its own bug class.
    assert _raise(worker, description='still gone, now 3 days',
                  details={'v': 2}) is False
    rows = _rows(worker)
    assert len(rows) == 1, "a rescan must not duplicate the row"
    assert rows[0][2] == 'still gone, now 3 days'
    refreshed = json.loads(rows[0][3])
    assert refreshed['v'] == 2
    assert refreshed['_dedup_fingerprint']


def test_dismissed_suppresses_forever(worker):
    _raise(worker)
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()
    assert _raise(worker) is False
    assert len(_rows(worker)) == 1, "dismiss means never tell me about this again"


def test_resolved_suppresses_inside_the_grace_window(worker):
    # A fix often lands asynchronously (re-download queued, retag pending a
    # server scan), so the next sweep still sees the problem.
    _raise(worker)
    worker.db._conn.execute(
        "UPDATE repair_findings SET status = 'resolved', resolved_at = ?",
        (datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),))
    worker.db._conn.commit()
    assert _raise(worker) is False
    assert len(_rows(worker)) == 1


def test_resolved_re_raises_once_the_grace_window_passes(worker):
    _raise(worker)
    stale = (datetime.now(timezone.utc) - timedelta(days=30)).replace(tzinfo=None)
    worker.db._conn.execute(
        "UPDATE repair_findings SET status = 'resolved', resolved_at = ?",
        (stale.isoformat(),))
    worker.db._conn.commit()
    # The problem is STILL there a month after it was fixed — that is news.
    assert _raise(worker) is True
    rows = _rows(worker)
    assert [r[1] for r in rows] == ['resolved', 'pending'], "history is kept"


def test_supersede_overrides_suppression(worker):
    """The escape hatch for "the world changed" (e.g. a quality profile edit),
    replacing the raw DELETEs two jobs used to run against this table."""
    _raise(worker)
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()
    assert _raise(worker, supersede=True) is True
    assert [r[1] for r in _rows(worker)] == ['dismissed', 'pending']


def test_refresh_prefers_the_pending_row_when_an_ancestor_exists(worker):
    """After a supersede there are two rows for one entity; a later rescan
    must refresh the LIVE one, not re-read the buried ancestor."""
    _raise(worker)
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()
    _raise(worker, supersede=True)
    assert _raise(worker, description='third pass') is False
    rows = _rows(worker)
    assert len(rows) == 2
    assert rows[1][1] == 'pending' and rows[1][2] == 'third pass'


# ── run status ───────────────────────────────────────────────────────────────

class _Result:
    scanned = 5
    findings_created = 2
    auto_fixed = 0
    errors = 1


def test_run_status_records_the_truth_and_the_reason(worker):
    run_id = worker._record_job_start('dead_file_cleaner')
    worker._record_job_finish(run_id, 'dead_file_cleaner', _Result(), 1.5,
                              status='failed', error_text='RuntimeError: boom')
    row = worker.db._conn.execute(
        "SELECT status, error_text, errors FROM repair_job_runs WHERE id = ?",
        (run_id,)).fetchone()
    assert row[0] == 'failed'
    assert row[1] == 'RuntimeError: boom'
    assert row[2] == 1


def test_completed_is_still_the_default(worker):
    run_id = worker._record_job_start('dead_file_cleaner')
    worker._record_job_finish(run_id, 'dead_file_cleaner', _Result(), 1.0)
    row = worker.db._conn.execute(
        "SELECT status, error_text FROM repair_job_runs WHERE id = ?", (run_id,)).fetchone()
    assert row == ('completed', None)


def test_interrupted_runs_heal_on_boot(worker):
    """A row left 'running' with NULL finished_at reads as "never run" to the
    scheduler, so that job jumps the queue on every poll, forever."""
    worker._record_job_start('dead_file_cleaner')
    assert worker._heal_stuck_runs() == 1
    row = worker.db._conn.execute(
        "SELECT status, finished_at, error_text FROM repair_job_runs").fetchone()
    assert row[0] == 'failed'
    assert row[1] is not None, "finished_at must be set or staleness stays infinite"
    assert 'Interrupted' in row[2]
    # Idempotent: a second boot has nothing left to heal.
    assert worker._heal_stuck_runs() == 0


# ── severity + counts ────────────────────────────────────────────────────────

def test_error_severity_is_counted_per_job(worker):
    _raise(worker, job_id='audio_corruption_detector', finding_type='corrupt_audio',
           severity='error', entity_id='t9', file_path='/music/bad.flac')
    _raise(worker, entity_id='t2', file_path='/music/b.flac', severity='warning')
    worker._jobs = {}      # get_findings_counts resolves display names from this
    worker._ensure_jobs_loaded = lambda: None

    counts = worker.get_findings_counts()
    corruption = counts['by_job']['audio_corruption_detector']
    assert corruption['error'] == 1, "corrupt audio was invisible to severity totals"
    assert counts['by_job']['dead_file_cleaner']['warning'] == 1
    assert counts['pending'] == 2


def test_findings_can_be_filtered_to_one_type(worker):
    _raise(worker)
    _raise(worker, finding_type='missing_lyrics', job_id='missing_lyrics',
           entity_id='t2', file_path='/music/b.flac')
    only = worker.get_findings(finding_type='missing_lyrics')
    assert only['total'] == 1
    assert only['items'][0]['finding_type'] == 'missing_lyrics'
    assert 'last_error' in only['items'][0], "the failure reason rides the payload"


def test_search_reaches_group_members_in_details(worker):
    """a duplicate group is titled after ONE member - the other copies live
    only in details_json. searching for one of THOSE used to come back
    empty (kvkarlsson, aug 25: 'butterfly' found nothing while the pair sat
    inside a finding titled after a different track)."""
    _raise(worker, finding_type='duplicate_tracks', job_id='duplicate_detector',
           title='Duplicate: Some Other Song by Double Duo',
           file_path='/music/Some Other Song.flac',
           details={'tracks': [
               {'title': 'Some Other Song', 'file_path': '/music/Some Other Song.flac'},
               {'title': 'A Butterfly, Bee, Mantis, And Grasshopper',
                'file_path': '/music/01 A Butterfly.ogg'},
           ]})
    hit = worker.get_findings(q='butterfly')
    assert hit['total'] == 1
    miss = worker.get_findings(q='grasshopper prescription')
    assert miss['total'] == 0


# ── bulk safety ──────────────────────────────────────────────────────────────

def test_bulk_refuses_an_action_that_would_span_types(worker):
    """'delete' deletes files for orphan/quality/acoustid findings, but names
    the track to KEEP for duplicates. One string across a mixed selection is
    how a user answering about orphans silently deleted other audio."""
    _raise(worker, job_id='orphan_file_detector', finding_type='orphan_file',
           entity_id=None, file_path='/transfer/loose.mp3')
    _raise(worker, job_id='duplicate_detector', finding_type='duplicate_tracks',
           entity_id='t5', file_path='/music/dupe.flac')

    result = worker.start_bulk_fix(fix_action='delete')
    assert result['started'] is False
    assert result['invalid'] is True
    assert 'different' in result['error']


def test_bulk_allows_an_action_a_job_scope_already_narrows_to_one_type(worker):
    """The per-job Fix All prompts (orphan/dead/acoustid/quality) send an
    action scoped by JOB, and those jobs emit a single type — rejecting them
    would break a working flow while catching nothing real."""
    _raise(worker, job_id='orphan_file_detector', finding_type='orphan_file',
           entity_id=None, file_path='/transfer/loose.mp3')
    _raise(worker, job_id='missing_lyrics', finding_type='missing_lyrics',
           entity_id='t7', file_path='/music/c.flac')

    started = worker.start_bulk_fix(job_id='orphan_file_detector', fix_action='staging')
    assert started.get('invalid') is not True, started
    worker._bulk_fix_stop_event.set()   # do not let the thread do real work


def test_safe_only_excludes_every_destructive_type(worker):
    _raise(worker)                                   # dead_file — destructive
    _raise(worker, job_id='orphan_file_detector', finding_type='orphan_file',
           entity_id=None, file_path='/transfer/loose.mp3')   # destructive
    _raise(worker, job_id='missing_lyrics', finding_type='missing_lyrics',
           entity_id='t7', file_path='/music/c.flac')         # safe

    safe = worker._pending_fixable_ids(safe_only=True)
    everything = worker._pending_fixable_ids()
    assert len(everything) == 3
    assert len(safe) == 1, "only the non-destructive finding may be swept up"
    types = {worker.db._conn.execute(
        "SELECT finding_type FROM repair_findings WHERE id = ?", (i,)).fetchone()[0]
        for i in safe}
    assert types.isdisjoint(DESTRUCTIVE_FINDING_TYPES)
    assert 'missing_lyrics' in types


def test_a_failed_fix_keeps_its_reason_on_the_row(worker):
    _raise(worker)
    fid = _rows(worker)[0][0]
    worker._set_finding_error(fid, 'source unreachable')
    assert worker.get_findings()['items'][0]['last_error'] == 'source unreachable'
    worker._set_finding_error(fid, None)
    assert worker.get_findings()['items'][0]['last_error'] is None


# ── the type catalog ─────────────────────────────────────────────────────────

def test_catalog_covers_every_handler_and_flags_the_dead_ends(worker):
    catalog = {row['type']: row for row in worker.get_finding_type_catalog()}
    handlers = worker._fix_handlers()

    for slug in handlers:
        assert catalog[slug]['fixable'] is True
        assert catalog[slug]['verb'], f"{slug} is fixable but has no button label"

    # Emitted by real jobs, but no handler exists — the UI must not offer a
    # button that can only fail.
    for dead_end in ('album_needs_enrichment',):
        assert catalog[dead_end]['fixable'] is False
        assert catalog[dead_end]['verb'] is None

    assert catalog['orphan_file']['destructive'] is True
    assert catalog['missing_lyrics']['destructive'] is False

    # Corrupt files are quarantined, so their confirmation must not claim the
    # generic "cannot be undone"; types without their own wording send none.
    assert 'deleted-files folder' in catalog['corrupt_audio']['confirm']
    assert 'confirm' not in catalog['orphan_file']


def test_catalog_reports_which_jobs_emitted_a_type(worker):
    _raise(worker)
    catalog = {row['type']: row for row in worker.get_finding_type_catalog()}
    assert catalog['dead_file']['job_ids'] == ['dead_file_cleaner']

# ── degrading when a late column has not arrived ─────────────────────────────

def test_findings_still_load_on_a_database_without_last_error(worker):
    """A column added after the table shipped can be missing on a DB the
    migration has not reached. get_findings wraps everything in a handler that
    returns an EMPTY page on any raise — so naming the column blindly would
    tell the user their library is spotless. It must degrade, not lie."""
    _raise(worker)
    conn = worker.db._conn
    conn.execute("ALTER TABLE repair_findings RENAME TO rf_old")
    conn.execute("""
        CREATE TABLE repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
            finding_type TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'info',
            status TEXT NOT NULL DEFAULT 'pending', entity_type TEXT, entity_id TEXT,
            file_path TEXT, title TEXT NOT NULL, description TEXT,
            details_json TEXT DEFAULT '{}', user_action TEXT, resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)
    """)
    conn.execute("""
        INSERT INTO repair_findings (id, job_id, finding_type, severity, status,
            entity_type, entity_id, file_path, title, description, details_json,
            user_action, resolved_at, created_at, updated_at)
        SELECT id, job_id, finding_type, severity, status, entity_type, entity_id,
            file_path, title, description, details_json, user_action, resolved_at,
            created_at, updated_at FROM rf_old
    """)
    conn.commit()

    page = worker.get_findings()
    assert page['total'] == 1, 'the page must survive the missing column'
    assert page['items'][0]['last_error'] is None


def test_a_run_still_records_its_finish_without_error_text(worker):
    """Same rule for runs: losing the finish record would leave the row
    'running' forever, which is the exact bug this arc fixes."""
    conn = worker.db._conn
    conn.execute("DROP TABLE repair_job_runs")
    conn.execute("""
        CREATE TABLE repair_job_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
            started_at TIMESTAMP NOT NULL, finished_at TIMESTAMP,
            duration_seconds REAL, items_scanned INTEGER DEFAULT 0,
            findings_created INTEGER DEFAULT 0, auto_fixed INTEGER DEFAULT 0,
            errors INTEGER DEFAULT 0, status TEXT NOT NULL DEFAULT 'running')
    """)
    conn.commit()

    run_id = worker._record_job_start('dead_file_cleaner')
    worker._record_job_finish(run_id, 'dead_file_cleaner', _Result(), 2.0,
                              status='failed', error_text='boom')
    row = conn.execute(
        'SELECT status, finished_at FROM repair_job_runs WHERE id = ?', (run_id,)).fetchone()
    assert row[0] == 'failed' and row[1] is not None

# ── phase 2: grouping, sort/search, reopen, per-type progress ────────────────

def test_groups_fold_the_list_to_one_row_per_type(worker):
    """The unit of decision is the TYPE, not the instance — grouping is what
    turns 'thousands of findings' into a handful of choices."""
    _raise(worker)                                                     # dead_file, warning
    _raise(worker, entity_id='t2', file_path='/music/b.flac')          # dead_file again
    _raise(worker, job_id='missing_lyrics', finding_type='missing_lyrics',
           severity='info', entity_id='t3', file_path='/music/c.flac')
    _raise(worker, job_id='audio_corruption_detector', finding_type='corrupt_audio',
           severity='error', entity_id='t4', file_path='/music/bad.flac')

    groups = {g['finding_type']: g for g in worker.get_finding_groups()}
    assert groups['dead_file']['pending'] == 2
    assert groups['dead_file']['job_ids'] == ['dead_file_cleaner']
    assert groups['corrupt_audio']['severity_max'] == 'error'
    # Worst first: an error group outranks a warning group outranks info.
    order = [g['finding_type'] for g in worker.get_finding_groups()]
    assert order[0] == 'corrupt_audio'
    assert order.index('dead_file') < order.index('missing_lyrics')


def test_a_group_severity_follows_its_PENDING_rows_only(worker):
    """Clearing the error must not leave the group flagged red forever."""
    _raise(worker, job_id='audio_corruption_detector', finding_type='corrupt_audio',
           severity='error', entity_id='t4', file_path='/music/bad.flac')
    _raise(worker, job_id='audio_corruption_detector', finding_type='corrupt_audio',
           severity='info', entity_id='t5', file_path='/music/meh.flac')
    worker.db._conn.execute(
        "UPDATE repair_findings SET status = 'resolved' WHERE severity = 'error'")
    worker.db._conn.commit()

    group = {g['finding_type']: g for g in worker.get_finding_groups()}['corrupt_audio']
    assert group['severity_max'] == 'info'
    assert group['pending'] == 1 and group['resolved'] == 1


def test_sort_and_search_narrow_a_big_list(worker):
    _raise(worker, title='Alpha', file_path='/music/alpha.flac', entity_id='t1')
    _raise(worker, title='Beta', file_path='/music/beta.flac', entity_id='t2',
           severity='error')

    by_severity = worker.get_findings(sort='severity')['items']
    assert by_severity[0]['title'] == 'Beta', 'errors triage first'

    found = worker.get_findings(q='alpha')
    assert found['total'] == 1 and found['items'][0]['title'] == 'Alpha'
    # Path matches too — people search by folder as often as by title.
    assert worker.get_findings(q='beta.flac')['total'] == 1


def test_an_unknown_sort_falls_back_instead_of_reaching_sql(worker):
    _raise(worker)
    assert worker.get_findings(sort='; DROP TABLE repair_findings--')['total'] == 1


def test_reopen_revives_a_dismissed_finding(worker):
    _raise(worker)
    fid = _rows(worker)[0][0]
    worker.db._conn.execute(
        "UPDATE repair_findings SET status = 'dismissed', resolved_at = CURRENT_TIMESTAMP")
    worker.db._conn.commit()

    assert worker.reopen_finding(fid) is True
    row = worker.db._conn.execute(
        'SELECT status, resolved_at FROM repair_findings WHERE id = ?', (fid,)).fetchone()
    assert row[0] == 'pending'
    assert row[1] is None, 'a stale resolved_at would let the grace re-suppress it'
    # Nothing to reopen on a row that is already pending.
    assert worker.reopen_finding(fid) is False


def test_bulk_progress_tallies_per_type(worker):
    _raise(worker, job_id='missing_lyrics', finding_type='missing_lyrics',
           entity_id='t7', file_path='/music/c.flac')
    _raise(worker, job_id='missing_cover_art', finding_type='missing_cover_art',
           entity_id='t8', file_path='/music/d.flac')
    ids = [r[0] for r in _rows(worker)]

    worker._bulk_fix_state = {'running': True, 'total': len(ids), 'done': 0,
                             'fixed': 0, 'failed': 0, 'stopped': False,
                             'errors': [], 'error': None, 'per_type': {}}
    worker._bulk_fix_stop_event = type('E', (), {'is_set': lambda self: False})()
    worker.should_stop = False
    worker.fix_finding = lambda fid, fix_action=None, **kwargs: {'success': fid == ids[0]}

    worker._run_bulk_fix(ids)
    per_type = worker._bulk_fix_state['per_type']
    assert per_type['missing_lyrics'] == {'fixed': 1, 'failed': 0}
    assert per_type['missing_cover_art'] == {'fixed': 0, 'failed': 1}


# ── a dismissal survives a tag write, not a new file ──────────────────────────

def _file_finding(worker, path, **over):
    return _raise(worker, file_path=str(path), entity_type='file', entity_id=None, **over)


def test_a_dismissal_survives_an_in_place_tag_write(worker, tmp_path):
    """the fingerprint stamped the file's size and mtime, so ReplayGain, lyrics
    or BPM writing a tag brought every dismissed finding on that file back."""
    song = tmp_path / "song.flac"
    song.write_bytes(b"fLaC" + b"\0" * 64)
    _file_finding(worker, song)
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()
    with open(song, "r+b") as handle:  # a tag write: same file, new bytes
        handle.seek(10)
        handle.write(b"REPLAYGAIN")
    os.utime(song, ns=(1, 2))
    assert _file_finding(worker, song) is False
    assert [r[1] for r in _rows(worker)] == ['dismissed']


def test_a_replaced_file_may_surface_again(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"old")
    _file_finding(worker, song)
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()
    replacement = tmp_path / "new.flac"
    replacement.write_bytes(b"a new download")
    keep = tmp_path / "keep.flac"  # hold the old inode so it can't be reused
    os.link(song, keep)
    os.replace(replacement, song)
    assert _file_finding(worker, song) is True


def test_a_dismissal_fingerprinted_the_old_way_still_holds(worker, tmp_path):
    import hashlib
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _file_finding(worker, song)
    stat = os.stat(song)
    details = json.loads(_rows(worker)[0][3])
    payload = {k: v for k, v in details.items() if not k.startswith('_')}
    payload["_file_stat"] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    old = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'),
                                    default=str).encode()).hexdigest()
    details["_dedup_fingerprint"] = old
    worker.db._conn.execute("UPDATE repair_findings SET status='dismissed', details_json=?",
                            (json.dumps(details),))
    worker.db._conn.commit()
    assert _file_finding(worker, song) is False


def _stored_with_device(worker, song, dev, status):
    """a row as the code before #2677 stored it: the inode plus a device number"""
    import hashlib
    details = json.loads(_rows(worker)[-1][3])
    payload = {k: v for k, v in details.items() if not k.startswith('_')}
    identity = {"ino": os.stat(song).st_ino, "dev": dev}
    payload["_file_stat"] = identity
    details["_dedup_fingerprint"] = hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
    details["_file_identity"] = identity
    worker.db._conn.execute("UPDATE repair_findings SET status=?, details_json=? WHERE id=?",
                            (status, json.dumps(details), _rows(worker)[-1][0]))
    worker.db._conn.commit()


def test_a_dismissal_survives_a_remount_that_changes_the_device_number(worker, tmp_path):
    """#2677: zfs gives a dataset a new device number on every mount, and the
    fingerprint carried it, so 583 dismissals came back after one reboot"""
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _file_finding(worker, song)
    _stored_with_device(worker, song, dev=46, status='dismissed')  # mounted as 46 then
    assert _file_finding(worker, song) is False                      # a different device now
    assert [r[1] for r in _rows(worker)] == ['dismissed']
    assert json.loads(_rows(worker)[0][3])["_file_identity"]["dev"] == 46  # the dismissal is kept as it was


def test_a_finding_a_remount_already_brought_back_returns_to_dismissed(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _file_finding(worker, song)
    _stored_with_device(worker, song, dev=46, status='dismissed')
    worker.db._conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, severity, status, entity_type,"
        " entity_id, file_path, title, description, details_json)"
        " SELECT job_id, finding_type, severity, 'pending', entity_type, entity_id, file_path,"
        " title, description, details_json FROM repair_findings")
    worker.db._conn.commit()
    _stored_with_device(worker, song, dev=50, status='pending')  # refiled after the remount
    assert _file_finding(worker, song) is False
    assert [r[1] for r in _rows(worker)] == ['dismissed', 'dismissed']


def test_new_rows_leave_the_device_number_out(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _file_finding(worker, song)
    assert json.loads(_rows(worker)[0][3])["_file_identity"] == {"ino": os.stat(song).st_ino}


def test_a_replaced_file_beside_a_remount_era_dismissal_still_surfaces(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"old")
    _file_finding(worker, song)
    _stored_with_device(worker, song, dev=46, status='dismissed')
    keep = tmp_path / "keep.flac"
    os.link(song, keep)
    replacement = tmp_path / "new.flac"
    replacement.write_bytes(b"a new download")
    os.replace(replacement, song)
    assert _file_finding(worker, song) is True


# --- #2005: the unreachable-library question, through the real fix path ------

def _ask_unreachable(worker):
    assert worker._create_finding(
        job_id='dead_file_cleaner', finding_type='library_unreachable', severity='warning',
        entity_type='library', entity_id='unreachable', file_path=None,
        title="30 of 30 files can't be reached", description='x',
        details={'outage': {'unreachable': 30, 'checked': 30}}) is True
    return worker.db._get_connection().execute(
        "SELECT id FROM repair_findings WHERE finding_type='library_unreachable'").fetchone()[0]


def test_the_unreachable_question_is_asked_once_and_closed_by_a_run_that_saw_the_library(worker):
    finding_id = _ask_unreachable(worker)
    # a second stopped run with other counts refreshes the same row
    assert worker._create_finding(
        job_id='dead_file_cleaner', finding_type='library_unreachable', severity='warning',
        entity_type='library', entity_id='unreachable', file_path=None,
        title="31 of 31 files can't be reached", description='x',
        details={'outage': {'unreachable': 31, 'checked': 31}}) is False
    conn = worker.db._get_connection()
    assert conn.execute("SELECT COUNT(*) FROM repair_findings").fetchone()[0] == 1
    assert worker.retire_unreachable_finding() == 1
    assert conn.execute("SELECT status, user_action FROM repair_findings WHERE id=?",
                        (finding_id,)).fetchone() == ('resolved', 'obsolete')


# ── #2853: an AcoustID mismatch is the file and the expected track ──────────

def _acoustid(worker, song, track='t1', **answer):
    details = {'expected_title': 'Song', 'expected_artist': 'Band',
               'acoustid_title': 'Other', 'acoustid_artist': 'Someone',
               'fingerprint_score': 0.93, 'title_similarity': 0.2,
               'artist_similarity': 0.1, 'candidates': ['Other - Someone'],
               'ambiguous': False}
    details.update(answer)
    return _raise(worker, job_id='acoustid_scanner', finding_type='acoustid_mismatch',
                  entity_type='track', entity_id=track, file_path=str(song),
                  details=details)


def _dismiss_all(worker):
    worker.db._conn.execute("UPDATE repair_findings SET status = 'dismissed'")
    worker.db._conn.commit()


def test_a_dismissed_acoustid_mismatch_stays_dismissed_when_acoustid_answers_differently(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    assert _acoustid(worker, song) is True
    _dismiss_all(worker)
    # the next scans: a new score, a different top candidate, new similarities
    assert _acoustid(worker, song, fingerprint_score=0.88, title_similarity=0.31) is False
    assert _acoustid(worker, song, acoustid_title='Third', acoustid_artist='Else',
                     candidates=['Third - Else', 'Other - Someone'], ambiguous=True) is False
    assert [r[1] for r in _rows(worker)] == ['dismissed']


def test_a_dismissal_made_under_the_old_fingerprint_holds_for_acoustid(worker, tmp_path):
    """rows dismissed before #2853 carry the full-details fingerprint"""
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _acoustid(worker, song)
    details = json.loads(_rows(worker)[0][3])
    details["_dedup_fingerprint"] = "0" * 64
    worker.db._conn.execute("UPDATE repair_findings SET status='dismissed', details_json=?",
                            (json.dumps(details),))
    worker.db._conn.commit()
    assert _acoustid(worker, song, fingerprint_score=0.81) is False


def test_an_acoustid_mismatch_comes_back_for_a_replaced_file_or_another_expected_track(worker, tmp_path):
    song = tmp_path / "song.flac"
    song.write_bytes(b"audio")
    _acoustid(worker, song)
    _dismiss_all(worker)
    # the same path now expected to be a different track
    assert _acoustid(worker, song, track='t2') is True
    _dismiss_all(worker)
    # a new download replaced the file
    keep = tmp_path / "keep.flac"  # hold the old inode so it can't be reused
    os.link(song, keep)
    replacement = tmp_path / "new.flac"
    replacement.write_bytes(b"new audio")
    os.replace(replacement, song)
    assert _acoustid(worker, song, track='t2') is True


def test_a_review_closed_as_out_of_date_is_filed_again_at_once(worker):
    """#3038: closed as obsolete is not fixed. it waited out the 7 days a
    fixed one waits, with the problem still there"""
    file = lambda: worker._create_finding(  # noqa: E731
        'album_edition_review', 'album_edition_review', 'info', 'album', 'lib2:1', None, 'T', 'D', {'a': 1})
    assert file() is True
    conn = worker.db._get_connection()
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
    conn.execute("UPDATE repair_findings SET status='resolved', user_action='obsolete', resolved_at=?", (now,))
    assert file() is True
    conn.execute("UPDATE repair_findings SET status='resolved', user_action='pinned', resolved_at=?", (now,))
    assert file() is False


# ── closed because the file reads right now (#3214) ─────────────────────────

def _tag_check_row(worker, action):
    worker.db._conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, status, entity_type, entity_id, file_path, title,"
        " details_json, user_action, resolved_at) VALUES ('library_retag', 'library_retag', 'resolved', 'track',"
        " 'lib2:9', '/music/Enemy.flac', 'Metadata issues', ?, ?, CURRENT_TIMESTAMP)",
        (json.dumps({'validation': {'checks': {'artist': 'mismatch'}}}), action))
    worker.db._conn.commit()


def _another_difference(worker):
    return _raise(worker, job_id='library_retag', finding_type='library_retag', entity_id='lib2:9',
                  file_path='/music/Enemy.flac', title='Tags out of date',
                  details={'track_id': 9, 'diff': [{'field': 'ISRC', 'file_key': 'isrc', 'file_value': '',
                                                    'db_value': 'USUM72120989', 'changed': True}]})


def test_what_is_found_after_the_first_problem_was_settled_is_new(worker):
    """"artist: mismatch" was fixed and the file read again. the blank isrc seen
    in the same run was held back for a week as if it were the same problem"""
    _tag_check_row(worker, 'validated')
    assert _another_difference(worker) is True
    assert [r[1] for r in _rows(worker)] == ['resolved', 'pending']


def test_a_fix_still_on_its_way_holds_it_back_as_before(worker):
    _tag_check_row(worker, 'retagged')
    assert _another_difference(worker) is False
    assert [r[1] for r in _rows(worker)] == ['resolved']
