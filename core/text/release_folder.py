"""Is this name an album's folder, not an artist? (#2930)

SoulSync, Lidarr and most rippers name an album's folder "[1984] Forever
Young". Read as an artist it became one in the library, was enriched with a
stranger's biography, and was written into every file as its album artist,
where the next scan (and Plex) read it back. No artist is called a year in
brackets and then a title, so such a name is never taken for one.
"""

from __future__ import annotations

import re
from typing import Any

_YEAR = r"(?:19|20)\d{2}"
#: "[1984] Forever Young", "(1984) Forever Young"
_BRACKETED = re.compile(rf"^\s*[\[(]\s*{_YEAR}\s*[\])]\s*[-–—_.]*\s*\S")
#: "1984 - Forever Young": an album's folder, but not proof about a stored name
_DASHED = re.compile(rf"^\s*{_YEAR}\s*[-–—_.]+\s+\S")


def names_a_release(name: Any) -> bool:
    """a stored or tagged artist name that is really an album folder's"""
    return bool(_BRACKETED.match(str(name or "")))


def is_release_folder(folder: Any) -> bool:
    """a folder that says which album it holds, so not whose it is"""
    text = str(folder or "")
    return bool(_BRACKETED.match(text) or _DASHED.match(text))


def artist_among(*names: Any) -> str:
    """the first of ``names`` that can be an artist: what a file's tags or a
    server say, best first. '' when none can"""
    for name in names:
        text = str(name or "").strip()
        if text and not names_a_release(text):
            return text
    return ""


def names_a_release_sql(column: str) -> str:
    """``names_a_release`` for a query (``column``: a fixed name, never input)"""
    trimmed = f"trim({column})"
    return (f"({trimmed} GLOB '[[]19[0-9][0-9]]*[^ ]*' OR {trimmed} GLOB '[[]20[0-9][0-9]]*[^ ]*'"
            f" OR {trimmed} GLOB '(19[0-9][0-9])*[^ ]*' OR {trimmed} GLOB '(20[0-9][0-9])*[^ ]*')")


__all__ = ["artist_among", "is_release_folder", "names_a_release", "names_a_release_sql"]
