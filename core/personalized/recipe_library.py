"""The library and the discovery pool as a mix recipe reads them.

A recipe takes one song per artist, so it settles on the artists first and
reads only their songs. Reading every song to use forty of them took 12
seconds on a 310k library and as long again on a 240k pool, on every build.
"""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

KEEP_FOR = 120      # an edit is previewed over and over: the artists are read once
_kept: Dict[Tuple[str, str], Tuple[float, Any]] = {}

_BY = ("t.id IN (SELECT t2.id FROM lib2_tracks t2 JOIN lib2_albums a2 ON a2.id = t2.album_id"
       "          WHERE a2.primary_artist_id IN (SELECT value FROM json_each(?1))"
       "         UNION SELECT track_id FROM lib2_track_artists"
       "          WHERE artist_id IN (SELECT value FROM json_each(?1)) AND (role = 'primary' OR position = 0))")


class Artist(NamedTuple):
    id: int
    name: str
    genres: Any
    album: bool      # with an album of their own here, not only a song on somebody else's


class PoolArtist(NamedTuple):
    name: str
    genres: Tuple[Any, ...]      # as its songs say, usually one text
    popularity: int              # its most popular song's


def _keep(key: Tuple[str, str], read) -> Any:
    hit = _kept.get(key)
    if hit and time.monotonic() - hit[0] < KEEP_FOR:
        return hit[1]
    rows = read()
    if len(_kept) > 16:
        _kept.clear()
    _kept[key] = (time.monotonic(), rows)
    return rows


def _where(database: Any) -> str:
    return str(getattr(database, "database_path", id(database)))


class Library:
    """one build's view of the library: what this profile owns and may hear,
    with its own plays. nothing is read until it's asked for"""

    def __init__(self, database: Any, profile_id: int, *, tempo: bool = False):
        self.db, self.profile_id, self.tempo = database, int(profile_id), tempo
        self._artists: Optional[List[Artist]] = None
        from core.library2.sql_util import owned_sql
        self._owned = owned_sql("track", "t")       # whose songs count as here
        if tempo:
            from core.analysis.music_analysis import ensure_tables
            ensure_tables(database)      # where a song's measured tempo is

    def artists(self) -> List[Artist]:
        """everyone with a song here: an album's artist, or the first credit
        on somebody else's (a compilation)"""
        if self._artists is None:
            owned = self._owned

            def read():
                with self.db._get_connection() as conn:
                    return [Artist(int(r[0]), r[1] or "", r[2], bool(r[3])) for r in conn.execute(
                        "SELECT id, name, genres, album FROM (SELECT ar.id, ar.name, ar.genres, EXISTS ("
                        " SELECT 1 FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id"
                        f" WHERE al.primary_artist_id = ar.id AND {owned}) AS album FROM lib2_artists ar) a"
                        " WHERE album OR EXISTS ("
                        " SELECT 1 FROM lib2_track_artists ta JOIN lib2_tracks t ON t.id = ta.track_id"
                        f" WHERE ta.artist_id = a.id AND (ta.role = 'primary' OR ta.position = 0) AND {owned})")]
            self._artists = _keep((_where(self.db), owned), read)
        return self._artists

    def plays(self) -> Dict[int, int]:
        """your own plays only: another person's listening never orders your mix"""
        from core.listening_scope import listening_owner, owner_clause
        scope = owner_clause(listening_owner(self.db, self.profile_id), "lh")

        def read():
            from core.personalized.left_out import plays_from
            with self.db._get_connection() as conn:
                return {int(r[0]): int(r[1]) for r in conn.execute(
                    f"SELECT lh.lib2_track_id, COUNT(*) FROM {plays_from(conn)} lh "
                    f"WHERE lh.lib2_track_id IS NOT NULL AND {scope} GROUP BY lh.lib2_track_id")}
        from core.personalized.left_out import fingerprint
        return _keep((_where(self.db), f"plays {scope} {fingerprint(self.db, self.profile_id)}"), read)

    def album_genres(self) -> Dict[int, List[str]]:
        """{artist id: the genres of their albums} of the artists without any
        of their own"""
        def read():
            bare = [a.id for a in self.artists() if not a.genres or a.genres == "[]"]
            out: Dict[int, Dict[str, None]] = {}
            with self.db._get_connection() as conn:
                for artist, genres in conn.execute(
                        "SELECT primary_artist_id, genres FROM lib2_albums WHERE genres IS NOT NULL "
                        "AND genres NOT IN ('', '[]') AND primary_artist_id IN (SELECT value FROM json_each(?))",
                        (json.dumps(bare),)):
                    out.setdefault(int(artist), {})[genres] = None
            return {a: list(g) for a, g in out.items()}
        return _keep((_where(self.db), f"album genres {self._owned}"), read)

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
                # how often everybody plays it: last.fm's count, else listenbrainz's
                "CASE WHEN json_valid(t.enrichment) THEN COALESCE(json_extract(t.enrichment, '$.lastfm.playcount'), "
                "json_extract(t.enrichment, '$.listenbrainz.listen_count')) END AS known, "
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
            try:
                r["known"] = int(r["known"] or 0)
            except (TypeError, ValueError):
                r["known"] = 0
        return rows


class Pool:
    """the songs discovery has found for this profile, the same way round"""

    _COLUMNS = ("id, track_name, artist_name, album_name, album_cover_url, duration_ms, popularity, release_date, "
                "artist_genres, source, spotify_track_id, deezer_track_id, itunes_track_id")

    def __init__(self, database: Any, profile_id: int):
        self.db, self.profile_id = database, int(profile_id)

    def artists(self) -> List[PoolArtist]:
        def read():
            with self.db._get_connection() as conn:
                # the index has all of this in it; the table is thirty times its size
                rows = self._by_index(
                    conn, "idx_discovery_pool_shelf", "SELECT artist_name, MAX(popularity), MIN(id), MAX(id) "
                    "FROM discovery_pool {} WHERE profile_id = ? AND artist_name IS NOT NULL "
                    "GROUP BY source, artist_name", (self.profile_id,))
                says = {int(r[0]): r[1] for r in conn.execute(
                    "SELECT id, artist_genres FROM discovery_pool WHERE id IN (SELECT value FROM json_each(?))",
                    (json.dumps(sorted({int(i) for r in rows for i in (r[2], r[3])})),))}
            found: Dict[str, PoolArtist] = {}
            for name, popularity, first, last in rows:
                had = found.get(name)
                texts = dict.fromkeys([*(had.genres if had else ()), says.get(int(first)), says.get(int(last))])
                found[name] = PoolArtist(name, tuple(texts), max(int(popularity or 0), had.popularity if had else 0))
            return list(found.values())
        return _keep((_where(self.db), f"pool {self.profile_id}"), read)

    def by_artists(self, names: Iterable[str]) -> List[Dict[str, Any]]:
        # never by the profile index: that's most of the table
        with self.db._get_connection() as conn:
            return [dict(r) for r in self._by_index(
                conn, "idx_discovery_pool_artist_name_lower", f"SELECT {self._COLUMNS} FROM discovery_pool {{}} "
                "WHERE LOWER(artist_name) IN (SELECT LOWER(value) FROM json_each(?)) AND profile_id = ?",
                (json.dumps(list(names)), self.profile_id))]

    def out_since(self, day: str) -> List[Dict[str, Any]]:
        with self.db._get_connection() as conn:
            return [dict(r) for r in conn.execute(
                f"SELECT {self._COLUMNS} FROM discovery_pool WHERE profile_id = ? AND release_date >= ?",
                (self.profile_id, day))]

    @staticmethod
    def _by_index(conn: Any, index: str, sql: str, args: Sequence[Any]) -> List[Any]:
        try:
            return conn.execute(sql.format(f"INDEXED BY {index}"), args).fetchall()
        except sqlite3.OperationalError:      # it isn't there yet
            return conn.execute(sql.format(""), args).fetchall()

    def with_data(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """these rows with what the source said about the song. it's most of a
        row, so only the ones that made it are read whole"""
        with self.db._get_connection() as conn:
            data = {int(r[0]): r[1] for r in conn.execute(
                "SELECT id, track_data_json FROM discovery_pool WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps([int(r["id"]) for r in rows]),))}
        return [{**r, "track_data_json": data.get(int(r["id"]))} for r in rows]
