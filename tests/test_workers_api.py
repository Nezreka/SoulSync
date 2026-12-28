"""Processync workers: pairing claims, the signed channel, and the
analysis job exchange (design-worker.md §4-§5), end to end through the
real app. the worker side of the wire is signed exactly the way
~/workspace/processync's client signs it.
"""

from __future__ import annotations

import base64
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
        conn.commit()
    CFG.set("workers.enabled", True)
    service._out_of_reach.clear()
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


def test_playback_pressure_defers_only_new_transfers(admin, tmp_path, monkeypatch):
    from core.background_work import governor
    from types import SimpleNamespace
    import time

    seed_song(tmp_path)
    worker = pair(admin, "pressure", enable=True)
    sample = SimpleNamespace(at=time.time(), games=0, cpu_transcodes=1)
    monitor = SimpleNamespace(pressure=sample, mode=lambda: "auto")
    monkeypatch.setattr(governor, "current_governor", lambda: monitor)
    assert ask(worker).status_code == 204
    sample.at -= 3 * governor.SAMPLE_SECONDS
    assert ask(worker).status_code == 200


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
