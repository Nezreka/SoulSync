"""a library track: its best file on this box, else the media server's
stream (navidrome/subsonic hand one out; plex and jellyfin music is read
from disk).

whether the profile may play it is core/connect/may_play.may_play_track,
the same answer subsonic and paired apps get: a live file in the
profile's library, and not explicit for a profile that hides explicit
music. this module only finds the bytes.
"""

from __future__ import annotations

from typing import Any, Optional

from core.player.playable import Refused, Source
from core.player.sources import audio_mime
from utils.logging_config import get_logger

logger = get_logger("player.music")


_LOSSLESS_FORMATS = frozenset({"flac", "alac", "wav", "aiff", "aif", "ape", "wv", "dsf", "dff", "pcm"})


def _audio_info(
    fmt: Optional[str],
    bitrate: Optional[int],
    sample_rate: Optional[int],
    bit_depth: Optional[int],
    size_bytes: Optional[int],
    quality_tier: Optional[str],
) -> dict:
    """Compact audio technical spec surfaced on /api/player/playable/track/<id>
    for Now Playing's quality chip and Stats for Nerds."""
    clean_fmt = (str(fmt or "").strip().lstrip(".").upper()) or None
    br_kbps = None
    if bitrate:
        try:
            raw_br = int(bitrate)
            br_kbps = round(raw_br / 1000) if raw_br > 10_000 else raw_br
        except (TypeError, ValueError):
            br_kbps = None
    lossless = bool(
        quality_tier == "lossless"
        or (clean_fmt and clean_fmt.lower() in _LOSSLESS_FORMATS)
    )
    return {
        "format": clean_fmt,
        "bitrate_kbps": br_kbps,
        "sample_rate": int(sample_rate) if sample_rate else None,
        "bit_depth": int(bit_depth) if bit_depth else None,
        "size_bytes": int(size_bytes) if size_bytes else None,
        "quality_tier": quality_tier or ("lossless" if lossless else None),
        "lossless": lossless,
    }


def _track_files(conn, track_id: int):
    """the track's imported files, best first (lossless, then bitrate)"""
    return conn.execute("""
        SELECT f.path, f.format, f.bitrate, t.duration, f.id,
               f.sample_rate, f.bit_depth, f.size, f.quality_tier
        FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id
        WHERE t.id = ? AND COALESCE(f.import_status, 'imported') = 'imported'
        ORDER BY CASE WHEN f.quality_tier = 'lossless' THEN 0 ELSE 1 END,
                 COALESCE(f.bitrate, 0) DESC
    """, (track_id,)).fetchall()


def _scope():
    """the library the profile plays from (its own, or the shared one)"""
    from core.library_scope import library_scope_for_profile
    from core.player.playable import current_profile_id
    return library_scope_for_profile(current_profile_id())


def _on_disk(stored: str) -> Optional[str]:
    from core.settings import config_manager
    from core.library.path_resolver import resolve_library_file_path
    return resolve_library_file_path(stored, config_manager=config_manager)


def _server_stream(conn, track_id: int) -> Optional[str]:
    """the active media server's own stream url for this track, when its
    client builds one (navidrome / subsonic)"""
    from core.settings import config_manager
    from core.media_server.engine import get_media_server_engine
    server = config_manager.get_active_media_server()
    client = get_media_server_engine().client(server)
    build = getattr(client, "build_stream_url", None)
    if not callable(build):
        return None
    row = conn.execute(
        "SELECT server_id FROM lib2_media_server_mappings "
        "WHERE entity_type = 'track' AND entity_id = ? AND server_source = ? LIMIT 1",
        (track_id, server)).fetchone()
    return build(str(row[0])) if row and row[0] else None


_CLEAN_ONLY_APPS = frozenset({"timesync"})


def _is_clean_only_device() -> bool:
    """Apps in ``_CLEAN_ONLY_APPS`` (e.g. TimeSync) are unconditionally
    non-explicit regardless of the paired profile's settings."""
    try:
        from flask import g, has_request_context
        if has_request_context():
            dev = getattr(g, "device", None) or {}
            if str(dev.get("app") or "").strip().lower() in _CLEAN_ONLY_APPS:
                return True
    except Exception:  # noqa: BLE001
        pass
    return False


def hides_explicit() -> bool:
    """the profile hides explicit music: its permission, else its legacy
    restriction (the same two the music side's content guard reads).
    unreadable is hidden: a kids guard fails closed."""
    if _is_clean_only_device():
        return True
    try:
        from core.permissions import restricted
        if restricted("music.hide_explicit"):
            return True
        from core.content_filter import current_restrictions
        return bool(current_restrictions().get("hide_explicit"))
    except Exception:  # noqa: BLE001 - said out loud: a silent fail-closed refused every track once
        logger.exception("player: couldn't read whether this profile hides explicit music")
        return True


def _from_files(files, track_id: int) -> Optional[Source]:
    """the first of ``files`` that is on disk, as the source to play"""
    if not files:
        return None
    duration = (files[0][3] or 0) / 1000 or None
    for stored, fmt, bitrate, _, file_id, sample_rate, bit_depth, size_bytes, quality_tier in files:
        local = _on_disk(stored)
        if local:
            # the file's id stays server side: its loudness is looked up by it
            return Source(
                "file",
                audio_mime(local),
                path=local,
                duration=duration,
                extra={
                    "audio": _audio_info(fmt, bitrate, sample_rate, bit_depth, size_bytes, quality_tier)
                },
                private={"file_id": file_id, "track_id": track_id,
                         "song_facts": (file_id, fmt, bitrate, sample_rate, bit_depth, size_bytes, quality_tier)},
            )
    return None


def _better_twin(conn, db, track_id: int, scope, hide: bool) -> Optional[int]:
    from core.connect.may_play import may_play_track
    from core.library2.best_copy import better_twin
    try:
        return better_twin(conn, db, track_id,
                           lambda other: may_play_track(conn, other, scope=scope, hide_explicit=hide))
    except Exception:  # noqa: BLE001 - the song asked for still plays
        logger.exception("player: couldn't look for a better copy of track %s", track_id)
        return None


def _twin_label(conn, twin: int) -> dict:
    row = conn.execute(
        "SELECT al.title FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id WHERE t.id = ?",
        (int(twin),)).fetchone()
    return {"track_id": int(twin), "album": (row[0] if row else "") or ""}


def better_copy_file(track_id: Any) -> Optional[dict]:
    """for a player that plays by path (the web music player): the better
    copy's file on disk, {path, track_id, album}, or None (#2679)"""
    from database.music_database import get_database
    try:
        tid = int(track_id)
    except (TypeError, ValueError):
        return None
    db = get_database()
    from core.library2.best_copy import enabled
    if not enabled(db):
        return None
    with db._get_connection() as conn:
        twin = _better_twin(conn, db, tid, _scope(), hides_explicit())
        if twin is None:
            return None
        found = _from_files(_track_files(conn, twin), tid)
        if found is None:
            return None
        return {"path": found.path, **_twin_label(conn, twin)}


def moved_file(track_id: Any, sent: str) -> Optional[str]:
    """for a player that plays by path and kept an old one (a queue saved
    before the files moved): the file the song has on disk now. None while
    ``sent`` is still one of its files, and for a song this profile may not
    play, the same check as locate()"""
    from core.connect.may_play import may_play_track
    from database.music_database import get_database
    try:
        tid = int(track_id)
    except (TypeError, ValueError):
        return None
    with get_database()._get_connection() as conn:
        files = _track_files(conn, tid)
        if any(f[0] == sent for f in files):
            return None
        if not may_play_track(conn, tid, scope=_scope(), hide_explicit=hides_explicit()):
            return None
        found = _from_files(files, tid)
    return found.path if found else None


def locate(item_id: str) -> Source:
    from database.music_database import get_database

    try:
        track_id = int(item_id)
    except ValueError:
        raise Refused(400, "bad_id", "That isn't a track id.") from None
    db = get_database()
    from core.connect.may_play import may_play_track
    with db._get_connection() as conn:
        scope, hide = _scope(), hides_explicit()
        if not may_play_track(conn, track_id, scope=scope, hide_explicit=hide):
            # say which: hidden for this profile, or not in its library
            if hide and may_play_track(conn, track_id, scope=scope, hide_explicit=False):
                raise Refused(403, "restricted", "That track isn't available on this profile.")
            raise Refused(404, "not_found", "That track isn't in your library.")
        # the same recording on another release, in better quality (#2679):
        # its file plays, the song asked for stays the song
        twin = _better_twin(conn, db, track_id, scope, hide)
        if twin is not None:
            found = _from_files(_track_files(conn, twin), track_id)
            if found is not None:
                found.extra["better_copy"] = _twin_label(conn, twin)
                return found
        files = _track_files(conn, track_id)
        if not files:
            raise Refused(404, "no_file", "That track has no file.")
        duration = (files[0][3] or 0) / 1000 or None
        found = _from_files(files, track_id)
        if found is not None:
            return found
        url = _server_stream(conn, track_id)
    if url:
        from core.settings import config_manager
        _, fmt0, br0, _, fid0, sr0, bd0, sz0, qt0 = files[0]
        return Source(
            "relay",
            audio_mime(files[0][0]),
            url=url,
            duration=duration,
            extra={
                "via": config_manager.get_active_media_server(),
                "audio": _audio_info(fmt0, br0, sr0, bd0, sz0, qt0),
            },
            private={"file_id": fid0, "track_id": track_id,
                     "song_facts": (fid0, fmt0, br0, sr0, bd0, sz0, qt0)},
        )
    raise Refused(404, "no_file", "SoulSync can't reach that track's file.")
