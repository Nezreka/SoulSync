"""Remote game streaming routes: PC/Steam (Moonlight/Sunshine) & PS5/PS4 (Chiaki)."""

from __future__ import annotations

from flask import jsonify, request

from core.connect.device_access import device_playback
from core.games.chiaki_protocol import ChiakiError
from core.games.moonlight_protocol import MoonlightError
from core.games.remote_hosts import HostInUse
from core.permissions import signed_in
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.remote")


def _number(body: dict, name: str) -> int | None:
    """a whole number of a request's body; None when it isn't sent"""
    if not body.get(name):
        return None
    try:
        return int(body[name])
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} has to be a number.") from None


def _central_admin() -> bool | None:
    from flask import g, has_request_context

    if not has_request_context() or not hasattr(g, "is_admin"):
        return None
    return bool(g.is_admin)


def _profile_id() -> int:
    try:
        return int(get_current_profile_id() or 1)
    except Exception:
        return 1


def _is_admin() -> bool:
    """an admin in a browser, or an admin's own paired tv or phone. a device is
    never an admin anywhere else (web_server's _device_token_gate): here it
    only means it may play, and only the routes marked @remote_driver ask"""
    from flask import g

    from core.profile_context import is_admin_request

    if not g.get("device_auth"):
        return bool(is_admin_request())
    pid = _profile_id()
    if pid == 1:
        return True
    from database.music_database import get_database

    return bool((get_database().get_profile(pid) or {}).get("is_admin"))


def _may_drive(host_id: str | None = None) -> bool:
    """may this person play the console (any one, without an id)? admins may,
    and whoever an admin shared it with. from a tv or phone only while "Play on
    TV and phone apps" is on"""
    from flask import g

    from . import get_games_library

    lib = get_games_library()
    if g.get("device_auth") and (not g.get("device") or not lib.settings.remote_play_devices):
        return False
    return _is_admin() or lib.remote_hosts.may_play(_profile_id(), host_id)


def remote_driver(view_fn):
    """whoever may play the console the route names, by its id or by one of its
    sessions (see _may_drive). playing only: pairing, sharing, adding, removing
    and installing stay @admin_only"""
    import functools

    @functools.wraps(view_fn)
    def wrapper(*args, **kwargs):
        host_id = kwargs.get("host_id")
        if host_id is None and kwargs.get("session_id"):
            from . import get_games_library

            sess = get_games_library().remote_hosts.get_session(kwargs["session_id"])
            host_id = sess.host_id if sess is not None else None
        if not _may_drive(host_id):
            return jsonify({"success": False, "error": "This isn't shared with your profile.",
                            "code": "remote_play_admin_only"}), 403
        return view_fn(*args, **kwargs)
    wrapper._soulsync_access = ("signed_in", None)
    return wrapper


def _profile_names() -> dict[int, str]:
    from database.music_database import get_database

    return {int(p["id"]): str(p["name"]) for p in get_database().get_all_profiles()}


def _request_net_context() -> tuple[str, str, bool, bool]:
    from core.connect import public_url
    from core.games.stream_network import is_lan_client

    host_header = str(request.host or "")
    via_cf = public_url.via_cloudflare(request.headers)
    cip = public_url.client_ip(request.remote_addr or "", request.headers)
    return host_header, cip, via_cf, is_lan_client(cip, via_cloudflare=via_cf)


def _session_denied(lib, session_id: str, *, ending: bool = False):
    sess = lib.remote_hosts.get_session(session_id)
    if sess is None:
        return jsonify({"error": "remote session not found"}), 404
    if _central_admin() is not False:
        return None
    if int(sess.host_profile_id) == _profile_id() or (ending and _is_admin()):
        return None
    return jsonify({"error": "This is someone else's remote play session.", "code": "not_your_session"}), 403


def register_routes(bp):
    # ── One-click remote bridge binary installer ─────────────────────────
    @bp.route("/remote/bridge", methods=["GET"])
    @admin_only
    def games_remote_bridge_status():
        from core.games import bridge_install

        from . import get_games_library

        return jsonify({**bridge_install.status(),
                        "devices_can_play": get_games_library().settings.remote_play_devices})

    # ── what the tv and phone apps' Games page shows ─────────────────────
    @bp.route("/remote/player", methods=["GET"])
    @device_playback
    @signed_in
    def games_remote_player():
        """the paired consoles and PCs this person may play: {hosts: [{id,
        kind, name, model, can_play, account, playing}]}. nobody else's
        business is an empty list, not an error, and no address or MAC ever
        leaves here. account: who they sign in as, when there's more than one"""
        from core.games import bridge_install

        from . import get_games_library

        if not _may_drive():
            return jsonify({"hosts": []})
        remote = get_games_library().remote_hosts
        hosts = [h for h in remote.list_hosts() if h["paired"] and _may_drive(h["id"])]
        if not hosts:
            return jsonify({"hosts": []})
        bridge = bridge_install.status()
        caps = bridge.get("caps") or {}
        # one that's still loading may well: a start waits for it and finds out
        unknown = bool(caps.get("loading"))
        pid, admin = _profile_id(), _is_admin()
        out = []
        for h in hosts:
            ps = h["kind"] == "chiaki"
            model = str((h.get("metadata") or {}).get("host_type") or "PS5").upper() if ps else "PC"
            card = {"id": h["id"], "kind": h["kind"], "name": h["name"], "model": model,
                    "can_play": bool(bridge.get("installed")) and (unknown or bool(caps.get("chiaki" if ps else "moonlight")))}
            accounts = remote.accounts(h["id"])
            if len(accounts) > 1:
                mine = remote.players(h["id"]).get(pid, "")
                card["account"] = next((a["name"] for a in accounts if a["id"] == mine), accounts[0]["name"])
            on = remote.playing(h["id"])
            if on is not None:
                me = int(on.host_profile_id) == pid
                card["playing"] = {"by": _profile_names().get(int(on.host_profile_id), ""), "me": me,
                                   "title": on.app_title, "since": on.created_at}
                if me or admin:
                    card["playing"]["session_id"] = on.session_id
            out.append(card)
        return jsonify({"hosts": out, "can_manage": admin, "hevc": unknown or bool(caps.get("hevc"))})

    @bp.route("/remote/player/state", methods=["GET"])
    @device_playback
    @signed_in
    def games_remote_player_state():
        """is each one awake, in rest mode or off, and what's running: {states:
        {id: {state, running}}}. apart from the list: asking the consoles takes
        a second, and the cards shouldn't wait for it"""
        from . import get_games_library

        if not _may_drive():
            return jsonify({"states": {}})
        remote = get_games_library().remote_hosts
        resp = jsonify({"states": remote.states(
            [h["id"] for h in remote.list_hosts() if h["paired"] and _may_drive(h["id"])])})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.route("/remote/hosts/<host_id>/apps/<app_id>/art", methods=["GET"])
    @device_playback
    @remote_driver
    def games_remote_app_art(host_id: str, app_id: str):
        """a PC app's own box art, as the PC keeps it"""
        from flask import Response

        from . import get_games_library

        data = get_games_library().remote_hosts.app_art(host_id, app_id)
        kind = ("image/png" if (data or b"").startswith(b"\x89PNG") else
                "image/jpeg" if (data or b"").startswith(b"\xff\xd8") else
                "image/webp" if (data or b"")[8:12] == b"WEBP" else None)
        if not data or kind is None:
            return jsonify({"error": "no art"}), 404
        return Response(data, mimetype=kind, headers={"Cache-Control": "private, max-age=86400"})

    # ── who plays it: accounts and profiles (admin-only) ─────────────────
    @bp.route("/remote/hosts/<host_id>/access", methods=["GET"])
    @admin_only
    def games_remote_access(host_id: str):
        """{accounts: [{id, name}], profiles: [{id, name, avatar.., is_admin,
        allowed, account_id}]}. an admin is always allowed"""
        from database.music_database import get_database

        from . import get_games_library

        remote = get_games_library().remote_hosts
        try:
            accounts = remote.accounts(host_id)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        players = remote.players(host_id)
        profiles = []
        for p in get_database().get_all_profiles():
            pid, admin = int(p["id"]), bool(p.get("is_admin")) or int(p["id"]) == 1
            profiles.append({"id": pid, "name": p.get("name"), "avatar_color": p.get("avatar_color"),
                             "avatar_url": p.get("avatar_url"), "is_admin": admin,
                             "allowed": admin or pid in players, "account_id": players.get(pid, "")})
        return jsonify({"accounts": accounts, "profiles": profiles})

    @bp.route("/remote/hosts/<host_id>/access", methods=["PUT"])
    @admin_only
    def games_remote_access_save(host_id: str):
        """{players: [{profile_id, account_id}], accounts: [{id, name}]}: the
        whole list of who plays, and any accounts renamed"""
        from database.music_database import get_database

        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        remote = get_games_library().remote_hosts
        profiles = {int(p["id"]): p for p in get_database().get_all_profiles()}
        try:
            for a in body.get("accounts") or []:
                remote.rename_account(host_id, str(a.get("id") or ""), str(a.get("name") or ""))
            if isinstance(body.get("players"), list):
                players = {int(p["profile_id"]): str(p.get("account_id") or "") for p in body["players"]}
                remote.set_players(host_id, {k: v for k, v in players.items() if k in profiles},
                                   admins={1, *(k for k, p in profiles.items() if p.get("is_admin"))})
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            words = str(exc) if type(exc) is ValueError else "That list of players doesn't read."
            return jsonify({"error": words}), 400
        return games_remote_access(host_id)

    @bp.route("/remote/hosts/<host_id>/accounts/<account_id>", methods=["DELETE"])
    @admin_only
    def games_remote_account_delete(host_id: str, account_id: str):
        from . import get_games_library

        if not get_games_library().remote_hosts.remove_account(host_id, account_id):
            return jsonify({"error": "That account is gone already."}), 404
        return games_remote_access(host_id)

    @bp.route("/remote/bridge/install", methods=["POST"])
    @admin_only
    def games_remote_bridge_install():
        from core.games import bridge_install

        if not bridge_install.supported():
            return jsonify({
                "error": "One-click install is available for Windows x64 and Linux x64/arm64 servers.",
                "code": "unsupported",
            }), 400
        try:
            return jsonify(bridge_install.install())
        except bridge_install.BridgeInstallError as exc:
            return jsonify({"error": str(exc), "code": "install_failed"}), 502

    # ── Remote hosts (PC/Steam + PS5/PS4) CRUD & Discovery (admin-only) ──
    @bp.route("/remote/hosts", methods=["GET"])
    @admin_only
    def games_remote_hosts_list():
        from . import get_games_library

        lib = get_games_library()
        return jsonify({"hosts": lib.remote_hosts.list_hosts()})

    @bp.route("/remote/hosts", methods=["POST"])
    @admin_only
    def games_remote_hosts_add():
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        try:
            host = get_games_library().remote_hosts.add_host(
                kind=str(body.get("kind") or ""),
                host=str(body.get("host") or ""),
                name=str(body.get("name") or ""),
                port=int(body.get("port") or 0),
                mac_address=str(body.get("mac_address") or ""),
                metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
            )
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"host": host}), 201

    @bp.route("/remote/hosts/<host_id>", methods=["DELETE"])
    @admin_only
    def games_remote_hosts_delete(host_id: str):
        from . import get_games_library

        if not get_games_library().remote_hosts.delete_host(host_id):
            return jsonify({"error": "remote host not found"}), 404
        return jsonify({"deleted": True, "id": host_id})

    @bp.route("/remote/discover", methods=["POST"])
    @admin_only
    def games_remote_discover():
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        kind = str(body.get("kind") or "all")
        timeout = min(5.0, max(0.3, float(body.get("timeout") or 1.5)))
        hosts = get_games_library().remote_hosts.discover(kind=kind, timeout=timeout)
        return jsonify({"discovered": hosts})

    @bp.route("/remote/hosts/<host_id>/pair", methods=["POST"])
    @admin_only
    def games_remote_host_pair(host_id: str):
        from . import get_games_library, json_object_body

        body, err = json_object_body()
        if err is not None:
            return err
        try:
            host = get_games_library().remote_hosts.pair_host(
                host_id,
                pin=str(body.get("pin") or ""),
                psn_account_id=str(body.get("psn_account_id") or ""),
                host_type=str(body.get("host_type") or ""),
                account_name=str(body.get("account_name") or ""),
                another=bool(body.get("another")),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        except (MoonlightError, ChiakiError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"host": host})

    @bp.route("/remote/hosts/<host_id>/wake", methods=["POST"])
    @admin_only
    def games_remote_host_wake(host_id: str):
        from . import get_games_library

        try:
            res = get_games_library().remote_hosts.wake_host(host_id)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 404
        except (MoonlightError, ChiakiError) as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(res)

    @bp.route("/remote/hosts/<host_id>/apps", methods=["GET"])
    @device_playback
    @remote_driver
    def games_remote_host_apps(host_id: str):
        from . import get_games_library

        try:
            apps = get_games_library().remote_hosts.list_apps(host_id)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except (MoonlightError, ChiakiError) as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify({"apps": apps})

    # ── Remote play sessions & WebRTC signaling (admin-only) ─────────────
    @bp.route("/remote/hosts/<host_id>/sessions", methods=["POST"])
    @device_playback
    @remote_driver
    def games_remote_session_start(host_id: str):
        from . import get_games_library, json_object_body
        from .sessions import _screen

        body, err = json_object_body()
        if err is not None:
            return err
        _, client_ip, _, client_is_lan = _request_net_context()
        try:
            sess = get_games_library().remote_hosts.start_session(
                host_id,
                host_profile_id=_profile_id(),
                take_over=bool(body.get("take_over")) and _is_admin(),
                app_id=str(body["app_id"]) if body.get("app_id") is not None else None,
                app_title=str(body.get("app_title") or ""),
                height=_number(body, "height"),
                screen_height=_number(body, "screen_height"),
                fps=_number(body, "fps") or 60,
                bitrate_kbps=_number(body, "bitrate_kbps"),
                max_kbps=_number(body, "max_kbps"),
                wake=bool(body.get("wake", False)),
                client_is_lan=client_is_lan,
                prefer_hevc=bool(body.get("prefer_hevc", False)),
                hdr=bool(body.get("hdr", False)),
                audio_channels=_number(body, "audio_channels") or 2,
                login_pin=str(body["login_pin"]) if body.get("login_pin") is not None else None,
                viewer=_screen() or client_ip,
                fresh=body.get("fresh") is True,
                # what the player holds, for a PC: 1 a PlayStation controller, 3
                # one that also says how it's moved, anything else an Xbox one
                pad_kind=kind if (kind := _number(body, "pad_kind")) in (1, 3) else 0,
            )
        except HostInUse as exc:
            who = _profile_names().get(exc.profile_id, "Someone else")
            return jsonify({"error": f"{who} is playing on it right now.", "code": "in_use",
                            "by": who, "can_take_over": _is_admin()}), 409
        except NotImplementedError as exc:
            return jsonify({"error": str(exc), "code": "streaming_not_implemented"}), 501
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except (MoonlightError, ChiakiError) as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify({"session": sess}), 201

    @bp.route("/remote/hosts/<host_id>/starting", methods=["GET"])
    @device_playback
    @remote_driver
    def games_remote_starting(host_id: str):
        """what a start that's still going is waiting for, for the screen that
        waits with it: {stage: '' | loading | waking | connecting | letting_go |
        opening, for_s}"""
        from . import get_games_library

        resp = jsonify(get_games_library().remote_hosts.starting(host_id))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @bp.route("/remote/sessions", methods=["GET"])
    @signed_in
    def games_remote_sessions_list():
        """Live remote play streams: admins see all; non-admin profiles see them
        only if they have watch permission (watch-only, no co-op or handoff)."""
        from . import get_games_library

        lib = get_games_library()
        if _central_admin() is False:
            perms = lib.sessions.get_permissions(_profile_id())
            if not perms.get("can_watch"):
                return jsonify({"sessions": []})
        return jsonify({"sessions": lib.remote_hosts.list_sessions()})

    @bp.route("/remote/sessions/<session_id>/watch/join", methods=["POST"])
    @device_playback
    @signed_in
    def games_remote_session_watch_join(session_id: str):
        """Join an admin's live PC/PS5 remote stream as a watch-only spectator
        (no controller input, no co-op, no handoff)."""
        from . import get_games_library

        lib = get_games_library()
        sess = lib.remote_hosts.get_session(session_id)
        if sess is None:
            return jsonify({"error": "remote session not found"}), 404
        if _central_admin() is False:
            perms = lib.sessions.get_permissions(_profile_id())
            if not perms.get("can_watch"):
                return jsonify({"error": "Watching live games is not enabled for this profile.", "code": "watch_denied"}), 403
        _, _, _, client_is_lan = _request_net_context()
        return jsonify({
            "session": sess.public(),
            "watch_ice": lib.settings.ice_servers(client_is_lan=client_is_lan) if sess.running else None,
            "can_request_control": False,
            "can_join_coop": False,
        })

    @bp.route("/remote/sessions/<session_id>/watch/rtc", methods=["POST"])
    @device_playback
    @signed_in
    def games_remote_session_watch_rtc(session_id: str):
        """Media-only WebRTC signaling for spectators watching a live PC/PS5 stream."""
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
        sess = lib.remote_hosts.get_session(session_id)
        if sess is None:
            return jsonify({"ok": False}), 404
        pid = _profile_id()
        viewer = f"{pid}:{token}"
        if action == "close":
            return jsonify(lib.remote_hosts.watch_rtc(session_id, viewer=viewer, action="close"))
        if _central_admin() is False and not lib.sessions.get_permissions(pid).get("can_watch"):
            return jsonify({"error": "Watching this stream is not allowed.", "code": "watch_denied"}), 403
        if action == "renew":
            return jsonify(lib.remote_hosts.watch_rtc(session_id, viewer=viewer, action="renew"))
        if action == "ice":
            candidate = str(body.get("candidate") or "")
            mid = str(body.get("sdpMid") or body.get("mid") or "")
            if not candidate or len(candidate) > 4096:
                return jsonify({"ok": True})
            return jsonify(lib.remote_hosts.watch_rtc(session_id, viewer=viewer, action="ice",
                                                      candidate=candidate, mid=mid))
        sdp = body.get("sdp")
        if not isinstance(sdp, str) or not sdp or len(sdp) > 65536 or "m=application" in sdp:
            return jsonify({"error": "Expected a media-only offer"}), 400
        host_header, client_ip, via_cf, _ = _request_net_context()
        return jsonify(lib.remote_hosts.watch_rtc(
            session_id,
            viewer=viewer,
            action="offer",
            sdp=sdp,
            host_header=host_header,
            client_ip=client_ip,
            via_cloudflare=via_cf,
        ))

    @bp.route("/remote/sessions/<session_id>", methods=["GET"])
    @device_playback
    @remote_driver
    def games_remote_session_detail(session_id: str):
        from . import get_games_library

        lib = get_games_library()
        denied = _session_denied(lib, session_id)
        if denied is not None:
            return denied
        sess = lib.remote_hosts.get_session(session_id)
        assert sess is not None
        sess.refresh_stats()
        return jsonify({"session": sess.public()})

    @bp.route("/remote/sessions/<session_id>/webrtc/ice-config", methods=["GET"])
    @device_playback
    @remote_driver
    def games_remote_session_ice_config(session_id: str):
        from . import get_games_library

        lib = get_games_library()
        denied = _session_denied(lib, session_id)
        if denied is not None:
            return denied
        _, _, _, client_is_lan = _request_net_context()
        return jsonify(lib.remote_hosts.webrtc_config(session_id, client_is_lan=client_is_lan))

    @bp.route("/remote/sessions/<session_id>/webrtc/offer", methods=["POST"])
    @device_playback
    @remote_driver
    def games_remote_session_offer(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        denied = _session_denied(lib, session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        sdp = str(body.get("sdp") or "")
        if not sdp:
            return jsonify({"error": "sdp is required"}), 400
        host_header, client_ip, via_cf, _ = _request_net_context()
        res = lib.remote_hosts.negotiate_webrtc_offer(
            session_id,
            sdp=sdp,
            sdp_type=str(body.get("type") or "offer"),
            host_header=host_header,
            client_ip=client_ip,
            via_cloudflare=via_cf,
        )
        status = 200 if res.get("ok") else (503 if res.get("simulated") else 400)
        return jsonify(res), status

    @bp.route("/remote/sessions/<session_id>/webrtc/ice", methods=["POST"])
    @device_playback
    @remote_driver
    def games_remote_session_ice(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        denied = _session_denied(lib, session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        return jsonify(lib.remote_hosts.add_webrtc_ice(
            session_id,
            candidate=str(body.get("candidate") or ""),
            mid=str(body.get("sdpMid") or body.get("mid") or ""),
        ))

    @bp.route("/remote/sessions/<session_id>/end", methods=["POST"])
    @device_playback
    @remote_driver
    def games_remote_session_end(session_id: str):
        from . import get_games_library, json_object_body

        lib = get_games_library()
        denied = _session_denied(lib, session_id, ending=True)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        return jsonify(lib.remote_hosts.end_session(session_id, quit_app=bool(body.get("quit_app", False)),
                                                    rest=bool(body.get("rest", False))))
