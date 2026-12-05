"""the notification outbox: every outgoing note is written down before it's
sent and crossed off once it lands.

a note that fails for a reason that can clear up (server down, 5xx, rate
limit, timeout) waits and goes again, a minute later, then two, four, eight,
sixteen. after six tries, or straight away for a failure that won't fix
itself (404, a bad token, a private address from a member's automation), it
goes on the dead letter list with the reason. the Automations Activity view
shows that list and an admin can replay a row.

a lease keeps two workers off the same row: whoever claims a row owns it for
LEASE_SECONDS. a crash mid-send leaves the lease to run out and the row is
picked up again then, never by two senders at once. the one thing a lease
can't know is whether a post that crashed AFTER the far end got it landed,
so that case can send twice. that's the honest limit of at-least-once.

the secrets in a row's config are encrypted (core.notify.vault) and the
config is wiped once the note is sent, so the outbox doesn't keep a second
copy of every webhook url forever.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

from core.notify import channels, vault

logger = get_logger("notify.outbox")

MAX_ATTEMPTS = 6
BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 3600
LEASE_SECONDS = 120
POLL_SECONDS = 30
SENT_KEEP_DAYS = 7
DEAD_KEEP_DAYS = 30

TABLE = 'notification_outbox'

SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT NOT NULL,
        config TEXT,
        variables TEXT,
        body TEXT,
        guard INTEGER NOT NULL DEFAULT 0,
        source TEXT,
        source_id TEXT,
        source_name TEXT,
        side TEXT NOT NULL DEFAULT 'music',
        profile_id INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT {MAX_ATTEMPTS},
        next_attempt_at REAL,
        lease_until REAL,
        lease_owner TEXT,
        last_error TEXT,
        created_at REAL,
        updated_at REAL,
        sent_at REAL
    )""",
    f"CREATE INDEX IF NOT EXISTS idx_notification_outbox_due ON {TABLE} (status, next_attempt_at)",
    f"CREATE INDEX IF NOT EXISTS idx_notification_outbox_updated ON {TABLE} (updated_at)",
)


def ensure_schema(conn) -> None:
    for stmt in SCHEMA:
        conn.execute(stmt)


def backoff_seconds(attempts: int) -> int:
    """the wait after the ``attempts``-th failed try: 60s, 2m, 4m, 8m, 16m,
    capped at an hour."""
    n = max(1, int(attempts or 1))
    return int(min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2 ** (n - 1))))


def _iso(ts: Optional[float]) -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


class Outbox:
    def __init__(self, db_getter: Callable[[], Any], clock: Callable[[], float] = time.time,
                 deliver: Optional[Callable[..., None]] = None):
        self._db_getter = db_getter
        self._clock = clock
        # the send itself; tests swap it, the app uses the shared channels
        self._deliver = deliver or channels.deliver
        self._schema_ready = set()
        self._schema_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._last_prune = 0.0

    # ── connection ───────────────────────────────────────────────────────────

    def _conn(self):
        db = self._db_getter()
        conn = db._get_connection()
        key = str(getattr(db, 'database_path', id(db)))
        if key not in self._schema_ready:
            with self._schema_lock:
                if key not in self._schema_ready:
                    ensure_schema(conn)
                    conn.commit()
                    self._schema_ready.add(key)
        return conn

    def _run(self, fn):
        conn = self._conn()
        try:
            out = fn(conn)
            conn.commit()
            return out
        finally:
            try:
                conn.close()
            except Exception as e:  # noqa: BLE001 - a pooled close never matters here
                logger.debug("outbox close: %s", e)

    # ── writing a note down ─────────────────────────────────────────────────

    def enqueue(self, channel: str, config: Dict[str, Any], variables: Dict[str, Any], *,
                guard: bool = False, source: str = 'automation', source_id: Any = None,
                source_name: str = '', side: str = 'music', profile_id: int = 1,
                body: Any = None, claim: bool = False) -> tuple:
        """write one note down. ``claim`` hands the first try to the caller:
        the row starts leased to them, so the worker leaves it alone while
        they send. returns (id, lease token or None)."""
        now = self._clock()
        token = uuid.uuid4().hex if claim else None
        cfg = json.dumps(vault.encrypt_config(channel, dict(config or {})))
        vars_json = json.dumps({str(k): str(v) for k, v in (variables or {}).items()})
        body_json = json.dumps(body) if body is not None else None

        def _insert(conn):
            cur = conn.execute(
                f"""INSERT INTO {TABLE} (channel, config, variables, body, guard, source, source_id,
                        source_name, side, profile_id, status, attempts, max_attempts,
                        next_attempt_at, lease_until, lease_owner, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (channel, cfg, vars_json, body_json, 1 if guard else 0, source,
                 None if source_id is None else str(source_id), (source_name or '')[:200],
                 side if side in ('music', 'video') else 'music', int(profile_id or 1),
                 'sending' if claim else 'pending', 1 if claim else 0, MAX_ATTEMPTS,
                 now, (now + LEASE_SECONDS) if claim else None, token, now, now))
            return cur.lastrowid

        row_id = self._run(_insert)
        if not claim:
            self.wake()
        return row_id, token

    # ── claiming ─────────────────────────────────────────────────────────────

    def claim_due(self, limit: int = 20) -> List[Dict[str, Any]]:
        """lease the rows that are due, oldest first. a 'sending' row whose
        lease ran out was left by a crash and is due again."""
        now = self._clock()

        def _claim(conn):
            ids = [r[0] for r in conn.execute(
                f"""SELECT id FROM {TABLE}
                    WHERE (status = 'pending' AND next_attempt_at <= ?)
                       OR (status = 'sending' AND lease_until < ?)
                    ORDER BY next_attempt_at, id LIMIT ?""", (now, now, int(limit))).fetchall()]
            claimed = []
            for row_id in ids:
                token = uuid.uuid4().hex
                cur = conn.execute(
                    f"""UPDATE {TABLE} SET status = 'sending', lease_owner = ?, lease_until = ?,
                            attempts = attempts + 1, updated_at = ?
                        WHERE id = ? AND ((status = 'pending' AND next_attempt_at <= ?)
                                          OR (status = 'sending' AND lease_until < ?))""",
                    (token, now + LEASE_SECONDS, now, row_id, now, now))
                if cur.rowcount == 1:
                    claimed.append((row_id, token))
            rows = []
            for row_id, token in claimed:
                row = self._row(conn, row_id)
                if row is not None:
                    row['_token'] = token
                    rows.append(row)
            return rows

        return self._run(_claim)

    @staticmethod
    def _row(conn, row_id) -> Optional[Dict[str, Any]]:
        cur = conn.execute(f"SELECT * FROM {TABLE} WHERE id = ?", (row_id,))
        r = cur.fetchone()
        if r is None:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, tuple(r), strict=True))

    def get(self, row_id: int) -> Optional[Dict[str, Any]]:
        return self._run(lambda conn: self._row(conn, row_id))

    # ── sending ──────────────────────────────────────────────────────────────

    def _attempt(self, row: Dict[str, Any]) -> Optional[BaseException]:
        channel = row['channel']
        try:
            config = vault.decrypt_config(channel, json.loads(row.get('config') or '{}'))
            variables = json.loads(row.get('variables') or '{}')
            body = json.loads(row['body']) if row.get('body') else None
        except (TypeError, ValueError) as e:
            return ValueError(f"the saved note can't be read: {e}")
        try:
            self._deliver(channel, config, variables, bool(row.get('guard')), body)
            return None
        except Exception as e:  # noqa: BLE001 - every failure is recorded on the row
            msg = channels.redact(str(e), vault.config_secrets(channel, config))
            out = channels.NoteError(msg, retry=channels.retryable(e))
            return out

    def finish(self, row_id: int, token: str, error: Optional[BaseException]) -> Dict[str, Any]:
        """record how a try went. only the lease holder may: a row whose
        lease ran out and was claimed by someone else isn't ours to mark."""
        now = self._clock()

        def _finish(conn):
            row = self._row(conn, row_id)
            if row is None or row.get('lease_owner') != token or row.get('status') != 'sending':
                return {'state': 'lost'}
            if error is None:
                conn.execute(
                    f"""UPDATE {TABLE} SET status = 'sent', sent_at = ?, updated_at = ?,
                            config = NULL, lease_owner = NULL, lease_until = NULL, last_error = NULL
                        WHERE id = ? AND lease_owner = ?""", (now, now, row_id, token))
                return {'state': 'sent'}
            reason = str(error)[:500] or type(error).__name__
            attempts = int(row.get('attempts') or 1)
            retry = channels.retryable(error) and attempts < int(row.get('max_attempts') or MAX_ATTEMPTS)
            if retry:
                due = now + backoff_seconds(attempts)
                conn.execute(
                    f"""UPDATE {TABLE} SET status = 'pending', next_attempt_at = ?, updated_at = ?,
                            lease_owner = NULL, lease_until = NULL, last_error = ?
                        WHERE id = ? AND lease_owner = ?""", (due, now, reason, row_id, token))
                return {'state': 'retrying', 'error': reason, 'next_attempt_at': due,
                        'attempts': attempts}
            conn.execute(
                f"""UPDATE {TABLE} SET status = 'dead', updated_at = ?, lease_owner = NULL,
                        lease_until = NULL, last_error = ?
                    WHERE id = ? AND lease_owner = ?""", (now, reason, row_id, token))
            return {'state': 'dead', 'error': reason, 'attempts': attempts}

        out = self._run(_finish)
        if out['state'] == 'dead':
            logger.warning("note %s (%s) gave up after %s tries: %s", row_id,
                           channels.LABELS.get(self._channel_of(row_id), 'note'),
                           out.get('attempts'), out.get('error'))
        elif out['state'] == 'retrying':
            self.wake()
        return out

    def _channel_of(self, row_id: int) -> str:
        try:
            row = self.get(row_id)
            return (row or {}).get('channel') or ''
        except Exception:  # noqa: BLE001 - only for a log line
            return ''

    def send_now(self, channel: str, config: Dict[str, Any], variables: Dict[str, Any], *,
                 sender: Optional[Callable[[], None]] = None, **meta) -> Dict[str, Any]:
        """write the note down, try it once right here, and say how it went:
        sent, retrying (it waits in the outbox) or dead.

        ``sender`` does the first send (an automation's own bound sender);
        retries always go through the shared channels. when the outbox can't
        be written (the db is busy), the note still goes out once, it just
        can't be retried, and the outcome says so."""
        try:
            row_id, token = self.enqueue(channel, config, variables, claim=True, **meta)
        except Exception as e:  # noqa: BLE001 - never lose a note because the outbox is busy
            logger.warning("outbox unavailable, sending %s once without retry: %s",
                           channels.LABELS.get(channel, channel), e)
            try:
                if sender is not None:
                    sender()
                else:
                    self._deliver(channel, config, variables, bool(meta.get('guard')), meta.get('body'))
                return {'state': 'sent', 'id': None}
            except Exception as send_err:  # noqa: BLE001 - reported to the caller
                msg = channels.redact(str(send_err), vault.config_secrets(channel, config))
                return {'state': 'failed', 'error': msg, 'id': None}
        error = None
        try:
            if sender is not None:
                sender()
            else:
                self._deliver(channel, config, variables, bool(meta.get('guard')), meta.get('body'))
        except Exception as e:  # noqa: BLE001 - recorded on the row
            msg = channels.redact(str(e), vault.config_secrets(channel, config))
            error = channels.NoteError(msg, retry=channels.retryable(e))
        out = self.finish(row_id, token, error)
        out['id'] = row_id
        return out

    def run_once(self, limit: int = 20) -> int:
        """send everything that's due. returns how many rows were tried."""
        rows = self.claim_due(limit)
        for row in rows:
            err = self._attempt(row)
            try:
                self.finish(row['id'], row['_token'], err)
            except Exception as e:  # noqa: BLE001 - the lease runs out and it goes again
                logger.warning("outbox could not record note %s: %s", row['id'], e)
        return len(rows)

    # ── the dead letter list ─────────────────────────────────────────────────

    def replay(self, row_id: int) -> bool:
        """put a dead (or waiting) note back at the front with fresh tries.
        a sent note has had its config wiped, so it can't be replayed."""
        now = self._clock()

        def _replay(conn):
            cur = conn.execute(
                f"""UPDATE {TABLE} SET status = 'pending', attempts = 0, next_attempt_at = ?,
                        updated_at = ?, lease_owner = NULL, lease_until = NULL
                    WHERE id = ? AND status IN ('dead', 'pending') AND config IS NOT NULL""",
                (now, now, int(row_id)))
            return cur.rowcount == 1

        ok = self._run(_replay)
        if ok:
            self.wake()
        return ok

    def problems(self, side: str = 'music', profile_id: Optional[int] = None,
                 limit: int = 100) -> Dict[str, Any]:
        """the notes that didn't go out: waiting to retry and dead, newest
        first, plus how many were sent in the last day. ``profile_id`` None
        is everyone's (an admin); a member sees their own."""
        now = self._clock()
        params: List[Any] = [side]
        who = ''
        if profile_id is not None:
            who = ' AND profile_id = ?'
            params.append(int(profile_id))

        def _read(conn):
            cur = conn.execute(
                f"""SELECT id, channel, source, source_id, source_name, status, attempts,
                           max_attempts, next_attempt_at, last_error, created_at, updated_at,
                           profile_id, config IS NOT NULL AS replayable
                    FROM {TABLE}
                    WHERE side = ?{who}
                      AND (status = 'dead' OR (status IN ('pending', 'sending') AND attempts > 0
                                               AND last_error IS NOT NULL))
                    ORDER BY updated_at DESC, id DESC LIMIT ?""", (*params, int(limit)))
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, tuple(r), strict=True)) for r in cur.fetchall()]
            sent = conn.execute(
                f"SELECT COUNT(*) FROM {TABLE} WHERE side = ?{who} AND status = 'sent' AND sent_at >= ?",
                (*params, now - 86400)).fetchone()[0]
            return rows, int(sent or 0)

        rows, sent = self._run(_read)
        out = []
        for r in rows:
            out.append({
                'id': r['id'], 'channel': r['channel'],
                'channel_label': channels.LABELS.get(r['channel'], r['channel']),
                'source': r['source'], 'source_id': r['source_id'], 'source_name': r['source_name'],
                'status': 'dead' if r['status'] == 'dead' else 'retrying',
                'attempts': r['attempts'], 'max_attempts': r['max_attempts'],
                'next_attempt_at': _iso(r['next_attempt_at']) if r['status'] != 'dead' else None,
                'reason': r['last_error'] or '', 'created_at': _iso(r['created_at']),
                'updated_at': _iso(r['updated_at']), 'replayable': bool(r['replayable']),
                'profile_id': r['profile_id'],
            })
        return {'notes': out, 'sent_24h': sent,
                'dead': sum(1 for r in out if r['status'] == 'dead'),
                'retrying': sum(1 for r in out if r['status'] == 'retrying')}

    def prune(self) -> int:
        now = self._clock()

        def _prune(conn):
            a = conn.execute(f"DELETE FROM {TABLE} WHERE status = 'sent' AND updated_at < ?",
                             (now - SENT_KEEP_DAYS * 86400,)).rowcount
            b = conn.execute(f"DELETE FROM {TABLE} WHERE status = 'dead' AND updated_at < ?",
                             (now - DEAD_KEEP_DAYS * 86400,)).rowcount
            return int(a or 0) + int(b or 0)

        return self._run(_prune)

    # ── the worker ───────────────────────────────────────────────────────────

    def _next_due_in(self) -> float:
        now = self._clock()

        def _read(conn):
            return conn.execute(
                f"""SELECT MIN(CASE WHEN status = 'pending' THEN next_attempt_at ELSE lease_until END)
                    FROM {TABLE} WHERE status IN ('pending', 'sending')""").fetchone()[0]

        try:
            due = self._run(_read)
        except Exception:  # noqa: BLE001 - poll again soon
            return POLL_SECONDS
        if due is None:
            return POLL_SECONDS
        return max(1.0, min(POLL_SECONDS, float(due) - now + 0.5))

    def _loop(self):
        logger.info("Notification outbox worker started")
        while not self._stop.is_set():
            try:
                while self.run_once() and not self._stop.is_set():
                    pass
                if self._clock() - self._last_prune > 3600:
                    self._last_prune = self._clock()
                    self.prune()
            except Exception as e:  # noqa: BLE001 - a busy db just means next time
                logger.debug("outbox pass failed: %s", e)
            self._wake.wait(self._next_due_in())
            self._wake.clear()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name='notify-outbox')
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())


# ── the app's one outbox ─────────────────────────────────────────────────────

_outbox: Optional[Outbox] = None
_lock = threading.Lock()


def _default_db():
    from database.music_database import get_database
    return get_database()


def get_outbox() -> Outbox:
    global _outbox
    with _lock:
        if _outbox is None:
            _outbox = Outbox(_default_db)
        return _outbox


def set_outbox(outbox: Optional[Outbox]) -> None:
    """swap the app's outbox (tests)."""
    global _outbox
    with _lock:
        _outbox = outbox


__all__ = ['BACKOFF_BASE_SECONDS', 'LEASE_SECONDS', 'MAX_ATTEMPTS', 'Outbox', 'backoff_seconds',
           'ensure_schema', 'get_outbox', 'set_outbox']
