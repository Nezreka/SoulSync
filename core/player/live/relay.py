"""Shared per-channel HLS relay with tuner sharing and idle reaping.

One upstream ffmpeg process serves every viewer tuned to the same channel, so
two people watching 5.1 use one tuner. Enforces each tuner's TunerCount and
explains who holds the tuners when all are busy.

Viewers (#2699): each one is a last-heard time. a viewer who tunes another
channel leaves this one; one not heard from (segments every few seconds, a
heartbeat every 15) for VIEWER_GONE_SECONDS has gone, which covers a tune
whose answer never reached the player. a channel with nobody on it stops
IDLE_STOP_SECONDS later (coming back within that keeps it). the last stops
and why are kept for the stats.

Auto (#2697, #2700): what a channel really sends is read from ffmpeg's own
report and kept per channel. only 8-bit progressive h264 is copied (every
browser and app plays it); mpeg-2, hevc, 10-bit or interlaced video is
converted. a channel not seen before is copied and checked as it starts: an
incompatible picture switches it to converting, once, before the first
playlist goes out. a player that gets sound but no picture asks for a
conversion too (convert_now). the decision and its reason are in the
diagnostics.
"""

from __future__ import annotations

import atexit
import collections
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from core import child_processes
from utils.logging_config import get_logger

logger = get_logger("player.live.relay")

# a channel nobody is on stops this long after (#2699): long enough to come
# back from a channel flip, short enough that a run of flips doesn't leave
# encoders running
IDLE_STOP_SECONDS = 20.0
# a viewer not heard from this long has gone (a closed tab, a tune whose
# answer never arrived): the player fetches segments every few seconds and a
# heartbeat every 15, paused or not
VIEWER_GONE_SECONDS = 45.0
# what a channel sends, kept this long (a station rarely changes codec)
FACTS_TTL = 7 * 86400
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
    # viewer id -> when last heard from (#2699)
    viewers: Dict[str, float] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)
    last_touch: float = field(default_factory=time.time)
    empty_since: Optional[float] = None
    # why it emptied, for the stop log
    empty_reason: str = ""
    # what the relay was asked to do (#2674): its mode, encoder, segment length
    plan: Dict[str, Any] = field(default_factory=dict)
    # the channel as tuned (a restart in another mode needs it)
    channel: Dict[str, Any] = field(default_factory=dict)
    # auto copied a channel not seen before: check what it sends (#2697)
    verify: bool = False
    # switched to converting once already (never loops)
    reconverted: bool = False


# ── what a channel sends (#2697, #2700) ──────────────────────────────────

_FACTS: Dict[str, Dict[str, Any]] = {}
_FACTS_LOCK = threading.Lock()
# h264 in every spelling ffmpeg reports
BROWSER_VIDEO = frozenset({"h264", "avc", "avc1"})


def parse_video(desc: Optional[str]) -> Optional[Dict[str, Any]]:
    """ffmpeg's description of a video stream ("mpeg2video (Main) (...),
    yuv420p(tv, top first), 1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps, ...")
    as facts: codec, height, fps, ten_bit, interlaced"""
    if not desc:
        return None
    codec = desc.strip().split(" ", 1)[0].strip(",").lower()
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b", desc)
    fps = re.search(r"([\d.]+) fps", desc)
    pix = re.search(r"\b(yuv[a-z0-9]+|nv12|p010[a-z]*|gray[a-z0-9]*)", desc)
    pix_fmt = pix.group(1) if pix else ""
    return {
        "codec": codec,
        "height": int(size.group(2)) if size else None,
        "fps": float(fps.group(1)) if fps else None,
        "ten_bit": bool(re.search(r"(p10|p12|10le|12le|10be)", pix_fmt)),
        "interlaced": bool(re.search(r"\b(top|bottom)( coded)? first\b", desc)),
    }


def browser_plays(video: Optional[Dict[str, Any]]) -> bool:
    """video every browser and app plays as it is: 8-bit progressive h264"""
    return bool(video) and video.get("codec") in BROWSER_VIDEO and not video.get("ten_bit") \
        and not video.get("interlaced")


def facts_for(channel_id: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    now = time.time() if now is None else now
    with _FACTS_LOCK:
        hit = _FACTS.get(str(channel_id))
        if hit is None or now - hit.get("at", 0) > FACTS_TTL:
            return None
        return dict(hit)


def remember_facts(channel_id: str, facts: Dict[str, Any]) -> None:
    with _FACTS_LOCK:
        _FACTS[str(channel_id)] = dict(facts, at=time.time())


def forget_facts(channel_id: Optional[str] = None) -> None:
    with _FACTS_LOCK:
        if channel_id is None:
            _FACTS.clear()
        else:
            _FACTS.pop(str(channel_id), None)


def _facts_from_log(work_dir: str) -> Optional[Dict[str, Any]]:
    """the input's streams from ffmpeg's report, once it has printed them:
    {video: facts or None, audio, no_video}. None while it hasn't yet"""
    path = os.path.join(work_dir, "ffmpeg.log")
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536).decode("utf-8", "replace")
    except OSError:
        return None
    # the input's streams are all printed before the mapping and the output
    # section: read only those (the output's own lines describe what we make)
    cut = min((i for i in (head.find("Stream mapping"), head.find("Output #0")) if i >= 0), default=-1)
    if cut < 0:
        return None
    video_desc = audio_desc = None
    for line in head[:cut].splitlines():
        line = line.strip()
        if not line.startswith("Stream #0:"):
            continue
        if ": Video: " in line and video_desc is None:
            video_desc = line.split(": Video: ", 1)[1]
        elif ": Audio: " in line and audio_desc is None:
            audio_desc = line.split(": Audio: ", 1)[1]
    video = parse_video(video_desc)
    return {"video": video, "audio": audio_desc[:160] if audio_desc else None, "no_video": video is None}


def relay_plan(channel: Dict[str, Any], conf: Optional[Dict[str, Any]] = None,
               facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """what the relay does with a channel under the playback settings (#2674):
    {transcode, deinterlace, encoder (the Enc when transcoding), segment,
    list_size, reconnect, reason, verify}. ``facts``: what the channel was
    seen to send (#2700); auto decides from them, else from the source kind
    and checks as it starts"""
    from . import playback_settings
    conf = playback_settings.normalize(conf) if conf is not None else playback_settings.current()
    ota = channel.get("source_kind") == "hdhomerun"
    mode = conf["video"]
    video = (facts or {}).get("video")
    verify = False
    if mode == "transcode":
        transcode, reason = True, "always convert"
    elif mode == "copy":
        transcode, reason = False, "always copy"
    elif facts and facts.get("force_convert"):
        transcode, reason = True, "converting: a player got sound but no picture"
    elif facts and facts.get("no_video"):
        transcode, reason = False, "no picture in the source (radio): sound only"
    elif video:
        transcode = not browser_plays(video)
        what = ", ".join(x for x in (
            video.get("codec"), "interlaced" if video.get("interlaced") else "",
            "10-bit" if video.get("ten_bit") else "") if x)
        reason = (f"{what}: converting for browsers" if transcode else f"{what}: copied as it is")
    else:
        transcode = ota
        verify = not ota
        reason = ("antenna channel: converting" if ota
                  else "first look: copying, checking what the channel sends")
    interlaced = bool(video.get("interlaced")) if video else ota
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
    cpu = transcode and enc is not None and getattr(enc, "key", "") == "cpu"
    return {"transcode": transcode, "deinterlace": interlaced and transcode, "encoder": enc,
            "segment": seg, "list_size": list_size, "reconnect": bool(conf["reconnect"]),
            "timeshift_seconds": minutes * 60, "mode": mode, "reason": reason, "verify": verify,
            # the cpu's own limits (#2701): the x264 preset, and a height and
            # frame rate to stay under when it can't keep up at full size
            "cpu_preset": conf.get("cpu_preset", "veryfast") if cpu else None,
            "max_height": int(conf.get("cpu_max_height") or 0) if cpu else 0,
            "max_fps": int(conf.get("cpu_max_fps") or 0) if cpu else 0}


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
        seg = int(plan.get("segment") or HLS_TIME)
        if enc.key == "cpu":
            parts = ["yadif=0:-1:0"] if plan.get("deinterlace") else []
            if plan.get("max_height"):
                parts.append(f"scale=-2:'min({int(plan['max_height'])},ih)'")
            if plan.get("max_fps"):
                parts.append(f"fps={int(plan['max_fps'])}")
            parts.append("format=yuv420p")
            cmd += ["-vf", ",".join(parts), "-c:v", enc.name,
                    "-preset", str(plan.get("cpu_preset") or "veryfast"), "-tune", "zerolatency", "-crf", "22"]
        else:
            vf = ("yadif=0:-1:0" if plan.get("deinterlace") else "format=yuv420p") + (enc.tail or "")
            cmd += ["-vf", vf, "-c:v", enc.name]
            cmd += hwaccel.rate_args(enc, None, 1080)
        # a keyframe at every segment boundary: hls cuts only at keyframes, and
        # the encoder's own interval (~8 s) made the first segment, and so the
        # first picture, late (#2698)
        cmd += ["-force_key_frames", f"expr:gte(t,n_forced*{seg})"]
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


# all that a relay writes: how a folder a killed server left is told from
# anything else in a cache folder somebody picked. one in use changes every
# few seconds
_WRITTEN = re.compile(r"(?:stream\.m3u8|seg_\d+\.ts)(?:\.tmp)?|ffmpeg\.log")
LEFT_AFTER_S = 3600.0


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
        # the last relays stopped and why (#2699)
        self._stops: collections.deque = collections.deque(maxlen=20)
        self._cleared = False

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
            return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=log, env=child_processes.env())
        finally:
            log.close()

    def join(self, channel: Dict[str, Any], viewer_id: str) -> Dict[str, Any]:
        """Attach a viewer to a channel's shared HLS session, starting it if needed.
        Enforces source tuner_count when > 0. the viewer leaves any other
        channel it was on (a channel flip, #2699)"""
        cid = str(channel["id"])
        sid = str(channel["source_id"])
        tuner_limit = int(channel.get("tuner_count") or 0)
        now = time.time()

        with self._lock:
            self._release_elsewhere(viewer_id, cid, now)
            existing = self._sessions.get(cid)
            if existing is not None:
                existing.viewers[viewer_id] = now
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
            plan = relay_plan(channel, self._conf, facts_for(cid))
            cap = int((self._conf or {}).get("max_streams") or 0) if self._conf is not None else \
                int(_settings().get("max_streams") or 0)
            if cap > 0 and len(self._sessions) >= cap:
                holders = [{"channel_id": s.channel_id, "channel_name": s.channel_name,
                            "viewers": len(s.viewers)} for s in self._sessions.values()]
                raise TunerBusyError(
                    f"All {cap} live streams are in use ({', '.join(h['channel_name'] for h in holders)}).",
                    holders=holders)
            work_dir = os.path.join(self._root(), cid)
            # ffmpeg goes on with the list it finds: after a killed server that
            # was yesterday's broadcast
            shutil.rmtree(work_dir, ignore_errors=True)
            os.makedirs(work_dir, exist_ok=True)
            proc = self._spawner(dict(channel, _plan=plan), work_dir)
            sess = LiveSession(
                channel_id=cid,
                source_id=sid,
                channel_name=channel.get("display_name") or channel.get("name") or cid,
                stream_url=str(channel["stream_url"]),
                work_dir=work_dir,
                process=proc,
                viewers={viewer_id: now},
                started_at=now,
                last_touch=now,
                plan=_plan_public(plan),
                channel=dict(channel),
                verify=bool(plan.get("verify")),
            )
            self._sessions[cid] = sess
            logger.info("live relay plan: %s: %s", sess.channel_name, plan.get("reason"))
            if not self._cleared:
                self._cleared = True
                threading.Thread(target=self.clear_left, name="live-leftovers", daemon=True).start()
            return self._public(sess)

    def clear_left(self) -> int:
        """remove the channels a killed server left: hours of tv that stayed on
        the disk until the same channel was watched again"""
        gone = 0
        try:
            folders = [e for e in os.scandir(self._root()) if e.is_dir(follow_symlinks=False)]
        except OSError:
            return 0
        for folder in folders:
            with self._lock:
                if folder.name in self._sessions:
                    continue
                try:
                    files = list(os.scandir(folder.path))
                    if files and all(_WRITTEN.fullmatch(f.name) and time.time() - f.stat().st_mtime > LEFT_AFTER_S
                                     for f in files):
                        shutil.rmtree(folder.path)
                        gone += 1
                except OSError as exc:
                    logger.debug("live relay leftovers in %s: %s", folder.name, exc)
        if gone:
            logger.info("live relay: removed %d channel(s) a stopped server left", gone)
        return gone

    def _release_elsewhere(self, viewer_id: str, keep: str, now: float) -> None:
        """the viewer tuned ``keep``: it isn't watching anything else"""
        for cid, sess in self._sessions.items():
            if cid != keep and viewer_id in sess.viewers:
                sess.viewers.pop(viewer_id, None)
                if not sess.viewers and sess.empty_since is None:
                    sess.empty_since = now
                    sess.empty_reason = "its viewer changed channel"

    def leave(self, channel_id: str, viewer_id: str) -> bool:
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return False
            sess.viewers.pop(viewer_id, None)
            if not sess.viewers and sess.empty_since is None:
                sess.empty_since = time.time()
                sess.empty_reason = "the last viewer left"
            return True

    def wait_ready(self, channel_id: str, timeout: float = 15.0, poll: float = 0.25) -> Dict[str, Any]:
        """wait for the session's first playlist (#2666): {ready, failed,
        message}. ready when stream.m3u8 is there; failed when the relay
        ended first (the upstream refused, a bad url); neither at the
        timeout, and the player keeps asking. a copied channel not seen
        before is checked first: a picture browsers can't play switches it
        to converting before the playlist is handed out (#2697)"""
        deadline = time.time() + max(0.0, float(timeout))
        while True:
            with self._lock:
                sess = self._sessions.get(channel_id)
                work_dir = sess.work_dir if sess else None
                proc = sess.process if sess else None
                verify = bool(sess and sess.verify)
            if not work_dir:
                return {"ready": False, "failed": True, "message": "The channel stopped before it started."}
            if verify:
                facts = _facts_from_log(work_dir)
                if facts is not None:
                    self._settle_verify(channel_id, facts)
                    continue
            # ffmpeg reports its streams before its first playlist: a playlist
            # with the check still open (a report that can't be read) goes out,
            # and the playlist route finishes the check
            if os.path.isfile(os.path.join(work_dir, "stream.m3u8")):
                return {"ready": True, "failed": False, "message": ""}
            code = proc.poll() if proc is not None and hasattr(proc, "poll") else None
            if code is not None:
                with self._lock:
                    self._stop_locked(channel_id, "the source refused or ended the stream")
                return {"ready": False, "failed": True,
                        "message": "The channel's stream didn't start (the source refused it or is offline)."}
            if time.time() >= deadline:
                return {"ready": False, "failed": False, "message": "Still starting."}
            time.sleep(poll)

    def check_verify(self, channel_id: str) -> bool:
        """the playlist is being asked for while a copied channel's check is
        still open (a slow source outlasted the tune's wait): settle it now.
        True when the session was switched to converting"""
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess or not sess.verify:
                return False
            work_dir = sess.work_dir
        facts = _facts_from_log(work_dir)
        if facts is None:
            return False
        self._settle_verify(channel_id, facts)
        with self._lock:
            sess = self._sessions.get(channel_id)
            return bool(sess and sess.reconverted)

    def _settle_verify(self, channel_id: str, facts: Dict[str, Any]) -> None:
        """what a copied channel sends is known now: keep it, and convert
        when browsers can't play its picture"""
        remember_facts(channel_id, facts)
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess or not sess.verify:
                return
            sess.verify = False
            plan = relay_plan(sess.channel, self._conf, facts)
            if plan.get("transcode") and not sess.reconverted:
                self._restart_locked(sess, plan)
            else:
                sess.plan = _plan_public(plan)

    def convert_now(self, channel_id: str) -> Dict[str, Any]:
        """a player got sound but no picture (#2697, #2700): convert this
        channel, once. {converted, reason}: no_session, no_video (radio),
        already (it is converting already: the picture can't be helped
        here)"""
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return {"converted": False, "reason": "no_session"}
            if (sess.plan or {}).get("transcode"):
                return {"converted": False, "reason": "already"}
        facts = _facts_from_log(sess.work_dir) or facts_for(channel_id) or {}
        if facts.get("no_video"):
            return {"converted": False, "reason": "no_video"}
        remember_facts(channel_id, dict(facts, force_convert=True))
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess or (sess.plan or {}).get("transcode") or sess.reconverted:
                return {"converted": False, "reason": "already"}
            plan = relay_plan(sess.channel, self._conf, facts_for(channel_id))
            if (self._conf or _settings()).get("video") == "copy":
                return {"converted": False, "reason": "always_copy"}
            self._restart_locked(sess, plan)
        return {"converted": True, "reason": "converting"}

    def _restart_locked(self, sess: LiveSession, plan: Dict[str, Any]) -> None:
        """the same session, its viewers kept, started again in another mode"""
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
                    logger.debug("live relay kill failed for %s: %s", sess.channel_id, exc)
        try:
            with os.scandir(sess.work_dir) as entries:
                for e in entries:
                    if e.is_file():
                        os.remove(e.path)
        except OSError as exc:
            logger.debug("live relay restart cleanup failed for %s: %s", sess.channel_id, exc)
        sess.process = self._spawner(dict(sess.channel, _plan=plan), sess.work_dir)
        sess.plan = _plan_public(plan)
        sess.started_at = time.time()
        sess.reconverted = True
        sess.verify = False
        logger.info("live relay converting: %s: %s", sess.channel_name, plan.get("reason"))

    def touch(self, channel_id: str, viewer_id: Optional[str] = None) -> Optional[str]:
        """Mark a session active (called when serving HLS playlist/segments)
        and return its work_dir, or None if not running."""
        with self._lock:
            sess = self._sessions.get(channel_id)
            if not sess:
                return None
            now = time.time()
            sess.last_touch = now
            if viewer_id:
                sess.viewers[viewer_id] = now
                sess.empty_since = None
            return sess.work_dir

    def reap_idle(self, now: Optional[float] = None) -> List[str]:
        """viewers not heard from are gone; a channel nobody is on stops
        IDLE_STOP_SECONDS later; a relay whose ffmpeg ended stops. Returns
        stopped channel_ids."""
        ts = time.time() if now is None else float(now)
        stopped: List[str] = []
        with self._lock:
            for cid, sess in list(self._sessions.items()):
                gone = [v for v, seen in sess.viewers.items() if ts - seen >= VIEWER_GONE_SECONDS]
                for v in gone:
                    sess.viewers.pop(v, None)
                if gone and not sess.viewers and sess.empty_since is None:
                    sess.empty_since = ts
                    sess.empty_reason = "its viewer stopped asking (closed, or never got the stream)"
                proc = sess.process
                ended = proc is not None and hasattr(proc, "poll") and proc.poll() is not None
                idle = sess.empty_since is not None and (ts - sess.empty_since) >= self._idle_seconds
                stale = (ts - sess.last_touch) >= max(self._idle_seconds * 4, 180.0)
                if ended or idle or stale:
                    reason = ("the stream ended" if ended else
                              f"nobody watching ({sess.empty_reason or 'the last viewer left'})" if idle
                              else "nothing asked for it in minutes")
                    self._stop_locked(cid, reason, now=ts)
                    stopped.append(cid)
        return stopped

    def stop_channel(self, channel_id: str) -> bool:
        with self._lock:
            return self._stop_locked(channel_id, "stopped by an admin")

    def stop_all(self) -> None:
        with self._lock:
            for cid in list(self._sessions.keys()):
                self._stop_locked(cid, "the server stopped live tv")

    def active_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._public(s) for s in self._sessions.values()]

    def recent_stops(self) -> List[Dict[str, Any]]:
        """the last relays stopped and why, newest first (#2699)"""
        with self._lock:
            return list(reversed(self._stops))

    def _stop_locked(self, channel_id: str, reason: str = "stopped", now: Optional[float] = None) -> bool:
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
        at = time.time() if now is None else now
        self._stops.append({"channel_id": channel_id, "channel_name": sess.channel_name, "reason": reason,
                            "at": at, "ran_seconds": int(max(0.0, at - sess.started_at)),
                            "encoder": (sess.plan or {}).get("encoder") or "copy"})
        logger.info("live relay stopped: %s (%s)", channel_id, reason)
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
            # why auto copied or converted (#2700)
            "reason": plan.get("reason"),
            "deinterlace": bool(plan.get("deinterlace")),
            "limits": {k: plan.get(k) for k in ("cpu_preset", "max_height", "max_fps") if plan.get(k)},
            # how fast the encoder runs: under 1x falls behind live (#2701)
            **_encode_speed(os.path.join(work_dir, "ffmpeg.log"), bool(plan.get("transcode")),
                            time.time() - public["started_at"]),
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
            # the server stopping: a relay left running keeps its tuner for good
            atexit.register(_SUPERVISOR.stop_all)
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


def _plan_public(plan: Dict[str, Any]) -> Dict[str, Any]:
    """a plan as kept on the session: the encoder by its label"""
    return {k: v for k, v in plan.items() if k != "encoder"} | {
        "encoder": plan["encoder"].label if plan.get("encoder") is not None else None}


_SPEED_RE = re.compile(rb"speed=\s*([\d.]+)x")


def _encode_speed(log_path: str, converting: bool, running_for: float) -> Dict[str, Any]:
    """the encoder's speed from ffmpeg's progress lines (#2701): {speed,
    falling_behind}. ffmpeg prints a running speed; once past a short warm
    up, under 0.97x means the stream is falling behind live"""
    if not converting:
        return {"speed": None, "falling_behind": False}
    try:
        with open(log_path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 4096))
            tail = fh.read()
    except OSError:
        return {"speed": None, "falling_behind": False}
    found = _SPEED_RE.findall(tail)
    if not found:
        return {"speed": None, "falling_behind": False}
    try:
        speed = float(found[-1])
    except ValueError:
        return {"speed": None, "falling_behind": False}
    return {"speed": round(speed, 2), "falling_behind": running_for >= 20 and speed < 0.97}
