"""Import/organize: file verified dumps into the library under DAT names.

Only verified files are imported (docs/design-games.md §11 P0). A
classified file — bad dump, hack, translation, trained, unknown — is
reported with its classification and left where it is; import never
renames an unverified file into a canonical name, because the canonical
name is a claim that the bytes verified.
"""

from __future__ import annotations

import shutil
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from core.games.cue_sheets import STATUS_SHEET
from core.games.cue_sheets import attach as attach_sheets
from core.games.cue_sheets import place
from core.games.hashing import KEPT_CONTAINERS, SNES_HEADER_SIZE, extract_7z_member, hash_stream, keep_7z_open
from core.games.scanner import STATUS_VERIFIED, ScanResult, scan_folder
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_importer")
_IMPORT_LOCK = threading.Lock()


@dataclass
class ImportReport:
    """What an import did, in full — nothing is silently dropped."""

    moved: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    imported: list[tuple[Path, Path]] = field(default_factory=list)
    already_present: list[Path] = field(default_factory=list)
    skipped: list[ScanResult] = field(default_factory=list)
    failed: list[tuple[ScanResult, str]] = field(default_factory=list)
    # the games this run filed for the first time: their details and art are
    # looked up right after, not when the library page next lists them
    new_game_ids: list[int] = field(default_factory=list)


def _destination(library_root: Path, rom_name: str) -> Path:
    """The library path for a canonical rom name, proven contained.

    DAT ingest already refuses rom names that are not bare filenames;
    this is the second wall — resolve the destination and refuse if it
    lands anywhere but directly inside the library root.
    """
    root = library_root.resolve()
    dest = (root / rom_name).resolve()
    if dest.parent != root:
        raise ValueError(f"rom name {rom_name!r} would file outside the library root")
    return dest


def _copy_content(source: BinaryIO, dest: Path, strip_header: bool) -> None:
    """Stream ROM content to ``dest``, dropping a copier header if asked.

    When verification matched the header-stripped hashes, the filed
    copy omits the 512-byte header so the library copy itself hashes
    exactly to the DAT entry (the canonical name describes the
    headerless dump).
    """
    if strip_header:
        skipped = source.read(SNES_HEADER_SIZE)
        if len(skipped) != SNES_HEADER_SIZE:
            raise ValueError("content shorter than its copier header")
    with dest.open("wb") as out:
        shutil.copyfileobj(source, out)


def _canonical_filename(result: ScanResult) -> str:
    if result.container_format == "chd":
        return f"{result.game_name or Path(str(result.rom_name)).stem}.chd"
    if result.container_format == "rvz":
        # a GameCube / Wii disc kept compressed, under its own extension
        return f"{result.game_name or Path(str(result.rom_name)).stem}{Path(result.path).suffix.lower()}"
    return str(result.rom_name)


def _expected_file_hashes(result: ScanResult):
    if result.container_format in KEPT_CONTAINERS:
        return result.container_hashes
    return result.hashes


def _file_verified_content(result: ScanResult, dest: Path) -> Path:
    """Copy one verified result's ROM content under its canonical name.

    A loose file is copied as-is. A verified CHD is copied as
    ``<game_name>.chd``. A rom that arrived inside a zip or 7z is
    extracted to the canonical name. As a belt-and-braces check the
    filed copy is re-hashed and compared against the verified hashes —
    a mismatch removes the copy and fails the file rather than filing
    bytes that never verified.
    """
    if dest.exists():
        raise FileExistsError("A file already exists at the destination.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    # it has its name once it's whole: a copy the server stopped in the middle
    # of sat in the library under the game's name, and was never filed again
    part = dest.with_name(f"{dest.name}.part")
    try:
        _extract(result, part)
        expected = _expected_file_hashes(result)
        if expected is not None:
            with part.open("rb") as filed:
                filed_hashes = hash_stream(filed)
            if (filed_hashes.sha1, filed_hashes.md5, filed_hashes.crc32, filed_hashes.size) != (
                expected.sha1, expected.md5, expected.crc32, expected.size,
            ):
                raise ValueError("filed bytes do not match the verified hashes — copy removed")
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def _extract(result: ScanResult, dest: Path) -> None:
    """Stream one verified result's content out to ``dest``."""
    if result.container_format in KEPT_CONTAINERS:
        with result.path.open("rb") as source:
            _copy_content(source, dest, False)
    elif result.container_format == "7z" and result.archive_member:
        extract_7z_member(
            result.path,
            result.archive_member,
            dest,
            strip_header=result.strip_header,
        )
    elif zipfile.is_zipfile(result.path):
        with zipfile.ZipFile(result.path) as archive:
            infos = archive.infolist()
            if result.entry_index is not None:
                info = infos[result.entry_index]
                if info.filename != result.entry_name:
                    raise ValueError(
                        f"zip entry {result.entry_index} is {info.filename!r}, "
                        f"not the scanned {result.entry_name!r}"
                    )
            else:
                info = archive.getinfo(result.entry_name)
            with archive.open(info) as source:
                _copy_content(source, dest, result.strip_header)
    else:
        with result.path.open("rb") as source:
            _copy_content(source, dest, result.strip_header)


def _record_owned(
    db: GamesDatabase, result: ScanResult, dest: Path, hashes=None
) -> None:
    """Note the filed copy in the catalog DB (owned vs missing, P1a)."""
    if result.rom_id is None:
        return
    hashes = hashes if hashes is not None else _expected_file_hashes(result)
    try:
        if result.container_format in KEPT_CONTAINERS and result.game_id is not None:
            game_roms = db.roms_for_game(result.game_id)
            if game_roms:
                for rom_row in game_roms:
                    db.record_owned_file(
                        rom_row["id"],
                        str(dest),
                        size=hashes.size if hashes else None,
                        sha1=hashes.sha1 if hashes else None,
                    )
                return
        db.record_owned_file(
            result.rom_id,
            str(dest),
            size=hashes.size if hashes else None,
            sha1=hashes.sha1 if hashes else None,
        )
    except Exception:
        logger.exception("Could not record owned file for rom %s", result.rom_name)


def _library_copy_hashes(result: ScanResult, dest: Path):
    """The existing library copy's hashes, when they ARE the verified ones."""
    expected = _expected_file_hashes(result)
    if expected is None:
        return None
    try:
        with dest.open("rb") as filed:
            copy_hashes = hash_stream(filed)
    except OSError:
        return None
    if (copy_hashes.sha1, copy_hashes.md5, copy_hashes.crc32, copy_hashes.size) != (
        expected.sha1, expected.md5, expected.crc32, expected.size,
    ):
        return None
    return copy_hashes


def finish_moves(report, root, snapshots, keep):
    """Remove only unchanged inbox originals after every copy was recorded."""
    for path in dict.fromkeys(src for src, _ in report.imported):
        if path in keep or path not in snapshots:
            continue
        try:
            before = snapshots[path]
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("outside the import folder")
            after = path.stat()
            if (not before or not before.st_ino or not after.st_ino
                    or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                    (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
                raise ValueError("file changed during import")
            path.unlink()
            report.moved.append(path)
        except (OSError, ValueError) as exc:
            report.warnings.append(f"Kept {path.name}: {exc}")


def _move_candidates(results):
    snapshots = {}
    keep = set()
    members = {}
    for row in results:
        path = row.path
        if row.status not in (STATUS_VERIFIED, STATUS_SHEET) or row.container_format == "7z":
            keep.add(path)
            continue
        if row.entry_index is not None:
            members.setdefault(path, set()).add(row.entry_index)
        if path not in snapshots:
            try:
                snapshots[path] = path.stat()
            except OSError:
                keep.add(path)
    # A ZIP can include things the scanner omits, including manuals.
    for path, scanned in members.items():
        try:
            with zipfile.ZipFile(path) as archive:
                if scanned != {i for i, item in enumerate(archive.infolist()) if not item.is_dir()}:
                    keep.add(path)
        except (OSError, zipfile.BadZipFile):
            keep.add(path)
    return snapshots, keep


def file_sheet(sheet: ScanResult, filed_at: dict, report: ImportReport, keep: set) -> None:
    """File a cue sheet beside its tracks, naming them as they were filed.
    Only when every track is in the library in one folder; otherwise the
    sheet stays where it is and the report says why."""
    from core.games.cue_sheets import place, rewrite, track_names

    tracks = sheet.sheet_tracks or []
    dests = [filed_at.get(place(t)) for t in tracks]
    if not tracks or any(d is None for d in dests):
        keep.add(sheet.path)
        report.warnings.append(f"Kept {sheet.path.name}: not every track it names was filed.")
        return
    folders = {d.parent for d in dests}
    if len(folders) != 1:
        keep.add(sheet.path)
        report.warnings.append(f"Kept {sheet.path.name}: its tracks were filed in different folders.")
        return
    text = sheet.sheet_text or ""
    names = track_names(text)
    if len(names) != len(dests):
        keep.add(sheet.path)
        report.warnings.append(f"Kept {sheet.path.name}: it could not be read again.")
        return
    renames = {n.replace("\\", "/").rsplit("/", 1)[-1].lower(): d.name for n, d in zip(names, dests, strict=True)}
    folder = folders.pop()
    stem = sheet.game_name or dests[0].stem
    if "/" in stem or "\\" in stem or stem in (".", ".."):
        stem = dests[0].stem
    dest = folder / f"{stem}{Path(sheet.archive_member or sheet.entry_name or sheet.path.name).suffix.lower()}"
    body = rewrite(text, renames)
    try:
        if dest.exists():
            keep.add(sheet.path)
            if dest.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") == body.replace("\r\n", "\n"):
                report.already_present.append(dest)
            else:
                report.warnings.append(f"Kept {sheet.path.name}: a different {dest.name} is already in the library.")
            return
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_text(body, encoding="utf-8", newline="")
        tmp.replace(dest)
    except OSError as exc:
        keep.add(sheet.path)
        report.failed.append((sheet, f"could not file the cue sheet: {exc}"))
        return
    report.imported.append((sheet.path, dest))


def import_folder(
    db: GamesDatabase,
    source_folder: str | Path,
    library_root: str | Path,
    system: str = "snes",
    *,
    exclusions=None,
    move=False,
    template: str | None = None,
    colon_replacement: str = "delete",
) -> ImportReport:
    """Scan a source folder and file every verified dump into the library.

    With a ``template`` a game is filed where a download of it would be
    ("$system/$rom" and the like), without one straight into the root. Each file is
    imported in isolation: one failing copy lands in the report's
    ``failed`` list with its reason and never aborts the run or hides
    what the other files did.
    """
    # one at a time: two imports of one folder wrote the same file together
    with _IMPORT_LOCK, keep_7z_open():
        return _import_folder(db, source_folder, library_root, system, exclusions=exclusions, move=move,
                              template=template, colon_replacement=colon_replacement)


def _place_in_library(result: ScanResult, library_root: Path, system: str, template: str | None,
                      colon_replacement: str) -> Path:
    name = _canonical_filename(result)
    if not template:
        return _destination(library_root, name)
    from core.games.organization import render_game_path

    return render_game_path(
        library_root, system=system, game_name=result.game_name or name, rom_name=name,
        region=result.region, revision=result.revision, template=template,
        colon_replacement=colon_replacement, ext_override=Path(name).suffix or None)


def _already_filed(db: GamesDatabase, result: ScanResult) -> Path | None:
    """the library's own copy of this exact rom under another path (filed before
    the folders were organized, or by another template)"""
    owned = db.owned_file_for_rom(result.rom_id) if result.rom_id else None
    expected = _expected_file_hashes(result)
    if not owned or owned.get("external") or owned.get("archive_member") or expected is None:
        return None
    path = Path(str(owned["path"]))
    try:
        same = path.is_file() and path.stat().st_size == expected.size
    except OSError:
        return None
    return path if same and str(owned.get("sha1") or "").lower() == expected.sha1.lower() else None


def _import_folder(
    db: GamesDatabase,
    source_folder: str | Path,
    library_root: str | Path,
    system: str,
    *,
    exclusions,
    move: bool,
    template: str | None,
    colon_replacement: str,
) -> ImportReport:
    library_root = Path(library_root)
    library_root.mkdir(parents=True, exist_ok=True)
    report = ImportReport()
    seen_chds: set[tuple[int | None, Path]] = set()
    from core.games.addons import base_scanned, register

    results = scan_folder(db, source_folder, system, exclusions=exclusions)
    # a .cue goes with its tracks when they all verified as one game
    attach_sheets(results, STATUS_VERIFIED)
    snapshots, keep = _move_candidates(results) if move else ({}, set())
    sheets: list[ScanResult] = []
    filed_at: dict[tuple, Path] = {}   # each verified track -> where it sits in the library
    for result in results:
        code = result.system or system
        if result.status == STATUS_SHEET:
            sheets.append(result)
            continue
        if result.status == "addon":
            try:
                dest = register(db, result.path, code, library_root)
                report.imported.append((result.path, dest))
            except (ValueError, OSError) as exc:
                report.failed.append((result, str(exc)))
            continue
        if result.status == STATUS_VERIFIED:
            base_scanned(db, code, result.game_id, result.path)
        if result.status != STATUS_VERIFIED:
            report.skipped.append(result)
            continue
        if move and result.rom_id:
            current = db.owned_file_for_rom(result.rom_id)
            if current and Path(current["path"]).is_file():
                keep.add(result.path)
                report.already_present.append(Path(current["path"]))
                filed_at[place(result)] = Path(current["path"])
                continue
        if result.container_format in KEPT_CONTAINERS:
            chd_key = (result.game_id, result.path)
            if chd_key in seen_chds:
                continue
            seen_chds.add(chd_key)
        try:
            dest = _place_in_library(result, library_root, code, template, colon_replacement)
            elsewhere = None if dest.exists() else _already_filed(db, result)
            if elsewhere is not None:
                keep.add(result.path)
                report.already_present.append(elsewhere)
                filed_at[place(result)] = elsewhere
                continue
            if dest.exists():
                keep.add(result.path)
                copy_hashes = _library_copy_hashes(result, dest)
                if copy_hashes is None:
                    # Something sits at the canonical path but is not
                    # the verified dump: never overwrite it (P0 rule),
                    # never record it as owned — report it instead.
                    report.failed.append((result, (
                        f"existing library copy at {dest} does not match "
                        "the verified hashes; left untouched, not "
                        "recorded as owned"
                    )))
                    continue
                report.already_present.append(dest)
                filed_at[place(result)] = dest
                _record_owned(db, result, dest, copy_hashes)
                continue
            _file_verified_content(result, dest)
        except Exception as error:  # per-file isolation: report, never abort
            keep.add(result.path)
            logger.warning("Import of %s failed: %s", result.path, error)
            report.failed.append((result, str(error)))
            continue
        report.imported.append((result.path, dest))
        filed_at[place(result)] = dest
        _record_owned(db, result, dest)
        if result.game_id and result.game_id not in report.new_game_ids:
            report.new_game_ids.append(int(result.game_id))
        if move:
            owned = db.owned_file_for_rom(result.rom_id) if result.rom_id else None
            if not owned or Path(owned["path"]) != dest:
                keep.add(result.path)
                report.warnings.append(f"Kept {result.path.name}: library ownership was not recorded.")
    for sheet in sheets:
        file_sheet(sheet, filed_at, report, keep)
    if move:
        finish_moves(report, Path(source_folder), snapshots, keep)
        for path in {src for src, _ in report.imported} & keep:
            report.warnings.append(f"Kept {path.name}: the entire source could not be safely moved.")
    logger.info(
        "Import from %s: %d imported, %d already present, %d skipped, %d failed",
        source_folder, len(report.imported), len(report.already_present),
        len(report.skipped), len(report.failed),
    )
    return report
