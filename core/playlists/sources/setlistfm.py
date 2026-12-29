"""playlists from setlist.fm: one show in the order it was played, or everything
an artist plays on their current tour. the link is the playlist's address, so a
refresh reads it again: a new song on the tour turns up by itself."""

from __future__ import annotations

from typing import List, Optional

from core.concerts_client import (
    fetch_artist_current_tour,
    fetch_setlist_by_id,
    parse_setlistfm_url,
    setlistfm_configured,
)
from core.playlists import source_state
from core.playlists.source_refs import stable_source_track_id
from core.playlists.sources.base import (
    SOURCE_SETLISTFM,
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    PlaylistSource,
)


class SetlistFMPlaylistSource(PlaylistSource):
    name = SOURCE_SETLISTFM
    supports_listing = False
    supports_refresh = True
    requires_auth = False

    def is_authenticated(self) -> bool:
        return setlistfm_configured()

    def list_playlists(self) -> List[PlaylistMeta]:
        return []

    def get_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        link = parse_setlistfm_url(playlist_id)
        if not link:
            return None
        if link["kind"] == "single_show":
            found, key = fetch_setlist_by_id(link["setlist_id"]), f"show:{link['setlist_id']}"
            if found is None:
                source_state.note(source_state.GONE)
        else:
            found = fetch_artist_current_tour(link["artist_slug"], link["artist_code"])
            key = f"tour:{link['artist_code']}"
        if not found:
            return None
        # a cover is by whoever wrote it: that's the recording there is to find
        tracks = [
            NormalizedTrack(position=at, track_name=t["title"], artist_name=t["artist"],
                            source_track_id=stable_source_track_id({"track_name": t["title"], "artist_name": t["artist"]}))
            for at, t in enumerate(found["tracks"], start=1)]
        return PlaylistDetail(tracks=tracks, meta=PlaylistMeta(
            source=SOURCE_SETLISTFM, source_playlist_id=key, name=found["name"], track_count=len(tracks),
            owner=found["artist"], description=link["url"], source_url=link["url"]))

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)
