"""profile pictures, playlist covers and game saves move into the data folder.

they lived under the app folder: storage/avatars, storage/playlist_covers
(not on a docker volume either, so a container recreate lost them) and
config/games_saves. an update that replaces the app folder took them. at
start they're copied into the data folder (checked, the old folder renamed
.migrated, never deleted, never merged over something different), and the
games db's stored save paths still find their files afterwards.

every layout here is fake, under tmp_path, named with the
SOULSYNC_LEGACY_*_DIRS variables; nothing reads the checkout.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from core import data_dir as D


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in ("SOULSYNC_AVATAR_DIR", "SOULSYNC_PLAYLIST_COVER_DIR", "GAMES_DATABASE_PATH",
                "VIDEO_DATABASE_PATH", "AUDIOBOOK_DATABASE_PATH", "PLAYER_DATABASE_PATH"):
        monkeypatch.delenv(var, raising=False)
    D.reset()
    yield
    D.reset()


def _layout(tmp_path, monkeypatch, data_name="data"):
    app = tmp_path / "opt" / "soulsync"
    data = app / data_name if data_name != "database" else app / "database"
    (app / "database").mkdir(parents=True)
    data.mkdir(parents=True, exist_ok=True)
    (app / "storage" / "avatars").mkdir(parents=True)
    (app / "storage" / "avatars" / "profile-1.webp").write_bytes(b"face")
    (app / "storage" / "playlist_covers").mkdir(parents=True)
    (app / "storage" / "playlist_covers" / "user-2.webp").write_bytes(b"cover")
    (app / "storage" / "image_cache").mkdir(parents=True)
    (app / "storage" / "image_cache" / "x.jpg").write_bytes(b"cache")
    sram = app / "config" / "games_saves" / "sram" / "profile_1"
    sram.mkdir(parents=True)
    (sram / "game_3.srm").write_bytes(b"battery save")
    (app / "config" / "config.json").write_text("{}")
    (app / "config" / "cores").mkdir()
    monkeypatch.setenv("DATABASE_PATH", str(data / "music_library.db"))
    monkeypatch.setenv(D.LEGACY_ENV, str(app / "database"))
    monkeypatch.setenv(D.LEGACY_APP_ENV, str(app))
    return app, data


def test_the_app_folders_user_data_is_copied_into_the_data_folder(tmp_path, monkeypatch):
    app, data = _layout(tmp_path, monkeypatch)
    report = D.migrate_legacy_data()
    assert report["errors"] == [] and report["conflicts"] == []
    assert (data / "avatars" / "profile-1.webp").read_bytes() == b"face"
    assert (data / "playlist_covers" / "user-2.webp").read_bytes() == b"cover"
    assert (data / "games_saves" / "sram" / "profile_1" / "game_3.srm").read_bytes() == b"battery save"
    # the originals are kept, renamed, never deleted
    assert (app / "storage" / "avatars.migrated" / "profile-1.webp").read_bytes() == b"face"
    assert (app / "storage" / "playlist_covers.migrated" / "user-2.webp").exists()
    assert (app / "config" / "games_saves.migrated" / "sram" / "profile_1" / "game_3.srm").exists()
    # app config and caches stay where they are
    assert (app / "config" / "config.json").exists() and (app / "config" / "cores").is_dir()
    assert (app / "storage" / "image_cache" / "x.jpg").exists()
    assert not (data / "image_cache").exists() and not (data / "config.json").exists()
    assert D.avatar_dir() == str(data / "avatars")
    assert D.playlist_cover_dir() == str(data / "playlist_covers")
    # idempotent
    assert D.migrate_legacy_data() == {"moved": [], "conflicts": [], "left": [], "errors": []}


def test_the_live_checkout_layout_resolves_afterwards(tmp_path, monkeypatch):
    """DATABASE_PATH unset: database/ is the data folder, storage/ and
    config/ are its siblings. they're copied into database/, and every
    consumer, the saves included, finds them there."""
    app, data = _layout(tmp_path, monkeypatch, data_name="database")
    monkeypatch.chdir(app)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    old_srm = str((app / "config" / "games_saves" / "sram" / "profile_1" / "game_3.srm").resolve())
    assert D.data_dir() == str(app / "database")
    D.migrate_legacy_data()
    assert (app / "database" / "avatars" / "profile-1.webp").exists()
    assert (app / "database" / "games_saves" / "sram" / "profile_1" / "game_3.srm").exists()
    assert (app / "config" / "config.json").exists()
    # a save path the games db stored before the copy still loads
    found = D.remap_saved_path(old_srm, app / "database" / "games_saves")
    assert found.read_bytes() == b"battery save"


def test_a_stored_save_path_loads_after_the_move(tmp_path, monkeypatch):
    """the games db keeps absolute paths; read_sram finds the file in the
    new folder (the wiring, not only the helper)"""
    app, data = _layout(tmp_path, monkeypatch)
    old_srm = str((app / "config" / "games_saves" / "sram" / "profile_1" / "game_3.srm").resolve())
    D.migrate_legacy_data()

    class _Db:
        def __init__(self):
            self.conn = sqlite3.connect(":memory:")
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("CREATE TABLE game_saves (profile_id, game_id, sram_path, size, sha256, updated_at)")
            self.conn.execute("INSERT INTO game_saves VALUES (1, 3, ?, 12, 'x', 'now')", (old_srm,))

        def connect(self):
            return self.conn

    from core.games.saves import GamesSaveManager
    mgr = GamesSaveManager(_Db(), settings=None, saves_dir=data / "games_saves")
    assert mgr.read_sram(1, 3) == b"battery save"


def test_two_different_folders_are_never_merged(tmp_path, monkeypatch):
    app, data = _layout(tmp_path, monkeypatch)
    (data / "avatars").mkdir()
    (data / "avatars" / "profile-9.webp").write_bytes(b"newer face")
    report = D.migrate_legacy_data()
    assert (app / "storage" / "avatars" / "profile-1.webp").read_bytes() == b"face"
    assert sorted(p.name for p in (data / "avatars").iterdir()) == ["profile-9.webp"]
    assert any(c["old"] == str(app / "storage" / "avatars") for c in report["conflicts"])
    from core.help.health import check_data_folder
    found = [f for f in check_data_folder() if str(app / "storage" / "avatars") in f["detail"]]
    assert found and found[0]["severity"] == "warning"


def test_an_empty_folder_a_newer_start_made_is_filled(tmp_path, monkeypatch):
    app, data = _layout(tmp_path, monkeypatch)
    (data / "avatars").mkdir()
    report = D.migrate_legacy_data()
    assert (data / "avatars" / "profile-1.webp").read_bytes() == b"face"
    assert report["conflicts"] == []


def test_no_room_means_skipped_and_the_old_folder_stays_in_use(tmp_path, monkeypatch):
    app, data = _layout(tmp_path, monkeypatch)
    import shutil

    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda p: real(p)._replace(free=10))
    report = D.migrate_legacy_data()
    assert not (data / "avatars").exists()
    assert (app / "storage" / "avatars" / "profile-1.webp").exists()
    assert any(x.get("note") == "no room to copy" for x in report["left"])
    assert D.avatar_dir() == str(app / "storage" / "avatars")
    assert any(i["id"].startswith("data_dir.room.") for i in D.issues())


def test_a_picked_saves_folder_is_left_alone(tmp_path, monkeypatch):
    app, data = _layout(tmp_path, monkeypatch)
    conn = sqlite3.connect(str(data / "games_library.db"))
    conn.execute("CREATE TABLE game_settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("INSERT INTO game_settings VALUES ('saves_folder', '/mnt/saves')")
    conn.commit()
    conn.close()
    D.migrate_legacy_data()
    assert (app / "config" / "games_saves" / "sram" / "profile_1" / "game_3.srm").exists()
    assert not (data / "games_saves").exists()


def test_docker_paths(tmp_path, monkeypatch):
    """docker: /app/data is the data volume. avatars and covers were in
    /app/storage (no volume); game saves in /app/config (a volume)"""
    monkeypatch.setenv("DATABASE_PATH", "/app/data/music_library.db")
    monkeypatch.setenv(D.LEGACY_APP_ENV, "")
    assert D.avatar_dir().replace("\\", "/") == "/app/data/avatars"
    assert D.playlist_cover_dir().replace("\\", "/") == "/app/data/playlist_covers"
    assert D.data_path("games_saves").replace("\\", "/") == "/app/data/games_saves"


def test_the_consumers_use_it(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    monkeypatch.setenv(D.LEGACY_APP_ENV, "")
    data = tmp_path / "data"
    from api import profile_admin
    from core import backup_bundle, backup_companions
    from core.playlists import user_playlists
    from core.settings import config_manager

    assert Path(profile_admin._avatar_dir()) == data / "avatars"
    assert Path(user_playlists.cover_dir(str(config_manager.base_dir), mkdir=False)) == data / "playlist_covers"
    assert Path(user_playlists.cover_dir(None, mkdir=False)) == data / "playlist_covers"
    dirs = backup_bundle.artwork_dirs()
    assert Path(dirs["avatars"]) == data / "avatars" and Path(dirs["playlist_covers"]) == data / "playlist_covers"
    # conftest gives each test its own saves folder through games_saves_dir
    assert backup_companions._game_saves_folder(str(tmp_path / "none.db")) == D.games_saves_dir()

    class _Settings:
        saves_folder = None

    from core.games.saves import GamesSaveManager
    monkeypatch.setattr(D, "games_saves_dir", lambda: str(data / "games_saves"))
    assert GamesSaveManager(None, _Settings()).saves_dir == data / "games_saves"


def test_the_suite_has_no_old_app_folders():
    assert os.environ.get(D.LEGACY_APP_ENV) == ""
