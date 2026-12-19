"""Evidence for a manual import. Only the normal scanner can verify a ROM."""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from core.games.addon_headers import base_title_id
from core.games.hashing import hash_stream
from core.games.scan_filter import iter_rom_files
from core.games.systems import SYSTEM_SPECS, valid_extensions_for


def _disc(path):
    if path.suffix.lower() not in (".iso", ".xiso"):
        return None, None
    for code in ("xbox", "xbox360", "ps3"):
        title = base_title_id(path, code)
        if title:
            return code, title
    with path.open("rb") as stream:
        header = stream.read(0x10000)
    if header[28:32] == b"\xc2\x33\x9f\x3d":
        return "gc", None
    if header[24:28] == b"\x5d\x1c\x9e\xa3":
        return "wii", None
    if b"PLAYSTATION" in header[32768:32840] and b"BOOT2" in header:
        return "ps2", None
    return None, None


def _compatible(path):
    ext = path.suffix.lower()
    if ext in (".cue", ".m3u", ".ccd", ".mds", ".pkg", ".xcp", ".zip", ".7z"):
        return []
    return [s.code for s in SYSTEM_SPECS if ext in valid_extensions_for(s.code, include_archives=False)]


def review(db, root, result):
    path = result.path
    if result.reason.startswith("Matches multiple consoles"):
        return {}
    if (not result.hashes or not result.hashes.size or result.entry_index is not None
            or result.archive_member or result.container_format or path.is_symlink()):
        return {}
    systems = _compatible(path)
    if not systems:
        return {}
    try:
        code, title = _disc(path)
    except OSError:
        return {}
    if code and code not in systems:
        return {}
    if code:
        systems = [code]
    elif len(systems) == 1:
        code = systems[0]
    details = {
        "relative_path": path.relative_to(root).as_posix(),
        "compatible_systems": systems,
        "system": code,
    }
    stem = path.stem.removesuffix(".xiso")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT g.id,g.name,s.code,g.title_id FROM games g JOIN game_systems s ON s.id=g.system_id "
            "WHERE (g.name=? OR (g.system_id=(SELECT id FROM game_systems WHERE code=?) AND g.title_id=?)) "
            "AND (SELECT count(*) FROM game_roms r WHERE r.game_id=g.id)=1",
            (stem, code, title),
        ).fetchall()
    choices = [r for r in rows if r[2] in systems and not (title and r[3] and title != r[3])]
    exact = [r for r in choices if r[1] == stem]
    candidates = exact or choices
    evidence = f"Disc ID {title}. " if title else ""
    if len(candidates) == 1:
        gid, name, system, _ = candidates[0]
        details.update(game_id=gid, game_name=name, system=system)
        details["reason"] = evidence + "Likely match. This copy differs from the catalog. Check the title before importing."
    else:
        details["reason"] = evidence + "No exact match. Choose a catalog title to import this copy as unverified."
    if result.status in ("hack", "translation", "trained") or "[b" in path.name.lower():
        details["reason"] = result.reason + ". " + details["reason"]
    return details


def accept(library, folder, system, selection):
    """File a single explicitly approved loose file under a noncanonical name."""
    from core.games.importer import ImportReport, finish_moves
    from core.games.scanner import identify_path

    db = library.db
    root = Path(folder).resolve()
    rel = selection.get("relative_path")
    sha = selection.get("sha1")
    gid = selection.get("game_id")
    if (not isinstance(rel, str) or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha)
            or type(gid) is not int or gid <= 0 or Path(rel).is_absolute() or ".." in Path(rel).parts):
        raise ValueError("Choose a scanned file and a catalog game.")
    source = root / rel
    if (not root.is_dir() or not source.is_file() or source.resolve() != source or not source.is_relative_to(root)
            or source not in iter_rom_files(root, library.settings.scan_exclusions)):
        raise ValueError("File unavailable. Scan the folder again.")
    stat = source.stat()
    cache = db.scan_cache_get([str(source)], system).get(str(source))
    if not cache or cache[:2] != (stat.st_size, stat.st_mtime_ns):
        raise ValueError("The scan is stale. Scan this folder again.")
    results, _, _ = identify_path(db, db.system_id_for_code(system) or -1, system, source, cache)
    if (len(results) != 1 or results[0].status in ("verified", "addon") or not results[0].hashes
            or results[0].hashes.sha1 != sha):
        raise ValueError("This file has changed or is already verified. Scan again.")
    result = results[0]
    info = review(db, root, result)
    game = db.get_game(gid)
    if not game or game["system"] not in info.get("compatible_systems", []):
        raise ValueError("Choose a game for a compatible console.")
    roms = db.roms_for_game(gid)
    if len(roms) != 1:
        raise ValueError("Choose a single-file catalog entry. Multi-track games need a complete verified set.")
    rom_id = roms[0]["id"]
    if db.owned_file_for_rom(rom_id):
        raise ValueError("This game is already owned. Your existing copy was left untouched.")
    dest_root = Path(library.settings.library_folder).resolve()
    target = dest_root / "Unverified" / game["system"] / str(gid)
    if not target.resolve().is_relative_to(dest_root) or target.resolve().is_relative_to(root):
        raise ValueError("Choose a separate library folder.")
    target.mkdir(parents=True, exist_ok=True)
    dest = target / source.name
    try:
        out = dest.open("xb")
    except FileExistsError:
        raise ValueError("A copy already exists at this location. Nothing was overwritten.") from None
    try:
        with out, source.open("rb") as stream:
            shutil.copyfileobj(stream, out, 1024 * 1024)
        with dest.open("rb") as stream:
            hashes = hash_stream(stream)
        if hashes.sha1 != sha or hashes.size != stat.st_size:
            raise ValueError("The copy did not match the scan. Scan the source again.")
        with db.connect() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO game_owned_files(rom_id,path,size,sha1,unchecked) "
                "SELECT id,?,?,?,1 FROM game_roms WHERE id=? AND game_id=?",
                (str(dest), hashes.size, sha, rom_id, gid),
            )
            if not inserted.rowcount:
                raise ValueError("Ownership changed during import. The original was kept.")
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    report = ImportReport(imported=[(source, dest)])
    if library.settings.import_folder and root == Path(library.settings.import_folder).resolve():
        finish_moves(report, root, {source: stat}, set())
    return {"game_id": gid, "system": game["system"], "name": game["name"], "unchecked": True,
            "moved": bool(report.moved), "warnings": report.warnings}
