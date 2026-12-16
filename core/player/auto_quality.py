"""Auto quality: which copy to play and how, for this screen and connection.

the player says what it can do (``Caps``): its screen's height in real
pixels, the video codecs it plays, whether it shows hdr, and the speed it
measured to this server (which is this server's upload and its download
together). this picks:

1. the best copy it can play as it is: a codec it plays, no taller than its
   screen, a bitrate its connection carries (with room to spare). no
   conversion at all, which is what a server should do first: plex mostly
   converts the 4k file instead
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


@dataclass
class Caps:
    max_height: Optional[int] = None      # the screen, in real pixels
    kbps: Optional[int] = None            # measured speed to this server
    decode_height: Optional[int] = None   # the tallest it can decode (a 1080p tv: 1080)
    cap: Optional[int] = None             # the player stepped down after stalling: no taller
    codecs: Set[str] = field(default_factory=lambda: set(_BROWSER_SAFE))
    hdr: bool = False
    # what a conversion for it makes: HEVC (it plays HEVC and this server's
    # encoder makes it), and 10-bit HEVC (HDR kept as HDR)
    hevc_out: bool = False
    ten_bit_out: bool = False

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
        cap = next((h for q, h, _k in LADDER if q == str(args.get("cap") or "")), None)
        return cls(max_height=num("max_h"), kbps=num("kbps"), decode_height=num("dec_h"), cap=cap,
                   codecs=codecs | _BROWSER_SAFE,
                   hdr=str(args.get("hdr") or "") in ("1", "true", "yes"))


def _norm(codec: Any) -> str:
    c = str(codec or "").strip().lower().replace(".", "").replace("-", "")
    return {"h265": "hevc", "x265": "hevc", "hvc1": "hevc", "hev1": "hevc", "avc": "h264",
            "avc1": "h264", "x264": "h264", "av01": "av1", "vp09": "vp9"}.get(c, c)


def bitrate_kbps(version: Dict[str, Any]) -> Optional[int]:
    size, secs = version.get("size_bytes"), version.get("runtime_seconds")
    if not size or not secs:
        return None
    return int(int(size) * 8 / float(secs) / 1000)


def plays_as_is(version: Dict[str, Any], caps: Caps) -> bool:
    """the device decodes it as it is (a 1080p screen that can decode 4k
    plays the 4k file and scales it itself: no conversion)"""
    if _norm(version.get("video_codec")) not in caps.codecs:
        return False
    if caps.decode_height and (version.get("height") or 0) > caps.decode_height + 40:
        return False
    if version.get("dynamic_range") and not caps.hdr:
        return False  # hdr on an sdr screen looks washed out: tone mapped instead
    return True


def ladder(uhd: bool = False):
    """the rungs a conversion can take: 2160p only for HEVC"""
    return LADDER if uhd else LADDER[1:]


def target_height(caps: Caps) -> Optional[int]:
    """the tallest picture the screen shows and the connection carries"""
    rungs = ladder(caps.hevc_out)
    by_screen = caps.max_height
    by_speed = None
    if caps.kbps:
        budget = caps.kbps * HEADROOM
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


def choose(versions: List[Dict[str, Any]], caps: Caps,
           too_slow: Optional[Callable[[Dict[str, Any]], bool]] = None) -> Choice:
    """too_slow(version): this server couldn't convert that kind of 4K copy
    at 4K fast enough lately (core/player/pace): it converts at 1080p"""
    if not versions:
        return Choice(None, "original", False, "nothing to choose from")
    target = target_height(caps)
    speed = caps.kbps * HEADROOM if caps.kbps else None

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
        return Choice(best, "original", False, "plays as it is")
    # 2. convert: the shortest copy at or above the target (less to decode)
    def plan(uhd):
        rung = rung_for(target, uhd)
        rung_h = next(h for q, h, _k in LADDER if q == rung)
        above = [v for v in versions if (v.get("height") or 0) >= rung_h - 40]
        return rung, rung_h, (min(above, key=lambda v: v.get("height") or 0) if above else versions[0])

    rung, rung_h, pick = plan(caps.hevc_out)
    if rung == UHD and too_slow is not None and too_slow(pick):
        # this server can't keep a 4K conversion of this kind up: 1080p
        rung, rung_h, pick = plan(False)
    src_h = pick.get("height") or 0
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
