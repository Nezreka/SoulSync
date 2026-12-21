"""Remote game streaming routes: PC/Steam (Moonlight/Sunshine) & PS5/PS4 (Chiaki)."""

from __future__ import annotations

from flask import jsonify, request

from core.connect.device_access import device_playback
from core.games.chiaki_protocol import ChiakiError
from core.games.moonlight_protocol import MoonlightError
from core.permissions import signed_in
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("games_api.remote")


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


def _device_may_drive() -> bool:
    """a paired tv or phone whose profile is an admin's, with "Play on TV and
    phone apps" on. a device is never an admin anywhere else (web_server's
    _device_token_gate): this lets it play a paired console, and only the
    routes marked @remote_driver ask"""
    from flask import g

    if not g.get("device_auth") or not g.get("device"):
        return False
    from . import get_games_library

    if not get_games_library().settings.remote_play_devices:
        return False
    pid = _profile_id()
    if pid == 1:
        return True
    from database.music_database import get_database

    return bool((get_database().get_profile(pid) or {}).get("is_admin"))


def _may_drive() -> bool:
    """an admin in a browser, or an admin's device with the switch on. a device
    answers to the switch even on profile 1, which reads as an admin anywhere"""
    from flask import g

    from core.profile_context import is_admin_request

    return _device_may_drive() if g.get("device_auth") else bool(is_admin_request())


def remote_driver(view_fn):
    """admins, and an admin's own paired devices when the server allows it
    (see _device_may_drive). playing only: pairing, adding, removing and
    installing stay @admin_only"""
    import functools

    @functools.wraps(view_fn)
    def wrapper(*args, **kwargs):
        if not _may_drive():
            return jsonify({"success": False, "error": "Admin access required", "code": "remote_play_admin_only"}), 403
        return view_fn(*args, **kwargs)
    wrapper._soulsync_access = ("admin", None)
    return wrapper


def _request_net_context() -> tuple[str, str, bool, bool]:
    from core.connect import public_url
    from core.games.stream_network import is_lan_client

    host_header = str(request.host or "")
    via_cf = public_url.via_cloudflare(request.headers)
    cip = public_url.client_ip(request.remote_addr or "", request.headers)
    return host_header, cip, via_cf, is_lan_client(cip, via_cloudflare=via_cf)


def _session_denied(lib, session_id: str):
    sess = lib.remote_hosts.get_session(session_id)
    if sess is None:
        return jsonify({"error": "remote session not found"}), 404
    if _central_admin() is not False:
        return None
    if int(sess.host_profile_id) == _profile_id():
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
        kind, name, model, can_play}]}. nobody else's business is an empty
        list, not an error, and no address or MAC ever leaves here"""
        from core.games import bridge_install

        from . import get_games_library

        if not _may_drive():
            return jsonify({"hosts": []})
        hosts = [h for h in get_games_library().remote_hosts.list_hosts() if h["paired"]]
        if not hosts:
            return jsonify({"hosts": []})
        bridge = bridge_install.status()
        caps = bridge.get("caps") or {}
        out = []
        for h in hosts:
            ps = h["kind"] == "chiaki"
            model = str((h.get("metadata") or {}).get("host_type") or "PS5").upper() if ps else "PC"
            out.append({"id": h["id"], "kind": h["kind"], "name": h["name"], "model": model,
                        "can_play": bool(bridge.get("installed")) and bool(caps.get("chiaki" if ps else "moonlight"))})
        return jsonify({"hosts": out})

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

        body, err = json_object_body()
        if err is not None:
            return err
        _, _, _, client_is_lan = _request_net_context()
        try:
            sess = get_games_library().remote_hosts.start_session(
                host_id,
                host_profile_id=_profile_id(),
                app_id=str(body["app_id"]) if body.get("app_id") is not None else None,
                app_title=str(body.get("app_title") or ""),
                height=int(body["height"]) if body.get("height") else None,
                fps=int(body.get("fps") or 60),
                bitrate_kbps=int(body["bitrate_kbps"]) if body.get("bitrate_kbps") else None,
                wake=bool(body.get("wake", False)),
                client_is_lan=client_is_lan,
                prefer_hevc=bool(body.get("prefer_hevc", False)),
                login_pin=str(body["login_pin"]) if body.get("login_pin") is not None else None,
            )
        except NotImplementedError as exc:
            return jsonify({"error": str(exc), "code": "streaming_not_implemented"}), 501
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except (MoonlightError, ChiakiError) as exc:
            return jsonify({"error": str(exc)}), 502
        return jsonify({"session": sess}), 201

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
            "watch_ice": lib.settings.ice_servers(client_is_lan=client_is_lan) if sess.native_bridge else None,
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
        denied = _session_denied(lib, session_id)
        if denied is not None:
            return denied
        body, err = json_object_body()
        if err is not None:
            return err
        return jsonify(lib.remote_hosts.end_session(session_id, quit_app=bool(body.get("quit_app", False))))
