"""one data folder, and moving an older version's files into it.

a proxmox community script user (native install, DATABASE_PATH set to
/opt/soulsync/data/music_library.db) updated 3.7.2 -> 3.7.3. the video
database defaulted to database/ under the app folder (/opt/soulsync/database),
the update replaced that folder, and soulsync came back with a fresh empty
video_library.db: libraries, wishlist and the backups beside it, gone.
audiobooks.db, .encryption_key, api_call_history.json and player-cache/ sat
there too.

every test here builds a fake app folder and data folder under tmp_path and
names the old places with SOULSYNC_LEGACY_DATA_DIRS; nothing reads the
checkout's database/.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

import pytest

from core import data_dir as D


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    # the app's own folder is an old place too: with the real one the plain
    # checkout's test moved the files of whoever ran it into a temp folder
    monkeypatch.setattr(D, "APP_ROOT", tmp_path)
    for var in ("VIDEO_DATABASE_PATH", "AUDIOBOOK_DATABASE_PATH", "GAMES_DATABASE_PATH",
                "PLAYER_DATABASE_PATH", "CANDIDATE_STORE_PATH"):
        monkeypatch.delenv(var, raising=False)
    D.reset()
    yield
    D.reset()


def _db(path: Path, rows=("a", "b", "c"), wal_rows=()) -> None:
    """a real sqlite file; ``wal_rows`` stay in the -wal (not checkpointed)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if wal_rows:
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in wal_rows])
        conn.commit()
        # leave the -wal behind: copy the files while this connection holds
        # them, the way a crash or a kill leaves them
        snap = {s: Path(str(path) + s).read_bytes() for s in ("", "-wal") if Path(str(path) + s).exists()}
        conn.close()
        for s, data in snap.items():
            Path(str(path) + s).write_bytes(data)
        return
    conn.close()


def _rows(path) -> list:
    conn = sqlite3.connect(str(path))
    try:
        return sorted(r[0] for r in conn.execute("SELECT v FROM t"))
    finally:
        conn.close()


def _native(tmp_path, monkeypatch):
    """the proxmox layout: app folder with database/, data folder elsewhere"""
    app_db = tmp_path / "opt" / "soulsync" / "database"
    data = tmp_path / "opt" / "soulsync" / "data"
    app_db.mkdir(parents=True)
    data.mkdir(parents=True)
    (app_db / "video_database.py").write_text("# source, never moved\n")
    (app_db / "video_schema.sql").write_text("-- source\n")
    _db(data / "music_library.db")
    monkeypatch.setenv("DATABASE_PATH", str(data / "music_library.db"))
    monkeypatch.setenv(D.LEGACY_ENV, str(app_db))
    return app_db, data


# ── where things live ───────────────────────────────────────────────────────

def test_every_default_is_the_folder_of_database_path(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    data = str(tmp_path / "data")
    assert D.data_dir() == data
    assert D.video_db_path() == os.path.join(data, "video_library.db")
    assert D.audiobook_db_path() == os.path.join(data, "audiobooks.db")
    assert D.games_db_path() == os.path.join(data, "games_library.db")
    assert D.player_db_path() == os.path.join(data, "player.db")
    assert D.candidate_store_path() == os.path.join(data, "candidate_store.db")


def test_the_consumers_use_it(tmp_path, monkeypatch):
    """each place that used to say database/... now asks core/data_dir"""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    data = tmp_path / "data"
    from core import api_call_tracker, backup_bundle, sides_space
    from core.audiobook_database import resolve_db_path
    from core.automation.handlers import maintenance
    from core.player import commercials
    from core.video import backup_restore
    from core.video.collections import poster_gen
    from core.video.overlays import assets
    from database.games_database import default_path as games_path
    from database.player_database import default_path as player_path

    monkeypatch.delenv("SOULSYNC_DATA_DIR", raising=False)
    assert Path(api_call_tracker._persist_path()) == data / "api_call_history.json"
    assert Path(resolve_db_path()) == data / "audiobooks.db"
    assert Path(games_path()) == data / "games_library.db"
    assert Path(player_path()) == data / "player.db"
    assert Path(sides_space._video_db_path()) == data / "video_library.db"
    assert Path(backup_restore._db_path()) == data / "video_library.db"
    assert assets.default_root() == (data / "video_poster_assets").resolve()
    assert poster_gen.posters_root() == (data / "video_poster_assets" / "collections").resolve()
    assert commercials.cache_dir() == data / "player-cache" / "commercials"
    paths = backup_bundle.database_paths()
    assert Path(paths["video"]) == data / "video_library.db"
    assert Path(paths["audiobooks"]) == data / "audiobooks.db"
    src = Path(maintenance.__file__).read_text(encoding="utf-8")
    assert "'database/video_library.db'" not in src


def test_explicit_variables_still_win(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "data" / "music_library.db"))
    for var, name in (("VIDEO_DATABASE_PATH", "v.db"), ("AUDIOBOOK_DATABASE_PATH", "b.db"),
                      ("GAMES_DATABASE_PATH", "g.db"), ("PLAYER_DATABASE_PATH", "p.db"),
                      ("CANDIDATE_STORE_PATH", "c.db")):
        monkeypatch.setenv(var, str(tmp_path / "elsewhere" / name))
    assert D.video_db_path() == str(tmp_path / "elsewhere" / "v.db")
    assert D.audiobook_db_path() == str(tmp_path / "elsewhere" / "b.db")
    assert D.games_db_path() == str(tmp_path / "elsewhere" / "g.db")
    assert D.player_db_path() == str(tmp_path / "elsewhere" / "p.db")
    assert D.candidate_store_path() == str(tmp_path / "elsewhere" / "c.db")


def test_a_plain_checkout_keeps_database_as_its_data_folder(tmp_path, monkeypatch):
    """the live layout: DATABASE_PATH unset, everything in database/ under
    the working folder. nothing moves, every default is where it was."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    monkeypatch.delenv(D.LEGACY_ENV, raising=False)
    live = tmp_path / "database"
    _db(live / "music_library.db")
    _db(live / "video_library.db")
    (live / ".encryption_key").write_bytes(b"k" * 44)
    (live / "api_call_history.json").write_text("{}")
    assert D.data_dir() == str(live)
    assert D.video_db_path() == str(live / "video_library.db")
    # the working folder's database/ IS the data folder, so it is no old place
    assert str(live) not in D.legacy_dirs()
    before = sorted(p.name for p in live.iterdir())
    D.migrate_legacy_data([str(live)])
    D.migrate_legacy_data()
    assert sorted(p.name for p in live.iterdir()) == before
    D.refuse_fresh_db("video", live / "video_library.db")


def test_docker_layout_moves_nothing(tmp_path, monkeypatch):
    """the image sets every variable on /app/data; /app/database holds only
    the python package. the volume sees no change."""
    app_db = tmp_path / "app" / "database"
    data = tmp_path / "app" / "data"
    app_db.mkdir(parents=True)
    (app_db / "music_database.py").write_text("# source\n")
    (app_db / "games_schema.sql").write_text("-- source\n")
    _db(data / "music_library.db")
    _db(data / "video_library.db")
    _db(data / "audiobooks.db")
    (data / ".encryption_key").write_bytes(b"k" * 44)
    monkeypatch.setenv("DATABASE_PATH", str(data / "music_library.db"))
    for var, name in (("VIDEO_DATABASE_PATH", "video_library.db"), ("AUDIOBOOK_DATABASE_PATH", "audiobooks.db"),
                      ("PLAYER_DATABASE_PATH", "player.db"), ("GAMES_DATABASE_PATH", "games_library.db")):
        monkeypatch.setenv(var, str(data / name))
    monkeypatch.setenv(D.LEGACY_ENV, str(app_db))
    before = {p.name: p.stat().st_size for p in data.iterdir()}
    report = D.migrate_legacy_data()
    assert report == {"moved": [], "conflicts": [], "left": [], "errors": []}
    assert {p.name: p.stat().st_size for p in data.iterdir()} == before
    assert sorted(p.name for p in app_db.iterdir()) == ["games_schema.sql", "music_database.py"]


def test_the_dockerfile_still_sets_every_path_on_the_data_volume():
    text = (Path(__file__).resolve().parent.parent / "Dockerfile").read_text(encoding="utf-8")
    for line in ("ENV DATABASE_PATH=/app/data/music_library.db",
                 "ENV VIDEO_DATABASE_PATH=/app/data/video_library.db",
                 "ENV AUDIOBOOK_DATABASE_PATH=/app/data/audiobooks.db",
                 "ENV PLAYER_DATABASE_PATH=/app/data/player.db",
                 "ENV GAMES_DATABASE_PATH=/app/data/games_library.db"):
        assert line in text


# ── the move ────────────────────────────────────────────────────────────────

def test_the_proxmox_layout_moves_everything_into_the_data_folder(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / "video_library.db", rows=("m1", "m2"), wal_rows=("in-the-wal",))
    assert (app_db / "video_library.db-wal").stat().st_size > 0
    _db(app_db / "audiobooks.db", rows=("book",))
    _db(app_db / "games_library.db", rows=("game",))
    (app_db / ".encryption_key").write_bytes(b"K" * 44)
    (app_db / ".encryption_key.backup_20261201_000000").write_bytes(b"K" * 44)
    (app_db / "api_call_history.json").write_text('{"ts": 1}')
    _db(app_db / "video_library.db.backup_20261201_000000", rows=("old",))
    (app_db / "video_library.db.backup_20261201_000000.verified").write_text("{}")
    (app_db / "player-cache" / "commercials").mkdir(parents=True)
    (app_db / "player-cache" / "commercials" / "ad.mp4").write_bytes(b"x" * 100)
    (app_db / "video_poster_assets" / "movie" / "1").mkdir(parents=True)
    (app_db / "video_poster_assets" / "movie" / "1" / "base.jpg").write_bytes(b"jpg")

    report = D.migrate_legacy_data()

    assert report["errors"] == [] and report["conflicts"] == []
    assert _rows(data / "video_library.db") == ["in-the-wal", "m1", "m2"]
    assert _rows(data / "audiobooks.db") == ["book"]
    assert _rows(data / "games_library.db") == ["game"]
    assert (data / ".encryption_key").read_bytes() == b"K" * 44
    assert (data / ".encryption_key.backup_20261201_000000").exists()
    assert (data / "api_call_history.json").read_text() == '{"ts": 1}'
    assert _rows(data / "video_library.db.backup_20261201_000000") == ["old"]
    assert (data / "video_library.db.backup_20261201_000000.verified").exists()
    assert (data / "player-cache" / "commercials" / "ad.mp4").stat().st_size == 100
    assert (data / "video_poster_assets" / "movie" / "1" / "base.jpg").read_bytes() == b"jpg"
    # the old databases are kept, renamed, never deleted
    assert (app_db / "video_library.db.migrated").exists()
    assert _rows(app_db / "video_library.db.migrated") == ["in-the-wal", "m1", "m2"]
    assert not (app_db / "video_library.db").exists()
    assert (app_db / ".encryption_key.migrated").exists()
    # source files are not data
    assert (app_db / "video_database.py").exists() and (app_db / "video_schema.sql").exists()
    assert not (data / "video_database.py").exists()
    # the backups are listed where the video database now is
    from core.db_integrity import list_backups
    names = [os.path.basename(b["path"] if isinstance(b, dict) else b)
             for b in list_backups(str(data / "video_library.db"))]
    assert any("video_library.db.backup_20261201_000000" in n for n in names), names
    assert D.issues() == []


def test_the_move_is_idempotent(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / "video_library.db", rows=("x",))
    D.migrate_legacy_data()

    def there():
        # without the music library: a worker some earlier test left running
        # opens the one DATABASE_PATH names, and that's in here just now
        return sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")
                      if not p.name.startswith("music_library."))

    snapshot = there()
    second = D.migrate_legacy_data()
    assert second == {"moved": [], "conflicts": [], "left": [], "errors": []}
    assert there() == snapshot
    assert _rows(data / "video_library.db") == ["x"]


def test_an_explicit_variable_is_where_the_old_file_goes(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    target = tmp_path / "mnt" / "video.db"
    monkeypatch.setenv("VIDEO_DATABASE_PATH", str(target))
    _db(app_db / "video_library.db", rows=("v",))
    _db(app_db / "video_library.db.backup_20261202_000000", rows=("b",))
    D.migrate_legacy_data()
    assert _rows(target) == ["v"]
    assert _rows(tmp_path / "mnt" / "video.db.backup_20261202_000000") == ["b"]
    assert not (data / "video_library.db").exists()


def test_two_different_copies_are_never_overwritten(tmp_path, monkeypatch):
    """the state the update left: a fresh empty one in the data folder, the
    real one restored into the old place. neither is touched; both are named."""
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / "video_library.db", rows=("real", "library"))
    _db(data / "video_library.db", rows=())
    old_bytes = (app_db / "video_library.db").read_bytes()
    new_bytes = (data / "video_library.db").read_bytes()

    report = D.migrate_legacy_data()

    assert (app_db / "video_library.db").read_bytes() == old_bytes
    assert (data / "video_library.db").read_bytes() == new_bytes
    assert report["conflicts"] == [{"old": str(app_db / "video_library.db"), "new": str(data / "video_library.db")}]
    from core.help.health import check_data_folder
    found = check_data_folder()
    assert len(found) == 1 and found[0]["severity"] == "warning"
    assert str(app_db / "video_library.db") in found[0]["detail"]
    assert str(data / "video_library.db") in found[0]["detail"]


def test_two_identical_copies_retire_the_old_one(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    _db(data / "audiobooks.db", rows=("same",))
    (app_db / "audiobooks.db").write_bytes((data / "audiobooks.db").read_bytes())
    report = D.migrate_legacy_data()
    assert report["conflicts"] == []
    assert (app_db / "audiobooks.db.migrated").exists() and not (app_db / "audiobooks.db").exists()
    assert D.issues() == []


def test_a_copy_that_fails_its_check_is_not_put_in_place(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    # a file that opens and reads fine but whose integrity_check answers
    # with problems instead of "ok" (two indexes' roots swapped): only the
    # check itself can stop this one, no sqlite error will
    bad = app_db / "video_library.db"
    conn = sqlite3.connect(str(bad))
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("CREATE INDEX i ON t (v)")
    conn.executemany("INSERT INTO t VALUES (?)", [(str(n),) for n in range(50)])
    conn.execute("CREATE TABLE u (v TEXT)")
    conn.execute("CREATE INDEX j ON u (v)")
    conn.commit()
    ri = conn.execute("SELECT rootpage FROM sqlite_master WHERE name='i'").fetchone()[0]
    rj = conn.execute("SELECT rootpage FROM sqlite_master WHERE name='j'").fetchone()[0]
    conn.execute("PRAGMA writable_schema=ON")
    conn.execute("UPDATE sqlite_master SET rootpage=? WHERE name='i'", (rj,))
    conn.execute("UPDATE sqlite_master SET rootpage=? WHERE name='j'", (ri,))
    conn.commit()
    conn.close()
    assert len(_rows(bad)) == 50
    raw = bad.read_bytes()

    report = D.migrate_legacy_data()

    assert report["errors"], report
    assert not (data / "video_library.db").exists()
    assert not list(data.glob("video_library.db.migrating*"))
    assert (app_db / "video_library.db").read_bytes() == raw
    assert "integrity check" in report["errors"][0]["error"]
    assert any(i["severity"] == "error" for i in D.issues())
    # and the side refuses to start empty over it
    with pytest.raises(D.LegacyDataNotMoved):
        from database.video_database import VideoDatabase
        VideoDatabase()
    assert not (data / "video_library.db").exists()


# ── the guard ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,name", [("video", "video_library.db"), ("audiobooks", "audiobooks.db"),
                                       ("games", "games_library.db"), ("player", "player.db")])
def test_no_database_is_made_empty_while_the_real_one_is_in_the_old_place(tmp_path, monkeypatch, kind, name):
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / name, rows=("keep me",))

    def build():
        if kind == "video":
            from database.video_database import VideoDatabase
            return VideoDatabase()
        if kind == "audiobooks":
            from core.audiobook_database import AudiobookDatabase
            return AudiobookDatabase()
        if kind == "games":
            from database.games_database import GamesDatabase
            return GamesDatabase()
        from database.player_database import PlayerDatabase
        return PlayerDatabase()

    with pytest.raises(D.LegacyDataNotMoved) as err:
        build()
    assert str(app_db / name) in str(err.value)
    assert not (data / name).exists()
    from core.help.health import check_data_folder
    found = [f for f in check_data_folder() if f["severity"] == "error"]
    assert found and str(app_db / name) in found[0]["detail"]


def test_the_guard_lets_a_new_install_start(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    (app_db / "video_library.db").write_bytes(b"")     # empty: nothing to lose
    D.refuse_fresh_db("video", data / "video_library.db")
    (app_db / "video_library.db").unlink()
    D.refuse_fresh_db("video", data / "video_library.db")
    _db(data / "video_library.db")                     # already there: fine
    _db(app_db / "video_library.db")
    D.refuse_fresh_db("video", data / "video_library.db")


def test_an_explicit_path_is_never_refused(tmp_path, monkeypatch):
    """only the default path is guarded: a staged restore or a check opens
    a database at a path it names"""
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / "video_library.db")
    from database.video_database import VideoDatabase
    VideoDatabase(str(tmp_path / "scratch" / "v.db"))


# ── the encryption key ──────────────────────────────────────────────────────

def test_the_settings_never_make_a_new_key_over_one_left_in_the_app_folder(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    (app_db / ".encryption_key").write_bytes(key)
    from core.settings import ConfigManager
    cm = ConfigManager.__new__(ConfigManager)
    cm.database_path = data / "music_library.db"
    cm.config_path = tmp_path / "config" / "config.json"
    cm._fernet = None
    token = Fernet(key).encrypt(b"secret")
    assert cm._get_fernet().decrypt(token) == b"secret"
    assert not (data / ".encryption_key").exists()


# ── wiring ──────────────────────────────────────────────────────────────────

def test_the_server_moves_the_files_before_anything_opens_a_database():
    src = (Path(__file__).resolve().parent.parent / "web_server.py").read_text(encoding="utf-8")
    call = re.search(r"^_data_migration = _run_data_migration\(\)\s*$", src, re.M)
    settings = re.search(r"^from core\.settings import config_manager\s*$", src, re.M)
    staged = re.search(r"^_apply_staged_bundle\(\)\s*$", src, re.M)
    assert call and settings and staged
    assert call.start() < staged.start() < settings.start()
    assert re.search(r"^from core\.data_dir import run_startup_migration as _run_data_migration\s*$", src, re.M)


def test_system_health_runs_the_check():
    from core.help import health
    assert any(fn is health.check_data_folder for _id, _label, fn, _t in health._plan())


def test_the_suite_has_no_old_places():
    """the checkout's database/ may be a developer's live data"""
    assert os.environ.get(D.LEGACY_ENV) == ""


def test_startup_runs_once_and_never_from_a_temp_data_folder(tmp_path, monkeypatch):
    app_db, data = _native(tmp_path, monkeypatch)
    _db(app_db / "video_library.db")
    # a data folder under the system temp dir with no old places named:
    # a test's, a scratch server's. it must not pull a checkout's files.
    monkeypatch.delenv(D.LEGACY_ENV, raising=False)
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    assert D.run_startup_migration() is None
    assert (app_db / "video_library.db").exists()
    monkeypatch.setenv(D.LEGACY_ENV, str(app_db))
    assert D.run_startup_migration() is None          # once per process
    D.reset()
    report = D.run_startup_migration()
    assert report and report["moved"]
    assert _rows(data / "video_library.db") == ["a", "b", "c"]
