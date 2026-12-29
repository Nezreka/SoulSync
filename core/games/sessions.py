"""First-class Play Sessions, Handoff State Machine, Co-op & Social Play (§6, §7, §8).

Every play session is a first-class server object from day one:
- Concurrency governance (``max_concurrent_sessions``), BIOS verification gate,
  user-downloaded core check, multi-disc ``.m3u`` launch, Instant Resume with
  version-tagged save-state safety.
- Watching Now live sessions feed + LL-HLS/fMP4 spectating (Opus→AAC transcode
  activated lazily only while watchers > 0).
- Explicit Handoff state machine:
    ``HOST_DRIVING -> HELP_OPEN -> PREFLIGHT_LOCKED -> GUEST_DRIVING
      -> HOST_DRIVING | PARKED``
  with all 5 mandatory invariants (§8):
    1. Zero-input transition frame on every driver change
    2. Host reclaim threshold (digital button OR analog >50% held >120 ms)
    3. Monotonic ``handoff_epoch`` fencing (stale packets dropped)
    4. RAM-buffered async insurance state snapshot on handoff tick
    5. 3-slot insurance ring buffer per session
- Co-op slots P2–P4 gated on IGDB player-count / multiplayer metadata, with
  Run-Ahead automatically disabled whenever >1 slot is bound.
- Per-profile permissions (play, watch, request_control, join_coop), session
  chat + quick actions, and per-profile controller profiles.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
import weakref
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any

from core.games.bios import stage_verified_bios
from core.games.clients import ClientCapabilityError, normalize_client_kind, require_play_capable
from core.games.cores import GamesCoreManager
from core.games.emu_host import EmuHostHandle, reason_code, spawn_emu_host
from core.games.organization import clean_game_title, maybe_write_multidisc_m3u, sanitize_component
from core.games.saves import GamesSaveManager
from core.games.settings import GamesSettings
from core.games.systems import is_disc_system
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_sessions")


def _log_text(value: Any, limit: int = 80) -> str:
    """a string for the log: one line, printable, short (a host or client could send anything)"""
    text = "" if value is None else str(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text[:limit]

# Handoff states (§8).
HANDOFF_HOST_DRIVING = "HOST_DRIVING"
HANDOFF_HELP_OPEN = "HELP_OPEN"
HANDOFF_PREFLIGHT_LOCKED = "PREFLIGHT_LOCKED"
HANDOFF_GUEST_DRIVING = "GUEST_DRIVING"
HANDOFF_PARKED = "PARKED"

# Preflight latency ceiling (ms) for interactive control (§8).
MAX_INTERACTIVE_RTT_MS = 120.0
# Host reclaim thresholds (§8 Invariant #2).
ANALOG_AXIS_MAX = 32767
ANALOG_RECLAIM_THRESHOLD = int(ANALOG_AXIS_MAX * 0.5)  # 50% deflection
ANALOG_RECLAIM_HOLD_MS = 120
# Guest idle thresholds (§8 step 5).
# a session nobody is connected to is parked after this long (its Instant
# Resume state saved), and the liveness pass runs this often while any runs
IDLE_PARK_SECONDS = 180
REAP_EVERY_SECONDS = 30.0
# a crash this soon after the Instant Resume state went in is its doing (a
# liveness pass may be the first to notice)
CRASHED_ON_RESUME_S = 60.0 + REAP_EVERY_SECONDS
# a viewer who hasn't asked for the picture in this long has gone (a tab
# closed, a TV switched off): the watch stream isn't encoded for nobody
WATCH_GONE_SECONDS = 90.0
# a request already on its way when a viewer left doesn't bring them back
WATCH_LEFT_SECONDS = 10.0

IDLE_WARNING_SECONDS = 45.0
IDLE_RETURN_SECONDS = 60.0

QUICK_ACTIONS = (
    {"id": "ask_help", "label": "Ask for help"},
    {"id": "can_help", "label": "I can help"},
    {"id": "pass_ctrl", "label": "Pass the controller!"},
    {"id": "coop", "label": "Co-op?"},
    {"id": "nice", "label": "Nice move!"},
    {"id": "clutch", "label": "Clutch!"},
    {"id": "watch_out", "label": "Watch out!"},
    {"id": "save_it", "label": "Save it!"},
    {"id": "gg", "label": "GG!"},
)


# every session manager in this process, for the background work governor's
# count of streaming games (core/background_work/governor.py). weak: a
# manager that goes away (a test's) drops out on its own
_MANAGERS: "weakref.WeakSet[GamesSessionManager]" = weakref.WeakSet()

# a game emulating under this share of its frame rate tells the governor, at
# most once per SLOW_REPORT_EVERY_S per session
SLOW_REPORT_EVERY_S = 10.0


def streaming_session_count() -> int:
    """game sessions emulating on this server now: a live host process
    that isn't paused. a parked or ended session has no host; the games
    pages themselves never start one"""
    return sum(m.streaming_count() for m in list(_MANAGERS))


def keep_places(within: float = 7.0) -> int:
    """the server is about to stop: every game being played keeps its place,
    all at once (a big console's takes seconds), and its host is put away. their
    players' screens say why, and go on from there once the server is back. how
    many were kept; a second caller waits for the first"""
    with _keeping:
        until = time.monotonic() + within
        kept: list[str] = []
        running = [(manager, sid) for manager in list(_MANAGERS) for sid in manager.stop_starting()]
        started = []
        for manager, sid in running:
            t = threading.Thread(target=manager.keep_and_stop, args=(sid, kept), name=f"games-keep-{sid[:8]}", daemon=True)
            try:
                t.start()
                started.append(t)
            except RuntimeError:  # python starts no threads any more while it exits: one after the other
                manager.keep_and_stop(sid, kept)
        for t in started:
            t.join(max(0.0, until - time.monotonic()))
        if running:
            logger.info("the server is stopping: %s of %s running games kept their place", len(kept), len(running))
        return len(kept)


_keeping = threading.Lock()


def _tell_governor_slow(session_id: str, emu_fps: float, target_fps: float) -> None:
    try:
        from core.background_work.governor import get_governor
        get_governor().report_stall(kind="game")
    except Exception:  # noqa: BLE001 - the game runs on without it
        logger.debug("couldn't tell the governor game %s ran slow", session_id[:8], exc_info=True)
        return
    logger.info("game session %s: emulating %s of %s fps, background work held off",
                session_id[:8], emu_fps, target_fps)


# why a session is over whose server went away under it
RESTARTED = "SoulSync was restarted while you were playing."

CRASHED_ON_RESUME_TOAST = (
    "This game crashed twice going on from where you left off, so it started from its own save. "
    "That spot is still among its save states."
)
NEWER_SAVE_TOAST = (
    "Your in-game save is newer than the spot you left off at, so the game started from that save. "
    "The older spot is still among its save states."
)


class ConcurrencyLimitError(RuntimeError):
    """Raised when active play sessions have reached ``max_concurrent_sessions``."""


class SessionPermissionError(PermissionError):
    """Raised when a profile lacks permission for watch / handoff / co-op / play."""


class SessionNotRunningError(RuntimeError):
    """the game this session was playing has no host any more"""


class GameDidNotStartError(RuntimeError):
    """no game host, no emulator, or one that couldn't get the game up: in its
    own words, with reason_code's ``code``"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.code = reason_code(reason)


class ServerStoppingError(RuntimeError):
    """a start that came while the server is on its way out: the next one takes it"""


class _CrashedOnResume(GameDidNotStartError):
    """its Instant Resume state took the emulator down with it"""


def _encoder_share(host: dict[str, Any]) -> float | None:
    """how much of its time the video chip spends on this stream: what a frame
    takes to encode, times the frames sent. 0 when the CPU does it"""
    name = str(host.get("encoder") or "").lower()
    if not name:
        return None
    if name.startswith(("libx26", "none", "cpu")):
        return 0.0
    took, fps = host.get("encode_ms"), host.get("sent_fps")
    if took is None or fps is None:
        return None
    return round(min(100.0, max(0.0, float(took) - float(host.get("scale_ms") or 0.0)) * float(fps) / 10.0), 1)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate_host_reclaim(
    buttons_mask: int, axes: tuple[int, int, int, int] = (0, 0, 0, 0), axis_held_ms: int = 0
) -> bool:
    """§8 Invariant #2: any digital press OR analog axis >50% held >120 ms."""
    if int(buttons_mask or 0) != 0:
        return True
    if int(axis_held_ms or 0) > ANALOG_RECLAIM_HOLD_MS:
        return any(abs(int(a)) > ANALOG_RECLAIM_THRESHOLD for a in axes)
    return False


def grade_latency(rtt_ms: float) -> dict[str, Any]:
    """Grade one participant's latency truthfully (never conflated with bandwidth, §6/§8)."""
    rtt = max(0.0, float(rtt_ms))
    if rtt <= 25.0:
        return {"grade": "excellent", "playable": True, "rtt_ms": rtt, "reason": "LAN-class latency"}
    if rtt <= 65.0:
        return {"grade": "good", "playable": True, "rtt_ms": rtt, "reason": "Responsive for interactive play"}
    if rtt <= MAX_INTERACTIVE_RTT_MS:
        return {"grade": "fair", "playable": True, "rtt_ms": rtt, "reason": "Playable with slight input delay"}
    return {
        "grade": "watch_only",
        "playable": False,
        "rtt_ms": rtt,
        "reason": f"Latency {rtt:.0f} ms exceeds {int(MAX_INTERACTIVE_RTT_MS)} ms limit — watch-only",
    }


def _dolphin_playlist_entry(disc: Path, cache_dir: Path) -> str:
    # Dolphin prefixes UNC entries with the playlist's drive (C:\\server\...).
    # A local file symlink keeps both discs accessible without copying them.
    target = disc.absolute()
    if not target.drive.startswith("\\\\"):
        return target.as_posix()
    tag = hashlib.sha256(str(target).encode("utf-8")).hexdigest()[:24]
    link = cache_dir / f"gc_{tag}{target.suffix}"
    try:
        link.symlink_to(target)
    except FileExistsError:
        if not link.is_symlink() or not link.samefile(target):
            raise ValueError(f"Unexpected file in GameCube cache: {link.name}") from None
    except OSError as exc:
        raise ValueError(
            f"Cannot link network disc {disc.name}. Enable Windows Developer Mode "
            "or use a mapped drive for the games folder."
        ) from exc
    return link.name


def _controller_change(fn):
    """Keep assignment checks, native binding and the database update together."""
    @wraps(fn)
    def locked(self, *args, **kwargs):
        with self._controller_lock:
            return fn(self, *args, **kwargs)
    return locked


class GamesSessionManager:
    """Owns active sessions, emulator host handles, handoff FSM, co-op, chat & permissions."""

    def __init__(
        self,
        db: GamesDatabase,
        settings: GamesSettings,
        cores: GamesCoreManager,
        saves: GamesSaveManager,
        *,
        allow_native_host: bool = True,
    ):
        self.db = db
        self.settings = settings
        self.cores = cores
        self.saves = saves
        self._allow_native_host = allow_native_host
        # the last host sample per session (rates) and when it was last logged
        self._stats_samples: dict[str, tuple[float, int, int]] = {}
        self._stats_logged: dict[str, float] = {}
        self._slow_reported: dict[str, float] = {}
        # the last host_stats answer per session, so server activity reads the
        # numbers the player's own 1 s poll just fetched instead of asking again
        self._last_host_stats: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._hosts: dict[str, EmuHostHandle] = {}
        self._reaper: threading.Thread | None = None
        # a player's Play, Pause, Park and End of a game one at a time: a second
        # Play (a double click, another tab) waits for the first and joins it,
        # instead of racing it to a second emulator, and one that comes while
        # the game is ending goes on from the place that kept
        self._game_locks: dict[tuple[int, int | None], Any] = {}
        # and the places left and the BIOS files, one start at a time. not held
        # while a game host starts: everybody else's game waited for it, minutes
        # when a PS3 game started for the first time
        self._place_lock = threading.Lock()
        # session id -> (profile, system) of the games starting right now, which
        # have their place and aren't in the database yet
        self._starting: dict[str, tuple[int, str]] = {}
        self._watch_lock = threading.Lock()
        # (session, profile, screen) -> when it last asked for the picture, and
        # whether it's watching (False once it left)
        self._watch_seen: dict[tuple[str, int, str | None], tuple[float, bool]] = {}
        self._processes: dict[str, Any] = {}  # psutil's handle on each host
        self._controller_lock = threading.RLock()
        self._monitoring_players: set[str] = set()
        # by session, who (profile, screen) isn't in their co-op seat any more:
        # the seat when their connection went away (seat_back), None when they
        # left it or were removed
        self._left_seats: dict[str, dict[tuple[int, str | None], dict | None]] = {}
        self._died_lock = threading.Lock()
        # sessions a later press of Play came to: another screen, or a second try
        # by whoever backed out of a slow start
        self._joined: set[str] = set()
        # (profile, game) -> how often in a row it crashed right after going on
        # from its Instant Resume: twice, and the next start goes without
        self._resume_crashes: dict[tuple[int, int], int] = {}
        self._stopping = False
        _MANAGERS.add(self)
        # still marked as played from before: that server is gone
        self._end_orphans(RESTARTED)

    def streaming_count(self) -> int:
        """this manager's sessions with a running, unpaused emulator"""
        with self._lock:
            hosts = list(self._hosts.values())
        return sum(1 for h in hosts if h.is_native and not h.paused)

    def hosted_count(self) -> int:
        """sessions with a host behind them (running, paused or waiting for
        its player). none means nothing is live: any row still marked playing
        is an orphan. memory only, so server activity can ask every poll"""
        with self._lock:
            return len(self._hosts)

    # ── Permissions (§8) ────────────────────────────────────────────────
    def _central_permission_context(self, profile_id: int) -> dict[str, Any] | None:
        """Read SoulSync's central per-profile permission context when available.

        Returns None in standalone unit tests where no central profile row exists
        for ``profile_id`` so isolated Games tests stay deterministic.
        """
        pid = int(profile_id)
        try:
            from flask import g, has_request_context

            if has_request_context() and getattr(g, "profile_id", None) == pid:
                perms = getattr(g, "perms", None)
                if isinstance(perms, dict) or getattr(g, "is_admin", False):
                    from core.permissions import make_context

                    return make_context(
                        pid,
                        is_admin=bool(getattr(g, "is_admin", False)),
                        perms=perms,
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("central request permission context unavailable: %s", exc)
        try:
            from core.permission_store import context_for
            from database.music_database import get_database

            mdb = get_database()
            if mdb.get_profile(pid) is None:
                return None
            ctx = context_for(mdb, pid)
            return ctx if isinstance(ctx, dict) else None
        except Exception:  # noqa: BLE001
            return None

    def get_permissions(self, profile_id: int) -> dict[str, Any]:
        pid = int(profile_id)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_permissions WHERE profile_id = ?", (pid,)
            ).fetchone()
        if row is None:
            perms = {
                "profile_id": pid,
                "can_access": True,
                "can_play": True,
                "can_watch": True,
                "can_request_control": True,
                "can_join_coop": True,
            }
        else:
            perms = {
                "profile_id": int(row["profile_id"]),
                "can_access": True,
                "can_play": bool(row["can_play"]),
                "can_watch": bool(row["can_watch"]),
                "can_request_control": bool(row["can_request_control"]),
                "can_join_coop": bool(row["can_join_coop"]),
            }
        ctx = self._central_permission_context(pid)
        if ctx is not None:
            from core.permissions import can

            if not ctx.get("is_admin"):
                can_access = can(ctx, "games.access")
                perms["can_access"] = can_access
                perms["can_play"] = bool(perms["can_play"] and can_access and can(ctx, "games.play"))
                # spectating doesn't need Games access (Watching now, any device)
                perms["can_watch"] = bool(perms["can_watch"] and can(ctx, "games.watch"))
                perms["can_request_control"] = bool(
                    perms["can_request_control"] and can_access and can(ctx, "games.handoff")
                )
                perms["can_join_coop"] = bool(perms["can_join_coop"] and can_access and can(ctx, "games.coop"))
        return perms

    def set_permissions(self, profile_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_permissions(profile_id)
        for key in ("can_play", "can_watch", "can_request_control", "can_join_coop"):
            if key in fields:
                cur[key] = bool(fields[key])
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_permissions "
                "(profile_id, can_play, can_watch, can_request_control, can_join_coop, updated_at) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(profile_id) DO UPDATE SET "
                "can_play = excluded.can_play, can_watch = excluded.can_watch, "
                "can_request_control = excluded.can_request_control, "
                "can_join_coop = excluded.can_join_coop, updated_at = CURRENT_TIMESTAMP",
                (
                    int(profile_id),
                    1 if cur["can_play"] else 0,
                    1 if cur["can_watch"] else 0,
                    1 if cur["can_request_control"] else 0,
                    1 if cur["can_join_coop"] else 0,
                ),
            )
            conn.commit()
        return cur

    # ── Controller Profiles (§6) ────────────────────────────────────────
    def list_controller_profiles(self, profile_id: int) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM game_controller_profiles WHERE profile_id = ? ORDER BY system_code, name",
                (int(profile_id),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["mapping"] = json.loads(d.pop("mapping_json") or "{}")
            d["rumble_enabled"] = bool(d["rumble_enabled"])
            out.append(d)
        return out

    def save_controller_profile(
        self,
        profile_id: int,
        *,
        name: str,
        system_code: str = "default",
        mapping: dict[str, Any] | None = None,
        rumble_enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("controller profile name is required")
        sys_code = str(system_code or "default").strip().lower() or "default"
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_controller_profiles "
                "(profile_id, system_code, name, mapping_json, rumble_enabled, updated_at) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(profile_id, system_code, name) DO UPDATE SET "
                "mapping_json = excluded.mapping_json, "
                "rumble_enabled = excluded.rumble_enabled, "
                "updated_at = CURRENT_TIMESTAMP",
                (int(profile_id), sys_code, clean_name, json.dumps(mapping or {}), 1 if rumble_enabled else 0),
            )
            row = conn.execute(
                "SELECT * FROM game_controller_profiles "
                "WHERE profile_id = ? AND system_code = ? AND name = ?",
                (int(profile_id), sys_code, clean_name),
            ).fetchone()
            conn.commit()
        d = dict(row)
        d["mapping"] = json.loads(d.pop("mapping_json") or "{}")
        d["rumble_enabled"] = bool(d["rumble_enabled"])
        return d

    # ── IGDB Multiplayer / Co-op Gate (§8) ──────────────────────────────
    def max_coop_slots(self, game_id: int) -> int:
        meta = self.db.get_metadata(game_id) or {}
        offline = int(meta.get("max_players_offline") or 0)
        coop = bool(meta.get("coop"))
        split = bool(meta.get("splitscreen"))
        if offline >= 2:
            return min(4, offline)
        if coop or split:
            return 2
        return 1

    # ── Liveness: what's really running ────────────────────────────────
    def _forget(self, session_id: str) -> None:
        """everything kept in memory for a session that's over"""
        with self._lock:
            self._hosts.pop(session_id, None)
        self._joined.discard(session_id)
        for kept in (self._stats_samples, self._last_host_stats, self._stats_logged,
                     self._slow_reported, self._processes, self._left_seats):
            kept.pop(session_id, None)
        with self._watch_lock:
            for key in [k for k in self._watch_seen if k[0] == session_id]:
                self._watch_seen.pop(key, None)
        self.saves.drop_insurance(session_id)

    def _note_sram(self, session_id: str, place: int | None = None) -> None:
        """the battery save the host wrote, into the save manager's records, and
        beside the Instant Resume (``place``) that was made with it"""
        try:
            with self.db.connect() as conn:
                row = conn.execute(
                    "SELECT host_profile_id, game_id FROM game_sessions WHERE id = ?", (session_id,)
                ).fetchone()
            if row is not None:
                host = self.get_host(session_id)
                self.saves.note_sram(
                    int(row["host_profile_id"]), int(row["game_id"]), host.save_file if host else None)
                if place is not None and host is not None:
                    self.saves.note_left_with(place, host.saved_in)
        except Exception:  # noqa: BLE001 - the save itself is on disk either way
            logger.warning("game session %s: its battery save wasn't recorded", session_id[:8], exc_info=True)

    def _not_on_the_way_out(self) -> None:
        if self._stopping:
            raise ServerStoppingError("SoulSync is restarting. Try again in a moment.")

    def stop_starting(self) -> list[str]:
        """no game starts any more; the sessions that have a host"""
        self._stopping = True
        with self._lock:
            return list(self._hosts)

    def keep_and_stop(self, session_id: str, kept: list[str]) -> None:
        """one game put away for keep_places: into ``kept`` when its place is.
        one that's still starting has no session yet: the place it had stays"""
        try:
            sess = self.get_session(session_id)
            if sess is None:
                return
            with self._game_lock(sess["game_id"], sess["host_profile_id"]):  # an End on its way keeps it too
                host = self.get_host(session_id)
                if host is not None and self._stop_game(sess, host, "Instant Resume", why=RESTARTED) is not None:
                    kept.append(session_id)
        except Exception:
            logger.exception("game session %s: its place wasn't kept", session_id[:8])

    def _mark_ended(self, session_id: str, why: str | None = None) -> None:
        """over, in the database. ``why`` when the game stopped by itself: its
        player's screen says so, and offers to start it again"""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_sessions SET state = 'ended', ended_at = CURRENT_TIMESTAMP, "
                "last_activity_at = CURRENT_TIMESTAMP, stopped = ? WHERE id = ? AND state != 'ended'",
                (why, session_id),
            )
            conn.commit()

    def _end_orphans(self, why: str | None = None) -> list[str]:
        """sessions marked playing or paused with no host behind them (the
        server restarted, or the host is gone) aren't running: they end, so
        they stop counting against the concurrent-session cap"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM game_sessions WHERE state IN ('playing', 'paused')"
            ).fetchall()
            with self._lock:
                orphans = [r["id"] for r in rows if r["id"] not in self._hosts]
            for sid in orphans:
                conn.execute(
                    "UPDATE game_sessions SET state = 'ended', ended_at = CURRENT_TIMESTAMP, "
                    "last_activity_at = CURRENT_TIMESTAMP, stopped = ? "
                    "WHERE id = ? AND state IN ('playing', 'paused')",
                    (why, sid),
                )
            if orphans:
                conn.commit()
        for sid in orphans:
            self._forget(sid)
            logger.info("game session %s had no host behind it (server restart?): ended", sid[:8])
        return orphans

    def _end_died(self) -> list[str]:
        """sessions whose game host stopped under them end: what it saved while
        it ran is on disk, and there's nothing more to take. one pass at a time:
        the liveness pass and somebody's start counted one crash as two"""
        with self._died_lock:
            return self._end_died_now()

    def _end_died_now(self) -> list[str]:
        with self._lock:
            hosts = [(sid, host) for sid, host in self._hosts.items() if sid not in self._starting]
        died = [(sid, host) for sid, host in hosts if host.has_stopped]
        for sid, host in died:
            sess = self.get_session(sid) if host.resumed_at is not None else None
            if sess is not None:
                game = (int(sess["host_profile_id"]), int(sess["game_id"]))
                soon = time.monotonic() - host.resumed_at < CRASHED_ON_RESUME_S
                self._resume_crashes[game] = self._resume_crashes.get(game, 0) + 1 if soon else 0
            why = host.why_unavailable()
            self._mark_ended(sid, why)
            self._note_sram(sid)
            self._forget(sid)
            host.stop()  # its folder of picture segments
            logger.warning("game session %s: its host stopped (%s)", sid[:8], why)
        return [sid for sid, _ in died]

    def reap_idle(self, *, idle_seconds: int = IDLE_PARK_SECONDS) -> dict[str, list[str]]:
        """one pass: orphans end, a host that died ends, a session whose
        stream is connected is alive, and one nobody has been on for
        idle_seconds is parked (its Instant Resume state saved first)"""
        out: dict[str, list[str]] = {"ended": self._end_orphans(), "parked": [], "died": self._end_died()}
        with self._lock:
            hosts = dict(self._hosts)
        for sid, host in hosts.items():
            self._note_sram(sid)
            self._drop_gone_watchers(sid)
            if host.is_native and host.send_rpc("stats").get("webrtc_connected"):
                # someone's watching the stream: alive, whatever the tab's timers do
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE game_sessions SET last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (sid,),
                    )
                    conn.commit()
                continue
            with self.db.connect() as conn:
                row = conn.execute(
                    "SELECT state FROM game_sessions WHERE id = ? AND state IN ('playing', 'paused') "
                    "AND last_activity_at < datetime('now', ?)",
                    (sid, f"-{int(idle_seconds)} seconds"),
                ).fetchone()
            if row is None:
                continue
            try:
                self.pause_or_park(sid, park=True)
                out["parked"].append(sid)
                logger.info("game session %s: nobody on it for %d s, parked", sid[:8], idle_seconds)
            except Exception:
                logger.warning("game session %s: couldn't park the idle session", sid[:8], exc_info=True)
        return out

    def _ensure_reaper(self) -> None:
        """the liveness pass every REAP_EVERY_SECONDS while any session runs;
        the thread ends once none do"""
        with self._lock:
            if self._reaper is not None and self._reaper.is_alive():
                return
            t = threading.Thread(target=self._reap_loop, name="games-session-reaper", daemon=True)
            self._reaper = t
        t.start()

    def _reap_loop(self) -> None:
        while True:
            time.sleep(REAP_EVERY_SECONDS)
            try:
                self.reap_idle()
            except Exception:
                logger.warning("games session reaper pass failed", exc_info=True)
            with self._lock:
                if not self._hosts:
                    return

    # ── Launch / Pause / Park / Resume / End (§6, §7, §8, §9) ───────────
    def active_session_count(self) -> int:
        """games running or starting"""
        self._end_orphans()
        with self._lock:
            ids = set(self._starting)
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id FROM game_sessions WHERE state IN ('playing', 'paused')").fetchall()
        return len(ids.union(r["id"] for r in rows))

    def _resolve_launch_target(self, game_id: int, system_code: str) -> tuple[str, int]:
        # the whole game: every owned disc of its set, disc by disc, each by
        # the file a core loads (a .cue, not its tracks)
        from core.games.organization import launch_files_by_disc

        cache_dir = self.saves.saves_dir.parent / "external_cache"
        files = launch_files_by_disc(self.db, game_id, cache_dir=cache_dir)
        if not files:
            raise ValueError("Game is not owned yet — acquire or import verified ROMs before playing.")
        disc_count = len(files)
        external = any(r.get("external") for r in self.db.owned_files_for_set(game_id))
        if disc_count >= 2 and system_code == "gc":
            # Dolphin filters out entries it cannot resolve. Keep the playlist
            # local and avoid resolving relative names against a UNC folder.
            for disc in files:
                if not disc.is_file():
                    raise ValueError(f"GameCube disc is missing or inaccessible: {disc.name}")
            cache_dir.mkdir(parents=True, exist_ok=True)
            m3u = cache_dir / f"game_{int(game_id)}.m3u"
            entries = [_dolphin_playlist_entry(disc, cache_dir) for disc in files]
            m3u.write_text("\n".join(entries) + "\n", encoding="utf-8", newline="\n")
            return str(m3u), disc_count
        if disc_count >= 2 and is_disc_system(system_code) and external:
            # a read-only collection: its playlist lives in soulsync's cache,
            # never beside the discs (#2738)
            cache_dir.mkdir(parents=True, exist_ok=True)
            m3u = cache_dir / f"game_{int(game_id)}.m3u"
            m3u.write_text("\n".join(str(f) for f in files) + "\n", encoding="utf-8")
            return str(m3u), disc_count
        if disc_count >= 2 and is_disc_system(system_code):
            # §9: always launch the unified .m3u for multi-disc games: one
            # save across the discs, and the disc swap goes through it
            m3u = maybe_write_multidisc_m3u(self.db, game_id)
            if m3u is not None:
                return str(m3u), disc_count
            game = self.db.get_game(game_id) or {"name": f"game_{game_id}"}
            m3u_name = f"{sanitize_component(clean_game_title(game['name']))}.m3u"
            return str(files[0].parent / m3u_name), disc_count
        return str(files[0]), disc_count

    def start_session(
        self,
        game_id: int,
        *,
        host_profile_id: int = 1,
        client_kind: str = "desktop",
        instant_resume: bool = True,
        screen: str | None = None,
    ) -> dict[str, Any]:
        """Start (or Instant-Resume) a server-hosted play session.

        One live session per profile and game: starting a game this profile
        already has running returns that session (a double click, a page that
        mounted twice, or a second tab), instead of a second emulator taking
        the other concurrent-session slot."""
        self._not_on_the_way_out()
        self._unpack_first(int(game_id), int(host_profile_id))
        with self._game_lock(game_id, host_profile_id):
            self._end_orphans()
            self._end_died()
            running = self._live_session_for(int(game_id), int(host_profile_id))
            if running is not None:
                host = self.get_host(running)
                try:
                    if host is not None and host.paused:
                        self.resume_session(running)
                    self._hosted_from(running, screen)
                    self._joined.add(running)
                    logger.info("game %s already running for profile %s: joining session %s",
                                game_id, host_profile_id, running[:8])
                    return self._start_answer(running, host, resumed_from="running", toast=None)
                except SessionNotRunningError as exc:
                    # its host is stuck: it goes, and the game starts from its last save
                    logger.warning("game session %s couldn't go on (%s): starting the game again", running[:8], exc)
                    self.end_session(running)
            with self._game_lock(game_id):  # two players' starts share its playlist and add-ons
                return self._start_new_session(
                    game_id,
                    host_profile_id=host_profile_id,
                    client_kind=client_kind,
                    instant_resume=instant_resume,
                    screen=screen,
                )

    def _game_lock(self, game_id: int, profile_id: int | None = None) -> Any:
        return self._game_locks.setdefault((int(game_id), profile_id and int(profile_id)), threading.RLock())

    def _unpack_first(self, game_id: int, profile_id: int) -> None:
        """A game that sits in a zip or 7z is unpacked before it takes a place:
        gigabytes of disc would keep somebody else's game out."""
        if not self.get_permissions(profile_id)["can_play"]:
            return  # the start itself says so
        if any(r.get("archive_member") for r in self.db.owned_files_for_set(game_id)):
            from core.games.organization import launch_files_by_disc

            launch_files_by_disc(self.db, game_id, cache_dir=self.saves.saves_dir.parent / "external_cache")

    def _live_session_for(self, game_id: int, profile_id: int) -> str | None:
        """this profile's session of this game with its host up, paused or
        not: a second emulator on the same battery save would leave whichever
        stopped last with the only copy"""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM game_sessions WHERE game_id = ? AND host_profile_id = ? "
                "AND state IN ('playing', 'paused') ORDER BY state = 'playing' DESC, started_at DESC",
                (game_id, profile_id),
            ).fetchall()
        for r in rows:
            host = self.get_host(r["id"])
            if host is None or host.has_stopped:
                continue  # its host just died
            return r["id"]
        return None

    def _start_answer(
        self, session_id: str, host: EmuHostHandle | None, *, resumed_from: str, toast: str | None
    ) -> dict[str, Any]:
        return {
            "session": self.get_session(session_id),
            "resumed_from": resumed_from,
            "toast": toast,
            "encode": host.encode_config() if host is not None else None,
            "ice_servers": self.settings.ice_servers(),
            "webrtc": {
                "signaling_mode": "p2p_connect_ssync",
                "playout_delay_hint_s": 0.0,
                "data_channel": {"label": "soulsync-input", "ordered": False, "maxRetransmits": 0},
            },
        }

    def _start_new_session(
        self,
        game_id: int,
        *,
        host_profile_id: int,
        client_kind: str,
        instant_resume: bool,
        screen: str | None = None,
    ) -> dict[str, Any]:
        kind = require_play_capable(client_kind)
        perms = self.get_permissions(host_profile_id)
        if not perms["can_play"]:
            raise SessionPermissionError("This profile does not have permission to start play sessions.")

        game = self.db.get_game(game_id)
        if game is None:
            raise ValueError(f"game {game_id} not found")
        system_code = str(game["system"])

        session_id = uuid.uuid4().hex
        staging_dir = self._take_place(session_id, system_code, int(host_profile_id))
        try:
            for again in (True, True, False):  # the third time goes without the state that took it down
                try:
                    return self._start_in_place(
                        session_id, game_id, system_code, staging_dir,
                        host_profile_id=host_profile_id, kind=kind, instant_resume=instant_resume, screen=screen,
                    )
                except _CrashedOnResume:
                    if not again:
                        raise
                    self._let_go(session_id)
        except BaseException:
            self._let_go(session_id)
            raise
        finally:
            with self._lock:
                self._starting.pop(session_id, None)

    def _let_go(self, session_id: str) -> None:
        """the host of a start that failed: it would run on with nobody knowing"""
        host = self.get_host(session_id)
        if host is not None:
            self._forget(session_id)
            host.stop()

    def _take_place(self, session_id: str, system_code: str, profile_id: int) -> Path:
        """one of the places for games at the same time, and the console's BIOS
        files made ready: the folder they're in. raises without either"""
        with self._place_lock:
            # Concurrency governance (§6).
            cap = self.settings.max_concurrent_sessions
            running = self.active_session_count()
            if running >= cap:
                raise ConcurrencyLimitError(
                    f"Maximum concurrent sessions reached ({running}/{cap}). End or park an active session first."
                )

            # BIOS verification gate (§9) — blocks launch if required BIOS missing/wrong.
            staging_dir = self.saves.saves_dir / "bios_staging" / system_code
            if system_code in {"ps3", "xbox", "xbox360"}:
                # each emulated disk has a single writer
                with self._lock:
                    busy = (profile_id, system_code) in self._starting.values()
                with self.db.connect() as conn:
                    busy = busy or conn.execute(
                        "SELECT 1 FROM game_sessions WHERE host_profile_id = ? AND system_code = ? "
                        "AND state IN ('playing', 'paused')",
                        (profile_id, system_code),
                    ).fetchone()
                if busy:
                    raise ConcurrencyLimitError("Exit the other game on this console before starting another.")
                staging_dir = self.saves.saves_dir / "systems" / f"profile_{profile_id}" / system_code
                staging_dir.mkdir(parents=True, exist_ok=True)
            stage_verified_bios(system_code, self.settings.bios_folder, staging_dir)
            with self._lock:
                self._starting[session_id] = (profile_id, system_code)
            return staging_dir

    def _start_in_place(
        self,
        session_id: str,
        game_id: int,
        system_code: str,
        staging_dir: Path,
        *,
        host_profile_id: int,
        kind: str,
        instant_resume: bool,
        screen: str | None,
    ) -> dict[str, Any]:
        # Core installation check (§12) — zero bundled cores, routes to Settings if missing.
        core_info = self.cores.resolve_core_for_game(game_id, system_code)
        spec = core_info["spec"]
        core_id = spec.core_id
        version_hash = str(core_info["version_hash"])

        launch_path, disc_count = self._resolve_launch_target(game_id, system_code)

        # Run-Ahead frame count (per-game override -> Tier 1 default if enabled & verified).
        override = core_info.get("override") or {}
        if override.get("run_ahead_frames") is not None:
            req_ra = int(override["run_ahead_frames"])
        elif spec.tier == "tier1" and self.settings.default_run_ahead_tier1:
            req_ra = spec.default_run_ahead_frames
        else:
            req_ra = 0

        if system_code in {"ps3", "xbox360"}:
            from core.games.addons import base_scanned, install

            try:
                base_scanned(self.db, system_code, game_id, Path(launch_path))
                install(self.db, self.saves.saves_dir, game_id, self.cores, self.settings, system_dir=staging_dir)
            except Exception:
                logger.exception("add-ons unavailable for game %s, continuing launch", game_id)

        sram_dir = self.saves.saves_dir / "sram" / f"profile_{int(host_profile_id)}"
        sram_dir.mkdir(parents=True, exist_ok=True)
        sram_file = (sram_dir / f"game_{int(game_id)}.srm").resolve()

        # probe only hosts that need a renderer decision
        import os

        from core.games import console_memory
        from core.games.core_options import declared_options, overrides_for, still_offered
        from core.games.emu_host import host_vulkan_cached

        trial = core_id == "lrps2" and os.getenv("SOULSYNC_LRPS2_VULKAN") == "1"
        vulkan = self._allow_native_host and (trial or system_code in {"ps3", "xbox", "xbox360"}) and host_vulkan_cached()
        if self._allow_native_host and core_id == "xenia_edge" and not vulkan:
            raise ValueError("Xbox 360 requires an updated Vulkan game host and a Vulkan 1.1 GPU driver.")

        stream_height = self.settings.stream_resolution
        options: dict[str, str] = {}
        if self._allow_native_host:
            options = console_memory.settings(core_id)
            try:
                declared = declared_options(core_info["installed_path"], system_dir=staging_dir)
                options = overrides_for(
                    core_id,
                    declared,
                    stream_height=stream_height,
                    enhanced=self.settings.enhanced_graphics,
                    intro=self.settings.console_intro,
                    vulkan=vulkan, lrps2_vulkan=trial,
                )
                # the admin's own settings win over ours
                options.update(still_offered(declared, core_info.get("settings") or {}))
            except Exception as exc:  # noqa: BLE001 - a game still starts on the core's own defaults
                logger.warning("game settings for %s not built: %s", core_id, exc)
        # the admin's number in the core's own setting is the one asked for
        if spec.own_run_ahead in options:
            chosen = options[spec.own_run_ahead]
            req_ra = int(chosen) if chosen.isdigit() else 0

        # each game has its own memory card, unless the admin set the core to
        # one for every game: that one is in the console's folder
        save_file = None
        if console_memory.apart(core_id, system_code, options):
            try:
                save_file = self.saves.ready_save(
                    host_profile_id, game_id, system=system_code, core_id=core_id, launch_path=launch_path,
                    system_dir=Path(staging_dir),
                )
            except OSError as exc:
                raise ValueError(
                    f"This game's save couldn't be made ready ({exc.strerror or exc}). "
                    "Check that the games saves folder can be written to and has room."
                ) from exc
        # looked at now: the game writes to it once it runs. on a unit all games
        # share, an older place would undo what another one saved there since
        saved_in = save_file or console_memory.in_every_state(core_id, Path(staging_dir))
        saved_since = saved_in is not None and self.saves.saved_since_left(host_profile_id, game_id, saved_in)

        roster = None
        if core_id == "xenia_edge" and self._allow_native_host:
            from core.games.xenia_profiles import for_launch

            try:
                roster = for_launch(self, staging_dir, game_id, host_profile_id)
            except Exception:
                logger.exception("Automatic Xbox sign-in unavailable, using original title settings")

        target_bitrate_kbps = self.settings.stream_bitrate_for(system_code)
        host = spawn_emu_host(
            session_id=session_id,
            system_code=system_code,
            core_id=core_id,
            core_path=core_info["installed_path"],
            rom_launch_path=launch_path,
            serialization_verified=core_info["serialization_verified"],
            requested_run_ahead=req_ra,
            system_dir=staging_dir,
            save_dir=save_file.parent if save_file else sram_dir,
            sram_path=sram_file,
            allow_native=self._allow_native_host,
            stream_height=stream_height,
            bitrate_kbps=target_bitrate_kbps,
            high_quality=self.settings.high_quality_stream,
            core_options=options,
            roster=roster,
            runs_ahead_itself=bool(spec.own_run_ahead),
        )
        host.save_file, host.saved_in = save_file, saved_in
        with self._lock:
            self._hosts[session_id] = host
        if host.unavailable_reason or host.has_stopped:
            # no game, no session. there was one: it counted as a running game,
            # Play joined it again and again, and leaving it put a stand-in
            # where the game's Instant Resume had been
            raise GameDidNotStartError(host.why_unavailable())

        # Instant Resume (§6 + §7): check core version tag before loading state!
        resume_toast: str | None = None
        resumed_from: str = "cold_boot"
        if core_id in {"xemu", "rpcs3", "xenia_edge"}:
            resume_toast = "Use in-game saves before exiting. This core has no Instant Resume."
        elif instant_resume:
            resumed_from, resume_toast = self._go_on(
                host, int(host_profile_id), int(game_id), core_id, version_hash, saved_since=saved_since)

        slots = {
            "1": {
                "profile_id": int(host_profile_id),
                "client_kind": kind,
                "local": True,
                "connected_at": _utc_now(),
                "screen": screen,
            }
        }
        init_bitrate_kbps = int(target_bitrate_kbps)

        self._not_on_the_way_out()  # told to stop while this started
        self._ensure_reaper()

        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO game_sessions "
                "(id, game_id, system_code, core_id, core_version_hash, host_profile_id, "
                "host_client_kind, state, handoff_state, handoff_epoch, driver_profile_id, "
                "active_disc_index, disc_count, run_ahead_active, cpu_cost_pct, gpu_encode_pct, "
                "bitrate_kbps, slots_json, viewers_json, telemetry_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'playing', ?, 1, ?, 0, ?, ?, ?, ?, ?, ?, '[]', ?)",
                (
                    session_id,
                    int(game_id),
                    system_code,
                    core_id,
                    version_hash,
                    int(host_profile_id),
                    kind,
                    HANDOFF_HOST_DRIVING,
                    int(host_profile_id),
                    disc_count,
                    host.effective_run_ahead,
                    0.0,  # both measured once it runs (host_stats)
                    0.0,
                    init_bitrate_kbps,
                    json.dumps(slots),
                    json.dumps({"rtt_ms": 0.0, "decode_ms": 4.0, "jitter_ms": 0.5, "packet_loss_pct": 0.0}),
                ),
            )
            conn.commit()

        return self._start_answer(session_id, host, resumed_from=resumed_from, toast=resume_toast)

    def _go_on(
        self, host: EmuHostHandle, profile_id: int, game_id: int, core_id: str, version_hash: str, *, saved_since: bool
    ) -> tuple[str, str | None]:
        """back to where the player left off: what the game goes on from, and
        what to tell them about it"""
        def own_save() -> str:
            return "sram" if self.saves.read_sram(profile_id, game_id) is not None else "cold_boot"

        game = (profile_id, game_id)
        if self._resume_crashes.get(game, 0) > 1:
            del self._resume_crashes[game]  # it would never open again
            self.saves.set_resume_aside(profile_id, game_id, "Where it crashed")
            return own_save(), CRASHED_ON_RESUME_TOAST
        if saved_since:
            self.saves.set_resume_aside(profile_id, game_id, "Older than your in-game save")
            return "sram", NEWER_SAVE_TOAST
        res = self.saves.latest_instant_resume(
            profile_id,
            game_id,
            current_core_id=core_id,
            current_core_version_hash=version_hash,
        )
        if res.get("loaded") and res.get("payload"):
            if host.load_state_bytes(res["payload"]):
                host.resumed_at = time.monotonic()
                return "instant_resume", None
            if host.has_stopped:
                self._resume_crashes[game] = self._resume_crashes.get(game, 0) + 1
                raise _CrashedOnResume(host.why_unavailable())
            # the core refused the state: say so, and the game starts from
            # its in-game save instead of pretending it resumed
            logger.warning("game %s: the core refused the Instant Resume state, starting fresh", game_id)
            return own_save(), "Couldn't resume where you left off, so the game started fresh."
        if res.get("skipped_version_mismatch"):
            return "sram_after_core_update", res.get("toast")
        return own_save(), res.get("toast")  # its file is gone

    def get_host(self, session_id: str) -> EmuHostHandle | None:
        with self._lock:
            return self._hosts.get(session_id)

    def webrtc_config(self, session_id: str, *, client_is_lan: bool = False) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        host = self.get_host(session_id)
        ended = sess["state"] == "ended"
        live = not ended and host is not None and host.is_native
        why = None
        if not live:
            why = sess["stopped"] or (
                "This game has ended." if ended else host.why_unavailable() if host is not None else None)
        return {
            "session_id": session_id,
            "native_host": live,
            # why not, in words and as a code the play page titles (#black
            # screen with "binary not present" while the host was there)
            **({"unavailable_reason": why, "reason": reason_code(why)} if why else {}),
            "ice_servers": self.settings.ice_servers(client_is_lan=client_is_lan),
            "encode": host.encode_config() if host else None,
            "webrtc": {
                "signaling_mode": "p2p_connect_ssync",
                "playout_delay_hint_s": 0.0,
                "data_channel": {"label": "soulsync-input", "ordered": False, "maxRetransmits": 0},
            },
        }

    # A profile can be signed in on several devices (every kid on "Kids"), so a
    # player is a profile on a screen: the paired device or browser asking, as
    # api/games/sessions.py names it. None when it can't be told apart.
    @staticmethod
    def _seat_of(sess: dict, profile_id: int, screen: str | None) -> int | None:
        """the co-op seat this screen was given"""
        for key, player in sess["slots"].items():
            if (screen and int(key) > 1 and not player.get("local")
                    and player.get("profile_id") == profile_id and player.get("screen") == screen):
                return int(key)
        return None

    def _peer_slot(self, sess: dict, profile_id: int, screen: str | None = None) -> int:
        """whose connection this is: 0 the host's own, else the seat it was given"""
        seat = self._seat_of(sess, profile_id, screen)
        if seat:
            return seat
        if profile_id == sess["driver_profile_id"] != sess["host_profile_id"]:
            return 1
        if screen and (profile_id, screen) in self._left_seats.get(sess["id"], ()):
            # on the host's own profile it would take over the host's picture
            raise SessionPermissionError("You're not in this game any more. Join it again to play on.")
        if profile_id == sess["host_profile_id"]:
            return 0
        for key, player in sess["slots"].items():
            if (int(key) > 1 and not player.get("local") and player.get("profile_id") == profile_id
                    and not (screen and player.get("screen"))):
                return int(key)
        raise ValueError("No controller is assigned to this profile.")

    @_controller_change
    def _hosted_from(self, session_id: str, screen: str | None) -> None:
        """the game is on this screen now: it started it, or took it over from
        another device on the same profile"""
        if not screen:
            return
        sess = self.get_session(session_id)
        first = (sess or {}).get("slots", {}).get("1")
        if not first or first.get("screen") == screen:
            return
        seat = self._seat_of(sess, int(sess["host_profile_id"]), screen)
        if seat:
            self.leave_coop_slot(session_id, slot=seat, actor_profile_id=int(sess["host_profile_id"]))
            sess = self.get_session(session_id) or sess
        self._left_seats.get(session_id, {}).pop((int(sess["host_profile_id"]), screen), None)
        slots = {**sess["slots"], "1": {**first, "screen": screen}}
        with self.db.connect() as conn:
            conn.execute("UPDATE game_sessions SET slots_json = ? WHERE id = ?", (json.dumps(slots), session_id))
            conn.commit()

    def negotiate_webrtc_offer(
        self, session_id: str, *, sdp: str, sdp_type: str = "offer", audio_sync: bool = True,
        native_sync: bool = False, profile_id: int | None = None, client_address: str = "",
        host_header: str = "", client_ip: str = "", via_cloudflare: bool = False,
        pixel_scale: bool = False, screen: str | None = None,
    ) -> dict[str, Any]:
        """the host's answer, made reachable across Docker, Tailscale, and WAN NAT (#2852):
        ``client_address`` / ``host_header`` tell us how the device reached SoulSync."""
        from core.games.stream_network import is_lan_client

        lan = is_lan_client(client_ip, via_cloudflare=via_cloudflare) if (client_ip or via_cloudflare) else False
        wan = bool(via_cloudflare or (client_ip and not lan))
        res = self._negotiate_webrtc_offer(
            session_id, sdp=sdp, sdp_type=sdp_type, audio_sync=audio_sync,
            native_sync=native_sync, profile_id=profile_id, ports=self.settings.stream_udp_ports,
            client_is_lan=lan, wan=wan, pixel_scale=pixel_scale, screen=screen,
        )
        return self.reachable_answer(
            res, client_address, host_header=host_header, client_ip=client_ip, via_cloudflare=via_cloudflare,
        )

    def reachable_answer(
        self,
        res: Any,
        client_address: str = "",
        *,
        host_header: str = "",
        client_ip: str = "",
        via_cloudflare: bool = False,
    ) -> Any:
        """a host's WebRTC answer with the published-port copies of its candidates,
        and the network hint when a device can't reach it (#2852; play and watch)"""
        if not isinstance(res, dict) or not res.get("ok") or not res.get("sdp"):
            return res
        from core.games.stream_network import (
            CLOUDFLARE_GAME_HINT,
            advertise,
            resolve_advertise_address,
            unreachable_hint,
        )

        ports = self.settings.stream_udp_ports
        address = resolve_advertise_address(
            self.settings.stream_advertise_address,
            host_header or client_address,
            client_ip=client_ip,
            via_cloudflare=via_cloudflare,
        )
        res = dict(res)
        res["sdp"] = advertise(str(res["sdp"]), address, ports)
        if via_cloudflare and not self.settings.turn_urls and not ports:
            res["network_hint"] = CLOUDFLARE_GAME_HINT
        else:
            hint = unreachable_hint(str(res["sdp"]), client_address or address, ports)
            if hint:
                res["network_hint"] = hint
        return res

    def _negotiate_webrtc_offer(
        self, session_id: str, *, sdp: str, sdp_type: str, audio_sync: bool,
        native_sync: bool, profile_id: int | None, ports: tuple[int, int] | None,
        client_is_lan: bool = False, wan: bool = False, pixel_scale: bool = False,
        screen: str | None = None,
    ) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        host = self.get_host(session_id)
        if host is None:
            raise ValueError("session is not running")
        ice = self.settings.ice_servers(client_is_lan=client_is_lan)
        slot = self._peer_slot(sess, profile_id, screen) if profile_id is not None else 0
        if not slot and profile_id == sess["host_profile_id"]:
            self._hosted_from(session_id, screen)
        if slot:
            if not host.player_rtc:
                raise ValueError("Update the game host to support remote controllers.")
            return host.send_rpc("webrtc_offer", peer_slot=slot, peer_profile=profile_id,
                                 sdp=sdp, type=sdp_type, ice_servers=ice,
                                 audio_sync=audio_sync, native_sync=native_sync and audio_sync,
                                 **({"port_range": list(ports)} if ports else {}),
                                 **({"wan": True} if wan else {}),
                                 **({"pixel_scale": True} if pixel_scale else {}))
        return host.negotiate_webrtc_offer(
            sdp, sdp_type, ice_servers=ice, audio_sync=audio_sync,
            native_sync=native_sync, port_range=ports,
            **({"wan": True} if wan else {}),
            **({"pixel_scale": True} if pixel_scale else {}),
        )

    def add_webrtc_ice(
        self, session_id: str, *, candidate: str, mid: str = "", profile_id: int | None = None,
        screen: str | None = None,
    ) -> dict[str, Any]:
        host = self.get_host(session_id)
        if host is None:
            raise ValueError("session is not running")
        if profile_id is not None:
            sess = self.get_session(session_id)
            if not sess:
                raise ValueError("session not found")
            slot = self._peer_slot(sess, profile_id, screen)
            if slot:
                if not host.player_rtc:
                    raise ValueError("Update the game host to support remote controllers.")
                return host.send_rpc("webrtc_ice", peer_slot=slot, peer_profile=profile_id,
                                     candidate=candidate, mid=mid)
        return host.add_webrtc_ice(candidate, mid)

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT s.*, g.name AS game_name, sys.name AS system_name "
                "FROM game_sessions s "
                "JOIN games g ON g.id = s.game_id "
                "JOIN game_systems sys ON sys.id = g.system_id "
                "WHERE s.id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return self._format_session(dict(row))

    def list_sessions(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        sql = (
            "SELECT s.*, g.name AS game_name, sys.name AS system_name "
            "FROM game_sessions s "
            "JOIN games g ON g.id = s.game_id "
            "JOIN game_systems sys ON sys.id = g.system_id "
        )
        if active_only:
            self._end_orphans()
            sql += "WHERE s.state IN ('playing', 'paused') "
        sql += "ORDER BY s.started_at DESC"
        with self.db.connect() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._format_session(dict(r)) for r in rows]

    def _format_session(self, row: dict[str, Any]) -> dict[str, Any]:
        host = self.get_host(row["id"])
        slots = json.loads(row.pop("slots_json") or "{}")
        viewers = json.loads(row.pop("viewers_json") or "[]")
        telemetry = json.loads(row.pop("telemetry_json") or "{}")
        max_slots = self.max_coop_slots(int(row["game_id"]))
        boxart = self.db.art_for(int(row["game_id"]), "boxart")
        from core.games.settings import SYSTEMS_3D

        return {
            **row,
            "is_2d": str(row.get("system_code") or "").strip().lower() not in SYSTEMS_3D,
            "slots": slots,
            "viewers": viewers,
            "viewer_count": len(viewers),
            "telemetry": telemetry,
            "max_players": max_slots,
            "coop_available": max_slots >= 2,
            "encode": host.encode_config() if host else None,
            "hls_url": f"/api/games/sessions/{row['id']}/hls/index.m3u8",
            "insurance_checkpoints": self.saves.list_insurance(row["id"]),
            "boxart_path": boxart["local_path"] if boxart else None,
            # why it stopped by itself. None while it runs, and however else it ended
            "stopped": host.why_unavailable() if host and host.has_stopped else row["stopped"],
        }

    def resume_session(self, session_id: str) -> dict[str, Any]:
        """a paused game goes on from where it stopped"""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        host = self.get_host(session_id)
        if host is None or host.has_stopped or sess["state"] not in ("playing", "paused"):
            raise SessionNotRunningError("This game isn't running any more. Start it again to go on.")
        if not host.resume():
            raise SessionNotRunningError("The game host isn't answering.")
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_sessions SET state = 'playing', last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                (session_id,),
            )
            conn.commit()
        return self.get_session(session_id) or {}

    def _keep_place(self, sess: dict[str, Any], host: EmuHostHandle, label: str) -> int | None:
        """the game's Instant Resume state, its id. a host that couldn't save
        (hung, or the core refused) keeps the last real one instead of an empty
        one: None"""
        payload = host.capture_state_bytes()
        if not payload:
            return None
        profile_id, game_id = int(sess["host_profile_id"]), int(sess["game_id"])
        state = self.saves.save_state(
            profile_id=profile_id,
            game_id=game_id,
            core_id=sess["core_id"],
            core_version_hash=sess["core_version_hash"],
            payload=payload,
            kind="instant_resume",
            slot=0,
            session_id=sess["id"],
            label=label,
        )
        self._resume_crashes.pop((profile_id, game_id), None)
        return int(state["id"])

    def _stop_game(
        self, sess: dict[str, Any], host: EmuHostHandle, label: str, *, why: str | None = None
    ) -> int | None:
        """the game stops, its place and its save kept first: that place's id.
        ``why`` is said before the picture goes: its player's screen asks at once"""
        host.pause()
        place = self._keep_place(sess, host, label)
        if why:
            self._mark_ended(sess["id"], why)
        host.stop()
        self._note_sram(sess["id"], place)
        self._forget(sess["id"])
        return place

    def pause_or_park(self, session_id: str, *, park: bool = False, left_early: bool = False) -> dict[str, Any]:
        """left_early: whoever pressed Play was gone before the game was up. it
        stays for somebody who came to it meanwhile"""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        with self._game_lock(sess["game_id"], sess["host_profile_id"]):
            sess = self.get_session(session_id) or sess
            if sess["state"] not in ("playing", "paused"):
                return sess  # it was ended or put away while this waited: it stays that way
            if left_early and session_id in self._joined:
                return sess
            host = self.get_host(session_id)
            if host is not None:
                # stopped first: a big console's state takes seconds to write, and
                # the game used to run on under it
                host.pause()
                # Snapshot Instant Resume state on pause/park (§6).
                place = self._keep_place(sess, host, "Instant Resume")
                if park and place is None:
                    return self.end_session(session_id)
                host.save_sram()
                if park:
                    host.stop()
                self._note_sram(session_id, place)
                if park:
                    self._forget(session_id)

            new_state = "parked" if park else "paused"
            new_handoff = HANDOFF_PARKED if park else sess["handoff_state"]
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE game_sessions SET state = ?, handoff_state = ?, last_activity_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (new_state, new_handoff, session_id),
                )
                conn.commit()
        return self.get_session(session_id) or {}

    def end_session(self, session_id: str) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        with self._game_lock(sess["game_id"], sess["host_profile_id"]):
            host = self.get_host(session_id)
            place = self._stop_game(sess, host, "Session End Resume") if host is not None else None
            self._mark_ended(session_id)
        result = self.get_session(session_id) or {}
        if host is not None and place is None:
            result["toast"] = "Exited without a resume state. Use the game's own save feature before exiting."
        return result

    def swap_disc(self, session_id: str, disc_index: int) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if disc_index < 0 or disc_index >= int(sess["disc_count"]):
            raise ValueError(f"disc_index {disc_index} out of range (0..{int(sess['disc_count']) - 1})")
        host = self.get_host(session_id)
        if host is not None and not host.swap_disc(disc_index):
            raise ValueError(f"The game didn't take disc {disc_index + 1}. The disc before it is still in.")
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_sessions SET active_disc_index = ?, last_activity_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (int(disc_index), session_id),
            )
            conn.commit()
        return self.get_session(session_id) or {}

    # ── Handoff State Machine (§8, all 5 mandatory invariants) ──────────
    @_controller_change
    def _transition_handoff(
        self,
        session_id: str,
        *,
        new_handoff_state: str,
        new_driver_profile_id: int | None = None,
        preflight_profile_id: int | None = None,
        bump_epoch: bool = False,
        new_session_state: str | None = None,
    ) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        epoch = int(sess["handoff_epoch"]) + (1 if bump_epoch else 0)
        driver = int(new_driver_profile_id) if new_driver_profile_id is not None else int(sess["driver_profile_id"])
        if bump_epoch:
            host = self.get_host(session_id)
            if host is not None:
                guest = driver if new_handoff_state == HANDOFF_GUEST_DRIVING else 0
                host.transition_driver(epoch, guest=guest)
                if guest:
                    self._monitor_players(session_id, host)
        with self.db.connect() as conn:
            if new_session_state is not None:
                conn.execute(
                    "UPDATE game_sessions SET handoff_state = ?, handoff_epoch = ?, "
                    "driver_profile_id = ?, preflight_profile_id = ?, state = ?, "
                    "last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new_handoff_state, epoch, driver, preflight_profile_id, new_session_state, session_id),
                )
            else:
                conn.execute(
                    "UPDATE game_sessions SET handoff_state = ?, handoff_epoch = ?, "
                    "driver_profile_id = ?, preflight_profile_id = ?, "
                    "last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new_handoff_state, epoch, driver, preflight_profile_id, session_id),
                )
            conn.commit()
        return self.get_session(session_id) or {}

    @_controller_change
    def open_help(self, session_id: str, *, requester_profile_id: int) -> dict[str, Any]:
        """HOST_DRIVING -> HELP_OPEN (host Ask for help or permitted watcher Request control)."""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if int(requester_profile_id) != int(sess["host_profile_id"]):
            perms = self.get_permissions(requester_profile_id)
            if not perms["can_request_control"]:
                raise SessionPermissionError("This profile is not permitted to request control.")
        if sess["handoff_state"] != HANDOFF_HOST_DRIVING:
            raise ValueError(f"cannot open help from state {sess['handoff_state']}")
        updated = self._transition_handoff(
            session_id,
            new_handoff_state=HANDOFF_HELP_OPEN,
            new_driver_profile_id=int(sess["host_profile_id"]),
            preflight_profile_id=None,
            bump_epoch=False,
        )
        self.post_chat(session_id, requester_profile_id, "Help requested", kind="quick_action")
        return updated

    @_controller_change
    def begin_preflight(
        self, session_id: str, *, guest_profile_id: int, client_kind: str = "desktop"
    ) -> dict[str, Any]:
        """HELP_OPEN -> PREFLIGHT_LOCKED (first acceptor wins)."""
        require_play_capable(client_kind)
        perms = self.get_permissions(guest_profile_id)
        if not perms["can_request_control"]:
            raise SessionPermissionError("This profile is not permitted to take control.")
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if int(guest_profile_id) == int(sess["host_profile_id"]):
            raise ValueError("It's your own profile's game. Press Play on it to play it here, or join co-op.")
        if any(p.get("profile_id") == guest_profile_id for p in sess["slots"].values()):
            raise ValueError("Leave your co-op slot before taking control.")
        host = self.get_host(session_id)
        if host and host.is_native and not host.player_rtc:
            raise ValueError("Update the game host to support remote controllers.")
        if sess["handoff_state"] != HANDOFF_HELP_OPEN:
            raise ValueError(f"handoff is not open for preflight (state={sess['handoff_state']})")
        return self._transition_handoff(
            session_id,
            new_handoff_state=HANDOFF_PREFLIGHT_LOCKED,
            preflight_profile_id=int(guest_profile_id),
            bump_epoch=False,
        )

    @_controller_change
    def complete_preflight(
        self,
        session_id: str,
        *,
        guest_profile_id: int,
        controller_confirmed: bool,
        rtt_ms: float,
    ) -> dict[str, Any]:
        """PREFLIGHT_LOCKED -> GUEST_DRIVING (or back to HOST_DRIVING on failure)."""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if sess["handoff_state"] != HANDOFF_PREFLIGHT_LOCKED:
            raise ValueError(f"session is not in PREFLIGHT_LOCKED (state={sess['handoff_state']})")
        if int(sess.get("preflight_profile_id") or 0) != int(guest_profile_id):
            raise ValueError("another guest holds the preflight lock")

        latency = grade_latency(rtt_ms)
        if not controller_confirmed or not latency["playable"]:
            reason = (
                "Controller confirmation ('press A') was not completed"
                if not controller_confirmed
                else latency["reason"]
            )
            reverted = self._transition_handoff(
                session_id,
                new_handoff_state=HANDOFF_HOST_DRIVING,
                new_driver_profile_id=int(sess["host_profile_id"]),
                preflight_profile_id=None,
                bump_epoch=False,
            )
            return {"accepted": False, "reason": reason, "latency": latency, "session": reverted}

        # §8 Invariants #4 & #5: RAM-buffered insurance snapshot into 3-slot ring buffer.
        # a core that keeps no states hands over without one
        host = self.get_host(session_id)
        snapshot_bytes = host.capture_state_bytes() if host else b""
        if snapshot_bytes:
            self.saves.snapshot_insurance_ram(
                session_id=session_id,
                profile_id=int(sess["host_profile_id"]),
                game_id=int(sess["game_id"]),
                core_id=sess["core_id"],
                core_version_hash=sess["core_version_hash"],
                payload=snapshot_bytes,
                label="Before the handoff",
                async_flush=True,
            )

        # §8 Invariants #1 & #3: increment handoff_epoch + inject zero-input frame.
        updated = self._transition_handoff(
            session_id,
            new_handoff_state=HANDOFF_GUEST_DRIVING,
            new_driver_profile_id=int(guest_profile_id),
            preflight_profile_id=None,
            bump_epoch=True,
        )
        self.post_chat(
            session_id,
            guest_profile_id,
            "has the controller now",  # after their name, like everything they say
            kind="system",
        )
        return {"accepted": True, "latency": latency, "session": updated}

    def process_input_packet(
        self,
        session_id: str,
        *,
        profile_id: int,
        slot: int = 1,
        buttons_mask: int = 0,
        axes: tuple[int, int, int, int] = (0, 0, 0, 0),
        axis_held_ms: int = 0,
        seq: int = 1,
        epoch: int = 1,
    ) -> dict[str, Any]:
        """Process one controller-state snapshot with reclaim + epoch fencing (§8)."""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")

        # Instant Host Reclaim while guest is driving (§8 Invariant #2).
        if (
            slot == 1
            and sess["handoff_state"] == HANDOFF_GUEST_DRIVING
            and int(profile_id) == int(sess["host_profile_id"])
        ):
            if evaluate_host_reclaim(buttons_mask, axes, axis_held_ms):
                reclaimed = self._transition_handoff(
                    session_id,
                    new_handoff_state=HANDOFF_HOST_DRIVING,
                    new_driver_profile_id=int(sess["host_profile_id"]),
                    bump_epoch=True,
                )
                return {"accepted": True, "reclaimed": True, "session": reclaimed}
            return {"accepted": False, "reclaimed": False, "reason": "below_reclaim_threshold"}

        # Slot 1 driver check.
        if slot == 1 and int(profile_id) != int(sess["driver_profile_id"]):
            return {"accepted": False, "reason": "not_current_driver"}
        if slot != 1 and (sess["slots"].get(str(slot)) or {}).get("profile_id") != profile_id:
            return {"accepted": False, "reason": "not_slot_owner"}

        host = self.get_host(session_id)
        if host is None:
            return {"accepted": False, "reason": "no_active_host"}
        return host.apply_input(
            slot=slot, buttons_mask=buttons_mask, axes=axes, seq=seq, epoch=epoch
        )

    def check_guest_idle(
        self, session_id: str, *, idle_seconds: float, host_present: bool = True
    ) -> dict[str, Any]:
        """Enforce §8 step 5: warn at 45s, auto-return at 60s (or park if host gone)."""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if sess["handoff_state"] != HANDOFF_GUEST_DRIVING:
            return {"action": "none", "session": sess}
        if idle_seconds >= IDLE_RETURN_SECONDS:
            if host_present:
                updated = self._transition_handoff(
                    session_id,
                    new_handoff_state=HANDOFF_HOST_DRIVING,
                    new_driver_profile_id=int(sess["host_profile_id"]),
                    bump_epoch=True,
                )
                return {"action": "returned_to_host", "session": updated}
            parked = self.pause_or_park(session_id, park=True)
            return {"action": "parked", "session": parked}
        if idle_seconds >= IDLE_WARNING_SECONDS:
            remaining = max(1, int(IDLE_RETURN_SECONDS - idle_seconds))
            return {
                "action": "warning",
                "message": f"returning in {remaining} s — move to stay",
                "session": sess,
            }
        return {"action": "none", "session": sess}

    @_controller_change
    def guest_disconnect(self, session_id: str, *, guest_profile_id: int) -> dict[str, Any]:
        """Guest disconnect returns control to host immediately with epoch bump + zero frame."""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if sess["handoff_state"] == HANDOFF_GUEST_DRIVING and int(sess["driver_profile_id"]) == int(guest_profile_id):
            return self._transition_handoff(
                session_id,
                new_handoff_state=HANDOFF_HOST_DRIVING,
                new_driver_profile_id=int(sess["host_profile_id"]),
                bump_epoch=True,
            )
        return sess

    def restore_insurance(self, session_id: str, *, host_profile_id: int, index: int = 0) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if int(host_profile_id) != int(sess["host_profile_id"]):
            raise SessionPermissionError("Only the session host can restore an insurance checkpoint.")
        res = self.saves.restore_insurance(
            session_id,
            index=index,
            current_core_id=sess["core_id"],
            current_core_version_hash=sess["core_version_hash"],
        )
        return self.load_into_host(session_id, res)

    def load_into_host(self, session_id: str, res: dict[str, Any]) -> dict[str, Any]:
        """a checked state (saves.load_state_checked) into the running game;
        the answer says loaded only when the core took it"""
        if res.get("loaded"):
            host = self.get_host(session_id)
            if host is None or host.has_stopped:
                res = {"loaded": False, "error": "This game isn't running."}
            elif not host.load_state_bytes(res.get("payload") or b""):
                res = {"loaded": False, "error": "The game couldn't load this state, and went on as it was."}
        return {k: v for k, v in res.items() if k not in ("payload", "state")}

    # ── Co-op Slots P2–P4 (§8) ──────────────────────────────────────────
    def _monitor_players(self, sid: str, host: EmuHostHandle) -> None:
        """Release abandoned remote seats, allowing time for negotiation and brief outages."""
        if not host.is_native or not host.player_rtc or sid in self._monitoring_players:
            return
        self._monitoring_players.add(sid)

        def monitor():
            deadlines = {}
            try:
                while self.get_host(sid) is host and host.is_native:
                    time.sleep(0.5)
                    status = host.send_rpc("player_status")
                    if not status.get("ok"):
                        continue
                    with self._controller_lock:
                        if self.get_host(sid) is not host:
                            break
                        sess = self.get_session(sid)
                        if not sess:
                            break
                        if status["epoch"] != sess["handoff_epoch"]:
                            continue
                        seats = {int(k): (v["profile_id"], v.get("connected_at"))
                                 for k, v in sess["slots"].items() if int(k) > 1 and not v.get("local")}
                        if sess["handoff_state"] == HANDOFF_GUEST_DRIVING:
                            seats[1] = (sess["driver_profile_id"], sess["handoff_epoch"])
                        if not seats:
                            self._monitoring_players.discard(sid)
                            return
                        now = time.monotonic()
                        deadlines = {k: t for k, t in deadlines.items() if seats.get(k[0]) == k[1:]}
                        for slot, (pid, since) in seats.items():
                            key = (slot, pid, since)
                            if slot in status["connected"]:
                                deadlines[key] = now + 3
                            if slot == 1 and status["reclaim"]:
                                self.guest_disconnect(sid, guest_profile_id=pid)
                            elif now > deadlines.setdefault(key, now + 25):
                                if slot == 1:
                                    self.guest_disconnect(sid, guest_profile_id=pid)
                                else:
                                    self.leave_coop_slot(sid, slot=slot, actor_profile_id=pid, lost=True)
            except Exception:
                logger.exception("Remote controller monitor failed for %s", sid[:8])
            with self._controller_lock:
                self._monitoring_players.discard(sid)

        threading.Thread(target=monitor, name=f"game-players-{sid[:8]}", daemon=True).start()

    @_controller_change
    def join_coop_slot(
        self,
        session_id: str,
        *,
        profile_id: int,
        slot: int | None = None,
        client_kind: str = "desktop",
        local: bool = False,
        screen: str | None = None,
    ) -> dict[str, Any]:
        """A seat for another player. Several devices on one profile are each a
        player of their own; one asking again gets the seat it has."""
        kind = require_play_capable(client_kind)
        if not local:
            perms = self.get_permissions(profile_id)
            if not perms["can_join_coop"]:
                raise SessionPermissionError("This profile does not have permission to join co-op slots.")
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        max_players = self.max_coop_slots(int(sess["game_id"]))
        if max_players < 2:
            raise ValueError("This game is single-player only (Watch / Handoff only; no co-op slots).")

        slots = dict(sess["slots"])
        first = (slots.get("1") or {}).get("screen")
        if local and (profile_id != sess["host_profile_id"] or (screen and first and screen != first)):
            raise SessionPermissionError("Only the host can add a local controller.")
        # the same profile somewhere else: on the host's device, or in a seat
        same = [v for n, v in slots.items() if v["profile_id"] == profile_id and (n == "1" or not v.get("local"))]
        if not local and (same or profile_id == sess["driver_profile_id"]):
            if screen and first == screen and profile_id == sess["host_profile_id"]:
                raise ValueError("You're already playing this game on this device.")
            if not screen or not same or not all(v.get("screen") for v in same):
                raise ValueError("This profile already has a controller.")
        host = self.get_host(session_id)
        if not local and host and host.is_native and not host.player_rtc:
            raise ValueError("Update the game host to support remote controllers.")
        roster = host.roster if host else None
        chosen = None if local else self._seat_of(sess, profile_id, screen)
        if chosen:
            slots.pop(str(chosen))
        else:
            chosen = roster.choose(0 if local else profile_id, slots, slot, max_players) if roster else slot
        if chosen is None:
            for candidate in range(2, max_players + 1):
                if str(candidate) not in slots:
                    chosen = candidate
                    break
        if chosen is None or chosen < 2 or chosen > max_players:
            raise ValueError(f"No free co-op slot available (max {max_players} players).")
        if str(chosen) in slots:
            raise ValueError(f"Controller slot P{chosen} is already occupied.")

        slots[str(chosen)] = {
            "profile_id": int(profile_id),
            "client_kind": kind,
            "local": bool(local),
            "connected_at": _utc_now(),
            "screen": screen,
        }
        self._left_seats.get(session_id, {}).pop((profile_id, screen), None)
        ra_active = 0
        if host is not None:
            host.bind_slot(chosen, profile=0 if local else profile_id)
            if not local:
                self._monitor_players(session_id, host)
            # §6 Multi-slot rule: Run-Ahead auto-disabled when >1 slot is bound.
            ra_active = host.effective_run_ahead

        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_sessions SET slots_json = ?, run_ahead_active = ?, "
                "last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(slots), ra_active, session_id),
            )
            conn.commit()
        if roster and not local and not same:
            roster.remember(profile_id)
        return {"slot": chosen, "session": self.get_session(session_id)}

    def seat_back(self, session_id: str, *, profile_id: int, screen: str | None = None) -> None:
        """A co-op player whose connection went away (the TV slept, the wifi
        dropped, Home was pressed) sits where it sat, unless someone else does."""
        kept = self._left_seats.get(session_id, {}).get((profile_id, screen))
        if not kept:
            return
        sess = self.get_session(session_id)
        if sess is None or str(kept["slot"]) in sess["slots"]:
            return
        try:
            self.join_coop_slot(session_id, profile_id=profile_id, screen=screen, **kept)
            logger.info("game session %s: player %s is back", session_id[:8], kept["slot"])
        except (ValueError, ClientCapabilityError, SessionPermissionError) as exc:
            logger.info("game session %s: no seat to come back to: %s", session_id[:8], exc)

    @_controller_change
    def leave_coop_slot(
        self, session_id: str, *, slot: int, actor_profile_id: int, screen: str | None = None, lost: bool = False
    ) -> dict[str, Any]:
        """lost: its connection went away, so it may come back (seat_back)"""
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        if slot == 1:
            raise ValueError("Cannot unbind host slot P1 — end the session instead.")
        slots = dict(sess["slots"])
        occupant = slots.get(str(slot))
        if occupant is None:
            return sess
        if int(actor_profile_id) not in (int(sess["host_profile_id"]), int(occupant["profile_id"])):
            raise SessionPermissionError("Only the host or the slot occupant can leave this slot.")
        theirs = occupant.get("screen")
        if screen and screen != theirs and (int(actor_profile_id), screen) in self._left_seats.get(session_id, ()):
            # it's leaving a seat it lost: whoever has it now stays
            raise SessionPermissionError("Only the host or the slot occupant can leave this slot.")
        slots.pop(str(slot), None)
        if not occupant.get("local"):
            self._left_seats.setdefault(session_id, {})[(int(occupant["profile_id"]), theirs)] = (
                {"slot": int(slot), "client_kind": occupant["client_kind"]} if lost else None)
        host = self.get_host(session_id)
        ra_active = 0
        if host is not None:
            host.unbind_slot(slot)
            ra_active = host.effective_run_ahead
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_sessions SET slots_json = ?, run_ahead_active = ?, "
                "last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(slots), ra_active, session_id),
            )
            conn.commit()
        return self.get_session(session_id) or {}

    # ── Spectating (Watching Now + LL-HLS) & Chat (§8, §10) ─────────────
    def join_watcher(
        self, session_id: str, *, profile_id: int, client_kind: str = "desktop",
        prefer_rtc: bool = False, client_is_lan: bool = False, screen: str | None = None,
    ) -> dict[str, Any]:
        perms = self.get_permissions(profile_id)
        if not perms["can_watch"]:
            raise SessionPermissionError("This profile does not have permission to watch sessions.")
        kind = normalize_client_kind(client_kind)
        host = self.get_host(session_id)
        rtc = bool(prefer_rtc and host and host.watch_rtc)
        updated = self._update_watcher(session_id, profile_id, {
            "profile_id": int(profile_id), "client_kind": kind, "joined_at": _utc_now(),
            "transport": "webrtc" if rtc else "hls",
        }, screen)
        return {
            "session": updated,
            "watch_ice": self.settings.ice_servers(client_is_lan=client_is_lan) if rtc else None,
            "hls_url": f"/api/games/sessions/{session_id}/hls/index.m3u8",
            "can_request_control": perms["can_request_control"] and kind != "roku",
            "can_join_coop": perms["can_join_coop"] and bool(updated and updated["coop_available"]) and kind != "roku",
        }

    def leave_watcher(self, session_id: str, *, profile_id: int, screen: str | None = None) -> dict[str, Any]:
        return self._update_watcher(session_id, profile_id, None, screen)

    def watcher_seen(
        self, session_id: str, profile_id: int, *, hls: bool = False, screen: str | None = None
    ) -> None:
        """a viewer asked for the picture: they're still there. one who was
        dropped while their TV slept, or whose profile left on another screen,
        is counted again (hls: the stream only runs while someone counts)"""
        key = (session_id, int(profile_id), screen)
        now = time.monotonic()
        with self._watch_lock:
            at, there = self._watch_seen.get(key, (0.0, False))
            if there or not hls:
                self._watch_seen[key] = (now, there)
                return
        if at and now - at < WATCH_LEFT_SECONDS:
            return
        try:
            self._update_watcher(session_id, profile_id, {
                "profile_id": int(profile_id), "client_kind": "tv", "joined_at": _utc_now(), "transport": "hls",
            }, screen)
        except ValueError:
            logger.debug("viewer of a session that's gone: %s", session_id[:8])

    def _drop_gone_watchers(self, session_id: str) -> None:
        now = time.monotonic()
        with self._watch_lock:
            gone = [who for (sid, *who), (at, there) in self._watch_seen.items()
                    if sid == session_id and there and now - at > WATCH_GONE_SECONDS]
        for pid, screen in gone:
            logger.info("game session %s: viewer %s hasn't asked for the picture in a while, dropped",
                        session_id[:8], pid)
            self._update_watcher(session_id, pid, None, screen)

    def _update_watcher(
        self, session_id: str, profile_id: int, entry: dict | None, screen: str | None = None
    ) -> dict:
        # Keep concurrent joins from losing a viewer or disabling another viewer's muxer.
        with self._watch_lock:
            with self.db.connect() as conn:
                row = conn.execute("SELECT viewers_json FROM game_sessions WHERE id = ?", (session_id,)).fetchone()
                if row is None:
                    raise ValueError("session not found")
                viewers = [v for v in json.loads(row["viewers_json"] or "[]")
                           if (int(v["profile_id"]), v.get("screen")) != (int(profile_id), screen)]
                if entry is not None:
                    viewers.append({**entry, "screen": screen})
                conn.execute("UPDATE game_sessions SET viewers_json = ? WHERE id = ?",
                             (json.dumps(viewers), session_id))
                conn.commit()
            now = time.monotonic()
            self._watch_seen[(session_id, int(profile_id), screen)] = (now, entry is not None)
            host = self.get_host(session_id)
            if host is not None:
                host.set_watchers(sum(v.get("transport") != "webrtc" for v in viewers))
        return self.get_session(session_id) or {}

    def post_chat(
        self, session_id: str, profile_id: int, body: str, *, kind: str = "message"
    ) -> dict[str, Any]:
        text = str(body or "").strip()
        if not text:
            raise ValueError("chat message body cannot be empty")
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO game_session_chat (session_id, profile_id, kind, body) VALUES (?, ?, ?, ?)",
                (session_id, int(profile_id), kind, text[:500]),
            )
            cid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM game_session_chat WHERE id = ?", (cid,)).fetchone()
            conn.commit()
        return dict(row)

    def list_chat(self, session_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM game_session_chat WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                (session_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    # how often a session's numbers go to the log while it's watched, seconds
    TELEMETRY_LOG_EVERY_S = 10.0

    def host_stats(self, session_id: str) -> dict[str, Any] | None:
        """the game host's own numbers, live: emulation and sent frame rates
        (from the last sample), per-frame times, skipped frames, encoder and
        renderer. None when the session isn't on a host."""
        host = self.get_host(session_id)
        if host is None or not host.is_native:
            return None
        try:
            st = host.send_rpc("stats")
        except Exception:  # noqa: BLE001 - a host between frames or gone: no numbers this time
            return None
        if not isinstance(st, dict) or not st.get("ok", True):
            return None
        now = time.monotonic()
        prev = self._stats_samples.get(session_id)
        cpu_pct = self._cpu_share(session_id, host)
        self._stats_samples[session_id] = (now, int(st.get("frames_emulated") or 0),
                                           int(st.get("frames_encoded") or 0))
        rate = st.get("rate") if isinstance(st.get("rate"), dict) else {}
        audio = st.get("audio_clock") if isinstance(st.get("audio_clock"), dict) else {}
        emu_fps = sent_fps = None
        if prev and now - prev[0] > 0.2:
            span = now - prev[0]
            emu_fps = round((int(st.get("frames_emulated") or 0) - prev[1]) / span, 1)
            sent_fps = round((int(st.get("frames_encoded") or 0) - prev[2]) / span, 1)
        out = {
            "emu_fps": emu_fps,
            "sent_fps": sent_fps,
            "cpu_pct": cpu_pct,
            "target_fps": round(float(st.get("drc_core_fps") or 0), 2) or None,
            "audio_work_ms": st.get("audio_work_ms"),
            "frame_ms": st.get("frame_ms"),
            "readback_ms": st.get("readback_ms"),
            "scale_ms": st.get("scale_ms"),
            "encode_ms": st.get("encode_ms"),
            "emu_to_send_ms": st.get("emu_to_send_ms"),
            "frame_budget_ms": st.get("frame_budget_ms"),
            "frames_skipped": st.get("frames_skipped"),
            # how far from its time a frame starts, and the worst lately
            "frame_late_ms": st.get("frame_late_ms"),
            "frame_late_max_ms": st.get("frame_late_max_ms"),
            # why the last battery save isn't on disk ("" when it is)
            "save_error": st.get("save_error") or None,
            "video_codec": st.get("video_codec"),
            "encoder": st.get("encoder"),
            "renderer": st.get("renderer"),
            "stream_width": st.get("stream_width"),
            "stream_height": st.get("stream_height"),
            "is_2d": st.get("is_2d"),
            "zero_copy_requested": st.get("zero_copy_requested"),
            "zero_copy_active": st.get("zero_copy_active"),
            "zero_copy_frames": st.get("zero_copy_frames"),
            "paused": st.get("paused"),
            "waiting_for_viewer": st.get("waiting_for_viewer"),
            "webrtc_connected": st.get("webrtc_connected"),
            # the stream's own answers: the bitrate it sends at (it drops under
            # loss, never past the ceiling), keyframes (only when asked for, with
            # intra refresh), and the gaps it left so the sound never lagged
            "bitrate_kbps": rate.get("target_kbps"),
            "bitrate_ceiling_kbps": rate.get("ceiling_kbps"),
            # AMF / QSV: the encoder can't change bitrate while open
            "bitrate_fixed": rate.get("fixed"),
            "keyframes_sent": st.get("keyframes_sent"),
            "keyframe_kb": st.get("keyframe_kb"),
            "intra_refresh": st.get("intra_refresh"),
            "audio_gaps": audio.get("gaps"),
            "audio_lag_ms": audio.get("lag_ms"),
            "audio_drops": audio.get("drops"),
            "audio_expired_packets": audio.get("expired_packets"),
        }
        self._last_host_stats[session_id] = (now, out)
        return out

    def _cpu_share(self, session_id: str, host: EmuHostHandle) -> float | None:
        """how much of the whole machine's processor this game's host uses,
        since the last time it was asked (None the first time)"""
        try:
            import os

            import psutil

            proc = self._processes.get(session_id)
            if proc is None:
                proc = self._processes[session_id] = psutil.Process(host.native_proc.pid)
                proc.cpu_percent(None)
                return None
            return round(proc.cpu_percent(None) / max(1, os.cpu_count() or 1), 1)
        except Exception:  # noqa: BLE001 - it ended between frames, or psutil isn't there
            return None

    HOST_STATS_FRESH_S = 4.0

    def recent_host_stats(self, session_id: str) -> dict[str, Any] | None:
        """host_stats, but the last answer while it's under HOST_STATS_FRESH_S
        old: a player streaming asks every second, and a second asker would
        shorten the span its frame rates are measured over. with nobody
        playing (waiting for the viewer) it asks the host itself"""
        got = self._last_host_stats.get(session_id)
        # a first sample has no rates yet: ask again for one that has
        if got is not None and time.monotonic() - got[0] < self.HOST_STATS_FRESH_S \
                and got[1].get("emu_fps") is not None and self.get_host(session_id) is not None:
            return got[1]
        return self.host_stats(session_id)

    # what a player may report, each held to a sane range: anything else is
    # dropped, so a client can't grow the row or put text in the log
    TELEMETRY_FIELDS: dict[str, tuple[float, float]] = {
        "rtt_ms": (0, 60_000),
        "decode_ms": (0, 10_000),
        "jitter_ms": (0, 60_000),
        "packet_loss_pct": (0, 100),
        "fps": (0, 1000),
        "bitrate_kbps": (0, 1_000_000),
        "frames_dropped": (0, 1e12),
        "freeze_count": (0, 1e9),
        "input_latency_ms": (0, 60_000),
        "input_latency_p90_ms": (0, 60_000),
        "audio_buffer_ms": (0, 60_000),
        "audio_concealed_pct": (0, 100),
        "video_buffer_ms": (0, 60_000),
    }

    @classmethod
    def clean_telemetry(cls, telemetry: Any) -> dict[str, float]:
        if not isinstance(telemetry, dict):
            return {}
        out: dict[str, float] = {}
        for key, (lo, hi) in cls.TELEMETRY_FIELDS.items():
            value = telemetry.get(key)
            # a bool is an int to python: not a number here
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if value != value or value in (float("inf"), float("-inf")):
                continue
            value = min(hi, max(lo, value))
            out[key] = int(value) if isinstance(value, int) else round(float(value), 2)
        return out

    def update_telemetry(self, session_id: str, telemetry: dict[str, Any]) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("session not found")
        telemetry = self.clean_telemetry(telemetry)
        stored = sess["telemetry"] if isinstance(sess["telemetry"], dict) else {}
        # only the known fields carry over too (a row written before the allowlist)
        merged = {**self.clean_telemetry(stored), **telemetry}
        # the host's side, beside the browser's: the HUD shows both, and the
        # log has them every few seconds for a game someone says runs slow
        host = self.host_stats(session_id)
        if host is not None:
            merged["host"] = host
            self._check_slow(session_id, host)
            last = self._stats_logged.get(session_id, 0.0)
            if time.monotonic() - last >= self.TELEMETRY_LOG_EVERY_S and host.get("emu_fps") is not None:
                self._stats_logged[session_id] = time.monotonic()
                logger.info(
                    "game session %s: emulating %s of %s fps, sending %s fps (skipped %s), frame %s ms "
                    "(readback %s, encode %s) on %s / %s at %s kbps; client got %s fps, decode %s ms, %s kbps, "
                    "rtt %s ms, loss %s%%, freezes %s, press to screen %s ms, sound buffered %s ms, video buffered %s ms, "
                    "audio concealed %s%%, host audio lag %s ms, gaps %s, drops %s, expired packets %s",
                    session_id[:8], host.get("emu_fps"), host.get("target_fps"), host.get("sent_fps"),
                    host.get("frames_skipped"), host.get("frame_ms"), host.get("readback_ms"),
                    # the host's own words, but kept to one short line in the log
                    host.get("encode_ms"), _log_text(host.get("renderer")), _log_text(host.get("encoder")),
                    host.get("bitrate_kbps"),
                    telemetry.get("fps"), telemetry.get("decode_ms"), telemetry.get("bitrate_kbps"),
                    telemetry.get("rtt_ms"), telemetry.get("packet_loss_pct"), telemetry.get("freeze_count"),
                    telemetry.get("input_latency_ms"), telemetry.get("audio_buffer_ms"),
                    telemetry.get("video_buffer_ms"), telemetry.get("audio_concealed_pct"),
                    host.get("audio_lag_ms"), host.get("audio_gaps"), host.get("audio_drops"),
                    host.get("audio_expired_packets"),
                )
        live_bitrate = None
        live_gpu_pct = None
        live_cpu_pct = None
        if host is not None:
            if isinstance(host.get("bitrate_kbps"), (int, float)) and host["bitrate_kbps"] > 0:
                live_bitrate = int(host["bitrate_kbps"])
            live_gpu_pct = _encoder_share(host)
            live_cpu_pct = host.get("cpu_pct")
        with self.db.connect() as conn:
            # what wasn't measured this time stays as it was
            conn.execute(
                "UPDATE game_sessions SET telemetry_json = ?, bitrate_kbps = COALESCE(?, bitrate_kbps), "
                "gpu_encode_pct = COALESCE(?, gpu_encode_pct), cpu_cost_pct = COALESCE(?, cpu_cost_pct), "
                "last_activity_at = CURRENT_TIMESTAMP WHERE id = ?",
                (json.dumps(merged), live_bitrate, live_gpu_pct, live_cpu_pct, session_id),
            )
            conn.commit()
        return merged

    def _check_slow(self, session_id: str, host: dict[str, Any]) -> None:
        """a game emulating under GAME_SLOW_SHARE of its frame rate is
        starving: background work stays off longer (the governor's stall
        hold), the way a buffering player holds it"""
        from core.background_work.governor import GAME_SLOW_SHARE
        emu, target = host.get("emu_fps"), host.get("target_fps")
        if emu is None or not target or host.get("paused") or host.get("waiting_for_viewer"):
            return
        if float(emu) >= GAME_SLOW_SHARE * float(target):
            return
        now = time.monotonic()
        if now - self._slow_reported.get(session_id, -1e9) < SLOW_REPORT_EVERY_S:
            return
        self._slow_reported[session_id] = now
        _tell_governor_slow(session_id, emu, target)

    def server_load_summary(self) -> dict[str, Any]:
        """Dashboard server-load honesty card (§6, §12)."""
        active = self.list_sessions(active_only=True)
        cpu = round(sum(float(s.get("cpu_cost_pct") or 0.0) for s in active), 1)
        gpu = round(sum(float(s.get("gpu_encode_pct") or 0.0) for s in active), 1)
        return {
            "active_sessions": len(active),
            "max_concurrent_sessions": self.settings.max_concurrent_sessions,
            "cpu_load_pct": min(100.0, cpu),
            "gpu_encode_pct": min(100.0, gpu),
            "note": "Emulation is CPU-bound (single-thread); server CPU sets concurrency ceiling.",
        }
