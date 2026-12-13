"""Tests for Games automations parity (wishlist cleanup, blocks, engine side) and Company/Studio pages."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from flask import Flask

from api.games import create_games_blueprint
from core.automation import access as auto_access
from core.automation import blocks as auto_blocks
from core.automation.handlers.games_automation import auto_games_clean_wishlist
from core.automation_engine import SYSTEM_AUTOMATIONS, AutomationEngine
from core.games.service import GamesLibrary


_SNES_DAT = """<?xml version="1.0"?>
<datafile>
  <header><name>Nintendo - Super Nintendo Entertainment System</name></header>
  <game name="Chrono Trigger (USA)">
    <rom name="Chrono Trigger (USA).sfc" size="4194304" crc="2d206bf7" md5="a2bc447961e52fd2227baed164f729dc" sha1="de518412257505a614451029384a5469c8429004"/>
  </game>
  <game name="Secret of Mana (USA)">
    <rom name="Secret of Mana (USA).sfc" size="2097152" crc="d0176b24" md5="706311971d2681533f1c839522465831" sha1="12a6c7713f1c719896815a3f113d76d09964f476"/>
  </game>
</datafile>
"""


def _make_library(tmp_path):
    lib = GamesLibrary(database_path=str(tmp_path / "games_library.db"))
    lib.settings.update({
        "library_folder": str(tmp_path / "roms"),
        "bios_folder": str(tmp_path / "bios"),
        "igdb_client_id": "test_cid",
        "igdb_client_secret": "test_secret",
        "screenscraper_user": "test_user",
        "screenscraper_password": "test_pass",
    })
    dat_file = tmp_path / "snes.dat"
    dat_file.write_text(_SNES_DAT, encoding="utf-8")
    lib.ingest_dat(dat_file)
    return lib


def test_games_automation_defaults_and_engine_side():
    games_defaults = [d for d in SYSTEM_AUTOMATIONS if d.get("owned_by") == "games"]
    action_types = {d["action_type"] for d in games_defaults}
    assert {
        "games_process_wishlist",
        "games_clean_wishlist",
        "games_scan_watchlist",
        "games_seeding_sweep",
        "games_backup_saves",
        "games_audit_health",
    }.issubset(action_types)

    assert "games" in AutomationEngine.MASTER_KEYS
    assert AutomationEngine.MASTER_DEFAULTS["games"] is False
    assert "games_backup_saves" in AutomationEngine.PAUSE_EXEMPT_ACTIONS
    assert AutomationEngine.automation_side({"owned_by": "games"}) == "games"
    assert AutomationEngine.automation_side({"action_type": "games_clean_wishlist"}) == "games"
    assert "games" in auto_access.ADMIN_OWNERS


def test_games_automation_blocks_scoped_and_categorized():
    games_blocks = auto_blocks.blocks_for_scope("games")
    music_blocks = auto_blocks.blocks_for_scope("music")
    video_blocks = auto_blocks.blocks_for_scope("video")

    game_actions = {b["type"] for b in games_blocks["actions"]}
    assert {
        "games_process_wishlist",
        "games_clean_wishlist",
        "games_scan_watchlist",
        "games_seeding_sweep",
        "games_backup_saves",
        "games_audit_health",
    }.issubset(game_actions)

    for bucket in ("triggers", "actions", "notifications"):
        for b in games_blocks[bucket]:
            assert b["category"] != "Other", f"{b['type']} fell into Other category"

    assert "games_process_wishlist" not in {b["type"] for b in music_blocks["actions"]}
    assert "games_process_wishlist" not in {b["type"] for b in video_blocks["actions"]}


def test_cleanup_wishlist_removes_fulfilled_and_keeps_wanted(tmp_path):
    lib = _make_library(tmp_path)
    games = lib.library_page(system="snes")["items"]
    g1, g2 = games[0]["id"], games[1]["id"]

    w1 = lib.add_wishlist_item(g1)
    w2 = lib.add_wishlist_item(g2)
    lib.db.update_wishlist_item(w1["id"], {"status": "fulfilled"})
    lib.db.update_wishlist_item(w2["id"], {"status": "not_found", "last_searched_at": "2020-01-01T00:00:00Z"})

    # Default run removes fulfilled only, keeping not_found
    res1 = lib.cleanup_wishlist()
    assert res1["removed_owned"] == 1
    assert res1["removed_stale"] == 0
    assert res1["kept"] == 1

    # Opt-in stale cleanup removes old not_found entry
    res2 = lib.cleanup_wishlist(remove_not_found=True, max_not_found_days=30)
    assert res2["removed_stale"] == 1
    assert res2["kept"] == 0


def test_auto_games_clean_wishlist_handler(tmp_path):
    lib = _make_library(tmp_path)
    deps = MagicMock()
    with patch("core.automation.handlers.games_automation._get_library", return_value=lib):
        res = auto_games_clean_wishlist({"_automation_id": 42}, deps)
    assert res["status"] == "completed"
    assert res["removed"] == 0
    assert res["_manages_own_progress"] is True


def test_games_automations_blocks_and_company_routes(tmp_path):
    lib = _make_library(tmp_path)
    games = lib.library_page(system="snes")["items"]
    with lib.db.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO game_metadata (game_id, igdb_id, name, developer, publisher, enrichment_state) "
            "VALUES (?, ?, ?, ?, ?, 'complete')",
            (games[0]["id"], 1234, "Chrono Trigger", "Square", "Square"),
        )
        conn.commit()
    lib.watchlist.add_watch(kind="developer", target="Square")

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")

    fake_igdb_company = {
        "igdb_id": 250,
        "name": "Square",
        "slug": "square",
        "description": "Legendary RPG studio.",
        "founded_year": 1986,
        "logo_url": "https://images.igdb.com/igdb/image/upload/t_logo_med/sq.png",
        "parent": {"igdb_id": 26, "name": "Square Enix", "slug": "square-enix", "logo_url": None},
        "subsidiaries": [{"igdb_id": 251, "name": "Square USA", "slug": "square-usa", "logo_url": None}],
        "websites": [],
        "games": [
            {
                "igdb_id": 1234,
                "name": "Chrono Trigger",
                "summary": "Time-travel classic.",
                "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/ct.jpg",
                "release_date": "1995-03-11",
                "developer": "Square",
                "publisher": "Square",
                "genres": ["RPG"],
                "rating": 95.0,
                "age_rating": "E",
                "coop": False,
                "platforms": [19],
                "company_roles": ["developer", "publisher"],
            }
        ],
    }

    with patch("api.games.get_games_library", return_value=lib):
        with app.test_client() as client:
            blocks_resp = client.get("/api/games/automations/blocks")
            assert blocks_resp.status_code == 200
            blocks_data = blocks_resp.get_json()
            assert any(a["type"] == "games_clean_wishlist" for a in blocks_data["actions"])

            with patch("core.games.igdb.IGDBClient.get_company", return_value=fake_igdb_company):
                comp_resp = client.get("/api/games/company/Square")
            assert comp_resp.status_code == 200
            comp = comp_resp.get_json()
            assert comp["company"]["name"] == "Square"
            assert comp["company"]["parent"]["name"] == "Square Enix"
            assert comp["company"]["subsidiaries"][0]["name"] == "Square USA"
            assert comp["watchlist"]["developer_watched"] is True
            assert comp["watchlist"]["publisher_watched"] is False
            assert comp["stats"]["total_games"] == 1
            assert comp["games"][0]["catalog_game_id"] == games[0]["id"]
