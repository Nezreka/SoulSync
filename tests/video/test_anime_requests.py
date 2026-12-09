"""anime requests (PR 4): an anime ask is asked for, shown and landed as anime.

anime stays a show in storage (T-D1): a request row is a show or an episode,
and the anime rule places it. what changes is what an anime ask resolves to,
on both servers the video side runs on (plex and jellyfin):
- its default quality is the one of the library it files into (Anime, or
  Anime 4K), else the tv default when that library has none (R-D3);
- the seerr compatible api names that default as a sonarr server's
  activeAnimeProfileId, which seerr's clients send for an anime series (R-D7).
with no anime folder there are no anime rows and nothing here changes.
"""

from __future__ import annotations

import pytest
from flask import Flask, g

import core.permission_store as store
from core import permissions as P
from core.video import libraries
from core.video import quality_profile as qp
from database.video_database import VideoDatabase
from tests.permissions_fixtures import member_ctx, member_perms

TV, ANIME, ANIME_4K = "/media/tv", "/media/anime", "/media/anime4k"
FRIEREN, SEVERANCE = 209867, 95396          # in the library: anime, tv
ANIME_NEW, TV_NEW = 777001, 888001          # not in the library: anime by its stored type, tv


def _profile(db, name, **raw):
    return qp.save_named(db, None, name, raw)["id"]


def _lib(db, builtin):
    return next(x for x in libraries.list_libraries(db, "show") if x["builtin"] == builtin)


def build(tmp_path, monkeypatch, server, *, anime_folder=True):
    """a video db as a household on ``server`` runs it: tv shows, and with
    ``anime_folder`` an anime library; named profiles for tv and anime, the
    tv default on the tv one and the anime library's on the anime one."""
    import core.video.sources as sources
    monkeypatch.setattr(sources, "resolve_video_server", lambda: server)
    db = VideoDatabase(database_path=str(tmp_path / ("video_%s.db" % server)))
    db.set_setting("tv_path", TV)
    if anime_folder:
        db.set_setting("anime_path", ANIME)
        db.set_library_selection(server, "Movies", "TV Shows", tv_more=["Anime"], anime=["Anime"])
    else:
        db.set_library_selection(server, "Movies", "TV Shows")
    shows = (("Frieren", FRIEREN, "Anime" if anime_folder else "TV Shows", ANIME if anime_folder else TV),
             ("Severance", SEVERANCE, "TV Shows", TV))
    for n, (title, tmdb, library, folder) in enumerate(shows):
        show_id = db.upsert_show_tree(server, {
            "server_id": "%s-%d" % (server, n), "title": title, "tmdb_id": tmdb, "library": library,
            "content_rating": "TV-14",
            "seasons": [{"season_number": 1, "episodes": [{"episode_number": 1, "title": "E1"}]}]})
        conn = db._get_connection()
        try:
            ep = conn.execute("SELECT id FROM episodes WHERE show_id=?", (show_id,)).fetchone()[0]
            conn.execute("INSERT INTO media_files (episode_id, relative_path, size_bytes) VALUES (?,?,1)",
                         (ep, "%s/%s/S01E01.mkv" % (folder, title)))
            conn.execute("UPDATE episodes SET has_file=1 WHERE id=?", (ep,))
            conn.commit()
        finally:
            conn.close()
    libraries.attribute_files(db)
    if anime_folder:
        db.set_show_type_hint(ANIME_NEW, "anime", "user")
    ids = {"tv": _profile(db, "TV 1080p"), "anime": _profile(db, "Anime 1080p"),
           "spare": _profile(db, "Anime 720p")}
    qp.set_kind_default(db, "show", ids["tv"])
    if anime_folder:
        libraries.update_library(db, _lib(db, "anime")["id"], {"quality_profile_id": ids["anime"]})
    return db, ids


@pytest.fixture(params=["plex", "jellyfin"])
def world(request, tmp_path, monkeypatch):
    """the video api over a household with an anime library, on each server.
    yields (client, db, as_member, profile ids)."""
    import api.video.requests as vreq
    import core.video.anime_hint as hint
    db, ids = build(tmp_path, monkeypatch, request.param)
    monkeypatch.setattr(store, "anime_rows_live", lambda db=None: True)
    monkeypatch.setattr(hint, "ensure_show_type_hint", lambda *a, **k: None)
    monkeypatch.setattr(vreq, "_tmdb_lookup", lambda kind, tmdb_id: None)
    yield from _serve(db, ids, monkeypatch)


@pytest.fixture(params=["plex", "jellyfin"])
def no_anime(request, tmp_path, monkeypatch):
    """the same household with no anime folder: no anime library, no anime
    rows (the real anime_rows_live), anime shows are tv's."""
    import api.video.requests as vreq
    db, ids = build(tmp_path, monkeypatch, request.param, anime_folder=False)
    monkeypatch.setattr(vreq, "_tmdb_lookup", lambda kind, tmdb_id: None)
    yield from _serve(db, ids, monkeypatch)


def _serve(db, ids, monkeypatch):
    import api.video as videoapi
    videoapi._video_db = db
    app = Flask(__name__)
    app.register_blueprint(videoapi.create_video_blueprint(), url_prefix="/api/video")
    persona = {}

    @app.before_request
    def _persona():
        for k, v in persona.items():
            setattr(g, k, v)

    def as_member(**changes):
        persona.clear()
        persona.update({"profile_id": 2, "is_admin": False, "profile_name": "Maya",
                        "can_download": True, "allowed_sides": "both",
                        "perms": member_perms("adult", **changes), "perms_source": "template"})

    persona.update({"profile_id": 1, "is_admin": True, "profile_name": "Admin",
                    "perms": P.admin_map(), "perms_source": "admin"})
    try:
        yield app.test_client(), db, as_member, ids
    finally:
        videoapi._video_db = None


def _ask(client, kind, tmdb_id, **extra):
    body = {"kind": kind, "tmdb_id": tmdb_id, "title": "Show %d" % tmdb_id}
    body.update(extra)
    return client.post("/api/video/requests", json=body)


def _filed(db, tmdb_id):
    return [r for r in db.list_video_requests(profile_id=2) if int(r["tmdb_id"]) == tmdb_id][0]


def _default_pick(opts):
    return [q["id"] for q in opts["qualities"] if q["default"]]


# ---- R-D3: an anime ask's default is the anime library's -------------------

def test_an_anime_ask_takes_the_anime_librarys_default(world):
    client, db, as_member, ids = world
    narrowed = [ids["tv"], ids["anime"], ids["spare"]]
    as_member(**{"tv.get": "ask", "anime.get": "ask", "tv.quality": narrowed, "anime.quality": narrowed})
    assert _ask(client, "show", ANIME_NEW).get_json()["asked"] is True
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == ids["anime"]
    assert _ask(client, "episode", FRIEREN, season=1, episode=2).get_json()["asked"] is True
    assert _filed(db, FRIEREN)["quality_profile_id"] == ids["anime"]
    # a tv show keeps the tv default
    assert _ask(client, "show", TV_NEW).get_json()["asked"] is True
    assert _filed(db, TV_NEW)["quality_profile_id"] == ids["tv"]


def test_the_dialog_starts_on_the_anime_librarys_default(world):
    client, _db, as_member, ids = world
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    anime = client.get("/api/video/requests/options?kind=anime").get_json()
    assert anime["kind"] == "show" and _default_pick(anime) == [ids["anime"]]
    by_title = client.get("/api/video/requests/options?kind=show&tmdb_id=%d" % ANIME_NEW).get_json()
    assert _default_pick(by_title) == [ids["anime"]]
    tv = client.get("/api/video/requests/options?kind=show&tmdb_id=%d" % TV_NEW).get_json()
    assert _default_pick(tv) == [ids["tv"]]


def test_the_members_own_anime_default_still_wins(world):
    client, db, as_member, ids = world
    as_member(**{"anime.get": "ask", "anime.quality": [ids["anime"], ids["spare"]],
                 "anime.quality_default": ids["spare"]})
    assert _ask(client, "show", ANIME_NEW).get_json()["asked"] is True
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == ids["spare"]


def test_an_anime_library_with_no_default_falls_back_to_the_tv_one(world):
    client, db, as_member, ids = world
    libraries.update_library(db, _lib(db, "anime")["id"], {"quality_profile_id": 0})
    narrowed = [ids["tv"], ids["anime"]]
    as_member(**{"anime.get": "ask", "anime.quality": narrowed})
    assert _ask(client, "show", ANIME_NEW).get_json()["asked"] is True
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == ids["tv"]


def test_an_anime_ask_on_a_4k_profile_takes_anime_4ks_default(world):
    client, db, as_member, ids = world
    db.set_setting("anime_4k_path", ANIME_4K)
    db.set_setting("anime_4k_enabled", "1")
    uhd = _profile(db, "TV 4K", library="4k")
    anime_uhd = _profile(db, "Anime 4K")
    libraries.update_library(db, _lib(db, "anime4k")["id"], {"quality_profile_id": anime_uhd})
    qp.set_kind_default(db, "show", uhd)        # tv's default files into 4K
    as_member(**{"anime.get": "ask", "anime.quality": [uhd, ids["anime"], anime_uhd]})
    assert _ask(client, "show", ANIME_NEW).get_json()["asked"] is True
    assert _filed(db, ANIME_NEW)["quality_profile_id"] == anime_uhd


def test_with_no_anime_folder_an_anime_show_asks_like_tv(no_anime):
    client, db, as_member, ids = no_anime
    narrowed = [ids["tv"], ids["anime"]]
    as_member(**{"tv.get": "ask", "tv.quality": narrowed, "anime.quality": narrowed})
    opts = client.get("/api/video/requests/options?kind=anime").get_json()
    assert "anime" not in opts["modes"] and "kind" not in opts
    assert _ask(client, "show", FRIEREN).get_json()["asked"] is True
    assert _filed(db, FRIEREN)["quality_profile_id"] == ids["tv"]


# ---- R-D7: seerr's clients send anime's default for an anime series ---------

@pytest.fixture(params=["plex", "jellyfin"])
def seerr(request, tmp_path, monkeypatch):
    """the seerr compatible api over the same household, per server. yields
    (client, harness, put(pid, **perms), profile ids)."""
    import api.seerr_compat as sc
    from core.seerr_compat.service import legacy_context
    from tests.test_seerr_compat import PROFILES, FakeConfig, Harness
    db, ids = build(tmp_path, monkeypatch, request.param)
    h = Harness(tmp_path)
    h.db = db
    h.svc._db = lambda: db
    h.svc._server = lambda: request.param
    h.svc._quality_profiles = lambda: qp.quality_options(db)
    h.svc._anime_shows = lambda tmdb_ids, ask_tmdb: {ANIME_NEW, FRIEREN} & set(tmdb_ids)
    monkeypatch.setattr(store, "anime_rows_live", lambda db=None: True)
    table = {}
    h.svc._perms_for = lambda p: table.get(p.get("id")) or legacy_context(p)
    cfg = FakeConfig()
    monkeypatch.setattr(sc, "config_manager", cfg)
    monkeypatch.setattr(sc, "_service", h.svc)
    from api import auth
    monkeypatch.setattr(auth, "_should_persist_usage", lambda *a, **k: False)
    app = Flask(__name__)
    app.soulsync = {"config_manager": cfg}
    app.register_blueprint(sc.create_blueprint())

    def put(pid, **changes):
        monkeypatch.setitem(PROFILES, pid, {"id": pid, "name": "p%d" % pid, "is_admin": False,
                                            "allowed_sides": "both", "can_download": True})
        table[pid] = member_ctx(profile_id=pid, **changes)
        h.svc._ctx_cache.clear()
        return pid
    return app.test_client(), h, put, ids


def _sonarr(client, pid, server_id=None):
    from tests.test_seerr_compat import BASE, KEY
    path = BASE + "/service/sonarr" + ("" if server_id is None else "/%d" % server_id)
    return client.get(path, headers=KEY(pid)).get_json()


def test_sonarr_names_anime_s_default_for_an_anime_series(seerr):
    client, _h, put, ids = seerr
    pid = put(61, **{"tv.get": "ask", "anime.get": "ask"})
    srv = _sonarr(client, pid)[0]
    assert srv["activeAnimeProfileId"] == ids["anime"]
    one = _sonarr(client, pid, 0)
    assert one["server"]["activeAnimeProfileId"] == ids["anime"]
    assert ids["anime"] in [p["id"] for p in one["profiles"]]
    # the member's own anime default wins over the library's
    pid = put(62, **{"anime.get": "ask", "anime.quality_default": ids["spare"]})
    assert _sonarr(client, pid)[0]["activeAnimeProfileId"] == ids["spare"]


def test_sonarr_lists_an_anime_profile_tv_cant_pick(seerr):
    client, _h, put, ids = seerr
    pid = put(63, **{"tv.quality": [ids["tv"]], "anime.quality": [ids["anime"]]})
    one = _sonarr(client, pid, 0)
    assert one["server"]["activeProfileId"] == ids["tv"]
    assert one["server"]["activeAnimeProfileId"] == ids["anime"]
    assert [p["id"] for p in one["profiles"]] == [ids["tv"], ids["anime"]]


def test_sonarr_leaves_anime_empty_for_a_profile_that_cant_ask_for_it(seerr, monkeypatch):
    client, _h, put, _ids = seerr
    pid = put(64, **{"anime.access": False})
    assert _sonarr(client, pid)[0]["activeAnimeProfileId"] is None
    # no anime rows (no anime folder): empty too, so a client sends tv's
    pid = put(65)
    monkeypatch.setattr(store, "anime_rows_live", lambda db=None: False)
    assert _sonarr(client, pid)[0]["activeAnimeProfileId"] is None


def test_a_seerr_anime_ask_takes_the_anime_librarys_default(seerr):
    from tests.test_seerr_compat import BASE, KEY
    client, h, put, ids = seerr
    narrowed = [ids["tv"], ids["anime"]]
    pid = put(66, **{"tv.get": "ask", "anime.get": "ask", "tv.quality": narrowed, "anime.quality": narrowed})
    r = client.post(BASE + "/request", json={"mediaType": "tv", "mediaId": ANIME_NEW, "seasons": [1]},
                    headers=KEY(pid))
    assert r.status_code == 201, r.get_json()
    assert h.db.list_video_requests(profile_id=pid)[0]["quality_profile_id"] == ids["anime"]


# ---- R-D4: anime gets its own approval setting, reading tv's until set ------

class _Config:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        node = self.data
        for k in key.split("."):
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node

    def set(self, key, value):
        node = self.data
        keys = key.split(".")
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = value


def test_anime_reads_tvs_approval_setting_until_its_own_is_saved():
    from core.requests import acquisition
    cfg = _Config()
    assert acquisition.modes(cfg)["anime"] == "auto"
    cfg.set("requests.acquisition.tv", "manual")
    assert acquisition.modes(cfg)["anime"] == "manual"
    assert acquisition.set_modes({"anime": "auto"}, cfg)["anime"] == "auto"
    assert acquisition.modes(cfg)["tv"] == "manual"
    assert acquisition.resolve("anime", None, cfg) == "auto"
    assert [acquisition.video_kind(k, anime=True) for k in ("movie", "show", "episode", "youtube")] == \
        ["movie", "anime", "anime", None]


@pytest.fixture()
def modes_cfg(monkeypatch):
    from core.requests import acquisition
    cfg = _Config()
    monkeypatch.setattr(acquisition, "_config", lambda config=None: config if config is not None else cfg)
    return cfg


def _episode_ask(db, tmdb, title, ep):
    rid, _ = db.add_video_request(profile_id=5, requester_name="Maya", kind="episode", tmdb_id=tmdb,
                                  title="%s S01E%02d" % (title, ep), season_number=1, episode_number=ep)
    return rid


def _approve(client, rid):
    out = client.post("/api/video/requests/%d/approve" % rid).get_json()
    assert out["success"], out
    return out["acquisition"]


def test_an_anime_approval_follows_animes_own_setting(world, modes_cfg):
    client, db, _as_member, _ids = world
    modes_cfg.set("requests.acquisition.tv", "manual")
    # nothing saved for anime: it holds like tv
    assert _approve(client, _episode_ask(db, FRIEREN, "Frieren", 3)) == "manual"
    modes_cfg.set("requests.acquisition.anime", "auto")
    assert _approve(client, _episode_ask(db, FRIEREN, "Frieren", 4)) == "auto"
    assert _approve(client, _episode_ask(db, SEVERANCE, "Severance", 3)) == "manual"


def test_with_no_anime_folder_every_show_follows_tv(no_anime, modes_cfg):
    client, db, _as_member, _ids = no_anime
    modes_cfg.set("requests.acquisition.tv", "manual")
    modes_cfg.set("requests.acquisition.anime", "auto")
    assert _approve(client, _episode_ask(db, FRIEREN, "Frieren", 3)) == "manual"


# ---- R-D2 / R-D5 / R-D6: requests tell anime apart, server side -------------

def test_kind_anime_files_a_show_or_its_episode(world):
    client, db, as_member, _ids = world
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    out = _ask(client, "anime", ANIME_NEW).get_json()
    assert out["asked"] is True
    assert _filed(db, ANIME_NEW)["kind"] == "show"
    assert _ask(client, "anime", FRIEREN, season=1, episode=2).get_json()["asked"] is True
    assert _filed(db, FRIEREN)["kind"] == "episode"


def test_kind_anime_is_refused_for_a_tv_show(world):
    client, db, as_member, _ids = world
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    r = _ask(client, "anime", TV_NEW)
    assert r.status_code == 400 and "TV, not anime" in r.get_json()["error"]
    assert not [x for x in db.list_video_requests(profile_id=2) if int(x["tmdb_id"]) == TV_NEW]


def test_with_no_anime_folder_kind_anime_is_refused(no_anime):
    client, _db, as_member, _ids = no_anime
    as_member(**{"tv.get": "ask"})
    r = _ask(client, "anime", FRIEREN)
    assert r.status_code == 400 and "no anime library" in r.get_json()["error"]


def _asks(client, as_member):
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    for kind, tmdb, extra in (("show", ANIME_NEW, {}), ("episode", FRIEREN, {"season": 1, "episode": 2}),
                              ("show", TV_NEW, {})):
        assert _ask(client, kind, tmdb, **extra).get_json()["asked"] is True


def test_request_rows_and_counts_mark_anime(world):
    client, _db, as_member, _ids = world
    _asks(client, as_member)
    rows = client.get("/api/video/requests").get_json()["requests"]
    assert {int(r["tmdb_id"]): r["anime"] for r in rows} == {ANIME_NEW: True, FRIEREN: True, TV_NEW: False}
    counts = client.get("/api/video/requests/counts").get_json()
    assert counts["pending"] == 3 and counts["anime"] == 2


def test_with_no_anime_folder_nothing_is_marked_anime(no_anime):
    client, _db, as_member, _ids = no_anime
    as_member(**{"tv.get": "ask"})
    for kind, tmdb, extra in (("episode", FRIEREN, {"season": 1, "episode": 2}), ("show", TV_NEW, {})):
        assert _ask(client, kind, tmdb, **extra).get_json()["asked"] is True
    rows = client.get("/api/video/requests").get_json()["requests"]
    assert [r["anime"] for r in rows] == [False, False]
    counts = client.get("/api/video/requests/counts").get_json()
    assert counts["pending"] == 2 and "anime" not in counts


def _show_id(db, tmdb):
    conn = db._get_connection()
    try:
        return conn.execute("SELECT id FROM shows WHERE tmdb_id=?", (tmdb,)).fetchone()[0]
    finally:
        conn.close()


@pytest.fixture()
def tmdb_engine(monkeypatch):
    import core.video.enrichment.engine as eng

    class _Eng:
        def tmdb_detail(self, kind, tmdb_id):
            return {"kind": kind, "tmdb_id": tmdb_id, "title": "Show %d" % tmdb_id, "content_rating": "TV-14"}

    monkeypatch.setattr(eng, "get_video_enrichment_engine", lambda: _Eng())


def test_show_payloads_carry_the_anime_mark_when_it_changes_the_button(world, tmdb_engine):
    client, db, as_member, _ids = world
    # tv and anime get differently: the page needs the mark to draw Request
    as_member(**{"tv.get": "none", "anime.get": "ask"})
    assert client.get("/api/video/detail/show/%d" % _show_id(db, FRIEREN)).get_json()["is_anime"] is True
    assert client.get("/api/video/detail/show/%d" % _show_id(db, SEVERANCE)).get_json()["is_anime"] is False
    assert client.get("/api/video/tmdb/show/%d" % ANIME_NEW).get_json()["is_anime"] is True
    assert client.get("/api/video/tmdb/show/%d" % TV_NEW).get_json()["is_anime"] is False


def test_no_mark_and_no_lookup_when_tv_and_anime_agree(world, tmdb_engine, monkeypatch):
    client, db, as_member, _ids = world
    asked = []
    real = db.anime_side_refs
    monkeypatch.setattr(db, "anime_side_refs", lambda **kw: asked.append(kw) or real(**kw))
    as_member(**{"tv.get": "ask", "anime.get": "ask"})
    assert "is_anime" not in client.get("/api/video/detail/show/%d" % _show_id(db, FRIEREN)).get_json()
    assert "is_anime" not in client.get("/api/video/tmdb/show/%d" % ANIME_NEW).get_json()
    assert asked == []
    # the dialog asks by title, and the server says it placed it on anime
    opts = client.get("/api/video/requests/options?kind=show&tmdb_id=%d" % ANIME_NEW).get_json()
    assert opts["anime"] is True and opts["kind"] == "show"
    assert client.get("/api/video/requests/options?kind=show&tmdb_id=%d" % TV_NEW).get_json()["anime"] is False


def test_with_no_anime_folder_no_show_is_marked(no_anime, tmdb_engine):
    client, db, as_member, _ids = no_anime
    as_member(**{"tv.get": "none", "anime.get": "ask"})
    assert "is_anime" not in client.get("/api/video/detail/show/%d" % _show_id(db, FRIEREN)).get_json()
    assert "is_anime" not in client.get("/api/video/tmdb/show/%d" % FRIEREN).get_json()
    assert client.get("/api/video/requests/options?kind=show&tmdb_id=%d" % FRIEREN).get_json()["anime"] is False


# ---- R-D6 / R16: the pick queue labels anime --------------------------------

def _held_queue(client, db, modes_cfg):
    modes_cfg.set("requests.acquisition.tv", "manual")
    for tmdb, title in ((FRIEREN, "Frieren"), (SEVERANCE, "Severance")):
        assert _approve(client, _episode_ask(db, tmdb, title, 3)) == "manual"
    titles = client.get("/api/video/requests/awaiting").get_json()["titles"]
    return {int(t["tmdb_id"]): t["anime"] for t in titles}


def test_the_pick_queue_marks_anime_titles(world, modes_cfg):
    client, db, _as_member, _ids = world
    assert _held_queue(client, db, modes_cfg) == {FRIEREN: True, SEVERANCE: False}


def test_with_no_anime_folder_the_pick_queue_marks_nothing(no_anime, modes_cfg):
    client, db, _as_member, _ids = no_anime
    assert _held_queue(client, db, modes_cfg) == {FRIEREN: False, SEVERANCE: False}
