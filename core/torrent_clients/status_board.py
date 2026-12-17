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

import hashlib
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from core.torrent_clients.base import TorrentStatus
from utils.logging_config import get_logger

logger = get_logger("torrent.status_board")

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
                 wait_timeout: Optional[float] = None, client_timeout: float = 15.0) -> None:
        self._fetch_many = fetch_many
        self._max_age = max_age
        self._now = now
        # a fixed wait (tests), else the client's timeout for each request the
        # read makes for what is watched (wait_timeout_for)
        self._wait_timeout = wait_timeout
        self._client_timeout = client_timeout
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
            # left in _asked, a get within max_age read as "gone from the
            # client" and the seeding check released a torrent we only paused
            self._asked.discard(key)

    def get(self, torrent_id: str) -> Optional[TorrentStatus]:
        return self.query(torrent_id)[0]

    def query(self, torrent_id: str) -> Tuple[Optional[TorrentStatus], bool]:
        """Return ``(status_or_none, answered)`` for one torrent.

        ``answered`` is False when the client could not be read (unreachable,
        failed login, waiter timeout) or an id was forgotten mid-flight, so
        callers can distinguish a genuine "not in client" from an outage.
        """
        key = self._key(torrent_id)
        if not key:
            return None, False
        while True:
            with self._lock:
                now = self._now()
                self._watched[key] = now
                fresh = self._ok and (now - self._at) <= self._max_age
                if fresh and key in self._asked:
                    return self._snap.get(key), True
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
                patience = (self._wait_timeout if self._wait_timeout is not None
                            else wait_timeout_for(self._client_timeout, len(self._watched)))
                if not event.wait(patience):
                    return None, False
                with self._lock:
                    if self._ok and key in self._asked:
                        return self._snap.get(key), True
                    if not self._ok:
                        return None, False
                # asked for after that read started: go round once more
                continue
            found = None
            try:
                found = self._fetch_many(ids)
            except Exception:  # noqa: BLE001 - an adapter error is "can't tell"
                found = None
            finally:
                # whatever happened, the read is over: the waiters wake and the
                # next caller can start one (a flag left set hung every poll)
                with self._lock:
                    try:
                        if found is None:
                            self._ok = False
                        else:
                            self._snap = {self._key(s.id): s for s in found
                                          if s is not None and getattr(s, "id", None)}
                            self._asked = set(ids)
                            self._at = self._now()
                            self._ok = True
                    except Exception:  # noqa: BLE001 - a bad answer reads as no answer
                        self._ok = False
                        found = None
                    finally:
                        self._refreshing = None
                        event.set()
            with self._lock:
                if found is None or not self._ok or key not in self._asked:
                    return None, False
                return self._snap.get(key), True

    def _ids_to_read(self, now: float) -> List[str]:
        for k, seen in list(self._watched.items()):
            if now - seen > _WATCH_SECONDS:
                self._watched.pop(k, None)
        return sorted(self._watched)


_BOARD_LOCK = threading.Lock()


class SharedClient:
    """What every adapter for one configured client shares, process wide.

    The factories (adapter_for_type, get_active_adapter, get_adapter_for_client)
    build a new adapter on every call, so a board or a login kept on the
    adapter was one per download again. Keyed on the client's type, url,
    username and a hash of its password: two configured clients never share,
    and changed credentials start a new entry (a new board, a new login).
    """

    def __init__(self, key: tuple) -> None:
        self.key = key
        self._session = None                 # qBittorrent's logged-in session
        self._session_lock = threading.Lock()
        self._session_id = None              # Transmission's X-Transmission-Session-Id
        self._session_id_lock = threading.Lock()
        self.board: Optional[StatusBoard] = None
        self.latest = None                   # the newest adapter seen for this key
        self.used = time.monotonic()         # last handed out (idle entries are dropped)
        self._login_event: Optional[threading.Event] = None   # a login under way
        self._login_failed_at: Optional[float] = None         # when the last one failed

    def reader(self):
        """the adapter the board reads through: the newest one for this
        client. they all share this entry's login, so any of them will do"""
        return self.latest

    def fetch_many(self, ids: List[str]) -> Optional[List[TorrentStatus]]:
        a = self.reader()
        return a._fetch_many_sync(ids) if a is not None else None


_SHARED: Dict[tuple, SharedClient] = {}

# an entry nobody asked for in this long is dropped (old credentials, a client
# that was removed). an adapter still holding it keeps working, alone
_IDLE_SECONDS = 3600.0


def client_key(kind: str, url: str, username: str = "", password: str = "") -> tuple:
    digest = hashlib.sha256(str(password or "").encode("utf-8")).hexdigest()
    return (str(kind or "").lower(), str(url or "").strip().rstrip("/").lower(),
            str(username or ""), digest)


def shared_client(kind: str, url: str, username: str = "", password: str = "") -> SharedClient:
    key = client_key(kind, url, username, password)
    now = time.monotonic()
    with _BOARD_LOCK:
        for k, old in list(_SHARED.items()):
            if k != key and now - old.used > _IDLE_SECONDS:
                del _SHARED[k]
        entry = _SHARED.get(key)
        if entry is None:
            entry = _SHARED[key] = SharedClient(key)
        entry.used = now
        return entry


def reset_shared() -> None:
    """forget every shared client (tests)"""
    with _BOARD_LOCK:
        _SHARED.clear()


def board_of(adapter) -> StatusBoard:
    """The board an adapter reads through. An adapter made by its __init__
    shares its client's board with every other adapter for the same client;
    one built without it (tests) gets its own, made on first use."""
    shared = getattr(adapter, "_shared", None)
    if isinstance(shared, SharedClient):
        with _BOARD_LOCK:
            shared.latest = adapter
            shared.used = time.monotonic()
            if shared.board is None:
                timeout = float(getattr(adapter, "DEFAULT_TIMEOUT", 15) or 15)
                shared.board = StatusBoard(shared.fetch_many, client_timeout=timeout)
            return shared.board
    board = getattr(adapter, "_board", None)
    if board is None:
        with _BOARD_LOCK:
            board = getattr(adapter, "_board", None)
            if board is None:
                timeout = float(getattr(adapter, "DEFAULT_TIMEOUT", 15) or 15)
                board = StatusBoard(adapter._fetch_many_sync, client_timeout=timeout)
                adapter._board = board
    return board


# after a failed login, callers get "can't reach it" at once for a while
# instead of each waiting out its own login timeout against a client that's down.
# every poll in that window is a miss to the download, so it stays well inside
# the miss threshold: a single failed login must never fail a download
LOGIN_RETRY_AFTER = 8.0      # the most it waits
_LOGIN_RETRY_FLOOR = 1.0
_clock = time.monotonic


def login_retry_after() -> float:
    """how long a failed login is remembered: at most LOGIN_RETRY_AFTER, and
    short enough that the polls it answers leave three misses to spare"""
    try:
        from core.download_plugins.album_bundle import (
            get_poll_interval, get_transient_miss_threshold)
        window = get_poll_interval() * (get_transient_miss_threshold() - 3)
    except Exception:  # noqa: BLE001 - settings unreadable: the short default
        logger.debug("login retry window: settings unreadable", exc_info=True)
        window = 3.0
    return max(_LOGIN_RETRY_FLOOR, min(LOGIN_RETRY_AFTER, window))


def ensure_login(holder, login: Callable[[], object], *, wait: float = 20.0,
                 retry_failed: bool = False, now: Optional[Callable[[], float]] = None):
    """The holder's logged in session, logging in at most once at a time.

    ``holder`` keeps ``_session`` and ``_session_lock`` (a SharedClient, or an
    adapter built without __init__ in tests). ``login()`` returns a logged in
    session or None. The login runs outside the lock: one caller logs in while
    the rest wait for it, and a session is only published once it is logged
    in. A failed login is remembered for login_retry_after() seconds so a client
    that is down costs one timeout, not one per poller (``retry_failed``
    skips that, for a connection test the user asked for).
    """
    now = now or _clock
    lock = holder._session_lock
    while True:
        with lock:
            sess = getattr(holder, "_session", None)
            if sess is not None:
                return sess
            failed = getattr(holder, "_login_failed_at", None)
            if (not retry_failed and failed is not None
                    and now() - failed < login_retry_after()):
                return None
            event = getattr(holder, "_login_event", None)
            leader = event is None
            if leader:
                event = threading.Event()
                holder._login_event = event
        if not leader:
            if not event.wait(wait):
                return None
            retry_failed = False      # that login was the retry
            continue
        sess = None
        try:
            sess = login()
        except Exception:  # noqa: BLE001 - a login that throws is a failed login
            logger.debug("login failed", exc_info=True)
            sess = None
        finally:
            with lock:
                if sess is not None:
                    holder._session = sess
                    holder._login_failed_at = None
                else:
                    holder._login_failed_at = now()
                holder._login_event = None
                event.set()
        return sess


def drop_session(holder, sess) -> None:
    """forget a session that stopped working, but only if it is still the
    one in use: a stale answer must not throw away a fresh login"""
    with holder._session_lock:
        if getattr(holder, "_session", None) is sess:
            holder._session = None


def forget_torrent(adapter, torrent_id: str) -> None:
    """drop a torrent from the batched read (removed or paused by us)"""
    try:
        board_of(adapter).forget(torrent_id)
    except Exception:  # noqa: BLE001 - bookkeeping only
        logger.debug("status board: forget %s failed", torrent_id, exc_info=True)


# a read covers up to this many ids a request; the waiters' patience grows with it
_WAIT_CHUNK = 100


def wait_timeout_for(client_timeout: float, watched: int = 0) -> float:
    """how long a caller waits on someone else's read: the client's own
    timeout for each request the read makes (plus a login), with headroom"""
    requests = max(1, -(-int(watched) // _WAIT_CHUNK)) + 1
    return float(client_timeout) * requests + 5.0


def chunks(ids: Iterable[str], size: int) -> List[List[str]]:
    """Split an id list for clients whose request lines have a limit."""
    seq = list(ids)
    return [seq[i:i + size] for i in range(0, len(seq), size)] or [[]]
