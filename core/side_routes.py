"""a side's api, loaded only when the side is on (#2783).

a side that's off must not load at all, but flask can't add routes once the
app has served its first request, and a side can be turned on at any time.
so every side route is put on the app at boot from a manifest
(core/side_routes_manifest.json: each rule, its methods, endpoint and the
access marks its view carries). the view behind each one is a small proxy:

  side on    the real blueprint is built the first time it's needed (in a
             private flask app that never serves anything, just to hold
             it), and the proxy calls the real view, with the blueprint's own
             before/after request hooks and error handlers around it, inside
             the main app's request. every app-wide gate (sign in, device and
             api key scopes, permissions) already ran on the proxy, which
             carries the same marks as the real view.
  side off   nothing is imported. a few reads the rest of soulsync and the
             apps make (a downloads list, status and counts) get the same
             shape, empty; anything else answers that the side is off.

a side that's on at boot registers its real blueprint the normal way, no
proxy. the manifest is checked against the real blueprints by
tests/test_side_routes_2783.py; after changing a side's routes, rebuild it:
``python -m core.side_routes`` (with the test env, see the test).
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MANIFEST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "side_routes_manifest.json")

# side -> (factory "module:function", url_prefix or None)
BLUEPRINTS: Dict[str, List[Tuple[str, Optional[str]]]] = {
    "video": [("api.video:create_video_blueprint", "/api/video")],
    "games": [("api.games:create_games_blueprint", "/api/games")],
    "podcasts": [("api.podcasts:create_podcasts_blueprint", None)],
    "audiobooks": [("api.audiobooks:create_audiobooks_blueprint", None)],
}

# the marks a view can carry that app-wide gates read (core.permissions,
# core.connect.device_access, the video route inventory)
_MARKS = ("_soulsync_access", "_soulsync_device", "_soulsync_access_by_method")


def _mark_of(fn: Callable, name: str) -> Any:
    seen = 0
    while fn is not None and seen < 20:
        value = getattr(fn, name, None)
        if value:
            return value
        fn = getattr(fn, "__wrapped__", None)
        seen += 1
    return None


def _jsonable(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return v


def _tupled(v: Any) -> Any:
    """json gives lists back; the marks are tuples"""
    if isinstance(v, list):
        return tuple(_tupled(x) for x in v)
    if isinstance(v, dict):
        return {k: _tupled(x) for k, x in v.items()}
    return v


def _factory(spec: str) -> Callable:
    mod, fn = spec.split(":")
    return getattr(importlib.import_module(mod), fn)


def _shadow_app(side: str):
    """a private flask app holding the side's real blueprints"""
    from flask import Flask
    shadow = Flask(f"soulsync-side-{side}")
    for spec, prefix in BLUEPRINTS[side]:
        bp = _factory(spec)()
        if prefix:
            shadow.register_blueprint(bp, url_prefix=prefix)
        else:
            shadow.register_blueprint(bp)
    return shadow


def describe(side: str) -> List[Dict[str, Any]]:
    """the side's rules as the manifest holds them"""
    shadow = _shadow_app(side)
    out = []
    for rule in shadow.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        fn = shadow.view_functions[rule.endpoint]
        marks = {}
        for name in _MARKS:
            value = _mark_of(fn, name)
            if value:
                marks[name] = _jsonable(value)
        out.append({
            "rule": rule.rule,
            "endpoint": rule.endpoint,
            "methods": sorted((rule.methods or set()) - {"HEAD", "OPTIONS"}),
            "defaults": _jsonable(rule.defaults) if rule.defaults else None,
            "strict_slashes": bool(rule.strict_slashes),
            "marks": marks,
        })
    out.sort(key=lambda r: (r["rule"], r["endpoint"], r["methods"]))
    return out


def build_manifest() -> Dict[str, List[Dict[str, Any]]]:
    return {side: describe(side) for side in BLUEPRINTS}


def load_manifest(path: str = MANIFEST_PATH) -> Dict[str, List[Dict[str, Any]]]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ── the real side, loaded on first use ───────────────────────────────────────

_loaded: Dict[str, Any] = {}
_load_lock = threading.Lock()
_on_load: Dict[str, List[Callable[[], Any]]] = {}


def on_load(side: str, fn: Callable[[], Any]) -> None:
    """run ``fn`` when the side's code is loaded (now, if it already is)"""
    _on_load.setdefault(side, []).append(fn)
    if side in _loaded:
        _run_hook(side, fn)


def _run_hook(side: str, fn: Callable[[], Any]) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001 - one hook never stops the side
        logger.exception("side routes: %s load hook failed", side)


def loaded(side: str) -> bool:
    return side in _loaded


def load(side: str):
    """the side's real blueprints, built once"""
    shadow = _loaded.get(side)
    if shadow is not None:
        return shadow
    with _load_lock:
        shadow = _loaded.get(side)
        if shadow is None:
            logger.info("side routes: loading %s", side)
            shadow = _shadow_app(side)
            _loaded[side] = shadow
            fresh = True
        else:
            fresh = False
    if fresh:
        for fn in list(_on_load.get(side, [])):
            _run_hook(side, fn)
    return shadow


def _dispatch(side: str, endpoint: str, kwargs: Dict[str, Any]):
    """call the real view the way flask would have: the blueprint's before
    request hooks, the view, its error handlers, its after request hooks"""
    from flask import current_app
    shadow = load(side)
    view = shadow.view_functions[endpoint]
    bp_names = []
    name = endpoint.rpartition(".")[0]
    while name:
        bp_names.append(name)
        name = name.rpartition(".")[0]
    rv = None
    for bp in reversed(bp_names):
        for fn in shadow.before_request_funcs.get(bp, []):
            rv = fn()
            if rv is not None:
                break
        if rv is not None:
            break
    if rv is None:
        try:
            rv = view(**kwargs)
        except Exception as e:  # noqa: BLE001 - the blueprint's own handler first
            handler = shadow._find_error_handler(e, bp_names)
            if handler is None:
                raise
            rv = handler(e)
    response = current_app.make_response(rv)
    for bp in bp_names:
        for fn in reversed(shadow.after_request_funcs.get(bp, [])):
            response = fn(response)
    return response


# ── what an off side still answers ───────────────────────────────────────────

def _blocks(scope: str) -> Callable[[], Any]:
    def answer():
        from core.automation.blocks import blocks_for_scope
        return blocks_for_scope(scope)
    return answer


def _issue_counts() -> Dict[str, Any]:
    return {"success": True, "counts": {"dismissed": 0, "in_progress": 0, "open": 0,
                                        "resolved": 0, "total": 0, "updates": 0}}


# (side, rule) -> the answer for a GET while the side is off: the same keys
# the real route gives (tests/test_side_routes_2783.py holds them to it),
# nothing in them. the downloads page, the bell's job pollers, the nav
# badges, the shared requests and issues pages and the automation builder
# read these from every side
def _asked() -> str:
    """the search a client sent (?q=), for an off side's empty answer"""
    from flask import has_request_context, request
    return (request.args.get("q") or "").strip() if has_request_context() else ""


_OFF_READS: Dict[Tuple[str, str], Callable[[], Any]] = {
    # the apps' and the shared search's calls: nothing found, not an error
    ("video", "/api/video/search"): lambda: {"results": [], "query": _asked()},
    ("video", "/api/video/search/studios"): lambda: {"results": [], "query": _asked()},
    ("audiobooks", "/api/audiobooks/search"): lambda: {
        "success": True, "query": _asked(), "results": [], "source": "audible", "language": "",
        "languages": [], "complete": True, "has_more": False},
    ("podcasts", "/api/podcasts/search"): lambda: (
        {"success": True, "query": _asked(), "results": []} if _asked() else {"success": True, "results": []}),
    ("video", "/api/video/downloads/active"): lambda: {"downloads": []},
    ("video", "/api/video/bulk/status"): lambda: {
        "action": None, "changed": 0, "done": 0, "error": None, "failed": 0, "label": None,
        "ok": 0, "phase": "idle", "pushed": 0, "running": False, "total": 0,
        "started_at": None, "finished_at": None},
    ("video", "/api/video/overlays/apply/status"): lambda: {
        "applied": 0, "cancelled": False, "done": 0, "error": None, "failed": 0, "failures": [],
        "finished_at": None, "mode": None, "phase": "idle", "running": False, "skipped": 0,
        "started_at": None, "title": None, "total": 0},
    ("video", "/api/video/collections/sync/status"): lambda: {
        "added": 0, "done": 0, "error": None, "failed": 0, "name": None, "phase": "idle",
        "removed": 0, "running": False, "synced": 0, "total": 0, "wishlisted": 0,
        "started_at": None, "finished_at": None},
    ("video", "/api/video/collections/posters/regenerate/status"): lambda: {
        "done": 0, "error": None, "failed": 0, "name": None, "phase": "idle", "rendered": 0,
        "running": False, "total": 0, "started_at": None, "finished_at": None},
    ("video", "/api/video/scan/status"): lambda: {"last_scan_at": None, "state": "idle"},
    ("video", "/api/video/issues/counts"): _issue_counts,
    ("video", "/api/video/requests/counts"): lambda: {"success": True, "pending": 0, "active": 0, "moderator": False},
    ("video", "/api/video/requests"): lambda: {
        "success": True, "requests": [], "pending": 0, "counts": {"approved": 0, "denied": 0, "pending": 0},
        "acquisition": {}, "moderator": False, "see_all": False, "quota": None, "quotas": {}},
    ("video", "/api/video/wishlist/counts"): lambda: {
        "success": True, "channel": 0, "episode": 0, "movie": 0, "show": 0, "total": 0, "video": 0},
    ("video", "/api/video/watchlist/counts"): lambda: {
        "success": True, "person": 0, "show": 0, "studio": 0, "total": 0},
    ("video", "/api/video/automations/blocks"): _blocks("video"),
    ("games", "/api/games/issues/counts"): _issue_counts,
    ("games", "/api/games/automations/blocks"): _blocks("games"),
}


_bypass: Optional[Callable[[], bool]] = None


def set_bypass(fn: Optional[Callable[[], bool]]) -> None:
    """while fn() is true an off side answers anyway (setup run again saves
    and reads each side's settings before it turns the side on)"""
    global _bypass
    _bypass = fn


def off_now(side: str) -> bool:
    """this side answers "turned off" right now"""
    from core import sides
    if not sides.is_off(side):
        return False
    try:
        return not (_bypass is not None and _bypass())
    except Exception:  # noqa: BLE001 - an unreadable bypass is no bypass
        return True


def off_answer(side: str, rule: str, method: str):
    """(body, status) for a request to a side that's off"""
    from core import sides
    label = sides.LABELS.get(side, side)
    if method in ("GET", "HEAD"):
        fn = _OFF_READS.get((side, rule))
        if fn is not None:
            body = fn()
            return ({"side_off": side, **body} if isinstance(body, dict) else body), 200
        return {"success": False, "side_off": side,
                "error": f"{label} is off on this server."}, 404
    return {"success": False, "side_off": side,
            "error": f"{label} is off on this server. An admin can turn it back on in "
                     "Settings > Appearance > Customize SoulSync."}, 409


def _proxy(side: str, rule: Dict[str, Any]) -> Callable:
    endpoint = rule["endpoint"]
    rule_str = rule["rule"]

    def view(**kwargs):
        from flask import jsonify, request
        from core import sides
        if off_now(side):
            body, status = off_answer(side, rule_str, request.method)
            return jsonify(body), status
        return _dispatch(side, endpoint, kwargs)

    view.__name__ = endpoint.replace(".", "__")
    for name, value in (rule.get("marks") or {}).items():
        setattr(view, name, _tupled(value))
    view._soulsync_side_proxy = side
    return view


def register(app, side: str, manifest: Optional[Dict[str, Any]] = None) -> int:
    """put the side's routes on the app as proxies. returns how many"""
    manifest = manifest if manifest is not None else load_manifest()
    views: Dict[str, Callable] = {}
    n = 0
    for rule in manifest.get(side, []):
        endpoint = rule["endpoint"]
        view = views.get(endpoint)
        if view is None:
            view = views[endpoint] = _proxy(side, rule)
        app.add_url_rule(rule["rule"], endpoint=endpoint, view_func=view,
                         methods=rule["methods"], defaults=rule.get("defaults"),
                         strict_slashes=rule.get("strict_slashes", True))
        n += 1
    return n


def register_real(app, side: str) -> None:
    """a side that's on at boot: its real blueprints, the normal way"""
    for spec, prefix in BLUEPRINTS[side]:
        bp = _factory(spec)()
        if prefix:
            app.register_blueprint(bp, url_prefix=prefix)
        else:
            app.register_blueprint(bp)
    _loaded.setdefault(side, app)
    for fn in list(_on_load.get(side, [])):
        _run_hook(side, fn)


def register_side(app, side: str, *, off: bool) -> str:
    """the boot path: proxies for a side that's off, the real thing otherwise"""
    if off:
        register(app, side)
        return "lazy"
    register_real(app, side)
    return "real"


if __name__ == "__main__":  # pragma: no cover - the rebuild command
    data = build_manifest()
    with open(MANIFEST_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print({k: len(v) for k, v in data.items()})
