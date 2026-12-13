"""Tests for Games integration with SoulSync profiles, permissions, age ratings,
Customize SoulSync, and onboarding."""

from __future__ import annotations

from flask import Flask, g

from api.games import create_games_blueprint
from core import content_filter as cf
from core import permissions as P
from core import ui_features as uf
from core.games.igdb import _parse_game
from core.games.service import GamesLibrary
from core.onboarding import checklist, environment


def test_games_permissions_in_catalogue_and_follow_movies_rating():
    assert "games" in P.CATEGORY_IDS
    for pid in (
        "games.access",
        "games.play",
        "games.watch",
        "games.handoff",
        "games.coop",
        "games.max_rating",
        "games.dashboard",
        "games.library",
        "games.wishlist",
        "games.watchlist",
        "games.downloads",
        "admin.games_tools",
    ):
        assert pid in P.CATALOGUE

    kids = P.BUILTIN_TEMPLATES[2]["perms"]
    eff = P.effective(None, kids, {}, {"id": 5, "is_admin": False})
    assert eff["movies.max_rating"] == "PG"
    assert eff["games.max_rating"] == "PG"

    # Admin can override games.max_rating independently of movies
    eff_custom = P.effective(None, kids, {"games.max_rating": "G"}, {"id": 5, "is_admin": False})
    assert eff_custom["games.max_rating"] == "G"

    payload = P.catalogue_payload()
    rows = {r["id"]: r for r in payload["rows"]}
    assert rows["games.max_rating"]["value_labels"]["PG"] == "E10+"
    assert rows["games.max_rating"]["value_labels"]["PG-13"] == "T"
    assert rows["games.max_rating"]["value_labels"]["R"] == "M"


def test_esrb_and_pegi_ratings_in_content_filter():
    assert cf.title_allowed("E", cf.cap_age("G")) is True
    assert cf.title_allowed("E10+", cf.cap_age("G")) is False
    assert cf.title_allowed("E10+", cf.cap_age("PG")) is True
    assert cf.title_allowed("T", cf.cap_age("PG")) is False
    assert cf.title_allowed("T", cf.cap_age("PG-13")) is True
    assert cf.title_allowed("M", cf.cap_age("PG-13")) is False
    assert cf.title_allowed("M", cf.cap_age("R")) is True
    assert cf.title_allowed("AO", cf.cap_age("R")) is False
    assert cf.title_allowed("PEGI 7", cf.cap_age("G")) is True
    assert cf.title_allowed("PEGI 12", cf.cap_age("PG-13")) is True
    assert cf.title_allowed("PEGI 18", cf.cap_age("R")) is False
    assert cf.title_allowed(None, cf.cap_age("PG")) is False
    assert cf.title_allowed(None, None) is True


def test_igdb_parses_esrb_and_pegi_age_ratings():
    parsed_esrb = _parse_game({
        "id": 1,
        "name": "Super Mario World",
        "age_ratings": [{"category": 2, "rating": 1}, {"category": 1, "rating": 8}],
    })
    assert parsed_esrb["age_rating"] == "E"

    parsed_pegi = _parse_game({
        "id": 2,
        "name": "Metal Gear Solid",
        "age_ratings": [{"category": 2, "rating": 5}],
    })
    assert parsed_pegi["age_rating"] == "PEGI 18"


def _make_games_app(tmp_path, monkeypatch):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    lib.settings.update({
        "igdb_client_id": "cid",
        "igdb_client_secret": "csec",
        "screenscraper_user": "u",
        "screenscraper_password": "p",
    })
    sid = lib.db.upsert_system("snes", "Super Nintendo")
    lib.db.replace_system_catalog(
        sid,
        [
            {"name": "Kirby Super Star (USA)", "region": "USA", "roms": [{"name": "kirby.sfc", "size": 10, "sha1": "a" * 40}]},
            {"name": "Mortal Kombat II (USA)", "region": "USA", "roms": [{"name": "mk2.sfc", "size": 10, "sha1": "b" * 40}]},
            {"name": "Unrated Homebrew (USA)", "region": "USA", "roms": [{"name": "hb.sfc", "size": 10, "sha1": "c" * 40}]},
        ],
    )
    games = {g_row["name"]: g_row["id"] for g_row in lib.db.list_games(sid)}
    lib.db.upsert_metadata(games["Kirby Super Star (USA)"], {"age_rating": "E", "enrichment_state": "enriched"})
    lib.db.upsert_metadata(games["Mortal Kombat II (USA)"], {"age_rating": "M", "enrichment_state": "enriched"})

    import api.games as games_api_pkg

    monkeypatch.setattr(games_api_pkg, "get_games_library", lambda: lib)

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")
    return app, lib, games


def test_games_api_enforces_games_access_and_max_rating(tmp_path, monkeypatch):
    app, _lib, games = _make_games_app(tmp_path, monkeypatch)
    state = {"is_admin": False, "perms": None}

    @app.before_request
    def _inject_profile():
        g.profile_id = 7
        g.is_admin = state["is_admin"]
        if state["perms"] is not None:
            g.perms = state["perms"]

    client = app.test_client()

    # 1. games.access = False blocks library, detail, search, dashboard, session start
    state["perms"] = {"games.access": False, "games.max_rating": "any"}
    assert client.get("/api/games/library").status_code == 403
    assert client.get(f"/api/games/library/{games['Kirby Super Star (USA)']}").status_code == 403
    assert client.get("/api/games/search?q=Kirby").status_code == 403
    assert client.get("/api/games/dashboard").status_code == 403
    assert client.post("/api/games/sessions/start", json={"game_id": games["Kirby Super Star (USA)"]}).status_code == 403

    # 2. Kids cap (PG / E10+): only E-rated Kirby visible; M-rated MK2 and unrated hidden
    state["perms"] = {"games.access": True, "games.max_rating": "PG"}
    lib_res = client.get("/api/games/library").get_json()
    assert [it["name"] for it in lib_res["items"]] == ["Kirby Super Star (USA)"]
    assert lib_res["total"] == 1
    assert client.get(f"/api/games/library/{games['Kirby Super Star (USA)']}").status_code == 200
    assert client.get(f"/api/games/library/{games['Mortal Kombat II (USA)']}").status_code == 404
    assert client.get(f"/api/games/library/{games['Unrated Homebrew (USA)']}").status_code == 404
    search_res = client.get("/api/games/search?q=Mortal").get_json()
    assert search_res["results"] == []
    start_res = client.post("/api/games/sessions/start", json={"game_id": games["Mortal Kombat II (USA)"]})
    assert start_res.status_code == 403
    assert start_res.get_json()["code"] == "rating_restricted"

    # 3. Admin bypasses rating cap and sees all 3 games including unrated
    state["is_admin"] = True
    admin_res = client.get("/api/games/library").get_json()
    assert admin_res["total"] == 3

    # 4. Enrichment workers endpoint reports only IGDB & ScreenScraper and toggles pause/resume
    workers = client.get("/api/games/enrichment/status-all").get_json()["services"]
    assert set(workers) == {"igdb", "screenscraper"}
    assert workers["igdb"]["enabled"] is True and workers["igdb"]["paused"] is False
    paused = client.post("/api/games/enrichment/igdb/pause").get_json()["services"]
    assert paused["igdb"]["paused"] is True
    resumed = client.post("/api/games/enrichment/igdb/resume").get_json()["services"]
    assert resumed["igdb"]["paused"] is False


def test_games_is_last_in_ui_features_more_and_onboarding_checklist():
    more_ids = [f["id"] for f in uf.FEATURES if f["group"] == "more"]
    assert more_ids[-1] == "games"

    env_docker = environment.default_folders(True)
    env_bare = environment.default_folders(False)
    assert env_docker["games"] == "/media/games"
    assert env_bare["games"] == "./games"

    cfg = {"setup.purposes": ["music", "games"]}
    built = checklist.build(cfg.get, profile_count=1, games_ready=False)
    ids = [it["id"] for it in built["items"]]
    assert ids[-1] == "games"
    games_item = built["items"][-1]
    assert games_item["done"] is False

    built_ready = checklist.build(cfg.get, profile_count=1, games_ready=True)
    assert built_ready["items"][-1]["done"] is True

    # Without 'games' in purposes, checklist doesn't show it
    built_music = checklist.build({"setup.purposes": ["music"]}.get, profile_count=1, games_ready=False)
    assert "games" not in [it["id"] for it in built_music["items"]]
