"""Dual MCP Plugin-Dev Mode (Phase 5.2).

Opt-in 24-hour admin Plugin Developer Key (``sk_pdev_...``) that unlocks the 6
authoring tools alongside SoulSync's existing operational MCP tools:
  1. ``plugin_docs`` — returns the SoulSync Plugin SDK specification & examples
  2. ``list_plugins`` — lists installed plugins, status, capabilities & strikes
  3. ``sample_data`` — returns sanitized sample payloads for plugin development
  4. ``write_plugin`` — writes files for a disabled/draft plugin (REFUSES to edit enabled plugins!)
  5. ``test_plugin`` — runs a plugin action in isolated staging WITHOUT counting broken strikes
  6. ``plugin_logs`` — reads the recent plugin log ring buffer
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from core.mcp.tools import Tool
from core.plugins import store
from core.plugins.host import PluginHost, get_plugin_host
from core.plugins.manifest import ALL_CAPABILITIES, ALL_TOKEN_SCOPES, validate_manifest

DEV_KEY_PREFIX = "sk_pdev_"
DEV_KEY_TTL_SECONDS = 24 * 3600  # 24-hour opt-in admin developer key


def ensure_dev_key_schema(db: Any) -> None:
    with db._get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS plugin_dev_keys (
                key_hash TEXT PRIMARY KEY,
                created_by TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                revoked INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def mint_dev_key(
    db: Any,
    created_by: str = "admin",
    *,
    ttl_seconds: float = DEV_KEY_TTL_SECONDS,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    ensure_dev_key_schema(db)
    raw = DEV_KEY_PREFIX + secrets.token_urlsafe(32)
    ts = time.time() if now is None else float(now)
    expires_at = ts + min(float(ttl_seconds), DEV_KEY_TTL_SECONDS)
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO plugin_dev_keys (key_hash, created_by, created_at, expires_at, revoked) "
            "VALUES (?, ?, ?, ?, 0)",
            (_hash_key(raw), str(created_by), ts, expires_at),
        )
        conn.commit()
    return {"key": raw, "created_at": ts, "expires_at": expires_at, "ttl_seconds": expires_at - ts}


def verify_dev_key(db: Any, raw_key: Optional[str], *, now: Optional[float] = None) -> bool:
    if not raw_key or not str(raw_key).startswith(DEV_KEY_PREFIX):
        return False
    ensure_dev_key_schema(db)
    ts = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT expires_at, revoked FROM plugin_dev_keys WHERE key_hash = ?",
            (_hash_key(str(raw_key)),),
        ).fetchone()
    return bool(row and not row[1] and float(row[0]) >= ts)


def revoke_all_dev_keys(db: Any) -> int:
    ensure_dev_key_schema(db)
    with db._get_connection() as conn:
        cur = conn.execute("UPDATE plugin_dev_keys SET revoked = 1 WHERE revoked = 0")
        conn.commit()
        return max(0, cur.rowcount)


# ── The 6 Plugin-Dev MCP Tools ────────────────────────────────────────────

def build_plugin_dev_tools(
    *,
    get_database: Any,
    plugins_root_getter: Any,
    host: Optional[PluginHost] = None,
) -> List[Tool]:
    plugin_host = host or get_plugin_host()

    def _plugin_docs(_args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        return {
            "sdk_version": 1,
            "capabilities": sorted(ALL_CAPABILITIES),
            "token_scopes": sorted(ALL_TOKEN_SCOPES),
            "entry_contract": "def handle(action: str, payload: dict, ctx: dict) -> dict",
            "return_schemas": {
                "ui.section": {"sections": [{"title": "string", "items": [{"title": "string", "subtitle": "string"}]}]},
                "search": {"items": [{"title": "string", "subtitle": "string"}]},
                "download_source.search": {"candidates": [{"title": "string", "url": "string"}]},
                "playlist_importer.import": {"tracks": [{"artist": "string", "title": "string"}]},
            },
            "safety_rules": [
                "write_plugin refuses to edit enabled plugins; disable first",
                "test_plugin executes in staging and never increments production broken strikes",
                "3 BrokenPlugin crashes/timeouts auto-disable an enabled plugin",
            ],
        }

    def _list_plugins(_args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        return {"plugins": store.list_plugins(get_database())}

    def _sample_data(args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        kind = str(args.get("kind") or "artist").strip().lower()
        samples = {
            "artist": {"id": 1, "name": "Boards of Canada", "genres": ["idm", "ambient", "downtempo"]},
            "album": {"id": 10, "title": "Music Has the Right to Children", "artist": "Boards of Canada", "year": 1998},
            "track": {"id": 101, "title": "Roygbiv", "artist": "Boards of Canada", "duration_ms": 151000},
            "slot": {"slot": "music.home", "context": {"profile_id": "1"}},
        }
        return {"kind": kind, "sample": samples.get(kind, samples["artist"])}

    def _write_plugin(args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        db = get_database()
        plugin_id = str(args["plugin_id"]).strip()
        existing = store.get_plugin(db, plugin_id)
        if existing and existing["enabled"]:
            raise ValueError(
                f"Refusing to edit enabled plugin {plugin_id!r}. Disable it before writing."
            )
        files = args.get("files")
        if not isinstance(files, Mapping) or "plugin.json" not in files:
            raise ValueError("'files' must be a mapping containing 'plugin.json'")
        manifest_obj = json.loads(str(files["plugin.json"]))
        manifest = validate_manifest(manifest_obj)
        if manifest.id != plugin_id:
            raise ValueError(f"Manifest id {manifest.id!r} does not match plugin_id {plugin_id!r}")

        root = Path(plugins_root_getter()).resolve()
        target_dir = (root / plugin_id).resolve()
        if target_dir.parent != root:
            raise ValueError("Invalid plugin_id directory")
        target_dir.mkdir(parents=True, exist_ok=True)

        written: List[str] = []
        for rel, content in files.items():
            clean_rel = str(rel).replace("\\", "/").strip()
            if clean_rel.startswith("/") or ".." in clean_rel.split("/") or not clean_rel:
                raise ValueError(f"Unsafe relative file path: {rel!r}")
            dest = (target_dir / clean_rel).resolve()
            if target_dir not in dest.parents:
                raise ValueError(f"Path escapes plugin folder: {rel!r}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(str(content), encoding="utf-8")
            written.append(clean_rel)

        rec = store.register_plugin(db, manifest, str(target_dir), enabled=False)
        return {"plugin": rec, "written": sorted(written)}

    def _test_plugin(args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        from core.plugins.host import BrokenPluginError, PluginError

        db = get_database()
        plugin_id = str(args["plugin_id"]).strip()
        action = str(args["action"]).strip()
        payload = args.get("payload") or {}
        rec = store.get_plugin(db, plugin_id)
        if not rec:
            raise ValueError(f"Plugin {plugin_id!r} not found")
        try:
            result = plugin_host.invoke(
                db,
                plugin_id,
                action,
                payload,
                staging=True,
                plugin_dir_override=Path(rec["install_dir"]),
                entry_override=str(rec["manifest"].get("entry") or "main.py"),
                permissions_override=list(rec["manifest"].get("permissions") or ()),
            )
            return {"ok": True, "staging": True, "plugin_id": plugin_id, "action": action, "result": result}
        except PluginError as exc:
            return {
                "ok": False,
                "staging": True,
                "plugin_id": plugin_id,
                "action": action,
                "error_kind": "plugin_error",
                "error": str(exc),
                "strikes_unchanged": True,
            }
        except BrokenPluginError as exc:
            return {
                "ok": False,
                "staging": True,
                "plugin_id": plugin_id,
                "action": action,
                "error_kind": "broken_plugin",
                "error": str(exc),
                "strikes_unchanged": True,
            }

    def _plugin_logs(args: Mapping[str, Any], _ctx: Any) -> Dict[str, Any]:
        db = get_database()
        plugin_id = str(args["plugin_id"]).strip()
        limit = int(args.get("limit") or 50)
        return {"plugin_id": plugin_id, "logs": store.get_logs(db, plugin_id, limit=limit)}

    from core.mcp.tools import _obj

    return [
        Tool(
            name="plugin_docs",
            title="Plugin SDK Docs",
            description="Return SoulSync User Plugin SDK documentation, capabilities, and return schemas.",
            schema=_obj({}),
            method="CUSTOM",
            path="/system/plugins/docs",
            read_ok=True,
            read_only=True,
            handler=_plugin_docs,
        ),
        Tool(
            name="list_plugins",
            title="List User Plugins",
            description="List installed SoulSync user plugins, status, capabilities, and broken strikes.",
            schema=_obj({}),
            method="CUSTOM",
            path="/system/plugins/list",
            read_ok=True,
            read_only=True,
            handler=_list_plugins,
        ),
        Tool(
            name="sample_data",
            title="Plugin Sample Data",
            description="Return sanitized sample SoulSync payloads (artist, album, track, slot) for plugin development.",
            schema=_obj({"kind": {"type": "string", "description": "artist | album | track | slot"}}),
            method="CUSTOM",
            path="/system/plugins/sample",
            read_ok=True,
            read_only=True,
            handler=_sample_data,
        ),
        Tool(
            name="write_plugin",
            title="Write Draft Plugin",
            description="Write files for a disabled/draft user plugin. Refuses to edit enabled plugins.",
            schema=_obj(
                {
                    "plugin_id": {"type": "string"},
                    "files": {
                        "type": "object",
                        "description": "Mapping of relative file paths to UTF-8 text contents",
                    },
                },
                required=("plugin_id", "files"),
            ),
            method="CUSTOM",
            path="/system/plugins/write",
            read_ok=False,
            read_only=False,
            handler=_write_plugin,
        ),
        Tool(
            name="test_plugin",
            title="Test Plugin in Staging",
            description="Run a plugin action in isolated staging without counting broken strikes.",
            schema=_obj(
                {
                    "plugin_id": {"type": "string"},
                    "action": {"type": "string"},
                    "payload": {"type": "object"},
                },
                required=("plugin_id", "action"),
            ),
            method="CUSTOM",
            path="/system/plugins/test",
            read_ok=False,
            read_only=True,
            handler=_test_plugin,
        ),
        Tool(
            name="plugin_logs",
            title="Read Plugin Logs",
            description="Read recent log entries for a user plugin.",
            schema=_obj(
                {
                    "plugin_id": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                required=("plugin_id",),
            ),
            method="CUSTOM",
            path="/system/plugins/logs",
            read_ok=True,
            read_only=True,
            handler=_plugin_logs,
        ),
    ]
