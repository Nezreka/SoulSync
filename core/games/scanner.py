"""Folder scanning: identify files against the catalog, classify the rest.

Identification is exact-hash only (docs/design-games.md §3). A file
whose hash is in the DAT is a verified dump of that game; a file whose
hash is not is NEVER silently matched to a game — it is classified
(bad dump / hack / translation / trained / unknown) from its filename
markers and its relationship to the catalog, and reported as such.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from core.games.hashing import HashedCandidate, RomHashes, hash_candidate
from core.games.scan_filter import iter_rom_files
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_scanner")

STATUS_VERIFIED = "verified"
STATUS_BAD_DUMP = "bad_dump"
STATUS_HACK = "hack"
STATUS_TRANSLATION = "translation"
STATUS_TRAINED = "trained"
STATUS_UNKNOWN = "unknown"

# Filename flag conventions (No-Intro / GoodTools style). Translation
# markers are checked first: [T+Eng] / [T-Eng] name a fan translation
# unambiguously. A bare [t] / [t1] is the GoodTools TRAINED flag (a
# trainer/intro patched in by a release group) — scene work like a
# translation, but a different bucket. [h] is a hack, [b] a bad dump.
_TRANSLATION_RE = re.compile(r"\[T[+-][^\]]*\]")
_TRAINED_RE = re.compile(r"\[t\d*\]")
_HACK_RE = re.compile(r"\[h[^\]]*\]", re.IGNORECASE)
_BAD_DUMP_RE = re.compile(r"\[b\d*\]", re.IGNORECASE)


@dataclass
class ScanResult:
    """The verdict on one hashable ROM content found while scanning.

    ``entry_index`` is the content's position in its zip's infolist
    (None for a loose file): entry names are not unique inside a zip,
    so the importer extracts by index to file the exact bytes that
    were hashed. ``strip_header`` is set when verification matched the
    header-stripped hashes — the importer then files the content
    without its copier header, so the library copy itself hashes to
    the DAT entry.
    """

    path: Path
    entry_name: str
    status: str
    reason: str
    game_name: str | None = None
    rom_name: str | None = None
    game_id: int | None = None
    rom_id: int | None = None
    region: str | None = None
    revision: str | None = None
    header_stripped: bool = False
    hashes: RomHashes | None = None
    entry_index: int | None = None
    strip_header: bool = False
    container_format: str | None = None
    container_hashes: RomHashes | None = None
    archive_member: str | None = None
    # kept without a checksum check (an .rvz with no DolphinTool to read it)
    unchecked: bool = False


def _classify_unmatched(db: GamesDatabase, system_id: int, entry_name: str) -> tuple[str, str]:
    """Classify a file whose hash is not in the catalog.

    Returns (status, reason). Filename markers first; then the name
    check — a file carrying a catalog game's exact name but the wrong
    bytes is a bad dump of that game by DAT convention.
    """
    if _TRANSLATION_RE.search(entry_name):
        return STATUS_TRANSLATION, "filename carries a translation marker"
    if _TRAINED_RE.search(entry_name):
        return STATUS_TRAINED, "filename carries a trained marker"
    if _HACK_RE.search(entry_name):
        return STATUS_HACK, "filename carries a hack marker"
    if _BAD_DUMP_RE.search(entry_name):
        return STATUS_BAD_DUMP, "filename carries a bad-dump marker"
    # For CHD track labels ("Game (USA).chd::Track 01.bin"), derive the
    # filename stem from the CHD filename rather than the synthetic track label.
    base_entry = entry_name.split("::", 1)[0]
    stem = Path(base_entry).stem
    game = db.find_game_by_name(system_id, stem) or db.find_game_by_name(system_id, base_entry)
    if game is not None:
        return STATUS_BAD_DUMP, f"named for catalog game {game['name']!r} but the hash does not verify"
    return STATUS_UNKNOWN, "hash not in the catalog and no classifying markers"


def _identify_candidate(
    db: GamesDatabase, system_id: int, path: Path, candidate: HashedCandidate
) -> ScanResult:
    """Match one hashed candidate against the catalog, or classify it."""
    if candidate.unchecked:
        return ScanResult(
            path=path,
            entry_name=candidate.entry_name,
            status=STATUS_UNKNOWN,
            reason="a compressed GameCube / Wii disc that can't be checked without DolphinTool",
            hashes=candidate.hashes,
            container_format=candidate.container_format,
            container_hashes=candidate.container_hashes,
            unchecked=True,
        )
    # (hashes, matched_via_stripped_view) — the primary hashes are the
    # header-stripped view when a copier header was present; the raw
    # hashes are the file exactly as it sits on disk. header_stripped
    # is reported truthfully: it is set only when the STRIPPED attempt
    # is the one that produced the match.
    attempts: list[tuple[RomHashes, bool]] = [(candidate.hashes, candidate.header_stripped)]
    if candidate.raw_hashes is not None:
        attempts.append((candidate.raw_hashes, False))
    for hashes, via_stripped in attempts:
        # DVD/ISO CHD candidates carry chdman-verified uncompressed raw_sha1
        # without per-file md5/crc32; match on the 160-bit SHA-1 without
        # rejecting hunk-padded logical_bytes differences.
        is_chd_sha1_only = (
            candidate.container_format == "chd" and bool(hashes.sha1) and not hashes.md5 and not hashes.crc32
        )
        match = db.find_rom(
            system_id,
            sha1=hashes.sha1 or None,
            md5=hashes.md5 or None,
            crc32=hashes.crc32 or None,
            size=None if is_chd_sha1_only else hashes.size,
        )
        if match is not None:
            reason = "hash verified against the DAT"
            if candidate.container_format == "chd":
                reason += " (CHD disc verified)"
            elif candidate.container_format == "rvz":
                reason += " (compressed GameCube / Wii disc verified)"
            elif via_stripped:
                reason += "; 512-byte copier header stripped for hashing"
            return ScanResult(
                path=path,
                entry_name=candidate.entry_name,
                status=STATUS_VERIFIED,
                reason=reason,
                game_name=match["game_name"],
                rom_name=match["rom_name"],
                game_id=match["game_id"],
                rom_id=match["rom_id"],
                region=match["region"],
                revision=match["revision"],
                header_stripped=via_stripped,
                hashes=hashes,
                entry_index=candidate.entry_index,
                strip_header=via_stripped,
                container_format=candidate.container_format,
                container_hashes=candidate.container_hashes,
                archive_member=candidate.archive_member,
            )
    status, reason = _classify_unmatched(db, system_id, candidate.entry_name)
    return ScanResult(
        path=path,
        entry_name=candidate.entry_name,
        status=status,
        reason=reason,
        hashes=candidate.hashes,
        entry_index=candidate.entry_index,
        container_format=candidate.container_format,
        container_hashes=candidate.container_hashes,
        archive_member=candidate.archive_member,
    )


def scan_folder(
    db: GamesDatabase,
    folder: str | Path,
    system: str = "snes",
    *,
    exclusions=None,
) -> list[ScanResult]:
    """Walk a folder and identify/classify every ROM file in it.

    Results come back in walk order, one per hashable content (a zip
    with two roms in it produces two). Files that cannot be hashed at
    all are reported as unknown rather than dropped.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"scan folder does not exist: {folder}")
    system_id = db.system_id_for_code(system)
    if system_id is None:
        raise ValueError(f"no catalog ingested for system {system!r} — ingest its DAT first")
    results: list[ScanResult] = []
    # media, manuals, NAS metadata and other non-ROM files are never opened
    for path in iter_rom_files(folder, exclusions):
        candidates, failures = hash_candidate(path, system)
        if not candidates and not failures:
            results.append(ScanResult(
                path=path, entry_name=path.name, status=STATUS_UNKNOWN,
                reason="file could not be read or hashed",
            ))
            continue
        for candidate in candidates:
            results.append(_identify_candidate(db, system_id, path, candidate))
        for entry_name, failure_reason in failures:
            results.append(ScanResult(
                path=path, entry_name=entry_name, status=STATUS_UNKNOWN,
                reason=f"file could not be read or hashed: {failure_reason}",
            ))
    verified = sum(1 for r in results if r.status == STATUS_VERIFIED)
    logger.info(
        "Scanned %s (%s): %d files, %d verified", folder, system, len(results), verified,
    )
    return results
