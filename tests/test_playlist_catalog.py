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

from core.player import playlist_catalog as CAT
from core.player import follow_origin as O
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
    assert state == {"published": True, "last_error": None, "user_tags": []}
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
    # nothing keeps the token around
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_a_deleted_profiles_playlists_go_too(db, shelf, node):
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    assert db.delete_profile(shelf["pid"])
    row = CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"])
    assert row["published"] == 0 and row["share_url"] is None
    node.calls.clear()
    CAT.refresh_published(db, cfg)
    (call,) = node.calls
    assert call["url"].endswith("/unpublish") and call["json"]["entry_key"] == row["entry_key"]
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_node_failure_records_last_error_and_the_intent_stands(db, shelf, monkeypatch):
    _link(db, shelf)
    monkeypatch.setattr(CAT.requests, "request", Node(fail=True))
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                              origin="https://me.example")
    assert state["published"] is True and state["last_error"] == "MetaSync didn't answer"


class _OldNode(Node):
    """a node from before the catalog: a page for an address it doesn't know"""

    def __call__(self, method, url, **kw):
        super().__call__(method, url, **kw)
        old = _Resp(404 if method == "GET" else 400)
        old.json = lambda: json.loads("<!doctype html>")
        return old


def test_an_older_metasync_is_named_as_that(db, shelf, monkeypatch):
    _link(db, shelf)
    cfg = _config()
    monkeypatch.setattr(CAT.requests, "request", _OldNode())
    state = CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    assert state["published"] is True and "newer MetaSync" in state["last_error"]
    assert CAT.search_catalog(cfg, "road", 25, 0) == (False, {"error": "no_catalog"})
    # it never got in, so there's nothing to take out
    state = CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    assert state == {"published": False, "last_error": None, "user_tags": []}


def test_one_that_got_in_is_not_forgotten_by_an_older_metasync(db, shelf, node, monkeypatch):
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    monkeypatch.setattr(CAT.requests, "request", _OldNode())
    state = CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    assert state["published"] is False and "newer MetaSync" in state["last_error"]


def test_no_metasync_no_intent(db, shelf, node):
    _link(db, shelf)
    with pytest.raises(CAT.CatalogError) as e:
        CAT.set_published(db, _config({"metasync.node_url": ""}), shelf["pid"],
                          shelf["playlist_id"], True, origin="https://me.example")
    assert e.value.code == CAT.NOT_CONFIGURED
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None
    assert CAT.configured(_config({"metasync.node_url": ""})) is False


def test_a_link_from_home_is_nobody_elses(db, shelf, node):
    """nobody out there can open the home network's address, and it's
    nobody's business"""
    _link(db, shelf)
    with pytest.raises(CAT.CatalogError) as e:
        CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True)
    assert e.value.code == "no_origin" and node.calls == []
    outside = _config({"connect.remote_url": "https://me.example/"})
    CAT.set_published(db, outside, shelf["pid"], shelf["playlist_id"], True)
    (call,) = node.to("/local/catalog/publish")
    assert call["json"]["share_url"].startswith("https://me.example/share/")


def test_the_catalog_takes_what_is_sent(db, shelf, node):
    """it turns the whole list away for one song it won't have"""
    _link(db, shelf)
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET artist_name = '', duration_ms = 999999999 WHERE position = 0")
        conn.execute("UPDATE mirrored_playlist_tracks SET track_name = ? WHERE position = 1", ("x" * 700,))
        conn.execute("INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name) "
                     "VALUES (?, 2, ' ', 'Nobody')", (shelf["playlist_id"],))
        conn.execute("UPDATE mirrored_playlists SET name = ?, description = ?", ("\U0001f3b5" * 150, "d" * 3000))
        conn.commit()
    CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    (call,) = node.to("/local/catalog/publish")
    sent = call["json"]
    assert [t["artist"] for t in sent["tracks"]] == ["Unknown artist", "Share Band"]
    assert sent["tracks"][0]["duration_ms"] == 86_400_000 and len(sent["tracks"][1]["title"]) == 512
    # it counts an emoji as two
    assert sent["name"] == "\U0001f3b5" * 100 and len(sent["description"]) == 2000


def test_what_could_not_be_taken_down_is_tried_again(db, shelf, monkeypatch):
    _link(db, shelf)
    cfg = _config()
    up, down = Node(), Node(fail=True)
    monkeypatch.setattr(CAT.requests, "request", up)
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    monkeypatch.setattr(CAT.requests, "request", down)
    state = CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    assert state == {"published": False, "last_error": "MetaSync didn't answer", "user_tags": []}
    up.calls.clear()
    monkeypatch.setattr(CAT.requests, "request", up)
    CAT.refresh_published(db, cfg)
    assert [c["url"].rsplit("/", 1)[1] for c in up.calls] == ["unpublish"]
    assert CAT.state_of(db, shelf["pid"], shelf["playlist_id"]) == {"published": False, "last_error": None, "user_tags": []}
    CAT.refresh_published(db, cfg)
    assert len(up.calls) == 1


def test_off_takes_with_no_metasync_to_ask(db, shelf, node):
    _link(db, shelf)
    CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    gone = _config({"metasync.node_url": ""})
    assert CAT.set_published(db, gone, shelf["pid"], shelf["playlist_id"], False)["published"] is False
    node.calls.clear()
    CAT.refresh_published(db, gone)
    assert node.calls == []
    CAT.refresh_published(db, _config())
    assert len(node.to("/local/catalog/unpublish")) == 1


def test_a_refusal_is_said_in_words(db, shelf, monkeypatch):
    _link(db, shelf)
    monkeypatch.setattr(CAT.requests, "request", Node(status=502, payload={
        "error": "pool MetaSync catalog publish failed: HTTP 400 {'error': 'invalid_catalog_entry'}"}))
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    assert state["last_error"] == "the catalog refused it (400)"


# ── keeping the catalog in step with the link ────────────────────────────

def test_ending_a_link_unpublishes_it(db, shelf, node):
    row, _token = _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    node.calls.clear()
    SL.end(db, row["id"])
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    assert len(node.to("/local/catalog/unpublish")) == 1
    # the next link is for whoever it's sent to: it isn't published by itself
    _link(db, shelf)
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"], origin="https://me.example")
    CAT.refresh_published(db, cfg)
    assert node.to("/local/catalog/publish") == [] and len(node.calls) == 1


def test_losing_the_right_to_share_takes_it_down(db, shelf, node):
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    from core import permission_store
    tid = db.get_profile(shelf["pid"])["permission_template_id"] if "permission_template_id" in db.get_profile(shelf["pid"]) else None
    change = {"set": {"share.links": False}}
    permission_store.change_profile(db, db.get_profile(shelf["pid"]), {**change, "template_id": tid} if tid else change)
    node.calls.clear()
    CAT.refresh_published(db, cfg)
    assert [c["url"].rsplit("/", 1)[1] for c in node.calls] == ["unpublish"]
    assert CAT.state_of(db, shelf["pid"], shelf["playlist_id"])["published"] is False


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
    assert CAT.state_of(db, shelf["pid"], shelf["playlist_id"]) == {"published": False, "last_error": None, "user_tags": []}


def test_an_unpublish_mid_sync_is_not_overwritten(db, shelf, monkeypatch):
    """the owner unpublishes while the node's publish call is in flight:
    the sync's save must not resurrect the listing"""
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")

    asked = []

    def slow_node(method, url, headers=None, timeout=None, json=None, params=None):  # noqa: A002
        asked.append(url.rsplit("/", 1)[1])
        if url.endswith("/local/catalog/publish"):
            CAT._save(db, shelf["pid"], shelf["playlist_id"], published=False,
                      share_url=None, last_error=None)
        return _Resp(200, {"ok": True})

    monkeypatch.setattr(CAT.requests, "request", slow_node)
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None
    # the push landed after their word: it's taken back
    assert asked == ["publish", "unpublish"]


def test_link_ops_use_the_short_timeout_and_search_the_long_one(db, shelf, monkeypatch):
    _link(db, shelf)
    seen = []
    monkeypatch.setattr(CAT.requests, "request",
                        lambda method, url, headers=None, timeout=None, **kw:
                        seen.append((url, timeout)) or _Resp(200, {"ok": True}))
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    CAT.refresh_published(db, cfg)
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    CAT.search_catalog(cfg, "x", 25, 0)
    # the switch and a search are somebody's own wait, a link change isn't
    assert seen == [("http://node.test:8790/local/catalog/publish", CAT.TIMEOUT),
                    ("http://node.test:8790/local/catalog/publish", CAT.WRITE_TIMEOUT),
                    ("http://node.test:8790/local/catalog/publish", CAT.REFRESH_TIMEOUT),
                    ("http://node.test:8790/local/catalog/unpublish", CAT.TIMEOUT),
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
    F.add(db, pid, origin=origin, token=token, claimed=False,
          found={"mode": "stream", "name": "Road Songs", "source": None, "server": None, "songs": []})
    assert _clean_entry(db, pid, _entry())["already_followed"] is True


def test_the_catalogs_times_are_read(db, shelf):
    """MetaSync says them as text"""
    from api.playlist_catalog import _clean_entry
    entry = _clean_entry(db, shelf["pid"], _entry(published_at="2026-12-28T19:00:00.000Z", updated_at="yesterday"))
    assert entry["published_at"] == 1798484400 and entry["updated_at"] is None
    assert _clean_entry(db, shelf["pid"], _entry(updated_at=1e300))["updated_at"] is None


def test_this_servers_own_are_known(db, shelf):
    from api.playlist_catalog import _clean_entry
    _row, token = _link(db, shelf)
    mine = _clean_entry(db, shelf["pid"], _entry(share_url=f"https://me.example/share/{token}"))
    assert mine["from_here"] is True
    assert _clean_entry(db, shelf["pid"], _entry())["from_here"] is False


def test_malformed_entries_are_dropped(db, shelf):
    from api.playlist_catalog import _clean_entry
    pid = shelf["pid"]
    for bad in (None, "nope", {}, _entry(share_url="not a link"), _entry(share_url=None),
                *(_entry(share_url=f"https://{at}/share/tok1234567890abcd") for at in (
                    "127.0.0.1", "192.168.1.1", "[::1]", "[fd00::1]", "localhost", "router", "nas.local"))):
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

@pytest.fixture(autouse=True)
def nothing_kept():
    """an answer is kept a minute, and these ask the same things"""
    import api.playlist_catalog as route
    route._searches.clear()
    route._entries.clear()
    yield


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
                        lambda config, q, limit, offset, **kw: (True, {"results": [poisoned, _entry()]}))
    r = _route_client(1).get("/api/playlist-catalog/search?q=road")
    assert r.status_code == 200, r.data
    body = json.loads(r.data)  # raises if jsonify emitted inf/nan literals
    names = [e["name"] for e in body["results"]]
    assert "Road Songs" in names
    for e in body["results"]:
        assert e["published_at"] is None or e["published_at"] == 1700000000


def test_search_route_passes_genre_and_tag_through(monkeypatch):
    seen = {}
    monkeypatch.setattr(CAT, "configured", lambda config: True)

    def fake_search(config, q, limit, offset, genre="", tag=""):
        seen.update(genre=genre, tag=tag)
        return True, {"results": []}

    monkeypatch.setattr(CAT, "search_catalog", fake_search)
    r = _route_client(1).get("/api/playlist-catalog/search?q=x&genre=%20Rock%20&tag=%20Workout%20")
    assert r.status_code == 200, r.data
    assert seen == {"genre": "Rock", "tag": "workout"}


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
        assert link["catalog"] == {"published": True, "last_error": None, "user_tags": []}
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


# ── genres: tallied from the library albums the songs match ─────────────

def _genre_playlist(db, shelf, genre_lists, name="Genre Mix"):
    """a playlist whose songs are stamped with library tracks, each on an
    album carrying the given genres (None: a song with no library match)"""
    conn = db._get_connection()
    playlist_id = conn.execute(
        "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, track_count) "
        "VALUES ('soulsync', ?, ?, '', ?, ?)", (f"catpl-{name}", name, shelf["pid"], len(genre_lists))).lastrowid
    artist_id = conn.execute("INSERT INTO lib2_artists (name) VALUES ('Share Band')").lastrowid
    for n, genres in enumerate(genre_lists):
        extra = None
        if genres is not None:
            album_id = conn.execute(
                "INSERT INTO lib2_albums (primary_artist_id, title, genres) VALUES (?, ?, ?)",
                (artist_id, f"Album {name} {n}", json.dumps(genres))).lastrowid
            track_id = conn.execute(
                "INSERT INTO lib2_tracks (album_id, title) VALUES (?, ?)",
                (album_id, f"Song {n}")).lastrowid
            extra = {"library_track_id": track_id, "library_track_id_kind": "lib2"}
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
            "album_name, duration_ms, source_track_id, extra_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (playlist_id, n, f"Song {n}", "Share Band", f"Album {name} {n}", 1000, f"g{n}",
             json.dumps(extra) if extra else None))
    conn.commit()
    conn.close()
    return playlist_id


def _publish_genres(db, shelf, node, playlist_id):
    SL.create_playlist(db, shelf["pid"], playlist_id, "mirror")
    CAT.set_published(db, _config(), shelf["pid"], playlist_id, True, origin="https://me.example")
    (call,) = node.to("/local/catalog/publish")
    return call["json"]


def test_genres_at_twenty_percent_or_more_are_published_in_order(db, shelf, node):
    # ten genre-known songs: five rock, three pop, two jazz (exactly 20%)
    playlist_id = _genre_playlist(db, shelf, [["Rock"]] * 5 + [["Pop"]] * 3 + [["Jazz"]] * 2)
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["Rock", "Pop", "Jazz"]


def test_a_genre_under_twenty_percent_is_left_off(db, shelf, node):
    # 21 genre-known songs: pop has 4 of them (19%), jazz 1, rock the rest
    playlist_id = _genre_playlist(db, shelf, [["Rock"]] * 16 + [["Pop"]] * 4 + [["Jazz"]])
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["Rock"]


def test_songs_without_genre_data_do_not_dilute_the_shares(db, shelf, node):
    # five rock songs and five songs with no match at all: rock is 100%
    # of the songs that have genre data, not 50% of the playlist
    playlist_id = _genre_playlist(db, shelf, [["Rock"]] * 5 + [None] * 5)
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["Rock"]


def test_two_genre_known_songs_are_not_enough_evidence(db, shelf, node):
    # two matched rock songs out of a 100-track playlist would name the
    # whole playlist "Rock": under the evidence floor it gets no genres
    playlist_id = _genre_playlist(db, shelf, [["Rock"], ["Rock"]] + [None] * 8)
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == []


def test_the_genre_evidence_floor_is_five_known_songs(db, shelf, node):
    four = _genre_playlist(db, shelf, [["Rock"]] * 4, name="Four Known")
    assert _publish_genres(db, shelf, node, four)["genres"] == []
    node.calls.clear()
    # five known, jazz exactly at the 20% share line: both are named
    five = _genre_playlist(db, shelf, [["Rock"]] * 4 + [["Jazz"]], name="Five Known")
    assert _publish_genres(db, shelf, node, five)["genres"] == ["Rock", "Jazz"]


def test_long_genres_that_cut_to_the_same_name_publish_once(db, shelf, node):
    # both genres share a 45-char prefix: cut to the catalog's 40 they are
    # the same genre, and the payload must carry it once, not twice
    playlist_id = _genre_playlist(
        db, shelf, [["a" * 45 + " one"]] * 5 + [["a" * 45 + " two"]] * 5,
        name="Long Genres")
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["a" * 40]


def _genre_playlist_unstamped(db, shelf, genre_lists, name="Fallback Mix"):
    """like _genre_playlist, but the mirrored songs carry no library
    stamp: the genre tally has to find them by title/artist/album"""
    conn = db._get_connection()
    playlist_id = conn.execute(
        "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, track_count) "
        "VALUES ('soulsync', ?, ?, '', ?, ?)", (f"catpl-{name}", name, shelf["pid"], len(genre_lists))).lastrowid
    artist_id = conn.execute("INSERT INTO lib2_artists (name) VALUES ('Share Band')").lastrowid
    for n, genres in enumerate(genre_lists):
        if genres is not None:
            album_id = conn.execute(
                "INSERT INTO lib2_albums (primary_artist_id, title, genres) VALUES (?, ?, ?)",
                (artist_id, f"Album {name} {n}", json.dumps(genres))).lastrowid
            track_id = conn.execute(
                "INSERT INTO lib2_tracks (album_id, title) VALUES (?, ?)",
                (album_id, f"Song {n}")).lastrowid
            conn.execute(
                "INSERT INTO lib2_track_files (track_id, path) VALUES (?, ?)",
                (track_id, f"/music/{name}-{n}.flac"))
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
            "album_name, duration_ms, source_track_id, extra_data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (playlist_id, n, f"Song {n}", "Share Band", f"Album {name} {n}", 1000, f"u{n}", None))
    conn.commit()
    conn.close()
    return playlist_id


def test_genres_from_songs_matched_by_name(db, shelf, node):
    """unstamped songs matched by the title/artist/album fallback still
    tally their albums' genres"""
    playlist_id = _genre_playlist_unstamped(db, shelf, [["Rock"]] * 5)
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["Rock"]


def test_a_genre_tally_failure_publishes_no_genres(db, shelf, node, monkeypatch):
    """a broken library read inside the tally is decoration failing, not
    the publish: the entry goes up with no genres"""
    playlist_id = _genre_playlist(db, shelf, [["Rock"]] * 5, name="Broken Tally")

    def boom(*a, **kw):
        raise RuntimeError("library unreadable")

    monkeypatch.setattr("core.player.playlists._matched", boom)
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == [] and body["name"] == "Broken Tally"


def test_rebuilding_a_payload_does_not_rematch_by_name(db, shelf, monkeypatch):
    """the name match is cached (playlists.py's 600s matcher): two
    payload builds for an unchanged playlist run find_tracks once"""
    from core.subsonic.library import Library
    playlist_id = _genre_playlist_unstamped(db, shelf, [["Rock"]] * 5, name="Cached Mix")
    row = {"ref_id": playlist_id, "profile_id": shelf["pid"]}
    calls = []
    real = Library.find_tracks

    def counting(self, wanted):
        calls.append(len(wanted))
        return real(self, wanted)

    monkeypatch.setattr(Library, "find_tracks", counting)
    assert CAT._playlist_genres(db, row) == ["Rock"]
    assert CAT._playlist_genres(db, row) == ["Rock"]
    assert len(calls) == 1


def test_no_genre_data_publishes_no_genres(db, shelf, node):
    body = _publish_genres(db, shelf, node, shelf["playlist_id"])
    assert body["genres"] == []


def test_genre_display_uses_the_most_common_stored_form(db, shelf, node):
    playlist_id = _genre_playlist(db, shelf, [["rock"], ["Rock"], ["ROCK"], ["rock"], ["Pop"]])
    body = _publish_genres(db, shelf, node, playlist_id)
    assert body["genres"] == ["rock", "Pop"]


def test_the_publish_cap_is_said_in_plain_words(db, shelf, monkeypatch):
    _link(db, shelf)
    monkeypatch.setattr(CAT.requests, "request",
                        Node(status=400, payload={"error": "publish_cap_reached"}))
    state = CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                              origin="https://me.example")
    assert state["published"] is True
    assert state["last_error"] == ("this server already has 10 playlists in the catalog, the most one "
                                   "server can have. Unpublish one to make room")


def test_search_passes_genre_and_tag_to_the_node(db, monkeypatch):
    seen = {}

    def fake(method, url, headers=None, timeout=None, params=None, **kw):
        seen.update(url=url, params=params)
        return _Resp(200, {"results": []})

    monkeypatch.setattr(CAT.requests, "request", fake)
    ok, _answer = CAT.search_catalog(_config(), "road", 25, 0, genre="Rock", tag="workout")
    assert ok and seen["url"].endswith("/local/catalog/search")
    assert seen["params"]["genre"] == "Rock" and seen["params"]["tag"] == "workout"


def test_clean_entry_cleans_genres_and_user_tags(db, shelf):
    from api.playlist_catalog import _clean_entry
    pid = shelf["pid"]
    cleaned = _clean_entry(db, pid, _entry(
        genres=[" Rock ", "rock", "", "x" * 41, 7, "Pop", "Jazz", "Blues"],
        user_tags=[" Workout ", "WORKOUT", "", "y" * 25, None, "Christmas"]))
    # genres keep their case, user tags are lowercased; both dedupe, drop
    # blanks and overlong items, and cap (3 genres, 8 tags)
    assert cleaned["genres"] == ["Rock", "rock", "Pop"]
    assert cleaned["user_tags"] == ["workout", "christmas"]
    hostile = _clean_entry(db, pid, _entry(genres="Rock", user_tags={"x": 1}))
    assert hostile is not None and hostile["genres"] == [] and hostile["user_tags"] == []


def test_clean_tags_scans_at_most_200_raw_items(db, shelf):
    from api.playlist_catalog import _clean_entry
    # a valid tag past the 200th raw item is never reached; one inside
    # the first 200 still is
    buried = _clean_entry(db, shelf["pid"], _entry(user_tags=["junk"] * 250 + ["late"]))
    assert buried["user_tags"] == ["junk"]
    early = _clean_entry(db, shelf["pid"], _entry(user_tags=["junk"] * 150 + ["intime"]))
    assert early["user_tags"] == ["junk", "intime"]


# ── user tags: the maker's own words ─────────────────────────────────────

def test_user_tags_are_normalized_on_save(db, shelf):
    state = CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"],
                               [" Workout ", "workout", "", "CHRISTMAS", "break-up"])
    assert state == {"published": False, "last_error": None,
                     "user_tags": ["workout", "christmas", "break-up"]}
    row = CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"])
    assert json.loads(row["user_tags"]) == ["workout", "christmas", "break-up"]


def test_a_ninth_tag_is_refused_with_words(db, shelf):
    with pytest.raises(CAT.CatalogError) as e:
        CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"],
                           [f"tag{n}" for n in range(9)])
    assert e.value.code == "bad_tags" and "up to 8" in e.value.words
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_a_25_character_tag_is_refused_with_words(db, shelf):
    with pytest.raises(CAT.CatalogError) as e:
        CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["x" * 25])
    assert e.value.code == "bad_tags" and "24 characters" in e.value.words


def test_a_non_list_tag_body_is_refused_and_wipes_nothing(db, shelf):
    """a bare string is not a tag list: refusing it beats normalizing it
    to [], which would silently erase the maker's saved tags"""
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    for bad in ("workout", {"tag": "workout"}, 7, None):
        with pytest.raises(CAT.CatalogError) as e:
            CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], bad)
        assert e.value.code == "bad_tags"
    assert CAT.state_of(db, shelf["pid"], shelf["playlist_id"])["user_tags"] == ["workout"]


def test_tag_length_is_counted_the_way_the_catalog_counts(db, shelf):
    """SIN measures UTF-16 units: 13 emoji are 26 of them, over the 24
    limit even though Python's len says 13; 12 emoji are exactly 24"""
    with pytest.raises(CAT.CatalogError) as e:
        CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["\U0001f3b5" * 13])
    assert e.value.code == "bad_tags"
    state = CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["\U0001f3b5" * 12])
    assert state["user_tags"] == ["\U0001f3b5" * 12]


def test_stored_tags_are_capped_on_the_way_out(db, shelf):
    """a row corrupted past the limits (too many tags, one too long) is
    cut back to what save would allow, so it can't sink a publish"""
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    corrupt = ["x" * 40] + [f"tag{n}" for n in range(10)]
    with db._get_connection() as conn:
        conn.execute("UPDATE playlist_catalog SET user_tags = ? WHERE profile_id = ? AND playlist_id = ?",
                     (json.dumps(corrupt), shelf["pid"], shelf["playlist_id"]))
        conn.commit()
    tags = CAT.state_of(db, shelf["pid"], shelf["playlist_id"])["user_tags"]
    assert tags[0] == "x" * CAT.LONGEST_TAG
    assert len(tags) == CAT.MOST_TAGS and all(len(t) <= CAT.LONGEST_TAG for t in tags)


def test_deleting_a_playlist_takes_its_catalog_row(db, shelf):
    """tags kept across an unpublish must not outlive the playlist"""
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    assert db.delete_mirrored_playlist(shelf["playlist_id"], profile_id=shelf["pid"])
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_a_published_playlist_deleted_here_leaves_the_catalog(db, shelf, node):
    """the row went with the playlist, so nothing was left to take it out by
    and it stayed public for good"""
    _link(db, shelf)
    cfg = _config()
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    assert db.delete_mirrored_playlist(shelf["playlist_id"], profile_id=shelf["pid"])
    node.calls.clear()
    CAT.refresh_published(db, cfg)
    (call,) = node.calls
    assert call["url"].endswith("/local/catalog/unpublish")
    assert call["json"] == {"entry_key": CAT.entry_key(shelf["pid"], shelf["playlist_id"])}
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_a_deleted_persons_tags_go_once_it_is_out(db, shelf, node):
    _link(db, shelf)
    cfg = _config()
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    with db._get_connection() as conn:
        CAT.profile_deleted(conn.cursor(), shelf["pid"])
        conn.execute("DELETE FROM mirrored_playlists WHERE id = ?", (shelf["playlist_id"],))
        conn.commit()
    CAT.refresh_published(db, cfg)
    assert CAT.for_playlist(db, shelf["pid"], shelf["playlist_id"]) is None


def test_user_tags_ride_the_publish_payload(db, shelf, node):
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    _link(db, shelf)
    CAT.set_published(db, _config(), shelf["pid"], shelf["playlist_id"], True,
                      origin="https://me.example")
    (call,) = node.to("/local/catalog/publish")
    assert call["json"]["user_tags"] == ["workout"] and call["json"]["genres"] == []


def test_editing_tags_on_a_published_playlist_pushes_again(db, shelf, node, monkeypatch):
    """the route saves the tags and, for a published playlist, re-pushes
    through sync_playlist: that push carries the new tags"""
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    monkeypatch.setattr(CAT, "public_address", lambda db_, config: "https://me.example")
    state = CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["christmas"])
    assert state["published"] is True
    node.calls.clear()
    CAT.sync_playlist(db, cfg, shelf["pid"], shelf["playlist_id"])
    (call,) = node.to("/local/catalog/publish")
    assert call["json"]["user_tags"] == ["christmas"]


def test_the_publish_route_saves_tags_without_publishing(db, shelf, node):
    """POST with only user_tags: the tags land on the catalog row, no
    publish state is forced, and a bad save is refused with words"""
    web_server = pytest.importorskip("web_server")
    app_db = web_server.get_database()
    pid = app_db.create_profile("Tag Saver")
    from core import permission_store
    with app_db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(app_db, app_db.get_profile(pid),
                                    {"template_id": tid, "set": {"share.links": True}})
    try:
        conn = app_db._get_connection()
        playlist_id = conn.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, "
            "track_count) VALUES ('soulsync', 'catpl-tags', 'Tagged Mix', '', ?, 0)", (pid,)).lastrowid
        conn.commit()
        conn.close()
        client = _route_client(pid)
        r = client.post("/api/playlist-catalog/publish",
                        json={"playlist_id": playlist_id, "user_tags": [" Workout ", "workout"]})
        assert r.status_code == 200, r.data
        assert r.get_json()["catalog"] == {"published": False, "last_error": None,
                                           "user_tags": ["workout"]}
        assert node.calls == []
        r = client.post("/api/playlist-catalog/publish",
                        json={"playlist_id": playlist_id,
                              "user_tags": [f"tag{n}" for n in range(9)]})
        assert r.status_code == 400, r.data
        assert "up to 8" in r.get_json()["message"]
        assert CAT.state_of(app_db, pid, playlist_id)["user_tags"] == ["workout"]
    finally:
        with app_db._get_connection() as conn:
            conn.execute("DELETE FROM mirrored_playlists WHERE source_playlist_id = 'catpl-tags'")
            conn.execute("DELETE FROM playlist_catalog WHERE profile_id = ?", (pid,))
            conn.commit()
        app_db.delete_profile(pid)


def test_the_publish_route_repushes_a_published_playlist_on_a_tag_edit(monkeypatch):
    """through the route, not by hand: a tags-only POST on a published
    playlist saves the tags and calls sync_playlist to push them again;
    a non-list tag body is a 400 bad_tags and changes nothing"""
    web_server = pytest.importorskip("web_server")
    app_db = web_server.get_database()
    pid = app_db.create_profile("Tag Pusher")
    from core import permission_store
    with app_db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM permission_templates ORDER BY id LIMIT 1").fetchone()[0]
    permission_store.change_profile(app_db, app_db.get_profile(pid),
                                    {"template_id": tid, "set": {"share.links": True}})
    try:
        conn = app_db._get_connection()
        playlist_id = conn.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, description, profile_id, "
            "track_count) VALUES ('soulsync', 'catpl-repush', 'Pushed Mix', '', ?, 0)", (pid,)).lastrowid
        conn.commit()
        conn.close()
        CAT._save(app_db, pid, playlist_id, published=True,
                  share_url="https://me.example/share/x", last_error=None)
        pushed = []
        monkeypatch.setattr(CAT, "sync_playlist",
                            lambda db_, cfg, p, pl: pushed.append((p, pl)))
        client = _route_client(pid)
        r = client.post("/api/playlist-catalog/publish",
                        json={"playlist_id": playlist_id, "user_tags": ["christmas"]})
        assert r.status_code == 200, r.data
        assert r.get_json()["catalog"]["user_tags"] == ["christmas"]
        assert pushed == [(pid, playlist_id)]
        r = client.post("/api/playlist-catalog/publish",
                        json={"playlist_id": playlist_id, "user_tags": "christmas"})
        assert r.status_code == 400, r.data
        assert r.get_json()["error"] == "bad_tags"
        assert pushed == [(pid, playlist_id)]
        assert CAT.state_of(app_db, pid, playlist_id)["user_tags"] == ["christmas"]
    finally:
        with app_db._get_connection() as conn:
            conn.execute("DELETE FROM mirrored_playlists WHERE source_playlist_id = 'catpl-repush'")
            conn.execute("DELETE FROM playlist_catalog WHERE profile_id = ?", (pid,))
            conn.commit()
        app_db.delete_profile(pid)


def test_unpublishing_keeps_the_makers_tags(db, shelf, node):
    CAT.save_user_tags(db, shelf["pid"], shelf["playlist_id"], ["workout"])
    _link(db, shelf)
    cfg = _config()
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], True, origin="https://me.example")
    CAT.set_published(db, cfg, shelf["pid"], shelf["playlist_id"], False)
    assert CAT.state_of(db, shelf["pid"], shelf["playlist_id"]) == {
        "published": False, "last_error": None, "user_tags": ["workout"]}
