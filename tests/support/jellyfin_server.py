"""A Jellyfin for the tests, as SoulSync meets it: over http, with an api key.

Read off jellyfin's own source (10.8.13 to 12.4) and held against real servers
of 10.8.13, 10.9.11, 10.10.7, 10.11.11 and 12.4 (Dec 2026). ``version`` picks
the one it is:

                                    10.8  10.9  10.10  10.11  12    emby
    takes tracks off a playlist     yes   400   400    yes    yes   yes
    a track that is on it already   an add leaves it out      goes on twice
    an entry's id                   its own     the track's   ...   its own
    private playlists               no    yes   yes    yes    yes   doesn't say
    MinDateLastSaved                none  500   500    works  works works

and on all of them:

- an item's id is made from its type and the lower-cased path of its file
  (LibraryManager.GetNewItemId), so a renamed file is a new item, and a
  playlist made again in the same folder is the same item;
- the new item takes the file's creation date as "date added", and "date last
  saved" is when the scan wrote it;
- ``SortBy=DateLastSaved`` is not a sort (ItemSortBy): an unknown one is
  dropped and the answer is unsorted;
- an add to a playlist answers 204 and leaves out every id it has no item for;
- moving an entry, and asking for one playlist, want a signed in user;
- a picture is taken as base64 text only;
- a playlist file in a music folder is a playlist that belongs to nobody.
  deleting it deletes the file.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

VERSIONS = ("10.8", "10.9", "10.10", "10.11", "12")
SERVERS = (*VERSIONS, "emby")

ME, KIM, LEE = "u", "kim", "lee"
HOME = "/config/data/playlists"

_SORTS = {"SortName", "DateCreated", "DateLastContentAdded", "Album", "AlbumArtist"}


class _Answer:
    def __init__(self, status: int = 204, body: Any = None, content: bytes = b"",
                 headers: Optional[Dict[str, str]] = None) -> None:
        self.status_code, self._body, self.content = status, body, content
        self.ok, self.text, self.headers = status < 400, "", headers or {}

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("no body")
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


class Playlist:
    def __init__(self, pid: str, name: str, path: str, owner: Optional[str], public: bool, shared) -> None:
        self.id, self.name, self.path, self.owner = pid, name, path, owner
        self.public, self.shared = public, list(shared)      # may see it, not write it
        self.entries: List[tuple] = []                       # [(item id, entry id)]
        self.overview: Optional[str] = None
        self.tags: List[str] = []
        self.hearts: set = set()
        self.cover: Optional[tuple] = None                   # (where jellyfin keeps it, content)

    @property
    def tracks(self) -> List[str]:
        return [item for item, _entry in self.entries]

    def seen_by(self, user: Any) -> bool:
        return self.public or user == self.owner or user in self.shared

    def looks(self) -> tuple:
        """all of it a listener would notice, its tracks aside"""
        return (self.name, self.overview, self.tags, self.hearts, self.cover and self.cover[1],
                self.owner, self.public, self.shared)


class JellyfinServer:
    def __init__(self, version: str = "10.11") -> None:
        self.version, self.emby = version, version == "emby"
        number = (0,) if self.emby else tuple(int(n) for n in version.split("."))
        self.takes_off = number not in ((10, 9), (10, 10))
        self.takes_twice = self.emby or number >= (12,)
        self.own_entry_ids = self.emby or number < (10, 10)
        self.private_playlists = not self.emby and number >= (10, 9)
        self.saved_filter = {(10, 8): "none", (10, 9): "500", (10, 10): "500"}.get(number, "works")
        self.users = [ME, KIM, LEE]
        self.songs: Dict[str, Dict[str, Any]] = {}
        self.playlists: Dict[str, Playlist] = {}              # by id
        self.files_deleted: List[str] = []
        self.pictures: Dict[str, bytes] = {}                  # "<item id>/<image>" of songs, albums, artists
        self.web: Dict[str, bytes] = {}                       # pictures elsewhere, by url
        self.asked: List[tuple] = []                          # (endpoint, params) of every read
        self.writes: List[tuple] = []                         # (what, playlist id, item ids or entry ids)
        self.silent = False                                   # True: no answer to any read
        # {what: status}, or a list for one answer after another (None: it is
        # taken). 0 is no answer. what: read add remove make delete picture
        self.refuse: Dict[str, Any] = {}
        # the next removal is written over by a refresh that still had the old list
        self.forgets_a_removal = False
        self._count = 0

    @staticmethod
    def id_of(kind: str, path: str) -> str:
        return hashlib.md5(f"{kind}{path.lower()}".encode()).hexdigest()

    def _id(self, kind: str, path: str) -> str:
        made = self.id_of(kind, path)
        return str(int(made[:10], 16)) if self.emby else made

    # ── what is on it ───────────────────────────────────────────────────────

    def scan(self, files, saved: str) -> None:
        """a library scan. ``files``: {path: (title, artist, album, size, created)}"""
        now = {}
        for path, (title, artist, album, size, created) in files.items():
            sid = self._id("Audio", path)
            now[sid] = self.songs.get(sid) or {
                "Id": sid, "Name": title, "Path": path, "DateCreated": created, "_saved": saved,
                "Type": "Audio", "Album": album, "AlbumId": self._id("MusicAlbum", path.rsplit("/", 1)[0]),
                "ArtistItems": [{"Id": self._id("MusicArtist", artist), "Name": artist}],
                "AlbumArtists": [{"Id": self._id("MusicArtist", artist), "Name": artist}],
                "RunTimeTicks": 200 * 10_000_000, "IndexNumber": 1, "ParentIndexNumber": 1,
                "MediaSources": [{"Size": size, "Bitrate": 900_000}],
            }
        self.songs = now
        # a song that is gone is gone from the playlists too
        for playlist in self.playlists.values():
            playlist.entries = [e for e in playlist.entries if e[0] in now]

    def add_songs(self, count: int, kind: str = "Audio") -> List[str]:
        """so many more songs, their ids. named backwards: the first added is
        the last by name, so an order that comes from a sort is seen"""
        start = len(self.songs)
        for n in range(start, start + count):
            path = f"/media/Artist/Album/{n:04d}.flac"
            sid = self._id(kind, path)
            self.songs[sid] = {"Id": sid, "Name": f"Song {9999 - n:04d}", "Path": path, "Type": kind,
                               "AlbumId": "", "ArtistItems": [], "AlbumArtists": [], "_saved": ""}
        return list(self.songs)[start:]

    def add_playlist(self, name: str, items=(), *, owner: Optional[str] = ME, public: bool = False,
                     shared=(), path: Optional[str] = None) -> Playlist:
        """a playlist that is there already. ``path``: the file it was read from"""
        if path is None:
            folder = name
            while f"{HOME}/{folder}" in {p.path for p in self.playlists.values()}:
                folder += "1"
            path = f"{HOME}/{folder}"
        everybody = public or not self.private_playlists or owner is None
        made = Playlist(self._id("Playlist", path), name, path, owner, everybody, () if everybody else shared)
        self.playlists[made.id] = made
        self._put_on(made, items)
        return made

    def playlist(self, name: str) -> Playlist:
        """the one playlist with this name"""
        one, = [p for p in self.playlists.values() if p.name == name]
        return one

    def tracks(self, name: str) -> List[str]:
        return self.playlist(name).tracks

    def _put_on(self, playlist: Playlist, items) -> None:
        for item in items:
            if item not in self.songs or (not self.takes_twice and item in playlist.tracks):
                continue
            self._count += 1
            playlist.entries.append((item, f"{self._count:032d}" if self.own_entry_ids else item))

    # ── http ────────────────────────────────────────────────────────────────

    def _refused(self, what: str) -> Optional[int]:
        said = self.refuse.get(what)
        if isinstance(said, list):
            said = said.pop(0) if said else None
        if said == 0:
            import requests
            raise requests.exceptions.ReadTimeout("no answer")
        return said

    def http_get(self, url, params=None, headers=None, timeout=None):
        if url in self.web:
            return _Answer(200, content=self.web[url], headers={"Content-Type": "image/webp"})
        endpoint, params = urlsplit(url).path, dict(params or {})
        self.asked.append((endpoint, params))
        if self.silent:
            import requests
            raise requests.exceptions.ConnectionError("no answer")
        parts = endpoint.strip("/").split("/")
        if parts[0] == "Playlists" and parts[2:] == ["Items"]:
            refused = self._refused("read")
            if refused:
                return _Answer(refused)
        if parts[0] == "Items" and parts[2:] == ["Images", "Primary"]:
            cover = self.playlists[parts[1]].cover if parts[1] in self.playlists else None
            return _Answer(200, content=cover[1], headers={"Content-Type": "image/png"}) if cover else _Answer(404)
        body = self._read(parts, params)
        return body if isinstance(body, _Answer) else _Answer(404 if body is None else 200, body)

    def _read(self, parts: List[str], params: Dict[str, Any]) -> Any:
        if parts == ["Items"]:
            wanted, user = str(params.get("Ids") or "").split(","), params.get("UserId")
            return {"Items": [d for d in (self._one(i, user) for i in wanted) if d]}
        if parts == ["Users"]:
            return [{"Id": user, "Name": user} for user in self.users]
        if parts == ["Artists", "AlbumArtists"]:
            names = {a["Id"]: a for song in self.songs.values() for a in song["AlbumArtists"]}
            return {"Items": list(names.values())}
        if parts[0] == "Playlists" and parts[2:] == ["Items"]:
            playlist = self.playlists.get(parts[1])
            if playlist is None or not playlist.seen_by(params.get("UserId")):
                return None
            start = int(params.get("StartIndex") or 0)
            shown = playlist.entries[start:start + int(params.get("Limit") or len(playlist.entries) or 1)]
            return {"Items": [{**self._dto(self.songs[i]), "PlaylistItemId": e} for i, e in shown]}
        if parts[0] == "Items" and parts[2:] == ["Images"]:
            playlist = self.playlists.get(parts[1])
            if playlist is None:
                return None
            return [{"ImageType": "Primary", "Path": playlist.cover[0]}] if playlist.cover else []
        if parts[0] == "Users" and parts[2:3] == ["Items"]:
            return self._items(parts[1], params) if len(parts) == 3 else self._one(parts[3], parts[1])
        return None                             # /Playlists/{id} too: it wants a signed in user

    def _one(self, item_id: str, user: Any) -> Optional[Dict[str, Any]]:
        if item_id in self.songs:
            return self._dto(self.songs[item_id])
        playlist = self.playlists.get(item_id)
        if playlist is not None:
            return {"Id": playlist.id, "Name": playlist.name, "Type": "Playlist", "Path": playlist.path,
                    "Overview": playlist.overview, "Tags": list(playlist.tags),
                    "ChildCount": len(playlist.entries),
                    "UserData": {"IsFavorite": user in playlist.hearts}} if playlist.seen_by(user) else None
        for song in self.songs.values():
            if song["AlbumId"] == item_id:
                return {"Id": item_id, "Name": song["Album"], "Type": "MusicAlbum",
                        "AlbumArtists": song["AlbumArtists"], "ArtistItems": song["AlbumArtists"]}
            for artist in song["AlbumArtists"]:
                if artist["Id"] == item_id:
                    return {"Id": item_id, "Name": artist["Name"], "Type": "MusicArtist"}
        return None

    def _items(self, user: str, params: Dict[str, Any]) -> Any:
        if params.get("IncludeItemTypes") == "Playlist":
            return {"Items": [d for d in (self._one(i, user) for i in self.playlists) if d]}
        if params.get("IncludeItemTypes") != "Audio":
            return {"Items": []}
        found = [s for s in self.songs.values() if s["Type"] == "Audio"]
        since = params.get("MinDateLastSaved")
        if since and self.saved_filter != "works":
            return _Answer(500) if self.saved_filter == "500" else {"Items": []}
        since = since or params.get("MinDateLastSavedForUser")
        if since:
            found = [s for s in found if s["_saved"] >= since]
        term = str(params.get("SearchTerm") or "").lower()
        if term:
            found = [s for s in found if term in s["Name"].lower()]
        sort = params.get("SortBy")
        if sort in _SORTS:
            key = "Name" if sort == "SortName" else sort
            found.sort(key=lambda s: str(s.get(key) or ""), reverse=params.get("SortOrder") == "Descending")
        start = int(params.get("StartIndex") or 0)
        limit = int(params.get("Limit") or len(found) or 1)
        return {"Items": [self._dto(s) for s in found[start:start + limit]]}

    @staticmethod
    def _dto(song: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in song.items() if not k.startswith("_")}

    def http_post(self, url, params=None, headers=None, timeout=None, json=None, data=None):
        parts, params = urlsplit(url).path.strip("/").split("/"), dict(params or {})
        if parts == ["Playlists"]:
            return self._make(json)
        if parts[0] == "Playlists" and parts[2:] == ["Items"]:
            ids = [i for i in str(params.get("Ids") or "").split(",") if i]
            self.writes.append(("add", parts[1], ids))
            refused, playlist = self._refused("add"), self.playlists.get(parts[1])
            if refused:
                return _Answer(refused)
            if playlist is None or not playlist.seen_by(params.get("UserId")):
                return _Answer(404)
            if self.private_playlists and playlist.owner != params.get("UserId"):
                return _Answer(403)
            self._put_on(playlist, ids)
            return _Answer(204)
        if parts[0] == "Playlists":
            self.writes.append(("move", parts[1], parts[3:]))
            return _Answer(400)                                 # no user behind an api key
        if parts[0] == "Users" and parts[2] == "FavoriteItems":
            self.playlists[parts[3]].hearts.add(parts[1])
            return _Answer(200, {})
        if parts[0] == "Items" and parts[2:3] == ["Images"]:
            return self._picture(parts[1], "/".join(parts[3:]), data)
        if parts[0] == "Items" and len(parts) == 2 and parts[1] in self.playlists:
            playlist = self.playlists[parts[1]]
            playlist.name, playlist.overview = json["Name"], json.get("Overview")
            playlist.tags = list(json.get("Tags") or [])
            return _Answer(204)
        return _Answer(404)

    def _make(self, body: Dict[str, Any]) -> _Answer:
        self.writes.append(("make", body["Name"], []))
        refused = self._refused("make")
        if refused:
            return _Answer(refused)
        made = self.add_playlist(body["Name"], owner=body["UserId"], public=body.get("IsPublic", True),
                                 shared=[u["UserId"] for u in body.get("Users") or []])
        return _Answer(200, {"Id": made.id})

    def _picture(self, item_id: str, image: str, data: Any) -> _Answer:
        refused = self._refused("picture")
        if refused:
            return _Answer(refused)
        try:
            content = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return _Answer(500)
        if item_id in self.playlists:
            playlist = self.playlists[item_id]
            playlist.cover = (f"{playlist.path}/folder.png", content)
        else:
            self.pictures[f"{item_id}/{image}"] = content
        return _Answer(204)

    def http_delete(self, url, params=None, headers=None, timeout=None):
        parts = urlsplit(url).path.strip("/").split("/")
        playlist = self.playlists.get(parts[1])
        if parts[0] == "Items":
            import requests
            self.writes.append(("delete", parts[1], []))
            try:
                refused = self._refused("delete")
            except requests.exceptions.ReadTimeout:
                if playlist is not None:
                    self._delete(playlist)      # not answered, but done all the same
                raise
            if refused or playlist is None:
                return _Answer(refused or 404)
            self._delete(playlist)
            return _Answer(204)
        gone = str((params or {}).get("EntryIds") or "").split(",")
        self.writes.append(("remove", parts[1], gone))
        refused = self._refused("remove")
        if refused or not self.takes_off:
            return _Answer(refused or 400)
        if playlist is None:
            return _Answer(404)
        if self.forgets_a_removal:
            self.forgets_a_removal = False
            return _Answer(204)
        playlist.entries = [e for e in playlist.entries if e[1] not in gone]
        return _Answer(204)

    def _delete(self, playlist: Playlist) -> None:
        del self.playlists[playlist.id]
        if not playlist.path.startswith(HOME):
            self.files_deleted.append(playlist.path)

    # ── soulsync's side ─────────────────────────────────────────────────────

    def client(self, monkeypatch, *, backups: bool = False):
        """SoulSync's own client, talking to this server"""
        import requests

        from core.jellyfin_client import JellyfinClient
        client = JellyfinClient()
        client.base_url, client.api_key, client.user_id = "http://jf", "k", ME
        client.music_library_id = "7" if self.emby else "music"
        client.ensure_connection = lambda: True
        client.is_connected = lambda: True
        client._TRY_AGAIN = (0, 0, 0)
        monkeypatch.setattr(requests, "get", self.http_get)
        monkeypatch.setattr(requests, "post", self.http_post)
        monkeypatch.setattr(requests, "delete", self.http_delete)
        monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: backups)
        return client


__all__ = ["HOME", "KIM", "LEE", "ME", "SERVERS", "VERSIONS", "JellyfinServer", "Playlist"]
