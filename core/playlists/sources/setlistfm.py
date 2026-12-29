"""Setlist.fm URL & Current-Tour live-sync PlaylistSource adapter."""

from __future__ import annotations

import hashlib
from typing import List, Optional

from core.concerts_client import (
    fetch_artist_current_tour,
    fetch_setlist_by_id,
    parse_setlistfm_url,
    setlistfm_configured,
)
from core.playlists.sources.base import (
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    PlaylistSource,
    SOURCE_SETLISTFM,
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
        parsed = parse_setlistfm_url(playlist_id)
        if not parsed:
            return None
        if parsed["kind"] == "single_show":
            payload = fetch_setlist_by_id(parsed["setlist_id"])
            stable_id = f"show:{parsed['setlist_id']}"
        else:
            payload = fetch_artist_current_tour(parsed["artist_slug"])
            stable_id = f"tour:{parsed['artist_code']}"
        if not payload:
            return None

        tracks = [
            NormalizedTrack(
                position=idx,
                track_name=t["title"],
                artist_name=t["artist"],
                source_track_id=hashlib.sha1(f"{t['artist']}|{t['title']}".encode("utf-8")).hexdigest()[:16],
                needs_discovery=True,
                extra={
                    "is_cover": t.get("is_cover", False),
                    "performed_by": t.get("performed_by", ""),
                    "artist_mbid": t.get("artist_mbid", ""),
                },
            )
            for idx, t in enumerate(payload.get("tracks") or [], start=1)
        ]
        meta = PlaylistMeta(
            source=SOURCE_SETLISTFM,
            source_playlist_id=stable_id,
            name=str(payload.get("name") or "Setlist.fm Playlist"),
            track_count=len(tracks),
            owner=str(payload.get("artist") or "setlist.fm"),
            description=str(payload.get("tour") or ""),
            source_url=parsed["url"],
            extra={"kind": parsed["kind"]},
        )
        return PlaylistDetail(meta=meta, tracks=tracks)

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)
