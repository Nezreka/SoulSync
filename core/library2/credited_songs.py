"""which of the songs and albums musicbrainz names are in the library.

a credits page names recordings by musicbrainz id. plenty of files never had
one written to them, so a recording nobody finds by id is looked up by its
title and artist, the way a play is.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Set

_CHUNK = 400


def _by_id(conn: Any, sql: str, ids: Iterable[str]) -> List[Any]:
    wanted, out = list(dict.fromkeys(i for i in ids if i)), []
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start:start + _CHUNK]
        out.extend(conn.execute(sql.format(",".join("?" * len(chunk))), chunk).fetchall())
    return out


def owned_recordings(conn: Any, items: Iterable[Dict[str, Any]],
                     playable: Callable[[Iterable[int]], Set[int]]) -> Dict[str, int]:
    """``{recording mbid: song id}`` for the ones this profile can play.
    ``items``: {mbid, title, artist}"""
    from core.library2.title_match import link_plays, title_fold
    from core.matching.artist_credit import name_key
    items = [i for i in items if i.get("mbid")]
    held: Dict[str, List[int]] = {}
    for tid, rec in _by_id(conn, "SELECT id, musicbrainz_id FROM lib2_tracks WHERE musicbrainz_id IN ({})",
                           (i["mbid"] for i in items)):
        held.setdefault(str(rec).lower(), []).append(int(tid))
    named = {i["mbid"]: (title_fold(i["title"]), name_key(i.get("artist") or ""))
             for i in items if i["mbid"] not in held and i.get("artist")}
    found = link_plays(conn.cursor(), [(i["title"], i["artist"]) for i in items if i["mbid"] in named])
    for rec, key in named.items():
        if key in found:
            held[rec] = [int(found[key])]
    ok = playable({t for ids in held.values() for t in ids})
    return {rec: next(t for t in ids if t in ok) for rec, ids in held.items() if any(t in ok for t in ids)}


def owned_albums(conn: Any, items: Iterable[Dict[str, Any]],
                 playable: Callable[[Iterable[int]], Set[int]]) -> Dict[str, int]:
    """``{release or release group mbid: album id}`` for the albums with a song
    this profile can play. ``items``: {kind, mbid}"""
    items = list(items)
    rows = _by_id(conn, "SELECT LOWER(musicbrainz_id), id FROM lib2_albums WHERE LOWER(musicbrainz_id) IN ({})",
                  (i["mbid"] for i in items if i["kind"] == "release"))
    rows += _by_id(conn, "SELECT LOWER(musicbrainz_release_group_id), id FROM lib2_albums"
                         " WHERE LOWER(musicbrainz_release_group_id) IN ({})",
                   (i["mbid"] for i in items if i["kind"] == "release_group"))
    songs: Dict[int, int] = {}
    for tid, album in _by_id(conn, "SELECT id, album_id FROM lib2_tracks WHERE album_id IN ({})",
                             [str(r[1]) for r in rows]):
        songs[int(tid)] = int(album)
    shown = {songs[t] for t in playable(songs)}
    return {str(key): int(album) for key, album in rows if int(album) in shown}


def artist_ids(conn: Any, mbids: Iterable[str]) -> Dict[str, int]:
    """``{musicbrainz artist id: library artist id}``"""
    return {str(m).lower(): int(i) for m, i in _by_id(
        conn, "SELECT musicbrainz_id, id FROM lib2_artists WHERE musicbrainz_id IN ({}) ORDER BY id DESC", mbids)}


__all__ = ["artist_ids", "owned_albums", "owned_recordings"]
