"""keeping up: does a 4K conversion run at least as fast as it plays?

a 4K picture the GPU can't decode (AV1 on a GTX 1080) decodes on the CPU,
and a CPU that can't keep up makes a stream that stutters forever. so a 4K
conversion is timed while it starts: ffmpeg says how much video it has
made (``-progress``), and once WINDOW_SECONDS have passed since its first
frame the pace is judged. under MIN_SPEED (1.0x: as fast as it plays) is
too slow:

  * the stream that was too slow steps down to 1080p (an HLS session starts
    again at 1080p from the segment asked for; a piped stream is stepped
    down by the player, which asks again when its buffer runs thin)
  * this server remembers it for that kind of source (the encoder, the
    source's codec, HDR or not, 4K), so the next one starts at 1080p and
    never stutters first. remembered for KEEP_DAYS, or until the admin
    presses Test GPU

a stream the reader holds back (a paused player, a full buffer) isn't
judged: ffmpeg waits on the reader there, not on its own pace.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("player.pace")

MIN_SPEED = 1.0
# judged this long after the first frame came out (a 6 s segment and more)
WINDOW_SECONDS = 10.0
# a piped stream counts only when the reader spent this share of the
# window waiting on ffmpeg (else the reader set the pace)
STARVED_SHARE = 0.7
KEEP_DAYS = 14
CONFIG_KEY = "player.transcode_pace"
FOURK = 2000

_lock = threading.Lock()
_memory: Optional[Dict[str, Dict[str, Any]]] = None


def key(enc_key: Optional[str], codec: Any, hdr: Any, height: Any) -> Optional[str]:
    """what a pace is remembered by: the encoder, the source's codec, HDR or
    not (10-bit decodes slower) and 4K. None for a source under 4K: those
    always keep up"""
    try:
        h = int(height or 0)
    except (TypeError, ValueError):
        h = 0
    if h < FOURK:
        return None
    from core.video.direct_play import _norm
    return f"{enc_key or 'cpu'}:{_norm(codec) or 'unknown'}:{'hdr' if hdr else 'sdr'}:2160"


def _load() -> Dict[str, Dict[str, Any]]:
    try:
        from core.settings import config_manager
        raw = config_manager.get(CONFIG_KEY, {}) or {}
        return dict(raw) if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001 - nothing remembered: every 4K conversion is timed
        return {}


def _save(data: Dict[str, Dict[str, Any]]) -> None:
    try:
        from core.settings import config_manager
        config_manager.set(CONFIG_KEY, data)
    except Exception:  # noqa: BLE001 - kept in memory until the restart
        logger.debug("couldn't keep the conversion pace", exc_info=True)


def _mem() -> Dict[str, Dict[str, Any]]:
    global _memory
    if _memory is None:
        _memory = _load()
    return _memory


def too_slow(k: Optional[str], now: Optional[float] = None) -> bool:
    """this kind of 4K source was too slow to convert at 4K here, lately"""
    if not k:
        return False
    now = time.time() if now is None else now
    with _lock:
        hit = _mem().get(k)
    if not hit or not hit.get("slow"):
        return False
    return now - float(hit.get("at") or 0) < KEEP_DAYS * 86400


def record(k: Optional[str], speed: float, now: Optional[float] = None) -> bool:
    """keep how fast this kind of source converted at 4K. True: too slow"""
    if not k:
        return False
    slow = speed < MIN_SPEED
    with _lock:
        mem = _mem()
        mem[k] = {"slow": slow, "speed": round(float(speed), 2), "at": time.time() if now is None else now}
        snapshot = dict(mem)
    _save(snapshot)
    if slow:
        logger.info("converting %s at 4K ran at %.2fx, slower than it plays: 1080p from now on", k, speed)
    return slow


def forget() -> None:
    """the admin pressed Test GPU: every kind of source gets another go at 4K"""
    global _memory
    with _lock:
        _memory = {}
    _save({})


def remembered() -> List[Dict[str, Any]]:
    """what settings shows: each kind of source timed, and how fast"""
    with _lock:
        return [{"key": k, **v} for k, v in sorted(_mem().items())]


_OUT_US = re.compile(r"out_time_us=(\d+)")


def out_seconds(text: str) -> Optional[float]:
    """the last ``out_time_us`` in ffmpeg's -progress output: how much
    video it has made, in seconds. None when it hasn't said yet"""
    found = _OUT_US.findall(text or "")
    if not found:
        return None
    return int(found[-1]) / 1_000_000


_PROGRESS_LINE = re.compile(r"^[a-z0-9_]+=\S*$")


def without_progress(text: str) -> str:
    """ffmpeg's words with the -progress lines taken out"""
    return "\n".join(ln for ln in (text or "").splitlines() if not _PROGRESS_LINE.match(ln.strip()))


class Meter:
    """times one conversion. feed it ffmpeg's progress now and then; it
    answers once: True too slow, False keeps up (both remembered), or None
    while it's too soon or the reader set the pace"""

    def __init__(self, k: Optional[str], clock=time.monotonic):
        self.key = k
        self.clock = clock
        self.done = k is None
        self.first: Optional[tuple] = None
        self.speed: Optional[float] = None
        self.slow = False

    def feed(self, out_s: Optional[float], waited: Optional[float] = None,
             now: Optional[float] = None, paused_s: float = 0.0) -> Optional[bool]:
        """out_s: seconds of video made so far. waited: for a piped stream,
        the seconds the reader has spent waiting on ffmpeg since its first
        frame (None: nothing holds it back, an HLS session). paused_s: cumulative
        seconds the producer was SIGSTOP-throttled so paused time never skews speed."""
        if self.done or out_s is None:
            return None
        now = self.clock() if now is None else now
        paused = max(0.0, float(paused_s or 0.0))
        if self.first is None:
            if out_s > 0:
                self.first = (now, out_s, waited or 0.0, paused)
            return None
        t0, o0, w0 = self.first[:3]
        p0 = self.first[3] if len(self.first) > 3 else 0.0
        took = (now - t0) - max(0.0, paused - p0)
        if took < WINDOW_SECONDS:
            return None
        self.done = True
        if waited is not None and (waited - w0) < STARVED_SHARE * took:
            return None  # the reader was the slow one: nothing learned
        self.speed = (out_s - o0) / took
        self.slow = record(self.key, self.speed)
        return self.slow
