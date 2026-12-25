"""Probe a finished video file with ffprobe for its TRUE media info.

We otherwise trust the release NAME for resolution/quality, and names lie: 720p
upscales labelled 1080p, trailers/samples labelled as the feature, broken muxes.
ffprobe reads the real container — duration, dimensions → resolution, codecs — so the
importer can tag the file by its actual quality and reject corrupt / too-short junk.

The parsing (``parse_ffprobe`` / ``resolution_from_dimensions``) is pure and unit-tested
on canned JSON; the subprocess runner is injected, so nothing here needs ffmpeg to be
tested. ffmpeg is OPTIONAL — when ffprobe isn't installed, or it errors, ``probe``
returns None and the caller falls back to the scene name.

Three outcomes, deliberately distinct:
  - None              → couldn't verify (ffprobe missing / crashed / timed out) → skip
  - {"ok": False, …}  → ffprobe ran and found NO video stream → corrupt / fake
  - {"ok": True,  …}  → real media info to trust over the name

Isolated: stdlib only; no music imports.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any, Callable

_FFPROBE = "ffprobe"


def _int(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def resolution_from_dimensions(width: Any, height: Any) -> str | None:
    """Bucket real pixel dimensions into a resolution label, by EITHER axis.

    The long side catches cropped widescreen (a letterboxed 1920x800 movie is
    1080p, not 720p by its short side). The short side catches narrow full
    height frames: a 4:3 1440x1080 or 1480x1080 film is 1080p and a 2880x2160
    one is 2160p, though their long side falls short of the widescreen cut
    (#2385). Portrait video (1080x1920) reads by the same two sides."""
    w, h = _int(width), _int(height)
    if w <= 0 and h <= 0:
        return None
    if w > 0 and h > 0:
        long_side, short_side = max(w, h), min(w, h)
    elif w > 0:   # width only: read as the long side
        long_side, short_side = w, 0
    else:         # height only: read as the short side
        long_side, short_side = 0, h
    if long_side >= 3000 or short_side >= 1900:
        return "2160p"
    if long_side >= 1700 or short_side >= 1000:
        return "1080p"
    if long_side >= 1100 or short_side >= 650:
        return "720p"
    return "480p"


def _norm_codec(name: Any) -> str | None:
    s = str(name or "").strip().lower()
    if not s:
        return None
    if s in ("hevc", "h265", "x265"):
        return "hevc"
    if s in ("h264", "avc", "x264"):
        return "x264"
    if s == "av1":
        return "av1"
    return s


def _aspect_ratio_num(v: Any):
    """A numeric width/height ratio from a float, an 'a:b' string, or a decimal string."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v) if v > 0 else None
    s = str(v).strip()
    if ":" in s:
        a, _, b = s.partition(":")
        try:
            a, b = float(a), float(b)
            return (a / b) if b else None
        except ValueError:
            return None
    try:
        f = float(s)
        return f if f > 0 else None
    except ValueError:
        return None


def canonical_aspect(v: Any) -> str | None:
    """Bucket an aspect ratio (a float, an 'a:b' string, or a w/h ratio) into a
    common label. Servers report it differently (Plex 1.78, Jellyfin '16:9'), so
    we normalize once at store time and the overlay just shows the label."""
    r = _aspect_ratio_num(v)
    if r is None:
        return None
    if r < 1.4:
        return "4:3"
    if r < 1.9:
        return "16:9"
    if r < 2.1:
        return "2:1"
    return "2.40:1"


def stream_languages(streams: Any, codec_type: str) -> list:
    """the languages of one kind of stream ('audio' | 'subtitle'), in track
    order, each once, as soulsync codes ('ja', 'en', 'pt-br'). untagged and
    'und' tracks say nothing, so they're left out."""
    from core.video.subtitles.languages import to_code
    out: list = []
    for s in streams or []:
        if not isinstance(s, dict) or s.get("codec_type") != codec_type:
            continue
        tags = s.get("tags") if isinstance(s.get("tags"), dict) else {}
        code = to_code(tags.get("language"))
        if code and code not in out:
            out.append(code)
    return out


def _forced(stream: Any) -> bool:
    """a forced subtitle track: only the foreign lines and the signs"""
    if not isinstance(stream, dict):
        return False
    disp = stream.get("disposition") if isinstance(stream.get("disposition"), dict) else {}
    tags = stream.get("tags") if isinstance(stream.get("tags"), dict) else {}
    return bool(disp.get("forced")) or "forced" in str(tags.get("title") or "").lower()


def _dovi_info(video: dict) -> tuple[bool, int | None, int | None]:
    """Return (has_dv, dv_profile, dv_bl_signal_compatibility_id) from stream side_data_list."""
    has_dv = False
    profile: int | None = None
    bl_compat: int | None = None
    for d in video.get("side_data_list") or []:
        if not isinstance(d, dict):
            continue
        stype = str(d.get("side_data_type") or "").lower()
        if "dovi" in stype or "dolby vision" in stype:
            has_dv = True
            if d.get("dv_profile") is not None:
                profile = _int(d.get("dv_profile"))
            if d.get("dv_bl_signal_compatibility_id") is not None:
                try:
                    bl_compat = int(d["dv_bl_signal_compatibility_id"])
                except (TypeError, ValueError):
                    pass
    return has_dv, profile, bl_compat


def _dynamic_range(video: Any) -> str | None:
    """'DV', 'HDR10', 'HDR10+', 'HLG' (joined, DV first) from a video stream's
    transfer function and side data; None for SDR.

    Dolby Vision Profile 5 uses proprietary IPTPQc2 with NO HDR10/HLG base
    layer even when a muxer tags color_transfer=smpte2084, so it is always
    labeled plain 'DV' (never 'DV HDR10'). Profile 7 and Profile 8.1 carry an
    HDR10 base layer ('DV HDR10'); Profile 8.4 carries HLG ('DV HLG')."""
    if not isinstance(video, dict):
        return None
    side = " ".join(str((d or {}).get("side_data_type") or "").lower()
                    for d in (video.get("side_data_list") or []) if isinstance(d, dict))
    transfer = str(video.get("color_transfer") or "").lower()
    has_dv, dv_profile, dv_bl_compat = _dovi_info(video)
    parts = []
    if has_dv:
        parts.append("DV")
        if dv_profile == 5:
            return "DV"
        if dv_profile == 8 and dv_bl_compat == 2:
            # Profile 8.2: SDR base layer (no HDR10/HLG base)
            return "DV"
        if dv_profile == 8 and dv_bl_compat == 4:
            return "DV HLG"
        if dv_profile == 7 or (dv_profile == 8 and dv_bl_compat == 1):
            parts.append("HDR10+" if "hdr10+" in side or "2094-40" in side else "HDR10")
            return " ".join(parts)
    if transfer == "smpte2084":
        parts.append("HDR10+" if "hdr10+" in side or "2094-40" in side else "HDR10")
    elif transfer == "arib-std-b67":
        parts.append("HLG")
    return " ".join(parts) or None


def _is_atmos(audio: dict) -> bool:
    tags = audio.get("tags") if isinstance(audio.get("tags"), dict) else {}
    said = " ".join(str(x or "") for x in (audio.get("profile"), tags.get("title"))).lower()
    return "atmos" in said


def parse_ffprobe(data: Any) -> dict:
    """Parse ffprobe's ``-show_format -show_streams`` JSON into the fields we use.
    ``ok`` is True only when a video stream is present (else: corrupt / not a video)."""
    data = data if isinstance(data, dict) else {}
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = _float(fmt.get("duration")) or _float((video or {}).get("duration"))
    width = (video or {}).get("width")
    height = (video or {}).get("height")
    return {
        "ok": video is not None,
        "duration_sec": duration,
        "width": _int(width),
        "height": _int(height),
        "resolution": resolution_from_dimensions(width, height) if video else None,
        "aspect": canonical_aspect(_int(width) / _int(height)) if (video and _int(height)) else None,
        "video_codec": _norm_codec((video or {}).get("codec_name")),
        "audio_codec": str((audio or {}).get("codec_name") or "") or None,
        "audio_channels": _int((audio or {}).get("channels")) or None,
        # HDR and Atmos as the file itself states them, the same labels the
        # release-name reader gives (core/video/sources._format_from_name)
        "dynamic_range": _dynamic_range(video),
        "atmos": any(_is_atmos(s) for s in streams if isinstance(s, dict)
                     and s.get("codec_type") == "audio"),
        # the language tags Thibs asked for: audio, beside subs and resolution
        "audio_languages": stream_languages(streams, "audio"),
        "subtitle_languages": stream_languages(streams, "subtitle"),
        # #2556: subtitles that carry the whole dialogue, a forced-only track
        # (the signs and the foreign lines) left out
        "dialogue_subtitle_languages": stream_languages(
            [st for st in streams if not _forced(st)], "subtitle"),
        # the title tag a release group leaves inside the file
        # ('The.100.S01E01.1080p.BluRay.x265-RARBG'): the import checks it
        # names the show it is being filed as
        "container_title": str(((fmt.get("tags") or {}) if isinstance(fmt.get("tags"), dict)
                                else {}).get("title") or "").strip() or None,
    }


def ffprobe_available() -> bool:
    return shutil.which(_FFPROBE) is not None


def _default_runner(path: str) -> str | None:
    """Run ffprobe and return its JSON stdout, or None on any failure (so a transient
    ffprobe error degrades to 'unverified', never to a false 'corrupt')."""
    try:
        proc = subprocess.run(
            [_FFPROBE, "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120, check=False,
        )
    except Exception:   # noqa: BLE001 - missing binary / timeout / OS error → unverified
        return None
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    return proc.stdout


def probe(path: Any, runner: Callable | None = None) -> dict | None:
    """Probe ``path`` and return parsed media info, or None when it can't be verified.
    ``runner(path)->json_str|None`` is injected (real ffprobe in prod, canned in tests).
    When no runner is given and ffprobe isn't installed, returns None (skip verify)."""
    use = runner if runner is not None else (_default_runner if ffprobe_available() else None)
    if use is None:
        return None
    try:
        raw = use(path)
    except Exception:   # noqa: BLE001
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parse_ffprobe(data)


__all__ = [
    "resolution_from_dimensions", "parse_ffprobe", "ffprobe_available", "probe",
    "stream_languages", "language_list", "format_languages",
]


def language_list(raw: Any) -> list:
    """the stored 'ja,en' (or a list) back as ['ja', 'en']"""
    if isinstance(raw, (list, tuple)):
        items = raw
    else:
        items = str(raw or "").split(",")
    return [str(x).strip().lower() for x in items if str(x).strip()]


def format_languages(raw: Any) -> str | None:
    """stored languages as the stored string: 'ja,en', '' for a file looked
    at with nothing tagged, None for not looked at"""
    if raw is None:
        return None
    return ",".join(language_list(raw))
