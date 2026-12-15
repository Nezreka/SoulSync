"""P5 Client capability matrix and terminal handshake (docs/design-games.md §10).

Under Boulder's settled server-hosted play model:
- Desktop web, Android phone, and Android TV are full play + watch + manage
  terminals (WebRTC low-latency stream + unreliable DataChannel input + rumble).
- Roku is **watch + manage only** (buffered LL-HLS spectating + library/wishlist
  management; play is permanently excluded because BrightScript/SceneGraph
  cannot host cores, decode WebRTC low-latency, or pair gamepads).
"""

from __future__ import annotations

from typing import Any

CLIENT_CAPABILITIES: dict[str, dict[str, Any]] = {
    "desktop": {
        "client_kind": "desktop",
        "label": "Desktop Player (Web)",
        "play": True,
        "watch": True,
        "manage": True,
        "play_transport": "webrtc",
        "watch_transport": "ll-hls",
        "input_methods": ["gamepad_api", "keyboard"],
        "haptics": "vibrationActuator",
        "tv_game_mode_hint": False,
        "exclusion_reason": None,
    },
    "android_phone": {
        "client_kind": "android_phone",
        "label": "Android Phone",
        "play": True,
        "watch": True,
        "manage": True,
        "play_transport": "webrtc",
        "watch_transport": "ll-hls",
        "input_methods": ["native_controller", "touch_overlay"],
        "haptics": "android_vibrator",
        "tv_game_mode_hint": False,
        "exclusion_reason": None,
    },
    "android_tv": {
        "client_kind": "android_tv",
        "label": "Android TV",
        "play": True,
        "watch": True,
        "manage": True,
        "play_transport": "webrtc",
        "watch_transport": "ll-hls",
        "input_methods": ["native_controller"],
        "haptics": "android_vibrator",
        "tv_game_mode_hint": True,
        "tv_game_mode_note": "Enable Game Mode on your TV to minimize display scanout latency.",
        "exclusion_reason": None,
    },
    "roku": {
        "client_kind": "roku",
        "label": "Roku",
        "play": False,
        "watch": True,
        "manage": True,
        "play_transport": None,
        "watch_transport": "hls",
        "input_methods": [],
        "haptics": None,
        "tv_game_mode_hint": False,
        "exclusion_reason": (
            "Roku is watch and manage only: BrightScript/SceneGraph cannot host emulator "
            "cores or low-latency WebRTC, and Roku channels cannot pair game controllers."
        ),
    },
}


class ClientCapabilityError(PermissionError):
    """Raised when a client requests an action excluded for its platform (e.g. Roku play)."""


def normalize_client_kind(raw: str | None) -> str:
    cleaned = str(raw or "desktop").strip().lower().replace("-", "_").replace(" ", "_")
    if cleaned in ("web", "browser"):
        return "desktop"
    if cleaned == "android":
        return "android_phone"
    if cleaned in CLIENT_CAPABILITIES:
        return cleaned
    return "desktop"


def capabilities_for(client_kind: str | None) -> dict[str, Any]:
    return dict(CLIENT_CAPABILITIES[normalize_client_kind(client_kind)])


def all_client_capabilities() -> list[dict[str, Any]]:
    return [dict(v) for v in CLIENT_CAPABILITIES.values()]


def require_play_capable(client_kind: str | None) -> str:
    kind = normalize_client_kind(client_kind)
    caps = CLIENT_CAPABILITIES[kind]
    if not caps["play"]:
        raise ClientCapabilityError(caps["exclusion_reason"] or f"Play is not supported on {kind}")
    return kind
