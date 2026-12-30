"""plugins (core/plugins): programs people made that add to SoulSync.

* the admin's side, Settings > Plugins: /api/plugins. looking at one, saying yes
  to what it wants, switching, its settings, its log.
* what they add to the player, /api/player/plugins: for whoever has the right
  "Use plugins" (music.plugins).
"""

from __future__ import annotations

import os
from typing import Any, Dict

from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback
from core.mcp import plugin_dev
from core.permissions import requires
from core.plugins import background, host, installer, places, store
from core.plugins import manifest as M
from core.plugins_i18n import _t
from core.profile_context import admin_only, get_current_profile_id
from core.security.step_up import recent_auth
from utils.logging_config import get_logger

logger = get_logger("api.plugins")

bp = Blueprint("plugins", __name__)

get_database = None
config_manager = None


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _no(words: Any, status: int = 400):
    return jsonify({"success": False, "error": str(words)}), status


def _body() -> Dict[str, Any]:
    out = request.get_json(silent=True)
    return out if isinstance(out, dict) else {}


def _audit(action: str, detail: Any = None) -> None:
    from api.devices import _audit as write
    write(action, detail=detail)


def _behind_a_door():
    """a plugin runs code on the server. where nothing says who the admin is,
    everybody on the network is, so that needs a pin or a password first"""
    from core.security.step_up import needs_proof
    db = get_database()
    if needs_proof(db, db.get_profile(int(get_current_profile_id() or 0))):
        return None
    return jsonify({"success": False, "code": "needs_pin", "error": _t(
        "errors.api.needsPin",
        "Give your profile a PIN or a password first (Settings > People). A plugin runs on your server, and "
        "without one anybody in your network could install some.")}), 409


def _changed(ident: str) -> None:
    """what it does and what it shows follow at once"""
    places.forget(ident)
    background.changed()
    try:
        from core import download_orchestrator as D
        if D._default_orchestrator is not None:
            D._default_orchestrator.refresh_friends()
    except Exception:  # noqa: BLE001 - the order is read again with the next settings save
        logger.debug("download sources not read again", exc_info=True)


# ── the admin ────────────────────────────────────────────────────────────

def _card(db: Any, plugin: Dict[str, Any], running) -> Dict[str, Any]:
    m = plugin["manifest"]
    return {"id": plugin["id"], "name": m["name"], "version": m["version"], "description": m["description"],
            "author": m["author"], "homepage": m["homepage"] or (
                f"https://github.com/{plugin['source']}" if plugin["source"] and ":" not in plugin["source"] else ""),
            "source": plugin["source"], "newer": plugin["newer"], "is_on": plugin["is_on"],
            "running": plugin["id"] in running, "error": plugin["error"], "installed_at": plugin["installed_at"],
            "every": m.get("every"), "ran_at": plugin["ran_at"] or None,
            "wants": [{**w, "allowed": w["what"] in plugin["allowed"]} for w in installer.wants(m)],
            "settings": bool(m["settings"]), "test": bool(m.get("test"))}


def _ready(db: Any) -> list:
    """the ones that come with SoulSync and aren't in yet"""
    here = {p["id"] for p in store.every(db)}
    return [{"id": m["id"], "name": m["name"], "description": m["description"],
             "source": installer.FROM_US + m["id"], "wants": installer.wants(m)}
            for m in installer.ready() if m["id"] not in here]


@bp.route("/api/plugins", methods=["GET"])
@admin_only
def list_plugins():
    db, running = get_database(), set(host.running())
    return jsonify({"success": True, "safe_mode": host.safe_mode(), "needs_pin": _behind_a_door() is not None,
                    # switched off from outside: the button here can't change that
                    "safe_mode_forced": bool(os.environ.get("SOULSYNC_SAFE_MODE")) and host.safe_mode(),
                    "dev_key_until": plugin_dev.until(db), "ready": _ready(db),
                    "plugins": [_card(db, p, running) for p in store.every(db)]})


@bp.route("/api/plugins/look", methods=["POST"])
@admin_only
def look_at_plugin():
    """what it is and what it wants. nothing is installed by this"""
    try:
        file = request.files.get("file")
        if file is not None:
            return jsonify({"success": True, **installer.look(get_database(), raw=file.read(installer.MOST_ZIP + 1))})
        return jsonify({"success": True, **installer.look(get_database(), source=_body().get("source"))})
    except installer.InstallError as exc:
        return _no(exc)


@bp.route("/api/plugins/install", methods=["POST"])
@admin_only
@recent_auth
def install_plugin():
    body = _body()
    # what comes with SoulSync isn't anybody's code: no door needed for it
    if not installer.comes_with_us(body.get("look")) and (refused := _behind_a_door()):
        return refused
    allow = body.get("allow")
    if not isinstance(allow, list):
        return _no(_t("errors.api.allowNotList", "allow has to say what it may do"))
    db = get_database()
    try:
        plugin = installer.install(db, body.get("look"), [str(a) for a in allow])
    except installer.InstallError as exc:
        return _no(exc)
    _changed(plugin["id"])
    _audit("plugin_installed", f"{plugin['id']} {plugin['manifest']['version']} from {plugin['source'] or 'a file'}")
    return jsonify({"success": True, "plugin": _card(db, plugin, set())}), 201


@bp.route("/api/plugins/newer", methods=["POST"])
@admin_only
def look_for_newer_plugins():
    return jsonify({"success": True, "found": installer.find_newer(get_database(), force=True)})


@bp.route("/api/plugins/safe-mode", methods=["PUT"])
@admin_only
def plugins_safe_mode():
    on = _body().get("on") is True
    config_manager.set("plugins.safe_mode", on)
    if on:
        host.stop_all()
    for plugin in store.every(get_database()):
        _changed(plugin["id"])
    _audit("plugins_safe_mode", "on" if on else "off")
    return jsonify({"success": True, "safe_mode": host.safe_mode()})


@bp.route("/api/plugins/dev-key", methods=["POST", "DELETE"])
@admin_only
@recent_auth
def plugin_dev_key():
    """a key for an AI assistant that writes a plugin here: a day long, only for
    the plugin tools, and only one at a time"""
    db = get_database()
    if request.method == "DELETE":
        plugin_dev.revoke(db)
        _audit("plugin_dev_key_revoked")
        return jsonify({"success": True})
    if refused := _behind_a_door():
        return refused
    key, until = plugin_dev.make(db)
    _audit("plugin_dev_key_made")
    return jsonify({"success": True, "key": key, "until": until}), 201


@bp.route("/api/plugins/<ident>", methods=["DELETE"])
@admin_only
def delete_plugin(ident):
    db = get_database()
    if store.get(db, ident) is None:
        return _no(_t("errors.api.notInstalled", "That plugin isn't installed"), 404)
    installer.delete(db, ident)
    _changed(ident)
    _audit("plugin_deleted", ident)
    return jsonify({"success": True})


@bp.route("/api/plugins/<ident>/on", methods=["PUT"])
@admin_only
def switch_plugin(ident):
    db, on = get_database(), _body().get("on") is True
    if store.get(db, ident) is None:
        return _no(_t("errors.api.notInstalled", "That plugin isn't installed"), 404)
    store.switch(db, ident, on)
    host.stop(ident)
    _changed(ident)
    _audit("plugin_switched", f"{ident} {'on' if on else 'off'}")
    return jsonify({"success": True, "plugin": _card(db, store.get(db, ident), set())})


@bp.route("/api/plugins/<ident>/allow", methods=["PUT"])
@admin_only
@recent_auth
def allow_plugin(ident):
    db, body = get_database(), _body()
    plugin = store.get(db, ident)
    if plugin is None:
        return _no(_t("errors.api.notInstalled", "That plugin isn't installed"), 404)
    try:
        store.allow(db, plugin, str(body.get("what")), body.get("yes") is True)
    except ValueError as exc:
        return _no(exc)
    host.stop(ident)
    _changed(ident)
    _audit("plugin_allowed", f"{ident} {body.get('what')} {'yes' if body.get('yes') is True else 'no'}")
    return jsonify({"success": True, "plugin": _card(db, store.get(db, ident), set())})


@bp.route("/api/plugins/<ident>/look", methods=["POST"])
@admin_only
def look_at_update(ident):
    """the newest version of one that came from github"""
    db = get_database()
    plugin = store.get(db, ident)
    if plugin is None or not plugin["source"]:
        return _no(_t("errors.api.cameFromFile", "That one came from a file. Upload the newer one"),
                   404 if plugin is None else 400)
    try:
        seen = installer.look(db, source=plugin["source"])
    except installer.InstallError as exc:
        return _no(exc)
    if seen["manifest"]["id"] != ident:
        return _no(_t("errors.api.otherPlugin", "That repository has another plugin in it now"))
    return jsonify({"success": True, **seen})


@bp.route("/api/plugins/<ident>/test", methods=["POST"])
@admin_only
def test_plugin(ident):
    """its own test(ctx), with the settings that are saved"""
    db = get_database()
    plugin = store.get(db, ident)
    if plugin is None or not plugin["manifest"].get("test"):
        return _no(_t("errors.api.nothingToTest", "There is nothing to test"), 404)
    try:
        said = host.call(db, plugin, "test", [], profile=int(get_current_profile_id() or 1), seconds=30.0,
                         lane=host.ASIDE, trial=True,
                         check=lambda out: str(out)[:300] if out else _t("errors.api.testWorks", "It works"))
    except host.Stopped as exc:
        return _no(exc)
    except host.Broken as exc:
        return _no(_t("errors.api.testFailed", f"It doesn't work: {exc}", error=exc))
    return jsonify({"success": True, "message": said})


@bp.route("/api/plugins/<ident>/log", methods=["GET"])
@admin_only
def plugin_log(ident):
    return jsonify({"success": True, "lines": host.log(ident)})


def _settings(ident: str, profile: int):
    db = get_database()
    plugin = store.get(db, ident)
    if plugin is None or (profile and not plugin["is_on"]):
        return _no(_t("errors.api.notHere", "That plugin isn't here"), 404)
    if request.method == "PUT":
        changes, on, spots = (_body().get(k) for k in ("settings", "on", "spots"))
        if profile and isinstance(on, bool) and changes is None:
            store.switch_for(db, ident, profile, on)
        elif profile and isinstance(spots, dict) and changes is None:
            there = places.spots_of(plugin)
            if not all(s in there and isinstance(yes, bool) for s, yes in spots.items()):
                return _no(_t("errors.api.badSpots",
                              f"spots has to say true or false for some of: {', '.join(there)}",
                              allowed=", ".join(there)))
            store.want(db, ident, profile, spots)
        elif isinstance(changes, dict):
            store.put(db, plugin, changes, profile)
        else:
            return _no(_t("errors.api.settingsNotObject", "settings has to be an object"))
        places.forget(ident, profile or None)
    return jsonify({"success": True, "fields": store.shown(db, plugin, profile)})


@bp.route("/api/plugins/<ident>/settings", methods=["GET", "PUT"])
@admin_only
def plugin_settings(ident):
    return _settings(ident, 0)


# ── the player ───────────────────────────────────────────────────────────

def _ask(run):
    """what a plugin says, or why it can't"""
    try:
        return jsonify({"success": True, **run()})
    except host.Broken:
        # what went wrong is for its author and the admin: the log has it
        return _no(_t("errors.api.broken",
                      "The plugin has a problem. An admin finds more in Settings > Plugins."), 502)
    except host.Stopped as exc:
        return _no(exc, 409)


@bp.route("/api/player/plugins", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def my_plugins():
    """what plugins add for this profile. asked once: as long as it's empty, no
    page has a reason to ask for more"""
    return jsonify({"success": True, "plugins": places.mine(get_database(), get_current_profile_id())})


@bp.route("/api/player/plugins/rows", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def plugin_rows():
    """?place= home, explore, artist, album or playlist, with ?id= for the last
    three. ``later``: plugins that need longer, ask again in a moment"""
    place = request.args.get("place")
    if place not in M.PLACES:
        return _no(_t("errors.api.badPlace", f"place has to be one of {', '.join(M.PLACES)}",
                      allowed=", ".join(M.PLACES)))
    return _ask(lambda: places.rows(get_database(), get_current_profile_id(), place, request.args.get("id", type=int)))


@bp.route("/api/player/plugins/search", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def plugin_search():
    return _ask(lambda: places.search(get_database(), get_current_profile_id(), request.args.get("q", "")))


@bp.route("/api/player/plugins/groups", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def plugin_groups():
    """?id= of an album: its songs under headings, [{title, subtitle, page, songs: [ids], plugin}]"""
    return _ask(lambda: {"groups": places.groups(get_database(), get_current_profile_id(),
                                                 request.args.get("id", type=int))})


@bp.route("/api/player/plugins/<ident>/suggest", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def plugin_suggest(ident):
    """what ?q= may mean in ?field= of the form of ?action="""
    asked = request.args
    return _ask(lambda: {"suggestions": places.suggest(get_database(), get_current_profile_id(), ident,
                                                       asked.get("action", ""), asked.get("field", ""), asked.get("q", ""))})


@bp.route("/api/player/plugins/<ident>/page", methods=["GET"])
@device_playback
@requires(places.RIGHT)
def plugin_page(ident):
    return _ask(lambda: places.page(get_database(), get_current_profile_id(), ident, request.args.get("path", "")))


@bp.route("/api/player/plugins/<ident>/action", methods=["POST"])
@device_playback
@requires(places.RIGHT)
def plugin_action(ident):
    """{action, on: {kind, id} or {about}, form}"""
    body = _body()
    on, form = body.get("on"), body.get("form")
    return _ask(lambda: places.act(get_database(), get_current_profile_id(), ident, str(body.get("action")),
                                   on if isinstance(on, dict) else {}, form if isinstance(form, dict) else {}))


@bp.route("/api/player/plugins/<ident>/settings", methods=["GET", "PUT"])
@device_playback
@requires(places.RIGHT)
def my_plugin_settings(ident):
    return _settings(ident, int(get_current_profile_id()))
