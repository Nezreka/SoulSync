"""Who a library song is by, when its album is filed under somebody else.

Dua Lipa's "Go Easy" sits on a soundtrack filed under "Grand Theft Auto VI".
The song's own artist is in ``lib2_track_artists``, the older ``track_artist``
column is empty (only a media server or a file's tags fill that one). Whoever
read the column alone compared Dua Lipa with the album's artist and called it
another song: a playlist sync found the song through its credit, threw it out
over the name, and it was left off the playlist for a month.

Only songs without the album's artist among their credits are named here. For
every other one the album's artist is the answer already.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List

_CHUNK = 500


def song_artist_sql(track: str = "t", album: str = "al", artist: str = "a") -> str:
    """SQL for one song's artist: its own name, its credits, the album's"""
    return (
        f"COALESCE(NULLIF({track}.track_artist,''),"
        " (SELECT GROUP_CONCAT(credited.name, ', ') FROM ("
        "SELECT ca.name AS name FROM lib2_track_artists tc JOIN lib2_artists ca ON ca.id=tc.artist_id"
        f" WHERE tc.track_id={track}.id AND tc.role='primary'"
        " AND NOT EXISTS (SELECT 1 FROM lib2_track_artists own"
        f" WHERE own.track_id={track}.id AND own.artist_id={album}.primary_artist_id)"
        f" ORDER BY tc.position) credited), {artist}.name)")


def other_artists(conn: Any, rows: Iterable[Any]) -> Dict[int, str]:
    """``{song id: "Dua Lipa"}`` for the rows (``id``, ``artist_id`` of the
    album, ``track_artist``) whose song has no name of its own and is credited
    to somebody else than the album"""
    album_artist = {int(row["id"]): row["artist_id"] for row in rows
                    if not str(row["track_artist"] or "").strip()}
    credits: Dict[int, List[tuple]] = {}
    ids = list(album_artist)
    for start in range(0, len(ids), _CHUNK):
        chunk = ids[start:start + _CHUNK]
        for track_id, artist_id, name, role in conn.execute(
                "SELECT tc.track_id, tc.artist_id, ca.name, tc.role FROM lib2_track_artists tc"
                " JOIN lib2_artists ca ON ca.id=tc.artist_id"
                f" WHERE tc.track_id IN ({','.join('?' * len(chunk))}) ORDER BY tc.track_id, tc.position",
                chunk):
            credits.setdefault(int(track_id), []).append((artist_id, name, role))
    found = {}
    for track_id, held in credits.items():
        if any(artist_id == album_artist[track_id] for artist_id, _name, _role in held):
            continue
        names = [name for _artist_id, name, role in held if role == "primary" and name]
        if names:
            found[track_id] = ", ".join(names)
    return found


__all__ = ["other_artists", "song_artist_sql"]
