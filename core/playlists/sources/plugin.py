"""playlists out of links a plugin reads. the link is the playlist's address, so
a refresh asks the plugin again, for the person whose playlist it is."""

from __future__ import annotations

import hashlib
from typing import Any, List, Mapping, Optional

from core.playlists import source_state
from core.playlists.source_refs import stable_source_track_id
from core.playlists.sources.base import (
    SOURCE_PLUGIN,
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    PlaylistSource,
)


def key_of(url: str) -> str:
    return "link:" + hashlib.sha256(url.strip().encode()).hexdigest()[:24]


def ref_of(profile: Any, url: str) -> str:
    """what ``get_playlist`` takes: whose it is goes first"""
    return f"{int(profile or 1)} {url}"


def read(db: Any, profile: int, plugin: Mapping[str, Any], url: str) -> PlaylistDetail:
    """raises what the plugin's host raises"""
    from core.plugins import places
    found = places.songs_of_link(db, profile, plugin, url)
    return PlaylistDetail(tracks=[
        NormalizedTrack(position=at, track_name=s["track_name"], artist_name=s["artist_name"],
                        album_name=s["album_name"], duration_ms=s["duration_ms"],
                        source_track_id=stable_source_track_id(s))
        for at, s in enumerate(found["songs"], start=1)],
        meta=PlaylistMeta(source=SOURCE_PLUGIN, source_playlist_id=key_of(url), name=found["name"],
                          track_count=len(found["songs"]), description=url, source_url=url,
                          owner=plugin["manifest"]["name"], extra={"about": found["about"]}))


class PluginPlaylistSource(PlaylistSource):
    name = SOURCE_PLUGIN
    supports_listing = False
    supports_refresh = True
    requires_auth = False

    def is_authenticated(self) -> bool:
        return True

    def list_playlists(self) -> List[PlaylistMeta]:
        return []

    def get_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        from core.plugins import places
        from database.music_database import get_database
        who, _, url = playlist_id.partition(" ")
        db = get_database()
        plugin = places.for_link(db, int(who), url)
        if plugin is None:              # off, gone, or it doesn't take these links any more
            source_state.note(source_state.REFUSED)
            return None
        found = read(db, int(who), plugin, url)
        return found if found.tracks else None

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)
