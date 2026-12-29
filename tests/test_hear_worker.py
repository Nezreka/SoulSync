"""the Hear fingerprint scan: state machine, node client, defaults.

the scan's promises, pinned: a song is done only when the node took its
blob; a replaced file refingerprints; an untouched one does not; a
failed song retries under the analysis family's rules; compute is on
by default only when a node is configured. the node client speaks the
contract's shapes (digest required on ingest, the five /local/hear
calls) over the playlist catalog's never-raises transport.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from contextlib import contextmanager

import pytest

from core.hear import client, store, worker as hear_worker

DDL = """
CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, title TEXT, primary_artist_id INTEGER);
CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, title TEXT, musicbrainz_id TEXT,
                          duration_ms INTEGER, track_artist TEXT, album_id INTEGER);
CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
                               tags_json TEXT, added_at REAL, is_primary INTEGER DEFAULT 1,
                               import_status TEXT DEFAULT 'imported', file_state TEXT DEFAULT 'active');
"""


class FakeDB:
    def __init__(self, path):
        self.db_path = str(path)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(DDL)
        conn.execute("INSERT INTO lib2_artists VALUES (1, 'The Artist')")
        conn.execute("INSERT INTO lib2_albums VALUES (1, 'The Album', 1)")
        conn.commit()
        conn.close()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def add_track(self, track_id=1, file_id=1, path="/music/song.flac", mbid="mbid-1"):
        with self._get_connection() as conn:
            conn.execute("INSERT INTO lib2_tracks VALUES (?, 'The Song', ?, 200000, NULL, 1)",
                         (track_id, mbid))
            conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (?, ?, ?)",
                         (file_id, track_id, path))
            conn.commit()


class FakeConfig:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


NODE = {"metasync.node_url": "http://localhost:8790", "metasync.local_api_key": "mn_local_x"}


@pytest.fixture()
def db(tmp_path):
    return FakeDB(tmp_path / "hear.db")


def _worker(db, cfg, ingest, **kw):
    return hear_worker.HearFingerprintWorker(
        db, cfg,
        extract=lambda path: (b"BLOB:" + path.encode(), 123),
        ingest=ingest,
        resolve=lambda stored: stored,
        gate=lambda: None,
        preflight=kw.pop("preflight", lambda cfg: (True, {})),
        **kw,
    )


def _ok_ingest(calls):
    def ingest(**kw):
        calls.append(kw)
        return True, {}
    return ingest


def test_step_fingerprints_and_records_state_only_on_node_success(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True
    assert len(calls) == 1
    kw = calls[0]
    assert kw["track_id"] == 1 and kw["recording_mbid"] == "mbid-1"
    assert kw["title"] == "The Song" and kw["artist"] == "The Artist" and kw["album"] == "The Album"
    assert kw["duration_s"] == 200.0 and kw["blob"] == b"BLOB:/music/song.flac"
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert st["file_id"] == 1 and st["format_version"] == 1 and st["landmarks"] == 123
    assert st["error"] is None
    assert st["blob_digest"] == hashlib.sha256(b"BLOB:/music/song.flac").hexdigest()
    # an untouched song is not picked again
    assert w.step() is False and w.waiting == "all caught up"
    assert len(calls) == 1


def test_per_file_refusal_records_a_failure_not_a_done(db):
    db.add_track()
    w = _worker(db, FakeConfig(NODE), lambda **kw: (False, {"error": "blob_too_large"}))
    store.ensure_tables(db)
    assert w.step() is True
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert st["error"] and "blob_too_large" in st["error"]
    assert st["format_version"] == 0 and st["attempts"] == 1


def test_systemic_ingest_failure_stamps_nothing_and_rests(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), lambda **kw: calls.append(kw) or (False, {"error": "node_unreachable"}))
    store.ensure_tables(db)
    assert w.step() is False                      # the job rests, it does not burn the song
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None   # no attempt stamped, no error recorded
    assert w.step() is False and len(calls) == 1  # still resting: the node is not re-asked per song


def test_preflight_failure_rests_before_any_song_is_touched(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls),
                preflight=lambda cfg: (False, {"error": "node_unreachable"}))
    store.ensure_tables(db)
    assert w.step() is False
    assert calls == []
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None


def _replace_file(db, conn_file_id=2):
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE id = 1")
        conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (?, 1, '/music/song-v2.flac')",
                     (conn_file_id,))
        conn.commit()


def test_failed_reingest_of_a_replaced_file_removes_the_old_blob(db):
    db.add_track()
    calls, removed = [], []
    state = {"fail": False}

    def ingest(**kw):
        calls.append(kw)
        return (False, {"error": "blob_too_large"}) if state["fail"] else (True, {})

    w = _worker(db, FakeConfig(NODE), ingest,
                remove=lambda cfg, *, track_id: removed.append(track_id) or (True, {}))
    store.ensure_tables(db)
    assert w.step() is True
    _replace_file(db)
    state["fail"] = True
    assert w.step() is True
    assert removed == [1]   # the node stops answering with the old file's identity
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert st["error"] and st["attempts"] == 1   # the retry bookkeeping stays


def test_systemic_failure_on_reingest_removes_nothing(db):
    db.add_track()
    removed = []
    state = {"fail": False}

    def ingest(**kw):
        return (False, {"error": "node_unreachable"}) if state["fail"] else (True, {})

    w = _worker(db, FakeConfig(NODE), ingest,
                remove=lambda cfg, *, track_id: removed.append(track_id) or (True, {}))
    store.ensure_tables(db)
    assert w.step() is True
    _replace_file(db)
    state["fail"] = True
    assert w.step() is False                     # resting, not stamping
    assert removed == []                         # and nothing is taken off the node mid-outage
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert st["file_id"] == 1 and st["error"] is None   # the done row is untouched


def test_too_long_track_is_skipped_not_retried_forever(db):
    db.add_track()
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET duration_ms = 4000000 WHERE id = 1")
        conn.commit()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True and calls == []      # never decoded, never sent
    with db._get_connection() as conn:
        st = store.state_for(conn, 1)
    assert "fingerprint cap" in st["error"] and st["attempts"] >= 3
    assert w.step() is False                     # and not picked again


def test_replaced_file_refingerprints(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'deleted' WHERE id = 1")
        conn.execute("INSERT INTO lib2_track_files (id, track_id, path) VALUES (2, 1, '/music/song-v2.flac')")
        conn.commit()
    assert w.step() is True
    assert calls[-1]["blob"] == b"BLOB:/music/song-v2.flac"
    with db._get_connection() as conn:
        assert store.state_for(conn, 1)["file_id"] == 2


def test_no_node_configured_waits_and_does_nothing(db):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig({}), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is False
    assert "MetaSync" in (w.waiting or "")
    assert calls == []


def test_compute_default_is_on_only_with_a_node():
    assert hear_worker.compute_default(FakeConfig(NODE)) is True
    assert hear_worker.compute_default(FakeConfig({})) is False
    assert _worker_enabled(FakeConfig(NODE)) is True
    assert _worker_enabled(FakeConfig({})) is False
    assert _worker_enabled(FakeConfig(NODE | {"hear.compute_enabled": False})) is False
    assert _worker_enabled(FakeConfig({"hear.compute_enabled": True})) is True


def _worker_enabled(cfg):
    return hear_worker.HearFingerprintWorker(None, cfg).enabled()


def test_status_counts_done_failed_total(db):
    db.add_track()
    db.add_track(track_id=2, file_id=2, path="/music/two.flac")
    w = _worker(db, FakeConfig(NODE), _ok_ingest([]))
    store.ensure_tables(db)
    assert w.step() is True
    st = w.status()
    assert st["done"] == 1 and st["total"] == 2 and st["left"] == 1 and st["failed"] == 0
    assert st["enabled"] is True


def test_remove_track_forgets_state_and_tells_the_node(db, monkeypatch):
    db.add_track()
    calls = []
    w = _worker(db, FakeConfig(NODE), _ok_ingest(calls))
    store.ensure_tables(db)
    assert w.step() is True
    removed = []
    monkeypatch.setattr(hear_worker.hear_client, "remove",
                        lambda cfg, *, track_id: removed.append(track_id) or (True, {}))
    hear_worker.remove_track(db, FakeConfig(NODE), 1)
    assert removed == [1]
    with db._get_connection() as conn:
        assert store.state_for(conn, 1) is None


# ── the node client ──────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


@pytest.fixture()
def calls(monkeypatch):
    seen = []

    def fake_request(method, url, headers=None, timeout=None, **kw):
        seen.append({"method": method, "url": url, "headers": headers, "kw": kw})
        return _Resp(200, {"ok": True})

    monkeypatch.setattr("core.player.playlist_catalog.requests.request", fake_request)
    return seen


def test_client_ingest_sends_the_contract_shape(calls):
    ok, _ = client.ingest(FakeConfig(NODE), track_id=7, recording_mbid=None, title="T",
                           artist="A", album=None, duration_s=12.5, blob=b"\x01\x02")
    assert ok is True
    call = calls[0]
    assert call["method"] == "POST" and call["url"] == "http://localhost:8790/local/hear/ingest"
    assert call["headers"]["Authorization"] == "Bearer mn_local_x"
    body = call["kw"]["json"]
    assert body["track_id"] == 7 and body["format_version"] == 1
    assert body["recording_mbid"] is None and body["duration_s"] == 12.5
    assert base64.b64decode(body["blob_b64"]) == b"\x01\x02"
    assert body["blob_digest"] == hashlib.sha256(b"\x01\x02").hexdigest()


def test_client_other_calls_hit_the_contract_paths(calls):
    cfg = FakeConfig(NODE)
    assert client.remove(cfg, track_id=3)[0] is True
    assert client.node_status(cfg)[0] is True
    assert client.node_config(cfg, answering_enabled=True)[0] is True
    assert client.identify(cfg, blob=b"q", duration_s=5.0, network=True)[0] is True
    urls = [(c["method"], c["url"]) for c in calls]
    assert urls == [
        ("POST", "http://localhost:8790/local/hear/remove"),
        ("GET", "http://localhost:8790/local/hear/status"),
        ("POST", "http://localhost:8790/local/hear/config"),
        ("POST", "http://localhost:8790/local/hear/identify"),
    ]
    assert calls[0]["kw"]["json"] == {"track_id": 3, "format_version": 1}
    assert calls[2]["kw"]["json"] == {"answering_enabled": True}
    ident = calls[3]["kw"]["json"]
    assert ident["network"] is True and ident["duration_s"] == 5.0
    assert base64.b64decode(ident["landmarks_b64"]) == b"q"


def test_client_never_raises_without_a_node():
    ok, answer = client.node_status(FakeConfig({}))
    assert ok is False and answer["error"] == "metasync_not_configured"
