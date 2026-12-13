"""Evidence-first repair of persistent legacy acquisition correlations."""

from __future__ import annotations

import json

import pytest

from core.acquisition import ensure_acquisition_schema
from core.acquisition.candidates import register_candidate
from core.acquisition.grabs import get_grab, record_grab, update_grab
from core.acquisition.reconciler import reconcile_persistent_grabs
from core.acquisition.requests import create_request, get_request, transition_request
from tests.lib2_seed import row_conn


@pytest.fixture
def conn(tmp_path):
    connection = row_conn(":memory:")
    ensure_acquisition_schema(connection)
    connection.executescript(
        """
        CREATE TABLE lib2_track_files(
            id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT, file_state TEXT
        );
        """
    )
    yield connection
    connection.close()


def _grab(conn, download_id="scheduled-1", *, updated_at=None, trigger="scheduled"):
    request, _ = create_request(
        conn,
        profile_id=1,
        scope="recording",
        entity_id=10,
        quality_profile_id=1,
        trigger=trigger,
        idempotency_key=f"{trigger}-grab:{download_id}",
        search_options={"legacy_task_id": "task-1", "lib2_track_id": 99},
    )
    transition_request(conn, request.id, "searching")
    candidate, _ = register_candidate(
        conn,
        request_id=request.id,
        source="soulseek",
        protocol="p2p",
        content_scope="recording",
        server_ref=f"ref:{download_id}",
        title="Track",
    )
    transition_request(conn, request.id, "candidates_ready")
    transition_request(conn, request.id, "grabbing")
    record_grab(
        conn,
        download_id,
        "soulseek",
        acquisition_request_id=request.id,
        release_candidate_id=candidate.id,
        context={
            "legacy_task_id": "task-1", "legacy_download_id": "transfer-1",
            "manual_pick": trigger == "manual",
        },
        status="downloading",
    )
    update_grab(
        conn, download_id, last_client_state="legacy_dispatched",
    )
    if updated_at:
        conn.execute(
            "UPDATE acquisition_grabs SET updated_at=? WHERE download_id=?",
            (updated_at, download_id),
        )
    conn.commit()
    return request


def test_dry_run_reports_terminal_runtime_evidence_without_mutating(conn, tmp_path):
    request = _grab(conn)
    final = tmp_path / "done.flac"
    final.write_bytes(b"audio")
    conn.execute(
        "INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(99,?,'active')",
        (str(final),),
    )

    report = reconcile_persistent_grabs(
        conn,
        runtime_tasks={
            "task-1": {"status": "completed", "final_file_path": str(final)},
        },
        dry_run=True,
    )

    assert report.applied == 0
    assert report.counts["runtime_completed_indexed"] == 1
    assert get_request(conn, request.id).status == "grabbing"
    assert get_grab(conn, "scheduled-1")["status"] == "downloading"


def test_apply_completes_only_when_runtime_file_is_real_and_indexed(conn, tmp_path):
    request = _grab(conn)
    final = tmp_path / "done.flac"
    final.write_bytes(b"audio")
    conn.execute("INSERT INTO lib2_track_files(id,track_id,path) VALUES(1,1,?)",
                 (str(final),))

    report = reconcile_persistent_grabs(
        conn,
        runtime_tasks={
            "task-1": {"status": "completed", "final_file_path": str(final)},
        },
        dry_run=False,
    )
    conn.commit()

    assert report.applied == 1
    assert get_request(conn, request.id).status == "completed"
    assert get_grab(conn, "scheduled-1")["status"] == "completed"
    event = conn.execute(
        "SELECT event_type, reason_code FROM acquisition_history WHERE download_id=?",
        ("scheduled-1",),
    ).fetchone()
    assert dict(event) == {
        "event_type": "grab_completed",
        "reason_code": "runtime_completed_indexed",
    }


def test_completed_but_unindexed_client_file_stays_open(conn, tmp_path):
    request = _grab(conn)
    final = tmp_path / "orphan.flac"
    final.write_bytes(b"audio")

    report = reconcile_persistent_grabs(
        conn,
        client_observations={
            "transfer-1": {"state": "Completed, Succeeded", "file_path": str(final)},
        },
        dry_run=False,
    )

    assert report.applied == 0
    assert report.counts["client_completed_unindexed"] == 1
    assert get_request(conn, request.id).status == "grabbing"


def test_quarantined_manual_pick_keeps_reviewable_state(conn):
    request = _grab(conn, "manual-1", updated_at="2020-01-01 00:00:00", trigger="manual")

    report = reconcile_persistent_grabs(
        conn,
        quarantine_entries=[{
            "id": "q-1",
            "context": {"_acquisition_grab_download_id": "manual-1"},
        }],
        dry_run=False,
        now=2_000_000_000,
        evidence_ttl_seconds=3600,
    )
    conn.commit()

    assert report.counts["quarantine_review_pending"] == 1
    assert get_request(conn, request.id).status == "grabbing"
    grab = get_grab(conn, "manual-1")
    assert grab["status"] == "downloading"
    assert grab["last_client_state"] == "quarantined"
    assert grab["context"]["quarantine_entry_id"] == "q-1"


@pytest.mark.parametrize("last_state", ["legacy_dispatched", "quarantined"])
def test_quarantined_worker_grab_fails_and_blocks_its_candidate(conn, last_state):
    """#2387 (BlakeB5061): a wishlist-worker grab whose file was quarantined
    parked at last_client_state=quarantined with action none, so the grab
    and its request stayed open for good. the second case is a grab an older
    build already parked."""
    request = _grab(conn)
    update_grab(conn, "scheduled-1", last_client_state=last_state)
    conn.commit()
    entries = [{
        "id": "q-1",
        "context": {"_acquisition_grab_download_id": "scheduled-1"},
    }]

    report = reconcile_persistent_grabs(
        conn, quarantine_entries=entries, dry_run=False)
    conn.commit()

    assert report.applied == 1
    assert report.counts["quarantine_rejected_candidate"] == 1
    assert get_request(conn, request.id).status == "failed"
    grab = get_grab(conn, "scheduled-1")
    assert grab["status"] == "failed"
    assert grab["context"]["quarantine_entry_id"] == "q-1"
    history = conn.execute(
        "SELECT reason_code FROM acquisition_history WHERE event_type='grab_failed'"
    ).fetchone()
    assert history["reason_code"] == "candidate_failure"
    assert conn.execute("SELECT COUNT(*) FROM release_blocklist").fetchone()[0] == 1

    # a closed grab is not picked up again
    again = reconcile_persistent_grabs(
        conn, quarantine_entries=entries, dry_run=False)
    assert again.observed == 0


def test_evidence_less_expiry_is_runtime_failure_without_blocklist(conn):
    request = _grab(conn, updated_at="2020-01-01 00:00:00")

    report = reconcile_persistent_grabs(
        conn,
        dry_run=False,
        now=2_000_000_000,
        evidence_ttl_seconds=3600,
    )
    conn.commit()

    assert report.counts["evidence_ttl_expired"] == 1
    assert get_request(conn, request.id).status == "failed"
    assert get_grab(conn, "scheduled-1")["status"] == "failed"
    assert conn.execute("SELECT COUNT(*) FROM release_blocklist").fetchone()[0] == 0
    history = conn.execute(
        "SELECT reason_code, payload_json FROM acquisition_history WHERE event_type='grab_failed'"
    ).fetchone()
    assert history["reason_code"] == "runtime_failure"
    assert json.loads(history["payload_json"])["failure_kind"] == "runtime"


def test_active_client_snapshot_refreshes_business_state(conn):
    request = _grab(conn)

    report = reconcile_persistent_grabs(
        conn,
        client_observations={"transfer-1": {"state": "InProgress, Downloading"}},
        dry_run=False,
    )
    conn.commit()

    assert report.counts["client_active"] == 1
    assert get_request(conn, request.id).status == "grabbing"
    assert get_grab(conn, "scheduled-1")["last_client_state"] == (
        "inprogress, downloading"
    )

    unchanged = reconcile_persistent_grabs(
        conn,
        client_observations={"transfer-1": {"state": "InProgress, Downloading"}},
        dry_run=False,
    )
    assert unchanged.applied == 0
    assert unchanged.decisions[0].action == "none"


def test_path_mapped_index_is_valid_completion_evidence(conn, tmp_path, monkeypatch):
    request = _grab(conn)
    real = tmp_path / "mapped.flac"
    real.write_bytes(b"audio")
    stored = "/media-server/Artist/mapped.flac"
    conn.execute(
        "INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(99,?,'active')",
        (stored,),
    )
    monkeypatch.setattr(
        "core.library2.paths.resolve_lib2_path",
        lambda path, config_manager=None: str(real) if path == stored else None,
    )

    report = reconcile_persistent_grabs(
        conn,
        runtime_tasks={
            "task-1": {"status": "completed", "final_file_path": stored},
        },
        dry_run=False,
    )

    assert report.applied == 1
    assert get_request(conn, request.id).status == "completed"


def test_completed_import_requires_real_indexed_processed_files(conn, tmp_path):
    request = _grab(conn)
    grab = get_grab(conn, "scheduled-1")
    missing = tmp_path / "gone.flac"
    conn.execute(
        """INSERT INTO acquisition_imports(
               id,download_id,request_id,candidate_id,status,output_path,
               expected_scope,expected_entity_id,result_json)
           VALUES('import-1','scheduled-1',?,?,'completed',?, 'recording',10,?)""",
        (
            request.id,
            grab["release_candidate_id"],
            str(tmp_path),
            json.dumps({"processed": [{"final_path": str(missing)}]}),
        ),
    )

    report = reconcile_persistent_grabs(conn, dry_run=False)

    assert report.applied == 0
    assert report.counts["acquisition_import_completed_unindexed"] == 1
    assert get_request(conn, request.id).status == "grabbing"

    missing.write_bytes(b"audio")
    conn.execute(
        "INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(99,?,'active')",
        (str(missing),),
    )
    report = reconcile_persistent_grabs(conn, dry_run=False)

    assert report.applied == 1
    assert report.counts["acquisition_import_completed_indexed"] == 1
    assert get_request(conn, request.id).status == "completed"


def test_an_unindexed_grab_is_not_name_searched_every_tick(conn, tmp_path, monkeypatch):
    """the name search reads every file row; a grab that never gets indexed
    ran it on every 15 s monitor tick. a miss is believed for a few minutes,
    and the indexed path is still found at once by its exact match"""
    from core.acquisition import reconciler

    final = tmp_path / "orphan.flac"
    final.write_bytes(b"audio")
    normalized = reconciler._normalized_path(str(final))
    searches = []
    real_execute = conn.execute

    class _Spy:
        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *args):
            if "LIKE" in sql:
                searches.append(sql)
            return real_execute(sql, *args)

    assert normalized not in reconciler._IndexedPaths(_Spy())
    assert normalized not in reconciler._IndexedPaths(_Spy())
    assert len(searches) == 1

    real_execute("INSERT INTO lib2_track_files(track_id, path) VALUES(1, ?)", (normalized,))
    conn.commit()
    assert normalized in reconciler._IndexedPaths(_Spy())



def _windows_normcase(monkeypatch):
    from core.acquisition import reconciler

    # what ntpath.normcase does: lowercase, backslashes
    monkeypatch.setattr(reconciler.os.path, "normcase",
                        lambda p: p.lower().replace("/", "\\"))


def test_a_windows_cased_path_takes_the_index_probe(conn, tmp_path, monkeypatch):
    """review 5 W2-WC-4: the exact probe used the normcased (lowercased on
    Windows) path, stored paths keep their case, so every check fell to a
    LIKE scan of every file row"""
    from core.acquisition import reconciler

    conn.execute("CREATE INDEX idx_test_files_path ON lib2_track_files(path)")
    final = tmp_path / "Artist" / "01 - Song.flac"
    final.parent.mkdir()
    final.write_bytes(b"audio")
    conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(1, ?)", (str(final),))
    for i in range(50):
        conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(?, ?)",
                     (i + 2, f"/music/other/{i}.flac"))
    _windows_normcase(monkeypatch)
    seen = []
    real_execute = conn.execute

    class _Spy:
        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *args):
            seen.append((sql, args))
            return real_execute(sql, *args)

    assert reconciler._path_is_indexed(str(final), reconciler._IndexedPaths(_Spy()))
    assert not [sql for sql, _ in seen if "LIKE" in sql]
    probe_sql, probe_args = next((sql, args) for sql, args in seen if "path IN" in sql)
    plan = " ".join(str(row[-1]) for row in real_execute(
        "EXPLAIN QUERY PLAN " + probe_sql, *probe_args).fetchall())
    assert "idx_test_files_path" in plan and "SCAN" not in plan, plan


def test_a_non_ascii_capital_name_is_found_by_the_name_search(conn, tmp_path, monkeypatch):
    """review 5 W2-WC-4: the name search used the lowercased name and LIKE
    folds ASCII only, so "maléfica.flac" never matched "MALÉFICA.flac" and an
    imported file read as unindexed"""
    from core.acquisition import reconciler

    final = tmp_path / "01 - BIONICA MALÉFICA.flac"
    final.write_bytes(b"audio")
    stored = "/media-server/$YANIC/01 - BIONICA MALÉFICA.flac"
    conn.execute("INSERT INTO lib2_track_files(track_id, path) VALUES(1, ?)", (stored,))
    monkeypatch.setattr(
        "core.library2.paths.resolve_lib2_path",
        lambda path, config_manager=None: str(final) if path == stored else None,
    )
    _windows_normcase(monkeypatch)

    assert reconciler._path_is_indexed(str(final), reconciler._IndexedPaths(conn))


def test_a_write_committed_between_its_reads_and_its_writes_does_not_fail_it(tmp_path, monkeypatch):
    """each decision read its grab and request inside a deferred SAVEPOINT
    transaction and then wrote; another writer committing in between made
    the first write fail at once with "database is locked" (a stale WAL
    snapshot does not wait on busy_timeout). The decision now takes the
    write lock before it reads."""
    import sqlite3

    import core.acquisition.reconciler as rec
    path = str(tmp_path / "acq.db")
    conn = row_conn(path)
    conn.execute("PRAGMA journal_mode=WAL")
    ensure_acquisition_schema(conn)
    conn.execute("CREATE TABLE lib2_track_files(id INTEGER PRIMARY KEY, track_id INTEGER, "
                 "path TEXT, file_state TEXT)")
    conn.execute("CREATE TABLE other_writes(v)")
    conn.commit()
    request = _grab(conn, updated_at="2020-01-01 00:00:00")
    other = sqlite3.connect(path, timeout=0)
    real_get_grab = rec.get_grab

    def get_grab_then_someone_writes(c, download_id):
        grab = real_get_grab(c, download_id)
        try:  # another thread's write lands between the reads and the writes
            other.execute("INSERT INTO other_writes VALUES (1)")
            other.commit()
        except sqlite3.OperationalError:
            other.rollback()  # the decision holds the write lock: it waits its turn
        return grab

    monkeypatch.setattr(rec, "get_grab", get_grab_then_someone_writes)
    report = reconcile_persistent_grabs(
        conn, dry_run=False, now=2_000_000_000, evidence_ttl_seconds=3600)
    conn.commit()
    assert report.applied == 1
    assert get_request(conn, request.id).status == "failed"
    other.close()
    conn.close()


def test_inside_a_callers_transaction_the_savepoint_is_kept(conn):
    """a caller that holds its own transaction keeps the old per-decision
    savepoint: nothing is committed behind its back"""
    request = _grab(conn, updated_at="2020-01-01 00:00:00")
    conn.execute("UPDATE acquisition_requests SET trigger=trigger WHERE id=?", (request.id,))
    assert conn.in_transaction
    statements = []
    conn.set_trace_callback(statements.append)
    reconcile_persistent_grabs(conn, dry_run=False, now=2_000_000_000, evidence_ttl_seconds=3600)
    conn.set_trace_callback(None)
    assert any(s.startswith("SAVEPOINT persistent_reconcile_") for s in statements)
    assert not any(s.startswith(("BEGIN IMMEDIATE", "COMMIT")) for s in statements)
    conn.rollback()
    assert get_request(conn, request.id).status == "grabbing"
