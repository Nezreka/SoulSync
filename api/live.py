"""Live TV API (/api/live/*): sources, HDHomeRun discovery, channels, EPG,
and shared per-channel HLS streaming.

Admin-only: adding/removing/refreshing sources, discovering tuners, editing
channel visibility/names/EPG mapping.
All viewers with player access: listing enabled channels, EPG program window,
tuning into a shared live stream, and leaving.
"""

from __future__ import annotations

import os
import time

from flask import Blueprint, g, jsonify, request, send_from_directory

from core.connect.device_access import device_playback
from core.permissions import requires_any
from core.player.live import dvr, hdhomerun, refresh, relay, store
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("api.live")

bp = Blueprint("live_tv", __name__)

VIEWER_SECTIONS = ("movies.access", "tv.access", "anime.access", "music.access")


def create_live_blueprint():
    return bp


def _db():
    from api.player import player_db
    return player_db()


def _group_rule():
    """this profile's live tv group rule (#2696), or None: every channel"""
    from core.player.live import access
    return access.rule_for(_db(), getattr(g, "profile_id", None))


_watch_cache: dict = {}


def _may_watch(channel_id: str) -> bool:
    """the channel is enabled and this profile's group rule allows it. kept
    a few seconds per profile and channel: the stream route asks on every
    segment"""
    from core.player.live import access
    rule = _group_rule()
    if not rule:
        return True
    key = (getattr(g, "profile_id", None), str(channel_id))
    now = time.monotonic()
    hit = _watch_cache.get(key)
    if hit and now - hit[0] < 30:
        return hit[1]
    ch = store.get_channel(_db(), channel_id)
    ok = bool(ch) and access.allowed(ch, rule)
    if len(_watch_cache) > 2000:
        _watch_cache.clear()
    _watch_cache[key] = (now, ok)
    return ok


def _not_yours():
    return jsonify({"success": False, "error": "not_allowed",
                    "message": "This channel isn't part of your lineup."}), 403


def _viewer_id() -> str:
    """who is watching: a paired device by its id, a browser tab by the id
    the player sends (several people can reach the server from one address,
    behind docker every browser can), else the address"""
    pid = getattr(g, "profile_id", None) or 1
    dev = getattr(g, "device", None) or {}
    if dev.get("id") is not None:
        return f"p{pid}:d{dev['id']}"
    sid = (request.headers.get("X-SoulSync-Client-Id") or "").strip()[:64]
    return f"p{pid}:{sid or request.remote_addr or 'web'}"


# ── admin: sources & discovery ───────────────────────────────────────────

@bp.route("/api/live/sources", methods=["GET"])
@admin_only
def live_sources_list():
    return jsonify({"success": True, "sources": store.list_sources(_db())})


@bp.route("/api/live/sources", methods=["POST"])
@admin_only
def live_sources_add():
    body = request.get_json(silent=True) or {}
    try:
        src = store.add_source(
            _db(),
            kind=body.get("kind", ""),
            name=body.get("name", ""),
            url=body.get("url", ""),
            tuner_count=body.get("tuner_count", 0),
            device_id=body.get("device_id"),
            device_auth=body.get("device_auth"),
            user_agent=body.get("user_agent"),
            meta=body.get("meta") if isinstance(body.get("meta"), dict) else None,
        )
    except store.LiveStoreError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    sync_result = None
    if body.get("refresh", True):
        sync_result = refresh.refresh_source(_db(), src["id"])
        src = store.get_source(_db(), src["id"]) or src
    return jsonify({"success": True, "source": src, "refresh": sync_result}), 201


@bp.route("/api/live/sources/<source_id>", methods=["DELETE"])
@admin_only
def live_sources_delete(source_id):
    ok = store.delete_source(_db(), source_id)
    if not ok:
        return jsonify({"success": False, "error": "Source not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/live/sources/<source_id>/refresh", methods=["POST"])
@admin_only
def live_sources_refresh(source_id):
    res = refresh.refresh_source(_db(), source_id)
    code = 200 if res.get("ok") else 502
    return jsonify({"success": bool(res.get("ok")), **res}), code


@bp.before_request
def _start_live_background():
    # the guide refresh and the idle relay reaper run from the first live
    # tv request on (#2675)
    from core.player.live import scheduler
    scheduler.ensure_started(_db)


@bp.route("/api/live/sources/<source_id>", methods=["PATCH"])
@admin_only
def live_source_update(source_id):
    """body {offset_minutes}: shift a guide source's times, for a feed
    published in the wrong time zone (#2675). its listings are read again
    so the shift shows at once"""
    body = request.get_json(silent=True) or {}
    if "offset_minutes" not in body:
        return jsonify({"success": False, "error": "Nothing to change."}), 400
    try:
        offset = int(body.get("offset_minutes") or 0)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "offset_minutes must be whole minutes"}), 400
    if abs(offset) > 24 * 60:
        return jsonify({"success": False, "error": "The offset can be at most a day either way."}), 400
    src = store.set_source_meta(_db(), source_id, offset_minutes=offset)
    if not src:
        return jsonify({"success": False, "error": "Source not found."}), 404
    result = None
    if src["kind"] in ("xmltv", "hdhomerun"):
        result = refresh.refresh_source(_db(), source_id)
    return jsonify({"success": True, "source": src, "result": result})


@bp.route("/api/live/epg-health", methods=["GET"])
@admin_only
def live_epg_health():
    from core.player.live import health
    return jsonify({"success": True, **health.epg_health(_db())})


@bp.route("/api/live/settings", methods=["GET", "PUT"])
@admin_only
def live_settings():
    from core.player import hwaccel
    from core.player.live import health, playback_settings
    db = _db()
    if request.method == "PUT":
        body = request.get_json(silent=True) or {}
        if "refresh_hours" in body:
            try:
                hours = float(body.get("refresh_hours"))
            except (TypeError, ValueError):
                return jsonify({"success": False, "error": "refresh_hours must be a number"}), 400
            if not 1 <= hours <= 168:
                return jsonify({"success": False, "error": "Pick between 1 hour and a week."}), 400
            store.set_setting(db, health.REFRESH_KEY, hours)
        if isinstance(body.get("playback"), dict):
            # live tv's own playback settings (#2674); a cache folder that
            # can't be written is refused, never saved
            try:
                playback_settings.save(db, body["playback"])
            except ValueError as exc:
                return jsonify({"success": False, "error": str(exc)}), 400
    playback = playback_settings.load(db)
    try:
        gpu = (hwaccel.chosen() or hwaccel.CPU).label
    except Exception:  # noqa: BLE001 - a label
        gpu = "CPU"
    return jsonify({"success": True, "refresh_hours": health.refresh_hours(db),
                    "playback": playback, "converting_with": gpu,
                    "default_cache_dir": relay.default_cache_root()})


@bp.route("/api/live/sessions/<channel_id>/diagnostics", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_diagnostics(channel_id):
    """the relay's side of a stream (#2674): mode, codecs, bitrate, segment
    age, timeshift. the browser adds its own buffer and dropped frames"""
    if not _may_watch(channel_id):
        return _not_yours()
    info = relay.get_supervisor().diagnostics(channel_id)
    if not info:
        return jsonify({"success": False, "error": "Channel session not running."}), 404
    return jsonify({"success": True, "diagnostics": info})


GUIDE_SOURCES_KEY = "guide_sources"
GUIDE_SOURCE_NAMES = ("iptv", "ota", "generated", "custom")


def _guide_sources(db) -> dict:
    """which channel sources the guide shows (#2673): imported iptv (m3u),
    antenna tuners (hdhomerun), the channels soulsync makes from the library,
    and the ones people made. all on until an admin hides one; hiding keeps
    the source set up"""
    saved = store.get_setting(db, GUIDE_SOURCES_KEY, {}) or {}
    return {k: bool(saved.get(k, True)) for k in GUIDE_SOURCE_NAMES}


@bp.route("/api/live/guide-sources", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_guide_sources():
    return jsonify({"success": True, "sources": _guide_sources(_db())})


@bp.route("/api/live/guide-sources", methods=["PUT"])
@admin_only
def live_guide_sources_save():
    body = request.get_json(silent=True) or {}
    db = _db()
    now = _guide_sources(db)
    for k in GUIDE_SOURCE_NAMES:
        if k in body:
            now[k] = bool(body[k])
    store.set_setting(db, GUIDE_SOURCES_KEY, now)
    return jsonify({"success": True, "sources": now})


@bp.route("/api/live/hdhomerun/discover", methods=["POST"])
@admin_only
def live_hdhomerun_discover():
    body = request.get_json(silent=True) or {}
    host = str(body.get("host") or "").strip()
    if host:
        try:
            dev = hdhomerun.probe_device(host)
            return jsonify({"success": True, "devices": [dev]})
        except Exception as exc:  # noqa: BLE001
            return jsonify({"success": False, "error": f"Could not reach HDHomeRun at {host}: {exc}"}), 502
    devices = hdhomerun.discover_devices()
    return jsonify({"success": True, "devices": devices})


# ── channels & EPG ───────────────────────────────────────────────────────

@bp.route("/api/live/channels", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_channels_list():
    from core.player.live import access
    include_disabled = (request.args.get("all") == "1") and bool(getattr(g, "is_admin", False))
    chans = store.list_channels(_db(), include_disabled=include_disabled)
    # an admin managing the lineup (?all=1) sees it whole; everyone else sees
    # what their group rule allows (#2696)
    if not include_disabled:
        chans = access.filter_channels(chans, _group_rule())
    # the lineup's groups, for the guide's group filter (#2695)
    return jsonify({"success": True, "channels": chans, "groups": access.lineup_groups(chans)})


@bp.route("/api/live/channels/<channel_id>", methods=["PATCH"])
@admin_only
def live_channel_update(channel_id):
    body = request.get_json(silent=True) or {}
    try:
        ch = store.update_channel(_db(), channel_id, body)
    except store.LiveStoreError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    if not ch:
        return jsonify({"success": False, "error": "Channel not found."}), 404
    return jsonify({"success": True, "channel": ch})


@bp.route("/api/live/programs", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_programs_window():
    now = time.time()
    try:
        start_ts = float(request.args.get("start") or (now - 1800))
        end_ts = float(request.args.get("end") or (now + 6 * 3600))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "start and end must be unix timestamps"}), 400
    if end_ts <= start_ts:
        end_ts = start_ts + 6 * 3600
    from core.player.live import access
    rule = _group_rule()
    ids = None
    if rule:
        ids = [c["id"] for c in access.filter_channels(store.list_channels(_db()), rule)]
    began = time.monotonic()
    programs = store.programs_window(_db(), start_ts, end_ts, channel_ids=ids)
    took = time.monotonic() - began
    if took > 1.0:
        # the guide sat blank while this ran (#2727): say how long, and for what
        logger.warning("live guide listings took %.1f s: %d channels, %d airings",
                       took, len(programs), sum(len(v) for v in programs.values()))
    return jsonify({"success": True, "start": start_ts, "end": end_ts, "programs": programs})


# ── tuning & shared HLS relay ────────────────────────────────────────────

@bp.route("/api/live/tune/<channel_id>", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_tune(channel_id):
    ch = store.get_channel(_db(), channel_id)
    if not ch or not ch.get("enabled"):
        return jsonify({"success": False, "error": "Channel not available."}), 404
    from core.player.live import access
    if not access.allowed(ch, _group_rule()):
        return _not_yours()
    sup = relay.get_supervisor()
    try:
        session = sup.join(ch, _viewer_id())
    except relay.TunerBusyError as exc:
        return jsonify({"success": False, "error": "tuner_busy",
                        "message": str(exc), "holders": exc.holders}), 503
    except Exception:   # noqa: BLE001 - a json answer the player can show, never an html page (#2668)
        logger.exception("live tune of %s failed", channel_id)
        return jsonify({"success": False, "error": "relay_failed",
                        "message": "The channel couldn't start on the server. The log has the details."}), 500
    # the first playlist, before the player asks for it (#2666): a cold
    # start takes a few seconds, and a source that refuses ends the relay
    state = sup.wait_ready(channel_id, timeout=_tune_wait())
    if state["failed"]:
        return jsonify({"success": False, "error": "stream_failed", "message": state["message"]}), 502
    from core.player.live import playback_settings
    session = dict(session, ready=state["ready"],
                   client_buffer_seconds=playback_settings.current()["client_buffer_seconds"])
    return jsonify({"success": True, "session": session, "channel": ch})


def _tune_wait() -> float:
    if os.environ.get("SOULSYNC_LIVE_TUNE_WAIT"):
        try:
            return float(os.environ["SOULSYNC_LIVE_TUNE_WAIT"])
        except ValueError:
            pass
    from core.player.live import playback_settings
    return float(playback_settings.current()["startup_timeout_seconds"])


@bp.route("/api/live/convert/<channel_id>", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_convert(channel_id):
    """the player got sound but no picture (#2697): convert this channel for
    everyone on it, once. {converted, reason}"""
    if not _may_watch(channel_id):
        return _not_yours()
    out = relay.get_supervisor().convert_now(channel_id)
    if out["converted"]:
        state = relay.get_supervisor().wait_ready(channel_id, timeout=_tune_wait())
        out["ready"] = state["ready"]
        if state["failed"]:
            return jsonify({"success": False, "error": "stream_failed", "message": state["message"]}), 502
    return jsonify({"success": True, **out})


@bp.route("/api/live/sessions", methods=["GET"])
@admin_only
def live_sessions():
    """the relays running now (viewers, mode and why) and the last ones
    stopped and why (#2699)"""
    sup = relay.get_supervisor()
    running = []
    for s in sup.active_sessions():
        diag = sup.diagnostics(s["channel_id"]) or s
        running.append({k: diag.get(k) for k in (
            "channel_id", "channel_name", "viewers", "started_at", "transcode", "encoder",
            "reason", "speed", "falling_behind", "running")})
    return jsonify({"success": True, "running": running, "stopped": sup.recent_stops()})


@bp.route("/api/live/group-access", methods=["GET", "PUT"])
@admin_only
def live_group_access():
    """which channel groups each permission template and profile may watch
    (#2696). PUT {rules: {templates: {id: {allow, deny}}, profiles: {...}}}.
    the answer has the lineup's groups, the templates and profiles, and for
    each what it would see"""
    from core.player.live import access
    db = _db()
    if request.method == "PUT":
        body = request.get_json(silent=True) or {}
        access.save(db, body.get("rules") if isinstance(body.get("rules"), dict) else {})
        _watch_cache.clear()
    rules = access.load(db)
    chans = store.list_channels(db)
    templates, profiles = [], []
    try:
        from database.music_database import MusicDatabase
        mdb = MusicDatabase()
        templates = [{"id": t["id"], "name": t.get("name") or t.get("slug") or str(t["id"])}
                     for t in (mdb.list_permission_templates() or [])]
        profiles = [{"id": p["id"], "name": p.get("name") or str(p["id"]),
                     "template_id": p.get("template_id"), "is_admin": bool(p.get("is_admin"))}
                    for p in (mdb.get_all_profiles() or [])]
    except Exception:  # noqa: BLE001 - the rules still show without names
        logger.debug("live group access: no templates or profiles readable", exc_info=True)
    for p in profiles:
        rule = access.rule_for(db, p["id"], template_id=p["template_id"])
        p["sees"] = len(access.filter_channels(chans, rule))
        p["rule_from"] = ("profile" if str(p["id"]) in rules["profiles"]
                          else "template" if p["template_id"] is not None
                          and str(p["template_id"]) in rules["templates"] else None)
    for t in templates:
        rule = rules["templates"].get(str(t["id"]))
        t["sees"] = len(access.filter_channels(
            chans, {"allow": {x.casefold() for x in rule["allow"]},
                    "deny": {x.casefold() for x in rule["deny"]}} if rule else None))
    return jsonify({"success": True, "rules": rules, "groups": access.lineup_groups(chans),
                    "channels": len(chans), "templates": templates, "profiles": profiles})


@bp.route("/api/live/leave/<channel_id>", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_leave(channel_id):
    relay.get_supervisor().leave(channel_id, _viewer_id())
    return jsonify({"success": True})


@bp.route("/api/live/stream/<channel_id>/<path:filename>", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_stream_file(channel_id, filename):
    if "/" in filename or "\\" in filename or ".." in filename:
        return jsonify({"success": False, "error": "Invalid segment name."}), 400
    if not _may_watch(channel_id):
        return _not_yours()
    sup = relay.get_supervisor()
    work_dir = sup.touch(channel_id, _viewer_id())
    if not work_dir or not os.path.isdir(work_dir):
        return jsonify({"success": False, "error": "Channel session not running."}), 404
    if filename.endswith(".m3u8") and sup.check_verify(channel_id):
        # it was copied, and browsers can't play its picture: converting now
        return jsonify({"success": False, "error": "Segment not ready yet."}), 404
    target = os.path.join(work_dir, filename)
    if not os.path.isfile(target):
        return jsonify({"success": False, "error": "Segment not ready yet."}), 404
    resp = send_from_directory(work_dir, filename)
    if filename.endswith(".m3u8"):
        resp.headers["Content-Type"] = "application/vnd.apple.mpegurl"
        resp.headers["Cache-Control"] = "no-store"
    else:
        resp.headers["Cache-Control"] = "private, max-age=10"
    return resp


@bp.route("/api/live/heartbeat/<channel_id>", methods=["POST"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_heartbeat(channel_id):
    if not _may_watch(channel_id):
        return _not_yours()
    work_dir = relay.get_supervisor().touch(channel_id, _viewer_id())
    if not work_dir:
        return jsonify({"success": False, "error": "Channel session not running."}), 404
    return jsonify({"success": True, "session": relay.get_supervisor().timeshift_status(channel_id)})


@bp.route("/api/live/sessions/<channel_id>/timeshift", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_timeshift(channel_id):
    if not _may_watch(channel_id):
        return _not_yours()
    info = relay.get_supervisor().timeshift_status(channel_id)
    if not info:
        return jsonify({"success": False, "error": "Channel session not running."}), 404
    return jsonify({"success": True, "session": info})


# ── DVR rules & recordings ───────────────────────────────────────────────

@bp.route("/api/live/dvr/rules", methods=["GET"])
@admin_only
def live_dvr_rules_list():
    return jsonify({"success": True, "rules": dvr.list_rules(_db())})


@bp.route("/api/live/dvr/rules", methods=["POST"])
@admin_only
def live_dvr_rules_add():
    body = request.get_json(silent=True) or {}
    try:
        rule = dvr.add_rule(
            _db(),
            name=body.get("name", ""),
            title_match=body.get("title_match", ""),
            channel_id=body.get("channel_id"),
            new_only=bool(body.get("new_only", False)),
            pad_before_min=int(body.get("pad_before_min", 1) or 0),
            pad_after_min=int(body.get("pad_after_min", 3) or 0),
            keep_limit=int(body.get("keep_limit", 0) or 0),
            library_type=body.get("library_type", "tv"),
            target_dir=body.get("target_dir", ""),
        )
    except dvr.DvrError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    eval_stats = dvr.evaluate_rules(_db())
    return jsonify({"success": True, "rule": rule, "evaluated": eval_stats}), 201


@bp.route("/api/live/dvr/rules/<rule_id>", methods=["DELETE"])
@admin_only
def live_dvr_rules_delete(rule_id):
    if not dvr.delete_rule(_db(), rule_id):
        return jsonify({"success": False, "error": "Rule not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/live/dvr/recordings", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def live_dvr_recordings_list():
    status = request.args.get("status")
    return jsonify({"success": True, "recordings": dvr.list_recordings(_db(), status=status)})


@bp.route("/api/live/dvr/recordings", methods=["POST"])
@requires_any(*VIEWER_SECTIONS)
def live_dvr_recordings_add():
    body = request.get_json(silent=True) or {}
    try:
        rec = dvr.schedule_recording(
            _db(),
            channel_id=body.get("channel_id", ""),
            title=body.get("title", ""),
            start_ts=float(body.get("start_ts", 0)),
            end_ts=float(body.get("end_ts", 0)),
            subtitle=body.get("subtitle"),
            episode_num=body.get("episode_num"),
            description=body.get("description"),
            pad_before_min=int(body.get("pad_before_min", 1) or 0),
            pad_after_min=int(body.get("pad_after_min", 3) or 0),
        )
    except (dvr.DvrError, TypeError, ValueError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, "recording": rec}), 201


@bp.route("/api/live/dvr/recordings/<rec_id>", methods=["DELETE"])
@admin_only
def live_dvr_recordings_delete(rec_id):
    delete_files = request.args.get("delete_files") == "1"
    if not dvr.cancel_recording(_db(), rec_id, delete_files=delete_files):
        return jsonify({"success": False, "error": "Recording not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/live/dvr/evaluate", methods=["POST"])
@admin_only
def live_dvr_evaluate():
    return jsonify({"success": True, **dvr.evaluate_rules(_db())})
