"""the friend_servers table: who this server is linked with, and the two
secrets of each link (DESIGN-CONNECT 12.2).

``own_*`` is this server's direction: the secret the friend uses to find us.
we made it, its hash is what we register. ``their_*`` is the friend's: they
made it, its hash is what we look up. secrets are stored encrypted with the
key that protects every saved credential, and never leave this module except
through ``secret_of``.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from typing import Any, Dict, List, Optional

LINKED = "linked"
ENDED = "ended"      # the friend unlinked us; the row stays until it's removed

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
SECRET_FIELDS = ("own_secret", "own_prev", "own_next", "their_secret", "their_prev")
_FIELDS = frozenset(SECRET_FIELDS) | {
    "name", "public_key", "addresses", "cert_fingerprint", "state", "own_since", "last_in",
    "last_out", "last_dial", "dial_fails", "lookup_tries", "next_lookup", "last_error"}


def ensure_tables(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS friend_servers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lookup_id TEXT NOT NULL UNIQUE,
            public_key TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'linked',
            addresses TEXT NOT NULL DEFAULT '[]',
            cert_fingerprint TEXT NOT NULL DEFAULT '',
            own_secret TEXT,
            own_prev TEXT,
            own_next TEXT,
            own_since REAL NOT NULL DEFAULT 0,
            their_secret TEXT,
            their_prev TEXT,
            linked_at REAL NOT NULL,
            last_in REAL NOT NULL DEFAULT 0,
            last_out REAL NOT NULL DEFAULT 0,
            last_dial REAL NOT NULL DEFAULT 0,
            dial_fails INTEGER NOT NULL DEFAULT 0,
            lookup_tries INTEGER NOT NULL DEFAULT 0,
            next_lookup REAL NOT NULL DEFAULT 0,
            last_error TEXT
        )
    """)


# ── secrets ──────────────────────────────────────────────────────────────

def new_secret() -> str:
    """32 random bytes, as hex."""
    return secrets.token_hex(32)


def valid_hex64(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX64.match(value))


def link_hash(secret_hex: str) -> str:
    """SHA-256 of the secret's 32 bytes, lowercase hex (12.2)."""
    return hashlib.sha256(bytes.fromhex(secret_hex)).hexdigest()


def _config():
    from core.settings import config_manager
    return config_manager


def _seal(secret_hex: Optional[str]) -> Optional[str]:
    if secret_hex is None:
        return None
    token = _config()._encrypt_value(secret_hex)
    if not token or not str(token).startswith("gAAAAA"):
        raise RuntimeError("a link secret could not be encrypted")
    return token


def secret_of(row: Dict[str, Any], field: str) -> Optional[str]:
    """one of the row's secrets in the clear, None when there is none or it
    can't be read (a database restored without its key file)."""
    raw = row.get(field)
    if not raw:
        return None
    value = _config()._decrypt_value(raw)
    return value if valid_hex64(value) else None


# ── rows ─────────────────────────────────────────────────────────────────

def _row(raw) -> Dict[str, Any]:
    row = dict(raw)
    try:
        row["addresses"] = [str(a) for a in json.loads(row.get("addresses") or "[]")]
    except (TypeError, ValueError):
        row["addresses"] = []
    return row


def every(db) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        return [_row(r) for r in conn.execute("SELECT * FROM friend_servers ORDER BY linked_at, id").fetchall()]


def get(db, friend_id: int) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        r = conn.execute("SELECT * FROM friend_servers WHERE id = ?", (int(friend_id),)).fetchone()
    return _row(r) if r else None


def by_lookup_id(db, lookup_id: str) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        r = conn.execute("SELECT * FROM friend_servers WHERE lookup_id = ?", (str(lookup_id),)).fetchone()
    return _row(r) if r else None


def save_link(db, *, lookup_id: str, public_key: str, name: str, addresses: List[str], cert_fingerprint: str,
              own_secret: str, their_secret: str, now: Optional[float] = None) -> Dict[str, Any]:
    """a new link, or the same friend linked again with a fresh code: its old
    secrets are gone either way."""
    now = time.time() if now is None else now
    values = (str(lookup_id), public_key, name, LINKED, json.dumps(addresses), cert_fingerprint,
              _seal(own_secret), now, _seal(their_secret), now)
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_servers WHERE lookup_id = ?", (str(lookup_id),))
        conn.execute(
            "INSERT INTO friend_servers (lookup_id, public_key, name, state, addresses, cert_fingerprint, "
            "own_secret, own_since, their_secret, linked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values)
        conn.commit()
    return by_lookup_id(db, lookup_id) or {}


def update(db, friend_id: int, **changes: Any) -> None:
    """write these columns; secrets come in the clear and are stored sealed."""
    if not changes:
        return
    unknown = set(changes) - _FIELDS
    if unknown:
        raise ValueError(f"not friend columns: {sorted(unknown)}")
    for field in SECRET_FIELDS:
        if field in changes:
            changes[field] = _seal(changes[field])
    if "addresses" in changes:
        changes["addresses"] = json.dumps(list(changes["addresses"]))
    sets = ", ".join(f"{k} = ?" for k in changes)
    with db._get_connection() as conn:
        conn.execute(f"UPDATE friend_servers SET {sets} WHERE id = ?",  # noqa: S608 - names checked above
                     (*changes.values(), int(friend_id)))
        conn.commit()


def remove(db, friend_id: int) -> bool:
    with db._get_connection() as conn:
        cur = conn.execute("DELETE FROM friend_servers WHERE id = ?", (int(friend_id),))
        conn.commit()
        return cur.rowcount > 0


def own_hashes(row: Dict[str, Any]) -> List[str]:
    """the hashes this link is registered under: ours, and while a roll isn't
    confirmed by the service, the one before it."""
    if row.get("state") != LINKED:
        return []
    # the older one first: once the newer is registered, the older is dropped
    found = [secret_of(row, f) for f in ("own_prev", "own_secret")]
    return [link_hash(s) for s in found if s]


def find_by_own_hash(db, hash_hex: str) -> Optional[Dict[str, Any]]:
    if not valid_hex64(hash_hex):
        return None
    for row in every(db):
        if hash_hex in own_hashes(row):
            return row
    return None


__all__ = ["LINKED", "ENDED", "ensure_tables", "new_secret", "valid_hex64", "link_hash", "secret_of", "every",
           "get", "by_lookup_id", "save_link", "update", "remove", "own_hashes", "find_by_own_hash"]
