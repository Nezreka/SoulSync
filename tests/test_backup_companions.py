"""the player and audiobook databases are backed up with the music one."""

import os
import sqlite3

import pytest

from core import backup_companions as bc
from core import db_integrity as dbi


@pytest.fixture(autouse=True)
def _no_shared_games_db(monkeypatch):
    """the suite points GAMES_DATABASE_PATH at one shared games db; once any
    games test made that file, it joined every list here. a test that wants a
    games db sets its own"""
    monkeypatch.delenv("GAMES_DATABASE_PATH", raising=False)


def _db(path):
    with sqlite3.connect(str(path)) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1)")


def test_each_companion_gets_a_verified_backup_and_its_own_rotation(tmp_path, monkeypatch):
    player, books = tmp_path / "player.db", tmp_path / "books" / "audiobooks.db"
    books.parent.mkdir()
    _db(player)
    _db(books)
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(player))
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(books))
    # the key file sits beside the music database: the suite's shared one
    # may have a key another test left there, which joined these results
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    assert sorted(n for n, _ in bc.companion_databases()) == ["audiobooks", "player"]
    out = []
    for n in range(1, 5):
        out = bc.backup_companions(f"202611{n:02d}_010203", 2)
    assert [r["ok"] for r in out] == [True, True]
    assert {r["name"]: r["file"] for r in out} == {
        "player": "player.db.backup_20261104_010203", "audiobooks": "audiobooks.db.backup_20261104_010203"}
    for db in (player, books):
        kept = dbi.list_backups(str(db))
        assert len(kept) == 2 and all(dbi.is_healthy(k) for k in kept)
        assert not any(os.path.exists(k + "-wal") for k in kept)


def test_a_missing_companion_is_skipped_and_a_broken_one_is_said_not_raised(tmp_path, monkeypatch):
    player = tmp_path / "player.db"
    player.write_bytes(b"this is not a database" * 40)
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(player))
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(tmp_path / "nope" / "audiobooks.db"))
    # the key file sits beside the music database: the suite's shared one
    # may have a key another test left there, which joined these results
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    assert [n for n, _ in bc.companion_databases()] == ["player"]
    out = bc.backup_companions("20261101_010203", 5)
    assert len(out) == 1 and out[0]["ok"] is False and out[0]["error"]
    assert dbi.list_backups(str(player)) == [], "a corrupt database never becomes a backup"


def test_the_default_audiobook_database_only_counts_beside_the_music_one(tmp_path, monkeypatch):
    """its default path is under the working folder: a music database that is
    somewhere else (a test's) must not back up whatever sits there"""
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    monkeypatch.delenv("PLAYER_DATABASE_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "database").mkdir()
    _db(tmp_path / "database" / "audiobooks.db")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "elsewhere" / "music_library.db"))
    assert bc.companion_databases() == []
    monkeypatch.setenv("DATABASE_PATH", os.path.join("database", "music_library.db"))
    assert [n for n, _ in bc.companion_databases()] == ["audiobooks"]


# ── the key file, and restoring a companion ───────────────────────────────

def _set(path, value):
    with sqlite3.connect(str(path)) as c:
        c.execute("DELETE FROM t")
        c.execute("INSERT INTO t VALUES (?)", (value,))


def _get(path):
    with sqlite3.connect(str(path)) as c:
        return c.execute("SELECT x FROM t").fetchone()[0]


def test_the_key_file_is_copied_with_a_backup_and_only_the_newest_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(tmp_path / "none" / "player.db"))
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    assert bc.backup_key_file("20261101_010203")["ok"] is False        # no key yet: said, not raised
    key = tmp_path / ".encryption_key"
    key.write_bytes(b"secret-key")
    for n in range(1, 9):
        out = bc.backup_companions(f"202611{n:02d}_010203", 5)
    assert out == [{"name": "key", "ok": True, "file": ".encryption_key.backup_20261108_010203", "size_bytes": 10}]
    copies = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".encryption_key.backup_"))
    assert len(copies) == bc.KEY_KEEP and copies[-1].endswith("20261108_010203")
    assert (tmp_path / copies[0]).read_bytes() == b"secret-key" and key.read_bytes() == b"secret-key"


def test_a_companion_is_restored_and_what_was_there_is_kept(tmp_path, monkeypatch):
    player = tmp_path / "player.db"
    _db(player)
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(player))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    _set(player, "at backup time")
    backup = bc.backup_companions("20261101_010203", 5)[0]["file"]
    _set(player, "changed since")
    seen = bc.companions_overview()
    assert seen[0]["name"] == "player" and seen[0]["backups"][0]["filename"] == backup
    out = bc.restore_companion("player", backup)
    assert _get(player) == "at backup time"
    assert _get(tmp_path / out["safety_copy"]) == "changed since", "the way back is kept"
    assert dbi.list_backups(str(player)) == [str(tmp_path / backup)], "and it is not a rolling backup"


def test_a_companion_restore_that_should_not_happen_changes_nothing(tmp_path, monkeypatch):
    import pytest
    player = tmp_path / "player.db"
    _db(player)
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(player))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    _set(player, "live")
    good = bc.backup_companions("20261101_010203", 5)[0]["file"]
    newer = bc.backup_companions("20261102_010203", 5)[0]["file"]
    with sqlite3.connect(str(tmp_path / newer)) as c:
        c.execute("PRAGMA user_version = 99")
    broken = tmp_path / "player.db.backup_20261103_010203"
    broken.write_bytes(b"not a database at all" * 30)
    for name, filename, status in (("nope", good, 404), ("player", "player.db.backup_20200101_000000", 404),
                                   ("player", "../" + good + "x", 404), ("player", broken.name, 409),
                                   ("player", newer, 409)):
        with pytest.raises(bc.CompanionRestoreError) as err:
            bc.restore_companion(name, filename)
        assert err.value.status == status, (name, filename)
    assert _get(player) == "live"
    assert not [p for p in tmp_path.iterdir() if ".pre-restore_" in p.name], "nothing was set aside for a restore that never ran"


def test_the_games_database_rides_along(tmp_path, monkeypatch):
    """the games library (what's owned and verified, wishlist, play time,
    save state records) had no backup at all"""
    from core.backup_companions import backup_companions, companion_databases

    games = tmp_path / "games_library.db"
    _db(games)
    monkeypatch.setenv("GAMES_DATABASE_PATH", str(games))
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(tmp_path / "none" / "player.db"))
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    assert ("games", str(games)) in companion_databases()
    res = {r["name"]: r for r in backup_companions("20261215_070000", 5)}
    assert res["games"]["ok"] is True
    assert (tmp_path / res["games"]["file"]).exists()


def test_the_default_games_database_only_counts_beside_the_music_one(tmp_path, monkeypatch):
    from core.backup_companions import companion_databases

    monkeypatch.delenv("GAMES_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "elsewhere" / "music_library.db"))
    assert "games" not in dict(companion_databases())


def _games_with_saves(tmp_path, monkeypatch):
    games = tmp_path / "games_library.db"
    saves = tmp_path / "my saves"
    with sqlite3.connect(str(games)) as c:
        c.execute("CREATE TABLE game_settings (key TEXT PRIMARY KEY, value TEXT)")
        c.execute("INSERT INTO game_settings VALUES ('saves_folder', ?)", (str(saves),))
    (saves / "sram" / "profile_1").mkdir(parents=True)
    (saves / "sram" / "profile_1" / "game_7.srm").write_bytes(b"\x01" * 8192)
    (saves / "states").mkdir()
    (saves / "states" / "big.state").write_bytes(b"\x02" * 100)
    monkeypatch.setenv("GAMES_DATABASE_PATH", str(games))
    monkeypatch.setenv("PLAYER_DATABASE_PATH", str(tmp_path / "none" / "player.db"))
    monkeypatch.delenv("AUDIOBOOK_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    return games, saves


def test_game_saves_ride_along_zipped_and_rotated(tmp_path, monkeypatch):
    """in-game saves were only copied inside their own folder: a lost drive
    took them and their backups both"""
    import zipfile

    _games_with_saves(tmp_path, monkeypatch)
    res = {}
    for n in range(1, 4):
        res = {r["name"]: r for r in bc.backup_companions(f"202612{n:02d}_010203", 2)}
    assert res["game_saves"]["ok"] is True
    kept = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("games_saves.zip.backup_"))
    assert kept == ["games_saves.zip.backup_20261202_010203", "games_saves.zip.backup_20261203_010203"]
    with zipfile.ZipFile(tmp_path / kept[-1]) as z:
        assert z.namelist() == ["sram/profile_1/game_7.srm"]  # states left out
        assert z.read("sram/profile_1/game_7.srm") == b"\x01" * 8192
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".part")]


def test_no_saves_says_nothing_and_a_failure_is_said_not_raised(tmp_path, monkeypatch):
    _games_with_saves(tmp_path, monkeypatch)
    import shutil

    shutil.rmtree(tmp_path / "my saves" / "sram")
    assert bc.backup_game_saves("20261215_010203", 5) is None
    (tmp_path / "my saves" / "sram").mkdir()
    (tmp_path / "my saves" / "sram" / "a.srm").write_bytes(b"x")
    monkeypatch.setattr(dbi, "room_for", lambda *a, **k: "Not enough free space")
    out = bc.backup_game_saves("20261215_010203", 5)
    assert out == {"name": "game_saves", "ok": False, "error": "Not enough free space"}


def test_every_consoles_saves_are_in_the_backup(tmp_path, monkeypatch):
    """only sram/ was: the PS2's memory card, and what a PS3 or an Xbox 360
    keeps on its own disk, were lost with the drive"""
    import zipfile

    _, saves = _games_with_saves(tmp_path, monkeypatch)
    wanted = [
        "bios_staging/ps2/pcsx2/memcards/Mcd001.ps2",
        "bios_staging/dc/dc/vmu_save_A1.bin",
        "sram/profile_1/User/GC/USA/Card A/01-GALE-SuperSmashBros.gci",
        "sram/profile_3/Final Fantasy X (USA).ps2",
        "systems/profile_1/ps3/rpcs3/dev_hdd0/home/00000001/savedata/BLUS30000/PARAM.SFO",
        "systems/profile_1/ps3/rpcs3/dev_hdd0/home/00000001/trophy/NPWR00001_00/TROPUSR.DAT",
        "systems/profile_1/xbox360/Xenia-Edge/content/E030000000000001/4D5307E6/00000001/save/data",
        "systems/profile_1/xbox360/Xenia-Edge/content/E030000000000001/FFFE07D1/00010000/E030000000000001/Account",
        "systems/profile_1/xbox360/Xenia-Edge/content/E030000000000001/4D5307E6/Headers/00000001/save.header",
    ]
    left_out = [
        "bios_staging/ps2/pcsx2/bios/scph39001.bin",
        "sram/profile_1/User/Cache/Shaders/big.cache",
        "sram/profile_1/User/Logs/dolphin.log",
        "systems/profile_1/ps3/rpcs3/dev_hdd0/game/BLUS30000/USRDIR/EBOOT.BIN",
        "systems/profile_1/xbox360/Xenia-Edge/cache/4D5307E6/shaders.bin",
        "systems/profile_1/xbox360/Xenia-Edge/content/0000000000000000/4D5307E6/00000002/dlc",
        "systems/profile_1/xbox/xemu/xbox_hdd.qcow2",
    ]
    for name in wanted + left_out:
        (saves / name).parent.mkdir(parents=True, exist_ok=True)
        (saves / name).write_bytes(name.encode())
    out = bc.backup_game_saves("20261223_010203", 5)
    assert out["ok"] is True and "skipped" not in out
    with zipfile.ZipFile(tmp_path / out["file"]) as z:
        assert sorted(z.namelist()) == sorted([*wanted, "sram/profile_1/game_7.srm"])
        assert z.read(wanted[0]) == wanted[0].encode()


def test_a_save_a_running_game_holds_costs_the_others_nothing(tmp_path, monkeypatch):
    import builtins
    import zipfile

    _, saves = _games_with_saves(tmp_path, monkeypatch)
    held = saves / "sram" / "profile_1" / "held.ps2"
    held.write_bytes(b"in use")
    real_open = builtins.open

    def locked(file, *a, **k):
        if str(file).endswith("held.ps2"):
            raise PermissionError(13, "in use by another process")
        return real_open(file, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", locked)
        out = bc.backup_game_saves("20261223_010203", 5)
    assert out["ok"] is True and out["skipped"] == ["sram/profile_1/held.ps2"]
    with zipfile.ZipFile(tmp_path / out["file"]) as z:
        assert z.namelist() == ["sram/profile_1/game_7.srm"]
    # and when nothing at all can be read, that isn't a backup
    (saves / "sram" / "profile_1" / "game_7.srm").unlink()
    with monkeypatch.context() as m:
        m.setattr(builtins, "open", locked)
        out = bc.backup_game_saves("20261223_010204", 5)
    assert out["ok"] is False and "none of the saves" in out["error"]
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".part") or "010204" in p.name]
