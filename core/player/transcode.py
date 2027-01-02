"""playing a video file a browser can't play as it is: ffmpeg turns it into
something it can, streamed as it's made.

the least work that plays:
  * a stream a browser already plays (h264, vp9, av1 video; aac, mp3, opus
    audio) is copied, untouched
  * anything else is converted: video to h264 (1080p at most, 8 bit), audio
    to stereo aac
  * a device that plays HEVC (it says so, and the GPU makes HEVC) gets HEVC
    instead: up to 4K, with HDR10 and HLG kept as 10-bit HDR when it shows
    HDR (core/player/pace steps a 4K one that can't keep up down to 1080p)
so a common mkv of h264 with ac3 sound costs only an audio conversion.

out comes fragmented mp4 on a pipe: playable from the first byte, no file
on disk. seeking starts a new ffmpeg at the new time (``start``); the
player knows the stream began there and adds it to the clock.

the plan and the command are plain functions so they're tested without
ffmpeg; ``stream`` runs it, at most the admin's slots at once, and kills
ffmpeg when the viewer goes away. the GPU side (which backend, its
arguments, decoding on the card, falling back to the CPU) is hwaccel.py.
"""

from __future__ import annotations

from collections import OrderedDict
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core import child_processes
from core.player import film_sound, volume
from utils.logging_config import get_logger

logger = get_logger("player.transcode")

MAX_JOBS = 3  # the default; the admin's slots setting (hwaccel.settings) wins
CHUNK = 256 * 1024
# what a run reads before the first byte goes out: a GPU job that dies on its
# first frame is retried on the CPU while the viewer has seen nothing yet
PRIME_BYTES = 64 * 1024
MAX_HEIGHT = 1080
VIDEO_CRF = "21"
AUDIO_KBPS = "192k"
AUDIO_SURROUND_KBPS = "384k"
# a song: nothing else is in the stream, and it's what is listened to
SONG_KBPS = "256k"
MIME = "video/mp4"
# audio sync goes this far either way
MAX_DELAY_MS = 10_000

# h264 profiles a browser, a phone or a chromecast can't decode
DEEP_H264_PROFILES = ("high 10", "high 4:2:2", "high 4:4:4", "high 10 intra", "high 4:2:2 intra",
                      "high 4:4:4 intra", "high 4:4:4 predictive", "cavlc 4:4:4")


class _Slots:
    """how many conversions run at once: the admin's number, read each time
    so a change applies without a restart"""

    def __init__(self):
        self._lock = threading.Lock()
        self.in_use = 0

    def acquire(self, blocking: bool = False) -> bool:
        from core.player import hwaccel
        limit = hwaccel.settings()["slots"]
        with self._lock:
            if self.in_use >= limit:
                return False
            self.in_use += 1
            return True

    def release(self) -> None:
        with self._lock:
            self.in_use = max(0, self.in_use - 1)


_slots: Any = _Slots()
# each screen's running conversion, so its next one can stop it
_owners: Dict[str, Any] = {}
_owners_lock = threading.Lock()
# every running conversion, owned or not: a full house frees the stalled ones
_live: set = set()
# a conversion nobody has read from this long is a paused or gone viewer:
# its slot goes to the next one that needs it (#2575). a paused browser keeps
# the connection open, so the request thread sits on a full socket and werkzeug
# never calls close; the slot stayed taken until a restart
STALL_SECONDS = 60
# and one nobody has read from this long ends anyway, slots full or not
ABANDONED_SECONDS = 30 * 60


class Busy(Exception):
    """every transcode slot is taken"""


@dataclass(frozen=True)
class Plan:
    copy_video: bool
    copy_audio: bool
    reasons: List[str] = field(default_factory=list)
    quality: str = "original"
    tonemap: bool = False
    # which audio track (its number among the file's audio), and an image
    # subtitle to burn into the picture (its number among the subtitles)
    audio: int = 0
    burn: Optional[int] = None
    # audio sync: the sound moved this many milliseconds (later +, earlier -)
    delay_ms: int = 0
    # the volume it's made at, percent of the file's own (core/player/volume)
    gain: int = volume.FULL
    # a song's equalizer (dB for each of volume.EQ_BANDS) and even loudness (dB)
    eq: tuple = ()
    level: float = 0.0
    # a film evened out ("on", "night") and its voices brought up
    # (core/player/film_sound; level above is for a film too), and how many
    # channels the file has, None when nobody knows
    even: str = ""
    voices: bool = False
    src_channels: Optional[int] = None
    # False: a song or a book. there's only sound to make, whatever cover
    # picture the file carries. seconds: how long the player was told it is
    picture: bool = True
    seconds: Optional[float] = None
    # the source picture, for decoding it on the GPU: codec, bit depth, pixels
    src_codec: Optional[str] = None
    src_bit_depth: Optional[int] = None
    src_pix_fmt: Optional[str] = None
    # a picture stored as fields (1080i broadcast): bwdif makes it 50/60 frames
    deinterlace: bool = False
    # what a converted picture becomes: h264 or hevc, its tallest height and
    # bitrate ceiling (None: the quality's), HDR kept as 10-bit HDR, and the
    # source's HDR ('HDR10', 'HLG'...) for the colour tags and a step down
    out_codec: str = "h264"
    out_h: Optional[int] = None
    out_cap: Optional[str] = None
    keep_hdr: bool = False
    src_hdr: Optional[str] = None
    # a 4K conversion timed as it starts (core/player/pace.key), or None
    pace: Optional[str] = None
    # the source's height, when known
    src_height: Optional[int] = None
    # False: decode on the CPU even where the GPU could (a GPU decode that
    # failed; the GPU still encodes, the plan is otherwise the same)
    gpu_decode: bool = True
    # True: an H.264 stream only a PC decodes (10-bit Hi10P, 4:2:2, 4:4:4):
    # browsers play it as a black screen without an error event, so playable
    # routes it straight to the converter instead of direct-playing it
    deep: bool = False
    # output audio channels when converting (2 stereo default, up to 6 / 5.1
    # for declaring TV-class clients)
    out_channels: int = 2
    # a copied HEVC picture: what's made of it if copying has to stop in the
    # middle (hls_cast: keyframes too far apart). it stays HEVC, and HDR stays
    # HDR: a roku's picture stood still for eight seconds when the stream
    # changed to H.264 under it
    instead: Optional["Plan"] = None

    @property
    def needed(self) -> bool:
        return not (self.copy_video and self.copy_audio)

    @property
    def height(self) -> int:
        """the tallest picture this conversion makes"""
        return self.out_h or QUALITIES[self.quality][0]

    @property
    def cap(self) -> Optional[str]:
        return self.out_cap if self.out_h else QUALITIES[self.quality][1]

    def out_height(self) -> Optional[int]:
        """the converted picture's real height (the source's, when it's smaller)"""
        if self.copy_video:
            return self.src_height
        return min(self.src_height, self.height) if self.src_height else self.height

    def public(self, encoder_label: str = "") -> dict:
        """what the player shows about it"""
        out = {"video": "copy" if self.copy_video else self.out_codec,
               "audio": "copy" if self.copy_audio else "aac", "reasons": self.reasons,
               "quality": self.quality, "tonemap": self.tonemap,
               "hdr": bool(self.keep_hdr) if not self.copy_video else bool(self.src_hdr),
               "height": self.out_height(),
               "encoder": None if self.copy_video else encoder_label}
        if not self.copy_audio and self.out_channels > 2:
            out["channels"] = self.out_channels
        return out

    def stepped_down(self) -> "Plan":
        """the same conversion at 1080p: a 4K one that couldn't keep up"""
        from dataclasses import replace
        if self.copy_video and self.instead is not None:
            return replace(self, instead=self.instead.stepped_down())
        if self.copy_video or self.height <= 1080:
            return self
        return replace(self, out_h=1080, out_cap=QUALITIES["1080p"][1], pace=None,
                       quality="1080p" if self.quality in ("original", "2160p") else self.quality,
                       reasons=_video_reason(self, 1080, slow=True) + self.reasons[1:])

    def cpu_decoded(self) -> "Plan":
        """the same conversion with the picture decoded on the CPU: the retry
        of a GPU decode that failed, still encoded on the GPU (a 4K HEVC one
        stays 4K HEVC)"""
        from dataclasses import replace
        return replace(self, gpu_decode=False)

    def for_h264(self, *, can_tonemap: bool = True) -> "Plan":
        """the same conversion as H.264 (1080p at most, HDR tone mapped when
        ffmpeg can): an encoder without HEVC, the CPU retry of a GPU job"""
        from dataclasses import replace
        if self.copy_video or self.out_codec == "h264":
            return self
        h = min(self.height, MAX_HEIGHT)
        wants_tm = bool(self.src_hdr)
        p = replace(self, out_codec="h264", keep_hdr=False, tonemap=wants_tm and can_tonemap, pace=None,
                    out_h=h, out_cap=QUALITIES["1080p"][1] if self.cap else None,
                    quality="1080p" if self.quality == "2160p" else self.quality)
        tail = list(self.reasons[1:])
        unmapped = "HDR not tone mapped (this ffmpeg can't)"
        if wants_tm and not can_tonemap and unmapped not in tail:
            tail.append(unmapped)
        return replace(p, reasons=_video_reason(p, h) + tail)


# what a picked quality means: the tallest picture, and a ceiling on the
# bitrate so a slow connection keeps up (None: as good as the source allows).
# the ceiling holds for a copied stream too: one over it is converted
QUALITIES = {
    "original": (MAX_HEIGHT, None),
    "1080p": (1080, "8M"),
    "720p": (720, "4M"),
    "480p": (480, "1500k"),
    # a chromecast: 1080p at most, no bitrate ceiling on the home network
    "cast": (1080, None),
    # HEVC only (H.264 out takes 1080p's): a 4K picture, 20 Mbps at most
    "2160p": (2160, "20M"),
}
UHD_HEIGHT = 2160
UHD_CAP = "20M"
# where a timed run's -progress file goes, filled in by stream()
PROGRESS_SLOT = "{progress}"


def _video_reason(p: "Plan", out_h: int, slow: bool = False) -> List[str]:
    """the picture's line in the reasons, for a plan made over (a step
    down, an H.264 retry)"""
    src = (p.src_codec or "unknown").upper()
    to = "HEVC" if p.out_codec == "hevc" else "H.264"
    words = f"{src} video to {to}"
    if p.keep_hdr:
        words += " with HDR kept"
    if p.src_height and p.src_height > out_h + 40:
        words += f" at {out_h}p"
    if slow:
        words += " (4K couldn't keep up here)"
    if p.burn is not None:
        words += " with subtitles drawn in"
    return [words]


def _kbps(cap: Optional[str]) -> Optional[int]:
    from core.player.hwaccel import _cap_bits
    bits = _cap_bits(cap)
    return bits // 1000 if bits else None


def _mbps(kbps: float) -> str:
    return f"{kbps / 1000:.1f}".rstrip("0").rstrip(".") + " Mbps"


def _too_deep(codec: str, facts: Dict[str, Any]) -> Optional[str]:
    """h264 that only a PC decodes: 10-bit (Hi10P anime), 4:2:2, 4:4:4. why, or None"""
    if codec not in ("h264", "avc", "avc1", "x264"):
        return None
    depth = facts.get("bit_depth") or 8
    profile = str(facts.get("profile") or "").lower()
    pix = str(facts.get("pix_fmt") or "").lower()
    if depth > 8 or "high 10" in profile:
        return f"{depth if depth > 8 else 10}-bit H.264 to 8-bit H.264"
    if "422" in pix or "p210" in pix or "4:2:2" in profile:
        return "4:2:2 H.264 to 4:2:0 H.264"
    if any(t in pix for t in ("444", "p410", "gbr", "rgb", "bgr")) or "4:4:4" in profile:
        return "4:4:4 H.264 to 4:2:0 H.264"
    return None


def plan(video_codec: Optional[str], audio_codec: Optional[str], *,
         quality: str = "original", hdr: Optional[str] = None,
         height: Optional[int] = None, audio: int = 0, burn: Optional[int] = None,
         delay_ms: int = 0, gain: int = volume.FULL, even: str = "", voices: bool = False,
         level: float = 0.0, codec_facts: Optional[Dict[str, Any]] = None,
         copyable: Optional[tuple] = None, hevc: bool = False, ten_bit: bool = False,
         show_hdr: bool = False, uhd: bool = True, pace_key: Optional[str] = None,
         can_tonemap: bool = True, can_tonemap_dv5: Optional[bool] = None,
         audio_channels: Optional[int] = None,
         max_audio_channels: int = 2, recode: bool = False) -> Plan:
    """copy what a browser plays, convert the rest. unknown counts as
    convert: a guess that fails is a silent picture. a quality below the
    source's own height converts the video too (it has to shrink), and HDR
    being converted is tone mapped so it doesn't come out washed out.

    codec_facts (the probed video stream: bit_depth, profile, pix_fmt,
    bitrate_kbps): 10-bit or 4:2:2 h264 is converted, and a copy over the
    quality's bitrate ceiling is converted down to it.
    copyable: (video codecs, audio codecs[, max audio channels]) another
    client plays, in place of the browser table (a chromecast, TV, or
    declaring browser).

    hevc: the picture, when converted, becomes HEVC (the device plays it,
    the encoder makes it): up to 4K (``uhd``; False when this server
    couldn't keep a 4K one up lately) and, with ``ten_bit`` (the encoder
    takes 10-bit) and ``show_hdr`` (the screen shows HDR), HDR10 and HLG
    kept as HDR. pace_key: what a 4K conversion is timed as. can_tonemap:
    the ffmpeg that would run this has both filters tone mapping needs;
    without them an HDR conversion still goes ahead, unmapped, and the
    plan says so instead of claiming a mapping that never runs.
    recode: the picture is converted even where it could be copied.
    gain: the volume the sound is made at (any but 100 converts it).
    even, voices, level: a film's sound evened out, its voices up, and the
    dB it's moved by (core/player/film_sound); each converts the sound."""
    from core.video.direct_play import _norm, stream_verdicts
    facts = codec_facts or {}
    if copyable is not None:
        vids, auds = copyable[0], copyable[1]
        if len(copyable) >= 3 and copyable[2]:
            max_audio_channels = max(max_audio_channels, int(copyable[2]))
        v = {"video": "yes" if _norm(video_codec) in vids else "no",
             "audio": "yes" if _norm(audio_codec) in auds else "no"}
    else:
        v = stream_verdicts(video_codec, audio_codec)
        # mp3 copied into a converted stream (an xvid .avi, mostly) can stop
        # a tv's mp3 decoder at the first packet (the shield's did, on a guide
        # channel); stereo aac costs next to nothing and every device plays it
        if _norm(audio_codec) == "mp3":
            v = {**v, "audio": "no"}
    quality = quality if quality in QUALITIES else "original"
    from core.player.auto_quality import hdr_keeps, is_dv_only
    dv5 = is_dv_only(hdr) or facts.get("dv_profile") == 5
    eff_hdr = "DV" if dv5 else hdr
    client_declares_dv = bool(copyable is not None and (set(copyable[0]) & {"dv", "dovi"}))
    dv5_blocks_copy = bool(dv5 and not client_declares_dv)
    four_k_out = hevc and uhd
    if quality == "2160p" and not four_k_out:
        quality = "1080p"  # H.264 stops at 1080p, and so does a 4K that can't keep up
    max_h, cap = QUALITIES[quality]
    out_cap = cap
    if four_k_out and quality == "original":
        # HEVC: the source's own size, 4K at most (a copy over the ceiling
        # still copies: the ceiling is on what this makes, not on the source)
        max_h, out_cap = UHD_HEIGHT, UHD_CAP
    qlabel = f"{max_h}p" if quality in ("cast", "original") else quality
    # an unknown height shrinks for a picked quality (it may be bigger); a
    # chromecast copies it (a guess that converts every cast is worse)
    shrink = quality != "original" and (height > max_h if height else quality != "cast")
    deep = _too_deep(_norm(video_codec), facts)
    cap_kbps = _kbps(cap)
    src_kbps = facts.get("bitrate_kbps")
    over = bool(cap_kbps and src_kbps and src_kbps > cap_kbps)
    # burning a subtitle in draws on the picture: the video is converted
    # interlaced video copied into the fragmented mp4 drops frames on a tv
    # (a shield stuttered on 1080i hdtv; the same file played direct was
    # fine): it's converted and deinterlaced instead
    interlaced = bool(facts.get("interlaced"))
    copy_video = (v["video"] == "yes" and not shrink and burn is None and not deep and not over
                  and not interlaced and not dv5_blocks_copy and not recode)
    gain = volume.clamp(gain)
    even = film_sound.mode(even)
    copy_audio = v["audio"] == "yes" and gain == volume.FULL and not (even or voices or level)
    keep_hdr = bool(hevc and ten_bit and show_hdr and eff_hdr and hdr_keeps(eff_hdr) and not copy_video)
    to = "HEVC" if hevc else "H.264"
    # a source taller than what comes out says so ("at 1080p"), whatever the quality
    smaller = shrink or bool(height and height > max_h + 40)
    reasons = []
    if not copy_video:
        if dv5_blocks_copy and v["video"] == "yes" and not (shrink or over or deep or interlaced or burn is not None):
            reasons.append(f"Dolby Vision Profile 5 to {to}"
                           + (f" at {qlabel}" if smaller else ""))
        elif interlaced and v["video"] == "yes" and not (shrink or over or deep or burn is not None):
            reasons.append("interlaced video deinterlaced")
        elif deep and v["video"] == "yes" and not hevc:
            reasons.append(deep + (f" at {qlabel}" if smaller else "")
                           + (" with subtitles drawn in" if burn is not None else ""))
        else:
            reasons.append(f"{(video_codec or 'unknown').upper()} video to {to}"
                           + (" with HDR kept" if keep_hdr else "")
                           + (f" at {qlabel}" if smaller or over else "")
                           + (f" (the source's {_mbps(src_kbps)} is over {_mbps(cap_kbps)})" if over else "")
                           + (" with subtitles drawn in" if burn is not None else ""))
    cap_ch = min(max(2, int(max_audio_channels or 2)), 6)
    src_ch = int(audio_channels) if audio_channels and int(audio_channels) > 0 else None
    out_channels = min(src_ch, cap_ch) if (src_ch and src_ch > 2 and cap_ch > 2) else 2
    if not copy_audio and not (v["audio"] == "yes" and _norm(audio_codec) == "aac"):
        ch_label = " 5.1" if out_channels >= 6 else (f" {out_channels}ch" if out_channels > 2 else "")
        reasons.append(f"{(audio_codec or 'unknown').upper()} audio to AAC{ch_label}")
    if gain != volume.FULL:
        reasons.append(f"sound at {gain}% volume")
    reasons += film_sound.said(even, voices, level)
    delay_ms = max(-MAX_DELAY_MS, min(MAX_DELAY_MS, int(delay_ms or 0)))
    if delay_ms:
        reasons.append(f"sound moved {'later' if delay_ms > 0 else 'earlier'} by {abs(delay_ms)} ms")
    # the plan's tonemap means it will really happen: an HDR picture this
    # ffmpeg can't map still converts (it plays, washed out), but the plan
    # says so rather than reporting a mapping that never runs. Dolby Vision
    # Profile 5 uses IPTPQc2 and requires libplacebo rather than zscale.
    wants_tonemap = bool(eff_hdr) and not copy_video and not keep_hdr
    tm_ok = (can_tonemap_dv5 if can_tonemap_dv5 is not None else can_tonemap) if dv5 else can_tonemap
    if wants_tonemap and not tm_ok:
        reasons.append("Dolby Vision Profile 5 not tone mapped (this ffmpeg lacks libplacebo)"
                       if dv5 else "HDR not tone mapped (this ffmpeg can't)")
    out_codec = "hevc" if hevc and not copy_video else "h264"
    src_codec = _norm(facts.get("codec") or video_codec) or None
    return Plan(copy_video, copy_audio, reasons, quality=quality,
                tonemap=wants_tonemap and tm_ok, audio=max(0, int(audio or 0)), burn=burn,
                delay_ms=delay_ms, gain=gain, src_codec=src_codec,
                src_bit_depth=facts.get("bit_depth"), src_pix_fmt=facts.get("pix_fmt"),
                deinterlace=interlaced and not copy_video, out_codec=out_codec,
                out_h=max_h, out_cap=out_cap, keep_hdr=keep_hdr, src_hdr=str(eff_hdr) if eff_hdr else None,
                pace=pace_key if (out_codec == "hevc" and max_h > 1080 and height and height > 1080) else None,
                src_height=int(height) if height else None, deep=bool(deep),
                out_channels=out_channels, even=even, voices=bool(voices), level=level, src_channels=src_ch)


def sound_plan(gain: int = volume.FULL, seconds: Optional[float] = None, *,
               eq: tuple = (), level: float = 0.0) -> Plan:
    """a song or a book at a volume, a song with its equalizer and at an even
    loudness: stereo AAC, and no picture"""
    gain = volume.clamp(gain)
    reasons = [f"sound at {gain}% volume"] if gain != volume.FULL else []
    if eq:
        reasons.append("equalizer")
    if level:
        reasons.append(f"loudness {level:+g} dB")
    return Plan(True, False, reasons, gain=gain, eq=tuple(eq), level=level, picture=False, seconds=seconds)


# ── the encoder: the GPU's when it works, else the CPU's ────────────────

def _works(ffmpeg: str, name: str, pre: List[str], tail: str) -> bool:
    """a real one-frame encode (kept for callers of the old shape)"""
    from core.player import hwaccel
    return hwaccel.try_encode(ffmpeg, hwaccel.enc_for((name, name, pre, tail)))[0]


def encoder(ffmpeg: str):
    """the encoder to use: an Enc (indexable like the old 4-tuple:
    encoder, label, input options, filter tail). the admin's GPU setting,
    tested once per setting change"""
    from core.player import hwaccel
    return hwaccel.detect(ffmpeg)


_filters: dict = {}
_filter_sets: Dict[str, set] = {}
_filters_lock = threading.Lock()


def has_filter(ffmpeg: str, name: str) -> bool:
    """is this ffmpeg built with that filter (zscale needs libzimg), asked once.
    a failed or timed-out probe isn't cached, so one transient hiccup never
    disables tone mapping until the server restarts"""
    key = (ffmpeg, name)
    with _filters_lock:
        if key in _filters:
            return _filters[key]
        known = _filter_sets.get(ffmpeg)
    if known is None:
        try:
            res = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True,  # noqa: S603
                                 text=True, errors="replace", timeout=20)
            if res.returncode != 0 or not res.stdout:
                return False
            parsed = {line.split()[1] for line in res.stdout.splitlines() if len(line.split()) >= 2}
        except Exception:  # noqa: BLE001 - can't tell: no, and don't poison the cache
            return False
        with _filters_lock:
            _filter_sets[ffmpeg] = parsed
            known = parsed
    answer = name in known
    with _filters_lock:
        _filters[key] = answer
    return answer


def can_tonemap(ffmpeg: str) -> bool:
    """can this ffmpeg tone map HDR to SDR: the chain needs zscale (which
    reads the HDR picture) and the tonemap filter (which maps it) both —
    one without the other is a command ffmpeg refuses"""
    return has_filter(ffmpeg, "zscale") and has_filter(ffmpeg, "tonemap")


_placebo_runs: Dict[str, bool] = {}


def can_tonemap_dv5(ffmpeg: str) -> bool:
    """can this ffmpeg tone map Dolby Vision Profile 5 (IPTPQc2, no HDR10 base
    layer) cleanly to SDR: requires libplacebo (zscale produces purple/green).
    built with it isn't enough: libplacebo needs a vulkan device, which a
    server without a gpu driver (most docker boxes) doesn't have, and there
    the filter fails when the conversion starts. so one frame is tried, once:
    a run that ended is kept either way, a timeout or a crash of the probe
    isn't (tried again next time)"""
    if not has_filter(ffmpeg, "libplacebo"):
        return False
    with _filters_lock:
        if ffmpeg in _placebo_runs:
            return _placebo_runs[ffmpeg]
    try:
        res = subprocess.run(  # noqa: S603
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.1",
             "-vf", "libplacebo=tonemapping=hable:colorspace=bt709:color_primaries=bt709:"
                    "color_trc=bt709:format=yuv420p",
             "-frames:v", "1", "-f", "null", "-"],
            capture_output=True, text=True, errors="replace", timeout=30)
    except Exception:  # noqa: BLE001 - can't tell: no for now, ask again later
        return False
    works = res.returncode == 0
    with _filters_lock:
        _placebo_runs[ffmpeg] = works
    if not works:
        logger.info("libplacebo is built into %s but doesn't run here (no vulkan device?): "
                    "Dolby Vision Profile 5 plays without tone mapping", ffmpeg)
    return works


# HDR kept as HDR: the source's transfer, in bt2020 (the HDR10 and HLG
# metadata on the frames goes through to the encoder: checked with ffmpeg 8
# and hevc_nvenc, mastering display and light level came out intact)
_HDR_TRC = {"HLG": "arib-std-b67"}


def hdr_tags(p: Plan) -> List[str]:
    if not p.keep_hdr:
        return []
    trc = next((v for k, v in _HDR_TRC.items() if k in str(p.src_hdr or "").upper()), "smpte2084")
    return ["-color_primaries", "bt2020", "-color_trc", trc, "-colorspace", "bt2020nc"]


def _video_args(enc: Any, p: Plan, tonemap: bool, gpu_frames: bool = False,
                keyframes: Optional[List[str]] = None, threads: Optional[int] = None,
                gpu_tonemap: bool = False, use_libplacebo: bool = False) -> List[str]:
    """the video encode. gpu_frames: the decoder left the frames on the GPU,
    so the GPU's own scaler (and GPU tone mapper when gpu_tonemap is True) is
    used and nothing comes back to the CPU.
    keyframes: in place of a keyframe every 2 seconds (HLS cuts).
    threads: CPU thread budget override (None: computed from hwaccel.cpu_threads)."""
    from core.player import hwaccel
    enc = hwaccel.enc_for(enc)
    if p.out_codec == "hevc":
        enc = hwaccel.as_hevc(enc)
    max_h, cap = p.height, p.cap
    ten = p.keep_hdr
    if gpu_frames:
        vf = (hwaccel.gpu_tonemap_filter(enc, max_h) if (tonemap and gpu_tonemap)
              else hwaccel.gpu_scale(enc, max_h, ten))
        args = ["-vf", vf, "-c:v", enc.name]
    else:
        pre_burn: List[str] = []
        if p.deinterlace:
            # a frame per field (25i -> 50p), like the tv's own deinterlacer;
            # frames already whole pass through untouched
            pre_burn.append("bwdif=mode=send_field:deint=interlaced")
        if tonemap:
            if use_libplacebo:
                # Dolby Vision Profile 5 (IPTPQc2): libplacebo decodes the DV
                # reshaping/color space cleanly to BT.709 SDR without purple/green tint.
                pre_burn.append(
                    "libplacebo=tonemapping=hable:colorspace=bt709:color_primaries=bt709:"
                    "color_trc=bt709:format=yuv420p"
                )
            else:
                # HDR to SDR: linearise, map the highlights down, back to bt709
                pre_burn.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                                "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv")
        post_burn: List[str] = [
            # never upscale; anything taller comes down to the quality's height
            f"scale=-2:'min({max_h},ih)'",
            # HDR kept: 10-bit frames (p010le + hwupload on VA-API/QSV)
            "format=p010le" if ten else "format=yuv420p",
        ]
        tail = hwaccel.ten_bit_tail(enc) if ten else enc.tail
        if p.burn is not None:
            # deinterlace and tone-map the picture BEFORE drawing progressive
            # SDR subtitles over it: overlaying first runs bwdif across the
            # subtitle text and feeds SDR subtitles into the HDR tone mapper.
            # eof_action=pass: once the last subtitle cue ends (before end
            # credits on every film), pass the remaining video through cleanly
            # instead of repeating the last subtitle frame or emitting bad
            # EOF timestamps that crash ffmpeg 8's fMP4 muxer
            if pre_burn:
                graph = (f"[0:v:0]{','.join(pre_burn)}[vpre];"
                         f"[vpre][0:s:{p.burn}]overlay=eof_action=pass,{','.join(post_burn)}{tail}[v]")
            else:
                graph = f"[0:v:0][0:s:{p.burn}]overlay=eof_action=pass,{','.join(post_burn)}{tail}[v]"
            args = ["-filter_complex", graph, "-c:v", enc.name]
        else:
            args = ["-vf", ",".join(pre_burn + post_burn) + tail, "-c:v", enc.name]
    if enc.key == "cpu":
        n_threads = threads if threads is not None else hwaccel.cpu_threads()
        args += ["-threads", str(max(1, int(n_threads)))]
    args += hwaccel.rate_args(enc, cap, max_h, VIDEO_CRF, ten)
    args += hdr_tags(p)
    if keyframes:
        args += keyframes
    else:
        # a keyframe every 2 seconds of time at any frame rate (24, 30, 50,
        # 60 fps): fragments stay small without cutting 60 fps GOPs to 0.8s
        args += ["-g", "240", "-force_key_frames", "expr:gte(t,n_forced*2)", "-sc_threshold", "0"]
    return args


def audio_args(p: Plan) -> List[str]:
    """AAC encode options: 5.1 at 384k for multichannel-capable targets,
    stereo at 192k otherwise (a song's at 256k)"""
    ch = max(2, int(getattr(p, "out_channels", 2) or 2))
    kbps = AUDIO_SURROUND_KBPS if ch > 2 else AUDIO_KBPS if p.picture else SONG_KBPS
    return ["-c:a", "aac", "-b:a", kbps, *(() if _own_level(p) else ("-ac", str(ch)))]


def _own_level(p: Plan) -> bool:
    """one channel stays one channel (sound_args): two made of it are 3 dB
    quieter, which is no volume anybody asked for"""
    return (shaped(p) or not p.picture) and p.out_channels <= 2


def shaped(p: Plan) -> bool:
    """somebody asked for another sound than the file's: it can't be copied"""
    return bool(p.gain != volume.FULL or p.even or p.voices or p.level)


def sound_args(p: Plan, fill: float = 0.0, begin: Optional[float] = None) -> List[str]:
    """the sound's share of a command: copied as it is, or moved (audio
    sync), turned up or down (core/player/volume) and made AAC. fill: a
    song that ends sooner goes on in silence to this many seconds. begin:
    where a copied picture's first frame is, for sound that comes with
    some from before it"""
    if p.copy_audio and not p.delay_ms and not shaped(p):
        return ["-c:a", "copy"]
    chain = []
    if begin is not None:
        chain.append(f"atrim=start={begin + max(0, -p.delay_ms) / 1000:.3f}")
    if p.delay_ms > 0:
        # audio sync, later: silence in front (a muxer would undo a timestamp shift)
        chain.append(f"adelay={p.delay_ms}:all=1")
    elif p.delay_ms < 0 and begin is not None:
        chain.append(f"asetpts=PTS-{-p.delay_ms / 1000:.3f}/TB")
    elif p.delay_ms < 0:
        # earlier: the first part of the sound cut off
        chain.append(f"atrim=start={-p.delay_ms / 1000:.3f},asetpts=PTS-STARTPTS")
    if p.picture:
        chain += film_sound.filters(even=p.even, voices=p.voices, level=p.level,
                                    channels=p.src_channels, out=p.out_channels)
    chain += volume.filters(p.gain, p.eq, 0.0 if p.picture else p.level)
    if _own_level(p):
        # a song at 96 or 192 kHz too: aac decoders in tv boxes stop at 48
        chain.append("aformat=channel_layouts=mono|stereo" + ("" if p.picture else ":sample_rates=44100|48000"))
    if not p.picture and fill > 0:
        chain.append(f"apad=whole_dur={fill:.3f}")
    return (["-af", ",".join(chain)] if chain else []) + audio_args(p)


@dataclass
class Job:
    """a command and what it needs if the GPU lets it down"""
    cmd: List[str]
    enc: Any = None
    # (codec, bit depth) decoded on the GPU, or None
    hw_decode: Optional[tuple] = None
    # the same job on the CPU, for a GPU that fails before the first byte
    cpu_cmd: Optional[List[str]] = None
    ffmpeg: str = "ffmpeg"
    # a 4K conversion timed as it starts (core/player/pace), or None
    pace: Optional[str] = None
    # the same job decoded on the CPU and still encoded on the GPU (same
    # size, same codec), for a GPU decode that fails: only with hw_decode
    sw_cmd: Optional[List[str]] = None

    @property
    def label(self) -> str:
        return self.enc.label if self.enc is not None else "CPU"


def gpu_input(enc: Any, p: Plan, tonemap: bool, gpu_tonemap: bool = False) -> tuple:
    """(input options, frames stay on the GPU, (codec, depth) decoded there or None)"""
    from core.player import hwaccel
    enc = hwaccel.enc_for(enc)
    if p.copy_video:
        return [], False, None
    pre = list(enc.pre)
    if (enc.key == "cpu" or not p.gpu_decode
            or not hwaccel.can_decode(enc.key, p.src_codec, p.src_bit_depth, p.src_pix_fmt)):
        return pre, False, None
    # burn-in and deinterlacing run on the CPU; tone mapping stays on the GPU
    # when the backend proved GPU tone mapping (tonemap_vaapi on VA-API/Linux QSV)
    can_keep_tm = (not tonemap) or (gpu_tonemap and hwaccel.gpu_tonemap_filter(enc, 1080) is not None)
    on_gpu = (can_keep_tm and p.burn is None and not p.deinterlace
              and hwaccel.gpu_scale(enc, 1080, p.keep_hdr) is not None)
    pre += hwaccel.decode_args(enc, on_gpu)
    return pre, on_gpu, (str(p.src_codec).lower(), p.src_bit_depth or 8)


def build(ffmpeg: str, source: str, p: Plan, start: float = 0.0, enc: Any = None,
          can_tonemap: bool = False, duration: Optional[float] = None) -> Job:
    """the ffmpeg job for ``source`` (a path, or a media server url) from
    ``start`` seconds, decoded and encoded on the GPU where it can be.
    ``duration``: stop after this many seconds (the hero preview's clip),
    None for the whole rest"""
    from core.player import hwaccel
    from core.player.auto_quality import is_dv_only
    enc = hwaccel.enc_for(enc)
    if p.out_codec == "hevc" and enc.key not in hwaccel.HEVC:
        p = p.for_h264(can_tonemap=can_tonemap)  # the CPU (a retry, or no GPU): H.264 as always
    dv5 = is_dv_only(p.src_hdr)
    use_libplacebo = bool(p.tonemap and dv5 and can_tonemap_dv5(ffmpeg))
    tonemap = use_libplacebo if dv5 else (p.tonemap and can_tonemap)
    gpu_tm = bool(tonemap and not dv5 and not p.copy_video and hwaccel.tonemap_support(ffmpeg, enc))
    pre, on_gpu, hw_decode = gpu_input(enc, p, tonemap, gpu_tonemap=gpu_tm)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if p.pace and not p.copy_video:
        # how much it has made, for the 4K pace (core/player/pace): a file of
        # its own, named when it starts (stream puts the path in)
        cmd += ["-progress", PROGRESS_SLOT]
    cmd += pre
    if start > 0:
        # before -i: a fast seek to the keyframe at or before it
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", source]
    cmd += [
            # the picture (or the burned-in graph's), the picked audio track (a
            # file with no audio still plays), no subtitle or data streams out
            "-map", "[v]" if p.burn is not None and not p.copy_video else "0:v:0",
            "-map", f"0:a:{p.audio}?", "-sn", "-dn"]
    if p.copy_video:
        cmd += ["-c:v", "copy"]
    else:
        live_n = _live_transcode_count() if enc.key == "cpu" else None
        cpu_t = hwaccel.cpu_threads(live_n) if live_n else None
        cmd += _video_args(enc, p, tonemap, on_gpu, threads=cpu_t, gpu_tonemap=gpu_tm,
                           use_libplacebo=use_libplacebo)
    if (p.out_codec == "hevc" and not p.copy_video) or (p.copy_video and p.src_codec in ("hevc", "h265", "x265")):
        cmd += ["-tag:v", "hvc1"]  # what Apple's players and most TVs look for in mp4 (encoded OR copied)
    cmd += sound_args(p)
    # delay_moov: the header waits for the first fragment. AC3 and EAC3
    # copied (a Shield or a Roku plays them) can't be described before
    # their first packet: ffmpeg 8 stopped with "Cannot write moov atom
    # before EAC3 packets parsed" and the stream never started
    if duration is not None and duration > 0:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-movflags", "frag_keyframe+empty_moov+default_base_moof+delay_moov",
            "-f", "mp4", "pipe:1"]
    gpu = not p.copy_video and enc.key != "cpu"
    cpu_cmd = build(ffmpeg, source, p, start, hwaccel.CPU, can_tonemap, duration).cmd if gpu else None
    sw_cmd = (build(ffmpeg, source, p.cpu_decoded(), start, enc, can_tonemap, duration).cmd
              if gpu and hw_decode else None)
    job_enc = (hwaccel.as_hevc(enc) if p.out_codec == "hevc" else enc) if not p.copy_video else None
    return Job(cmd, job_enc, hw_decode, cpu_cmd, ffmpeg, pace=p.pace if not p.copy_video else None,
               sw_cmd=sw_cmd)


def command(ffmpeg: str, source: str, p: Plan, start: float = 0.0,
            enc: Optional[tuple] = None, can_tonemap: bool = False) -> List[str]:
    """build()'s command alone. ``enc`` is encoder()'s answer (the CPU's when
    left out); ``can_tonemap``: this ffmpeg can tone map (zscale and the
    tonemap filter; without them HDR plays, untouched)."""
    return build(ffmpeg, source, p, start, enc, can_tonemap).cmd


def _err_tail(err_file) -> str:
    try:
        err_file.seek(0, 2)
        size = err_file.tell()
        err_file.seek(max(0, size - 2000))
        return err_file.read().decode("utf-8", "replace").strip()
    except Exception:  # noqa: BLE001 - no words is still an answer
        return ""


class _Run:
    """ffmpeg's output as a response body. ``close`` (werkzeug calls it when
    the response ends or the viewer goes away, read or not) kills ffmpeg
    and frees the slot, exactly once.

    a GPU job that ends in an error before PRIME_BYTES came out is run again,
    in the same slot: the viewer sees a slower start, not a dead stream. a
    GPU decode that failed goes first to the same job decoded on the CPU and
    still encoded on the GPU (a 4K HEVC one stays 4K HEVC); an encoder that
    failed, or that retry failing too, goes to the CPU. the GPU is checked
    and marked (hwaccel.mark_failed) once a retry works."""

    def __init__(self, proc: subprocess.Popen, err_file=None, job: Optional[Job] = None):
        self.proc = proc
        # ffmpeg's stderr goes to a temp file, not a pipe: nobody reads a pipe
        # until the end, and a noisy file filled it and stalled ffmpeg
        self.err_file = err_file
        self.closed = False
        self.owner: Optional[str] = None
        # the tv home's muted hero clip: the first to go when someone wants to watch
        self.preview = False
        self.job = job
        self.primed = False
        self.used = {"encoder": job.label if job else None,
                     "hw_decode": bool(job and job.hw_decode), "fell_back": None}
        self.last_read = time.monotonic()
        # a 4K conversion's pace (core/player/pace): its -progress file, the
        # time the reader spent waiting on ffmpeg, and when it was last read
        self.progress_path: Optional[str] = None
        self.meter = None
        if job is not None and job.pace:
            from core.player import pace
            self.meter = pace.Meter(job.pace)
        self.waited = 0.0
        self._paced_at = 0.0
        # the GPU decode watch stopped this run (it refused, or wrote nothing)
        self._decode_stuck = False
        # (job, reason, (codec, depth) or None): blamed once a retry works
        self._gpu_failure: Optional[tuple] = None

    def __iter__(self):
        return self

    def _prime(self) -> bytes:
        buf = bytearray()
        stop = self._watch_gpu_decode(buf)
        try:
            while len(buf) < PRIME_BYTES:
                chunk = self.proc.stdout.read(CHUNK)
                if not chunk:
                    break
                buf += chunk
        finally:
            stop.set()
        return bytes(buf)

    def _watch_gpu_decode(self, buf: bytearray):
        """a GPU decode the GPU can't do doesn't end: ffmpeg says so for
        every frame and writes nothing, and this read waited forever (Dec 13
        2026, AV1 on a GTX 1080). while nothing has come out, the run is
        stopped when ffmpeg says the GPU refused or after a stall, and the
        CPU retry (_fall_back) takes over"""
        import threading
        stop = threading.Event()
        job = self.job
        if not job or not job.hw_decode or not job.cpu_cmd:
            return stop
        from core.player import hwaccel
        proc, began = self.proc, time.monotonic()

        def watch():
            while not stop.wait(1.0):
                if buf or proc.poll() is not None:
                    return
                stalled = time.monotonic() - began >= hwaccel.DECODE_STALL_SECONDS
                refused = self.err_file is not None and hwaccel.decode_refused(_err_tail(self.err_file))
                if stalled or refused:
                    logger.info("the GPU isn't decoding this stream (%s): retrying with the CPU decoding",
                                "it said it can't" if refused else "no output")
                    self._decode_stuck = True
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    return

        threading.Thread(target=watch, name="gpu-decode-watch", daemon=True).start()
        return stop

    def _failed(self) -> bool:
        try:
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 - still running: not a failure we can see
            return False
        return self.proc.poll() not in (0, None)

    def _fall_back(self) -> bool:
        """the GPU run died before anything went out: the retry's turn. a GPU
        decode that failed (ffmpeg said so, the watch stopped it, or nothing
        blames the encoder) runs again decoded on the CPU, still encoded on
        the GPU at the same size and codec; an encoder that failed, or that
        retry failing too, runs the whole job on the CPU. the GPU is only
        marked once a retry works: a file that fails everywhere (a broken
        file, a muxer that won't take its sound) isn't the GPU's fault"""
        job = self.job
        if not job or not job.cpu_cmd or self.closed:
            return False
        from dataclasses import replace

        from core.player import hwaccel
        err = _err_tail(self.err_file) if self.err_file is not None else ""
        reason = hwaccel._words(err.encode())
        by_encoder = not hwaccel.decode_refused(err) and hwaccel.encoder_failed(err, job.enc)
        decode = bool(job.hw_decode) and (getattr(self, "_decode_stuck", False) or not by_encoder)
        if decode and job.sw_cmd:
            argv, path = self._progress_argv(job.sw_cmd)
            nxt: Optional[Job] = replace(job, cmd=job.sw_cmd, hw_decode=None, sw_cmd=None)
            codec = str(job.hw_decode[0]).upper()
            used = {"encoder": job.label, "hw_decode": False,
                    "fell_back": f"the GPU couldn't decode {codec}, so the CPU decodes and the GPU still encodes"}
            what = "the CPU decoding"
        else:
            argv, path, nxt = job.cpu_cmd, None, None
            used = {"encoder": "CPU", "hw_decode": False, "fell_back": "the GPU failed, so the CPU took over"}
            what = "the CPU"
        import tempfile
        err_file = tempfile.TemporaryFile()
        try:
            proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=err_file,  # noqa: S603 - our own argv
                                    stdin=subprocess.DEVNULL, bufsize=0, env=child_processes.env())
        except Exception:  # noqa: BLE001 - no retry either: the stream ends
            err_file.close()
            logger.exception("couldn't start the retry on %s", what)
            return False
        # a decode failure is the decoder's (once the retry works); anything
        # else, or the CPU-decoded retry failing too, is the encoder's
        self._gpu_failure = (job, reason, job.hw_decode if decode else None)
        if self.err_file is not None:
            try:
                self.err_file.close()
            except OSError:
                pass
        self.proc, self.err_file, self.job = proc, err_file, nxt
        self._decode_stuck = False
        if nxt is None:
            self.meter = None  # the CPU retry is H.264 at 1080p: nothing to time
            _drop_file(self.progress_path)
            self.progress_path = None
        else:
            self.progress_path = path  # the same 4K conversion, timed the same way
        self.used = used
        return True

    def _progress_argv(self, argv: List[str]) -> tuple:
        """(argv, path) for a retry: a timed one reports to this run's
        -progress file (one is made when there's none yet)"""
        if PROGRESS_SLOT not in argv:
            return argv, self.progress_path
        if self.progress_path:
            return [self.progress_path if a == PROGRESS_SLOT else a for a in argv], self.progress_path
        return _progress_file(list(argv))

    def _blame_gpu(self) -> None:
        """a retry worked where the GPU's run didn't: now the GPU is checked and marked"""
        failed = getattr(self, "_gpu_failure", None)
        if not failed:
            return
        self._gpu_failure = None
        from core.player import hwaccel
        job, reason, decoded = failed
        try:
            self.used["fell_back"] = hwaccel.mark_failed(job.ffmpeg, hwaccel.enc_for(job.enc), decoded, reason)
        except Exception:  # noqa: BLE001 - marking never breaks the stream
            logger.debug("couldn't mark the GPU", exc_info=True)

    def __next__(self) -> bytes:
        if self.closed:
            raise StopIteration
        if not self.primed:
            data = self._prime()
            retried = False
            # at most twice: the CPU decoding for the GPU encoder, then the CPU
            while (len(data) < PRIME_BYTES and self.job is not None and self.job.cpu_cmd
                    and self._failed() and self._fall_back()):
                retried = True
                data = self._prime()
            if retried and data and not (len(data) < PRIME_BYTES and self._failed()):
                self._blame_gpu()
            self.primed = True
            if data:
                self.last_read = time.monotonic()
                return data
        else:
            began = time.monotonic()
            data = self.proc.stdout.read(CHUNK)
            if data:
                self.last_read = time.monotonic()
                self.waited += self.last_read - began
                if self.meter is not None and self.last_read - self._paced_at >= 1.0:
                    self._paced_at = self.last_read
                    self._pace()
                return data
        self._report()
        self.close()
        raise StopIteration

    def _pace(self) -> None:
        """judge a 4K conversion's pace once it has run long enough. too slow
        is remembered, so this screen's step down (it asks again when its
        buffer runs thin) and every later play of this kind start at 1080p"""
        from core.player import pace
        meter = self.meter
        if meter is None or meter.done or not self.progress_path:
            return
        try:
            with open(self.progress_path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4096))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return
        verdict = meter.feed(pace.out_seconds(text), waited=self.waited)
        if verdict is not None:
            self.used["pace"] = {"speed": round(meter.speed or 0.0, 2), "slow": verdict}
            if verdict:
                logger.info("a 4K conversion ran at %.2fx: the player steps down to 1080p", meter.speed or 0.0)

    def _report(self):
        try:
            if self.proc.poll() not in (0, None) and self.err_file is not None:
                err = _err_tail(self.err_file)
                if err:
                    logger.warning("transcode ended with an error: %s", err[-500:])
        except Exception:  # noqa: BLE001 - reporting never breaks the stream's end
            logger.debug("couldn't read ffmpeg's error output", exc_info=True)

    def close(self):
        with _owners_lock:
            if self.closed:
                return
            self.closed = True
            _live.discard(self)
            if self.owner and _owners.get(self.owner) is self:
                del _owners[self.owner]
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001 - it's gone or going; the slot is what matters
            logger.debug("ffmpeg didn't exit after kill", exc_info=True)
        finally:
            _slots.release()
            if self.err_file is not None:
                try:
                    self.err_file.close()
                except OSError:
                    logger.debug("couldn't close ffmpeg's error log", exc_info=True)
            _drop_file(self.progress_path)


def _drop_file(path: Optional[str]) -> None:
    if path:
        import os
        try:
            os.unlink(path)
        except OSError:
            pass


def _progress_file(argv: List[str]) -> tuple:
    """(argv, path): a timed run's -progress file made and named in"""
    if PROGRESS_SLOT not in argv:
        return argv, None
    import os
    import tempfile
    fd, path = tempfile.mkstemp(prefix="ss_pace_", suffix=".txt")
    os.close(fd)
    return [path if a == PROGRESS_SLOT else a for a in argv], path


def stream(cmd: Any, owner: Optional[str] = None, preview: bool = False) -> Iterator[bytes]:
    """run it (a command, or a Job that can fall back to the CPU) and hand
    back its output as it comes (an iterator with a close, for a response
    body). raises Busy when every slot is taken.

    owner: the screen asking (profile and player tab). its earlier conversion
    stops first: a screen watches one thing, and hopping channels used to
    leave the old ones running until every slot was taken.

    preview: the tv home's muted hero clip (core/player/hero_preview). it
    takes a free slot or none (Busy: the art stays), never one a stalled
    viewer holds; and someone who wants to watch, with every slot taken,
    gets a preview's slot first."""
    job = cmd if isinstance(cmd, Job) else None
    argv = job.cmd if job else cmd
    if owner:
        with _owners_lock:
            before = _owners.get(owner)
        if before is not None:
            before.close()
    if not _slots.acquire(blocking=False):
        if preview:
            raise Busy()
        # every slot taken: a hero preview gives its slot up first, then one
        # a paused or gone viewer holds is freed for this one
        if not ((_end_a_preview() and _slots.acquire(blocking=False))
                or (_reclaim(full=True) and _slots.acquire(blocking=False))):
            raise Busy()
    err_file = None
    progress = None
    try:
        import tempfile
        argv, progress = _progress_file(list(argv))
        err_file = tempfile.TemporaryFile()
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=err_file,  # noqa: S603 - our own argv
                                stdin=subprocess.DEVNULL, bufsize=0, env=child_processes.env())
    except Exception:
        _slots.release()
        if err_file is not None:
            err_file.close()
        _drop_file(progress)
        raise
    run = _Run(proc, err_file, job)
    run.progress_path = progress
    run.preview = preview
    with _owners_lock:
        _live.add(run)
        if owner:
            run.owner = owner
            _owners[owner] = run
    return run


def _end_a_preview() -> bool:
    """end one running hero preview (the oldest), for someone who wants to
    watch. True when one ended"""
    with _owners_lock:
        previews = sorted((r for r in _live if r.preview and not r.closed), key=lambda r: r.last_read)
    if not previews:
        return False
    previews[0].close()
    return True


def previews_running() -> int:
    """hero previews converting right now"""
    with _owners_lock:
        return sum(1 for r in _live if r.preview and not r.closed)


def slots_in_use() -> int:
    return _slots.in_use


def _live_transcode_count() -> Optional[int]:
    """current active video transcodes across piped + HLS when any are running;
    None when idle so callers fall back to the configured slot budget."""
    piped = int(getattr(_slots, "in_use", 0) or 0)
    hls = 0
    try:
        from core.player import hls_cast
        hls = hls_cast.watching_sessions()
    except Exception:  # noqa: BLE001
        logger.debug("couldn't count hls_cast sessions for thread budget", exc_info=True)
    total = piped + hls
    return total + 1 if total > 0 else None


def _reclaim(full: bool = False) -> int:
    """end the conversions nobody is reading: any past ABANDONED_SECONDS, and
    when ``full`` (every slot taken) the longest-stalled one past
    STALL_SECONDS too. killing ffmpeg frees the slot now; the stuck request
    thread finds the run closed when its socket moves again. returns how many
    ended"""
    now = time.monotonic()
    with _owners_lock:
        runs = sorted(_live, key=lambda r: r.last_read)
    gone = [r for r in runs if now - r.last_read >= ABANDONED_SECONDS]
    if full and not gone:
        stalled = [r for r in runs if now - r.last_read >= STALL_SECONDS]
        gone = stalled[:1]
    for r in gone:
        logger.info("stopping a conversion nobody has read for %ds, to free its slot",
                    int(now - r.last_read))
        r.close()
    return len(gone)


def running(owner: str) -> Optional[Dict[str, Any]]:
    """what this screen's conversion really runs on (after any CPU retry)"""
    with _owners_lock:
        run = _owners.get(owner)
    return dict(run.used) if run is not None and not run.closed else None


def stop_owner(owner: str) -> bool:
    """end this screen's running conversion (an admin stopped it). True when
    one was running"""
    with _owners_lock:
        run = _owners.get(owner)
    if run is None:
        return False
    run.close()
    return True


def ffprobe_for(ffmpeg: str) -> str:
    """ffprobe sits beside ffmpeg in every build we ship or find"""
    import os
    folder, name = os.path.split(ffmpeg)
    probe = name.lower().replace("ffmpeg", "ffprobe")
    return os.path.join(folder, probe) if folder else probe


def parse_keyframes(text: str) -> List[float]:
    out = []
    for line in text.splitlines():
        value = line.strip().split(",")[0]
        try:
            out.append(float(value))
        except ValueError:
            continue
    return out


# how far past a keyframe to ask ffmpeg to seek, so a copied stream lands on
# it: a keyframe's decode time sits a frame or two before its display time
# (b-frames), and asking for the display time exactly lands on the one before
SEEK_PAST = 0.3

# what's read around a seek (seconds before and after): ffprobe starts at the
# keyframe before it by itself. four minutes used to be read each time, 2 to 8
# seconds for a film on a network drive before anything played. the wide one is
# for a file it can't seek in properly
_KF_NEAR = (5.0, 15.0)
_KF_WIDE = (60.0, 180.0)
# per-file keyframe window cache (§8): going back to a place that was looked at
# costs no ffprobe, bounded by LRU eviction
_KF_CACHE_MAX = 256
_kf_cache: OrderedDict[Any, List[Tuple[float, float, List[float]]]] = OrderedDict()
_kf_lock = threading.Lock()


def clear_keyframe_cache() -> None:
    with _kf_lock:
        _kf_cache.clear()


def _kf_file_key(source: str) -> Any:
    from core.player import tracks as K
    return K.file_key(source if "://" not in str(source) else None, ("kf", str(source)))


def _seek_from_keys(keys: List[float], t: float) -> tuple:
    before = [k for k in keys if k <= t + 0.001]
    if not before:
        return t, t
    start = before[-1]
    after = [k for k in keys if k > start + 0.001]
    room = (after[0] - start) / 2 if after else SEEK_PAST
    return start, start + min(SEEK_PAST, room)


def seek_point(ffprobe: str, source: str, t: float) -> tuple:
    """(start, seek) for a copied video asked to start at ``t``: ``start`` is
    the last keyframe at or before it (where the stream really begins, the
    player's clock), ``seek`` what to hand ffmpeg so it lands there: a little
    past the keyframe, never more than halfway to the next. caches per-file
    keyframe windows so scrubbing reuses earlier probes. can't tell: (t, t)."""
    if t <= 0:
        return 0.0, 0.0
    fkey = _kf_file_key(source)
    with _kf_lock:
        windows = _kf_cache.get(fkey)
        if windows is not None:
            _kf_cache.move_to_end(fkey)
            for lo, hi, cached_keys in windows:
                if (lo <= t or lo == 0.0) and t <= hi - 1.0 and cached_keys[0] <= t + 0.001:
                    return _seek_from_keys(cached_keys, t)
    for before, after in (_KF_NEAR, _KF_WIDE):
        keys = _probe_keyframes(ffprobe, source, fkey, max(0.0, t - before), t + after)
        if keys is None:
            break
        if keys and keys[0] <= t + 0.001:
            return _seek_from_keys(keys, t)
    return t, t


def _probe_keyframes(ffprobe: str, source: str, fkey: Any, win_lo: float, win_hi: float) -> Optional[List[float]]:
    """the keyframes in these seconds, and they're kept. None: no answer"""
    cmd = [ffprobe, "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
           "-show_entries", "frame=pts_time", "-of", "csv=p=0",
           "-read_intervals", f"{win_lo:.3f}%{win_hi:.3f}", source]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=30).stdout  # noqa: S603 - our own argv
    except Exception:  # noqa: BLE001 - no answer: start where asked
        logger.debug("keyframe probe failed for %s", source, exc_info=True)
        return None
    keys = sorted(parse_keyframes(out))
    if keys:
        from core.player.tracks import _lru_put
        with _kf_lock:
            existing = list(_kf_cache.get(fkey) or [])
            existing.append((win_lo, win_hi, keys))
            if len(existing) > 32:
                existing = existing[-32:]
            _lru_put(_kf_cache, fkey, existing, _KF_CACHE_MAX)
    return keys


def ffmpeg_path() -> Optional[str]:
    """the project's ffmpeg (found once, shared with the music-app transcoder)"""
    from core.subsonic.transcode import ffmpeg
    return ffmpeg()
