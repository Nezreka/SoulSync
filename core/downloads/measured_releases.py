"""What a release turned out to be, remembered for the next song of it (#3175).

A Usenet post or a torrent is usually a whole album, and its title often says
nothing about the quality. An automatic upgrade may try such a copy: the import
measures it. Without a memory the next song of that album tried it again, and so
did a repost of it, a whole album each time for a file that was no better.

Kept is what was measured, not a verdict: the same release can be an upgrade for
a song whose file is worse.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("downloads.measured_releases")

SERVICES = frozenset({"usenet", "torrent"})
KEEP_DAYS = 90
#: a post of the same name counts as the same one up to this much bigger. a
#: 24-bit rip is half as big again as the CD's, so that one is still tried
SAME_SIZE = 1.3


def _size(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def release_name(username: Any, filename: Any) -> Optional[Tuple[str, str]]:
    """(service, name) of a release, from what a download of it carries
    (``token||Release Title``). None for anything that isn't a release."""
    service = str(username or "").strip().lower()
    _token, mark, title = str(filename or "").partition("||")
    name = " ".join(re.findall(r"\w+", title.casefold().replace("_", " "))) if mark else ""
    return (service, name) if service in SERVICES and name else None


def _stamp(days_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


def remember(database: Any, username: Any, filename: Any, size: Any, quality: Any) -> bool:
    """Keep what a downloaded release measured. Never in the way of an import."""
    of = release_name(username, filename)
    if of is None or not isinstance(quality, dict) or not quality.get("format"):
        return False
    try:
        conn = database._get_connection()
        try:
            conn.execute(
                "INSERT INTO measured_releases (service, name, size_bytes, quality_json, measured_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(service, name, size_bytes) DO UPDATE SET "
                "quality_json = excluded.quality_json, measured_at = excluded.measured_at",
                (*of, _size(size), json.dumps(quality, sort_keys=True), _stamp()))
            conn.execute("DELETE FROM measured_releases WHERE measured_at < ?", (_stamp(KEEP_DAYS),))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as exc:  # noqa: BLE001 - only a note for later
        logger.debug("could not note what a release measured: %s", exc)
        return False


def measured(database: Any, username: Any, filename: Any, size: Any = 0) -> Any:
    """The AudioQuality this release had when it was fetched before, or None."""
    of = release_name(username, filename)
    if of is None:
        return None
    try:
        conn = database._get_connection()
        try:
            rows = conn.execute(
                "SELECT size_bytes, quality_json FROM measured_releases "
                "WHERE service = ? AND name = ? AND measured_at >= ?", (*of, _stamp(KEEP_DAYS))).fetchall()
        finally:
            conn.close()
        now = _size(size)
        same = [r for r in rows if not now or not r[0] or now <= r[0] * SAME_SIZE]
        if not same:
            return None
        from core.quality.model import AudioQuality
        said = json.loads(min(same, key=lambda r: abs(r[0] - now))[1])
        return AudioQuality(format=str(said["format"]), bitrate=said.get("bitrate"),
                            sample_rate=said.get("sample_rate"), bit_depth=said.get("bit_depth"))
    except Exception as exc:  # noqa: BLE001 - not knowing is no reason to refuse
        logger.debug("could not look up what a release measured: %s", exc)
        return None


__all__ = ["KEEP_DAYS", "SAME_SIZE", "SERVICES", "measured", "release_name", "remember"]
