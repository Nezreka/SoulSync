"""REST API for Video Playlists and Up-Next manual auto-play (Web + Android/TV)."""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request, stream_with_context
import requests

from core.connect.device_access import device_playback
from core.permissions import public, requires_any
from core.player import trailer_stream as TS
from core.player import video_playlists as VP
from core.profile_context import get_current_profile_id

from utils.logging_config import get_logger

logger = get_logger("player_video_playlists")

bp = Blueprint("player_video_playlists_api", __name__)
VIDEO_SECTIONS = ("movies.access", "tv.access", "anime.access")


def _pdb():
    from api.player import player_db
    return player_db()


def _vdb():
    from api.video import get_video_db
    return get_video_db()


def _pid() -> int:
    try:
        return int(get_current_profile_id() or 1)
    except (TypeError, ValueError):
        return 1


# ── Up-Next for manual playback (TV episodes & movie collections) ────────

@bp.route("/api/player/up-next/<item_type>/<int:item_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_up_next(item_type: str, item_id: int):
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    res = VP.resolve_up_next(_vdb(), item_type, item_id, limit=limit)
    return jsonify({"success": True, **res})


def _youtube_capped() -> bool:
    """a rating cap keeps youtube from playing on by itself: a video has no
    rating to hold it to, so kids fail closed (the same rule as api/video/kids)"""
    from api.video.kids import VideoCap, video_cap
    cap = video_cap()
    if cap is None:
        return False
    return not (isinstance(cap, VideoCap) and cap.movie is None and cap.show is None)


@bp.route("/api/player/up-next/youtube/<video_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_up_next_youtube(video_id: str):
    """the next video in this one's channel for this profile (core/player/youtube.up_next)"""
    from core.player import playable
    from core.player import progress
    from core.player import youtube as YT
    try:
        playable.check("youtube")
    except playable.Refused as exc:
        return jsonify({"success": False, "error": exc.message}), exc.status
    if not video_id or len(video_id) > 64:
        return jsonify({"success": False, "error": "unknown video"}), 400
    if _youtube_capped():
        return jsonify({"success": True, "reason": "none", "items": []})
    try:
        limit = int(request.args.get("limit", 20))
    except (TypeError, ValueError):
        limit = 20
    watched = progress.finished_ids(_pdb(), _pid(), "youtube")
    conn = _vdb()._get_connection()
    try:
        res = YT.up_next(conn, video_id, watched, limit=limit)
    finally:
        conn.close()
    return jsonify({"success": True, **res})


# ── Video Playlists CRUD ─────────────────────────────────────────────────

@bp.route("/api/player/video-playlists", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_list():
    return jsonify({"success": True, "playlists": VP.list_playlists(_pdb(), _pid())})


@bp.route("/api/player/video-playlists", methods=["POST"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_create():
    body = request.get_json(silent=True) or {}
    try:
        pl = VP.create_playlist(
            _pdb(),
            _pid(),
            body.get("name", ""),
            description=body.get("description", ""),
            items=body.get("items") if isinstance(body.get("items"), list) else None,
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, "playlist": pl}), 201


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_get(playlist_id: int):
    pl = VP.get_playlist(_pdb(), _pid(), playlist_id)
    if not pl:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "playlist": pl})


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["PATCH"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_update(playlist_id: int):
    body = request.get_json(silent=True) or {}
    try:
        pl = VP.update_playlist(
            _pdb(),
            _pid(),
            playlist_id,
            name=body.get("name"),
            description=body.get("description"),
            item_order=body.get("item_order"),
        )
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    if not pl:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "playlist": pl})


@bp.route("/api/player/video-playlists/<int:playlist_id>", methods=["DELETE"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_delete(playlist_id: int):
    if not VP.delete_playlist(_pdb(), _pid(), playlist_id):
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True})


@bp.route("/api/player/video-playlists/<int:playlist_id>/items", methods=["POST"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_add_item(playlist_id: int):
    body = request.get_json(silent=True) or {}
    try:
        added = VP.add_item(_pdb(), _pid(), playlist_id, body)
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    if not added:
        return jsonify({"success": False, "error": "Playlist not found."}), 404
    return jsonify({"success": True, "item": added}), 201


@bp.route("/api/player/video-playlists/<int:playlist_id>/items/<int:entry_id>", methods=["DELETE"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def video_playlists_remove_item(playlist_id: int, entry_id: int):
    if not VP.remove_item(_pdb(), _pid(), playlist_id, entry_id):
        return jsonify({"success": False, "error": "Item not found."}), 404
    return jsonify({"success": True})


# ── In-App Trailer Stream Proxy ──────────────────────────────────────────

@bp.route("/api/player/trailer/<youtube_key>/stream", methods=["GET", "HEAD"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_trailer_stream(youtube_key: str):
    """Proxy a resolved YouTube trailer stream with Range support for in-app playback."""
    return _proxy_trailer(youtube_key)


@bp.route("/api/player/token-trailer/<youtube_key>/stream", methods=["GET", "HEAD"])
@public
def player_token_trailer_stream(youtube_key: str):
    """the trailer for a player that loads a url and can't send headers
    (roku's video node, the home hero's preview): the cast token in ?ct=,
    minted by /api/player/preview for this key, is the credential"""
    from api.player_stream import _verify_cast_token
    if _verify_cast_token(request.args.get("ct", ""), "trailer", youtube_key) is None:
        return jsonify({"success": False, "error": "invalid_cast_token"}), 401
    return _proxy_trailer(youtube_key)


# ── the tv home's hero preview (core/player/hero_preview.py) ──────────────

@bp.route("/api/player/preview/<kind>/<int:item_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_hero_preview(kind: str, item_id: int):
    """what the home hero plays while focus rests on a movie, show or
    episode: the 30 s before the resume point, the end of the episode before
    ("Previously"), the trailer, or nothing. {mode, label, clip, trailer, play}"""
    from core.player import hero_preview as HP
    if kind not in ("movie", "show", "episode"):
        return jsonify({"success": False, "error": "kind must be movie, show or episode"}), 400
    from api.player import _is_guest
    from api.video.kids import library_title_allowed, restricted_response, video_cap
    from core.video.watch_scope import current_watcher
    vdb = _vdb()
    title_kind, title_id = kind, item_id
    if kind == "episode":
        show_id = HP.show_of_episode(vdb, item_id)
        if show_id is None:
            return jsonify({"success": False, "error": "Episode not found."}), 404
        title_kind, title_id = "show", show_id
    cap = video_cap()
    if cap is not None and not library_title_allowed(vdb, title_kind, title_id, cap):
        return restricted_response(title_kind)
    pid = get_current_profile_id()

    def trailer_for(k: str, i: int):
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            return get_video_enrichment_engine().item_trailer(k, i)
        except Exception:  # noqa: BLE001 - no trailer is the art staying
            logger.debug("hero preview trailer lookup failed for %s %s", k, i, exc_info=True)
            return None

    try:
        plan = HP.build(vdb, _pdb(), kind=kind, item_id=item_id,
                        profile_id=int(pid) if pid is not None else None,
                        watcher_rows=current_watcher().rows, guest=_is_guest(pid),
                        trailer_for=trailer_for)
    except Exception:  # noqa: BLE001
        logger.exception("hero preview failed for %s %s", kind, item_id)
        return jsonify({"success": False, "error": "failed"}), 500
    signed = None
    if plan.get("trailer") and pid is not None:
        from urllib.parse import quote

        from api.player_stream import _request_device_id, _sign_cast_token
        key = plan["trailer"]["key"]
        ct = _sign_cast_token(int(pid), "trailer", key, None, device_id=_request_device_id())
        signed = f"/api/player/token-trailer/{key}/stream?ct={quote(ct, safe='')}"
    return jsonify({"success": True, "preview": HP.public_plan(plan, signed)})


@bp.route("/api/player/preview/youtube/<video_id>", methods=["GET"])
@device_playback
@requires_any(*VIDEO_SECTIONS)
def player_hero_preview_youtube(video_id: str):
    """the home hero's clip for a downloaded youtube video: the 30 s before
    the resume point, or its first 30 s ("start"). one that isn't downloaded
    is "none" (it plays from youtube's embed)"""
    from core.player import hero_preview as HP
    from core.player.sources.youtube import VIDEO_ID_CHARS
    if not (6 <= len(video_id) <= 20) or not set(video_id) <= VIDEO_ID_CHARS:
        return jsonify({"success": False, "error": "That isn't a YouTube video id."}), 400
    # youtube's own rule on its pages: any video access (it has no rating to cap)
    from api.player import _is_guest, _youtube_gate
    refused = _youtube_gate()
    if refused:
        return refused
    pid = get_current_profile_id()
    try:
        plan = HP.build_youtube(_vdb(), _pdb(), video_id=video_id,
                                profile_id=int(pid) if pid is not None else None, guest=_is_guest(pid))
    except Exception:  # noqa: BLE001
        logger.exception("hero preview failed for youtube %s", video_id)
        return jsonify({"success": False, "error": "failed"}), 500
    return jsonify({"success": True, "preview": HP.public_plan(plan)})


def _proxy_trailer(youtube_key: str):
    """a resolved youtube trailer, served from the LRU disk cache when warm,
    remuxed to 1080p MP4 when an adaptive avc1+mp4a pair is offered, or
    relayed with ranges (teeing complete 200 responses to disk; evicting and
    re-resolving once on upstream >=400 errors) (§11)."""
    from flask import send_file

    # 1. Disk cache hit: real Range 206 support with zero upstream contact
    cached = TS.cached_file(youtube_key)
    if cached is not None:
        ctype = "video/webm" if cached.suffix == ".webm" else "video/mp4"
        resp = send_file(cached, mimetype=ctype, conditional=True, as_attachment=False)
        resp.headers["Cache-Control"] = "private, max-age=300"
        return resp

    resolved = TS.resolve_trailer(youtube_key)
    if not resolved:
        return jsonify({"success": False, "error": "Trailer stream unavailable."}), 404

    range_hdr = request.headers.get("Range")

    # 3. 1080p adaptive avc1+mp4a remux into disk cache when available (falls back
    # seamlessly to the progressive proxy below on any failure)
    if (request.method == "GET" and not range_hdr
            and resolved.adaptive_video_url and resolved.adaptive_audio_url):
        remuxed = TS.remux_adaptive(youtube_key, resolved)
        if remuxed is not None:
            resp = send_file(remuxed, mimetype="video/mp4", conditional=True, as_attachment=False)
            resp.headers["Cache-Control"] = "private, max-age=300"
            return resp

    def _fetch(res_obj):
        req_headers = dict(res_obj.headers)
        if range_hdr:
            req_headers["Range"] = range_hdr
        return requests.get(res_obj.url, headers=req_headers, stream=True, timeout=(10, 30))

    # 2. Unstick failures: evict + re-resolve ONCE on upstream >=400
    upstream = None
    for attempt in range(2):
        try:
            upstream = _fetch(resolved)
        except requests.RequestException:
            return jsonify({"success": False, "error": "Could not reach trailer stream."}), 502
        if upstream.status_code < 400:
            break
        status_code = upstream.status_code
        upstream.close()
        upstream = None
        if attempt == 0:
            TS.forget(youtube_key)
            resolved = TS.resolve_trailer(youtube_key)
            if not resolved:
                return jsonify({"success": False, "error": f"Upstream returned {status_code}"}), 502
        else:
            return jsonify({"success": False, "error": f"Upstream returned {status_code}"}), 502

    assert upstream is not None
    ctype = upstream.headers.get("Content-Type", resolved.content_type)
    resp_headers: dict[str, str] = {
        "Content-Type": ctype,
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=300",
    }
    for hdr in ("Content-Length", "Content-Range"):
        val = upstream.headers.get(hdr)
        if val:
            resp_headers[hdr] = val

    if request.method == "HEAD":
        upstream.close()
        return Response(b"", status=upstream.status_code, headers=resp_headers)

    # Tee complete 200 responses (no Range request) into the disk cache
    ext = ".webm" if "webm" in str(ctype).lower() else ".mp4"
    tee_tmp = TS.begin_cache_temp(youtube_key, ext) if (upstream.status_code == 200 and not range_hdr) else None
    try:
        expected_len = int(upstream.headers.get("Content-Length") or 0)
    except ValueError:
        expected_len = 0

    def _generate():
        written = 0
        completed = False
        fh = None
        if tee_tmp is not None:
            try:
                fh = open(tee_tmp, "wb")
            except OSError:
                fh = None
        try:
            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    if fh is not None:
                        try:
                            fh.write(chunk)
                            written += len(chunk)
                        except OSError:
                            fh.close()
                            fh = None
                    yield chunk
            completed = True
        finally:
            upstream.close()
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            if tee_tmp is not None:
                if completed and written > 0 and (expected_len <= 0 or written >= expected_len):
                    TS.commit_cache_temp(tee_tmp, youtube_key, ext)
                else:
                    try:
                        tee_tmp.unlink(missing_ok=True)
                    except OSError:
                        pass

    return Response(
        stream_with_context(_generate()),
        status=upstream.status_code,
        headers=resp_headers,
    )
