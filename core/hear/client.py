"""asking the MetaSync next to this server about Hear.

the same call the playlist catalog makes (core/player/playlist_catalog.py):
with the local key, never raising, ``(ok, answer)``. SoulSync never talks to
another node itself.

a MetaSync from before Hear has none of these addresses; that's ``no_hear``
here. a song's id goes as text: a number is refused.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Dict, Optional, Tuple

from core.hear.fpv1 import FORMAT_VERSION
from core.player.playlist_catalog import NOT_CONFIGURED, _call

NO_HEAR = "no_hear"
ASK_TIMEOUT = (3.0, 35.0)       # the others get their time, then MetaSync counts what they said
INGEST_TIMEOUT = (3.0, 45.0)    # it writes 14,000 landmarks, and tidies its store now and then

__all__ = ["FORMAT_VERSION", "NOT_CONFIGURED", "NO_HEAR", "blob_digest_hex",
           "configured", "identify", "ingest", "node_config", "node_status", "remove", "said_no"]


def configured(config: Any) -> bool:
    from core.player.playlist_catalog import configured as _configured
    return _configured(config)


def blob_digest_hex(blob: bytes) -> str:
    """the sha256 of the blob bytes, the digest the node checks ingest by"""
    return hashlib.sha256(blob).hexdigest()


def said_no(answer: Any) -> str:
    """why the node didn't, in a word for the log"""
    return str((answer or {}).get("error") or "refused")[:200] if isinstance(answer, dict) else "refused"


def _hear_call(config: Any, method: str, path: str, **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    ok, answer = _call(config, method, path, **kw)
    if not ok and answer.get("error") == "no_catalog":
        return False, {"error": NO_HEAR}
    return ok, answer


def ingest(config: Any, *, track_id: int, recording_mbid: Optional[str], title: str,
           artist: str, album: Optional[str], duration_s: float,
           blob: bytes) -> Tuple[bool, Dict[str, Any]]:
    """one song's fingerprint. the node wants the digest too: it's how it knows
    it kept what was sent"""
    payload = {
        "track_id": str(int(track_id)),
        "recording_mbid": recording_mbid or None,
        "title": title,
        "artist": artist,
        "album": album or None,
        "duration_s": float(duration_s or 0),
        "format_version": FORMAT_VERSION,
        "blob_b64": base64.b64encode(blob).decode("ascii"),
        "blob_digest": blob_digest_hex(blob),
    }
    return _hear_call(config, "POST", "/local/hear/ingest", json=payload, timeout=INGEST_TIMEOUT)


def remove(config: Any, *, track_id: int) -> Tuple[bool, Dict[str, Any]]:
    return _hear_call(config, "POST", "/local/hear/remove",
                      json={"track_id": str(int(track_id)), "format_version": FORMAT_VERSION})


def node_status(config: Any, **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    """{tracks, landmarks, bytes_used, data_dir, answering_enabled}"""
    return _hear_call(config, "GET", "/local/hear/status", **kw)


def node_config(config: Any, *, answering_enabled: Optional[bool] = None) -> Tuple[bool, Dict[str, Any]]:
    body: Dict[str, Any] = {}
    if answering_enabled is not None:
        body["answering_enabled"] = bool(answering_enabled)
    return _hear_call(config, "POST", "/local/hear/config", json=body)


def identify(config: Any, *, blob: bytes, duration_s: float,
             network: bool) -> Tuple[bool, Dict[str, Any]]:
    """what is this? ``network``: may it ask the others too. that takes them a
    few seconds, so it waits longer"""
    payload = {
        "landmarks_b64": base64.b64encode(blob).decode("ascii"),
        "format_version": FORMAT_VERSION,
        "duration_s": float(duration_s or 0),
        "network": bool(network),
    }
    return _hear_call(config, "POST", "/local/hear/identify", json=payload,
                      **({"timeout": ASK_TIMEOUT} if network else {}))
