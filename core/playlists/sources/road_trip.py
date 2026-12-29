"""Road Trip PlaylistSource adapter (Google Maps directions URL -> playlist)."""

from __future__ import annotations

import hashlib
from typing import List, Optional

from core.playlists.road_trip import build_road_trip_playlist, is_google_maps_directions_url
from core.playlists.sources.base import (
    NormalizedTrack,
    PlaylistDetail,
    PlaylistMeta,
    PlaylistSource,
    SOURCE_ROAD_TRIP,
)


class RoadTripPlaylistSource(PlaylistSource):
    name = SOURCE_ROAD_TRIP
    supports_listing = False
    supports_refresh = False
    requires_auth = False

    def is_authenticated(self) -> bool:
        return True

    def list_playlists(self) -> List[PlaylistMeta]:
        return []

    def get_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        if not is_google_maps_directions_url(playlist_id):
            return None
        payload = build_road_trip_playlist(playlist_id)
        tracks = [
            NormalizedTrack(
                position=idx,
                track_name=t["title"],
                artist_name=t["artist"],
                duration_ms=int(t.get("duration_ms") or 0),
                source_track_id=t.get("recording_mbid") or hashlib.sha1(
                    f"{t['artist']}|{t['title']}".encode("utf-8")
                ).hexdigest()[:16],
                needs_discovery=True,
                extra={
                    "recording_mbid": t.get("recording_mbid", ""),
                    "artist_mbid": t.get("artist_mbid", ""),
                    "place": t.get("place", ""),
                    "reason": t.get("reason", ""),
                },
            )
            for idx, t in enumerate(payload.get("tracks") or [], start=1)
        ]
        stable_id = "trip:" + hashlib.sha1(payload["source_url"].encode("utf-8")).hexdigest()[:16]
        meta = PlaylistMeta(
            source=SOURCE_ROAD_TRIP,
            source_playlist_id=stable_id,
            name=payload["name"],
            track_count=len(tracks),
            owner="Road Trip",
            description=payload["description"],
            source_url=payload["source_url"],
            extra={
                "duration_s": payload["duration_s"],
                "origin": payload["origin"],
                "destination": payload["destination"],
            },
        )
        return PlaylistDetail(meta=meta, tracks=tracks)

    def refresh_playlist(self, playlist_id: str) -> Optional[PlaylistDetail]:
        return self.get_playlist(playlist_id)
