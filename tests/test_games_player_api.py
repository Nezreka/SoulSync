"""Tests for Desktop /player Games catalog API and profile-scoped saves/continue-playing."""

from __future__ import annotations

import json
from unittest.mock import patch

from flask import Flask, g

from api.games import create_games_blueprint
from core.games.service import GamesLibrary


_SNES_DAT = """<?xml version="1.0"?>
<datafile>
  <header><name>Nintendo - Super Nintendo Entertainment System</name></header>
  <game name="Chrono Trigger (USA)">
    <rom name="Chrono Trigger (USA).sfc" size="4194304" crc="2d206bf7" md5="a2bc447961e52fd2227baed164f729dc" sha1="de518412257505a614451029384a5469c8429004"/>
  </game>
  <game name="Mortal Kombat II (USA)">
    <rom name="Mortal Kombat II (USA).sfc" size="3145728" crc="11111111" md5="22222222222222222222222222222222" sha1="3333333333333333333333333333333333333333"/>
  </game>
  <game name="Secret of Mana (USA)">
    <rom name="Secret of Mana (USA).sfc" size="2097152" crc="d0176b24" md5="706311971d2681533f1c839522465831" sha1="12a6c7713f1c719896815a3f113d76d09964f476"/>
  </game>
</datafile>
"""


def _make_library(tmp_path, *, configured: bool = True):
    lib = GamesLibrary(
        database_path=str(tmp_path / "games_library.db"),
        art_cache_dir=tmp_path / "art",
    )
    if configured:
        lib.settings.update({
            "library_folder": str(tmp_path / "roms"),
            "bios_folder": str(tmp_path / "bios"),
            "saves_folder": str(tmp_path / "saves"),
            "cores_folder": str(tmp_path / "cores"),
            "igdb_client_id": "test_cid",
            "igdb_client_secret": "test_secret",
            "screenscraper_user": "test_user",
            "screenscraper_password": "test_pass",
        })
    dat_file = tmp_path / "snes.dat"
    dat_file.write_text(_SNES_DAT, encoding="utf-8")
    lib.ingest_dat(dat_file)
    return lib


def _mark_owned(lib: GamesLibrary, game_name: str, tmp_path) -> int:
    with lib.db.connect() as conn:
        row = conn.execute(
            "SELECT g.id, r.id AS rom_id, r.name AS rom_name, r.size, r.sha1 "
            "FROM games g JOIN game_roms r ON r.game_id = g.id WHERE g.name = ?",
            (game_name,),
        ).fetchone()
        assert row is not None
        rom_path = tmp_path / "roms" / "snes" / row["rom_name"]
        rom_path.parent.mkdir(parents=True, exist_ok=True)
        rom_path.write_bytes(b"rom-data")
        conn.execute(
            "INSERT INTO game_owned_files (rom_id, path, size, sha1) VALUES (?, ?, ?, ?)",
            (int(row["rom_id"]), str(rom_path), int(row["size"]), row["sha1"]),
        )
        conn.commit()
        return int(row["id"])


def _seed_metadata(
    lib: GamesLibrary,
    game_id: int,
    *,
    genres: list[str],
    release_date: str,
    rating: float,
    age_rating: str,
    coop: bool = False,
    developer: str = "Square",
    cover_url: str | None = None,
):
    with lib.db.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO game_metadata "
            "(game_id, name, genres, release_date, developer, rating, age_rating, "
            "max_players_offline, coop, cover_url, enrichment_state) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'enriched')",
            (
                game_id,
                f"Title {game_id}",
                json.dumps(genres),
                release_date,
                developer,
                rating,
                age_rating,
                2 if coop else 1,
                1 if coop else 0,
                cover_url,
            ),
        )
        conn.commit()


def _make_app(lib: GamesLibrary, *, profile_id: int = 1, is_admin: bool = True, perms: dict | None = None):
    app = Flask(__name__)
    app.secret_key = "test-secret"

    @app.before_request
    def _inject_profile():
        g.profile_id = profile_id
        g.is_admin = is_admin
        g.perms = perms or {}

    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")
    return app


def test_player_catalog_graceful_when_setup_incomplete(tmp_path):
    lib = _make_library(tmp_path, configured=False)
    app = _make_app(lib)
    with patch("api.games.get_games_library", return_value=lib):
        resp = app.test_client().get("/api/games/player/catalog")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ready"] is False
    assert data["games"] == []
    assert data["systems"] == []
    assert data["continue_playing"] == []
    assert data["live_sessions"] == []
    assert isinstance(data["readiness"], dict)
    assert data["readiness"]["owned_games"] == 0


def test_player_catalog_owned_only_profile_isolated_and_path_free(tmp_path):
    lib = _make_library(tmp_path, configured=True)
    chrono_id = _mark_owned(lib, "Chrono Trigger (USA)", tmp_path)
    mk_id = _mark_owned(lib, "Mortal Kombat II (USA)", tmp_path)
    # Secret of Mana stays unowned; add a wishlist stub too
    lib.wishlist_title(name="EarthBound", system="snes", igdb_id=99999)

    _seed_metadata(
        lib,
        chrono_id,
        genres=["Role-playing (RPG)", "Adventure"],
        release_date="1995-03-11",
        rating=95.4,
        age_rating="E10+",
        coop=False,
        developer="Square",
        cover_url="https://images.igdb.com/chrono.jpg",
    )
    _seed_metadata(
        lib,
        mk_id,
        genres=["Fighting"],
        release_date="1993-09-09",
        rating=84.0,
        age_rating="M",
        coop=True,
        developer="Midway",
    )
    # Record a local cached boxart file (sha256 stem)
    key = "a" * 64
    art_file = tmp_path / "art" / f"{key}.jpg"
    art_file.parent.mkdir(parents=True, exist_ok=True)
    art_file.write_bytes(b"jpg")
    with lib.db.connect() as conn:
        conn.execute(
            "INSERT INTO game_art (game_id, kind, source, local_path) VALUES (?, 'boxart', 'igdb', ?)",
            (chrono_id, str(art_file)),
        )
        conn.commit()

    # Profile 1 played Chrono Trigger; Profile 2 played Mortal Kombat II
    lib.saves.write_sram(1, chrono_id, b"sram-p1")
    lib.saves.write_sram(2, mk_id, b"sram-p2")

    app_p1 = _make_app(lib, profile_id=1, is_admin=True)
    with patch("api.games.get_games_library", return_value=lib):
        resp = app_p1.test_client().get("/api/games/player/catalog")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ready"] is True
    assert data["profile_id"] == 1
    assert {g["name"] for g in data["games"]} == {"Chrono Trigger (USA)", "Mortal Kombat II (USA)"}

    chrono = next(g for g in data["games"] if g["id"] == chrono_id)
    assert chrono["genres"] == ["Role-playing (RPG)", "Adventure"]
    assert chrono["year"] == 1995
    assert chrono["boxart_url"] == f"/api/games/art/{key}"
    assert "boxart_path" not in chrono
    assert "backdrop_path" not in chrono
    assert chrono["has_sram"] is True

    mk = next(g for g in data["games"] if g["id"] == mk_id)
    assert mk["coop"] is True
    assert mk["has_sram"] is False

    # Continue playing is strictly profile 1's saves
    assert [c["game_id"] for c in data["continue_playing"]] == [chrono_id]
    assert data["continue_playing"][0]["boxart_url"] == f"/api/games/art/{key}"

    # Profile 2 sees only their own continue_playing and dashboard continue_playing
    app_p2 = _make_app(lib, profile_id=2, is_admin=True)
    with patch("api.games.get_games_library", return_value=lib):
        resp2 = app_p2.test_client().get("/api/games/player/catalog")
        dash2 = app_p2.test_client().get("/api/games/dashboard")
    assert resp2.status_code == 200
    assert [c["game_id"] for c in resp2.get_json()["continue_playing"]] == [mk_id]
    assert dash2.status_code == 200
    assert [c["game_id"] for c in dash2.get_json()["continue_playing"]] == [mk_id]
    blank = dash2.get_json()["continue_playing"][0]
    assert blank["boxart_url"] is None
    assert not {"boxart_path", "snap_path", "cover_url"} & set(blank)

    # no cached boxart: a cached title screen fills the card, and the IGDB
    # cover the record carries beats it
    snap_key = "b" * 64
    snap_file = tmp_path / "art" / f"{snap_key}.png"
    snap_file.write_bytes(b"png")
    with lib.db.connect() as conn:
        conn.execute(
            "INSERT INTO game_art (game_id, kind, source, local_path) VALUES (?, 'title_screen', 'libretro', ?)",
            (mk_id, str(snap_file)),
        )
        conn.commit()
    with patch("api.games.get_games_library", return_value=lib):
        dash3 = app_p2.test_client().get("/api/games/dashboard")
    assert dash3.get_json()["continue_playing"][0]["boxart_url"] == f"/api/games/art/{snap_key}"
    lib.db.upsert_metadata(mk_id, {"cover_url": "https://images.igdb.com/mk.jpg"})
    with patch("api.games.get_games_library", return_value=lib):
        dash4 = app_p2.test_client().get("/api/games/dashboard")
        cont4 = app_p2.test_client().get("/api/games/continue-playing")
    assert dash4.get_json()["continue_playing"][0]["boxart_url"] == "https://images.igdb.com/mk.jpg"
    assert cont4.get_json()["items"][0]["boxart_url"] == "https://images.igdb.com/mk.jpg"


def test_player_catalog_enforces_access_and_rating_cap(tmp_path):
    lib = _make_library(tmp_path, configured=True)
    chrono_id = _mark_owned(lib, "Chrono Trigger (USA)", tmp_path)
    mk_id = _mark_owned(lib, "Mortal Kombat II (USA)", tmp_path)
    _seed_metadata(lib, chrono_id, genres=["RPG"], release_date="1995-03-11", rating=95.0, age_rating="E")
    _seed_metadata(lib, mk_id, genres=["Fighting"], release_date="1993-09-09", rating=84.0, age_rating="M")
    lib.saves.write_sram(3, chrono_id, b"s1")
    lib.saves.write_sram(3, mk_id, b"s2")

    # Denied profile -> 403
    app_denied = _make_app(lib, profile_id=3, is_admin=False, perms={"games.access": False})
    with patch("api.games.get_games_library", return_value=lib):
        assert app_denied.test_client().get("/api/games/player/catalog").status_code == 403

    # E-capped profile -> only Chrono Trigger visible in games, systems, and continue_playing
    app_kid = _make_app(lib, profile_id=3, is_admin=False, perms={"games.access": True, "games.max_rating": "E"})
    with patch("api.games.get_games_library", return_value=lib):
        resp = app_kid.test_client().get("/api/games/player/catalog")
    assert resp.status_code == 200
    data = resp.get_json()
    assert [g["id"] for g in data["games"]] == [chrono_id]
    assert [c["game_id"] for c in data["continue_playing"]] == [chrono_id]
    assert data["systems"][0]["owned_games"] == 1
    assert data["readiness"]["owned_games"] == 1


def test_joined_catalog_keeps_shared_rows_private(tmp_path, monkeypatch):
    from copy import deepcopy

    from api.games import library as routes

    lib = _make_library(tmp_path, configured=True)
    gid = _mark_owned(lib, "Chrono Trigger (USA)", tmp_path)
    lib.saves.write_sram(1, gid, b"save")
    shared = lib.player_catalog(profile_id=1)
    original = deepcopy(shared)
    monkeypatch.setattr(routes._catalog_builds, "lead_or_join", lambda *a, **kw: shared)
    app = _make_app(lib)
    with patch("api.games.get_games_library", return_value=lib):
        a = app.test_client().get("/api/games/player/catalog").get_json()
        b = app.test_client().get("/api/games/player/catalog").get_json()
    assert a == b and a["games"] and a["continue_playing"]
    assert "boxart_path" not in a["games"][0] and "snap_path" not in a["continue_playing"][0]
    assert shared == original
