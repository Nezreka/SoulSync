"""the background work governor: heavy work runs when it won't hurt a stream.

plex runs its butler tasks in a window and doesn't care who's watching. the
old marker job went the other way and stopped for any play at all, so one
song on a phone held up a whole season's intros. this watches what the
machine is actually doing and lets each job run as long as the streams have
room:

- the server's cpu, minus what our own background jobs use (their ffmpeg
  runs are registered here), is what the streams and everything else need.
  in a container with a cpu limit, the cpu it may use (container_cpu)
- a conversion on the cpu is the fragile case: heavy work steps aside for it.
  one on the gpu leaves the cpu free
- a player that reports buffering pauses heavy work at once, for a while
- a scan or a sync (core/background_pause) holds the database: decoding
  jobs wait for those too
- low free memory (the container's, in a container) pauses heavy work
- a game streaming from the server (core/games/sessions) pauses heavy and
  medium work in every mode but "always": the emulator is one core and the
  gpu, so the whole machine's cpu can look fine while the game starves.
  a game that reports emulating under GAME_SLOW_SHARE of its frame rate
  holds heavy work off like a buffering player (report_stall), after the
  game ends too

each job says what it costs: HEAVY (decodes or encodes files: sonic
analysis, intro detection, scrub thumbnails), MEDIUM (decodes one file
lightly: loudness), NETWORK (asks the internet: enrichment). a job asks
``gate(job, cost)`` before each file. when the answer turns to "wait" while a
file is half done, its ffmpeg is suspended on the spot and resumed later
(core/background_work/proc.py), so no work is lost and the stream gets the
cpu back within a couple of seconds, not at the end of the file.

the mode is the admin's (background_work.mode):
  smart   (default) as above
  idle    only while nobody is playing anything
  night   only from 01:00 to 07:00 (a job may still do urgent items)
  always  never steps aside for streams or games (still for scans and syncs)
a streaming game pauses heavy and medium work in smart, idle and night.
hysteresis keeps it from flapping: it pauses at once and resumes only after
the room has been there for a while.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Set

from core.background_work.container_cpu import ContainerCpu
from utils.logging_config import get_logger

logger = get_logger("background_work.governor")

HEAVY, MEDIUM, NETWORK = "heavy", "medium", "network"
MODES = ("smart", "idle", "night", "always")
MODE_KEY = "background_work.mode"

SAMPLE_SECONDS = 2.0
# foreground cpu (% of the whole machine) at which a cost class pauses, and
# under which it may resume once it has stayed there RESUME_AFTER seconds
PAUSE_AT = {HEAVY: 55.0, MEDIUM: 80.0}
RESUME_UNDER = {HEAVY: 35.0, MEDIUM: 60.0}
RESUME_AFTER = 20.0
# a server whose usual day sits between the two lines never gets "under", so
# one spike would stop its intros for good (#3223). this long without another
# one is room as well
STEADY_AFTER = 300.0
STALL_HOLD = 120.0        # a reported stall keeps heavy work off this long
MIN_FREE_MEMORY = 0.08    # share of ram that must stay free for heavy work
NIGHT = (1, 7)
_CPU_REASONS = ("the server is busy", "streams need the CPU")
LOW_MEMORY = "the server is low on memory"
GAME_REASON = "a game is streaming"
GAME_SLOW_REASON = "a game was running slow"
# the reasons that hold in idle and night modes too, not only in smart
_GAME_REASONS = (GAME_REASON, GAME_SLOW_REASON)
# a game emulating under this share of its target frame rate is starving
GAME_SLOW_SHARE = 0.9


@dataclass
class Pressure:
    """one look at the machine"""
    at: float = 0.0
    cpu: float = 0.0              # whole machine, %
    background_cpu: float = 0.0   # our registered background processes, % of the machine
    free_memory: float = 1.0      # share
    playing: int = 0              # screens playing something
    transcodes: int = 0           # conversions running
    cpu_transcodes: int = 0       # of those, on the cpu
    stalled_at: float = 0.0       # last stall a player reported
    stall_kind: str = "player"    # who reported it: "player" or "game"
    games: int = 0                # game sessions streaming from this server
    holders: List[str] = field(default_factory=list)  # scans / syncs holding the db

    @property
    def foreground_cpu(self) -> float:
        return max(0.0, self.cpu - self.background_cpu)

    def as_dict(self) -> Dict[str, Any]:
        return {"cpu": round(self.cpu, 1), "background_cpu": round(self.background_cpu, 1),
                "foreground_cpu": round(self.foreground_cpu, 1),
                "free_memory": round(self.free_memory, 3), "playing": self.playing,
                "transcodes": self.transcodes, "cpu_transcodes": self.cpu_transcodes,
                "stalled_ago": (round(self.at - self.stalled_at) if self.stalled_at else None),
                "stall_kind": self.stall_kind if self.stalled_at else None,
                "games": self.games,
                "holders": list(self.holders)}


_CONTAINER = ContainerCpu()


def _default_sample(registered: Set[int], stalled_at: float) -> Pressure:
    p = Pressure(at=time.time(), stalled_at=stalled_at)
    try:
        import psutil

        from core.diagnostics import memory_guard
        p.cpu = float(psutil.cpu_percent(interval=None))
        # in a container it's the container that runs out: a pi with a gigabyte
        # free killed a server that was allowed 640 mb (#2980)
        p.free_memory = memory_guard.free_share()
        cores = psutil.cpu_count() or 1
        used = 0.0
        for pid in list(registered):
            pr = _PROCS.get(pid)
            if pr is None:
                continue
            try:
                used += pr.cpu_percent(interval=None)
            except Exception:  # noqa: BLE001 - it ended between looks
                registered.discard(pid)
        p.background_cpu = min(p.cpu, used / cores)
        limited = _CONTAINER.look()
        if limited:
            allowed, busy = limited
            ours = min(busy, used / allowed)
            # the fuller of the two: a busy machine around a small container
            # hurts a stream as well
            if busy - ours > p.foreground_cpu:
                p.cpu, p.background_cpu = busy, ours
    except Exception as exc:  # noqa: BLE001 - no psutil: streams and holds still count
        logger.debug("machine sample failed: %s", exc)
    try:
        from core.player import presence
        p.playing = sum(1 for s in presence.everyone() if getattr(s, "playing", True))
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        pass
    try:
        from core.player import transcode
        with transcode._owners_lock:
            runs = [r for r in transcode._owners.values() if not r.closed]
        p.transcodes = max(len(runs), int(getattr(transcode._slots, "in_use", 0) or 0))
        p.cpu_transcodes = sum(1 for r in runs if (r.used.get("encoder") or "CPU") == "CPU")
        if p.transcodes > len(runs):  # slots without an owner: assume the cpu
            p.cpu_transcodes += p.transcodes - len(runs)
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        pass
    try:
        from core.player import hls_vod
        n = hls_vod.get_hls_manager().converting_count()
        p.transcodes += n
        p.cpu_transcodes += n  # hls_vod is libx264 CPU
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        pass
    try:
        from core.player import hls_cast
        # copy-only remux casts use negligible CPU and don't need to pause background work
        p.transcodes += hls_cast.transcoding_sessions()
        p.cpu_transcodes += hls_cast.cpu_transcoding_sessions()
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        pass
    p.games = _streaming_games()
    try:
        from core import background_pause
        p.holders = sorted(background_pause.holders())
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        pass
    return p


def _streaming_games() -> int:
    """game sessions emulating on this server right now, and remote play from
    a PS5 or PC: its picture comes in over the same network a library job
    reads the nas on, and two lost packets are a visible skip. only looks when
    the games side is loaded at all: nothing imports it just to count none"""
    import sys
    count = 0
    for name in ("core.games.sessions", "core.games.remote_hosts"):
        mod = sys.modules.get(name)
        if mod is None:
            continue
        try:
            count += int(mod.streaming_session_count())
        except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
            pass
    return count


def games_streaming() -> int:
    """game sessions streaming from this server now (the player's hero
    preview stays art while one does)"""
    return _streaming_games()


# the psutil handle for each registered pid, made when it registers. psutil
# checks a handle against the process it was made for, so once ours ends a
# new process that gets the same pid is never suspended or killed by mistake
_PROCS: Dict[int, Any] = {}


def _track(pid: int) -> None:
    try:
        import psutil
        pr = psutil.Process(pid)
        pr.cpu_percent(interval=None)  # the first reading is always 0
        _PROCS[pid] = pr
    except Exception as exc:  # noqa: BLE001 - no psutil, or it ended already
        logger.debug("can't watch %s: %s", pid, exc)


class Governor:
    def __init__(self, *, sample: Optional[Callable[[Set[int], float], Pressure]] = None,
                 setting: Optional[Callable[[str, Any], Any]] = None,
                 clock: Optional[Callable[[], float]] = None,
                 now: Optional[Callable[[], datetime]] = None):
        self._sample_fn = sample or _default_sample
        self._setting = setting or _config_get
        self._clock = clock or time.monotonic
        self._now = now or datetime.now
        self._lock = threading.RLock()
        self._registered: Set[int] = set()
        self._by_job: Dict[str, Set[int]] = {}
        self._suspended: Set[int] = set()
        self._stalled_at = 0.0
        self._stall_kind = "player"
        self.pressure = Pressure()
        # per cost class: is it paused, and since when has there been room
        self._paused: Dict[str, Optional[str]] = {HEAVY: None, MEDIUM: None}
        self._room_since: Dict[str, Optional[float]] = {HEAVY: None, MEDIUM: None}
        # and since when it has been under the line that pauses
        self._steady_since: Dict[str, Optional[float]] = {HEAVY: None, MEDIUM: None}
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._stopped = False  # the server is going down: nothing new runs

    # ── settings ────────────────────────────────────────────────────────────
    def mode(self) -> str:
        v = str(self._setting(MODE_KEY, "smart") or "smart")
        return v if v in MODES else "smart"

    # ── what the jobs tell it ───────────────────────────────────────────────
    def register(self, job: str, pid: int, cost: str) -> None:
        _track(pid)
        with self._lock:
            self._registered.add(pid)
            self._by_job.setdefault(job, set()).add(pid)
            self._jobs.setdefault(job, {})["cost"] = cost
            stopped = self._stopped
            reason = None if stopped else self._reason_for(cost)
        if stopped:  # it started as the server went down
            self._kill([pid])
        elif reason:  # it started into a pause: stop it now
            self._suspend([pid])

    def unregister(self, job: str, pid: int) -> None:
        with self._lock:
            self._registered.discard(pid)
            self._by_job.get(job, set()).discard(pid)
            self._suspended.discard(pid)
            _PROCS.pop(pid, None)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def report_stall(self, kind: str = "player") -> None:
        """a player ran dry (or a game emulated slow, kind "game"): heavy
        work steps aside for STALL_HOLD"""
        with self._lock:
            self._stalled_at = time.time()
            self._stall_kind = "game" if kind == "game" else "player"
        self.refresh()

    def wait_for_room(self, job: str, cost: str, *, poll: float = SAMPLE_SECONDS,
                      should_stop: Optional[Callable[[], bool]] = None) -> Optional[str]:
        """block while this cost class waits (a loop between items that has
        no ffmpeg to suspend). never call it holding a database transaction:
        a paused job would hold the write lock the whole pause. returns the
        reason it waited for, or None when it never waited"""
        first: Optional[str] = None
        while not self._stopped:
            reason = self.gate(job, cost)
            if not reason:
                break
            first = first or reason
            if should_stop is not None and should_stop():
                break
            self._stop.wait(poll)
        return first

    def note(self, job: str, **state: Any) -> None:
        """what a job is doing, for the live strip (current item, counts)"""
        with self._lock:
            self._jobs.setdefault(job, {}).update(state)

    # ── the decision ────────────────────────────────────────────────────────
    def gate(self, job: str, cost: str) -> Optional[str]:
        """None: go ahead. else why it should wait (said to the person)"""
        with self._lock:
            reason = self._reason_for(cost)
            self._jobs.setdefault(job, {}).update(cost=cost, waiting=reason)
            return reason

    def gate_reason(self, cost: str) -> Optional[str]:
        """why this cost class waits right now, or None (for logs)"""
        with self._lock:
            return self._reason_for(cost)

    def pressed(self, cost: str) -> Optional[str]:
        """why the machine has no room for this right now, or None. the night and
        idle settings are for work that can wait: they don't count here"""
        with self._lock:
            if self.pressure.holders:
                return "a scan or a sync is running"
            return None if self.mode() == "always" else self._paused.get(cost)

    def _reason_for(self, cost: str) -> Optional[str]:
        p = self.pressure
        mode = self.mode()
        if cost != NETWORK and p.holders:
            return "a scan or a sync is running"
        if mode != "always" and cost != NETWORK and self._paused.get(cost) in _GAME_REASONS:
            # a game holds work in every mode the admin didn't say "always" for
            return self._paused.get(cost)
        if mode == "night":
            h = self._now().hour
            if not (NIGHT[0] <= h < NIGHT[1]):
                return "waiting for the night (1 to 7 am)"
        if mode == "idle" and cost != NETWORK and p.playing:
            return "someone is playing something"
        if mode in ("always", "night") or cost == NETWORK:
            return None
        return self._paused.get(cost)

    def _judge(self, cost: str, p: Pressure, now: float) -> Optional[str]:
        """why this cost class must pause right now, or None when there's room"""
        if p.games:
            return GAME_REASON
        if cost == HEAVY:
            if p.stalled_at and p.at - p.stalled_at < STALL_HOLD:
                return GAME_SLOW_REASON if p.stall_kind == "game" else "a player was buffering"
            if p.cpu_transcodes:
                return "a stream is being converted on the CPU"
            if p.free_memory < MIN_FREE_MEMORY:
                return LOW_MEMORY
        if p.foreground_cpu >= PAUSE_AT[cost]:
            return "the server is busy" if not p.playing else "streams need the CPU"
        return None

    def refresh(self) -> Pressure:
        """take a look and pause or resume each cost class"""
        with self._lock:
            registered = set(self._registered)
            stalled = self._stalled_at
            stall_kind = self._stall_kind
        p = self._sample_fn(registered, stalled)
        p.stall_kind = stall_kind
        now = self._clock()
        to_suspend: List[int] = []
        to_resume: List[int] = []
        with self._lock:
            self.pressure = p
            for cost in (HEAVY, MEDIUM):
                why = self._judge(cost, p, now)
                was = self._paused[cost]
                if why:
                    self._paused[cost] = why
                    self._room_since[cost] = self._steady_since[cost] = None
                elif was:
                    # a cpu pause waits for real room (under RESUME_UNDER). any
                    # other reason (memory, a stall, a cpu conversion) resumes
                    # once it has been gone RESUME_AFTER and the cpu is under
                    # the pause line: holding out for a quiet cpu kept work
                    # frozen for hours on a server that never got quiet (#2630)
                    cpu_pause = was in _CPU_REASONS
                    limit = RESUME_UNDER[cost] if cpu_pause else PAUSE_AT[cost]
                    if p.foreground_cpu < limit:
                        self._room_since[cost] = self._room_since[cost] or now
                        if now - self._room_since[cost] >= RESUME_AFTER:
                            self._paused[cost] = None
                    else:
                        self._room_since[cost] = None
                    self._steady_since[cost] = self._steady_since[cost] or now
                    if now - self._steady_since[cost] >= STEADY_AFTER:
                        self._paused[cost] = None
            for job, pids in self._by_job.items():
                cost = self._jobs.get(job, {}).get("cost", HEAVY)
                stop = bool(self._reason_for(cost))
                for pid in pids:
                    if stop and pid not in self._suspended:
                        to_suspend.append(pid)
                    elif not stop and pid in self._suspended:
                        to_resume.append(pid)
        self._suspend(to_suspend)
        self._resume(to_resume)
        return p

    def _suspend(self, pids: List[int]) -> None:
        for pid in pids:
            # under the lock: a pid that unregistered (its process ended) is
            # never touched, and can't unregister half way through
            with self._lock:
                pr = _PROCS.get(pid)
                if pid not in self._registered or pr is None or self._stopped:
                    continue
                try:
                    pr.suspend()
                    self._suspended.add(pid)
                except Exception as exc:  # noqa: BLE001 - ended already
                    logger.debug("couldn't suspend %s: %s", pid, exc)

    def _resume(self, pids: List[int]) -> None:
        for pid in pids:
            with self._lock:
                pr = _PROCS.get(pid)
                if pr is not None and pid in self._registered:
                    try:
                        pr.resume()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("couldn't resume %s: %s", pid, exc)
                self._suspended.discard(pid)

    def _kill(self, pids: List[int]) -> None:
        for pid in pids:
            with self._lock:
                pr = _PROCS.get(pid)
                if pr is None or pid not in self._registered:
                    continue
                try:
                    pr.kill()  # a suspended process dies to a kill too
                except Exception as exc:  # noqa: BLE001 - ended already
                    logger.debug("couldn't end %s: %s", pid, exc)
                self._suspended.discard(pid)

    def is_suspended(self, pid: int) -> bool:
        with self._lock:
            return pid in self._suspended

    # ── the sampler ─────────────────────────────────────────────────────────
    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="background-governor", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """the server is going down: end every background ffmpeg, frozen or
        not. a frozen one would outlive us, and on windows it keeps the video
        file open. a job that half did a file starts it again next time"""
        self._stop.set()
        with self._lock:
            self._stopped = True
            pids = list(self._registered)
        self._kill(pids)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 - the sampler never dies
                logger.debug("governor refresh failed", exc_info=True)
            self._stop.wait(SAMPLE_SECONDS)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {"mode": self.mode(), "pressure": self.pressure.as_dict(),
                    "paused": {k: v for k, v in self._paused.items()},
                    "jobs": {k: dict(v) for k, v in self._jobs.items()}}


def _config_get(key: str, default: Any) -> Any:
    try:
        from core.settings import config_manager
        return config_manager.get(key, default)
    except Exception:  # noqa: BLE001, S110 - a missing signal counts as none
        return default


_governor: Optional[Governor] = None
_glock = threading.Lock()


def yield_scan_batch() -> None:
    """A scan is itself a background hold. Use playback signals directly so
    it cannot wait on its own hold or stall indefinitely on a long stream."""
    if playback_under_pressure():
        time.sleep(0.05)


def playback_under_pressure() -> bool:
    """A fresh playback signal, independent of the background job's own holds."""
    monitor = current_governor()
    if monitor is None:
        return False
    p = monitor.pressure
    if not 0 <= time.time() - p.at <= 2 * SAMPLE_SECONDS:
        return False
    if (p.games or p.cpu_transcodes or (p.stalled_at and p.at - p.stalled_at < STALL_HOLD)
            or (p.playing and p.foreground_cpu >= PAUSE_AT[HEAVY])):
        return monitor.mode() != "always"
    return False


def playback_struggling() -> bool:
    """somebody's player ran dry a moment ago. a film another machine reads off
    these disks waits a little then"""
    monitor = current_governor()
    if monitor is None or monitor.mode() == "always":
        return False
    at = max(monitor.pressure.stalled_at or 0, monitor._stalled_at or 0)
    return bool(at) and 0 <= time.time() - at < STALL_HOLD


def somebody_plays() -> bool:
    monitor = current_governor()
    return monitor is not None and bool(monitor.pressure.playing or monitor.pressure.games)


def current_governor() -> Optional[Governor]:
    """The running governor, without starting a sampler for a directory check."""
    with _glock:
        return _governor


def get_governor() -> Governor:
    global _governor
    with _glock:
        if _governor is None:
            _governor = Governor()
            _governor.start()
            import atexit
            atexit.register(shutdown)  # web_server's shutdown calls it too
        return _governor


def shutdown() -> None:
    """stop the process's governor, if one ever started (server stop and
    reload). never makes one"""
    with _glock:
        gov = _governor
    if gov is not None:
        gov.stop()


def set_governor(gov: Optional[Governor]) -> None:
    """swap the process's governor (tests: one that never pauses)"""
    global _governor
    with _glock:
        _governor = gov


def never_pauses() -> Governor:
    """a governor that lets everything run and samples nothing"""
    return Governor(sample=lambda registered, stalled: Pressure(at=time.time()),
                    setting=lambda key, default: "always")
