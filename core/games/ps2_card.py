"""A PlayStation 2 memory card, as the file the PS2 core keeps it in.

A game asks to format a card that isn't, with "No" preselected: somebody who
taps through plays for hours and can't save. So a game's first card is made
here, formatted like the console's own browser does it, and the game only
asks to make its save.

The layout is the console's: pages of 512 bytes with 16 check bytes behind
each, a superblock that says where the FAT is, the FAT, and the root folder.
"""

from __future__ import annotations

import struct
import time

MAGIC = b"Sony PS2 Memory Card Format "

_PAGE = 512
_RAW_PAGE = _PAGE + 16
_PAGES = 16384  # 8 MB
_CLUSTERS = _PAGES // 2
_FAT_LIST = 8  # the cluster that lists the FAT's own
_FAT_FIRST, _FAT_CLUSTERS = 9, 32
_FIRST_FREE = _FAT_FIRST + _FAT_CLUSTERS  # the root folder's, and what files go in after it
_USABLE = 8135
_ERASED = b"\xff" * _RAW_PAGE

_ODD = [bin(b).count("1") & 1 for b in range(256)]
_COLUMNS = [
    sum(_ODD[b & mask] << i for i, mask in enumerate((0x55, 0x33, 0x0F, 0x00, 0xAA, 0xCC, 0xF0)))
    for b in range(256)
]


def _check_bytes(chunk: bytes) -> bytes:
    """the three error-correcting bytes of 128 bytes"""
    column, even, odd = 0x77, 0x7F, 0x7F
    for i, b in enumerate(chunk):
        column ^= _COLUMNS[b]
        if _ODD[b]:
            even ^= ~i & 0x7F
            odd ^= i
    return bytes((column, even, odd))


def _page(data: bytes = b"") -> bytes:
    data = data.ljust(_PAGE, b"\xff")
    return data + b"".join(_check_bytes(data[i:i + 128]) for i in range(0, _PAGE, 128)) + bytes(4)


def _superblock() -> bytes:
    head = (MAGIC + b"1.2.0.0").ljust(40, b"\0")
    head += struct.pack(
        "<HHHHIIIIII", _PAGE, 2, 16, 0xFF00, _CLUSTERS, _FIRST_FREE, _USABLE, 0,
        _CLUSTERS // 8 - 1, _CLUSTERS // 8 - 2,  # the two blocks a write is staged in
    )
    head = head.ljust(0x50, b"\0") + struct.pack("<I", _FAT_LIST) + bytes(31 * 4)
    head += b"\xff" * 128  # no bad blocks
    head += struct.pack("<BBHIIIi", 2, 0x2B, 0, 1024, 256, 8, -1) + bytes(12)
    return head + struct.pack("<I", 8001) + bytes(8) + b"\xff" * 4 + bytes(4)


def blank_card(now: float | None = None) -> bytes:
    """an empty, formatted 8 MB card"""
    t = time.gmtime(now)
    made = struct.pack("<BBBBBBH", 0, t.tm_sec, t.tm_min, t.tm_hour, t.tm_mday, t.tm_mon, t.tm_year)

    def folder(mode: int, entries: int, name: bytes) -> bytes:
        return (struct.pack("<HHI8sII8s", mode, 0, entries, made, 0, 0, made).ljust(64, b"\0") + name).ljust(_PAGE, b"\0")

    fat = struct.pack(
        f"<{_CLUSTERS}I", 0xFFFFFFFF, *([0x7FFFFFFF] * (_USABLE - 1)), *([0xFFFFFFFF] * (_CLUSTERS - _USABLE)))
    pages = {n: _page() for n in range(_FAT_FIRST * 2)}
    pages[0] = _page(_superblock())
    pages[_FAT_LIST * 2] = _page(struct.pack(f"<{_FAT_CLUSTERS}I", *range(_FAT_FIRST, _FIRST_FREE)))
    for n in range(_FAT_CLUSTERS * 2):
        pages[_FAT_FIRST * 2 + n] = _page(fat[n * _PAGE:(n + 1) * _PAGE])
    pages[_FIRST_FREE * 2] = _page(folder(0x8427, 2, b"."))
    pages[_FIRST_FREE * 2 + 1] = _page(folder(0xA426, 0, b".."))
    return b"".join(pages.get(n, _ERASED) for n in range(_PAGES))


def has_saves(card: bytes) -> bool:
    """whether a game has saved anything on it: a formatted card whose root
    folder has more in it than itself and its parent"""
    if not card.startswith(MAGIC) or len(card) < _PAGE:
        return False
    page_len, pages_per_cluster = struct.unpack_from("<HH", card, 40)
    first_free = struct.unpack_from("<I", card, 52)[0]
    at = first_free * pages_per_cluster * (page_len + page_len // 32)
    if len(card) < at + 8:
        return False
    return struct.unpack_from("<I", card, at + 4)[0] > 2
