"""Hear, for the app: hold the phone up, your own server says what's playing.

POST /api/hear/session              {session_id}
POST /api/hear/session/<id>/chunk   a piece of sound (the body, or the field
                                    ``audio``), with ?seq= and ?is_final=
GET  /api/hear/session/<id>         {state, result?}
POST /api/hear/like                 {title, artist, album?, track_id?, on?}
POST /api/hear/wishlist             {title, artist, album?, track_id?}

for paired devices and anybody signed in who may use music. a session is the
profile's that opened it. a few pieces are worked on at once, the next one is
told to try again (429) instead of holding a thread everybody shares. the
Shazam one is /api/listen/identify and has nothing to do with this.
"""

from __future__ import annotations

import threading
from typing import Any

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from core.connect.device_access import device_playback
from core.hear import sessions as hear_sessions
from core.permissions import requires
from utils.logging_config import get_logger

logger = get_logger("hear.routes")

bp = Blueprint("hear_routes", __name__)

_slots = threading.BoundedSemaphore(4)
_lookups = threading.BoundedSemaphore(3)

_DEPENDENCIES = ("get_database", "config_manager")
get_database: Any = None
config_manager = None

_store: hear_sessions.SessionStore | None = None
_store_lock = threading.Lock()


def configure(**deps: Any) -> None:
    unknown = set(deps) - set(_DEPENDENCIES)
    if unknown:
        raise KeyError(f"hear_routes.configure: unknown dependency {sorted(unknown)!r}")
    globals().update(deps)


def create_blueprint():
    return bp


def _get_store() -> hear_sessions.SessionStore:
    global _store
    with _store_lock:
        if _store is None:
            def _in_library(result):
                if get_database is None:
                    return None
                from core.library_scope import session_scope
                from core.player.sources.music import hides_explicit
                return hear_sessions.library_lookup(get_database(), result, scope=session_scope(),
                                                    hide_explicit=hides_explicit())
            _store = hear_sessions.SessionStore(config=config_manager, in_library=_in_library,
                                                standing=_standing)
        return _store


def _standing(result) -> dict:
    if get_database is None:
        return {}
    from core.hear import keep
    try:
        return keep.standing(get_database(), _me(), result)
    except Exception:  # noqa: BLE001 - the song is the answer, its buttons can wait
        logger.debug("hear: liked or wished for already? no answer", exc_info=True)
        return {}


def _me() -> int:
    from core.profile_context import get_current_profile_id
    return int(get_current_profile_id() or 0)


def _error(code: str, message: str, status: int):
    return jsonify({"success": False, "error": code, "message": message}), status


@bp.errorhandler(Exception)
def _hear_unhandled(error):
    if isinstance(error, HTTPException):
        return _error((error.name or "http_error").lower().replace(" ", "_"),
                      error.description or "The request could not be handled.",
                      error.code or 500)
    logger.error("hear: unhandled error: %s", error, exc_info=True)
    return _error("internal_error", "The identification failed on the server.", 500)


def _meta() -> tuple:
    """(seq, is_final) from query params, a JSON body, or form fields"""
    seq = request.args.get("seq")
    final = request.args.get("is_final")
    if request.is_json:
        body = request.get_json(silent=True) or {}
        if seq is None:
            seq = body.get("seq")
        if final is None:
            final = body.get("is_final")
    if seq is None and request.form:
        seq = request.form.get("seq")
    if final is None and request.form:
        final = request.form.get("is_final")
    try:
        seq_i = int(seq) if seq is not None else None
    except (TypeError, ValueError):
        seq_i = None
    is_final = str(final).strip().lower() in ("1", "true", "yes") if final is not None else False
    return seq_i, is_final


def _too_big() -> bool:
    """by what the request says of itself, before any of it is read"""
    return ((request.content_length or 0) > hear_sessions.MAX_CHUNK_BYTES
            or "chunked" in request.headers.get("Transfer-Encoding", "").lower())


def _chunk_bytes() -> bytes | None:
    upload = request.files.get("audio")
    if upload is not None:
        return upload.read()
    if request.is_json:
        return None   # a JSON body is meta, not audio
    return request.get_data(cache=False) or None


@bp.route("/api/hear/session", methods=["POST"])
@device_playback
@requires("music.access")
def start_session():
    why = hear_sessions.why_not(config_manager)
    if why:
        return _error("not_ready", why, 409)
    try:
        session = _get_store().create(_me())
    except hear_sessions.HearError as e:
        return _error(e.code, e.message, e.status)
    return jsonify({"success": True, "session_id": session.id, "state": session.state})


@bp.route("/api/hear/session/<session_id>/chunk", methods=["POST"])
@device_playback
@requires("music.access")
def add_chunk(session_id: str):
    session = _get_store().get(session_id, _me())
    if session is None:
        return _error("no_session", "That one is over. Start again.", 404)
    if _too_big():
        return _error("too_large", "That audio segment is too big, or doesn't say how big it is.", 413)
    data = _chunk_bytes()
    if not data:
        return _error("no_audio", "Send the segment as the request body or the multipart field 'audio'.", 400)
    if not _slots.acquire(blocking=False):
        return _error("busy", "Too many identifications are already running. Try again in a moment.", 429)
    try:
        seq, is_final = _meta()
        view = session.add_chunk(data, seq, is_final)
    except hear_sessions.HearError as e:
        return _error(e.code, e.message, e.status)
    finally:
        _slots.release()
    return jsonify({"success": True, **view})


@bp.route("/api/hear/session/<session_id>", methods=["GET"])
@device_playback
@requires("music.access")
def get_session(session_id: str):
    session = _get_store().get(session_id, _me())
    if session is None:
        return _error("no_session", "That one is over. Start again.", 404)
    return jsonify({"success": True, **session.view()})


def _keep(work):
    """one of the two buttons: (song, database, what this profile may play) -> an answer"""
    from core.hear import keep
    from core.library_scope import session_scope
    from core.player.sources.music import hides_explicit
    if not _me():
        return _error("signed_out", "Pick your profile first.", 401)
    body = request.get_json(silent=True)
    try:
        said = keep.said_song(body)
    except ValueError as e:
        return _error("bad_request", str(e), 400)
    if not _lookups.acquire(blocking=False):
        return _error("busy", "SoulSync is looking up other songs. Try again in a moment.", 429)
    try:
        out = work(keep, body, said, {"scope": session_scope(), "hide_explicit": hides_explicit()})
    except keep.NotSure as e:
        return _error("not_sure", str(e), 409)
    finally:
        _lookups.release()
    return jsonify({"success": True, **out})


@bp.route("/api/hear/like", methods=["POST"])
@device_playback
@requires("music.access")
def like_heard():
    """the heart under a found song. ``on: false`` takes it back"""
    def work(keep, body, said, may):
        out = keep.like(get_database(), _me(), said, on=body.get("on") is not False, **may)
        added_to = out.pop("playlist_id")
        if added_to:
            from core.playlists import auto_identify
            auto_identify.request(added_to)
        return out
    return _keep(work)


@bp.route("/api/hear/wishlist", methods=["POST"])
@device_playback
@requires("music.access")
def wish_for_heard():
    """a found song that isn't here, onto this profile's wishlist (or in line
    for an admin's yes)"""
    from core.permissions import can, enforcing, map_refuses, refusal
    if map_refuses("music.get", "ask"):
        return refusal("music.get")

    def work(keep, body, said, may):
        from api.wishlist_routes import _build_wishlist_route_runtime
        out = keep.wish(get_database(), _me(), said, _build_wishlist_route_runtime(), **may)
        return {**out, "mode": "download" if not enforcing() or can(None, "music.get", "download") else "ask"}
    return _keep(work)
