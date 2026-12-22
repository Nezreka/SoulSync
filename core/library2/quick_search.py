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
from .song_search import fold, like_pattern, matching_ids, register_fold


def _owned(track_alias: str) -> str:
    """a live file of the track in this profile's library"""
    return f"EXISTS (SELECT 1 FROM lib2_track_files owned_f WHERE {_live_file_sql(track_alias)})"


def _words(fq: str) -> List[str]:
    """the query's words when there are several: "radiohead ok computer" names
    an artist and an album, so no one field holds the whole of it"""
    words = list(dict.fromkeys(fq.split()))[:8]
    return words if len(words) > 1 else []


def _rank(title: str, words: List[str]) -> str:
    """the title itself, then one that starts with the query or is named inside
    it ("creep radiohead"), then one that holds it, then an artist-only match"""
    named = f" OR (LENGTH({title}) > 2 AND INSTR(:q, {title}) > 0)" if words else ""
    return (f"CASE WHEN {title} = :q THEN 0"
            f" WHEN {title} LIKE :prefix ESCAPE '\\'{named} THEN 1"
            f" WHEN {title} LIKE :like ESCAPE '\\' THEN 2 ELSE 3 END")


def quick_search(conn, query: str, *, artists: int = 12, albums: int = 12,
                 songs: int = 20) -> Dict[str, List[Dict[str, Any]]]:
    fq = fold(str(query or "").strip())
    out: Dict[str, List[Dict[str, Any]]] = {"artists": [], "albums": [], "songs": []}
    if not fq:
        return out
    register_fold(conn)
    like = like_pattern(fq)
    prefix = like[1:]               # "fq%" (escaped)
    params = {"q": fq, "like": like, "prefix": prefix}
    name = _fold_sql("ar.name")
    title = _fold_sql("al.title")
    words = _words(fq)

    if artists:
        rows = conn.execute(
            f"""SELECT ar.id, ar.name, ar.image_url, ar.genres
                  FROM lib2_artists ar
                 WHERE {name} LIKE :like ESCAPE '\\'
                   AND EXISTS (SELECT 1 FROM lib2_albums al
                                 JOIN lib2_tracks t ON t.album_id = al.id
                                WHERE al.primary_artist_id = ar.id AND {_owned('t')})
                 ORDER BY CASE WHEN {name} = :q THEN 0
                               WHEN {name} LIKE :prefix ESCAPE '\\' THEN 1 ELSE 2 END,
                          LENGTH(ar.name), ar.name COLLATE NOCASE
                 LIMIT :n""", {**params, "n": int(artists)}).fetchall()
        ids = [int(r[0]) for r in rows]
        counts = {}
        if ids:
            counts = {int(r[0]): (int(r[1]), int(r[2])) for r in conn.execute(
                f"""SELECT al.primary_artist_id, COUNT(DISTINCT al.id), COUNT(DISTINCT t.id)
                      FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id
                     WHERE al.primary_artist_id IN (SELECT value FROM json_each(:ids))
                       AND {_owned('t')}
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
        both, wp = "", {}
        if words:
            wp = {f"w{i}": like_pattern(w) for i, w in enumerate(words)}
            each = " AND ".join(f"({title} LIKE :{k} ESCAPE '\\' OR {name} LIKE :{k} ESCAPE '\\')"
                                for k in wp)
            both = f"""
                    UNION
                    SELECT al.id FROM lib2_albums al
                      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                     WHERE {each}"""
        rows = conn.execute(
            f"""WITH cand AS (
                    SELECT al.id FROM lib2_albums al WHERE {title} LIKE :like ESCAPE '\\'
                    UNION
                    SELECT al.id FROM lib2_albums al
                     WHERE al.primary_artist_id IN (
                        SELECT ar.id FROM lib2_artists ar WHERE {name} LIKE :like ESCAPE '\\'){both})
                SELECT al.id, al.title, al.album_type, al.year, al.image_url,
                       al.primary_artist_id, ar.name, al.track_count
                  FROM cand JOIN lib2_albums al ON al.id = cand.id
                  LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                 WHERE EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id AND {_owned('t')})
                 ORDER BY {_rank(title, words)},
                          al.year DESC, al.title COLLATE NOCASE
                 LIMIT :n""", {**params, **wp, "n": int(albums)}).fetchall()
        present = {}
        ids = [int(r[0]) for r in rows]
        if ids:
            present = {int(r[0]): int(r[1]) for r in conn.execute(
                f"""SELECT t.album_id, COUNT(*) FROM lib2_tracks t
                     WHERE t.album_id IN (SELECT value FROM json_each(:ids)) AND {_owned('t')}
                     GROUP BY t.album_id""", {"ids": json.dumps(ids)})}
        for r in rows:
            out["albums"].append({
                "id": int(r[0]), "title": r[1] or "", "album_type": r[2], "year": r[3],
                "image_url": r[4], "artist_id": r[5], "artist_name": r[6],
                "track_count": int(r[7] or 0), "tracks_present": present.get(int(r[0]), 0),
            })

    if songs:
        hits = matching_ids(conn, fq)
        t_title = _fold_sql("t.title")
        if hits is not None:
            where = "t.id IN (SELECT value FROM json_each(:hits))"
            sp = {**params, "hits": json.dumps(hits)}
        else:
            where = (f"({t_title} LIKE :like ESCAPE '\\' OR {_fold_sql('t.track_artist')}"
                     f" LIKE :like ESCAPE '\\')")
            sp = dict(params)
        ids = [int(r[0]) for r in conn.execute(
            f"""SELECT t.id FROM lib2_tracks t
                 WHERE {where} AND {_owned('t')}
                 ORDER BY {_rank(t_title, words)},
                          t.play_count DESC, t.album_id, t.disc_number, t.track_number
                 LIMIT :n""", {**sp, "n": int(songs)})]
        out["songs"] = song_rows(conn, ids)
    return out


def recent_albums(conn, limit: int = 50) -> List[Dict[str, Any]]:
    """the newest albums you own, newest first, in the album list's shape.

    the player's Recently Added Music row asked the album list for this
    (sort=added), which counts and filters the whole catalogue first: 17s
    cold on a 72k-album library, so the row came late or not at all. this
    walks the added_at index and stops at ``limit``."""
    n = max(1, min(200, int(limit)))
    rows = conn.execute(
        f"""SELECT al.id, al.title, al.album_type, al.year, al.image_url,
                   al.primary_artist_id, ar.name, al.track_count
              FROM lib2_albums al
              LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
             WHERE EXISTS (SELECT 1 FROM lib2_tracks t WHERE t.album_id = al.id AND {_owned('t')})
             ORDER BY al.added_at DESC, al.id
             LIMIT ?""", (n,)).fetchall()
    ids = [int(r[0]) for r in rows]
    present: Dict[int, int] = {}
    if ids:
        present = {int(r[0]): int(r[1]) for r in conn.execute(
            f"""SELECT t.album_id, COUNT(*) FROM lib2_tracks t
                 WHERE t.album_id IN (SELECT value FROM json_each(:ids)) AND {_owned('t')}
                 GROUP BY t.album_id""", {"ids": json.dumps(ids)})}
    return [{
        "id": int(r[0]), "title": r[1] or "", "album_type": r[2], "year": r[3],
        "image_url": r[4], "artist_id": r[5], "artist_name": r[6],
        "track_count": int(r[7] or 0), "tracks_present": present.get(int(r[0]), 0),
    } for r in rows]
