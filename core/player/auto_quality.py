"""Auto quality: which copy to play and how, for this screen and connection.

the player says what it can do (``Caps``): its screen's height in real
pixels, the video codecs it plays, whether it shows hdr, and the speed it
measured to this server (which is this server's upload and its download
together). this picks:

1. the best copy it can play as it is: a codec it plays, no taller than its
   screen, a bitrate its connection carries (with room to spare). no
   conversion at all, which is what a server should do first: plex mostly
   converts the 4k file instead. a taller copy whose sound alone it can't
   play goes first: the picture stays as it is, the sound costs nothing
2. else the copy that needs the least converting (the shortest one at or
   above the target), converted to the rung the screen and the connection
   allow (1080p, 720p, 480p; 2160p too when the conversion is HEVC: a
   device that plays HEVC and a GPU that makes it)

and says when converting a 4k file is the plan, so the player can ask
first (the admin's player.transcode_4k: ask, allow or never), and whether
that conversion loses anything: a 4k file converted to 4k HEVC with its
HDR kept loses nothing, so it needs no question.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

# the converter's rungs (core/player/transcode.QUALITIES): height, video kbps.
# 2160p is HEVC's only: H.264 out stops at 1080p
LADDER = (("2160p", 2160, 20000), ("1080p", 1080, 8000), ("720p", 720, 4000), ("480p", 480, 1500))
UHD = "2160p"
HEADROOM = 0.75          # a stream takes at most this share of the measured speed
FOURK = 2000             # a source this tall is "4k" for the question
_BROWSER_SAFE = {"h264"}  # what every browser plays
_BROWSER_SAFE_AUDIO = {"aac", "mp3", "opus", "vorbis", "flac"}


@dataclass
class Caps:
    max_height: Optional[int] = None      # the screen, in real pixels
    kbps: Optional[int] = None            # measured speed to this server
    decode_height: Optional[int] = None   # the tallest it can decode (a 1080p tv: 1080)
    cap: Optional[int] = None             # the player stepped down after stalling: no taller
    codecs: Set[str] = field(default_factory=lambda: set(_BROWSER_SAFE))
    acodecs: Set[str] = field(default_factory=lambda: set(_BROWSER_SAFE_AUDIO))
    hdr: bool = False
    # what a conversion for it makes: HEVC (it plays HEVC and this server's
    # encoder makes it), and 10-bit HEVC (HDR kept as HDR)
    hevc_out: bool = False
    ten_bit_out: bool = False
    # admin's server-side cap for non-LAN streams (kbps); None when LAN or unlimited
    remote_cap_kbps: Optional[int] = None

    @classmethod
    def from_args(cls, args: Dict[str, Any]) -> "Caps":
        def num(key):
            try:
                v = int(float(args.get(key)))
                return v if v > 0 else None
            except (TypeError, ValueError):
                return None
        raw = str(args.get("codecs") or "")
        codecs = {_norm(c) for c in raw.split(",") if c.strip()} or set(_BROWSER_SAFE)
        raw_a = str(args.get("acodecs") or "")
        acodecs = ({_norm_audio(c) for c in raw_a.split(",") if c.strip()} | {"aac"}
                   if raw_a.strip() else set(_BROWSER_SAFE_AUDIO))
        cap = next((h for q, h, _k in LADDER if q == str(args.get("cap") or "")), None)
        return cls(max_height=num("max_h"), kbps=num("kbps"), decode_height=num("dec_h"), cap=cap,
                   codecs=codecs | _BROWSER_SAFE, acodecs=acodecs,
                   hdr=str(args.get("hdr") or "") in ("1", "true", "yes"))


def _norm(codec: Any) -> str:
    c = str(codec or "").strip().lower().replace(".", "").replace("-", "")
    return {"h265": "hevc", "x265": "hevc", "hvc1": "hevc", "hev1": "hevc", "avc": "h264",
            "avc1": "h264", "x264": "h264", "av01": "av1", "vp09": "vp9"}.get(c, c)


def _norm_audio(codec: Any) -> str:
    from core.video.direct_play import _norm as _dp_norm
    return _dp_norm(codec)


def bitrate_kbps(version: Dict[str, Any]) -> Optional[int]:
    size, secs = version.get("size_bytes"), version.get("runtime_seconds")
    if not size or not secs:
        return None
    return int(int(size) * 8 / float(secs) / 1000)


def video_plays_as_is(version: Dict[str, Any], caps: Caps) -> bool:
    """the video stream alone decodes as it is on this screen"""
    if _norm(version.get("video_codec")) not in caps.codecs:
        return False
    if caps.decode_height and (version.get("height") or 0) > caps.decode_height + 40:
        return False
    dr = version.get("dynamic_range")
    if is_dv_only(dr) and not (caps.codecs & {"dv", "dovi"}):
        # Dolby Vision Profile 5 (no HDR10/HLG base layer) renders purple/green
        # on plain HDR10 or SDR screens unless the client explicitly decodes DV.
        return False
    if dr and not caps.hdr:
        return False  # hdr on an sdr screen looks washed out: tone mapped instead
    return True


def audio_plays_as_is(version: Dict[str, Any], caps: Caps) -> bool:
    """the audio stream alone plays as it is (unknown audio isn't penalized)"""
    raw = version.get("audio_codec")
    if not raw:
        return True
    return _norm_audio(raw) in caps.acodecs


def plays_as_is(version: Dict[str, Any], caps: Caps) -> bool:
    """the device decodes video AND audio as they are (a 1080p screen that
    can decode 4k plays the 4k file and scales it itself: no conversion)"""
    return video_plays_as_is(version, caps) and audio_plays_as_is(version, caps)


def ladder(uhd: bool = False):
    """the rungs a conversion can take: 2160p only for HEVC"""
    return LADDER if uhd else LADDER[1:]


def _effective_budget_kbps(caps: Caps) -> Optional[float]:
    """usable bitrate budget (kbps): min of measured speed * headroom and
    the admin's server-side remote stream cap (when non-LAN)."""
    parts: List[float] = []
    if caps.kbps:
        parts.append(caps.kbps * HEADROOM)
    if caps.remote_cap_kbps:
        parts.append(float(caps.remote_cap_kbps))
    return min(parts) if parts else None


def target_height(caps: Caps) -> Optional[int]:
    """the tallest picture the screen shows and the connection carries"""
    rungs = ladder(caps.hevc_out)
    by_screen = caps.max_height
    by_speed = None
    budget = _effective_budget_kbps(caps)
    if budget:
        by_speed = next((h for _q, h, k in rungs if k <= budget), rungs[-1][1])
    picks = [h for h in (by_screen, by_speed, caps.cap) if h]
    return min(picks) if picks else None


def rung_for(height: Optional[int], uhd: bool = False) -> str:
    """the converter's rung at or under ``height`` (2160p only when uhd:
    the conversion is HEVC). not knowing the screen is 1080p"""
    rungs = ladder(uhd)
    if not height:
        return rungs[1][0] if uhd else rungs[0][0]
    for q, h, _k in rungs:
        if h <= height + 40:  # 1080 on a 1050 tall screen is still 1080p
            return q
    return rungs[-1][0]


def hdr_keeps(dynamic_range: Any) -> bool:
    """HDR a 10-bit HEVC conversion keeps as HDR: HDR10 (and HDR10+, Dolby
    Vision with an HDR10 base) and HLG. Dolby Vision alone has no picture a
    plain HDR screen reads, so it's tone mapped"""
    s = str(dynamic_range or "").upper()
    return "HDR10" in s or "HLG" in s or s.strip() == "HDR"


def is_dv_only(dynamic_range: Any) -> bool:
    """True for Dolby Vision streams with no HDR10/HLG fallback base layer
    (e.g. Profile 5 IPTPQc2), which turn purple/green if copied or tone-mapped
    with plain BT.2020/PQ zscale."""
    s = str(dynamic_range or "").upper()
    if not s or hdr_keeps(s):
        return False
    tokens = set(s.replace("/", " ").replace("-", " ").split())
    return "DV" in tokens or "DOVI" in tokens or "DOLBY VISION" in s


def keeps_hdr(version: Dict[str, Any], caps: Caps) -> bool:
    """converted for this device, this copy's HDR stays HDR"""
    return bool(caps.hevc_out and caps.ten_bit_out and caps.hdr and hdr_keeps(version.get("dynamic_range")))


@dataclass
class Choice:
    version: Optional[Dict[str, Any]]
    quality: str                 # 'original' (as it is) or a rung
    converts: bool
    why: str
    big_conversion: bool = False  # a 4k source converted: the player may ask first
    # what the conversion makes: the codec, the picture's height, HDR kept,
    # and whether that's less than the source (smaller, or its HDR gone)
    codec: Optional[str] = None
    out_height: Optional[int] = None
    hdr: bool = False
    loses_quality: bool = False

    def public(self) -> Dict[str, Any]:
        v = self.version or {}
        out = {"file_id": v.get("file_id"), "item_id": v.get("item_id"), "height": v.get("height"),
               "quality": self.quality, "converts": self.converts, "why": self.why}
        if self.converts:
            out.update({"codec": self.codec, "out_height": self.out_height, "hdr": self.hdr,
                        "loses_quality": self.loses_quality})
        return out


def spoken_in(versions: List[Dict[str, Any]], language: Any) -> List[Dict[str, Any]]:
    """the copies to choose from for someone who listens in ``language``: with
    one that is known to have it, those known not to have it step back. a copy
    nobody looked into, or whose tracks don't say, stays"""
    from core.player.track_choice import base
    want = base(language)

    def has(v):
        said = [base(x) for x in str(v.get("audio_languages") or "").split(",")]
        return True if want in said else None if None in said else False
    if not want or not any(has(v) for v in versions):
        return versions
    return [v for v in versions if has(v) is not False]


def choose(versions: List[Dict[str, Any]], caps: Caps,
           too_slow: Optional[Callable[[Dict[str, Any]], bool]] = None, sound: bool = True) -> Choice:
    """too_slow(version): this server couldn't convert that kind of 4K copy
    at 4K fast enough lately (core/player/pace): it converts at 1080p.
    sound: this server can convert sound at all (it has ffmpeg)"""
    if not versions:
        return Choice(None, "original", False, "nothing to choose from")
    target = target_height(caps)
    speed = _effective_budget_kbps(caps)

    def carried(v):
        br = bitrate_kbps(v)
        if speed and br and br > speed:
            return False
        # after stalling, a copy taller than the cap doesn't play as it is
        return not (caps.cap and (v.get("height") or 0) > caps.cap + 40)

    # 1. a copy it plays as it is and the connection carries: the tallest
    #    that fits the screen, else the shortest above it (it scales itself)
    direct = [v for v in versions if plays_as_is(v, caps) and carried(v)]
    if direct:
        within = [v for v in direct if not target or (v.get("height") or 0) <= target + 40]
        best = (max(within, key=lambda v: (v.get("height") or 0, -(bitrate_kbps(v) or 0))) if within
                else min(direct, key=lambda v: v.get("height") or 0))
        taller = [v for v in versions if sound and within and video_plays_as_is(v, caps) and carried(v)
                  and (best.get("height") or 0) + 40 < (v.get("height") or 0) <= (target or 9999) + 40]
        if not taller:
            return Choice(best, "original", False, "plays as it is")
        versions = taller
    # 2. convert: rank copies at or above the target rung by conversion cost
    #    (quality floor: a copy below the target rung is only eligible when
    #    no copy at or above it exists). cost classes:
    #      0 = audio-only (video copies untouched, connection carries it)
    #      1 = same-height codec swap (no downscale)
    #      2 = downscale from a decodable/smaller source
    #      3 = decode-from-above-target + codec swap
    #    tie-broken by the shortest height (less to decode).
    def _audio_only(v, rung_h):
        h = v.get("height") or 0
        if not (video_plays_as_is(v, caps) and carried(v)):
            return False
        return not target or h <= target + 40

    def _cost_key(v, rung_h):
        h = v.get("height") or 0
        if _audio_only(v, rung_h):
            return (0, h)
        needs_shrink = h > rung_h + 40 or not carried(v) or bool(caps.decode_height and h > caps.decode_height + 40)
        if not needs_shrink:
            return (1, h)
        if video_plays_as_is(v, caps):
            return (2, h)
        return (3, h)

    def plan(uhd):
        rung = rung_for(target, uhd)
        rung_h = next(h for q, h, _k in LADDER if q == rung)
        above = [v for v in versions if (v.get("height") or 0) >= rung_h - 40]
        pick = min(above, key=lambda v: _cost_key(v, rung_h)) if above else versions[0]
        return rung, rung_h, pick

    rung, rung_h, pick = plan(caps.hevc_out)
    if rung == UHD and too_slow is not None and too_slow(pick):
        # this server can't keep a 4K conversion of this kind up: 1080p
        rung, rung_h, pick = plan(False)
    src_h = pick.get("height") or 0
    if _audio_only(pick, rung_h):
        return Choice(pick, "original", True, "audio converted for this device",
                      big_conversion=False, codec="copy", out_height=src_h or None,
                      hdr=bool(pick.get("dynamic_range")), loses_quality=False)
    shrink = src_h > rung_h + 40 or not carried(pick)
    if caps.decode_height and src_h > caps.decode_height + 40:
        shrink = True
    quality = rung if shrink else "original"  # original: convert only what must change
    if not plays_as_is(pick, caps):
        why = "this device can't play this file as it is"
    elif not carried(pick):
        why = "too big for this connection"
    else:
        why = "converted for this screen"
    # what comes out: H.264 stops at 1080p whatever the rung said
    most = rung_h if shrink else (2160 if caps.hevc_out and rung == UHD else 1080)
    out_h = min(src_h, most) if src_h else most
    hdr = keeps_hdr(pick, caps)
    loses = bool(src_h and src_h > out_h + 40) or (bool(pick.get("dynamic_range")) and not hdr)
    return Choice(pick, quality, True, why, big_conversion=src_h >= FOURK,
                  codec="hevc" if caps.hevc_out else "h264", out_height=out_h, hdr=hdr, loses_quality=loses)


def policy() -> str:
    """the admin's rule for converting a 4k file: ask, allow or never
    (Settings, Server, Converting: player.transcode four_k)"""
    try:
        from core.player.hwaccel import settings
        return settings()["four_k"]
    except Exception:  # noqa: BLE001
        return "ask"
