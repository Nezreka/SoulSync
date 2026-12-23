"""which playlists hold the songs somebody is about to delete.

a playlist keeps a title and an artist, not a library id, so a song is found
the way the player finds it (core/subsonic/library.find_tracks): the same
title, then the same main artist. songs matched by hand to another title are
found by that match. a song with another copy that stays isn't counted, the
playlists go on playing that one.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

from core.playlists.user_playlists import track_key
from core.subsonic.library import _sql_lower, owned_track_sql

# a delete of more than this says "at least"
MAX_SONGS = 20000
NAMED = 50
_CHUNK = 400


def _chunks(items: Sequence[Any]) -> Iterator[Tuple[str, List[Any]]]:
    for i in range(0, len(items), _CHUNK):
        part = list(items[i:i + _CHUNK])
        yield ",".join("?" * len(part)), part


def _songs(conn, where: str, ids: Iterable[int]) -> List[Any]:
    out: List[Any] = []
    for marks, part in _chunks(sorted({int(i) for i in ids})):
        out += conn.execute(
            "SELECT t.id, t.title, t.track_artist, ar.name FROM lib2_tracks t "
            "JOIN lib2_albums al ON al.id = t.album_id LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            f"WHERE {where} IN ({marks}) LIMIT ?", [*part, MAX_SONGS + 1 - len(out)]).fetchall()
        if len(out) > MAX_SONGS:
            break
    return out


def _keys(row: Any) -> Set[Tuple[str, str]]:
    return {track_key({"track_name": row[1], "artist_name": name}) for name in (row[2], row[3]) if name}


def _staying(conn, titles: Sequence[str], leaving: Set[int]) -> Set[Tuple[str, str]]:
    """the songs that have a copy nobody is deleting"""
    out: Set[Tuple[str, str]] = set()
    for marks, part in _chunks(titles):
        for r in conn.execute(
                "SELECT t.id, t.title, t.track_artist, ar.name FROM lib2_tracks t "
                "JOIN lib2_albums al ON al.id = t.album_id LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                f"WHERE LOWER(t.title) IN ({marks}) AND {owned_track_sql('t')}", part).fetchall():
            if int(r[0]) not in leaving:
                out |= _keys(r)
    return out


def _rows(conn, titles: Sequence[str], keys: Set[Tuple[str, str]], ids: Sequence[int]) -> Iterator[Tuple[int, Any]]:
    """(playlist id, which song) of every playlist row that is one of them"""
    for marks, part in _chunks(titles):
        for r in conn.execute("SELECT playlist_id, track_name, artist_name FROM mirrored_playlist_tracks "
                              f"WHERE LOWER(track_name) IN ({marks})", part).fetchall():
            key = track_key({"track_name": r[1], "artist_name": r[2]})
            if key in keys:
                yield int(r[0]), key
    by_hand: Dict[str, int] = {}
    for marks, part in _chunks(ids):
        for r in conn.execute("SELECT source_track_id, library_track_id FROM manual_library_track_matches "
                              f"WHERE library_track_id IN ({marks}) AND library_track_id_kind = 'lib2'", part).fetchall():
            by_hand[str(r[0])] = int(r[1])
    for marks, part in _chunks(sorted(by_hand)):
        for r in conn.execute("SELECT playlist_id, source_track_id FROM mirrored_playlist_tracks "
                              f"WHERE source_track_id IN ({marks})", part).fetchall():
            yield int(r[0]), by_hand[str(r[1])]


def holding(db: Any, profile_id: int, *, track_ids: Iterable[int] = (), album_ids: Iterable[int] = (),
            artist_ids: Iterable[int] = ()) -> Dict[str, Any]:
    """the playlists with any of these songs. those of the profile (or shared
    with it) by name, most songs first; other people's only as a number."""
    from core.playlists import collab
    from core.playlists.naming import effective_mirrored_name
    with db._get_connection() as conn:
        songs = (_songs(conn, "t.id", track_ids) + _songs(conn, "t.album_id", album_ids)
                 + _songs(conn, "al.primary_artist_id", artist_ids))
        partial = len(songs) > MAX_SONGS
        songs = songs[:MAX_SONGS]
        leaving = {int(r[0]) for r in songs}
        titles = sorted({_sql_lower((r[1] or "").strip()) for r in songs if (r[1] or "").strip()})
        staying = _staying(conn, titles, leaving) if titles and not partial else set()
        gone = [r for r in songs if not (_keys(r) & staying)]
        keys = set().union(*(_keys(r) for r in gone)) if gone else set()
        held: Dict[int, Set[Any]] = {}
        for pid, song in _rows(conn, titles, keys, sorted(int(r[0]) for r in gone)):
            held.setdefault(pid, set()).add(song)
        lists: List[Any] = []
        for marks, part in _chunks(sorted(held)):
            # a request list is a download queue, nobody listens to it
            lists += [dict(r) for r in conn.execute(
                "SELECT id, name, custom_name, profile_id, source FROM mirrored_playlists "
                f"WHERE id IN ({marks}) AND COALESCE(is_request_list, 0) = 0", part).fetchall()]
    try:
        shared = {int(p["id"]) for p, _role in collab.shared_with(db, profile_id)}
    except Exception:  # noqa: BLE001 - they count as somebody else's then
        shared = set()
    mine = [p for p in lists if int(p.get("profile_id") or 1) == int(profile_id) or int(p["id"]) in shared]
    named = [{"id": int(p["id"]), "name": effective_mirrored_name(p), "songs": len(held[int(p["id"])])} for p in mine]
    named.sort(key=lambda p: (-p["songs"], str(p["name"]).lower()))
    return {"playlists": named[:NAMED], "total": len(named), "others": len(lists) - len(mine), "partial": partial}


__all__ = ["holding", "MAX_SONGS"]
