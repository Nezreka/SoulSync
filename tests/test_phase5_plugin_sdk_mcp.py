"""Phase 5 tests: Process-Isolated User Plugin SDK & Dual MCP Plugin-Dev Mode."""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from core.download_plugins.base import DownloadSourcePlugin
from core.mcp import plugin_dev
from core.plugins import installer, slots, store
from core.plugins.host import (
    BrokenPluginError,
    PluginError,
    PluginHost,
    SafeModeError,
)
from core.plugins.manifest import ManifestError, validate_manifest


class _TempDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
        finally:
            conn.close()


def _make_zip(files: dict[str, str], *, symlink_name: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
        if symlink_name:
            zi = zipfile.ZipInfo(symlink_name)
            zi.external_attr = (0o120777) << 16
            zf.writestr(zi, "/etc/passwd")
    return buf.getvalue()


SAMPLE_MANIFEST = {
    "id": "demo-crates",
    "name": "Demo Crates",
    "version": "1.0.0",
    "entry": "main.py",
    "capabilities": ["ui.section", "search", "action", "download_source", "playlist_importer"],
    "permissions": ["library:read"],
    "slots": ["music.home"],
}

SAMPLE_MAIN_PY = """
import os

def handle(action, payload, ctx):
    if action == "ui.section":
        return {
            "sections": [{
                "title": "Crate Picks",
                "items": [{"title": "Roygbiv", "subtitle": ctx.get("settings", {}).get("tag", "none")}]
            }]
        }
    if action == "env_probe":
        return {
            "has_secret": "SOULSYNC_TEST_SUPER_SECRET" in os.environ,
            "token_present": bool(ctx.get("user_token")),
        }
    if action == "domain_error":
        raise PluginError("Artist not found on remote")
    if action == "crash_bug":
        raise RuntimeError("boom")
    if action == "bad_schema":
        return "not-a-dict"
    if action == "download_source.search":
        return {"candidates": [{"id": "c1", "artist": "Aphex Twin", "title": "Xtal", "quality": "flac", "size": 12345}]}
    if action == "download_source.download":
        return {"download_id": "dl-1", "state": "Completed", "progress": 100.0, "size": 12345, "transferred": 12345}
    if action == "download_source.health":
        return {"ok": True}
    if action == "search":
        return {"items": [{"title": payload.get("query", ""), "subtitle": "from plugin"}]}
    if action == "action":
        return {"ran": payload.get("action_name")}
    if action == "playlist_importer.import":
        return {"tracks": [{"artist": "Boards of Canada", "title": "Roygbiv"}]}
    return {"echo": action}
"""


# ---------------------------------------------------------------------------
# 5.1 Manifest, Encrypted Settings, Archive Hygiene & Atomic Swap
# ---------------------------------------------------------------------------

def test_manifest_validation_and_host_feature_gating():
    m = validate_manifest(SAMPLE_MANIFEST, host_features=["plugins.v1"])
    assert m.id == "demo-crates"
    assert "ui.section" in m.capabilities

    with pytest.raises(ManifestError, match="missing required features"):
        validate_manifest({**SAMPLE_MANIFEST, "required_features": ["future.api"]}, host_features=["plugins.v1"])

    with pytest.raises(ManifestError, match="safe relative"):
        validate_manifest({**SAMPLE_MANIFEST, "entry": "../escape.py"})

    with pytest.raises(ManifestError, match="Unknown plugin capability"):
        validate_manifest({**SAMPLE_MANIFEST, "capabilities": ["root_shell"]})


def test_encrypted_settings_and_archive_hygiene(tmp_path):
    db = _TempDB(tmp_path / "plugins.db")
    store.save_admin_settings(db, "demo-crates", {"api_key": "secret-123", "tag": "vinyl"})
    assert store.load_admin_settings(db, "demo-crates") == {"api_key": "secret-123", "tag": "vinyl"}
    store.save_user_settings(db, "demo-crates", "profile-2", {"theme": "warm"})
    assert store.load_user_settings(db, "demo-crates", "profile-2") == {"theme": "warm"}

    # Reject path traversal and symlinks
    traversal_zip = _make_zip({"../evil.py": "print(1)", "plugin.json": json.dumps(SAMPLE_MANIFEST)})
    with pytest.raises(installer.InstallError, match="path traversal"):
        installer.inspect_archive(traversal_zip)

    symlink_zip = _make_zip({"plugin.json": json.dumps(SAMPLE_MANIFEST), "main.py": SAMPLE_MAIN_PY}, symlink_name="link")
    with pytest.raises(installer.InstallError, match="symlink"):
        installer.inspect_archive(symlink_zip)

    # GitHub zipball with single top-level wrapper folder installs atomically & diffs capabilities
    v1_zip = _make_zip({
        "demo-crates-abc123/plugin.json": json.dumps(SAMPLE_MANIFEST),
        "demo-crates-abc123/main.py": SAMPLE_MAIN_PY,
    })
    inspected = installer.inspect_archive(v1_zip, db=db)
    assert inspected["already_installed"] is False
    assert "ui.section" in inspected["capability_diff"]["added"]

    installed = installer.install_from_archive(db, tmp_path / "installed", v1_zip, enable=True)
    assert installed["plugin"]["enabled"] is True

    v2_manifest = {**SAMPLE_MANIFEST, "version": "1.1.0", "capabilities": ["ui.section", "radio"]}
    v2_zip = _make_zip({
        "demo-crates-def456/plugin.json": json.dumps(v2_manifest),
        "demo-crates-def456/main.py": SAMPLE_MAIN_PY,
    })
    diff = installer.inspect_archive(v2_zip, db=db)["capability_diff"]
    assert diff["added"] == ["radio"]
    assert "search" in diff["removed"]


# ---------------------------------------------------------------------------
# 5.1 Subprocess Isolation, Filtered Env, Ephemeral Token, Strikes, Safe Mode
# ---------------------------------------------------------------------------

def test_subprocess_isolation_token_revocation_strikes_and_safe_mode(tmp_path, monkeypatch):
    db = _TempDB(tmp_path / "host.db")
    monkeypatch.setenv("SOULSYNC_TEST_SUPER_SECRET", "top-secret-value")
    zbytes = _make_zip({"plugin.json": json.dumps(SAMPLE_MANIFEST), "main.py": SAMPLE_MAIN_PY})
    installer.install_from_archive(db, tmp_path / "plugins", zbytes, enable=True)
    store.save_admin_settings(db, "demo-crates", {"tag": "late-night"})

    host = PluginHost(idle_timeout_seconds=60.0, call_timeout_seconds=10.0)
    try:
        # Filtered env hides host secrets; ephemeral user_token is present during call
        env_probe = host.invoke(db, "demo-crates", "env_probe", {})
        assert env_probe["has_secret"] is False
        assert env_probe["token_present"] is True

        # Verify ephemeral user_token was revoked in finally
        with db._get_connection() as conn:
            revoked_rows = conn.execute("SELECT revoked FROM plugin_ephemeral_tokens").fetchall()
        assert len(revoked_rows) == 1 and revoked_rows[0][0] == 1

        # UI section slot & DownloadSourcePlugin protocol conformance
        sections = slots.collect_ui_slot(db, "music.home", host=host)
        assert len(sections) == 1
        assert sections[0]["items"][0]["subtitle"] == "late-night"

        bridge = slots.PluginDownloadSourceBridge(db, "demo-crates", host=host)
        assert isinstance(bridge, DownloadSourcePlugin)
        assert bridge.is_configured() is True
        tracks, albums = asyncio.run(bridge.search("Aphex Twin"))
        assert len(tracks) == 1 and tracks[0].title == "Xtal"
        assert albums == []
        dl_id = asyncio.run(bridge.download(tracks[0].username, tracks[0].filename, tracks[0].size))
        assert dl_id == "dl-1"
        assert asyncio.run(bridge.get_download_status("dl-1")) is not None

        # Domain PluginError does NOT increment strikes
        with pytest.raises(PluginError, match="Artist not found"):
            host.invoke(db, "demo-crates", "domain_error", {})
        assert store.get_plugin(db, "demo-crates")["strikes"] == 0

        # 3 BrokenPlugin errors auto-disable the plugin
        for expected_strike in (1, 2, 3):
            with pytest.raises(BrokenPluginError):
                host.invoke(db, "demo-crates", "crash_bug", {})
            rec = store.get_plugin(db, "demo-crates")
            assert rec["strikes"] == expected_strike
        assert rec["broken"] is True
        assert rec["enabled"] is False

        # Safe Mode blocks all invocations
        store.set_plugin_enabled(db, "demo-crates", True)
        monkeypatch.setenv("SOULSYNC_SAFE_MODE", "true")
        with pytest.raises(SafeModeError):
            host.invoke(db, "demo-crates", "ui.section", {})
        monkeypatch.delenv("SOULSYNC_SAFE_MODE", raising=False)

        # Idle auto-kill reaps workers past idle_timeout_seconds
        host.invoke(db, "demo-crates", "ui.section", {})
        killed = host.sweep_idle(now_monotonic=time.monotonic() + 120.0)
        assert killed >= 1
    finally:
        host.stop_all()


# ---------------------------------------------------------------------------
# 5.2 Dual MCP Plugin-Dev Mode
# ---------------------------------------------------------------------------

def test_dual_mcp_plugin_dev_key_and_safety_guards(tmp_path):
    db = _TempDB(tmp_path / "mcp_dev.db")
    plugins_root = tmp_path / "plugins"
    host = PluginHost(idle_timeout_seconds=60.0, call_timeout_seconds=10.0)

    try:
        # 24h Plugin Developer Key mint / verify / expiry / revoke
        t0 = 1_700_000_000.0
        minted = plugin_dev.mint_dev_key(db, created_by="admin", now=t0)
        key = minted["key"]
        assert key.startswith("sk_pdev_")
        assert plugin_dev.verify_dev_key(db, key, now=t0 + 10) is True
        assert plugin_dev.verify_dev_key(db, key, now=t0 + 25 * 3600) is False

        tools = {
            t.name: t
            for t in plugin_dev.build_plugin_dev_tools(
                get_database=lambda: db,
                plugins_root_getter=lambda: plugins_root,
                host=host,
            )
        }
        assert set(tools) == {
            "plugin_docs", "list_plugins", "sample_data", "write_plugin", "test_plugin", "plugin_logs"
        }

        # write_plugin creates a disabled draft plugin
        written = tools["write_plugin"].handler(
            {
                "plugin_id": "demo-crates",
                "files": {
                    "plugin.json": json.dumps(SAMPLE_MANIFEST),
                    "main.py": SAMPLE_MAIN_PY,
                },
            },
            None,
        )
        assert written["plugin"]["enabled"] is False

        # test_plugin runs in staging and NEVER counts broken strikes
        ok_test = tools["test_plugin"].handler({"plugin_id": "demo-crates", "action": "ui.section"}, None)
        assert ok_test["ok"] is True and ok_test["staging"] is True

        crash_test = tools["test_plugin"].handler({"plugin_id": "demo-crates", "action": "crash_bug"}, None)
        assert crash_test["ok"] is False and crash_test["strikes_unchanged"] is True
        assert store.get_plugin(db, "demo-crates")["strikes"] == 0

        # write_plugin REFUSES to edit an enabled plugin
        store.set_plugin_enabled(db, "demo-crates", True)
        with pytest.raises(ValueError, match="Refusing to edit enabled plugin"):
            tools["write_plugin"].handler(
                {
                    "plugin_id": "demo-crates",
                    "files": {"plugin.json": json.dumps(SAMPLE_MANIFEST), "main.py": SAMPLE_MAIN_PY},
                },
                None,
            )

        assert plugin_dev.revoke_all_dev_keys(db) == 1
        assert plugin_dev.verify_dev_key(db, key, now=t0 + 10) is False
    finally:
        host.stop_all()
