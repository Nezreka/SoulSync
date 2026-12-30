"""writing a plugin with an AI assistant: a key for its MCP connection that opens
six tools and nothing else.

an admin makes it, it's good for a day, a new one ends the one before, and it can
be ended at any time. a plugin it writes is off until an admin switches it on,
and one that is on can't be written over.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.mcp.tools import INT, STR, Tool, _desc, _obj
from core.plugins import background, host, installer, places, store
from core.plugins import manifest as M

PREFIX = "sk_plugin_"
GOOD_S = 24 * 3600
GUIDE = Path(__file__).resolve().parents[2] / "Support" / "PLUGINS.md"
FUNCTIONS = tuple(dict.fromkeys([*(f for f, _ in M.CAPABILITIES.values()), "download", "suggest"]))
TRY_S = 60.0


# ── the key ──────────────────────────────────────────────────────────────

def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make(db: Any) -> Tuple[str, float]:
    raw, now = PREFIX + secrets.token_urlsafe(32), time.time()
    with db._get_connection() as conn:
        conn.execute("DELETE FROM plugin_dev_keys")
        conn.execute("INSERT INTO plugin_dev_keys (key_hash, until) VALUES (?, ?)", (_hash(raw), now + GOOD_S))
        conn.commit()
    return raw, now + GOOD_S


def revoke(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM plugin_dev_keys")
        conn.commit()


def until(db: Any) -> Optional[float]:
    with db._get_connection() as conn:
        row = conn.execute("SELECT MAX(until) FROM plugin_dev_keys WHERE until > ?", (time.time(),)).fetchone()
    return row[0] if row else None


def is_good(db: Any, raw: Any) -> bool:
    if not isinstance(raw, str) or not raw.startswith(PREFIX):
        return False
    with db._get_connection() as conn:
        return conn.execute("SELECT 1 FROM plugin_dev_keys WHERE key_hash = ? AND until > ?",
                            (_hash(raw), time.time())).fetchone() is not None


# ── the tools ────────────────────────────────────────────────────────────

def _found(db: Any, args: Mapping[str, Any]) -> Dict[str, Any]:
    plugin = store.get(db, args["id"])
    if plugin is None:
        raise ValueError(f"no plugin has the id {args['id']!r}")
    return plugin


def _read_files(ident: str) -> Dict[str, bytes]:
    where = store.folder(ident)
    return {p.relative_to(where).as_posix(): p.read_bytes() for p in sorted(where.rglob("*"))
            if p.is_file() and not p.is_symlink()} if where.is_dir() else {}


def tools(get_database: Any) -> List[Tool]:
    def docs(_args: Dict[str, Any], _ctx: Any) -> Any:
        return {"guide": GUIDE.read_text(encoding="utf-8")}

    def listed(_args: Dict[str, Any], _ctx: Any) -> Any:
        return {"plugins": [{"id": p["id"], "name": p["manifest"]["name"], "version": p["manifest"]["version"],
                             "is_on": p["is_on"], "source": p["source"], "error": p["error"]}
                            for p in store.every(get_database())]}

    def files(args: Dict[str, Any], _ctx: Any) -> Any:
        plugin = _found(get_database(), args)
        out: Dict[str, Any] = {}
        for path, content in _read_files(plugin["id"]).items():
            try:
                out[path] = content.decode("utf-8") if len(content) <= 200_000 else f"({len(content)} bytes)"
            except UnicodeDecodeError:
                out[path] = f"({len(content)} bytes, not text)"
        return {"id": plugin["id"], "is_on": plugin["is_on"], "files": out}

    def write(args: Dict[str, Any], _ctx: Any) -> Any:
        db, ident = get_database(), args["id"]
        here = store.get(db, ident)
        if here and here["is_on"]:
            raise ValueError("it's switched on. A person has to switch it off in Settings > Plugins first")
        if here and here["source"]:
            raise ValueError(f"it was installed from github.com/{here['source']}. Give yours another id")
        given = args["files"]
        if not isinstance(given, Mapping) or not all(isinstance(v, str) or v is None for v in given.values()):
            raise ValueError("files has to be {path: text}, null takes a file away")
        now = dict(_read_files(ident)) if here else {}
        for name, text in given.items():
            path = "/".join(installer._path(str(name)))
            now.pop(path, None)
            if text is not None:
                now[path] = text.encode("utf-8")
        if sum(map(len, now.values())) > installer.MOST_BYTES or len(now) > installer.MOST_FILES:
            raise ValueError("that's too much for one plugin")
        manifest = installer.checked(now)
        if manifest["id"] != ident:
            raise ValueError(f"plugin.json says the id is {manifest['id']!r}")
        # what it wants is on for a try. it only counts once a person switched the plugin on
        installer.put(db, manifest, now, source=None, ref=None, allow=store.may(manifest), on=False)
        places.forget(ident)
        background.changed()
        return {"id": ident, "files": sorted(now), "is_on": False,
                "next": "try it with plugin_try, then ask a person to switch it on in Settings > Plugins"}

    def attempt(args: Dict[str, Any], _ctx: Any) -> Any:
        db = get_database()
        plugin, do = _found(db, args), args["function"]
        if do not in FUNCTIONS:
            raise ValueError(f"function has to be one of {', '.join(FUNCTIONS)}")
        given = list(args.get("args") or [])
        since = time.time()
        try:
            out: Dict[str, Any] = {"ok": True, "answer": _into_a_folder(db, plugin, do, given)}
        except host.Stopped as exc:
            out = {"ok": False, "stopped": str(exc)}
        except host.Broken as exc:
            out = {"ok": False, "broken": str(exc)}
        return {**out, "seconds": round(time.time() - since, 2),
                "log": [line["text"] for line in host.log(plugin["id"]) if line["at"] >= since]}

    def _into_a_folder(db: Any, plugin: Dict[str, Any], do: str, given: List[Any]) -> Any:
        def ask() -> Any:
            return host.call(db, plugin, do, given, profile=1, seconds=TRY_S, trial=True)
        if do != "download":
            return ask()
        import tempfile
        with tempfile.TemporaryDirectory(dir=_made(store.data_folder(plugin["id"])), prefix="try-") as where:
            given[1:] = [where]         # download(ctx, song, folder): the folder is always ours
            said = ask()
            return {"said": said, "in_the_folder": {p.name: p.stat().st_size for p in Path(where).iterdir()}}

    def log(args: Dict[str, Any], _ctx: Any) -> Any:
        return {"lines": host.log(_found(get_database(), args)["id"])[-int(args.get("limit") or 50):]}

    ident = _desc(STR, "the plugin's id")
    return [
        Tool("plugin_docs", "How plugins work", "How a plugin for SoulSync is written: read this first.", _obj({}),
             handler=docs, read_ok=True),
        Tool("plugin_list", "Installed plugins", "The plugins on this server.", _obj({}), handler=listed, read_ok=True),
        Tool("plugin_files", "Read a plugin", "The files of a plugin.", _obj({"id": ident}, ("id",)), handler=files,
             read_ok=True),
        Tool("plugin_write", "Write a plugin", "Make a plugin, or change files of one that is switched off. It stays off "
             "until a person switches it on.",
             _obj({"id": ident, "files": _desc({"type": "object"}, "{path: text}. plugin.json and main.py at least. null "
                                               "takes a file away, one that isn't named stays")}, ("id", "files")),
             handler=write, read_only=False),
        Tool("plugin_try", "Try a plugin", "Call one function of a plugin and see its answer and its log. Mistakes don't "
             "count against it.",
             _obj({"id": ident, "function": _desc({"type": "string", "enum": list(FUNCTIONS)}, "which one"),
                   "args": _desc({"type": "array", "items": {}}, "what comes after ctx")}, ("id", "function")),
             handler=attempt, read_only=False, open_world=True),
        Tool("plugin_log", "A plugin's log", "What a plugin printed and what went wrong.",
             _obj({"id": ident, "limit": _desc({**INT, "maximum": 200}, "how many lines")}, ("id",)), handler=log,
             read_ok=True),
    ]


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder
