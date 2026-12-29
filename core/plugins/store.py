"""SQLite persistence, authenticated settings encryption, capability toggles,
3-strikes auto-disable, log ring buffer, and single-call ephemeral user tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.plugins.manifest import PluginManifest

MAX_BROKEN_STRIKES = 3
MAX_LOGS_PER_PLUGIN = 200
EPHEMERAL_TOKEN_TTL_SECONDS = 60.0


def ensure_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugins (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                version TEXT NOT NULL,
                install_dir TEXT NOT NULL,
                manifest_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                strikes INTEGER NOT NULL DEFAULT 0,
                broken INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                source_url TEXT,
                installed_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_settings (
                plugin_id TEXT PRIMARY KEY,
                encrypted_blob TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_user_settings (
                plugin_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                settings_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (plugin_id, profile_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_capability_toggles (
                plugin_id TEXT NOT NULL,
                capability TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (plugin_id, capability)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plugin_id TEXT NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plugin_logs_plugin ON plugin_logs(plugin_id, id DESC)"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_ephemeral_tokens (
                token_hash TEXT PRIMARY KEY,
                plugin_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                scopes_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()


# ── authenticated settings encryption (std-lib HMAC-SHA256 + CTR stream) ──

def _settings_key(secret: Optional[bytes] = None) -> bytes:
    if secret is not None:
        return hashlib.sha256(secret).digest()
    raw = os.environ.get("SOULSYNC_PLUGIN_SECRET") or "soulsync-plugin-local-key-v1"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_settings(settings: Mapping[str, Any], *, secret: Optional[bytes] = None) -> str:
    key = _settings_key(secret)
    enc_key = hashlib.sha256(b"enc:" + key).digest()
    mac_key = hashlib.sha256(b"mac:" + key).digest()
    nonce = secrets.token_bytes(16)
    plaintext = json.dumps(dict(settings), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream, strict=True))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")


def decrypt_settings(blob: str, *, secret: Optional[bytes] = None) -> Dict[str, Any]:
    raw = base64.urlsafe_b64decode(blob.encode("ascii"))
    if len(raw) < 48:
        raise ValueError("Corrupt encrypted plugin settings blob")
    nonce, tag, ciphertext = raw[:16], raw[16:48], raw[48:]
    key = _settings_key(secret)
    enc_key = hashlib.sha256(b"enc:" + key).digest()
    mac_key = hashlib.sha256(b"mac:" + key).digest()
    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Authenticated tag check failed for plugin settings")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True))
    parsed = json.loads(plaintext.decode("utf-8"))
    return parsed if isinstance(parsed, dict) else {}


# ── plugin registry CRUD ──────────────────────────────────────────────────

def register_plugin(
    db: Any,
    manifest: PluginManifest,
    install_dir: str,
    *,
    source_url: Optional[str] = None,
    enabled: bool = False,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    ensure_schema(db)
    ts = time.time() if now is None else float(now)
    mjson = json.dumps(manifest.to_dict(), ensure_ascii=False)
    with db._get_connection() as conn:
        existing = conn.execute(
            "SELECT enabled, installed_at FROM plugins WHERE id = ?", (manifest.id,)
        ).fetchone()
        keep_enabled = int(existing[0]) if existing else (1 if enabled else 0)
        installed_at = float(existing[1]) if existing else ts
        conn.execute(
            """
            INSERT INTO plugins
                (id, name, version, install_dir, manifest_json, enabled, strikes, broken, last_error, source_url, installed_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, NULL, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                version = excluded.version,
                install_dir = excluded.install_dir,
                manifest_json = excluded.manifest_json,
                enabled = excluded.enabled,
                strikes = 0,
                broken = 0,
                last_error = NULL,
                source_url = COALESCE(excluded.source_url, plugins.source_url),
                updated_at = excluded.updated_at
            """,
            (manifest.id, manifest.name, manifest.version, str(install_dir), mjson, keep_enabled, source_url, installed_at, ts),
        )
        for cap in manifest.capabilities:
            conn.execute(
                "INSERT OR IGNORE INTO plugin_capability_toggles (plugin_id, capability, enabled) VALUES (?, ?, 1)",
                (manifest.id, cap),
            )
        conn.commit()
    return get_plugin(db, manifest.id) or {}


def get_plugin(db: Any, plugin_id: str) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, name, version, install_dir, manifest_json, enabled, strikes, broken,
                   last_error, source_url, installed_at, updated_at
            FROM plugins WHERE id = ?
            """,
            (plugin_id,),
        ).fetchone()
        if not row:
            return None
        toggles = dict(
            conn.execute(
                "SELECT capability, enabled FROM plugin_capability_toggles WHERE plugin_id = ?",
                (plugin_id,),
            ).fetchall()
        )
    return {
        "id": row[0],
        "name": row[1],
        "version": row[2],
        "install_dir": row[3],
        "manifest": json.loads(row[4]),
        "enabled": bool(row[5]),
        "strikes": int(row[6]),
        "broken": bool(row[7]),
        "last_error": row[8],
        "source_url": row[9],
        "installed_at": row[10],
        "updated_at": row[11],
        "capability_toggles": {k: bool(v) for k, v in toggles.items()},
    }


def list_plugins(db: Any, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
    ensure_schema(db)
    sql = "SELECT id FROM plugins"
    if enabled_only:
        sql += " WHERE enabled = 1 AND broken = 0"
    sql += " ORDER BY name ASC"
    with db._get_connection() as conn:
        ids = [r[0] for r in conn.execute(sql).fetchall()]
    return [p for pid in ids if (p := get_plugin(db, pid)) is not None]


def set_plugin_enabled(db: Any, plugin_id: str, enabled: bool) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    ts = time.time()
    with db._get_connection() as conn:
        if enabled:
            conn.execute(
                "UPDATE plugins SET enabled = 1, strikes = 0, broken = 0, last_error = NULL, updated_at = ? WHERE id = ?",
                (ts, plugin_id),
            )
        else:
            conn.execute(
                "UPDATE plugins SET enabled = 0, updated_at = ? WHERE id = ?",
                (ts, plugin_id),
            )
        conn.commit()
    return get_plugin(db, plugin_id)


def set_capability_enabled(db: Any, plugin_id: str, capability: str, enabled: bool) -> None:
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO plugin_capability_toggles (plugin_id, capability, enabled)
            VALUES (?, ?, ?)
            ON CONFLICT(plugin_id, capability) DO UPDATE SET enabled = excluded.enabled
            """,
            (plugin_id, capability, 1 if enabled else 0),
        )
        conn.commit()


def is_capability_active(db: Any, plugin_id: str, capability: str) -> bool:
    rec = get_plugin(db, plugin_id)
    if not rec or not rec["enabled"] or rec["broken"]:
        return False
    if capability not in (rec["manifest"].get("capabilities") or []):
        return False
    return bool(rec["capability_toggles"].get(capability, True))


def delete_plugin(db: Any, plugin_id: str) -> bool:
    ensure_schema(db)
    with db._get_connection() as conn:
        cur = conn.execute("DELETE FROM plugins WHERE id = ?", (plugin_id,))
        conn.execute("DELETE FROM plugin_settings WHERE plugin_id = ?", (plugin_id,))
        conn.execute("DELETE FROM plugin_user_settings WHERE plugin_id = ?", (plugin_id,))
        conn.execute("DELETE FROM plugin_capability_toggles WHERE plugin_id = ?", (plugin_id,))
        conn.execute("DELETE FROM plugin_logs WHERE plugin_id = ?", (plugin_id,))
        conn.commit()
        return cur.rowcount > 0


# ── strikes & logs ────────────────────────────────────────────────────────

def record_broken_strike(db: Any, plugin_id: str, error_message: str) -> Dict[str, Any]:
    """Increment strike count; at MAX_BROKEN_STRIKES (3), auto-disable as broken."""
    ensure_schema(db)
    ts = time.time()
    append_log(db, plugin_id, "error", f"BrokenPlugin strike: {error_message}")
    with db._get_connection() as conn:
        row = conn.execute("SELECT strikes FROM plugins WHERE id = ?", (plugin_id,)).fetchone()
        if not row:
            return {"strikes": 0, "broken": False, "auto_disabled": False}
        strikes = int(row[0]) + 1
        auto_disabled = strikes >= MAX_BROKEN_STRIKES
        conn.execute(
            """
            UPDATE plugins
            SET strikes = ?,
                broken = CASE WHEN ? THEN 1 ELSE broken END,
                enabled = CASE WHEN ? THEN 0 ELSE enabled END,
                last_error = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (strikes, 1 if auto_disabled else 0, 1 if auto_disabled else 0, error_message[:500], ts, plugin_id),
        )
        conn.commit()
    return {"strikes": strikes, "broken": auto_disabled, "auto_disabled": auto_disabled}


def reset_strikes(db: Any, plugin_id: str) -> None:
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE plugins SET strikes = 0, last_error = NULL WHERE id = ? AND broken = 0", (plugin_id,))
        conn.commit()


def append_log(db: Any, plugin_id: str, level: str, message: str) -> None:
    ensure_schema(db)
    ts = time.time()
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO plugin_logs (plugin_id, level, message, created_at) VALUES (?, ?, ?, ?)",
            (plugin_id, str(level)[:16], str(message)[:1000], ts),
        )
        conn.execute(
            """
            DELETE FROM plugin_logs
            WHERE plugin_id = ?
              AND id NOT IN (
                  SELECT id FROM plugin_logs WHERE plugin_id = ? ORDER BY id DESC LIMIT ?
              )
            """,
            (plugin_id, plugin_id, MAX_LOGS_PER_PLUGIN),
        )
        conn.commit()


def get_logs(db: Any, plugin_id: str, *, limit: int = 50) -> List[Dict[str, Any]]:
    ensure_schema(db)
    safe_limit = max(1, min(int(limit or 50), MAX_LOGS_PER_PLUGIN))
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT id, level, message, created_at FROM plugin_logs WHERE plugin_id = ? ORDER BY id DESC LIMIT ?",
            (plugin_id, safe_limit),
        ).fetchall()
    return [{"id": r[0], "level": r[1], "message": r[2], "created_at": r[3]} for r in rows]


# ── admin encrypted settings & per-profile user settings ──────────────────

def save_admin_settings(
    db: Any,
    plugin_id: str,
    settings: Mapping[str, Any],
    *,
    secret: Optional[bytes] = None,
) -> None:
    ensure_schema(db)
    blob = encrypt_settings(settings, secret=secret)
    ts = time.time()
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO plugin_settings (plugin_id, encrypted_blob, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(plugin_id) DO UPDATE SET
                encrypted_blob = excluded.encrypted_blob,
                updated_at = excluded.updated_at
            """,
            (plugin_id, blob, ts),
        )
        conn.commit()


def load_admin_settings(
    db: Any,
    plugin_id: str,
    *,
    secret: Optional[bytes] = None,
) -> Dict[str, Any]:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT encrypted_blob FROM plugin_settings WHERE plugin_id = ?",
            (plugin_id,),
        ).fetchone()
    if not row or not row[0]:
        return {}
    return decrypt_settings(row[0], secret=secret)


def save_user_settings(
    db: Any,
    plugin_id: str,
    profile_id: str,
    settings: Mapping[str, Any],
) -> None:
    ensure_schema(db)
    ts = time.time()
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO plugin_user_settings (plugin_id, profile_id, settings_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(plugin_id, profile_id) DO UPDATE SET
                settings_json = excluded.settings_json,
                updated_at = excluded.updated_at
            """,
            (plugin_id, str(profile_id), json.dumps(dict(settings), ensure_ascii=False), ts),
        )
        conn.commit()


def load_user_settings(db: Any, plugin_id: str, profile_id: str) -> Dict[str, Any]:
    ensure_schema(db)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT settings_json FROM plugin_user_settings WHERE plugin_id = ? AND profile_id = ?",
            (plugin_id, str(profile_id)),
        ).fetchone()
    if not row or not row[0]:
        return {}
    parsed = json.loads(row[0])
    return parsed if isinstance(parsed, dict) else {}


# ── single-call least-privilege ephemeral user_token ──────────────────────

def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def mint_ephemeral_user_token(
    db: Any,
    plugin_id: str,
    profile_id: str,
    scopes: Iterable[str],
    *,
    ttl_seconds: float = EPHEMERAL_TOKEN_TTL_SECONDS,
    now: Optional[float] = None,
) -> Tuple[str, str]:
    """Mint a single-call least-privilege user_token. Returns ``(raw_token, token_hash)``."""
    ensure_schema(db)
    raw = "spt_" + secrets.token_urlsafe(32)
    thash = _token_hash(raw)
    ts = time.time() if now is None else float(now)
    scope_list = sorted({str(s) for s in scopes if s})
    with db._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO plugin_ephemeral_tokens (token_hash, plugin_id, profile_id, scopes_json, expires_at, revoked)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (thash, plugin_id, str(profile_id), json.dumps(scope_list), ts + float(ttl_seconds)),
        )
        conn.commit()
    return raw, thash


def revoke_ephemeral_user_token(db: Any, token_hash: str) -> None:
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute("UPDATE plugin_ephemeral_tokens SET revoked = 1 WHERE token_hash = ?", (token_hash,))
        conn.commit()


def verify_ephemeral_user_token(
    db: Any,
    raw_token: str,
    *,
    required_scope: Optional[str] = None,
    now: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    thash = _token_hash(raw_token)
    ts = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        row = conn.execute(
            """
            SELECT plugin_id, profile_id, scopes_json, expires_at, revoked
            FROM plugin_ephemeral_tokens WHERE token_hash = ?
            """,
            (thash,),
        ).fetchone()
    if not row or row[4] or float(row[3]) < ts:
        return None
    scopes = json.loads(row[2])
    if required_scope and required_scope not in scopes:
        return None
    return {"plugin_id": row[0], "profile_id": row[1], "scopes": scopes}
