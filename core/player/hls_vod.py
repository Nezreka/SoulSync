"""Segmented HLS VOD transcoding, smart client capability negotiation,
mid-stream quality switching, and HDR -> SDR tone-mapping
(Transcoding Phase 2 & Phase 3).
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from core import child_processes
from core.player.transcode import Plan, ffmpeg_path
from utils.logging_config import get_logger

logger = get_logger("player.hls_vod")

HLS_SEGMENT_SECONDS = 4
# nobody asked for this long: ffmpeg is paused and goes on when they do. someone
# who paused keeps the session; someone who pressed Home on a tv never says so,
# and the rest of the movie was converted to disk at full speed for nobody
IDLE_EXPIRE_SECONDS = 120.0
# and after this long it's over: ffmpeg ended, its folder gone
GONE_SECONDS = 3600.0
REAP_EVERY_SEC = 30.0

QUALITY_LADDER: Dict[str, Dict[str, Any]] = {
    "original": {"max_height": None, "video_kbps": None, "label": "Original"},
    "1080p": {"max_height": 1080, "video_kbps": 8000, "label": "1080p (8 Mbps)"},
    "720p": {"max_height": 720, "video_kbps": 4000, "label": "720p (4 Mbps)"},
    "480p": {"max_height": 480, "video_kbps": 1500, "label": "480p (1.5 Mbps)"},
}

HDR_TRANSFERS = {"smpte2084", "arib-std-b67", "bt2020-10", "bt2020-12"}


def build_tonemap_filter(hw_backend: Optional[str] = None, max_height: Optional[int] = None) -> str:
    """Build an HDR -> SDR Hable tone-mapping filter chain (hardware when supported, else zscale)."""
    scale = f",scale=-2:min(ih\\,{int(max_height)})" if max_height else ""
    if hw_backend == "vaapi":
        return f"tonemap_vaapi=format=nv12:matrix=bt709:primaries=bt709:transfer=bt709{scale}"
    if hw_backend == "nvenc":
        return (
            f"zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
            f"tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p{scale}"
        )
    return (
        f"zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
        f"tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p{scale}"
    )


def negotiate_profile(
    probe: Dict[str, Any],
    *,
    quality: str = "original",
    client_video_codecs: Optional[List[str]] = None,
    client_audio_codecs: Optional[List[str]] = None,
    hdr_supported: bool = False,
    audio_index: int = 0,
    burn_sub: Optional[int] = None,
) -> Plan:
    """Decide minimal work needed for a client's real codec & HDR capabilities."""
    v_codecs = {c.lower() for c in (client_video_codecs or ["h264"])}
    a_codecs = {c.lower() for c in (client_audio_codecs or ["aac", "mp3", "opus"])}
    q = quality if quality in QUALITY_LADDER else "original"
    max_h = QUALITY_LADDER[q]["max_height"]

    src_v = str(probe.get("video_codec") or "").lower()
    src_a = str(probe.get("audio_codec") or "").lower()
    src_h = int(probe.get("height") or 0)
    src_transfer = str(probe.get("color_transfer") or "").lower()
    is_hdr = bool(probe.get("hdr")) or (src_transfer in HDR_TRANSFERS)

    reasons: List[str] = []
    copy_video = True
    tonemap = False

    if src_v not in v_codecs:
        copy_video = False
        reasons.append(f"video codec {src_v or 'unknown'} not supported by client")
    if max_h and src_h > max_h:
        copy_video = False
        reasons.append(f"downscale {src_h}p -> {max_h}p")
    if is_hdr and not hdr_supported:
        copy_video = False
        tonemap = True
        reasons.append("HDR -> SDR tone-mapping")
    if burn_sub is not None:
        copy_video = False
        reasons.append("subtitle burn-in")

    copy_audio = src_a in a_codecs
    if not copy_audio:
        reasons.append(f"audio codec {src_a or 'unknown'} -> stereo AAC")

    return Plan(
        copy_video=copy_video,
        copy_audio=copy_audio,
        reasons=reasons,
        quality=q,
        tonemap=tonemap,
        audio=int(audio_index or 0),
        burn=burn_sub,
    )


def build_hls_command(
    source_path: str,
    out_dir: str,
    plan: Plan,
    *,
    start_s: float = 0.0,
    hw_backend: Optional[str] = None,
) -> List[str]:
    """Build an ffmpeg segmented HLS VOD command for ``plan``."""
    ff = ffmpeg_path() or "ffmpeg"
    cmd: List[str] = [ff, "-hide_banner", "-loglevel", "warning", "-nostdin"]
    if start_s > 0:
        cmd += ["-ss", f"{float(start_s):.3f}"]
    cmd += ["-i", str(source_path), "-map", "0:v:0", "-map", f"0:a:{int(plan.audio)}?"]

    if plan.copy_video:
        cmd += ["-c:v", "copy"]
    else:
        q_spec = QUALITY_LADDER.get(plan.quality, QUALITY_LADDER["1080p"])
        max_h = q_spec["max_height"]
        if plan.tonemap:
            cmd += ["-vf", build_tonemap_filter(hw_backend=hw_backend, max_height=max_h)]
        elif max_h:
            cmd += ["-vf", f"scale=-2:min(ih\\,{int(max_h)})"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p"]
        if q_spec["video_kbps"]:
            kbps = int(q_spec["video_kbps"])
            cmd += ["-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k"]

    if plan.copy_audio:
        cmd += ["-c:a", "copy"]
    else:
        cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "192k"]

    playlist = os.path.join(out_dir, "index.m3u8")
    seg_pat = os.path.join(out_dir, "seg_%05d.ts")
    cmd += [
        "-f", "hls",
        "-hls_time", str(HLS_SEGMENT_SECONDS),
        "-hls_playlist_type", "event",
        "-hls_flags", "independent_segments+temp_file",
        "-hls_segment_filename", seg_pat,
        playlist,
    ]
    return cmd


@dataclass
class HlsVodSession:
    session_id: str
    source_path: str
    quality: str
    start_s: float
    plan: Plan
    work_dir: str
    process: Optional[Any] = None
    created_at: float = field(default_factory=time.time)
    last_touch: float = field(default_factory=time.time)
    paused: bool = False

    def converting(self) -> bool:
        poll = getattr(self.process, "poll", None)
        return not self.paused and poll is not None and poll() is None


class HlsVodManager:
    """Owns segmented HLS VOD transcode sessions, slot enforcement, and idle reaping."""

    def __init__(
        self,
        *,
        cache_root: Optional[str] = None,
        idle_seconds: float = IDLE_EXPIRE_SECONDS,
        gone_seconds: float = GONE_SECONDS,
        max_sessions: int = 4,
        spawner: Optional[Callable[[List[str], str], Any]] = None,
    ):
        self._lock = threading.RLock()
        self._sessions: Dict[str, HlsVodSession] = {}
        self._cache_root = cache_root or os.path.join(tempfile.gettempdir(), "soulsync_hls_vod")
        self._idle_seconds = float(idle_seconds)
        self._gone_seconds = float(gone_seconds)
        self._max_sessions = max(1, int(max_sessions))
        self._spawner = spawner
        self._reaper: Optional[threading.Thread] = None

    def start(
        self,
        source_path: str,
        plan: Plan,
        *,
        start_s: float = 0.0,
        replace_session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self.reap_idle()
            if replace_session_id:
                self._stop_locked(replace_session_id)
            if len(self._sessions) >= self._max_sessions:
                # the one nobody asked for the longest gives its slot up
                idlest = min(self._sessions.values(), key=lambda s: s.last_touch)
                if time.time() - idlest.last_touch < self._idle_seconds:
                    raise RuntimeError(f"All {self._max_sessions} HLS transcode slots are busy.")
                self._stop_locked(idlest.session_id)

            sid = f"hls_{uuid.uuid4().hex[:12]}"
            work_dir = os.path.join(self._cache_root, sid)
            os.makedirs(work_dir, exist_ok=True)
            cmd = build_hls_command(source_path, work_dir, plan, start_s=start_s)
            proc = (
                self._spawner(cmd, work_dir)
                if self._spawner is not None
                else subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,  # noqa: S603
                                      env=child_processes.env())
            )
            sess = HlsVodSession(
                session_id=sid,
                source_path=source_path,
                quality=plan.quality,
                start_s=float(start_s),
                plan=plan,
                work_dir=work_dir,
                process=proc,
            )
            self._sessions[sid] = sess
            if self._reaper is None or not self._reaper.is_alive():
                self._reaper = threading.Thread(target=self._reap_loop, name="hls-vod-reaper", daemon=True)
                self._reaper.start()
            return self._public(sess)

    def touch(self, session_id: str) -> Optional[str]:
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                return None
            sess.last_touch = time.time()
            self._resume_locked(sess)
            return sess.work_dir

    def stop(self, session_id: str) -> bool:
        with self._lock:
            return self._stop_locked(session_id)

    def reap_idle(self, *, now: Optional[float] = None) -> int:
        """pause the ones nobody is asking for, end the ones nobody came back
        to; returns how many ended"""
        ts = now if now is not None else time.time()
        reaped = 0
        with self._lock:
            for sess in list(self._sessions.values()):
                idle = ts - sess.last_touch
                if idle >= self._gone_seconds:
                    reaped += self._stop_locked(sess.session_id)
                elif idle >= self._idle_seconds:
                    self._pause_locked(sess)
        return reaped

    def _reap_loop(self) -> None:
        while True:
            time.sleep(REAP_EVERY_SEC)
            try:
                self.reap_idle()
            except Exception as exc:  # noqa: BLE001
                logger.debug("hls vod reaper: %s", exc)
            with self._lock:
                if not self._sessions:
                    self._reaper = None
                    return

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def converting_count(self) -> int:
        """those with an ffmpeg at work now. a finished or paused one costs
        nothing, and background work doesn't wait for it"""
        with self._lock:
            return sum(1 for s in self._sessions.values() if s.converting())

    def close_all(self) -> None:
        with self._lock:
            for sid in list(self._sessions):
                self._stop_locked(sid)

    @staticmethod
    def _pause_locked(sess: HlsVodSession) -> None:
        if not sess.converting():
            return
        try:
            import psutil
            psutil.Process(sess.process.pid).suspend()
            sess.paused = True
        except Exception as exc:  # noqa: BLE001 - it runs on, as before
            logger.debug("hls vod %s couldn't be paused: %s", sess.session_id, exc)

    @staticmethod
    def _resume_locked(sess: HlsVodSession) -> None:
        if not sess.paused:
            return
        try:
            import psutil
            psutil.Process(sess.process.pid).resume()
        except Exception as exc:  # noqa: BLE001
            logger.debug("hls vod %s couldn't go on: %s", sess.session_id, exc)
        sess.paused = False

    def _stop_locked(self, session_id: str) -> bool:
        sess = self._sessions.pop(session_id, None)
        if not sess:
            return False
        proc = sess.process
        if proc is not None and hasattr(proc, "terminate"):
            try:
                self._resume_locked(sess)       # a paused one wouldn't hear it
                proc.terminate()
                if hasattr(proc, "wait"):
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
            except Exception as exc:  # noqa: BLE001
                logger.debug("hls vod stop failed for %s: %s", session_id, exc)
        shutil.rmtree(sess.work_dir, ignore_errors=True)
        return True

    @staticmethod
    def _public(sess: HlsVodSession) -> Dict[str, Any]:
        return {
            "session_id": sess.session_id,
            "quality": sess.quality,
            "start_s": sess.start_s,
            "playlist_url": f"/api/player/hls/{sess.session_id}/index.m3u8",
            "copy_video": sess.plan.copy_video,
            "copy_audio": sess.plan.copy_audio,
            "tonemap": sess.plan.tonemap,
            "reasons": list(sess.plan.reasons),
        }


_MANAGER: Optional[HlsVodManager] = None
_MANAGER_LOCK = threading.Lock()


def get_hls_manager() -> HlsVodManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = HlsVodManager()
            # the server stopping: no ffmpeg left converting for nobody
            atexit.register(_MANAGER.close_all)
        return _MANAGER
