"""Index a ROM collection where it sits, read-only (#2738 #2739 #2740).

A Batocera / RomM collection kept by other frontends is scanned console by
console (each platform folder mapped to its SoulSync console: the presets,
or the user's own choice), and every verified rom is recorded at the path
it already has, inside its zip or 7z if that's how it's kept. Nothing is
copied, extracted into the collection, renamed or moved: the rows are
marked external, so delete only forgets them, and redownload, upgrades and
CHD conversion leave them alone. Saves, artwork, playlists and unpacked
roms live in SoulSync's own folders.

Indexing again is safe: a file already recorded is kept, a new one is
added, and a record whose file is gone is dropped (the record, never a
file). A copy SoulSync filed itself is never replaced by an external one.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from pathlib import Path

from core.games.hashing import KEPT_CONTAINERS
from core.games.platform_folders import detect_platforms
from core.games.scanner import STATUS_VERIFIED, scan_folder
from utils.logging_config import get_logger

logger = get_logger("games_index_in_place")


def _member_of(res) -> str | None:
    """the rom inside the archive at res.path, or None for a loose file or a
    kept container (chd / rvz load as they are)"""
    if res.container_format in KEPT_CONTAINERS:
        return None
    if res.container_format == "7z" and res.archive_member:
        return str(res.archive_member)
    if res.entry_name and res.entry_name != Path(res.path).name and zipfile.is_zipfile(res.path):
        return str(res.entry_name)
    return None


def index_collection(
    library,
    root: str | Path,
    *,
    phase: Callable[[str], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict:
    db = library.db
    detected = detect_platforms(root, library.settings.platform_folder_map)
    folders = [f for f in detected["folders"] if f["system"]]
    per_system: list[dict] = []
    for n, folder in enumerate(folders, start=1):
        code = folder["system"]
        if phase is not None:
            phase(f"Indexing {folder['folder']} as {code.upper()} ({n} of {len(folders)})")
        row = {"folder": folder["folder"], "system": code, "indexed": 0, "kept": 0, "unverified": 0, "error": None}
        try:
            library.ensure_system_dat(code)
            results = scan_folder(
                db, folder["path"], code,
                exclusions=library.settings.scan_exclusions,
                progress=progress, should_stop=should_stop,
            )
        except ValueError as err:
            row["error"] = str(err)
            per_system.append(row)
            continue
        seen_kept: set[tuple] = set()
        for res in results:
            if res.status != STATUS_VERIFIED or res.rom_id is None:
                row["unverified"] += 1
                continue
            member = _member_of(res)
            hashes = res.container_hashes if res.container_format in KEPT_CONTAINERS else res.hashes
            rom_ids = [res.rom_id]
            if res.container_format in KEPT_CONTAINERS and res.game_id is not None:
                key = (res.game_id, str(res.path))
                if key in seen_kept:
                    continue
                seen_kept.add(key)
                # one chd / rvz is the whole disc: every rom of the game
                rom_ids = [r["id"] for r in db.roms_for_game(res.game_id)] or [res.rom_id]
            wrote = False
            for rom_id in rom_ids:
                wrote = db.record_external_file(
                    int(rom_id), str(res.path), archive_member=member,
                    size=hashes.size if hashes else None, sha1=hashes.sha1 if hashes else None,
                ) or wrote
            row["indexed" if wrote else "kept"] += 1
        per_system.append(row)

    # a record whose file is gone is forgotten: the record only
    forgotten = 0
    for rec in db.external_files_under(str(Path(detected["root"]))):
        if not Path(rec["path"]).exists():
            db.forget_owned_file(rec["id"])
            forgotten += 1
    return {
        "root": detected["root"],
        "systems": per_system,
        "skipped_folders": [f["folder"] for f in detected["folders"] if not f["system"]],
        "indexed": sum(r["indexed"] for r in per_system),
        "forgotten": forgotten,
    }
