"""One shared status read for every torrent SoulSync is watching (#2527).

Each download used to ask its client about itself on its own: the music
worker, the video monitor and the album-bundle poller each called
``get_status(hash)`` every couple of seconds. With 20-30 grabs at once that
was 15+ requests a second, all queued on the same eight control threads
behind a 15s timeout each. The client got slower, the queue got longer, and
the Downloads page showed whatever a row last managed to read (Connecting,
0 KB/s) while the Clients tab, which asks once for everything, showed the
real transfer.

Now an adapter answers ``get_status`` from one batched read of every torrent
being watched (qBittorrent ``torrents/info?hashes=a|b|c``, Transmission and
Deluge by id list). The read runs at most once per ``max_age``, only one at a
time: a caller that finds a refresh under way waits for it instead of
starting another. A torrent asked about for the first time (just added) gets
its own read, and is watched from then on.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Iterable, List, Optional

from core.torrent_clients.base import TorrentStatus

# a torrent nobody asked about for this long drops out of the batched read
_WATCH_SECONDS = 60.0


class StatusBoard:
    """Batched, single-flight status reads for one adapter.

    ``fetch_many(ids)`` returns the statuses it found (any order) or ``None``
    when the client couldn't be read (network error, refused login). A
    torrent missing from a good answer is gone from the client, exactly as an
    empty per-hash answer was before.
    """

    def __init__(self, fetch_many: Callable[[List[str]], Optional[List[TorrentStatus]]],
                 max_age: float = 1.0, now: Callable[[], float] = time.monotonic,
                 wait_timeout: float = 20.0) -> None:
        self._fetch_many = fetch_many
        self._max_age = max_age
        self._now = now
        self._wait_timeout = wait_timeout
        self._lock = threading.Lock()
        self._watched: Dict[str, float] = {}
        self._snap: Dict[str, TorrentStatus] = {}
        self._asked: set = set()       # ids the last good read asked about
        self._at = float("-inf")       # when the last good read finished
        self._ok = False
        self._refreshing: Optional[threading.Event] = None

    @staticmethod
    def _key(torrent_id: str) -> str:
        return str(torrent_id or "").strip().lower()

    def forget(self, torrent_id: str) -> None:
        """Stop watching a torrent (removed, finished and imported)."""
        key = self._key(torrent_id)
        with self._lock:
            self._watched.pop(key, None)
            self._snap.pop(key, None)

    def get(self, torrent_id: str) -> Optional[TorrentStatus]:
        key = self._key(torrent_id)
        if not key:
            return None
        while True:
            with self._lock:
                now = self._now()
                self._watched[key] = now
                fresh = self._ok and (now - self._at) <= self._max_age
                if fresh and key in self._asked:
                    return self._snap.get(key)
                event = self._refreshing
                if event is None:
                    # this caller runs the read; the rest wait on it
                    event = threading.Event()
                    self._refreshing = event
                    ids = self._ids_to_read(now)
                    leader = True
                else:
                    leader = False
            if not leader:
                if not event.wait(self._wait_timeout):
                    return None
                with self._lock:
                    if self._ok and key in self._asked:
                        return self._snap.get(key)
                    if not self._ok:
                        return None
                # asked for after that read started: go round once more
                continue
            try:
                found = self._fetch_many(ids)
            except Exception:  # noqa: BLE001 - an adapter error is "can't tell"
                found = None
            with self._lock:
                if found is None:
                    self._ok = False
                else:
                    self._snap = {self._key(s.id): s for s in found if s is not None and s.id}
                    self._asked = set(ids)
                    self._at = self._now()
                    self._ok = True
                self._refreshing = None
                event.set()
                if found is None:
                    return None
                return self._snap.get(key) if key in self._asked else None

    def _ids_to_read(self, now: float) -> List[str]:
        for k, seen in list(self._watched.items()):
            if now - seen > _WATCH_SECONDS:
                self._watched.pop(k, None)
        return sorted(self._watched)


_BOARD_LOCK = threading.Lock()


def board_of(adapter) -> StatusBoard:
    """The adapter's board, made on first use (an adapter built without its
    __init__, as some tests and factories do, still gets one)."""
    board = getattr(adapter, "_board", None)
    if board is None:
        with _BOARD_LOCK:
            board = getattr(adapter, "_board", None)
            if board is None:
                board = StatusBoard(adapter._fetch_many_sync)
                adapter._board = board
    return board


def chunks(ids: Iterable[str], size: int) -> List[List[str]]:
    """Split an id list for clients whose request lines have a limit."""
    seq = list(ids)
    return [seq[i:i + size] for i in range(0, len(seq), size)] or [[]]
