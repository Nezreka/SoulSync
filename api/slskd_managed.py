"""the slskd SoulSync runs for the person, admin only
(core/slskd_managed). off unless they choose it.

    GET  /api/soulseek/managed                 status
    POST /api/soulseek/managed/setup           {username, password}: switch it on
    POST /api/soulseek/managed/disable         back to "I run slskd myself"
    POST /api/soulseek/managed/account         {username, password}
    POST /api/soulseek/managed/options         {listen_port, expose_web, web_password, auto_update}
    POST /api/soulseek/managed/start|stop|restart
    POST /api/soulseek/managed/update          check github now, update when idle
    GET  /api/soulseek/managed/log?lines=200   its console, secrets blanked
    GET  /api/soulseek/managed/shares          shared folders with their sizes
    POST /api/soulseek/managed/shares          {paths: [...]}
    POST /api/soulseek/managed/folder-size     {path}: a folder's size before sharing it
"""

from __future__ import annotations

from typing import Callable, Optional

from flask import Blueprint, jsonify, request

from core.profile_context import admin_only
from core.slskd_managed import runner, setup
from utils.logging_config import get_logger

logger = get_logger("api.slskd_managed")

bp = Blueprint("slskd_managed", __name__)

_config = None
_on_change: Optional[Callable[[], None]] = None


def configure(*, config, on_connection_change: Optional[Callable[[], None]] = None) -> None:
    global _config, _on_change
    _config = config
    _on_change = on_connection_change


def create_blueprint() -> Blueprint:
    return bp


def _cfg():
    if _config is not None:
        return _config
    from core.settings import config_manager
    return config_manager


def _inst() -> runner.ManagedSlskd:
    inst = runner.get()
    if inst is None:
        cfg = _cfg()
        inst = runner.install_instance(runner.ManagedSlskd(
            cfg, on_connection_change=_on_change,
            download_path=lambda: setup.resolve_path(cfg.get("soulseek.download_path", "./downloads"),
                                                     "./downloads")))
    return inst


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _ok(status=None, **extra):
    return jsonify({"success": True, "status": status if status is not None else _inst().status(), **extra}), 200


def _fail(exc: Exception, code: int = 400):
    return jsonify({"success": False, "error": str(exc)}), code


@bp.route("/api/soulseek/managed", methods=["GET"])
@admin_only
def managed_status():
    return _ok()


@bp.route("/api/soulseek/managed/setup", methods=["POST"])
@admin_only
def managed_setup():
    body = _body()
    try:
        return _ok(setup.enable(_cfg(), _inst(), body.get("username"), body.get("password")))
    except setup.SetupError as exc:
        return _fail(exc)


@bp.route("/api/soulseek/managed/disable", methods=["POST"])
@admin_only
def managed_disable():
    status = setup.disable(_cfg(), _inst(), _on_change)
    cfg = _cfg()
    # what the sheet shows again: the person's own address, and whether a key
    # is saved (never the key)
    return _ok(status, connection={"slskd_url": cfg.get("soulseek.slskd_url", "") or "",
                                   "api_key_set": bool(cfg.get("soulseek.api_key", ""))})


@bp.route("/api/soulseek/managed/account", methods=["POST"])
@admin_only
def managed_account():
    body = _body()
    try:
        return _ok(setup.set_account(_cfg(), _inst(), body.get("username"), body.get("password")))
    except setup.SetupError as exc:
        return _fail(exc)


@bp.route("/api/soulseek/managed/options", methods=["POST"])
@admin_only
def managed_options():
    try:
        return _ok(setup.set_options(_cfg(), _inst(), _body()))
    except setup.SetupError as exc:
        return _fail(exc)


def _needs_managed():
    if not _inst().enabled():
        return _fail(setup.SetupError("SoulSync isn't running slskd for you"))
    return None


@bp.route("/api/soulseek/managed/start", methods=["POST"])
@admin_only
def managed_start():
    refused = _needs_managed()
    if refused:
        return refused
    _cfg().set("soulseek.managed.paused", False)
    _inst().start()
    return _ok()


@bp.route("/api/soulseek/managed/stop", methods=["POST"])
@admin_only
def managed_stop():
    refused = _needs_managed()
    if refused:
        return refused
    # stopped by hand stays stopped over a server restart, until Start
    _cfg().set("soulseek.managed.paused", True)
    _inst().stop()
    return _ok()


@bp.route("/api/soulseek/managed/restart", methods=["POST"])
@admin_only
def managed_restart():
    refused = _needs_managed()
    if refused:
        return refused
    _cfg().set("soulseek.managed.paused", False)
    _inst().restart()
    return _ok()


@bp.route("/api/soulseek/managed/update", methods=["POST"])
@admin_only
def managed_update():
    refused = _needs_managed()
    if refused:
        return refused
    _inst().check_update()
    return _ok()


@bp.route("/api/soulseek/managed/log", methods=["GET"])
@admin_only
def managed_log():
    try:
        lines = int(request.args.get("lines", 200))
    except (TypeError, ValueError):
        lines = 200
    return jsonify({"success": True, "lines": _inst().log_tail(lines), "file": _inst().log_path}), 200


@bp.route("/api/soulseek/managed/shares", methods=["GET"])
@admin_only
def managed_shares():
    return jsonify({"success": True, "shares": setup.shares_with_sizes(_cfg(), _inst())}), 200


@bp.route("/api/soulseek/managed/shares", methods=["POST"])
@admin_only
def managed_set_shares():
    paths = _body().get("paths")
    if not isinstance(paths, list):
        return _fail(setup.SetupError("paths is a list of folders"))
    try:
        status = setup.set_shares(_cfg(), _inst(), paths)
    except setup.SetupError as exc:
        return _fail(exc)
    return _ok(status, shares=setup.shares_with_sizes(_cfg(), _inst()))


@bp.route("/api/soulseek/managed/folder-size", methods=["POST"])
@admin_only
def managed_folder_size():
    try:
        path = setup.check_share(_inst(), _body().get("path"))
    except setup.SetupError as exc:
        return _fail(exc)
    return jsonify({"success": True, **setup.folder_size(path)}), 200
