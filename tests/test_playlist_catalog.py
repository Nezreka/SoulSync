"""playlist catalog publishing (Phase 3): a standing playlist link may be
published to the MetaSync catalog through the local node, other servers'
entries are searched through the same node, and catalog data is never
trusted on the way in.

the node is faked at the requests seam, the way test_metasync_charts.py
fakes it: every call is recorded, and its answer is scripted per test.
"""

from __future__ import annotations

import json

import pytest

from core.player import follow_origin as O
from core.player import playlist_catalog as CAT
from core.player import playlist_follows as F
from core.player import share_links as SL
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "catalog.db"))


@pytest.fixture
def shelf(db):
    pid = db.create_profile("Publisher")
    from core import permission_store
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(db, db.get_profile(pid),
                                    {"template_id": tid, "set": {"share.links": True}})
    conn = db._get_connection()
    playlist_id = conn.execute(
        "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, track_count) "
        "VALUES ('soulsync', 'catpl-1', 'Admin Mix', 'a fine mix', ?, 2)", (pid,)).lastrowid
    rows = [
        # dev's metadata carries an mbid for a track matched through the
        # musicbrainz provider: that is the shape it arrives in
        ("First", "Share Band", "Share Album", 200000,
         {"discovered": True, "provider": "musicbrainz", "matched_data": {"id": "mbid-1"}}),
        ("Second", "Share Band", "Share Album", 123000, {}),
    ]
    for n, (title, artist, album, ms, extra) in enumerate(rows):
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
            "album_name, duration_ms, source_track_id, extra_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (playlist_id, n, title, artist, album, ms, f"t{n}", json.dumps(extra) if extra else None))
    conn.commit()
    conn.close()
    return {"pid": pid, "playlist_id": playlist_id}


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {"ok": True}

    def json(self):
        return self._payload


class Node:
    """a scripted MetaSync node: records every ask, answers as told"""

    def __init__(self, status=200, payload=None, fail=False):
        self.calls = []
        self.status, self.payload, self.fail = status, payload, fail

    def __call__(self, method, url, headers=None, timeout=None, json=None, params=None):  # noqa: A002
        self.calls.append({"method": method, "url": url, "json": json, "params": params,
                           "headers": headers})
        if self.fail:
            import requests
            raise requests.ConnectionError("no answer")
        return _Resp(self.status, self.payload)

    def to(self, path):
        return [c for c in self.calls if c["url"].endswith(path)]


def _config(values=None):
    values = {"metasync.node_url": "http://node.test:8790", "metasync.local_api_key": "mn_local_x",
              **(values or {})}

    class _Cfg:
        def get(self, key, default=None):
            return values.get(key, default)

    return _Cfg()


@pytest.fixture
def node(monkeypatch):
    fake = Node()
    monkeypatch.setattr(CAT.requests, "request", fake)
    return fake


def _link(db, shelf, mode="mirror"):
    return SL.create_playlist(db, shelf["pid"], shelf["playlist_id"], mode)


# ── sealed tokens ────────────────────────────────────────────────────────

def test_a_playlist_tokens_are_sealed_and_recoverable(db, shelf):
    row, token = _link(db, shelf)
    assert row["token_sealed"] and row["token_sealed"] != token
    assert token not in row["token_sealed"]
    assert SL.token_of(db, row) == token
    turned, new_token = SL.rotate(db, row["id"])
    assert SL.token_of(db, turned) == new_token and new_token != token


# ── publishing ───────────────────────────────────────────────────────────

def test_publish_pushes_the_metadata_payload(db, shelf, node):
    _row, token = _link(db, shelf)
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                              origin="https://me.example")
    # the state a list view may show carries no token and no share_url:
    # the URL lives only in the publish body sent to the node
    assert state == {"published": True, "last_error": None}
    assert token not in json.dumps(state)
    (call,) = node.to("/local/catalog/publish")
    assert call["headers"]["Authorization"] == "Bearer mn_local_x"
    body = call["json"]
    assert body["entry_key"] == CAT.entry_key(shelf["pid"], shelf["playlist_id"])
    assert body["name"] == "Admin Mix" and body["description"] == "a fine mix"
    assert body["owner_name"] == "Publisher" and body["server_name"] == "SoulSync"
    assert body["mode"] == "mirror" and body["share_url"] == f"https://me.example/share/{token}"
    # the mbid rides along where the track carries one, and only there
    assert body["tracks"][0] == {"title": "First", "artist": "Share Band", "album": "Share Album",
                                 "duration_ms": 200000, "mbid": "mbid-1"}
    assert "mbid" not in body["tracks"][1]


def test_publish_needs_a_live_link(db, shelf, node):
    with pytest.raises(CAT.CatalogError) as e:
        CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                          origin="https://me.example")
    assert e.value.code == "no_live_link"
    assert node.calls == []


def test_a_legacy_link_gets_the_rotate_hint(db, shelf, node):
    row, _token = _link(db, shelf)
    with db._get_connection() as conn:
        conn.execute("UPDATE share_links SET token_sealed = NULL WHERE id = ?", (row["id"],))
        conn.commit()
    with pytest.raises(CAT.CatalogError) as e:
        CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                          origin="https://me.example")
    assert e.value.code == "legacy_link" and "Turn it" in e.value.words
    assert node.calls == []


def test_unpublish_pushes_and_records(db, shelf, node):
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    state = CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    assert state["published"] is False
    (call,) = node.to("/local/catalog/unpublish")
    assert call["json"] == {"entry_key": CAT.entry_key(shelf["pid"], shelf["playlist_id"])}
    # unpublishing clears the stored URL: nothing keeps the token around
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"])["share_url"] is None


def test_node_failure_records_last_error_and_the_intent_stands(db, shelf, monkeypatch):
    _link(db, shelf)
    monkeypatch.setattr(CAT.requests, "request", Node(fail=True))
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                              origin="https://me.example")
    assert state["published"] is True and state["last_error"] == "node_unreachable"


def test_no_metasync_no_intent(db, shelf, node):
    _link(db, shelf)
    with pytest.raises(CAT.CatalogError) as e:
        CAT.set_published(db, _config({"metasync.node_url": ""}), shelf["pid"],
                          shelf["playlist_id"], True, origin="https://me.example")
    assert e.value.code == CAT.NOT_CONFIGURED
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None
    assert CAT.configured(_config({"metasync.node_url": ""})) is False


# ── keeping the catalog in step with the link ────────────────────────────

def test_ending_a_link_unpublishes_it(db, shelf, node):
    row, _token = _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    node.calls.clear()
    SL.end(db, row["id"])
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    assert len(node.to("/local/catalog/unpublish")) == 1


def test_rotating_republishes_with_the_new_address(db, shelf, node):
    row, _token = _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    node.calls.clear()
    _turned, new_token = SL.rotate(db, row["id"])
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    (call,) = node.to("/local/catalog/publish")
    assert call["json"]["share_url"] == f"https://me.example/share/{new_token}"


def test_an_unsealable_token_pulls_the_entry(db, shelf, node):
    """seal failure after a rotate: the link the entry names is dead, so
    sync unpublishes instead of leaving the node advertising it"""
    row, _token = _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    with db._get_connection() as conn:
        conn.execute("UPDATE share_links SET token_sealed = NULL WHERE id = ?", (row["id"],))
        conn.commit()
    node.calls.clear()
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    assert len(node.to("/local/catalog/unpublish")) == 1
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"])["last_error"] == "legacy_link"


def test_an_unpublish_mid_sync_is_not_overwritten(db, shelf, monkeypatch):
    """the owner unpublishes while the node's publish call is in flight:
    the sync's save must not resurrect the listing"""
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")

    def slow_node(method, url, headers=None, timeout=None, json=None, params=None):  # noqa: A002
        if url.endswith("/local/catalog/publish"):
            CAT._save(db, shelf["pid"], shelf["playlist_id"], published=False,
                      share_url=None, last_error=None)
        return _Resp(200, {"ok": True})

    monkeypatch.setattr(CAT.requests, "request", slow_node)
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"])["published"] == 0


def test_link_ops_use_the_short_timeout_and_search_the_long_one(db, shelf, monkeypatch):
    _link(db, shelf)
    seen = []
    monkeypatch.setattr(CAT.requests, "request",
                        lambda method, url, headers=None, timeout=None, **kw:
                        seen.append((url, timeout)) or _Resp(200, {"ok": True}))
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    CAT.search_catalog(cfg, "x", 25, 0)
    assert seen == [("http://node.test:8790/local/catalog/publish", CAT.WRITE_TIMEOUT),
                    ("http://node.test:8790/local/catalog/unpublish", CAT.WRITE_TIMEOUT),
                    ("http://node.test:8790/local/catalog/search", CAT.TIMEOUT)]
    assert CAT.WRITE_TIMEOUT == 3.0 and CAT.TIMEOUT == 10.0


def test_no_pool_configured_is_stored_as_words(db, shelf, monkeypatch):
    _link(db, shelf)
    monkeypatch.setattr(CAT.requests, "request",
                        Node(status=400, payload={"error": "no_pool_configured"}))
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                              origin="https://me.example")
    assert state["last_error"] == "the catalog pool is not set up on the MetaSync node yet"


def test_a_dead_node_never_breaks_a_link_change(db, shelf, monkeypatch):
    row, _token = _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    monkeypatch.setattr(CAT.requests, "request", Node(fail=True))
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])  # must not raise
    assert SL.end(db, row["id"]) is True


# ── search: the catalog is untrusted ─────────────────────────────────────

def _entry(**more):
    base = {"entry_key": "k1", "publisher_fingerprint": "fp", "name": "Road Songs",
            "description": "for driving", "owner_name": "Them", "server_name": "Their SoulSync",
            "mode": "stream", "track_count": 1,
            "tracks": [{"title": "First", "artist": "Band", "album": "Album", "duration_ms": 1000}],
            "share_url": "https://them.example/share/tok1234567890abcd",
            "published_at": 1700000000, "updated_at": 1700000100}
    return {**base, **more}


def test_search_entries_are_sanitized_and_annotated(db, shelf):
    from api.playlist_catalog import _clean_entry
    pid = shelf["pid"]
    cleaned = _clean_entry(db, pid, _entry())
    assert cleaned["name"] == "Road Songs" and cleaned["already_followed"] is False
    assert cleaned["tracks"] == [{"title": "First", "artist": "Band", "album": "Album",
                                  "duration_ms": 1000}]
    # following that link (the ordinary flow) flips the annotation
    origin, token = O.parse_link(cleaned["share_url"])
    found = {"name": "Road Songs", "mode": "stream",
             "songs": [{"title": "First", "artist": "Band", "album": "Album", "duration_ms": 1000,
                        "ids": {}, "id": None}],
             "description": "for driving", "source": None, "server": None}
    F.add(db, pid, origin=origin, token=token, found=found, claimed=False)
    assert _clean_entry(db, pid, _entry())["already_followed"] is True


def test_malformed_entries_are_dropped(db, shelf):
    from api.playlist_catalog import _clean_entry
    pid = shelf["pid"]
    for bad in (None, "nope", {}, _entry(share_url="not a link"), _entry(share_url=None),
                _entry(share_url="https://127.0.0.1/share/tok1234567890abcd")):
        assert _clean_entry(db, pid, bad) is None
    # odd fields are coerced, not served raw, and the track list is capped in shape
    cleaned = _clean_entry(db, pid, _entry(name={"x": 1}, track_count="lots",
                                           tracks=[{"title": 5}, "junk", None]))
    assert cleaned["name"] == "Untitled playlist" and cleaned["track_count"] == 1
    assert cleaned["tracks"] == [{"title": "5", "artist": "", "album": "", "duration_ms": 0}]


def test_non_finite_numbers_never_reach_the_page(db, shelf):
    """JSON 1e999 parses to inf: it must not OverflowError the cleaning,
    and no non-finite number may survive into what jsonify would emit"""
    from api.playlist_catalog import _clean_entry
    inf = float("inf")
    cleaned = _clean_entry(db, shelf["pid"], _entry(
        track_count=inf, published_at=inf, updated_at=inf,
        tracks=[{"title": "First", "artist": "Band", "album": "Album", "duration_ms": 1e999}]))
    assert cleaned is not None
    assert cleaned["published_at"] is None and cleaned["updated_at"] is None
    assert cleaned["track_count"] == 1  # fell back to the cleaned track list
    assert cleaned["tracks"][0]["duration_ms"] == 0
    import math
    assert all(math.isfinite(v) for v in
               (cleaned["track_count"], cleaned["tracks"][0]["duration_ms"]))


# ── through the routes (web_server's app, the share-links harness) ──────

def _route_client(pid):
    web_server = pytest.importorskip("web_server")
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = pid
    return c


def test_search_route_survives_a_poisoned_entry(monkeypatch):
    """one entry carrying inf values is dropped/sanitized by the route;
    the good entry still comes back and the body is valid JSON"""
    import api.playlist_catalog as route
    inf = float("inf")
    poisoned = _entry(entry_key="bad", track_count=inf, published_at=inf,
                      tracks=[{"title": "X", "artist": "Y", "album": "Z", "duration_ms": 1e999}])
    monkeypatch.setattr(CAT, "configured", lambda config: True)
    monkeypatch.setattr(CAT, "search_catalog",
                        lambda config, q, limit, offset: (True, {"results": [poisoned, _entry()]}))
    r = _route_client(1).get("/api/playlist-catalog/search?q=road")
    assert r.status_code == 200, r.data
    body = json.loads(r.data)  # raises if jsonify emitted inf/nan literals
    names = [e["name"] for e in body["results"]]
    assert "Road Songs" in names
    for e in body["results"]:
        assert e["published_at"] is None or e["published_at"] == 1700000000


def test_share_links_list_never_carries_the_token(db, shelf, node):
    """GET /api/share-links embeds catalog state per playlist row: the
    sealed token (and any share_url) must not ride along in it"""
    web_server = pytest.importorskip("web_server")
    app_db = web_server.get_database()
    pid = app_db.create_profile("Catalog Lister")
    from core import permission_store
    with app_db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(app_db, app_db.get_profile(pid),
                                    {"template_id": tid, "set": {"share.links": True}})
    try:
        conn = app_db._get_connection()
        playlist_id = conn.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, "
            "track_count) VALUES ('soulsync', 'catpl-list', 'Listed Mix', '', ?, 0)", (pid,)).lastrowid
        conn.commit()
        conn.close()
        _row, token = SL.create_playlist(app_db, pid, playlist_id, "mirror")
        CAT.set_published(app_db, _config(), pid, playlist_id, True, origin="https://me.example")
        r = _route_client(pid).get("/api/share-links")
        assert r.status_code == 200, r.data
        assert token.encode() not in r.data and b"share_url" not in r.data
        (link,) = [row for row in r.get_json()["links"] if row["ref_id"] == playlist_id]
        assert link["catalog"] == {"published": True, "last_error": None}
    finally:
        with app_db._get_connection() as conn:
            conn.execute("DELETE FROM mirrored_playlist_tracks WHERE playlist_id IN "
                         "(SELECT id FROM mirrored_playlists WHERE source_playlist_id = 'catpl-list')")
            conn.execute("DELETE FROM mirrored_playlists WHERE source_playlist_id = 'catpl-list'")
            conn.execute("DELETE FROM share_links WHERE profile_id = ?", (pid,))
            conn.execute("DELETE FROM playlist_catalog WHERE profile_id = ?", (pid,))
            conn.commit()
        app_db.delete_profile(pid)


def test_another_profile_cannot_publish_the_owners_playlist(db, shelf, node):
    """POST /api/playlist-catalog/publish on someone else's playlist is
    refused before any catalog state is recorded"""
    web_server = pytest.importorskip("web_server")
    app_db = web_server.get_database()
    other = app_db.create_profile("Not The Owner")
    from core import permission_store
    with app_db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(app_db, app_db.get_profile(other),
                                    {"template_id": tid, "set": {"share.links": True}})
    try:
        r = _route_client(other).post("/api/playlist-catalog/publish",
                                      json={"playlist_id": shelf["playlist_id"], "published": True})
        assert r.status_code == 404, r.data
        assert r.get_json()["error"] == "not_found"
        assert CAT.for_playlist(app_db, other, shelf["playlist_id"]) is None
        assert node.calls == []
    finally:
        app_db.delete_profile(other)


def test_search_goes_through_the_node(db, monkeypatch):
    seen = {}

    def fake(method, url, headers=None, timeout=None, params=None, **kw):
        seen.update(method=method, url=url, params=params)
        return _Resp(200, {"results": [_entry()]})

    monkeypatch.setattr(CAT.requests, "request", fake)
    ok, answer = CAT.search_catalog(_config(), "road", 25, 0)
    assert ok and answer["results"][0]["name"] == "Road Songs"
    assert seen["url"].endswith("/local/catalog/search") and seen["params"]["q"] == "road"
