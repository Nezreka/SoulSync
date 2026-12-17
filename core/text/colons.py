"""what a colon in a name becomes on disk.

file systems refuse ':'. video naming and music naming both offer the same
choices for it, so both use these. pure functions, no i/o.
"""

from __future__ import annotations

import re
from typing import Any

COLON_MODES = ("delete", "dash", "space_dash_space", "smart")


def replace_colons(text: Any, mode: Any = "delete") -> str:
    """A title's colons the way the user picked, before the path is sanitised
    (which drops any colon left). delete: "Dexter Resurrection"; dash:
    "Dexter- Resurrection"; space_dash_space: "Dexter - Resurrection"; smart:
    a colon followed by a space reads as " - ", one between characters (a
    time, "12:30") as "-". delete removes them here too: music's sanitiser
    would turn a colon left behind into '_'."""
    s = str(text if text is not None else "")
    if ":" not in s:
        return s
    mode = str(mode or "delete").strip().lower()
    if mode == "dash":
        return s.replace(":", "-")
    if mode == "space_dash_space":
        return re.sub(r"\s*:\s*", " - ", s)
    if mode == "smart":
        s = re.sub(r"\s*:(?:\s+|$)", " - ", s)
        return s.replace(":", "-")
    return s.replace(":", "")


def lidarr_smart_colons(text: Any) -> str:
    """music's smart colon, lidarr's rule: "Title: Sub" -> "Title - Sub", "12:30" -> "12-30".
    video keeps ``replace_colons``'s smart."""
    s = str(text if text is not None else "")
    return s.replace(": ", " - ").replace(":", "-")
