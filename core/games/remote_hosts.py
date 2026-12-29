"""Unified PC/Steam (Moonlight/Sunshine) & PS5/PS4 (Chiaki) remote host manager.

Stores paired remote hosts in ``game_remote_hosts`` (``games_library.db`` v21),
runs LAN discovery, pairing, Wake-on-LAN / PS5 standby wakeup, app listing,
and spawns ``soulsync-remote-bridge`` sessions feeding SoulSync's WebRTC player.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import subprocess
import threading
import time
import uuid
import weakref
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from core import child_processes
from core.games import bridge_install
from core.games import chiaki_protocol as CH
from core.games import moonlight_protocol as ML
from core.games.settings import GamesSettings, easier_remote_play, remote_play_lines_for
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_remote_hosts")

VALID_KINDS = frozenset({"moonlight", "chiaki"})
NO_BRIDGE_REASON = (
    "Remote bridge binary is not installed yet. Install it in one click from "
    "Settings > Library > Emulation & BIOS."
)
NO_PLAYSTATION_REASON = (
    "PlayStation Remote Play live streaming is not yet enabled in this bridge build "
    "(discovery, pairing, and standby wakeup are supported)."
)


class HostInUse(RuntimeError):
    """someone else is playing on it. one console, one screen"""

    def __init__(self, host_name: str, profile_id: int):
        super().__init__(f"{host_name} is being played by someone else.")
        self.profile_id = profile_id


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_host_str(raw: Any) -> str:
    """the address alone. a pasted web address is what people have open for
    Sunshine or Apollo (https://192.168.86.21:47990): its host is the one"""
    text = str(raw or "").strip()
    if "://" in text:
        from urllib.parse import urlsplit
        with contextlib.suppress(ValueError):
            text = urlsplit(text).hostname or ""
    elif text.count(":") == 1:
        # an address with a port on it (Apollo's web page, :47990): the ports
        # it streams on are its own, never this one
        text = text.split(":", 1)[0]
    if not text or len(text) > 255 or any(c in text for c in ("\r", "\n", "\x00", " ", "/", "\\")):
        raise ValueError("A valid hostname or IP address is required.")
    return text


def _public_host(row: dict[str, Any]) -> dict[str, Any]:
    """Return host info safe for API responses (credentials_json is NEVER returned)."""
    meta = json.loads(row.get("metadata_json") or "{}") if isinstance(row.get("metadata_json"), str) else (row.get("metadata") or {})
    return {
        "id": str(row["id"]),
        "kind": str(row["kind"]),
        "name": str(row["name"]),
        "host": str(row["host"]),
        "port": int(row.get("port") or 0),
        "mac_address": row.get("mac_address") or "",
        "paired": bool(row.get("paired")),
        "metadata": meta,
        "last_seen_at": row.get("last_seen_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _ahead_of_the_library(pid: int | None) -> None:
    """the bridge takes in up to 30 Mbps in bursts of a few ms: behind a
    library scan or an ai transcript it reads late, packets fall on the floor
    and the picture breaks. windows only: elsewhere it takes root"""
    if os.name != "nt" or not isinstance(pid, int):
        return
    with contextlib.suppress(Exception):
        import psutil

        psutil.Process(pid).nice(psutil.HIGH_PRIORITY_CLASS)


@dataclass
class RemoteBridgeSession:
    session_id: str
    host_id: str
    kind: str
    host_name: str
    host_addr: str
    host_profile_id: int
    app_id: str | None = None
    app_title: str = ""
    width: int = 1920
    height: int = 1080
    fps: int = 60
    bitrate_kbps: int = 15000
    # what the bridge says it got: a player's offer has to match it
    video_codec: str = ""
    hdr: bool = False
    sound: dict[str, Any] | None = None
    can_rest: bool = False
    # a PC can be told what each controller is
    pad_kinds: bool = False
    # smaller than asked for, because the network didn't carry more
    eased: bool = False
    created_at: str = field(default_factory=_utc_now)
    native_bridge: bool = False
    unavailable_reason: str | None = None
    quit_reason: str | None = None
    quit_reason_code: str | None = None
    upstream_connected: bool | None = None
    proc: subprocess.Popen[str] | None = None
    _rpc_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # answers owed to requests that timed out: the bridge answers every command
    # with one line, in order, so the next that many lines are theirs, not ours
    _late_answers: int = field(default=0, repr=False)
    # the bridge's last log lines, for a session that never showed a picture
    log_tail: deque[str] = field(default_factory=lambda: deque(maxlen=200), repr=False)
    _stats_at: float = field(default=0.0, repr=False)
    # when its bridge was first seen gone (it stays a while, to say why)
    _gone_at: float | None = field(default=None, repr=False)
    # the bridge's last numbers for the player's own stream display
    stream: dict[str, Any] = field(default_factory=dict, repr=False)
    _answers: queue.Queue[str | None] = field(default_factory=queue.Queue, repr=False)
    _reader: threading.Thread | None = field(default=None, repr=False)
    _identity: dict[str, str] | None = field(default=None, repr=False)
    _https_port: int = ML.DEFAULT_HTTPS_PORT
    _pinned_cert_sha256: str | None = field(default=None, repr=False)
    _server_cert_pem: str | None = field(default=None, repr=False)
    # who watches (a device or browser, "": not known)
    viewer: str = field(default="", repr=False)
    client_is_lan: bool = field(default=True, repr=False)
    # asks the PC for the same app again, (lines, kbps) -> what the bridge
    # needs to go on with. None: this stream can't come back smaller
    _resume: Callable[[int, int], dict[str, Any]] | None = field(default=None, repr=False)
    # what the bridge says by itself goes here
    on_event: Callable[[dict[str, Any]], None] | None = field(default=None, repr=False)

    @property
    def running(self) -> bool:
        return self.native_bridge and self.proc is not None and self.proc.poll() is None

    @property
    def why_not(self) -> str:
        """why there's nothing to play, for a session that isn't running"""
        if self.native_bridge and self.proc is not None:  # it was, and its bridge is gone
            return self.quit_reason or "The stream ended."
        return self.unavailable_reason or NO_BRIDGE_REASON

    def start_reader(self) -> None:
        if self.proc is None or self.proc.stdout is None:
            return

        def _read() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            try:
                for line in self.proc.stdout:
                    text = line.strip()
                    # its answers are json, one a line. anything else (a status
                    # line a library prints) is logged, never taken for an answer:
                    # a PC's start failed on "Expecting value" from one
                    if text.startswith("{"):
                        if not self._by_itself(text):
                            self._answers.put(text)
                    elif text:
                        self.log_tail.append(text)
                        logger.info("remote bridge %s said: %s", self.session_id[:8], text[:300])
            finally:
                self._answers.put(None)

        self._reader = threading.Thread(target=_read, daemon=True, name=f"RemoteBridge-{self.session_id[:8]}")
        self._reader.start()
        if self.proc.stderr is not None:
            threading.Thread(target=self._drain_stderr, daemon=True,
                             name=f"RemoteBridgeLog-{self.session_id[:8]}").start()

    def _by_itself(self, line: str) -> bool:
        """whether that's something the bridge says without being asked, which
        is nobody's answer"""
        if '"event"' not in line:
            return False
        try:
            said = json.loads(line)
        except ValueError:
            return False
        if "event" not in said:
            return False
        if self.on_event is not None:
            try:
                self.on_event(said)
            except Exception:
                logger.exception("remote play %s: %s wasn't dealt with", self.session_id, said.get("event"))
        return True

    def _drain_stderr(self) -> None:
        """the bridge's stderr (its own lines, chiaki-ng's and moonlight's) into
        the log, kept moving: an unread pipe fills (4 KB on windows) and the
        bridge stalls on its next log line, before a frame is sent"""
        stream = self.proc.stderr if self.proc is not None else None
        if stream is None:
            return
        try:
            for line in stream:
                text = line.rstrip()
                if not text:
                    continue
                self.log_tail.append(text)
                loud = text.startswith(("[chiaki][E]", "[chiaki][W]")) or "error" in text.lower()
                logger.log(logging.WARNING if loud else logging.INFO,
                           "remote bridge %s: %s", self.session_id[:8], text)
        except (OSError, ValueError):
            pass

    def send_rpc(self, cmd: str, timeout: float = 10.0, *, wait_turn: bool = True, **payload: Any) -> dict[str, Any]:
        """one command, its one answer line. wait_turn=False gives up at once
        (busy: True) when another command is waiting on its answer, and the
        others after ``timeout``"""
        if not self.running or self.proc is None or self.proc.stdin is None:
            return {"ok": False, "simulated": True, "error": self.why_not}
        msg = json.dumps({"cmd": cmd, **payload}) + "\n"
        if not (self._rpc_lock.acquire(timeout=timeout) if wait_turn else self._rpc_lock.acquire(blocking=False)):
            return {"ok": False, "busy": True, "error": "Remote bridge is busy."}
        try:
            deadline = time.monotonic() + timeout
            self.proc.stdin.write(msg)
            self.proc.stdin.flush()
            while True:
                raw = self._answers.get(timeout=max(0.0, deadline - time.monotonic()))
                if raw is None:
                    self._answers.put(None)  # the bridge is gone: every later read hears it too
                    return {"ok": False, "error": "Remote bridge exited unexpectedly."}
                if self._late_answers > 0:
                    self._late_answers -= 1  # a timed-out command's answer, come late
                    continue
                return json.loads(raw) if raw else {"ok": False, "error": "Remote bridge sent an empty answer."}
        except queue.Empty:
            self._late_answers += 1
            return {"ok": False, "error": "Remote bridge timed out.", "timed_out": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        finally:
            self._rpc_lock.release()

    def stop(self, *, quit_app: bool = False, rest: bool = False) -> None:
        if rest and self.kind == "chiaki" and self.running:
            # told, and given the moment it takes to say goodbye itself: a
            # stream cut off right behind the word left it awake
            res = self.send_rpc("rest", timeout=2.0)
            deadline = time.monotonic() + 3.0
            while res.get("ok") and time.monotonic() < deadline:
                now = self.send_rpc("stats", timeout=1.0)
                if not now.get("ok") or now.get("upstream_connected") is False:
                    break
                time.sleep(0.1)
        if self.proc is not None:
            if self.proc.poll() is None:
                with contextlib.suppress(Exception):
                    self.send_rpc("stop", timeout=2.0)
                with contextlib.suppress(Exception):
                    self.proc.terminate()
                    self.proc.wait(timeout=3.0)
                if self.proc.poll() is None:
                    with contextlib.suppress(Exception):
                        self.proc.kill()
            self.proc = None
        self.native_bridge = False
        if quit_app and self.kind == "moonlight" and self._identity:
            with contextlib.suppress(Exception):
                ML.cancel_app(
                    self.host_addr,
                    self._identity,
                    https_port=self._https_port,
                    pinned_cert_sha256=self._pinned_cert_sha256,
                    server_cert_pem=self._server_cert_pem,
                )

    STATS_EVERY_S = 3.0

    def refresh_stats(self) -> dict[str, Any] | None:
        """the bridge's connected state and quit reason for a status poll: asked
        at most every few seconds, never behind another command (a poll answers
        with what it last heard rather than wait)"""
        if not self.running:
            return None
        now = time.monotonic()
        if now - self._stats_at < self.STATS_EVERY_S:
            return None
        self._stats_at = now
        res = self.send_rpc("stats", timeout=0.5, wait_turn=False)
        if isinstance(res, dict) and res.get("ok"):
            self.note_quit(res)
            self._note_stream(res, now)
            return res
        return None

    def note_quit(self, res: dict[str, Any]) -> bool:
        """whether the PC or console has gone, and why, from the bridge's stats"""
        if "upstream_connected" in res:
            self.upstream_connected = bool(res["upstream_connected"])
        q_reason = str(res.get("quit_reason") or "").strip()
        q_detail = str(res.get("quit_reason_detail") or "").strip()
        q_code = str(res.get("quit_reason_code") or "").strip()
        if q_reason:
            self.quit_reason = f"{q_reason} ({q_detail})" if (q_detail and q_detail not in q_reason) else q_reason
        if q_code:
            self.quit_reason_code = q_code
        return bool(q_reason) and self.upstream_connected is False

    _bytes_at: tuple[float, int] | None = field(default=None, repr=False)

    def _note_stream(self, res: dict[str, Any], now: float) -> None:
        """the half of the way the player's own numbers don't show: from the PC
        or console to here"""
        def num(key: str) -> float | None:
            v = res.get(key)
            return round(float(v), 1) if isinstance(v, (int, float)) and v > 0 else None

        sent = res.get("video_bytes")
        kbps = None
        if isinstance(sent, int):
            if self._bytes_at is not None and now > self._bytes_at[0] and sent >= self._bytes_at[1]:
                kbps = round((sent - self._bytes_at[1]) * 8 / 1000 / (now - self._bytes_at[0]))
            self._bytes_at = (now, sent)
        self.stream = {
            "video_codec": res.get("video_codec"),
            "upstream_rtt_ms": num("upstream_rtt_ms"),
            "host_latency_ms": num("host_latency_ms"),
            "upstream_frames_lost": res.get("upstream_frames_lost"),
            "sent_kbps": kbps,
        }

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "session_id": self.session_id,
            "host_id": self.host_id,
            "kind": self.kind,
            "host_name": self.host_name,
            "app_id": self.app_id,
            "app_title": self.app_title or (self.host_name if self.kind == "chiaki" else "Desktop"),
            "host_profile_id": self.host_profile_id,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "bitrate_kbps": self.bitrate_kbps,
            "video_codec": self.video_codec or None,
            "hdr": self.hdr,
            # only for surround: how its channels are packed (see SoundLayout
            # in the bridge), which a player's offer has to repeat
            "sound": self.sound,
            # a PlayStation this bridge can put in rest mode on the way out
            "can_rest": self.can_rest,
            # a controller can be a PlayStation one on that PC (byte 3 of its
            # input packets), and change while it plays
            "pad_kinds": self.pad_kinds,
            "eased": self.eased,
            "native_bridge": self.running,
            "unavailable_reason": None if self.running else self.why_not,
            # Remote PC/PS5 streams are admin-driven only: viewers may watch,
            # never take handoff control or join co-op.
            "can_request_control": False,
            "can_join_coop": False,
            "created_at": self.created_at,
        }
        if self.upstream_connected is not None:
            out["upstream_connected"] = self.upstream_connected
        if self.stream:
            out["stream"] = self.stream
        if self.quit_reason:
            out["quit_reason"] = self.quit_reason
        if self.quit_reason_code:
            out["quit_reason_code"] = self.quit_reason_code
        return out


_managers: weakref.WeakSet[RemoteHostManager] = weakref.WeakSet()


def streaming_session_count() -> int:
    """remote play streams running now (background work steps aside for them)"""
    return sum(1 for m in list(_managers) for s in list(m._sessions.values()) if s.running)


class RemoteHostManager:
    """Manages PC/Steam (Moonlight) and PlayStation 5/4 (Chiaki) remote hosts & sessions."""

    def __init__(self, db: GamesDatabase, settings: GamesSettings):
        self.db = db
        self.settings = settings
        self._lock = threading.Lock()
        self._sessions: dict[str, RemoteBridgeSession] = {}
        # one start at a time for each console or PC: two at once (a double
        # press, two screens) both took it, and one was left running unseen
        self._starting: dict[str, threading.Lock] = {}
        # what each of those starts is waiting for, and when a console's last
        # stream ended
        self._stages: dict[str, tuple[str, float]] = {}
        self._ended: dict[str, float] = {}
        # how much got through to each viewer from each PC, where a stream was
        # too much, and since when that's known (see _ease)
        self._carries: dict[tuple[str, str, bool], tuple[int, float]] = {}
        # what each host last said of itself, and a PC's app list and art
        self._states: dict[str, tuple[float, dict[str, str]]] = {}
        self._apps: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._art: dict[tuple[str, str], tuple[float, bytes | None]] = {}
        _managers.add(self)

    # ── Host CRUD ────────────────────────────────────────────────────────

    def list_hosts(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM game_remote_hosts ORDER BY paired DESC, name COLLATE NOCASE ASC"
            ).fetchall()
        return [_public_host(dict(r)) for r in rows]

    def _get_host_row(self, host_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM game_remote_hosts WHERE id = ?", (str(host_id),)).fetchone()
        return dict(row) if row else None

    def get_host(self, host_id: str) -> dict[str, Any] | None:
        row = self._get_host_row(host_id)
        return _public_host(row) if row else None

    def add_host(
        self,
        *,
        kind: str,
        host: str,
        name: str = "",
        port: int = 0,
        mac_address: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        k = str(kind or "").strip().lower()
        if k not in VALID_KINDS:
            raise ValueError("kind must be 'moonlight' (PC/Steam) or 'chiaki' (PS5/PS4).")
        addr = _clean_host_str(host)
        default_port = ML.DEFAULT_HTTP_PORT if k == "moonlight" else CH.REGIST_PORT
        port_int = int(port) if port else default_port
        if not (1 <= port_int <= 65535):
            raise ValueError("port must be between 1 and 65535.")
        display_name = str(name or "").strip() or (f"PC ({addr})" if k == "moonlight" else f"PlayStation ({addr})")
        meta = dict(metadata or {})
        if k == "chiaki" and not meta.get("host_type"):
            meta["host_type"] = "PS5"
        if k == "moonlight" and not meta.get("https_port"):
            meta["https_port"] = ML.DEFAULT_HTTPS_PORT

        # Deduplicate by (kind, host) so re-adding updates metadata without wiping pairing.
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM game_remote_hosts WHERE kind = ? AND host = ?",
                (k, addr),
            ).fetchone()
            if existing:
                old_meta = json.loads(existing["metadata_json"] or "{}")
                merged_meta = {**old_meta, **meta}
                conn.execute(
                    "UPDATE game_remote_hosts SET name = ?, port = ?, mac_address = COALESCE(NULLIF(?, ''), mac_address), "
                    "metadata_json = ?, last_seen_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (display_name, port_int, mac_address.strip(), json.dumps(merged_meta), existing["id"]),
                )
                conn.commit()
                return self.get_host(str(existing["id"])) or {}

            hid = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO game_remote_hosts "
                "(id, kind, name, host, port, mac_address, paired, credentials_json, metadata_json, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 0, '{}', ?, CURRENT_TIMESTAMP)",
                (hid, k, display_name, addr, port_int, mac_address.strip(), json.dumps(meta)),
            )
            conn.commit()
        return self.get_host(hid) or {}

    def delete_host(self, host_id: str) -> bool:
        # Stop any active sessions bound to this host first.
        with self._lock:
            to_stop = [s for s in self._sessions.values() if s.host_id == host_id]
        for sess in to_stop:
            self.end_session(sess.session_id)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM game_remote_accounts WHERE host_id = ?", (str(host_id),))
            conn.execute("DELETE FROM game_remote_players WHERE host_id = ?", (str(host_id),))
            cur = conn.execute("DELETE FROM game_remote_hosts WHERE id = ?", (str(host_id),))
            conn.commit()
            return cur.rowcount > 0

    # ── Who plays, and as whom ───────────────────────────────────────────

    def accounts(self, host_id: str) -> list[dict[str, Any]]:
        """the pairings of a console, the first one ('') and any more: never a key"""
        row = self._get_host_row(host_id)
        if row is None:
            raise ValueError("Remote host not found.")
        meta = json.loads(row.get("metadata_json") or "{}")
        out = []
        if row.get("paired"):
            out.append({"id": "", "name": str(meta.get("account_name") or "").strip() or "Main account"})
        with self.db.connect() as conn:
            for a in conn.execute("SELECT id, name FROM game_remote_accounts WHERE host_id = ? "
                                  "ORDER BY created_at, name", (str(host_id),)):
                out.append({"id": a["id"], "name": a["name"]})
        return out

    def rename_account(self, host_id: str, account_id: str, name: str) -> None:
        name = str(name or "").strip()[:60]
        if not name:
            raise ValueError("Give the account a name.")
        with self.db.connect() as conn:
            if account_id:
                conn.execute("UPDATE game_remote_accounts SET name = ? WHERE id = ? AND host_id = ?",
                             (name, account_id, str(host_id)))
            else:
                row = conn.execute("SELECT metadata_json FROM game_remote_hosts WHERE id = ?", (str(host_id),)).fetchone()
                if row is None:
                    raise ValueError("Remote host not found.")
                meta = {**json.loads(row["metadata_json"] or "{}"), "account_name": name}
                conn.execute("UPDATE game_remote_hosts SET metadata_json = ? WHERE id = ?",
                             (json.dumps(meta), str(host_id)))
            conn.commit()

    def remove_account(self, host_id: str, account_id: str) -> bool:
        """forget one extra account. whoever played as it plays as the first
        one no more: they are off the console until an admin picks again"""
        if not account_id:
            raise ValueError("The first account stays with the console. Remove the console to unpair it.")
        with self.db.connect() as conn:
            gone = [int(r["profile_id"]) for r in conn.execute(
                "SELECT profile_id FROM game_remote_players WHERE host_id = ? AND account_id = ?",
                (str(host_id), account_id))]
            conn.execute("DELETE FROM game_remote_players WHERE host_id = ? AND account_id = ?", (str(host_id), account_id))
            cur = conn.execute("DELETE FROM game_remote_accounts WHERE id = ? AND host_id = ?", (account_id, str(host_id)))
            conn.commit()
        self._end_for(host_id, gone)
        return cur.rowcount > 0

    def players(self, host_id: str) -> dict[int, str]:
        """{profile id: the account it plays as}"""
        with self.db.connect() as conn:
            return {int(r["profile_id"]): str(r["account_id"]) for r in conn.execute(
                "SELECT profile_id, account_id FROM game_remote_players WHERE host_id = ?", (str(host_id),))}

    def set_players(self, host_id: str, players: dict[int, str], *, admins: set[int]) -> None:
        """who plays it from now on. a stream of someone taken off it ends"""
        known = {a["id"] for a in self.accounts(host_id)}
        for account in players.values():
            if account not in known:
                raise ValueError("That account isn't paired with this console any more.")
        before = self.players(host_id)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM game_remote_players WHERE host_id = ?", (str(host_id),))
            conn.executemany("INSERT INTO game_remote_players (host_id, profile_id, account_id) VALUES (?, ?, ?)",
                             [(str(host_id), int(p), a) for p, a in players.items()])
            conn.commit()
        self._end_for(host_id, [p for p, a in before.items()
                                if p not in admins and players.get(p) != a])

    def _end_for(self, host_id: str, profile_ids: list[int]) -> None:
        with self._lock:
            sids = [s.session_id for s in self._sessions.values()
                    if s.host_id == str(host_id) and int(s.host_profile_id) in profile_ids]
        for sid in sids:
            with contextlib.suppress(ValueError):
                self.end_session(sid)

    def may_play(self, profile_id: int, host_id: str | None = None) -> bool:
        """is this console (any, without one) shared with the profile? admins
        are the caller's business: they never need to be"""
        q = "SELECT 1 FROM game_remote_players WHERE profile_id = ?"
        args: list[Any] = [int(profile_id)]
        if host_id is not None:
            q, args = q + " AND host_id = ?", [*args, str(host_id)]
        with self.db.connect() as conn:
            return conn.execute(q + " LIMIT 1", args).fetchone() is not None

    def forget_profile(self, profile_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM game_remote_players WHERE profile_id = ?", (int(profile_id),))
            conn.commit()

    def _account_for(self, row: dict[str, Any], profile_id: int) -> tuple[str, dict[str, Any]]:
        """the pairing this profile plays with: (account id, its credentials)"""
        with self.db.connect() as conn:
            hit = conn.execute(
                "SELECT a.id, a.credentials_json FROM game_remote_players p JOIN game_remote_accounts a "
                "ON a.id = p.account_id AND a.host_id = p.host_id WHERE p.host_id = ? AND p.profile_id = ?",
                (str(row["id"]), int(profile_id))).fetchone()
        if hit is not None:
            return str(hit["id"]), json.loads(hit["credentials_json"] or "{}")
        return "", json.loads(row.get("credentials_json") or "{}")

    def playing(self, host_id: str) -> RemoteBridgeSession | None:
        """the stream running on it now, if any"""
        with self._lock:
            return next((s for s in self._sessions.values() if s.host_id == str(host_id) and s.running), None)

    STATE_TTL_S = 8.0

    def states(self, host_ids: list[str]) -> dict[str, dict[str, str]]:
        """what each console or PC says of itself right now: {id: {state:
        awake | standby | off, running: a game's name or ""}}. asked all at
        once and remembered for a few seconds: every open Games page asks"""
        now = time.monotonic()

        def ask(host_id: str) -> None:
            row = self._get_host_row(host_id)
            if row is None:
                return
            state, running = "off", ""
            with contextlib.suppress(Exception):
                if row["kind"] == "chiaki":
                    hit = next((h for h in CH.discover_playstation_hosts(timeout=1.0, target=row["host"])
                                if h.get("host") == row["host"]), None)
                    if hit is not None and hit.get("status") in ("awake", "standby"):
                        state, running = str(hit["status"]), str(hit.get("running") or "")
                else:
                    info = ML.probe_sunshine_host(row["host"], http_port=int(row["port"] or ML.DEFAULT_HTTP_PORT), timeout=1.5)
                    state = "awake"
                    game = str(info.get("current_game") or 0)
                    if game != "0":
                        running = next((a["title"] for a in self._cached_apps(host_id) if str(a["id"]) == game), "")
            self._states[host_id] = (time.monotonic(), {"state": state, "running": running})

        stale = [h for h in host_ids if now - self._states.get(h, (-1e9, {}))[0] > self.STATE_TTL_S]
        threads = [threading.Thread(target=ask, args=(h,), daemon=True) for h in stale]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=4.0)
        return {h: self._states[h][1] for h in host_ids if h in self._states}

    def _cached_apps(self, host_id: str) -> list[dict[str, Any]]:
        at, apps = self._apps.get(host_id, (-1e9, []))
        if time.monotonic() - at > 300:
            apps = self.list_apps(host_id)
        return apps

    def app_art(self, host_id: str, app_id: str) -> bytes | None:
        """a PC app's own box art, kept for a day (a miss for ten minutes)"""
        key = (str(host_id), str(app_id))
        at, data = self._art.get(key, (-1e9, None))
        if time.monotonic() - at < (86_400 if data else 600):
            return data
        row = self._get_host_row(host_id)
        if row is None or row["kind"] != "moonlight" or not row.get("paired"):
            return None
        creds = json.loads(row.get("credentials_json") or "{}")
        meta = json.loads(row.get("metadata_json") or "{}")
        data = None
        with contextlib.suppress(ML.MoonlightError):
            data = ML.fetch_app_art(
                row["host"], creds.get("identity") or {}, str(app_id),
                https_port=int(meta.get("https_port") or ML.DEFAULT_HTTPS_PORT),
                pinned_cert_sha256=creds.get("server_cert_sha256"),
                server_cert_pem=creds.get("server_cert_pem"))
        if len(self._art) > 200:
            self._art.clear()
        self._art[key] = (time.monotonic(), data)
        return data

    # ── Discovery, Pairing, Wakeup, App List ─────────────────────────────

    def discover(self, *, kind: str = "all", timeout: float = 1.5) -> list[dict[str, Any]]:
        """Discover Sunshine/Apollo PCs and PS5/PS4 consoles on the local LAN."""
        wanted = str(kind or "all").strip().lower()
        results: list[dict[str, Any]] = []
        threads: list[threading.Thread] = []
        res_lock = threading.Lock()

        def run_ml() -> None:
            with contextlib.suppress(Exception):
                found = ML.discover_sunshine_hosts(timeout=timeout)
                with res_lock:
                    results.extend(found)

        def run_ps() -> None:
            with contextlib.suppress(Exception):
                found = CH.discover_playstation_hosts(timeout=timeout)
                with res_lock:
                    results.extend(found)

        if wanted in ("all", "moonlight"):
            t = threading.Thread(target=run_ml, daemon=True)
            t.start()
            threads.append(t)
        if wanted in ("all", "chiaki"):
            t = threading.Thread(target=run_ps, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=timeout + 2.0)

        # Annotate already-saved hosts so the UI can show "Saved / Paired".
        saved = {(h["kind"], h["host"]): h for h in self.list_hosts()}
        for item in results:
            match = saved.get((item["kind"], item["host"]))
            if match:
                item["saved_id"] = match["id"]
                item["paired"] = match["paired"]
        return results

    def pair_host(
        self,
        host_id: str,
        *,
        pin: str,
        psn_account_id: str = "",
        host_type: str = "",
        account_name: str = "",
        another: bool = False,
    ) -> dict[str, Any]:
        """pair it. another=True adds a second PSN account to a console that's
        paired already, and leaves the first one alone"""
        row = self._get_host_row(host_id)
        if row is None:
            raise ValueError("Remote host not found.")
        kind = str(row["kind"])
        if another and (kind != "chiaki" or not row.get("paired")):
            raise ValueError("Only a console that's paired already takes another account.")
        creds = json.loads(row.get("credentials_json") or "{}")
        meta = json.loads(row.get("metadata_json") or "{}")

        if kind == "moonlight":
            https_port = int(meta.get("https_port") or ML.DEFAULT_HTTPS_PORT)
            res = ML.pair_sunshine_host(
                row["host"],
                pin,
                identity=creds.get("identity"),
                http_port=int(row["port"] or ML.DEFAULT_HTTP_PORT),
                https_port=https_port,
            )
            new_creds = {
                "identity": res["identity"],
                "server_cert_pem": res["server_cert_pem"],
                "server_cert_sha256": res.get("server_cert_sha256")
                or ML.cert_sha256_fingerprint(res["server_cert_pem"]),
            }
            info = res.get("server_info") or {}
            if info.get("https_port"):
                meta["https_port"] = int(info["https_port"])
            if info.get("gpu_type"):
                meta["gpu_type"] = info["gpu_type"]
            if info.get("app_version"):
                meta["app_version"] = info["app_version"]
            if info.get("gfe_version"):
                meta["gfe_version"] = info["gfe_version"]
            if info.get("server_codec_mode_support"):
                meta["server_codec_mode_support"] = int(info["server_codec_mode_support"])
            new_name = info.get("name") or row["name"]
            # the open door it was asked at says only zeros
            new_mac = next((m for m in (info.get("mac_address"), row.get("mac_address")) if ML.real_mac(m)), "")
            with contextlib.suppress(Exception):
                new_mac = ML.paired_mac(
                    row["host"],
                    res["identity"],
                    https_port=int(meta.get("https_port") or ML.DEFAULT_HTTPS_PORT),
                    pinned_cert_sha256=new_creds["server_cert_sha256"],
                    server_cert_pem=new_creds["server_cert_pem"],
                ) or new_mac
        else:
            ht = (host_type or meta.get("host_type") or "PS5").upper()
            is_ps5 = ht != "PS4"
            res = CH.pair_playstation_host(
                row["host"],
                pin,
                psn_account_id,
                is_ps5=is_ps5,
                port=int(row["port"] or CH.REGIST_PORT),
            )
            new_creds = {
                "rp_key": res["rp_key"],
                "regist_key": res["regist_key"],
                "psn_account_id": res["psn_account_id"],
            }
            meta["host_type"] = res["host_type"]
            if res.get("host_id"):
                meta["host_id"] = res["host_id"]
            new_name = res.get("host_name") or row["name"]
            new_mac = res.get("mac_address") or row.get("mac_address") or ""
            if self._save_account(row, new_creds, account_name, another=another):
                return self.get_host(host_id) or {}
            if account_name.strip():
                meta["account_name"] = account_name.strip()[:60]

        with self.db.connect() as conn:
            conn.execute(
                "UPDATE game_remote_hosts SET name = ?, mac_address = ?, paired = 1, "
                "credentials_json = ?, metadata_json = ?, last_seen_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_name, new_mac, json.dumps(new_creds), json.dumps(meta), host_id),
            )
            conn.commit()
        return self.get_host(host_id) or {}

    def _save_account(self, row: dict[str, Any], creds: dict[str, Any], name: str, *, another: bool) -> bool:
        """a pairing for an account this console knows already renews it, by
        its PSN id, so pairing twice never makes two. True when it was kept as
        an extra account; False: it's the console's first one"""
        psn = creds.get("psn_account_id")
        first = json.loads(row.get("credentials_json") or "{}")
        with self.db.connect() as conn:
            for a in conn.execute("SELECT id, name, credentials_json FROM game_remote_accounts WHERE host_id = ?",
                                  (str(row["id"]),)).fetchall():
                old = json.loads(a["credentials_json"] or "{}")
                if old.get("psn_account_id") == psn:
                    conn.execute("UPDATE game_remote_accounts SET name = ?, credentials_json = ? WHERE id = ?",
                                 (name.strip()[:60] or a["name"], json.dumps({**old, **creds}), a["id"]))
                    conn.commit()
                    return True
            if not another or first.get("psn_account_id") == psn:
                return False
            count = conn.execute("SELECT COUNT(*) FROM game_remote_accounts WHERE host_id = ?", (str(row["id"]),)).fetchone()[0]
            conn.execute("INSERT INTO game_remote_accounts (id, host_id, name, credentials_json) VALUES (?, ?, ?, ?)",
                         (uuid.uuid4().hex, str(row["id"]), name.strip()[:60] or f"Account {count + 2}", json.dumps(creds)))
            conn.commit()
        return True

    # a PS5 woken from rest mode answers discovery in 10-20 s and starts its
    # remote play service a moment after that
    PS_WAKE_WAIT_S = 35.0
    PS_SETTLE_S = 2.0
    # a PC woken via Wake-on-LAN typically brings Sunshine/Apollo up in 3-15 s
    PC_WAKE_WAIT_S = 25.0
    PC_SETTLE_S = 1.0

    def _wake_moonlight(
        self,
        host_id: str,
        addr: str,
        *,
        http_port: int,
        uniqueid: str,
    ) -> dict[str, Any]:
        """Fast-path if Sunshine/Apollo already answers; otherwise send WoL and
        poll /serverinfo until the PC comes online (mirroring _wake_playstation)."""
        with contextlib.suppress(Exception):
            return ML.probe_sunshine_host(addr, http_port=http_port, uniqueid=uniqueid, timeout=1.5)
        try:
            self.wake_host(host_id)
        except Exception as exc:  # noqa: BLE001
            # nothing was sent, and nobody comes: said at once, not after the wait
            logger.info("PC host %s isn't answering and can't be woken: %s", addr, exc)
            return {}
        self._say(host_id, "waking")
        deadline = time.monotonic() + self.PC_WAKE_WAIT_S
        while time.monotonic() < deadline:
            time.sleep(1.0)
            with contextlib.suppress(Exception):
                info = ML.probe_sunshine_host(addr, http_port=http_port, uniqueid=uniqueid, timeout=1.5)
                if self.PC_SETTLE_S > 0:
                    time.sleep(self.PC_SETTLE_S)
                return info
        logger.info("PC host %s didn't answer Sunshine /serverinfo within %.0f s; trying anyway", addr, self.PC_WAKE_WAIT_S)
        return {}

    def _playstation_status(self, addr: str) -> str | None:
        """'awake', 'standby' or None (no answer) from the console itself"""
        try:
            hits = CH.discover_playstation_hosts(timeout=1.0, target=addr)
        except Exception:  # noqa: BLE001 - no answer is an answer
            return None
        return next((h.get("status") for h in hits if h.get("host") == addr), None)

    def _wake_playstation(self, host_id: str, addr: str) -> None:
        """woken, and awake, before the session asks for it: a session asked
        of a console still waking times out at its first connect"""
        if self._playstation_status(addr) == "awake":
            return
        self._say(host_id, "waking")
        self.wake_host(host_id)
        deadline = time.monotonic() + self.PS_WAKE_WAIT_S
        while time.monotonic() < deadline:
            if self._playstation_status(addr) == "awake":
                time.sleep(self.PS_SETTLE_S)
                return
            time.sleep(1.0)
        logger.info("PlayStation %s didn't say it was awake within %.0f s; trying anyway", addr, self.PS_WAKE_WAIT_S)

    def _stream_base_kbps(self, out_h: int) -> int | None:
        """what the stream settings give this height (720/1080/1440 rungs,
        high quality on or off): auto never streams below it"""
        from core.games import settings as gs

        rates = gs.HIGH_STREAM_KBPS if getattr(self.settings, "high_quality_stream", False) else gs.STREAM_BITRATE_KBPS
        rung = max((h for h in rates if h <= out_h), default=None)
        return rates[rung] if rung is not None else None

    def _lines(self, kind: str, height: int | None, screen: int | None, *, hevc: bool, client_is_lan: bool) -> int:
        """how tall a picture to ask for. height: exactly that. otherwise what
        the settings say, which by themselves is what the screen has"""
        chosen = int(self.settings.remote_play_resolution)
        if height:
            lines = int(height)
        elif not screen:  # an app from before they said
            lines = chosen or int(self.settings.stream_resolution or 1080)
        elif chosen:
            # more than the screen shows is only thrown away on it
            lines = min(chosen, max(720, int(screen)))
        else:
            lines = max((v for v in (720, 1080, 1440, 2160) if v <= int(screen)), default=720)
            # 4K in H.264 is more than most players get through, and over the
            # internet a larger picture is only a blurrier one
            lines = min(lines, 2160 if hevc else 1440, 2160 if client_is_lan else 1080)
        if kind == "chiaki":
            return max(360, min(1080, lines))  # a console's stream ends at 1080p60
        return max(480, min(2160, lines))

    def _save_login_pin(self, host_id: str, creds: dict[str, Any], pin: str, account_id: str = "") -> str:
        """the console user's sign-in passcode, kept with their pairing; empty
        clears it"""
        pin = str(pin).strip()
        if pin and not (pin.isdigit() and 4 <= len(pin) <= 8):
            raise ValueError("The PlayStation passcode is 4 digits.")
        saved = dict(creds)
        if pin:
            saved["login_pin"] = pin
        else:
            saved.pop("login_pin", None)
        with self.db.connect() as conn:
            if account_id:
                conn.execute("UPDATE game_remote_accounts SET credentials_json = ? WHERE id = ?", (json.dumps(saved), account_id))
            else:
                conn.execute(
                    "UPDATE game_remote_hosts SET credentials_json = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (json.dumps(saved), host_id),
                )
            conn.commit()
        return pin

    def wake_host(self, host_id: str) -> dict[str, Any]:
        row = self._get_host_row(host_id)
        if row is None:
            raise ValueError("Remote host not found.")
        kind = str(row["kind"])
        if kind == "moonlight":
            mac = str(row.get("mac_address") or "").strip()
            if not ML.real_mac(mac):
                raise ML.MoonlightError("This PC can't be woken yet. Play on it once while it's on: SoulSync "
                                        "learns its network address then.")
            ML.send_wol(mac)
            return {"ok": True, "method": "wol", "mac_address": mac}
        creds = json.loads(row.get("credentials_json") or "{}")
        meta = json.loads(row.get("metadata_json") or "{}")
        is_ps5 = str(meta.get("host_type") or "PS5").upper() != "PS4"
        CH.wakeup_playstation_host(row["host"], creds.get("regist_key", ""), is_ps5=is_ps5)
        return {"ok": True, "method": "ps_wakeup", "host_type": "PS5" if is_ps5 else "PS4"}

    def _learn_mac(self, row: dict[str, Any], creds: dict[str, Any], https_port: int) -> None:
        """the network address of a PC paired before it was asked for properly
        (all of them had zeros, and none was ever woken). it's on right now:
        asked aside, nobody waits for it"""
        if ML.real_mac(row.get("mac_address")):
            return

        def ask() -> None:
            with contextlib.suppress(Exception):
                mac = ML.paired_mac(
                    row["host"],
                    creds.get("identity") or {},
                    https_port=https_port,
                    pinned_cert_sha256=creds.get("server_cert_sha256"),
                    server_cert_pem=creds.get("server_cert_pem"),
                )
                if not mac:
                    return
                with self.db.connect() as conn:
                    conn.execute("UPDATE game_remote_hosts SET mac_address = ? WHERE id = ?", (mac, str(row["id"])))
                    conn.commit()
                logger.info("PC host %s can be woken from now on", row["host"])
        threading.Thread(target=ask, name="remote-play-mac", daemon=True).start()

    def list_apps(self, host_id: str) -> list[dict[str, Any]]:
        row = self._get_host_row(host_id)
        if row is None:
            raise ValueError("Remote host not found.")
        if not row.get("paired"):
            raise ValueError("Pair this remote host before listing apps.")
        kind = str(row["kind"])
        meta = json.loads(row.get("metadata_json") or "{}")
        if kind == "chiaki":
            ht = str(meta.get("host_type") or "PS5").upper()
            return [{"id": "remote_play", "title": f"{ht} Remote Play", "hdr_supported": ht == "PS5"}]
        creds = json.loads(row.get("credentials_json") or "{}")
        https_port = int(meta.get("https_port") or ML.DEFAULT_HTTPS_PORT)
        apps = ML.fetch_applist(
            row["host"],
            creds.get("identity") or {},
            https_port=https_port,
            pinned_cert_sha256=creds.get("server_cert_sha256"),
            server_cert_pem=creds.get("server_cert_pem"),
        )
        self._apps[str(host_id)] = (time.monotonic(), apps)
        return apps

    # ── Streaming Sessions & WebRTC Bridge ───────────────────────────────

    def _spawn_bridge(
        self,
        *,
        kind: str,
        host_addr: str,
        width: int,
        height: int,
        fps: int,
        bitrate_kbps: int,
        rikey: str = "",
        rikeyid: int = 0,
        app_version: str = "",
        gfe_version: str = "",
        rtsp_url: str = "",
        server_codec_support: int = 0,
        prefer_hevc: bool = False,
        hdr: bool = False,
        audio_channels: int = 2,
        pad_kind: int = 0,
        rp_key: str = "",
        regist_key: str = "",
        psn_account_id: str = "",
        login_pin: str = "",
        is_ps5: bool = True,
    ) -> tuple[subprocess.Popen[str] | None, str | None]:
        exe: Path | None = bridge_install.resolve_bridge_binary()
        if exe is None:
            return None, NO_BRIDGE_REASON
        caps = bridge_install.probe_caps(exe)
        if not caps.get("webrtc"):
            return None, "Installed remote bridge binary was built without WebRTC support."
        if kind == "moonlight" and not caps.get("moonlight"):
            return None, "Installed remote bridge binary does not include Moonlight (PC/Steam) support."
        if kind == "chiaki" and not caps.get("chiaki"):
            return None, NO_PLAYSTATION_REASON

        argv = [
            str(exe),
            "--kind", kind,
            "--host", host_addr,
            "--width", str(width),
            "--height", str(height),
            "--fps", str(fps),
            "--bitrate-kbps", str(bitrate_kbps),
        ]
        # the stream's keys, the pairing and the console's passcode: on the
        # command line, any program or user of this machine could read them
        secrets: dict[str, Any] = {}
        by_stdin = bool(caps.get("secrets_stdin"))
        if by_stdin:
            argv.append("--secrets-stdin")
        if caps.get("network_events") or caps.get("eases"):
            argv.append("--events")

        def secret(name: str, value: Any) -> None:
            if by_stdin:
                secrets[name] = value
            else:
                argv.extend([f"--{name.replace('_', '-')}", str(value)])

        if kind == "moonlight":
            secret("rikey", rikey)
            secret("rikeyid", int(rikeyid))
            if app_version:
                argv.extend(["--app-version", app_version])
            if gfe_version:
                argv.extend(["--gfe-version", gfe_version])
            if rtsp_url:
                secret("rtsp_url", rtsp_url)
            if server_codec_support:
                argv.extend(["--server-codec-support", str(int(server_codec_support))])
            if prefer_hevc and caps.get("hevc"):
                argv.append("--prefer-hevc")
                if hdr:
                    argv.append("--hdr")
            if audio_channels > 2 and caps.get("surround"):
                argv.extend(["--audio-channels", str(int(audio_channels))])
            if pad_kind and caps.get("pad_kinds"):
                argv.extend(["--pad-kind", str(int(pad_kind))])
        else:
            secret("rp_key", rp_key)
            secret("regist_key", regist_key)
            if psn_account_id:
                secret("psn_account_id", psn_account_id)
            if login_pin:
                secret("login_pin", login_pin)
            if not is_ps5:
                argv.append("--ps4")
            if prefer_hevc and is_ps5 and caps.get("hevc"):
                argv.append("--prefer-hevc")
                if hdr:
                    argv.append("--hdr")

        try:
            proc = subprocess.Popen(  # noqa: S603
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                # a game's name in its log that isn't in the machine's own code
                # page ended the reading, and an unread log stalls the bridge
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                env=child_processes.env(),
            )
            _ahead_of_the_library(getattr(proc, "pid", None))
        except OSError as exc:
            return None, f"Failed to launch remote bridge: {exc}"
        if by_stdin and proc.stdin is not None:
            # a bridge that's already gone says why itself, in its first line
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.write(json.dumps(secrets) + "\n")
                proc.stdin.flush()
        return proc, None

    # a tv app that was closed or crashed never says goodbye: its session is
    # ended once nobody has been connected this long (a phone in the
    # background, a tv that changed its input, comes back well inside it)
    ABANDONED_S = 120.0
    ABANDONED_EVERY_S = 15.0

    # a console holds on to a stream for a few seconds after it ends (five to
    # six on a PS5), and says "already in use" until then: asked again this
    # often, for this long after the end
    IN_USE_CODE = "0x80108b10"
    RELEASE_S = 14.0
    RELEASE_WAIT_S = 0.7
    # LiStartConnection and a console that's asked twice take their time
    READY_WAIT_S = 20.0

    def _say(self, host_id: str, stage: str) -> None:
        """what a start is waiting for, for the player's screen (see starting)"""
        with self._lock:
            if stage:
                self._stages[str(host_id)] = (stage, time.monotonic())
            else:
                self._stages.pop(str(host_id), None)

    def starting(self, host_id: str) -> dict[str, Any]:
        """what a start of this console or PC is busy with right now: {stage:
        '' (nothing), 'loading', 'waking', 'connecting', 'letting_go' or 'opening', for_s}"""
        with self._lock:
            stage, since = self._stages.get(str(host_id), ("", 0.0))
        return {"stage": stage, "for_s": round(time.monotonic() - since, 1) if stage else 0.0}

    def _take_over(self, host_id: str, profile_id: int) -> bool:
        """a console plays to one screen: this person's own earlier stream of it
        (another device, or an app that was closed) makes way for the new one,
        where the console answered "already in use" """
        with self._lock:
            old = [s.session_id for s in self._sessions.values()
                   if s.host_id == host_id and int(s.host_profile_id) == int(profile_id)]
        for sid in old:
            with contextlib.suppress(ValueError):
                self.end_session(sid)
                logger.info("remote play %s: taken over by a new start", sid)
        return bool(old)

    def start_session(self, host_id: str, *, host_profile_id: int, take_over: bool = False,
                      **options: Any) -> dict[str, Any]:
        """start a stream (see _start_session for the options). one of this
        person's that was still running makes way, and the console gets the
        time it needs to notice before "already in use" is believed. someone
        else's only makes way when take_over says so (HostInUse otherwise)"""
        with self._lock:
            turn = self._starting.setdefault(str(host_id), threading.Lock())
        with turn:
            try:
                return self._start_in_turn(host_id, host_profile_id=host_profile_id, take_over=take_over, **options)
            finally:
                self._say(host_id, "")

    def _start_in_turn(self, host_id: str, *, host_profile_id: int, take_over: bool,
                       **options: Any) -> dict[str, Any]:
        other = self.playing(host_id)
        took = False
        if other is not None and int(other.host_profile_id) != int(host_profile_id):
            if not take_over:
                raise HostInUse(other.host_name, int(other.host_profile_id))
            took = self._take_over(host_id, other.host_profile_id)
        took = self._take_over(host_id, host_profile_id) or took
        # one of ours that ended a moment ago counts as well: somebody who
        # stopped and started again was told the console is in use
        ended = self._ended.get(str(host_id))
        until = (time.monotonic() if took or ended is None else ended) + self.RELEASE_S
        out = self._start_session(host_id, host_profile_id=host_profile_id, **options)
        while ((took or ended is not None) and out.get("quit_reason_code") == self.IN_USE_CODE
               and time.monotonic() < until):
            self._say(host_id, "letting_go")
            self._drop(out["session_id"])
            time.sleep(self.RELEASE_WAIT_S)
            out = self._start_session(host_id, host_profile_id=host_profile_id, **{**options, "wake": False})
        return out

    # the first start after an update or a restart waits this long for the
    # bridge to come off a busy drive
    BRIDGE_LOADS_S = 60.0

    def _bridge_caps(self, host_id: str, exe: Path) -> dict[str, Any]:
        """what the bridge can do. one that's still loading isn't one that can't"""
        until = time.monotonic() + self.BRIDGE_LOADS_S
        caps = bridge_install.probe_caps(exe)
        while caps.get("loading"):
            if time.monotonic() >= until:
                raise ValueError("The server is busy and its streaming bridge is still loading. Try again in a minute.")
            self._say(host_id, "loading")
            caps = bridge_install.probe_caps(exe)
        return caps

    # a network that was too small is asked for no more than it carried for the
    # rest of the evening: the next game would begin with a frozen picture too.
    # not for longer, because it may have been a bad moment only
    CARRIES_FOR_S = 2 * 3600.0

    def _carried(self, host_id: str, viewer: str, client_is_lan: bool) -> int | None:
        with self._lock:
            kbps, since = self._carries.get((str(host_id), viewer, client_is_lan), (0, 0.0))
        return kbps if kbps and time.monotonic() - since < self.CARRIES_FOR_S else None

    def _said(self, session_id: str, said: dict[str, Any]) -> None:
        """something the bridge says by itself. from its reading thread, which
        has the next answers to read: what takes time gets one of its own"""
        if said.get("event") == "stable":
            # Probe one step higher on the next launch. Restarting a clean
            # stream now would freeze the picture and could prompt for a PIN.
            with self._lock:
                sess = self._sessions.get(session_id)
                if sess and sess.viewer:
                    key = (str(sess.host_id), sess.viewer, sess.client_is_lan)
                    kbps, since = self._carries.get(key, (0, 0.0))
                    if kbps and kbps <= sess.bitrate_kbps:
                        self._carries[key] = (kbps + kbps // 4, since)
        elif said.get("event") == "too_much":
            threading.Thread(
                target=self._ease, args=(session_id, int(said.get("got_kbps") or 0), int(said.get("sent_kbps") or 0)),
                name="remote-play-ease", daemon=True,
            ).start()

    def _ease(self, session_id: str, got_kbps: int, sent_kbps: int) -> None:
        """the network doesn't carry this stream, and the picture stands still
        or falls apart. the PC is asked for a smaller one. the player stays
        connected and sees the last picture for a moment"""
        sess = self.get_session(session_id)
        if sess is None or not sess.running or (sess._resume is None and sess.kind != "chiaki"):
            return
        to = easier_remote_play(sess.height, sess.bitrate_kbps, got_kbps=got_kbps, sent_kbps=sent_kbps, fps=sess.fps)
        if to is None:
            return
        lines, kbps = to
        with self._lock:
            turn = self._starting.setdefault(str(sess.host_id), threading.Lock())
        if not turn.acquire(blocking=False):
            return  # it's being started again already
        try:
            began = time.monotonic()
            if sess.viewer:
                with self._lock:
                    if self._sessions.get(session_id) is not sess:
                        return
                    key = (str(sess.host_id), sess.viewer, sess.client_is_lan)
                    self._carries[key] = (kbps, began)
            if sess.kind == "chiaki":
                # Chiaki negotiates the video profile at connect. Its own
                # congestion controller handles the console leg live.
                return
            why = self._again(sess, lines, kbps)
            if why is None:
                logger.info("remote play %s: %d of %d kbps got through, going on as %dp at %d kbps after %.1f s",
                            session_id, got_kbps, sent_kbps, lines, kbps, time.monotonic() - began)
                sess.width, sess.height, sess.bitrate_kbps = (lines * 16 // 9) & ~1, lines, kbps
                sess.eased = True
                return
            if self.get_session(session_id) is None:
                return  # ended by the player meanwhile
            logger.warning("remote play %s: didn't come back smaller: %s", session_id, why)
            sess.quit_reason = f"The network was too slow for this stream, and {sess.host_name} didn't send a smaller one."
            sess.unavailable_reason = sess.quit_reason
            sess.stop()
        finally:
            turn.release()

    # a PC that hasn't noticed the end of the last stream says no to the next
    AGAIN_WITHIN_S = 6.0

    def _again(self, sess: RemoteBridgeSession, lines: int, kbps: int) -> str | None:
        """the PC's side of a stream ends and starts anew. why not, or None"""
        res = sess.send_rpc("pause", timeout=10.0)
        if not res.get("ok"):
            return str(res.get("error"))
        until = time.monotonic() + self.AGAIN_WITHIN_S
        while True:
            try:
                asked = sess._resume(lines, kbps)
                break
            except Exception as exc:  # noqa: BLE001
                if time.monotonic() >= until or not sess.running:
                    return str(exc)
                time.sleep(0.5)
        res = sess.send_rpc(
            "again", timeout=self.READY_WAIT_S, width=(lines * 16 // 9) & ~1, height=lines, bitrate_kbps=kbps,
            rikey=asked["rikey"], rikeyid=int(asked["rikeyid"]), rtsp_url=str(asked.get("session_url") or ""),
        )
        return None if res.get("ok") else str(res.get("error"))

    def _drop(self, session_id: str) -> None:
        """a start that came to nothing, gone again"""
        with self._lock:
            sess = self._sessions.pop(str(session_id), None)
        if sess is not None:
            sess.stop()

    def _watch(self, session_id: str) -> None:
        threading.Thread(target=self._end_when_abandoned, args=(session_id,), name="remote-play-abandoned",
                         daemon=True).start()

    def _end_when_abandoned(self, session_id: str) -> None:
        last = time.monotonic()
        while True:
            time.sleep(self.ABANDONED_EVERY_S)
            sess = self.get_session(session_id)
            if sess is None or not sess.running:
                return
            res = sess.send_rpc("stats", timeout=2.0, wait_turn=False)
            now = time.monotonic()
            if isinstance(res, dict) and res.get("ok") and sess.note_quit(res):
                # the PC or console ended it (it slept, it was turned off): its
                # bridge has nothing left to pass on. kept as "playing", nobody
                # else could start it. the reason stays for the page to show
                logger.info("remote play %s: ended by the other side: %s", session_id, sess.quit_reason)
                sess.unavailable_reason = sess.quit_reason
                sess.stop()
                return
            # no answer (busy with another command) says nothing either way
            if not isinstance(res, dict) or not res.get("ok") or res.get("webrtc_connected"):
                last = now
            elif now - last >= self.ABANDONED_S:
                logger.info("remote play %s: nobody connected for %.0f s, ending it", session_id, now - last)
                with contextlib.suppress(ValueError):
                    self.end_session(session_id)
                return

    def _start_session(
        self,
        host_id: str,
        *,
        host_profile_id: int,
        app_id: str | None = None,
        app_title: str = "",
        height: int | None = None,
        screen_height: int | None = None,
        fps: int = 60,
        bitrate_kbps: int | None = None,
        wake: bool = False,
        client_is_lan: bool = True,
        prefer_hevc: bool = False,
        hdr: bool = False,
        audio_channels: int = 2,
        max_kbps: int | None = None,
        login_pin: str | None = None,
        viewer: str = "",
        fresh: bool = False,
        pad_kind: int = 0,
    ) -> dict[str, Any]:
        row = self._get_host_row(host_id)
        if row is None:
            raise ValueError("Remote host not found.")
        if not row.get("paired"):
            raise ValueError("Pair this remote host before starting a stream.")

        kind = str(row["kind"])
        exe: Path | None = bridge_install.resolve_bridge_binary()
        caps = self._bridge_caps(host_id, exe) if exe is not None else {}
        if kind == "chiaki" and not caps.get("chiaki"):
            raise NotImplementedError(NO_PLAYSTATION_REASON if exe is not None else NO_BRIDGE_REASON)

        account_id, creds = self._account_for(row, host_profile_id)
        meta = json.loads(row.get("metadata_json") or "{}")
        is_ps5 = str(meta.get("host_type") or "PS5").upper() != "PS4"
        if kind == "chiaki" and login_pin is not None:
            creds["login_pin"] = self._save_login_pin(host_id, creds, login_pin, account_id)
        effective_hevc = bool(
            prefer_hevc and caps.get("hevc") and (kind != "chiaki" or is_ps5)
        )
        out_h = self._lines(kind, height, screen_height, hevc=effective_hevc, client_is_lan=client_is_lan)
        out_w = (out_h * 16 // 9) & ~1
        want_fps = int(fps or 60)
        out_fps = 60 if want_fps >= 45 else 30
        if kind == "moonlight" and want_fps > 60:
            # what the screen can show, as far as the settings let a PC go. a
            # 144 Hz one gets 120: a frame for each of its own would tear
            most = min(want_fps, int(self.settings.remote_play_fps))
            out_fps = max((v for v in (60, 90, 120) if v <= most), default=60)

        remote_cap: int | None = None
        if not client_is_lan:
            from core.player import hwaccel

            remote_cap = hwaccel.remote_cap_kbps()

        if height or fresh:
            carried = None
            with self._lock:
                self._carries.pop((str(host_id), viewer, client_is_lan), None)
        else:
            # what got through to this screen the last time it was too much
            carried = self._carried(host_id, viewer, client_is_lan)
            max_kbps = min(max_kbps or carried, carried) if carried else max_kbps
        if bitrate_kbps is not None:
            out_br = max(1000, min(150_000, int(bitrate_kbps)))
            if max_kbps:
                out_br = min(out_br, max(5000, int(max_kbps)))
            if not client_is_lan:
                from core.games.settings import DEFAULT_REMOTE_PLAY_WAN_CAP_KBPS

                out_br = min(out_br, remote_cap if remote_cap and remote_cap > 0 else DEFAULT_REMOTE_PLAY_WAN_CAP_KBPS)
        else:
            from core.games.settings import resolve_remote_play_bitrate_kbps

            out_br = resolve_remote_play_bitrate_kbps(
                self.settings.remote_play_quality,
                client_is_lan=client_is_lan,
                prefer_hevc=effective_hevc,
                remote_cap_kbps=remote_cap,
                base_kbps=self._stream_base_kbps(out_h),
                fps=out_fps,
                height=out_h,
                device_max_kbps=max_kbps,
            )
        if not height and remote_play_lines_for(out_br, out_h, out_fps) < out_h:
            out_h = remote_play_lines_for(out_br, out_h, out_fps)
            out_w = (out_h * 16 // 9) & ~1
        want_hdr = bool(hdr and effective_hevc and caps.get("hdr") and self.settings.remote_play_hdr)
        want_channels = 2
        if kind == "moonlight" and caps.get("surround") and self.settings.remote_play_surround:
            want_channels = next((n for n in (8, 6) if int(audio_channels or 2) >= n), 2)

        live_info: dict[str, Any] = {}
        ml_http_port = int(row["port"] or ML.DEFAULT_HTTP_PORT)
        ml_uniqueid = str((creds.get("identity") or {}).get("uniqueid") or "0123456789abcdef")
        if wake and kind == "chiaki":
            with contextlib.suppress(Exception):
                self._wake_playstation(host_id, str(row["host"]))
        elif wake and kind == "moonlight":
            live_info = self._wake_moonlight(
                host_id,
                str(row["host"]),
                http_port=ml_http_port,
                uniqueid=ml_uniqueid,
            )

        again: Callable[[int, int], dict[str, Any]] | None = None
        rikey = ""
        rikeyid = 0
        https_port = int(meta.get("https_port") or ML.DEFAULT_HTTPS_PORT)
        chosen_app = app_id
        self._say(host_id, "connecting")

        proc, unavail = self._spawn_bridge(
            kind=kind,
            host_addr=row["host"],
            width=out_w,
            height=out_h,
            fps=out_fps,
            bitrate_kbps=out_br,
            rp_key=str(creds.get("rp_key") or ""),
            regist_key=str(creds.get("regist_key") or ""),
            psn_account_id=str(creds.get("psn_account_id") or ""),
            login_pin=str(creds.get("login_pin") or ""),
            is_ps5=str(meta.get("host_type") or "PS5").upper() != "PS4",
            prefer_hevc=prefer_hevc,
            hdr=want_hdr,
        ) if kind == "chiaki" else (None, None)

        if kind == "moonlight":
            exe = bridge_install.resolve_bridge_binary()
            if exe is None:
                proc, unavail = None, NO_BRIDGE_REASON
            else:
                # Refresh /serverinfo versions + current_game best-effort so Apollo / newer
                # Sunshine protocol features match the live host and already-running apps resume.
                if not live_info:
                    with contextlib.suppress(Exception):
                        live_info = ML.probe_sunshine_host(
                            row["host"],
                            http_port=ml_http_port,
                            uniqueid=ml_uniqueid,
                            timeout=2.0,
                        )
                current_game = int(live_info.get("current_game") or 0)
                if not chosen_app:
                    apps = self.list_apps(host_id)
                    if not apps:
                        raise ML.MoonlightError("No apps configured on this Sunshine/Apollo host.")
                    running_match = (
                        next((a for a in apps if str(a["id"]) == str(current_game)), None)
                        if current_game > 0
                        else None
                    )
                    if running_match is not None:
                        chosen_app = running_match["id"]
                        app_title = app_title or running_match["title"]
                    elif current_game > 0:
                        chosen_app = str(current_game)
                        app_title = app_title or f"App {current_game}"
                    else:
                        chosen_app = apps[0]["id"]
                        app_title = app_title or apps[0]["title"]
                should_resume = current_game > 0 and str(current_game) == str(chosen_app)
                app_version = str(live_info.get("app_version") or meta.get("app_version") or "")
                gfe_version = str(live_info.get("gfe_version") or meta.get("gfe_version") or "")
                codec_support = int(
                    live_info.get("server_codec_mode_support") or meta.get("server_codec_mode_support") or 0
                )
                # asked for HDR, a PC puts its screen in HDR: only one that can
                # send it is
                want_hdr = want_hdr and bool(codec_support & ML.CODEC_HEVC_MAIN10)
                self._say(host_id, "opening")

                def launch(resume: bool, lines: int = out_h, kbps: int = out_br) -> dict[str, Any]:
                    return ML.launch_app(
                        row["host"],
                        creds.get("identity") or {},
                        str(chosen_app),
                        https_port=https_port,
                        pinned_cert_sha256=creds.get("server_cert_sha256"),
                        server_cert_pem=creds.get("server_cert_pem"),
                        width=(lines * 16 // 9) & ~1,
                        height=lines,
                        fps=out_fps,
                        bitrate_kbps=kbps,
                        resume=resume,
                        hdr=want_hdr,
                        audio_channels=want_channels,
                    )
                if caps.get("eases"):
                    again = partial(launch, True)
                try:
                    launched = launch(should_resume)
                except ML.MoonlightError:
                    if not should_resume:
                        raise
                    launched = launch(False)
                rikey = launched["rikey"]
                rikeyid = int(launched["rikeyid"])
                proc, unavail = self._spawn_bridge(
                    kind="moonlight",
                    host_addr=row["host"],
                    width=out_w,
                    height=out_h,
                    fps=out_fps,
                    bitrate_kbps=out_br,
                    rikey=rikey,
                    rikeyid=rikeyid,
                    app_version=app_version,
                    gfe_version=gfe_version,
                    rtsp_url=str(launched.get("session_url") or ""),
                    server_codec_support=codec_support,
                    prefer_hevc=prefer_hevc,
                    hdr=want_hdr,
                    audio_channels=want_channels,
                    pad_kind=pad_kind,
                )
                self._learn_mac(row, creds, https_port)

        sid = f"remote-{uuid.uuid4().hex[:16]}"
        sess = RemoteBridgeSession(
            session_id=sid,
            host_id=host_id,
            kind=kind,
            host_name=str(row["name"]),
            host_addr=str(row["host"]),
            host_profile_id=int(host_profile_id),
            app_id=str(chosen_app) if chosen_app else None,
            app_title=app_title or (f"{meta.get('host_type', 'PS5')} Remote Play" if kind == "chiaki" else ""),
            width=out_w,
            height=out_h,
            fps=out_fps,
            bitrate_kbps=out_br,
            native_bridge=proc is not None,
            unavailable_reason=unavail,
            can_rest=kind == "chiaki" and bool(caps.get("rest")),
            pad_kinds=kind == "moonlight" and bool(caps.get("pad_kinds")),
            eased=carried is not None and out_br >= carried,
            proc=proc,
            _identity=creds.get("identity") if kind == "moonlight" else None,
            _https_port=https_port,
            _pinned_cert_sha256=creds.get("server_cert_sha256") if kind == "moonlight" else None,
            _server_cert_pem=creds.get("server_cert_pem") if kind == "moonlight" else None,
            viewer=viewer,
            client_is_lan=client_is_lan,
            _resume=again,
            on_event=lambda said: self._said(sid, said),
        )
        if proc is not None:
            sess.start_reader()
            # Read initial readiness handshake line from bridge
            try:
                first = sess._answers.get(timeout=self.READY_WAIT_S)
                if first:
                    init_msg = json.loads(first)
                    sess.video_codec = str(init_msg.get("video_codec") or "")
                    sess.hdr = bool(init_msg.get("hdr"))
                    sound = init_msg.get("sound")
                    if isinstance(sound, dict) and int(sound.get("channels") or 2) > 2:
                        sess.sound = sound
                    q_reason = str(init_msg.get("quit_reason") or "").strip()
                    q_code = str(init_msg.get("quit_reason_code") or "").strip()
                    if q_reason:
                        sess.quit_reason = q_reason
                    if q_code:
                        sess.quit_reason_code = q_code
                    if not init_msg.get("ready"):
                        sess.unavailable_reason = init_msg.get("error") or q_reason or "Remote bridge failed to connect upstream."
                        sess.stop()
            except queue.Empty:
                sess.unavailable_reason = f"{sess.host_name} didn't start its stream in time. Try again in a moment."
                sess.stop()
            except ValueError:
                # never left running behind an error: it holds the console
                sess.unavailable_reason = "The remote bridge's answer didn't make sense."
                sess.stop()

        self._forget_gone()
        with self._lock:
            self._sessions[sid] = sess
        if sess.native_bridge and sess.proc is not None:
            self._watch(sid)
        return sess.public()

    # a stream that ended by itself (the PC slept, the console was turned off)
    # is remembered this long: whoever was playing is told why
    GONE_S = 600.0

    def _forget_gone(self) -> None:
        now = time.monotonic()
        with self._lock:
            for sid, s in list(self._sessions.items()):
                if s.running:
                    continue
                if s._gone_at is None:
                    s._gone_at = now
                elif now - s._gone_at > self.GONE_S:
                    del self._sessions[sid]

    def list_sessions(self) -> list[dict[str, Any]]:
        """the streams running now. one that failed to start or ended by itself
        stayed in here for good, a stream nobody could watch"""
        self._forget_gone()
        with self._lock:
            return [s.public() for s in self._sessions.values() if s.running]

    def get_session(self, session_id: str) -> RemoteBridgeSession | None:
        with self._lock:
            return self._sessions.get(str(session_id))

    def webrtc_config(self, session_id: str, *, client_is_lan: bool = False) -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("Remote session not found.")
        return {
            "session_id": session_id,
            "native_host": sess.running,
            **({} if sess.running else {"unavailable_reason": sess.why_not, "reason": "no_bridge"}),
            "ice_servers": self.settings.ice_servers(client_is_lan=client_is_lan),
            # a player that wants surround says so in its offer, in these words
            "sound": sess.sound,
            "webrtc": {
                "signaling_mode": "p2p_connect_ssync",
                "playout_delay_hint_s": 0.0,
                "data_channel": {"label": "soulsync-input", "ordered": False, "maxRetransmits": 0},
            },
        }

    def negotiate_webrtc_offer(
        self,
        session_id: str,
        *,
        sdp: str,
        sdp_type: str = "offer",
        host_header: str = "",
        client_ip: str = "",
        via_cloudflare: bool = False,
    ) -> dict[str, Any]:
        from core.games.stream_network import (
            CLOUDFLARE_GAME_HINT,
            advertise,
            is_lan_client,
            request_address,
            resolve_advertise_address,
            unreachable_hint,
        )

        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("Remote session not found.")
        lan = is_lan_client(client_ip, via_cloudflare=via_cloudflare) if (client_ip or via_cloudflare) else False
        ports = self.settings.stream_udp_ports
        res = sess.send_rpc(
            "webrtc_offer",
            sdp=sdp,
            type=sdp_type,
            ice_servers=self.settings.ice_servers(client_is_lan=lan),
            **({"port_range": list(ports)} if ports else {}),
        )
        if not isinstance(res, dict) or not res.get("ok") or not res.get("sdp"):
            return res
        res = dict(res)
        addr = resolve_advertise_address(
            self.settings.stream_advertise_address,
            host_header,
            client_ip=client_ip,
            via_cloudflare=via_cloudflare,
        )
        res["sdp"] = advertise(str(res["sdp"]), addr, ports)
        if via_cloudflare and not self.settings.turn_urls and not ports:
            res["network_hint"] = CLOUDFLARE_GAME_HINT
        else:
            hint = unreachable_hint(str(res["sdp"]), request_address(host_header) or addr, ports)
            if hint:
                res["network_hint"] = hint
        return res

    def add_webrtc_ice(self, session_id: str, *, candidate: str, mid: str = "") -> dict[str, Any]:
        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("Remote session not found.")
        return sess.send_rpc("webrtc_ice", candidate=candidate, mid=mid)

    def watch_rtc(
        self,
        session_id: str,
        *,
        viewer: str,
        action: str,
        sdp: str = "",
        candidate: str = "",
        mid: str = "",
        host_header: str = "",
        client_ip: str = "",
        via_cloudflare: bool = False,
    ) -> dict[str, Any]:
        """Media-only spectator signaling (no DataChannel, no co-op, no handoff)."""
        from core.games.stream_network import (
            CLOUDFLARE_GAME_HINT,
            advertise,
            is_lan_client,
            request_address,
            resolve_advertise_address,
            unreachable_hint,
        )

        sess = self.get_session(session_id)
        if sess is None:
            raise ValueError("Remote session not found.")
        if action in ("renew", "close"):
            return sess.send_rpc("watch_rtc", viewer=viewer, action=action)
        if action == "ice":
            return sess.send_rpc("watch_rtc", viewer=viewer, action="ice", candidate=candidate, mid=mid)
        lan = is_lan_client(client_ip, via_cloudflare=via_cloudflare) if (client_ip or via_cloudflare) else False
        ports = self.settings.stream_udp_ports
        res = sess.send_rpc(
            "watch_rtc",
            viewer=viewer,
            action="offer",
            sdp=sdp,
            ice_servers=self.settings.ice_servers(client_is_lan=lan),
            **({"port_range": list(ports)} if ports else {}),
        )
        if not isinstance(res, dict) or not res.get("ok") or not res.get("sdp"):
            return res
        res = dict(res)
        addr = resolve_advertise_address(
            self.settings.stream_advertise_address,
            host_header,
            client_ip=client_ip,
            via_cloudflare=via_cloudflare,
        )
        res["sdp"] = advertise(str(res["sdp"]), addr, ports)
        if via_cloudflare and not self.settings.turn_urls and not ports:
            res["network_hint"] = CLOUDFLARE_GAME_HINT
        else:
            hint = unreachable_hint(str(res["sdp"]), request_address(host_header) or addr, ports)
            if hint:
                res["network_hint"] = hint
        return res

    def end_session(self, session_id: str, *, quit_app: bool = False, rest: bool = False) -> dict[str, Any]:
        """rest: a PlayStation goes to rest mode with it"""
        with self._lock:
            sess = self._sessions.pop(str(session_id), None)
        if sess is None:
            raise ValueError("Remote session not found.")
        was_on = sess.running
        sess.stop(quit_app=quit_app, rest=rest)
        if was_on and sess.kind == "chiaki":
            self._ended[str(sess.host_id)] = time.monotonic()
        return {"ended": True, "session_id": session_id}
