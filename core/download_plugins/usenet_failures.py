"""Usenet releases that came down broken.

Too many articles gone, a repair that can't work, a password: that release will
fail again tomorrow, so it's kept in the list of failed downloads and albums and
songs pass it over. A full disk or a file that couldn't be moved is the client's
own trouble and says nothing about the release.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from core.download_plugins.release_identity import release_evidence
from core.download_plugins.torrent import _parse_release_title
from core.downloads import failed_blocklist
from utils.logging_config import get_logger

logger = get_logger("download_plugins.usenet_failures")

# nzbget says it in a word (FAILURE/MOVE, DELETED/MANUAL), sabnzbd in a sentence
_NOT_THE_RELEASE = re.compile(
    r"disk|space|fetch|\bmov(?:e|ing)\b|folder|path|permission|write error|script"
    r"|manual|dupe|duplicate|\bcopy\b|abort\w* by", re.I)


def is_the_releases_fault(error: Any) -> bool:
    return not _NOT_THE_RELEASE.search(str(error or ""))


def names_of(release: Any) -> Dict[str, Any]:
    """The names a song's candidate of this release has too, so both pass it over."""
    title = str(release_evidence(release).title or "")
    artist, name = _parse_release_title(title)
    return {"service": "usenet", "artist": artist or "Unknown Artist",
            "title": name or title, "size": getattr(release, "size", 0) or 0}


def _database():
    from database.music_database import get_database
    return get_database()


def remember_broken(release: Any, reason: Any) -> None:
    try:
        failed_blocklist.record(_database(), **names_of(release), reason=str(reason or ""))
    except Exception as exc:  # noqa: BLE001 - a list that can't be written is no reason to fail
        logger.debug("couldn't note a broken release: %s", exc)


def is_known_broken(release: Any) -> bool:
    try:
        return failed_blocklist.is_blocked(_database(), **names_of(release))
    except Exception as exc:  # noqa: BLE001
        logger.debug("couldn't look up a release: %s", exc)
        return False
