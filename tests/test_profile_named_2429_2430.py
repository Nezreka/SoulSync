"""#2429 / #2430: a request front end with an admin key acts for the person
who asked. library-check reads that profile's wishlist, download_missing and
/api/v1/wishlist/process {track_ids, profile_id} download that profile's
tracks now, album-grouped. a member still only gets their own; a read key
stays refused."""
from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest

from api import auth

web_server = pytest.importorskip("web_server")
from api import wishlist_routes as WR  # noqa: E402


def _hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


ADMIN_RAW, READ_RAW = "sk_test-2429-admin", "sk_test-2429-read"
ADMIN = {"X-API-Key": ADMIN_RAW}
READ = {"X-API-Key": READ_RAW}
KEYS = [
    {"id": "a2429", "key_hash": _hash(ADMIN_RAW), "label": "frontend", "scope": "admin"},
    {"id": "r2429", "key_hash": _hash(READ_RAW), "label": "dash", "scope": "read"},
]


@pytest.fixture
def keys(monkeypatch):
    store = [dict(k) for k in KEYS]
    real_get = web_server.config_manager.get

    def fake_get(name, default=None):
        if name == "api_keys":
            return store
        if name == "security.require_login":
            return False
        return real_get(name, default)
    monkeypatch.setattr(web_server.config_manager, "get", fake_get)
    monkeypatch.setattr(web_server.config_manager, "set", lambda *a, **k: None)
    now = auth.datetime.now(auth.timezone.utc)
    with auth._usage_lock:
        auth._last_persisted_usage.update({k["key_hash"]: now for k in KEYS})
    yield
    with auth._usage_lock:
        auth._last_persisted_usage.clear()


@pytest.fixture
def member():
    db = web_server.get_database()
    pid = db.create_profile(name=f"m2429_{uuid4().hex[:8]}")
    yield pid
    db.delete_profile(pid)


def _client(pid=None):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        if pid is not None:
            s["profile_id"] = pid
            s["login_authenticated"] = True
    return c


@pytest.fixture
def seen_check(monkeypatch):
    seen = {}

    def fake(**kw):
        seen["profile_id"] = kw.get("profile_id")
        return {"albums": [], "tracks": []}
    monkeypatch.setattr(web_server._search_library_check, "check_library_presence", fake)
    return seen


@pytest.fixture
def seen_download(monkeypatch):
    seen = {}

    def fake(runtime, **kw):
        seen["profile_id"] = runtime.profile_id
        seen["track_ids"] = kw.get("track_ids")
        return {"success": True, "batch_id": "b1"}, 200
    monkeypatch.setattr(WR, "_start_manual_wishlist_download_batch", fake)
    monkeypatch.setattr(WR, "check_download_permission", lambda: None)
    monkeypatch.setattr(WR, "is_wishlist_actually_processing", lambda: False)
    return seen


def test_library_check_follows_the_named_profile_for_an_admin_key_2430(keys, seen_check):
    r = _client().post("/api/enhanced-search/library-check", headers=ADMIN,
                       json={"albums": [], "tracks": [], "profile_id": 2})
    assert r.status_code == 200 and seen_check["profile_id"] == 2


def test_a_member_still_gets_their_own_library_check_2430(keys, member, seen_check):
    _client(member).post("/api/enhanced-search/library-check",
                         json={"albums": [], "tracks": [], "profile_id": 1})
    assert seen_check["profile_id"] == member


def test_download_missing_uses_the_named_profile_for_an_admin_key_2429(keys, seen_download):
    r = _client().post("/api/wishlist/download_missing", headers=dict(ADMIN, **{"X-Profile-Id": "3"}),
                       json={"track_ids": ["t1", "t2"]})
    assert r.status_code == 200 and seen_download["profile_id"] == 3
    assert seen_download["track_ids"] == ["t1", "t2"]


def test_a_member_downloads_only_their_own_wishlist_2429(keys, member, seen_download):
    _client(member).post("/api/wishlist/download_missing", json={"track_ids": ["t1"], "profile_id": 1})
    assert seen_download["profile_id"] == member


def test_v1_process_with_track_ids_runs_the_scoped_album_grouped_download_2429(keys, seen_download):
    r = _client().post("/api/v1/wishlist/process", headers=ADMIN,
                       json={"track_ids": ["t9"], "profile_id": 4})
    assert r.status_code == 200, r.get_json()
    assert seen_download == {"profile_id": 4, "track_ids": ["t9"]}


def test_a_read_key_cannot_start_a_download_2429(keys, seen_download):
    r = _client().post("/api/v1/wishlist/process", headers=READ, json={"track_ids": ["t9"], "profile_id": 4})
    assert r.status_code in (401, 403) and not seen_download
