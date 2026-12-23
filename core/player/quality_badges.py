"""the quality badges a player shows while its controls are up: how good
the picture and sound are, and whether it plays as it is or converted.

one block in the playable answer, so web, android and roku say the same:

    {"resolution": "4K", "hdr": "Dolby Vision",
     "audio": {"codec": "TrueHD", "channels": "7.1", "atmos": true},
     "delivery": "converted", "converted_to": "1080p · SDR"}

every fact is the library's (media_files, the youtube probe, the home
video row), or the player's own probe of a picked audio track. a fact
nobody knows is left out, never sent as null or a guess: a player shows
the badges it is given and nothing else. delivery is always there.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.server_activity.quality import channels_label, codec_label, res_label

# media_files.dynamic_range, as the scanners write it ('DV', 'DV HDR10',
# 'HDR10+', 'HDR10', 'HLG', 'HDR'): the one badge, dolby vision first
_HDR = (("dv", "Dolby Vision"), ("dovi", "Dolby Vision"), ("dolby vision", "Dolby Vision"),
        ("hdr10+", "HDR10+"), ("hdr10plus", "HDR10+"), ("hdr10", "HDR10"), ("hlg", "HLG"),
        ("hdr", "HDR"))


def hdr_badge(dynamic_range: Any) -> Optional[str]:
    words = str(dynamic_range or "").strip().lower().replace(",", " ").split()
    if not words:
        return None
    for key, label in _HDR:
        if key in words or (" " in key and key in " ".join(words)):
            return label
    return None


def _audio(codec: Any, channels: Any, atmos: Any) -> Optional[Dict[str, Any]]:
    out: Dict[str, Any] = {}
    label = codec_label(codec)
    if label:
        out["codec"] = label
    ch = channels_label(channels)
    if ch:
        out["channels"] = ch
    if atmos:
        out["atmos"] = True
    return out or None


def _picked_track(source, audio_track: int) -> Optional[Dict[str, Any]]:
    """another audio track than the first: its facts from the player's own
    probe, when it made one (picking a track reads them). never a new probe"""
    try:
        from core.player import tracks as K
        file_id = (source.extra or {}).get("file_id")
        origin = source.path if source.mode == "file" else None
        key = K.file_key(source.path, ("media-file", file_id, origin))
        full = K.cached(key)
    except Exception:  # noqa: BLE001 - unknown: no audio badge
        return None
    tracks = (full or {}).get("audio") or []
    return tracks[audio_track] if 0 <= audio_track < len(tracks) else None


def _converted_to(plan: Dict[str, Any]) -> Optional[str]:
    """what the viewer gets of what changed: '1080p', 'H.264', 'HEVC', 'SDR', 'AAC stereo', 'AAC 5.1'"""
    parts = []
    rung = plan.get("quality")
    if rung and rung != "original":
        parts.append(str(rung))
    elif plan.get("video") not in (None, "copy"):
        parts.append("HEVC" if plan.get("video") == "hevc" else "H.264")
    if plan.get("tonemap"):
        parts.append("SDR")
    if plan.get("audio") not in (None, "copy"):
        ch = plan.get("channels")
        if ch and int(ch) >= 6:
            parts.append("AAC 5.1")
        elif ch and int(ch) > 2:
            parts.append(f"AAC {int(ch)}ch")
        else:
            parts.append("AAC stereo")
    return " · ".join(parts) or None


def block(source, answer: Dict[str, Any], audio_track: int = 0) -> Dict[str, Any]:
    """the badges for a playable answer: ``source`` the resolved Source,
    ``answer`` what playable is sending (its transcode says it converts)"""
    info = source.private or {}
    out: Dict[str, Any] = {}
    height, width = info.get("height"), info.get("width")
    if height and width and width < height:
        height, width = width, None  # a phone held upright: its short side
    resolution = res_label(info.get("resolution"), height, width)
    if resolution:
        out["resolution"] = resolution
    hdr = hdr_badge(info.get("dynamic_range"))
    if hdr:
        out["hdr"] = hdr
    if audio_track:
        t = _picked_track(source, audio_track)
        audio = _audio(t.get("codec"), t.get("channels"),
                       "atmos" in str(t.get("title") or "").lower()) if t else None
    else:
        audio = _audio(info.get("audio_codec"), info.get("audio_channels"), info.get("atmos"))
    if audio:
        out["audio"] = audio
    plan = answer.get("transcode")
    out["delivery"] = "converted" if isinstance(plan, dict) else "direct"
    if isinstance(plan, dict):
        to = _converted_to(plan)
        if to:
            out["converted_to"] = to
    return out
