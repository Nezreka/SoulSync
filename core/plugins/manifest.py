"""Strict plugin manifest schema, capability declarations, and host feature gating."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?$")

ALL_CAPABILITIES: FrozenSet[str] = frozenset({
    "ui.page",
    "ui.sidebar",
    "ui.section",
    "ui.album_group",
    "search",
    "action",
    "download_source",
    "playlist_importer",
    "radio",
    "events",
    "schedule",
})

ALL_TOKEN_SCOPES: FrozenSet[str] = frozenset({
    "library:read",
    "playlists:read",
    "playlists:write",
    "wishlist:write",
    "playback:read",
})

ALLOWED_SETTING_TYPES: FrozenSet[str] = frozenset({"string", "number", "boolean", "secret", "select"})


class ManifestError(ValueError):
    """Raised when plugin.json fails strict schema validation."""


@dataclass(frozen=True)
class PluginManifest:
    id: str
    name: str
    version: str
    entry: str
    description: str = ""
    author: str = ""
    homepage: str = ""
    capabilities: Tuple[str, ...] = ()
    required_features: Tuple[str, ...] = ()
    permissions: Tuple[str, ...] = ()
    slots: Tuple[str, ...] = ()
    settings_schema: Tuple[Dict[str, Any], ...] = ()
    user_settings_schema: Tuple[Dict[str, Any], ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "entry": self.entry,
            "description": self.description,
            "author": self.author,
            "homepage": self.homepage,
            "capabilities": list(self.capabilities),
            "required_features": list(self.required_features),
            "permissions": list(self.permissions),
            "slots": list(self.slots),
            "settings_schema": list(self.settings_schema),
            "user_settings_schema": list(self.user_settings_schema),
        }


def _validate_settings_schema(raw: Any, field_name: str) -> Tuple[Dict[str, Any], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ManifestError(f"{field_name} must be a list")
    cleaned: List[Dict[str, Any]] = []
    seen_keys = set()
    for idx, item in enumerate(raw[:64]):
        if not isinstance(item, Mapping):
            raise ManifestError(f"{field_name}[{idx}] must be an object")
        key = str(item.get("key") or "").strip()
        stype = str(item.get("type") or "string").strip().lower()
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", key):
            raise ManifestError(f"{field_name}[{idx}].key is invalid: {key!r}")
        if key in seen_keys:
            raise ManifestError(f"Duplicate key {key!r} in {field_name}")
        if stype not in ALLOWED_SETTING_TYPES:
            raise ManifestError(f"{field_name}[{idx}].type must be one of {sorted(ALLOWED_SETTING_TYPES)}")
        seen_keys.add(key)
        cleaned.append({
            "key": key,
            "type": stype,
            "label": str(item.get("label") or key)[:120],
            "required": bool(item.get("required", False)),
            "default": item.get("default"),
        })
    return tuple(cleaned)


def validate_manifest(
    payload: Any,
    *,
    host_features: Optional[Iterable[str]] = None,
) -> PluginManifest:
    """Validate a raw plugin.json dict and optionally gate against host features."""
    if not isinstance(payload, Mapping):
        raise ManifestError("plugin.json must be a JSON object")

    plugin_id = str(payload.get("id") or "").strip()
    if not PLUGIN_ID_RE.fullmatch(plugin_id):
        raise ManifestError(
            "Plugin 'id' must match ^[a-z0-9][a-z0-9_-]{1,47}$"
        )

    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ManifestError("Plugin 'name' must be 1..80 characters")

    version = str(payload.get("version") or "").strip()
    if not SEMVER_RE.fullmatch(version):
        raise ManifestError(f"Plugin 'version' must be valid semver, got {version!r}")

    entry = str(payload.get("entry") or "main.py").strip().replace("\\", "/")
    if (
        not entry.endswith(".py")
        or entry.startswith("/")
        or ".." in entry.split("/")
        or len(entry) > 120
    ):
        raise ManifestError(f"Plugin 'entry' must be a safe relative .py path, got {entry!r}")

    raw_caps = payload.get("capabilities")
    if not isinstance(raw_caps, list) or not raw_caps:
        raise ManifestError("Plugin must declare at least one capability")
    caps: List[str] = []
    for cap in raw_caps:
        c = str(cap).strip()
        if c not in ALL_CAPABILITIES:
            raise ManifestError(f"Unknown plugin capability: {c!r}")
        if c not in caps:
            caps.append(c)

    raw_perms = payload.get("permissions") or []
    if not isinstance(raw_perms, list):
        raise ManifestError("Plugin 'permissions' must be a list")
    perms: List[str] = []
    for perm in raw_perms:
        p = str(perm).strip()
        if p not in ALL_TOKEN_SCOPES:
            raise ManifestError(f"Unknown plugin permission scope: {p!r}")
        if p not in perms:
            perms.append(p)

    raw_req = payload.get("required_features") or []
    if not isinstance(raw_req, list):
        raise ManifestError("Plugin 'required_features' must be a list")
    req_features = tuple(str(f).strip() for f in raw_req if str(f).strip())
    if host_features is not None:
        supported = set(host_features)
        missing = [f for f in req_features if f not in supported]
        if missing:
            raise ManifestError(f"Host missing required features: {', '.join(missing)}")

    raw_slots = payload.get("slots") or []
    if not isinstance(raw_slots, list):
        raise ManifestError("Plugin 'slots' must be a list")
    slots = tuple(str(s).strip() for s in raw_slots if str(s).strip())[:32]

    settings_schema = _validate_settings_schema(payload.get("settings_schema"), "settings_schema")
    user_settings_schema = _validate_settings_schema(payload.get("user_settings_schema"), "user_settings_schema")

    return PluginManifest(
        id=plugin_id,
        name=name,
        version=version,
        entry=entry,
        description=str(payload.get("description") or "").strip()[:500],
        author=str(payload.get("author") or "").strip()[:120],
        homepage=str(payload.get("homepage") or "").strip()[:300],
        capabilities=tuple(caps),
        required_features=req_features,
        permissions=tuple(perms),
        slots=slots,
        settings_schema=settings_schema,
        user_settings_schema=user_settings_schema,
        raw=dict(payload),
    )


def load_manifest_file(
    plugin_dir: Path | str,
    *,
    host_features: Optional[Iterable[str]] = None,
) -> PluginManifest:
    manifest_path = Path(plugin_dir) / "plugin.json"
    if not manifest_path.is_file():
        raise ManifestError(f"Missing plugin.json in {plugin_dir}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ManifestError(f"Invalid JSON in plugin.json: {exc}") from exc
    return validate_manifest(data, host_features=host_features)
