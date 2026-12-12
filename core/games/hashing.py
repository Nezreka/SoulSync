"""Hashing candidate ROM files for exact DAT identification.

Hashes are computed over the content the DAT describes. Two wrinkles,
both settled in the plan (docs/design-games.md §9): a ROM inside a .zip
is hashed by its contained bytes, and SNES dumps carrying a 512-byte
copier header are hashed with the header stripped (the DAT lists the
headerless dump) — the candidate records that the header was there.

Content is always streamed in chunks, never materialised whole: a zip
entry is read through ``ZipFile.open`` and a loose file through its own
handle, so a multi-gigabyte image costs a chunk of memory, not its size.
"""

from __future__ import annotations

import binascii
import hashlib
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from utils.logging_config import get_logger

logger = get_logger("games_hashing")

_CHUNK_SIZE = 1024 * 1024

# SNES copier header: 512 bytes prepended by old dumping hardware. A
# headered file's size is a whole number of 32 KiB banks plus 512.
SNES_HEADER_SIZE = 512
SNES_BANK_SIZE = 32768

# The ways reading one file or zip entry can fail without the scan as a
# whole being at fault: OS errors, a corrupt archive, an entry using a
# compression scheme zipfile cannot decompress (NotImplementedError),
# an encrypted entry (RuntimeError), a truncated stream (EOFError), a
# corrupt deflate stream (zlib.error). One bad entry must classify as
# unknown with a reason — never abort the walk.
_ENTRY_ERRORS = (OSError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zlib.error)


@dataclass
class RomHashes:
    """The identity hashes of one ROM content blob, plus its size."""

    size: int
    crc32: str
    md5: str
    sha1: str


@dataclass
class HashedCandidate:
    """One hashable ROM content found in a scanned file.

    ``entry_name`` is the file's own name, or the contained file's name
    when the scanned file is a zip. ``entry_index`` is the entry's
    position in the zip's infolist (None for a loose file) — names are
    not unique inside a zip, so the importer re-opens the archive by
    index to extract the exact entry that was hashed. ``hashes`` are
    the primary identity (header-stripped when a copier header was
    present); ``raw_hashes`` are the unstripped content's, kept so
    identification can also try the file exactly as it sits on disk.
    """

    entry_name: str
    hashes: RomHashes
    header_stripped: bool = False
    raw_hashes: RomHashes | None = None
    entry_index: int | None = None


def hash_stream(stream: BinaryIO, skip: int = 0) -> RomHashes:
    """Hash a stream's content (after ``skip`` leading bytes) in chunks."""
    crc = 0
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    size = 0
    if skip:
        stream.seek(skip)
    while True:
        chunk = stream.read(_CHUNK_SIZE)
        if not chunk:
            break
        size += len(chunk)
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
) -> HashedCandidate:
    if _has_copier_header(system, size):
        with open_stream() as stream:
            stripped = hash_stream(stream, skip=SNES_HEADER_SIZE)
        with open_stream() as stream:
            raw = hash_stream(stream)
        return HashedCandidate(
            entry_name=entry_name, hashes=stripped, header_stripped=True,
            raw_hashes=raw, entry_index=entry_index,
        )
    with open_stream() as stream:
        return HashedCandidate(
            entry_name=entry_name, hashes=hash_stream(stream), entry_index=entry_index,
        )


def hash_candidate(
    path: str | Path, system: str
) -> tuple[list[HashedCandidate], list[tuple[str, str]]]:
    """Hash one scanned file into identification candidates.

    Returns (candidates, failures). A plain file yields one candidate;
    a zip yields one per contained file (No-Intro sets ship one rom per
    zip, but the scanner does not assume it). A file or zip entry that
    cannot be read lands in ``failures`` as (entry name, reason) so the
    scanner can classify it unknown and carry on — one corrupt entry
    never discards a zip's other candidates or aborts the walk.
    """
    path = Path(path)
    candidates: list[HashedCandidate] = []
    failures: list[tuple[str, str]] = []
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                for index, info in enumerate(archive.infolist()):
                    if info.is_dir():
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
                        logger.warning("Could not hash entry %s in %s: %s", info.filename, path, error)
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
