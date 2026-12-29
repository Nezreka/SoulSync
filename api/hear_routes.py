"""Hear, for the app: hold the phone up, your own server says what's playing.

POST /api/hear/session              {session_id}
POST /api/hear/session/<id>/chunk   a piece of sound (the body, or the field
                                    ``audio``), with ?seq= and ?is_final=
GET  /api/hear/session/<id>         {state, result?}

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

_DEPENDENCIES = ("get_database", "config_manager")
get_database = None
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
            _store = hear_sessions.SessionStore(config=config_manager, in_library=_in_library)
        return _store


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
