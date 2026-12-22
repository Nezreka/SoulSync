"""The library as a mix recipe reads it.

A recipe takes one song per artist, so it settles on the artists first, from
the artist table alone, and reads only their songs. Reading every song to use
forty of them took 12 seconds on a 310k library, on every build.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

KEEP_FOR = 120      # an edit is previewed over and over: the artists are read once
_kept: Dict[Tuple[str, str], Tuple[float, List["Artist"]]] = {}

_BY = ("t.id IN (SELECT t2.id FROM lib2_tracks t2 JOIN lib2_albums a2 ON a2.id = t2.album_id"
       "          WHERE a2.primary_artist_id IN (SELECT value FROM json_each(?1))"
       "         UNION SELECT track_id FROM lib2_track_artists"
       "          WHERE artist_id IN (SELECT value FROM json_each(?1)) AND (role = 'primary' OR position = 0))")


class Artist(NamedTuple):
    id: int
    name: str
    genres: Any


class Library:
    """one build's view of the library: what this profile owns and may hear,
    with its own plays. nothing is read until it's asked for"""

    def __init__(self, database: Any, profile_id: int, *, tempo: bool = False):
        self.db, self.profile_id, self.tempo = database, int(profile_id), tempo
        self._artists: Optional[List[Artist]] = None
        self._plays: Optional[Dict[int, int]] = None
        if tempo:
            from core.analysis.music_analysis import ensure_tables
            ensure_tables(database)      # where a song's measured tempo is

    def artists(self) -> List[Artist]:
        """everyone with a song here: an album's artist, or the first credit
        on somebody else's (a compilation)"""
        if self._artists is None:
            from core.library2.sql_util import owned_sql
            owned = owned_sql("track", "t")
            key = (str(getattr(self.db, "database_path", id(self.db))), owned)
            hit = _kept.get(key)
            if hit and time.monotonic() - hit[0] < KEEP_FOR:
                self._artists = hit[1]
                return self._artists
            with self.db._get_connection() as conn:
                self._artists = [Artist(int(r[0]), r[1] or "", r[2]) for r in conn.execute(
                    "SELECT ar.id, ar.name, ar.genres FROM lib2_artists ar WHERE EXISTS ("
                    " SELECT 1 FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id"
                    f" WHERE al.primary_artist_id = ar.id AND {owned}) OR EXISTS ("
                    " SELECT 1 FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id = ta.track_id"
                    f" WHERE ta.artist_id = ar.id AND (ta.role = 'primary' OR ta.position = 0) AND {owned})")]
            if len(_kept) > 8:
                _kept.clear()
            _kept[key] = (time.monotonic(), self._artists)
        return self._artists

    def plays(self) -> Dict[int, int]:
        """your own plays only: another person's listening never orders your mix"""
        if self._plays is None:
            from core.listening_scope import listening_owner, owner_clause
            scope = owner_clause(listening_owner(self.db, self.profile_id), "lh")
            with self.db._get_connection() as conn:
                self._plays = {int(r[0]): int(r[1]) for r in conn.execute(
                    "SELECT lh.lib2_track_id, COUNT(*) FROM listening_history lh "
                    f"WHERE lh.lib2_track_id IS NOT NULL AND {scope} GROUP BY lh.lib2_track_id")}
        return self._plays

    def by_artists(self, ids: Iterable[int]) -> List[Dict[str, Any]]:
        return self._songs(_BY, [json.dumps([int(i) for i in ids])])

    def by_ids(self, ids: Iterable[int]) -> List[Dict[str, Any]]:
        return self._songs("t.id IN (SELECT value FROM json_each(?))", [json.dumps([int(i) for i in ids])])

    def out_since(self, day: str) -> List[Dict[str, Any]]:
        """the songs of albums released on ``day`` or later"""
        return self._songs("al.release_date >= ?", [day])

    def _songs(self, where: str, args: Sequence[Any]) -> List[Dict[str, Any]]:
        """songs with their artist (the first credit, else the album's), album
        and plays"""
        from core.library2.sql_util import owned_sql
        from core.profile_visibility import checker_for
        tempo = ("COALESCE(heard.bpm, t.bpm)", "LEFT JOIN lib2_music_analysis heard ON heard.track_id = t.id ") \
            if self.tempo else ("NULL", "")
        with self.db._get_connection() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT t.id, t.title, t.duration, COALESCE(credited.name, ar.name) AS artist, "
                "COALESCE(credited.genres, ar.genres) AS artist_genres, "
                "al.title AS album, al.year, al.release_date, al.genres AS album_genres, "
                f"COALESCE(al.image_url, ar.image_url) AS cover, {tempo[0]} AS bpm "
                "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                "JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                "LEFT JOIN lib2_artists credited ON credited.id = ("
                " SELECT ta.artist_id FROM lib2_track_artists ta WHERE ta.track_id = t.id"
                " ORDER BY CASE ta.role WHEN 'primary' THEN 0 ELSE 1 END, ta.position, ta.artist_id"
                f" LIMIT 1) {tempo[1]}"
                f"WHERE {where} AND {owned_sql('track', 't')}", args)]
            allow = checker_for(conn, self.profile_id, self.db)
            if allow is not None:
                seen = allow([int(r["id"]) for r in rows])
                rows = [r for r in rows if int(r["id"]) in seen]
        plays = self.plays()
        for r in rows:
            r["plays"] = plays.get(int(r["id"]), 0)
        return rows
