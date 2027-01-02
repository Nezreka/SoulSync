"""The search box's music answer: the top artists, albums and songs for a
query, in one quick read.

the player's search asked the library pages for it, three calls built for a
whole browsable page (sizes, completeness, quality, a total count over the
catalogue). on the live library that took 11s for artists, 5s for albums and
2s for songs before any load, and 8-22s with it, for a dozen names. a plain
name scan is 10ms. this reads only what a result shows: names, art, who and
how many, in the shapes the artist, album and song lists already return.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from .queries import _fold_sql, _live_file_sql, song_rows
from .song_search import dirty_matches, fold, folded_names, indexed_ids, like_pattern, matching_ids, register_fold


def _owned(track_alias: str) -> str:
    """a live file of the track in this profile's library"""
    return f"EXISTS (SELECT 1 FROM lib2_track_files owned_f WHERE {_live_file_sql(track_alias)})"


def _words(fq: str) -> List[str]:
    """the query's words when there are several: "radiohead ok computer" names
    an artist and an album, so no one field holds the whole of it"""
    words = list(dict.fromkeys(fq.split()))[:8]
    return words if len(words) > 1 else []


class _Names:
    """the names of one table, compared folded. SQLite folds the plain ascii ones
    itself. the rest (``odd``) are folded and compared here, and the query only
    gets their ids: a call from SQLite per name was 7,500 waits for python's
    lock, 16 s of a search while a library update ran"""

    def __init__(self, column: str, odd: Dict[int, str], params: Dict[str, Any]):
        self.alias = column.split(".")[0]
        self.column = column
        self.odd = odd
        self.params = params

    def _is_one_of(self, key: str, ids: List[int]) -> str:
        self.params[f"{self.alias}_{key}"] = json.dumps(ids)
        return f"{self.alias}.id IN (SELECT value FROM json_each(:{self.alias}_{key}))"

    def holds(self, key: str, needle: str) -> str:
        """the name holds the folded ``needle``, whose like pattern is ``:key``"""
        odd = self._is_one_of(key, [i for i, f in self.odd.items() if needle in f])
        return (f"(({self.column} NOT GLOB '*[^ -~]*' AND LOWER({self.column}) LIKE :{key} ESCAPE '\\')"
                f" OR {odd})")

    def rank(self, fq: str, words: List[str]) -> str:
        """the name itself, then one that starts with the query or is named inside
        it ("creep radiohead"), then one that holds it, then an artist-only match"""
        ranks: List[List[int]] = [[], [], []]
        for i, f in self.odd.items():
            if f == fq:
                ranks[0].append(i)
            elif f.startswith(fq) or (words and len(f) > 2 and f in fq):
                ranks[1].append(i)
            elif fq in f:
                ranks[2].append(i)
        name = f"LOWER({self.column})"
        named = f" OR (LENGTH({name}) > 2 AND INSTR(:q, {name}) > 0)" if words else ""
        return (f"CASE WHEN {self.column} GLOB '*[^ -~]*' THEN CASE"
                + "".join(f" WHEN {self._is_one_of(f'rank{n}', ids)} THEN {n}" for n, ids in enumerate(ranks))
                + " ELSE 3 END"
                f" WHEN {name} = :q THEN 0"
                f" WHEN {name} LIKE :prefix ESCAPE '\\'{named} THEN 1"
                f" WHEN {name} LIKE :like ESCAPE '\\' THEN 2 ELSE 3 END")


def quick_search(conn, query: str, *, artists: int = 12, albums: int = 12,
                 songs: int = 20, hide_explicit: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    fq = fold(str(query or "").strip())
    out: Dict[str, List[Dict[str, Any]]] = {"artists": [], "albums": [], "songs": []}
    if not fq:
        return out
    register_fold(conn)
    clean_album_sql = ""
    clean_track_sql = ""
    if hide_explicit:
        from core.subsonic.library import _has_overrides, album_explicit_sql, track_explicit_sql
        ov = _has_overrides(conn)
        clean_album_sql = f" AND NOT {album_explicit_sql('al', ov)}"
        clean_track_sql = f" AND NOT {track_explicit_sql('t', 'al', ov)}"
    like = like_pattern(fq)
    prefix = like[1:]               # "fq%" (escaped)
    params: Dict[str, Any] = {"q": fq, "like": like, "prefix": prefix}
    name = _Names("ar.name", folded_names(conn, "lib2_artists", "name") if artists or albums else {}, params)
    words = _words(fq)

    if artists:
        rows = conn.execute(
            f"""SELECT ar.id, ar.name, ar.image_url, ar.genres
                  FROM lib2_artists ar
                 WHERE {name.holds('like', fq)}
                   AND EXISTS (SELECT 1 FROM lib2_albums al
                                 JOIN lib2_tracks t ON t.album_id = al.id
                                WHERE al.primary_artist_id = ar.id AND {_owned('t')}{clean_album_sql}{clean_track_sql})
                 ORDER BY {name.rank(fq, [])},
                          LENGTH(ar.name), ar.name COLLATE NOCASE
                 LIMIT :n""", {**params, "n": int(artists)}).fetchall()
        ids = [int(r[0]) for r in rows]
        counts = {}
        if ids:
            counts = {int(r[0]): (int(r[1]), int(r[2])) for r in conn.execute(
                f"""SELECT al.primary_artist_id, COUNT(DISTINCT al.id), COUNT(DISTINCT t.id)
                      FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id
                     WHERE al.primary_artist_id IN (SELECT value FROM json_each(:ids))
                       AND {_owned('t')}{clean_album_sql}{clean_track_sql}
                     GROUP BY al.primary_artist_id""", {"ids": json.dumps(ids)})}
        for r in rows:
            try:
                genres = json.loads(r[3]) if r[3] else []
            except (TypeError, ValueError):
                genres = []
            album_count, track_count = counts.get(int(r[0]), (0, 0))
            out["artists"].append({
                "id": int(r[0]), "name": r[1] or "", "image_url": r[2],
                "genres": genres if isinstance(genres, list) else [],
                "album_count": album_count, "track_count": track_count,
            })

    if albums:
        # candidates first: albums whose title matches, and the albums of
        # artists whose name does (a join tested every album's artist name)
        title = _Names("al.title", folded_names(conn, "lib2_albums", "title"), params)

        def either(key: str, needle: str) -> str:
            return (f"({title.holds(key, needle)} OR al.primary_artist_id IN"
                    f" (SELECT ar.id FROM lib2_artists ar WHERE {name.holds(key, needle)}))")

        # several words: each in the title or the artist's name. that holds
        # everything one field alone would find, so it's one walk, not two
        params.update({f"w{i}": like_pattern(w) for i, w in enumerate(words)})
        found = " AND ".join(either(f"w{i}", w) for i, w in enumerate(words)) or either("like", fq)
        rows = conn.execute(
            f"""WITH cand AS MATERIALIZED (SELECT al.id FROM lib2_albums al WHERE {found})
                SELECT al.id, al.title, al.album_type, al.year, al.image_url,
                       al.primary_artist_id, ar.name, al.track_count
                  FROM cand JOIN lib2_albums al ON al.id = cand.id
                  LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 WHERE 1=1{clean_album_sql}
                   AND EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id AND {_owned('t')}{clean_track_sql})
                 ORDER BY {title.rank(fq, words)},
                          al.year DESC, al.title COLLATE NOCASE
                 LIMIT :n""", {**params, "n": int(albums)}).fetchall()
        present = {}
        ids = [int(r[0]) for r in rows]
        if ids:
            present = {int(r[0]): int(r[1]) for r in conn.execute(
                f"""SELECT t.album_id, COUNT(*) FROM lib2_tracks t
                     JOIN lib2_albums al ON al.id = t.album_id
                     WHERE t.album_id IN (SELECT value FROM json_each(:ids)) AND {_owned('t')}{clean_track_sql}
                     GROUP BY t.album_id""", {"ids": json.dumps(ids)})}
        for r in rows:
            out["albums"].append({
                "id": int(r[0]), "title": r[1] or "", "album_type": r[2], "year": r[3],
                "image_url": r[4], "artist_id": r[5], "artist_name": r[6],
                "track_count": int(r[7] or 0), "tracks_present": present.get(int(r[0]), 0),
            })

    if songs:
        hits = matching_ids(conn, fq)
        if hits is None:
            # one or two letters, or a like character: the index's folded copy
            # is read through instead of folding every song again
            waiting = dirty_matches(conn, fq)
            kept = indexed_ids(conn, fq)
            hits = None if kept is None else sorted({*kept, *waiting})
        if hits is not None:
            where = "t.id IN (SELECT value FROM json_each(:hits))"
            params["hits"] = json.dumps(hits)
        else:
            where = (f"({_fold_sql('t.title')} LIKE :like ESCAPE '\\' OR {_fold_sql('t.track_artist')}"
                     f" LIKE :like ESCAPE '\\')")
        t_title = _Names("t.title", folded_names(conn, "lib2_tracks", "title", among=hits), params)
        album_join = " JOIN lib2_albums al ON al.id = t.album_id" if hide_explicit else ""
        ids = [int(r[0]) for r in conn.execute(
            f"""SELECT t.id FROM lib2_tracks t{album_join}
                 WHERE {where} AND {_owned('t')}{clean_track_sql}
                 ORDER BY {t_title.rank(fq, words)},
                          t.play_count DESC, t.album_id, t.disc_number, t.track_number
                 LIMIT :n""", {**params, "n": int(songs)})]
        out["songs"] = song_rows(conn, ids)
    return out


def recent_albums(conn, limit: int = 50, *, hide_explicit: bool = False) -> List[Dict[str, Any]]:
    """the newest albums you own, newest first, in the album list's shape.

    the player's Recently Added Music row asked the album list for this
    (sort=added), which counts and filters the whole catalogue first: 17s
    cold on a 72k-album library, so the row came late or not at all. this
    walks the added_at index and stops at ``limit``."""
    n = max(1, min(200, int(limit)))
    clean_album_sql = ""
    clean_track_sql = ""
    if hide_explicit:
        from core.subsonic.library import _has_overrides, album_explicit_sql, track_explicit_sql
        ov = _has_overrides(conn)
        clean_album_sql = f" AND NOT {album_explicit_sql('al', ov)}"
        clean_track_sql = f" AND NOT {track_explicit_sql('t', 'al', ov)}"
    rows = conn.execute(
        f"""SELECT al.id, al.title, al.album_type, al.year, al.image_url,
                   al.primary_artist_id, ar.name, al.track_count
              FROM lib2_albums al
              LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
             WHERE 1=1{clean_album_sql}
               AND EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id AND {_owned('t')}{clean_track_sql})
             ORDER BY al.added_at DESC, al.id
             LIMIT ?""", (n,)).fetchall()
    ids = [int(r[0]) for r in rows]
    present: Dict[int, int] = {}
    if ids:
        present = {int(r[0]): int(r[1]) for r in conn.execute(
            f"""SELECT t.album_id, COUNT(*) FROM lib2_tracks t
                 JOIN lib2_albums al ON al.id = t.album_id
                 WHERE t.album_id IN (SELECT value FROM json_each(:ids)) AND {_owned('t')}{clean_track_sql}
                 GROUP BY t.album_id""", {"ids": json.dumps(ids)})}
    return [{
        "id": int(r[0]), "title": r[1] or "", "album_type": r[2], "year": r[3],
        "image_url": r[4], "artist_id": r[5], "artist_name": r[6],
        "track_count": int(r[7] or 0), "tracks_present": present.get(int(r[0]), 0),
    } for r in rows]
