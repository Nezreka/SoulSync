"""which of someone else's songs are here already: a friend's (core/friends/
merged.py), or a link's (core/player/link_import.py).

theirs come with names and a length. ours count when they have a file: the same
artist and title, not a live cut or a remix of it, and either the same album or
the same length. ids aren't asked for: half of a library doesn't have any.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple

from core.text.normalize import artist_name_key
from core.text.title_match import another_version

NEAR_MS = 4000
#: a name that says nothing: only the album tells such songs apart
_ANYONE = frozenset({"", "various artists", "various", "va", "unknown artist", "soundtrack"})


def title_key(title: Any) -> str:
    from core.friends.shelf import title_key as key
    return key(title)


def credits(*names: str) -> Set[str]:
    """who is named: the whole credit and each of its artists"""
    from core.matching.artist_credit import sure_parts
    from core.text.normalize import credit_name_key
    return {credit_name_key(n) for c in names if c for n in (c, *sure_parts(c))} - {""}


def alike(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """two songs by their names ({title, artist, album, duration_ms}): no other
    version, an artist in common, and about as long"""
    if title_key(a.get("title")) != title_key(b.get("title")) or not title_key(a.get("title")):
        return False
    if another_version(str(a.get("title") or ""), str(b.get("title") or "")):
        return False
    if not credits(str(a.get("artist") or "")) & credits(str(b.get("artist") or "")):
        return False
    album = title_key(a.get("album"))
    long, wide = int(a.get("duration_ms") or 0), int(b.get("duration_ms") or 0)
    allowed = 15_000 if album and album == title_key(b.get("album")) else NEAR_MS * 2
    return not (long and wide) or abs(long - wide) <= allowed


def same_song(title: Any, album_key: str, ms: Any, theirs: Mapping[str, Any]) -> bool:
    """the title keys are the same already"""
    if another_version(str(title or ""), str(theirs.get("title") or "")):
        return False
    if album_key and album_key == title_key(theirs.get("album")):
        return True
    if artist_name_key(theirs.get("album_artist") or theirs.get("artist") or "") in _ANYONE:
        return False
    a, b = int(ms or 0), int(theirs.get("duration_ms") or 0)
    return bool(a and b) and abs(a - b) <= NEAR_MS


def _ours(conn, key: str) -> Dict[str, List[Tuple[int, Tuple[str, str, int]]]]:
    out: Dict[str, List[Tuple[int, Tuple[str, str, int]]]] = {}
    for ident, title, album, ms in conn.execute(
            "SELECT t.id, t.title, al.title, t.duration FROM lib2_artists ar "
            "JOIN lib2_albums al ON al.primary_artist_id = ar.id JOIN lib2_tracks t ON t.album_id = al.id "
            "WHERE ar.name_key = ? AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id = t.id "
            "AND f.file_state = 'active') ORDER BY t.id", (key,)).fetchall():
        out.setdefault(title_key(title), []).append((ident, (title or "", title_key(album), int(ms or 0))))
    return out


def owned_among(conn, songs: Iterable[Mapping[str, Any]]) -> Dict[int, int]:
    """the ones of ``songs`` ({title, artist, album_artist, album, duration_ms})
    with a file here: their place in it, and our song"""
    by_artist: Dict[str, List[Tuple[int, Mapping[str, Any]]]] = {}
    for n, song in enumerate(songs):
        for key in {artist_name_key(song.get("album_artist") or ""), artist_name_key(song.get("artist") or "")} - {""}:
            by_artist.setdefault(key, []).append((n, song))
    found: Dict[int, int] = {}
    for key, theirs in by_artist.items():
        left = [(n, s) for n, s in theirs if n not in found]
        ours = _ours(conn, key) if left else {}
        for n, s in left if ours else ():
            fits = [ident for ident, mine in ours.get(title_key(s.get("title")), ()) if same_song(*mine, s)]
            if fits:
                found[n] = fits[0]
    return found


__all__ = ["owned_among", "same_song", "alike", "credits", "NEAR_MS"]
