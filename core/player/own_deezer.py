"""a whole song from a deezer login, as it plays (#2994).

deezer hands out the file with every third 2 KB block scrambled. the download
client saves it unscrambled (core/deezer_download_client.py); here the same is
done to the piece a player asks for, so a song starts at once and seeks.
nothing is written to disk.

a server can have two logins: the one it downloads with, and one only for
playing (``deezer_download.play_arl``), which never meets a download.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Iterator, Optional, Tuple

import requests
from flask import Response

from core.deezer_download_client import _CHUNK_SIZE as BLOCK
from core.deezer_download_client import (
    _QUALITY_ORDER,
    DeezerDownloadClient,
    _decrypt_chunk,
    _get_blowfish_key,
)
from utils.logging_config import get_logger

logger = get_logger("player.own_deezer")

PLAY_ARL = "deezer_download.play_arl"
_KEEP_S = 20 * 60.0         # deezer's addresses live longer than this
_KEEP_MANY = 200
_READ = 64 * 1024
_MIME = {"flac": "audio/flac", "mp3_320": "audio/mpeg", "mp3_128": "audio/mpeg"}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class DeezerPlayClient(DeezerDownloadClient):
    """the login that's only for playing: the same client with its own token"""

    ARL_KEY = PLAY_ARL


@dataclass(frozen=True)
class Address:
    url: str
    mime: str
    song_id: str            # whose key unscrambles it
    size: int               # 0: deezer didn't say
    seconds: Optional[int]


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def plain(pieces: Iterable[bytes], key: bytes, block: int) -> Iterator[bytes]:
    """the song's own bytes. ``block``: the number of the first block in
    ``pieces``, which starts exactly where that block does"""
    held = b""
    for piece in pieces:
        held += piece
        whole = len(held) - len(held) % BLOCK
        out = bytearray()
        for at in range(0, whole, BLOCK):
            part = held[at:at + BLOCK]
            out += _decrypt_chunk(part, key) if block % 3 == 0 else part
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
    except Exception as e:  # noqa: BLE001 - deezer's side: said once, the player goes on
        logger.warning("deezer didn't answer for song %s: %s", address.song_id, e)
        return Response(status=502)
    said = re.search(r"/(\d+)$", up.headers.get("Content-Range") or "")
    if up.status_code == 416 and said:
        up.close()
        return Response(status=416, headers={"Content-Range": f"bytes */{said.group(1)}"})
    if up.status_code >= 400 or (first_block and up.status_code != 206):
        logger.info("deezer answered %s for song %s", up.status_code, address.song_id)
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
            for part in plain(up.iter_content(_READ), _get_blowfish_key(address.song_id), first_block):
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

    return Response(body(), status=status, headers=headers)


class DeezerSongs:
    """what own_login.py asks of a music service"""

    letter, name = "d", "Deezer"

    def __init__(self, config: Any, downloader: Callable[[], Any], catalog: Callable[[], Any],
                 play_client: Callable[[], Any] = DeezerPlayClient):
        self._config, self._downloader, self._catalog = config, downloader, catalog
        self._make = play_client
        self._lock = threading.Lock()
        self._play: Optional[Tuple[str, Any]] = None        # (its token, the client)
        self._known: Dict[Tuple[str, bool], Tuple[float, Address]] = {}

    def _login(self) -> Tuple[Any, bool]:
        """(a client that's signed in, or None; is it only for playing)"""
        arl = self._config.get(PLAY_ARL, "")
        if arl:
            with self._lock:
                if not self._play or self._play[0] != arl:
                    self._play = (arl, self._make())
                    self._known.clear()
                client = self._play[1]
            if client.is_authenticated():
                return client, True
        client = self._downloader()
        return (client, False) if client and client.is_authenticated() else (None, False)

    def ready(self) -> bool:
        return self._login()[0] is not None

    def downloading(self) -> bool:
        """is the login that would play this downloading right now"""
        client, only_plays = self._login()
        engine = getattr(client, "_engine", None)
        if only_plays or engine is None:
            return False
        return any(str(r.get("state") or "").startswith(("InProgress", "Initializing"))
                   for r in engine.iter_records_for_source("deezer"))

    def find(self, song: Dict[str, Any], *, mp3: bool) -> Optional[Dict[str, Any]]:
        from core.streaming.deezer_preview import another_length
        catalog = self._catalog()
        if not catalog:
            return None

        def pick(results):
            fits = [r for r in results or [] if not another_length(r, song["duration_ms"])]
            return catalog._pick_track_by_artist(fits, song["artist"], song["title"])

        hit = catalog.search_track(song["artist"], song["title"], pick=pick)
        if not hit or not hit.get("id"):
            return None
        # its address now, not when it plays: found means it can be heard
        address = self._address(str(hit["id"]), mp3)
        if not address:
            return None
        album = hit.get("album") or {}
        return {"id": str(hit["id"]), "mime": address.mime,
                "seconds": _int(hit.get("duration")) or address.seconds,
                "image_url": album.get("cover_xl") or album.get("cover_big") or album.get("cover_medium")}

    def _address(self, track_id: str, mp3: bool) -> Optional[Address]:
        now = time.monotonic()
        with self._lock:
            had = self._known.get((track_id, mp3))
        if had and now - had[0] < _KEEP_S:
            return had[1]
        client, _only_plays = self._login()
        data = client._get_track_data(track_id) if client else None
        token = (data or {}).get("TRACK_TOKEN")
        if not token:
            return None
        from core.quality.source_map import quality_tier_for_source
        best = "mp3_320" if mp3 else quality_tier_for_source("deezer", default="flac")
        order = _QUALITY_ORDER[_QUALITY_ORDER.index(best):] if best in _QUALITY_ORDER else _QUALITY_ORDER
        for quality in order:
            url = client._get_media_url(token, quality)
            if url:
                found = Address(url=url, mime=_MIME[quality], song_id=str(data.get("SNG_ID") or track_id),
                                size=_int(data.get(f"FILESIZE_{quality.upper()}")),
                                seconds=_int(data.get("DURATION")) or None)
                with self._lock:
                    if len(self._known) >= _KEEP_MANY:
                        self._known.pop(next(iter(self._known)))
                    self._known[(track_id, mp3)] = (now, found)
                return found
        logger.info("this deezer login can't play song %s", track_id)
        return None

    def sound(self, track_id: str, *, mp3: bool, range_header: Optional[str],
              head: bool = False) -> Tuple[Optional[Response], Optional[int]]:
        """(the sound or None, how long the song is)"""
        answer, seconds = None, None
        for _try in range(2):       # an address that stopped working is asked for once more
            address = self._address(track_id, mp3)
            if address is None:
                break
            seconds = address.seconds
            answer = send(address, range_header, head=head)
            if answer.status_code != 502:
                break
            with self._lock:
                self._known.pop((track_id, mp3), None)
        return answer, seconds
