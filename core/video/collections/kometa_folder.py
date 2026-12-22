"""read a Kometa folder that's on the server, for the review in Collection
Studio (#2910). only its YAML, never its artwork, and nothing is written.

the review itself runs in the browser; this hands it the files. keys and
tokens are blanked first: the review never needs one, so none leaves the server.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List

MAX_FILES = 512
MAX_FILE = 2 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
MAX_SEEN = 100_000      # names looked at: a wrong folder (a whole disk) gives up here
MAX_DEPTH = 8

# where Kometa keeps artwork and its own working files. 40 GB of posters is normal
_SKIP = {"assets", "logs", "cache", "fonts", "images", "posters", "backgrounds",
         "node_modules", "@eadir", "__pycache__"}
_YAML = (".yml", ".yaml")

# the parts of config.yml a review reads. the rest is where the connections
# (and their keys) are
_KEPT = {"libraries", "playlist_files", "settings", "templates", "external_templates"}
_TOP = re.compile(r"^(['\"]?)([A-Za-z0-9_-]+)\1\s*:")
_SECRET = re.compile(
    r"^(\s*(?:-\s*)?['\"]?(?:[a-z_]*token|[a-z_]*api_?key|[a-z_]*password|[a-z_]*secret|"
    r"client_id|authorization|pin|url|username)['\"]?\s*:).*$", re.I)
_CONNECTION = re.compile(r"^(\s+)['\"]?(plex|tautulli|radarr|sonarr|tmdb|trakt|mal)['\"]?\s*:\s*(?:#.*)?$", re.I)


class FolderError(ValueError):
    """a folder that can't be reviewed, in words for the person who typed it"""


def without_secrets(text: str) -> str:
    """config.yml with its connections emptied, line for line: a YAML error
    still points at the right line"""
    out: List[str] = []
    keep, inside = True, None
    for line in text.splitlines():
        top = _TOP.match(line)
        if top:
            keep, inside = top.group(2).lower() in _KEPT, None
        indent = len(line) - len(line.lstrip())
        if inside is not None and line.strip() and indent <= inside:
            inside = None
        out.append("" if not keep else _SECRET.sub(r"\1 hidden", line) if inside is not None else line)
        own = _CONNECTION.match(line)
        if keep and own and inside is None:
            inside = len(own.group(1))      # a library's own connection
    return "\n".join(out)


def read_folder(path: str) -> Dict[str, Any]:
    """{"files": [{"path", "text"}]}: every YAML under a folder that holds a
    config.yml, by its path inside that folder"""
    path = (path or "").strip().strip('"')
    if not path or not os.path.isabs(path):
        raise FolderError("Give the folder's full path on the server.")
    root = os.path.realpath(path)
    if not os.path.isdir(root):
        raise FolderError("The server can't see that folder. In Docker it has to be mounted first.")
    try:
        names = os.listdir(root)
    except OSError as e:
        raise FolderError("The server isn't allowed to read that folder.") from e
    if not any(n.lower() in ("config.yml", "config.yaml") for n in names):
        raise FolderError("There is no config.yml in that folder.")

    files, total, seen = [], 0, 0
    for here, dirs, found in os.walk(root, followlinks=False):
        rel = os.path.relpath(here, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = sorted(d for d in dirs
                         if d.lower() not in _SKIP and not d.startswith(".") and depth < MAX_DEPTH)
        seen += len(dirs) + len(found)
        if seen > MAX_SEEN:
            raise FolderError("That folder holds too much to look through. Choose the one with config.yml.")
        for name in sorted(found):
            full = os.path.join(here, name)
            # a link could point at any file on the server
            if not name.lower().endswith(_YAML) or os.path.islink(full):
                continue
            try:
                size = os.path.getsize(full)
                total += size
                if size > MAX_FILE or total > MAX_TOTAL or len(files) >= MAX_FILES:
                    raise FolderError("That's more than 512 YAML files, 2 MB in one or 16 MB in all.")
                with open(full, encoding="utf-8-sig") as f:
                    text = f.read()
            except (OSError, UnicodeDecodeError) as e:
                raise FolderError(f"Could not read {os.path.relpath(full, root)}. It has to be UTF-8 text.") from e
            if depth == 0 and name.lower() in ("config.yml", "config.yaml"):
                text = without_secrets(text)
            files.append({"path": os.path.relpath(full, root).replace(os.sep, "/"), "text": text})
    return {"files": files}


__all__ = ["FolderError", "read_folder", "without_secrets"]
