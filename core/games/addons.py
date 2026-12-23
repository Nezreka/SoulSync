"""catalog and shared installs for user-supplied console packages."""

import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading

from core.games.addon_headers import base_title_id, package

log = logging.getLogger(__name__)
# a slow package installer should not hold up another console or title
_locks = [threading.RLock() for _ in range(64)]
_TYPES = {"update": "000B0000", "dlc": "00000002"}
# how long a launch waits for an add-on install before starting without it
LAUNCH_WAIT_S = 20.0
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def _is_link(path):
    """a symlink or a windows junction. Path.is_junction is python 3.12+ and
    docker runs 3.11, so read the reparse tag ourselves"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == _IO_REPARSE_TAG_MOUNT_POINT


def _unlink(path):
    """drop a link itself, never what it points at"""
    if not _is_link(path):
        raise ValueError("not a link")
    try:
        os.unlink(path)
    except (IsADirectoryError, PermissionError):
        # a junction or a windows directory symlink: rmdir drops the reparse point only
        os.rmdir(path)


def base_scanned(db, system, game_id, path):
    if system not in ("ps3", "xbox360", "xbox") or not game_id:
        return
    title = base_title_id(path, system)
    if not title:
        return
    with db.connect() as conn:
        conn.execute("UPDATE games SET title_id=? WHERE id=? AND (title_id IS NULL OR title_id=?)", (title, game_id, title))
        conn.execute(
            "UPDATE game_addons SET game_id=? WHERE game_id IS NULL AND system_code=? AND title_id=? "
            "AND EXISTS (SELECT 1 FROM games WHERE id=? AND title_id=?)",
            (game_id, system, title, game_id, title),
        )
        conn.commit()


def matching_game(db, row):
    with db.connect() as conn:
        return conn.execute(
            "SELECT g.id,g.name FROM games g JOIN game_systems s ON g.system_id=s.id WHERE s.code=? AND g.title_id=? ORDER BY g.id LIMIT 1",
            (row["system_code"], row["title_id"]),
        ).fetchone()


def register(db, path, system, library=None):
    row = package(path, system)
    if not row:
        raise ValueError("not a supported package")
    if library:
        folder = Path(library) / system / "addons" / row["title_id"] / row["version"]
        folder.mkdir(parents=True, exist_ok=True)
        for key, suffix in (("path", ".pkg" if system == "ps3" else ""), ("license_path", ".rap")):
            if not row[key]:
                continue
            source = Path(row[key])
            dest = folder / (row["content_id"] + suffix)
            if source != dest.resolve():
                if dest.exists():
                    import filecmp

                    if not filecmp.cmp(source, dest, shallow=False):
                        raise ValueError("different package already in library")
                else:
                    with tempfile.TemporaryDirectory(dir=folder) as tmp:
                        copy = Path(tmp) / dest.name
                        shutil.copy2(source, copy)
                        copy.replace(dest)
            row[key] = str(dest.resolve())
    game = matching_game(db, row)
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO game_addons(game_id,system_code,kind,title_id,content_id,version,name,size,path,license_path)
            VALUES(:game_id,:system_code,:kind,:title_id,:content_id,:version,:name,:size,:path,:license_path)
            ON CONFLICT(system_code,content_id,version) DO UPDATE SET
                game_id=excluded.game_id, path=excluded.path, size=excluded.size, name=excluded.name,
                license_path=coalesce(excluded.license_path,game_addons.license_path)
        """,
            dict(row, game_id=game["id"] if game else None),
        )
        conn.commit()
    return Path(row["path"])


def _rows(db, game_id):
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM game_addons WHERE game_id=?", (game_id,)).fetchall()
    return sorted(map(dict, rows), key=lambda a: (a["kind"] == "dlc", tuple(map(int, a["version"].split("."))), a["id"]))


def _root(saves, row):
    if row["system_code"] not in ("ps3", "xbox360") or not re.fullmatch(r"[A-Z]{4}\d{5}|[A-F0-9]{8}", row["title_id"]):
        raise ValueError("invalid console identity")
    return Path(saves) / "addons" / row["system_code"] / row["title_id"]


def _target(root, row):
    return root / "game" if row["system_code"] == "ps3" else root / _TYPES[row["kind"]] / row["content_id"]


def _manifest(root):
    try:
        return json.loads((root / "installed.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        return []


def _identity(row):
    return [row["id"], row["content_id"], row["version"], row["size"], bool(row["license_path"])]


def listing(db, saves, game_id):
    rows = _rows(db, game_id)
    version = None
    items = []
    for row in rows:
        root = _root(saves, row)
        target = _target(root, row)
        installed = _identity(row) in _manifest(root) and target.exists()
        if installed and row["kind"] == "update":
            version = row["version"]
        items.append({k: row[k] for k in ("id", "name", "kind", "version", "size", "error")} | {"installed": installed})
    return {"items": items, "update_version": version, "dlc_count": sum(i["kind"] == "dlc" for i in items)}


def _install_ps3(work, row, cores, settings):
    from core.games.bios import stage_verified_bios
    from core.games.emu_host import resolve_emu_host_binary

    binary = resolve_emu_host_binary()
    core = cores.get_installed_core("rpcs3")
    if not binary or not core:
        raise ValueError("Install the RPCS3 core and game host first.")
    stage_verified_bios("ps3", settings.bios_folder, work)
    game = work / "rpcs3" / "dev_hdd0" / "game" / row["title_id"]

    def snapshot():
        return [(p.relative_to(game), p.stat().st_size, p.stat().st_mtime_ns) for p in game.rglob("*") if p.is_file()]

    before = snapshot()
    result = subprocess.run(
        [
            str(binary.resolve()),
            "--core",
            str(Path(core["installed_path"]).resolve()),
            "--rom",
            row["path"],
            "--system-dir",
            str(work.resolve()),
            "--save-dir",
            str(work.resolve()),
            "--hls-dir",
            str(work.resolve()),
        ],
        input=b'{"cmd":"stop"}\n',
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=300,
        cwd=work,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # a data-only package can install successfully but have no bootable executable
    if result.returncode not in (0, 2) or not game.is_dir() or snapshot() == before:
        raise ValueError("RPCS3 did not confirm installation. Check firmware, license and package version.")
    return game


def _build(root, selected, cores, settings):
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        work = Path(tmp)
        stage = work / "staged"
        stage.mkdir()
        game = None
        for row in selected:
            source = Path(row["path"])
            parsed = package(source, row["system_code"])
            if not parsed or any(parsed[k] != row[k] for k in ("kind", "content_id", "title_id", "version", "size")):
                raise ValueError("Package changed. Rescan the library.")
            if row["system_code"] == "ps3":
                game = _install_ps3(work, row, cores, settings)
            else:
                dest = stage / _TYPES[row["kind"]] / row["content_id"]
                dest.parent.mkdir(exist_ok=True)
                existing = root / dest.relative_to(stage)
                if existing.is_file() and _identity(row) in _manifest(root):
                    try:
                        os.link(existing, dest)
                        continue
                    except OSError:
                        pass
                shutil.copy2(source, dest)
        if game is not None:
            game.rename(stage / "game")
        (stage / "installed.json").write_text(json.dumps(list(map(_identity, selected))), encoding="utf8")
        old = work / "old"
        if root.exists():
            if _is_link(root) or not (root / "installed.json").is_file():
                raise ValueError("The shared folder contains unmanaged files. Choose a clean store.")
            root.rename(old)
        try:
            stage.rename(root)
        except OSError:
            if old.exists():
                old.rename(root)
            raise


def _attach(src, dest, token):
    dest.parent.mkdir(parents=True, exist_ok=True)
    marker = dest.with_name("." + dest.name + ".soulsync")
    if _is_link(dest):
        if dest.resolve() != src.resolve():
            raise ValueError("Existing emulator link belongs to another installation.")
        if src.exists():
            return
        _unlink(dest)
    elif dest.exists():
        if not marker.exists():
            if dest.is_dir() and not any(dest.iterdir()):
                dest.rmdir()
            else:
                raise ValueError("Existing emulator content was left untouched.")
        elif marker.read_text() == token and src.exists():
            return
        else:
            shutil.rmtree(dest)
    marker.unlink(missing_ok=True)
    if not src.exists():
        return
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(src.resolve()), str(dest.absolute()))
        else:
            dest.symlink_to(src.resolve(), target_is_directory=True)
    except OSError:
        log.warning("link unavailable, copying shared add-ons to %s", dest)
        shutil.copytree(src, dest)
        marker.write_text(token)


def _mount(root, rows, selected, system_dir):
    token = json.dumps(list(map(_identity, selected)))
    if rows[0]["system_code"] == "xbox360":
        base = system_dir / "Xenia-Edge" / "content" / "0000000000000000" / root.name
        for kind in {r["kind"] for r in rows}:
            folder = _TYPES[kind]
            _attach(root / folder, base / folder, token)
    else:
        disk = system_dir / "rpcs3" / "dev_hdd0"
        _attach(root / "game", disk / "game" / root.name, token)
        licenses = disk / "home" / "00000001" / "exdata"
        for row in selected:
            if row["license_path"]:
                license_file = Path(row["license_path"])
                if license_file.stat().st_size != 16:
                    raise ValueError("Invalid RAP license.")
                licenses.mkdir(parents=True, exist_ok=True)
                dest = licenses / (row["content_id"] + ".rap")
                if not dest.exists():
                    shutil.copy2(license_file, dest)


def install(db, saves, game_id, cores, settings, *, system_dir=None, addon_id=None, remove=False):
    """an administrator's change (raises on failure), or with ``system_dir`` a
    launch: that never raises and never waits on an install for long"""
    if system_dir is not None:
        return _launch(db, saves, game_id, cores, settings, Path(system_dir))
    return _apply(db, saves, game_id, cores, settings, addon_id=addon_id, remove=remove)


def _record(db, game_id, error):
    with db.connect() as conn:
        conn.execute("UPDATE game_addons SET error=? WHERE game_id=?", (error, game_id))
        conn.commit()


# what a launch couldn't install, until the add-ons, the emulator or the server
# change, or an admin presses Install
_failed = {}


def _rpcs3_build(cores, rows):
    if cores is None or rows[0]["system_code"] != "ps3":
        return None
    return (cores.get_installed_core("rpcs3") or {}).get("version_hash")


def _launch_build(db, saves, game_id, cores, settings):
    try:
        _apply(db, saves, game_id, cores, settings, launch=True)
    except Exception:
        log.exception("add-on install for game %s failed", game_id)


def _launch(db, saves, game_id, cores, settings, system_dir, wait=None):
    if not _rows(db, game_id):
        return
    # a pkg install runs RPCS3 and a DLC copy can be gigabytes: past the wait
    # it finishes in the background and the game starts with what's installed
    worker = threading.Thread(
        target=_launch_build, args=(db, saves, game_id, cores, settings), daemon=True, name=f"game-addons-{game_id}"
    )
    worker.start()
    worker.join(LAUNCH_WAIT_S if wait is None else wait)
    lock = _locks[game_id % len(_locks)]
    if worker.is_alive() or not lock.acquire(blocking=False):
        log.warning("add-ons for game %s are still installing, starting without the newest", game_id)
        return
    try:
        rows = _rows(db, game_id)
        root = _root(saves, rows[0])
        installed = _manifest(root)
        _mount(root, rows, [r for r in rows if _identity(r) in installed], system_dir)
    except Exception as exc:
        log.warning("add-on mount failed for game %s: %s", game_id, exc)
        _record(db, game_id, str(exc) if isinstance(exc, ValueError) else "Installation failed. Check server logs and disk access.")
    finally:
        lock.release()


def _apply(db, saves, game_id, cores, settings, *, addon_id=None, remove=False, launch=False):
    with _locks[game_id % len(_locks)]:
        rows = _rows(db, game_id)
        if addon_id is not None and not any(r["id"] == addon_id for r in rows):
            raise ValueError("Unknown add-on.")
        if not rows:
            return
        root = _root(saves, rows[0])
        if any(_root(saves, r) != root for r in rows):
            raise ValueError("Conflicting title IDs.")
        installed = _manifest(root)
        if not launch:
            with db.connect() as conn:
                conn.execute("UPDATE game_addons SET enabled=? WHERE game_id=? AND (? IS NULL OR id=?)", (int(not remove), game_id, addon_id, addon_id))
                conn.commit()
            rows = _rows(db, game_id)
        selected = [r for r in rows if r["enabled"]]
        tried = (list(map(_identity, selected)), _rpcs3_build(cores, rows))
        if launch and _failed.get(game_id) == tried:
            return  # it'll fail the same way: 20 seconds and a second RPCS3 at every start
        if addon_id is not None:
            requested = next(r for r in rows if r["id"] == addon_id)
            selected = [
                r
                for r in selected
                if r["id"] == addon_id
                or _identity(r) in installed
                or (
                    not remove
                    and requested["system_code"] == "ps3"
                    and r["kind"] == "update"
                    and (requested["kind"] == "dlc" or r["version"] <= requested["version"])
                )
            ]
        if rows[0]["system_code"] == "xbox360":
            updates = [r for r in selected if r["kind"] == "update"]
            selected = updates[-1:] + [r for r in selected if r["kind"] == "dlc"]
        error = None
        try:
            if installed != list(map(_identity, selected)) or any(not _target(root, r).exists() for r in selected):
                _build(root, selected, cores, settings)
        except Exception as exc:
            log.warning("add-on installation failed for game %s: %s", game_id, exc)
            error = str(exc) if isinstance(exc, ValueError) else "Installation failed. Check server logs and disk access."
        _record(db, game_id, error)
        if error and launch:
            _failed[game_id] = tried
        else:
            _failed.pop(game_id, None)
        if error and not launch:
            raise ValueError(error)


def file_download(db, download, source, library):
    """quarantine in place so a rejected download never enters the library."""
    from core.games.scan_filter import iter_rom_files

    system = download["system_code"]
    game = db.get_game(download["game_id"])
    paths = []
    try:
        if not game or game["system"] != system or not game.get("title_id"):
            raise ValueError("missing base game")
        for path in iter_rom_files(source):
            if path.is_symlink() or not path.resolve().is_relative_to(source.resolve()):
                raise ValueError("invalid package path")
            row = package(path, system)
            if not row or row["title_id"] != game["title_id"]:
                raise ValueError("wrong title or invalid package")
            paths.append(path)
        if not paths:
            raise ValueError("no supported packages")
        for path in paths:
            register(db, path, system, library)
    except (ValueError, OSError) as exc:
        log.warning("quarantined add-on download %s: %s", download["id"], exc)
        db.update_download(
            download["id"],
            {
                "status": "failed",
                "verification_status": "quarantined",
                "error": "Add-on verification failed. Quarantined in the download folder.",
            },
        )
        return {"outcome": "quarantined"}
    db.update_download(
        download["id"],
        {
            "status": "completed",
            "progress": 100,
            "verification_status": "verified",
            "error": None,
        },
    )
    return {"outcome": "completed", "addons": len(paths)}
