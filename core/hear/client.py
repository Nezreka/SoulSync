"""talking to the paired MetaSync node about Hear.

every call goes to the local node, with the node's local key, exactly
like the playlist catalog client (core/player/playlist_catalog.py):
SoulSync never talks to a pool or another node itself. the transport
is that module's ``_call`` — Bearer local key, never raises, answers
``(ok, dict)`` — reused rather than copied, so the two clients can
never drift apart in how they reach the node.

the node side of this surface is MetaSync's /local/hear/* (ingest,
remove, status, config, identify). a node from before Hear has none of
those addresses and answers 400/404 with a page, which ``_call`` reads
as ``no_catalog``; callers here say that as ``no_hear``.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any, Dict, Optional, Tuple

from core.hear.fpv1 import FORMAT_VERSION
from core.player.playlist_catalog import NOT_CONFIGURED, _call

# the catalog client's code for "that node has no such surface"
NO_HEAR = "no_hear"

# a network ask waits out the node's relay window (4 s) plus the time
# witnesses need to answer and be counted; the catalog transport's
# flat 10 s default would cut legitimate answers off mid-window
NETWORK_IDENTIFY_TIMEOUT_S = 35.0

__all__ = ["FORMAT_VERSION", "NOT_CONFIGURED", "NO_HEAR", "blob_digest_hex",
           "configured", "identify", "ingest", "node_config", "node_status", "remove"]


def configured(config: Any) -> bool:
    from core.player.playlist_catalog import configured as _configured
    return _configured(config)


def blob_digest_hex(blob: bytes) -> str:
    """the sha256 of the blob bytes, the digest the node checks ingest by"""
    return hashlib.sha256(blob).hexdigest()


def _hear_call(config: Any, method: str, path: str, **kw: Any) -> Tuple[bool, Dict[str, Any]]:
    ok, answer = _call(config, method, path, **kw)
    if not ok and answer.get("error") == "no_catalog":
        return False, {"error": NO_HEAR}
    return ok, answer


def ingest(config: Any, *, track_id: int, recording_mbid: Optional[str], title: str,
           artist: str, album: Optional[str], duration_s: float,
           blob: bytes) -> Tuple[bool, Dict[str, Any]]:
    """hand one track's finished fingerprint blob to the node.

    the digest is required by the node (it 400s without one): it is the
    witness identity the merge counts by, and how the node knows the
    blob it stored is the blob that was sent."""
    payload = {
        "track_id": int(track_id),
        "recording_mbid": recording_mbid or None,
        "title": title,
        "artist": artist,
        "album": album or None,
        "duration_s": float(duration_s or 0),
        "format_version": FORMAT_VERSION,
        "blob_b64": base64.b64encode(blob).decode("ascii"),
        "blob_digest": blob_digest_hex(blob),
    }
    return _hear_call(config, "POST", "/local/hear/ingest", json=payload)


def remove(config: Any, *, track_id: int) -> Tuple[bool, Dict[str, Any]]:
    return _hear_call(config, "POST", "/local/hear/remove",
                      json={"track_id": int(track_id), "format_version": FORMAT_VERSION})


def node_status(config: Any) -> Tuple[bool, Dict[str, Any]]:
    """{tracks, landmarks, bytes_used, data_dir, answering_enabled}"""
    return _hear_call(config, "GET", "/local/hear/status")


def node_config(config: Any, *, answering_enabled: Optional[bool] = None) -> Tuple[bool, Dict[str, Any]]:
    body: Dict[str, Any] = {}
    if answering_enabled is not None:
        body["answering_enabled"] = bool(answering_enabled)
    return _hear_call(config, "POST", "/local/hear/config", json=body)


def identify(config: Any, *, blob: bytes, duration_s: float,
             network: bool) -> Tuple[bool, Dict[str, Any]]:
    """ask the node what this query blob is.

    the blob goes whole: a full 12 second query at fp v1 density is
    about 700 landmarks, well inside the node's relay budget, and the
    node handles its own side of the ask from there."""
    payload = {
        "landmarks_b64": base64.b64encode(blob).decode("ascii"),
        "format_version": FORMAT_VERSION,
        "duration_s": float(duration_s or 0),
        "network": bool(network),
    }
    return _hear_call(config, "POST", "/local/hear/identify", json=payload,
                      timeout=NETWORK_IDENTIFY_TIMEOUT_S if network else 10.0)
