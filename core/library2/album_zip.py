"""An album as one ZIP, written while it is sent.

Nothing is packed first: no temp file, no waiting, and the files go in as they
are (stored, music doesn't get smaller). Their sizes are known, so the ZIP's is
too, and the browser can show how far it is. The database is done with before
the first byte goes out.
"""

from __future__ import annotations

import os
import struct
import time
import zlib
from dataclasses import dataclass
from io import BytesIO
from typing import BinaryIO, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union
from urllib.parse import quote

_CHUNK = 256 * 1024
#: from this size on a number no longer fits the plain format: the field says
#: so (_WIDE) and the number itself goes in the 64 bit one beside it
_LIMIT = 0xFFFFFFFF
_WIDE = 0xFFFFFFFF
#: utf-8 names, and a file's checksum behind it instead of in front
_FLAGS = 0x0808


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    open: Callable[[], BinaryIO]
    modified: float = 0.0


def _stamp(modified: float) -> Tuple[int, int]:
    """(time, date) the way a zip writes them, never before 1980"""
    t = time.localtime(max(modified, 0))
    if t.tm_year < 1980:
        return 0, 0x21
    return t.tm_hour << 11 | t.tm_min << 5 | t.tm_sec // 2, (t.tm_year - 1980) << 9 | t.tm_mon << 5 | t.tm_mday


def _field(number: int) -> int:
    return _WIDE if number >= _LIMIT else number


def _layout(entries: Sequence[Entry], checksums: Sequence[int]) -> Iterator[Union[bytes, int]]:
    """The ZIP around its files: bytes, and an entry's index where its content
    goes. ``checksums`` is filled in by the reader as it passes each one."""
    at, directory = 0, []
    for index, entry in enumerate(entries):
        name = entry.name.encode("utf-8")
        big = entry.size >= _LIMIT
        clock, day = _stamp(entry.modified)
        extra = struct.pack("<HHQQ", 1, 16, 0, 0) if big else b""
        unknown = _WIDE if big else 0
        head = struct.pack("<IHHHHHIIIHH", 0x04034B50, 45 if big else 20, _FLAGS, 0, clock, day, 0,
                           unknown, unknown, len(name), len(extra)) + name + extra
        yield head
        yield index
        tail = struct.pack("<IIQQ" if big else "<IIII", 0x08074B50, checksums[index], entry.size, entry.size)
        yield tail

        wide = struct.pack("<QQ", entry.size, entry.size) if big else b""
        if at >= _LIMIT:
            wide += struct.pack("<Q", at)
        extra = struct.pack("<HH", 1, len(wide)) + wide if wide else b""
        size = _field(entry.size)
        directory.append(struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 3 << 8 | 45, 45 if wide else 20, _FLAGS, 0, clock, day,
            checksums[index], size, size, len(name), len(extra), 0, 0, 0, 0o644 << 16, _field(at)) + name + extra)
        at += len(head) + entry.size + len(tail)
    listing, count = b"".join(directory), len(directory)
    yield listing
    if at >= _LIMIT:
        yield struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, count, count, len(listing), at)
        yield struct.pack("<IIQI", 0x07064B50, 0, at + len(listing), 1)
    yield struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, count, count, len(listing), _field(at), 0)


def zip_length(entries: Sequence[Entry]) -> int:
    return sum(entries[part].size if isinstance(part, int) else len(part)
               for part in _layout(entries, [0] * len(entries)))


def zip_stream(entries: Sequence[Entry]) -> Iterator[bytes]:
    """The ZIP's bytes. A file that got shorter since it was measured ends the
    download as broken: better than an album with half a song in it."""
    checksums = [0] * len(entries)
    for part in _layout(entries, checksums):
        if not isinstance(part, int):
            yield part
            continue
        left = entries[part].size
        with entries[part].open() as handle:
            while left:
                chunk = handle.read(min(_CHUNK, left))
                if not chunk:
                    raise OSError(f"{entries[part].name} got shorter while it was sent")
                left -= len(chunk)
                checksums[part] = zlib.crc32(chunk, checksums[part])
                yield chunk


# ── what goes in ─────────────────────────────────────────────────────────

def _cover(conn, database, config_manager, album_id: int) -> Optional[bytes]:
    """the album's picture as SoulSync shows it, else the one in its folder"""
    from core.library2.artwork import _folder_art_for_album, artwork_file
    try:
        return artwork_file(database, "album", album_id).read_bytes()
    except OSError:
        return _folder_art_for_album(conn, config_manager, album_id)


def album_entries(database, config_manager, album_id: int,
                  files: Sequence[Tuple[int, str]]) -> Tuple[str, List[Entry]]:
    """(the album's name, its folder as entries) for ``files``: the (track id,
    path) pairs the caller may have, in order. Raises OSError when one is gone."""
    from core.player.offline_jobs import clean_name

    with database._get_connection() as conn:
        album = conn.execute(
            "SELECT al.title, ar.name FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            "WHERE al.id = ?", (album_id,)).fetchone()
        tracks = {r[0]: r for r in conn.execute(
            "SELECT id, title, track_number, COALESCE(disc_number, 1) FROM lib2_tracks WHERE album_id = ?",
            (album_id,))}
        cover = _cover(conn, database, config_manager, album_id)
    name = clean_name(" - ".join(x for x in (album[1], album[0]) if x) if album else "Album")
    several_discs = len({tracks[i][3] for i, _path in files if i in tracks}) > 1
    entries: List[Entry] = []
    taken: Dict[str, int] = {}

    def add(base: str, ext: str, size: int, opener: Callable[[], BinaryIO], modified: float) -> None:
        # two songs with one number and name (a wrong tag) are still two files
        key = f"{base}{ext}".lower()
        taken[key] = taken.get(key, 0) + 1
        again = f" ({taken[key]})" if taken[key] > 1 else ""
        entries.append(Entry(f"{name}/{base}{again}{ext}", size, opener, modified))

    for track_id, path in files:
        _id, title, number, disc = tracks.get(track_id) or (track_id, None, None, 1)
        ahead = f"{number:02d} " if number else ""
        if ahead and several_discs:
            ahead = f"{disc}-{ahead}"
        found = os.stat(path)
        add(ahead + clean_name(title or "Track"), os.path.splitext(path)[1].lower(), found.st_size,
            lambda path=path: open(path, "rb"), found.st_mtime)
    if cover:
        ext = ".png" if cover.startswith(b"\x89PNG") else ".webp" if cover[8:12] == b"WEBP" else ".jpg"
        add("cover", ext, len(cover), lambda: BytesIO(cover), time.time())
    return name, entries


def zip_headers(name: str, length: int) -> Dict[str, str]:
    """a download called ``name``.zip whatever letters it has, with a plain
    name for whatever can't read the real one"""
    plain = " ".join(name.encode("ascii", "ignore").decode().replace('"', "").split()).strip(" .-") or "Album"
    return {"Content-Length": str(length), "Cache-Control": "no-store",
            "Content-Disposition": f"attachment; filename=\"{plain}.zip\"; filename*=UTF-8''{quote(name + '.zip')}"}
