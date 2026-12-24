"""What isn't a biography, kept out of artist biographies: SoulSync's own
bookkeeping markers, and the wrapping a provider sends its text in.

The legacy Plex metadata updater (core/plex_client.py, update_artist_biography)
remembers when it last touched an artist by writing ``-updatedAt<date>`` (and
``-IgnoreUpdate`` for an artist it should skip) into the artist's Plex
summary. The library import copied that summary as the biography, so 443
artists on Boulder's install showed "-updatedAt2026-04-13" as their bio, and
the real biography providers never filled the field in because it wasn't
empty (Nov 4 2026).

Genius and Qobuz send an object where the text belongs. Written down as it
was, 237 artists there read "{'plain': 'Hailing from North Bergen, ..." and 69
of those were "{'plain': '?'}", Genius for "nobody wrote one" (Dec 23 2026).
"""

from __future__ import annotations

import ast
import html
import re
from typing import Any, Dict, Mapping, Optional

_MARKERS = re.compile(r"\s*-(?:updatedAt\d{4}-\d{2}-\d{2}|IgnoreUpdate)\b\s*")

#: the keys a provider's text sits under, the whole text before its teaser
_TEXT_KEYS = ("plain", "content", "summary", "text")
#: last.fm ends every text with a link to itself and the licence
_READ_MORE = re.compile(r"<a\b[^>]*>\s*Read more on Last\.fm\s*</a>.*\Z", re.I | re.S)
_PARAGRAPH_END = re.compile(r"</\s*(?:p|div|li|h\d)\s*>", re.I)
_LINE_BREAK = re.compile(r"<\s*br\s*/?\s*>", re.I)
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")


def provider_text(value: Any) -> Optional[str]:
    """The words out of what a provider sends as a biography.

    Genius: ``{"plain": ...}``, "?" when it has none. Qobuz: ``{"summary",
    "content", "source", "language"}``, in HTML. None when no words are left."""
    if isinstance(value, Mapping):
        value = next((v for v in map(value.get, _TEXT_KEYS)
                      if isinstance(v, str) and v.strip()), None)
    if not isinstance(value, str):
        return None
    text = _READ_MORE.sub("", value)
    text = _LINE_BREAK.sub("\n", _PARAGRAPH_END.sub("\n\n", text))
    text = html.unescape(_TAG.sub("", text))
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]*\r?\n[ \t]*", "\n", text)).strip()
    return None if text in ("", "?") else text


def _unwrapped(text: str) -> Optional[str]:
    """a provider's object that was stored as its python spelling, as words"""
    try:
        parsed = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text
    return provider_text(parsed) if isinstance(parsed, dict) else text


def clean_summary(text: Optional[str]) -> Optional[str]:
    """``text`` without SoulSync's markers; None when nothing else is left."""
    if text is None:
        return None
    cleaned = _MARKERS.sub("\n\n", str(text)).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned or None


def repair_artist_summaries(cursor: Any) -> Dict[str, int]:
    """Strip the markers and the wrapping from biographies already stored. Rows
    that held nothing else go back to NULL so a provider can fill them.
    Idempotent: a cleaned row no longer matches."""
    rows = cursor.execute(
        "SELECT id, summary FROM lib2_artists"
        " WHERE summary LIKE '%-updatedAt%' OR summary LIKE '%-IgnoreUpdate%'"
        " OR summary LIKE '{''plain'':%' OR summary LIKE '{''summary'':%'").fetchall()
    cleared = cleaned = 0
    for row in rows:
        text = row[1]
        new = clean_summary(_unwrapped(text) if text.startswith("{'") else text)
        if new == row[1]:
            continue
        cursor.execute("UPDATE lib2_artists SET summary=? WHERE id=?", (new, row[0]))
        if new is None:
            cleared += 1
        else:
            cleaned += 1
    return {"cleared": cleared, "cleaned": cleaned}


__all__ = ["clean_summary", "provider_text", "repair_artist_summaries"]
