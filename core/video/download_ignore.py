"""The download ignore list (#2502, Cleanuparr parity): releases the queue's
cleaners and blockers never touch.

Four kinds of entry, each matched case-insensitively:

- ``names``: a piece of the release name (a group, a word, a whole name)
- ``trackers``: the tracker host the client reports, or the indexer the
  release came from
- ``categories``: the client's category or label for the torrent
- ``hashes``: a torrent's info hash

A download that matches is never refused for unsafe files, never given up
on for being slow or stalled, and its files are never taken as orphaned.
Empty (the default): nothing is ignored and everything works as before.
Stored in video_settings['download_ignore'].
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional

KEY = "download_ignore"
FIELDS = ("names", "trackers", "categories", "hashes")
MAX_ENTRIES = 200


def _clean(values: Any) -> List[str]:
    if isinstance(values, str):
        values = values.replace(",", "\n").splitlines()
    out, seen = [], set()
    for v in values or []:
        t = " ".join(str(v or "").split())[:200]
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return out[:MAX_ENTRIES]


def normalize(body: Any) -> Dict[str, List[str]]:
    body = body if isinstance(body, dict) else {}
    return {f: _clean(body.get(f)) for f in FIELDS}


def load(db) -> Dict[str, List[str]]:
    try:
        return normalize(json.loads(db.get_setting(KEY) or "{}"))
    except (TypeError, ValueError):
        return normalize({})


def save(db, body: Any) -> Dict[str, List[str]]:
    cfg = normalize(body)
    db.set_setting(KEY, json.dumps(cfg))
    return cfg


def is_empty(cfg: Optional[Dict[str, List[str]]]) -> bool:
    return not any((cfg or {}).get(f) for f in FIELDS)


def _word(entry: str, text: str) -> bool:
    """entry appears in text as whole words: "SPARKS" in "Film-SPARKS" or
    "privatehd.to" in "tracker.privatehd.to", never "ART" in "SPARKS" """
    pattern = r"(?<![0-9a-z])" + re.escape(entry.casefold()) + r"(?![0-9a-z])"
    return re.search(pattern, text.casefold()) is not None


def matches(cfg: Optional[Dict[str, List[str]]], *, names: Iterable[Any] = (), trackers: Iterable[Any] = (),
            category: Any = None, info_hash: Any = None) -> Optional[str]:
    """the entry a download matches (to say why it was left alone), or None"""
    if is_empty(cfg):
        return None
    texts = [str(n) for n in names if n]
    for n in cfg.get("names") or []:
        if any(_word(n, t) for t in texts):
            return "name: %s" % n
    hosts = [str(t) for t in trackers if t]
    for t in cfg.get("trackers") or []:
        if any(_word(t, h) for h in hosts):
            return "tracker: %s" % t
    if category:
        for c in cfg.get("categories") or []:
            if c.casefold() == str(category).casefold():
                return "category: %s" % c
    if info_hash:
        for h in cfg.get("hashes") or []:
            if h.casefold() == str(info_hash).casefold():
                return "hash: %s" % h
    return None


def matches_download(cfg, dl: Dict[str, Any], upd: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """a download row (and its live client patch, for the category and the
    tracker the client reports)"""
    upd = upd or {}
    return matches(cfg, names=(dl.get("release_title"), dl.get("filename"), dl.get("title")),
                   trackers=(dl.get("username"), upd.get("_tracker")),
                   category=upd.get("_category"), info_hash=dl.get("client_ref"))


__all__ = ["KEY", "FIELDS", "normalize", "load", "save", "is_empty", "matches", "matches_download"]
