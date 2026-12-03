"""download cooldowns for streaming sources (#2414).

some services watch how much an account streams and ban the busy ones. a
cooldown says "start at most one track every N minutes" for one source, off by
default (``download_source.cooldown_minutes``, a {source: minutes} map).

what counts: a track that actually started streaming. a search costs nothing,
and neither does a download that failed before its stream started (no stream
url, a refused track). once the stream started the cooldown stands, even if the
transfer then fails or is cancelled.

how it holds:
  * one claim per source. ``claim()`` decides under a process lock and stamps
    the start time, so two download workers can never start the same cooled
    source at once. the stamp is written to the music database right after, so
    a restart keeps the cooldown (a claim that never heard back stays spent:
    when we can't tell, the account's safety wins).
  * ``release()`` gives the claim back when the stream never started.
  * tracks that only a cooling source has wait in ``source_waits`` (oldest
    first, kept in the database, see core/downloads/source_waits.py). while a
    source has a queue, only the queue's oldest track may claim it, so new work
    lines up behind the waiting tracks instead of jumping them.

this sits beside the outage breaker (core/outage.py), not inside it: a breaker
opens on failures, probes when it runs out and can be resumed by hand. a
cooldown is a pace the user asked for, spent only by a stream start, and it
holds a queue. one model for both would make each worse.

off (no minutes set for a source), every call here returns at once without
touching the database.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional

from utils.logging_config import get_logger

logger = get_logger("downloads.source_cooldown")

CONFIG_KEY = 'download_source.cooldown_minutes'

# the streaming sources a cooldown can be set on: the ones that download
# through the engine's background worker, one track per stream
COOLDOWN_SOURCES = ('qobuz', 'tidal', 'deezer', 'hifi', 'soundcloud', 'youtube', 'amazon')
LABELS = {
    'qobuz': 'Qobuz', 'tidal': 'Tidal', 'deezer': 'Deezer', 'hifi': 'HiFi',
    'soundcloud': 'SoundCloud', 'youtube': 'YouTube', 'amazon': 'Amazon',
}
_ALIASES = {'deezer_dl': 'deezer'}

# a week. anything longer is a typo
MAX_MINUTES = 7 * 24 * 60

COOLDOWN_TABLE = 'source_cooldowns'
WAIT_TABLE = 'source_waits'

# the clock. tests swap it
_now: Callable[[], float] = time.time


def _default_connect():
    from database.music_database import get_database
    return get_database()._get_connection()


# a short-lived sqlite connection. tests swap it for a scratch file
_connect: Callable[[], Any] = _default_connect


def _config_get(key: str, default: Any = None) -> Any:
    from core.settings import config_manager
    return config_manager.get(key, default)


# ── which source, how long ─────────────────────────────────────────────────

def canonical(name: Any) -> Optional[str]:
    """the cooldown name of a source or a download's username, or None when
    it is not a source a cooldown can be set on (a soulseek peer, torrent)."""
    key = str(name or '').strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in COOLDOWN_SOURCES else None


def label(source: str) -> str:
    return LABELS.get(source, source.title() if source else '')


def configured_minutes() -> Dict[str, float]:
    """{source: minutes} for every source with a cooldown set"""
    raw = _config_get(CONFIG_KEY, {}) or {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, float] = {}
    for name, value in raw.items():
        source = canonical(name)
        if not source:
            continue
        try:
            minutes = float(value or 0)
        except (TypeError, ValueError):
            continue
        if minutes > 0:
            out[source] = min(minutes, float(MAX_MINUTES))
    return out


def interval_seconds(source: Optional[str]) -> float:
    if not source:
        return 0.0
    return configured_minutes().get(source, 0.0) * 60.0


# ── the oldest waiting track's ticket ──────────────────────────────────────

_ticket: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    'source_wait_ticket', default=None)


@contextmanager
def wait_ticket(wait_id: Optional[int]) -> Iterator[None]:
    """run a waiting track's retry as that wait: its claim may go ahead of the
    queue when it is the oldest. rides into the download loop with the
    context (utils/async_helpers copies it)."""
    token = _ticket.set(int(wait_id) if wait_id else None)
    try:
        yield
    finally:
        _ticket.reset(token)


def current_ticket() -> Optional[int]:
    return _ticket.get()


# ── the refusal ────────────────────────────────────────────────────────────

class SourceCoolingDown(RuntimeError):
    """a cooled source can't start a track right now"""

    def __init__(self, source: str, until: float, *, queued: int = 0):
        self.source = source
        self.until = float(until or 0)
        self.queued = int(queued or 0)
        super().__init__(self.describe())

    def describe(self) -> str:
        name = label(self.source)
        if self.queued and self.until <= _now():
            return f"{name} has {self.queued} waiting ahead of this one"
        when = time.strftime('%H:%M', time.localtime(self.until)) if self.until else ''
        return f"{name} is cooling down until {when}" if when else f"{name} is cooling down"


# ── state ──────────────────────────────────────────────────────────────────
#
# memory is the truth inside the process, the database is the truth across a
# restart. every change is written through; a write reads the latest state, so
# two writes landing out of order still leave the newest one in the database.

_lock = threading.Lock()
_load_lock = threading.Lock()
_loaded = False
# source -> {'last_start': epoch, 'prev': epoch, 'claim': token or None}
_state: Dict[str, Dict[str, Any]] = {}
# claim token -> source
_claims: Dict[str, str] = {}
# wait id -> the row without its payload
_waits: Dict[int, Dict[str, Any]] = {}
_persist_locks: Dict[str, threading.Lock] = {}


def _ensure_schema(conn) -> None:
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {COOLDOWN_TABLE} (
            source TEXT PRIMARY KEY,
            last_start_at REAL NOT NULL DEFAULT 0,
            prev_start_at REAL NOT NULL DEFAULT 0,
            claim_id TEXT,
            updated_at REAL
        )""")
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {WAIT_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            track_key TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL DEFAULT 'search',
            status TEXT NOT NULL DEFAULT 'waiting',
            title TEXT,
            artist TEXT,
            album TEXT,
            artwork TEXT,
            profile_id INTEGER,
            payload TEXT NOT NULL DEFAULT '{{}}',
            created_at REAL NOT NULL,
            started_at REAL,
            run_batch_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0
        )""")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{WAIT_TABLE}_queue "
                 f"ON {WAIT_TABLE} (source, status, created_at, id)")


def _missing_table(exc: Exception) -> bool:
    return 'no such table' in str(exc).lower()


_WAIT_COLS = ('id', 'source', 'track_key', 'kind', 'status', 'title', 'artist', 'album',
              'artwork', 'profile_id', 'created_at', 'started_at', 'run_batch_id', 'attempts')


def ensure_loaded() -> None:
    """read the cooldowns and the waiting tracks once. a read only: the tables
    are made by the first write. a track that was being retried when the
    server stopped goes back to waiting (its retry died with the process)."""
    global _loaded
    if _loaded:
        return
    with _load_lock:
        if _loaded:
            return
        state: Dict[str, Dict[str, Any]] = {}
        waits: Dict[int, Dict[str, Any]] = {}
        interrupted: List[int] = []
        try:
            conn = _connect()
            try:
                try:
                    for source, last, prev, claim in conn.execute(
                            f"SELECT source, last_start_at, prev_start_at, claim_id FROM {COOLDOWN_TABLE}"):
                        # a claim that never heard back: the stream may have
                        # started, so the cooldown stands
                        if claim:
                            logger.info("%s cooldown: a download was in flight at shutdown, "
                                        "keeping its cooldown", label(source))
                        state[source] = {'last_start': float(last or 0), 'prev': float(prev or 0),
                                         'claim': None}
                    for row in conn.execute(
                            f"SELECT {', '.join(_WAIT_COLS)} FROM {WAIT_TABLE}"):
                        item = dict(zip(_WAIT_COLS, row, strict=True))
                        if item['status'] == 'running':
                            item['status'] = 'waiting'
                            item['started_at'] = None
                            item['run_batch_id'] = None
                            interrupted.append(item['id'])
                        waits[int(item['id'])] = item
                except Exception as exc:  # noqa: BLE001
                    if not _missing_table(exc):
                        raise
                if interrupted:
                    conn.execute(
                        f"UPDATE {WAIT_TABLE} SET status='waiting', started_at=NULL, run_batch_id=NULL "
                        f"WHERE id IN ({','.join('?' * len(interrupted))})", interrupted)
                    conn.commit()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - a db hiccup must not stop downloads
            logger.warning("source cooldowns could not be read: %s", exc)
            return
        with _lock:
            for source, st in state.items():
                _state.setdefault(source, st)
            for wid, item in waits.items():
                _waits.setdefault(wid, item)
        _loaded = True
        if waits:
            logger.info("source cooldowns: %d track(s) waiting for a source", len(waits))


def _persist_lock(source: str) -> threading.Lock:
    with _lock:
        lock = _persist_locks.get(source)
        if lock is None:
            lock = _persist_locks[source] = threading.Lock()
        return lock


def _persist_state(source: str) -> None:
    """write this source's latest state. outside _lock: a busy database only
    slows this writer, never a claim check."""
    with _persist_lock(source):
        with _lock:
            st = dict(_state.get(source) or {})
        if not st:
            return
        try:
            conn = _connect()
            try:
                _ensure_schema(conn)
                conn.execute(
                    f"INSERT INTO {COOLDOWN_TABLE} (source, last_start_at, prev_start_at, claim_id, updated_at) "
                    f"VALUES (?, ?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET "
                    f"last_start_at=excluded.last_start_at, prev_start_at=excluded.prev_start_at, "
                    f"claim_id=excluded.claim_id, updated_at=excluded.updated_at",
                    (source, st.get('last_start', 0.0), st.get('prev', 0.0), st.get('claim'), _now()))
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - memory still holds the cooldown
            logger.warning("%s cooldown could not be saved: %s", label(source), exc)


# ── the queue, as claims see it ────────────────────────────────────────────

def _queue_locked(source: str) -> List[Dict[str, Any]]:
    rows = [w for w in _waits.values() if w['source'] == source]
    rows.sort(key=lambda w: (float(w.get('created_at') or 0), int(w['id'])))
    return rows


def _until_locked(source: str, interval: float) -> float:
    st = _state.get(source)
    if not st or interval <= 0:
        return 0.0
    return float(st.get('last_start') or 0) + interval


def _refusal_locked(source: str, interval: float, ticket: Optional[int],
                    now: float) -> Optional[SourceCoolingDown]:
    until = _until_locked(source, interval)
    if now < until:
        return SourceCoolingDown(source, until, queued=len(_queue_locked(source)))
    queue = _queue_locked(source)
    if queue and int(queue[0]['id']) != (int(ticket) if ticket else None):
        # the oldest waiting track goes first. this one queues behind it
        return SourceCoolingDown(source, now, queued=len(queue))
    return None


def blocked(source: Any, ticket: Optional[int] = None) -> Optional[SourceCoolingDown]:
    """why this source can't start a track now, or None when it can. a look,
    not a claim: the claim at dispatch still decides."""
    name = canonical(source)
    interval = interval_seconds(name)
    if interval <= 0:
        return None
    ensure_loaded()
    if ticket is None:
        ticket = current_ticket()
    with _lock:
        return _refusal_locked(name, interval, ticket, _now())


def cooling_until(source: Any) -> float:
    """when the source is free again (epoch), 0 when it is free or off"""
    name = canonical(source)
    interval = interval_seconds(name)
    if interval <= 0:
        return 0.0
    ensure_loaded()
    with _lock:
        until = _until_locked(name, interval)
    return until if until > _now() else 0.0


def claim(source: Any, ticket: Optional[int] = None) -> Optional[str]:
    """take the source for one track start. returns a claim token, or None
    when the source has no cooldown. raises SourceCoolingDown when it can't."""
    name = canonical(source)
    interval = interval_seconds(name)
    if interval <= 0:
        return None
    ensure_loaded()
    if ticket is None:
        ticket = current_ticket()
    with _lock:
        now = _now()
        refusal = _refusal_locked(name, interval, ticket, now)
        if refusal is not None:
            raise refusal
        st = _state.setdefault(name, {'last_start': 0.0, 'prev': 0.0, 'claim': None})
        token = uuid.uuid4().hex
        st['prev'] = float(st.get('last_start') or 0)
        st['last_start'] = now
        st['claim'] = token
        _claims[token] = name
    _persist_state(name)
    logger.info("%s cooldown: a track is starting, the next one can start in %d min",
                label(name), int(round(interval / 60)))
    return token


def release(token: Optional[str]) -> bool:
    """the stream never started: give the claim back, as if it never was"""
    if not token:
        return False
    with _lock:
        name = _claims.pop(token, None)
        st = _state.get(name) if name else None
        if not st or st.get('claim') != token:
            return False
        st['last_start'] = float(st.get('prev') or 0)
        st['claim'] = None
    _persist_state(name)
    logger.info("%s cooldown: the track never started streaming, the cooldown is not used",
                label(name))
    return True


def mark_started(token: Optional[str]) -> None:
    """the stream behind this claim just started: the interval counts from now"""
    if not token:
        return
    with _lock:
        name = _claims.get(token)
        st = _state.get(name) if name else None
        if not st or st.get('claim') != token:
            return
        st['last_start'] = max(float(st.get('last_start') or 0), _now())
    _persist_state(name)


def settle(token: Optional[str]) -> None:
    """the stream started: the cooldown stands, the claim is done"""
    if not token:
        return
    with _lock:
        name = _claims.pop(token, None)
        st = _state.get(name) if name else None
        if not st or st.get('claim') != token:
            return
        st['claim'] = None
    _persist_state(name)


# ── the waiting tracks ─────────────────────────────────────────────────────

def _json(value: Any) -> str:
    def _default(obj):
        if isinstance(obj, (set, frozenset, tuple)):
            return list(obj)
        return str(obj)
    return json.dumps(value, default=_default)


def upsert_wait(source: str, track_key: str, *, kind: str, meta: Dict[str, Any],
                payload: Dict[str, Any]) -> Optional[int]:
    """put a track in a source's queue. the same track again keeps its place
    (its first wait time), so oldest first stays true across retries."""
    ensure_loaded()
    now = _now()
    body = _json(payload)
    fields = (meta.get('title') or '', meta.get('artist') or '', meta.get('album') or '',
              meta.get('artwork') or '', meta.get('profile_id'))
    try:
        conn = _connect()
        try:
            _ensure_schema(conn)
            row = conn.execute(
                f"SELECT id, created_at, attempts FROM {WAIT_TABLE} WHERE track_key = ?",
                (track_key,)).fetchone()
            if row:
                wid, created, attempts = int(row[0]), float(row[1]), int(row[2] or 0)
                conn.execute(
                    f"UPDATE {WAIT_TABLE} SET source=?, kind=?, status='waiting', title=?, artist=?, "
                    f"album=?, artwork=?, profile_id=?, payload=?, started_at=NULL, run_batch_id=NULL "
                    f"WHERE id=?",
                    (source, kind, *fields, body, wid))
            else:
                created, attempts = now, 0
                cur = conn.execute(
                    f"INSERT INTO {WAIT_TABLE} (source, track_key, kind, status, title, artist, album, "
                    f"artwork, profile_id, payload, created_at) VALUES (?, ?, ?, 'waiting', ?, ?, ?, ?, ?, ?, ?)",
                    (source, track_key, kind, *fields, body, now))
                wid = int(cur.lastrowid)
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - the caller fails the track as before
        logger.warning("could not queue a track for %s: %s", label(source), exc)
        return None
    with _lock:
        _waits[wid] = {
            'id': wid, 'source': source, 'track_key': track_key, 'kind': kind,
            'status': 'waiting', 'title': fields[0], 'artist': fields[1], 'album': fields[2],
            'artwork': fields[3], 'profile_id': fields[4], 'created_at': created,
            'started_at': None, 'run_batch_id': None, 'attempts': attempts,
        }
    return wid


def _update_wait(wid: int, sql_set: str, args: tuple, mem: Dict[str, Any]) -> bool:
    try:
        conn = _connect()
        try:
            _ensure_schema(conn)
            conn.execute(f"UPDATE {WAIT_TABLE} SET {sql_set} WHERE id = ?", (*args, wid))
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not update waiting track %s: %s", wid, exc)
        return False
    with _lock:
        if wid in _waits:
            _waits[wid].update(mem)
    return True


def mark_running(wid: int, batch_id: str) -> bool:
    now = _now()
    with _lock:
        attempts = int((_waits.get(wid) or {}).get('attempts') or 0) + 1
    return _update_wait(wid, "status='running', started_at=?, run_batch_id=?, attempts=?",
                        (now, batch_id, attempts),
                        {'status': 'running', 'started_at': now, 'run_batch_id': batch_id,
                         'attempts': attempts})


def mark_waiting(wid: int) -> bool:
    return _update_wait(wid, "status='waiting', started_at=NULL, run_batch_id=NULL", (),
                        {'status': 'waiting', 'started_at': None, 'run_batch_id': None})


def delete_wait(wid: int) -> bool:
    try:
        conn = _connect()
        try:
            _ensure_schema(conn)
            conn.execute(f"DELETE FROM {WAIT_TABLE} WHERE id = ?", (int(wid),))
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not remove waiting track %s: %s", wid, exc)
        return False
    with _lock:
        _waits.pop(int(wid), None)
    return True


def finish_run(wid: int, batch_id: Optional[str]) -> bool:
    """a retry finished (any outcome but waiting again): the row goes. only
    while it is still that retry's: a retry that parked again has already put
    the row back to waiting, and that must stand."""
    wid = int(wid)
    with _lock:
        item = _waits.get(wid)
        if not item or item.get('status') != 'running' or item.get('run_batch_id') != batch_id:
            return False
    try:
        conn = _connect()
        try:
            cur = conn.execute(
                f"DELETE FROM {WAIT_TABLE} WHERE id = ? AND status = 'running' AND run_batch_id IS ?",
                (wid, batch_id))
            conn.commit()
            gone = cur.rowcount > 0
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not close waiting track %s: %s", wid, exc)
        return False
    if gone:
        with _lock:
            item = _waits.get(wid)
            if item and item.get('status') == 'running' and item.get('run_batch_id') == batch_id:
                _waits.pop(wid, None)
    return gone


def wait_payload(wid: int) -> Optional[Dict[str, Any]]:
    try:
        conn = _connect()
        try:
            row = conn.execute(f"SELECT payload FROM {WAIT_TABLE} WHERE id = ?",
                               (int(wid),)).fetchone()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read waiting track %s: %s", wid, exc)
        return None
    if not row:
        return None
    try:
        data = json.loads(row[0] or '{}')
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def get_wait(wid: int) -> Optional[Dict[str, Any]]:
    ensure_loaded()
    with _lock:
        item = _waits.get(int(wid))
        return dict(item) if item else None


def waits(source: Optional[str] = None) -> List[Dict[str, Any]]:
    """every waiting track (copies), oldest first"""
    ensure_loaded()
    with _lock:
        rows = [dict(w) for w in _waits.values() if source is None or w['source'] == source]
    rows.sort(key=lambda w: (float(w.get('created_at') or 0), int(w['id'])))
    return rows


def has_waits() -> bool:
    with _lock:
        return bool(_waits)


# ── what the pages show ────────────────────────────────────────────────────

def queue_view(now: Optional[float] = None) -> List[Dict[str, Any]]:
    """the waiting tracks with their place and when they should start"""
    now = _now() if now is None else now
    minutes = configured_minutes()
    out: List[Dict[str, Any]] = []
    with _lock:
        by_source: Dict[str, List[Dict[str, Any]]] = {}
        for w in _waits.values():
            by_source.setdefault(w['source'], []).append(dict(w))
        untils = {s: _until_locked(s, minutes.get(s, 0.0) * 60.0) for s in by_source}
    for source, rows in by_source.items():
        rows.sort(key=lambda w: (float(w.get('created_at') or 0), int(w['id'])))
        interval = minutes.get(source, 0.0) * 60.0
        free_at = max(now, untils.get(source) or 0.0)
        for position, row in enumerate(rows, start=1):
            row['position'] = position
            row['queue_length'] = len(rows)
            row['label'] = label(source)
            row['starts_at'] = free_at + (position - 1) * interval
            out.append(row)
    out.sort(key=lambda w: (float(w.get('created_at') or 0), int(w['id'])))
    return out


def snapshot(now: Optional[float] = None) -> List[Dict[str, Any]]:
    """one entry per source with a cooldown or a queue"""
    now = _now() if now is None else now
    minutes = configured_minutes()
    if not minutes and not _waits and not _loaded:
        return []
    ensure_loaded()
    out = []
    with _lock:
        sources = [s for s in COOLDOWN_SOURCES
                   if s in minutes or any(w['source'] == s for w in _waits.values())]
        for source in sources:
            interval = minutes.get(source, 0.0) * 60.0
            until = _until_locked(source, interval)
            queue = _queue_locked(source)
            st = _state.get(source) or {}
            out.append({
                'source': source,
                'label': label(source),
                'minutes': minutes.get(source, 0.0),
                'cooling': until > now,
                'cooling_until': until if until > now else None,
                'seconds_left': max(0, int(until - now)) if until > now else 0,
                'last_start_at': st.get('last_start') or None,
                'waiting': sum(1 for w in queue if w['status'] == 'waiting'),
                'running': sum(1 for w in queue if w['status'] == 'running'),
            })
    return out


def _reset_for_tests() -> None:
    global _loaded
    with _lock:
        _state.clear()
        _claims.clear()
        _waits.clear()
        _persist_locks.clear()
    _loaded = False


__all__ = [
    'COOLDOWN_SOURCES', 'CONFIG_KEY', 'SourceCoolingDown', 'blocked', 'canonical', 'claim',
    'configured_minutes', 'cooling_until', 'current_ticket', 'delete_wait', 'ensure_loaded',
    'get_wait', 'has_waits', 'interval_seconds', 'label', 'mark_running', 'mark_waiting',
    'queue_view', 'release', 'settle', 'snapshot', 'upsert_wait', 'wait_payload',
    'wait_ticket', 'waits',
]
