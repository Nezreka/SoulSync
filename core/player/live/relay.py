"""Shared per-channel HLS relay with tuner sharing and idle reaping.

One upstream ffmpeg process serves every viewer tuned to the same channel, so
two people watching 5.1 use one tuner. Refcounted viewers + idle reaper stops
ffmpeg and releases the tuner ~45s after the last viewer leaves. Enforces each
tuner's TunerCount and explains who holds the tuners when all are busy.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("player.live.relay")

IDLE_STOP_SECONDS = 45.0
HLS_TIME = 3
HLS_LIST_SIZE = 8
# Rolling time-shift buffer (30 min = 600 x 3s segments) so viewers can pause/rewind live TV.
TIMESHIFT_MINUTES = 30
TIMESHIFT_LIST_SIZE = (TIMESHIFT_MINUTES * 60) // HLS_TIME


class TunerBusyError(RuntimeError):
    """Raised when every tuner on a source is already held by other channels."""

    def __init__(self, message: str, holders: List[Dict[str, Any]]):
        super().__init__(message)
        self.holders = holders


@dataclass
class LiveSession:
    channel_id: str
    source_id: str
    channel_name: str
    stream_url: str
    work_dir: str
    process: Optional[Any] = None
    viewers: Set[str] = field(default_factory=set)
    started_at: float = field(default_factory=time.time)
    last_touch: float = field(default_factory=time.time)
    empty_since: Optional[float] = None
    # what the relay was asked to do (#2674): its mode, encoder, segment length
    plan: Dict[str, Any] = field(default_factory=dict)


def relay_plan(channel: Dict[str, Any], conf: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """what the relay does with a channel under the playback settings (#2674):
    {transcode, deinterlace, encoder (the Enc when transcoding), segment,
    list_size, reconnect}"""
    from . import playback_settings
    conf = playback_settings.normalize(conf) if conf is not None else playback_settings.current()
    ota = channel.get("source_kind") == "hdhomerun"
    mode = conf["video"]
    transcode = mode == "transcode" or (mode == "auto" and ota)
    enc = None
    if transcode:
        from core.player import hwaccel
        enc = hwaccel.CPU
        if conf["encoder"] == "inherit":
            try:
                enc = hwaccel.chosen() or hwaccel.CPU
            except Exception:  # noqa: BLE001 - no gpu known: the cpu
                enc = hwaccel.CPU
    seg = int(conf["segment_seconds"])
    minutes = int(conf["timeshift_minutes"])
    list_size = max(HLS_LIST_SIZE, (minutes * 60) // max(1, seg)) if minutes else HLS_LIST_SIZE
    return {"transcode": transcode, "deinterlace": ota and transcode, "encoder": enc,
            "segment": seg, "list_size": list_size, "reconnect": bool(conf["reconnect"]),
            "timeshift_seconds": minutes * 60, "mode": mode}


def _default_ffmpeg_cmd(channel: Dict[str, Any], out_dir: str,
                        plan: Optional[Dict[str, Any]] = None) -> List[str]:
    """Build a resilient sliding-window HLS ffmpeg command for a live channel."""
    from core.player.transcode import ffmpeg_path
    plan = plan or relay_plan(channel)
    ff = ffmpeg_path() or "ffmpeg"
    url = str(channel["stream_url"])
    headers = channel.get("headers") or {}
    # info, not warning: the stream lines (codecs, resolution) are what the
    # diagnostics read back from ffmpeg.log (#2674)
    cmd = [ff, "-hide_banner", "-loglevel", "info", "-nostdin"]
    enc = plan.get("encoder")
    if enc is not None and enc.pre:
        cmd += list(enc.pre)
    if url.startswith(("http://", "https://")):
        if plan.get("reconnect", True):
            cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        if headers.get("User-Agent"):
            cmd += ["-user_agent", str(headers["User-Agent"])]
        if headers.get("Referer"):
            cmd += ["-headers", f"Referer: {headers['Referer']}\r\n"]
    cmd += [
        "-fflags", "+genpts+discardcorrupt",
        "-i", url,
    ]
    # OTA MPEG-2 from HDHomeRun needs deinterlace + H.264 + AAC for browsers;
    # IPTV HLS/H.264 can remux cheaply when not an HDHomeRun source. the
    # playback settings can make either always convert or always copy
    if plan.get("transcode"):
        from core.player import hwaccel
        enc = enc or hwaccel.CPU
        vf = ("yadif=0:-1:0" if plan.get("deinterlace") else "format=yuv420p") + (enc.tail or "")
        cmd += ["-vf", vf, "-c:v", enc.name]
        if enc.key == "cpu":
            cmd += ["-preset", "veryfast", "-tune", "zerolatency", "-crf", "22"]
        else:
            cmd += hwaccel.rate_args(enc, None, 1080)
        cmd += ["-c:a", "aac", "-ac", "2", "-b:a", "192k"]
    else:
        cmd += ["-c:v", "copy", "-c:a", "aac", "-ac", "2", "-b:a", "192k"]
    playlist = os.path.join(out_dir, "stream.m3u8")
    seg_pattern = os.path.join(out_dir, "seg_%05d.ts")
    cmd += [
        "-f", "hls",
        "-hls_time", str(plan.get("segment") or HLS_TIME),
        "-hls_list_size", str(plan.get("list_size") or TIMESHIFT_LIST_SIZE),
        "-hls_flags", "delete_segments+temp_file+independent_segments+append_list",
        "-hls_segment_filename", seg_pattern,
        playlist,
    ]
    return cmd


def default_cache_root() -> str:
    """the relay's segments, beside the player database like the other
    player caches: the data folder, which the app can write in a container.
    a path relative to the working directory was the read-only app folder in
    docker, so every tune failed with a 500 (#2664)"""
    try:
        from database.player_database import default_path
        return os.path.join(os.path.dirname(os.path.abspath(default_path())), "player-cache", "live")
    except Exception:   # noqa: BLE001 - no database path readable: the temp folder
        import tempfile
        return os.path.join(tempfile.gettempdir(), "soulsync-live")


class LiveRelaySupervisor:
    """Owns all active live-channel HLS sessions and their idle reaper."""

    def __init__(
        self,
        *,
        cache_root: Optional[str] = None,
        idle_seconds: float = IDLE_STOP_SECONDS,
        conf: Optional[Dict[str, Any]] = None,
        spawner: Optional[Callable[[Dict[str, Any], str], Any]] = None,
    ):
        self._lock = threading.RLock()
        self._sessions: Dict[str, LiveSession] = {}
        self._idle_seconds = float(idle_seconds)
        self._fixed_root = cache_root
        self._cache_root = cache_root or default_cache_root()
        # settings given outright (tests); None reads the saved ones
        self._conf: Optional[Dict[str, Any]] = conf
        self._spawner = spawner or self._spawn_ffmpeg

    def _root(self) -> str:
        """where segments go: the cache folder picked in the playback
        settings, else the default beside the player database"""
        if self._fixed_root:
            return self._fixed_root
        chosen = str(_settings().get("cache_dir") or "").strip()
        return chosen or self._cache_root

    def _spawn_ffmpeg(self, channel: Dict[str, Any], work_dir: str):
        cmd = _default_ffmpeg_cmd(channel, work_dir, channel.get("_plan"))
        logger.info("live relay start: %s (%s)", channel.get("display_name") or channel["id"], channel["id"])
        # ffmpeg's own report, for the diagnostics (#2674). the stream url is
        # never logged by us; ffmpeg's lines are read back sanitized
        log = open(os.path.join(work_dir, "ffmpeg.log"), "wb")  # noqa: SIM115 - the process owns it
        try:
            return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log)
        finally:
            log.close()

    def join(self, channel: Dict[str, Any], viewer_id: str) -> Dict[str, Any]:
        """Attach a viewer to a channel's shared HLS session, starting it if needed.
        Enforces source tuner_count when > 0."""
        cid = str(channel["id"])
        sid = str(channel["source_id"])
        tuner_limit = int(channel.get("tuner_count") or 0)
        now = time.time()

        with self._lock:
            existing = self._sessions.get(cid)
            if existing is not None:
                existing.viewers.add(viewer_id)
                existing.last_touch = now
                existing.empty_since = None
                return self._public(existing)

            # Enforce tuner budget on sources that report a finite tuner_count
            if tuner_limit > 0:
                held = [s for s in self._sessions.values() if s.source_id == sid]
                if len(held) >= tuner_limit:
                    holders = [
                        {"channel_id": s.channel_id, "channel_name": s.channel_name, "viewers": len(s.viewers)}
                        for s in held
                    ]
                    names = ", ".join(h["channel_name"] for h in holders)
                    raise TunerBusyError(
                        f"All {tuner_limit} tuners are busy ({names}).",
                        holders=holders,
                    )

            # a cap on channels relayed at once (#2674), beside each tuner's own
            plan = relay_plan(channel, self._conf)
            cap = int((self._conf or {}).get("max_streams") or 0) if self._conf is not None else \
                int(_settings().get("max_streams") or 0)
            if cap > 0 and len(self._sessions) >= cap:
                holders = [{"channel_id": s.channel_id, "channel_name": s.channel_name,
                            "viewers": len(s.viewers)} for s in self._sessions.values()]
                raise TunerBusyError(
                    f"All {cap} live streams are in use ({', '.join(h['channel_name'] for h in holders)}).",
                    holders=holders)
            work_dir = os.path.join(self._root(), cid)
            os.makedirs(work_dir, exist_ok=True)
            proc = self._spawner(dict(channel, _plan=plan), work_dir)
            sess = LiveSession(
                channel_id=cid,
                source_id=sid,
                channel_name=channel.get("display_name") or channel.get("name") or cid,
                stream_url=str(channel["stream_url"]),
                work_dir=work_dir,
                process=proc,
                viewers={viewer_id},
                started_at=now,
                last_touch=now,
                plan={k: v for k, v in plan.items() if k != "encoder"} | {
                    "encoder": plan["encoder"].label if plan.get("encoder") is not None else None},
            )
            self._sessions[cid] = sess
            return self._public(sess)

    def leave(self, channel_id: str, viewer_id: str) -> bool:
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return False
            sess.viewers.discard(viewer_id)
            if not sess.viewers and sess.empty_since is None:
                sess.empty_since = time.time()
            return True

    def wait_ready(self, channel_id: str, timeout: float = 15.0, poll: float = 0.25) -> Dict[str, Any]:
        """wait for the session's first playlist (#2666): {ready, failed,
        message}. ready when stream.m3u8 is there; failed when the relay
        ended first (the upstream refused, a bad url); neither at the
        timeout, and the player keeps asking."""
        deadline = time.time() + max(0.0, float(timeout))
        while True:
            with self._lock:
                sess = self._sessions.get(channel_id)
                work_dir = sess.work_dir if sess else None
                proc = sess.process if sess else None
            if not work_dir:
                return {"ready": False, "failed": True, "message": "The channel stopped before it started."}
            if os.path.isfile(os.path.join(work_dir, "stream.m3u8")):
                return {"ready": True, "failed": False, "message": ""}
            code = proc.poll() if proc is not None and hasattr(proc, "poll") else None
            if code is not None:
                with self._lock:
                    self._stop_locked(channel_id)
                return {"ready": False, "failed": True,
                        "message": "The channel's stream didn't start (the source refused it or is offline)."}
            if time.time() >= deadline:
                return {"ready": False, "failed": False, "message": "Still starting."}
            time.sleep(poll)

    def touch(self, channel_id: str, viewer_id: Optional[str] = None) -> Optional[str]:
        """Mark a session active (called when serving HLS playlist/segments)
        and return its work_dir, or None if not running."""
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return None
            sess.last_touch = time.time()
            if viewer_id:
                sess.viewers.add(viewer_id)
                sess.empty_since = None
            return sess.work_dir

    def reap_idle(self, now: Optional[float] = None) -> List[str]:
        """Stop sessions with no viewers past idle_seconds. Returns stopped channel_ids."""
        ts = time.time() if now is None else float(now)
        stopped: List[str] = []
        with self._lock:
            for cid, sess in list(self._sessions.items()):
                idle = (sess.empty_since is not None and (ts - sess.empty_since) >= self._idle_seconds)
                stale = (ts - sess.last_touch) >= max(self._idle_seconds * 4, 180.0)
                if idle or stale:
                    self._stop_locked(cid)
                    stopped.append(cid)
        return stopped

    def stop_channel(self, channel_id: str) -> bool:
        with self._lock:
            return self._stop_locked(channel_id)

    def stop_all(self) -> None:
        with self._lock:
            for cid in list(self._sessions.keys()):
                self._stop_locked(cid)

    def active_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._public(s) for s in self._sessions.values()]

    def _stop_locked(self, channel_id: str) -> bool:
        sess = self._sessions.pop(channel_id, None)
        if not sess:
            return False
        proc = sess.process
        if proc is not None and hasattr(proc, "terminate"):
            try:
                proc.terminate()
                if hasattr(proc, "wait"):
                    proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    if hasattr(proc, "kill"):
                        proc.kill()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("live relay kill failed for %s: %s", channel_id, exc)
        try:
            shutil.rmtree(sess.work_dir, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001
            logger.debug("live relay cleanup failed for %s: %s", channel_id, exc)
        logger.info("live relay stopped: %s", channel_id)
        return True

    @staticmethod
    def _public(sess: LiveSession) -> Dict[str, Any]:
        now = time.time()
        cap = float((sess.plan or {}).get("timeshift_seconds") or TIMESHIFT_MINUTES * 60)
        buffered = max(0.0, min(cap, now - sess.started_at))
        return {
            "channel_id": sess.channel_id,
            "source_id": sess.source_id,
            "channel_name": sess.channel_name,
            "viewers": len(sess.viewers),
            "playlist_url": f"/api/live/stream/{sess.channel_id}/stream.m3u8",
            "started_at": sess.started_at,
            "timeshift_seconds": int(buffered),
            "timeshift_max_seconds": int(cap),
        }

    def diagnostics(self, channel_id: str) -> Optional[Dict[str, Any]]:
        """what the relay of a channel is doing (#2674): running or not, the
        mode it was started in, what the source sends (from ffmpeg's own
        report), the bitrate of the last segments, how old the newest one is,
        and its timeshift. no url, no credentials"""
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return None
            public = self._public(sess)
            proc, work_dir, plan = sess.process, sess.work_dir, dict(sess.plan or {})
        code = proc.poll() if proc is not None and hasattr(proc, "poll") else None
        segs = []
        try:
            with os.scandir(work_dir) as entries:
                segs = sorted(((e.stat().st_mtime, e.stat().st_size) for e in entries
                               if e.name.endswith(".ts")), reverse=True)
        except OSError:
            segs = []
        recent = segs[:6]
        seconds = float(plan.get("segment") or HLS_TIME)
        bitrate = int(sum(sz for _t, sz in recent) * 8 / (seconds * len(recent)) / 1000) if recent else None
        return {
            **public,
            "running": code is None,
            "exit_code": code,
            "mode": plan.get("mode"),
            "transcode": bool(plan.get("transcode")),
            "encoder": plan.get("encoder") or ("copy" if not plan.get("transcode") else None),
            "segment_seconds": plan.get("segment"),
            "segments": len(segs),
            "newest_segment_age": round(time.time() - recent[0][0], 1) if recent else None,
            "bitrate_kbps": bitrate,
            "source": _read_streams(os.path.join(work_dir, "ffmpeg.log")),
        }

    def timeshift_status(self, channel_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return None
            return self._public(sess)


_SUPERVISOR: Optional[LiveRelaySupervisor] = None
_SUP_LOCK = threading.Lock()


def get_supervisor() -> LiveRelaySupervisor:
    global _SUPERVISOR
    with _SUP_LOCK:
        if _SUPERVISOR is None:
            _SUPERVISOR = LiveRelaySupervisor()
        return _SUPERVISOR


def _settings() -> Dict[str, Any]:
    from . import playback_settings
    return playback_settings.current()


def _read_streams(log_path: str) -> Dict[str, Any]:
    """the source's streams as ffmpeg reported them: {video, audio, errors}.
    only the 'Stream #0:..' lines and the last few warnings, with any url or
    credential taken out"""
    from .health import sanitize
    out: Dict[str, Any] = {"video": None, "audio": None, "errors": []}
    try:
        with open(log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 65536))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Stream #0:") and "->" not in line:
            kind = "video" if ": Video:" in line else "audio" if ": Audio:" in line else None
            if kind and out[kind] is None:
                out[kind] = sanitize(line.split(": " + kind.capitalize() + ": ", 1)[-1])[:160]
        elif any(w in line.lower() for w in ("error", "failed", "timed out", "reconnect")):
            out["errors"].append(sanitize(line)[:200])
    out["errors"] = out["errors"][-5:]
    return out
