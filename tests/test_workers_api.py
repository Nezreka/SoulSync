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
from core.workers import store
from tests import lib2_seed as seed

client = web_server.app.test_client()
DB = web_server.get_database()
CFG = web_server.config_manager


@pytest.fixture(autouse=True)
def _clean_workers():
    """each test starts from: no workers, no claims, no jobs, and every
    track anyone seeded earlier already analyzed, so the only songs on
    offer are the ones the test itself seeds."""
    from core.analysis.music_analysis import ensure_tables
    ensure_tables(DB)
    with DB._get_connection() as conn:
        store.ensure_tables(conn.cursor())
        conn.execute("DELETE FROM worker_jobs")
        conn.execute("DELETE FROM worker_claims")
        conn.execute("DELETE FROM workers")
        conn.execute(
            "INSERT OR REPLACE INTO lib2_music_analysis "
            "(track_id, file_id, analyzed_at, feature_version, error) "
            "SELECT track_id, id, ?, 3, NULL FROM lib2_track_files", (time.time(),))
        conn.commit()
    CFG.set("workers.enabled", True)
    yield
    CFG.set("workers.enabled", True)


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
