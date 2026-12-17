"""game streams as server activity: every live game session (core/games/
sessions.py) -> the shared session shape, plus stop.

a game is soulsync's own stream, so it sits beside the player's screens
under the soulsync server. what's known: who started it and on what kind of
device, the game and its system, the box art, the session's state, and the
host's own live numbers (emulating fps against the game's, sending fps,
encoder, gpu, the bitrate it sends at).

stop is the player's own exit: GamesSessionManager.end_session, the call
behind POST /api/games/sessions/<id>/end. it saves Instant Resume from the
running core and stops the host the way the host stops on exit (its stop
rpc writes the memory card / sram), so a stopped game picks up where it was.
there is no second way to kill a game here.

game streams stay out of the play log: they have no duration, no file and
no history page yet.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import core.server_activity as sa

logger = sa.logger

PREFIX = "game:"
KIND = "game"
_DEVICE = {"desktop": "Web player", "android_phone": "Android phone", "android_tv": "Android TV"}
_LIVE_STATES = ("playing", "paused")


def _library():
    """the games library if this server has opened it, else None. never opens
    it: a server that never played a game has no game streams, and server
    activity must not start the games side to find that out"""
    try:
        from api.games import peek_games_library
        return peek_games_library()
    except Exception:   # noqa: BLE001 - no games side, no game streams
        logger.debug("games library unavailable", exc_info=True)
        return None


def _manager():
    lib = _library()
    return getattr(lib, "sessions", None) if lib is not None else None


def is_active() -> bool:
    """any game with a host behind it now (memory only)"""
    m = _manager()
    try:
        return bool(m is not None and m.hosted_count())
    except Exception:   # noqa: BLE001
        return False


def system_label(code: str, name: str = "") -> str:
    """the short name people say: PS2, SNES, Genesis, GameCube"""
    try:
        from core.games.systems import get_system_spec
        spec = get_system_spec(code)
    except Exception:   # noqa: BLE001
        spec = None
    if spec is not None and spec.aliases:
        return spec.aliases[0]
    return str(code or "").upper() or str(name or "")


def encoder_label(encoder: Any) -> Optional[str]:
    """h264_nvenc -> NVENC, libx264 -> x264 (CPU)"""
    raw = str(encoder or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low in ("libx264", "x264", "libopenh264", "openh264"):
        return "x264 (CPU)" if "x264" in low else "OpenH264 (CPU)"
    return raw.replace("h264_", "").upper()


def gpu_label(renderer: Any) -> Optional[str]:
    """the host's renderer string -> the gpu's name, or Software"""
    raw = str(renderer or "").strip()
    if not raw:
        return None
    if raw.lower() == "software":
        return "Software"
    return raw.split(" / ")[0].replace("/PCIe/SSE2", "").strip() or None


def _fps(v: Any) -> Optional[float]:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return round(n, 1) if n >= 0 else None


def _num(v: Any) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def stats_line(stats: Dict[str, Any]) -> Optional[str]:
    """the card's one line, like a video's transcode line:
    '59.9 of 60 fps · sending 59.9 · NVENC · RTX 3080'"""
    bits: List[str] = []
    emu, target, sent = stats.get("emu_fps"), stats.get("target_fps"), stats.get("sent_fps")
    if emu is not None and target:
        bits.append(f"{_num(emu)} of {_num(round(float(target), 1))} fps")
    elif emu is not None:
        bits.append(f"{_num(emu)} fps")
    if sent is not None:
        bits.append(f"sending {_num(sent)}")
    for x in (stats.get("encoder"), stats.get("gpu")):
        if x:
            bits.append(str(x))
    return " · ".join(bits) or None


def _epoch(stamp: Any) -> Optional[float]:
    """sqlite's CURRENT_TIMESTAMP (utc, 'YYYY-MM-DD HH:MM:SS') -> unix seconds"""
    text = str(stamp or "").strip().replace("T", " ").rstrip("Z")
    if not text:
        return None
    try:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def _state(sess: Dict[str, Any], host: Optional[Dict[str, Any]]) -> str:
    if str(sess.get("state")) == "paused" or (host or {}).get("paused"):
        return "paused"
    if (host or {}).get("waiting_for_viewer"):
        return "waiting"
    return "playing"


def normalize(sess: Dict[str, Any], *, host: Optional[Dict[str, Any]] = None, server_name: str = "SoulSync",
              profile: Optional[Dict[str, Any]] = None, boxart_url: Optional[str] = None) -> Dict[str, Any]:
    """one game session (GamesSessionManager.get_session) and the host's
    numbers -> the shared session dict. pure."""
    sid = str(sess.get("id") or "")
    key = f"{PREFIX}{sid}"
    code = str(sess.get("system_code") or "")
    system = system_label(code, str(sess.get("system_name") or ""))
    title = str(sess.get("game_name") or "Game")
    pid = int(sess.get("host_profile_id") or 0)
    who = profile or {}
    avatar = who.get("avatar_url")
    client = str(sess.get("host_client_kind") or "desktop")
    device = _DEVICE.get(client, client.replace("_", " ").title())
    h = host or {}
    stats = {
        "emu_fps": _fps(h.get("emu_fps")),
        "target_fps": _fps(h.get("target_fps")),
        "sent_fps": _fps(h.get("sent_fps")),
        "encoder": encoder_label(h.get("encoder")),
        "gpu": gpu_label(h.get("renderer")),
        "bitrate_kbps": int(h["bitrate_kbps"]) if isinstance(h.get("bitrate_kbps"), (int, float)) else None,
        "frame_ms": h.get("frame_ms"),
        "frame_budget_ms": h.get("frame_budget_ms"),
        "frames_skipped": h.get("frames_skipped"),
    }
    state = _state(sess, host)
    # under 90% of the game's own rate while it runs: the server can't keep up
    slow = bool(state == "playing" and stats["emu_fps"] is not None and stats["target_fps"]
                and stats["emu_fps"] < 0.9 * stats["target_fps"])
    discs = int(sess.get("disc_count") or 1)
    disc = f"Disc {int(sess.get('active_disc_index') or 0) + 1} of {discs}" if discs > 1 else None
    started = _epoch(sess.get("started_at"))
    kbps = stats["bitrate_kbps"] or 0
    thumb = boxart_url or ""
    return {
        "id": key,
        "server": "soulsync",
        "server_name": server_name,
        "session_key": key,
        "kind": KIND,
        "activity": "gaming",
        "state": state,
        "title": title, "subtitle": system, "year": None,
        "show": None, "music": None, "book": None, "channel": None,
        "game": {
            "id": int(sess.get("game_id") or 0),
            "system": system,
            "system_code": code,
            "system_name": str(sess.get("system_name") or "") or None,
            "core": str(sess.get("core_id") or "") or None,
            "disc": disc,
            "players": len(sess.get("slots") or {}) or 1,
            "watchers": int(sess.get("viewer_count") or 0),
            "native": host is not None,
            "slow": slow,
            "stats": stats,
            "line": stats_line(stats),
        },
        "thumb": thumb, "art": thumb, "image": None, "backdrop": None,
        "duration_ms": 0, "offset_ms": 0, "progress_pct": 0,
        "user": str(who.get("name") or "Someone"),
        "user_id": str(pid),
        "user_avatar": avatar if isinstance(avatar, str) and (
            avatar.startswith("/api/") or avatar.startswith(("https://", "http://"))) else None,
        "player": {"product": "SoulSync Games", "version": None, "platform": device,
                   "platform_version": None, "device": device, "model": None, "name": None},
        "connection": {"ip": None, "public_ip": None, "remote": False, "secure": None, "relayed": None,
                       "location": None},
        "bandwidth_kbps": kbps,
        "playback": {"method": None, "method_label": None, "video": None, "audio": None, "subtitles": None,
                     "container": {"source": None, "stream": None, "changed": False},
                     "bitrate_kbps": {"source": None, "stream": kbps or None},
                     "summary": {"quality": None, "change": None}},
        "reason": None,
        "transcoder": None,
        # the stop sheet's own words: a game saves before it stops
        "controls": {"stop": True, "message": False, "stop_note": None},
        "keys": {"rating_key": str(sess.get("game_id") or "") or None, "parent_key": None,
                 "grandparent_key": None},
        "link": {"kind": "game", "id": int(sess.get("game_id") or 0), "system": code, "source": "library"}
        if sess.get("game_id") else None,
        "started_at": started,
        "paused_ms": 0, "pause_count": 0, "buffering_ms": 0,
        "play_key": None, "group_key": None,
    }


def sessions(server_name: str = "SoulSync") -> List[Dict[str, Any]]:
    """every live game stream, newest first. [] when no game has a host,
    without touching the games database"""
    m = _manager()
    if m is None:
        return []
    try:
        if not m.hosted_count():
            return []
        rows = m.list_sessions(active_only=True)
    except Exception:   # noqa: BLE001 - one broken games db never blanks the view
        logger.debug("game sessions unavailable", exc_info=True)
        return []
    from core.server_activity import soulsync as ss
    who = ss._profiles()
    try:
        from api.games import art_url
    except Exception:   # noqa: BLE001
        art_url = None
    out: List[Dict[str, Any]] = []
    for row in rows:
        try:
            if str(row.get("state")) not in _LIVE_STATES:
                continue
            host = m.recent_host_stats(str(row["id"]))
            boxart = art_url(row.get("boxart_path")) if art_url else None
            out.append(normalize(row, host=host, server_name=server_name,
                                 profile=who.get(int(row.get("host_profile_id") or 0)),
                                 boxart_url=boxart))
        except Exception:   # noqa: BLE001 - one odd session never blanks the view
            logger.debug("game session normalize failed", exc_info=True)
    return out


def stop(key: str) -> Dict[str, Any]:
    """end the game the way its player's Exit does (end_session: Instant
    Resume saved, the host stopped through its own stop so the memory card
    is written). the player sees the session end on its next poll."""
    sid = key[len(PREFIX):] if key.startswith(PREFIX) else ""
    gone = {"ok": False, "error": "that stream is no longer active"}
    if not sid:
        return gone
    m = _manager()
    if m is None:
        return gone
    sess = m.get_session(sid)
    if sess is None or str(sess.get("state")) not in _LIVE_STATES:
        return gone
    try:
        m.end_session(sid)
    except ValueError:
        return gone
    logger.info("game session %s ended from server activity", sid[:8])
    return {"ok": True, "message_shown": False}
