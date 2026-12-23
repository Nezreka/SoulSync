"""Route tests for the isolated /api/games blueprint (P1b).

Mirrors tests/test_video_api.py's seam: a bare Flask app, the shared
library handle injected with a tmp-backed GamesLibrary, the blueprint
registered at /api/games. Everything is offline — enrichment is a stub,
art is a file planted in a tmp cache dir.

The pinned behaviors are the P1b contract: credentials are write-only
over the API (responses carry configured booleans, never values), the
finish-setup verdict gates on the required credentials, art is served
by cache key only, and owned follows Boulder's full-set rule.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from flask import Flask

import api.games as gamesapi
from core.games.artcache import GamesArtCache
from core.games.service import GamesLibrary
from tests.games.conftest import CORE_MAGIC, rom_bytes_for
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse


class _StubEnrichment:
    """Stands in for GamesEnrichment: records calls, returns canned shapes."""

    def __init__(self) -> None:
        self.calls: list = []

    def enrich_game(self, game_id: int) -> dict:
        self.calls.append(("game", game_id))
        if game_id == 99999:  # the real service raises for unknown games
            raise ValueError(f"no catalog game with id {game_id}")
        return {"game_id": game_id, "state": "enriched", "metadata": True,
                "art": {"boxart": "screenscraper"}, "errors": [], "notes": []}

    def art_file(self, key: str) -> None:
        return None

    def enrich_catalog(self, system=None, *, force: bool = False) -> dict:
        self.calls.append(("catalog", system, force))
        return {"attempted": 3, "enriched": 1, "no_match": 2, "failed": 0}


def _complete_setup(c, tmp_path: Path) -> None:
    """Save every required credential so the read routes open (L2 gate)."""
    response = c.post("/api/games/settings", json={
        "igdb_client_id": "twitch-id",
        "igdb_client_secret": "twitch-secret",
        "screenscraper_user": "ss-user",
        "screenscraper_password": "ss-pass",
        "library_folder": str(tmp_path / "library"),
    })
    assert response.status_code == 200
    assert response.get_json()["ready"] is True


@pytest.fixture()
def client(tmp_path: Path, library: GamesLibrary):
    """A test client whose games library is the synthetic SNES catalog.

    The conftest `library` fixture points at its own tmp DB; re-point
    the shared handle at a fresh GamesLibrary over the same file so the
    art cache also lands in tmp.
    """
    lib = GamesLibrary(
        str(library.db.database_path), art_cache_dir=tmp_path / "art"
    )
    lib._enrichment = _StubEnrichment()
    gamesapi._games_library = lib
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    yield app.test_client(), lib
    gamesapi._games_library = None


def test_setup_reports_finish_setup_state(client) -> None:
    c, _lib = client
    payload = c.get("/api/games/setup").get_json()
    assert payload["ready"] is False
    assert payload["missing"] == [
        "IGDB client id", "IGDB client secret",
        "ScreenScraper username", "ScreenScraper password",
    ]
    assert payload["configured"] == {"igdb": False, "screenscraper": False}
    assert payload["credentials"] == {
        "igdb_client_id": False, "igdb_client_secret": False,
        "screenscraper_user": False, "screenscraper_password": False,
        "screenscraper_dev_id": False, "screenscraper_dev_password": False,
    }
    assert payload["folders"] == {
        "library_folder": None, "import_folder": None, "bios_folder": None, "dat_folder": None,
        # no folder set: nothing to file into (#2743)
        "library_writable": False,
    }
    # DATs need no setup: available, with the ingested catalog counted.
    assert payload["dat"]["available"] is True
    assert payload["dat"]["systems"][0]["code"] == "snes"
    assert payload["dat"]["systems"][0]["games"] == 3


def test_settings_post_is_write_only_and_completes_setup(client, tmp_path) -> None:
    c, lib = client
    secret = "shh-do-not-echo-me"
    response = c.post("/api/games/settings", json={
        "igdb_client_id": "twitch-id",
        "igdb_client_secret": secret,
        "screenscraper_user": "ss-user",
        "screenscraper_password": "ss-pass",
        "library_folder": str(tmp_path / "library"),
        "bios_folder": str(tmp_path / "BIOS"),
    })
    assert response.status_code == 200
    assert secret not in response.get_data(as_text=True)
    assert "ss-pass" not in response.get_data(as_text=True)
    payload = response.get_json()
    assert payload["ready"] is True
    assert payload["missing"] == []
    assert payload["credentials"]["igdb_client_secret"] is True
    assert payload["folders"]["library_folder"] == str(tmp_path / "library")
    # The values did land in the store — readable server-side only.
    assert lib.settings.igdb_client_secret == secret
    # A later GET still shows booleans only.
    again = c.get("/api/games/setup")
    assert secret not in again.get_data(as_text=True)


def test_settings_post_partial_update_leaves_other_fields(client) -> None:
    c, lib = client
    c.post("/api/games/settings", json={"igdb_client_id": "twitch-id"})
    payload = c.post("/api/games/settings", json={"dat_folder": "/dats"}).get_json()
    assert payload["credentials"]["igdb_client_id"] is True
    assert payload["folders"]["dat_folder"] == "/dats"
    assert lib.settings.igdb_client_id == "twitch-id"


def test_dashboard_counts_and_recent_imports(client, tmp_path) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    lib.import_folder(source, tmp_path / "library")
    payload = c.get("/api/games/dashboard").get_json()
    snes = payload["systems"][0]
    assert (snes["games"], snes["roms"]) == (3, 3)
    assert (snes["owned_games"], snes["partial_games"]) == (1, 0)
    assert snes["completeness"] == pytest.approx(1 / 3, abs=0.001)
    assert payload["totals"]["owned_games"] == 1
    recent = payload["recently_imported"]
    assert len(recent) == 1
    assert recent[0]["game_name"] == "Alpha Quest"  # one card per game: the clean title
    assert recent[0]["system"] == "snes"
    # M1: the filed copy's absolute path never reaches a client.
    assert "path" not in recent[0]
    assert not {"boxart_path", "snap_path", "cover_url"} & set(recent[0])
    assert recent[0]["boxart_url"] is None
    assert (recent[0]["discs"], recent[0]["versions"]) == (1, 1)


def test_recently_imported_groups_discs_and_versions(library, monkeypatch) -> None:
    """eight Zelda NES dumps and both Resident Evil 4 discs were eight and
    two tiles: one entry per game, with the discs and versions counted"""
    def row(i, name, system="nes", disc_set=None, game_id=None, size=100):
        return {
            "id": i, "rom_id": i, "path": "x", "size": size, "imported_at": f"t{100 - i}",
            "rom_name": f"{name}.bin", "game_id": game_id or i, "game_name": name,
            "disc_set": disc_set, "system": system,
        }

    rows = [
        row(1, "Legend of Zelda, The (USA) (Rev 1)"),
        row(2, "Resident Evil 4 (USA) (Disc 2)", "gc", "Resident Evil 4 (USA)"),
        row(3, "Legend of Zelda, The (Europe)"),
        row(4, "Resident Evil 4 (USA) (Disc 1)", "gc", "Resident Evil 4 (USA)"),
        row(5, "Legend of Zelda, The (USA)"),
        row(6, "Legend of Zelda, The (USA)", game_id=5),  # a second file of the same game
        row(7, "Legend of Zelda, The - The Wind Waker (USA, Canada)", "gc"),
        row(8, "Legend of Zelda, The (Japan)", "fds"),
    ]
    monkeypatch.setattr(library.db, "recent_imports", lambda limit=20: rows)
    groups = library.recent_import_groups(limit=20)
    summary = [(g["game_name"], g["system"], g["discs"], g["versions"], g["files"]) for g in groups]
    assert summary == [
        ("Legend of Zelda, The", "nes", 1, 3, 4),
        ("Resident Evil 4", "gc", 2, 1, 2),
        ("Legend of Zelda, The - The Wind Waker", "gc", 1, 1, 1),
        ("Legend of Zelda, The", "fds", 1, 1, 1),
    ]
    # the newest copy leads its card
    assert groups[0]["game_id"] == 1 and groups[1]["game_id"] == 2
    assert groups[0]["size"] == 400
    assert len(library.recent_import_groups(limit=2)) == 2


def test_library_paging_filters_and_shape(client, tmp_path) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    lib.import_folder(source, tmp_path / "library")

    page = c.get("/api/games/library").get_json()
    assert page["total"] == 3 and page["pages"] == 1
    alpha = next(i for i in page["items"] if i["name"].startswith("Alpha"))
    assert alpha["owned"] is True
    assert (alpha["roms_owned"], alpha["roms_total"]) == (1, 1)
    assert alpha["boxart_url"] is None
    # M1: items carry the art URL, never the cached file's path.
    assert all("boxart_path" not in item for item in page["items"])

    owned = c.get("/api/games/library?owned=owned").get_json()
    assert [i["name"] for i in owned["items"]] == ["Alpha Quest (USA)"]
    missing = c.get("/api/games/library?owned=missing").get_json()
    assert missing["total"] == 2
    paged = c.get("/api/games/library?per_page=2&page=2").get_json()
    assert paged["total"] == 3 and len(paged["items"]) == 1
    unknown_system = c.get("/api/games/library?system=atari").get_json()
    assert unknown_system["total"] == 0 and unknown_system["items"] == []


def test_detail_shape_and_404(client, tmp_path) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    game_id = lib.search_catalog("Gamma")[0]["id"]
    payload = c.get(f"/api/games/library/{game_id}").get_json()
    assert payload["name"] == "Gamma Kart (Japan)"
    assert payload["owned"] is False
    assert (payload["roms_owned"], payload["roms_total"]) == (0, 1)
    assert payload["enrichment_state"] == "pending"
    assert payload["metadata"] is None
    assert payload["roms"][0]["owned"] is False
    assert payload["roms"][0]["owned_file"] is None
    assert c.get("/api/games/library/99999").status_code == 404


def test_search_route(client, tmp_path) -> None:
    c, _lib = client
    _complete_setup(c, tmp_path)
    payload = c.get("/api/games/search?q=kart").get_json()
    assert payload["query"] == "kart"
    assert [r["name"] for r in payload["results"]] == ["Gamma Kart (Japan)"]
    assert payload["results"][0]["owned"] is False
    # M1: hits carry the art URL, never the cached file's path.
    assert "boxart_path" not in payload["results"][0]
    empty = c.get("/api/games/search").get_json()
    assert empty == {"results": [], "query": ""}


def test_art_served_by_cache_key_only(client, tmp_path) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    lib._enrichment, lib._http = None, FakeHTTP()  # the real one, offline
    game_id = lib.search_catalog("Alpha")[0]["id"]
    url = "https://art.example/alpha-box.png"
    key = GamesArtCache.key_for_url(url)
    cache_dir = tmp_path / "art"
    folder = cache_dir / key[:2] / key[2:4]
    folder.mkdir(parents=True)
    cached = folder / f"{key}.png"
    cached.write_bytes(PNG_BYTES)
    lib.db.record_art(game_id, "boxart", "screenscraper", url, str(cached))

    detail = c.get(f"/api/games/library/{game_id}").get_json()
    assert detail["boxart_url"] == f"/api/games/art/{key}"
    # M1: art rows carry the serving URL, never the cache file's path.
    assert detail["art"]
    assert all("local_path" not in row for row in detail["art"])
    assert detail["art"][0]["url"] == f"/api/games/art/{key}"
    served = c.get(f"/api/games/art/{key}")
    assert served.status_code == 200
    assert served.data == PNG_BYTES
    # Not a key, or no such key: a plain 404, never a path lookup.
    assert c.get("/api/games/art/not-a-key").status_code == 404
    assert c.get("/api/games/art/" + "0" * 64).status_code == 404
    assert c.get("/api/games/art/..%2F..%2Fsecret").status_code == 404
    assert not lib._http.calls
    # its file gone (a docker update, a backup put back on a new server)
    served.close()
    cached.unlink()
    lib._http.add("GET", url, FakeResponse(200, content=PNG_BYTES))
    again = c.get(f"/api/games/art/{key}")
    assert again.status_code == 200 and again.data == PNG_BYTES and cached.is_file()


def test_import_route(client, tmp_path) -> None:
    c, lib = client
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Beta Saga (Europe) (Rev 1)"))
    (source / "junk.sfc").write_bytes(b"not a real dump")

    # No library folder configured yet: a plain 400 saying so.
    response = c.post(
        "/api/games/import", json={"folder": str(source), "system": "snes"}
    )
    assert response.status_code == 400
    assert "library folder" in response.get_json()["error"]

    c.post("/api/games/settings", json={"library_folder": str(tmp_path / "library")})
    payload = c.post(
        "/api/games/import", json={"folder": str(source), "system": "snes"}
    ).get_json()
    assert payload["counts"] == {
        "imported": 1, "already_present": 0, "skipped": 1, "failed": 0,
    }
    assert payload["imported"][0]["filed_as"].endswith("Beta Saga (Europe) (Rev 1).sfc")
    assert payload["skipped"][0]["status"] == "unknown"
    assert lib.game_is_owned(lib.search_catalog("Beta")[0]["id"]) is True

    assert c.post("/api/games/import", json={}).status_code == 400
    missing = c.post(
        "/api/games/import", json={"folder": str(tmp_path / "nope"), "system": "snes"}
    )
    assert missing.status_code == 400


def test_detail_owned_file_carries_filename_not_path(client, tmp_path) -> None:
    """M1: a filed rom's row shows the filename it was filed as — the
    absolute path stays server-side."""
    c, lib = client
    _complete_setup(c, tmp_path)
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    lib.import_folder(source, tmp_path / "library")
    game_id = lib.search_catalog("Alpha")[0]["id"]
    payload = c.get(f"/api/games/library/{game_id}").get_json()
    owned_file = payload["roms"][0]["owned_file"]
    assert owned_file is not None
    assert "path" not in owned_file
    assert owned_file["filename"] == "Alpha Quest (USA).sfc"
    assert owned_file["size"] == 65536
    assert owned_file["sha1"]


def test_read_routes_are_gated_until_setup_is_complete(client, tmp_path) -> None:
    """L2: dashboard/library/detail/search answer 409 naming the missing
    pieces while setup is unfinished; the routes that FINISH setup
    (setup, settings, import, enrich, art) stay open."""
    c, lib = client
    game_id = lib.search_catalog("Alpha")[0]["id"]
    for url in (
        "/api/games/dashboard",
        "/api/games/library",
        f"/api/games/library/{game_id}",
        "/api/games/search?q=alpha",
    ):
        response = c.get(url)
        assert response.status_code == 409, url
        payload = response.get_json()
        assert payload["missing"] == [
            "IGDB client id", "IGDB client secret",
            "ScreenScraper username", "ScreenScraper password",
        ]
    # Still open while unready: setup reads, settings writes, actions run,
    # art answers (404 for an unknown key, not a gate).
    assert c.get("/api/games/setup").status_code == 200
    assert c.post("/api/games/settings", json={}).status_code == 200
    assert c.post("/api/games/enrich", json={}).status_code == 200
    assert c.get("/api/games/art/" + "0" * 64).status_code == 404
    # Import answers its own validation, not the gate.
    assert c.post("/api/games/import", json={}).status_code == 400
    # Completing setup opens the reads.
    _complete_setup(c, tmp_path)
    assert c.get("/api/games/dashboard").status_code == 200
    assert c.get("/api/games/library").status_code == 200
    assert c.get(f"/api/games/library/{game_id}").status_code == 200
    assert c.get("/api/games/search?q=alpha").status_code == 200


def test_dashboard_and_search_fail_loudly(client, tmp_path) -> None:
    """L3: a broken read is a logged 500, never an empty 200."""
    c, lib = client
    _complete_setup(c, tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError("db on fire")

    lib.dashboard = boom
    response = c.get("/api/games/dashboard")
    assert response.status_code == 500
    assert "error" in response.get_json()
    lib.search_catalog = boom
    response = c.get("/api/games/search?q=alpha")
    assert response.status_code == 500
    assert "error" in response.get_json()


def test_non_object_json_bodies_are_400(client) -> None:
    """L1: array/string bodies on the action + settings routes are a
    plain 400 — the handlers read fields with .get(), which 500s on a
    non-dict."""
    c, _lib = client
    for url in ("/api/games/import", "/api/games/enrich", "/api/games/settings"):
        for body in (["not", "an", "object"], "just a string"):
            response = c.post(url, json=body)
            assert response.status_code == 400, (url, body)
            assert "error" in response.get_json()


def test_import_requires_an_explicit_system(client, tmp_path) -> None:
    """M3: no silent SNES default — a missing/empty system is a 400
    asking for one; naming the system runs the import."""
    c, _lib = client
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    c.post("/api/games/settings", json={"library_folder": str(tmp_path / "library")})

    for body in ({"folder": str(source)}, {"folder": str(source), "system": ""},
                 {"folder": str(source), "system": "   "}):
        response = c.post("/api/games/import", json=body)
        assert response.status_code == 400, body
        assert "system" in response.get_json()["error"]

    payload = c.post(
        "/api/games/import", json={"folder": str(source), "system": "snes"}
    ).get_json()
    assert payload["counts"]["imported"] == 1
    assert payload["system"] == "snes"


def test_enrich_routes_use_the_service(client) -> None:
    c, lib = client
    game_id = lib.search_catalog("Alpha")[0]["id"]
    payload = c.post(f"/api/games/enrich/{game_id}").get_json()
    assert payload["state"] == "enriched"
    counts = c.post("/api/games/enrich", json={"force": True}).get_json()
    assert counts == {"attempted": 3, "enriched": 1, "no_match": 2, "failed": 0}
    assert lib._enrichment.calls == [("game", game_id), ("catalog", None, True)]
    assert c.post("/api/games/enrich/99999").status_code == 404


def test_import_scan_preview_is_read_only_and_requires_system(client, tmp_path) -> None:
    c, lib = client
    source = tmp_path / "staging"
    source.mkdir()
    rom_path = source / "alpha.sfc"
    rom_path.write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (source / "mystery.sfc").write_bytes(b"unknown-bytes")
    c.post("/api/games/settings", json={"library_folder": str(tmp_path / "library")})

    # Explicit system required on scan too.
    assert c.post("/api/games/import/scan", json={"folder": str(source)}).status_code == 400

    res = c.post("/api/games/import/scan", json={"folder": str(source), "system": "snes"})
    assert res.status_code == 200
    preview = res.get_json()
    assert preview["counts"]["verified"] == 1
    assert preview["counts"]["unknown"] == 1
    assert preview["counts"]["total"] == 2
    # Dry-run: game is still NOT owned and no files were filed.
    game_id = lib.search_catalog("Alpha")[0]["id"]
    assert lib.game_is_owned(game_id) is False
    assert rom_path.exists()


def test_reviewed_import_requires_the_scanned_file(client, tmp_path):
    c, lib = client
    root = tmp_path / "inbox"
    root.mkdir()
    path = root / "mystery.sfc"
    path.write_bytes(b"unverified")
    lib.settings.update({"library_folder": str(tmp_path / "games"), "import_folder": str(root)})
    body = {"folder": str(root), "system": "auto"}
    item, = c.post("/api/games/import/scan", json=body).get_json()["items"]
    selection = {"relative_path": item["relative_path"], "sha1": item["sha1"],
                 "game_id": lib.search_catalog("Alpha")[0]["id"]}
    assert c.post("/api/games/import", json={**body, "selection": {}}).status_code == 400
    assert path.exists()
    response = c.post("/api/games/import", json={**body, "selection": selection})
    assert response.status_code == 200
    assert response.get_json()["unchecked"] and response.get_json()["moved"]
    assert not path.exists()


def test_import_unverified_list_and_delete(client, tmp_path) -> None:
    c, lib = client
    game_id = lib.search_catalog("Alpha")[0]["id"]
    secret_path = str(tmp_path / "private_dir" / "loose_alpha.sfc")
    with lib.db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO game_unverified_files (game_id, path, classification, size, sha1) "
            "VALUES (?, ?, ?, ?, ?)",
            (game_id, secret_path, "bad_dump", 4096, "deadbeef"),
        )
        item_id = int(cur.lastrowid)
        conn.commit()

    listing = c.get("/api/games/import/unverified").get_json()
    assert listing["count"] == 1
    assert listing["items"][0]["filename"] == "loose_alpha.sfc"
    assert "path" not in listing["items"][0]
    assert "private_dir" not in str(listing)

    deleted = c.delete(f"/api/games/import/unverified/{item_id}")
    assert deleted.status_code == 200
    assert c.get("/api/games/import/unverified").get_json()["count"] == 0


def test_search_include_igdb_and_files(client, tmp_path, monkeypatch) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    monkeypatch.setattr(
        lib,
        "search_igdb",
        lambda q, system=None, limit=24: {
            "results": [
                {
                    "igdb_id": 42,
                    "name": "Chrono Trigger",
                    "slug": "chrono-trigger",
                    "summary": "Classic RPG",
                    "genres": ["Role-playing (RPG)"],
                    "release_date": "1995-03-11",
                    "developer": "Square",
                    "publisher": "Square",
                    "rating": 95.0,
                    "age_rating": "E10+",
                    "max_players_offline": 1,
                    "max_players_online": None,
                    "coop": False,
                    "splitscreen": False,
                    "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/ct.jpg",
                    "systems": [{"code": "snes", "label": "SNES"}],
                    "catalog_game_id": None,
                    "catalog_system": "snes",
                    "owned": False,
                    "roms_owned": 0,
                    "roms_total": 0,
                    "wishlisted": False,
                    "wishlist_id": None,
                }
            ],
            "configured": True,
            "error": None,
        },
    )
    res = c.get("/api/games/search?q=chrono&include_igdb=1")
    assert res.status_code == 200
    data = res.get_json()
    assert len(data["igdb_results"]) == 1
    assert data["igdb_results"][0]["name"] == "Chrono Trigger"
    assert "IGDB" in data["served_by"]

    monkeypatch.setattr(
        lib,
        "search_files",
        lambda q, system="snes", sources=None, game_id=None: {
            "query": q,
            "system": system,
            "sources": sources or ["torrent", "usenet", "soulseek"],
            "candidates": [
                {
                    "source": "soulseek",
                    "release_title": "Chrono Trigger (USA).sfc",
                    "ref_key": "peer:ct",
                    "size_bytes": 4194304,
                    "indexer_name": None,
                    "username": "retropeer",
                    "filename": "Chrono Trigger (USA).sfc",
                    "seeders": 0,
                    "is_set_pack": False,
                    "region": "USA",
                    "format_hint": "sfc",
                    "score": 88.5,
                    "accepted": True,
                    "reject_reason": None,
                }
            ],
        },
    )
    fres = c.post(
        "/api/games/search/files",
        json={"query": "Chrono Trigger", "system": "snes", "sources": ["soulseek"]},
    )
    assert fres.status_code == 200
    fdata = fres.get_json()
    assert fdata["candidates"][0]["source"] == "soulseek"
    assert fdata["candidates"][0]["accepted"] is True


def test_title_detail_route_supports_catalog_and_igdb_ids(client, tmp_path, monkeypatch) -> None:
    c, lib = client
    _complete_setup(c, tmp_path)
    game_id = lib.search_catalog("Alpha")[0]["id"]

    # Local catalog title page: /api/games/title/snes/<game_id>
    cat_res = c.get(f"/api/games/title/snes/{game_id}")
    assert cat_res.status_code == 200
    cat_data = cat_res.get_json()
    assert cat_data["source"] == "catalog"
    assert cat_data["catalog_game_id"] == game_id
    assert cat_data["system"] == "snes"
    assert cat_data["name"] == "Alpha Quest (USA)"

    # Live IGDB title page: /api/games/title/snes/igdb-777
    class _FakeIgdb:
        enabled = True

        def get_game(self, igdb_id: int):
            if igdb_id != 777:
                return None
            return {
                "igdb_id": 777,
                "name": "Super Metroid",
                "slug": "super-metroid",
                "summary": "Explore Zebes.",
                "storyline": "Samus returns.",
                "genres": ["Platform", "Adventure"],
                "themes": ["Science fiction"],
                "game_modes": ["Single player"],
                "franchises": ["Metroid"],
                "release_date": "1994-03-19",
                "developer": "Nintendo R&D1",
                "publisher": "Nintendo",
                "rating": 96.2,
                "critic_rating": 95.0,
                "total_rating": 95.6,
                "rating_count": 1200,
                "age_rating": "E",
                "max_players_offline": 1,
                "max_players_online": None,
                "coop": False,
                "splitscreen": False,
                "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/sm.jpg",
                "backdrop_url": "https://images.igdb.com/igdb/image/upload/t_1080p/sm_bg.jpg",
                "screenshots": [],
                "videos": [],
                "systems": [{"code": "snes", "label": "SNES"}],
                "similar_games": [],
            }

    monkeypatch.setattr(lib.enrichment, "igdb_client", _FakeIgdb(), raising=False)
    igdb_res = c.get("/api/games/title/snes/igdb-777")
    assert igdb_res.status_code == 200
    igdb_data = igdb_res.get_json()
    assert igdb_data["source"] == "igdb"
    assert igdb_data["igdb_id"] == 777
    assert igdb_data["name"] == "Super Metroid"
    assert igdb_data["boxart_url"] == "https://images.igdb.com/igdb/image/upload/t_cover_big/sm.jpg"
    assert igdb_data["backdrop_url"] == "https://images.igdb.com/igdb/image/upload/t_1080p/sm_bg.jpg"
    assert c.get("/api/games/title/snes/igdb-999999").status_code == 404


def test_console_hub_route(client, tmp_path, monkeypatch):
    c, lib = client
    _complete_setup(c, tmp_path)

    class _FakeIgdb:
        enabled = True

        def browse_platform(self, platform_id: int, *, limit: int = 36):
            return [
                {
                    "igdb_id": 1001,
                    "name": "Chrono Trigger",
                    "slug": "chrono-trigger",
                    "summary": "Time-traveling RPG classic.",
                    "genres": ["Role-playing (RPG)", "Adventure"],
                    "release_date": "1995-03-11",
                    "developer": "Square",
                    "publisher": "Square",
                    "rating": 97.4,
                    "age_rating": "E",
                    "max_players_offline": 1,
                    "max_players_online": None,
                    "coop": False,
                    "splitscreen": False,
                    "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/ct.jpg",
                    "systems": [{"code": "snes", "label": "SNES"}],
                }
            ]

    monkeypatch.setattr(lib.enrichment, "igdb_client", _FakeIgdb(), raising=False)
    res = c.get("/api/games/console/snes")
    assert res.status_code == 200
    data = res.get_json()
    assert data["console"]["code"] == "snes"
    assert data["console"]["manufacturer"] == "Nintendo"
    assert data["console"]["release_year"] == 1990
    assert data["stats"]["catalog_games"] == 3
    assert len(data["games"]) == 1
    assert data["games"][0]["name"] == "Chrono Trigger"
    assert data["genres"][0]["name"] == "Adventure" or data["genres"][0]["count"] == 1
    assert any(core["core_id"] == "bsnes" for core in data["cores"])
    assert data["bios"]["status"] == "not_required"

    # Alias handling (gc -> gamecube, ps1 -> psx) and 404 for unknown
    assert c.get("/api/games/console/gc").get_json()["console"]["code"] == "gamecube"
    assert c.get("/api/games/console/ps1").get_json()["console"]["code"] == "psx"
    assert c.get("/api/games/console/unknown_xyz").status_code == 404


def test_console_hub_knows_ps3_xbox_and_xbox360(client, tmp_path, monkeypatch):
    c, lib = client
    _complete_setup(c, tmp_path)
    asked: list[int] = []

    class _FakeIgdb:
        enabled = True

        def browse_platform(self, platform_id: int, *, limit: int = 36):
            asked.append(platform_id)
            return []

    monkeypatch.setattr(lib.enrichment, "igdb_client", _FakeIgdb(), raising=False)
    want = {"ps3": ("Sony", 2006), "xbox": ("Microsoft", 2001), "xbox360": ("Microsoft", 2005)}
    for code, (maker, year) in want.items():
        data = c.get(f"/api/games/console/{code}").get_json()
        assert data["console"]["code"] == code
        assert (data["console"]["manufacturer"], data["console"]["release_year"]) == (maker, year)
        assert "Instant Resume is unavailable" in data["console"]["tagline"]
    assert c.get("/api/games/console/x360").get_json()["console"]["code"] == "xbox360"
    # browse by console asks IGDB for each console's own platform
    for code, pid in (("ps3", 9), ("xbox", 11), ("xbox360", 12)):
        asked.clear()
        assert lib.browse_console(code)["error"] is None
        assert pid in asked


def test_a_game_seen_before_enrichment_is_set_up_is_still_enriched_after(library, monkeypatch):
    """the library page marked games queued before checking there was a
    provider: a game seen before IGDB was set up was never enriched"""
    calls: list[int] = []
    monkeypatch.setattr(library, "enrich_game", lambda gid: calls.append(gid))
    gid = library.db.list_games()[0]["id"]
    monkeypatch.setattr(library.db, "search_games", lambda *a, **k: [{"id": gid, "owned": True, "enrichment_state": "pending"}])
    monkeypatch.setattr(library.db, "count_search_games", lambda *a, **k: 1)
    monkeypatch.setattr(library, "_enrichment_available", lambda: False)
    library.library_page()
    assert gid not in library._auto_enrich_queued
    monkeypatch.setattr(library, "_enrichment_available", lambda: True)
    library.library_page()
    assert gid in library._auto_enrich_queued


def test_an_owned_game_without_cached_boxart_asks_the_art_chain_again(library, monkeypatch):
    """a game that came in with an IGDB cover_url but never got art cached
    (Sims 2, The: no_match on its DAT name) was never retried: the library
    page and the dashboard's Continue playing both queue a gaps-only pass"""
    import threading

    asked: list[tuple[int, bool]] = []
    done = threading.Event()

    def fake_enrich(gid, *, only_missing=False, retry=False):
        asked.append((gid, only_missing))
        done.set()
        return {"state": "complete"}

    monkeypatch.setattr(library.enrichment, "enrich_game", fake_enrich)
    monkeypatch.setattr(library, "_enrichment_available", lambda: True)
    gid = library.db.list_games()[0]["id"]
    monkeypatch.setattr(library.db, "search_games", lambda *a, **k: [
        {"id": gid, "owned": True, "enrichment_state": "no_match", "cover_url": "https://x/c.jpg"}
    ])
    monkeypatch.setattr(library.db, "count_search_games", lambda *a, **k: 1)
    library.library_page()
    assert done.wait(5)
    assert asked == [(gid, True)]
    # once per run: a second view doesn't ask again
    library.library_page()
    assert asked == [(gid, True)]

    # the dashboard's Continue playing queues its own blank cards
    other = gid + 1000  # any id: the fake enrich only records it
    done.clear()
    monkeypatch.setattr(library.saves, "continue_playing_games", lambda profile_id: [
        {"game_id": other, "boxart_path": None}
    ])
    library.dashboard()
    assert done.wait(5)
    assert asked[-1] == (other, True)


def test_settings_cores_list_installs_and_removes_the_new_console_cores(client, tmp_path, monkeypatch):
    """Settings -> Emulation & BIOS: RPCS3, xemu and Xenia Edge are listed,
    install through the same route and say what Vulkan they need"""
    import io
    import zipfile
    from types import SimpleNamespace

    import core.games.emu_host as emu_host

    c, lib = client
    _complete_setup(c, tmp_path)
    monkeypatch.setattr(emu_host, "host_vulkan_cached", lambda: False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("core_libretro.so", CORE_MAGIC + b"FAKE-CORE" * 10)
    monkeypatch.setattr(lib.cores, "_http", SimpleNamespace(
        get=lambda url, timeout=60: SimpleNamespace(content=buf.getvalue(), raise_for_status=lambda: None)))
    monkeypatch.setattr(lib.cores, "_cores_dir", tmp_path / "cores")
    monkeypatch.setattr("core.games.cores.platform.machine", lambda: "x86_64", raising=False)

    cores = {x["core_id"]: x for x in c.get("/api/games/cores").get_json()["cores"]}
    want = {"rpcs3": ("ps3", "preferred"), "xemu": ("xbox", "preferred"), "xenia_edge": ("xbox360", "required")}
    for core_id, (system, vk) in want.items():
        assert cores[core_id]["systems"] == [system]
        assert cores[core_id]["status"] == "missing" and cores[core_id]["size_bytes"] is None
        assert (cores[core_id]["vulkan"], cores[core_id]["host_vulkan"]) == (vk, False)
    # a core that never asks for Vulkan says nothing about it
    assert (cores["bsnes"]["vulkan"], cores["bsnes"]["host_vulkan"]) == (None, None)
    assert [x["core_id"] for x in c.get("/api/games/cores?system=xbox360").get_json()["cores"]] == ["xenia_edge"]

    for core_id in want:
        res = c.post(f"/api/games/cores/{core_id}/install", json={})
        assert res.status_code == 200, res.get_json()
        got = res.get_json()
        got = got.get("core", got)
        assert got["core_id"] == core_id and got["status"] == "installed"
        assert got["size_bytes"] == 90 + len(CORE_MAGIC)
    assert c.delete("/api/games/cores/xemu").status_code == 200
    cores = {x["core_id"]: x for x in c.get("/api/games/cores").get_json()["cores"]}
    assert cores["xemu"]["status"] == "missing" and cores["rpcs3"]["status"] == "installed"
    assert c.post("/api/games/cores/xbox-one/install", json={}).status_code in (400, 404)
