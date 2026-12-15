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


def test_watchlist_global_and_per_item_scan_controls(tmp_path):
    lib = _make_library(tmp_path)
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")

    # Add a prototype + translation + second region copy into SNES catalog
    sys_id = lib.db.system_id_for_code("snes")
    with lib.db.connect() as conn:
        for title, region in [
            ("Chrono Trigger (Europe)", "Europe"),
            ("Chrono Trigger (Japan) [T+Eng]", "Japan"),
            ("Chrono Trigger (USA) (Proto)", "USA"),
        ]:
            cur = conn.execute(
                "INSERT INTO games (system_id, name, region) VALUES (?, ?, ?)",
                (sys_id, title, region),
            )
            conn.execute(
                "INSERT INTO game_metadata (game_id, name, developer, publisher, rating, enrichment_state) "
                "VALUES (?, ?, 'Square', 'Square', 92.0, 'complete')",
                (cur.lastrowid, title),
            )
        ct_row = conn.execute(
            "SELECT id FROM games WHERE name = 'Chrono Trigger (USA)'"
        ).fetchone()
        assert ct_row is not None
        conn.execute(
            "INSERT OR REPLACE INTO game_metadata "
            "(game_id, name, developer, publisher, rating, enrichment_state) "
            "VALUES (?, 'Chrono Trigger (USA)', 'Square', 'Square', 95.0, 'complete')",
            (int(ct_row["id"]),),
        )
        conn.commit()

    with patch("api.games.get_games_library", return_value=lib):
        with app.test_client() as client:
            # 1. Global defaults: retail only, 1G1R
            cfg_resp = client.get("/api/games/watchlist/config")
            assert cfg_resp.status_code == 200
            cfg = cfg_resp.get_json()
            assert cfg["include_retail"] is True
            assert cfg["include_translations"] is False
            assert cfg["edition_preference"] == "one_1g1r"

            # 2. Validation rejects saving with zero release types enabled
            bad_resp = client.put(
                "/api/games/watchlist/config",
                json={"include_retail": False},
            )
            assert bad_resp.status_code == 400

            # 3. Add a developer watch with custom per-item rules (retail + translations + all regions)
            add_resp = client.post(
                "/api/games/watchlist",
                json={"kind": "developer", "target": "Square"},
            )
            assert add_resp.status_code == 201
            watch_id = add_resp.get_json()["item"]["id"]

            patch_resp = client.patch(
                f"/api/games/watchlist/{watch_id}",
                json={
                    "config": {
                        "include_retail": True,
                        "include_translations": True,
                        "include_prototypes": False,
                        "edition_preference": "all_regions",
                        "exclude_terms": "Europe",
                        "scan_igdb_catalog": False,
                        "auto_wishlist": False,
                    }
                },
            )
            assert patch_resp.status_code == 200
            patched = patch_resp.get_json()["item"]
            assert patched["has_custom_config"] is True

            # Scan just this watch: Chrono Trigger (USA) + [T+Eng] match; Europe excluded; Proto excluded
            scan_resp = client.post(f"/api/games/watchlist/{watch_id}/scan", json={})
            assert scan_resp.status_code == 200
            scan_data = scan_resp.get_json()
            assert scan_data["watches_checked"] == 1
            assert scan_data["matches_found"] == 2
            assert scan_data["wishlisted_new"] == 0  # auto_wishlist=False

            # 4. Global Override ignores per-item config -> 1G1R retail only = 1 match
            ov_resp = client.put(
                "/api/games/watchlist/config",
                json={
                    "global_override_enabled": True,
                    "include_retail": True,
                    "include_translations": False,
                    "edition_preference": "one_1g1r",
                    "scan_igdb_catalog": False,
                    "auto_wishlist": False,
                },
            )
            assert ov_resp.status_code == 200
            assert ov_resp.get_json()["custom_watch_count"] == 1

            scan2 = client.post(f"/api/games/watchlist/{watch_id}/scan", json={}).get_json()
            assert scan2["matches_found"] == 1

            # 5. Reset custom watches clears per-item config_json
            reset_resp = client.post("/api/games/watchlist/config/reset", json={})
            assert reset_resp.status_code == 200
            assert reset_resp.get_json()["reset_count"] == 1
            assert reset_resp.get_json()["global_config"]["custom_watch_count"] == 0


def test_wishlist_title_does_not_pollute_library_or_dashboard(tmp_path):
    """Adding an unowned IGDB game to Wishlist must NEVER make it appear in Library."""
    lib = GamesLibrary(str(tmp_path / "games_library.db"))
    res = lib.wishlist_title(
        name="Grand Theft Auto: San Andreas",
        system="ps2",
        igdb_id=732,
        cover_url="https://images.igdb.com/igdb/image/upload/t_cover_big/co1234.jpg",
    )
    assert res["mode"] == "wishlist"
    assert res["item"]["game_name"] == "Grand Theft Auto: San Andreas"
    assert res["item"]["cover_url"] == "https://images.igdb.com/igdb/image/upload/t_cover_big/co1234.jpg"

    # Must NOT appear in Library (all, owned, or missing) or inflate Dashboard stats
    assert lib.library_page(owned=None)["total"] == 0
    assert lib.library_page(owned=True)["total"] == 0
    assert lib.library_page(owned=False)["total"] == 0
    dash = lib.dashboard()
    assert dash["totals"]["games"] == 0
    assert dash["totals"]["owned_games"] == 0
    assert dash["systems"] == []
    assert dash["wishlist"]["total"] == 1


def test_games_import_folder_setting_and_default_scan_fallback(tmp_path):
    """Configured import_folder persists in setup.folders and is used by /import/scan when folder is omitted."""
    lib = _make_library(tmp_path)
    drop_dir = tmp_path / "rom_drop"
    drop_dir.mkdir()
    lib.settings.update({"import_folder": str(drop_dir)})
    assert lib.settings.import_folder == str(drop_dir)
    assert lib.settings.folders()["import_folder"] == str(drop_dir)

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")

    with patch("api.games.get_games_library", return_value=lib):
        with app.test_client() as client:
            setup = client.get("/api/games/setup").get_json()
            assert setup["folders"]["import_folder"] == str(drop_dir)

            # Scanning without an explicit folder falls back to configured import_folder
            scan_resp = client.post("/api/games/import/scan", json={"system": "snes"})
            assert scan_resp.status_code == 200
            assert scan_resp.get_json()["counts"]["total"] == 0


def test_clrmamepro_dat_auto_sync_on_import_preserves_wishlist(tmp_path):
    """Scanning an un-ingested system auto-fetches its ClrMamePro DAT and preserves wishlist rows."""
    import hashlib
    import zlib

    rom_bytes = b"CHRONO_TRIGGER_ROM_DATA" * 16
    crc = f"{zlib.crc32(rom_bytes) & 0xFFFFFFFF:08X}"
    md5 = hashlib.md5(rom_bytes).hexdigest().upper()
    sha1 = hashlib.sha1(rom_bytes).hexdigest().upper()

    cmp_dat = f'''clrmamepro (
\tname "Nintendo - Super Nintendo Entertainment System"
\tdescription "Nintendo - Super Nintendo Entertainment System"
)

game (
\tname "Chrono Trigger (USA)"
\tcomment "RPG classic"
\trom ( name "Chrono Trigger (USA).sfc" size {len(rom_bytes)} crc {crc} md5 {md5} sha1 {sha1} )
)
'''

    class _FakeResp:
        status_code = 200
        text = cmp_dat

    class _FakeHttp:
        def __init__(self):
            self.urls: list[str] = []

        def get(self, url, timeout=25.0):
            self.urls.append(url)
            return _FakeResp()

    fake_http = _FakeHttp()
    lib = GamesLibrary(str(tmp_path / "games_library.db"), http=fake_http)
    dat_dir = tmp_path / "dats"
    drop_dir = tmp_path / "import_drop"
    drop_dir.mkdir()
    (drop_dir / "chrono.sfc").write_bytes(rom_bytes)
    lib.settings.update({"dat_folder": str(dat_dir), "import_folder": str(drop_dir)})

    # Pre-existing wishlist stub must survive DAT sync
    wish = lib.wishlist_title(name="Chrono Trigger (USA)", system="snes", igdb_id=1234)
    assert wish["item"]["game_name"] == "Chrono Trigger (USA)"

    # Preview scan auto-fetches & ingests SNES DAT without any manual setup
    preview = lib.preview_import(drop_dir, "snes")
    assert len(fake_http.urls) == 1
    assert "Nintendo%20-%20Super%20Nintendo%20Entertainment%20System.dat" in fake_http.urls[0]
    assert preview["counts"]["verified"] == 1
    assert preview["items"][0]["game_name"] == "Chrono Trigger (USA)"
    assert lib.db.wishlist_counts()["total"] == 1


def test_get_modal_direct_grab_tracks_download_verifies_and_files(tmp_path):
    """Get Modal -> Choose release -> Grab creates a game_downloads row, verifies against DAT, and files."""
    import hashlib
    import zlib

    from core.games import download_monitor
    from core.games.search import GameSearchCandidate

    rom_bytes = b"GET_MODAL_VERIFIED_ROM" * 16
    crc = f"{zlib.crc32(rom_bytes) & 0xFFFFFFFF:08X}"
    md5 = hashlib.md5(rom_bytes).hexdigest().upper()
    sha1 = hashlib.sha1(rom_bytes).hexdigest().upper()

    cmp_dat = f'''clrmamepro (
\tname "Nintendo - Super Nintendo Entertainment System"
)

game (
\tname "Super Metroid (USA)"
\trom ( name "Super Metroid (USA).sfc" size {len(rom_bytes)} crc {crc} md5 {md5} sha1 {sha1} )
)
'''

    class _FakeResp:
        status_code = 200
        text = cmp_dat

    class _FakeHttp:
        def get(self, url, timeout=25.0):
            return _FakeResp()

    lib = GamesLibrary(str(tmp_path / "games_library.db"), http=_FakeHttp())
    lib_dir = tmp_path / "library"
    dat_dir = tmp_path / "dats"
    dl_dir = tmp_path / "downloaded"
    lib_dir.mkdir()
    dl_dir.mkdir()
    downloaded_file = dl_dir / "Super Metroid (USA).sfc"
    downloaded_file.write_bytes(rom_bytes)

    lib.settings.update({
        "igdb_client_id": "cid",
        "igdb_client_secret": "csec",
        "screenscraper_user": "user",
        "screenscraper_password": "pw",
        "library_folder": str(lib_dir),
        "dat_folder": str(dat_dir),
    })

    # 1. Monitor _default_tick calls setup_state() cleanly (regression check)
    with patch("api.games.get_games_library", return_value=lib):
        tick = download_monitor._default_tick()
        assert tick["active"] == 0

    # 2. Simulate Get Modal Choose release -> Grab on an IGDB title (game_id=None)
    cand = GameSearchCandidate(
        source="torrent",
        release_title="Super Metroid (USA).sfc",
        ref_key="torrent:super-metroid-1",
        download_url="magnet:?xt=urn:btih:abc123",
        size_bytes=len(rom_bytes),
        accepted=True,
    )
    lib._file_candidate_cache[cand.ref_key] = cand.to_dict()

    with patch(
        "core.games.acquisition.default_torrent_grabber",
        return_value={"ok": True, "client_ref": "hash-abc123", "client_id": "qb"},
    ):
        grab = lib.grab_file_candidate(
            cand.ref_key, system="snes", title="Super Metroid", game_id=None
        )
    assert grab["outcome"] == "grabbed"
    assert grab["download"] is not None
    dl_id = int(grab["download"]["id"])

    # Still NOT in Library before verification
    assert lib.library_page(owned=True)["total"] == 0

    # 3. Verify and file completed download: auto-syncs DAT, matches stub -> DAT game, files ROM
    verdict = lib.acquisition.verify_and_file_download(dl_id, downloaded_file)
    assert verdict["outcome"] == "verified_and_filed"
    assert lib.library_page(owned=True)["total"] == 1
    assert lib.db.get_download(dl_id)["status"] == "completed"





