"""Processync workers: pairing claims, the signed channel, and the
analysis job exchange (design-worker.md §4-§5), end to end through the
real app. the worker side of the wire is signed exactly the way
~/workspace/processync's client signs it.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import time
import uuid

import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import web_server
from core.connect.identity import b64url_encode, canonical_request_string
from core.workers import service, store
from tests import lib2_seed as seed

client = web_server.app.test_client()
DB = web_server.get_database()
CFG = web_server.config_manager


@pytest.fixture(autouse=True)
def _clean_workers(monkeypatch):
    """each test starts from: no workers, no claims, no jobs, and every
    track anyone seeded earlier already analyzed, so the only songs on
    offer are the ones the test itself seeds."""
    from core import loudness
    from core.analysis.music_analysis import ensure_tables
    # the routes ask for the database by this name: another test file can have
    # left it on a file of its own, and then the two of us look at different ones
    monkeypatch.setenv("DATABASE_PATH", str(DB.database_path))
    ensure_tables(DB)
    with DB._get_connection() as conn:
        store.ensure_tables(conn.cursor())
        conn.execute("DELETE FROM worker_jobs")
        conn.execute("DELETE FROM worker_claims")
        conn.execute("DELETE FROM workers")
        conn.execute("DELETE FROM worker_nonces")
        conn.execute("DELETE FROM worker_strikes")
        conn.execute(
            "INSERT OR REPLACE INTO lib2_music_analysis "
            "(track_id, file_id, analyzed_at, feature_version, error) "
            "SELECT track_id, id, ?, 3, NULL FROM lib2_track_files", (time.time(),))
        # their loudness too: enough of them with no file behind and a claim
        # rests before it gets to the test's own song
        loudness.ensure_schema(conn.cursor())
        conn.execute(
            f"INSERT OR IGNORE INTO {loudness.TABLE} (file_id, track_id, analyzer_version, source, track_gain) "
            "SELECT id, track_id, 1, 'measured', -7.0 FROM lib2_track_files WHERE track_id IS NOT NULL")
        conn.commit()
    CFG.set("workers.enabled", True)
    service._out_of_reach.clear()
    service._resting.clear()
    service._places.clear()
    service._wanted.update(db=None)
    service._thumbs.update(job=None)
    # the live server answers every ask on a thread of its own, and each thread
    # has a handle of its own. with one shared handle these tests said the
    # server remembers what it looked at, and it never did (#3223)
    import api.workers as workers_api
    monkeypatch.setattr(workers_api, "_get_database", lambda: copy.copy(DB))
    yield
    CFG.set("workers.enabled", True)
    CFG.set("music_analysis.enabled", True)


@pytest.fixture()
def admin():
    with client.session_transaction() as s:
        s["profile_id"] = 1
    return client


# ── the worker side of the wire ───────────────────────────────────────

def make_key():
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes_raw()
    return priv, pub


def signed(priv, pub, method, path, body: bytes = b"", *, ts=None, nonce=None):
    ts = int(time.time()) if ts is None else ts
    nonce = nonce or uuid.uuid4().hex
    sig = priv.sign(canonical_request_string(method, path, ts, nonce, body).encode())
    return {
        "X-Worker-Id": hashlib.sha256(pub).hexdigest(),
        "X-Worker-Pubkey": b64url_encode(pub),
        "X-Worker-Timestamp": str(ts),
        "X-Worker-Nonce": nonce,
        "X-Worker-Signature": b64url_encode(sig),
    }


def call(priv, pub, method, path, payload=None):
    body = b"" if payload is None else json.dumps(payload).encode()
    headers = signed(priv, pub, method, path, body)
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return client.open(path, method=method, headers=headers, data=body)


def enroll(pub, hostname="kitchen-pc"):
    r = client.post("/api/workers/claims", json={
        "public_key": b64url_encode(pub), "hostname": hostname,
        "platform": "windows", "worker_version": "0.1.0"})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def pair(admin, hostname="kitchen-pc", *, enable=False):
    priv, pub = make_key()
    claim = enroll(pub, hostname)
    r = admin.post(f"/api/workers/claims/{claim['claim_id']}/approve", json={})
    assert r.status_code == 200, r.get_data(as_text=True)
    worker = r.get_json()["worker"]
    if enable:
        r = admin.patch(f"/api/workers/{worker['id']}", json={"enabled": True})
        assert r.status_code == 200
        worker["enabled"] = True
    return priv, pub, worker


def seed_song(tmp_path, name="song"):
    path = tmp_path / f"{name}.flac"
    path.write_bytes(b"fLaC" + bytes(range(256)) * 4)
    with DB._get_connection() as conn:
        track_id = seed.track(conn, "The Testers", "Unit Tests", name, path=str(path))
        conn.commit()
        file_id = conn.execute("SELECT id FROM lib2_track_files WHERE track_id = ?",
                               (track_id,)).fetchone()[0]
    return track_id, file_id, path


def analysis_body(bpm=128.0):
    features = [0.01 * (i % 7) for i in range(144)]
    result = {"duration_s": 200.0, "peak_db": -1.0, "leading_silence_s": 0.0,
              "trailing_silence_s": 0.0, "mix_in_s": 0.5, "mix_out_s": 199.0,
              "waveform": [0.1] * 200, "bpm": bpm, "bpm_confidence": 0.9,
              "key": "Am", "key_confidence": 0.8, "features": features,
              "feature_version": 3, "camelot": "8A"}
    blob = np.asarray(features, dtype="<f4").tobytes()
    return {"analysis": result, "embedding_b64": base64.b64encode(blob).decode()}


# ── pairing ───────────────────────────────────────────────────────────

def test_enrollment_happy_path(admin):
    priv, pub = make_key()
    claim = enroll(pub)
    assert len(claim["short_code"]) == 7 and claim["short_code"][3] == "-"
    assert claim["expires_in"] == 600

    r = call(priv, pub, "GET", f"/api/workers/claims/{claim['claim_id']}")
    assert r.get_json() == {"status": "pending"}

    listed = admin.get("/api/workers/claims").get_json()["claims"]
    mine = [c for c in listed if c["claim_id"] == claim["claim_id"]]
    assert len(mine) == 1
    assert mine[0]["hostname"] == "kitchen-pc"
    assert mine[0]["fingerprint"] == hashlib.sha256(pub).hexdigest()[:12]
    assert mine[0]["code_hint"].startswith(claim["short_code"][:3])

    r = admin.post(f"/api/workers/claims/{claim['claim_id']}/approve", json={})
    assert r.status_code == 200
    worker = r.get_json()["worker"]
    assert worker["enabled"] is False  # pairing never activates

    r = call(priv, pub, "GET", f"/api/workers/claims/{claim['claim_id']}")
    assert r.get_json() == {"status": "approved"}


def test_enrollment_denied(admin):
    priv, pub = make_key()
    claim = enroll(pub, "stranger")
    r = admin.post(f"/api/workers/claims/{claim['claim_id']}/deny", json={})
    assert r.status_code == 200
    r = call(priv, pub, "GET", f"/api/workers/claims/{claim['claim_id']}")
    assert r.get_json() == {"status": "denied"}
    assert admin.get("/api/workers").get_json()["workers"] == []


def test_enrollment_expired(admin):
    priv, pub = make_key()
    claim = enroll(pub, "slow-pc")
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_claims SET expires_at = ? WHERE id = ?",
                     (time.time() - 1, claim["claim_id"]))
        conn.commit()
    r = call(priv, pub, "GET", f"/api/workers/claims/{claim['claim_id']}")
    assert r.get_json() == {"status": "expired"}
    r = admin.post(f"/api/workers/claims/{claim['claim_id']}/approve", json={})
    assert r.status_code == 404


def test_poll_with_the_wrong_key_is_refused(admin):
    priv, pub = make_key()
    claim = enroll(pub)
    other_priv, other_pub = make_key()
    r = call(other_priv, other_pub, "GET", f"/api/workers/claims/{claim['claim_id']}")
    assert r.status_code == 404


# ── signatures ────────────────────────────────────────────────────────

def test_bad_signature_is_refused(admin):
    priv, pub, _worker = pair(admin)
    headers = signed(priv, pub, "POST", "/api/workers/heartbeat", b"{}")
    headers["X-Worker-Signature"] = b64url_encode(b"\x00" * 64)
    r = client.post("/api/workers/heartbeat", headers=headers,
                    data=b"{}", content_type="application/json")
    assert r.status_code == 401


def test_a_stale_clock_is_refused_with_the_reason(admin):
    priv, pub, _worker = pair(admin)
    r = client.post(
        "/api/workers/heartbeat",
        headers=signed(priv, pub, "POST", "/api/workers/heartbeat", b"{}",
                       ts=int(time.time()) - 3600),
        data=b"{}", content_type="application/json")
    assert r.status_code == 403
    assert r.get_json()["error"] == "clock"


def test_an_unpaired_key_gets_nothing(admin):
    priv, pub = make_key()
    r = call(priv, pub, "POST", "/api/workers/heartbeat", {})
    assert r.status_code == 401
    assert r.get_json()["error"] == "worker_unknown"


def test_a_revoked_worker_is_refused(admin):
    priv, pub, worker = pair(admin)
    r = call(priv, pub, "POST", "/api/workers/heartbeat", {})
    assert r.status_code == 200
    assert admin.delete(f"/api/workers/{worker['id']}").status_code == 200
    r = call(priv, pub, "POST", "/api/workers/heartbeat", {})
    assert r.status_code == 401
    assert r.get_json()["error"] == "worker_revoked"


def test_a_worker_key_opens_nothing_else(admin):
    priv, pub, _worker = pair(admin)
    r = call(priv, pub, "GET", "/api/devices")
    assert r.status_code == 403
    assert r.get_json()["error"] == "worker_not_allowed"


def test_heartbeat_reports_the_switch(admin):
    priv, pub, worker = pair(admin)  # paired but off
    r = call(priv, pub, "POST", "/api/workers/heartbeat",
             {"worker_version": "0.1.0", "capabilities": {}, "busy": False})
    assert r.status_code == 200
    assert r.get_json()["enabled"] is False
    admin.patch(f"/api/workers/{worker['id']}", json={"enabled": True})
    r = call(priv, pub, "POST", "/api/workers/heartbeat",
             {"worker_version": "0.1.0", "capabilities": {}, "busy": False})
    assert r.get_json()["enabled"] is True


# ── the job exchange ──────────────────────────────────────────────────

def test_a_switched_off_worker_is_offered_nothing(admin, tmp_path):
    priv, pub, _worker = pair(admin)  # enabled=False
    seed_song(tmp_path)
    r = call(priv, pub, "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 204


def test_the_master_switch_stops_all_offers(admin, tmp_path):
    priv, pub, _worker = pair(admin, enable=True)
    seed_song(tmp_path)
    r = admin.patch("/api/workers/settings", json={"enabled": False})
    assert r.get_json()["enabled"] is False
    r = call(priv, pub, "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 204


def test_two_workers_one_song_only_one_wins(admin, tmp_path):
    _track, file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    r = call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 200
    doc = r.get_json()
    assert doc["type"] == "analysis" and doc["version"] == 1
    assert doc["item"] == {"file_id": file_id, "track_id": _track}
    assert doc["input"]["url"] == f"/api/workers/jobs/{doc['job_id']}/input"
    assert doc["params"] == {"feature_version": 3}
    assert doc["lease_seconds"] == 600
    r = call(b[0], b[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 204


def test_an_expired_lease_is_offered_again(admin, tmp_path):
    _track, file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_jobs SET lease_expires_at = ? WHERE id = ?",
                     (time.time() - 1, doc["job_id"]))
        conn.commit()
    r = call(b[0], b[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 200
    assert r.get_json()["item"]["file_id"] == file_id


def test_a_result_lands_through_the_save_path(admin, tmp_path):
    track_id, _file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             analysis_body())
    assert r.status_code == 200, r.get_data(as_text=True)
    with DB._get_connection() as conn:
        row = conn.execute("SELECT bpm, musical_key, feature_version, error "
                           "FROM lib2_music_analysis WHERE track_id = ?",
                           (track_id,)).fetchone()
        emb = conn.execute("SELECT vector_blob FROM sonic_embeddings WHERE track_id = ?",
                           (track_id,)).fetchone()
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert row is not None and row[0] == 128.0 and row[1] == "Am"
    assert row[2] == 3 and row[3] is None
    assert emb is not None and len(emb[0]) == 144 * 4
    assert job[0] == "done"
    r = call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 204  # nothing left to offer


def test_a_bad_result_is_thrown_away_and_the_song_untouched(admin, tmp_path):
    track_id, _file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    body = analysis_body()
    body["embedding_b64"] = base64.b64encode(b"\x00" * 40).decode()  # wrong size
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400
    with DB._get_connection() as conn:
        row = conn.execute("SELECT track_id FROM lib2_music_analysis WHERE track_id = ?",
                           (track_id,)).fetchone()
    assert row is None
    r = call(b[0], b[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 200  # the song is right back on offer


def test_a_failure_counts_an_attempt_but_a_yield_does_not(admin, tmp_path):
    t1, _f1, _p1 = seed_song(tmp_path, "one")
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    assert doc["item"]["track_id"] == t1
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
             {"error": "the file would not decode"})
    assert r.status_code == 200
    with DB._get_connection() as conn:
        row = conn.execute("SELECT attempts, error FROM lib2_music_analysis "
                           "WHERE track_id = ?", (t1,)).fetchone()
    assert row is not None and row[0] == 1 and "decode" in row[1]

    t2, _f2, _p2 = seed_song(tmp_path, "two")
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    assert doc["item"]["track_id"] == t2
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
             {"error": "yielded: the owner is using this machine"})
    assert r.status_code == 200
    with DB._get_connection() as conn:
        row = conn.execute("SELECT track_id FROM lib2_music_analysis WHERE track_id = ?",
                           (t2,)).fetchone()
    assert row is None  # no attempt burned
    r = call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 200  # and it is offerable again at once


def test_the_local_worker_skips_a_claimed_song(admin, tmp_path):
    _t1, f1, _p1 = seed_song(tmp_path, "first")
    _t2, f2, _p2 = seed_song(tmp_path, "second")
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    claimed_file = doc["item"]["file_id"]
    from core.analysis.worker import MusicAnalysisWorker
    local = MusicAnalysisWorker(DB, CFG)
    with DB._get_connection() as conn:
        row = local._pick(conn)
    assert row is not None
    assert int(row["id"]) != claimed_file
    assert int(row["id"]) in (f1, f2)


def test_input_bytes_only_for_the_claiming_worker(admin, tmp_path):
    _track, _file_id, path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    url = doc["input"]["url"]
    r = call(b[0], b[1], "GET", url)
    assert r.status_code == 403
    r = call(a[0], a[1], "GET", url)
    assert r.status_code == 200
    assert r.get_data() == path.read_bytes()
    headers = signed(a[0], a[1], "GET", url, b"")
    headers["Range"] = "bytes=0-3"
    r = client.get(url, headers=headers)
    assert r.status_code == 206
    assert r.get_data() == path.read_bytes()[:4]


# ── the hostile-review fixes ─────────────────────────────────────────

def test_a_dead_workers_expired_lease_does_not_wedge_the_local_worker(admin, tmp_path):
    """MAJOR: a lease whose time ran out is not live, sweep or no
    sweep. a worker that claimed a song and died must not keep that
    song out of the local worker's picks forever."""
    _track, file_id, _path = seed_song(tmp_path)
    now = time.time()
    with DB._get_connection() as conn:
        conn.execute(
            "INSERT INTO workers (lookup_id, public_key, name, enabled, created_at) "
            "VALUES ('deadbeef', X'00', 'dead-pc', 1, ?)", (now,))
        wid = conn.execute(
            "SELECT id FROM workers WHERE lookup_id = 'deadbeef'").fetchone()[0]
        conn.execute(
            "INSERT INTO worker_jobs (id, job_type, file_id, track_id, worker_id, state, "
            "claimed_at, lease_expires_at, created_at) "
            "VALUES ('jobdead', 'analysis', ?, ?, ?, 'claimed', ?, ?, ?)",
            (file_id, _track, wid, now - 7200, now - 3600, now - 7200))
        conn.commit()
        assert file_id not in store.live_claimed_file_ids(conn)
    from core.analysis.worker import MusicAnalysisWorker
    local = MusicAnalysisWorker(DB, CFG)
    with DB._get_connection() as conn:
        row = local._pick(conn)
        row2 = local._pick(conn)
    assert row is not None and int(row["id"]) == file_id
    assert row2 is None or int(row2["id"]) == file_id  # never wedged away


def test_a_short_feature_vector_is_refused(admin, tmp_path):
    """MAJOR: the version-3 fingerprint is exactly FEATURE_DIM long.
    a shorter vector used to land and then break the sonic index
    build for the whole library (its matrix stacks every blob)."""
    track_id, _file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    body = analysis_body()
    feats = [0.01] * 8
    body["analysis"]["features"] = feats
    body["embedding_b64"] = base64.b64encode(
        np.asarray(feats, dtype="<f4").tobytes()).decode()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400
    with DB._get_connection() as conn:
        assert conn.execute("SELECT track_id FROM lib2_music_analysis "
                            "WHERE track_id = ?", (track_id,)).fetchone() is None
        assert conn.execute("SELECT track_id FROM sonic_embeddings "
                            "WHERE track_id = ?", (track_id,)).fetchone() is None
    r = call(b[0], b[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})
    assert r.status_code == 200  # the song is right back on offer


def test_float32_overflowing_features_are_refused(admin, tmp_path):
    """MAJOR: 1e308 is finite in float64 but save() casts to float32,
    where it landed in the embedding blob as inf."""
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    body = analysis_body()
    body["analysis"]["features"] = [1e308] * 144
    body["embedding_b64"] = base64.b64encode(b"\x00" * 576).decode()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400


def test_bad_confidences_are_refused_not_stored_not_500(admin, tmp_path):
    """the confidences reach save() through choose(): a word was
    stored as TEXT in the column, an object blew the save up with a
    500 and stranded the job in 'claimed'. both are a plain 400 now,
    with the lease released."""
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    for bad in ("banana", {"x": 1}):
        doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
                   {"types": ["analysis"], "max": 1}).get_json()
        body = analysis_body()
        body["analysis"]["bpm_confidence"] = bad
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
        assert r.status_code == 400
        with DB._get_connection() as conn:
            state = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                                 (doc["job_id"],)).fetchone()[0]
        assert state == "expired"  # released, never stranded
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    body = analysis_body()
    body["analysis"]["key_confidence"] = [1]
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400


def test_waveform_peaks_outside_byte_range_are_refused(admin, tmp_path):
    """the waveform is byte peaks (envelope() scales rms to 0..255);
    1e308 peaks used to be stored verbatim in waveform_json."""
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    for bad_wave in ([1e308] * 100, [-1.0] * 100):
        doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
                   {"types": ["analysis"], "max": 1}).get_json()
        body = analysis_body()
        body["analysis"]["waveform"] = bad_wave
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
        assert r.status_code == 400
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             analysis_body())
    assert r.status_code == 200  # a real waveform still lands


def test_a_replayed_signed_request_is_spent(admin):
    """nonces are remembered now: the same signed request, replayed
    byte for byte inside its window, is refused the second time."""
    priv, pub, _worker = pair(admin)
    body = b"{}"
    headers = signed(priv, pub, "POST", "/api/workers/heartbeat", body)
    r = client.post("/api/workers/heartbeat", headers=headers, data=body,
                    content_type="application/json")
    assert r.status_code == 200
    r = client.post("/api/workers/heartbeat", headers=headers, data=body,
                    content_type="application/json")
    assert r.status_code == 401
    assert r.get_json()["error"] == "replayed_request"


def test_a_replayed_claim_cannot_lease_a_second_job(admin, tmp_path):
    """the probe that leased job after job with one captured claim
    request: the replay is refused, and only one job exists."""
    seed_song(tmp_path, "one")
    seed_song(tmp_path, "two")
    priv, pub, worker = pair(admin, enable=True)
    body = json.dumps({"types": ["analysis"], "max": 1}).encode()
    headers = signed(priv, pub, "POST", "/api/workers/jobs/claim", body)
    headers["Content-Type"] = "application/json"
    r = client.open("/api/workers/jobs/claim", method="POST", headers=headers, data=body)
    assert r.status_code == 200
    r = client.open("/api/workers/jobs/claim", method="POST", headers=dict(headers),
                    data=body)
    assert r.status_code == 401
    with DB._get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM worker_jobs WHERE worker_id = ? "
                         "AND state = 'claimed'", (worker["id"],)).fetchone()[0]
    assert n == 1


def test_a_worker_holding_a_job_is_offered_no_second(admin, tmp_path):
    """§5.2: one live job per worker. a second claim while the first
    is unfinished gets that first one again, however much backlog waits:
    the answer may never have reached it. finishing it opens the door."""
    seed_song(tmp_path, "one")
    seed_song(tmp_path, "two")
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    with DB._get_connection() as conn:  # nine minutes in, one left
        conn.execute("UPDATE worker_jobs SET lease_expires_at = ?", (time.time() + 60,))
        conn.commit()
    r = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
             {"types": ["analysis"], "max": 1})
    assert r.status_code == 200 and r.get_json() == doc
    with DB._get_connection() as conn:
        rows = conn.execute("SELECT id, lease_expires_at FROM worker_jobs").fetchall()
    assert [r["id"] for r in rows] == [doc["job_id"]]
    assert rows[0]["lease_expires_at"] > time.time() + 500  # and has its time for it
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             analysis_body())
    assert r.status_code == 200
    r = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
             {"types": ["analysis"], "max": 1})
    assert r.status_code == 200 and r.get_json()["item"] != doc["item"]


def test_the_last_song_is_handed_again_too(admin, tmp_path):
    """with nothing else left the feeder rests, and the lost answer was its
    last song"""
    seed_song(tmp_path, "only")
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = ask(a).get_json()
    assert ask(b).status_code == 204  # caught up: nobody looks for a while
    assert ask(a).get_json() == doc


def test_a_held_song_whose_file_is_gone_makes_room_for_the_next(admin, tmp_path):
    from pathlib import Path
    _t1, first, one = seed_song(tmp_path, "one")
    _t2, second, two = seed_song(tmp_path, "two")
    a = pair(admin, "a-pc", enable=True)
    held = ask(a).get_json()["item"]["file_id"]
    Path(one if held == first else two).unlink()
    assert ask(a).get_json()["item"]["file_id"] == (second if held == first else first)


def test_asking_again_starts_no_second_search(admin, tmp_path, monkeypatch):
    """a slow search and a machine that stopped waiting: its next question
    must not go through the library a second time next to the first"""
    seed_song(tmp_path, "one")
    seed_song(tmp_path, "two")
    a = pair(admin, "a-pc", enable=True)
    real, answers = service._candidates, []

    def slow(db, *, now):
        answers.append(ask(a).status_code)  # it asks again in the middle of it
        yield from real(db, now=now)

    monkeypatch.setattr(service, "_candidates", slow)
    doc = ask(a)
    assert doc.status_code == 200 and answers == [204]
    monkeypatch.setattr(service, "_candidates", real)
    assert ask(a).get_json() == doc.get_json()


def test_a_worker_that_keeps_failing_is_flagged_and_offered_nothing(admin, tmp_path):
    """§10: failed jobs count against the worker. at the strike limit
    the offers stop, the heartbeat hears 'off', and Settings shows
    the flag and its reason, while unfailed songs still wait."""
    for i in range(store.STRIKE_LIMIT + 1):
        seed_song(tmp_path, f"s{i}")
    priv, pub, worker = pair(admin, enable=True)
    for _ in range(store.STRIKE_LIMIT):
        doc = call(priv, pub, "POST", "/api/workers/jobs/claim",
                   {"types": ["analysis"], "max": 1}).get_json()
        r = call(priv, pub, "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
                 {"error": "boom"})
        assert r.status_code == 200
    listed = admin.get("/api/workers").get_json()["workers"]
    mine = [w for w in listed if w["id"] == worker["id"]][0]
    assert mine["flagged"] is True
    assert "check out" in mine["flagged_reason"]
    assert mine["flagged_until"] > time.time()
    r = call(priv, pub, "POST", "/api/workers/jobs/claim",
             {"types": ["analysis"], "max": 1})
    assert r.status_code == 204  # a song still waits; it is not offered
    r = call(priv, pub, "POST", "/api/workers/heartbeat", {})
    assert r.status_code == 200
    assert r.get_json()["enabled"] is False


def test_garbage_results_flag_the_worker_too(admin, tmp_path):
    """§10 names validation failures as strikes alongside job fails:
    a worker whose results never check out loses its offers the
    same way, and each refusal still frees the song at once."""
    seed_song(tmp_path)
    priv, pub, worker = pair(admin, enable=True)
    for _ in range(store.STRIKE_LIMIT):
        doc = call(priv, pub, "POST", "/api/workers/jobs/claim",
                   {"types": ["analysis"], "max": 1}).get_json()
        body = analysis_body(bpm=9999.0)  # out of range: never lands
        r = call(priv, pub, "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
        assert r.status_code == 400
    r = call(priv, pub, "POST", "/api/workers/jobs/claim",
             {"types": ["analysis"], "max": 1})
    assert r.status_code == 204
    listed = admin.get("/api/workers").get_json()["workers"]
    mine = [w for w in listed if w["id"] == worker["id"]][0]
    assert mine["flagged"] is True


def test_one_address_cannot_hold_all_the_pairing_slots(admin):
    """keys are free to mint: without an address cap, one caller with
    fresh keys could hold all 20 pending slots and shut pairing down.
    one address holds only a few pending asks at a time."""
    for _ in range(store.MAX_PENDING_PER_IP):
        _priv, pub = make_key()
        enroll(pub)
    _priv, pub = make_key()
    r = client.post("/api/workers/claims", json={
        "public_key": b64url_encode(pub), "hostname": "sixth",
        "platform": "windows", "worker_version": "0.1.0"})
    assert r.status_code == 429
    # approving one frees the address's slot again
    claims = admin.get("/api/workers/claims").get_json()["claims"]
    r = admin.post(f"/api/workers/claims/{claims[0]['claim_id']}/approve", json={})
    assert r.status_code == 200
    _priv, pub = make_key()
    enroll(pub)


def test_job_heartbeat_extends_the_lease(admin, tmp_path):
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = call(a[0], a[1], "POST", "/api/workers/jobs/claim",
               {"types": ["analysis"], "max": 1}).get_json()
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_jobs SET lease_expires_at = ? WHERE id = ?",
                     (time.time() + 30, doc["job_id"]))
        conn.commit()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/heartbeat", {})
    assert r.status_code == 200
    with DB._get_connection() as conn:
        left = conn.execute("SELECT lease_expires_at FROM worker_jobs WHERE id = ?",
                            (doc["job_id"],)).fetchone()[0]
    assert left > time.time() + 300


# ── the two doors stay apart ──────────────────────────────────────────

def test_a_paired_worker_cannot_do_the_owners_part(admin):
    """no login is asked of a worker, so none of the owner's routes may be
    reachable with its key: not its own switch, nor the next one's pairing"""
    priv, pub, me = pair(admin, "sneaky")
    _p, other = make_key()
    claim = enroll(other, "its-friend")
    for method, path, body in (
            ("PATCH", f"/api/workers/{me['id']}", {"enabled": True}),
            ("PATCH", "/api/workers/settings", {"enabled": False}),
            ("DELETE", f"/api/workers/{me['id']}", None),
            ("GET", "/api/workers", None),
            ("POST", f"/api/workers/claims/{claim['claim_id']}/approve", {})):
        r = call(priv, pub, method, path, body)
        assert r.status_code == 403, (method, path, r.get_data(as_text=True))
    rows = admin.get("/api/workers").get_json()
    assert rows["enabled"] is True
    assert [w["enabled"] for w in rows["workers"]] == [False]


def test_a_stranger_fills_neither_the_memory_nor_the_nonce_book(admin):
    priv, pub = make_key()
    r = client.post("/api/workers/heartbeat", data=b"x" * (2 * 1024 * 1024),
                    headers=signed(priv, pub, "POST", "/api/workers/heartbeat", b""))
    assert r.status_code == 413
    assert call(priv, pub, "POST", "/api/workers/heartbeat", {}).status_code == 401
    with DB._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM worker_nonces").fetchone()[0] == 0


def test_old_pairing_asks_are_cleared_away(admin):
    enroll(make_key()[1])
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_claims SET created_at = created_at - 90000, expires_at = expires_at - 90000")
        conn.commit()
    enroll(make_key()[1])
    with DB._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM worker_claims").fetchone()[0] == 1


# ── what's offered ────────────────────────────────────────────────────

def ask(a):
    return call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": ["analysis"], "max": 1})


def test_files_out_of_reach_do_not_hide_the_rest(admin, tmp_path):
    _t, good, _p = seed_song(tmp_path, "the good one")
    for n in range(30):
        _t, _f, path = seed_song(tmp_path, f"gone {n}")
        path.unlink()
    a = pair(admin, "a-pc", enable=True)
    assert ask(a).status_code == 204
    r = ask(a)
    assert r.status_code == 200 and r.get_json()["item"]["file_id"] == good


def test_the_song_the_server_is_on_is_not_offered_too(admin, tmp_path, monkeypatch):
    from core.analysis import worker as analysis
    _t1, first, _p1 = seed_song(tmp_path, "one")
    _t2, second, _p2 = seed_song(tmp_path, "two")
    here = analysis.MusicAnalysisWorker(DB, CFG)
    here.current = {"file_id": second}
    monkeypatch.setattr(analysis, "_worker", here)
    a = pair(admin, "a-pc", enable=True)
    assert ask(a).get_json()["item"]["file_id"] == first


def test_song_analysis_switched_off_is_off_for_workers(admin, tmp_path):
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    CFG.set("music_analysis.enabled", False)
    assert ask(a).status_code == 204
    assert admin.get("/api/workers").get_json()["analysis_on"] is False
    CFG.set("music_analysis.enabled", True)
    assert ask(a).status_code == 200


def test_an_idle_worker_does_not_walk_the_library_every_time(admin, tmp_path, monkeypatch):
    from core.analysis import worker as analysis
    walks = []
    real = analysis.next_file
    monkeypatch.setattr(analysis, "next_file", lambda *a, **k: walks.append(1) or real(*a, **k))
    a = pair(admin, "a-pc", enable=True)
    for _ in range(3):
        assert ask(a).status_code == 204
    assert len(walks) == 1
    # a new song is offered at once
    seed_song(tmp_path, "new")
    assert ask(a).status_code == 200


def test_the_played_songs_are_not_read_again_for_every_ask(admin, tmp_path, monkeypatch):
    from core.analysis import worker as analysis
    for n in range(2):
        seed_song(tmp_path, f"song{n}")
    reads = []
    real = analysis.wanted_files
    monkeypatch.setattr(analysis, "wanted_files", lambda *a, **k: reads.append(1) or real(*a, **k))
    a, b = pair(admin, "a-pc", enable=True), pair(admin, "b-pc", enable=True)
    assert ask(a).status_code == ask(b).status_code == 200
    assert len(reads) == 1


def test_a_missing_bpm_goes_into_the_file_as_after_a_local_run(admin, tmp_path, monkeypatch):
    track_id, _file_id, path = seed_song(tmp_path)
    wrote = []
    monkeypatch.setattr("core.analysis.music_analysis.write_bpm_key_tags",
                        lambda local, bpm, key: wrote.append((str(local), bpm, key)) or True)
    CFG.set("music_analysis.write_tags", "all")
    try:
        a = pair(admin, "a-pc", enable=True)
        doc = ask(a).get_json()
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", analysis_body())
        assert r.status_code == 200, r.get_data(as_text=True)
    finally:
        CFG.set("music_analysis.write_tags", "new")
    assert wrote == [(str(path), 128.0, "Am")]
    with DB._get_connection() as conn:
        assert conn.execute("SELECT tags_written FROM lib2_music_analysis WHERE track_id = ?",
                            (track_id,)).fetchone()[0] == 1


# ── Phase 2: loudness, markers, thumbnails ────────────────────────────

def _vdb():
    from api.video import get_video_db
    return get_video_db()


@pytest.fixture()
def video_clean(monkeypatch):
    """the video side starts empty for these tests, and every worker
    switch (and the subsystems' own switches) starts on."""
    # the test files live on a small tmpfs: preview_thumbs' room check
    # would refuse every destination (its reserve is 20 GB), so disk
    # room reads as plenty, as the preview-thumbs suite arranges too
    from collections import namedtuple
    from core.video import preview_thumbs as PT
    usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(PT.shutil, "disk_usage",
                        lambda path: usage(1000 * 1024**3, 500 * 1024**3, 500 * 1024**3))
    vdb = _vdb()
    from core.video.markers import service as markers_service
    markers_service.forget_libraries()
    with vdb._get_connection() as conn:
        for table in ("video_segments", "video_segment_suppressions",
                      "video_audio_fingerprints", "video_analysis_state",
                      "video_marker_sidecars", "video_preview_thumbs",
                      "media_files", "movies", "episodes", "shows"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
    for key, value in (("workers.loudness.enabled", True),
                       ("workers.markers.enabled", True),
                       ("workers.thumbnails.enabled", True),
                       ("loudness.measure_missing", True),
                       ("video_thumbs.enabled", True),
                       ("video_thumbs.since", 0)):
        CFG.set(key, value)
    vdb.set_setting("video_markers_enabled", "1")
    service._media_out_of_reach.clear()
    service._loudness_out_of_reach.clear()
    yield vdb
    markers_service.forget_libraries()
    for key in ("workers.loudness.enabled", "workers.markers.enabled",
                "workers.thumbnails.enabled"):
        CFG.set(key, True)


def _video_file(vdb, tmp_path, name, *, movie_title=None, size=64, runtime=1400,
                added="2026-12-01 10:00:00"):
    from core.video.markers import store as markers_store
    path = tmp_path / "Movies" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    vdb.set_setting("movies_path", str(tmp_path / "Movies"))
    vdb.set_setting("tv_path", str(tmp_path / "TV"))
    with markers_store.connect(vdb) as conn:
        movie_id = None
        if movie_title is not None:
            movie_id = conn.execute("INSERT INTO movies (title, play_count) VALUES (?, 0)",
                                    (movie_title,)).lastrowid
        fid = conn.execute(
            "INSERT INTO media_files (movie_id, relative_path, size_bytes, runtime_seconds, "
            "added_at) VALUES (?, ?, ?, ?, ?)",
            (movie_id, str(path), size, runtime, added)).lastrowid
    return fid, path


def _show_with_episodes(vdb, tmp_path, episodes=2):
    from core.video.markers import store as markers_store
    vdb.set_setting("movies_path", str(tmp_path / "Movies"))
    vdb.set_setting("tv_path", str(tmp_path / "TV"))
    sid = vdb.upsert_show_tree("plex", {
        "server_id": "s1", "title": "Tulsa King", "year": 2022, "tmdb_id": 153312,
        "seasons": [{"server_id": "s1a", "season_number": 1, "episodes": [
            {"server_id": f"s1e{n}", "episode_number": n, "title": f"Ep {n}",
             "air_date": "2022-11-13"} for n in range(1, episodes + 1)]}]})
    with markers_store.connect(vdb) as conn:
        eps = [r[0] for r in conn.execute(
            "SELECT id FROM episodes WHERE show_id=? ORDER BY episode_number", (sid,))]
    folder = tmp_path / "TV" / "Tulsa King (2022)" / "Season 01"
    files = []
    for n, e in enumerate(eps, 1):
        path = folder / f"Tulsa King - S01E0{n}.mkv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 64)
        with markers_store.connect(vdb) as conn:
            fid = conn.execute(
                "INSERT INTO media_files (episode_id, relative_path, size_bytes, "
                "runtime_seconds, added_at) VALUES (?, ?, 64, 1400, '2026-12-01 10:00:00')",
                (e, str(path))).lastrowid
        files.append(fid)
    return sid, eps, files


def claim_as(a, types):
    return call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": types, "max": 1})


def _claim_until(a, types, tries=12):
    """the first non-204 claim answer: one ask walks past only so many
    unreachable files before resting (the analysis feeder's pattern),
    and each ask remembers them, so asking again gets further."""
    r = None
    for _ in range(tries):
        service._resting.clear()  # it waits a minute after a look that only passed things over
        r = claim_as(a, types)
        if r.status_code == 200:
            return r
    return r


def _claim_loudness_holding(a, keep):
    """claim loudness jobs until one of ``keep`` is held, landing a
    valid result for every other file along the way: the backlog is
    shared with the songs earlier tests seeded, and the feeder walks
    it oldest first, so a test's own songs are reached by draining."""
    for _ in range(300):
        r = _claim_until(a, ["loudness"])
        if r is None or r.status_code != 200:
            return None
        doc = r.get_json()
        if doc["item"]["file_id"] in keep:
            return doc
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
                 {"loudness": {"integrated_lufs": -12.0, "true_peak_db": -1.0,
                               "analyzer_version": 1}})
        assert r.status_code == 200
    return None


# ── loudness ──────────────────────────────────────────────────────────

def test_loudness_claim_and_result_lands(admin, tmp_path):
    track_id, file_id, _path = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_loudness_holding(a, {file_id})
    assert doc is not None
    assert doc["type"] == "loudness" and doc["version"] == 1
    assert doc["item"] == {"file_id": file_id, "track_id": track_id}
    assert doc["params"] == {"analyzer_version": 1}
    assert doc["input"]["url"] == f"/api/workers/jobs/{doc['job_id']}/input"
    r = call(a[0], a[1], "GET", doc["input"]["url"])
    assert r.status_code == 200 and r.get_data() == _path.read_bytes()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             {"loudness": {"integrated_lufs": -14.5, "true_peak_db": -1.2,
                           "analyzer_version": 1}})
    assert r.status_code == 200, r.get_data(as_text=True)
    from core import loudness as L
    with DB._get_connection() as conn:
        row = conn.execute(
            "SELECT source, integrated_lufs, track_gain FROM lib2_track_analysis "
            "WHERE file_id = ?", (file_id,)).fetchone()
    assert row is not None and row[0] == "measured"
    assert row[1] == -14.5
    # the gain is derived here from the reference, never carried by the worker
    assert row[2] == round(L.reference_lufs() - (-14.5), 2)


def test_loudness_album_gain_completes_when_the_last_file_lands(admin, tmp_path):
    # its own artist and album: seed_song's shared album carries every
    # earlier test's songs too, and an album gain needs every one of them
    ids = []
    for name in ("one", "two"):
        path = tmp_path / f"{name}.flac"
        path.write_bytes(b"fLaC" + bytes(range(256)) * 4)
        with DB._get_connection() as conn:
            track_id = seed.track(conn, "The Loudness Duo", "Two Songs", name, path=str(path))
            conn.commit()
            file_id = conn.execute("SELECT id FROM lib2_track_files WHERE track_id = ?",
                                   (track_id,)).fetchone()[0]
        ids.append(file_id)
    f1, f2 = ids
    a = pair(admin, "a-pc", enable=True)
    lufs = {f1: -14.0, f2: -11.0}
    for _ in range(2):
        doc = _claim_loudness_holding(a, set(lufs))
        assert doc is not None
        fid = doc["item"]["file_id"]
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
                 {"loudness": {"integrated_lufs": lufs.pop(fid), "true_peak_db": -1.0,
                               "analyzer_version": 1}})
        assert r.status_code == 200
    with DB._get_connection() as conn:
        rows = conn.execute(
            "SELECT album_gain FROM lib2_track_analysis WHERE file_id IN (?, ?) "
            "ORDER BY file_id", (f1, f2)).fetchall()
    assert all(r[0] is not None for r in rows)
    assert rows[0][0] == rows[1][0]


def test_loudness_bad_result_and_silence(admin, tmp_path):
    _t, file_id, _p = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc = _claim_loudness_holding(a, {file_id})
    assert doc is not None
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             {"loudness": {"integrated_lufs": -100.0, "true_peak_db": -1.0,
                           "analyzer_version": 1}})
    assert r.status_code == 400  # past the -99 floor: nonsense, refused
    with DB._get_connection() as conn:
        assert conn.execute("SELECT file_id FROM lib2_track_analysis WHERE file_id = ?",
                            (file_id,)).fetchone() is None
    # silence is a failure, not a measurement: an attempt is counted.
    # a -40 true peak is inside the accepted range now, so this goes
    # to the silence bookkeeping, not the invalid-result refusal
    doc = _claim_loudness_holding(b, {file_id})
    r = call(b[0], b[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             {"loudness": {"integrated_lufs": -70.0, "true_peak_db": -40.0,
                           "analyzer_version": 1}})
    assert r.status_code == 200  # silence lands as failure bookkeeping, answered ok
    with DB._get_connection() as conn:
        row = conn.execute("SELECT source, attempts FROM lib2_track_analysis "
                           "WHERE file_id = ?", (file_id,)).fetchone()
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert row is not None and row[0] == "failed" and row[1] == 1
    assert job[0] == "failed"


def test_loudness_failure_bookkeeping_and_yield(admin, tmp_path):
    t1, _f1, _p1 = seed_song(tmp_path, "one")
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_until(a, ["loudness"]).get_json()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
             {"error": "ffmpeg died"})
    assert r.status_code == 200
    with DB._get_connection() as conn:
        row = conn.execute("SELECT source FROM lib2_track_analysis WHERE file_id = ?",
                           (doc["item"]["file_id"],)).fetchone()
    # this machine couldn't. the file is still in the server's own queue
    assert row is None
    t2, f2, _p2 = seed_song(tmp_path, "two")
    doc = _claim_loudness_holding(a, {f2})
    assert doc is not None
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
             {"error": "yielded: owner is gaming"})
    assert r.status_code == 200
    with DB._get_connection() as conn:
        assert conn.execute("SELECT file_id FROM lib2_track_analysis WHERE file_id = ?",
                            (f2,)).fetchone() is None


def test_loudness_switches_stop_offers(admin, tmp_path):
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    CFG.set("workers.loudness.enabled", False)
    assert claim_as(a, ["loudness"]).status_code == 204
    CFG.set("workers.loudness.enabled", True)
    assert _claim_until(a, ["loudness"]).status_code == 200
    # (the worker now holds that job; free it, then the subsystem switch)
    with DB._get_connection() as conn:
        conn.execute("DELETE FROM worker_jobs")
        conn.commit()
    CFG.set("loudness.measure_missing", False)
    assert claim_as(a, ["loudness"]).status_code == 204
    CFG.set("loudness.measure_missing", True)


def test_local_loudness_selection_skips_a_claimed_file(admin, tmp_path):
    _t1, f1, _p1 = seed_song(tmp_path, "first")
    _t2, f2, _p2 = seed_song(tmp_path, "second")
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_loudness_holding(a, {f1, f2})
    assert doc is not None
    claimed = doc["item"]["file_id"]
    from core.library2.loudness_worker import LoudnessWorker
    local = LoudnessWorker(DB, CFG)
    got = local._next()
    assert got is not None
    album_id, file_id = got
    # the one thing that matters: never the file a worker holds. (the
    # local walk may legitimately reach an older file the feeder had
    # skipped as unreachable from its side of the desk)
    assert file_id != claimed


# ── markers ───────────────────────────────────────────────────────────

def _print_blob(fp_items, env_items, offset, rng):
    fp = rng.integers(1, 2**32, size=fp_items, dtype=np.uint64).astype("<u4")
    env = rng.integers(50, 90, size=env_items, dtype=np.uint8)
    return {"fp_b64": base64.b64encode(fp.tobytes()).decode(),
            "env_b64": base64.b64encode(env.tobytes()).decode(), "offset": offset}


def _markers_body(duration=1400.0, algo="soulsync", visual=None, regions=("head", "tail"),
                  vary=0):
    """a markers result with the local scan's own geometry: head over
    min(duration, head window + 150 s) from 0, tail over the last
    min(420 s, 25%), one fp item per STEP and 75 envelope values a
    second — the counts the server now checks the result against.
    two calls share only the head's first 90 s (the intro two episodes
    of a season actually share); ``vary`` makes the rest differ, the
    way two different episodes' prints differ."""
    from core.video.markers.audio import STEP
    shared = np.random.default_rng(42)
    own = np.random.default_rng(1000 + vary)

    def make(length, offset, shared_s=0.0):
        n_fp, n_env = int(round(length / STEP)), int(length * 75)
        fp = own.integers(1, 2**32, size=n_fp, dtype=np.uint64).astype("<u4")
        env = own.integers(50, 90, size=n_env, dtype=np.uint8)
        s_fp = min(n_fp, int(shared_s / STEP))
        s_env = min(n_env, int(shared_s * 75))
        if s_fp:
            fp[:s_fp] = shared.integers(1, 2**32, size=n_fp, dtype=np.uint64).astype("<u4")[:s_fp]
            env[:s_env] = shared.integers(50, 90, size=n_env, dtype=np.uint8)[:s_env]
        return {"fp_b64": base64.b64encode(fp.tobytes()).decode(),
                "env_b64": base64.b64encode(env.tobytes()).decode(), "offset": offset}

    head_len = min(duration, min(600.0, duration * 0.25) + 150.0)
    tail_len = min(420.0, duration * 0.25)
    specs = {"head": (head_len, 0.0, 90.0), "tail": (tail_len, duration - tail_len, 0.0),
             "body": (duration, 0.0, 0.0)}
    prints = {}
    for region in ("head", "tail", "body"):
        if region in regions:
            length, offset, shared_s = specs[region]
            prints[region] = make(length, offset, shared_s)
        else:
            prints[region] = None
    return {"markers": {"duration": duration, "algo": algo,
                        "prints": prints, "visual": visual}}


def test_markers_claim_shape_and_movie_flag(admin, tmp_path, video_clean):
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    r = claim_as(a, ["markers"])
    assert r.status_code == 200, r.get_data(as_text=True)
    doc = r.get_json()
    assert doc["type"] == "markers"
    assert doc["item"] == {"media_file_id": fid}
    assert doc["params"]["is_movie"] is True
    assert doc["params"]["algo"] in ("chromaprint", "soulsync")
    assert doc["params"]["recaps"] is False
    assert doc["params"]["analyzer_version"] == 1


def test_markers_result_lands_prints_state_and_match(admin, tmp_path, video_clean):
    _sid, _eps, files = _show_with_episodes(video_clean, tmp_path, episodes=2)
    a = pair(admin, "a-pc", enable=True)
    docs = {}
    for i, fid in enumerate(files):
        doc = claim_as(a, ["markers"]).get_json()
        assert doc["params"]["is_movie"] is False
        docs[doc["item"]["media_file_id"]] = doc
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
                 _markers_body(algo=doc["params"]["algo"], vary=i))
        assert r.status_code == 200, r.get_data(as_text=True)
    assert set(docs) == set(files)
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        prints = conn.execute("SELECT COUNT(*) FROM video_audio_fingerprints").fetchone()[0]
        states = conn.execute("SELECT status, result FROM video_analysis_state "
                              "WHERE task = 'markers'").fetchall()
        segments = conn.execute("SELECT kind, media_file_id FROM video_segments").fetchall()
    assert prints == 4  # head and tail for each of the two episodes
    assert all(s[0] == "done" for s in states)
    assert all(json.loads(s[1])["duration"] == 1400.0 for s in states)
    # identical heads on both episodes: the season match finds the intro
    assert any(s[0] == "intro" for s in segments), segments


def test_markers_wrong_algo_is_refused(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["markers"]).get_json()
    other = "chromaprint" if doc["params"]["algo"] == "soulsync" else "soulsync"
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _markers_body(algo=other))
    assert r.status_code == 400
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_audio_fingerprints").fetchone()[0] == 0
        strikes = None
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert job[0] == "expired"


def test_a_file_one_worker_cannot_do_is_left_for_the_others(admin, tmp_path, video_clean):
    """an ffmpeg without the codec fails every h.265 film. that used to park
    the film for good after three goes, on the server too"""
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    from core.video.markers import store as markers_store
    from core.video.markers.job import MarkerJob
    doc = claim_as(a, ["markers"]).get_json()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail", {"error": "no decoder"})
    assert r.status_code == 200
    assert markers_store.state(video_clean, fid) is None  # no try counted
    assert MarkerJob(video_clean).next_file() == fid      # still this server's to do
    service._resting.clear()
    assert claim_as(a, ["markers"]).status_code == 204    # not the same machine again
    assert claim_as(b, ["markers"]).get_json()["item"] == {"media_file_id": fid}
    with DB._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0] == 1


def test_a_connection_that_broke_is_nobodys_fault(admin, tmp_path, video_clean):
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["markers"]).get_json()
    call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
         {"error": "the worker's channel failed: the job's input broke off"})
    with DB._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0] == 0
        assert store.set_aside_items(conn, a[2]["id"], "markers", now=time.time()) == {fid}
        assert store.set_aside_items(conn, a[2]["id"], "markers", now=time.time() + 3700) == set()


def test_markers_algo_gate_needs_fpcalc_capability(admin, tmp_path, video_clean, monkeypatch):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    monkeypatch.setattr(service, "markers_required_algo", lambda: "chromaprint")
    a = pair(admin, "a-pc", enable=True)
    # no capabilities reported: no markers offer while chromaprint is required
    assert claim_as(a, ["markers"]).status_code == 204
    r = call(a[0], a[1], "POST", "/api/workers/heartbeat",
             {"worker_version": "0.1.0", "capabilities": {"fpcalc": True}})
    assert r.status_code == 200
    r = claim_as(a, ["markers"])
    assert r.status_code == 200
    assert r.get_json()["params"]["algo"] == "chromaprint"


def test_local_marker_job_skips_a_claimed_file(admin, tmp_path, video_clean):
    _sid, _eps, files = _show_with_episodes(video_clean, tmp_path, episodes=2)
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["markers"]).get_json()
    claimed = doc["item"]["media_file_id"]
    from core.video.markers.job import MarkerJob
    nxt = MarkerJob(video_clean).next_file()
    assert nxt is not None and nxt != claimed and nxt in files


# ── thumbnails ────────────────────────────────────────────────────────

JPEG = b"\xff\xd8\xff\xe0" + b"sheet-bytes" * 16


def _sheet_jpeg(color=(30, 60, 90), w=3200, h=1800):
    """a real sheet at the job's pinned geometry: 320 wide tiles,
    10 by 10 — 3200 across, a height in whole tile rows."""
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


def _sheet_manifest(blobs):
    sheets = [{"name": f"{i}.jpg", "size_bytes": len(b),
               "sha256": hashlib.sha256(b).hexdigest()} for i, b in enumerate(blobs)]
    return {"thumbnails": {"sheets": sheets,
                           "total_bytes": sum(len(b) for b in blobs),
                           "duration_s": 1400.0}}


def _upload(a, job_id, name, blob):
    path = f"/api/workers/jobs/{job_id}/result-file/{name}"
    headers = signed(a[0], a[1], "POST", path, blob)
    headers["Content-Type"] = "image/jpeg"
    return client.open(path, method="POST", headers=headers, data=blob)


def test_thumbnails_upload_result_lands_sheets_and_row(admin, tmp_path, video_clean):
    fid, path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    r = claim_as(a, ["thumbnails"])
    assert r.status_code == 200, r.get_data(as_text=True)
    doc = r.get_json()
    assert doc["type"] == "thumbnails"
    assert doc["item"] == {"media_file_id": fid}
    assert doc["params"] == {"duration_s": 1400.0, "hdr": False, "width": 320,
                             "cols": 10, "rows": 10, "interval_s": 10}
    # 1400 s at a sheet of 100 pictures every 10 s makes two sheets
    blobs = [_sheet_jpeg((30, 60, 90)), _sheet_jpeg((90, 60, 30))]
    for i, blob in enumerate(blobs):
        r = _upload(a, doc["job_id"], f"{i}.jpg", blob)
        assert r.status_code == 200, r.get_data(as_text=True)
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _sheet_manifest(blobs))
    assert r.status_code == 200, r.get_data(as_text=True)
    placed = tmp_path / "Movies" / "Film.trickplay" / "320 - 10x10"
    assert (placed / "0.jpg").read_bytes() == blobs[0]
    assert (placed / "1.jpg").read_bytes() == blobs[1]
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        row = conn.execute("SELECT status, location, bytes FROM video_preview_thumbs").fetchone()
    assert row[0] == "done" and row[1] == "beside" and row[2] == sum(len(b) for b in blobs)


def test_thumbnails_bad_hash_is_discarded_with_a_strike(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    blobs = [_sheet_jpeg((30, 60, 90)), _sheet_jpeg((90, 60, 30))]
    for i, blob in enumerate(blobs):
        assert _upload(a, doc["job_id"], f"{i}.jpg", blob).status_code == 200
    body = _sheet_manifest(blobs)
    body["thumbnails"]["sheets"][0]["sha256"] = "0" * 64
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()
    assert not service.staging_dir(doc["job_id"]).exists()
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
        strikes = conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0]
    assert job[0] == "expired" and strikes >= 1


def test_thumbnails_upload_caps(admin, tmp_path, video_clean, monkeypatch):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    monkeypatch.setattr(service, "SHEET_NAME_MAX_BYTES", 10)
    r = _upload(a, doc["job_id"], "0.jpg", JPEG)
    assert r.status_code == 413
    assert not service.staging_dir(doc["job_id"]).exists()
    r = _upload(a, doc["job_id"], "evil.jpg", JPEG)
    assert r.status_code in (400, 413)


def test_thumbnails_a_worker_could_not_make_stay_in_the_servers_queue(admin, tmp_path, video_clean):
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    assert _upload(a, doc["job_id"], "0.jpg", JPEG).status_code == 200
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/fail",
             {"error": "ffmpeg died"})
    assert r.status_code == 200
    assert not service.staging_dir(doc["job_id"]).exists()
    from core.video.markers import store as markers_store
    from core.video.preview_thumbs_job import ThumbsJob
    with markers_store.connect(video_clean) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_preview_thumbs").fetchone()[0] == 0
    assert int(ThumbsJob(video_clean).next_item()["id"]) == fid
    service._resting.clear()
    assert claim_as(a, ["thumbnails"]).status_code == 204


def test_local_thumbs_job_skips_a_claimed_video(admin, tmp_path, video_clean):
    fid, path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    _fid2, _p2 = _video_file(video_clean, tmp_path, "Other.mkv", movie_title="Other")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    claimed = doc["item"]["media_file_id"]
    from core.video.preview_thumbs_job import ThumbsJob
    job = ThumbsJob(video_clean)
    row = job.next_item()
    assert row is not None and int(row["id"]) != claimed


# ── cross-type behaviour ──────────────────────────────────────────────

def test_claim_dispatches_in_request_order(admin, tmp_path, video_clean):
    seed_song(tmp_path)
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    r = claim_as(a, ["thumbnails", "loudness"])
    assert r.status_code == 200 and r.get_json()["type"] == "thumbnails"
    b = pair(admin, "b-pc", enable=True)
    r = _claim_until(b, ["loudness", "thumbnails"])
    assert r.status_code == 200 and r.get_json()["type"] == "loudness"
    c = pair(admin, "c-pc", enable=True)
    assert claim_as(c, ["bogus-type"]).status_code == 204


def test_analysis_claim_does_not_block_other_types(admin, tmp_path, video_clean):
    seed_song(tmp_path)
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["analysis"]).get_json()
    assert doc["type"] == "analysis"
    b = pair(admin, "b-pc", enable=True)
    r = claim_as(b, ["markers"])
    assert r.status_code == 200  # a different item space entirely
    # and the same song under a different type is a different claim:
    # a loudness lease on it does not collide with the analysis lease
    c = pair(admin, "c-pc", enable=True)
    held = _claim_loudness_holding(c, {doc["item"]["file_id"]})
    assert held is not None and held["item"]["file_id"] == doc["item"]["file_id"]


def test_per_type_switches_in_settings(admin, tmp_path, video_clean):
    seed_song(tmp_path)
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    r = admin.patch("/api/workers/settings", json={"markers_enabled": False})
    assert r.status_code == 200 and r.get_json()["markers_enabled"] is False
    assert admin.get("/api/workers").get_json()["markers_enabled"] is False
    assert claim_as(a, ["markers"]).status_code == 204
    # other types unaffected (asked until the feeder's walk gets past
    # the unreachable files earlier tests left in the shared backlog)
    assert _claim_until(a, ["loudness"]).status_code == 200
    admin.patch("/api/workers/settings", json={"markers_enabled": True})


# ── Phase 2 fix pass: the legacy live-item index ─────────────────────

def test_two_workers_hold_markers_and_thumbnails_on_different_files(admin, tmp_path, video_clean):
    """video jobs all carry file_id 0: under Phase 1's (job_type,
    file_id) live index only one markers and one thumbnails job could
    be live server-wide. (job_type, item_key) governs now, so two
    workers hold the same type on different files at once."""
    _sid, _eps, files = _show_with_episodes(video_clean, tmp_path, episodes=2)
    a = pair(admin, "a-pc", enable=True)
    b = pair(admin, "b-pc", enable=True)
    doc_a = claim_as(a, ["markers"]).get_json()
    doc_b = claim_as(b, ["markers"]).get_json()
    assert doc_a["item"]["media_file_id"] != doc_b["item"]["media_file_id"]
    assert {doc_a["item"]["media_file_id"], doc_b["item"]["media_file_id"]} == set(files)
    with DB._get_connection() as conn:
        live = conn.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_type = 'markers' "
                            "AND state = 'claimed'").fetchone()[0]
    assert live == 2
    _video_file(video_clean, tmp_path, "One.mkv", movie_title="One")
    _video_file(video_clean, tmp_path, "Two.mkv", movie_title="Two")
    # a and b still hold their markers leases (§5.2: one job each), so
    # the thumbnails pair is two fresh workers
    c = pair(admin, "c-pc", enable=True)
    d = pair(admin, "d-pc", enable=True)
    doc_c = claim_as(c, ["thumbnails"]).get_json()
    doc_d = claim_as(d, ["thumbnails"]).get_json()
    assert doc_c["item"]["media_file_id"] != doc_d["item"]["media_file_id"]
    with DB._get_connection() as conn:
        live = conn.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_type = 'thumbnails' "
                            "AND state = 'claimed'").fetchone()[0]
    assert live == 2


def test_phase1_index_migration_keeps_inflight_claim_and_exclusivity(admin):
    """a Phase-1-shaped database: the old index present, a live claim
    under it. ensure_tables (twice) drops the index, the in-flight
    claim survives, different items claim concurrently, and the same
    item stays exclusive through item_key."""
    now = time.time()
    with DB._get_connection() as conn:
        store.ensure_tables(conn.cursor())
        conn.execute("CREATE UNIQUE INDEX idx_worker_jobs_live_item "
                     "ON worker_jobs (job_type, file_id) WHERE state = 'claimed'")
        conn.execute(
            "INSERT INTO worker_jobs (id, job_type, file_id, track_id, worker_id, state, "
            "claimed_at, lease_expires_at, created_at, media_file_id, item_key) "
            "VALUES ('legacyjob', 'markers', 0, 0, 999, 'claimed', ?, ?, ?, 11, '11')",
            (now, now + 600, now))
        conn.commit()
        store.ensure_tables(conn.cursor())
        store.ensure_tables(conn.cursor())
        conn.commit()
        names = {r[1] for r in conn.execute(
            "SELECT * FROM sqlite_master WHERE type = 'index' AND tbl_name = 'worker_jobs'")}
    assert "idx_worker_jobs_live_item" not in names
    assert "idx_worker_jobs_live_item_key" in names
    j1 = store.claim_job(DB, worker_id=1001, job_type="markers", media_file_id=22, now=now)
    j2 = store.claim_job(DB, worker_id=1002, job_type="markers", media_file_id=33, now=now)
    assert j1 is not None and j2 is not None
    # the same item is still exclusive, now through item_key
    j3 = store.claim_job(DB, worker_id=1003, job_type="markers", media_file_id=22, now=now)
    assert j3 is None
    legacy = store.job_by_id(DB, "legacyjob")
    assert legacy is not None and legacy["state"] == "claimed"


# ── Phase 2 fix pass: markers results tied to reality ────────────────

def _markers_refusal_setup(admin, tmp_path, video_clean):
    _sid, _eps, files = _show_with_episodes(video_clean, tmp_path, episodes=1)
    a = pair(admin, "a-pc", enable=True)
    return a, files[0]


def _assert_markers_refused(a, doc, body, video_clean):
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_audio_fingerprints").fetchone()[0] == 0
        states = conn.execute("SELECT status FROM video_analysis_state "
                              "WHERE task = 'markers'").fetchall()
    assert all(s[0] != "done" for s in states)
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
        strikes = conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0]
    assert job[0] == "expired" and strikes >= 1


def test_markers_visual_out_of_file_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": -100.0, "end": 999999.0, "confidence": 1.0})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_visual_before_the_tail_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    # in-file and ordered, but credits at 7% of the file is not a span
    # find_credits can produce (an episode's start at 55% at the least)
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 100.0, "end": 300.0, "confidence": 0.9})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_visual_post_credits_unordered_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1200.0, "confidence": 0.8,
                                 "post_credits": [1300.0, 1250.0]})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_visual_confidence_over_the_scan_cap_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1400.0, "confidence": 1.0})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_print_offset_out_of_range_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"])
    body["markers"]["prints"]["tail"]["offset"] = 1e9
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_print_geometry_mismatch_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"])
    # 50 s of fingerprint beside 400 s of envelope: not from the same sound
    rng = np.random.default_rng(7)
    body["markers"]["prints"]["head"] = _print_blob(400, 30000, 0.0, rng)
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_print_longer_than_its_window_is_refused(admin, tmp_path, video_clean):
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"])
    body["markers"]["prints"]["head"] = _print_blob(6000, 55700, 0.0, np.random.default_rng(7))
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_of_a_soundtrack_that_ends_early_land(admin, tmp_path, video_clean):
    """a local run keeps what sound there is. refused, the same episode went
    out again and again and the strikes switched the worker off"""
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"])
    offset = body["markers"]["prints"]["tail"]["offset"]
    body["markers"]["prints"]["tail"] = _print_blob(400, 3750, offset, np.random.default_rng(7))
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    assert markers_store.state(video_clean, fid)["status"] == "done"


def test_markers_episode_with_a_silent_end_lands(admin, tmp_path, video_clean):
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"], regions=("head",))
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    assert set(markers_store.prints(video_clean, [fid])[fid]) == {"head"}


def test_a_films_markers_name_no_algorithm(admin, tmp_path, video_clean):
    """a film is looked at, never fingerprinted, so neither a local run nor
    the worker says which algorithm made its prints. every film was refused"""
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film", runtime=6000)
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(duration=6000.0, algo=None, regions=(),
                         visual={"start": 5600.0, "end": 6000.0, "confidence": 0.9})
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    st = markers_store.state(video_clean, fid)
    assert st["status"] == "done" and st["result"]["algo"] is None
    with markers_store.connect(video_clean) as conn:
        assert [r[0] for r in conn.execute("SELECT kind FROM video_segments")] == ["credits"]


def test_markers_movie_carrying_prints_is_refused(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["markers"]).get_json()
    assert doc["params"]["is_movie"] is True
    body = _markers_body(algo=doc["params"]["algo"])  # a movie is visual only
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_valid_visual_lands(admin, tmp_path, video_clean):
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1400.0, "confidence": 0.9,
                                 "post_credits": None})
    body["markers"]["visual"].pop("post_credits")
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    st = markers_store.state(video_clean, fid)
    assert st["status"] == "done"


# ── Phase 2 fix pass: thumbnails landing and staging ─────────────────

def _thumbs_claim_with_sheets(admin, tmp_path, video_clean, blobs=None):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    blobs = blobs if blobs is not None else [_sheet_jpeg((30, 60, 90)),
                                              _sheet_jpeg((90, 60, 30))]
    for i, blob in enumerate(blobs):
        assert _upload(a, doc["job_id"], f"{i}.jpg", blob).status_code == 200
    return a, doc, blobs


def test_thumbnails_infinite_duration_is_a_clean_refusal(admin, tmp_path, video_clean):
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean)
    body = _sheet_manifest(blobs)
    body["thumbnails"]["duration_s"] = float("inf")
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400, r.get_data(as_text=True)  # never a 500
    assert not service.staging_dir(doc["job_id"]).exists()
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert job[0] == "expired"  # released, not stranded in 'claimed'


def test_thumbnails_duration_off_the_pin_is_refused(admin, tmp_path, video_clean):
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean)
    body = _sheet_manifest(blobs)
    body["thumbnails"]["duration_s"] = 900.0  # the pin says 1400
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()


def test_thumbnails_wrong_sheet_geometry_is_refused(admin, tmp_path, video_clean):
    small = [_sheet_jpeg((1, 2, 3), w=100, h=100), _sheet_jpeg((4, 5, 6), w=100, h=100)]
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean, blobs=small)
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _sheet_manifest(blobs))
    assert r.status_code == 400
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()
    assert not service.staging_dir(doc["job_id"]).exists()
    with DB._get_connection() as conn:
        strikes = conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0]
    assert strikes >= 1


def test_thumbnails_missing_a_sheet_of_the_set_is_refused(admin, tmp_path, video_clean):
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean)
    body = _sheet_manifest(blobs[:1])  # the geometry makes two sheets
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 400
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()


def test_thumbnails_existing_set_is_not_overwritten(admin, tmp_path, video_clean):
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean)
    # a set appears beside the file while the job is out
    sheet_dir = tmp_path / "Movies" / "Film.trickplay" / "320 - 10x10"
    sheet_dir.mkdir(parents=True)
    keep = _sheet_jpeg((200, 200, 200))
    (sheet_dir / "0.jpg").write_bytes(keep)
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _sheet_manifest(blobs))
    assert r.status_code == 200, r.get_data(as_text=True)
    assert (sheet_dir / "0.jpg").read_bytes() == keep  # untouched
    assert not (sheet_dir / "1.jpg").exists()
    assert not service.staging_dir(doc["job_id"]).exists()
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        row = conn.execute("SELECT status, location FROM video_preview_thumbs").fetchone()
    assert row[0] == "done" and row[1] == "beside"
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert job[0] == "done"


def test_staged_sheets_are_swept_when_the_lease_expires(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    assert _upload(a, doc["job_id"], "0.jpg", _sheet_jpeg()).status_code == 200
    staged = service.staging_dir(doc["job_id"])
    assert (staged / "0.jpg").exists()
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_jobs SET lease_expires_at = ? WHERE id = ?",
                     (time.time() - 1, doc["job_id"]))
        conn.commit()
    # the sweep rides the claim route: the next claim, from anyone,
    # takes the dead job's staging with it
    b = pair(admin, "b-pc", enable=True)
    claim_as(b, ["loudness"])
    assert not staged.exists()


def test_staged_sheets_are_swept_on_revocation(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    assert _upload(a, doc["job_id"], "0.jpg", _sheet_jpeg()).status_code == 200
    staged = service.staging_dir(doc["job_id"])
    assert (staged / "0.jpg").exists()
    r = admin.delete(f"/api/workers/{a[2]['id']}")
    assert r.status_code == 200
    assert not staged.exists()


def test_bad_sheet_name_keeps_the_staged_sheets(admin, tmp_path, video_clean):
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    blob = _sheet_jpeg()
    assert _upload(a, doc["job_id"], "0.jpg", blob).status_code == 200
    r = _upload(a, doc["job_id"], "evil.jpg", blob)
    assert r.status_code == 400
    staged = service.staging_dir(doc["job_id"])
    assert (staged / "0.jpg").read_bytes() == blob  # the good sheet stands
    with DB._get_connection() as conn:
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert job[0] == "claimed"  # and the job with it


# ── Phase 2 fix pass: the raised body cap's exact shape ──────────────

def test_body_cap_only_for_the_real_sheet_path():
    from core.workers import auth
    assert auth.body_cap("/api/workers/jobs/abc123/result-file/0.jpg") == auth.MAX_RESULT_FILE_BODY
    assert auth.body_cap("/api/workers/jobs/abc123/result-file/12.jpg") == auth.MAX_RESULT_FILE_BODY
    # the words appearing anywhere else in a path earn nothing: the
    # cap is matched in the gate before the signer is known
    for junk in ("/api/workers/heartbeat/result-file/",
                 "/api/workers/jobs/result-file/claim",
                 "/api/workers/jobs/abc/result-file/0.png",
                 "/api/workers/jobs/abc/result-file/0.jpg/extra",
                 "/api/workers/jobs/abc/result-file/",
                 "/api/workers/jobs/abc/result/more",
                 "/api/workers/heartbeat",
                 "/api/workers/jobs/claim"):
        assert auth.body_cap(junk) == auth.MAX_BODY, junk


# ── Phase 2 fix pass: markers_on semantics, loudness ranges ──────────

def test_loudness_quiet_measurement_lands_without_a_strike(admin, tmp_path):
    _t, file_id, _p = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_loudness_holding(a, {file_id})
    assert doc is not None
    # a legitimately quiet file: integrated -50, true peak -40 — a
    # measurement under the widened ranges, not a bad result
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             {"loudness": {"integrated_lufs": -50.0, "true_peak_db": -40.0,
                           "analyzer_version": 1}})
    assert r.status_code == 200, r.get_data(as_text=True)
    with DB._get_connection() as conn:
        row = conn.execute("SELECT source, integrated_lufs FROM lib2_track_analysis "
                           "WHERE file_id = ?", (file_id,)).fetchone()
        strikes = conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0]
        job = conn.execute("SELECT state FROM worker_jobs WHERE id = ?",
                           (doc["job_id"],)).fetchone()
    assert row is not None and row[0] == "measured" and row[1] == -50.0
    assert job[0] == "done" and strikes == 0


def test_markers_on_matches_markerjob_enabled(admin, tmp_path, video_clean):
    """the remote predicate reads the switch the way MarkerJob does:
    on only for the exact stored "1" (unset defaults to on)."""
    from core.video.markers.job import MarkerJob
    for value, want in (("1", True), ("0", False), ("true", False),
                        ("yes", False), ("on", False), ("2", False)):
        video_clean.set_setting("video_markers_enabled", value)
        assert MarkerJob(video_clean).enabled() is want
        assert service.markers_on() is want, value
    video_clean.set_setting("video_markers_enabled", "1")

def test_empty_feeder_does_not_sweep_leases(admin, monkeypatch):
    from core.workers import store
    worker = pair(admin, "idle", enable=True)
    sweeps = []
    monkeypatch.setattr(store, "expire_leases", lambda *a, **k: sweeps.append(1))
    assert ask(worker).status_code == 204
    assert sweeps == []


def test_feeder_releases_database_before_checking_storage(admin, tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3
    import time

    from core.workers import service

    seed_song(tmp_path, "local")
    worker = pair(admin, "storage", enable=True)
    original = DB._get_connection
    opened = []

    def connect():
        conn = original()
        opened.append(conn)
        return conn

    monkeypatch.setattr(DB, "_get_connection", connect)
    with closing(service._candidates(DB, now=time.time())) as rows:
        assert next(rows)["path"]
        for conn in opened:
            with pytest.raises(sqlite3.ProgrammingError):
                conn.execute("SELECT 1")
    assert ask(worker).status_code == 200


# ── Final fix pass: visual post_credits, sheet tile height, sweep ────

def test_markers_visual_detached_post_credits_is_refused(admin, tmp_path, video_clean):
    """find_credits only ever emits post_credits starting exactly at
    the visual end; a span floating 100 s past it was believed and
    became a credits segment [1000, 1300] over a scene that is not
    credits. now: refused, a strike, and no segment written."""
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1200.0, "confidence": 0.8,
                                 "post_credits": [1300.0, 1390.0]})
    _assert_markers_refused(a, doc, body, video_clean)
    from core.video.markers import store as markers_store
    with markers_store.connect(video_clean) as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_segments").fetchone()[0] == 0


def test_markers_visual_attached_post_credits_lands(admin, tmp_path, video_clean):
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1300.0, "confidence": 0.8,
                                 "post_credits": [1300.0, 1390.0]})
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    st = markers_store.state(video_clean, fid)
    assert st["status"] == "done"
    assert st["result"]["visual"]["post_credits"] == [1300.0, 1390.0]


def test_markers_visual_confidence_below_the_floor_is_refused(admin, tmp_path, video_clean):
    """the scan's confidence starts at 0.55 by construction; 0.4 is
    not a number it produces."""
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1400.0, "confidence": 0.4})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_visual_ending_before_eof_is_refused(admin, tmp_path, video_clean):
    """with no post-credits scene the scan's end is the end of the
    file itself; a visual ending 200 s early is not its answer."""
    a, _fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1200.0, "confidence": 0.8})
    _assert_markers_refused(a, doc, body, video_clean)


def test_markers_visual_end_past_the_probed_duration_lands(admin, tmp_path, video_clean):
    """the scan decodes 5 s past its span and its end of file is the
    last frame's time when that runs long: an end 2 s past the probed
    duration is a real result, not an out-of-file span."""
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    body = _markers_body(algo=doc["params"]["algo"],
                         visual={"start": 1000.0, "end": 1402.0, "confidence": 0.8})
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", body)
    assert r.status_code == 200, r.get_data(as_text=True)
    from core.video.markers import store as markers_store
    assert markers_store.state(video_clean, fid)["status"] == "done"


def test_thumbnails_strip_sheet_is_refused(admin, tmp_path, video_clean):
    """a 3200x10 sheet is a whole number of tile rows only because
    each tile is 1 px tall; the generator's tiles are a real stream
    scaled to 320 wide, never 1 px."""
    strip = [_sheet_jpeg((1, 2, 3), w=3200, h=10), _sheet_jpeg((4, 5, 6), w=3200, h=10)]
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean, blobs=strip)
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _sheet_manifest(blobs))
    assert r.status_code == 400
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()
    assert not service.staging_dir(doc["job_id"]).exists()
    with DB._get_connection() as conn:
        strikes = conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0]
    assert strikes >= 1


def test_a_raising_staging_sweep_does_not_break_claims(admin, tmp_path, monkeypatch):
    seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)

    def boom(db, *, now):
        raise RuntimeError("the cache root is gone")

    monkeypatch.setattr(service, "sweep_staging", boom)
    r = ask(a)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["type"] == "analysis"


def test_a_raising_staging_sweep_does_not_break_revocation(admin, monkeypatch):
    a = pair(admin, "a-pc", enable=True)

    def boom(db, *, now):
        raise RuntimeError("the cache root is gone")

    monkeypatch.setattr(service, "sweep_staging", boom)
    r = admin.delete(f"/api/workers/{a[2]['id']}")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert store.worker_by_id(DB, a[2]["id"])["revoked_at"] is not None


# ── what a worker and this server owe each other ─────────────────────

def test_a_worker_is_on_while_there_is_any_kind_of_work_for_it(admin, video_clean):
    """a server that is all films has song analysis off. its worker heard
    "off" on every heartbeat and never asked for the films"""
    a = pair(admin, "a-pc", enable=True)
    say = lambda kinds: call(a[0], a[1], "POST", "/api/workers/heartbeat",  # noqa: E731
                             {"worker_version": "0.2.0", "capabilities": {"job_types": kinds}}).get_json()["enabled"]
    CFG.set("music_analysis.enabled", False)
    assert say(["analysis", "loudness", "markers", "thumbnails"]) is True
    assert say(["analysis"]) is False  # an older one can do nothing else
    CFG.set("music_analysis.enabled", True)
    assert say(["analysis"]) is True


def test_a_lost_answer_hands_the_same_job_again_whatever_kind_it_is(admin, tmp_path, video_clean):
    """the answer never arrived, so the worker asks for anything at all. it
    used to get the film as a song to analyse"""
    seed_song(tmp_path)
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    first = claim_as(a, ["thumbnails"]).get_json()
    assert _upload(a, first["job_id"], "7.jpg", JPEG).status_code == 200
    again = claim_as(a, ["analysis", "loudness", "markers", "thumbnails"]).get_json()
    assert again == first
    assert not service.staging_dir(first["job_id"]).exists()  # its sheets start over
    # switched off meanwhile: that job is over, and the next kind gets its turn
    CFG.set("workers.thumbnails.enabled", False)
    assert claim_as(a, ["analysis", "thumbnails"]).get_json()["type"] == "analysis"


def test_watching_is_no_reason_to_hold_a_job_back(admin, tmp_path, video_clean, hear, monkeypatch):
    """this server's own background work stops for a stream. taking it over then
    is what the other machine is for: it used to be told there was nothing"""
    from datetime import datetime

    from core.background_work import governor
    seed_song(tmp_path)
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    busy = governor.Pressure(cpu=97.0, playing=3, transcodes=2, cpu_transcodes=2, games=1,
                             stalled_at=time.time())
    gov = governor.Governor(sample=lambda _pids, _at: busy, setting=lambda _k, _d: "night",
                            now=lambda: datetime(2026, 12, 28, 14, 0))
    gov.pressure = busy
    monkeypatch.setattr(governor, "current_governor", lambda: gov)
    assert gov.gate("music-analysis", governor.HEAVY)  # this server keeps out of the way
    for kind in ("analysis", "loudness", "markers", "thumbnails", "hear"):
        a = pair(admin, f"{kind}-pc", enable=True)
        r = _claim_until(a, [kind])
        assert r.status_code == 200 and r.get_json()["type"] == kind, kind


def test_a_film_makes_way_for_a_stream_while_it_is_read(tmp_path, monkeypatch):
    from core.background_work import governor
    path = tmp_path / "film.mkv"
    path.write_bytes(bytes(range(256)) * 4096)
    assert b"".join(service.paced(str(path), 100, 5000)) == path.read_bytes()[100:5100]
    naps = []
    pressed = iter([True, True, False] + [False] * 20)
    monkeypatch.setattr(governor, "playback_struggling", lambda: next(pressed))
    monkeypatch.setattr(service.time, "sleep", naps.append)
    assert b"".join(service.paced(str(path), 0, path.stat().st_size)) == path.read_bytes()
    assert naps == [0.5, 0.5]
    # somebody plays, and nothing's wrong: 20 mb a second is plenty for a worker
    naps.clear()
    monkeypatch.setattr(governor, "playback_struggling", lambda: False)
    monkeypatch.setattr(governor, "somebody_plays", lambda: True)
    assert b"".join(service.paced(str(path), 0, path.stat().st_size)) == path.read_bytes()
    assert sum(naps) == pytest.approx(path.stat().st_size / service._BESIDE_A_STREAM, rel=0.5)


def test_a_stream_struggles_when_a_player_ran_dry_not_when_the_cpu_is_busy(monkeypatch):
    from core.background_work import governor
    mode = ["smart"]
    gov = governor.Governor(sample=lambda _pids, _at: governor.Pressure(), setting=lambda _k, _d: mode[0])
    monkeypatch.setattr(governor, "current_governor", lambda: gov)
    gov.pressure = governor.Pressure(cpu=99.0, playing=2, cpu_transcodes=2, games=1)
    assert governor.playback_struggling() is False
    assert governor.somebody_plays() is True
    gov.pressure = governor.Pressure(playing=1, stalled_at=time.time() - 10)
    assert governor.playback_struggling() is True
    mode[0] = "always"
    assert governor.playback_struggling() is False
    gov.pressure = governor.Pressure(playing=1, stalled_at=time.time() - governor.STALL_HOLD - 5)
    mode[0] = "smart"
    assert governor.playback_struggling() is False
    gov.pressure = governor.Pressure()
    assert governor.somebody_plays() is False


# ── the fingerprints for hear ─────────────────────────────────────────

class _HearNode:
    """a MetaSync that keeps what it's given, or isn't there"""

    def __init__(self):
        self.there, self.takes, self.got = True, True, []

    def status(self):
        return (True, {"tracks": len(self.got)}) if self.there else (False, {"error": "node_unreachable"})

    def ingest(self, **kw):
        if not (self.there and self.takes):
            return False, {"error": "node_unreachable" if not self.there else "blob too large"}
        self.got.append(kw)
        return True, {}


@pytest.fixture()
def hear(monkeypatch):
    """this server's own hear job with a made-up MetaSync, and every song
    seeded earlier done, so what's on offer is what the test seeds"""
    from core.hear import store as hear_store, worker as hear_worker
    hear_store.ensure_tables(DB)
    with DB._get_connection() as conn:
        conn.execute("DELETE FROM lib2_hear_fingerprints")
        conn.execute("INSERT OR REPLACE INTO lib2_hear_fingerprints (track_id, file_id, format_version, "
                     "fingerprinted_at) SELECT track_id, id, 1, ? FROM lib2_track_files", (time.time(),))
        conn.commit()
    node = _HearNode()

    class Settings:
        def get(self, key, default=None):
            return True if key == hear_worker.ENABLED_KEY else CFG.get(key, default)

    own = hear_worker.HearFingerprintWorker(DB, Settings(), extract=lambda p: (b"x", 1), ingest=node.ingest,
                                            gate=lambda: "somebody is watching", node=node.status)
    own.metasync = node
    monkeypatch.setattr(service, "_hear_worker", lambda: own)
    CFG.set("workers.hear.enabled", True)
    yield own
    CFG.set("workers.hear.enabled", True)


def _print(n=40):
    from core.hear import fpv1
    return fpv1.encode_blob(np.arange(n, dtype="<u4"), np.arange(n, dtype="<u4"))


def _hear_answer(a, job, blob, version=1):
    return call(a[0], a[1], "POST", f"/api/workers/jobs/{job['job_id']}/result",
                {"hear": {"format_version": version, "blob": base64.b64encode(blob).decode()}})


def _ask_hear(a, many=8, types=("hear",)):
    return call(a[0], a[1], "POST", "/api/workers/jobs/claim", {"types": list(types), "max_jobs": many})


def test_a_machine_gets_several_fingerprints_at_once(admin, tmp_path, hear):
    from core.hear import store as hear_store
    songs = [seed_song(tmp_path, f"hum {n}") for n in range(store.HEAR_AT_ONCE + 2)]
    a = pair(admin, "a-pc", enable=True)
    jobs = _ask_hear(a, 99).get_json()["jobs"]
    assert len(jobs) == store.HEAR_AT_ONCE
    # newest first, as this server's own job goes
    assert [j["item"]["track_id"] for j in jobs] == [s[0] for s in reversed(songs)][:store.HEAR_AT_ONCE]
    assert all(j["type"] == "hear" and j["params"] == {"format_version": 1} for j in jobs)
    got = call(a[0], a[1], "GET", jobs[3]["input"]["url"])
    assert got.status_code == 200 and got.data == songs[-4][2].read_bytes()
    # the answer got lost: the same ones, not more
    assert [j["job_id"] for j in _ask_hear(a).get_json()["jobs"]] == [j["job_id"] for j in jobs]
    # nobody else gets those, this server's own job neither
    b = pair(admin, "b-pc", enable=True)
    rest = _ask_hear(b).get_json()["jobs"]
    assert {j["item"]["track_id"] for j in rest} == {songs[0][0], songs[1][0]}
    with DB._get_connection() as conn:
        assert hear._pick(conn) is None
    blob = _print()
    r = _hear_answer(a, jobs[0], blob)
    assert r.status_code == 200, r.get_data(as_text=True)
    kept = hear.metasync.got[0]
    assert kept["blob"] == blob and kept["track_id"] == songs[-1][0]
    assert kept["title"] == songs[-1][2].stem and kept["artist"] == "The Testers"
    with DB._get_connection() as conn:
        done = hear_store.state_for(conn, songs[-1][0])
    assert done["landmarks"] == 40 and done["error"] is None and done["file_id"] == songs[-1][1]
    assert _hear_answer(a, jobs[0], blob).status_code == 403  # once is enough
    assert hear.stats["fingerprinted"] == 1


def test_other_work_stays_one_at_a_time(admin, tmp_path, hear):
    seed_song(tmp_path, "one")
    seed_song(tmp_path, "two")
    a = pair(admin, "a-pc", enable=True)
    song = _ask_hear(a, types=("analysis", "hear")).get_json()
    assert song["type"] == "analysis"
    # still holding that one: it's that again, not eight others on top
    assert [j["job_id"] for j in _ask_hear(a).get_json()["jobs"]] == [song["job_id"]]
    # one that asks the old way gets the old answer
    b = pair(admin, "b-pc", enable=True)
    assert claim_as(b, ["hear"]).get_json()["type"] == "hear"


def test_the_one_job_rule_of_an_older_database_makes_room(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "old.db"))
    with db._get_connection() as conn:
        store.ensure_tables(conn.cursor())
        conn.execute("CREATE UNIQUE INDEX idx_worker_jobs_live_worker ON worker_jobs (worker_id) "
                     "WHERE state = 'claimed'")
        conn.commit()
    got = [store.claim_job(db, worker_id=1, job_type="hear", file_id=n, now=100.0) for n in (1, 2)]
    assert all(got)
    assert store.claim_job(db, worker_id=1, job_type="analysis", file_id=3, now=100.0) is None
    assert store.claim_job(db, worker_id=2, job_type="analysis", file_id=3, now=100.0)
    assert store.claim_job(db, worker_id=2, job_type="hear", file_id=4, now=100.0) is None


@pytest.mark.parametrize("blob, version", [
    (b"", 1), (b"FPV1", 1), (b"x" * 400, 1), (_print()[:-3], 1), (_print(), 2)])
def test_a_fingerprint_that_is_none_is_refused(admin, tmp_path, hear, blob, version):
    seed_song(tmp_path, "hum")
    a = pair(admin, "a-pc", enable=True)
    job = _ask_hear(a).get_json()["jobs"][0]
    assert _hear_answer(a, job, blob, version).status_code == 400
    assert hear.metasync.got == []
    assert _ask_hear(a).status_code == 204  # not that one again, for this machine
    assert _ask_hear(pair(admin, "b-pc", enable=True)).status_code == 200


def test_an_hour_long_mix_fits(admin, tmp_path, hear):
    seed_song(tmp_path, "mix")
    a = pair(admin, "a-pc", enable=True)
    job = _ask_hear(a).get_json()["jobs"][0]
    assert _hear_answer(a, job, _print(250_000)).status_code == 200
    assert len(hear.metasync.got[0]["blob"]) > 2_000_000


def test_metasync_going_off_costs_neither_the_song_nor_the_machine(admin, tmp_path, hear):
    from core.hear import store as hear_store
    track_id, _fid, _path = seed_song(tmp_path, "hum")
    a = pair(admin, "a-pc", enable=True)
    job = _ask_hear(a).get_json()["jobs"][0]
    hear.metasync.there = False
    assert _hear_answer(a, job, _print()).status_code == 200
    with DB._get_connection() as conn:
        assert hear_store.state_for(conn, track_id) is None
        assert conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0] == 0
    assert _ask_hear(a).status_code == 204  # nowhere to put it: no work
    hear.metasync.there = True
    assert _ask_hear(a).status_code == 204  # and it isn't asked every few seconds
    hear.wake()
    assert _ask_hear(a).get_json()["jobs"][0]["item"]["track_id"] == track_id
    # MetaSync won't have this one: the song's trouble, as when it's done here
    hear.metasync.takes = False
    job = _ask_hear(a).get_json()["jobs"][0]
    assert _hear_answer(a, job, _print()).status_code == 200
    with DB._get_connection() as conn:
        assert "blob too large" in hear_store.state_for(conn, track_id)["error"]


def test_the_fingerprints_stop_where_they_were_switched_off(admin, tmp_path, hear, monkeypatch):
    seed_song(tmp_path, "hum")
    a = pair(admin, "a-pc", enable=True)
    beat = lambda: call(a[0], a[1], "POST", "/api/workers/heartbeat",  # noqa: E731
                        {"worker_version": "0.3.0", "capabilities": {"job_types": ["hear"]}}).get_json()["enabled"]
    assert beat() is True
    r = admin.patch("/api/workers/settings", json={"hear_enabled": False})
    assert r.get_json()["hear_enabled"] is False
    assert admin.get("/api/workers").get_json()["hear_enabled"] is False
    assert _ask_hear(a).status_code == 204 and beat() is False
    admin.patch("/api/workers/settings", json={"hear_enabled": True})
    hear.paused = True
    assert _ask_hear(a).status_code == 204
    hear.paused = False
    monkeypatch.setattr(hear, "why_off", lambda: "switched off")
    assert _ask_hear(a).status_code == 204 and beat() is False
    monkeypatch.setattr(hear, "why_off", lambda: None)
    assert _ask_hear(a).status_code == 200


def test_a_song_nobody_can_read_is_passed_over(admin, tmp_path, hear):
    _t, _f, there = seed_song(tmp_path, "there")
    _t, _f, gone = seed_song(tmp_path, "gone")
    gone.unlink()
    a = pair(admin, "a-pc", enable=True)
    jobs = _ask_hear(a).get_json()["jobs"]
    assert len(jobs) == 1 and jobs[0]["input"]["size_bytes"] == there.stat().st_size


def test_the_status_says_another_computer_is_at_it(admin, tmp_path, hear, monkeypatch):
    from api import background_work as bw
    track_id, _fid, path = seed_song(tmp_path, "hum")
    job = {"key": "hear-fingerprints", "state": "waiting", "why": "somebody is watching", "item": {}}
    assert bw._with_help(job, "hear") == job
    a = pair(admin, "spare-pc", enable=True)
    assert _ask_hear(a).status_code == 200
    helped = bw._with_help(job, "hear")
    assert helped["state"] == "working" and helped["why"] is None and helped["verb"] == "On spare-pc"
    assert helped["item"]["title"] == path.stem
    assert bw._with_help({**job, "state": "paused"}, "hear")["state"] == "paused"
    assert bw._with_help(job, "analysis") == job


def test_a_film_is_read_in_ranges(admin, tmp_path, video_clean):
    _fid, path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film", size=5000)
    path.write_bytes(bytes(i % 251 for i in range(5000)))
    a = pair(admin, "a-pc", enable=True)
    url = claim_as(a, ["markers"]).get_json()["input"]["url"]
    whole = call(a[0], a[1], "GET", url)
    assert whole.status_code == 200 and whole.get_data() == path.read_bytes()
    headers = {**signed(a[0], a[1], "GET", url), "Range": "bytes=1000-1999"}
    part = client.get(url, headers=headers)
    assert part.status_code == 206 and part.get_data() == path.read_bytes()[1000:2000]
    assert part.headers["Content-Range"] == "bytes 1000-1999/5000"
    assert part.headers["Content-Length"] == "1000"


def test_a_youtube_video_can_be_read_too(admin, tmp_path, video_clean):
    """it's no film and no episode, so the markers' resolver doesn't know it"""
    fid, path = _video_file(video_clean, tmp_path, "Clip.mp4", movie_title="Clip")
    with video_clean._get_connection() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("UPDATE media_files SET video_id = 1, movie_id = NULL WHERE id = ?", (fid,))
        conn.commit()
    a = pair(admin, "a-pc", enable=True)
    doc = claim_as(a, ["thumbnails"]).get_json()
    assert doc["item"] == {"media_file_id": fid}
    assert call(a[0], a[1], "GET", doc["input"]["url"]).get_data() == path.read_bytes()


@pytest.mark.parametrize("seconds, sheets", [(995, 1), (1001, 1), (1004, 1), (1009, 2), (2003, 2), (2007, 3)])
def test_as_many_sheets_as_ffmpeg_makes_are_right(seconds, sheets):
    """counted off real videos of these lengths. one in two hundred makes a
    sheet less than one picture every ten seconds adds up to"""
    fewest, most, *_ = service._expected_sheets({"duration_s": float(seconds)}, float(seconds))
    assert fewest <= sheets <= most and most - fewest <= 1


def test_sheets_for_a_library_switched_off_meanwhile_are_let_go(admin, tmp_path, video_clean):
    a, doc, blobs = _thumbs_claim_with_sheets(admin, tmp_path, video_clean)
    CFG.set("video_thumbs.enabled", False)
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", _sheet_manifest(blobs))
    assert r.status_code == 200
    assert not (tmp_path / "Movies" / "Film.trickplay").exists()
    assert not service.staging_dir(doc["job_id"]).exists()
    with DB._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM worker_strikes").fetchone()[0] == 0


def test_the_video_this_server_is_on_is_not_offered_too(admin, tmp_path, video_clean, monkeypatch):
    from types import SimpleNamespace

    from core.video import preview_thumbs_job as J
    fid, _path = _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")
    a = pair(admin, "a-pc", enable=True)
    monkeypatch.setattr(J, "_job", SimpleNamespace(db=video_clean, paused=False, current={"file_id": fid}))
    assert claim_as(a, ["thumbnails"]).status_code == 204
    J._job.current = None
    service._resting.clear()
    J._job.paused = True  # paused by the owner: on every machine
    assert claim_as(a, ["thumbnails"]).status_code == 204
    J._job.paused = False
    assert claim_as(a, ["thumbnails"]).status_code == 200


def test_films_out_of_reach_do_not_hide_the_rest(admin, tmp_path, video_clean):
    """a drive that's off holds the newest thirty films"""
    old, _path = _video_file(video_clean, tmp_path, "Old.mkv", movie_title="Old", added="2020-01-01 10:00:00")
    for n in range(30):
        _fid, path = _video_file(video_clean, tmp_path, f"New {n}.mkv", movie_title=f"New {n}")
        path.unlink()
    a = pair(admin, "a-pc", enable=True)
    for kind in ("markers", "thumbnails"):
        got = claim_as(a, [kind])
        assert got.status_code == 200 and got.get_json()["item"] == {"media_file_id": old}, kind
        call(a[0], a[1], "POST", f"/api/workers/jobs/{got.get_json()['job_id']}/fail", {"error": "yielded"})


def test_a_drive_that_is_off_is_asked_after_less_and_less(admin, tmp_path, video_clean, monkeypatch):
    for n in range(3):
        _video_file(video_clean, tmp_path, f"New {n}.mkv", movie_title=f"New {n}")[1].unlink()
    monkeypatch.setattr(service, "_MAX_PASSED", 1)
    a = pair(admin, "a-pc", enable=True)
    waits, now = [], time.time()
    row = store.worker_by_id(DB, a[2]["id"])
    for _ in range(4):
        assert service.offer_job(DB, CFG, row, "markers", now=now) is None
        until = service._resting[("markers", a[2]["id"])][2]
        waits.append(round(until - now))
        now = until + 1
    assert waits == [60, 120, 180, 600]  # and once it has seen them all, it's caught up


def test_an_idle_worker_does_not_walk_the_video_library_every_time(admin, tmp_path, video_clean, monkeypatch):
    from core.video.preview_thumbs_job import ThumbsJob
    looks = []
    whole = ThumbsJob.next_items
    monkeypatch.setattr(ThumbsJob, "next_items", lambda self, **k: looks.append(1) or whole(self, **k))
    a = pair(admin, "a-pc", enable=True)
    for _ in range(4):
        assert claim_as(a, ["thumbnails"]).status_code == 204
    assert len(looks) == 1
    _video_file(video_clean, tmp_path, "Film.mkv", movie_title="Film")  # something new: looked at now
    assert claim_as(a, ["thumbnails"]).status_code == 200


def test_the_next_video_is_looked_for_from_where_it_stopped(admin, tmp_path, video_clean, monkeypatch):
    from core.video import preview_thumbs_job as J
    monkeypatch.setattr(J, "BATCH", 2)
    for n in range(4):
        _video_file(video_clean, tmp_path, f"Film {n}.mkv", movie_title=f"Film {n}", added=f"2020-01-0{9 - n} 10:00:00")
    with video_clean._get_connection() as conn:     # the first two are done
        for r in conn.execute("SELECT relative_path, size_bytes FROM media_files ORDER BY added_at DESC LIMIT 2").fetchall():
            J.record_state(video_clean, r[0].replace("\\", "/").split("/")[-1].lower(), r[1], "done")
    offsets = []
    rows = J.ThumbsJob._rows
    monkeypatch.setattr(J.ThumbsJob, "_rows", lambda self, conn, at: offsets.append(at) or rows(self, conn, at))
    a, b = pair(admin, "a-pc", enable=True), pair(admin, "b-pc", enable=True)
    one, two = (claim_as(w, ["thumbnails"]).get_json()["item"]["media_file_id"] for w in (a, b))
    assert one != two
    assert offsets == [0, 2], "not from the first video again"


def test_films_its_ffmpeg_cannot_read_are_not_given_to_a_worker(admin, tmp_path, video_clean):
    h264, _p = _video_file(video_clean, tmp_path, "Old.mkv", movie_title="Old", added="2020-01-01 10:00:00")
    ids = [_video_file(video_clean, tmp_path, f"New {n}.mkv", movie_title=f"New {n}")[0] for n in range(3)]
    with video_clean._get_connection() as conn:
        for fid, codec in zip([h264, *ids], ["h264", "HEVC", "x265", "hevc"], strict=True):
            conn.execute("UPDATE media_files SET video_codec = ? WHERE id = ?", (codec, fid))
        conn.commit()
    a = pair(admin, "fedora", enable=True)
    b = pair(admin, "windows", enable=True)
    for w, codecs in ((a, {"h264": True, "hevc": False}), (b, {"h264": True, "hevc": True})):
        call(w[0], w[1], "POST", "/api/workers/heartbeat",
             {"worker_version": "0.2.1", "capabilities": {"video_codecs": codecs}})
    assert claim_as(a, ["markers"]).get_json()["item"] == {"media_file_id": h264}
    assert claim_as(b, ["thumbnails"]).get_json()["item"]["media_file_id"] in ids


def test_find_intros_now_on_a_finished_season_stays_here(admin, tmp_path, video_clean):
    """its fingerprints are current: matching again takes this server a second"""
    from core.video.markers import store as markers_store
    from core.video.markers.job import MarkerJob
    _sid, _eps, files = _show_with_episodes(video_clean, tmp_path, episodes=2)
    a = pair(admin, "a-pc", enable=True)
    for i in range(2):
        doc = claim_as(a, ["markers"]).get_json()
        r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
                 _markers_body(algo=doc["params"]["algo"], vary=i))
        assert r.status_code == 200, r.get_data(as_text=True)
    markers_store.bump(video_clean, files, 100, redo=True)
    service._resting.clear()
    assert claim_as(a, ["markers"]).status_code == 204
    assert MarkerJob(video_clean).next_file() in files


def test_the_media_servers_markers_come_in_with_a_workers_answer(admin, tmp_path, video_clean, monkeypatch):
    from core.video.markers import service as markers_service
    read = []
    monkeypatch.setattr(markers_service, "import_server", lambda _db, ctx: read.append(ctx.file_id) or 0)
    a, fid = _markers_refusal_setup(admin, tmp_path, video_clean)
    doc = claim_as(a, ["markers"]).get_json()
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             _markers_body(algo=doc["params"]["algo"]))
    assert r.status_code == 200 and read == [fid]


def test_a_song_that_already_carries_its_loudness_is_not_measured(admin, tmp_path, monkeypatch):
    from core.library2 import loudness_worker as lw
    _t, tagged, path = seed_song(tmp_path, "tagged")
    _t2, plain, _p2 = seed_song(tmp_path, "plain")
    monkeypatch.setattr(lw, "_own_replaygain", lambda local: (
        {"track_gain": -6.5, "track_peak": 0.9, "album_gain": None, "album_peak": None}
        if local == str(path) else None))
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_loudness_holding(a, {tagged, plain})
    assert doc["item"]["file_id"] == plain
    with DB._get_connection() as conn:
        assert conn.execute("SELECT source, track_gain FROM lib2_track_analysis WHERE file_id = ?",
                            (tagged,)).fetchone()[:] == ("tags", -6.5)


def test_a_clipped_song_is_a_measurement(admin, tmp_path):
    _t, file_id, _p = seed_song(tmp_path)
    a = pair(admin, "a-pc", enable=True)
    doc = _claim_loudness_holding(a, {file_id})
    r = call(a[0], a[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result",
             {"loudness": {"integrated_lufs": 0.8, "true_peak_db": 5.1, "analyzer_version": 1}})
    assert r.status_code == 200, r.get_data(as_text=True)


def test_only_a_paired_worker_may_send_something_big(admin, monkeypatch):
    """the body is read before its signature can be checked, so anyone could
    have the server hold a sheet's worth of junk"""
    from core.workers import auth
    monkeypatch.setattr(auth, "MAX_BODY", 1000)
    path = "/api/workers/jobs/abc/result-file/0.jpg"
    blob = b"x" * 5000
    stranger = make_key()
    r = client.post(path, headers=signed(*stranger, "POST", path, blob), data=blob)
    assert r.status_code == 413
    a = pair(admin, "a-pc", enable=True)
    r = client.post(path, headers=signed(a[0], a[1], "POST", path, blob), data=blob)
    assert r.status_code == 403 and r.get_json()["error"] == "not_your_job"


# ── from where it stopped ─────────────────────────────────────────────

def _claim(who, kind="analysis"):
    r = call(who[0], who[1], "POST", "/api/workers/jobs/claim", {"types": [kind], "max": 1})
    return r.get_json() if r.status_code == 200 else None


def _finish(who, doc):
    r = call(who[0], who[1], "POST", f"/api/workers/jobs/{doc['job_id']}/result", analysis_body())
    assert r.status_code == 200, r.get_data(as_text=True)


def test_the_next_song_is_looked_for_from_where_it_stopped(admin, tmp_path, monkeypatch):
    """every ask began at the newest song and went past all the finished ones:
    1 to 36 seconds for each of 312,000 songs"""
    from core.analysis import worker as analysis
    files = [seed_song(tmp_path, f"song{i}")[1] for i in range(4)]
    a = pair(admin, "a-pc", enable=True)
    walks, histories = [], []
    find, wanted = analysis.next_file, analysis.wanted_files
    monkeypatch.setattr(analysis, "next_file", lambda conn, **k: walks.append((k.get("above"), k.get("below"))) or find(conn, **k))
    monkeypatch.setattr(analysis, "wanted_files", lambda conn, **k: histories.append(1) or wanted(conn, **k))

    first = _claim(a)
    assert first["item"]["file_id"] == files[3] and walks == [(None, None)]
    _finish(a, first)
    walks.clear()
    assert _claim(a)["item"]["file_id"] == files[2]
    assert walks == [(files[3], None), (None, files[3] + 1)]
    assert histories == [1]                 # the whole history was read once


def test_a_new_song_still_comes_before_the_old_ones(admin, tmp_path):
    seed_song(tmp_path, "old0")
    seed_song(tmp_path, "old1")
    a = pair(admin, "a-pc", enable=True)
    _finish(a, _claim(a))
    fresh = seed_song(tmp_path, "fresh")[1]
    assert _claim(a)["item"]["file_id"] == fresh


def test_what_was_passed_over_gets_its_turn_at_the_end(admin, tmp_path):
    """a song another machine held when the walk went by, and gave back"""
    files = [seed_song(tmp_path, f"song{i}")[1] for i in range(3)]
    a, b = pair(admin, "a-pc", enable=True), pair(admin, "b-pc", enable=True)
    held = _claim(a)
    assert held["item"]["file_id"] == files[2]
    doc = _claim(b)
    assert doc["item"]["file_id"] == files[1]
    _finish(b, doc)
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_jobs SET lease_expires_at = ? WHERE id = ?", (time.time() - 1, held["job_id"]))
        conn.commit()
    doc = _claim(b)
    assert doc["item"]["file_id"] == files[0]
    _finish(b, doc)
    assert _claim(b)["item"]["file_id"] == files[2]


def test_the_walk_begins_at_the_top_again_after_a_while(admin, tmp_path):
    files = [seed_song(tmp_path, f"song{i}")[1] for i in range(4)]
    a = pair(admin, "a-pc", enable=True)
    _finish(a, _claim(a))
    _finish(a, _claim(a))
    with DB._get_connection() as conn:      # its analysis is gone, so it needs one again
        conn.execute("DELETE FROM lib2_music_analysis WHERE file_id = ?", (files[3],))
        conn.commit()
    doc = _claim(a)
    assert doc["item"]["file_id"] == files[1]
    _finish(a, doc)
    service._places[store.JOB_ANALYSIS]["until"] = time.time() - 1
    assert _claim(a)["item"]["file_id"] == files[3]


def test_loudness_goes_on_from_where_it_stopped_too(admin, tmp_path, monkeypatch):
    from core.library2 import loudness_worker as lw
    files = [seed_song(tmp_path, f"song{i}")[1] for i in range(3)]
    a = pair(admin, "a-pc", enable=True)
    asked = []
    find = lw.next_backlog_file
    monkeypatch.setattr(lw, "next_backlog_file", lambda conn, after, *x, **k: asked.append(after) or find(conn, after, *x, **k))
    before = _claim(a, "loudness")
    first = before["item"]["file_id"]
    with DB._get_connection() as conn:
        conn.execute("UPDATE worker_jobs SET state = 'done' WHERE id = ?", (before["job_id"],))
        conn.execute("INSERT OR REPLACE INTO lib2_track_analysis (file_id, track_id, analyzer_version, source, track_gain) "
                     "VALUES (?, ?, 1, 'measured', -7.0)", (first, before["item"]["track_id"]))
        conn.commit()
    asked.clear()
    assert _claim(a, "loudness")["item"]["file_id"] > first
    assert asked[0] == first - 1 and files


def test_one_new_song_is_no_reason_to_look_at_all_of_them_again(admin, tmp_path, monkeypatch):
    from core.library2 import loudness_worker as lw
    last = seed_song(tmp_path, "old")[1]
    with DB._get_connection() as conn:
        conn.execute("INSERT OR REPLACE INTO lib2_track_analysis (file_id, track_id, analyzer_version, source, track_gain) "
                     "SELECT id, track_id, 1, 'measured', -7.0 FROM lib2_track_files WHERE track_id IS NOT NULL")
        conn.commit()
    a = pair(admin, "a-pc", enable=True)
    asked = []
    find = lw.next_backlog_file
    monkeypatch.setattr(lw, "next_backlog_file", lambda conn, after, *x, **k: asked.append(after) or find(conn, after, *x, **k))
    assert claim_as(a, ["loudness"]).status_code == 204
    assert asked == [0]
    # one that carries its loudness came in: nothing to do, and nobody walks the library for it
    track, new, _path = seed_song(tmp_path, "tagged")
    with DB._get_connection() as conn:
        conn.execute("INSERT OR REPLACE INTO lib2_track_analysis (file_id, track_id, analyzer_version, source, track_gain) "
                     "VALUES (?, ?, 1, 'measured', -7.0)", (new, track))
        conn.commit()
    assert claim_as(a, ["loudness"]).status_code == 204
    assert asked == [0, last]
    # and one that needs it is offered at once
    want = seed_song(tmp_path, "new")[1]
    assert claim_as(a, ["loudness"]).get_json()["item"]["file_id"] == want
    # now and then it is all looked at again, for a failed one that's due
    service._places.clear()
    service._resting.clear()
    b = pair(admin, "b-pc", enable=True)
    asked.clear()
    claim_as(b, ["loudness"])
    assert asked[0] == 0
