"""YouTube download quality profile — deliberately SEPARATE from the main video
quality profile (``core/video/quality_profile.py``).

YouTube is fetched with yt-dlp, not from scene/p2p releases, so the Radarr-style
ladder (Remux / BluRay / WEB-DL, HDR/audio tiers, scene rejects) is meaningless
here. yt-dlp just picks a stream by **resolution + codec + container**, so this
profile is small: a resolution ceiling, a codec preference, an output container,
and two flags (60fps / HDR). The (later-phase) downloader maps these to a yt-dlp
``format`` / ``format_sort`` selection.

Pure normalize/load/save (no DB, no network) so it's unit-tested in isolation.
Persisted as a JSON blob in video.db's ``video_settings['youtube_quality_profile']``.
Isolated — imports only json/typing; the music side never imports it.
"""

from __future__ import annotations

import json
from typing import Any

# Resolution ceiling (yt-dlp height filter). "best" = no cap (take the top stream).
RESOLUTIONS = ("best", "4320p", "2160p", "1440p", "1080p", "720p", "480p", "360p")
CODECS = ("any", "av1", "vp9", "h264")       # SOFT preference; "any" = let yt-dlp pick best
CONTAINERS = ("mp4", "mkv", "webm")          # yt-dlp --merge-output-format


def default_profile() -> dict:
    """Sensible default: 1080p ceiling, yt-dlp's best codec, mp4 (most compatible),
    prefer 60fps, SDR (HDR off — washes out on non-HDR displays)."""
    return {
        "version": 1,
        "max_resolution": "1080p",
        "video_codec": "any",
        "container": "mp4",
        "prefer_60fps": True,
        "allow_hdr": False,
    }


def normalize(raw: Any) -> dict:
    """Coerce a stored/posted profile to a valid shape, filling gaps from the
    default. Unknown keys dropped; invalid values fall back. Never raises."""
    d = default_profile()
    if not isinstance(raw, dict):
        return d
    if raw.get("max_resolution") in RESOLUTIONS:
        d["max_resolution"] = raw["max_resolution"]
    if raw.get("video_codec") in CODECS:
        d["video_codec"] = raw["video_codec"]
    if raw.get("container") in CONTAINERS:
        d["container"] = raw["container"]
    d["prefer_60fps"] = bool(raw.get("prefer_60fps", d["prefer_60fps"]))
    d["allow_hdr"] = bool(raw.get("allow_hdr", d["allow_hdr"]))
    return d


# Resolution → pixel-height ceiling for yt-dlp's ``height<=`` filter. "best" = no cap.
_RES_HEIGHT = {"best": None, "4320p": 4320, "2160p": 2160, "1440p": 1440,
               "1080p": 1080, "720p": 720, "480p": 480, "360p": 360}
# Next standard rung below each <=1080p ceiling: steered avc1 expressions require
# height > floor so a video whose avc1 tops out at 720p while VP9 reaches 1080p
# falls through to 1080p VP9 instead of silently degrading to 720p.
_LOWER_RUNG = {1080: 720, 720: 480, 480: 360, 360: 240}


def format_selection(profile: Any) -> dict:
    """Map a profile to the yt-dlp options the (download) engine passes through:
    ``{format, format_sort, merge_output_format}``. Pure — no DB, no network.

    * For ``mp4`` containers at ceilings ``<=1080p`` under ``any``/``h264`` codec,
      steered ``avc1`` + ``mp4a`` expressions lead — height-gated to the ceiling's
      own rung band (``height>floor``) so avc1 wins only when available at the
      requested tier, never degrading a 1080p ceiling to 720p. Above 1080p YouTube
      serves no h264, so the generic expression leads.
    * The fallback tail picks the smallest rendition above the ceiling
      (``wv*[height>H]``), never an uncapped best (e.g. 8K).
    * When ``allow_hdr`` is False, SDR-or-untagged formats are preferred via
      ``[dynamic_range^=?SDR]`` before falling back to unfiltered formats if a
      video is HDR-only, alongside the soft ``hdr:SDR`` sort rank.
    * Validated against pinned yt-dlp 2026.08.30+.
    """
    p = normalize(profile)
    height = _RES_HEIGHT.get(p["max_resolution"])
    sdr = "" if p["allow_hdr"] else "[dynamic_range^=?SDR]"
    steer_mp4 = bool(
        height and height <= 1080
        and p["container"] == "mp4"
        and p["video_codec"] in ("any", "h264")
    )

    if height:
        parts: list[str] = []
        if steer_mp4:
            floor = _LOWER_RUNG.get(height)
            band = f"[height<={height}][height>{floor}]" if floor else f"[height<={height}]"
            parts.append(f"bv*{band}[vcodec^=avc1]{sdr}+ba[acodec^=mp4a]")
            parts.append(f"bv*{band}[vcodec^=avc1]{sdr}+ba")
            if sdr:
                parts.append(f"bv*{band}[vcodec^=avc1]+ba[acodec^=mp4a]")
        if sdr:
            parts.append(f"bv*[height<={height}]{sdr}+ba")
        parts.append(f"bv*[height<={height}]+ba")
        parts.append(f"b[height<={height}]")
        # closest rendition above the ceiling (smallest height > cap), never 8K
        if sdr:
            parts.append(f"wv*[height>{height}]{sdr}+ba")
        parts.append(f"wv*[height>{height}]+ba")
        parts.append(f"w[height>{height}]")
        fmt = "/".join(parts)
    else:
        fmt = f"bv*{sdr}+ba/bv*+ba/b" if sdr else "bv*+ba/b"

    # resolution leads, the codec only picks between copies of the same
    # height: "vp9" with a 4k ceiling takes vp9 4k, and av1 4k when a video
    # has no vp9 4k, never a vp9 1080p over an av1 4k
    sort: list[str] = ["res:%d" % height if height else "res"]  # the ceiling, else highest
    if p["video_codec"] != "any":
        sort.append("vcodec:%s" % p["video_codec"])     # soft codec preference
    elif steer_mp4:
        sort.extend(["vcodec:h264", "acodec:m4a"])      # tie-breakers for compatible mp4
    if p["prefer_60fps"]:
        sort.append("fps")                               # prefer higher frame rate
    if not p["allow_hdr"]:
        sort.append("hdr:SDR")                           # rank SDR above HDR

    return {"format": fmt, "format_sort": sort, "merge_output_format": p["container"]}


def load(db) -> dict:
    """Read + normalize the stored profile, or the default if none/garbage."""
    raw = db.get_setting("youtube_quality_profile")
    if raw:
        try:
            return normalize(json.loads(raw))
        except (ValueError, TypeError):
            pass
    return default_profile()


def save(db, raw: Any) -> dict:
    """Normalize + persist; returns the normalized profile that was stored."""
    prof = normalize(raw)
    db.set_setting("youtube_quality_profile", json.dumps(prof))
    return prof


__all__ = [
    "RESOLUTIONS", "CODECS", "CONTAINERS",
    "default_profile", "normalize", "format_selection", "load", "save",
]
