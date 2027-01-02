"""playlists from soundcloud. the link is the playlist's address, so a refresh
reads it again and a song added there turns up by itself."""

from __future__ import annotations

from typing import List, Optional

from core.playlists import soundcloud_sets, source_state
from core.playlists.sources.base import SOURCE_SOUNDCLOUD, PlaylistDetail, PlaylistMeta, PlaylistSource


class SoundCloudPlaylistSource(PlaylistSource):
    name = SOURCE_SOUNDCLOUD
    supports_listing = False
    supports_refresh = True
    requires_auth = False

    def is_authenticated(self) -> bool:
        return True

    def list_playlists(self) -> List[PlaylistMeta]:
        return []

    def get_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        """``playlist_id`` is the set's link"""
        try:
            found = soundcloud_sets.read(playlist_id)
        except soundcloud_sets.SetGone:
            source_state.note(source_state.HIDDEN)
            return None
        tracks = soundcloud_sets.songs_for_mirror(found)
        return PlaylistDetail(tracks=tracks, meta=PlaylistMeta(
            source=SOURCE_SOUNDCLOUD, source_playlist_id=found["key"], name=found["name"], track_count=len(tracks),
            owner=found["owner"] or None, image_url=found["image_url"], description=found["url"], source_url=found["url"],
            extra={"about": f"By {found['owner']} on SoundCloud." if found["owner"] else None}))

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)
