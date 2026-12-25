"""Games play sessions, WebRTC signaling, LL-HLS spectating, handoff FSM, co-op & chat API routes."""

from __future__ import annotations

import re
import secrets

from flask import Response, after_this_request, current_app, g, jsonify, request, send_file, session

from core.games.bios import BiosNotReadyError
from core.games.clients import ClientCapabilityError
from core.games.cores import CoreNotInstalledError
from core.games.sessions import (
    QUICK_ACTIONS,
    ConcurrencyLimitError,
    GameDidNotStartError,
    ServerStoppingError,
    SessionNotRunningError,
    SessionPermissionError,
)
from core.permissions import signed_in
from core.connect.device_access import device_playback
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.sessions")

# a browser that never had to sign in, told apart from the others (_screen). a
# cookie of its own: flask's session is written back whole by every request, so
# one that was already on its way would lose it
SCREEN_COOKIE = "soulsync_games_screen"


def _request_net_context() -> tuple[str, str, bool, bool]:
    """Return ``(host_header, client_ip, via_cloudflare, client_is_lan)`` for the current request."""
    from core.connect import public_url
    from core.games.stream_network import is_lan_client

    host_header = str(request.host or "")
    via_cf = public_url.via_cloudflare(request.headers)
    cip = public_url.client_ip(request.remote_addr or "", request.headers)
    return host_header, cip, via_cf, is_lan_client(cip, via_cloudflare=via_cf)


def _central_admin() -> bool | None:
    """the request's admin flag; None outside SoulSync's request context
    (the standalone blueprint tests), where every request sets it"""
    from flask import g, has_request_context

    if not has_request_context() or not hasattr(g, "is_admin"):
        return None
    return bool(g.is_admin)


def _profile_id(body: dict | None = None) -> int:
    """the signed-in profile. A profile_id in the body is honoured only for an
    admin acting for someone: anyone else could start a game as another
    profile (playing on their saves) by naming it"""
    try:
        own = int(get_current_profile_id() or 1)
    except Exception:
        own = 1
    if body and body.get("profile_id") is not None and _central_admin() is not False:
        try:
            return int(body["profile_id"])
        except (TypeError, ValueError):
            return own
    return own


def _screen(*, name_it: bool = False) -> str | None:
    """the device or browser asking, told apart from the others on its profile
    (every kid on "Kids"). A paired device has a row of its own and so has a
    browser that signed in; one that never had to is given a cookie when it
    starts or joins a game (name_it). None: it can't be told apart"""
    device = g.get("device")
    if device:
        return f"device:{device['id']}"
    # a script with a key keeps no cookies: it would be somebody new each time
    if g.get("device_auth") or request.headers.get("X-API-Key") or request.headers.get("Authorization"):
        return None
    if session.get("device_id"):
        return f"browser:{session['device_id']}"
    mark = g.get("games_screen") or request.cookies.get(SCREEN_COOKIE, "")
    if not re.fullmatch(r"[0-9a-f]{32}", mark):
        if not name_it:
            return None
        mark = g.games_screen = secrets.token_hex(16)

        @after_this_request
        def _keep(response):
            response.set_cookie(
                SCREEN_COOKIE, mark, httponly=True, samesite="Lax",
                path=current_app.config.get("SESSION_COOKIE_PATH") or "/",
                secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")),
            )
            return response

    return f"browser:{mark}"


def _control_denied(lib, session_id: str, *, allow_driver: bool = False):
    """a session is stopped or changed by its host, an admin, or (for the
    in-game controls) whoever is driving it; None when allowed"""
    sess = lib.sessions.get_session(session_id)
    if sess is None:
        return jsonify({"error": "session not found"}), 404
    if _central_admin() is not False:
        return None
    pid = _profile_id()
    if int(sess.get("host_profile_id") or 0) == pid:
        return None
    if allow_driver and int(sess.get("driver_profile_id") or 0) == pid:
        return None
    return jsonify({
        "error": "This is someone else's game session.",
        "code": "not_your_session",
    }), 403


def _plays_in(sess: dict, pid: int) -> bool:
    """the host, whoever is driving after a handoff, or a co-op player"""
    if int(sess.get("host_profile_id") or 0) == pid:
        return True
    if int(sess.get("driver_profile_id") or 0) == pid:
        return True
    return any(
        int((slot or {}).get("profile_id") or 0) == pid
        for slot in (sess.get("slots") or {}).values()
    )


def _stream_denied(lib, session_id: str):
    """the play stream carries the input channel as well as the picture, so
    it is the players' (and an admin's) alone: a session id is listed to
    every watcher, and a watcher who negotiated it could drive the game"""
    sess = lib.sessions.get_session(session_id)
    if sess is None:
        return jsonify({"error": "session not found"}), 404
    if _central_admin() is not False or _plays_in(sess, _profile_id()):
        return None
    return _not_yours("This is someone else's game session.")


def _not_yours(why: str):
    return jsonify({"error": why, "code": "not_your_session"}), 403


def _connect_denied(lib, session_id: str):
    """_stream_denied for a connection being made: a co-op player who dropped
    out has its seat again first"""
    lib.sessions.seat_back(session_id, profile_id=_profile_id(), screen=_screen())
    return _stream_denied(lib, session_id)


def _watch_stream_denied(lib, session_id: str):
    """the watch stream (HLS) holds to what watch/join holds to: games.watch
    and the profile's age rating. a player may always see their own game"""
    sess = lib.sessions.get_session(session_id)
    if sess is None:
        return jsonify({"error": "no live stream for this session"}), 404
    pid = _profile_id()
    if _central_admin() is not False or _plays_in(sess, pid):
        return None
    if not lib.sessions.get_permissions(pid).get("can_watch"):
        return jsonify({"error": "Watching games is turned off for this profile.",
                        "code": "watch_denied"}), 403
    if not _watch_rating_ok(lib, sess):
        return jsonify({"error": "This game exceeds this profile's maximum age rating.",
                        "code": "rating_restricted"}), 403
    return None


def public_session(sess: dict | None) -> dict | None:
    """a session as anyone may see it. which devices are in it stays here: each
    seat only says whether it's the one asking (here)"""
    from . import art_url

    if sess is None:
        return None
    out = dict(sess)
    out["boxart_url"] = art_url(out.pop("boxart_path", None))
    mine = _screen()
    seats = {}
    for n, player in (out.get("slots") or {}).items():
        screen = player.get("screen")
        seats[n] = {k: v for k, v in player.items() if k != "screen"}
        if screen and mine:
            seats[n]["here"] = screen == mine
    out["slots"] = seats
    out["viewers"] = [{k: v for k, v in w.items() if k != "screen"} for w in out.get("viewers") or []]
    return out


def _watch_rating_ok(lib, sess: dict) -> bool:
    """may this profile see / watch a live session of this game: spectating
    needs no Games access, but a profile's age-rating limit still holds"""
    from . import current_games_rating_cap, game_rating_allowed

    cap = current_games_rating_cap()
    if cap is None:
        return True
    meta = lib.db.get_metadata(int(sess.get("game_id") or 0)) or {}
    return game_rating_allowed(meta.get("age_rating"), cap)


def register_routes(bp):
    @bp.route("/sessions", methods=["GET"])
    @device_playback
    @signed_in
    def games_sessions_list():
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        active_only = (request.args.get("active") or "1").strip().lower() not in ("0", "false", "no")
        # anyone can see live games (Watching now), within their age rating
        sessions = [
            public_session(s) for s in lib.sessions.list_sessions(active_only=active_only)
            if _watch_rating_ok(lib, s)
        ]
        return jsonify({
            "sessions": sessions,
            "server_load": lib.sessions.server_load_summary(),
        })

    @bp.route("/sessions/start", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_start():
        from . import (
            current_games_rating_cap,
            game_rating_allowed,
            games_access_gate,
            get_games_library,
            json_object_body,
            setup_gate,
        )

        denied = games_access_gate()
        if denied is not None:
            return denied
        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            game_id = int(body.get("game_id"))
        except (TypeError, ValueError):
            return jsonify({"error": "a numeric game_id is required"}), 400
        cap = current_games_rating_cap()
        if cap is not None:
            meta = lib.game_metadata(game_id)
            if not game_rating_allowed((meta or {}).get("age_rating"), cap):
                return jsonify({
                    "error": "This game exceeds this profile's maximum age rating.",
                    "code": "rating_restricted",
                }), 403
        try:
            res = lib.sessions.start_session(
                game_id,
                host_profile_id=_profile_id(body),
                client_kind=str(body.get("client_kind") or "desktop"),
                instant_resume=bool(body.get("instant_resume", True)),
                screen=_screen(name_it=True),
            )
        except ClientCapabilityError as exc:
            return jsonify({"error": str(exc), "code": "client_excluded"}), 403
        except SessionPermissionError as exc:
            return jsonify({"error": str(exc), "code": "permission_denied"}), 403
        except ConcurrencyLimitError as exc:
            # what's running, so the page can offer to park or end one right there
            me = _profile_id(body)
            admin = _central_admin() is not False
            running = [
                {
                    "id": s["id"],
                    "game_id": s["game_id"],
                    "game_name": s.get("game_name"),
                    "system_code": s.get("system_code"),
                    "started_at": s.get("started_at"),
                    "state": s.get("state"),
                    "mine": int(s.get("host_profile_id") or 0) == me,
                    "can_control": admin or int(s.get("host_profile_id") or 0) == me,
                }
                for s in lib.sessions.list_sessions(active_only=True)
            ]
            return jsonify({"error": str(exc), "code": "concurrency_limit", "sessions": running}), 429
        except SessionNotRunningError as exc:
            return jsonify({"error": str(exc), "code": "not_running"}), 409
        except GameDidNotStartError as exc:
            return jsonify({"error": str(exc), "code": exc.code}), 503
        except ServerStoppingError as exc:
            # like the server that's still starting: come back in a moment
            return jsonify({"error": str(exc)}), 503, {"Retry-After": "2"}
        except CoreNotInstalledError as exc:
            return jsonify({
                "error": str(exc),
                "code": "core_missing",
                "core_id": exc.core_id,
                "system": exc.system_code,
                "settings_route": "/games/settings",
            }), 409
        except BiosNotReadyError as exc:
            return jsonify({
                "error": str(exc),
                "code": "bios_missing",
                "system": exc.system_code,
                "bios": exc.checklist,
                "settings_route": "/games/settings",
            }), 409
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        return jsonify({
            "session": public_session(res["session"]),
            "resumed_from": res["resumed_from"],
            "toast": res["toast"],
            "encode": res["encode"],
            "ice_servers": res["ice_servers"],
            "webrtc": res["webrtc"],
        }), 201

    @bp.route("/sessions/<session_id>", methods=["GET"])
    @device_playback
    @signed_in
    def games_session_get(session_id: str):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        # the list leaves out what a profile may not watch; so does one session
        denied = _watch_stream_denied(lib, session_id)
        if denied is not None:
            return denied
        sess = lib.sessions.get_session(session_id)
        if sess is None:
            return jsonify({"error": "session not found"}), 404
        return jsonify({
            "session": public_session(sess),
            "current_profile_id": _profile_id(),
            "quick_actions": list(QUICK_ACTIONS),
        })

    @bp.route("/sessions/<session_id>/pause", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_pause(session_id: str):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        try:
            return jsonify({"session": public_session(lib.sessions.pause_or_park(session_id, park=False))})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @bp.route("/sessions/<session_id>/resume", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_resume(session_id: str):
        """a paused game goes on where it stopped"""
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        try:
            return jsonify({"session": public_session(lib.sessions.resume_session(session_id))})
        except SessionNotRunningError as exc:
            return jsonify({"error": str(exc), "code": "not_running"}), 409
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @bp.route("/sessions/<session_id>/park", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_park(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        denied = _control_denied(lib, session_id)
        if denied is not None:
            return denied
        try:
            return jsonify({"session": public_session(lib.sessions.pause_or_park(
                session_id, park=True, left_early=body.get("left_early") is True))})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @bp.route("/sessions/<session_id>/end", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_end(session_id: str):
        from . import get_games_library, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id)
        if denied is not None:
            return denied
        try:
            return jsonify({"session": public_session(lib.sessions.end_session(session_id))})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404

    @bp.route("/sessions/<session_id>/disc", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_swap_disc(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            sess = lib.sessions.swap_disc(session_id, int(body.get("disc_index", 0)))
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"session": public_session(sess)})

    @bp.route("/sessions/<session_id>/input", methods=["POST"])
    @signed_in
    def games_session_input(session_id: str):
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        try:
            raw_axes = list(body.get("axes") or ())[:4]
            axes = tuple(max(-32768, min(32767, int(a))) for a in raw_axes + [0] * (4 - len(raw_axes)))
            numbers = {k: int(body.get(k, d)) for k, d in (
                ("slot", 1), ("buttons_mask", 0), ("axis_held_ms", 0), ("seq", 1), ("epoch", 1))}
        except (TypeError, ValueError):
            return jsonify({"error": "slot, buttons_mask, axes, seq and epoch must be numbers"}), 400
        try:
            res = get_games_library().sessions.process_input_packet(
                session_id, profile_id=_profile_id(body), axes=axes, **numbers,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        if "session" in res:
            res = {**res, "session": public_session(res["session"])}
        return jsonify(res)

    @bp.route("/sessions/<session_id>/save-state", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_save_state(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        sess = lib.sessions.get_session(session_id)
        if sess is None:
            return jsonify({"error": "session not found"}), 404
        # saving writes into the host's saves: the host, whoever drives, an admin
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        try:
            slot = int(body.get("slot", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "slot must be a number"}), 400
        host = lib.sessions.get_host(session_id)
        if host is None or host.has_stopped:
            return jsonify({"error": "This game isn't running any more.", "code": "not_running"}), 409
        payload = host.capture_state_bytes()
        if not payload:
            return jsonify({"error": "No save state available. Save in game before exiting."}), 409
        saved = lib.saves.save_state(
            profile_id=int(sess["host_profile_id"]),
            game_id=int(sess["game_id"]),
            core_id=sess["core_id"],
            core_version_hash=sess["core_version_hash"],
            payload=payload,
            kind="manual",
            slot=slot,
            session_id=session_id,
            label=str(body.get("label") or f"Slot {slot}"),
        )
        return jsonify({
            "state": {
                "id": saved["id"],
                "slot": saved["slot"],
                "core_id": saved["core_id"],
                "core_version_hash": saved["core_version_hash"],
                "label": saved["label"],
                "size": saved["size"],
                "created_at": saved["created_at"],
            }
        }), 201

    @bp.route("/sessions/<session_id>/load-state", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_load_state(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        sess = lib.sessions.get_session(session_id)
        if sess is None:
            return jsonify({"error": "session not found"}), 404
        # the app loads "what's in the slot", the web player one state of its list
        by_slot = "slot" in body
        try:
            state_id = int(body["slot"] if by_slot else body.get("state_id"))
        except (TypeError, ValueError):
            return jsonify({"error": "a numeric slot or state_id is required"}), 400
        pid, gid = int(sess["host_profile_id"]), int(sess["game_id"])
        if by_slot:
            state_id = lib.saves.state_in_slot(pid, gid, state_id)
            if state_id is None:
                return jsonify({"error": "Nothing is saved in this slot yet."}), 404
        res = lib.saves.load_state_checked(
            state_id,
            current_core_id=sess["core_id"],
            current_core_version_hash=sess["core_version_hash"],
            profile_id=pid,
            game_id=gid,
        )
        res = lib.sessions.load_into_host(session_id, res)
        if by_slot and not res["loaded"]:
            # app 1.0.20 and older read only the status
            return jsonify({**res, "error": res.get("error") or res.get("toast")}), 409
        return jsonify(res)

    @bp.route("/sessions/<session_id>/telemetry", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_telemetry(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        denied = _stream_denied(lib, session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            telemetry = lib.sessions.update_telemetry(session_id, body)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"telemetry": telemetry})

    # ── Handoff FSM routes (§8) ─────────────────────────────────────────
    @bp.route("/sessions/<session_id>/help", methods=["POST"])
    @signed_in
    def games_session_help(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            sess = lib.sessions.open_help(session_id, requester_profile_id=_profile_id(body))
        except SessionPermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"session": public_session(sess)})

    @bp.route("/sessions/<session_id>/ping", methods=["GET"])
    @device_playback
    @signed_in
    def games_session_ping(session_id: str):
        from . import get_games_library

        denied = _watch_stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        resp = jsonify({"ok": True})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.route("/sessions/<session_id>/preflight/start", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_preflight_start(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            sess = lib.sessions.begin_preflight(
                session_id,
                guest_profile_id=_profile_id(body),
                client_kind=str(body.get("client_kind") or "desktop"),
            )
        except (ClientCapabilityError, SessionPermissionError) as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"session": public_session(sess)})

    @bp.route("/sessions/<session_id>/preflight/complete", methods=["POST"])
    @signed_in
    def games_session_preflight_complete(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            res = lib.sessions.complete_preflight(
                session_id,
                guest_profile_id=_profile_id(body),
                controller_confirmed=bool(body.get("controller_confirmed")),
                rtt_ms=float(body.get("rtt_ms", 20.0)),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({**res, "session": public_session(res["session"])})

    @bp.route("/sessions/<session_id>/return-control", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_return_control(session_id: str):
        from . import get_games_library

        sessions = get_games_library().sessions
        sess = sessions.get_session(session_id)
        if not sess:
            return jsonify({"error": "Session not found"}), 404
        if _profile_id() not in (sess["driver_profile_id"], sess["host_profile_id"]):
            return jsonify({"error": "Only the driver or host can return control."}), 403
        updated = sessions.guest_disconnect(session_id, guest_profile_id=sess["driver_profile_id"])
        return jsonify({"session": public_session(updated)})

    @bp.route("/sessions/<session_id>/idle-check", methods=["POST"])
    @signed_in
    def games_session_idle_check(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            res = lib.sessions.check_guest_idle(
                session_id,
                idle_seconds=float(body.get("idle_seconds", 0)),
                host_present=bool(body.get("host_present", True)),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({**res, "session": public_session(res["session"])})

    @bp.route("/sessions/<session_id>/insurance/restore", methods=["POST"])
    @signed_in
    def games_session_insurance_restore(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        denied = _control_denied(lib, session_id, allow_driver=True)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            res = lib.sessions.restore_insurance(
                session_id,
                host_profile_id=_profile_id(body),
                index=int(body.get("index", 0)),
            )
        except SessionPermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify(res)

    # ── Co-op & Spectating routes (§8, §10) ─────────────────────────────
    @bp.route("/sessions/<session_id>/coop/join", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_coop_join(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            res = lib.sessions.join_coop_slot(
                session_id,
                profile_id=_profile_id(body),
                slot=int(body["slot"]) if body.get("slot") is not None else None,
                client_kind=str(body.get("client_kind") or "desktop"),
                local=bool(body.get("local", False)),
                screen=_screen(name_it=True),
            )
        except (ClientCapabilityError, SessionPermissionError) as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"slot": res["slot"], "session": public_session(res["session"])})

    @bp.route("/sessions/<session_id>/coop/leave", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_coop_leave(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            sess = lib.sessions.leave_coop_slot(
                session_id,
                slot=int(body.get("slot", 2)),
                actor_profile_id=_profile_id(body),
                screen=_screen(),
            )
        except SessionPermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"session": public_session(sess)})

    @bp.route("/sessions/<session_id>/watch/join", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_watch_join(session_id: str):
        from . import get_games_library, json_object_body, setup_gate

        lib = get_games_library()
        gate = setup_gate(lib)
        if gate is not None:
            return gate
        sess = lib.sessions.get_session(session_id)
        if sess is not None and not _watch_rating_ok(lib, sess):
            return jsonify({
                "error": "This game exceeds this profile's maximum age rating.",
                "code": "rating_restricted",
            }), 403
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            _, _, _, client_is_lan = _request_net_context()
            res = lib.sessions.join_watcher(
                session_id,
                profile_id=_profile_id(body),
                client_kind=str(body.get("client_kind") or "desktop"),
                prefer_rtc=body.get("prefer_rtc") is True,
                client_is_lan=client_is_lan,
                screen=_screen(name_it=True),
            )
        except SessionPermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({**res, "session": public_session(res["session"])})

    @bp.route("/sessions/<session_id>/watch/rtc", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_watch_rtc(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        body, err = json_object_body()
        if err is not None:
            return err
        action = body.get("action")
        token = body.get("token")
        if (action not in ("offer", "renew", "close", "ice") or not isinstance(token, str)
                or len(token) != 32 or not token.isalnum()):
            return jsonify({"error": "Invalid watch request"}), 400
        host = lib.sessions.get_host(session_id)
        if not host or not host.watch_rtc:
            return jsonify({"ok": False}), 404
        pid = _profile_id()
        viewer = f"{pid}:{token}"
        if action == "close":
            return jsonify(host.send_rpc("watch_rtc", viewer=viewer, action="close"))
        sess = lib.sessions.get_session(session_id)
        if (not sess or not lib.sessions.get_permissions(pid).get("can_watch")
                or not _watch_rating_ok(lib, sess)
                or not any(v["profile_id"] == pid and v.get("screen") == _screen()
                           and v.get("transport") == "webrtc" for v in sess["viewers"])):
            host.send_rpc("watch_rtc", viewer=viewer, action="close")
            return jsonify({"error": "Watching this game is not allowed."}), 403
        lib.sessions.watcher_seen(session_id, pid, screen=_screen())
        if action == "renew":
            return jsonify(host.send_rpc("watch_rtc", viewer=viewer, action="renew"))
        if action == "ice":
            candidate = str(body.get("candidate") or "")
            mid = str(body.get("sdpMid") or body.get("mid") or "")
            if not candidate or len(candidate) > 4096:
                return jsonify({"ok": True})
            return jsonify(host.send_rpc("watch_rtc", viewer=viewer, action="ice",
                                         candidate=candidate, mid=mid))
        sdp = body.get("sdp")
        if not isinstance(sdp, str) or not sdp or len(sdp) > 65536 or "m=application" in sdp:
            return jsonify({"error": "Expected a media-only offer"}), 400
        from core.games.stream_network import request_address

        host_header, client_ip, via_cf, client_is_lan = _request_net_context()
        ports = lib.sessions.settings.stream_udp_ports
        res = host.send_rpc("watch_rtc", viewer=viewer, action="offer", sdp=sdp,
                            ice_servers=lib.sessions.settings.ice_servers(client_is_lan=client_is_lan),
                            **({"port_range": list(ports)} if ports else {}))
        return jsonify(lib.sessions.reachable_answer(
            res,
            request_address(host_header),
            host_header=host_header,
            client_ip=client_ip,
            via_cloudflare=via_cf,
        ))

    @bp.route("/sessions/<session_id>/watch/leave", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_watch_leave(session_id: str):
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        try:
            sess = get_games_library().sessions.leave_watcher(
                session_id, profile_id=_profile_id(body), screen=_screen()
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify({"session": public_session(sess)})

    @bp.route("/sessions/<session_id>/webrtc/ice-config", methods=["GET"])
    @device_playback
    @signed_in
    def games_session_webrtc_config(session_id: str):
        from . import get_games_library

        denied = _connect_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        try:
            _, _, _, client_is_lan = _request_net_context()
            cfg = get_games_library().sessions.webrtc_config(session_id, client_is_lan=client_is_lan)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify(cfg)

    @bp.route("/sessions/<session_id>/webrtc/offer", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_webrtc_offer(session_id: str):
        from . import get_games_library, json_object_body

        denied = _connect_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        sdp = str(body.get("sdp") or "")
        sdp_type = str(body.get("type") or "offer")
        # the Android app asks for its sound in a stream of its own (no lip sync)
        audio_sync = body.get("audio_sync") is not False
        if not sdp:
            return jsonify({"error": "sdp is required"}), 400
        try:
            from core.games.stream_network import request_address

            host_header, client_ip, via_cf, _ = _request_net_context()
            res = get_games_library().sessions.negotiate_webrtc_offer(
                session_id, sdp=sdp, sdp_type=sdp_type, audio_sync=audio_sync,
                profile_id=_profile_id(),
                native_sync=body.get("native_sync") is True and audio_sync,
                pixel_scale=body.get("pixel_scale") is True,
                # the address this device reached SoulSync at, for the stream's own (#2852)
                client_address=request_address(host_header),
                host_header=host_header,
                client_ip=client_ip,
                via_cloudflare=via_cf,
                screen=_screen(),
            )
        except SessionPermissionError as exc:
            return _not_yours(str(exc))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        status_code = 200 if res.get("ok") else (503 if res.get("simulated") else 400)
        return jsonify(res), status_code

    @bp.route("/sessions/<session_id>/webrtc/ice", methods=["POST"])
    @device_playback
    @signed_in
    def games_session_webrtc_ice(session_id: str):
        from . import get_games_library, json_object_body

        denied = _stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            res = get_games_library().sessions.add_webrtc_ice(
                session_id,
                profile_id=_profile_id(),
                candidate=str(body.get("candidate") or ""),
                mid=str(body.get("sdpMid") or body.get("mid") or ""),
                screen=_screen(),
            )
        except SessionPermissionError as exc:
            return _not_yours(str(exc))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        return jsonify(res)

    @bp.route("/sessions/<session_id>/hls/index.m3u8", methods=["GET"])
    @device_playback
    @signed_in
    def games_session_hls_manifest(session_id: str):
        from . import get_games_library

        denied = _watch_stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        host = get_games_library().sessions.get_host(session_id)
        if host is None:
            return jsonify({"error": "no live stream for this session"}), 404
        get_games_library().sessions.watcher_seen(session_id, _profile_id(), hls=True, screen=_screen())
        playlist = host.hls_playlist_m3u8()
        if playlist is None:
            return jsonify({"error": "Stream starting"}), 503, {"Retry-After": "1", "Cache-Control": "no-store"}
        resp = Response(playlist, mimetype="application/vnd.apple.mpegurl")
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return resp

    @bp.route("/sessions/<session_id>/hls/<filename>", methods=["GET"])
    @device_playback
    @signed_in
    def games_session_hls_segment(session_id: str, filename: str):
        from . import get_games_library

        denied = _watch_stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        host = get_games_library().sessions.get_host(session_id)
        if host is None:
            return jsonify({"error": "no live stream for this session"}), 404
        seg_path = host.resolve_hls_segment(filename)
        if seg_path is None:
            return jsonify({"error": "HLS segment not found"}), 404
        mime = "video/mp4" if filename.endswith(".mp4") else "video/iso.segment"
        resp = send_file(seg_path, mimetype=mime, conditional=False)
        resp.headers["Cache-Control"] = "no-cache, max-age=0"
        return resp

    @bp.route("/sessions/<session_id>/chat", methods=["GET"])
    @signed_in
    def games_session_chat_list(session_id: str):
        from . import get_games_library

        # a session's chat is for those who may be in it: players and watchers
        denied = _watch_stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        return jsonify({
            "messages": get_games_library().sessions.list_chat(session_id),
            "quick_actions": list(QUICK_ACTIONS),
        })

    @bp.route("/sessions/<session_id>/chat", methods=["POST"])
    @signed_in
    def games_session_chat_post(session_id: str):
        from . import get_games_library, json_object_body

        denied = _watch_stream_denied(get_games_library(), session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        try:
            msg = get_games_library().sessions.post_chat(
                session_id,
                _profile_id(body),
                str(body.get("body") or ""),
                kind=str(body.get("kind") or "message"),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"message": msg}), 201
