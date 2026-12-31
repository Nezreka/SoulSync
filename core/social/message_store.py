"""where messages with friends are kept: this server's own player database.

the text stands here as it was written, like everything else on this server.
metasync only ever has the sealed box, and only until it's picked up.

a message is one row per profile, not per id: two people of one house who are
friends over metasync have the same message twice, once sent and once received.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

# a message on its way out
WAITING, SENT, FAILED = "waiting", "sent", "failed"
# metasync throws away what nobody picked up in this time (src/sin/logic.ts)
UNDELIVERED_DAYS = 30
OLD_KEYS_KEPT = 20

_READY: set = set()


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS social_messages_local (
        n INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL,
        id TEXT NOT NULL,
        peer_id TEXT NOT NULL,
        direction TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'text',
        body TEXT NOT NULL DEFAULT '',
        sent_at REAL NOT NULL,
        received_at REAL NOT NULL,
        read_at REAL,
        delivered_at REAL,
        state TEXT,
        reason TEXT,
        tries INTEGER NOT NULL DEFAULT 0,
        next_try REAL,
        told INTEGER NOT NULL DEFAULT 0,
        UNIQUE (profile_id, id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_social_messages_peer "
                 "ON social_messages_local (profile_id, peer_id, n)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_social_messages_unread "
                 "ON social_messages_local (profile_id, peer_id) WHERE direction = 'in' AND read_at IS NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_social_messages_waiting "
                 "ON social_messages_local (profile_id, next_try) WHERE state = 'waiting'")
    # who a conversation is with. it outlives the friendship: the history does too
    conn.execute("""CREATE TABLE IF NOT EXISTS social_message_peers (
        profile_id INTEGER NOT NULL,
        peer_id TEXT NOT NULL,
        handle TEXT NOT NULL DEFAULT '',
        display_name TEXT NOT NULL DEFAULT '',
        avatar_data_url TEXT NOT NULL DEFAULT '',
        avatar_color TEXT NOT NULL DEFAULT '',
        enc_public_key TEXT,
        old_keys TEXT NOT NULL DEFAULT '[]',
        key_changed_at REAL,
        friend INTEGER NOT NULL DEFAULT 1,
        noted_at REAL NOT NULL,
        read_told INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (profile_id, peer_id))""")


class Store:
    """everything about one database file"""

    def __init__(self, player_db: Any):
        self._db = player_db

    def _conn(self):
        return _Open(self._db)

    # ── people ───────────────────────────────────────────────────────

    def note_friends(self, profile_id: int, friends: Iterable[Dict[str, Any]], now: Optional[float] = None) -> None:
        """what metasync's friend list says about them. somebody missing from it
        is no friend any more. a key that changed keeps the one before it, for
        boxes still on their way"""
        now = time.time() if now is None else now
        here = {}
        for raw in friends:
            inner = raw.get("profile")
            card = inner if isinstance(inner, dict) else raw
            peer = str(card.get("profile_id") or card.get("id") or "")
            if peer:
                here[peer] = card
        with self._conn() as conn:
            had = {r["peer_id"]: r for r in conn.execute(
                "SELECT * FROM social_message_peers WHERE profile_id = ?", (int(profile_id),))}
            changes: List[Tuple[str, tuple]] = []
            for peer, card in here.items():
                was = had.get(peer)
                key = card.get("enc_public_key") if isinstance(card.get("enc_public_key"), str) else None
                new = {"handle": _cut(card.get("handle"), 64), "display_name": _cut(card.get("display_name"), 64),
                       "avatar_data_url": _cut(card.get("avatar_data_url"), 40_000),
                       "avatar_color": _cut(card.get("avatar_color"), 16), "enc_public_key": key or None, "friend": 1}
                if was is None:
                    changes.append((
                        "INSERT OR IGNORE INTO social_message_peers (handle, display_name, avatar_data_url, avatar_color, "
                        "enc_public_key, friend, noted_at, profile_id, peer_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (*new.values(), now, int(profile_id), peer)))
                    continue
                old = _keys(was["old_keys"])
                changed = was["key_changed_at"]
                if was["enc_public_key"] and key != was["enc_public_key"]:
                    old = [was["enc_public_key"], *[k for k in old if k != was["enc_public_key"]]][:OLD_KEYS_KEPT]
                if key and key != was["enc_public_key"] and old and key not in old:
                    changed = now
                if any(new[k] != was[k] for k in new) or now - was["noted_at"] > 60:
                    changes.append((
                        "UPDATE social_message_peers SET handle = ?, display_name = ?, avatar_data_url = ?, avatar_color = ?, "
                        "enc_public_key = ?, friend = ?, old_keys = ?, key_changed_at = ?, noted_at = ? "
                        "WHERE profile_id = ? AND peer_id = ?",
                        (*new.values(), json.dumps(old), changed, now, int(profile_id), peer)))
            for peer, was in had.items():
                if peer not in here and was["friend"]:
                    changes.append(("UPDATE social_message_peers SET friend = 0, noted_at = ? "
                                    "WHERE profile_id = ? AND peer_id = ?", (now, int(profile_id), peer)))
            for sql, args in changes:
                conn.execute(sql, args)
            if changes:
                conn.commit()

    def peer(self, profile_id: int, peer_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            return _peer(conn.execute("SELECT * FROM social_message_peers WHERE profile_id = ? AND peer_id = ?",
                                      (int(profile_id), str(peer_id))).fetchone())

    def by_handle(self, profile_id: int, handle: str) -> Optional[Dict[str, Any]]:
        """a name can move on to somebody else: a friend goes first, then whoever had it last"""
        with self._conn() as conn:
            return _peer(conn.execute(
                "SELECT * FROM social_message_peers WHERE profile_id = ? AND LOWER(handle) = ? "
                "ORDER BY friend DESC, noted_at DESC LIMIT 1", (int(profile_id), str(handle).lower())).fetchone())

    def no_friend(self, profile_id: int, peer_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE social_message_peers SET friend = 0 WHERE profile_id = ? AND peer_id = ?",
                         (int(profile_id), str(peer_id)))
            conn.commit()

    # ── messages ─────────────────────────────────────────────────────

    def write(self, profile_id: int, message_id: str, peer_id: str, body: str, now: float) -> Dict[str, Any]:
        """yours, waiting to go. the same id again is the same message"""
        with self._conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO social_messages_local (profile_id, id, peer_id, direction, body, sent_at, "
                "received_at, state, next_try) VALUES (?, ?, ?, 'out', ?, ?, ?, 'waiting', ?)",
                (int(profile_id), message_id, peer_id, body, now, now, now))
            conn.commit()
        return self.message(profile_id, message_id) or {}

    def receive(self, profile_id: int, message_id: str, peer_id: str, kind: str, body: str,
                sent_at: float, now: float) -> bool:
        """a friend's. False: it was here already"""
        with self._conn() as conn:
            new = conn.execute(
                "INSERT OR IGNORE INTO social_messages_local (profile_id, id, peer_id, direction, kind, body, sent_at, "
                "received_at) VALUES (?, ?, ?, 'in', ?, ?, ?, ?)",
                (int(profile_id), message_id, peer_id, kind, body, sent_at, now)).rowcount > 0
            conn.commit()
        return new

    def message(self, profile_id: int, message_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM social_messages_local WHERE profile_id = ? AND id = ?",
                               (int(profile_id), str(message_id))).fetchone()
        return dict(row) if row else None

    def waiting(self, profile_id: int, now: float, limit: int = 20) -> List[Dict[str, Any]]:
        """what still has to go, oldest first. nothing overtakes a message to the same person"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM social_messages_local m WHERE profile_id = ? AND state = 'waiting' AND next_try <= ? "
                "AND NOT EXISTS (SELECT 1 FROM social_messages_local e WHERE e.profile_id = m.profile_id "
                "  AND e.peer_id = m.peer_id AND e.state = 'waiting' AND e.n < m.n AND e.next_try > ?) "
                "ORDER BY n LIMIT ?", (int(profile_id), now, now, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def set_out(self, profile_id: int, message_id: str, *, state: str, reason: Optional[str] = None,
                next_try: Optional[float] = None, tried: bool = True) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE social_messages_local SET state = ?, reason = ?, next_try = ?, tries = tries + ? "
                         "WHERE profile_id = ? AND id = ? AND direction = 'out'",
                         (state, reason, next_try, 1 if tried else 0, int(profile_id), message_id))
            conn.commit()

    def fail_waiting(self, profile_id: int, peer_id: str, reason: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE social_messages_local SET state = 'failed', reason = ?, next_try = NULL "
                         "WHERE profile_id = ? AND peer_id = ? AND state = 'waiting'",
                         (reason, int(profile_id), peer_id))
            conn.commit()

    def try_again(self, profile_id: int, message_id: str, now: float) -> bool:
        with self._conn() as conn:
            hit = conn.execute("UPDATE social_messages_local SET state = 'waiting', reason = NULL, next_try = ?, sent_at = ? "
                               "WHERE profile_id = ? AND id = ? AND state = 'failed'",
                               (now, now, int(profile_id), message_id)).rowcount > 0
            conn.commit()
        return hit

    def page(self, profile_id: int, peer_id: str, *, before: Optional[int] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """the newest ones, oldest of them first"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM social_messages_local WHERE profile_id = ? AND peer_id = ? AND n < ? ORDER BY n DESC LIMIT ?",
                (int(profile_id), peer_id, int(before) if before else 1 << 62, int(limit))).fetchall()
        return [dict(r) for r in reversed(rows)]

    def unread(self, profile_id: int) -> Dict[str, int]:
        with self._conn() as conn:
            return {r[0]: int(r[1]) for r in conn.execute(
                "SELECT peer_id, COUNT(*) FROM social_messages_local WHERE profile_id = ? AND direction = 'in' "
                "AND read_at IS NULL GROUP BY peer_id", (int(profile_id),))}

    def conversations(self, profile_id: int) -> List[Dict[str, Any]]:
        """everybody there is something written with, the latest first"""
        unread = self.unread(profile_id)
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.* FROM social_messages_local m JOIN (SELECT MAX(n) AS n FROM social_messages_local "
                "WHERE profile_id = ? GROUP BY peer_id) last ON last.n = m.n ORDER BY m.n DESC", (int(profile_id),)).fetchall()
            people = {r["peer_id"]: _peer(r) for r in conn.execute(
                "SELECT * FROM social_message_peers WHERE profile_id = ?", (int(profile_id),))}
        return [{"last": dict(r), "peer": people.get(r["peer_id"]) or {"peer_id": r["peer_id"], "friend": False},
                 "unread": unread.get(r["peer_id"], 0)} for r in rows]

    def friends(self, profile_id: int) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            return [_known(r) for r in conn.execute(
                "SELECT * FROM social_message_peers WHERE profile_id = ? AND friend = 1 "
                "ORDER BY LOWER(display_name), peer_id", (int(profile_id),))]

    def mark_read(self, profile_id: int, peer_id: str, upto: int, now: float) -> int:
        with self._conn() as conn:
            hit = conn.execute("UPDATE social_messages_local SET read_at = ? WHERE profile_id = ? AND peer_id = ? "
                               "AND direction = 'in' AND read_at IS NULL AND n <= ?",
                               (now, int(profile_id), peer_id, int(upto))).rowcount
            conn.commit()
        return hit

    def clear(self, profile_id: int, peer_id: str) -> int:
        with self._conn() as conn:
            hit = conn.execute("DELETE FROM social_messages_local WHERE profile_id = ? AND peer_id = ?",
                               (int(profile_id), peer_id)).rowcount
            conn.commit()
        return hit

    def forget(self, profile_id: int) -> None:
        """the profile itself is gone"""
        with self._conn() as conn:
            for table in ("social_messages_local", "social_message_peers"):
                conn.execute(f"DELETE FROM {table} WHERE profile_id = ?", (int(profile_id),))  # noqa: S608
            conn.commit()

    # ── what the other side should know ──────────────────────────────

    def to_tell(self, profile_id: int, reads: bool) -> List[Dict[str, Any]]:
        """per friend: which of theirs arrived, and up to where they're read"""
        out: Dict[str, Dict[str, Any]] = {}
        with self._conn() as conn:
            for r in conn.execute(
                    "SELECT m.peer_id, m.id FROM social_messages_local m JOIN social_message_peers p "
                    "ON p.profile_id = m.profile_id AND p.peer_id = m.peer_id AND p.friend = 1 "
                    "WHERE m.profile_id = ? AND m.direction = 'in' AND m.told = 0 ORDER BY m.n LIMIT 500", (int(profile_id),)):
                mine = out.setdefault(r["peer_id"], {"peer_id": r["peer_id"], "delivered": [], "read": None, "read_n": 0})
                if len(mine["delivered"]) < 100:
                    mine["delivered"].append(r["id"])
            if reads:
                for r in conn.execute(
                        "SELECT m.peer_id, m.id, MAX(m.n) AS n FROM social_messages_local m JOIN social_message_peers p "
                        "ON p.profile_id = m.profile_id AND p.peer_id = m.peer_id AND p.friend = 1 "
                        "WHERE m.profile_id = ? AND m.direction = 'in' AND m.read_at IS NOT NULL AND m.n > p.read_told "
                        "GROUP BY m.peer_id", (int(profile_id),)):
                    mine = out.setdefault(r["peer_id"], {"peer_id": r["peer_id"], "delivered": [], "read": None, "read_n": 0})
                    mine.update(read=r["id"], read_n=int(r["n"]))
        return list(out.values())

    def told(self, profile_id: int, what: Dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.executemany("UPDATE social_messages_local SET told = 1 WHERE profile_id = ? AND id = ? AND direction = 'in'",
                             [(int(profile_id), i) for i in what["delivered"]])
            if what["read"]:
                conn.execute("UPDATE social_message_peers SET read_told = MAX(read_told, ?) "
                             "WHERE profile_id = ? AND peer_id = ?", (what["read_n"], int(profile_id), what["peer_id"]))
            conn.commit()

    def heard_back(self, profile_id: int, peer_id: str, delivered: List[str], read: Optional[str], now: float) -> None:
        """a friend's server says what arrived there, and up to where it was read"""
        with self._conn() as conn:
            conn.executemany(
                "UPDATE social_messages_local SET delivered_at = COALESCE(delivered_at, ?), state = 'sent', reason = NULL, "
                "next_try = NULL WHERE profile_id = ? AND peer_id = ? AND id = ? AND direction = 'out'",
                [(now, int(profile_id), peer_id, i) for i in delivered])
            if read:
                # "read up to here" says nothing about one that never got there
                conn.execute(
                    "UPDATE social_messages_local SET read_at = ? WHERE profile_id = ? AND peer_id = ? AND direction = 'out' "
                    "AND read_at IS NULL AND (delivered_at IS NOT NULL OR id = ?) AND n <= (SELECT n FROM "
                    "social_messages_local WHERE profile_id = ? AND peer_id = ? AND id = ? AND direction = 'out')",
                    (now, int(profile_id), peer_id, read, int(profile_id), peer_id, read))
                conn.execute("UPDATE social_messages_local SET delivered_at = COALESCE(delivered_at, ?), state = 'sent', "
                             "reason = NULL, next_try = NULL "
                             "WHERE profile_id = ? AND peer_id = ? AND id = ? AND direction = 'out'",
                             (now, int(profile_id), peer_id, read))
            conn.commit()


class _Open:
    """a connection with the tables there. they're only made once per file"""

    def __init__(self, player_db: Any):
        self._cm = player_db._get_connection()
        self._path = str(player_db.database_path)

    def __enter__(self) -> sqlite3.Connection:
        conn = self._cm.__enter__()
        try:
            if self._path not in _READY or conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name = 'social_message_peers'").fetchone() is None:
                ensure_tables(conn)
                conn.commit()
                _READY.add(self._path)
        except BaseException:
            self._cm.__exit__(None, None, None)
            raise
        return conn

    def __exit__(self, *said: Any) -> Any:
        return self._cm.__exit__(*said)


def _peer(row: Any) -> Optional[Dict[str, Any]]:
    return None if row is None else _known(row)


def _known(row: Any) -> Dict[str, Any]:
    out = dict(row)
    out["friend"] = bool(out["friend"])
    out["old_keys"] = _keys(out["old_keys"])
    return out


def _keys(raw: Any) -> List[str]:
    try:
        said = json.loads(raw or "[]")
    except ValueError:
        return []
    return [k for k in said if isinstance(k, str)] if isinstance(said, list) else []


def _cut(value: Any, most: int) -> str:
    return value[:most] if isinstance(value, str) else ""


__all__ = ["FAILED", "SENT", "Store", "UNDELIVERED_DAYS", "WAITING", "ensure_tables"]
