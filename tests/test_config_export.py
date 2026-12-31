"""Config export/import bundle (Kazimir's migration "checkout" menu).

One JSON bundle for both sides. Secrets redacted by default; a redacted
bundle imported back never blanks existing credentials (the config_manager
guard skips the mask). Non-bundles are rejected.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.config_export import (
    BUNDLE_MARKER,
    apply_bundle,
    build_bundle,
    validate_bundle,
)

_ROOT = Path(__file__).resolve().parent.parent


class _CM:
    REDACTED_SENTINEL = "__redacted_unchanged__"

    def __init__(self):
        self.config_data = {
            "active_media_server": "plex",
            "spotify": {"client_id": "REALID", "client_secret": "SECRET"},
            "plex": {"base_url": "http://plex", "token": "PTOK"},
        }
        self.written = {}

    def get_full_config(self):
        import copy
        return copy.deepcopy(self.config_data)

    def redacted_config(self):
        import copy
        d = copy.deepcopy(self.config_data)
        d["spotify"]["client_id"] = self.REDACTED_SENTINEL
        d["spotify"]["client_secret"] = self.REDACTED_SENTINEL
        d["plex"]["token"] = self.REDACTED_SENTINEL
        return d

    def set(self, path, value):
        if value == self.REDACTED_SENTINEL:
            return                      # the real guard: never write a mask
        self.written[path] = value

    def apply_config_dict(self, incoming):
        n = 0

        def walk(node, pre):
            nonlocal n
            for k, v in (node or {}).items():
                p = f"{pre}.{k}" if pre else k
                if isinstance(v, dict) and v:
                    walk(v, p)
                else:
                    self.set(p, v)
                    n += 1
        walk(incoming, "")
        return n


class _VDB:
    def __init__(self):
        self.store = {"quality_profiles": '{"0":{}}', "organization": '{"x":1}',
                      "studio_network_links_seeded": "1"}

    def all_video_settings(self, exclude=frozenset()):
        return {k: (json.loads(v) if isinstance(v, str) else v)
                for k, v in self.store.items() if k not in exclude}

    def replace_video_settings(self, s):
        for k, v in s.items():
            self.store[k] = v if isinstance(v, str) else json.dumps(v)
        return len(s)


def test_redacted_export_masks_secrets():
    b = build_bundle(_CM(), _VDB(), include_secrets=False, exported_at="T")
    assert b[BUNDLE_MARKER] is True and b["includes_secrets"] is False
    assert b["music"]["spotify"]["client_id"] == "__redacted_unchanged__"
    assert b["music"]["plex"]["base_url"] == "http://plex"    # non-secret kept


def test_full_export_embeds_real_secrets():
    b = build_bundle(_CM(), _VDB(), include_secrets=True, exported_at="T")
    assert b["includes_secrets"] is True
    assert b["music"]["spotify"]["client_secret"] == "SECRET"


def test_export_excludes_internal_video_flags():
    b = build_bundle(_CM(), _VDB(), include_secrets=False, exported_at="T")
    assert "quality_profiles" in b["video"]
    assert "studio_network_links_seeded" not in b["video"]     # one-time flag dropped


def test_importing_a_redacted_bundle_never_blanks_secrets():
    b = build_bundle(_CM(), _VDB(), include_secrets=False, exported_at="T")
    target = _CM()
    summary = apply_bundle(target, _VDB(), b)
    assert summary["music_keys"] > 0
    # the redacted secret masks were skipped, real non-secrets applied
    assert "spotify.client_id" not in target.written
    assert target.written.get("plex.base_url") == "http://plex"


def test_full_bundle_imports_real_secrets():
    b = build_bundle(_CM(), _VDB(), include_secrets=True, exported_at="T")
    target = _CM()
    apply_bundle(target, _VDB(), b)
    assert target.written.get("spotify.client_secret") == "SECRET"


def test_video_settings_round_trip():
    b = build_bundle(_CM(), _VDB(), include_secrets=True, exported_at="T")
    vdb = _VDB()
    vdb.store = {}
    apply_bundle(_CM(), vdb, b)
    assert json.loads(vdb.store["quality_profiles"]) == {"0": {}}


@pytest.mark.parametrize("bad,reason_frag", [
    ("not a dict", "JSON object"),
    ({"random": "json"}, "isn't a SoulSync config export"),
    ({BUNDLE_MARKER: True, "bundle_version": 99, "music": {}, "video": {}}, "newer SoulSync"),
    ({BUNDLE_MARKER: True, "bundle_version": 1, "music": "x", "video": {}}, "missing its music"),
])
def test_validate_rejects_bad_bundles(bad, reason_frag):
    ok, reason = validate_bundle(bad)
    assert ok is False and reason_frag in reason


def test_apply_rejects_a_non_bundle():
    with pytest.raises(ValueError):
        apply_bundle(_CM(), _VDB(), {"random": "json"})


# ── wiring contracts ──────────────────────────────────────────────────────────

def test_credentials_export_is_gated_behind_login_mode():
    # SECURITY: plaintext-credential export is the only endpoint that leaks real
    # secrets, so it must refuse when login is off (where @admin_only trusts
    # every LAN request). Pin the guard so it can't silently regress.
    src = (_ROOT / "web_server.py").read_text(encoding="utf-8", errors="replace")
    export_fn = src.split("def export_config_bundle")[1].split("\ndef ")[0]
    assert "include_secrets and not _require_login_enabled()" in export_fn
    assert "403" in export_fn
    # both routes carry @admin_only right above their handler
    export_head = src.split("def export_config_bundle")[0]
    import_head = src.split("def import_config_bundle")[0]
    assert export_head.rstrip().endswith("@admin_only")
    assert import_head.rstrip().endswith("@admin_only")


def test_endpoints_and_ui_are_wired():
    src = (_ROOT / "web_server.py").read_text(encoding="utf-8", errors="replace")
    assert "'/api/config/export'" in src and "'/api/config/import'" in src
    assert "from core.config_export import build_bundle" in src
    js = (_ROOT / "webui" / "static" / "config-migration.js").read_text(encoding="utf-8", errors="replace")
    html = (_ROOT / "webui" / "index.html").read_text(encoding="utf-8", errors="replace")
    assert "openConfigExportModal" in js
    # The modal itself is still the vanilla IIFE (it covers BOTH sides), but the
    # button that opens it is in React: with the backups, in Settings > System.
    launcher = (
        _ROOT / "webui" / "src" / "features" / "settings" / "tabs" / "system" / "backups-view.tsx"
    ).read_text(encoding="utf-8", errors="replace")
    assert "openConfigExportModal" in launcher, (
        "nothing opens the config export modal any more"
    )
    assert "config-migration.js" in html
    # copy + save + credentials toggle + import all present
    assert "cfgx-copy" in js and "cfgx-save" in js and "cfgx-secrets" in js and "/api/config/import" in js


def test_a_file_to_share_has_nobodys_keys_in_it():
    """only what the config keeps encrypted was masked: the video side's plex
    token and metadata keys, and the spotify sign in, went out as they are"""
    from core.settings import ConfigManager
    cm = object.__new__(ConfigManager)
    cm.config_data = {
        "spotify": {"client_id": "REAL", "token_info": {"access_token": "REAL", "refresh_token": "REAL"}},
        "concerts": {"ticketmaster_api_key": "REAL", "enabled": True},
        "api_keys": [{"key_hash": "REAL", "label": "phone"}],
        "acoustid": {"link": {"url": "https://acoustid.org/link?token=REALREALREAL"}},
        "library": {"music_paths": ["/music"]},
        "player": {"modes": [{"key": "best", "on": True}]},
    }
    vdb = _VDB()
    vdb.store = {"video_plex_token": '"REAL"', "tmdb_api_key": '"REAL"', "video_plex_url": '"http://plex:32400"',
                 "seerr": '{"url": "http://seerr", "api_key": "REAL"}',
                 "notify_connections": '[{"type": "ntfy", "topic": "x", "token": "REAL"}]',
                 "quality_profile": '{"tiers": [{"key": "remux", "on": true}]}'}
    b = build_bundle(cm, vdb, include_secrets=False, exported_at="T")
    assert "REAL" not in json.dumps(b)
    assert b["music"]["spotify"] == {"client_id": cm.REDACTED_SENTINEL, "token_info": cm.REDACTED_SENTINEL}
    assert b["music"]["concerts"] == {"enabled": True} and b["music"]["library"] == {"music_paths": ["/music"]}
    assert b["music"]["player"]["modes"] == [{"key": "best", "on": True}]
    assert b["video"] == {"video_plex_url": "http://plex:32400",
                          "quality_profile": {"tiers": [{"key": "remux", "on": True}]}}
    # and with the keys everything is in it
    whole = json.dumps(build_bundle(cm, vdb, include_secrets=True, exported_at="T"))
    assert whole.count('"REAL') == 9 and "token=REAL" in whole


def test_an_import_doesnt_touch_the_keys_that_stayed_out():
    b = build_bundle(_CM(), _VDB(), include_secrets=False, exported_at="T")
    vdb = _VDB()
    vdb.store["tmdb_api_key"] = '"MINE"'
    apply_bundle(_CM(), vdb, b)
    assert vdb.store["tmdb_api_key"] == '"MINE"'
