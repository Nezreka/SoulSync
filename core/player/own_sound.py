"""the sound of a song from a music service, as a player asks for it (#2994):
all of it or a piece, so it starts at once and seeks. nothing is written.

deezer hands out the file with every third 2 KB block scrambled. the download
client saves it unscrambled (core/deezer_download_client.py); here the same is
done to the piece a player asks for. the others hand it out as it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Optional, Tuple

import requests
from flask import Response

from core.deezer_download_client import _CHUNK_SIZE as BLOCK
from core.deezer_download_client import _decrypt_chunk
from utils.logging_config import get_logger

logger = get_logger("player.own_sound")

_READ = 64 * 1024
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


@dataclass(frozen=True)
class Address:
    url: str
    mime: str
    seconds: Optional[int] = None
    size: int = 0           # 0: the service didn't say
    key: Optional[bytes] = None     # deezer's: what unscrambles it


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def plain(pieces: Iterable[bytes], key: Optional[bytes], block: int) -> Iterator[bytes]:
    """the song's own bytes. ``block``: the number of the first block in
    ``pieces``, which starts exactly where that block does"""
    held = b""
    for piece in pieces:
        held += piece
        whole = len(held) - len(held) % BLOCK
        out = bytearray()
        for at in range(0, whole, BLOCK):
            part = held[at:at + BLOCK]
            out += _decrypt_chunk(part, key) if key and block % 3 == 0 else part
            block += 1
        held = held[whole:]
        if out:
            yield bytes(out)
    if held:                # the last block, when it's a short one, is never scrambled
        yield held


def wanted(range_header: Optional[str], size: int) -> Optional[Tuple[int, Optional[int]]]:
    """(first byte, last byte or None) a player asks for, None: the whole song"""
    asked = _RANGE.match((range_header or "").strip())
    if not asked:
        return None
    first, last = asked.groups()
    if first:
        end = int(last) if last else None
        return None if end is not None and end < int(first) else (int(first), end)
    if last and int(last) and size:     # "the last 500 bytes"
        return max(0, size - int(last)), None
    return None


def send(address: Address, range_header: Optional[str], *, head: bool = False,
         get: Callable[..., Any] = requests.get) -> Response:
    """the song, or the piece of it a player asked for"""
    asked = wanted(range_header, address.size)
    start, end = asked or (0, None)
    first_block = start // BLOCK
    until = "" if end is None else str((end // BLOCK + 1) * BLOCK - 1)
    try:
        up = get(address.url, headers={"Range": f"bytes={first_block * BLOCK}-{until}"},
                 stream=True, timeout=(10, 30))
    except Exception as e:  # noqa: BLE001 - the service's side: said once, the player goes on
        logger.warning("a music service didn't answer for a song: %s", e)
        return Response(status=502)
    said = re.search(r"/(\d+)$", up.headers.get("Content-Range") or "")
    if up.status_code == 416 and said:
        up.close()
        return Response(status=416, headers={"Content-Range": f"bytes */{said.group(1)}"})
    if up.status_code >= 400 or (first_block and up.status_code != 206):
        logger.info("a music service answered %s for a song", up.status_code)
        up.close()
        return Response(status=502)
    total = int(said.group(1)) if said else _int(up.headers.get("Content-Length")) or address.size
    headers = {"Content-Type": address.mime, "Accept-Ranges": "bytes"}
    left = None
    if total:
        end = total - 1 if end is None else min(end, total - 1)
        left = end - start + 1
        if left <= 0:
            up.close()
            return Response(status=416, headers={"Content-Range": f"bytes */{total}"})
        headers["Content-Length"] = str(left)
        if asked:
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    status = 206 if asked and total else 200
    if head:
        up.close()
        return Response(status=status, headers=headers)

    def body(left=left):
        skip = start - first_block * BLOCK
        try:
            for part in plain(up.iter_content(_READ), address.key, first_block):
                part, skip = part[skip:], max(0, skip - len(part))
                if left is not None:
                    part = part[:left]
                    left -= len(part)
                if part:
                    yield part
                if left == 0:
                    return
        finally:
            up.close()

    response = Response(body(), status=status, headers=headers)
    response.call_on_close(up.close)  # disconnected before iteration
    return response
