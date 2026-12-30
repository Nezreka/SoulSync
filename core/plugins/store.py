"""what is installed, what it's allowed, and its settings.

one row per plugin in the music database, and its files in ``plugins/<id>`` next
to the databases. ``plugins/.data/<id>`` is the plugin's own folder: an update
leaves it alone.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from core.plugins import manifest as M
from core.plugins_i18n import _t

STRIKES = 3                 # broken this often in a row: it's switched off
SECRET = "psv1:"            # what a stored secret starts with

# (encrypt, decrypt) of the tests. None: the key every saved login here has
_cipher: Optional[Tuple[Callable[[str], str], Callable[[str], Any]]] = None

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS plugins (
        id TEXT PRIMARY KEY,
        manifest TEXT NOT NULL,
        source TEXT,                    -- owner/repo on github, null for a file
        ref TEXT,                       -- the release or commit that is installed
        newer TEXT,                     -- a release that came out since
        looked_at REAL NOT NULL DEFAULT 0,
        is_on INTEGER NOT NULL DEFAULT 0,
        allowed TEXT NOT NULL DEFAULT '[]',
        strikes INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        ran_at REAL NOT NULL DEFAULT 0, -- its schedule, last time
        installed_at REAL NOT NULL,
        changed_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS plugin_settings (
        plugin_id TEXT NOT NULL,
        profile_id INTEGER NOT NULL,    -- 0: the admin's, for everybody
        settings TEXT NOT NULL,
        PRIMARY KEY (plugin_id, profile_id))""",
    # somebody doesn't want it, though it's on for everybody else
    """CREATE TABLE IF NOT EXISTS plugin_off (
        plugin_id TEXT NOT NULL,
        profile_id INTEGER NOT NULL,
        PRIMARY KEY (plugin_id, profile_id))""",
    # or only not everywhere: one of the places in the manifest, search, actions, radio, events or playing
    """CREATE TABLE IF NOT EXISTS plugin_less (
        plugin_id TEXT NOT NULL,
        profile_id INTEGER NOT NULL,
        what TEXT NOT NULL,
        PRIMARY KEY (plugin_id, profile_id, what))""",
    # core/mcp/plugin_dev.py
    "CREATE TABLE IF NOT EXISTS plugin_dev_keys (key_hash TEXT PRIMARY KEY, until REAL NOT NULL)",
)
_COLUMNS = ("id", "manifest", "source", "ref", "newer", "looked_at", "is_on", "allowed", "strikes", "error", "ran_at",
            "installed_at", "changed_at")


def ensure_tables(cursor: Any) -> None:
    """called when the music database is set up"""
    for statement in _SCHEMA:
        cursor.execute(statement)


# ── the files ────────────────────────────────────────────────────────────

def root() -> Path:
    from core.data_dir import data_path
    return Path(data_path("plugins"))


def folder(ident: str) -> Path:
    if not M._ID.fullmatch(ident):
        raise ValueError("not a plugin's id")
    return root() / ident


def data_folder(ident: str) -> Path:
    return root() / ".data" / folder(ident).name


# ── the rows ─────────────────────────────────────────────────────────────

def _plugin(row: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = dict(zip(_COLUMNS, tuple(row), strict=True))
    out["manifest"] = json.loads(out["manifest"])
    out["allowed"] = [a for a in json.loads(out["allowed"]) if a in may(out["manifest"])]
    out["is_on"] = bool(out["is_on"])
    return out


def may(manifest: Mapping[str, Any]) -> List[str]:
    """everything it wants, by the names an admin says yes to"""
    return [f"can:{c}" for c in manifest["can"]] + [f"asks:{a}" for a in manifest["asks"]]


def every(db: Any) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        rows = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM plugins").fetchall()  # noqa: S608 - our own names
    return sorted((_plugin(r) for r in rows), key=lambda p: p["manifest"]["name"].lower())


def get(db: Any, ident: Any) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        row = conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM plugins WHERE id = ?", (str(ident),)).fetchone()  # noqa: S608
    return _plugin(row) if row else None


def that_can(db: Any, what: str) -> List[Dict[str, Any]]:
    """the ones that are on and allowed to do this"""
    return [p for p in every(db) if p["is_on"] and f"can:{what}" in p["allowed"]]


def off_for(db: Any, profile_id: int) -> set:
    """the ones this profile switched off for itself"""
    with db._get_connection() as conn:
        return {r[0] for r in conn.execute("SELECT plugin_id FROM plugin_off WHERE profile_id = ?", (int(profile_id),))}


def switch_for(db: Any, ident: str, profile_id: int, on: bool) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM plugin_off WHERE plugin_id = ? AND profile_id = ?" if on else
                     "INSERT OR IGNORE INTO plugin_off (plugin_id, profile_id) VALUES (?, ?)", (ident, int(profile_id)))
        conn.commit()


def less(db: Any, profile_id: int) -> set:
    """{(plugin, what)}: where this profile doesn't want them"""
    with db._get_connection() as conn:
        return {(r[0], r[1]) for r in conn.execute(
            "SELECT plugin_id, what FROM plugin_less WHERE profile_id = ?", (int(profile_id),))}


def want(db: Any, ident: str, profile_id: int, spots: Mapping[str, bool]) -> None:
    with db._get_connection() as conn:
        for what, on in spots.items():
            conn.execute("DELETE FROM plugin_less WHERE plugin_id = ? AND profile_id = ? AND what = ?" if on else
                         "INSERT OR IGNORE INTO plugin_less (plugin_id, profile_id, what) VALUES (?, ?, ?)",
                         (ident, int(profile_id), what))
        conn.commit()


def keep(db: Any, manifest: Mapping[str, Any], *, source: Optional[str], ref: Optional[str], allowed: Iterable[str],
         on: bool) -> Dict[str, Any]:
    """installed, or the newer one in its place"""
    now = time.time()
    yes = [a for a in may(manifest) if a in set(allowed)]
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO plugins (id, manifest, source, ref, is_on, allowed, installed_at, changed_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET manifest = excluded.manifest, source = excluded.source,
                            ref = excluded.ref, newer = NULL, is_on = excluded.is_on, allowed = excluded.allowed,
                            strikes = 0, error = NULL, changed_at = excluded.changed_at""",
                     (manifest["id"], json.dumps(manifest), source, ref, int(on), json.dumps(yes), now, now))
        conn.commit()
    return get(db, manifest["id"]) or {}


def _set(db: Any, ident: str, **values: Any) -> None:
    names = [n for n in values if n in _COLUMNS]
    with db._get_connection() as conn:
        conn.execute(f"UPDATE plugins SET {', '.join(n + ' = ?' for n in names)} WHERE id = ?",  # noqa: S608
                     (*(values[n] for n in names), ident))
        conn.commit()


def switch(db: Any, ident: str, on: bool) -> None:
    # switched on again it starts with a clean slate
    _set(db, ident, is_on=int(on), changed_at=time.time(), **({"strikes": 0, "error": None} if on else {}))


def allow(db: Any, plugin: Mapping[str, Any], what: str, yes: bool) -> None:
    if what not in may(plugin["manifest"]):
        raise ValueError(_t("errors.api.allowNotAsked", "it doesn't ask for that"))
    now = [a for a in plugin["allowed"] if a != what] + ([what] if yes else [])
    _set(db, plugin["id"], allowed=json.dumps(now), changed_at=time.time())


def found(db: Any, ident: str, newer: Optional[str]) -> None:
    _set(db, ident, newer=newer, looked_at=time.time())


def ran(db: Any, ident: str, at: float) -> None:
    _set(db, ident, ran_at=at)


def forget(db: Any, ident: str) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM plugins WHERE id = ?", (ident,))
        conn.execute("DELETE FROM plugin_settings WHERE plugin_id = ?", (ident,))
        conn.execute("DELETE FROM plugin_off WHERE plugin_id = ?", (ident,))
        conn.execute("DELETE FROM plugin_less WHERE plugin_id = ?", (ident,))
        conn.commit()


def strike(db: Any, ident: str, error: str) -> bool:
    """it broke. true when that was once too often and it's off now"""
    with db._get_connection() as conn:
        conn.execute("UPDATE plugins SET strikes = strikes + 1, error = ? WHERE id = ?", (str(error)[:500], ident))
        off = conn.execute("UPDATE plugins SET is_on = 0 WHERE id = ? AND is_on = 1 AND strikes >= ?",
                           (ident, STRIKES)).rowcount > 0
        conn.commit()
    return off


def fine(db: Any, plugin: Mapping[str, Any]) -> None:
    """it answered. only written down when it broke before"""
    if plugin["strikes"] or plugin["error"]:
        _set(db, plugin["id"], strikes=0, error=None)


# ── settings ─────────────────────────────────────────────────────────────

def _ops():
    if _cipher is not None:
        return _cipher
    from core.settings import config_manager
    return config_manager._encrypt_value, config_manager._decrypt_value


def _open(stored: Any) -> str:
    """a stored secret. one that can't be read (the key changed) is none"""
    if not isinstance(stored, str) or not stored.startswith(SECRET):
        return ""
    try:
        out = _ops()[1](stored[len(SECRET):])
        # the app's own reader makes a dict of what looks like json: it was kept as a json string
        plain = json.loads(out) if isinstance(out, str) else None
    except Exception:  # noqa: BLE001
        return ""
    return plain if isinstance(plain, str) else ""


def _fields(plugin: Mapping[str, Any], profile_id: int) -> List[Dict[str, Any]]:
    return plugin["manifest"]["personal_settings" if profile_id else "settings"]


def _stored(db: Any, ident: str, profile_id: int) -> Dict[str, Any]:
    with db._get_connection() as conn:
        row = conn.execute("SELECT settings FROM plugin_settings WHERE plugin_id = ? AND profile_id = ?",
                           (ident, int(profile_id))).fetchone()
    try:
        out = json.loads(row[0]) if row else {}
    except ValueError:
        out = {}
    return out if isinstance(out, dict) else {}


def settings(db: Any, plugin: Mapping[str, Any], profile_id: int = 0) -> Dict[str, Any]:
    """as the plugin gets them, secrets in the clear"""
    fields = _fields(plugin, profile_id)
    if not fields:
        return {}
    kept = _stored(db, plugin["id"], profile_id)
    return {f["key"]: _open(kept.get(f["key"])) if f["type"] == "secret"
            else kept.get(f["key"], f.get("default")) for f in fields}


def shown(db: Any, plugin: Mapping[str, Any], profile_id: int = 0) -> List[Dict[str, Any]]:
    """as a page gets them. a secret never leaves: only that there is one"""
    now = settings(db, plugin, profile_id)
    return [{**f, **({"is_set": bool(now[f["key"]])} if f["type"] == "secret" else {"value": now[f["key"]]})}
            for f in _fields(plugin, profile_id)]


def put(db: Any, plugin: Mapping[str, Any], changes: Mapping[str, Any], profile_id: int = 0) -> None:
    """what somebody changed. an empty secret takes it away"""
    kept = _stored(db, plugin["id"], profile_id)
    for field in _fields(plugin, profile_id):
        key = field["key"]
        if key not in changes:
            continue
        value = M.clean_value(field, changes[key])
        if field["type"] != "secret":
            kept[key] = value
        elif value:
            kept[key] = SECRET + _ops()[0](json.dumps(value))
        else:
            kept.pop(key, None)
    with db._get_connection() as conn:
        conn.execute("""INSERT INTO plugin_settings (plugin_id, profile_id, settings) VALUES (?, ?, ?)
                        ON CONFLICT(plugin_id, profile_id) DO UPDATE SET settings = excluded.settings""",
                     (plugin["id"], int(profile_id), json.dumps(kept)))
        conn.commit()


def _version_key(version: str) -> Tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version.split("-", 1)[0].split("+", 1)[0])[:3])


def is_older(a: str, b: str) -> bool:
    return _version_key(a) < _version_key(b)
