"""Games library organization — $-template naming + per-system filing.

Mirrors ``core/video/organization.py`` so Games follows SoulSync's exact
``$token`` naming convention (docs/design-games.md §5):

- Editable ``$token`` / ``${token}`` path templates with per-component
  sanitisation, colon replacement (``core.text.colons.replace_colons``),
  and dangling-separator / empty-bracket cleanup.
- Default template: ``$system/$rom`` — files verified ROMs into per-system
  subfolders under the user's Games library root using their canonical DAT
  ROM name (e.g. ``<library>/snes/Super Mario World (USA).sfc``).
- Strict containment proof: every resolved path must land strictly inside
  the configured library root.
- Multi-disc ``.m3u`` playlist generation (docs/design-games.md §9): when
  a disc game has multiple discs filed in one folder, an ``.m3u`` listing
  the discs in DAT order is written alongside them so saves stay unified.

Only VERIFIED dumps may ever pass through :func:`file_verified_rom`: an
unverified scan result raises ``ValueError`` before a single byte is
written.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, BinaryIO

from core.games.cue_sheets import MAX_CUE_BYTES, SHEET_EXTS, names_track, sheet_for, track_names
from core.games.cue_sheets import decode as decode_sheet
from core.games.hashing import KEPT_CONTAINERS, SNES_HEADER_SIZE, extract_7z_all, extract_7z_member, hash_stream
from core.games.scanner import STATUS_VERIFIED, ScanResult
from core.games.systems import get_system_spec, is_disc_system
from core.text.colons import replace_colons
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_organization")

DEFAULT_TEMPLATE = "$system/$rom"

TEMPLATE_TOKENS = (
    "system",
    "system_name",
    "title",
    "dat_name",
    "region",
    "revision",
    "rom",
)

# Characters forbidden on Windows / POSIX filesystems inside a single path component.
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Parenthesised tags at the end of a canonical No-Intro / Redump game name.
_PARENS_TAIL_RE = re.compile(r"\s*\([^)]*\)")


def clean_game_title(dat_name: str) -> str:
    """Strip parenthesised DAT tags (region, revision, disc) to get the clean title."""
    stripped = _PARENS_TAIL_RE.sub("", str(dat_name or "")).strip()
    return re.sub(r"\s+", " ", stripped) or str(dat_name or "").strip()


def sanitize_component(value: Any, colon: Any = "delete") -> str:
    """Sanitise one path segment value so it can never spawn subfolders or fail on disk."""
    raw = str(value if value is not None else "")
    raw = replace_colons(raw, colon)
    raw = _ILLEGAL_CHARS_RE.sub("", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _tidy_component(part: str) -> str:
    """Drop dangling separators and empty brackets left by empty tokens."""
    p = re.sub(r"\{\s*(?:[A-Za-z]+-)?\s*\}", "", part)
    p = re.sub(r"\s+-\s+(?=(\s|$))", " ", p)
    p = re.sub(r"\(\s*\)", "", p)
    p = re.sub(r"\[\s*\]", "", p)
    p = re.sub(r"\s+", " ", p).strip()
    p = p.strip("-").strip()
    return p.rstrip(". ")


def render_template(template: Any, values: dict[str, Any], colon: Any = "delete") -> str:
    """Substitute ``$token`` / ``${token}`` longest-name-first with sanitised values."""
    clean = {k: sanitize_component(v, colon) for k, v in (values or {}).items()}
    out = str(template or DEFAULT_TEMPLATE)
    for tok in sorted(clean, key=len, reverse=True):
        out = out.replace("${" + tok + "}", clean[tok])
    for tok in sorted(clean, key=len, reverse=True):
        out = out.replace("$" + tok, clean[tok])
    return out


def _normalize_ext(ext: str | None) -> str:
    raw = str(ext or "").strip()
    if not raw:
        return ""
    return raw if raw.startswith(".") else "." + raw


def render_game_path(
    library_root: str | Path,
    *,
    system: str,
    game_name: str,
    rom_name: str,
    region: str | None = None,
    revision: str | None = None,
    template: str | None = None,
    colon_replacement: str = "delete",
    ext_override: str | None = None,
) -> Path:
    """Render and validate the destination path for a verified ROM.

    Proves the resolved destination stays strictly inside ``library_root``.
    Raises ``ValueError`` if the rendered path escapes the library root.
    """
    root = Path(library_root).resolve()
    spec = get_system_spec(system)
    rom_path = Path(rom_name)
    rom_stem = rom_path.stem or rom_name
    ext = _normalize_ext(ext_override) if ext_override else rom_path.suffix

    values = {
        "system": (system or "unknown").strip().lower(),
        "system_name": spec.name if spec else (system or "Unknown").upper(),
        "title": clean_game_title(game_name),
        "dat_name": game_name,
        "region": region or "",
        "revision": revision or "",
        "rom": rom_stem,
    }
    tpl = (template or DEFAULT_TEMPLATE).strip() or DEFAULT_TEMPLATE
    rendered = render_template(tpl, values, colon=colon_replacement)
    raw_parts = [seg for seg in rendered.replace("\\", "/").split("/")]
    parts = [p for p in (_tidy_component(seg) for seg in raw_parts) if p and p not in (".", "..")]
    if not parts:
        parts = [sanitize_component(system or "unknown", colon_replacement) or "unknown", rom_stem]

    filename = parts[-1] + ext
    rel = Path(*parts[:-1], filename) if len(parts) > 1 else Path(filename)
    dest = (root / rel).resolve()
    try:
        dest.relative_to(root)
    except ValueError as err:
        raise ValueError(
            f"rendered destination {dest} escapes library root {root}"
        ) from err
    if dest == root:
        raise ValueError("rendered destination cannot be the library root itself")
    return dest


def _copy_stream(source: BinaryIO, dest: Path, strip_header: bool) -> None:
    if strip_header:
        skipped = source.read(SNES_HEADER_SIZE)
        if len(skipped) != SNES_HEADER_SIZE:
            raise ValueError("content shorter than its copier header")
    with dest.open("wb") as out:
        shutil.copyfileobj(source, out)


def _sweep_stale_temps(folder: Path, older_than_s: float = 6 * 3600) -> None:
    """a copy cut off by a restart leaves its temp file behind (a 400 MB
    Chrono Cross disc did): this folder's old ones go before the next copy"""
    cutoff = time.time() - older_than_s
    try:
        for stale in folder.glob(".soulsync_tmp_*"):
            try:
                if stale.is_file() and stale.stat().st_mtime < cutoff:
                    stale.unlink()
                    logger.info("Removed a leftover partial copy %s", stale)
            except OSError:
                continue
    except OSError:
        pass


def _extract_result_to(result: ScanResult, dest: Path) -> None:
    """Stream one verified ScanResult's bytes to ``dest`` atomically."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    _sweep_stale_temps(dest.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".soulsync_tmp_", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        if result.container_format in KEPT_CONTAINERS:
            with result.path.open("rb") as src:
                _copy_stream(src, tmp_path, False)
        elif result.container_format == "7z" and result.archive_member:
            extract_7z_member(
                result.path,
                result.archive_member,
                tmp_path,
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
                with archive.open(info) as src:
                    _copy_stream(src, tmp_path, result.strip_header)
        else:
            with result.path.open("rb") as src:
                _copy_stream(src, tmp_path, result.strip_header)

        expected = (
            result.container_hashes
            if result.container_format in KEPT_CONTAINERS
            else result.hashes
        )
        if expected is not None:
            with tmp_path.open("rb") as written:
                filed_hashes = hash_stream(written)
            if (filed_hashes.sha1, filed_hashes.md5, filed_hashes.crc32, filed_hashes.size) != (
                expected.sha1,
                expected.md5,
                expected.crc32,
                expected.size,
            ):
                raise ValueError("filed bytes do not match the verified hashes — copy removed")

        os.replace(str(tmp_path), str(dest))
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


# what a core loads for one disc: its sheet or its image, never a track of it
_LAUNCH_EXT_ORDER = (".m3u", ".cue", ".gdi", ".chd", ".iso", ".rvz", ".gcz", ".cso", ".pbp", ".img", ".bin")


# a game nobody played in a month gives its unpacked copy's room back
_UNPACKED_KEEP_S = 30 * 86400
_UNPACKED_DIR = re.compile(r"[0-9a-f]{16}")
# files that belong to one disc and are read together
_DISC_PART_EXTS = (".bin", ".img", ".iso", ".raw", ".wav", ".cue", ".gdi")
_unpack_locks: dict[str, threading.Lock] = {}
_unpack_locks_guard = threading.Lock()


def _member_place(member: str) -> Path:
    """where an archive's member goes under the archive's own folder: the same
    path it has inside, with nothing that could lead out of it"""
    parts = [p for p in member.replace("\\", "/").split("/") if p not in ("", ".", "..")]
    if os.name == "nt":
        parts = [re.sub(r'[<>:"|?*]', "_", p).rstrip(". ") or "_" for p in parts]
    return Path(*parts) if parts else Path("rom")


def _disc_members(archive: zipfile.ZipFile, member: str) -> list[str]:
    """the member, and when it's part of a disc everything that disc's sheet
    names: a .cue is no use without its tracks, nor a track without its .cue"""
    folder, _, name = member.rpartition("/")
    if Path(name).suffix.lower() not in _DISC_PART_EXTS:
        return [member]
    beside = {i.filename.rpartition("/")[2].lower(): i for i in archive.infolist()
              if not i.is_dir() and i.filename.rpartition("/")[0] == folder}
    for info in beside.values():
        if Path(info.filename).suffix.lower() not in SHEET_EXTS or info.file_size > MAX_CUE_BYTES:
            continue
        text = decode_sheet(archive.read(info))
        if info.filename != member and not names_track(text, name):
            continue
        tracks = [beside.get(n.replace("\\", "/").rsplit("/", 1)[-1].lower()) for n in track_names(text or "")]
        return list(dict.fromkeys([member, info.filename, *(t.filename for t in tracks if t is not None)]))
    return [member]


def _room_for(folder: Path, size: int, name: str) -> None:
    free = shutil.disk_usage(folder).free
    if size > free - 256 * 1024 * 1024:
        raise ValueError(f"There isn't enough room on the server to unpack {name}: it needs "
                         f"{size / 1e9:.1f} GB and {free / 1e9:.1f} GB is free.")


def _drop_old_unpacked(cache_dir: Path, keep: str) -> None:
    """only what was unpacked here (its folders have names nothing else has)"""
    cutoff = time.time() - _UNPACKED_KEEP_S
    try:
        for home in cache_dir.iterdir():
            if home.name != keep and _UNPACKED_DIR.fullmatch(home.name) and home.stat().st_mtime < cutoff:
                shutil.rmtree(home, ignore_errors=True)
    except OSError as exc:
        logger.info("old unpacked games weren't cleared: %s", exc)


def external_launch_file(row: dict, cache_dir: Path) -> Path:
    """the file to load for an owned row: itself, or (a rom indexed inside a
    zip / 7z of a read-only collection, #2739) the rom unpacked into
    soulsync's own cache. the collection is only ever read. everything out of
    one archive goes to one folder, so a disc's sheet finds its tracks"""
    path = Path(row["path"])
    member = row.get("archive_member")
    if not member:
        return path
    st = path.stat()
    cache_dir = Path(cache_dir)
    tag = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    home = cache_dir / tag
    dest = home / _member_place(member)
    with _unpack_locks_guard:
        lock = _unpack_locks.setdefault(tag, threading.Lock())
    with lock:
        if not dest.is_file():
            cache_dir.mkdir(parents=True, exist_ok=True)
            _drop_old_unpacked(cache_dir, tag)
            if zipfile.is_zipfile(path):
                _unpack_zip(path, member, home)
            else:
                _unpack_7z(path, member, home)
        os.utime(home)  # played today
    return dest


def _unpack_zip(path: Path, member: str, home: Path) -> None:
    with zipfile.ZipFile(path) as archive:
        wanted = [(archive.getinfo(m), home / _member_place(m)) for m in _disc_members(archive, member)]
        wanted = [(info, to) for info, to in wanted if not to.is_file()]
        _room_for(home.parent, sum(info.file_size for info, _ in wanted), path.name)
        for info, to in wanted:
            to.parent.mkdir(parents=True, exist_ok=True)
            tmp = to.with_name(to.name + ".part")
            try:
                with archive.open(info) as src, tmp.open("wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                tmp.replace(to)
            finally:
                tmp.unlink(missing_ok=True)


def _unpack_7z(path: Path, member: str, home: Path) -> None:
    """a 7z is packed as one piece: getting at any of it unpacks all of it, so
    all of it is kept and the disc's other tracks don't do it again"""
    _room_for(home.parent, path.stat().st_size, path.name)
    work = home.with_name(f"{home.name}.part")
    shutil.rmtree(work, ignore_errors=True)
    try:
        work.mkdir(parents=True)
        extract_7z_all(path, work)
        source = (work / member).resolve()
        if not source.is_relative_to(work.resolve()) or not source.is_file():
            raise FileNotFoundError(f"{member} isn't in {path.name}")
        shutil.rmtree(home, ignore_errors=True)
        work.replace(home)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def launch_files_by_disc(db: GamesDatabase, game_id: int, *, cache_dir: Path | None = None) -> list[Path]:
    """the file a core loads for each owned disc of the game, disc by disc: a
    disc filed as .cue + .bin tracks is its .cue. a multi-disc game is every
    disc of its set (a DAT lists each disc as its own game). a rom inside an
    indexed archive is unpacked into ``cache_dir`` first"""
    by_disc: dict[tuple, list[Path]] = {}
    for row in db.owned_files_for_set(game_id):
        if row.get("archive_member") and cache_dir is not None:
            row = {**row, "path": str(external_launch_file(row, cache_dir))}
        if row.get("path"):
            # a disc is its catalog game's disc (a Redump set), or the disc a
            # rom's own name says (a DAT that lists the discs as one game's roms)
            m = re.search(r"\(Disc\s*(\d+)\)", str(row.get("rom_name") or ""), re.IGNORECASE)
            key = (int(row.get("disc_number") or 0), int(m.group(1)) if m else 0)
            by_disc.setdefault(key, []).append(Path(row["path"]))
    picks: list[Path] = []
    for disc in sorted(by_disc):
        files = list(dict.fromkeys(by_disc[disc]))
        files.sort(key=lambda p: (_LAUNCH_EXT_ORDER.index(p.suffix.lower())
                                  if p.suffix.lower() in _LAUNCH_EXT_ORDER else len(_LAUNCH_EXT_ORDER), p.name))
        pick = files[0]
        if pick.suffix.lower() in (".bin", ".img"):
            # a disc owned as its tracks: the sheet beside them, when one
            # names them, is what a core loads (core.games.cue_sheets)
            pick = sheet_for(pick) or pick
        picks.append(pick)
    return picks


def maybe_write_multidisc_m3u(db: GamesDatabase, game_id: int) -> Path | None:
    """Write/update a unified ``.m3u`` playlist when a multi-disc game has >=2 discs filed.

    Per docs/design-games.md §9, libretro cores key memory-card/SRAM files to
    the loaded path, so launching an ``.m3u`` keeps one save across all discs.
    The discs are the set's (each disc its own catalog game), in order; a
    disc in another folder is listed by its relative path.
    """
    game = db.get_game(game_id)
    if not game or not is_disc_system(game.get("system")):
        return None
    paths = launch_files_by_disc(db, game_id)
    if len(paths) < 2:
        return None
    parent = paths[0].parent
    if not parent.is_dir():
        return None
    discs = db.disc_set_games(game_id)
    set_name = discs[0]["name"] if discs else game["name"]
    m3u_stem = sanitize_component(clean_game_title(set_name)) or f"game_{game_id}"
    m3u_path = parent / f"{m3u_stem}.m3u"
    lines = []
    for p in paths:
        try:
            lines.append(p.name if p.parent == parent else os.path.relpath(p, parent))
        except ValueError:  # another drive (Windows): the whole path
            lines.append(str(p))
    m3u_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return m3u_path


def file_verified_rom(
    db: GamesDatabase,
    result: ScanResult,
    library_root: str | Path,
    system: str,
    *,
    template: str | None = None,
    colon_replacement: str = "delete",
    replace_existing: bool = False,
) -> tuple[Path, bool]:
    """File one VERIFIED ScanResult via the $-template organizer.

    Returns ``(dest_path, already_present)``.
    Raises ``ValueError`` if ``result.status != STATUS_VERIFIED`` or if an
    existing file at ``dest_path`` fails hash verification (when
    ``replace_existing`` is False).
    """
    if result.status != STATUS_VERIFIED or result.rom_id is None or not result.rom_name:
        raise ValueError(
            f"refusing to file unverified ROM ({result.status}): {result.entry_name}"
        )

    is_chd = result.container_format == "chd"
    # a disc kept compressed is filed under the game's name with its own
    # extension: .chd, or a GameCube / Wii disc's .rvz / .wia / .gcz
    effective_rom_name = (
        f"{result.game_name or Path(result.rom_name).stem}.chd"
        if is_chd
        else f"{result.game_name or Path(result.rom_name).stem}{Path(result.path).suffix.lower()}"
        if result.container_format in KEPT_CONTAINERS
        else result.rom_name
    )
    dest = render_game_path(
        library_root,
        system=system,
        game_name=result.game_name or result.rom_name,
        rom_name=effective_rom_name,
        region=result.region,
        revision=result.revision,
        template=template,
        colon_replacement=colon_replacement,
        ext_override=".chd" if is_chd else Path(result.path).suffix.lower() if result.container_format in KEPT_CONTAINERS else None,
    )

    expected_hashes = result.container_hashes if result.container_format in KEPT_CONTAINERS else result.hashes

    def _record_all_owned(target_dest: Path) -> None:
        rec_size = expected_hashes.size if expected_hashes else target_dest.stat().st_size
        rec_sha1 = expected_hashes.sha1 if expected_hashes else None
        if (is_chd or result.unchecked) and result.game_id is not None:
            # One verified CHD consolidates the full disc (CUE + all BIN tracks
            # or ISO) for this Redump game entry.
            game_roms = db.roms_for_game(result.game_id)
            if game_roms:
                for rom_row in game_roms:
                    db.record_owned_file(
                        rom_row["id"],
                        str(target_dest),
                        size=rec_size,
                        sha1=rec_sha1,
                        unchecked=result.unchecked,
                    )
                return
        db.record_owned_file(
            result.rom_id,
            str(target_dest),
            size=rec_size,
            sha1=rec_sha1,
            unchecked=result.unchecked,
        )

    if dest.exists() and replace_existing and expected_hashes is not None:
        # an upgrade that lands on the very same bytes: nothing to replace
        with dest.open("rb") as existing:
            same = hash_stream(existing)
        if (same.sha1, same.size) == (expected_hashes.sha1, expected_hashes.size):
            _record_all_owned(dest)
            if result.game_id is not None:
                maybe_write_multidisc_m3u(db, result.game_id)
            return dest, True

    if dest.exists() and not replace_existing:
        if expected_hashes is not None:
            with dest.open("rb") as existing:
                existing_hashes = hash_stream(existing)
            if (
                existing_hashes.sha1,
                existing_hashes.md5,
                existing_hashes.crc32,
                existing_hashes.size,
            ) != (
                expected_hashes.sha1,
                expected_hashes.md5,
                expected_hashes.crc32,
                expected_hashes.size,
            ):
                raise ValueError(
                    f"existing library copy at {dest} does not match the verified hashes"
                )
        _record_all_owned(dest)
        if result.game_id is not None:
            maybe_write_multidisc_m3u(db, result.game_id)
        return dest, True

    _extract_result_to(result, dest)
    _record_all_owned(dest)
    if result.game_id is not None:
        maybe_write_multidisc_m3u(db, result.game_id)
    logger.info("Filed verified ROM %s -> %s", effective_rom_name, dest)
    return dest, False
