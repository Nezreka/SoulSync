"""a merged friend's music in music apps (core/friends/merged.py, #3121): after
this library's own in every list, and each friend a music folder of its own,
which is how an app picks whose music it shows.

their artists, albums and songs have ids of their own ("far-", "fal-",
"frt-"), made of the friend and its number there. a song that is starred,
queued, put in a playlist or played becomes an on-the-fly song first, by its
name (api/subsonic.py): that keeps when the friend is gone, and it's asked for
at the friends' before anywhere else.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from core.friends import merged as M
from core.subsonic import library as L

ARTIST, ALBUM, SONG = "far", "fal", "frt"
_THEIRS = 10 ** 12           # a friend's own numbers are far below
_FOLDERS_FROM = 1000


def number(friend_id: int, ident: int) -> int:
    return int(friend_id) * _THEIRS + int(ident)


def split(n: int) -> Tuple[int, int]:
    return divmod(int(n), _THEIRS)


def folder_of(friend_id: int) -> int:
    return _FOLDERS_FROM + int(friend_id)


class Friends:
    """the merged friends one request sees. ``folder``: the app's musicFolderId"""

    def __init__(self, db, conn, profile_id: Any, *, clean: bool, folder: Any = None,
                 starred: Optional[Callable[[], Dict[Tuple[str, int], str]]] = None):
        self.db, self.conn, self.clean, self._starred = db, conn, clean, starred or dict
        self.every = M.friends_for(db, profile_id)
        n = int(folder) if str(folder or "").isdecimal() else 0
        only = [f for f in self.every if folder_of(f["id"]) == n]
        #: does this library's own music belong in the answer
        self.ours = not only
        self.friends = only or ([] if n and n < _FOLDERS_FROM else self.every)

    # ── entries ──
    def _artist(self, a: Dict[str, Any]) -> Dict[str, Any]:
        ident = L.sid(ARTIST, number(a["friend"]["id"], a["id"]))
        return {"id": ident, "name": a["name"], "coverArt": ident, "albumCount": int(a.get("album_count") or 0),
                "sortName": L.sort_key(a["name"]), "roles": ["albumartist"]}

    def _album(self, a: Dict[str, Any], *, as_dir: bool = False, songs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        fid = a["friend"]["id"]
        ident = L.sid(ALBUM, number(fid, a["id"]))
        artist = L.sid(ARTIST, number(fid, a["artist_id"])) if a.get("artist_id") else None
        out = {"id": ident, "name": a["title"], "title": a["title"], "album": a["title"], "artist": a.get("artist_name") or "",
               "displayArtist": a.get("artist_name") or "", "artistId": artist, "coverArt": ident,
               "songCount": len(songs) if songs is not None else int(a.get("track_count") or 0),
               "duration": sum(int(s.get("duration") or 0) for s in songs or ()), "year": a.get("year") or None,
               "created": "1970-01-01T00:00:00.000Z", "sortName": L.sort_key(a["title"])}
        if as_dir:
            out.update(isDir=True, parent=artist, albumId=ident, isVideo=False, mediaType="album")
        return out

    def songs(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        from core.subsonic import on_the_fly as OTF
        keys = [OTF.key_for(title=r["title"], artist=r["artist_name"], album=r.get("album_title") or "") for r in rows]
        starred = self._starred() if rows else {}
        filed = OTF.ids_for_keys(self.db, keys) if starred else {}
        out = []
        for r, key in zip(rows, keys, strict=True):
            fid = r["friend"]["id"]
            album = L.sid(ALBUM, number(fid, r["album_id"]))
            suffix = str(r.get("format") or "mp3").lower().lstrip(".")
            out.append({"id": L.sid(SONG, number(fid, r["id"])), "isDir": False, "title": r["title"],
                        "artist": r["artist_name"], "displayArtist": r["artist_name"], "album": r.get("album_title") or "",
                        "albumId": album, "parent": album, "coverArt": album,
                        "artistId": L.sid(ARTIST, number(fid, r["artist_id"])) if r.get("artist_id") else None,
                        "duration": int(round(int(r.get("duration") or 0) / 1000)), "track": r.get("track_number") or None,
                        "discNumber": r.get("disc_number") or None, "year": r.get("year") or None, "size": 0,
                        "suffix": suffix, "contentType": L.AUDIO_MIME.get(suffix, "audio/mpeg"), "type": "music",
                        "isVideo": False, "starred": starred.get((L.OTF, filed.get(key)))})
        return out

    # ── lists ──
    def index(self, ours: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """the artist index with theirs in it"""
        theirs = [self._artist(a) for a in M.listed(self.conn, "artists", self.friends, limit=M.MAX_SONGS, clean=self.clean)]
        if not theirs:
            return ours
        groups = {g["name"]: list(g["artist"]) for g in ours}
        for a in theirs:
            groups.setdefault(L.index_letter(a["name"]), []).append(a)
        return [{"name": letter, "artist": sorted(groups[letter], key=lambda a: a.get("sortName") or "")}
                for letter in sorted(groups, key=lambda x: (x == "#", x))]

    def after(self, kind: str, *, skip: int, limit: int, search: str = "", sort: str = "title",
              as_dir: bool = False) -> List[Dict[str, Any]]:
        """theirs, for the part of a page this library's own don't fill"""
        if limit <= 0 or not self.friends:
            return []
        rows = M.listed(self.conn, kind, self.friends, sort=sort, offset=skip, limit=limit, clean=self.clean, search=search)
        if kind == "songs":
            return self.songs(rows)
        return [self._artist(r) if kind == "artists" else self._album(r, as_dir=as_dir) for r in rows]

    def count(self, kind: str, search: str = "") -> int:
        return M.count(self.conn, kind, self.friends, clean=self.clean, search=search)

    def random(self, count: int) -> List[Dict[str, Any]]:
        import secrets
        return self.songs(M.shuffled(self.conn, self.friends, seed=secrets.token_hex(8), place=0, count=count,
                                     clean=self.clean)[0]) if count > 0 else []

    # ── one of theirs ──
    def _whose(self, n: int) -> Tuple[Optional[Dict[str, Any]], int]:
        fid, ident = split(n)
        return next((f for f in self.every if f["id"] == fid), None), ident

    def artist(self, n: int) -> Optional[Dict[str, Any]]:
        friend, ident = self._whose(n)
        got = M.artist(self.conn, friend, ident, clean=self.clean) if friend else None
        if got is None:
            return None
        albums = [self._album({**a, "artist_name": got["name"], "artist_id": ident}) for a in got["albums"]]
        return {**self._artist({**got, "album_count": len(albums)}), "album": albums}

    def by_artist(self, name: str) -> List[Dict[str, Any]]:
        return [self._album(a) for a in M.by_artist(self.conn, self.friends, name, clean=self.clean)] if self.friends else []

    def album(self, n: int, own_songs) -> Optional[Dict[str, Any]]:
        """an album there with its songs. ``own_songs(ids)``: the entries of
        the ones that are here too, which are the ones that play"""
        friend, ident = self._whose(n)
        got = M.album(self.conn, friend, ident, clean=self.clean) if friend else None
        if got is None:
            return None
        common = {"friend": friend, "album_title": got["title"], "album_id": ident, "artist_id": got["artist_id"],
                  "year": got["year"]}
        theirs = iter(self.songs([{**s, **common} for s in got["songs"] if s["track_id"] is None]))
        mine = {s["id"]: s for s in own_songs([s["track_id"] for s in got["songs"] if s["track_id"] is not None])}
        songs = [next(theirs) if s["track_id"] is None else mine.get(L.sid(L.TRACK, s["track_id"])) for s in got["songs"]]
        songs = [s for s in songs if s]
        return {**self._album(got, songs=songs), "song": songs}

    def named(self, n: int) -> Optional[Dict[str, Any]]:
        """what one of their songs is called, to file it under"""
        friend, ident = self._whose(n)
        r = self.conn.execute(
            "SELECT title, artist, album, duration_ms, number, disc, year FROM friend_songs WHERE friend_id = ? "
            f"AND song_id = ?{' AND explicit = 0' if self.clean else ''}",  # noqa: S608 - our words
            (friend["id"], ident)).fetchone() if friend else None
        return dict(zip(("title", "artist", "album", "duration_ms", "track_number", "disc_number", "release_year"), r,
                        strict=True)) if r else None

    def called(self, kind: str, n: int) -> str:
        """the artist of one of their artists or albums"""
        friend, ident = self._whose(n)
        got = (M.artist if kind == ARTIST else M.album)(self.conn, friend, ident, clean=self.clean) if friend else None
        return (got["name"] if kind == ARTIST else got["artist_name"]) if got else ""

    def songs_of(self, artist: str, count: int) -> List[Dict[str, Any]]:
        """some of their songs by an artist, in no order"""
        import random

        from core.text.normalize import artist_name_key
        key = artist_name_key(artist)
        rows = M.listed(self.conn, "songs", self.friends, limit=500, clean=self.clean, more="a.artist_key = ?",
                        more_args=(key,)) if key and count > 0 else []
        return self.songs(random.sample(rows, min(count, len(rows))))

    def links(self, songs: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        """where songs that aren't here are at a friend's: the album, artist and
        picture there, {} for one nobody has"""
        if not self.every or not songs:
            return [{} for _ in songs]
        out = []
        for at in M.find_each(self.conn, self.every, songs, clean=self.clean):
            fid = at["friend"]["id"] if at else 0
            album = L.sid(ALBUM, number(fid, at["album_id"])) if at and at["album_id"] else None
            artist = L.sid(ARTIST, number(fid, at["artist_id"])) if at and at["artist_id"] else None
            out.append({k: v for k, v in (("albumId", album), ("coverArt", album), ("artistId", artist)) if v} if at else {})
        return out

    def picture(self, kind: str, n: int) -> Optional[Tuple[int, str]]:
        """(the friend, the path of the picture there)"""
        friend, ident = self._whose(n)
        return (friend["id"], f"/api/library/v2/artwork/{'album' if kind == ALBUM else 'artist'}/{ident}") if friend else None


__all__ = ["Friends", "ARTIST", "ALBUM", "SONG", "folder_of", "number", "split"]
