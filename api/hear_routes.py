"""Hear identify sessions — the app-facing half of song identification.

POST /api/hear/session                 start listening -> {session_id}
POST /api/hear/session/<id>/chunk      one audio segment (raw body, or the
                                       multipart field ``audio``); meta as
                                       query params or JSON fields:
                                       seq, is_final
GET  /api/hear/session/<id>            {state, result?} — the app long-polls

paired devices only: these routes carry the device marks
(@device_playback + @requires("music.access")) the device gate reads,
so an sdt_ token in X-Device-Token acts as its profile here, like the
rest of the player surface. a web session with music.access works too.

the audio goes nowhere else: segments are decoded in memory, the
landmarks are extracted by the one fp v1 extractor, the audio itself
is discarded when the session ends, and nothing about a session is
persisted (core/hear/sessions.py). the existing Shazam feature at
/api/listen/identify is a separate older thing and is untouched.

concurrency is bounded like listen's: a handful of chunk decodes at
once, and the next caller is answered 429 rather than queued — a
hung decode must not eat the thread pool every open tab shares. every
failure below the routes is a JSON answer, never Flask's HTML page.
"""

from __future__ import annotations

import hashlib
import threading
from typing import Any

from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from core.connect.device_access import device_playback, request_token
from core.hear import sessions as hear_sessions
from core.permissions import requires
from core.profile_context import get_current_profile_id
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
                return hear_sessions.library_lookup(get_database(), result)
            _store = hear_sessions.SessionStore(config=config_manager, in_library=_in_library)
        return _store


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


def _owner_key() -> str:
    """who is asking: a paired device by a hash of its token (the raw
    token is never kept), a web caller by profile. a session belongs
    to its creator; everyone else reads it as no session at all"""
    token = request_token(request.headers)
    if token:
        return "device:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
    return f"profile:{get_current_profile_id()}"


def _chunk_bytes():
    """the segment's bytes, or an error answer. the size is judged on
    Content-Length before a byte is read (a chunked upload declares
    none and is refused, like listen's), and the read itself is capped
    one byte past the limit so an over-cap body is never fully pulled
    in just to be measured"""
    length = request.content_length
    if length is None:
        return None, _error("length_required", "Send the segment with its size (Content-Length).", 411)
    if length > hear_sessions.MAX_CHUNK_BYTES:
        return None, _error("too_large", "That audio segment is too big.", 413)
    upload = request.files.get("audio")
    if upload is not None:
        data = upload.read(hear_sessions.MAX_CHUNK_BYTES + 1)
    elif request.is_json:
        data = None   # a JSON body is meta, not audio
    else:
        data = request.stream.read(hear_sessions.MAX_CHUNK_BYTES + 1)
    if data is not None and len(data) > hear_sessions.MAX_CHUNK_BYTES:
        return None, _error("too_large", "That audio segment is too big.", 413)
    return data or None, None


@bp.route("/api/hear/session", methods=["POST"])
@device_playback
@requires("music.access")
def start_session():
    try:
        session = _get_store().create(owner=_owner_key())
    except hear_sessions.HearError as e:
        return _error(e.code, e.message, e.status)
    return jsonify({"success": True, "session_id": session.id, "state": session.state})


@bp.route("/api/hear/session/<session_id>/chunk", methods=["POST"])
@device_playback
@requires("music.access")
def add_chunk(session_id: str):
    session = _get_store().get(session_id, owner=_owner_key())
    if session is None:
        return _error("no_session", "That listen session is gone. Start again.", 404)
    data, problem = _chunk_bytes()
    if problem is not None:
        return problem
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
    session = _get_store().get(session_id, owner=_owner_key())
    if session is None:
        return _error("no_session", "That listen session is gone. Start again.", 404)
    return jsonify({"success": True, **session.view()})
