"""Cartridge full-set selective extraction (the TV season-pack pattern).

Cartridge ROMs (SNES, NES, GBA, N64, Genesis, ...) frequently travel as full
No-Intro sets (docs/design-games.md §5). When a set finishes downloading:

1. Refuse disc systems outright — Redump disc sets are hundreds of GB to TBs
   and are never extracted.
2. Inspect the set (either a folder of per-game archives/ROMs or a master
   ``.zip`` archive, including nested ``.zip`` entries) and hash-verify
   entries against the DAT.
3. Extract and file **ONLY** verified ROMs belonging to the wanted game IDs
   (using the ``$``-template organizer into per-system library folders).
   Unwanted games in the set are never extracted into the library.
4. Record a ``set_extraction`` job and per-check ``hash_verification`` jobs
   so the Downloads surface shows exact counts and pass/fail verdicts.
5. Clear the downloaded set per the user's seeding rules (never delete a
   seeding torrent while its ratio/time goals remain unmet; never delete
   data belonging to an adopted pre-existing torrent).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.games.hashing import hash_candidate
from core.games.organization import file_verified_rom
from core.games.scanner import STATUS_VERIFIED, ScanResult, _identify_candidate
from core.games.systems import allows_set_extraction
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_set_extract")


@dataclass
class SetExtractionReport:
    """Detailed outcome of one cartridge full-set extraction."""

    system_code: str
    job_id: int | None = None
    inspected: int = 0
    wanted_extracted: list[dict[str, Any]] = field(default_factory=list)
    already_present: list[dict[str, Any]] = field(default_factory=list)
    unwanted_skipped: int = 0
    verification_failed: list[dict[str, Any]] = field(default_factory=list)
    seeding_action: str = "retained"

    @property
    def target_satisfied(self) -> bool:
        return bool(self.wanted_extracted or self.already_present)


def _wanted_name_stems(db: GamesDatabase, wanted_game_ids: set[int]) -> set[str]:
    """Lowercase canonical game/rom stems for wanted games (used only to flag
    bad dumps that claim to be a wanted title — NEVER to accept a file!)."""
    stems: set[str] = set()
    for gid in wanted_game_ids:
        game = db.get_game(gid)
        if game:
            stems.add(game["name"].strip().lower())
        for rom in db.roms_for_game(gid):
            stems.add(Path(rom["name"]).stem.strip().lower())
            stems.add(rom["name"].strip().lower())
    return stems


def _iter_set_entries(
    db: GamesDatabase,
    system_id: int,
    system_code: str,
    source_path: Path,
):
    """Yield ``(ScanResult, live_path)`` while any temp nested archive is still open.

    Keeping the temporary file alive across the yield lets the caller file a
    wanted verified ROM immediately and discard unwanted entries with zero
    extra disk space.
    """
    from core.games.scan_filter import iter_rom_files

    files = list(iter_rom_files(source_path))
    for path in files:
        try:
            broken = zipfile.is_zipfile(path) and zipfile.ZipFile(path).close()
        except (zipfile.BadZipFile, NotImplementedError, OSError) as exc:
            # one bad zip of a thousand: the others may hold the game
            broken = str(exc) or "damaged"
        if broken:
            yield ScanResult(path=path, entry_name=path.name, status="unknown",
                             reason=f"could not open the zip: {broken}")
            continue
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as outer:
                infos = [i for i in outer.infolist() if not i.is_dir()]
                nested_zips = [i for i in infos if i.filename.lower().endswith(".zip")]
                non_zips = [i for i in infos if not i.filename.lower().endswith(".zip")]

                if non_zips:
                    candidates, failures = hash_candidate(path, system_code)
                    for cand in candidates:
                        if cand.entry_name.lower().endswith(".zip"):
                            continue
                        yield _identify_candidate(db, system_id, path, cand)
                    for entry_name, reason in failures:
                        if entry_name.lower().endswith(".zip"):
                            continue
                        yield ScanResult(
                            path=path,
                            entry_name=entry_name,
                            status="unknown",
                            reason=f"could not hash entry: {reason}",
                        )

                for info in nested_zips:
                    with tempfile.TemporaryDirectory(prefix="ss_games_set_") as tmpdir:
                        nested_path = Path(tmpdir) / (Path(info.filename).name or "entry.zip")
                        try:
                            with outer.open(info) as src, nested_path.open("wb") as dst:
                                shutil.copyfileobj(src, dst)
                            candidates, failures = hash_candidate(nested_path, system_code)
                            for cand in candidates:
                                yield _identify_candidate(db, system_id, nested_path, cand)
                            for entry_name, reason in failures:
                                yield ScanResult(
                                    path=path,
                                    entry_name=entry_name,
                                    status="unknown",
                                    reason=f"could not hash nested entry: {reason}",
                                )
                        except Exception as exc:
                            logger.warning("Nested set entry %s failed: %s", info.filename, exc)
                            yield ScanResult(
                                path=path,
                                entry_name=info.filename,
                                status="unknown",
                                reason=f"nested archive error: {exc}",
                            )
        else:
            candidates, failures = hash_candidate(path, system_code)
            for cand in candidates:
                yield _identify_candidate(db, system_id, path, cand)
            for entry_name, reason in failures:
                yield ScanResult(
                    path=path,
                    entry_name=entry_name,
                    status="unknown",
                    reason=f"could not hash file: {reason}",
                )


def extract_wanted_from_set(
    db: GamesDatabase,
    *,
    source_path: str | Path,
    library_root: str | Path,
    system_code: str,
    wanted_game_ids: set[int],
    template: str | None = None,
    colon_replacement: str = "delete",
    download_id: int | None = None,
    primary_game_id: int | None = None,
    source_name: str = "torrent",
    release_title: str = "",
) -> SetExtractionReport:
    """Extract ONLY wanted, DAT-verified ROMs from a cartridge full set.

    Raises ``ValueError`` for disc systems, missing system catalogs, or
    missing source paths.
    """
    if not allows_set_extraction(system_code):
        raise ValueError(
            f"set extraction is not allowed for disc/excluded system {system_code!r} — "
            "single-title search only"
        )
    src = Path(source_path)
    if not src.exists():
        raise ValueError(f"set source does not exist: {source_path}")
    system_id = db.system_id_for_code(system_code)
    if system_id is None:
        raise ValueError(f"no catalog ingested for system {system_code!r}")

    report = SetExtractionReport(system_code=system_code)
    if download_id is not None:
        # an earlier run of this download a restart cut off
        db.close_interrupted_jobs(download_id)
    job = db.record_download_job(
        download_id=download_id,
        game_id=primary_game_id,
        system_code=system_code,
        job_type="set_extraction",
        source=source_name,
        title=release_title or src.name,
        status="running",
        detail="Inspecting cartridge ROM set for wanted titles",
    )
    report.job_id = int(job["id"])

    wanted_stems = _wanted_name_stems(db, wanted_game_ids)

    try:
        for result in _iter_set_entries(db, system_id, system_code, src):
            report.inspected += 1
            if result.status == STATUS_VERIFIED and result.game_id in wanted_game_ids:
                try:
                    dest, already = file_verified_rom(
                        db,
                        result,
                        library_root,
                        system_code,
                        template=template,
                        colon_replacement=colon_replacement,
                    )
                except Exception as exc:
                    report.verification_failed.append({
                        "entry": result.entry_name,
                        "status": "failed",
                        "reason": str(exc),
                        "game_id": result.game_id,
                        "filing": True,  # verified, only not written to the library
                    })
                    db.record_download_job(
                        download_id=download_id,
                        game_id=result.game_id,
                        system_code=system_code,
                        job_type="hash_verification",
                        source=source_name,
                        title=result.rom_name or result.entry_name,
                        status="failed",
                        detail=str(exc),
                        stats_json=json.dumps({
                            "entry_name": result.entry_name,
                            "classification": "filing_error",
                        }),
                    )
                    continue

                entry_info = {
                    "game_id": result.game_id,
                    "rom_id": result.rom_id,
                    "rom_name": result.rom_name,
                    "dest_path": str(dest),
                    "sha1": result.hashes.sha1 if result.hashes else None,
                }
                if already:
                    report.already_present.append(entry_info)
                else:
                    report.wanted_extracted.append(entry_info)

                db.record_download_job(
                    download_id=download_id,
                    game_id=result.game_id,
                    system_code=system_code,
                    job_type="hash_verification",
                    source=source_name,
                    title=result.rom_name or result.entry_name,
                    status="passed",
                    detail=result.reason,
                    stats_json=json.dumps({
                        "entry_name": result.entry_name,
                        "rom_name": result.rom_name,
                        "sha1": result.hashes.sha1 if result.hashes else None,
                        "already_present": already,
                    }),
                )
            elif result.status == STATUS_VERIFIED:
                # Verified dump for a different (unwanted) game in the set:
                # leave it untouched, never extract into the library.
                report.unwanted_skipped += 1
            else:
                # Unverified file. If its name claims to be one of our wanted
                # titles, record a failed hash-verification job so it's visible!
                entry_base = Path(result.entry_name).name.strip().lower()
                entry_stem = Path(result.entry_name).stem.strip().lower()
                if entry_base in wanted_stems or entry_stem in wanted_stems:
                    report.verification_failed.append({
                        "entry": result.entry_name,
                        "status": result.status,
                        "reason": result.reason,
                    })
                    db.record_download_job(
                        download_id=download_id,
                        game_id=primary_game_id,
                        system_code=system_code,
                        job_type="hash_verification",
                        source=source_name,
                        title=Path(result.entry_name).name,
                        status="failed",
                        detail=f"{result.status}: {result.reason}",
                        stats_json=json.dumps({
                            "entry_name": result.entry_name,
                            "classification": result.status,
                            "actual_sha1": result.hashes.sha1 if result.hashes else None,
                        }),
                    )
                else:
                    report.unwanted_skipped += 1

        extracted_total = len(report.wanted_extracted) + len(report.already_present)
        job_status = "completed" if extracted_total > 0 else "failed"
        detail = (
            f"Extracted {len(report.wanted_extracted)} wanted ROM(s) "
            f"({len(report.already_present)} already present, "
            f"{report.unwanted_skipped} unwanted skipped, "
            f"{len(report.verification_failed)} failed verification) "
            f"from {report.inspected} entries"
        )
        db.update_download_job(
            report.job_id,
            status=job_status,
            detail=detail,
            stats_json=json.dumps({
                "inspected": report.inspected,
                "wanted_extracted": len(report.wanted_extracted),
                "already_present": len(report.already_present),
                "unwanted_skipped": report.unwanted_skipped,
                "verification_failed": len(report.verification_failed),
                "seeding_action": report.seeding_action,
            }),
        )
    except Exception as exc:
        db.update_download_job(
            report.job_id,
            status="failed",
            detail=f"Set extraction error: {exc}",
        )
        raise

    return report


def clear_downloaded_set_path(path: str | Path) -> bool:
    """Safely delete a non-seeding downloaded set file or folder after extraction."""
    target = Path(path)
    if not target.exists():
        return False
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return True
    except OSError as exc:
        logger.warning("Could not clear extracted set %s: %s", target, exc)
        return False
