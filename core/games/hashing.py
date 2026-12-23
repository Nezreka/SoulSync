"""Hashing candidate ROM files for exact DAT identification.

Hashes are computed over the content the DAT describes. Four container /
header wrinkles are handled cleanly:

1. A ROM inside a ``.zip`` is hashed by its contained bytes (streamed via
   ``ZipFile.open``).
2. A ROM inside a ``.7z`` archive is extracted to a temp workspace via
   ``7z`` / ``bsdtar`` (when installed) and hashed by its contained bytes.
3. SNES dumps carrying a 512-byte copier header are hashed with the header
   stripped (the DAT lists the headerless dump) — the candidate records that
   the header was present.
4. Compressed MAME ``.chd`` disc images (Redump PS1/PS2/DC/Saturn/SegaCD/PSP)
   are NEVER hashed as raw compressed container bytes (which would never match
   a Redump ``.bin``/``.iso`` hash and falsely flag valid dumps as
   ``bad_dump``). Instead, the CHD header is parsed, ``chdman verify``
   confirms internal hunk integrity, DVD/ISO CHDs are matched by their
   verified uncompressed ``rawsha1``, and CD-ROM/GD-ROM CHDs are extracted via
   ``chdman extractcd`` so every individual track ``.bin`` is hashed against
   the Redump DAT.

Content is always streamed in chunks, never materialised whole in memory.
"""

from __future__ import annotations

import binascii
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import zipfile
import zlib
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from core.games.scan_filter import is_rom_candidate_name
from utils.logging_config import get_logger

logger = get_logger("games_hashing")

_CHUNK_SIZE = 1024 * 1024

# SNES copier header: 512 bytes prepended by old dumping hardware. A
# headered file's size is a whole number of 32 KiB banks plus 512.
SNES_HEADER_SIZE = 512
SNES_BANK_SIZE = 32768

_CHD_MAGIC = b"MComprHD"
_SEVENZ_MAGIC = b"7z\xbc\xaf\x27\x1c"
_CD_META_TAGS = frozenset({b"CHT2", b"CHTR", b"CHGD", b"CHGT"})

# CUE track / index parser (fallback when chdman lacks --splitbin).
_CUE_TRACK_RE = re.compile(r"^\s*TRACK\s+(\d+)\s+(\S+)", re.IGNORECASE)
_CUE_INDEX_RE = re.compile(r"^\s*INDEX\s+(\d+)\s+(\d+):(\d+):(\d+)", re.IGNORECASE)

# Cached probe for system 7z / bsdtar extractor.
_7Z_EXTRACTOR_CACHE: tuple[str, str] | None | bool = False

# The ways reading one file or zip entry can fail without the scan as a
# whole being at fault: OS errors, a corrupt archive, an entry using a
# compression scheme zipfile cannot decompress (NotImplementedError),
# an encrypted entry (RuntimeError), a truncated stream (EOFError), a
# corrupt deflate stream (zlib.error). One bad entry must classify as
# unknown with a reason — never abort the walk.
_ENTRY_ERRORS = (
    OSError,
    zipfile.BadZipFile,
    NotImplementedError,
    RuntimeError,
    EOFError,
    zlib.error,
)


@dataclass
class RomHashes:
    """The identity hashes of one ROM content blob, plus its size."""

    size: int
    crc32: str
    md5: str
    sha1: str


@dataclass
class ChdHeader:
    """Parsed MAME CHD container header (v3 / v4 / v5)."""

    version: int
    header_len: int
    logical_bytes: int
    hunk_bytes: int
    unit_bytes: int
    meta_offset: int
    compressors: list[str] = field(default_factory=list)
    raw_sha1: str = ""
    sha1: str = ""
    is_cd: bool = False
    track_count: int = 0


@dataclass
class HashedCandidate:
    """One hashable ROM content found in a scanned file.

    ``entry_name`` is the file's own name, or the contained file's name
    when the scanned file is an archive or CHD track. ``entry_index`` is
    the entry's position in a zip's infolist (None for loose/CHD/7z files).
    ``hashes`` are the primary identity (header-stripped when a copier
    header was present, or the uncompressed Redump track/ISO hashes for a
    CHD); ``raw_hashes`` are the unstripped content's, kept so
    identification can also try the file exactly as it sits on disk.

    For container formats where the library keeps the container (``"chd"``)
    or extracts via an external tool (``"7z"``), ``container_format`` records
    the format, ``container_hashes`` holds the container file's own on-disk
    hashes (used for post-copy integrity checks), and ``archive_member``
    identifies the member inside a ``.7z`` archive.
    """

    entry_name: str
    hashes: RomHashes
    header_stripped: bool = False
    raw_hashes: RomHashes | None = None
    entry_index: int | None = None
    container_format: str | None = None
    container_hashes: RomHashes | None = None
    archive_member: str | None = None
    # an .rvz kept without a checksum check (DolphinTool isn't installed):
    # ``hashes`` are the file's own, which no DAT lists
    unchecked: bool = False


def hash_stream(stream: BinaryIO, skip: int = 0, limit: int | None = None) -> RomHashes:
    """Hash a stream's content (after ``skip`` leading bytes, up to ``limit``) in chunks."""
    crc = 0
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    size = 0
    if skip:
        stream.seek(skip)
    remaining = limit
    while True:
        to_read = _CHUNK_SIZE if remaining is None else min(_CHUNK_SIZE, remaining)
        if to_read <= 0:
            break
        chunk = stream.read(to_read)
        if not chunk:
            break
        size += len(chunk)
        if remaining is not None:
            remaining -= len(chunk)
        crc = binascii.crc32(chunk, crc)
        md5.update(chunk)
        sha1.update(chunk)
    return RomHashes(
        size=size,
        crc32=f"{crc & 0xFFFFFFFF:08x}",
        md5=md5.hexdigest(),
        sha1=sha1.hexdigest(),
    )


def _has_copier_header(system: str, size: int) -> bool:
    return system == "snes" and size > SNES_HEADER_SIZE and size % SNES_BANK_SIZE == SNES_HEADER_SIZE


def _candidate(
    entry_name: str,
    open_stream: Callable[[], BinaryIO],
    size: int,
    system: str,
    entry_index: int | None = None,
    container_format: str | None = None,
    archive_member: str | None = None,
) -> HashedCandidate:
    if _has_copier_header(system, size):
        with open_stream() as stream:
            stripped = hash_stream(stream, skip=SNES_HEADER_SIZE)
        with open_stream() as stream:
            raw = hash_stream(stream)
        return HashedCandidate(
            entry_name=entry_name,
            hashes=stripped,
            header_stripped=True,
            raw_hashes=raw,
            entry_index=entry_index,
            container_format=container_format,
            archive_member=archive_member,
        )
    with open_stream() as stream:
        return HashedCandidate(
            entry_name=entry_name,
            hashes=hash_stream(stream),
            entry_index=entry_index,
            container_format=container_format,
            archive_member=archive_member,
        )


def is_chd_file(path: str | Path) -> bool:
    """True when ``path`` carries the 8-byte ``MComprHD`` CHD container magic."""
    p = Path(path)
    if p.suffix.lower() != ".chd":
        return False
    try:
        with p.open("rb") as fh:
            return fh.read(8) == _CHD_MAGIC
    except OSError:
        return False


def is_7z_file(path: str | Path) -> bool:
    """True when ``path`` carries the 6-byte 7-Zip archive magic."""
    p = Path(path)
    if p.suffix.lower() != ".7z":
        return False
    try:
        with p.open("rb") as fh:
            return fh.read(6) == _SEVENZ_MAGIC
    except OSError:
        return False


def read_chd_header(path: str | Path) -> ChdHeader | None:
    """Parse a CHD v3/v4/v5 binary header and inspect its metadata tags."""
    p = Path(path)
    try:
        with p.open("rb") as fh:
            prefix = fh.read(16)
            if len(prefix) < 16 or prefix[:8] != _CHD_MAGIC:
                return None
            header_len, version = struct.unpack(">II", prefix[8:16])
            fh.seek(0)
            raw = fh.read(max(header_len, 124))
            if len(raw) < header_len:
                return None

            compressors: list[str] = []
            logical_bytes = 0
            meta_offset = 0
            hunk_bytes = 0
            unit_bytes = 0
            raw_sha1 = ""
            sha1 = ""

            if version == 5 and len(raw) >= 124:
                for i in range(4):
                    fourcc = raw[16 + i * 4 : 20 + i * 4]
                    if fourcc != b"\x00\x00\x00\x00":
                        compressors.append(fourcc.decode("ascii", errors="replace"))
                logical_bytes, _map_offset, meta_offset = struct.unpack(">QQQ", raw[32:56])
                hunk_bytes, unit_bytes = struct.unpack(">II", raw[56:64])
                raw_sha1 = raw[64:84].hex()
                sha1 = raw[84:104].hex()
            elif version == 4 and len(raw) >= 108:
                logical_bytes, meta_offset = struct.unpack(">QQ", raw[28:44])
                hunk_bytes = struct.unpack(">I", raw[44:48])[0]
                sha1 = raw[48:68].hex()
                raw_sha1 = raw[88:108].hex()
            elif version == 3 and len(raw) >= 120:
                logical_bytes, meta_offset = struct.unpack(">QQ", raw[28:44])
                hunk_bytes = struct.unpack(">I", raw[76:80])[0]
                sha1 = raw[80:100].hex()
            else:
                return None

            # Walk metadata linked list to detect CD/GD-ROM tracks.
            is_cd = False
            track_count = 0
            seen_offsets: set[int] = set()
            cursor = meta_offset
            while cursor and cursor not in seen_offsets and len(seen_offsets) < 256:
                seen_offsets.add(cursor)
                fh.seek(cursor)
                mhdr = fh.read(16)
                if len(mhdr) < 16:
                    break
                mtag = mhdr[0:4]
                next_off = struct.unpack(">Q", mhdr[8:16])[0]
                if mtag in _CD_META_TAGS:
                    is_cd = True
                    track_count += 1
                cursor = next_off

            return ChdHeader(
                version=version,
                header_len=header_len,
                logical_bytes=logical_bytes,
                hunk_bytes=hunk_bytes,
                unit_bytes=unit_bytes,
                meta_offset=meta_offset,
                compressors=compressors,
                raw_sha1="" if raw_sha1 == "0" * 40 else raw_sha1,
                sha1="" if sha1 == "0" * 40 else sha1,
                is_cd=is_cd,
                track_count=track_count,
            )
    except (OSError, struct.error):
        return None


def find_chdman(explicit: str | None = None) -> str | None:
    """Locate ``chdman`` on PATH or in local SoulSync tool folders."""
    if explicit and Path(explicit).is_file():
        return str(explicit)
    found = shutil.which("chdman")
    if found:
        return found
    for rel in (
        Path("tools/chdman.exe"),
        Path("tools/chdman"),
        Path("config/tools/chdman.exe"),
        Path("config/tools/chdman"),
    ):
        if rel.is_file():
            return str(rel.resolve())
    return None


# a GameCube / Wii disc in Dolphin's compressed formats: kept as it is,
# verified through the ISO it holds (the DAT lists the ISO)
DOLPHIN_CONTAINER_EXTS = (".rvz", ".wia", ".gcz")
# containers the library keeps whole, verified through what they hold
KEPT_CONTAINERS = ("chd", "rvz", "cso", "ciso", "pbp", "xiso", "ecm")


def find_dolphin_tool(explicit: str | None = None) -> str | None:
    """Locate Dolphin's ``DolphinTool`` (``dolphin-tool`` on Linux) on PATH or
    in SoulSync's tool folders."""
    if explicit and Path(explicit).is_file():
        return str(explicit)
    for name in ("DolphinTool", "dolphin-tool"):
        found = shutil.which(name)
        if found:
            return found
    for rel in (
        Path("tools/DolphinTool.exe"),
        Path("tools/dolphin-tool"),
        Path("config/tools/DolphinTool.exe"),
        Path("config/tools/dolphin-tool"),
        Path("config/tools/Dolphin-x64/DolphinTool.exe"),
    ):
        if rel.is_file():
            return str(rel.resolve())
    return None


def hash_dolphin_container_candidate(
    path: Path,
    system: str,
    *,
    tool_bin: str | None = None,
    runner=None,
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Verify an ``.rvz`` / ``.wia`` / ``.gcz`` disc against the DAT: DolphinTool
    turns it back into the ISO it holds (beside it, never on the system
    drive), the ISO is hashed, then deleted. The library keeps the
    compressed file; an NKit image (scrubbed) won't match, as with NKit ISOs."""
    run_fn = runner or subprocess.run
    binary = find_dolphin_tool(tool_bin)
    if not binary:
        # no DolphinTool: the disc can't be checked. it's handed on unchecked,
        # and a download names the game it's for (acquisition decides)
        with path.open("rb") as fh:
            own = hash_stream(fh)
        return [HashedCandidate(
            entry_name=path.name,
            hashes=own,
            container_format="rvz",
            container_hashes=own,
            unchecked=True,
        )], []
    with tempfile.TemporaryDirectory(prefix=".soulsync_rvz_", dir=str(path.parent)) as tmp:
        iso = Path(tmp) / (path.stem + ".iso")
        try:
            proc = run_fn(
                [binary, "convert", f"--input={path}", f"--output={iso}", "--format=iso"],
                capture_output=True,
                text=True,
                check=False,
                timeout=1800,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return [], [(path.name, f"DolphinTool could not run: {exc}")]
        if getattr(proc, "returncode", 1) != 0 or not iso.is_file():
            err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "").strip()
            snippet = err.splitlines()[-1][:200] if err else "conversion failed"
            return [], [(path.name, f"DolphinTool couldn't read this disc: {snippet}")]
        with iso.open("rb") as fh:
            iso_hashes = hash_stream(fh)
    with path.open("rb") as fh:
        container_hashes = hash_stream(fh)
    return [HashedCandidate(
        entry_name=path.stem + ".iso",
        hashes=iso_hashes,
        container_format="rvz",
        container_hashes=container_hashes,
    )], []


def find_7z_extractor() -> tuple[str, str] | None:
    """Locate a ``.7z`` extractor (``7z``, ``7zz``, ``bsdtar``, or Windows ``tar``)."""
    global _7Z_EXTRACTOR_CACHE
    if _7Z_EXTRACTOR_CACHE is not False:
        return _7Z_EXTRACTOR_CACHE
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            _7Z_EXTRACTOR_CACHE = ("7z", found)
            return _7Z_EXTRACTOR_CACHE
    bsdtar = shutil.which("bsdtar")
    if bsdtar:
        _7Z_EXTRACTOR_CACHE = ("bsdtar", bsdtar)
        return _7Z_EXTRACTOR_CACHE
    tar_bin = shutil.which("tar")
    if tar_bin:
        try:
            proc = subprocess.run(
                [tar_bin, "--version"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            out = f"{proc.stdout or ''} {proc.stderr or ''}".lower()
            if "bsdtar" in out or "libarchive" in out:
                _7Z_EXTRACTOR_CACHE = ("bsdtar", tar_bin)
                return _7Z_EXTRACTOR_CACHE
        except (OSError, subprocess.SubprocessError):
            pass
    _7Z_EXTRACTOR_CACHE = None
    return None


def _slice_cue_bin_tracks(cue_path: Path, bin_path: Path) -> list[tuple[str, int, int]]:
    """Compute per-track ``(label, start_byte, byte_length)`` slices from a CUE sheet."""
    total_size = bin_path.stat().st_size
    tracks: list[dict] = []
    current: dict | None = None
    try:
        lines = cue_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    for line in lines:
        tm = _CUE_TRACK_RE.match(line)
        if tm:
            tnum = int(tm.group(1))
            tmode = tm.group(2).upper()
            sector_bytes = 2048 if "2048" in tmode else 2352
            current = {"num": tnum, "sector_bytes": sector_bytes, "start_frame": None}
            tracks.append(current)
            continue
        im = _CUE_INDEX_RE.match(line)
        if im and current is not None:
            mm, ss, ff = int(im.group(2)), int(im.group(3)), int(im.group(4))
            frame = (mm * 60 + ss) * 75 + ff
            # Redump splits tracks at their earliest index (INDEX 00 if present, else INDEX 01).
            if current["start_frame"] is None or frame < current["start_frame"]:
                current["start_frame"] = frame

    valid = [t for t in tracks if t["start_frame"] is not None]
    if not valid:
        return []

    slices: list[tuple[str, int, int]] = []
    for idx, tr in enumerate(valid):
        start_byte = tr["start_frame"] * tr["sector_bytes"]
        if idx + 1 < len(valid):
            end_byte = valid[idx + 1]["start_frame"] * valid[idx + 1]["sector_bytes"]
        else:
            end_byte = total_size
        length = max(0, min(end_byte, total_size) - start_byte)
        if length > 0:
            slices.append((f"Track {tr['num']:02d}.bin", start_byte, length))
    return slices


def hash_chd_candidate(
    path: Path,
    system: str,
    *,
    chdman_bin: str | None = None,
    runner=None,
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Verify and hash a ``.chd`` disc image against Redump DAT hashes.

    1. Parses the CHD v3/v4/v5 header.
    2. Runs ``chdman verify`` to confirm internal hunk integrity.
    3. For single-track DVD/ISO CHDs, emits the verified uncompressed
       ``raw_sha1`` directly (zero temp disk extraction for multi-GB ISOs).
    4. For CD-ROM/GD-ROM CHDs (PS1, Saturn, Sega CD, Dreamcast, PCE-CD),
       extracts individual tracks via ``chdman extractcd --splitbin`` (with
       CUE-slicing fallback for older ``chdman`` versions) and hashes each
       extracted ``.bin`` track so Redump per-track SHA1/MD5/CRC32 matches.
    """
    run_fn = runner or subprocess.run
    header = read_chd_header(path)
    if header is None:
        return [], [(path.name, "invalid or corrupt CHD header")]

    binary = find_chdman(chdman_bin)
    if not binary:
        return [], [(
            path.name,
            "chdman is required to verify .chd disc images against Redump DATs "
            "(install it in Settings → Library → Emulation & BIOS, or add chdman to PATH)",
        )]

    try:
        verify_proc = run_fn(
            [binary, "verify", "-i", str(path)],
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], [(path.name, f"chdman verify could not run: {exc}")]

    if getattr(verify_proc, "returncode", 1) != 0:
        err = (getattr(verify_proc, "stderr", "") or getattr(verify_proc, "stdout", "")).strip()
        snippet = err.splitlines()[-1][:200] if err else "internal checksum mismatch"
        return [], [(path.name, f"CHD integrity check failed (chdman verify): {snippet}")]

    with path.open("rb") as fh:
        container_hashes = hash_stream(fh)

    # Single-track DVD/ISO CHD (e.g. PS2, PSP, GameCube): raw_sha1 is the
    # verified SHA-1 of the uncompressed ISO stream.
    if not header.is_cd and header.raw_sha1:
        return [
            HashedCandidate(
                entry_name=path.name,
                hashes=RomHashes(
                    size=header.logical_bytes,
                    crc32="",
                    md5="",
                    sha1=header.raw_sha1,
                ),
                container_format="chd",
                container_hashes=container_hashes,
            )
        ], []

    # CD-ROM / GD-ROM CHD: extract tracks to a temp dir and hash every .bin track.
    candidates: list[HashedCandidate] = []
    with tempfile.TemporaryDirectory(prefix="soulsync_chd_verify_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        cue_out = tmp_path / "disc.cue"
        try:
            ext_proc = run_fn(
                [binary, "extractcd", "-i", str(path), "-o", str(cue_out), "-sb"],
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
            )
            if getattr(ext_proc, "returncode", 1) != 0:
                # Older chdman builds (<0.254) do not accept -sb; extract single .bin + .cue.
                for leftover in tmp_path.iterdir():
                    leftover.unlink(missing_ok=True)
                ext_proc = run_fn(
                    [binary, "extractcd", "-i", str(path), "-o", str(cue_out)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=900,
                )
        except (OSError, subprocess.SubprocessError) as exc:
            return [], [(path.name, f"chdman extractcd failed: {exc}")]

        if getattr(ext_proc, "returncode", 1) != 0:
            err = (getattr(ext_proc, "stderr", "") or getattr(ext_proc, "stdout", "")).strip()
            snippet = err.splitlines()[-1][:200] if err else "extractcd failed"
            return [], [(path.name, f"CHD track extraction failed: {snippet}")]

        bin_files = sorted(
            (p for p in tmp_path.iterdir() if p.is_file() and p.suffix.lower() == ".bin"),
            key=lambda p: p.name,
        )
        if not bin_files:
            return [], [(path.name, "chdman extractcd produced no track .bin files")]

        if len(bin_files) == 1 and cue_out.is_file():
            slices = _slice_cue_bin_tracks(cue_out, bin_files[0])
            if len(slices) >= 2:
                with bin_files[0].open("rb") as bin_fh:
                    for label, start_byte, byte_len in slices:
                        track_hashes = hash_stream(bin_fh, skip=start_byte, limit=byte_len)
                        candidates.append(
                            HashedCandidate(
                                entry_name=f"{path.name}::{label}",
                                hashes=track_hashes,
                                container_format="chd",
                                container_hashes=container_hashes,
                            )
                        )
                return candidates, []

        for bf in bin_files:
            with bf.open("rb") as fh:
                track_hashes = hash_stream(fh)
            entry_label = path.name if len(bin_files) == 1 else f"{path.name}::{bf.name}"
            candidates.append(
                HashedCandidate(
                    entry_name=entry_label,
                    hashes=track_hashes,
                    container_format="chd",
                    container_hashes=container_hashes,
                )
            )

    return candidates, []


def extract_7z_all(archive_path: Path, dest_dir: Path) -> None:
    """Extract a ``.7z`` archive into ``dest_dir`` using ``7z`` or ``bsdtar``."""
    extractor = find_7z_extractor()
    if extractor is None:
        raise RuntimeError(
            "7z or bsdtar is required to inspect .7z archives "
            "(install p7zip / libarchive-tools)"
        )
    kind, binary = extractor
    if kind == "7z":
        cmd = [binary, "x", "-y", f"-o{dest_dir}", str(archive_path)]
    else:
        cmd = [binary, "-xf", str(archive_path), "-C", str(dest_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=600)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        snippet = err.splitlines()[-1][:200] if err else "extraction failed"
        raise RuntimeError(f"could not extract .7z archive: {snippet}")


_open_7z = threading.local()


@contextmanager
def keep_7z_open():
    """While this is open (on this thread) the last .7z read stays unpacked. It's
    packed as one piece, so a disc of 20 tracks was unpacked 20 times over."""
    if getattr(_open_7z, "kept", None) is not None:
        yield  # an outer one holds it
        return
    _open_7z.kept = {}
    try:
        yield
    finally:
        kept, _open_7z.kept = _open_7z.kept, None
        for tmp in kept.values():
            tmp.cleanup()


@contextmanager
def _unpacked_7z(path: Path):
    kept = getattr(_open_7z, "kept", None)
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if kept is not None and key in kept:
        yield Path(kept[key].name).resolve()
        return
    if kept:
        for other in list(kept):  # one at a time: a folder of them would fill the disk
            kept.pop(other).cleanup()
    tmp = tempfile.TemporaryDirectory(prefix="soulsync_7z_", ignore_cleanup_errors=True)
    try:
        root = Path(tmp.name).resolve()
        extract_7z_all(path, root)
        if kept is not None:
            kept[key] = tmp
        yield root
    finally:
        if kept is None or kept.get(key) is not tmp:
            tmp.cleanup()


def extract_7z_member(
    archive_path: Path,
    member_rel: str,
    dest_path: Path,
    *,
    strip_header: bool = False,
) -> None:
    """Extract one verified member from a ``.7z`` archive to ``dest_path``."""
    with _unpacked_7z(archive_path) as root:
        target = (root / member_rel).resolve()
        try:
            target.relative_to(root)
        except ValueError as err:
            raise ValueError(f"archive member {member_rel!r} escapes temp root") from err
        if not target.is_file():
            raise FileNotFoundError(f"archive member {member_rel!r} not found in {archive_path.name}")
        with target.open("rb") as src:
            if strip_header:
                skipped = src.read(SNES_HEADER_SIZE)
                if len(skipped) != SNES_HEADER_SIZE:
                    raise ValueError("content shorter than its copier header")
            with dest_path.open("wb") as out:
                shutil.copyfileobj(src, out)


def hash_7z_candidate(
    path: Path, system: str
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Extract a ``.7z`` archive to a temp dir and hash every contained ROM file."""
    candidates: list[HashedCandidate] = []
    failures: list[tuple[str, str]] = []
    with ExitStack() as opened:
        try:
            root = opened.enter_context(_unpacked_7z(path))
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return [], [(path.name, str(exc))]

        for item in sorted(p for p in root.rglob("*") if p.is_file()):
            if not is_rom_candidate_name(item.name):
                continue
            try:
                rel = item.resolve().relative_to(root).as_posix()
            except ValueError:
                continue
            try:
                size = item.stat().st_size
                candidates.append(
                    _candidate(
                        item.name,
                        lambda p=item: p.open("rb"),
                        size,
                        system,
                        container_format="7z",
                        archive_member=rel,
                    )
                )
            except (*_ENTRY_ERRORS, ValueError) as exc:
                logger.warning("Could not hash %s inside %s: %s", rel, path, exc)
                failures.append((rel, str(exc)))
    return candidates, failures


def hash_candidate(
    path: str | Path, system: str
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Hash one scanned file into identification candidates.

    Returns (candidates, failures). A plain file yields one candidate;
    a zip or 7z yields one per contained file; a CHD yields its verified
    uncompressed ISO/track candidates. A file or entry that cannot be read
    lands in ``failures`` as (entry name, reason) so the scanner can classify
    it unknown and carry on — one corrupt entry never discards other
    candidates or aborts the walk.
    """
    path = Path(path)
    candidates: list[HashedCandidate] = []
    failures: list[tuple[str, str]] = []
    try:
        if is_chd_file(path):
            return hash_chd_candidate(path, system)
        if path.suffix.lower() in DOLPHIN_CONTAINER_EXTS:
            return hash_dolphin_container_candidate(path, system)
        if is_7z_file(path):
            return hash_7z_candidate(path, system)
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                for index, info in enumerate(archive.infolist()):
                    if info.is_dir() or not is_rom_candidate_name(Path(info.filename).name):
                        # a box scan or manual zipped with the ROM isn't one
                        continue
                    try:
                        candidate = _candidate(
                            info.filename,
                            lambda info=info: archive.open(info),
                            info.file_size,
                            system,
                            entry_index=index,
                        )
                        # The archive directory's declared size is the
                        # sanity check on what was actually streamed.
                        actual = (
                            candidate.raw_hashes.size
                            if candidate.raw_hashes is not None
                            else candidate.hashes.size
                        )
                        if actual != info.file_size:
                            raise ValueError(
                                f"entry declares {info.file_size} bytes but streams {actual}"
                            )
                    except (*_ENTRY_ERRORS, ValueError) as error:
                        logger.warning(
                            "Could not hash entry %s in %s: %s", info.filename, path, error
                        )
                        failures.append((info.filename, str(error)))
                        continue
                    candidates.append(candidate)
            return candidates, failures
        size = path.stat().st_size
        return [_candidate(path.name, lambda: path.open("rb"), size, system)], failures
    except _ENTRY_ERRORS as error:
        logger.warning("Could not hash %s: %s", path, error)
        failures.append((path.name, str(error)))
        return candidates, failures


def hash_download_candidate(
    path: Path, system: str
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Only single-game downloads may keep a disc we cannot unpack.

    A missing decoder is distinct from a decoder reporting an error. Never
    retry a failed conversion, failed integrity check or DAT miss by name.
    """
    from core.games.systems import valid_extensions_for

    ext = path.suffix.lower()
    if ext not in valid_extensions_for(system, include_archives=False):
        return hash_candidate(path, system)
    if ext == ".chd":
        if not is_chd_file(path) or find_chdman():
            return hash_candidate(path, system)
        header = read_chd_header(path)
        if not header or not header.logical_bytes or not header.hunk_bytes:
            return [], [(path.name, "invalid CHD header")]
    elif ext in DOLPHIN_CONTAINER_EXTS:
        if find_dolphin_tool():
            return hash_candidate(path, system)
    elif ext[1:] not in KEPT_CONTAINERS:
        return hash_candidate(path, system)

    try:
        with path.open("rb") as fh:
            # Avoid trusting a renamed archive, executable or empty file.
            if ext == ".xiso":
                fh.seek(0x10000)
                valid = fh.read(20) == b"MICROSOFT*XBOX*MEDIA"
            elif ext == ".chd":
                valid = path.stat().st_size > header.header_len
            elif ext in {".cso", ".ciso"}:
                # PSP and GameCube use the same magic but different layouts.
                prefix = fh.read(24)
                valid = len(prefix) == 24 and prefix.startswith(b"CISO")
                if valid:
                    field = int.from_bytes(prefix[4:8], "little")
                    if ext == ".cso":
                        valid = field in (0, 24) and int.from_bytes(prefix[16:20], "little") > 0
                    else:
                        valid = field >= 2048 and field & (field - 1) == 0
            elif ext == ".pbp":
                prefix = fh.read(40)
                valid = len(prefix) == 40 and prefix.startswith(b"\0PBP")
                if valid:
                    fh.seek(int.from_bytes(prefix[36:40], "little"))
                    valid = fh.read(12).startswith((b"PSISOIMG", b"PSTITLEIMG"))
            else:
                signatures = {
                    ".ecm": b"ECM\0",
                    ".rvz": b"RVZ\x01", ".wia": b"WIA\x01", ".gcz": b"\x01\xc0\x0b\xb1",
                }
                valid = fh.read(4) == signatures[ext] and len(fh.read(32)) == 32
            if not valid:
                return [], [(path.name, f"invalid {ext} disc header")]
            fh.seek(0)
            own = hash_stream(fh)
    except OSError as exc:
        return [], [(path.name, str(exc))]
    kind = "rvz" if ext in DOLPHIN_CONTAINER_EXTS else ext[1:]
    return [HashedCandidate(entry_name=path.name, hashes=own, container_format=kind,
                            container_hashes=own, unchecked=True)], []
