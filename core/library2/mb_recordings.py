"""What MusicBrainz says a recording id is: the scoped fetcher MBID Mismatch asks.

The answer is stored as a provider snapshot of the track (provider
``musicbrainz``, scope ``recording``) for the id it was asked about, so the
next run, and any other reader, has it without asking again. A stored answer
is used while it is younger than ``RECHECK_DAYS`` and names the same id. A
mirror that does not know an id may only be behind replication: that is no
answer, and nothing is stored.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.mb_recordings")

SCOPE = "recording"
PARSER_VERSION = "mb-recording/1"
RECHECK_DAYS = 90


class NoAnswer(Exception):
    """MusicBrainz gave no usable answer this time (a server issue, a mirror
    behind replication): retry later, nothing is stored."""


def _fresh(fetched_at: Any) -> bool:
    try:
        when = datetime.fromisoformat(str(fetched_at).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when < timedelta(days=RECHECK_DAYS)


def stored_recording(conn, track_id: int, mbid: str) -> Optional[Dict[str, Any]]:
    """the stored answer for ``mbid`` on this track: ``{'found', 'title',
    'artist'}``, or None when there is none (or it is stale)."""
    from core.library2.provider_snapshots import get_provider_snapshot
    snapshot = get_provider_snapshot(conn, provider="musicbrainz", entity_type="track",
                                     entity_id=int(track_id), scope=SCOPE)
    if (snapshot is None or snapshot.parser_version != PARSER_VERSION
            or str(snapshot.provider_entity_id or "").casefold() != str(mbid).casefold()
            or not _fresh(snapshot.fetched_at) or not isinstance(snapshot.payload, dict)):
        return None
    return dict(snapshot.payload)


def fetch_recording(conn, track_id: int, mbid: str, client: Any) -> Dict[str, Any]:
    """ask MusicBrainz about ``mbid`` and store the answer for this track.
    Does not commit. Raises ``NoAnswer`` when there is nothing to store."""
    from core.library2.provider_snapshots import record_provider_snapshot
    try:
        recording = client.get_recording(mbid, includes=["artist-credits"], raise_on_error=True)
    except Exception as exc:  # noqa: BLE001 - a server issue is no answer
        raise NoAnswer(f"MusicBrainz server issue: {exc}") from exc
    if not recording:
        from core.musicbrainz_client import _server_settings, is_public_musicbrainz_server
        server_url, _ = _server_settings()
        if not is_public_musicbrainz_server(server_url):
            raise NoAnswer("The recording id is not on the configured mirror; "
                           "retry after replication or verify it against public MusicBrainz.")
        answer = {"found": False, "title": "", "artist": ""}
    else:
        artist = ""
        for credit in recording.get("artist-credit", []) or []:
            if isinstance(credit, dict) and "artist" in credit:
                artist = credit["artist"].get("name", "")
                break
        answer = {"found": True, "title": recording.get("title", "") or "", "artist": artist}
    record_provider_snapshot(conn, provider="musicbrainz", entity_type="track",
                             entity_id=int(track_id), scope=SCOPE,
                             parser_version=PARSER_VERSION, payload=answer, is_complete=True,
                             provider_entity_id=str(mbid))
    return answer


def recording_answer(conn, track_id: int, mbid: str, client: Any) -> Dict[str, Any]:
    """the stored answer, else a fetched and stored one (``NoAnswer``)"""
    return stored_recording(conn, track_id, mbid) or fetch_recording(conn, track_id, mbid, client)


__all__ = ["NoAnswer", "fetch_recording", "recording_answer", "stored_recording"]
