"""#2777: RomM read-only over its API. connection test, platforms, roms a
page at a time (RomM 5.5's real shapes), matched to owned games by mapped
path or checksum, artwork from the RomM host only, credentials encrypted
and never echoed, reruns without duplicates."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from flask import Flask

import api.games as gamesapi
from core.games import migration, romm, vault
from core.games.errors import AuthError
from core.games.index_in_place import index_collection
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse

BASE = "http://romm.lan:8080"
PASSWORD = "hunter2-very-secret"


def _platform(**kw):
    return {"id": 4, "slug": "snes", "fs_slug": "snes", "rom_count": 3,
            "name": "Super Nintendo Entertainment System", "igdb_slug": "snes", "custom_name": None,
            "igdb_id": 19, "ss_id": 4, "category": "Console", "firmware": [],
            "created_at": "2025-03-01T10:00:00+00:00", "updated_at": "2025-06-01T12:00:00+00:00",
            "fs_size_bytes": 1, "is_unidentified": False, "is_identified": True, "missing_from_fs": False,
            "display_name": "Super Nintendo Entertainment System", **kw}


def _rom(rid, fs_name, *, name, data: bytes | None = None, summary=None, cover=True, **kw):
    sha1 = hashlib.sha1(data).hexdigest() if data else None
    return {
        "id": rid, "igdb_id": 1000 + rid, "ss_id": 3352, "moby_id": None, "launchbox_id": None,
        "platform_id": 4, "platform_slug": "snes", "platform_fs_slug": "snes",
        "platform_display_name": "Super Nintendo Entertainment System",
        "fs_name": fs_name, "fs_name_no_tags": name, "fs_name_no_ext": fs_name.rsplit(".", 1)[0],
        "fs_extension": "sfc", "fs_path": "snes/roms", "fs_size_bytes": 3,
        "name": name, "slug": name.lower().replace(" ", "-"), "summary": summary,
        "metadatum": {"rom_id": rid, "genres": ["Adventure", "Platform"], "franchises": [],
                      "companies": ["Dev Co", "Pub Co"], "publishers": ["Pub Co"], "developers": ["Dev Co"],
                      "game_modes": ["Single player"], "age_ratings": ["E"], "player_count": "1-2",
                      "first_release_date": 765158400000, "average_rating": 92.5},
        "ss_metadata": {"title_screen_path": f"roms/4/{rid}/title_screen/title.png", "video_path": None},
        "path_cover_small": f"/assets/romm/resources/roms/4/{rid}/cover/small.png?ts=2025-06-01 12:00:00+00:00" if cover else "",
        "path_cover_large": f"/assets/romm/resources/roms/4/{rid}/cover/big.png?ts=2025-06-01 12:00:00+00:00" if cover else "",
        "url_cover": "https://images.igdb.com/igdb/image/upload/t_1080p/co1x7f.jpg",
        "has_manual": True, "path_manual": f"roms/4/{rid}/manual/{rid}.pdf", "url_manual": "",
        "path_video": None, "merged_screenshots": [f"/assets/romm/resources/roms/4/{rid}/screenshots/0.jpg"],
        "crc_hash": None, "md5_hash": None, "sha1_hash": sha1,
        "has_simple_single_file": True, "has_nested_single_file": False, "has_multiple_files": False,
        "full_path": f"snes/roms/{fs_name}", "missing_from_fs": False,
        "files": [{"id": rid * 10, "rom_id": rid, "file_name": fs_name, "file_path": "snes/roms",
                   "file_size_bytes": 3, "full_path": f"snes/roms/{fs_name}", "is_top_level": True,
                   "missing_from_fs": False, "crc_hash": None, "md5_hash": None, "sha1_hash": sha1,
                   "category": "game"}],
        **kw,
    }


def _http(roms: list[dict], *, status=200) -> FakeHTTP:
    http = FakeHTTP()
    http.add("GET", "/api/heartbeat", FakeResponse(200, {"SYSTEM": {"VERSION": "5.5.2", "GIT_BRANCH": "master"}}))
    http.add("GET", "/api/platforms", FakeResponse(status, [_platform()] if status == 200 else {"detail": "Not authenticated"}))

    def page(call):
        p = call["params"]
        off, lim = int(p["offset"]), int(p["limit"])
        return FakeResponse(200, {"items": roms[off:off + lim], "total": len(roms), "limit": lim, "offset": off,
                                  "char_index": {}, "rom_id_index": []})

    http.add("GET", "/api/roms", page)
    http.add("GET", "/assets/romm/resources/", FakeResponse(200, content=PNG_BYTES))
    return http


@pytest.fixture(autouse=True)
def _cipher(monkeypatch):
    def dec(v):
        # like the app's ConfigManager._decrypt_value: text that looks like
        # JSON comes back parsed
        plain = v[len("gAAAAA"):][::-1]
        if plain[:1] in ("{", "["):
            import json

            return json.loads(plain)
        return plain

    monkeypatch.setattr(vault, "_cipher", (lambda v: "gAAAAA" + v[::-1], dec))


def test_connection_test_sends_basic_auth_and_never_follows_redirects() -> None:
    http = _http([])
    client = romm.RommClient(BASE + "/", username="admin", password=PASSWORD, http=http)
    assert client.test() == {"ok": True, "version": "5.5.2", "platforms": 1, "roms": 3}
    [beat] = http.calls_to("/api/heartbeat")
    assert "Authorization" not in beat["headers"]
    [plat] = http.calls_to("/api/platforms")
    assert plat["headers"]["Authorization"].startswith("Basic ") and plat["allow_redirects"] is False
    assert all(c["timeout"] for c in http.calls)


def test_token_auth_and_failures_never_carry_the_secret() -> None:
    http = _http([], status=401)
    client = romm.RommClient(BASE, token="rmm_" + "a" * 64, http=http)
    with pytest.raises(AuthError) as err:
        client.platforms()
    assert "refused" in str(err.value) and "rmm_" not in str(err.value)
    assert http.calls[-1]["headers"]["Authorization"] == "Bearer rmm_" + "a" * 64

    class Boom:
        def request(self, *a, **kw):
            raise ConnectionError(f"failed http://admin:{PASSWORD}@romm.lan/api?password={PASSWORD}")

    with pytest.raises(romm.RommError) as err:
        romm.RommClient(BASE, username="admin", password=PASSWORD, http=Boom()).platforms()
    assert PASSWORD not in str(err.value)

    redirect = FakeHTTP()
    redirect.add("GET", "/api/platforms", FakeResponse(302, headers={"Location": "http://evil/"}))
    with pytest.raises(romm.RommError):
        romm.RommClient(BASE, username="a", password="b", http=redirect).platforms()


@pytest.mark.parametrize("url", ["ftp://romm", "http://user:pw@romm.lan", "", "javascript:alert(1)"])
def test_bad_urls_are_refused(url) -> None:
    with pytest.raises(romm.RommError):
        romm.normalize_url(url)


def test_asset_paths_stay_on_the_romm_host() -> None:
    client = romm.RommClient(BASE, username="a", password="b", http=FakeHTTP())
    assert client.asset_url("/assets/romm/resources/roms/4/1/cover/big.png?ts=1") == (
        BASE + "/assets/romm/resources/roms/4/1/cover/big.png")
    assert client.asset_url("roms/4/1/manual/1.pdf") == BASE + "/assets/romm/resources/roms/4/1/manual/1.pdf"
    for bad in ("/assets/romm/resources/../../etc/passwd", "https://evil.example/x.png",
                "//evil.example/x.png", "/api/users/me"):
        assert client.asset_url(bad) is None


def test_credentials_are_encrypted_at_rest_and_write_only(library: GamesLibrary) -> None:
    romm.save_config(library.db, {"url": BASE, "username": "admin", "password": PASSWORD})
    stored = library.db.get_setting(romm.KEY_PASSWORD)
    assert stored.startswith("gsv1:gAAAAA") and PASSWORD not in stored
    cfg = romm.load_config(library.db)
    assert cfg["has_password"] is True and PASSWORD not in str(cfg)
    # a blank password on save keeps the saved one
    romm.save_config(library.db, {"username": "admin", "password": ""})
    assert romm.client_from_settings(library.db, http=FakeHTTP())._password == PASSWORD
    gamesapi._games_library = library
    try:
        app = Flask(__name__)
        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        body = app.test_client().get("/api/games/romm").get_data(as_text=True)
        assert PASSWORD not in body and stored not in body and '"has_password": true' in body.replace(":true", ": true")
    finally:
        gamesapi._games_library = None


def test_romm_migration_matches_by_mapped_path_or_checksum_and_reruns_cleanly(
    library: GamesLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(romm, "PAGE_SIZE", 2)
    library._art_cache_dir = tmp_path / "art"
    games = {g["name"]: g["id"] for g in library.db.list_games()}
    # the RomM library as soulsync mounts it, and Gamma somewhere else
    romm_lib = tmp_path / "romm-library"
    (romm_lib / "snes" / "roms").mkdir(parents=True)
    (romm_lib / "snes" / "roms" / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    other = tmp_path / "other" / "roms" / "snes"
    other.mkdir(parents=True)
    gamma = rom_bytes_for("Gamma Kart (Japan)")
    (other / "Gamma Kart (Japan).sfc").write_bytes(gamma)
    index_collection(library, romm_lib)
    index_collection(library, tmp_path / "other")
    roms = [
        _rom(1, "Alpha Quest (USA).sfc", name="Alpha Quest", summary="Curated in RomM"),
        _rom(2, "Gamma (renamed).sfc", name="Gamma Kart", data=gamma, cover=False),
        _rom(3, "Beta Saga.sfc", name="Beta Saga", data=rom_bytes_for("Beta Saga (Europe) (Rev 1)")),
    ]
    http = _http(roms)
    romm.save_config(library.db, {"url": BASE, "username": "admin", "password": PASSWORD,
                                  "library_path": str(romm_lib)})
    job = migration.start_preview(library, {"source": "romm", "platforms": [{"id": 4}]}, sync=True, http=http)
    s = job.result
    assert s["counts"]["matched"] == 2
    # Beta isn't owned: its checksum is a DAT game, but that never makes it owned
    assert s["counts"]["missing_path"] == 1
    assert len(http.calls_to("/api/roms")) == 2  # two pages of two
    rows = {r["key"]: r for r in migration.preview_rows(job)["rows"]}
    assert rows["romm:1"]["how"] == "path" and rows["romm:2"]["how"] == "checksum"

    res = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True, http=http).result
    assert res["games"] == 2
    alpha = library.db.get_metadata(games["Alpha Quest (USA)"])
    assert (alpha["summary"], alpha["release_date"], alpha["max_players_offline"], alpha["igdb_id"]) == (
        "Curated in RomM", "1994-04-01", 2, 1001)
    assert alpha["developer"] == "Dev Co" and alpha["rating"] == 92.5
    art = {a["kind"]: a for a in library.db.list_art(games["Alpha Quest (USA)"])}
    assert set(art) == {"boxart", "screenshot", "title_screen"} and art["boxart"]["source"] == "romm"
    # the manual needs the resources folder mounted; nothing was fetched off-host
    assert all(c["url"].startswith(BASE) for c in http.calls)
    assert all(c.get("allow_redirects") is False for c in http.calls if "/assets/" in c["url"])
    assert not library.db.game_is_owned(games["Beta Saga (Europe) (Rev 1)"])

    with library.db.connect() as conn:
        links = conn.execute("SELECT COUNT(*) FROM game_import_links WHERE source = 'romm'").fetchone()[0]
        arts = conn.execute("SELECT COUNT(*) FROM game_art").fetchone()[0]
    job2 = migration.start_preview(library, {"source": "romm", "platforms": [{"id": 4}]}, sync=True, http=http)
    migration.start_apply(library, job2.id, {"mode": "import_only"}, sync=True, http=http)
    with library.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM game_import_links WHERE source = 'romm'").fetchone()[0] == links == 2
        assert conn.execute("SELECT COUNT(*) FROM game_art").fetchone()[0] == arts == 5


def test_rom_field_mapping() -> None:
    fields = romm.rom_fields(_rom(9, "x.sfc", name="  X  ", summary=""))
    assert fields["name"] == "X" and "summary" not in fields
    assert fields["genres"] == '["Adventure", "Platform"]' and fields["publisher"] == "Pub Co"
    assert romm.rom_ids(_rom(9, "x.sfc", name="X", data=b"abc"))["sha1"] == hashlib.sha1(b"abc").hexdigest()
    media = romm.rom_media(_rom(9, "x.sfc", name="X"), romm.RommClient(BASE, http=FakeHTTP()), "/mnt/romm-res")
    assert media["manual"] == str(Path("/mnt/romm-res/roms/4/9/manual/9.pdf"))
    assert media["boxart"] == str(Path("/mnt/romm-res/roms/4/9/cover/big.png"))


def test_a_test_aimed_elsewhere_never_carries_the_saved_secret(library: GamesLibrary) -> None:
    romm.save_config(library.db, {"url": BASE, "username": "admin", "password": PASSWORD})
    gamesapi._games_library = library
    sent = []

    class Capture:
        def request(self, method, url, **kw):
            sent.append((url, kw.get("headers", {}).get("Authorization")))
            return FakeResponse(200, {"SYSTEM": {"VERSION": "5.5.2"}})

    try:
        # another host, another port, another scheme: no saved secret
        for url in ("http://attacker.example", "http://romm.lan:9999", "https://romm.lan:8080"):
            client = romm.client_from_settings(library.db, overrides={"url": url}, http=Capture())
            assert client._password is None and client._token is None
        # the saved server (however it's spelled) keeps it
        client = romm.client_from_settings(library.db, overrides={"url": "ROMM.lan:8080/"}, http=Capture())
        assert client._password == PASSWORD
        # through the route
        app = Flask(__name__)
        app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
        import core.games.romm as romm_mod

        real = romm_mod.client_from_settings
        romm_mod.client_from_settings = lambda db, http=None, overrides=None: real(db, http=Capture(), overrides=overrides)
        try:
            app.test_client().post("/api/games/romm/test", json={"url": "http://attacker.example"})
        finally:
            romm_mod.client_from_settings = real
        assert sent and all(auth is None or PASSWORD not in base64_decode(auth) for _u, auth in sent)
        assert all("attacker" not in u or auth is None for u, auth in sent)
    finally:
        gamesapi._games_library = None


def base64_decode(auth: str) -> str:
    import base64

    return base64.b64decode(auth.split(" ", 1)[1]).decode() if auth.startswith("Basic ") else auth


def test_a_huge_answer_is_cut_off() -> None:
    http = FakeHTTP()
    http.add("GET", "/api/platforms", FakeResponse(200, content=b"[" + b" " * 2048 + b"]"))
    romm_client = romm.RommClient(BASE, username="a", password="b", http=http)
    import core.games.romm as romm_mod

    old = romm_mod.MAX_RESPONSE_BYTES
    romm_mod.MAX_RESPONSE_BYTES = 1024
    try:
        with pytest.raises(romm.RommError, match="too big"):
            romm_client.platforms()
    finally:
        romm_mod.MAX_RESPONSE_BYTES = old


def test_a_server_that_repeats_a_page_is_stopped(monkeypatch) -> None:
    monkeypatch.setattr(romm, "PAGE_SIZE", 2)
    page = [_rom(1, "a.sfc", name="A"), _rom(2, "b.sfc", name="B")]
    http = FakeHTTP()
    http.add("GET", "/api/roms", lambda call: FakeResponse(200, {"items": page, "total": None}))
    client = romm.RommClient(BASE, username="a", password="b", http=http)
    got = []
    with pytest.raises(romm.RommError, match="same page"):
        for rom in client.iter_roms(4):
            got.append(rom["id"])
    assert got == [1, 2] and len(http.calls) == 2


@pytest.mark.parametrize("secret", ["gAAAAAlooks-like-a-token", '{"a": 1}', "[1,2]", "  spaced  "])
def test_any_password_round_trips_exactly(secret) -> None:
    stored = vault.encrypt(secret)
    assert stored != secret and vault.decrypt(stored) == secret


def test_romm_artwork_downloads_outside_any_write_transaction(
    library: GamesLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from core.games.artcache import GamesArtCache

    library._art_cache_dir = tmp_path / "art"
    romm_lib = tmp_path / "romm-library"
    (romm_lib / "snes" / "roms").mkdir(parents=True)
    (romm_lib / "snes" / "roms" / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (romm_lib / "snes" / "roms" / "Gamma Kart (Japan).sfc").write_bytes(rom_bytes_for("Gamma Kart (Japan)"))
    index_collection(library, romm_lib)
    http = _http([_rom(1, "Alpha Quest (USA).sfc", name="Alpha Quest", summary="s"),
                  _rom(2, "Gamma Kart (Japan).sfc", name="Gamma Kart", summary="g")])
    romm.save_config(library.db, {"url": BASE, "username": "admin", "password": PASSWORD,
                                  "library_path": str(romm_lib)})
    free = []
    real = GamesArtCache.fetch

    def probing(self, url, **kw):
        # The class patch also sees background artwork for other libraries.
        # Only this migration uses this test's private cache directory.
        if self.cache_dir != library._art_cache_dir:
            return real(self, url, **kw)
        probe = sqlite3.connect(str(library.db.database_path), timeout=0)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.rollback()
            free.append(True)
        except sqlite3.OperationalError:
            free.append(False)
        finally:
            probe.close()
        return real(self, url, **kw)

    monkeypatch.setattr(GamesArtCache, "fetch", probing)
    job = migration.start_preview(library, {"source": "romm", "platforms": [{"id": 4}]}, sync=True, http=http)
    res = migration.start_apply(library, job.id, {"mode": "import_only"}, sync=True, http=http).result
    assert res["media_added"] == 6 and len(free) == 6 and all(free)
