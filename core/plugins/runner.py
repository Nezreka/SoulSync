"""Subprocess worker runner for process-isolated SoulSync user plugins.

Executed by ``core.plugins.host`` with a filtered environment (no host
secrets). Speaks newline-delimited JSON-RPC over stdin/stdout so a misbehaving
or crashing plugin can never bring down the SoulSync web server.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import traceback
from pathlib import Path
from typing import Any, Dict


class PluginError(Exception):
    """Expected domain/user error raised by a plugin (does NOT count as a broken strike)."""


def _load_plugin_module(plugin_dir: Path, entry: str):
    entry_path = (plugin_dir / entry).resolve()
    root = plugin_dir.resolve()
    if root not in entry_path.parents and entry_path != root:
        raise RuntimeError("Plugin entry escapes plugin directory")
    if not entry_path.is_file():
        raise FileNotFoundError(f"Plugin entry not found: {entry_path}")
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("soulsync_user_plugin", str(entry_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load plugin spec for {entry_path}")
    module = importlib.util.module_from_spec(spec)
    # Expose PluginError on module namespace for convenience
    module.PluginError = PluginError
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) < 2:
        sys.stderr.write("Usage: runner.py <plugin_dir> <entry>\n")
        return 2
    plugin_dir = Path(args[0])
    entry = args[1]
    try:
        module = _load_plugin_module(plugin_dir, entry)
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"ready": False, "error": str(exc)}) + "\n")
        sys.stdout.flush()
        return 1

    handler = getattr(module, "handle", None)
    if not callable(handler):
        sys.stdout.write(json.dumps({"ready": False, "error": "Plugin module must define callable handle(action, payload, ctx)"}) + "\n")
        sys.stdout.flush()
        return 1

    sys.stdout.write(json.dumps({"ready": True}) + "\n")
    sys.stdout.flush()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            if req.get("shutdown"):
                sys.stdout.write(json.dumps({"id": req_id, "ok": True, "result": "bye"}) + "\n")
                sys.stdout.flush()
                return 0
            action = str(req.get("action") or "")
            payload = req.get("payload") or {}
            ctx = req.get("ctx") or {}
            result = handler(action, payload, ctx)
            resp: Dict[str, Any] = {"id": req_id, "ok": True, "result": result}
        except PluginError as exc:
            resp = {"id": req_id, "ok": False, "error_kind": "plugin_error", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            # Distinguish custom PluginError classes defined inside the plugin
            if type(exc).__name__ == "PluginError":
                resp = {"id": req_id, "ok": False, "error_kind": "plugin_error", "error": str(exc)}
            else:
                resp = {
                    "id": req_id,
                    "ok": False,
                    "error_kind": "broken_plugin",
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(limit=5),
                }
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
