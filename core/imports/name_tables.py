"""which artists and which songs answer to a name, for the quarantine list.

a credit names several people ("A feat. B & C"), so an index on the name can't
answer it. reading every artist and every credited song took six seconds on a
library of 300,000 songs, and one new file threw it away, so on a server that's
always at work nearly every visit paid it. now what came since is added to it.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Set, Tuple

from core.text.normalize import normalize_key

_SPLIT = re.compile(r'\s*(?:[,;&]|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\bvs\.?\b)\s*', re.I)
_X = re.compile(r'\s+x\s+', re.I)
_THE = re.compile(r'^the\s+', re.I)


def name_key(name: Optional[str]) -> str:
    return normalize_key(_THE.sub('', (name or '').strip()))


def credit_keys(credit: Optional[str]) -> Set[str]:
    """the whole credit and everybody in it"""
    parts = _SPLIT.split(credit or '')
    # most are one name, which is all three of these
    names = dict.fromkeys([credit or '', *parts, *(name for part in parts for name in _X.split(part))])
    return {key for name in names if (key := name_key(name))}


class NameTables:
    """what's gone from the library stays in here: its ids find nothing. a
    changed name is seen when the tables are made again (`too_old`)"""

    def __init__(self) -> None:
        self.artists: Dict[str, Set[int]] = {}
        self.credits: Dict[str, Set[int]] = {}
        self.made_at = time.monotonic()
        # the newest row of each when it was read last. an id is given again
        # once its row is gone, so the name has to be the same too
        self.last_artist: Tuple[int, Any] = (0, None)
        self.last_track: Tuple[int, Any] = (0, None)

    def too_old(self, ttl: float) -> bool:
        return time.monotonic() - self.made_at >= ttl

    @staticmethod
    def _add(table: Dict[str, Set[int]], rows, known: Dict[str, Set[str]]) -> None:
        new: Dict[str, Set[int]] = {}
        for row_id, name in rows:
            if not name:
                continue
            keys = known.get(name)
            if keys is None:
                keys = known[name] = credit_keys(name)
            for key in keys:
                new.setdefault(key, set()).add(row_id)
        for key, ids in new.items():
            # never into the old set: somebody may be reading it
            table[key] = table[key] | ids if key in table else ids

    def read_all(self, cursor: Any) -> "NameTables":
        self.last_artist = self._last(cursor, "lib2_artists", "name")
        self.last_track = self._last(cursor, "lib2_tracks", "track_artist")
        known: Dict[str, Set[str]] = {}
        self._add(self.artists, _pairs(cursor.execute("SELECT id, name FROM lib2_artists")), known)
        # one without a file is read too: the look-up after this asks for the file
        self._add(self.credits, _pairs(cursor.execute(
            "SELECT id, track_artist FROM lib2_tracks WHERE track_artist IS NOT NULL AND track_artist <> ''")), known)
        return self

    def add_new(self, cursor: Any) -> bool:
        """what came since. False: the newest one it knows isn't there anymore,
        so it has to be read again"""
        known: Dict[str, Set[str]] = {}
        for table, column, attribute, into in (("lib2_artists", "name", "last_artist", self.artists),
                                               ("lib2_tracks", "track_artist", "last_track", self.credits)):
            last = getattr(self, attribute)
            rows = _pairs(cursor.execute(
                f"SELECT id, {column} FROM {table} WHERE id >= ? ORDER BY id", (last[0],)))  # noqa: S608 - literals
            if last[0] and (not rows or rows[0] != last):
                return False
            self._add(into, rows[1:] if last[0] else rows, known)
            if rows:
                setattr(self, attribute, rows[-1])
        return True

    @staticmethod
    def _last(cursor: Any, table: str, column: str) -> Tuple[int, Any]:
        row = cursor.execute(f"SELECT id, {column} FROM {table} ORDER BY id DESC LIMIT 1").fetchone()  # noqa: S608
        return (row[0], row[1]) if row else (0, None)


def _pairs(cursor: Any) -> list:
    return [(row[0], row[1]) for row in cursor.fetchall()]


def name_tables(kept: Dict[str, NameTables], key: str, cursor: Any, ttl: float) -> NameTables:
    """the tables for this database, kept in ``kept``"""
    tables = kept.get(key)
    if tables is not None and not tables.too_old(ttl) and tables.add_new(cursor):
        return tables
    tables = NameTables().read_all(cursor)
    if ttl > 0:
        kept[key] = tables
    return tables


__all__ = ["NameTables", "credit_keys", "name_key", "name_tables"]
