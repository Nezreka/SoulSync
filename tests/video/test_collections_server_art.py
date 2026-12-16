"""Collection artwork from the server (#2790 #2791 #2792).

#2790: an adopted Plex collection showed a member collage in Collection Studio
instead of its own Plex poster. Adoption never read the poster, the card had
nothing to show, and the bulk "Refresh artwork" collaged every poster-less
collection, adopted ones included. These pin the fix: adopted cards show the
cached server poster, a collage only when the server has none, and nothing is
ever written to the server.
"""

from __future__ import annotations

import pytest

from core.video.collections import poster_gen, server_art
from core.video.collections.server_cleanup import adopt_collections
from database.video_database import VideoDatabase

JPEG_A = b"\xff\xd8\xff\xe0" + b"A" * 64
JPEG_B = b"\xff\xd8\xff\xe0" + b"B" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"P" * 32


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "video_library.db"
    # the poster cache lives beside the db: keep it in tmp
    monkeypatch.setenv("VIDEO_DATABASE_PATH", str(path))
    return VideoDatabase(database_path=str(path))


@pytest.fixture()
def root(tmp_path):
    return tmp_path / "art"


class FakePlex:
    """A server with collections, their poster keys and images. Every write
    method records the call, so a test can prove nothing was written."""
    server_name = "plex"

    def __init__(self):
        self.members = {}          # server_id -> member ids
        self.art = {}              # server_id -> (key, composite, bytes)
        self.fetches = []
        self.writes = []
        self.down = False
        self.broken = set()        # server ids whose download fails

    def collection_art_index(self):
        if self.down:
            raise ConnectionError("connection refused")
        return {sid: {"key": k, "composite": c} for sid, (k, c, _) in self.art.items()}

    def fetch_collection_art(self, sid, key):
        self.fetches.append(sid)
        if sid in self.broken:
            raise TimeoutError("read timed out")
        k, _, data = self.art[sid]
        return data if k == key else None

    def collection_member_ids(self, sid):
        return self.members.get(str(sid))

    def find_collection(self, kind, name):
        return None

    def create_collection(self, kind, name, ids):
        self.writes.append(("create", name))
        return {"ok": True, "server_id": "new-" + name}

    def collection_add(self, cid, ids):
        self.writes.append(("add", cid))
        return {"ok": True}

    def collection_remove(self, cid, ids):
        self.writes.append(("remove", cid))
        return {"ok": True}

    def set_collection_meta(self, cid, **kw):
        self.writes.append(("meta", cid, kw))
        return {"ok": True}

    def delete_collection(self, cid):
        self.writes.append(("delete", cid))
        return {"ok": True}


def _seed_movies(db):
    conn = db._get_connection()
    try:
        for mid in range(1, 5):
            conn.execute("INSERT INTO movies (id, server_source, server_id, tmdb_id, title, has_file) "
                         "VALUES (?,?,?,?,?,1)", (mid, "plex", f"m{mid}", 600 + mid, f"M{mid}"))
        conn.commit()
    finally:
        conn.close()


def _adopt(db, src, *pairs):
    """Adopt server collections [(server_id, name)] and return their definition ids."""
    _seed_movies(db)
    for sid, _ in pairs:
        src.members.setdefault(sid, ["m1", "m2"])
    r = adopt_collections(db, [{"server_id": s, "name": n} for s, n in pairs], source=src)
    return [a["definition_id"] for a in r["adopted"]]


def _row(db, did):
    return next(r for r in db.list_collection_definitions(with_definition=True) if r["id"] == did)


# ── #2790: adopted cards show the server's poster ─────────────────────────────
def test_adopted_collection_shows_its_server_poster_not_a_collage(db, root):
    src = FakePlex()
    src.art["k20"] = ("/library/metadata/k20/thumb/1700000000", False, JPEG_A)
    did, = _adopt(db, src, ("k20", "20th Century Studios"))

    # before the server is asked: no collage is made for it (the old bug)
    assert server_art.needs_generated(_row(db, did)) is False
    assert did not in [c["id"] for c in poster_gen.regenerate_candidates(db)]

    out = server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    assert out["updated"] == 1
    row = _row(db, did)
    url = server_art.display_poster(row, "follow")
    assert url.startswith(f"/api/video/collections/{did}/poster?art=server&v=")
    assert not poster_gen.is_generated_ref(url)              # the server's, never ours to push
    assert server_art.display_kind(row, "follow") == "server"
    assert server_art.plan(db, src, filter="generated", root=root)["items"] == []
    assert server_art.read_server_art(did, root) == JPEG_A
    # with a poster on the server, the bulk collage refresh leaves it alone
    assert did not in [c["id"] for c in poster_gen.regenerate_candidates(db)]
    assert src.writes == []                                 # plex unchanged


def test_an_old_collage_on_an_adopted_collection_gives_way_to_the_server_poster(db, root):
    """The reporter's state: the old bulk refresh already collaged them."""
    src = FakePlex()
    src.art["a24"] = ("/library/metadata/a24/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("a24", "A24"))
    db.update_collection_definition(did, poster_url=f"/api/video/collections/{did}/poster?v=deadbeef")
    assert server_art.display_kind(_row(db, did), "follow") == "generated"
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    assert server_art.display_kind(_row(db, did), "follow") == "server"


def test_collage_only_when_the_server_has_no_poster(db, root):
    src = FakePlex()
    src.art["j1"] = (None, False, None)          # jellyfin boxset with no Primary image
    did, = _adopt(db, src, ("j1", "Bare"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    row = _row(db, did)
    assert row["server_art_at"] and not row["server_art_url"]
    assert server_art.needs_generated(row) is True
    assert did in [c["id"] for c in poster_gen.regenerate_candidates(db)]


def test_plex_composite_is_followed_but_auto_prefers_a_collage(db, root):
    src = FakePlex()
    src.art["c1"] = ("/library/collections/c1/composite/1", True, JPEG_A)
    did, = _adopt(db, src, ("c1", "No chosen poster"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    row = _row(db, did)
    assert server_art.display_kind(row, "follow") == "composite"   # what plex shows
    assert server_art.needs_generated(row, "follow") is False
    db.update_collection_definition(did, art_source="auto")
    row = _row(db, did)
    assert server_art.needs_generated(row) is True                 # auto: collage fallback
    db.update_collection_definition(did, poster_url=f"/api/video/collections/{did}/poster?v=1")
    assert server_art.display_kind(_row(db, did)) == "generated"


# ── sync never writes art to the server for adopted collections ──────────────
def _sync(db, src, did, **kw):
    from core.video.collections.sync import sync_collection
    return sync_collection(db, db.get_collection_definition(did), source=src, force=True, **kw)


def test_sync_never_uploads_art_for_an_adopted_collection(db, root, monkeypatch):
    monkeypatch.setattr("core.video.collections.sync.read_poster", lambda d: b"collage")
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Kometa Set"))
    db.update_collection_definition(did, poster_url=f"/api/video/collections/{did}/poster?v=abc")
    gen = []
    r = _sync(db, src, did, poster_generator=lambda d, o: gen.append(d["id"]) or None)
    assert r["ok"]
    assert [w for w in src.writes if w[0] == "meta"] == []          # no art, no meta at all
    assert gen == []


def test_sync_still_pushes_soulsync_art_for_its_own_collections(db, root, monkeypatch):
    src = FakePlex()
    _seed_movies(db)
    did = db.create_collection_definition("Mine", kind="list", media_type="movie",
                                          definition={"source": "static", "tmdb_ids": [601]})
    db.update_collection_definition(did, poster_url=f"/api/video/collections/{did}/poster?v=abc")
    monkeypatch.setattr("core.video.collections.sync.read_poster", lambda d: b"collage")
    _sync(db, src, did)
    meta = [w for w in src.writes if w[0] == "meta"]
    assert meta[0][2]["poster_bytes"] == b"collage"
    # switched to follow the server: no upload, and the signature doesn't count the poster
    db.update_collection_definition(did, art_source="follow")
    src.writes.clear()
    _sync(db, src, did)
    meta = [w for w in src.writes if w[0] == "meta"]
    assert meta[0][2]["poster_bytes"] is None and meta[0][2]["poster_url"] is None


def test_the_signature_ignores_art_that_is_never_pushed(db):
    from core.video.collections.sync import members_signature
    base = {"name": "A", "definition": {"keep_server_art": True}}
    a = members_signature(dict(base, poster_url=None), ["1"])
    b = members_signature(dict(base, poster_url="/api/video/collections/1/poster?v=2"), ["1"])
    assert a == b
    mine = {"name": "A", "definition": {}}
    assert (members_signature(dict(mine, poster_url=None), ["1"])
            != members_signature(dict(mine, poster_url="/api/video/collections/1/poster?v=2"), ["1"]))


# ── #2791: the refresh ────────────────────────────────────────────────────────
def test_a_second_refresh_with_unchanged_posters_changes_nothing(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    src.art["k2"] = ("/library/metadata/k2/thumb/1", False, PNG)
    ids = _adopt(db, src, ("k1", "One"), ("k2", "Two"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    before = [db.get_collection_definition(i) for i in ids]
    src.fetches.clear()

    p = server_art.plan(db, src, root=root)
    assert p["counts"] == {"update": 0, "unchanged": 2, "skip": 0, "fail": 0}
    out = server_art.apply_plan(db, src, p["items"], root=root)
    assert out == {"updated": 0, "unchanged": 2, "skipped": 0, "failed": 0}
    assert src.fetches == []                                    # no downloads
    assert [db.get_collection_definition(i) for i in ids] == before


def test_a_changed_plex_poster_is_picked_up_and_nothing_else_moves(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    first = db.get_collection_definition(did)
    ledger = db.get_collection_sync(did)

    src.art["k1"] = ("/library/metadata/k1/thumb/2", False, JPEG_B)   # new poster in plex
    p = server_art.plan(db, src, root=root)
    assert [i["action"] for i in p["items"]] == ["update"]
    server_art.apply_plan(db, src, p["items"], root=root)
    after = db.get_collection_definition(did)
    assert after["server_art_url"] != first["server_art_url"]
    assert server_art.read_server_art(did, root) == JPEG_B
    # membership, definition, ledger and edit time untouched; plex never written
    for k in ("definition", "updated_at", "sync_mode", "name", "poster_url"):
        assert after[k] == first[k], k
    assert db.get_collection_sync(did) == ledger
    assert src.writes == []


def test_unreachable_server_keeps_the_last_good_poster(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    good = db.get_collection_definition(did)["server_art_url"]

    src.down = True
    p = server_art.plan(db, src, root=root)
    assert p["items"][0]["action"] == "fail" and "unreachable" in p["items"][0]["reason"]
    server_art.apply_plan(db, src, p["items"], root=root)
    row = db.get_collection_definition(did)
    assert row["server_art_url"] == good and "unreachable" in row["server_art_error"]
    assert server_art.read_server_art(did, root) == JPEG_A


def test_a_failed_download_keeps_current_art_and_a_retry_fixes_it(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    src.art["k2"] = ("/library/metadata/k2/thumb/1", False, JPEG_B)
    d1, d2 = _adopt(db, src, ("k1", "One"), ("k2", "Two"))
    src.broken = {"k2"}
    items = server_art.plan(db, src, root=root)["items"]
    out = server_art.apply_plan(db, src, items, root=root)
    assert out["updated"] == 1 and out["failed"] == 1
    failed = [i for i in items if i["outcome"] == "failed"]
    assert failed[0]["id"] == d2 and "read timed out" in failed[0]["reason"]
    assert db.get_collection_definition(d2)["server_art_url"] is None

    src.broken = set()                                          # retry just the failed ones
    retry = server_art.plan(db, src, ids=[d2], root=root)["items"]
    assert server_art.apply_plan(db, src, retry, root=root)["updated"] == 1
    assert db.get_collection_definition(d2)["server_art_error"] is None


def test_a_failed_download_of_a_changed_poster_keeps_the_cached_one(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    good = db.get_collection_definition(did)

    src.art["k1"] = ("/library/metadata/k1/thumb/2", False, JPEG_B)
    src.broken = {"k1"}
    items = server_art.plan(db, src, root=root)["items"]
    assert server_art.apply_plan(db, src, items, root=root)["failed"] == 1
    row = db.get_collection_definition(did)
    assert row["server_art_url"] == good["server_art_url"]
    assert row["server_art_key"] == good["server_art_key"]      # so the next run tries again
    assert "read timed out" in row["server_art_error"]
    assert server_art.read_server_art(did, root) == JPEG_A


def test_custom_posters_are_protected_unless_asked(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Mine"))
    db.update_collection_definition(did, poster_url="https://example.invalid/mine.jpg")
    item = server_art.plan(db, src, root=root)["items"][0]
    assert item["action"] == "skip" and "protected" in item["reason"]

    p = server_art.plan(db, src, include_custom=True, root=root)
    server_art.apply_plan(db, src, p["items"], root=root)
    row = _row(db, did)
    assert row["art_source"] == "follow" and server_art.display_kind(row) == "server"
    assert row["custom_poster_url"] == "https://example.invalid/mine.jpg"   # kept for a switch back


def test_skip_reasons_and_filters(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    src.art["k2"] = ("/library/metadata/k2/thumb/1", False, JPEG_A)
    d1, d2 = _adopt(db, src, ("k1", "One"), ("k2", "Two"))
    del src.art["k2"]                                           # gone from plex
    db.update_collection_definition(d1, poster_url=f"/api/video/collections/{d1}/poster?v=1")
    mine = db.create_collection_definition("Unsynced")
    made = db.create_collection_definition("Made here")
    db.record_collection_sync(made, server_source="plex", server_id="k9", members_sig="x",
                              member_count=1)
    by = {i["id"]: i for i in server_art.plan(db, src, root=root)["items"]}
    assert by[d1]["action"] == "update"
    assert by[d2]["action"] == "fail" and by[d2]["reason"] == "not found on the server"
    assert by[mine]["reason"].startswith("not on the server")
    assert by[made]["reason"] == "artwork source is Generated"

    assert [i["id"] for i in server_art.plan(db, src, filter="generated", root=root)["items"]] == [d1]
    missing = {i["id"] for i in server_art.plan(db, src, filter="missing", root=root)["items"]}
    assert d1 not in missing and d2 in missing
    assert server_art.plan(db, src, media_type="show", root=root)["items"] == []


def test_the_job_reports_progress_and_results(db, root, monkeypatch):
    monkeypatch.setattr(server_art, "_BATCH", 2)                # 5 items: three batches
    src = FakePlex()
    for n in range(5):
        src.art[f"k{n}"] = (f"/library/metadata/k{n}/thumb/1", False, JPEG_A)
    _adopt(db, src, *[(f"k{n}", f"C{n}") for n in range(5)])
    events = []
    server_art.set_server_art_progress_emitter(lambda name, payload: events.append((name, payload)))
    try:
        assert server_art._channel.acquire()
        try:
            r = server_art.run_refresh(db, src, root=root)
        finally:
            server_art._channel.release()
    finally:
        server_art.set_server_art_progress_emitter(None)
    assert r["updated"] == 5
    s = server_art.status()
    assert s["phase"] == "done" and s["done"] == 5 and s["updated"] == 5
    assert len(s["results"]) == 5 and all(x["outcome"] == "updated" for x in s["results"])
    assert events and events[0][0] == "collections:server-art"
    assert "results" not in events[-1][1]                       # the socket carries counts only


def test_start_refresh_refuses_to_overlap(db):
    src = FakePlex()
    assert server_art._channel.acquire()
    try:
        r = server_art.start_refresh(db, source=src)
        assert r["ok"] is False and "already running" in r["error"]
    finally:
        server_art._channel.release()


# ── #2792: follow the server during sync, keep custom ────────────────────────
def test_sync_all_follows_a_poster_change_and_keeps_a_custom_override(db, root, monkeypatch):
    from core.video.collections.sync import sync_all_collections
    monkeypatch.setattr(server_art, "posters_root", lambda: root)
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    src.art["k2"] = ("/library/metadata/k2/thumb/1", False, JPEG_A)
    follow, custom = _adopt(db, src, ("k1", "Follows"), ("k2", "Custom"))
    db.update_collection_definition(custom, art_source="custom",
                                    poster_url="https://example.invalid/c.jpg")
    sync_all_collections(db, source=src, force=True)
    first = db.get_collection_definition(follow)["server_art_url"]
    assert first

    src.art["k1"] = ("/library/metadata/k1/thumb/2", False, JPEG_B)
    src.art["k2"] = ("/library/metadata/k2/thumb/2", False, JPEG_B)
    sync_all_collections(db, source=src, force=True)
    assert db.get_collection_definition(follow)["server_art_url"] != first
    c = _row(db, custom)
    assert server_art.display_poster(c) == "https://example.invalid/c.jpg"
    assert c["server_art_url"] is None                          # custom never re-cached
    assert not [w for w in src.writes if w[0] == "meta" and (w[2]["poster_url"] or w[2]["poster_bytes"])]


def test_sync_all_with_plex_down_keeps_posters(db, root, monkeypatch):
    from core.video.collections.sync import sync_all_collections
    monkeypatch.setattr(server_art, "posters_root", lambda: root)
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Follows"))
    sync_all_collections(db, source=src, force=True)
    good = db.get_collection_definition(did)["server_art_url"]
    src.down = True
    sync_all_collections(db, source=src, force=True)
    assert db.get_collection_definition(did)["server_art_url"] == good


def test_the_default_applies_to_adopted_collections_only(db):
    src = FakePlex()
    did, = _adopt(db, src, ("k1", "Adopted"))
    made = db.create_collection_definition("Made here")
    assert server_art.effective_source(_row(db, did), server_art.get_default(db)) == "follow"
    assert server_art.set_default(db, "generated") and not server_art.set_default(db, "custom")
    assert server_art.effective_source(_row(db, did), server_art.get_default(db)) == "generated"
    assert server_art.effective_source(_row(db, made), "follow") == "generated"
    db.update_collection_definition(did, art_source="auto")
    assert server_art.effective_source(_row(db, did), "generated") == "auto"
    db.update_collection_definition(did, art_source="default")
    assert _row(db, did)["art_source"] is None


def test_changing_the_art_source_leaves_updated_at_alone(db):
    did = db.create_collection_definition("X")
    before = db.get_collection_definition(did)["updated_at"]
    conn = db._get_connection()
    conn.execute("UPDATE collection_definitions SET updated_at='2000-01-01 00:00:00' WHERE id=?", (did,))
    conn.commit()
    conn.close()
    db.update_collection_definition(did, art_source="follow")
    assert db.get_collection_definition(did)["updated_at"] == "2000-01-01 00:00:00" != before


def test_player_shelves_show_the_display_poster(db, root):
    from core.player.collections import _shape
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))
    server_art.apply_plan(db, src, server_art.plan(db, src, root=root)["items"], root=root)
    row = next(r for r in db.collection_shelves() if r["id"] == did)
    shaped = _shape(row, [1, 2], art_default="follow")
    assert shaped["poster"].startswith(f"/api/player/collections/{did}/poster?art=server&v=")


# ── the servers' listings ─────────────────────────────────────────────────────
def test_plex_index_reads_thumbs_and_spots_the_composite():
    from types import SimpleNamespace as NS

    from core.video.sources import PlexVideoSource
    cols = [NS(ratingKey=1, thumb="/library/metadata/1/thumb/170"),
            NS(ratingKey=2, thumb="/library/collections/2/composite/171?width=400"),
            NS(ratingKey=3, thumb=None)]
    sec = NS(type="movie", title="Movies", collections=lambda: cols)
    srv = NS(library=NS(sections=lambda: [sec]))
    idx = PlexVideoSource(srv).collection_art_index()
    assert idx == {"1": {"key": "/library/metadata/1/thumb/170", "composite": False},
                   "2": {"key": "/library/collections/2/composite/171?width=400", "composite": True},
                   "3": {"key": None, "composite": False}}

    def boom():
        raise ConnectionError("down")
    bad = NS(library=NS(sections=lambda: [NS(type="movie", title="M", collections=boom)]))
    with pytest.raises(RuntimeError):
        PlexVideoSource(bad).collection_art_index()


def test_jellyfin_index_uses_the_primary_image_tag():
    from core.video.sources import JellyfinVideoSource
    src = JellyfinVideoSource.__new__(JellyfinVideoSource)
    src.uid = "u"
    src._req = lambda path, params=None: {"Items": [
        {"Id": "b1", "ImageTags": {"Primary": "abc"}}, {"Id": "b2", "ImageTags": {}}]}
    assert src.collection_art_index() == {"b1": {"key": "primary:abc", "composite": False},
                                          "b2": {"key": None, "composite": False}}
    src._req = lambda path, params=None: None
    with pytest.raises(RuntimeError):
        src.collection_art_index()


# ── the API ───────────────────────────────────────────────────────────────────
def _client(db):
    from flask import Flask

    import api.video as videoapi
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_api_list_preview_poster_and_default(db, monkeypatch):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, PNG)
    did, = _adopt(db, src, ("k1", "Studio"))
    monkeypatch.setattr("core.video.collections.sync.get_collection_source", lambda: src)
    c = _client(db)

    r = c.post("/api/video/collections/artwork/server/preview", json={"filter": "missing"}).get_json()
    assert r["ok"] and r["counts"]["update"] == 1 and src.fetches == []    # preview downloads nothing
    assert c.post("/api/video/collections/artwork/server/preview",
                  json={"ids": "x"}).status_code == 400

    server_art.apply_plan(db, src, server_art.plan(db, src)["items"])
    row = next(x for x in c.get("/api/video/collections").get_json()["collections"] if x["id"] == did)
    assert row["display_kind"] == "server" and row["art_source_effective"] == "follow"
    img = c.get(row["display_poster"])
    assert img.status_code == 200 and img.mimetype == "image/png" and img.data == PNG

    full = c.get(f"/api/video/collections/{did}").get_json()["collection"]
    assert full["display_kind"] == "server" and full["art_adopted"] is True

    assert c.put(f"/api/video/collections/{did}", json={"art_source": "bogus"}).status_code == 400
    assert c.put(f"/api/video/collections/{did}", json={"art_source": "auto"}).get_json()["ok"]
    assert c.get("/api/video/collections/artwork/default").get_json() == {"default": "follow"}
    assert c.put("/api/video/collections/artwork/default", json={"default": "x"}).status_code == 400
    assert c.put("/api/video/collections/artwork/default", json={"default": "auto"}).get_json()["ok"]
    assert server_art.get_default(db) == "auto"
    assert src.writes == []


# ── review fixes ──────────────────────────────────────────────────────────────
def test_plex_download_sends_the_token_in_a_header_not_the_url():
    from types import SimpleNamespace as NS

    from core.video.sources import PlexVideoSource
    calls = []

    class Session:
        def get(self, url, headers=None, timeout=None):
            calls.append((url, headers))
            raise ConnectionError(f"HTTPConnectionPool: Max retries exceeded with url: {url}")

    srv = NS(_session=Session(), _token="SECRETTOKEN",
             url=lambda key, includeToken=False: "http://plex:32400" + key
             + ("?X-Plex-Token=SECRETTOKEN" if includeToken else ""),
             _headers=lambda: {"X-Plex-Token": "SECRETTOKEN"})
    with pytest.raises(ConnectionError) as e:
        PlexVideoSource(srv).fetch_collection_art("1", "/library/metadata/1/thumb/2")
    assert "SECRETTOKEN" not in str(e.value)
    assert calls[0][1] == {"X-Plex-Token": "SECRETTOKEN"}


def test_tokens_never_reach_the_stored_or_returned_error(db, root, monkeypatch):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))

    def leaky(sid, key):
        raise ConnectionError("Max retries exceeded with url: /thumb?X-Plex-Token=SECRETTOKEN&a=1 "
                              "and /Items/1?api_key=JFKEY")
    src.fetch_collection_art = leaky
    items = server_art.plan(db, src, root=root)["items"]
    server_art.apply_plan(db, src, items, root=root)
    stored = db.get_collection_definition(did)["server_art_error"]
    assert "SECRETTOKEN" not in stored and "JFKEY" not in stored and "X-Plex-Token=***" in stored
    assert "SECRETTOKEN" not in items[0]["reason"]

    # a row stored before the fix is scrubbed on the way out too
    db.note_collection_server_art_error(did, "url?X-Plex-Token=OLDSECRET")
    monkeypatch.setattr("core.video.collections.sync.get_collection_source", lambda: src)
    c = _client(db)
    assert b"OLDSECRET" not in c.get("/api/video/collections").data
    assert b"OLDSECRET" not in c.get(f"/api/video/collections/{did}").data
    server_art._RESULTS[:] = [{"id": did, "reason": "x?token=RESSECRET", "outcome": "failed"}]
    assert "RESSECRET" not in str(server_art.status(with_results=True))
    assert server_art.scrub("a?api_key=k&X-Plex-Token=t") == "a?api_key=***&X-Plex-Token=***"


def test_existing_hand_set_posters_move_to_the_custom_slot(db):
    did = db.create_collection_definition("Legacy")
    gen = db.create_collection_definition("Gen")
    conn = db._get_connection()
    conn.execute("UPDATE collection_definitions SET poster_url='https://example.invalid/l.jpg' WHERE id=?",
                 (did,))
    conn.execute("UPDATE collection_definitions SET poster_url=? WHERE id=?",
                 (f"/api/video/collections/{gen}/poster?v=1", gen))
    VideoDatabase._split_custom_posters(conn)
    VideoDatabase._split_custom_posters(conn)                    # idempotent
    conn.commit()
    conn.close()
    legacy = db.get_collection_definition(did)
    assert legacy["custom_poster_url"] == "https://example.invalid/l.jpg" and legacy["poster_url"] is None
    assert db.get_collection_definition(gen)["poster_url"] == f"/api/video/collections/{gen}/poster?v=1"


def test_switching_sources_is_lossless_and_generated_never_pushes_a_hand_url(db, monkeypatch):
    from core.video.collections.sync import sync_collection
    monkeypatch.setattr("core.video.collections.sync.read_poster", lambda d: b"collage")
    _seed_movies(db)
    did = db.create_collection_definition("Mine", kind="list", media_type="movie",
                                          definition={"source": "static", "tmdb_ids": [601]},
                                          poster_url="https://example.invalid/mine.jpg")
    row = _row(db, did)
    assert row["custom_poster_url"] == "https://example.invalid/mine.jpg" and not row["poster_url"]
    assert server_art.effective_source(row) == "custom"

    db.update_collection_definition(did, art_source="generated")
    row = _row(db, did)
    assert server_art.needs_generated(row) is True               # a hand url is no collage
    assert server_art.pushed_poster(row) is None                 # and never pushed as one
    stray = {"id": did, "art_source": "generated", "poster_url": "https://example.invalid/stray.jpg"}
    assert server_art.needs_generated(stray) is True             # a stray hand url in the route slot too
    gen = []

    def generator(d, owned):
        url = f"/api/video/collections/{did}/poster?v=abc"
        db.update_collection_definition(did, poster_url=url)
        gen.append(url)
        return url
    src = FakePlex()
    sync_collection(db, db.get_collection_definition(did), source=src, force=True,
                    poster_generator=generator)
    meta = [w for w in src.writes if w[0] == "meta"][0][2]
    assert gen and meta["poster_bytes"] == b"collage" and meta["poster_url"] is None
    assert server_art.display_kind(_row(db, did)) == "generated"

    db.update_collection_definition(did, art_source="custom")    # back: the url is still there
    row = _row(db, did)
    assert server_art.display_poster(row) == "https://example.invalid/mine.jpg"
    assert server_art.pushed_poster(row) == "https://example.invalid/mine.jpg"
    db.update_collection_definition(did, art_source="generated")
    assert server_art.display_kind(_row(db, did)) == "generated"    # the collage is still there too


def test_no_server_listing_when_nothing_follows(db, root):
    src = FakePlex()
    calls = []
    real = src.collection_art_index
    src.collection_art_index = lambda: calls.append(1) or real()
    made = db.create_collection_definition("Made here")
    db.record_collection_sync(made, server_source="plex", server_id="k9", members_sig="x",
                              member_count=1)
    server_art.refresh_following(db, src, root=root)
    server_art.plan(db, src, root=root)
    assert calls == []
    did, = _adopt(db, src, ("k1", "Adopted"))
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    server_art.refresh_following(db, src, root=root)
    assert calls == [1]


def test_the_sync_pass_shares_the_job_lock_and_reports_progress(db, root):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Adopted"))
    assert server_art._channel.acquire()                          # a manual refresh is running
    try:
        assert server_art.refresh_following(db, src, root=root)["updated"] == 0
        assert db.get_collection_definition(did)["server_art_url"] is None
    finally:
        server_art._channel.release()
    events = []
    server_art.set_server_art_progress_emitter(lambda name, payload: events.append(payload))
    try:
        assert server_art.refresh_following(db, src, root=root)["updated"] == 1
    finally:
        server_art.set_server_art_progress_emitter(None)
    assert events and events[-1]["phase"] == "done" and events[-1]["running"] is False
    assert not server_art._channel.job["running"]
    assert [p.name for p in root.iterdir() if p.name.endswith(".tmp")] == []


def test_deleting_a_collection_removes_its_cached_art(db, monkeypatch):
    src = FakePlex()
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Adopted"))
    server_art.apply_plan(db, src, server_art.plan(db, src)["items"])
    gen = poster_gen.poster_path(did)
    gen.write_bytes(JPEG_B)
    assert server_art.server_art_path(did).is_file()
    assert _client(db).delete(f"/api/video/collections/{did}").get_json()["ok"]
    assert not server_art.server_art_path(did).exists() and not gen.exists()


class CountingServer(FakePlex):
    """A server that reports its presentation and counts every write."""
    def __init__(self, meta=None):
        super().__init__()
        self.meta = meta or {}
        self.reorders = []

    def collection_meta(self, sid):
        return dict(self.meta)

    def collection_reorder(self, cid, ids):
        self.reorders.append(cid)
        return {"ok": True}


def test_an_untouched_adopted_collection_never_writes_to_the_server(db):
    from core.video.collections.sync import sync_collection
    src = CountingServer({"sort_order": "alpha", "summary": "Kometa's words"})
    src.art["k1"] = ("/library/metadata/k1/thumb/1", False, JPEG_A)
    did, = _adopt(db, src, ("k1", "Studio"))
    row = db.get_collection_definition(did)
    assert row["sort_order"] == "alpha" and row["summary"] == "Kometa's words"   # the server's values

    for _ in range(2):
        sync_collection(db, db.get_collection_definition(did), source=src, force=True)
    # a signature change (an old collage landing in poster_url) re-syncs: still nothing
    db.update_collection_definition(did, poster_url=f"/api/video/collections/{did}/poster?v=1")
    sync_collection(db, db.get_collection_definition(did), source=src)
    assert [w for w in src.writes if w[0] in ("meta", "create", "remove", "delete")] == []
    assert src.reorders == []

    # the user changes the sort in soulsync: that field, and only it, goes over once
    db.update_collection_definition(did, sort_order="release")
    sync_collection(db, db.get_collection_definition(did), source=src, force=True)
    metas = [w[2] for w in src.writes if w[0] == "meta"]
    assert len(metas) == 1 and metas[0]["sort"] == "release"
    assert metas[0]["summary"] is None and metas[0]["pinned"] is None and metas[0]["mode"] is None
    assert metas[0]["poster_url"] is None and metas[0]["poster_bytes"] is None
    sync_collection(db, db.get_collection_definition(did), source=src, force=True)
    assert len([w for w in src.writes if w[0] == "meta"]) == 1


def test_an_adopted_collection_from_before_the_baseline_pushes_nothing(db):
    from core.video.collections.sync import sync_collection
    src = CountingServer()
    did, = _adopt(db, src, ("k1", "Old"))
    db.set_collection_adopt_meta(did, None)                      # adopted by an older build
    db.update_collection_definition(did, pinned=True)            # whatever it holds now
    sync_collection(db, db.get_collection_definition(did), source=src, force=True)
    assert [w for w in src.writes if w[0] == "meta"] == []
    assert db.get_collection_definition(did)["adopt_meta"]       # recorded now


def test_an_adopted_custom_order_is_never_pushed_back_unless_edited(db):
    """A server collection in custom order: SoulSync keeps it, never re-sends it."""
    from core.video.collections.sync import sync_collection
    src = CountingServer({"sort_order": "custom"})
    did, = _adopt(db, src, ("k1", "Hand ordered"))
    assert db.get_collection_definition(did)["sort_order"] == "custom"
    sync_collection(db, db.get_collection_definition(did), source=src, force=True)
    assert src.reorders == [] and [w for w in src.writes if w[0] == "meta"] == []
