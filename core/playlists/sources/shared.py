"""a playlist followed on someone else's soulsync server
(core/player/playlist_follows.py). its id is the follow's key; the link itself
is a password and stays with the follow."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional

from core.playlists import source_state
from core.playlists.source_refs import stable_source_track_id
from core.playlists.sources.base import (
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    PlaylistSource,
    SOURCE_SHARED,
)


def _track(song: Mapping[str, Any], position: int) -> NormalizedTrack:
    row = {"track_name": song["title"], "artist_name": song["artist"], "album_name": song["album"]}
    extra: Dict[str, Any] = {}
    spotify = (song.get("ids") or {}).get("spotify_id")
    if spotify:
        extra["spotify_hint"] = {"id": spotify, "name": song["title"], "artists": [song["artist"]]}
    return NormalizedTrack(
        position=position, track_name=song["title"], artist_name=song["artist"], album_name=song["album"] or None,
        duration_ms=song["duration_ms"], extra=extra,
        # by its names. an id of a service comes and goes as the other server
        # matches its songs, and a song with a new id is a new song here
        source_track_id=stable_source_track_id(row))


class SharedPlaylistSource(PlaylistSource):
    name = SOURCE_SHARED
    supports_listing = False
    supports_refresh = True
    requires_auth = False

    def __init__(self, reader: Callable[[str], Optional[Dict[str, Any]]]):
        """``reader(key)``: the list as it stands there, None without a follow.
        raises follow_origin.NotRead"""
        self._reader = reader

    def is_authenticated(self) -> bool:
        return True

    def list_playlists(self) -> List[PlaylistMeta]:
        return []

    def get_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        from core.player.follow_origin import CLAIMED, GONE, NotRead
        try:
            found = self._reader(playlist_id)
        except NotRead as e:
            if e.why not in (GONE, CLAIMED):
                raise
            source_state.note(source_state.GONE if e.why == GONE else source_state.REFUSED)
            return None
        return detail(playlist_id, found) if found else None

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)


def detail(key: str, found: Mapping[str, Any]) -> PlaylistDetail:
    """follow_origin.read_list's answer as a playlist"""
    from core.player.shared_covers import address
    songs = found["songs"]
    cover = found.get("cover")
    return PlaylistDetail(
        meta=PlaylistMeta(source=SOURCE_SHARED, source_playlist_id=key, name=found["name"], track_count=len(songs),
                          description=found["description"] or None,
                          image_url=address(key, cover) if cover else None),
        tracks=[_track(s, n) for n, s in enumerate(songs)])
