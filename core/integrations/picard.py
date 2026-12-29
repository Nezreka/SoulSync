"""MusicBrainz Picard live Browser Integration handoff.

Sends albums (``/openalbum?id=<release_mbid>``) or individual tracks
(``/opennat?id=<recording_mbid>``, up to 20 at once) straight into a running
Picard instance. When Picard is not reachable from the server (e.g., SoulSync
runs on a NAS while Picard runs on the user's desktop), returns direct
``musicbrainz.org/...?tport=<port>`` fallback links so clicking MusicBrainz's
green Tagger button opens them in desktop Picard.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

import requests

from core.outage import call as outage_call
from utils.logging_config import get_logger

logger = get_logger("integrations.picard")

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


def resolve_first_official_release(release_group_mbid: str, *, timeout: int = 8) -> str:
    """Resolve a release-group MBID to its earliest official MusicBrainz release MBID."""
    rg = str(release_group_mbid or "").strip().lower()
    if not _MBID_RE.fullmatch(rg):
        return ""
    try:
        resp = outage_call(
            "musicbrainz",
            requests.get,
            f"https://musicbrainz.org/ws/2/release-group/{rg}",
            params={"inc": "releases", "fmt": "json"},
            headers={"Accept": "application/json", "User-Agent": "SoulSync/3.7"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return ""
        releases = (resp.json() or {}).get("releases") or []
        official = [r for r in releases if str(r.get("status") or "").lower() == "official"]
        pool = official or releases
        pool.sort(key=lambda r: str(r.get("date") or "9999-99-99"))
        for rel in pool:
            rid = str(rel.get("id") or "").strip().lower()
            if _MBID_RE.fullmatch(rid):
                return rid
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not resolve release group %s for Picard: %s", rg, exc)
    return ""


def _fallback_links(
    *,
    release_mbid: str = "",
    release_group_mbid: str = "",
    recording_mbids: Sequence[str] = (),
    port: int = DEFAULT_PICARD_PORT,
) -> List[Dict[str, str]]:
    links: List[Dict[str, str]] = []
    if release_mbid:
        links.append({
            "kind": "release",
            "id": release_mbid,
            "label": "Open release on MusicBrainz (Tagger)",
            "url": f"https://musicbrainz.org/release/{release_mbid}?tport={port}",
        })
    elif release_group_mbid:
        links.append({
            "kind": "release_group",
            "id": release_group_mbid,
            "label": "Open release group on MusicBrainz",
            "url": f"https://musicbrainz.org/release-group/{release_group_mbid}",
        })
    for rec in recording_mbids[:MAX_TRACKS_PER_CALL]:
        links.append({
            "kind": "recording",
            "id": rec,
            "label": f"Open recording {rec[:8]} on MusicBrainz (Tagger)",
            "url": f"https://musicbrainz.org/recording/{rec}?tport={port}",
        })
    return links


def open_in_picard(
    *,
    release_mbid: str = "",
    release_group_mbid: str = "",
    recording_mbids: Sequence[str] = (),
    host: str = "",
    port: int = 0,
    timeout: float = 2.5,
) -> Dict[str, Any]:
    """Send an album or up to 20 tracks to MusicBrainz Picard Browser Integration.

    Always includes ``fallback_links`` with ``?tport=<port>`` so remote clients
    can still hand items to a desktop Picard instance if the server cannot reach
    Picard directly.
    """
    cfg_host, cfg_port = _configured_picard()
    target_host = host.strip() if host and _SAFE_HOST_RE.fullmatch(host.strip()) else cfg_host
    target_port = int(port) if 1 <= int(port or 0) <= 65535 else cfg_port

    rel = str(release_mbid or "").strip().lower()
    rg = str(release_group_mbid or "").strip().lower()
    if rel and not _MBID_RE.fullmatch(rel):
        rel = ""
    if rg and not _MBID_RE.fullmatch(rg):
        rg = ""
    recs = [
        str(r or "").strip().lower()
        for r in (recording_mbids or ())
        if _MBID_RE.fullmatch(str(r or "").strip())
    ][:MAX_TRACKS_PER_CALL]

    if not rel and rg:
        rel = resolve_first_official_release(rg)

    fallbacks = _fallback_links(
        release_mbid=rel,
        release_group_mbid=rg,
        recording_mbids=recs,
        port=target_port,
    )
    if not rel and not recs:
        return {
            "opened": False,
            "count": 0,
            "origin": f"http://{target_host}:{target_port}",
            "fallback_links": fallbacks,
            "error": "No valid MusicBrainz release or recording ID available",
        }

    origin = f"http://{target_host}:{target_port}"
    opened_count = 0
    last_error = ""
    try:
        if rel:
            resp = requests.get(
                f"{origin}/openalbum",
                params={"id": rel},
                timeout=timeout,
            )
            if resp.status_code < 400:
                opened_count += 1
            else:
                last_error = f"Picard returned HTTP {resp.status_code}"
        for rec in recs:
            resp = requests.get(
                f"{origin}/opennat",
                params={"id": rec},
                timeout=timeout,
            )
            if resp.status_code < 400:
                opened_count += 1
            else:
                last_error = f"Picard returned HTTP {resp.status_code}"
    except requests.RequestException as exc:
        last_error = str(exc)

    return {
        "opened": opened_count > 0,
        "count": opened_count,
        "origin": origin,
        "fallback_links": fallbacks,
        "error": None if opened_count > 0 else (last_error or "Picard is not reachable"),
    }
