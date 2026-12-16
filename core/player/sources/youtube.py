"""a youtube video you downloaded, by its video id: the file the download
ledger placed (completed, not pruned), re-rooted like any video file.

a video that isn't downloaded has no file here; the player plays those in
youtube's own embed, which needs nothing from this module.
"""

from __future__ import annotations

from typing import Optional

from core.player.playable import Refused, Source
from utils.logging_config import get_logger

logger = get_logger("player.youtube")

VIDEO_ID_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
# what ffprobe said about each file: duration and the first video and audio
# codecs. a youtube download is never scanned like a library file, so this is
# the only place its codecs are read (without them every youtube file was a "maybe",
# and a roku direct-played opus audio it can't decode: picture, no sound)
_PROBE_CACHE: dict[tuple, dict] = {}
_HDR_TRANSFERS = {"smpte2084": "HDR10", "arib-std-b67": "HLG"}


def _probe(path: str) -> dict:
    """{'duration', 'video_codec', 'audio_codec', 'height', 'dynamic_range'},
    each None when unknown (dynamic_range: 'HDR10' or 'HLG' for youtube's
    HDR uploads). cached by path, size and mtime"""
    import os
    try:
        st = os.stat(path)
        key = (path, st.st_size, int(st.st_mtime))
    except OSError:
        key = (path, None, None)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    facts: dict = {"duration": None, "video_codec": None, "audio_codec": None, "height": None,
                   "dynamic_range": None}
    try:
        import json
        import subprocess
        from core.player import transcode as T
        ffmpeg = T.ffmpeg_path()
        ffprobe = T.ffprobe_for(ffmpeg) if ffmpeg else "ffprobe"
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,height,color_transfer", "-of", "json", path],
            capture_output=True, text=True, errors="replace", timeout=8,
        )
        if out.returncode == 0 and out.stdout:
            data = json.loads(out.stdout)
            raw = (data.get("format") or {}).get("duration")
            if raw is not None and float(raw) > 0:
                facts["duration"] = float(raw)
            for st_ in data.get("streams") or []:
                kind = st_.get("codec_type")
                if kind == "video" and facts["video_codec"] is None and st_.get("codec_name") not in (None, "mjpeg", "png"):
                    facts["video_codec"] = st_.get("codec_name")
                    facts["height"] = st_.get("height")
                    # an HDR upload: converted for an SDR screen it's tone mapped,
                    # for an HDR one it stays HDR
                    facts["dynamic_range"] = _HDR_TRANSFERS.get(st_.get("color_transfer") or "")
                elif kind == "audio" and facts["audio_codec"] is None:
                    facts["audio_codec"] = st_.get("codec_name")
    except Exception as exc:  # noqa: BLE001 - unknown stays None: the verdict says maybe
        logger.debug("ffprobe failed for a youtube file: %s", exc)
    if len(_PROBE_CACHE) > 2048:
        _PROBE_CACHE.clear()
    _PROBE_CACHE[key] = facts
    return facts


def _probe_duration(path: str) -> Optional[float]:
    """the file's length by ffprobe (the video source falls back to it)"""
    return _probe(path)["duration"]


def locate(item_id: str) -> Source:
    from api.video import get_video_db
    from core.video.direct_play import direct_play_verdict, mime_for
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs

    if not (6 <= len(item_id) <= 20) or not set(item_id) <= VIDEO_ID_CHARS:
        raise Refused(400, "bad_id", "That isn't a YouTube video id.")
    db = get_video_db()
    conn = db._get_connection()
    duration: Optional[float] = None
    try:
        row = conn.execute(
            "SELECT dest_path FROM video_download_history "
            "WHERE source = 'youtube' AND outcome = 'completed' AND pruned_at IS NULL "
            "AND media_id = ? AND dest_path IS NOT NULL ORDER BY completed_at DESC LIMIT 1",
            (item_id,)).fetchone()
        if row:
            try:
                drow = conn.execute(
                    "SELECT duration FROM youtube_channel_videos WHERE youtube_id = ? LIMIT 1",
                    (item_id,),
                ).fetchone()
                if drow and drow[0]:
                    val = float(drow[0])
                    if val > 0:
                        duration = val
            except Exception:  # noqa: BLE001, S110
                pass
    finally:
        conn.close()
    if not row:
        raise Refused(404, "not_downloaded", "That video isn't downloaded. It plays from YouTube.")
    local = resolve_video_file_path(row[0], video_base_dirs(db))
    if not local:
        raise Refused(404, "no_file", "SoulSync can't reach that video's file.")
    facts = _probe(local)
    if not duration:
        duration = facts["duration"]
    private = {"video_codec": facts["video_codec"], "audio_codec": facts["audio_codec"],
               "height": facts["height"], "dynamic_range": facts.get("dynamic_range")}
    verdict = direct_play_verdict(local, facts["video_codec"], facts["audio_codec"])
    return Source("file", mime_for(local), path=local, duration=duration, verdict=verdict,
                  private=private)
