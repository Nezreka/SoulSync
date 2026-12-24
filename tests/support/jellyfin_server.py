"""A Jellyfin that behaves like the real one where it matters for song ids.

Read off jellyfin's own source (10.8.13 and 12.4):

- an item's id is made from its type and the lower-cased path of its file
  (LibraryManager.GetNewItemId), so a renamed file is a new item;
- the new item takes the file's creation date as "date added", and "date last
  saved" is when the scan wrote it;
- ``MinDateLastSaved`` is a filter it knows. ``SortBy=DateLastSaved`` is not a
  sort (ItemSortBy), an unknown one is dropped and the answer is unsorted;
- an add to a playlist answers 204 and leaves out every id it has no item for.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

_SORTS = {"SortName", "DateCreated", "DateLastContentAdded", "Album", "AlbumArtist"}


class _Answer:
    def __init__(self, status: int = 204) -> None:
        self.status_code = status


class JellyfinServer:
    def __init__(self) -> None:
        self.songs: Dict[str, Dict[str, Any]] = {}
        self.playlists: Dict[str, List[str]] = {}
        self.asked: List[tuple] = []      # (endpoint, params) of every read
        self.silent = False               # True: no answer to any read

    @staticmethod
    def id_of(kind: str, path: str) -> str:
        return hashlib.md5(f"{kind}{path.lower()}".encode()).hexdigest()

    def scan(self, files, saved: str) -> None:
        """a library scan. ``files``: {path: (title, artist, album, size, created)}"""
        now = {}
        for path, (title, artist, album, size, created) in files.items():
            sid = self.id_of("Audio", path)
            now[sid] = self.songs.get(sid) or {
                "Id": sid, "Name": title, "Path": path, "DateCreated": created, "_saved": saved,
                "Album": album, "AlbumId": self.id_of("MusicAlbum", path.rsplit("/", 1)[0]),
                "ArtistItems": [{"Id": self.id_of("MusicArtist", artist), "Name": artist}],
                "AlbumArtists": [{"Id": self.id_of("MusicArtist", artist), "Name": artist}],
                "RunTimeTicks": 200 * 10_000_000, "IndexNumber": 1, "ParentIndexNumber": 1,
                "MediaSources": [{"Size": size, "Bitrate": 900_000}],
            }
        self.songs = now
        # a song that is gone is gone from the playlists too
        for name, ids in self.playlists.items():
            self.playlists[name] = [i for i in ids if i in now]

    # ── reads ───────────────────────────────────────────────────────────────

    def get(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Any:
        params = dict(params or {})
        self.asked.append((endpoint, params))
        if self.silent:
            return None
        if endpoint == "/Items":
            wanted = str(params.get("Ids") or "").split(",")
            return {"Items": [self._dto(self.songs[i]) for i in wanted if i in self.songs]}
        if endpoint == "/Artists/AlbumArtists":
            names = {a["Id"]: a for song in self.songs.values() for a in song["AlbumArtists"]}
            return {"Items": list(names.values())}
        if endpoint.startswith("/Playlists/"):
            return {"Items": [{"Id": i, "PlaylistItemId": f"{n}-{i}"}
                              for n, i in enumerate(self.playlists.get(endpoint.split("/")[2], []))]}
        if endpoint == "/Users/u/Items":
            return self._items(params)
        if endpoint.startswith("/Users/u/Items/"):
            return self._one(endpoint.rsplit("/", 1)[1])
        return None

    def _one(self, item_id: str) -> Optional[Dict[str, Any]]:
        for song in self.songs.values():
            if song["AlbumId"] == item_id:
                return {"Id": item_id, "Name": song["Album"], "Type": "MusicAlbum",
                        "AlbumArtists": song["AlbumArtists"], "ArtistItems": song["AlbumArtists"]}
            for artist in song["AlbumArtists"]:
                if artist["Id"] == item_id:
                    return {"Id": item_id, "Name": artist["Name"], "Type": "MusicArtist"}
        return None

    def _items(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if params.get("IncludeItemTypes") != "Audio":
            return {"Items": []}
        parent = params.get("ParentId")
        found = ([self.songs[i] for i in self.playlists[parent] if i in self.songs]
                 if parent in self.playlists else list(self.songs.values()))
        since = params.get("MinDateLastSaved")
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

    # ── playlist writes ─────────────────────────────────────────────────────

    def post(self, url, params=None, headers=None, timeout=None, json=None):
        name = url.split("/Playlists/")[1].split("/")[0]
        self.playlists[name] = self.playlists.get(name, []) + [
            i for i in str((params or {}).get("Ids") or "").split(",") if i in self.songs]
        return _Answer(204)

    def delete(self, url, params=None, headers=None, timeout=None):
        name = url.split("/Playlists/")[1].split("/")[0]
        gone = set(str((params or {}).get("EntryIds") or "").split(","))
        self.playlists[name] = [i for n, i in enumerate(self.playlists.get(name, []))
                                if f"{n}-{i}" not in gone]
        return _Answer(204)

    def client(self, monkeypatch, playlist: str = "PL"):
        """SoulSync's own client, talking to this server"""
        import requests

        from core.jellyfin_client import JellyfinClient
        client = JellyfinClient()
        client.base_url, client.api_key, client.user_id = "http://jf", "k", "u"
        client.music_library_id = "music"
        client.ensure_connection = lambda: True
        client.is_connected = lambda: True
        client._make_request = self.get
        self.playlists.setdefault(playlist, [])
        client.get_playlist_by_name = lambda name: type("P", (), {"id": playlist, "title": name})()
        client.get_playlist_by_id = lambda pid: type("P", (), {"id": pid, "title": "mix"})()
        monkeypatch.setattr(requests, "post", self.post)
        monkeypatch.setattr(requests, "delete", self.delete)
        monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: False)
        return client


__all__ = ["JellyfinServer"]
