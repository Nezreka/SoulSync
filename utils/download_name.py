"""The name a download is saved under, in any alphabet."""

from __future__ import annotations

import os
from urllib.parse import quote


def _plain(text: str) -> str:
    return text.encode("ascii", "ignore").decode().replace('"', "")


def attachment(name: str) -> str:
    """a Content-Disposition for a download called ``name``. A header can only
    hold latin-1, and gunicorn hangs up without an answer on anything else, so
    other letters go in as filename*, with a plain name for whatever can't read
    that"""
    if _plain(name) == name:
        return f'attachment; filename="{name}"'
    stem, ext = os.path.splitext(name)
    plain = " ".join(_plain(stem).split()).strip(" ._-") or "download"
    return f"attachment; filename=\"{plain}{_plain(ext)}\"; filename*=UTF-8''{quote(name)}"
