"""Import/organize: file verified dumps into the library under DAT names.

Only verified files are imported (docs/design-games.md §11 P0). A
classified file — bad dump, hack, translation, trained, unknown — is
reported with its classification and left where it is; import never
renames an unverified file into a canonical name, because the canonical
name is a claim that the bytes verified.
"""

from __future__ import annotations

import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from core.games.hashing import SNES_HEADER_SIZE, hash_stream
from core.games.scanner import STATUS_VERIFIED, ScanResult, scan_folder
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_importer")


@dataclass
class ImportReport:
    """What an import did, in full — nothing is silently dropped."""

    imported: list[tuple[Path, Path]] = field(default_factory=list)
    already_present: list[Path] = field(default_factory=list)
    skipped: list[ScanResult] = field(default_factory=list)
    failed: list[tuple[ScanResult, str]] = field(default_factory=list)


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


def _file_verified_content(result: ScanResult, library_root: Path) -> Path:
    """Copy one verified result's ROM content under its canonical name.

    A loose file is copied as-is. A rom that arrived inside a zip is
    extracted to the canonical name — the library holds ROM contents
    under DAT names (zipped-vs-loose library layout is a settings
    concern for a later phase; P0 files the content). The zip entry is
    opened by its infolist index, never by name: names are not unique
    inside a zip, and the bytes filed must be the exact bytes the
    scanner hashed. As a belt-and-braces check the filed copy is
    re-hashed and compared against the verified hashes — a mismatch
    removes the copy and fails the file rather than filing bytes that
    never verified.
    """
    dest = _destination(library_root, str(result.rom_name))
    if dest.exists():
        return dest
    try:
        _extract(result, dest)
    except Exception:
        # A half-written copy must not survive: a later run would see
        # the destination, call it already present, and never re-file.
        dest.unlink(missing_ok=True)
        raise
    if result.hashes is not None:
        with dest.open("rb") as filed:
            filed_hashes = hash_stream(filed)
        expected = result.hashes
        if (filed_hashes.sha1, filed_hashes.md5, filed_hashes.crc32, filed_hashes.size) != (
            expected.sha1, expected.md5, expected.crc32, expected.size,
        ):
            dest.unlink()
            raise ValueError("filed bytes do not match the verified hashes — copy removed")
    return dest


def _extract(result: ScanResult, dest: Path) -> None:
    """Stream one verified result's content out to ``dest``."""
    if zipfile.is_zipfile(result.path):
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
    """Note the filed copy in the catalog DB (owned vs missing, P1a).

    ``hashes`` are the hashes OF THE LIBRARY COPY (the just-filed copy
    was re-verified by _file_verified_content; an already-present copy
    is hashed and checked by _library_copy_hashes before it gets
    here) — never the source file's hashes taken on faith. A
    bookkeeping failure must not fail an import whose bytes are
    already safely filed, so it is logged, not raised.
    """
    if result.rom_id is None:
        return
    hashes = hashes if hashes is not None else result.hashes
    try:
        db.record_owned_file(
            result.rom_id,
            str(dest),
            size=hashes.size if hashes else None,
            sha1=hashes.sha1 if hashes else None,
        )
    except Exception:
        logger.exception("Could not record owned file for rom %s", result.rom_name)


def _library_copy_hashes(result: ScanResult, dest: Path):
    """The existing library copy's hashes, when they ARE the verified ones.

    An already-present destination is only "owned" if the copy itself
    hashes to the verified hashes of the scan result — a file that
    merely sits at the canonical path (wrong bytes, a bad dump placed
    there by hand) proves nothing. Returns the copy's RomHashes on a
    match, else None.
    """
    if result.hashes is None:
        return None
    try:
        with dest.open("rb") as filed:
            copy_hashes = hash_stream(filed)
    except OSError:
        return None
    expected = result.hashes
    if (copy_hashes.sha1, copy_hashes.md5, copy_hashes.crc32, copy_hashes.size) != (
        expected.sha1, expected.md5, expected.crc32, expected.size,
    ):
        return None
    return copy_hashes


def import_folder(
    db: GamesDatabase,
    source_folder: str | Path,
    library_root: str | Path,
    system: str = "snes",
) -> ImportReport:
    """Scan a source folder and file every verified dump into the library.

    The library root is used flat for P0's single test-case system;
    per-system subfolders arrive with the second system. Each file is
    imported in isolation: one failing copy lands in the report's
    ``failed`` list with its reason and never aborts the run or hides
    what the other files did.
    """
    library_root = Path(library_root)
    library_root.mkdir(parents=True, exist_ok=True)
    report = ImportReport()
    for result in scan_folder(db, source_folder, system):
        if result.status != STATUS_VERIFIED:
            report.skipped.append(result)
            continue
        try:
            dest = _destination(library_root, str(result.rom_name))
            if dest.exists():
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
                _record_owned(db, result, dest, copy_hashes)
                continue
            _file_verified_content(result, library_root)
        except Exception as error:  # per-file isolation: report, never abort
            logger.warning("Import of %s failed: %s", result.path, error)
            report.failed.append((result, str(error)))
            continue
        report.imported.append((result.path, dest))
        _record_owned(db, result, dest)
    logger.info(
        "Import from %s: %d imported, %d already present, %d skipped, %d failed",
        source_folder, len(report.imported), len(report.already_present),
        len(report.skipped), len(report.failed),
    )
    return report
