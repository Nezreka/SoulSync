"""what follows a playlist that was just mirrored, wherever it came from: the
page (POST /api/mirror-playlist) or a file in the watched folder (#3156)."""

from __future__ import annotations

from typing import Any

from utils.logging_config import get_logger

logger = get_logger("playlists.keep_mirror")


def follow_up(database: Any, config: Any, engine: Any, playlist_id: int, *,
              name: str, source: str, count: int, profile_id: int) -> None:
    """its folder, the automations that wait for it, and identifying it. none
    of them can undo the mirror, so none of them raises."""
    # Membership just changed — if organize-by-playlist, rebuild its folder
    # (with prune) so a removed track's symlink is cleaned up now.
    try:
        from core.playlists.materialize_service import rebuild_mirrored_playlist_if_organized
        rebuild_mirrored_playlist_if_organized(database, config, playlist_id, profile_id=profile_id)
    except Exception as e:  # noqa: BLE001
        logger.debug("[Playlist Folder] mirror-time cleanup skipped: %s", e)
    try:
        if engine:
            engine.emit('mirrored_playlist_created', {
                'playlist_name': name,
                'source': source,
                'track_count': str(count),
            })
    except Exception as e:  # noqa: BLE001
        logger.debug("mirrored_playlist_created emit failed: %s", e)
    # identify it in the background, like My Playlists, so it is ready to
    # sync without pressing Identify (core/playlists/auto_identify)
    try:
        from core.playlists import auto_identify
        auto_identify.request_if_unmatched(playlist_id, database.get_mirrored_playlist_tracks(playlist_id))
    except Exception as e:  # noqa: BLE001
        logger.debug("mirror-time identify skipped: %s", e)


__all__ = ["follow_up"]
