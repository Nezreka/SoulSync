"""Seam tests for the isolated /api/video blueprint (experimental branch).

Verifies the blueprint builds with its route, the dashboard endpoint returns
real (zeroed) JSON against an empty video.db, and that the video API package
imports nothing from the music side.
"""

from __future__ import annotations

from pathlib import Path

from flask import Flask


def _make_client(tmp_path):
    # Inject a tmp-backed DB directly so the endpoint never falls back to the
    # real default path (no stray database/video_library.db in the repo).
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client(), videoapi


def _client_as(tmp_path, *, is_admin=True, can_download=True):
    """A test client whose app-level before_request stamps g.is_admin / g.can_download
    (as web_server does in production) so the video blueprint's permission gate can be
    exercised for non-admin / download-disabled profiles."""
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    app = Flask(__name__)

    @app.before_request
    def _stamp_g():
        from flask import g
        g.is_admin = is_admin
        g.can_download = can_download

    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_settings_endpoints_are_admin_only(tmp_path):
    """Parity with music's @admin_only: settings that expose OR mutate tokens/keys/server/
    download config are blocked for non-admins — INCLUDING the GETs that leaked raw keys."""
    c = _client_as(tmp_path, is_admin=False)
    gated = [
        ("get", "/api/video/enrichment/config"),   # was returning every API key raw
        ("get", "/api/video/downloads/slskd"),     # was returning the shared slskd api_key
        ("get", "/api/video/server-config"),
        ("get", "/api/video/libraries"),
        ("get", "/api/video/enrichment/priority"),
        ("post", "/api/video/enrichment/config"),
        ("post", "/api/video/downloads/slskd"),
        ("post", "/api/video/downloads/config"),
        ("post", "/api/video/downloads/quality"),
        ("post", "/api/video/downloads/youtube-quality"),
        ("post", "/api/video/organization"),
        ("post", "/api/video/server-config"),
        ("post", "/api/video/server"),
        ("post", "/api/video/libraries"),
        ("post", "/api/video/jellyfin/user"),
        ("post", "/api/video/enrichment/resync-details"),
    ]
    for method, url in gated:
        r = getattr(c, method)(url, json={})
        assert r.status_code == 403, "%s %s must be admin-only" % (method.upper(), url)


def test_library_management_is_admin_only(tmp_path):
    """Parity with music's @admin_only library edits (delete/sync/clear-match/batch): mutating
    library metadata / artwork / monitoring / the download blocklist is admin-only."""
    c = _client_as(tmp_path, is_admin=False)
    gated = [
        ("post", "/api/video/bulk/start"),
        ("post", "/api/video/monitor"),
        ("post", "/api/video/detail/show/5/season/1/monitor"),
        ("put", "/api/video/detail/movie/5/overrides"),
        ("post", "/api/video/episode/monitor"),
        ("post", "/api/video/poster/set"),
        ("post", "/api/video/downloads/blocklist"),
        ("put", "/api/video/detail/movie/5/metadata"),
        ("post", "/api/video/detail/movie/5/lock"),
        ("post", "/api/video/detail/movie/5/refresh-art"),
    ]
    for method, url in gated:
        r = getattr(c, method)(url, json={})
        assert r.status_code == 403, "%s %s must be admin-only" % (method.upper(), url)
    # ...but READING an item's detail stays open (it's a content view, not a mutation).
    assert c.get("/api/video/detail/movie/5").status_code != 403


def test_content_reads_stay_open_for_non_admins(tmp_path):
    """The config GETs a non-admin's download modal / content views legitimately need
    (library paths, quality tiers, server presence, UI prefs) must NOT be gated."""
    c = _client_as(tmp_path, is_admin=False)
    for url in ["/api/video/downloads/config", "/api/video/downloads/quality",
                "/api/video/downloads/youtube-quality", "/api/video/prefs",
                "/api/video/server", "/api/video/service-status"]:
        assert c.get(url).status_code != 403, "GET %s must stay open" % url


def test_admin_passes_the_settings_gate(tmp_path):
    c = _client_as(tmp_path, is_admin=True)
    for url in ["/api/video/enrichment/config", "/api/video/downloads/slskd",
                "/api/video/libraries", "/api/video/server-config"]:
        assert c.get(url).status_code != 403


def test_download_actions_require_can_download(tmp_path):
    """A download-disabled profile can't start a download by ANY route — grab, pack (via the
    grab prefix), retry, or a YouTube fetch — not just the two the old gate covered."""
    c = _client_as(tmp_path, is_admin=True, can_download=False)
    for url in ["/api/video/downloads/grab", "/api/video/downloads/grab-pack",
                "/api/video/downloads/retry", "/api/video/youtube/download",
                "/api/video/wishlist/add", "/api/video/watchlist/add"]:
        r = c.post(url, json={})
        assert r.status_code == 403, "POST %s must require can_download" % url


def test_blueprint_exposes_dashboard_route():
    from api.video import create_video_blueprint
    app = Flask(__name__)
    app.register_blueprint(create_video_blueprint(), url_prefix="/api/video")
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/api/video/dashboard" in rules
    assert "/api/video/scan/request" in rules
    assert "/api/video/scan/status" in rules
    assert "/api/video/scan/stop" in rules
    assert "/api/video/scan/server" in rules
    assert "/api/video/scan/server/status" in rules
    assert "/api/video/library" in rules
    assert "/api/video/libraries" in rules
    assert "/api/video/server" in rules
    assert "/api/video/service-status" in rules
    assert any(r.startswith("/api/video/poster/") for r in rules)
    assert "/api/video/enrichment/services" in rules
    assert "/api/video/enrichment/<service>/status" in rules
    assert "/api/video/enrichment/<service>/unmatched" in rules
    assert "/api/video/enrichment/config" in rules
    assert "/api/video/enrichment/<service>/test" in rules
    assert "/api/video/detail/show/<int:show_id>" in rules
    assert "/api/video/detail/movie/<int:movie_id>" in rules
    assert "/api/video/detail/show/<int:show_id>/refresh-art" in rules
    assert "/api/video/detail/movie/<int:movie_id>/refresh-art" in rules
    assert "/api/video/detail/movie/<int:movie_id>/sync" in rules
    assert "/api/video/detail/<kind>/<int:item_id>/extras" in rules
    assert "/api/video/search" in rules
    assert "/api/video/trending" in rules
    assert "/api/video/tmdb/<kind>/<int:tmdb_id>" in rules
    assert "/api/video/tmdb/show/<int:tv_id>/season/<int:season_number>" in rules
    assert "/api/video/person/<int:tmdb_id>" in rules
    assert "/api/video/episode/<int:tmdb_id>/<int:season>/<int:episode>" in rules
    assert any(r.startswith("/api/video/backdrop/") for r in rules)
    assert "/api/video/img" in rules
    assert "/api/video/discover/hero" in rules
    assert "/api/video/discover/genres" in rules
    assert "/api/video/discover/taste" in rules
    assert "/api/video/discover/list" in rules
    assert "/api/video/discover/morelike" in rules
    assert "/api/video/discover/trailer" in rules


def test_scan_request_threads_mode_and_media_type(tmp_path, monkeypatch):
    # The Tools-page scan can target one library (movies / TV) or both. The
    # endpoint must pass BOTH mode and media_type through to the scanner — movies
    # and TV are independent, so a TV scan must never touch movies.
    client, _ = _make_client(tmp_path)
    calls = {}

    class _FakeScanner:
        def request_scan(self, source_factory, mode="full", media_type="all"):
            calls["mode"] = mode
            calls["media_type"] = media_type
            return {"status": "started", "mode": mode, "media_type": media_type}

    import core.video.scanner as scanner_mod
    import core.video.sources as sources_mod
    monkeypatch.setattr(scanner_mod, "get_video_scanner", lambda db: _FakeScanner())
    monkeypatch.setattr(sources_mod, "get_active_video_source", lambda **kwargs: None)

    # default body → both libraries, full
    assert client.post("/api/video/scan/request", json={}).get_json()["media_type"] == "all"
    assert calls == {"mode": "full", "media_type": "all"}

    # explicit movies-only deep scan
    r = client.post("/api/video/scan/request", json={"mode": "deep", "media_type": "movie"})
    assert calls == {"mode": "deep", "media_type": "movie"}
    assert r.get_json() == {"status": "started", "mode": "deep", "media_type": "movie"}

    # TV-only
    client.post("/api/video/scan/request", json={"media_type": "show"})
    assert calls["media_type"] == "show"


def test_server_scan_triggers_refresh_with_media_type(tmp_path, monkeypatch):
    # The Server Scan tool tells the media server to rescan its OWN folders. The
    # endpoint must thread media_type (Movies / TV / both) to the source refresh.
    client, _ = _make_client(tmp_path)
    calls = {}

    import core.video.sources as sources_mod

    def _refresh(media_type="all"):
        calls["mt"] = media_type
        return {"ok": True, "sections": [media_type]}
    monkeypatch.setattr(sources_mod, "refresh_video_server_sections", _refresh)

    r = client.post("/api/video/scan/server", json={"media_type": "movie"})
    assert r.get_json() == {"ok": True, "sections": ["movie"]}
    assert calls["mt"] == "movie"

    calls.clear()
    client.post("/api/video/scan/server", json={})       # default → both libraries
    assert calls["mt"] == "all"


def test_server_scan_status_reports_scanning_flag(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.sources as sources_mod

    seen = {}

    def _inprog(media_type="all"):
        seen["mt"] = media_type
        return True
    monkeypatch.setattr(sources_mod, "video_server_scan_in_progress", _inprog)
    assert client.get("/api/video/scan/server/status?media_type=show").get_json() == {"scanning": True}
    assert seen["mt"] == "show"

    # None (adapter can't report) passes straight through as JSON null
    monkeypatch.setattr(sources_mod, "video_server_scan_in_progress", lambda mt="all": None)
    assert client.get("/api/video/scan/server/status").get_json() == {"scanning": None}


def test_discover_trailer_returns_key(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def trailer(self, kind, tmdb_id): return {"key": "abc123", "name": "Official"}
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    assert client.get("/api/video/discover/trailer?kind=movie&tmdb_id=5").get_json()["trailer"]["key"] == "abc123"
    # a non-numeric id is rejected without touching the engine
    assert client.get("/api/video/discover/trailer?kind=movie").get_json() == {"trailer": None}


def test_wishlist_backfill_movie_art(tmp_path, monkeypatch):
    client, vapi = _make_client(tmp_path)
    db = vapi._video_db
    db.add_movie_to_wishlist(1, "Has Art", poster_url="/have.jpg")
    db.add_movie_to_wishlist(2, "No Art Yet")                    # upcoming → no poster
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def tmdb_detail(self, kind, tmdb_id):
            return {"poster_url": "/filled.jpg", "year": 2027}
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    r = client.post("/api/video/wishlist/backfill-movie-art").get_json()
    assert r["success"] and r["updated"] == 1                    # only the art-less movie filled
    m = {x["tmdb_id"]: x for x in db.query_wishlist("movie")["items"]}
    assert m[2]["poster_url"] == "/filled.jpg" and m[2]["year"] == 2027
    assert m[1]["poster_url"] == "/have.jpg"                     # existing art untouched


def test_discover_morelike_builds_seeded_rails(tmp_path, monkeypatch):
    client, vapi = _make_client(tmp_path)
    db = vapi._video_db
    db.upsert_movie("plex", {"server_id": "m1", "title": "Dune", "tmdb_id": 1, "file": {"relative_path": "a.mkv"}})
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def recommendations(self, kind, tmdb_id, page=1):
            return [{"kind": "movie", "tmdb_id": 100 + i} for i in range(6)]
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    rails = client.get("/api/video/discover/morelike").get_json()["rails"]
    assert rails and rails[0]["title"] == "More like Dune"
    assert len(rails[0]["items"]) == 6


def test_discover_asks_tmdb_for_its_titles_at_the_same_time(tmp_path, monkeypatch):
    client, vapi = _make_client(tmp_path)
    db = vapi._video_db
    for n, title in ((1, "Dune"), (2, "Alien")):
        db.upsert_movie("plex", {"server_id": f"m{n}", "title": title, "tmdb_id": n,
                                 "file": {"relative_path": f"{n}.mkv"}})
    import threading

    import core.video.enrichment.engine as eng_mod
    together = threading.Barrier(2)

    class FakeEng:
        def recommendations(self, kind, tmdb_id, page=1):
            together.wait(5)    # nobody gets an answer before both have asked
            return [{"kind": "movie", "tmdb_id": tmdb_id * 100 + i} for i in range(6)]
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    rails = client.get("/api/video/discover/morelike").get_json()["rails"]
    # each title still has its own
    assert {r["title"]: r["items"][0]["tmdb_id"] for r in rails} == {"More like Dune": 100, "More like Alien": 200}
    assert len(client.get("/api/video/discover/foryou").get_json()["items"]) == 12


def test_discover_list_pages_concatenates_and_dedupes(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def discover_curated(self, key, page=1):
            # page 1 → ids 1,2 ; page 2 → ids 2,3 (overlap on 2)
            return ([{"kind": "movie", "tmdb_id": 1}, {"kind": "movie", "tmdb_id": 2}] if page == 1
                    else [{"kind": "movie", "tmdb_id": 2}, {"kind": "movie", "tmdb_id": 3}])
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    r = client.get("/api/video/discover/list?key=popular_movies&pages=2")
    assert [it["tmdb_id"] for it in r.get_json()["items"]] == [1, 2, 3]   # concatenated + deduped


def test_discover_list_trending_fetches_once_despite_pages(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod
    calls = {"n": 0}

    class FakeEng:
        def trending(self):
            calls["n"] += 1
            return [{"kind": "movie", "tmdb_id": 9}]
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    r = client.get("/api/video/discover/list?key=trending&pages=3")
    assert calls["n"] == 1                                    # fixed list — not refetched per page
    assert [it["tmdb_id"] for it in r.get_json()["items"]] == [9]


def test_discover_list_reports_honest_pagination(tmp_path, monkeypatch):
    """has_more/next_page come from the SERVER (did TMDB actually run out), not
    from the old client heuristic 'another page exists if this one had ≥18
    items' — which stopped See-all paging the moment filtering shrank a page."""
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def discover_curated(self, key, page=1):
            # Three real pages, then TMDB runs out.
            return ([{"kind": "movie", "tmdb_id": page * 10 + i} for i in range(3)]
                    if page <= 3 else [])
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())

    d = client.get("/api/video/discover/list?key=popular_movies&lang=any&pages=2").get_json()
    assert d["has_more"] is True and d["next_page"] == 3
    d = client.get("/api/video/discover/list?key=popular_movies&lang=any&pages=2&page=3").get_json()
    assert d["has_more"] is False          # page 4 came back empty — genuinely out


def test_discover_list_filtered_pages_still_report_more(tmp_path, monkeypatch):
    """The See-all early-stop bug: with hide_owned on, a page can shrink to a
    handful of items while TMDB has plenty more — has_more must stay True and
    next_page must skip the pages the server already consumed."""
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def discover_curated(self, key, page=1):
            if page > 40:
                return []
            # 10 per page, half owned — filtering halves every page.
            return [{"kind": "movie", "tmdb_id": page * 100 + i,
                     "library_id": (1 if i % 2 else None)} for i in range(10)]
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())

    d = client.get("/api/video/discover/list?key=popular_movies&lang=any&hide_owned=1").get_json()
    assert len(d["items"]) >= 20                         # server target-filled past the shrinkage
    assert all(it.get("library_id") is None for it in d["items"])
    assert d["has_more"] is True
    assert d["next_page"] > 1                            # skips the consumed pages


def test_discover_list_trending_never_has_more(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def trending(self):
            return [{"kind": "movie", "tmdb_id": 9}]
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    d = client.get("/api/video/discover/list?key=trending&lang=any").get_json()
    assert d["has_more"] is False          # a fixed chart — nothing to page


def test_discover_hero_carries_title_logos(tmp_path, monkeypatch):
    """Hero items are enriched with the TMDB wordmark logo when one exists;
    logo-less titles simply don't get the key (frontend falls back to text)."""
    client, _ = _make_client(tmp_path)
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def trending(self):
            return [{"kind": "movie", "tmdb_id": 1, "backdrop": "b1", "title": "A"},
                    {"kind": "show", "tmdb_id": 2, "backdrop": "b2", "title": "B"}]
        def title_logo(self, kind, tmdb_id):
            return "https://img/logo-a.png" if tmdb_id == 1 else None
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    items = client.get("/api/video/discover/hero").get_json()["items"]
    assert items[0]["logo"] == "https://img/logo-a.png"
    assert "logo" not in items[1]


def test_img_proxy_rejects_non_tmdb(tmp_path):
    client, _ = _make_client(tmp_path)
    assert client.get("/api/video/img?u=https://evil.example.com/x.jpg").status_code == 404
    assert client.get("/api/video/img").status_code == 404


def test_search_endpoint_empty_query(tmp_path):
    client, _ = _make_client(tmp_path)
    resp = client.get("/api/video/search?q=")
    assert resp.status_code == 200
    assert resp.get_json() == {"results": [], "query": ""}


def test_search_endpoint_uses_engine(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)

    class FakeEngine:
        def search(self, q): return [{"kind": "movie", "tmdb_id": 1, "title": "Dune", "library_id": None}]
    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine",
                        lambda: FakeEngine())
    body = client.get("/api/video/search?q=dune").get_json()
    assert body["query"] == "dune" and body["results"][0]["title"] == "Dune"


def test_tmdb_detail_endpoint(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)

    class FakeEngine:
        def tmdb_detail(self, kind, tid): return {"source": "tmdb", "kind": kind, "id": tid, "title": "X"}
    monkeypatch.setattr("core.video.enrichment.engine.get_video_enrichment_engine",
                        lambda: FakeEngine())
    resp = client.get("/api/video/tmdb/movie/438631")
    assert resp.status_code == 200 and resp.get_json()["source"] == "tmdb"
    assert client.get("/api/video/tmdb/bogus/1").status_code == 400


def test_omdb_key_change_retries_unrated(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    db = videoapi._video_db
    mid = db.upsert_movie("plex", {"server_id": "m1", "title": "A", "imdb_id": "tt1"})
    db.apply_ratings("movie", mid, {})              # burned: synced, but no rating
    assert db.ratings_next() is None                # not pending
    monkeypatch.setattr("core.video.enrichment.engine.rebuild_video_enrichment_engine", lambda: None)
    resp = client.post("/api/video/enrichment/config", json={"omdb_api_key": "NEWKEY"})
    assert resp.status_code == 200
    assert db.ratings_next() is not None            # new key → re-queued for rating


def test_show_detail_endpoint(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        sid = videoapi._video_db.upsert_show_tree("plex", {
            "server_id": "s1", "title": "Show", "seasons": [
                {"season_number": 1, "episodes": [
                    {"episode_number": 1, "title": "Pilot",
                     "file": {"relative_path": "e1.mkv", "size_bytes": 5}}]}]})
        resp = client.get("/api/video/detail/show/%d" % sid)
        assert resp.status_code == 200
        d = resp.get_json()
        assert d["kind"] == "show" and d["episode_total"] == 1 and d["episode_owned"] == 1
        assert d["seasons"][0]["episodes"][0]["title"] == "Pilot"
        assert client.get("/api/video/detail/show/999999").status_code == 404
    finally:
        videoapi._video_db = None


def test_enrichment_priority_endpoint(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        assert client.get("/api/video/enrichment/priority").get_json()["priority"] == ""
        r = client.post("/api/video/enrichment/priority", json={"priority": "show"})
        assert r.status_code == 200 and r.get_json()["priority"] == "show"
        assert client.get("/api/video/enrichment/priority").get_json()["priority"] == "show"
        assert client.post("/api/video/enrichment/priority", json={"priority": "bogus"}).status_code == 400
    finally:
        videoapi._video_db = None


def test_monitor_toggle_endpoint(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        sid = videoapi._video_db.upsert_show_tree("plex", {"server_id": "s1", "title": "S"})
        r = client.post("/api/video/monitor", json={"kind": "show", "id": sid, "monitored": False})
        assert r.status_code == 200 and r.get_json()["monitored"] is False
        assert videoapi._video_db.show_detail(sid)["monitored"] is False
        r2 = client.post("/api/video/monitor", json={"kind": "show", "id": sid, "monitored": True})
        assert r2.status_code == 200 and videoapi._video_db.show_detail(sid)["monitored"] is True
        # bad inputs
        assert client.post("/api/video/monitor", json={"kind": "bogus", "id": sid}).status_code == 400
        assert client.post("/api/video/monitor", json={"kind": "show", "id": 999999, "monitored": True}).status_code == 404
    finally:
        videoapi._video_db = None


def test_movie_detail_endpoint(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        mid = videoapi._video_db.upsert_movie("plex", {"server_id": "m1", "title": "Dune"})
        resp = client.get("/api/video/detail/movie/%d" % mid)
        assert resp.status_code == 200
        assert resp.get_json()["title"] == "Dune"
        assert client.get("/api/video/detail/movie/999999").status_code == 404
    finally:
        videoapi._video_db = None


def test_dashboard_endpoint_returns_zeroed_json(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        resp = client.get("/api/video/dashboard")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["library"]["movies"] == 0
        assert data["downloads"]["active"] == 0
        assert data["watchlist"] == 0 and data["wishlist"] == 0
    finally:
        videoapi._video_db = None  # don't leak the tmp DB to other tests


def test_library_endpoint_lists_content(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        videoapi._video_db.upsert_movie("plex", {"server_id": "m1", "title": "A",
                                                 "poster_url": "/library/metadata/1/thumb/9"})
        resp = client.get("/api/video/library?kind=movies")
        assert resp.status_code == 200
        data = resp.get_json()
        assert [m["title"] for m in data["items"]] == ["A"]
        assert data["items"][0]["has_poster"] is True           # flag, not the raw path
        assert "poster_url" not in data["items"][0]             # don't leak server paths
        assert data["pagination"]["total_count"] == 1
    finally:
        videoapi._video_db = None


def test_libraries_endpoint_lists_and_saves(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    try:
        import core.video.sources as vs
        monkeypatch.setattr(vs, "list_video_libraries", lambda: {
            "server": "plex", "movies": [{"title": "Movies"}], "tv": [{"title": "TV"}]})
        # the POST save path resolves the server directly (not via list_video_libraries),
        # and correctly 400s when none is configured — give it one so the save is exercised.
        monkeypatch.setattr(vs, "resolve_video_server", lambda: "plex")
        import core.settings as cs
        monkeypatch.setattr(cs.config_manager, "get_active_media_server", lambda: "plex")

        data = client.get("/api/video/libraries").get_json()
        assert data["server"] == "plex"
        assert [m["title"] for m in data["movies"]] == ["Movies"]
        # one library of each kind and nothing ever picked: they're picked
        # for you, so a fresh install's first scan reads something
        assert data["selected"] == {"movies": "Movies", "movies_more": [], "tv": "TV", "tv_more": [], "anime": [], "home_more": []}

        # "— None —" for tv is a choice and stays one on the next load
        assert client.post("/api/video/libraries", json={"movies": "Movies", "tv": ""}).status_code == 200
        data2 = client.get("/api/video/libraries").get_json()
        assert data2["selected"] == {"movies": "Movies", "movies_more": [], "tv": "", "tv_more": [], "anime": [], "home_more": []}
    finally:
        videoapi._video_db = None


def test_enrichment_endpoints(tmp_path):
    import api.video as videoapi
    from database.video_database import VideoDatabase
    import core.video.enrichment.engine as eng_mod
    from core.video.enrichment.engine import VideoEnrichmentEngine

    class FakeClient:
        enabled = True
        def match(self, *a, **k): return None
        def test(self): return (True, "ok")

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    eng_mod._engine = VideoEnrichmentEngine(db, {"tmdb": FakeClient(), "tvdb": FakeClient()})
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        svc = client.get("/api/video/enrichment/services").get_json()
        ids = {s["id"] for s in svc["services"]}
        assert {"tmdb", "tvdb"} <= ids                    # matcher workers
        assert {"ryd", "sponsorblock", "fanart", "opensubtitles"} <= ids  # backfill workers

        mid = db.upsert_movie("plex", {"server_id": "m1", "title": "X"})
        st = client.get("/api/video/enrichment/tmdb/status").get_json()
        assert st["enabled"] is True and st["stats"]["pending"] == 1

        db.enrichment_apply("tmdb", "movie", mid, matched=False)
        # CI-only phantom: prove each link separately so the next failure
        # names the culprit (write not sticking vs engine/db swapped mid-test).
        direct = db.enrichment_breakdown("tmdb")
        assert direct.get("movie", {}).get("not_found") == 1, \
            f"enrichment_apply did not stick on the test's own db handle: {direct}"
        assert eng_mod._engine is not None and eng_mod._engine.db is db, \
            f"engine/db swapped mid-test: engine={eng_mod._engine!r}"
        bd = client.get("/api/video/enrichment/tmdb/breakdown").get_json()
        assert bd["breakdown"]["movie"]["not_found"] == 1, \
            f"endpoint disagrees with the direct read: {bd}"
        un = client.get("/api/video/enrichment/tmdb/unmatched?kind=movie&status=not_found").get_json()
        assert un["total"] == 1 and un["kind"] == "movie"

        assert client.post("/api/video/enrichment/tmdb/pause").get_json()["status"] == "paused"
        assert client.post("/api/video/enrichment/tmdb/resume").get_json()["status"] == "running"
        assert client.post("/api/video/enrichment/tmdb/retry",
                           json={"kind": "movie", "scope": "failed"}).get_json()["reset"] == 1
        assert client.post("/api/video/enrichment/tmdb/test").get_json()["success"] is True
        assert client.post("/api/video/enrichment/nope/test").status_code == 404
        assert client.get("/api/video/enrichment/nope/status").status_code == 404
    finally:
        videoapi._video_db = None
        eng_mod._engine = None


def test_enrichment_test_endpoint_backfill_workers(tmp_path, monkeypatch):
    # backfill workers (fanart, opensubtitles) have no .client; the test button
    # used to 500 with AttributeError for them.
    import api.video as videoapi
    from database.video_database import VideoDatabase
    import core.video.enrichment.engine as eng_mod
    import core.video.enrichment.backfill as bf
    from core.video.enrichment.engine import VideoEnrichmentEngine

    class FakeClient:
        enabled = True
        def match(self, *a, **k): return None
        def test(self): return (True, "ok")

    calls = []
    def fake_get(url, params=None, headers=None, **k):
        calls.append(url)
        return {"data": []}
    monkeypatch.setattr(bf, "_http_get_json", fake_get)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("fanart_api_key", "fk")
    db.set_setting("opensubtitles_api_key", "ok")
    videoapi._video_db = db
    eng_mod._engine = VideoEnrichmentEngine(db, {"tmdb": FakeClient()})
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        for svc in ("fanart", "opensubtitles"):
            res = client.post("/api/video/enrichment/%s/test" % svc).get_json()
            assert res["success"] is True, (svc, res)
        assert any("fanart.tv" in u for u in calls)
        assert any("opensubtitles.com" in u for u in calls)
        assert client.post("/api/video/enrichment/tmdb/test").get_json()["success"] is True
    finally:
        videoapi._video_db = None
        eng_mod._engine = None


def test_enrichment_config_save_load(tmp_path, monkeypatch):
    import api.video as videoapi
    from database.video_database import VideoDatabase
    import core.video.enrichment.engine as eng_mod
    # Don't build a real engine (would open the default-path DB + start threads).
    monkeypatch.setattr(eng_mod, "rebuild_video_enrichment_engine", lambda: None)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        assert client.get("/api/video/enrichment/config").get_json() == {
            "tmdb_api_key": "", "tvdb_api_key": "", "omdb_api_key": "",
            "fanart_api_key": "", "opensubtitles_api_key": "", "trakt_api_key": "",
            "mdblist_api_key": "",
            "subdl_api_key": "", "subsource_api_key": "",
            "ryd_enabled": True, "sponsorblock_enabled": True, "dearrow_enabled": True,
            "tvmaze_enabled": True, "anilist_enabled": True, "wikidata_enabled": True,
            "billboard_autoplay": True, "watch_region": "US", "library_title": ""}
        client.post("/api/video/enrichment/config",
                    json={"tmdb_api_key": "abc", "tvdb_api_key": "xyz", "omdb_api_key": "om",
                          "fanart_api_key": "fa", "opensubtitles_api_key": "os",
                          "subdl_api_key": "sdl", "subsource_api_key": "sso",
                          "ryd_enabled": False, "sponsorblock_enabled": True,
                          "billboard_autoplay": False, "watch_region": "gb"})
        assert client.get("/api/video/enrichment/config").get_json() == {
            "tmdb_api_key": "abc", "tvdb_api_key": "xyz", "omdb_api_key": "om",
            "fanart_api_key": "fa", "opensubtitles_api_key": "os", "trakt_api_key": "",
            "mdblist_api_key": "",
            "subdl_api_key": "sdl", "subsource_api_key": "sso",
            "ryd_enabled": False, "sponsorblock_enabled": True, "dearrow_enabled": True,
            "tvmaze_enabled": True, "anilist_enabled": True, "wikidata_enabled": True,
            "billboard_autoplay": False, "watch_region": "GB", "library_title": ""}
        assert db.get_setting("tmdb_api_key") == "abc" and db.get_setting("omdb_api_key") == "om"
        assert client.get("/api/video/prefs").get_json() == {
            "billboard_autoplay": False, "watch_region": "GB", "subtitle_langs": ["en"]}
    finally:
        videoapi._video_db = None


def test_downloads_config_save_load(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.settings as cfg
    from database.video_database import VideoDatabase

    class _Cfg:   # fake shared app config so the test never touches real music config
        def __init__(self):
            self._d = {}

        def get(self, key, default=None):
            return self._d.get(key, default)

        def set(self, key, value):
            self._d[key] = value

    fake = _Cfg()
    monkeypatch.setattr(cfg, "config_manager", fake, raising=False)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        # Defaults: empty folders, soulseek mode. Shared input + per-type libraries.
        assert client.get("/api/video/downloads/config").get_json() == {
            "download_path": "", "movies_path": "", "tv_path": "", "anime_path": "",
            "youtube_path": "",
            "download_mode": "soulseek", "hybrid_order": ["soulseek"],
            # seeding lifecycle (arr-parity P5) rides the same config payload
            "seed_ratio_goal": 0.0, "seed_time_goal_hours": 0, "seed_remove_data": True,
            "seed_mode": "soulsync", "seed_overrides": {},
            # Remove Completed (usenet) is opt-in: off until someone picks it
            "usenet_remove_completed": "off",
            "redownload_failed": True,
            # #2502: programs and shortcuts refused (on), the slow rule off
            "block_unsafe_files": True, "slow_min_kbps": 0, "slow_max_eta_hours": 0,
            "monitor_specials": True,
            # the countries whose titles a search asks under too (#2367)
            "alt_title_countries": [],
            "movies_additional_paths": [], "tv_additional_paths": [], "home_paths": [],
            # the optional 4K libraries, off until switched on
            "movies_4k_enabled": False, "movies_4k_path": "",
            "tv_4k_enabled": False, "tv_4k_path": "",
            "anime_4k_enabled": False, "anime_4k_path": ""}
        # Round-trips: libraries → video.db, the INPUT folder → the SHARED music key.
        client.post("/api/video/downloads/config",
                    json={"download_path": " /mnt/v/dl ", "movies_path": "/media/movies",
                          "tv_path": "/media/tv", "youtube_path": "/media/yt",
                          "download_mode": "hybrid", "hybrid_order": ["torrent", "usenet"],
                          "usenet_remove_completed": "files"})
        assert client.get("/api/video/downloads/config").get_json() == {
            "download_path": "/mnt/v/dl", "movies_path": "/media/movies",   # trimmed
            "tv_path": "/media/tv", "anime_path": "", "youtube_path": "/media/yt",
            "download_mode": "hybrid", "hybrid_order": ["torrent", "usenet"],
            "seed_ratio_goal": 0.0, "seed_time_goal_hours": 0, "seed_remove_data": True,
            "seed_mode": "soulsync", "seed_overrides": {},
            "usenet_remove_completed": "files",
            "redownload_failed": True,
            # #2502: programs and shortcuts refused (on), the slow rule off
            "block_unsafe_files": True, "slow_min_kbps": 0, "slow_max_eta_hours": 0,
            "monitor_specials": True,
            # the countries whose titles a search asks under too (#2367)
            "alt_title_countries": [],
            "movies_additional_paths": [], "tv_additional_paths": [], "home_paths": [],
            # the optional 4K libraries, off until switched on
            "movies_4k_enabled": False, "movies_4k_path": "",
            "tv_4k_enabled": False, "tv_4k_path": "",
            "anime_4k_enabled": False, "anime_4k_path": ""}
        # The input folder is the SHARED soulseek.download_path (so music sees it too);
        # it is NOT stored in video.db.
        assert fake.get("soulseek.download_path") == "/mnt/v/dl"
        assert db.get_setting("download_path") is None
        # Library paths DO persist to video.db.
        assert db.get_setting("movies_path") == "/media/movies"
        # Legacy single transfer_path migrates into Movies when movies_path is unset.
        db.set_setting("movies_path", "")
        db.set_setting("transfer_path", "/old/lib")
        assert client.get("/api/video/downloads/config").get_json()["movies_path"] == "/old/lib"
    finally:
        videoapi._video_db = None


def test_quality_profile_endpoint_roundtrips(tmp_path):
    import api.video as videoapi
    from database.video_database import VideoDatabase

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        # Default profile served when unset (rich-curated model: tier ladder + cutoff).
        d = client.get("/api/video/downloads/quality").get_json()
        assert [t["key"] for t in d["tiers"]][0] == "remux-2160p"
        assert d["cutoff_resolution"] == "1080p" and d["prefer_codec"] == "hevc"
        # POST normalizes + persists; bad codec rejected, loose 4K cutoff kept.
        out = client.post("/api/video/downloads/quality",
                          json={"prefer_codec": "bogus", "max_movie_gb": 50,
                                "cutoff_resolution": "2160p", "prefer_hdr": "require"}).get_json()
        assert out["prefer_codec"] == "hevc" and out["max_movie_gb"] == 50
        assert out["cutoff_resolution"] == "2160p" and out["prefer_hdr"] == "require"
        assert client.get("/api/video/downloads/quality").get_json()["max_movie_gb"] == 50
    finally:
        videoapi._video_db = None


def test_youtube_quality_profile_endpoint_roundtrips(tmp_path):
    import api.video as videoapi
    from database.video_database import VideoDatabase

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        # Separate, smaller yt-dlp-shaped profile (no ladder/cutoff/rejects).
        d = client.get("/api/video/downloads/youtube-quality").get_json()
        assert d["max_resolution"] == "1080p" and d["container"] == "mp4"
        # POST normalizes + persists; bad container rejected, valid resolution kept.
        out = client.post("/api/video/downloads/youtube-quality",
                          json={"max_resolution": "2160p", "container": "avi",
                                "video_codec": "av1"}).get_json()
        assert out["max_resolution"] == "2160p" and out["container"] == "mp4"
        assert out["video_codec"] == "av1"
        assert client.get("/api/video/downloads/youtube-quality").get_json()["max_resolution"] == "2160p"
    finally:
        videoapi._video_db = None


def test_quality_evaluate_endpoint_judges_owned_copy(tmp_path):
    import api.video as videoapi
    from database.video_database import VideoDatabase

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        # Default profile cuts off at 1080p → a 720p copy is below target.
        below = client.post("/api/video/downloads/evaluate",
                            json={"file": {"resolution": "720p", "video_codec": "x265"}}).get_json()
        assert below["meets"] is False and below["resolution_label"] == "720p"
        # A 1080p copy meets it.
        ok = client.post("/api/video/downloads/evaluate",
                         json={"file": {"resolution": "1920x1080", "video_codec": "x265"}}).get_json()
        assert ok["meets"] is True
    finally:
        videoapi._video_db = None


def test_downloads_search_endpoint_ranks_and_filters(tmp_path):
    import api.video as videoapi
    from database.video_database import VideoDatabase

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        d = client.post("/api/video/downloads/search",
                        json={"scope": "movie", "title": "The Matrix", "year": 1999}).get_json()
        assert d["scope"] == "movie" and d["results"]
        # accepted hits sort ahead of rejected ones; the cam hit is rejected.
        accepted = [r for r in d["results"] if r["accepted"]]
        assert accepted and d["results"][0]["accepted"] is True
        assert any(r["rejected"] and "reject" in r["rejected"] for r in d["results"])   # the HDCAM
        # a season search returns season packs (validated against the profile/scope).
        s = client.post("/api/video/downloads/search",
                        json={"scope": "season", "title": "The Wire", "season": 2}).get_json()
        assert s["results"] and all(".S02" in r["title"] for r in s["results"])
    finally:
        videoapi._video_db = None


def test_downloads_grab_and_active(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.download_monitor as mon
    import core.video.slskd_download as slskd
    from database.video_database import VideoDatabase

    monkeypatch.setattr(slskd, "start_download", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(mon, "ensure_started", lambda *a, **k: None)   # don't spawn the thread

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("movies_path", "/media/movies")
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        r = client.post("/api/video/downloads/grab", json={
            "kind": "movie", "title": "The Matrix", "source": "soulseek",
            "username": "neo", "filename": r"@@a\x\m.mkv", "size_bytes": 8, "quality_label": "1080p"})
        out = r.get_json()
        assert out["ok"] is True and out["id"] > 0
        # tracked + routed to the Movies library.
        act = client.get("/api/video/downloads/active").get_json()["downloads"]
        assert len(act) == 1 and act[0]["status"] == "downloading"
        assert act[0]["target_dir"] == "/media/movies" and act[0]["kind"] == "movie"
        # missing source info → 400.
        assert client.post("/api/video/downloads/grab",
                           json={"kind": "movie", "source": "soulseek"}).status_code == 400
        # non-soulseek not wired yet → 400.
        assert client.post("/api/video/downloads/grab",
                           json={"kind": "movie", "source": "torrent", "username": "u",
                                 "filename": "f"}).status_code == 400
        # clear removes only finished (none yet).
        assert client.post("/api/video/downloads/clear").get_json()["cleared"] == 0
    finally:
        videoapi._video_db = None


def test_downloads_active_flags_upgrade_watches(tmp_path, monkeypatch):
    """Completed rows whose title is STILL on the wishlist (below-cutoff grab kept
    for upgrade-until-cutoff) are annotated upgrade_watch=True so the Downloads
    page can show the watch; final grabs say False and in-flight rows are untouched."""
    import api.video as videoapi
    import core.video.download_monitor as mon
    import core.video.slskd_download as slskd
    from database.video_database import VideoDatabase

    monkeypatch.setattr(slskd, "start_download", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(mon, "ensure_started", lambda *a, **k: None)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("movies_path", "/media/movies")
    db.set_setting("tv_path", "/media/tv")
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        def grab(**extra):
            body = {"source": "soulseek", "username": "u", "filename": extra.pop("filename", "f.mkv"),
                    "size_bytes": 8, "quality_label": "720p"}
            body.update(extra)
            return client.post("/api/video/downloads/grab", json=body).get_json()["id"]

        watched = grab(kind="movie", title="The Matrix", media_id=603, media_source="tmdb")
        final = grab(kind="movie", title="Heat", media_id=949, media_source="tmdb", filename="h.mkv")
        ep = grab(kind="show", title="The Wire", media_id=1438, media_source="tmdb", filename="e.mkv",
                  search_ctx={"scope": "episode", "season": 2, "episode": 3})
        inflight = grab(kind="movie", title="Alien", media_id=348, media_source="tmdb", filename="a.mkv")
        for did in (watched, final, ep):
            db.update_video_download(did, status="completed")
        # the below-cutoff grabs kept their wishlist rows; Heat's was removed (met cutoff)
        db.add_movie_to_wishlist(603, "The Matrix")
        db.add_episodes_to_wishlist(1438, "The Wire", [{"season_number": 2, "episode_number": 3}])

        act = {d["id"]: d for d in client.get("/api/video/downloads/active").get_json()["downloads"]}
        assert act[watched]["upgrade_watch"] is True
        assert act[final]["upgrade_watch"] is False
        assert act[ep]["upgrade_watch"] is True
        assert "upgrade_watch" not in act[inflight]          # only completed rows judged
    finally:
        videoapi._video_db = None


def test_downloads_status_lookup_by_id_and_media(tmp_path, monkeypatch):
    """The live-tracking endpoint: the modal result card looks up by download id,
    a movie detail page looks up by media_id+media_source. Powers both progress UIs."""
    import api.video as videoapi
    import core.video.download_monitor as mon
    import core.video.slskd_download as slskd
    from database.video_database import VideoDatabase

    monkeypatch.setattr(slskd, "start_download", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(mon, "ensure_started", lambda *a, **k: None)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("movies_path", "/media/movies")
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        gid = client.post("/api/video/downloads/grab", json={
            "kind": "movie", "title": "The Matrix", "source": "soulseek",
            "username": "neo", "filename": "m.mkv", "size_bytes": 8, "quality_label": "1080p",
            "media_id": 42, "media_source": "library"}).get_json()["id"]

        # by id
        byid = client.get("/api/video/downloads/status?id=" + str(gid)).get_json()["download"]
        assert byid and byid["id"] == gid and byid["status"] == "downloading"

        # by media identity (what the movie detail page uses)
        bym = client.get("/api/video/downloads/status?media_id=42&media_source=library").get_json()["download"]
        assert bym and bym["id"] == gid

        # a different movie / unknown id → null, never an error
        assert client.get("/api/video/downloads/status?media_id=999&media_source=library").get_json()["download"] is None
        assert client.get("/api/video/downloads/status?id=123456").get_json()["download"] is None
        assert client.get("/api/video/downloads/status").get_json()["download"] is None
    finally:
        videoapi._video_db = None


def test_slskd_config_shared_via_config_manager(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.settings as cfg
    from database.video_database import VideoDatabase

    class _Cfg:
        def __init__(self):
            self._d = {}

        def get(self, key, default=None):
            return self._d.get(key, default)

        def set(self, key, value):
            self._d[key] = value

    fake = _Cfg()
    monkeypatch.setattr(cfg, "config_manager", fake, raising=False)

    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    client = app.test_client()
    try:
        d = client.get("/api/video/downloads/slskd").get_json()
        assert d["slskd_url"] == "http://localhost:5030" and d["search_timeout"] == 60
        # Writes the SHARED soulseek.* keys (so the music side sees the same slskd).
        client.post("/api/video/downloads/slskd",
                    json={"slskd_url": "http://nas:5030", "search_timeout": 90,
                          "auto_clear_searches": False})
        assert fake.get("soulseek.slskd_url") == "http://nas:5030"
        assert fake.get("soulseek.search_timeout") == 90
        assert fake.get("soulseek.auto_clear_searches") is False
        # NOT the video-specific paths (those live in video.db, never config_manager).
        assert fake.get("soulseek.download_path") is None
        assert client.get("/api/video/downloads/slskd").get_json()["slskd_url"] == "http://nas:5030"
    finally:
        videoapi._video_db = None


def test_video_api_imports_nothing_from_music():
    base = Path(__file__).resolve().parent.parent / "api" / "video"
    for py in base.glob("*.py"):
        for line in py.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("import ") or s.startswith("from "):
                assert "music" not in s.lower(), f"{py.name}: music import leaked: {s!r}"


# ── Watchlist endpoints (shows + people) ────────────────────────────────

def test_watchlist_routes_registered():
    from api.video import create_video_blueprint
    app = Flask(__name__)
    app.register_blueprint(create_video_blueprint(), url_prefix="/api/video")
    rules = {r.rule for r in app.url_map.iter_rules()}
    for r in ("/api/video/watchlist", "/api/video/watchlist/add",
              "/api/video/watchlist/remove", "/api/video/watchlist/check",
              "/api/video/watchlist/counts"):
        assert r in rules, r


def test_watchlist_add_check_list_remove_roundtrip(tmp_path):
    client, _ = _make_client(tmp_path)

    # empty to start
    assert client.get("/api/video/watchlist").get_json() == {
        "success": True, "shows": [], "people": [], "studios": [],
        "counts": {"show": 0, "person": 0, "studio": 0, "total": 0}}

    # add a show + a person
    r = client.post("/api/video/watchlist/add", json={
        "kind": "show", "tmdb_id": 1399, "title": "Game of Thrones",
        "poster_url": "/p.jpg", "library_id": 7})
    assert r.get_json() == {"success": True, "watched": True, "wished": 0}   # P2: follow reports the policy expansion
    client.post("/api/video/watchlist/add", json={
        "kind": "person", "tmdb_id": 287, "title": "Brad Pitt"})

    # list groups by kind
    data = client.get("/api/video/watchlist").get_json()
    assert data["counts"] == {"show": 1, "person": 1, "studio": 0, "total": 2}
    assert data["shows"][0]["title"] == "Game of Thrones"
    assert data["people"][0]["tmdb_id"] == 287

    # check (hydration) — only watched ids come back, keys are strings
    chk = client.post("/api/video/watchlist/check",
                      json={"kind": "show", "tmdb_ids": [1399, 9999]}).get_json()
    assert chk == {"success": True, "results": {"1399": True}}

    # counts endpoint
    assert client.get("/api/video/watchlist/counts").get_json() == {
        "success": True, "show": 1, "person": 1, "studio": 0, "total": 2}

    # remove
    rem = client.post("/api/video/watchlist/remove",
                      json={"kind": "show", "tmdb_id": 1399}).get_json()
    assert rem["success"] is True and rem["watched"] is False and rem["removed"] is True
    assert client.get("/api/video/watchlist/counts").get_json()["show"] == 0


def test_watchlist_add_validates_input(tmp_path):
    client, _ = _make_client(tmp_path)
    assert client.post("/api/video/watchlist/add", json={"kind": "movie", "tmdb_id": 1, "title": "x"}).status_code == 400
    assert client.post("/api/video/watchlist/add", json={"kind": "show", "title": "no id"}).status_code == 400
    assert client.post("/api/video/watchlist/add", json={"kind": "show", "tmdb_id": 1}).status_code == 400  # no title
    assert client.post("/api/video/watchlist/remove", json={"kind": "person"}).status_code == 400
    assert client.post("/api/video/watchlist/check", json={"tmdb_ids": [1]}).status_code == 400  # no kind


def test_watchlist_endpoint_paginates_and_searches(tmp_path):
    client, _ = _make_client(tmp_path)
    for i in range(1, 6):
        client.post("/api/video/watchlist/add", json={"kind": "person", "tmdb_id": 300 + i, "title": "P%d" % i})
    d = client.get("/api/video/watchlist?kind=person&page=1&limit=2").get_json()
    assert d["success"] and len(d["items"]) == 2
    assert d["pagination"]["total_count"] == 5 and d["pagination"]["total_pages"] == 3
    assert d["counts"]["person"] == 5
    s = client.get("/api/video/watchlist?kind=person&search=P3").get_json()
    assert len(s["items"]) == 1 and s["items"][0]["title"] == "P3"


# ── wishlist endpoints ────────────────────────────────────────────────────────

def test_wishlist_add_movie_then_list(tmp_path):
    client, _ = _make_client(tmp_path)
    r = client.post("/api/video/wishlist/add", json={"movie": {"tmdb_id": 603, "title": "The Matrix", "year": 1999}})
    assert r.get_json() == {"success": True, "added": 1, "counts": {"movie": 1, "show": 0, "episode": 0, "total": 1}}
    lst = client.get("/api/video/wishlist?kind=movie").get_json()
    assert lst["success"] and lst["items"][0]["tmdb_id"] == 603 and lst["counts"]["movie"] == 1


def test_wishlist_add_episodes_groups_into_show(tmp_path):
    client, _ = _make_client(tmp_path)
    r = client.post("/api/video/wishlist/add", json={
        "show": {"tmdb_id": 1396, "title": "Breaking Bad", "poster_url": "/bb.jpg"},
        "episodes": [{"season_number": 1, "episode_number": 1, "title": "Pilot"},
                     {"season_number": 1, "episode_number": 2}]})
    assert r.get_json()["added"] == 2
    show = client.get("/api/video/wishlist?kind=show").get_json()["items"][0]
    assert show["tmdb_id"] == 1396 and show["wanted"] == 2
    assert show["seasons"][0]["season_number"] == 1


def test_wishlist_add_requires_valid_body(tmp_path):
    client, _ = _make_client(tmp_path)
    assert client.post("/api/video/wishlist/add", json={}).status_code == 400
    # show with no episodes is rejected (episodes are the atomic unit)
    assert client.post("/api/video/wishlist/add", json={"show": {"tmdb_id": 1, "title": "S"}}).status_code == 400


def test_wishlist_remove_scopes_via_api(tmp_path):
    client, _ = _make_client(tmp_path)
    client.post("/api/video/wishlist/add", json={
        "show": {"tmdb_id": 1396, "title": "Breaking Bad"},
        "episodes": [{"season_number": 1, "episode_number": 1}, {"season_number": 1, "episode_number": 2}]})
    r = client.post("/api/video/wishlist/remove",
                    json={"scope": "episode", "tmdb_id": 1396, "season_number": 1, "episode_number": 2})
    assert r.get_json()["removed"] == 1 and r.get_json()["counts"]["episode"] == 1
    assert client.post("/api/video/wishlist/remove", json={"scope": "show", "tmdb_id": 1396}).get_json()["removed"] == 1
    assert client.post("/api/video/wishlist/remove", json={"scope": "bogus", "tmdb_id": 1}).status_code == 400


def test_wishlist_check_hydration(tmp_path):
    client, _ = _make_client(tmp_path)
    client.post("/api/video/wishlist/add", json={"movie": {"tmdb_id": 603, "title": "The Matrix"}})
    client.post("/api/video/wishlist/add", json={
        "show": {"tmdb_id": 1396, "title": "Breaking Bad"},
        "episodes": [{"season_number": 2, "episode_number": 3}]})
    res = client.post("/api/video/wishlist/check", json={"movie_ids": [603, 700], "show_tmdb_id": 1396}).get_json()
    assert res["movies"] == [603] and res["episodes"] == ["2_3"]


def test_wishlist_routes_registered():
    from flask import Flask
    from api.video import create_video_blueprint
    app = Flask(__name__)
    app.register_blueprint(create_video_blueprint(), url_prefix="/api/video")
    rules = {r.rule for r in app.url_map.iter_rules()}
    for r in ("/api/video/wishlist", "/api/video/wishlist/add", "/api/video/wishlist/remove",
              "/api/video/wishlist/check", "/api/video/wishlist/counts"):
        assert r in rules


def test_wishlist_check_by_show(tmp_path):
    client, _ = _make_client(tmp_path)
    client.post("/api/video/wishlist/add", json={
        "show": {"tmdb_id": 1396, "title": "BB"}, "episodes": [{"season_number": 1, "episode_number": 1}]})
    res = client.post("/api/video/wishlist/check", json={"shows": [1396, 1399]}).get_json()
    assert res["by_show"]["1396"] == ["1_1"] and "1399" not in res["by_show"]


def test_wishlist_backfill_art_endpoint(tmp_path, monkeypatch):
    client, vapi = _make_client(tmp_path)
    db = vapi._video_db
    db.add_episodes_to_wishlist(1396, "BB", [{"season_number": 1, "episode_number": 1}])   # no art
    import core.video.enrichment.engine as eng_mod

    class FakeEng:
        def tmdb_season(self, tv, sn):
            return {"poster_url": "/s1.jpg", "episodes": [{"episode_number": 1, "still_url": "/s.jpg"}]}
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: FakeEng())
    assert client.post("/api/video/wishlist/backfill-art").get_json()["success"] is True
    season = db.query_wishlist("show")["items"][0]["seasons"][0]
    assert season["poster_url"] == "/s1.jpg" and season["episodes"][0]["still_url"] == "/s.jpg"




def test_watchlist_monitor_expansion_uses_resolved_library_id(tmp_path, monkeypatch):
    client, vapi = _make_client(tmp_path)
    db = vapi._video_db
    conn = db._get_connection()
    conn.execute("INSERT INTO shows (id, server_source, title, tmdb_id, status) "
                 "VALUES (5, 'plex', 'Owned Show', 4242, 'Returning Series')")
    conn.commit(); conn.close()

    import api.video.watchlist as watchlist_api
    import core.video.enrichment.engine as eng_mod
    import core.video.monitor_policy as monitor_policy
    monkeypatch.setattr(watchlist_api, "_server", lambda: "plex")
    monkeypatch.setattr(eng_mod, "get_video_enrichment_engine", lambda: object())
    monkeypatch.setattr(monitor_policy, "episodes_for_policy", lambda *a: [
        {"season_number": 1, "episode_number": 1, "title": "Pilot", "air_date": "2026-06-01"}])

    res = client.post("/api/video/watchlist/add", json={
        "kind": "show", "tmdb_id": 4242, "title": "Owned Show", "monitor": "pilot"}).get_json()
    assert res["success"] is True and res["wished"] == 1

    conn = db._get_connection()
    try:
        row = conn.execute("SELECT library_id FROM video_wishlist WHERE kind='episode' "
                           "AND tmdb_id=4242 AND season_number=1 AND episode_number=1").fetchone()
    finally:
        conn.close()
    assert row["library_id"] == 5


# ── YouTube channels ─────────────────────────────────────────────────────────

def test_youtube_routes_registered():
    from api.video import create_video_blueprint
    app = Flask(__name__)
    app.register_blueprint(create_video_blueprint(), url_prefix="/api/video")
    rules = {r.rule for r in app.url_map.iter_rules()}
    for r in ("/api/video/youtube/resolve", "/api/video/youtube/follow",
              "/api/video/youtube/unfollow", "/api/video/youtube/channels",
              "/api/video/youtube/wishlist", "/api/video/youtube/wishlist/remove"):
        assert r in rules


_CHANNEL = {
    "youtube_id": "UCPlay", "title": "PlayStation", "avatar_url": "http://a/p.jpg",
    "handle": "@PlayStation", "videos": [
        {"youtube_id": "v1", "title": "State of Play", "published_at": "2024-06-01",
         "thumbnail_url": "http://t/1.jpg", "description": "the latest"},
        {"youtube_id": "v2", "title": "Trailer", "published_at": "2024-01-01"},
    ]}


def test_youtube_resolve_previews_without_committing(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "resolve_channel", lambda url, limit=24: dict(_CHANNEL))
    r = client.get("/api/video/youtube/resolve?url=https://youtube.com/@PlayStation")
    data = r.get_json()
    assert data["success"] is True
    assert data["channel"]["youtube_id"] == "UCPlay"
    assert data["following"] is False                     # not committed yet
    # nothing was written
    assert videoapi._video_db.youtube_wishlist_counts() == {"channel": 0, "video": 0}


def test_youtube_resolve_rejects_non_channel(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "resolve_channel", lambda url, limit=24: None)
    r = client.get("/api/video/youtube/resolve?url=https://youtube.com/watch?v=x")
    assert r.status_code == 404 and r.get_json()["success"] is False


def test_youtube_follow_respects_the_configured_count(tmp_path):
    client, videoapi = _make_client(tmp_path)
    from core.video import organization
    organization.save(videoapi._video_db, {"youtube_follow_count": 1})   # Settings → Library
    r = client.post("/api/video/youtube/follow", json={"channel": _CHANNEL})
    data = r.get_json()
    assert data["success"] is True and data["following"] is True
    assert data["added_videos"] == 1                       # only the most-recent, not both
    assert data["counts"] == {"channel": 1, "video": 1}


def test_youtube_follow_count_zero_wishes_nothing(tmp_path):
    client, videoapi = _make_client(tmp_path)
    from core.video import organization
    organization.save(videoapi._video_db, {"youtube_follow_count": 0})   # follow but don't backfill
    r = client.post("/api/video/youtube/follow", json={"channel": _CHANNEL})
    data = r.get_json()
    assert data["success"] is True and data["following"] is True
    assert data["added_videos"] == 0
    assert data["counts"] == {"channel": 0, "video": 0}    # nothing wished (counts are wishlist-scoped)
    # but the channel IS followed — it shows up on the watchlist with 0 wished videos
    chans = client.get("/api/video/youtube/channels").get_json()
    assert chans["channels"][0]["youtube_id"] == "UCPlay"
    assert chans["channels"][0]["wished_count"] == 0


def test_youtube_follow_then_channels_and_wishlist(tmp_path):
    client, _ = _make_client(tmp_path)
    # pre-resolved channel in the body → no network/yt-dlp needed
    r = client.post("/api/video/youtube/follow", json={"channel": _CHANNEL})
    data = r.get_json()
    assert data["success"] is True and data["following"] is True
    assert data["added_videos"] == 2
    assert data["counts"] == {"channel": 1, "video": 2}

    # appears on the watchlist channels list: wished_count = the 2 wished videos,
    # video_count = the remembered catalog (0 here — nothing cached in this test).
    chans = client.get("/api/video/youtube/channels").get_json()
    assert chans["channels"][0]["youtube_id"] == "UCPlay"
    assert chans["channels"][0]["wished_count"] == 2
    assert chans["channels"][0]["video_count"] == 0

    # appears in the youtube wishlist as a nebula channel (year=season, video=episode)
    wl = client.get("/api/video/youtube/wishlist").get_json()
    grp = wl["items"][0]
    assert grp["youtube_id"] == "UCPlay" and grp["wanted"] == 2 and grp["source"] == "youtube"
    vids = [e["source_id"] for se in grp["seasons"] for e in se["episodes"]]
    assert set(vids) == {"v1", "v2"}

    # resolve now reports following=True (hydration) — stub resolve to avoid network
    import core.video.youtube as ytmod
    ytmod_resolve = ytmod.resolve_channel
    try:
        ytmod.resolve_channel = lambda url, limit=24: dict(_CHANNEL)
        rr = client.get("/api/video/youtube/resolve?url=@PlayStation").get_json()
        assert rr["following"] is True
    finally:
        ytmod.resolve_channel = ytmod_resolve


def test_youtube_unfollow_and_remove_scopes(tmp_path):
    client, db_api = _make_client(tmp_path)
    client.post("/api/video/youtube/follow", json={"channel": _CHANNEL})

    # unfollow removes the watchlist row but keeps wished videos
    r = client.post("/api/video/youtube/unfollow", json={"youtube_id": "UCPlay"})
    assert r.get_json() == {"success": True, "following": False}
    assert client.get("/api/video/youtube/channels").get_json()["channels"] == []
    assert db_api._video_db.youtube_wishlist_counts() == {"channel": 1, "video": 2}

    # remove a single video
    r = client.post("/api/video/youtube/wishlist/remove", json={"scope": "video", "source_id": "v1"})
    assert r.get_json()["removed"] == 1
    assert r.get_json()["counts"] == {"channel": 1, "video": 1}

    # remove the whole channel's videos
    r = client.post("/api/video/youtube/wishlist/remove", json={"scope": "channel", "source_id": "UCPlay"})
    assert r.get_json()["counts"] == {"channel": 0, "video": 0}


def test_service_status_reflects_video_config(tmp_path):
    import json
    client, videoapi = _make_client(tmp_path)
    db = videoapi._video_db
    # fresh: no TMDB/TVDB keys, default single-soulseek download
    r = client.get("/api/video/service-status").get_json()
    assert r["metadata"]["configured"] is False               # keys missing
    assert "configured" in r["server"]                        # shape present (value is env-dependent)
    assert r["download"]["name"] == "Soulseek"                # default single source

    db.set_setting("tmdb_api_key", "k1")
    db.set_setting("tvdb_api_key", "k2")
    db.set_setting("download_mode", "hybrid")
    db.set_setting("hybrid_order", json.dumps(["torrent", "soulseek"]))
    r = client.get("/api/video/service-status").get_json()
    assert r["metadata"]["configured"] is True and r["metadata"]["tmdb"] and r["metadata"]["tvdb"]
    assert r["download"]["mode"] == "hybrid"
    assert r["download"]["name"] == "Torrent → Soulseek"  # ordered chain, arrow-joined


def test_youtube_follow_requires_url_or_channel(tmp_path):
    client, _ = _make_client(tmp_path)
    r = client.post("/api/video/youtube/follow", json={})
    assert r.status_code == 400


def test_playlist_seen_baseline_roundtrips(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    assert db.get_playlist_seen("PL1") == []                 # nothing baselined yet
    db.add_playlist_seen("PL1", ["a", "b"])
    db.add_playlist_seen("PL1", ["b", "c"])                  # union, no dupes
    assert set(db.get_playlist_seen("PL1")) == {"a", "b", "c"}
    assert db.get_playlist_seen("PL2") == []                 # scoped per playlist
    db.add_playlist_seen("PL1", [])                          # no-op
    assert set(db.get_playlist_seen("PL1")) == {"a", "b", "c"}


def test_youtube_channel_detail_hydrates_follow_and_wished(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "resolve_channel", lambda url, limit=60: dict(_CHANNEL))
    monkeypatch.setattr(ytmod, "channel_recent_dates", lambda cid: {})   # no network in tests
    # follow first so detail reports following + one wished video
    client.post("/api/video/youtube/follow", json={"channel": _CHANNEL})
    videoapi._video_db.remove_one_video_from_wishlist("v2")   # leave only v1 wished
    d = client.get("/api/video/youtube/channel/UCPlay").get_json()
    assert d["success"] is True and d["kind"] == "channel" and d["following"] is True
    wished = {v["youtube_id"]: v["wished"] for v in d["channel"]["videos"]}
    assert wished == {"v1": True, "v2": False}
    # the videos' dates got cached for year-seasons
    assert videoapi._video_db.get_video_dates(["v1"]) == {"v1": "2024-06-01"}


def test_youtube_channel_detail_is_cache_first(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    db = videoapi._video_db
    # Pre-remember the channel (as the enricher / a prior open would have).
    db.cache_channel_meta("UCmem", {"title": "Remembered", "avatar_url": "av", "subscriber_count": 9})
    db.cache_channel_videos("UCmem", [{"youtube_id": "m1", "title": "M1", "thumbnail_url": "t1"}])
    db.cache_video_dates([{"youtube_id": "m1", "published_at": "2021-07-07"}])

    # A cache HIT must NOT touch the network (yt-dlp / RSS).
    monkeypatch.setattr(ytmod, "resolve_channel",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("resolved on a cache hit")))
    monkeypatch.setattr(ytmod, "channel_recent_dates",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("RSS on a cache hit")))
    d = client.get("/api/video/youtube/channel/UCmem").get_json()
    assert d["success"] is True and d["from_cache"] is True
    assert d["channel"]["title"] == "Remembered" and d["channel"]["subscriber_count"] == 9
    vids = d["channel"]["videos"]
    assert len(vids) == 1 and vids[0]["youtube_id"] == "m1" and vids[0]["published_at"] == "2021-07-07"


def test_youtube_channel_detail_404_on_unresolvable(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "resolve_channel", lambda url, limit=60: None)
    assert client.get("/api/video/youtube/channel/UCnope").status_code == 404


def test_youtube_channel_videos_batch_streams_and_merges(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    # One POST = one InnerTube page; the token rides in the body (not the URL).
    calls = []

    def fake_page(cid, continuation=None, now=None, post=None):
        calls.append(continuation)
        return {"videos": [{"youtube_id": "a1", "title": "A1", "thumbnail_url": "ta", "published_at": "2020-01-01"},
                           {"youtube_id": "a2", "title": "A2", "thumbnail_url": "tb", "published_at": "2019-01-01"}],
                "continuation": "NEXT" if continuation is None else None}

    monkeypatch.setattr(ytmod, "innertube_channel_videos_page", fake_page)
    # Seed a cached (exact) date for a1 + wish a2 so the merge is observable.
    videoapi._video_db.cache_video_dates([{"youtube_id": "a1", "published_at": "2020-03-15"}])
    videoapi._video_db.add_videos_to_wishlist({"youtube_id": "UCx", "title": "X"},
                                              [{"youtube_id": "a2", "title": "A2"}])

    r = client.post("/api/video/youtube/channel/UCx/videos", json={}).get_json()
    assert r["success"] is True
    assert r["continuation"] == "NEXT"                      # token passed back for the next batch
    vids = {v["youtube_id"]: v for v in r["videos"]}
    assert vids["a1"]["published_at"] == "2020-03-15"       # cached date wins over InnerTube's
    assert vids["a1"]["wished"] is False and vids["a2"]["wished"] is True
    assert calls[0] is None                                 # first batch started from page 1
    # the streamed list is remembered for instant re-open
    assert {v["youtube_id"] for v in videoapi._video_db.get_channel_videos("UCx")} == {"a1", "a2"}
    # the next page is fetched by POSTing the returned token (kept out of the URL)
    r2 = client.post("/api/video/youtube/channel/UCx/videos", json={"continuation": "NEXT"}).get_json()
    assert r2["continuation"] is None and calls[1] == "NEXT"


def test_youtube_playlist_follow_detail_and_watchlist(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    _PL = {"playlist_id": "PLx", "title": "Mix", "channel_title": "Lex", "video_count": 2,
           "thumbnail_url": "t", "videos": [{"youtube_id": "a", "title": "A"}, {"youtube_id": "b", "title": "B"}]}
    monkeypatch.setattr(ytmod, "parse_playlist_id", lambda u: "PLx" if "list=" in (u or "") else None)
    monkeypatch.setattr(ytmod, "resolve_playlist", lambda *a, **k: dict(_PL))
    monkeypatch.setattr(ytmod, "innertube_playlist_catalog", lambda *a, **k: {"videos": [], "total": None})
    # resolve detects a playlist link → returns a playlist (not a channel)
    r = client.get("/api/video/youtube/resolve?url=https://youtube.com/playlist?list=PLx").get_json()
    assert r["success"] and r["playlist"]["playlist_id"] == "PLx" and r["following"] is False
    # follow → appears under the watchlist's playlists
    assert client.post("/api/video/youtube/playlist/follow", json={"playlist": _PL}).get_json()["following"] is True
    assert [p["playlist_id"] for p in client.get("/api/video/youtube/channels").get_json()["playlists"]] == ["PLx"]
    # detail (kept in curator order; flagged following)
    d = client.get("/api/video/youtube/playlist/PLx").get_json()
    assert d["kind"] == "playlist" and d["following"] is True
    assert [v["youtube_id"] for v in d["playlist"]["videos"]] == ["a", "b"]
    # unfollow
    assert client.post("/api/video/youtube/playlist/unfollow", json={"playlist_id": "PLx"}).get_json()["following"] is False
    assert client.get("/api/video/youtube/channels").get_json()["playlists"] == []


def test_youtube_wishlist_add_single_video(tmp_path):
    client, _ = _make_client(tmp_path)
    r = client.post("/api/video/youtube/wishlist/add", json={
        "channel": {"youtube_id": "UCPlay", "title": "PlayStation"},
        "videos": [{"youtube_id": "solo1", "title": "One Video", "published_at": "2024-03-03"}]})
    assert r.get_json()["added"] == 1
    assert r.get_json()["counts"] == {"channel": 1, "video": 1}
    r = client.post("/api/video/youtube/wishlist/remove", json={"scope": "video", "source_id": "solo1"})
    assert r.get_json()["counts"] == {"channel": 0, "video": 0}


def test_youtube_video_detail_endpoint_persists_description(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    full = {"youtube_id": "v1", "title": "State of Play", "description": "Full synopsis here.",
            "duration_seconds": 600, "view_count": 5000, "like_count": 100,
            "published_at": "2024-06-01", "webpage_url": "https://youtu.be/v1", "tags": []}
    monkeypatch.setattr(ytmod, "video_detail", lambda vid: dict(full))
    # wish the video first (empty overview), then the detail call should backfill it
    videoapi._video_db.add_videos_to_wishlist({"youtube_id": "UCx", "title": "X"},
                                              [{"youtube_id": "v1", "title": "SoP"}])
    d = client.get("/api/video/youtube/video/v1").get_json()
    assert d["success"] is True and d["video"]["description"] == "Full synopsis here."
    # persisted onto the wishlist row
    grp = videoapi._video_db.query_youtube_wishlist()["items"][0]
    ov = grp["seasons"][0]["episodes"][0]["overview"]
    assert ov == "Full synopsis here."


def test_youtube_video_detail_404(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "video_detail", lambda vid: None)
    assert client.get("/api/video/youtube/video/nope").status_code == 404


def test_img_proxy_allows_youtube_cdn_only(tmp_path, monkeypatch):
    client, _ = _make_client(tmp_path)
    import requests

    class FakeResp:
        status_code = 200
        headers = {"Content-Type": "image/jpeg"}
        content = b"x"   # the proxy reads the body whole now to cache it
        def close(self): pass
        def iter_content(self, n): yield b"x"
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeResp())
    assert client.get("/api/video/img?u=https://yt3.googleusercontent.com/abc=s900").status_code == 200
    assert client.get("/api/video/img?u=https://i.ytimg.com/vi/x/hq.jpg").status_code == 200
    assert client.get("/api/video/img?u=https://image.tmdb.org/t/p/w500/x.jpg").status_code == 200
    # still SSRF-safe: arbitrary hosts rejected
    assert client.get("/api/video/img?u=https://evil.example.com/x.jpg").status_code == 404
    assert client.get("/api/video/img?u=http://yt3.googleusercontent.com/x").status_code == 404  # http


def test_youtube_playlists_and_playlist_videos(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "channel_playlists",
                        lambda cid: [{"playlist_id": "PL1", "title": "Trailers", "video_count": 3, "thumbnail_url": None}])
    pls = client.get("/api/video/youtube/playlists/UCx").get_json()
    assert pls["success"] is True and pls["playlists"][0]["playlist_id"] == "PL1"

    monkeypatch.setattr(ytmod, "resolve_playlist",
                        lambda *a, **k: {"playlist_id": "PL1", "title": "Trailers",
                                         "videos": [{"youtube_id": "a", "title": "A"},
                                                    {"youtube_id": "b", "title": "B"}]})
    monkeypatch.setattr(ytmod, "innertube_playlist_catalog", lambda *a, **k: {"videos": [], "total": None})
    # 'a' is wished → should hydrate wished=True
    videoapi._video_db.add_videos_to_wishlist({"youtube_id": "UCx", "title": "X"}, [{"youtube_id": "a", "title": "A"}])
    pv = client.get("/api/video/youtube/playlist/PL1").get_json()
    wished = {v["youtube_id"]: v["wished"] for v in pv["videos"]}    # still top-level `videos` for the expansion
    assert wished == {"a": True, "b": False}


def test_youtube_search_endpoint_hydrates_following(tmp_path, monkeypatch):
    client, videoapi = _make_client(tmp_path)
    import core.video.youtube as ytmod
    monkeypatch.setattr(ytmod, "search_channels", lambda q: [
        {"youtube_id": "UCaaa", "title": "GMM"}, {"youtube_id": "UCbbb", "title": "Other"}])
    videoapi._video_db.add_channel_to_watchlist({"youtube_id": "UCaaa", "title": "GMM"})
    d = client.get("/api/video/youtube/search?q=gmm").get_json()
    flags = {c["youtube_id"]: c["following"] for c in d["channels"]}
    assert flags == {"UCaaa": True, "UCbbb": False}
    assert client.get("/api/video/youtube/search?q=").get_json()["channels"] == []


def test_enrichment_youtube_status_route(tmp_path):
    client, _ = _make_client(tmp_path)
    d = client.get("/api/video/enrichment/youtube/status").get_json()
    assert d["enabled"] is True and "running" in d and "progress" in d
    assert client.post("/api/video/enrichment/youtube/pause").get_json()["status"] == "paused"
    assert client.post("/api/video/enrichment/youtube/resume").get_json()["status"] == "running"
    # unknown service still 404s
    assert client.get("/api/video/enrichment/bogus/status").status_code == 404


def test_download_history_endpoints(tmp_path):
    client, videoapi = _make_client(tmp_path)
    db = videoapi._video_db
    db.record_download_history({
        "id": 1, "kind": "movie", "title": "Dune", "year": 2024, "status": "completed",
        "release_title": "Dune.2024.2160p.x265", "dest_path": "/m/Dune.mkv",
        "size_bytes": 9_000_000_000, "completed_at": "2026-06-20 10:30:00"})

    # list + counts
    r = client.get("/api/video/downloads/history")
    assert r.status_code == 200
    body = r.get_json()
    assert body["success"] and body["counts"]["movie"] == 1
    assert body["items"][0]["title"] == "Dune"
    assert body["items"][0]["resolution"] == "2160p"

    # kind filter
    assert client.get("/api/video/downloads/history?kind=show").get_json()["pagination"]["total_count"] == 0

    # detail
    hid = body["items"][0]["id"]
    d = client.get(f"/api/video/downloads/history/{hid}").get_json()
    assert d["success"] and d["item"]["dest_path"] == "/m/Dune.mkv"
    assert client.get("/api/video/downloads/history/99999").status_code == 404


def test_download_history_routes_registered():
    from api.video import create_video_blueprint
    app = Flask(__name__)
    app.register_blueprint(create_video_blueprint(), url_prefix="/api/video")
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/api/video/downloads/history" in rules
    assert "/api/video/downloads/history/<int:history_id>" in rules


# ── #1213: video's own server creds must survive a half-filled save ──────────

def _no_music_servers(monkeypatch):
    """A fresh install: music has no Plex/Jellyfin to inherit from."""
    import core.settings as cs

    class CM:
        def get_plex_config(self): return {}
        def get_jellyfin_config(self): return {}
        def get_active_media_server(self): return None
    monkeypatch.setattr(cs, "config_manager", CM())


def test_half_filled_video_creds_come_back(tmp_path, monkeypatch):
    """#1213: on a fresh install, typing only the Jellyfin URL made it vanish. The
    settings form saves on change, then re-reads - and the GET was returning the
    EFFECTIVE config, where a url without a key isn't a usable override, so it fell
    through to music's (empty) one and blanked the field the user had just typed.
    The form has to show what video STORED, half-filled or not."""
    _no_music_servers(monkeypatch)
    c = _client_as(tmp_path, is_admin=True)

    # url first, key not typed yet (exactly what a blur into the key field posts)
    assert c.post("/api/video/server-config",
                  json={"jellyfin": {"base_url": "http://jf:8096", "api_key": ""},
                        "plex": {"base_url": "", "token": ""}}).status_code == 200
    j = c.get("/api/video/server-config").get_json()["jellyfin"]
    assert j["base_url"] == "http://jf:8096"
    assert j["has_key"] is False and j["inherited"] is False

    # ...and now the key: both halves stick.
    assert c.post("/api/video/server-config",
                  json={"jellyfin": {"base_url": "http://jf:8096", "api_key": "abc123"}}
                  ).status_code == 200
    j = c.get("/api/video/server-config").get_json()["jellyfin"]
    assert j["base_url"] == "http://jf:8096" and j["has_key"] is True
    assert j["api_key"] and "abc123" not in j["api_key"]     # masked, never echoed


def test_key_first_video_creds_come_back(tmp_path, monkeypatch):
    """The other order from the report: Plex token typed before the URL."""
    _no_music_servers(monkeypatch)
    c = _client_as(tmp_path, is_admin=True)
    assert c.post("/api/video/server-config",
                  json={"plex": {"base_url": "", "token": "tok"}}).status_code == 200
    p = c.get("/api/video/server-config").get_json()["plex"]
    assert p["has_token"] is True and p["base_url"] == "" and p["inherited"] is False


def test_a_connection_that_is_not_sent_stays(tmp_path, monkeypatch):
    """#3173: the page sends what was changed. a field that's missing is one nobody
    touched, only a blank one clears what is stored."""
    _no_music_servers(monkeypatch)
    c = _client_as(tmp_path, is_admin=True)
    url = "/api/video/server-config"
    c.post(url, json={"plex": {"base_url": "http://p:32400", "token": "tok"},
                      "jellyfin": {"base_url": "http://jf:8096", "api_key": "abc123"}})
    for body in ({}, {"plex": {}}, {"jellyfin": {"base_url": "http://new:8096"}}):
        assert c.post(url, json=body).status_code == 200
    got = c.get(url).get_json()
    assert got["plex"]["base_url"] == "http://p:32400" and got["plex"]["has_token"] is True
    assert got["jellyfin"]["base_url"] == "http://new:8096" and got["jellyfin"]["has_key"] is True
    c.post(url, json={"plex": {"token": ""}})
    got = c.get(url).get_json()["plex"]
    assert got["base_url"] == "http://p:32400" and got["has_token"] is False


def test_an_unreadable_connection_is_an_error_not_an_empty_one(tmp_path, monkeypatch):
    """#3173: answered with a 200 and nothing in it, the page showed "not connected"
    and a Save stored the blanks."""
    import core.video.sources as sources
    c = _client_as(tmp_path, is_admin=True)

    def broken(*_a, **_k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(sources, "video_plex_config", broken)
    answer = c.get("/api/video/server-config")
    assert answer.status_code == 500
    assert "plex" not in answer.get_json() and answer.get_json()["error"]


def test_music_creds_still_shown_when_video_has_none(tmp_path, monkeypatch):
    """Unchanged behaviour: with no video override at all, the form shows music's
    connection flagged as inherited."""
    import core.settings as cs

    class CM:
        def get_plex_config(self): return {"base_url": "http://p", "token": "t"}
        def get_jellyfin_config(self): return {}
        def get_active_media_server(self): return "plex"
    monkeypatch.setattr(cs, "config_manager", CM())

    c = _client_as(tmp_path, is_admin=True)
    body = c.get("/api/video/server-config").get_json()
    assert body["plex"]["base_url"] == "http://p"
    assert body["plex"]["has_token"] is True and body["plex"]["inherited"] is True
    assert body["jellyfin"]["base_url"] == "" and body["jellyfin"]["inherited"] is True


def test_video_override_hides_the_inherited_value(tmp_path, monkeypatch):
    """A video-side URL must not be overwritten by music's, even before its token
    is filled in - otherwise the user's half-typed override disappears."""
    import core.settings as cs

    class CM:
        def get_plex_config(self): return {"base_url": "http://music-plex", "token": "t"}
        def get_jellyfin_config(self): return {}
        def get_active_media_server(self): return "plex"
    monkeypatch.setattr(cs, "config_manager", CM())

    c = _client_as(tmp_path, is_admin=True)
    c.post("/api/video/server-config", json={"plex": {"base_url": "http://video-plex"}})
    p = c.get("/api/video/server-config").get_json()["plex"]
    assert p["base_url"] == "http://video-plex" and p["inherited"] is False
    assert p["has_token"] is False


def _seed_two_season_show(db):
    """A show with two seasons of two episodes each, all monitored by default."""
    return db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "seasons": [
        {"season_number": 1, "server_id": "se1", "episodes": [
            {"episode_number": 1, "title": "E1", "server_id": "ep1"},
            {"episode_number": 2, "title": "E2", "server_id": "ep2"}]},
        {"season_number": 2, "server_id": "se2", "episodes": [
            {"episode_number": 1, "title": "E3", "server_id": "ep3"},
            {"episode_number": 2, "title": "E4", "server_id": "ep4"}]}]})


def _season(detail, number):
    return next(s for s in detail["seasons"] if s["season_number"] == number)


def test_season_monitor_endpoint_flips_only_that_season(tmp_path):
    """Unmonitoring season 1 must not stop the drain hunting season 2 — the whole
    point of a season-level toggle is that it is narrower than the show one."""
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = _seed_two_season_show(db)
        assert _season(db.show_detail(sid), 1)["episode_monitored"] == 2

        r = client.post("/api/video/detail/show/%d/season/1/monitor" % sid,
                        json={"monitored": False})
        assert r.status_code == 200
        assert r.get_json() == {"success": True, "monitored": False, "episodes": 2}

        detail = db.show_detail(sid)
        assert _season(detail, 1)["episode_monitored"] == 0
        assert _season(detail, 2)["episode_monitored"] == 2, "season 2 must be untouched"
        assert all(not e["monitored"] for e in _season(detail, 1)["episodes"])

        # ...and back on.
        assert client.post("/api/video/detail/show/%d/season/1/monitor" % sid,
                           json={"monitored": True}).status_code == 200
        assert _season(db.show_detail(sid), 1)["episode_monitored"] == 2
    finally:
        videoapi._video_db = None


def test_season_monitor_endpoint_rejects_bad_input(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        sid = _seed_two_season_show(videoapi._video_db)
        # An omitted flag is a bug in the caller, not "unmonitor everything".
        assert client.post("/api/video/detail/show/%d/season/1/monitor" % sid,
                           json={}).status_code == 400
        # A season with no episodes moves nothing and says so.
        assert client.post("/api/video/detail/show/%d/season/99/monitor" % sid,
                           json={"monitored": False}).status_code == 404
        assert client.post("/api/video/detail/show/999999/season/1/monitor",
                           json={"monitored": False}).status_code == 404
    finally:
        videoapi._video_db = None


def test_acquisition_state_partitions_a_show_by_what_you_can_act_on(tmp_path):
    """Owned / ignored / wanted / failed must not double-count, and 'ignored' must
    not hide inside 'wanted': an unmonitored episode is one nothing is hunting,
    which is the opposite of wanted."""
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {
            "server_id": "s1", "title": "Show", "tmdb_id": 1396, "seasons": [
                {"season_number": 1, "server_id": "se1", "episodes": [
                    {"episode_number": 1, "title": "E1", "server_id": "ep1",
                     "file": {"relative_path": "e1.mkv", "size_bytes": 10}},
                    {"episode_number": 2, "title": "E2", "server_id": "ep2"},
                    {"episode_number": 3, "title": "E3", "server_id": "ep3"},
                    {"episode_number": 4, "title": "E4", "server_id": "ep4"}]}]})
        # E4 is deliberately not hunted.
        with db.connect() as c:
            c.execute("UPDATE episodes SET monitored=0 WHERE show_id=? AND episode_number=4", (sid,))
            c.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, "
                      "episode_number, status) VALUES ('episode', 1396, 'Show', 1, 2, 'wanted')")
            c.execute("INSERT INTO video_wishlist (kind, tmdb_id, title, season_number, "
                      "episode_number, status) VALUES ('episode', 1396, 'Show', 1, 3, 'failed')")
            c.commit()

        body = client.get("/api/video/detail/show/%d/acquisition" % sid).get_json()
        assert body["total"] == 4
        assert body["counts"] == {"owned": 1, "wanted": 1, "queued": 0,
                                  "downloading": 0, "failed": 1, "ignored": 1}
    finally:
        videoapi._video_db = None


def test_acquisition_state_counts_live_grabs_under_both_identities(tmp_path):
    """A grab started from the TMDB preview keeps the tmdb identity after the title
    lands in the library, so scoping by library id alone loses it."""
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {
            "server_id": "s1", "title": "Show", "tmdb_id": 1396, "seasons": [
                {"season_number": 1, "server_id": "se1", "episodes": [
                    {"episode_number": 1, "title": "E1", "server_id": "ep1"}]}]})
        with db.connect() as c:
            c.execute("INSERT INTO video_downloads (kind, media_source, media_id, status) "
                      "VALUES ('show', 'library', ?, 'queued')", (str(sid),))
            c.execute("INSERT INTO video_downloads (kind, media_source, media_id, status) "
                      "VALUES ('show', 'tmdb', '1396', 'downloading')")
            # 'importing' is still in flight, not finished.
            c.execute("INSERT INTO video_downloads (kind, media_source, media_id, status) "
                      "VALUES ('show', 'tmdb', '1396', 'importing')")
            # ...but a finished one must not be counted as in-flight.
            c.execute("INSERT INTO video_downloads (kind, media_source, media_id, status) "
                      "VALUES ('show', 'tmdb', '1396', 'completed')")
            # ...and another title's grab must not leak in.
            c.execute("INSERT INTO video_downloads (kind, media_source, media_id, status) "
                      "VALUES ('show', 'tmdb', '9999', 'downloading')")
            c.commit()

        counts = client.get("/api/video/detail/show/%d/acquisition" % sid).get_json()["counts"]
        assert counts["queued"] == 1
        assert counts["downloading"] == 2, "downloading + importing are both in flight"
    finally:
        videoapi._video_db = None


def test_acquisition_state_for_a_movie_is_one_unit(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Film", "tmdb_id": 27205})
        assert client.get("/api/video/detail/movie/%d/acquisition" % mid
                          ).get_json()["counts"]["owned"] == 0
        with db.connect() as c:
            c.execute("UPDATE movies SET monitored=0 WHERE id=?", (mid,))
            c.commit()
        body = client.get("/api/video/detail/movie/%d/acquisition" % mid).get_json()
        assert body["total"] == 1
        assert body["counts"]["ignored"] == 1 and body["counts"]["wanted"] == 0
    finally:
        videoapi._video_db = None


def test_acquisition_endpoint_rejects_bad_targets(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        assert client.get("/api/video/detail/bogus/1/acquisition").status_code == 400
        assert client.get("/api/video/detail/show/999999/acquisition").status_code == 404
    finally:
        videoapi._video_db = None


def test_title_overrides_round_trip_and_default_to_following_global(tmp_path):
    """Empty means FOLLOW THE GLOBAL CONFIG. An empty allow-list read as a filter
    would stop the title being grabbed by anything, which is the opposite of not
    having set one."""
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {"server_id": "s1", "title": "Show", "tmdb_id": 1396})

        # Untouched title: everything empty, packs on auto.
        assert db.title_overrides("show", sid) == {
            "preferred_sources": [], "release_group_allow": [],
            "release_group_block": [], "manual_aliases": [], "pack_preference": "auto"}

        r = client.put("/api/video/detail/show/%d/overrides" % sid, json={
            "preferred_sources": ["torrent", "usenet"],
            "release_group_allow": ["NTb"], "release_group_block": ["YIFY"],
            "pack_preference": "never"})
        assert r.status_code == 200
        assert db.title_overrides("show", sid) == {
            "preferred_sources": ["torrent", "usenet"], "release_group_allow": ["NTb"],
            "release_group_block": ["YIFY"], "manual_aliases": [], "pack_preference": "never"}
        # ...and the detail payload carries them, so the panel opens populated.
        assert db.show_detail(sid)["release_group_block"] == ["YIFY"]

        # Clearing goes back to following the global config, not to "allow none".
        client.put("/api/video/detail/show/%d/overrides" % sid,
                   json={"release_group_allow": [], "preferred_sources": []})
        cur = db.title_overrides("show", sid)
        assert cur["release_group_allow"] == [] and cur["preferred_sources"] == []
        assert cur["release_group_block"] == ["YIFY"], "untouched keys must survive"
    finally:
        videoapi._video_db = None


def test_title_overrides_reject_junk(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        mid = db.upsert_movie("plex", {"server_id": "m1", "title": "Film", "tmdb_id": 27205})
        url = "/api/video/detail/movie/%d/overrides" % mid
        assert client.put(url, json={"preferred_sources": "torrent"}).status_code == 400
        assert client.put(url, json={}).status_code == 400
        assert client.put("/api/video/detail/bogus/1/overrides",
                          json={"preferred_sources": []}).status_code == 400
        assert client.put("/api/video/detail/movie/999999/overrides",
                          json={"preferred_sources": []}).status_code == 404
        # A movie has no season packs, so the key is simply not its business.
        assert "pack_preference" not in db.title_overrides("movie", mid) or \
            db.title_overrides("movie", mid)["pack_preference"] == "auto"
    finally:
        videoapi._video_db = None


def test_show_pack_preference_is_validated(tmp_path):
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {"server_id": "s1", "title": "S", "tmdb_id": 1})
        url = "/api/video/detail/show/%d/overrides" % sid
        assert client.put(url, json={"pack_preference": "sometimes"}).status_code == 400
        assert client.put(url, json={"pack_preference": "prefer"}).status_code == 200
        assert db.title_overrides("show", sid)["pack_preference"] == "prefer"
    finally:
        videoapi._video_db = None


def test_overrides_survive_unreadable_storage(tmp_path):
    """A hand-mangled column must degrade to 'follow the global config' rather
    than to a filter nothing can satisfy."""
    _, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {"server_id": "s1", "title": "S", "tmdb_id": 1})
        with db.connect() as c:
            c.execute("UPDATE shows SET release_group_allow='not json', "
                      "preferred_sources='{\"a\": 1}', pack_preference='wat' WHERE id=?", (sid,))
            c.commit()
        cur = db.title_overrides("show", sid)
        assert cur["release_group_allow"] == []
        assert cur["preferred_sources"] == []
        assert cur["pack_preference"] == "auto"
    finally:
        videoapi._video_db = None


def test_engine_lookup_resolves_a_title_by_tmdb_id(tmp_path):
    """The drain often knows only the tmdb id; the library row still has to win."""
    _, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {"server_id": "s1", "title": "S", "tmdb_id": 1396})
        db.set_title_overrides("show", sid, release_group_block=["YIFY"])
        assert db.title_overrides_for("show", tmdb_id=1396)["release_group_block"] == ["YIFY"]
        assert db.title_overrides_for("show", library_id=sid)["release_group_block"] == ["YIFY"]
        # An unknown title follows the global config.
        assert db.title_overrides_for("show", tmdb_id=999999)["release_group_block"] == []
    finally:
        videoapi._video_db = None


def test_a_manual_alias_reaches_the_release_matcher(tmp_path, monkeypatch):
    """The arr answer to a name TMDB does not know.

    TMDB's alias list already carries "Big Brother US" for "Big Brother (US)" —
    that path works. It returns [] for "Password (2022)", so that show could
    never match a release, and the fix is to be TOLD the name rather than to
    infer it: stripping a title's bracket collides "Avatar: The Last Airbender
    (2024)" with the 2005 series on 85 of Boulder's titles.
    """
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {"server_id": "s1", "title": "Password (2022)",
                                           "tmdb_id": 203254})
        # No TMDB aliases for this one, which is the whole point.
        import core.video.enrichment.engine as eng_mod
        monkeypatch.setattr(eng_mod, "get_video_enrichment_engine",
                            lambda: type("E", (), {"alt_titles_for": lambda *a, **k: []})())

        from core.automation.handlers.video_process_wishlist import _acceptable_titles
        assert _acceptable_titles("Password (2022)", "show", 203254) == ["Password (2022)"]

        db.set_title_overrides("show", sid, manual_aliases=["Password"])
        got = _acceptable_titles("Password (2022)", "show", 203254)
        assert got == ["Password (2022)", "Password"], "primary stays first"

        # ...and the gate now takes the release the scene actually ships.
        from core.video.release_parse import titles_match
        assert titles_match("Password 2022 S03E14 1080p WEB h264-EDITH", got) is True
        # ...while an unrelated show is still refused.
        assert titles_match("Jeopardy S40E01 1080p", got) is False
    finally:
        videoapi._video_db = None


def test_a_broken_alias_lookup_never_blocks_a_grab(tmp_path, monkeypatch):
    """An alias set is an assist. If reading it fails the title still gets
    hunted under its primary name."""
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    try:
        import core.video.enrichment.engine as eng_mod
        monkeypatch.setattr(eng_mod, "get_video_enrichment_engine",
                            lambda: type("E", (), {"alt_titles_for": lambda *a, **k: []})())
        import api.video as v
        monkeypatch.setattr(v, "get_video_db",
                            lambda: (_ for _ in ()).throw(RuntimeError("db gone")))
        from core.automation.handlers.video_process_wishlist import _acceptable_titles
        assert _acceptable_titles("Password (2022)", "show", 203254) == ["Password (2022)"]
    finally:
        videoapi._video_db = None


def test_additional_library_paths_roundtrip_validate_and_preserve(tmp_path):
    client, api = _make_client(tmp_path)
    url = "/api/video/downloads/config"
    assert client.post(url, json={"movies_path": "/movies", "movies_additional_paths": [" /movies2 ", "/movies2", ""], "tv_additional_paths": ["/tv2"]}).status_code == 200
    assert client.get(url).get_json()["movies_additional_paths"] == ["/movies2"]
    client.post(url, json={"movies_path": "/new"})
    assert client.get(url).get_json()["tv_additional_paths"] == ["/tv2"]
    assert client.post(url, json={"movies_path": "/bad", "movies_additional_paths": "oops"}).status_code == 400
    assert client.get(url).get_json()["movies_path"] == "/new"
    client.post(url, json={"movies_additional_paths": []})
    assert client.get(url).get_json()["movies_additional_paths"] == []


def _adopt_client(tmp_path, monkeypatch):
    import api.video as videoapi
    import core.video.download_monitor as mon
    from database.video_database import VideoDatabase
    monkeypatch.setattr(mon, "ensure_started", lambda *a, **k: None)   # no monitor thread
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    db.set_setting("movies_path", "/media/movies")
    db.set_setting("tv_path", "/media/tv")
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_adopting_a_client_download_writes_the_row_a_grab_would(tmp_path, monkeypatch):
    """match & import from the clients tab: the torrent is already in the client,
    so nothing is sent to it; the same row a torrent grab writes is recorded and
    the monitor imports it like any other."""
    import api.video as videoapi
    client = _adopt_client(tmp_path, monkeypatch)
    try:
        r = client.post("/api/video/downloads/adopt", json={
            "source": "torrent", "client_ref": "abc123", "kind": "show",
            "title": "Ted Lasso", "media_id": 97546, "media_source": "tmdb",
            "release_title": "Ted Lasso S04E10 1080p WEB H264-CAKES", "size_bytes": 1400,
            "search_ctx": {"scope": "episode", "title": "Ted Lasso", "season": 4, "episode": 10}})
        assert r.get_json()["ok"] is True
        [row] = client.get("/api/video/downloads/active").get_json()["downloads"]
        assert row["source"] == "torrent" and row["client_ref"] == "abc123"
        assert row["kind"] == "show" and row["target_dir"] == "/media/tv"
        assert row["status"] == "downloading"
        # a second match of the same download would import the files twice
        again = client.post("/api/video/downloads/adopt", json={
            "source": "torrent", "client_ref": "ABC123", "kind": "show", "title": "Ted Lasso"})
        assert again.status_code == 409
    finally:
        videoapi._video_db = None


def test_adopting_needs_a_download_and_a_match(tmp_path, monkeypatch):
    import api.video as videoapi
    client = _adopt_client(tmp_path, monkeypatch)
    try:
        for body in ({"source": "soulseek", "client_ref": "x", "kind": "movie", "title": "T"},
                     {"source": "torrent", "kind": "movie", "title": "T"},
                     {"source": "torrent", "client_ref": "x", "kind": "music", "title": "T"},
                     {"source": "torrent", "client_ref": "x", "kind": "movie"}):
            assert client.post("/api/video/downloads/adopt", json=body).status_code == 400
        assert client.get("/api/video/downloads/active").get_json()["downloads"] == []
    finally:
        videoapi._video_db = None


def test_adopting_takes_the_download_permission(tmp_path):
    c = _client_as(tmp_path, is_admin=True, can_download=False)
    assert c.post("/api/video/downloads/adopt", json={}).status_code == 403


def test_adopting_a_soulseek_movie_follows_its_biggest_video_file(tmp_path, monkeypatch):
    import api.video as videoapi
    client = _adopt_client(tmp_path, monkeypatch)
    try:
        files = [{"filename": "Movies\\Heat (1995)\\Heat.1995.1080p.mkv", "size": 9000},
                 {"filename": "Movies\\Heat (1995)\\Sample\\heat-sample.mkv", "size": 50},
                 {"filename": "Movies\\Heat (1995)\\Heat.nfo", "size": 1}]
        r = client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "files": files, "kind": "movie",
            "title": "Heat", "media_id": 949, "media_source": "tmdb",
            "search_ctx": {"scope": "movie", "title": "Heat"}})
        assert r.get_json()["ok"] is True
        [row] = client.get("/api/video/downloads/active").get_json()["downloads"]
        assert row["source"] == "soulseek" and row["username"] == "peer"
        assert row["filename"] == "Movies\\Heat (1995)\\Heat.1995.1080p.mkv"
        assert client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "files": files[:1], "kind": "movie",
            "title": "Heat"}).status_code == 409
    finally:
        videoapi._video_db = None


def test_adopting_a_soulseek_season_makes_one_row_per_episode(tmp_path, monkeypatch):
    import json as _json
    import api.video as videoapi
    client = _adopt_client(tmp_path, monkeypatch)
    try:
        files = [{"filename": f"TV\\Ted Lasso\\S04\\Ted.Lasso.S04E0{n}.1080p.mkv", "size": 100}
                 for n in (1, 2)] + [{"filename": "TV\\Ted Lasso\\S04\\extras.mkv", "size": 5}]
        r = client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "files": files, "kind": "show",
            "title": "Ted Lasso", "media_id": 97546, "media_source": "tmdb",
            "search_ctx": {"scope": "season", "title": "Ted Lasso", "season": 4}})
        assert len(r.get_json()["ids"]) == 2
        rows = client.get("/api/video/downloads/active").get_json()["downloads"]
        episodes = sorted(_json.loads(d["search_ctx"])["episode"] for d in rows)
        assert episodes == [1, 2]
    finally:
        videoapi._video_db = None


def test_adopting_a_soulseek_whole_show_takes_every_episode(tmp_path, monkeypatch):
    # #2755: a whole-show pack matched by hand imports every episode its
    # file names carry, from every season
    import json as _json
    import api.video as videoapi
    client = _adopt_client(tmp_path, monkeypatch)
    try:
        files = [{"filename": f"TV\\Hilda\\Hilda.S0{s}E0{n}.1080p.mkv", "size": 100}
                 for s in (1, 2) for n in (1, 2)] + [{"filename": "TV\\Hilda\\sample.mkv", "size": 5}]
        r = client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "files": files, "kind": "show",
            "title": "Hilda", "media_id": 74081, "media_source": "tmdb",
            "search_ctx": {"scope": "series", "title": "Hilda", "season": None}})
        assert len(r.get_json()["ids"]) == 4
        rows = client.get("/api/video/downloads/active").get_json()["downloads"]
        keys = sorted((_json.loads(d["search_ctx"])["season"], _json.loads(d["search_ctx"])["episode"])
                      for d in rows)
        assert keys == [(1, 1), (1, 2), (2, 1), (2, 2)]
    finally:
        videoapi._video_db = None


def test_adopting_a_soulseek_folder_named_season_dash_number_reads_the_shows_order(tmp_path, monkeypatch):
    """'S2 - 05' is read like a finished pack, so an order picked for the show counts"""
    import api.video as videoapi
    import core.video.download_monitor as mon
    client = _adopt_client(tmp_path, monkeypatch)
    monkeypatch.setattr(mon, "_pack_show_context", lambda db, dl: {"numbering": {(2, 5): (1, 30)}})
    try:
        r = client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "kind": "show", "title": "Show",
            "media_id": 5, "media_source": "tmdb", "search_ctx": {"scope": "series", "title": "Show"},
            "files": [{"filename": "a\\[Group] Show S2 - 05 [1080p].mkv", "size": 900_000_000}]})
        assert r.get_json()["ok"] is True
        [row] = client.get("/api/video/downloads/active").get_json()["downloads"]
        assert '"season": 1, "episode": 30' in row["search_ctx"]
    finally:
        videoapi._video_db = None


def test_grabbing_a_soulseek_folder_named_season_dash_number_reads_the_shows_order(tmp_path, monkeypatch):
    """'S2 - 30' counts from the first episode here. a file that says S02E06 means it"""
    import json
    import api.video as videoapi
    import core.video.download_monitor as mon
    import core.video.slskd_download as slskd
    client = _adopt_client(tmp_path, monkeypatch)
    monkeypatch.setattr(mon, "_pack_show_context", lambda db, dl: {"numbering": {(2, 30): (2, 5)}})
    monkeypatch.setattr(slskd, "start_download", lambda *a, **k: {"ok": True})
    try:
        r = client.post("/api/video/downloads/grab-pack", json={
            "username": "peer", "title": "Show", "media_id": 5, "media_source": "tmdb",
            "files": [{"filename": "a\\[Group] Show S2 - 30 [1080p].mkv", "size_bytes": 900_000_000},
                      {"filename": "a\\Show.S02E06.1080p.mkv", "size_bytes": 900_000_000}]})
        assert r.get_json()["started"] == 2
        rows = client.get("/api/video/downloads/active").get_json()["downloads"]
        assert sorted((json.loads(d["search_ctx"])["season"], json.loads(d["search_ctx"])["episode"])
                      for d in rows) == [(2, 5), (2, 6)]
        # a show nobody numbers another way: the number is the season's
        monkeypatch.setattr(mon, "_pack_show_context", lambda db, dl: {})
        client.post("/api/video/downloads/grab-pack", json={
            "username": "peer", "title": "Other", "media_id": 6, "media_source": "tmdb",
            "files": [{"filename": "b\\[Group] Other S2 - 07 [1080p].mkv", "size_bytes": 900_000_000}]})
        [row] = [d for d in client.get("/api/video/downloads/active").get_json()["downloads"] if d["title"] == "Other"]
        assert json.loads(row["search_ctx"])["episode"] == 7
    finally:
        videoapi._video_db = None


def test_adopting_a_soulseek_folder_whose_files_carry_only_a_number(tmp_path, monkeypatch):
    # #3010: 'Hellsing Ultimate 10' names no season. the show has one, so it's that
    import json as _json
    import api.video as videoapi
    import core.video.enrichment.engine as eng

    class TMDB:
        def tmdb_detail(self, kind, tmdb_id):
            return {"seasons": [{"season_number": 0}, {"season_number": 1}]}

        def tmdb_season(self, tmdb_id, n):
            return {"episodes": [{"episode_number": e} for e in range(1, 11)]}

    client = _adopt_client(tmp_path, monkeypatch)
    monkeypatch.setattr(eng, "get_video_enrichment_engine", lambda: TMDB())
    try:
        files = [{"filename": f"Anime\\Hellsing Ultimate\\Hellsing Ultimate {n:02d}.mkv", "size": 400 << 20}
                 for n in (9, 10)]
        r = client.post("/api/video/downloads/adopt", json={
            "source": "soulseek", "username": "peer", "files": files, "kind": "show",
            "title": "Hellsing Ultimate", "media_id": 13131, "media_source": "tmdb",
            "search_ctx": {"scope": "series", "title": "Hellsing Ultimate", "season": None}})
        assert len(r.get_json()["ids"]) == 2
        rows = client.get("/api/video/downloads/active").get_json()["downloads"]
        got = {(_json.loads(d["search_ctx"])["season"], _json.loads(d["search_ctx"])["episode"]): d["filename"]
               for d in rows}
        assert got == {(1, 9): files[0]["filename"], (1, 10): files[1]["filename"]}
    finally:
        videoapi._video_db = None


def test_acquisition_state_does_not_count_specials_or_unaired_as_missing(tmp_path):
    """Breaking Bad read '22 missing' with every aired episode on disk: the 22
    were specials. Unowned specials and episodes that haven't aired are not
    gaps; a special you do own still counts as owned."""
    client, videoapi = _make_client(tmp_path)
    try:
        db = videoapi._video_db
        sid = db.upsert_show_tree("plex", {
            "server_id": "s1", "title": "Show", "tmdb_id": 1396, "seasons": [
                {"season_number": 0, "server_id": "se0", "episodes": [
                    {"episode_number": 1, "title": "Sp1", "server_id": "sp1"},
                    {"episode_number": 2, "title": "Sp2", "server_id": "sp2",
                     "file": {"relative_path": "sp2.mkv", "size_bytes": 10}}]},
                {"season_number": 1, "server_id": "se1", "episodes": [
                    {"episode_number": 1, "title": "E1", "server_id": "ep1",
                     "file": {"relative_path": "e1.mkv", "size_bytes": 10}},
                    {"episode_number": 2, "title": "E2", "server_id": "ep2", "air_date": "2999-01-01"}]}]})
        body = client.get("/api/video/detail/show/%d/acquisition" % sid).get_json()
        assert body["total"] == 2 and body["counts"]["owned"] == 2
        assert body["specials_missing"] == 1 and body["upcoming"] == 1
    finally:
        videoapi._video_db = None


def _client_with_profile(tmp_path, *, profile_id, is_admin):
    """_client_as, plus the signed-in profile id web_server stamps on g."""
    import api.video as videoapi
    from database.video_database import VideoDatabase
    videoapi._video_db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    app = Flask(__name__)

    @app.before_request
    def _stamp_g():
        from flask import g
        g.profile_id = profile_id
        g.is_admin = is_admin
        g.can_download = True

    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    return app.test_client()


def test_a_watched_click_is_marked_for_whoever_clicked_it(tmp_path, monkeypatch):
    """#1941: the server owner's click marks the shared state through the server
    account; a profile linked to its own Plex account marks its own rows on its
    own account; a profile with no linked account has no watch state to mark."""
    from core.video import watch_scope as _ws
    monkeypatch.setattr(_ws, "_video_server", lambda: "plex")  # per-profile state is Plex's
    from core.video import metadata as med
    from core.video import watch_scope
    calls = []

    def fake_set_watched(db, kind, item_id, watched, source=None, push=True,
                         watcher=None, member_token=None):
        calls.append((watcher, member_token))
        return {"ok": True, "watched": watched, "pushed": False}
    monkeypatch.setattr(med, "set_watched", fake_set_watched)
    links = {7: {"id": "u7", "title": "Member", "token": "tok-7"}}
    monkeypatch.setattr(watch_scope, "_plex_link", lambda pid: links.get(pid))
    try:
        owner = _client_with_profile(tmp_path, profile_id=1, is_admin=True)
        assert owner.post("/api/video/detail/movie/1/watched",
                          json={"watched": True}).status_code == 200
        linked = _client_with_profile(tmp_path, profile_id=7, is_admin=False)
        assert linked.post("/api/video/detail/movie/1/watched",
                           json={"watched": True}).status_code == 200
        unlinked = _client_with_profile(tmp_path, profile_id=8, is_admin=False)
        r = unlinked.post("/api/video/detail/movie/1/watched", json={"watched": True})
        assert r.status_code == 409 and "Connect your Plex" in r.get_json()["error"]
        assert calls == [(None, None), (7, "tok-7")]
    finally:
        import api.video as videoapi
        videoapi._video_db = None


def test_continue_watching_is_the_signed_in_profiles_own(tmp_path, monkeypatch):
    """#1941: the resume row reads the owner's state for the owner, a linked
    member's own rows for that member, and nothing for an unlinked member."""
    from core.video import watch_scope as _ws
    monkeypatch.setattr(_ws, "_video_server", lambda: "plex")  # per-profile state is Plex's
    from core.video import watch_scope
    monkeypatch.setattr(watch_scope, "_plex_link",
                        lambda pid: {"id": "u7", "title": "M", "token": "t"} if pid == 7 else None)
    try:
        owner = _client_with_profile(tmp_path, profile_id=1, is_admin=True)
        import api.video as videoapi
        db = videoapi._video_db
        a = db.upsert_movie("plex", {"server_id": "m1", "title": "Owner's", "runtime_minutes": 100,
                                     "view_offset_ms": 30 * 60000,
                                     "last_viewed_at": "2026-10-01 10:00:00",
                                     "file": {"relative_path": "a.mkv"}})
        b = db.upsert_movie("plex", {"server_id": "m2", "title": "Member's", "runtime_minutes": 100,
                                     "file": {"relative_path": "b.mkv"}})
        db.save_profile_watch_state(7, [("movie", b, 0, "2026-10-02 10:00:00", 40 * 60000)])

        def titles(client):
            r = client.get("/api/video/dashboard/continue-watching")
            return [it["title"] for it in r.get_json()["items"]]
        assert titles(owner) == ["Owner's"]
        assert titles(_client_with_profile(tmp_path, profile_id=7, is_admin=False)) == ["Member's"]
        assert titles(_client_with_profile(tmp_path, profile_id=8, is_admin=False)) == []
        assert a != b
    finally:
        import api.video as videoapi
        videoapi._video_db = None


def test_detail_pages_say_whether_the_profile_can_mark_watched(tmp_path, monkeypatch):
    """#1941: a profile with no watch state of its own gets no watched toggle;
    the detail payload tells the page so."""
    from core.video import watch_scope as _ws
    monkeypatch.setattr(_ws, "_video_server", lambda: "plex")  # per-profile state is Plex's
    from core.video import watch_scope
    monkeypatch.setattr(watch_scope, "_plex_link",
                        lambda pid: {"id": "u7", "title": "M", "token": "t"} if pid == 7 else None)
    try:
        owner = _client_with_profile(tmp_path, profile_id=1, is_admin=True)
        import api.video as videoapi
        mid = videoapi._video_db.upsert_movie(
            "plex", {"server_id": "m1", "title": "A", "file": {"relative_path": "a.mkv"}})
        for pid, admin, can in ((1, True, True), (7, False, True), (8, False, False)):
            c = owner if pid == 1 else _client_with_profile(tmp_path, profile_id=pid, is_admin=admin)
            assert c.get(f"/api/video/detail/movie/{mid}").get_json()["can_mark_watched"] is can
    finally:
        import api.video as videoapi
        videoapi._video_db = None


def test_a_half_filled_video_plex_still_says_music_s_connection_is_in_use(tmp_path, monkeypatch):
    """a working plex read "not set up" on the video settings: video had an
    address saved and no token, so the form showed that half, while the real
    connection (which ignores a half) used music's plex and worked. the
    answer now says which connection is in use, so the page can say so."""
    import core.settings as cs

    class CM:
        def get_plex_config(self): return {"base_url": "http://plex:32400", "token": "musictoken"}
        def get_jellyfin_config(self): return {}
        def get_active_media_server(self): return "plex"
    monkeypatch.setattr(cs, "config_manager", CM())
    c = _client_as(tmp_path, is_admin=True)
    assert c.post("/api/video/server-config",
                  json={"plex": {"base_url": "http://plex:32400", "token": ""}}).status_code == 200
    p = c.get("/api/video/server-config").get_json()["plex"]
    assert p["base_url"] == "http://plex:32400" and p["has_token"] is False   # the form keeps the half
    assert p["in_use"] == {"ready": True, "source": "music"}                 # but video works through music's
    assert "musictoken" not in str(p)


def test_nothing_anywhere_is_not_in_use(tmp_path, monkeypatch):
    _no_music_servers(monkeypatch)
    c = _client_as(tmp_path, is_admin=True)
    p = c.get("/api/video/server-config").get_json()["plex"]
    assert p["in_use"]["ready"] is False
