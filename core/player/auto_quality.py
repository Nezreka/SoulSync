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
   allow (1080p, 720p, 480p)

and says when converting a 4k file is the plan, so the player can ask
first (the admin's player.transcode_4k: ask, allow or never).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

# the converter's rungs (core/player/hls_vod.QUALITY_LADDER): height, video kbps
LADDER = (("1080p", 1080, 8000), ("720p", 720, 4000), ("480p", 480, 1500))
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


def target_height(caps: Caps) -> Optional[int]:
    """the tallest picture the screen shows and the connection carries"""
    by_screen = caps.max_height
    by_speed = None
    if caps.kbps:
        budget = caps.kbps * HEADROOM
        by_speed = next((h for _q, h, k in LADDER if k <= budget), LADDER[-1][1])
    picks = [h for h in (by_screen, by_speed, caps.cap) if h]
    return min(picks) if picks else None


def rung_for(height: Optional[int]) -> str:
    """the converter's rung at or under ``height``"""
    if not height:
        return LADDER[0][0]
    for q, h, _k in LADDER:
        if h <= height + 40:  # 1080 on a 1050 tall screen is still 1080p
            return q
    return LADDER[-1][0]


@dataclass
class Choice:
    version: Optional[Dict[str, Any]]
    quality: str                 # 'original' (as it is) or a rung
    converts: bool
    why: str
    big_conversion: bool = False  # a 4k source converted: the player may ask first

    def public(self) -> Dict[str, Any]:
        v = self.version or {}
        return {"file_id": v.get("file_id"), "item_id": v.get("item_id"), "height": v.get("height"),
                "quality": self.quality, "converts": self.converts, "why": self.why}


def choose(versions: List[Dict[str, Any]], caps: Caps) -> Choice:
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
    rung = rung_for(target)
    rung_h = next(h for q, h, _k in LADDER if q == rung)
    above = [v for v in versions if (v.get("height") or 0) >= rung_h - 40]
    pick = min(above, key=lambda v: v.get("height") or 0) if above else versions[0]
    shrink = (pick.get("height") or 0) > rung_h + 40 or not carried(pick)
    if caps.decode_height and (pick.get("height") or 0) > caps.decode_height + 40:
        shrink = True
    quality = rung if shrink else "original"  # original: convert only what must change
    if not plays_as_is(pick, caps):
        why = "this device can't play this file as it is"
    elif not carried(pick):
        why = "too big for this connection"
    else:
        why = "converted for this screen"
    return Choice(pick, quality, True, why, big_conversion=(pick.get("height") or 0) >= FOURK)


def policy() -> str:
    """the admin's rule for converting a 4k file: ask, allow or never
    (Settings, Server, Converting: player.transcode four_k)"""
    try:
        from core.player.hwaccel import settings
        return settings()["four_k"]
    except Exception:  # noqa: BLE001
        return "ask"
