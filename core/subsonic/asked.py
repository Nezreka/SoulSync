"""what a music app asked for, as the log may say it (#3161).

an app that sends its parameters as a form (feishin does) left nothing but
``POST /rest/getAlbum.view`` on a slow request's line. a list of what may be
named, not of what may not: some methods carry a password of their own
(createUser), and a new one would too.
"""

from __future__ import annotations

from typing import Any, List

_IDS = ("id", "albumId", "artistId", "songId", "playlistId", "songIdToAdd", "musicFolderId")
_REST = ("query", "artist", "album", "title", "genre", "type", "size", "count", "offset",
         "artistCount", "artistOffset", "albumCount", "albumOffset", "songCount", "songOffset",
         "fromYear", "toYear", "maxBitRate", "format", "timeOffset", "submission", "c")
_MOST_IDS = 3
_MOST_LETTERS = 80


def _said(value: Any) -> str:
    """one value on one line: no line breaks into the log, no end to it"""
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in str(value)).split())
    if len(text) > _MOST_LETTERS:
        text = text[:_MOST_LETTERS] + "..."
    return text.replace("&", "%26")


def for_log(path: str, values: Any) -> str:
    """``path`` with the parameters that say what it was about, wherever the
    app put them. the user name and what signs it in stay out"""
    parts: List[str] = []
    for name in _IDS + _REST:
        sent = [v for v in values.getlist(name) if v != ""]
        if not sent:
            continue
        more = f" (+{len(sent) - _MOST_IDS})" if len(sent) > _MOST_IDS else ""
        parts.append(f"{name}={','.join(_said(v) for v in sent[:_MOST_IDS])}{more}")
    return path + ("?" + "&".join(parts) if parts else "")
