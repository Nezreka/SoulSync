"""hand an album or a song to musicbrainz picard, the tagger.

picard listens on its own computer ("browser integration", port 8000). when
that isn't the server's computer, musicbrainz's own page with ``tport`` does
the same from the browser.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Sequence

import requests

from utils.logging_config import get_logger

logger = get_logger("integrations.picard")

WEB = "https://musicbrainz.org"
DEFAULT_PICARD_HOST = "127.0.0.1"
DEFAULT_PICARD_PORT = 8000
MAX_TRACKS_PER_CALL = 20

_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
_SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9._-]{1,253}$")


def _configured_picard() -> tuple[str, int]:
    host = DEFAULT_PICARD_HOST
    port = DEFAULT_PICARD_PORT
    try:
        from core.settings import config_manager
        raw_host = str(config_manager.get("picard.host", DEFAULT_PICARD_HOST) or "").strip()
        if raw_host and _SAFE_HOST_RE.fullmatch(raw_host):
            host = raw_host
        raw_port = int(config_manager.get("picard.port", DEFAULT_PICARD_PORT) or DEFAULT_PICARD_PORT)
        if 1 <= raw_port <= 65535:
            port = raw_port
    except Exception as exc:  # noqa: BLE001
        logger.debug("Using default Picard config: %s", exc)
    return host, port


def open_in_picard(*, release_mbid: str = "", recording_mbids: Sequence[str] = (), host: str = "",
                   port: int = 0, timeout: float = 2.5) -> Dict[str, Any]:
    """send an album or up to 20 songs to picard. ``links`` open the same
    things on musicbrainz with its green tagger button: that reaches the picard
    on the computer you're sitting at when the server has none"""
    cfg_host, cfg_port = _configured_picard()
    host = host.strip() if host and _SAFE_HOST_RE.fullmatch(host.strip()) else cfg_host
    port = int(port) if 1 <= int(port or 0) <= 65535 else cfg_port
    release = release_mbid if _MBID_RE.fullmatch(str(release_mbid or "")) else ""
    songs = [r for r in recording_mbids or () if _MBID_RE.fullmatch(str(r or ""))][:MAX_TRACKS_PER_CALL]
    links = ([f"{WEB}/release/{release}?tport={port}"] if release else []) + [
        f"{WEB}/recording/{r}?tport={port}" for r in songs]
    out = {"opened": False, "count": 0, "port": port, "links": links}
    if not links:
        return {**out, "error": "no_id"}
    asked = ([("openalbum", release)] if release else []) + [("opennat", r) for r in songs]
    try:
        for what, ident in asked:
            answer = requests.get(f"http://{host}:{port}/{what}", params={"id": ident}, timeout=timeout)
            out["count"] += 1 if answer.status_code < 400 else 0
    except requests.RequestException as exc:
        logger.debug("picard isn't reachable at %s:%s: %s", host, port, exc)
    return {**out, "opened": out["count"] == len(asked)}
