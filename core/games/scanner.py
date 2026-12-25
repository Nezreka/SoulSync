"""Folder scanning: identify files against the catalog, classify the rest.

Identification is exact-hash only (docs/design-games.md §3). A file
whose hash is in the DAT is a verified dump of that game; a file whose
hash is not is NEVER silently matched to a game — it is classified
(bad dump / hack / translation / trained / unknown) from its filename
markers and its relationship to the catalog, and reported as such.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable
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
    system: str | None = None
    # a .cue whose every track verified as one game (core.games.cue_sheets):
    # those track results, in the sheet's order
    sheet_tracks: list | None = None
    sheet_text: str | None = None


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
    # Some catalogs list the compressed file itself. Try its hash before
    # passing an undecodable disc to the download-only name fallback.
    if candidate.unchecked:
        return ScanResult(
            path=path,
            entry_name=candidate.entry_name,
            status=STATUS_UNKNOWN,
            reason=f"Cannot compare this {path.suffix} disc to the DAT without decoding it",
            hashes=candidate.hashes,
            container_format=candidate.container_format,
            container_hashes=candidate.container_hashes,
            unchecked=True,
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


class ScanCancelled(Exception):
    """a scan stopped between files because it was cancelled (#2736)"""


def _candidates_to_json(cands: list[HashedCandidate]) -> str:
    return json.dumps([dataclasses.asdict(c) for c in cands])


def _candidates_from_json(payload: str) -> list[HashedCandidate]:
    out: list[HashedCandidate] = []
    for d in json.loads(payload):
        for k in ("hashes", "raw_hashes", "container_hashes"):
            if d.get(k) is not None:
                d[k] = RomHashes(**d[k])
        out.append(HashedCandidate(**d))
    return out


def identify_path(
    db: GamesDatabase,
    system_id: int,
    system: str,
    path: Path,
    cached: tuple[int, int, str] | None = None,
) -> tuple[list[ScanResult], tuple[str, str, int, int, str] | None, bool]:
    """identify one file: (its results, a scan-cache row to store or None,
    whether its stored hashes were reused). ``cached`` is the file's
    scan-cache entry (size, mtime_ns, payload), used only while the file's
    size and modified time are unchanged (#2735)"""
    if system == "auto" and path.suffix.lower() in (".pkg", ".xcp"):
        code = "ps3" if path.suffix.lower() == ".pkg" else "xbox360"
        rows, _, _ = identify_path(db, db.system_id_for_code(code) or -1, code, path)
        return [dataclasses.replace(row, system=code) for row in rows], None, False
    if system in ("ps3", "xbox360"):
        from core.games.addon_headers import package
        from core.games.addons import matching_game

        try:
            addon = package(path, system)
        except (ValueError, OSError) as exc:
            logger.warning("skipping package %s: %s", path, exc)
            return [ScanResult(path, path.name, STATUS_UNKNOWN, "Invalid or unsupported package")], None, False
        if addon:
            game = matching_game(db, addon)
            name = game["name"] if game else addon["title_id"]
            label = "Update" if addon["kind"] == "update" else "DLC"
            return [ScanResult(path, path.name, "addon", f"{label} for {name}", game_name=name,
                               game_id=game["id"] if game else None)], None, False
    try:
        st = path.stat()
    except OSError:
        st = None
    candidates: list[HashedCandidate] | None = None
    failures: list[tuple[str, str]] = []
    reused = False
    fresh_row = None
    if st is not None and cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
        try:
            candidates = _candidates_from_json(cached[2])
            reused = True
        except (TypeError, ValueError, KeyError):
            candidates = None
    if candidates is None:
        # Include both stripped and raw views of possible SNES cartridges.
        hint = "snes" if system == "auto" and path.suffix.lower() in (".smc", ".sfc", ".zip", ".7z") else system
        candidates, failures = hash_candidate(path, hint)
        # a failed read or an unchecked disc is tried again next time
        if st is not None and candidates and not failures and not any(c.unchecked for c in candidates):
            fresh_row = (str(path), system, st.st_size, st.st_mtime_ns, _candidates_to_json(candidates))
    results: list[ScanResult] = []
    if not candidates and not failures:
        results.append(ScanResult(
            path=path, entry_name=path.name, status=STATUS_UNKNOWN,
            reason="file could not be read or hashed",
        ))
    else:
        for candidate in candidates:
            if system == "auto":
                results.append(_across_catalogs(db, path, candidate))
            else:
                results.append(_identify_candidate(db, system_id, path, candidate))
        for entry_name, failure_reason in failures:
            results.append(ScanResult(
                path=path, entry_name=entry_name, status=STATUS_UNKNOWN,
                reason=f"file could not be read or hashed: {failure_reason}",
            ))
    return results, fresh_row, reused


def _across_catalogs(db, path, candidate):
    """Use indexed hashes to shortlist systems, then run the normal full checks."""
    matches = {}
    with db.connect() as conn:
        for hashes in (candidate.hashes, candidate.raw_hashes):
            if not hashes:
                continue
            for field in ("sha1", "md5", "crc32"):
                value = getattr(hashes, field)
                if value:
                    rows = conn.execute(
                        "SELECT DISTINCT s.id, s.code FROM game_roms r JOIN games g ON g.id=r.game_id "
                        f"JOIN game_systems s ON s.id=g.system_id WHERE r.{field}=?", (value,)
                    )
                    matches.update((row[0], row[1]) for row in rows)
                    break
    verified = []
    for sid, code in matches.items():
        result = _identify_candidate(db, sid, path, candidate)
        if result.status == STATUS_VERIFIED and (not result.strip_header or code == "snes"):
            result.system = code
            result.reason = "Exact match in the console catalog."
            verified.append(result)
    if len(verified) == 1:
        return verified[0]
    result = _identify_candidate(db, -1, path, candidate)
    if candidate.raw_hashes:
        result.hashes = candidate.raw_hashes
    if verified:
        result.reason = "Matches multiple consoles. Select a specific system and scan again."
    elif result.status == STATUS_UNKNOWN and not result.unchecked:
        result.reason = "No exact match in the installed catalogs."
    return result


def scan_folder(
    db: GamesDatabase,
    folder: str | Path,
    system: str = "snes",
    *,
    exclusions=None,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    use_cache: bool = True,
) -> list[ScanResult]:
    """Walk a folder and identify/classify every ROM file in it.

    Results come back in walk order, one per hashable content (a zip
    with two roms in it produces two). Files that cannot be hashed at
    all are reported as unknown rather than dropped.

    ``progress(done, total)`` is called after each file; ``should_stop()``
    is checked between files and raises ``ScanCancelled``. A file whose
    path, size and modified time are unchanged reuses its stored hashes
    (#2735); matching against the catalog always runs fresh.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError(f"scan folder does not exist: {folder}")
    system_id = -1 if system == "auto" else db.system_id_for_code(system)
    if system_id is None:
        raise ValueError(f"no catalog ingested for system {system!r} — ingest its DAT first")
    results: list[ScanResult] = []
    # media, manuals, NAS metadata and other non-ROM files are never opened
    paths = list(iter_rom_files(folder, exclusions))
    total = len(paths)
    cached = db.scan_cache_get([str(p) for p in paths], system) if use_cache else {}
    fresh: list[tuple[str, str, int, int, str]] = []
    hits = 0
    for done, path in enumerate(paths, start=1):
        if should_stop is not None and should_stop():
            db.scan_cache_put(fresh)
            raise ScanCancelled(f"cancelled after {done - 1} of {total} files")
        found, fresh_row, reused = identify_path(db, system_id, system, path, cached.get(str(path)))
        results.extend(found)
        hits += int(reused)
        if fresh_row is not None:
            fresh.append(fresh_row)
            if len(fresh) >= 200:
                db.scan_cache_put(fresh)
                fresh = []
        if progress is not None:
            progress(done, total)
    db.scan_cache_put(fresh)
    verified = sum(1 for r in results if r.status == STATUS_VERIFIED)
    logger.info(
        "Scanned %s (%s): %d files, %d verified, %d hashes reused",
        folder, system, len(results), verified, hits,
    )
    return results
