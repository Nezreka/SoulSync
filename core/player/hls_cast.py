"""VOD HLS transcoder for Chromecast so transcoded streams expose exact duration.

Piped fragmented MP4 (`empty_moov`) omits total duration in its header, which
causes Google's Styled Media Receiver to treat the rolling ~5s buffer as the
end of the file and loop its "Up Next in 5..4..3..5" banner. Serving an
``#EXT-X-PLAYLIST-TYPE:VOD`` HLS playlist with exact segment durations lets
Chromecast know the true duration from millisecond 0, seek natively, show the
TV-side "Up Next" card only in the final seconds, and play through an entire
Live Guide queue even when the phone screen is locked or off.

Implementation:
- ``render_vod_playlist(duration_sec, query_string)`` produces the full VOD
  ``.m3u8`` immediately from probed duration (6-second segments).
- On the first segment request (or a far seek), one ffmpeg (the segment
  muxer) starts at ``start_seg * SEGMENT_SECONDS`` and makes the next 30
  segments, cut at the same source times whichever session makes them: a
  segment from a session started at 0 and one started by a seek are the
  same frames (checked on real ffmpeg, tests/player/test_hls_real_ffmpeg.py).
- The next 30 are started a minute before they're asked for, once the ffmpeg
  before is done, and what it made stays a while for a piece asked for late.
- A copied picture (h264 that plays) is only copied when its keyframes are
  close enough for 6 second segments; otherwise, or when a long gap shows up
  later, the picture is converted.
- A GPU that fails before the first segment: that cast runs on the CPU.
- A 4K conversion (HEVC, for a device that plays it) is timed as it starts
  (core/player/pace): one slower than it plays starts again at 1080p from
  the segment asked for, and the server remembers that kind of source.
- Idle sessions are automatically stopped and their temp folders pruned.
- A song or a book has no picture (``Plan.picture``): its segments are only
  sound, for a roku that asked for it at another volume. a song's are 2
  seconds long (``segment_seconds``).
"""

from __future__ import annotations

import atexit
from collections import OrderedDict
import hashlib
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import child_processes
from core.player import timings, volume
from utils.logging_config import get_logger

logger = get_logger("player.hls_cast")

SEGMENT_SECONDS = 6
IDLE_TIMEOUT_SEC = 120.0
# a hero preview's session (the tv home's muted clip, core/player/hero_preview)
# nobody asked a segment of this long has been scrolled past
PREVIEW_IDLE_SEC = 20.0
WAIT_SEGMENT_TIMEOUT_SEC = 25.0
MAX_SESSIONS = 3
# a timed 4K session's -progress file, in its folder
PROGRESS_FILE = "progress.txt"
# segments one ffmpeg makes before the next session takes over (3 minutes):
# hard bound under all circumstances (§3a cut from 100 -> 30)
WINDOW_SEGMENTS = 30
# this close to a window's end the next one starts. it used to start when it was
# asked for, and every three minutes a show waited 4 to 13 seconds for a piece
NEXT_AHEAD_SEGMENTS = 10
# a song's segments. a player goes on from the start of one, so this is how
# much of a song someone hears again when they turn the volume in the middle.
# a book keeps the long ones: its playlist would be tens of thousands of lines
SONG_SEGMENT_SECONDS = 2
SONG_AT_MOST_SECONDS = 3600.0
# a song or a book is made this much at a time: 20 minutes, some 40 MB. each
# session starts its own AAC, and where one takes over from the last there's a
# tick a listener hears in a song and not under a film, so a song is made in
# one go
SOUND_WINDOW_SECONDS = 1200
# songs, books and films whose picture is copied, being made at once. only
# their sound is work, next to nothing, so they neither take a converter slot
# nor wait for one: four rokus at 80% volume would have used them all up
LIGHT_SESSIONS = 12
# Plex-class producer throttle: SIGSTOP ffmpeg once it is 60s (10 segments)
# ahead of the viewer, SIGCONT once the gap closes to half that (POSIX only)
AHEAD_SEGMENTS = 10
RESUME_AHEAD_SEGMENTS = 5
# bumped whenever hls_command() output-affecting construction changes (§3c)
# (2: a copied picture stays copied, so what was made under 1 is left behind.
# 3: the first piece has its sound from the first frame)
PLAN_VERSION = 3


def _throttle_enabled() -> bool:
    try:
        from core.player import hwaccel
        return bool(hwaccel.settings().get("hls_throttle", True))
    except Exception:  # noqa: BLE001
        return True


def sound_segment_seconds(seconds: Optional[float]) -> int:
    """how long the segments of a song or a book of this length are"""
    return SONG_SEGMENT_SECONDS if seconds and seconds <= SONG_AT_MOST_SECONDS else SEGMENT_SECONDS


def segment_seconds(plan) -> int:
    """how long this plan's segments are: the playlist and every session agree"""
    return SEGMENT_SECONDS if plan.picture else sound_segment_seconds(plan.seconds)


def segment_count(duration_sec: float, seg_sec: int = SEGMENT_SECONDS) -> int:
    if duration_sec <= 0:
        return 0
    return max(1, int(math.ceil(duration_sec / float(seg_sec))))


def render_vod_playlist(
    duration_sec: float,
    query_string: str = "",
    seg_sec: int = SEGMENT_SECONDS,
) -> str:
    """Build a deterministic VOD HLS media playlist with exact segment durations."""
    count = segment_count(duration_sec, seg_sec)
    if count <= 0:
        return ""
    suffix = f"?{query_string}" if query_string else ""
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{seg_sec}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    remaining = float(duration_sec)
    for idx in range(count):
        seg_dur = min(float(seg_sec), max(0.25, remaining))
        remaining = max(0.0, remaining - seg_dur)
        lines.append(f"#EXTINF:{seg_dur:.3f},")
        lines.append(f"seg/{idx}.ts{suffix}")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def _m3u8_quote(value: Any) -> str:
    return str(value or "").replace("\\", "\\\\").replace('"', "'").replace("\r", " ").replace("\n", " ")


def render_master_playlist(
    duration_sec: float,
    query_string: str = "",
    subtitles: Optional[List[Dict[str, Any]]] = None,
    *,
    bandwidth: int = 8_000_000,
    resolution: Optional[str] = None,
    autoselect: bool = False,
) -> str:
    """Build an HLS master playlist referencing the video media playlist plus
    toggleable segmented WebVTT subtitle renditions (G1).

    Uses ``AUTOSELECT=NO`` by default so clients never turn subtitles on
    unsolicited (opt in via ``autoselect=True`` when the client asked for
    default subtitle selection)."""
    if segment_count(duration_sec) <= 0:
        return ""
    suffix = f"?{query_string}" if query_string else ""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    text_subs = [s for s in (subtitles or []) if s.get("kind") == "text" and s.get("id")]
    if text_subs:
        for idx, sub in enumerate(text_subs):
            sid = str(sub["id"])
            lang = _m3u8_quote(sub.get("language") or "und")
            name = _m3u8_quote(sub.get("label") or sub.get("title") or sub.get("language") or f"Subtitle {idx + 1}")
            default = "YES" if (autoselect and sub.get("default")) else "NO"
            auto_str = "YES" if autoselect else "NO"
            forced = "YES" if sub.get("forced") else "NO"
            lines.append(
                f'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="{name}",'
                f'LANGUAGE="{lang}",DEFAULT={default},AUTOSELECT={auto_str},FORCED={forced},'
                f'URI="sub/{sid}/index.m3u8{suffix}"'
            )
    attrs = [f"BANDWIDTH={max(500_000, int(bandwidth))}"]
    if resolution:
        attrs.append(f"RESOLUTION={resolution}")
    if text_subs:
        attrs.append('SUBTITLES="subs"')
    lines.append("#EXT-X-STREAM-INF:" + ",".join(attrs))
    lines.append(f"media.m3u8{suffix}")
    return "\n".join(lines) + "\n"


def render_subtitle_playlist(
    duration_sec: float,
    query_string: str = "",
    seg_sec: int = SEGMENT_SECONDS,
) -> str:
    """Build a VOD HLS media playlist of segmented WebVTT files aligned to
    the video segment boundaries (G1)."""
    count = segment_count(duration_sec, seg_sec)
    if count <= 0:
        return ""
    suffix = f"?{query_string}" if query_string else ""
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{seg_sec}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    remaining = float(duration_sec)
    for idx in range(count):
        seg_dur = min(float(seg_sec), max(0.25, remaining))
        remaining = max(0.0, remaining - seg_dur)
        lines.append(f"#EXTINF:{seg_dur:.3f},")
        lines.append(f"seg/{idx}.vtt{suffix}")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


_VTT_TS = re.compile(
    r"^\s*(?:(\d{1,3}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,3}):)?(\d{2}):(\d{2})[.,](\d{3})(.*)$"
)


def _vtt_sec(h: Optional[str], m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def slice_vtt_segment(
    vtt_text: str,
    seg_idx: int,
    seg_sec: int = SEGMENT_SECONDS,
    mpegts_offset: int = 0,
) -> str:
    """Slice cues overlapping [seg_idx * seg_sec, (seg_idx + 1) * seg_sec)
    from a full WebVTT file and prepend the HLS X-TIMESTAMP-MAP header."""
    win_start = float(seg_idx * seg_sec)
    win_end = float((seg_idx + 1) * seg_sec)
    header = f"WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:{int(mpegts_offset)},LOCAL:00:00:00.000\n\n"
    blocks = re.split(r"\r?\n\r?\n+", (vtt_text or "").replace("\ufeff", "").strip())
    kept: List[str] = []
    for block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        ts_idx = None
        m = None
        for i, ln in enumerate(lines[:2]):
            mm = _VTT_TS.match(ln)
            if mm:
                ts_idx, m = i, mm
                break
        if m is None or ts_idx is None:
            continue
        c_start = _vtt_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        c_end = _vtt_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        if c_end > win_start and c_start < win_end:
            kept.append("\n".join(lines[ts_idx:]))
    if not kept:
        return header
    return header + "\n\n".join(kept) + "\n"


def window_times(start_seg: int, end_seg: int, first: float, t0: float = 0.0,
                 seg_sec: int = SEGMENT_SECONDS) -> str:
    """where a session cuts: every segment boundary after its first, through
    one past its window (so the window's last segment is closed by a cut,
    not by ffmpeg stopping), counted from ``first``, a time of the source's.
    ffmpeg's segment muxer counts them from the session's first packet: a list
    in source time skipped every cut of a session that didn't start at 0. an
    ffmpeg before 6 does want source time (``_cuts_in_source_time``)"""
    return ",".join(f"{t0 + k * seg_sec - first:.3f}" for k in range(start_seg + 1, end_seg + 2))


def _cuts_in_source_time(ffmpeg: str) -> bool:
    """an ffmpeg before 6.0 (debian 12, ubuntu 22.04). what 6 counts from the first packet
    it compares with the packet's own time: every keyframe past the start of a film was
    already late, so each was a cut and every piece after a skip was the wrong one"""
    found = re.search(r"ffmpeg version n?(\d+)\.", _ffmpeg_build_id(ffmpeg))
    return bool(found) and int(found.group(1)) < 6


_KF_CACHE_MAX = 256
_kf_cache: OrderedDict[Any, List[Tuple[float, float, List[float]]]] = OrderedDict()
_kf_lock = threading.Lock()


def clear_keyframe_cache() -> None:
    with _kf_lock:
        _kf_cache.clear()


def keyframes_between(ffprobe: str, source: str, a: float, b: float) -> Optional[List[float]]:
    """the video keyframes from a to b seconds (packets only, nothing decoded),
    cached in per-file windows so copy_start + copy_ok reuse one probe.
    None: couldn't tell"""
    from core.player import tracks as K
    fkey = K.file_key(source if "://" not in str(source) else None, ("hls-kf", str(source)))
    with _kf_lock:
        windows = _kf_cache.get(fkey)
        if windows is not None:
            _kf_cache.move_to_end(fkey)
            for lo, hi, cached_keys in windows:
                if lo <= a and hi >= b:
                    return [k for k in cached_keys if a - 0.001 <= k <= b]
    win_lo = max(0.0, a - 1.0)
    # as far as copy_ok looks and no further: three minutes were read here, half
    # a second more on a network drive for every start and every skip
    win_hi = max(b, a + (COPY_LOOKAHEAD_SEGMENTS + 1) * SEGMENT_SECONDS)
    cmd = [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
           "-of", "csv=p=0", "-read_intervals", f"{win_lo:.3f}%{win_hi:.3f}", source]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=30).stdout  # noqa: S603
    except Exception:  # noqa: BLE001 - no answer
        return None
    keys = []
    for line in out.splitlines():
        parts = line.strip().split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try:
                keys.append(float(parts[0]))
            except ValueError:
                continue
    keys.sort()
    if keys:
        with _kf_lock:
            existing = list(_kf_cache.get(fkey) or [])
            existing.append((win_lo, win_hi, keys))
            if len(existing) > 32:
                existing = existing[-32:]
            K._lru_put(_kf_cache, fkey, existing, _KF_CACHE_MAX)
    return [k for k in keys if a - 0.001 <= k <= b]


def copy_start(ffprobe: str, source: str, start_seg: int, t0: float = 0.0,
               seg_sec: int = SEGMENT_SECONDS) -> Optional[tuple]:
    """a copied picture can only start on a keyframe. (seek, keyframe): the
    -ss that lands on the first keyframe inside this segment's 6 seconds,
    and that keyframe's time, so every session cuts the same segments.
    None when there's no keyframe in there: too far apart to copy"""
    a = t0 + start_seg * seg_sec
    keys = keyframes_between(ffprobe, source, a, a + seg_sec - 0.001)
    if not keys:
        return None
    if start_seg == 0:
        return 0.0, keys[0]
    from core.player.transcode import SEEK_PAST
    after = [k for k in (keyframes_between(ffprobe, source, keys[0] + 0.001, keys[0] + seg_sec) or [])
             if k > keys[0] + 0.001]
    room = (after[0] - keys[0]) / 2 if after else SEEK_PAST
    return keys[0] - t0 + min(SEEK_PAST, room), keys[0]


def hls_command(
    ffmpeg: str,
    source: str,
    plan,
    start_seg: int,
    out_dir: str,
    enc: Optional[tuple] = None,
    can_tonemap: bool = False,
    seg_sec: int = SEGMENT_SECONDS,
    seek: Optional[tuple] = None,
    t0: float = 0.0,
    end_seg: Optional[int] = None,
) -> List[str]:
    """the session's ffmpeg: segments ``start_seg`` up to ``end_seg``.

    every session cuts at the same places in the source's time, so a segment
    is the same whichever session made it and the playlist's 6 second steps
    hold:
      * converted video gets a keyframe forced at every boundary
      * copied video starts on the first keyframe inside its first segment
        (``seek`` = copy_start's answer) and is cut at the first keyframe
        after each boundary
      * a song has no keyframes to wait for: it's cut at the boundary
    timestamps stay the source's own (-output_ts_offset), and the segment
    list (list.csv) says where each one really starts, which is how a
    copied file with a long gap between keyframes is caught.

    files are numbered from 0 in each session (seg_0.ts is ``start_seg``)."""
    from core.player import hwaccel
    from core.player import transcode as T

    if plan.out_codec == "hevc" and (enc is None or hwaccel.enc_for(enc).key not in hwaccel.HEVC):
        plan = plan.for_h264(can_tonemap=can_tonemap)  # the CPU makes H.264, as always
    end_seg = end_seg if end_seg is not None else start_seg + WINDOW_SEGMENTS
    start_sec = max(0.0, float(start_seg * seg_sec))
    from core.player.auto_quality import is_dv_only

    dv5 = is_dv_only(getattr(plan, "src_hdr", None))
    use_libplacebo = bool(plan.tonemap and dv5 and T.can_tonemap_dv5(ffmpeg))
    tonemap = use_libplacebo if dv5 else (plan.tonemap and can_tonemap)
    gpu_tm = bool(tonemap and not dv5 and not plan.copy_video and enc is not None and hwaccel.tonemap_support(ffmpeg, enc))
    pre, on_gpu, _dec = T.gpu_input(enc, plan, tonemap, gpu_tonemap=gpu_tm) if enc is not None else ([], False, None)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin"]
    if plan.pace and not plan.copy_video:
        # how much it has made, for the 4K pace (core/player/pace)
        cmd += ["-progress", os.path.join(out_dir, PROGRESS_FILE)]
    cmd += pre
    if plan.copy_video and seek is not None:
        ss, first = seek
    else:
        ss, first = start_sec, t0 + start_sec
    begin = None
    if ss > 0:
        if plan.copy_video and seek is not None:
            # ss is a moment past the keyframe the picture starts on, and the sound
            # started at ss: 0.3 s of picture alone. a roku stayed silent after that
            cmd += ["-noaccurate_seek"]
            begin = first - t0 - ss
        cmd += ["-ss", f"{ss:.3f}"]
    # read a segment past the window: its last cut needs the keyframe after it
    cmd += ["-t", f"{(end_seg + 2) * seg_sec - ss:.3f}", "-i", source]
    if plan.picture:
        cmd += ["-map", "[v]" if plan.burn is not None and not plan.copy_video else "0:v:0"]
    cmd += [
        "-map", f"0:a:{plan.audio}?",
        "-sn", "-dn",
    ]
    times = window_times(start_seg, end_seg, first, t0, seg_sec)
    if not plan.picture:
        cmd += ["-vn"]
    elif plan.copy_video:
        cmd += ["-c:v", "copy", "-bsf:v", _ANNEXB.get(_codec(plan), "h264_mp4toannexb")]
    else:
        eff_enc = enc or ("libx264", "CPU", [], "")
        live_n = T._live_transcode_count() if hwaccel.enc_for(eff_enc).key == "cpu" else None
        cpu_t = hwaccel.cpu_threads(live_n) if live_n else None
        cmd += T._video_args(eff_enc, plan, tonemap, on_gpu,
                             keyframes=["-force_key_frames", times, "-g", "48", "-sc_threshold", "0"],
                             threads=cpu_t, gpu_tonemap=gpu_tm, use_libplacebo=use_libplacebo)
    # a file's length is sometimes a guess (an old mp3): every segment the
    # playlist named is made, the last ones silent, or the player stops there
    # with an error
    end = min(plan.seconds or 0.0, float((end_seg + 2) * seg_sec))
    cmd += T.sound_args(plan, fill=max(0.0, end - ss), begin=begin)
    cmd += [
        "-output_ts_offset", f"{ss:.3f}",
        "-muxdelay", "0",
        "-muxpreload", "0",
        "-f", "segment",
        "-segment_format", "mpegts",
        "-segment_times", (window_times(start_seg, end_seg, t0, t0, seg_sec)
                           if start_seg and _cuts_in_source_time(ffmpeg) else times),
        "-segment_list", os.path.join(out_dir, "list.csv"),
        "-segment_list_type", "csv",
        "-reset_timestamps", "0",
        os.path.join(out_dir, "seg_%d.ts"),
    ]
    return cmd


@dataclass
class _HlsSession:
    key: str
    start_seg: int
    out_dir: str
    proc: subprocess.Popen
    err_path: Path
    err_file: object = None
    last_access: float = field(default_factory=time.monotonic)
    highest_written: int = -1
    # segments below this were deleted by the reaper
    trimmed_to: int = 0
    # the source time of the session's first frame, the source's own start,
    # copying the picture or not, and the encoder (for a GPU that fails)
    first: float = 0.0
    t0: float = 0.0
    copy: bool = False
    # a song's or a book's: no picture, no converter slot
    sound: bool = False
    enc: object = None
    hw_decode: object = None
    end_seg: int = 1 << 30
    # a 4K conversion's pace (core/player/pace.Meter), or None
    meter: object = None
    # the tv home's hero preview: bounded to its clip, the first to give its
    # slot up, and gone soon after nobody asks for it
    preview: bool = False
    # producer throttle bookkeeping (§3a) and active-serve protection (§3b)
    highest_produced: int = -1
    throttled: bool = False
    remote_source: bool = False
    paused_at: Optional[float] = None
    paused_total_s: float = 0.0
    throttle_lock: threading.Lock = field(default_factory=threading.Lock)
    serving: set = field(default_factory=set)
    # shared segment store signature (§3c), None when store disabled/preview
    cache_sig: Optional[str] = None
    # stopped by us. replaced: whoever waits for a piece of it asks again,
    # another session makes it
    closed: bool = False
    replaced: bool = False
    # the window after this one, made while this one still plays, and the one
    # before it, for a piece asked for late. they go when this one goes
    next_asked: bool = False
    next: Optional["_HlsSession"] = None
    before: Optional["_HlsSession"] = None

    def paused_seconds(self) -> float:
        """cumulative wall seconds this producer spent SIGSTOP-throttled"""
        with self.throttle_lock:
            extra = (max(0.0, time.monotonic() - self.paused_at)
                     if self.throttled and self.paused_at is not None else 0.0)
            return self.paused_total_s + extra

    def produced_frontier(self) -> int:
        """highest segment index complete on disk for this session"""
        listed = self.listed()
        hi = max(listed) if listed else self.highest_produced
        # also notice seg_k when seg_{k+1} has already opened
        try:
            for p in Path(self.out_dir).glob("seg_*.ts"):
                try:
                    rel = int(p.stem[4:])
                except ValueError:
                    continue
                idx = self.start_seg + rel
                if idx > hi and (self.seg_path(idx + 1).exists() or self.proc.poll() is not None):
                    hi = idx
        except OSError:
            pass
        if hi > self.highest_produced:
            self.highest_produced = hi
        return self.highest_produced

    def _pause_locked(self) -> bool:
        sigstop = getattr(signal, "SIGSTOP", None)
        if sigstop is None or os.name == "nt" or self.remote_source or self.throttled or self.proc.poll() is not None:
            return False
        try:
            self.proc.send_signal(sigstop)
            self.throttled = True
            self.paused_at = time.monotonic()
            return True
        except Exception:  # noqa: BLE001
            return False

    def _resume_locked(self) -> bool:
        sigcont = getattr(signal, "SIGCONT", None)
        if not self.throttled:
            return False
        if self.paused_at is not None:
            self.paused_total_s += max(0.0, time.monotonic() - self.paused_at)
            self.paused_at = None
        if sigcont is None or os.name == "nt" or self.proc.poll() is not None:
            self.throttled = False
            return False
        try:
            self.proc.send_signal(sigcont)
            self.throttled = False
            return True
        except Exception:  # noqa: BLE001
            self.throttled = False
            return False

    def pause_producer(self) -> bool:
        """SIGSTOP ffmpeg on POSIX when far ahead of the viewer"""
        with self.throttle_lock:
            return self._pause_locked()

    def resume_producer(self) -> bool:
        """SIGCONT ffmpeg on POSIX when the viewer catches up or seeks ahead"""
        with self.throttle_lock:
            return self._resume_locked()

    def sync_throttle(self, requested_seg: Optional[int] = None) -> None:
        """pause ffmpeg when produced - served >= AHEAD_SEGMENTS; resume
        immediately when a serve request asks past the produced frontier or
        when the gap closes to <= RESUME_AHEAD_SEGMENTS. Never throttles
        remote/HTTP inputs (SIGSTOP can time out upstream sockets), nor a
        song: it's made in seconds and then ffmpeg is gone."""
        if self.sound:
            return
        with self.throttle_lock:
            if (self.remote_source or not _throttle_enabled()
                    or getattr(signal, "SIGSTOP", None) is None or os.name == "nt"):
                if self.throttled:
                    self._resume_locked()
                return
            if self.proc.poll() is not None:
                if self.throttled:
                    self._resume_locked()
                return
            produced = self.produced_frontier()
            if requested_seg is not None and requested_seg > produced:
                self._resume_locked()
                return
            served = max(self.highest_written, requested_seg if requested_seg is not None else self.highest_written)
            gap = produced - served
            if not self.throttled and gap >= AHEAD_SEGMENTS:
                self._pause_locked()
            elif self.throttled and gap <= RESUME_AHEAD_SEGMENTS:
                self._resume_locked()

    def seg_path(self, idx: int) -> Path:
        # files are numbered from 0 in each session
        return Path(self.out_dir) / f"seg_{idx - self.start_seg}.ts"

    def listed(self) -> Dict[int, float]:
        """finished segments, from ffmpeg's list: segment -> where it starts, in
        the film. only the first says 0, wherever the session started"""
        out: Dict[int, float] = {}
        try:
            text = (Path(self.out_dir) / "list.csv").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        for line in text.splitlines():
            parts = line.strip().split(",")
            if len(parts) < 2 or not parts[0].startswith("seg_"):
                continue
            try:
                out[self.start_seg + int(parts[0][4:].split(".")[0])] = float(parts[1])
            except ValueError:
                continue
        return out

    def ready(self, idx: int) -> bool:
        """the segment is finished: ffmpeg listed it, started the next, or stopped
        by itself (one we stopped was in the middle of its last)"""
        if self.closed or not self.seg_path(idx).exists():
            return False
        return (idx in self.listed() or self.seg_path(idx + 1).exists()
                or self.proc.poll() is not None)

    def in_step(self, idx: int, seg_sec: int = SEGMENT_SECONDS) -> bool:
        """a copied segment starts inside its own 6 seconds. one that doesn't
        means a stretch with no keyframe: every later segment is off by one.
        a song has none to miss, it's cut where it's told"""
        if not self.copy or self.sound:
            return True
        starts = self.listed().get(idx)
        if starts is None:
            return True
        # this used to add the session's own start to a time that had it already:
        # no film stayed copied past its first three minutes, nor after a skip
        real = self.first if idx == self.start_seg else self.t0 + starts
        lo = self.t0 + idx * seg_sec
        return lo - 0.5 <= real < lo + seg_sec

    def too_slow(self) -> bool:
        """a timed 4K session that has run long enough and was slower than it plays"""
        if self.throttled:
            return False
        meter = self.meter
        if meter is None or meter.done:
            return False
        from core.player import pace
        try:
            with open(Path(self.out_dir) / PROGRESS_FILE, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 4096))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return False
        return bool(meter.feed(pace.out_seconds(text), paused_s=self.paused_seconds()))

    def read_stderr_tail(self, max_chars: int = 300) -> str:
        try:
            if self.err_path.exists():
                return self.err_path.read_text(encoding="utf-8", errors="replace").strip()[-max_chars:]
        except OSError:
            pass
        return ""

    def let_go(self, which: str) -> None:
        """stop the window after (``next``) or before (``before``) this one"""
        other = getattr(self, which)
        setattr(self, which, None)
        if other is not None:
            other.replaced = self.replaced or not self.closed
            other.close()

    def close(self) -> None:
        self.closed = True
        self.let_go("next")
        self.let_go("before")
        try:
            if self.throttled:
                self.resume_producer()
            if self.proc.poll() is None:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    logger.debug("cast-hls ffmpeg for %s didn't stop in 2s", self.key)
        except Exception as exc:  # noqa: BLE001
            logger.debug("cast-hls stopping ffmpeg for %s: %s", self.key, exc)
        try:
            if self.err_file is not None:
                self.err_file.close()
                self.err_file = None
        except Exception as exc:  # noqa: BLE001
            logger.debug("cast-hls closing the log for %s: %s", self.key, exc)
        shutil.rmtree(self.out_dir, ignore_errors=True)


_lock = threading.Lock()
_sessions: Dict[str, _HlsSession] = {}


# segments this far behind the newest one written are gone from disk: a cast
# seeking back that far starts a new session there anyway
KEEP_BEHIND_SEGMENTS = 30
REAP_EVERY_SEC = 30.0
_reaper: Optional[threading.Thread] = None


class Busy(Exception):
    """a hero preview found every slot taken by someone watching"""


def _is_sound(sess: "_HlsSession") -> bool:
    """a song's or a book's session"""
    return bool(getattr(sess, "sound", False))


def _is_light(sess: "_HlsSession") -> bool:
    """no picture is made for it: a song, or a film that's copied"""
    return _is_sound(sess) or bool(getattr(sess, "copy", False))


def _idle_limit(sess: "_HlsSession") -> float:
    return PREVIEW_IDLE_SEC if sess.preview else IDLE_TIMEOUT_SEC


def _prune_locked(now: float) -> None:
    """idle sessions stop: ffmpeg killed, temp folder gone"""
    stale = [k for k, s in _sessions.items() if now - s.last_access > _idle_limit(s)]
    for k in stale:
        _sessions.pop(k).close()


def _room_for_preview_locked(keep: str) -> bool:
    """a preview may start: a free slot, or one another preview holds. it
    never takes a slot from someone watching"""
    others = [s for k, s in _sessions.items() if k != keep and not _is_light(s)]
    return len(others) < _max_sessions() or any(s.preview for s in others)


def _make_room_locked(preview: bool = False, light: bool = False) -> None:
    """a new session needs a slot: a hero preview gives its slot up first,
    then the longest idle one. a new preview takes only a preview's slot
    (Busy when every slot is someone watching). what costs next to nothing
    has a room of its own"""
    limit = LIGHT_SESSIONS if light else _max_sessions()
    while True:
        alike = [k for k, s in _sessions.items() if _is_light(s) == light]
        if not alike or len(alike) < limit:
            return
        previews = [k for k in alike if _sessions[k].preview]
        if previews:
            pool = previews
        elif preview:
            raise Busy()
        else:
            pool = alike
        oldest_key = min(pool, key=lambda k: _sessions[k].last_access)
        oldest = _sessions.pop(oldest_key)
        oldest.replaced = True
        oldest.close()


def watching_sessions() -> int:
    """sessions serving someone watching (hero previews and songs left out)"""
    with _lock:
        return sum(1 for s in _sessions.values() if not s.preview and not _is_sound(s))


def transcoding_sessions() -> int:
    """watching sessions actually encoding video (copy-only remuxes excluded,
    so remuxing casts don't pause background work in the governor)"""
    with _lock:
        return sum(1 for s in _sessions.values() if not s.preview and not getattr(s, "copy", False))


def cpu_transcoding_sessions() -> int:
    """watching sessions encoding video on the CPU"""
    with _lock:
        return sum(
            1 for s in _sessions.values()
            if not s.preview and not getattr(s, "copy", False)
            and getattr(s.enc, "key", "cpu") == "cpu"
        )


def release_serving(session_key: str, seg_idx: int) -> None:
    """unmark ``seg_idx`` as actively being read by send_file"""
    with _lock:
        sess = _sessions.get(session_key)
        for s in (sess, getattr(sess, "before", None)):
            if s is not None and hasattr(s, "serving"):
                s.serving.discard(seg_idx)


def _trim_locked() -> None:
    """a running cast keeps only the segments near where it's playing:
    a whole movie of .ts files would otherwise pile up in the temp folder"""
    for sess in _sessions.values():
        if sess.before is not None and sess.highest_written >= sess.start_seg + NEXT_AHEAD_SEGMENTS:
            sess.let_go("before")
        floor = sess.highest_written - KEEP_BEHIND_SEGMENTS
        if floor <= sess.start_seg:
            continue
        for idx in range(max(sess.start_seg, sess.trimmed_to), floor):
            if idx in sess.serving:
                continue
            try:
                sess.seg_path(idx).unlink()
            except OSError:
                pass
        sess.trimmed_to = floor


def reap_once(now: Optional[float] = None) -> None:
    with _lock:
        _prune_locked(time.monotonic() if now is None else now)
        _trim_locked()
        active = [s for sess in _sessions.values() for s in (sess, sess.next) if s is not None]
    for sess in active:
        sess.sync_throttle()


def _reap_loop() -> None:
    """a cast someone stopped never asks for another segment, so nothing
    would ever prune it: ffmpeg kept transcoding the whole title to disk"""
    global _reaper
    while True:
        time.sleep(REAP_EVERY_SEC)
        try:
            reap_once()
        except Exception as exc:  # noqa: BLE001
            logger.debug("cast-hls reaper: %s", exc)
        with _lock:
            if not _sessions:
                _reaper = None
                return


def _ensure_reaper_locked() -> None:
    global _reaper
    if _reaper is None or not _reaper.is_alive():
        _reaper = threading.Thread(target=_reap_loop, name="cast-hls-reaper", daemon=True)
        _reaper.start()


def close_all() -> None:
    with _lock:
        for k in list(_sessions):
            _sessions.pop(k).close()


def close_others(prefix: str, keep: str) -> None:
    """stop every session under ``prefix`` but ``keep``: a screen that
    switched its audio track or subtitle is converting the item again
    under a new key, and the old conversion would otherwise run on until
    it idles out"""
    with _lock:
        for k in [k for k in _sessions if k.startswith(prefix) and k != keep]:
            _sessions.pop(k).close()


# the server stopping: no ffmpeg left transcoding into a temp folder
atexit.register(close_all)


# casts that can't copy their picture after all (keyframes too far apart),
# casts whose GPU decode failed, casts whose GPU failed, and 4K casts that
# couldn't keep up: their next session converts / decodes on the CPU and
# still encodes on the GPU / runs on the CPU / runs at 1080p
_no_copy: set = set()
_cpu_decode: set = set()
_cpu_only: set = set()
_slow: set = set()
_start_locks: Dict[str, threading.Lock] = {}
# how far ahead a copied picture's keyframes are checked before copying
COPY_LOOKAHEAD_SEGMENTS = 10


def _max_sessions() -> int:
    try:
        from core.player import hwaccel
        return hwaccel.settings()["slots"]
    except Exception:  # noqa: BLE001
        return MAX_SESSIONS


def copy_ok(ffprobe: str, source: str, start_seg: int, t0: float = 0.0,
            seg_sec: int = SEGMENT_SECONDS) -> Optional[tuple]:
    """copy_start, plus a look a minute ahead: every 6 seconds there has a
    keyframe, or the picture is converted from the start rather than
    found out a few segments in"""
    seek = copy_start(ffprobe, source, start_seg, t0, seg_sec)
    if seek is None:
        return None
    a = t0 + start_seg * seg_sec
    keys = keyframes_between(ffprobe, source, a, a + COPY_LOOKAHEAD_SEGMENTS * seg_sec)
    if keys is None:
        return seek
    if keys:
        last = keys[-1]
        for k in range(start_seg, start_seg + COPY_LOOKAHEAD_SEGMENTS):
            lo = t0 + k * seg_sec
            if lo + seg_sec > last + seg_sec:
                break  # past the last keyframe seen: the end of the file, or not read
            if not any(lo <= x < lo + seg_sec for x in keys):
                return None
    return seek


# a copied picture in a .ts segment: h264 and hevc only. av1 and vp9 have no
# place in mpeg-ts a player reads (a roku that decodes av1 got a segment
# ffmpeg couldn't write), so they're converted. each keeps its own annex b
# filter: the h264 one fails on hevc
_ANNEXB = {"h264": "h264_mp4toannexb", "hevc": "hevc_mp4toannexb"}


def _codec(plan) -> str:
    from core.video.direct_play import _norm
    return _norm(getattr(plan, "src_codec", None) or "")


def _made_after_all(p, can_tonemap: bool, why: str):
    """the plan for a picture that can't be copied from here on: an HEVC one
    stays what it is (Plan.instead), anything else becomes H.264"""
    from dataclasses import replace
    if p.instead is not None:
        return replace(p.instead, reasons=[*p.instead.reasons, why])
    return replace(p, copy_video=False,
                   tonemap=bool(p.src_hdr) and not p.keep_hdr and can_tonemap,
                   reasons=[*p.reasons, why])


def _start(session_key: str, seg_idx: int, ffmpeg: str, source: str, plan, enc,
           can_tonemap: bool, t0: float, preview_end_seg: Optional[int] = None) -> _HlsSession:
    """a new ffmpeg from ``seg_idx`` (keyframes probed outside the main lock)"""
    from core.player import hwaccel
    from core.player import transcode as T
    p = plan
    seek = None
    copies = p.copy_video and p.picture
    if copies and _codec(p) not in _ANNEXB:
        p = _made_after_all(p, can_tonemap, f"{(_codec(p) or 'this').upper()} video can't go in HLS segments")
    elif copies:
        if session_key not in _no_copy:
            seek = copy_ok(T.ffprobe_for(ffmpeg), source, seg_idx, t0)
        if seek is None:
            p = _made_after_all(p, can_tonemap, "keyframes too far apart to copy")
    if session_key in _cpu_only:
        enc = hwaccel.CPU
    elif session_key in _cpu_decode:
        p = p.cpu_decoded()  # same size and codec, the GPU still encodes
    if p.out_codec == "hevc" and hwaccel.enc_for(enc).key not in hwaccel.HEVC:
        p = p.for_h264(can_tonemap=can_tonemap)
    out_dir = tempfile.mkdtemp(prefix="ss_cast_hls_")
    seg_sec = segment_seconds(p)
    end_seg = seg_idx + (WINDOW_SEGMENTS if p.picture else SOUND_WINDOW_SECONDS // seg_sec)
    if preview_end_seg is not None:
        # a hero preview converts its clip and stops
        end_seg = max(seg_idx + 1, min(end_seg, preview_end_seg))
    cmd = hls_command(ffmpeg, source, p, seg_idx, out_dir, enc=enc, can_tonemap=can_tonemap,
                      seg_sec=seg_sec, seek=seek, t0=t0, end_seg=end_seg)
    _pre, _gpu, hw_decode = T.gpu_input(enc, p, p.tonemap and can_tonemap) if enc is not None else (None, None, None)
    # stderr to a file in out_dir, not a pipe: Windows pipes have a 4 KB buffer
    # and deadlock ffmpeg on noisy files
    err_path = Path(out_dir) / "ffmpeg.log"
    err_file = open(err_path, "wb")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err_file,  # noqa: S603 - our own argv
                                env=child_processes.env())
    except Exception:
        err_file.close()
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    return _HlsSession(
        key=session_key, start_seg=seg_idx, out_dir=out_dir, proc=proc, err_path=err_path,
        err_file=err_file, last_access=time.monotonic(), highest_written=seg_idx - 1,
        first=(seek[1] if seek else t0 + seg_idx * seg_sec), t0=t0,
        copy=p.copy_video, sound=not p.picture, enc=None if p.copy_video else _job_enc(enc, p),
        hw_decode=hw_decode, end_seg=end_seg, meter=_meter(p), preview=preview_end_seg is not None,
        remote_source="://" in str(source))


def _job_enc(enc, p):
    """the encoder the session really runs (its HEVC one for an HEVC plan)"""
    from core.player import hwaccel
    e = hwaccel.enc_for(enc) if enc is not None else hwaccel.CPU
    return hwaccel.as_hevc(e) if p.out_codec == "hevc" else e


def _meter(p):
    if not p.pace or p.copy_video:
        return None
    from core.player import pace
    return pace.Meter(p.pace)


def _session_for(session_key: str, seg_idx: int, ffmpeg: str, source: str, plan, enc,
                 can_tonemap: bool, t0: float, preview_end_seg: Optional[int] = None) -> _HlsSession:
    now = time.monotonic()
    preview = preview_end_seg is not None
    with _lock:
        _prune_locked(now)
        # one that's there already doesn't wait for another being started
        sess = _at_hand_locked(session_key, seg_idx, now)
        if sess is not None:
            return sess
        start_lock = _start_locks.setdefault(session_key, threading.Lock())
    with start_lock:
        with _lock:
            sess = _at_hand_locked(session_key, seg_idx, now)
            if sess is not None:
                return sess
            if preview and not _room_for_preview_locked(session_key):
                raise Busy()
        new = _start(session_key, seg_idx, ffmpeg, source, plan, enc, can_tonemap, t0, preview_end_seg)
        with _lock:
            old = _sessions.pop(session_key, None)
            if old is not None:
                old.replaced = True
                old.close()
            try:
                _make_room_locked(preview, _is_light(new))
            except Busy:
                new.close()
                raise
            _sessions[session_key] = new
            _ensure_reaper_locked()
        return new


def _at_hand_locked(session_key: str, seg_idx: int, now: float) -> Optional[_HlsSession]:
    """the session that makes this piece: the one playing, the one before it,
    or the next one, which takes over with its first piece"""
    sess = _sessions.get(session_key)
    if sess is None:
        return None
    for s in (sess, sess.before):
        if s is not None and _reusable(s, seg_idx):
            sess.last_access = now
            return s
    new = sess.next
    if new is None or not _reusable(new, seg_idx):
        return None
    sess.let_go("before")
    sess.next, new.before = None, sess
    new.last_access = now
    _sessions.pop(session_key)
    _make_room_locked(light=_is_light(new))
    _sessions[session_key] = new
    return new


def _start_next(sess: _HlsSession, sig: Optional[str], ffmpeg: str, source: str, plan, enc,
                can_tonemap: bool, t0: float) -> None:
    """the viewer is near the end of this window: start the one after it. only
    once this one's ffmpeg is done, so nobody has two running"""
    after = sess.end_seg
    total = segment_count(getattr(plan, "seconds", None) or 0.0, segment_seconds(plan))
    if (sess.next_asked or sess.preview or sess.highest_written < after - NEXT_AHEAD_SEGMENTS
            or (total and after >= total) or sess.proc.poll() is None or not sess.seg_path(after - 1).exists()):
        return
    with _lock:
        if sess.next_asked or _sessions.get(sess.key) is not sess:
            return
        sess.next_asked = True
        start_lock = _start_locks.setdefault(sess.key, threading.Lock())
    if _store_get(sig, after) is not None:
        return  # seen before: it's all there

    def make() -> None:
        # whoever asks for its first piece meanwhile waits for this one
        with start_lock:
            with _lock:
                if _sessions.get(sess.key) is not sess:
                    return
            try:
                new = _start(sess.key, after, ffmpeg, source, plan, enc, can_tonemap, t0)
            except Exception as exc:  # noqa: BLE001 - asked for, it's tried again
                logger.debug("cast-hls next window for %s: %s", sess.key, exc)
                return
            new.cache_sig = sig
            with _lock:
                # a copied film whose next stretch has to be converted needs a slot
                full = (_is_light(sess) and not _is_light(new)
                        and sum(not _is_light(s) for s in _sessions.values()) >= _max_sessions())
                if _sessions.get(sess.key) is sess and not full:
                    sess.next = new
                    return
            new.close()

    threading.Thread(target=make, name="cast-hls-next", daemon=True).start()


def _reusable(sess: _HlsSession, seg_idx: int) -> bool:
    if seg_idx < sess.start_seg or seg_idx >= sess.end_seg:
        return False
    if sess.seg_path(seg_idx).exists():
        return True
    frontier = max(sess.start_seg, sess.highest_written, sess.highest_produced)
    if seg_idx > frontier + 6:
        return False
    return sess.proc.poll() is None


def _drop(sess: _HlsSession) -> None:
    with _lock:
        if _sessions.get(sess.key) is sess:
            _sessions.pop(sess.key)
    sess.replaced = True
    sess.close()


def _remember(bucket: set, key: str) -> None:
    if len(bucket) > 500:
        bucket.clear()
    bucket.add(key)


# ── shared content-addressed segment store (§3c) ─────────────────────────

_build_ids: Dict[str, str] = {}
_build_id_lock = threading.Lock()
_store_lock = threading.Lock()
_store_total_bytes: Optional[int] = None
_store_root_tracked: Optional[Path] = None
# The next oldest files from the last eviction. Protected by _store_lock.
_store_oldest: List[Tuple[int, int, Path]] = []


def segment_cache_dir() -> Path:
    """Location for the shared HLS segment cache (§3c).

    Defaults to the temp/transcode working folder so 2 GB of regenerable
    segments stay off the database disk. Overridable via
    ``SOULSYNC_SEGMENT_CACHE_DIR`` or ``player.transcode.segment_cache_dir``."""
    env = os.environ.get("SOULSYNC_SEGMENT_CACHE_DIR", "").strip()
    if env:
        return Path(env)
    try:
        from core.settings import config_manager
        cfg = str(config_manager.get("player.transcode.segment_cache_dir", "") or "").strip()
        if cfg:
            return Path(cfg)
    except Exception:  # noqa: BLE001
        logger.debug("segment_cache_dir config lookup failed; using temp dir", exc_info=True)
    return Path(tempfile.gettempdir()) / "soulsync-hls-segments"


def _segment_cache_cap_bytes() -> int:
    try:
        from core.player import hwaccel
        gb = float(hwaccel.settings().get("segment_cache_gb", 0.0) or 0.0)
        return max(0, int(gb * 1024 * 1024 * 1024))
    except Exception:  # noqa: BLE001
        return 0


def _ffmpeg_build_id(ffmpeg: str) -> str:
    """ffmpeg binary identity (version/build line) so an ffmpeg upgrade never
    serves stale segments under a previously valid plan signature"""
    with _build_id_lock:
        hit = _build_ids.get(ffmpeg)
    if hit is not None:
        return hit
    ident = str(ffmpeg)
    try:
        res = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True,  # noqa: S603
                             errors="replace", timeout=10)
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()][:2]
        if lines:
            ident = "|".join(lines)
    except Exception:  # noqa: BLE001
        logger.debug("couldn't read ffmpeg version for segment cache key", exc_info=True)
    with _build_id_lock:
        _build_ids[ffmpeg] = ident
    return ident


def plan_signature(
    source_origin: str,
    plan,
    enc: Any,
    can_tonemap: bool,
    ffmpeg: str,
) -> str:
    """deterministic content-address signature over file identity, every
    output-affecting plan field, encoder backend, speed preset, PLAN_VERSION,
    and the ffmpeg binary build identity itself"""
    from core.player import hwaccel
    from core.player import tracks as K
    e = hwaccel.enc_for(enc) if enc is not None else hwaccel.CPU
    fkey = K.file_key(source_origin if "://" not in str(source_origin) else None,
                      ("src", str(source_origin)))
    speed = hwaccel.settings().get("speed", "balanced")
    payload = repr((
        PLAN_VERSION,
        _ffmpeg_build_id(ffmpeg),
        fkey,
        bool(getattr(plan, "copy_video", False)),
        bool(getattr(plan, "copy_audio", False)),
        getattr(plan, "out_codec", "h264"),
        getattr(plan, "height", None),
        getattr(plan, "cap", None),
        bool(getattr(plan, "tonemap", False) and can_tonemap),
        int(getattr(plan, "audio", 0) or 0),
        getattr(plan, "burn", None),
        int(getattr(plan, "delay_ms", 0) or 0),
        bool(getattr(plan, "keep_hdr", False)),
        bool(getattr(plan, "deinterlace", False)),
        int(getattr(plan, "out_channels", 2) or 2),
        getattr(plan, "src_codec", None),
        e.key, e.device, tuple(e.extra),
        speed,
        # the volume, for one that isn't the file's own: everything stored
        # before there was one keeps its name
        *((("gain", plan.gain),) if getattr(plan, "gain", volume.FULL) != volume.FULL else ()),
        *((("eq", plan.eq),) if getattr(plan, "eq", ()) else ()),
        *((("level", plan.level),) if getattr(plan, "level", 0.0) else ()),
        # a film's own sound, which depends on the speakers it was mixed for
        *((("film", plan.even, plan.voices, plan.src_channels),)
          if getattr(plan, "even", "") or getattr(plan, "voices", False) else ()),
        # a copied HEVC picture that stays HEVC where copying stops
        *((("then", plan.instead.out_codec, plan.instead.keep_hdr, plan.instead.height, plan.instead.cap),)
          if getattr(plan, "instead", None) is not None else ()),
        *(() if getattr(plan, "picture", True) else ("sound", segment_seconds(plan))),
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _store_path(sig: str, seg_idx: int) -> Path:
    return segment_cache_dir() / sig[:2] / sig / f"{seg_idx}.ts"


def _store_get(sig: Optional[str], seg_idx: int) -> Optional[Path]:
    if not sig or _segment_cache_cap_bytes() <= 0:
        return None
    p = _store_path(sig, seg_idx)
    try:
        if p.is_file() and p.stat().st_size > 0:
            try:
                os.utime(p, None)
            except OSError:
                pass
            return p
    except OSError:
        return None
    return None


def _store_rebuild_total_locked(root: Path) -> int:
    global _store_total_bytes, _store_root_tracked
    total = 0
    if root.exists():
        for path in root.rglob("*.ts"):
            try:
                total += path.stat().st_size
            except OSError:
                continue
    _store_oldest.clear()
    _store_total_bytes = total
    _store_root_tracked = root
    return total


def _store_evict_locked(cap: int, root: Optional[Path] = None) -> None:
    global _store_total_bytes, _store_root_tracked
    root = root or segment_cache_dir()
    if not root.exists():
        _store_oldest.clear()
        _store_total_bytes = 0
        _store_root_tracked = root
        return
    if _store_total_bytes is None or _store_root_tracked != root:
        _store_rebuild_total_locked(root)
    if (_store_total_bytes or 0) <= cap:
        return
    # A full cache used to walk and sort every .ts for every segment.
    # Recheck each saved candidate before deleting it. Hits touch mtime,
    # so a segment replayed since the scan is no longer an eviction target.
    while _store_oldest and _store_total_bytes > cap:
        mtime, size, path = _store_oldest.pop()
        try:
            stat = path.stat()
            if stat.st_size != size:
                _store_rebuild_total_locked(root)
                break
            if stat.st_mtime_ns != mtime:
                continue
            path.unlink()
            _store_total_bytes -= size
        except FileNotFoundError:
            _store_rebuild_total_locked(root)
        except OSError:
            continue
    if _store_total_bytes <= cap:
        return
    files: List[Tuple[int, int, Path]] = []
    total = 0
    for path in root.rglob("*.ts"):
        try:
            st = path.stat()
        except OSError:
            continue
        total += st.st_size
        files.append((st.st_mtime_ns, st.st_size, path))
    if total <= cap:
        _store_total_bytes = total
        return
    files.sort(key=lambda x: x[0])
    for index, (_mtime, sz, path) in enumerate(files):
        if total <= cap:
            _store_oldest.extend(reversed(files[index:index + 128]))
            break
        try:
            path.unlink()
            total -= sz
        except OSError:
            pass
    _store_total_bytes = max(0, total)


def _store_put(sig: Optional[str], seg_idx: int, src: Path) -> Optional[Path]:
    global _store_total_bytes, _store_root_tracked
    cap = _segment_cache_cap_bytes()
    if not sig or cap <= 0 or not src.is_file():
        return None
    root = segment_cache_dir()
    dest = root / sig[:2] / sig / f"{seg_idx}.ts"
    tmp = None
    try:
        if src.stat().st_size > cap:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        shutil.copyfile(src, tmp)
        new_sz = tmp.stat().st_size
        with _store_lock:
            if _store_total_bytes is None or _store_root_tracked != root:
                _store_rebuild_total_locked(root)
            try:
                old_sz = dest.stat().st_size if dest.exists() else 0
            except OSError:
                old_sz = 0
            os.replace(tmp, dest)
            tmp = None
            _store_total_bytes = max(0, (_store_total_bytes or 0) - old_sz + new_sz)
            if _store_total_bytes > cap:
                _store_evict_locked(cap, root)
                if not dest.is_file():
                    return None
        return dest
    except OSError:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def segment_cache_usage() -> Dict[str, Any]:
    root = segment_cache_dir()
    total = 0
    count = 0
    if root.exists():
        for p in root.rglob("*.ts"):
            try:
                total += p.stat().st_size
                count += 1
            except OSError:
                pass
    cap_bytes = _segment_cache_cap_bytes()
    return {
        "bytes": total,
        "segments": count,
        "cap_gb": round(cap_bytes / (1024 ** 3), 2) if cap_bytes else 0.0,
    }


def clear_segment_cache() -> int:
    global _store_total_bytes, _store_root_tracked
    root = segment_cache_dir()
    gone = 0
    with _store_lock:
        if root.exists():
            for p in root.rglob("*.ts"):
                try:
                    p.unlink()
                    gone += 1
                except OSError:
                    pass
        _store_oldest.clear()
        _store_total_bytes = 0
        _store_root_tracked = root
    return gone


def _gpu_decode_stuck(sess: "_HlsSession", began: float) -> bool:
    """a session decoding on the GPU that has written nothing and either
    said the GPU can't decode the stream or has been at it too long"""
    if getattr(sess, "throttled", False) or sess.hw_decode is None or sess.proc.poll() is not None:
        return False
    now = time.monotonic()
    if any(Path(sess.out_dir).glob("seg_*.ts")):
        return False
    from core.player import hwaccel
    if now - began >= hwaccel.DECODE_STALL_SECONDS:
        return True
    return hwaccel.decode_refused(sess.read_stderr_tail(4000))


def get_segment_path(
    session_key: str,
    seg_idx: int,
    ffmpeg: str,
    source_origin: str,
    plan,
    enc: Optional[tuple] = None,
    can_tonemap: bool = False,
    t0: float = 0.0,
    preview_end_seg: Optional[int] = None,
) -> Optional[Path]:
    """Return the on-disk Path for MPEG-TS segment ``seg_idx``, consulting
    the shared segment store first (for non-preview plays), then starting or
    reusing a throttled session. Serves directly from disk via send_file."""
    from core.player import hwaccel
    started = timings.perf_counter()
    pending_mark = None
    asked = plan

    def as_it_is_made():
        p = asked.stepped_down() if session_key in _slow else asked
        return p, (None if preview_end_seg is not None or _segment_cache_cap_bytes() <= 0
                   else plan_signature(source_origin, p, enc, can_tonemap, ffmpeg))

    plan, sig = as_it_is_made()
    hit = _store_get(sig, seg_idx)
    if hit is not None:
        timings.record("hls_hit", started)
        return hit
    timings.record("hls_miss", started)
    stuck = False
    tries = swaps = 0
    while tries < 4 and swaps < 8:
        tries += 1
        setup = timings.perf_counter()
        sess = _session_for(session_key, seg_idx, ffmpeg, source_origin, plan, enc, can_tonemap, t0,
                            preview_end_seg)
        timings.record("hls_session", setup)
        waiting = timings.perf_counter()
        if sig and getattr(sess, "cache_sig", None) is None and hasattr(sess, "cache_sig"):
            sess.cache_sig = sig
        # serve-path throttle check BEFORE waiting: a viewer seeking into a
        # parked session's unwritten range wakes ffmpeg immediately instead
        # of timing out into a 504 (§3a)
        if hasattr(sess, "sync_throttle"):
            sess.sync_throttle(requested_seg=seg_idx)
        target = sess.seg_path(seg_idx)
        began = time.monotonic()
        deadline = began + WAIT_SEGMENT_TIMEOUT_SEC
        outcome = "timeout"
        checked_at = 0.0
        while time.monotonic() < deadline:
            if getattr(sess, "closed", False):
                # a player asks for a few pieces at once, in any order, and the one before
                # this started a session of its own. that was taken for the GPU failing,
                # and the rest of the film was made on the CPU
                outcome = "replaced" if sess.replaced else "ended"
                break
            if sess.ready(seg_idx):
                if not sess.in_step(seg_idx):
                    outcome = "off_step"
                    break
                try:
                    ok_size = target.is_file() and target.stat().st_size > 0
                except OSError:
                    ok_size = False
                if ok_size:
                    with _lock:
                        sess.last_access = time.monotonic()
                        if seg_idx > sess.highest_written:
                            sess.highest_written = seg_idx
                        if hasattr(sess, "serving"):
                            sess.serving.add(seg_idx)
                    if hasattr(sess, "sync_throttle"):
                        sess.sync_throttle(requested_seg=seg_idx)
                    if hasattr(sess, "next_asked"):
                        _start_next(sess, sig, ffmpeg, source_origin, plan, enc, can_tonemap, t0)
                    if pending_mark is not None:
                        hwaccel.mark_failed(ffmpeg, *pending_mark)
                    timings.record("hls_wait", waiting)
                    storing = timings.perf_counter()
                    cached = _store_put(getattr(sess, "cache_sig", None), seg_idx, target)
                    if cached is not None:
                        timings.record("hls_store", storing)
                        release_serving(session_key, seg_idx)
                        return cached
                    return target
            if time.monotonic() - checked_at >= 1.0:
                checked_at = time.monotonic()
                if hasattr(sess, "sync_throttle"):
                    sess.sync_throttle(requested_seg=seg_idx)
                if _gpu_decode_stuck(sess, began):
                    outcome, stuck = "gpu_failed", True
                    break
                if sess.too_slow():
                    outcome = "too_slow"
                    break
            if sess.proc.poll() is not None and not target.exists() and not getattr(sess, "closed", False):
                gpu = sess.enc is not None and getattr(sess.enc, "key", "cpu") != "cpu"
                outcome = "gpu_failed" if gpu and not any(Path(sess.out_dir).glob("seg_*.ts")) \
                    and sess.proc.returncode not in (0, None) else "ended"
                break
            time.sleep(0.08)
        if outcome == "replaced":
            tries, swaps = tries - 1, swaps + 1
            plan, sig = as_it_is_made()
            continue
        if outcome == "off_step":
            logger.info("cast %s: keyframes too far apart at segment %d, converting the picture from here",
                        session_key, seg_idx)
            _remember(_no_copy, session_key)
            _drop(sess)
            continue
        if outcome == "too_slow":
            logger.info("cast %s: 4K couldn't keep up, 1080p from segment %d", session_key, seg_idx)
            _remember(_slow, session_key)
            _drop(sess)
            plan, sig = as_it_is_made()
            continue
        if outcome == "gpu_failed":
            err = sess.read_stderr_tail(2000)
            reason = hwaccel._words(err.encode())
            by_encoder = not hwaccel.decode_refused(err) and hwaccel.encoder_failed(err, sess.enc)
            if sess.hw_decode is not None and (stuck or not by_encoder):
                pending_mark = (sess.enc, sess.hw_decode, reason)
                _remember(_cpu_decode, session_key)
            else:
                pending_mark = (sess.enc, None, reason)
                _remember(_cpu_only, session_key)
            stuck = False
            _drop(sess)
            continue
        if outcome == "ended":
            err = sess.read_stderr_tail()
            if err:
                logger.warning("cast-hls ffmpeg exited (%s) for %s seg %d: %s",
                               sess.proc.returncode, session_key, seg_idx, err)
        return None
    return None


def get_segment_bytes(
    session_key: str,
    seg_idx: int,
    ffmpeg: str,
    source_origin: str,
    plan,
    enc: Optional[tuple] = None,
    can_tonemap: bool = False,
    t0: float = 0.0,
    preview_end_seg: Optional[int] = None,
) -> Optional[bytes]:
    """Return the MPEG-TS bytes for ``seg_idx`` (thin wrapper over
    get_segment_path for internal/test callers)."""
    path = get_segment_path(
        session_key=session_key,
        seg_idx=seg_idx,
        ffmpeg=ffmpeg,
        source_origin=source_origin,
        plan=plan,
        enc=enc,
        can_tonemap=can_tonemap,
        t0=t0,
        preview_end_seg=preview_end_seg,
    )
    if path is None:
        return None
    try:
        data = path.read_bytes()
        return data or None
    except OSError:
        return None
    finally:
        release_serving(session_key, seg_idx)
