"""Emulators come from libretro or from an admin who gave their password, are never
pulled from under a running game, and the library check reads the rom itself."""

from __future__ import annotations

import inspect
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

from core.games import addons, importer
from core.games import core_versions as V
from core.games.service import GamesLibrary
from core.games.tools import audit_library
from tests.games.conftest import CORE_MAGIC, rom_bytes_for

ALPHA = "Alpha Quest (USA)"


class Http:
    def __init__(self, body: bytes) -> None:
        self.body, self.urls = body, []

    def get(self, url: str, timeout: int = 60, **_):
        self.urls.append(url)
        return SimpleNamespace(content=self.body, headers={}, raise_for_status=lambda: None)


def core(library: GamesLibrary, body: bytes = CORE_MAGIC + b"bsnes") -> dict:
    library.cores._http = Http(body)
    return library.cores.install_core("bsnes")


def test_the_install_route_takes_no_address(library: GamesLibrary) -> None:
    assert "download_url" not in inspect.signature(library.cores.install_core).parameters
    core(library)
    assert all(u.startswith("https://buildbot.libretro.com/") for u in library.cores._http.urls)


def test_an_error_page_is_not_installed(library: GamesLibrary) -> None:
    first = core(library)
    with pytest.raises(ValueError, match="isn't a core this server can run"):
        core(library, b"<html>come back later</html>")
    assert library.cores.get_installed_core("bsnes")["version_hash"] == first["version_hash"]


def test_a_core_in_use_stays(library: GamesLibrary) -> None:
    got = core(library)
    path = Path(library.cores.get_installed_core("bsnes")["installed_path"])
    gid = next(g["id"] for g in library.db.list_games() if g["name"] == ALPHA)
    with library.db.connect() as conn:
        cols = {r[1]: r for r in conn.execute("PRAGMA table_info(game_sessions)")}
        row = {"id": "s1", "game_id": gid, "system_code": "snes", "core_id": "bsnes",
               "core_version_hash": got["version_hash"], "host_profile_id": 1, "state": "playing"}
        for name, c in cols.items():  # whatever else the table insists on
            if c[3] and c[4] is None and not c[5] and name not in row:
                row[name] = 0 if "INT" in c[2].upper() else ""
        row = {k: v for k, v in row.items() if k in cols}
        conn.execute(f"INSERT INTO game_sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     tuple(row.values()))
        conn.commit()
    with pytest.raises(V.CoreInUse):
        library.cores.remove_core("bsnes")
    assert path.is_file() and library.cores.get_installed_core("bsnes")
    with library.db.connect() as conn:
        conn.execute("UPDATE game_sessions SET state = 'ended'")
        conn.commit()
    assert library.cores.remove_core("bsnes") and not path.exists()


def test_a_rom_kept_in_a_zip_is_checked_by_its_own_bytes(library: GamesLibrary, tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    (src / "alpha.sfc").write_bytes(rom_bytes_for(ALPHA))
    importer.import_folder(library.db, src, tmp_path / "games", "snes")
    pack = tmp_path / "games" / "Alpha.zip"
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("alpha.sfc", rom_bytes_for(ALPHA))
    with library.db.connect() as conn:
        conn.execute("UPDATE game_owned_files SET path = ?, archive_member = 'alpha.sfc'", (str(pack),))
        conn.commit()
    got = audit_library(library.db, verify_hashes=True)
    assert got["healthy"] and got["hash_drift"] == []
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("alpha.sfc", b"other bytes")
    assert len(audit_library(library.db, verify_hashes=True)["hash_drift"]) == 1
    pack.write_bytes(pack.read_bytes()[:40] + b"\0" * 40 + pack.read_bytes()[80:])
    got = audit_library(library.db, verify_hashes=True)
    assert not got["healthy"]  # and the check went on to the end


@pytest.mark.parametrize("admin", [False, True])
def test_only_an_admin_reads_every_file(admin: bool, monkeypatch) -> None:
    from api.games import tools

    import api.games as games_api

    asked: list[bool] = []
    monkeypatch.setattr(games_api, "get_games_library", lambda: SimpleNamespace(
        audit_library=lambda system, verify_hashes: asked.append(verify_hashes) or {}))
    monkeypatch.setattr(games_api, "setup_gate", lambda lib: None)
    monkeypatch.setattr(tools, "is_admin_request", lambda: admin)
    app = Flask(__name__)
    views: dict = {}
    bp = SimpleNamespace(route=lambda path, **_: lambda fn: views.setdefault(path, fn) and fn)
    tools.register_routes(bp)
    view = inspect.unwrap(views["/tools/audit"])
    with app.test_request_context("/?verify=1"):
        got = view()
    assert asked == ([True] if admin else []) and (admin or got[1] == 403)
    with app.test_request_context("/"):
        view()
    assert asked[-1] is False


def test_an_add_on_that_cant_install_is_tried_once(library: GamesLibrary, tmp_path: Path, monkeypatch) -> None:
    from tests.games.test_game_addons import game, pkg

    gid = game(library.db, "ps3", "BLUS30443")
    addons.register(library.db, pkg(tmp_path / "patch.pkg"), "ps3")
    tries: list[int] = []

    def fails(*_):
        tries.append(1)
        raise ValueError("RPCS3 did not confirm installation.")

    monkeypatch.setattr(addons, "_install_ps3", fails)
    for _ in range(3):
        addons.install(library.db, tmp_path / "saves", gid, None, None, system_dir=tmp_path / "profile")
    assert len(tries) == 1
    assert "did not confirm" in addons.listing(library.db, tmp_path / "saves", gid)["items"][0]["error"]
    # Install by hand always tries, and another emulator build may do better
    with pytest.raises(ValueError):
        addons.install(library.db, tmp_path / "saves", gid, None, None)
    assert len(tries) == 2
    cores = SimpleNamespace(get_installed_core=lambda core_id: {"version_hash": "newer"})
    addons.install(library.db, tmp_path / "saves", gid, cores, None, system_dir=tmp_path / "profile")
    assert len(tries) == 3


def test_the_file_check_runs_by_itself_and_stops(library: GamesLibrary, tmp_path: Path, monkeypatch) -> None:
    import threading

    from core.games import file_check

    src = tmp_path / "in"
    src.mkdir()
    for name in (ALPHA, "Beta Saga (Europe) (Rev 1)"):
        (src / f"{name}.sfc").write_bytes(rom_bytes_for(name))
    importer.import_folder(library.db, src, tmp_path / "games", "snes")

    def finished() -> dict:
        for t in threading.enumerate():
            if t.name == "games-file-check":
                t.join(20)
        return file_check.state()

    assert file_check.start(library.db)["status"] == "running"
    got = finished()
    assert (got["status"], got["done"], got["total"], got["result"]["healthy"]) == ("done", 2, 2, True)
    (tmp_path / "games" / f"{ALPHA}.sfc").write_bytes(b"rot")
    file_check.start(library.db)
    got = finished()["result"]
    assert got["hash_drift_count"] == 1 and got["hash_drift"][0]["game_name"] == ALPHA
    assert "path" not in got["hash_drift"][0]

    from core.games import tools

    entered, go = threading.Event(), threading.Event()
    real = tools._hash_on_disk

    def slow(*a):
        entered.set()
        go.wait(10)
        return real(*a)

    monkeypatch.setattr(tools, "_hash_on_disk", slow)
    file_check.start(library.db)
    assert entered.wait(10)
    assert file_check.start(library.db)["status"] == "running"  # the same one, not a second
    file_check.stop()
    go.set()
    got = finished()
    assert got["status"] == "stopped" and got["done"] == 1


def test_filling_in_details_is_about_your_games_and_can_be_paused(library: GamesLibrary, tmp_path: Path) -> None:
    import threading

    import api.games as games_api
    from api.games import actions

    src = tmp_path / "in"
    src.mkdir()
    for name in (ALPHA, "Beta Saga (Europe) (Rev 1)"):
        (src / f"{name}.sfc").write_bytes(rom_bytes_for(name))
    importer.import_folder(library.db, src, tmp_path / "games", "snes")
    asked: list[int] = []

    class Enrichment(type(library.enrichment)):
        def enrich_game(self, game_id, **kw):
            asked.append(game_id)
            assert kw == {"only_missing": True}
            library.db.set_setting("worker_paused_igdb", "1" if pause else "0")
            return {"state": "enriched"}

    library.enrichment.__class__ = Enrichment
    games_api._games_library = library
    try:
        app = Flask(__name__)
        app.register_blueprint(games_api.create_games_blueprint(), url_prefix="/api/games")
        for pause, expected in ((False, 2), (True, 1)):
            asked.clear()
            with app.test_client() as c:
                got = c.post("/api/games/enrichment/igdb/run").get_json()["services"]["igdb"]
            for t in threading.enumerate():
                if t.name.startswith("games-enrich-"):
                    t.join(20)
            assert len(asked) == expected
            assert got["progress"]["games"] == {"matched": 0, "total": 2}  # not the 3 the catalog lists
    finally:
        games_api._games_library = None
        actions._worker_running.update(igdb=False, screenscraper=False)
