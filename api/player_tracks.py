"""a video's audio and subtitle tracks for the player, and its subtitles.

    GET /api/player/tracks/<item_type>/<item_id>?part=     {audio, subtitles, chapters, markers}
    GET /api/player/markers/<item_type>/<item_id>?part=    {markers}
    GET /api/player/subtitle/<item_type>/<item_id>?part=&sub=s0|x0
                                                           WebVTT
    GET /api/player/chapters/<item_type>/<item_id>?part=   {chapters}
    GET /api/player/chapter-thumb/<item_type>/<item_id>/<n>?part=&v=
                                                           a chapter's picture
    PUT /api/player/subtitle-delay/<item_type>/<item_id>?part=&sub=x0
        {"delay_ms": -1200}                                {delay_ms}
    PUT /api/player/track-pick/<item_type>/<item_id>?part=
        {"audio": 1} and / or {"subtitle": "s2" or null}   {pick}

``pick`` in the tracks answer is what to start with: {audio, subtitle, burn}
from core/player/track_choice (the profile's languages, and what it picked
by hand for this film or show, which the last route remembers).

each subtitle in the tracks answer carries this profile's saved ``delay_ms``
for that subtitle file (the web player and the app both use it), ``ai`` for
one whisper made, and ``low_confidence`` when whisper wasn't sure.

the same play check as the bytes (core/player/playable.resolve). audio
tracks are numbered among the file's audio, subtitles ``s<n>`` (in the
file, among its subtitles) or ``x<n>`` (a file beside it). an image
subtitle can't be WebVTT: the player burns it in through the converter.

a chapter carries ``thumb``, its picture's url, once the background worker
has made it (core/player/chapter_thumbs.py), else null. the chapters route
is for a detail page: it never reads the file, only what the worker and the
player already know, so a page of cards costs nothing.
"""

from __future__ import annotations

import os

from flask import Blueprint, Response, jsonify, request, send_file

from core.connect.device_access import device_playback
from core.permissions import requires_any
from utils.logging_config import get_logger

logger = get_logger("player.tracks")

bp = Blueprint("player_tracks", __name__)

VIDEO_TYPES = ("movie", "episode", "youtube", "home")
SECTIONS = ("movies.access", "tv.access", "anime.access")


def create_blueprint():
    return bp


def _refused(e):
    return jsonify({"success": False, "error": e.code, "message": e.message}), e.status


def _probe_args(source):
    from core.player import tracks as K
    from core.player import transcode as T
    ffmpeg = T.ffmpeg_path()
    if not ffmpeg:
        return None
    origin = source.path if source.mode == "file" else source.url
    extra = getattr(source, "extra", None) or {}
    key = K.file_key(source.path, ("media-file", extra.get("file_id"), origin if source.mode == "file" else None))
    return origin, ffmpeg, key


def _persist_video_facts(source, tracks) -> None:
    """best-effort, idempotent write-back of probed video facts to media_files
    so subsequent plays (and server restarts) skip ffprobe (§8)"""
    if source.mode != "file":
        return
    file_id = (getattr(source, "extra", None) or {}).get("file_id")
    if file_id is None or not tracks:
        return
    video = (tracks.get("video") or [None])[0]
    if not isinstance(video, dict) or not video:
        return
    bit_depth = video.get("bit_depth")
    pix_fmt = video.get("pix_fmt")
    interlaced = 1 if video.get("interlaced") else 0
    bits = video.get("bitrate")
    if not bits:
        fmt = tracks.get("format") or {}
        if fmt.get("bitrate"):
            bits = fmt["bitrate"] - sum(a.get("bitrate") or 0 for a in tracks.get("audio") or [])
    kbps = int(bits / 1000) if bits and bits > 0 else None
    if bit_depth is None and pix_fmt is None and kbps is None:
        return
    try:
        from api.video import get_video_db
        with get_video_db()._get_connection() as conn:
            conn.execute(
                "UPDATE media_files SET bit_depth = COALESCE(?, bit_depth), "
                "pix_fmt = COALESCE(?, pix_fmt), interlaced = ?, "
                "video_bitrate_kbps = COALESCE(?, video_bitrate_kbps) WHERE id = ?",
                (bit_depth, pix_fmt, interlaced, kbps, int(file_id)),
            )
            conn.commit()
    except Exception:  # noqa: BLE001 - best-effort cache write-back never fails a play
        logger.debug("couldn't persist video facts for media_file %s", file_id, exc_info=True)


def source_probe(source):
    """(probed_tracks, origin, ffmpeg, key) for a resolved video, without
    scanning the folder for sidecar subtitles. None without ffmpeg"""
    from core.player import tracks as K
    from core.player import transcode as T
    args = _probe_args(source)
    if args is None:
        return None
    origin, ffmpeg, key = args
    was_cached = K.cached(key) is not None
    probed = K.probe(T.ffprobe_for(ffmpeg), origin, key)
    if not was_cached and probed.get("video"):
        _persist_video_facts(source, probed)
    return probed, origin, ffmpeg, key


def source_tracks(source):
    """(tracks, origin, ffmpeg, key) for a resolved video, or None without ffmpeg"""
    from core.player import tracks as K
    from core.player import transcode as T
    args = _probe_args(source)
    if args is None:
        return None
    origin, ffmpeg, key = args
    was_cached = K.cached(key) is not None
    found = K.all_tracks(T.ffprobe_for(ffmpeg), origin, key, source.path)
    if not was_cached:
        probed = K.cached(key)
        if probed and probed.get("video"):
            _persist_video_facts(source, probed)
    return found, origin, ffmpeg, key


def _resolve(item_type, item_id):
    from core.player.playable import resolve
    if item_type not in VIDEO_TYPES:
        from core.player.playable import Refused
        raise Refused(400, "not_video", "Only video has tracks.")
    return resolve(item_type, item_id, request.args.get("part"))


def _video_key(source) -> str:
    """what a saved delay is filed under: the file on this box, or the
    media server's file id for a relayed stream"""
    if source.mode == "file" and source.path:
        return str(source.path)
    return "media-file:%s" % (source.extra.get("file_id") or source.url or "")


def _sub_key(sub) -> tuple:
    """(key, signature) of one subtitle: a sidecar by its name (and size +
    mtime, so a replaced file starts at 0), a track in the file by its id"""
    import os
    from core.player import tracks as K
    if sub.get("external") and sub.get("path"):
        return os.path.basename(sub["path"]), K.sidecar_sig(sub["path"])
    return str(sub.get("id")), ""


def _profile():
    from core.profile_context import get_current_profile_id
    try:
        return int(get_current_profile_id() or 0) or None
    except (TypeError, ValueError):
        return None


def pick_for(item_type, item_id, source, found):
    """what this profile starts with: {audio, subtitle, burn}, or None when
    that can't be said (the player then takes the file's own)"""
    from core.player import settings
    from core.player import track_choice as C
    try:
        from api.player import player_db
        pid, db = _profile(), player_db()
        prefs = settings.get(db, pid) if pid else settings.defaults()
        out = C.choose(found, C.settled(prefs), C.kept_for(db, pid, C.title_of(item_type, item_id, source)))
        if out["burn"] is not None and found.get("video") is not None:
            from api.player_stream import _four_k_refused
            if _four_k_refused(source, "original", out["audio"], out["burn"]) is not None:
                out["burn"] = None      # a 4K picture nobody may convert, just to draw words on it
        return out
    except Exception:  # noqa: BLE001 - it plays regardless
        logger.debug("track choice for %s %s failed", item_type, item_id, exc_info=True)
        return None


def wanted_sound(item_type, item_id):
    """the language this profile hears a title in: what it picked by hand for
    it, else its own. None: whatever the file starts with"""
    from core.player import settings
    from core.player import track_choice as C
    from core.player.sources.video import track_title
    try:
        from api.player import player_db
        pid, db = _profile(), player_db()
        kept = C.kept_for(db, pid, track_title(item_type, item_id) or f"{item_type}:{item_id}") or {}
        said = kept.get("audio") or C.settled(settings.get(db, pid) if pid else settings.defaults())["audio_language"]
        return None if said == C.FILE else said
    except Exception:  # noqa: BLE001 - it plays regardless
        logger.debug("no language for %s %s", item_type, item_id, exc_info=True)
        return None


def start_pick(item_type, item_id, source, converted=False):
    """the same for the answer that starts a video, before its tracks were
    asked for. the file is only read when it matters: one spoken in your
    language alone starts at once, and None lets the tracks answer say the rest.
    not for a converted one: its picture subtitles are drawn in from the start,
    or the converter starts over a second later"""
    from core.player import settings
    from core.player import track_choice as C
    langs = [x for x in str((source.private or {}).get("audio_languages") or "").split(",") if x.strip()]
    if len(langs) == 1 and not converted:
        try:
            from api.player import player_db
            pid, db = _profile(), player_db()
            prefs = C.settled(settings.get(db, pid) if pid else settings.defaults())
            if (prefs["audio_language"] == C.FILE or C.same(langs[0], prefs["audio_language"])) \
                    and prefs["subtitles"] != "always" \
                    and not C.kept_for(db, pid, C.title_of(item_type, item_id, source)):
                return None
        except Exception:  # noqa: BLE001 - it plays regardless
            logger.debug("track choice for %s %s failed", item_type, item_id, exc_info=True)
            return None
    found = source_tracks(source)
    return pick_for(item_type, item_id, source, found[0]) if found else None


def _decorate(source, subs) -> None:
    """this profile's delay per subtitle, and the ai confidence flag"""
    pid = _profile()
    try:
        from core.video.subtitles.ai import guards
        from api.video import get_video_db
        db = get_video_db()
    except Exception:  # noqa: BLE001 - extras, never a failed tracks answer
        return
    try:
        saved = db.subtitle_delays_for(pid, _video_key(source)) if pid else {}
    except Exception:  # noqa: BLE001
        saved = {}
    for sub in subs:
        key, sig = _sub_key(sub)
        d, at_sig = saved.get(key, (0, ""))
        sub["delay_ms"] = 0 if (sig and at_sig and sig != at_sig) else d
        sub.setdefault("ai", False)
        if sub.get("ai") and sub.get("path"):
            try:
                job = db.ai_job_for_output(sub["path"])
            except Exception:  # noqa: BLE001
                job = None
            conf = (job or {}).get("confidence")
            sub["low_confidence"] = conf is not None and float(conf) < guards.LOW_CONFIDENCE


@bp.route("/api/player/tracks/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def tracks(item_type, item_id):
    from core.player import tracks as K
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    found = source_tracks(source)
    if found is None:
        return jsonify({"success": True, "audio": [], "subtitles": [], "unavailable": "no ffmpeg",
                        "markers": _markers(item_type, source, [])})
    subs = [dict(x) for x in found[0]["subtitles"]]
    _decorate(source, subs)
    out = K.public(dict(found[0], subtitles=subs))
    found_markers = _markers(item_type, source, out.get("chapters") or [])
    if out.get("chapters"):
        out["chapters"] = _with_thumbs(item_type, item_id, source, out["chapters"])
    # which file these are from: a player that got another copy asks for that one's
    out["pick"] = pick_for(item_type, item_id, source, dict(found[0], subtitles=subs))
    return jsonify({"success": True, **out, "markers": found_markers,
                    "file_id": source.extra.get("file_id")})


@bp.route("/api/player/subtitle-delay/<item_type>/<path:item_id>", methods=["PUT"])
@requires_any(*SECTIONS)
@device_playback
def subtitle_delay(item_type, item_id):
    """save this profile's delay for one subtitle of one file (0 clears)"""
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    pid = _profile()
    if not pid:
        return jsonify({"success": False, "error": "no_profile", "message": "Pick a profile first."}), 400
    body = request.get_json(silent=True) or {}
    try:
        delay = int(round(float(body.get("delay_ms"))))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "bad_delay", "message": "delay_ms must be a number."}), 400
    found = source_tracks(source)
    if found is None:
        return jsonify({"success": False, "error": "no_ffmpeg", "message": "SoulSync can't find ffmpeg."}), 503
    want = request.args.get("sub") or ""
    pick = next((x for x in found[0]["subtitles"] if x["id"] == want), None)
    if pick is None:
        return jsonify({"success": False, "error": "not_found", "message": "There's no such subtitle."}), 404
    key, sig = _sub_key(pick)
    from api.video import get_video_db
    stored = get_video_db().subtitle_delay_set(pid, _video_key(source), key, delay, sig)
    return jsonify({"success": True, "delay_ms": stored})


@bp.route("/api/player/track-pick/<item_type>/<path:item_id>", methods=["PUT"])
@requires_any(*SECTIONS)
@device_playback
def track_pick(item_type, item_id):
    """remember the audio track or subtitle this profile picked, for the film
    or the whole show"""
    from api.player import player_db
    from core.player import track_choice as C
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    pid = _profile()
    if not pid:
        return jsonify({"success": False, "error": "no_profile", "message": "Pick a profile first."}), 400
    body = request.get_json(silent=True)
    changes = {k: body[k] for k in ("audio", "subtitle") if k in body} if isinstance(body, dict) else {}
    if not changes:
        return jsonify({"success": False, "error": "nothing", "message": "Nothing to remember."}), 400
    found = source_tracks(source)
    if found is None:
        return jsonify({"success": False, "error": "no_ffmpeg", "message": "SoulSync can't find ffmpeg."}), 503
    try:
        C.keep(player_db(), pid, C.title_of(item_type, item_id, source), found[0], changes)
    except ValueError as e:
        return jsonify({"success": False, "error": "not_found", "message": str(e)}), 404
    return jsonify({"success": True, "pick": pick_for(item_type, item_id, source, found[0])})


def _thumb_key(item_type, source):
    """the chapter pictures' key for a resolved movie or episode, or None"""
    from core.player import chapter_thumbs as C
    file_id = source.extra.get("file_id")
    if item_type not in ("movie", "episode") or not file_id:
        return None
    from api.video import get_video_db
    return C.key_for_media_file(get_video_db(), file_id)


def _with_thumbs(item_type, item_id, source, chapters):
    from core.player import chapter_thumbs as C
    try:
        manifest = C.read_manifest(_thumb_key(item_type, source))
    except Exception:  # noqa: BLE001 - chapters without pictures still work
        logger.debug("chapter pictures for %s %s", item_type, item_id, exc_info=True)
        manifest = None
    return C.attach(chapters, manifest, item_type=item_type, item_id=item_id,
                    file_id=source.extra.get("file_id"))


@bp.route("/api/player/chapters/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def chapters(item_type, item_id):
    """a movie's or an episode's chapters with their pictures, for its
    detail page. from the pictures' manifest, else from a probe the player
    already made; never reads the file"""
    from core.player import chapter_thumbs as C
    from core.player import tracks as K
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    file_id = source.extra.get("file_id")
    key = _thumb_key(item_type, source)
    manifest = C.read_manifest(key)
    found = C.from_manifest(manifest, item_type=item_type, item_id=item_id, file_id=file_id)
    if not found and source.mode == "file" and source.path:
        size = (source.extra.get("file") or {}).get("size_bytes")
        probed = K.cached(K.file_key(source.path, None)) or K.cached_like(
            os.path.basename(source.path), size)
        if probed and probed.get("chapters"):
            found = C.attach(probed["chapters"], manifest, item_type=item_type, item_id=item_id,
                             file_id=file_id)
    return jsonify({"success": True, "chapters": found, "file_id": file_id})


@bp.route("/api/player/chapter-thumb/<item_type>/<path:item_id>/<int:index>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def chapter_thumb(item_type, item_id, index):
    """one chapter's picture. the same play check as the video itself, so a
    profile never sees a frame of something it can't watch. 404 until the
    worker has made it"""
    from core.player import chapter_thumbs as C
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    path = C.thumb_path(_thumb_key(item_type, source), index)
    if path is None:
        return jsonify({"success": False, "error": "not_found",
                        "message": "That chapter has no picture yet."}), 404
    res = send_file(str(path), mimetype="image/webp" if path.suffix == ".webp" else "image/jpeg",
                    conditional=True, max_age=0)
    # a picture is made once; a remade one has a new ?v=, so it never goes stale
    res.headers["Cache-Control"] = ("private, max-age=31536000, immutable" if request.args.get("v")
                                    else "private, max-age=3600")
    return res


def _markers(item_type, source, chapters):
    """skip markers beside the chapters (core/video/markers): intro,
    credits, recap, from the best source each. a home video or a youtube
    clip has only what its chapters say."""
    from core.video.markers import merge, service
    duration = source.duration
    if not duration:
        duration = (source.extra.get("file") or {}).get("runtime_seconds")
    if item_type not in ("movie", "episode") or not source.extra.get("file_id"):
        return [merge.public(m) for m in merge.best(merge.from_chapters(chapters, duration), (), duration)]
    from api.video import get_video_db
    return service.player_markers(get_video_db(), source.extra["file_id"], chapters, duration,
                                  source.path if source.mode == "file" else None)


@bp.route("/api/player/markers/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def markers(item_type, item_id):
    """only the skip markers, for a client that reads tracks elsewhere. the
    chapters count when the file was already probed (a play reads them)."""
    from core.player import tracks as K
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    origin = source.path if source.mode == "file" else source.url
    key = K.file_key(source.path, ("media-file", source.extra.get("file_id"),
                                   origin if source.mode == "file" else None))
    probed = K.cached(key) or {}
    return jsonify({"success": True, "markers": _markers(item_type, source, probed.get("chapters") or [])})


@bp.route("/api/player/subtitle/<item_type>/<path:item_id>", methods=["GET"])
@requires_any(*SECTIONS)
@device_playback
def subtitle(item_type, item_id):
    from core.player import tracks as K
    from core.player.playable import Refused
    try:
        source = _resolve(item_type, item_id)
    except Refused as e:
        return _refused(e)
    found = source_tracks(source)
    if found is None:
        return jsonify({"success": False, "error": "no_ffmpeg",
                        "message": "SoulSync can't find ffmpeg, so it can't read subtitles."}), 503
    all_tracks, origin, ffmpeg, key = found
    want = request.args.get("sub") or ""
    pick = next((s for s in all_tracks["subtitles"] if s["id"] == want), None)
    if pick is None:
        return jsonify({"success": False, "error": "not_found", "message": "There's no such subtitle."}), 404
    if pick["kind"] != "text":
        return jsonify({"success": False, "error": "image",
                        "message": "This subtitle is pictures; the player draws it in instead."}), 400
    try:
        # a sidecar is kept by path + size + mtime: a resync, an upgrade or
        # a manual replace shows at once instead of the old cached WebVTT
        cache_key = K.sidecar_key(pick["path"]) if pick["external"] else key
        if pick["external"]:
            text = K.to_vtt(ffmpeg, pick["path"], None, cache_key)
        else:
            text = K.to_vtt(ffmpeg, origin, int(pick["id"][1:]), key)
    except Exception:  # noqa: BLE001
        logger.exception("subtitle %s of %s %s failed", want, item_type, item_id)
        return jsonify({"success": False, "error": "failed", "message": "Couldn't read that subtitle."}), 500
    import hashlib
    etag = hashlib.sha1(repr((cache_key, want)).encode()).hexdigest()[:20]
    if request.if_none_match and etag in request.if_none_match:
        return Response(status=304, headers={"ETag": f'"{etag}"', "Cache-Control": "private, no-cache"})
    # no-cache: the browser asks again each time (a 304 while the file is the
    # same), so a rewritten subtitle is never served stale from its cache
    return Response(text, mimetype="text/vtt", headers={"Cache-Control": "private, no-cache", "ETag": f'"{etag}"'})


@bp.route("/api/player/lyrics/track/<int:track_id>", methods=["GET"])
@requires_any("music.access")
@device_playback
def lyrics(track_id):
    """a library track's lyrics: synced (LRC), enhanced (word-by-word ELRC), and plain.
    checks local sidecars/tags first, then walks enabled online providers (ISRC-first,
    ±2s duration matched, preferring word > line > plain)."""
    from api.stats import lyrics_answer
    from core.player.playable import Refused, resolve
    try:
        source = resolve("track", str(track_id))
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    from database.music_database import get_database
    with get_database()._get_connection() as conn:
        row = conn.execute(
            "SELECT t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), al.title, t.duration, t.isrc "
            "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
            "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id = ?",
            (int(track_id),)).fetchone()
        if not row:
            return jsonify({"success": False, "error": "not_found", "message": "No such track."}), 404
        title, artist, album, duration_ms, isrc = row
        local = source.path if source.mode == "file" else None
        source_override = (request.args.get("source") or "").strip() or None
        skip_cache = request.args.get("refresh") in ("1", "true", "yes")
        try:
            out, status = lyrics_answer(
                title or "",
                artist or "",
                album or None,
                int((duration_ms or 0) / 1000) or None,
                local,
                isrc=isrc or None,
                multi_source=True,
                source_override=source_override,
                skip_cache=skip_cache,
                db_conn=conn,
            )
        except Exception:  # noqa: BLE001
            logger.exception("player lyrics failed for track %s", track_id)
            return jsonify({"success": False, "error": "failed", "message": "Couldn't get the lyrics."}), 500
    return jsonify(out), status


@bp.route("/api/player/lyrics/sources", methods=["GET"])
@requires_any("music.access")
@device_playback
def lyrics_sources_status():
    """Return configured lyrics provider order/toggles and AI translation status."""
    from core import lyrics_providers, lyrics_translate
    from core.settings import config_manager

    return jsonify({
        "success": True,
        **lyrics_providers.provider_catalog(config_manager),
        "ai": lyrics_translate.ai_public_status(config_manager),
    })


@bp.route("/api/player/lyrics/track/<int:track_id>/translate", methods=["POST"])
@requires_any("music.access")
@device_playback
def lyrics_translate_route(track_id):
    """Translate and/or romanise a track's lyrics, cached per track + language."""
    from core import lyrics_enhanced as LE
    from core import lyrics_local as LL
    from core import lyrics_translate as LT
    from core.player.playable import Refused, resolve
    from core.settings import config_manager
    from database.music_database import get_database

    try:
        source = resolve("track", str(track_id))
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status

    body = request.get_json(silent=True) or {}
    mode = str(body.get("mode") or "translate").strip().lower()
    target_language = (body.get("target_language") or "").strip() or None
    force = bool(body.get("force", False))
    lines = body.get("lines")

    if not isinstance(lines, list) or not lines:
        local = LL.read_local_rich(source.path if source.mode == "file" else None)
        if local["synced"]:
            lines = [entry["text"] for entry in LE.parse_enhanced_lrc(local["synced"])]
        elif local["plain"]:
            lines = [ln.strip() for ln in local["plain"].splitlines() if ln.strip()]
        else:
            return jsonify({"success": False, "error": "No lyrics available to translate"}), 400

    clean_lines = [str(ln or "") for ln in lines[:500]]
    with get_database()._get_connection() as conn:
        res = LT.translate_or_romanise_lyrics(
            clean_lines,
            track_id=int(track_id),
            target_language=target_language,
            mode=mode,
            config_manager=config_manager,
            db_conn=conn,
            force=force,
        )
    status = 200 if res.get("success") else (400 if res.get("configured") is False else 502)
    return jsonify(res), status


@bp.route("/api/player/lyrics/track/<int:track_id>/offset", methods=["POST"])
@requires_any("music.access")
def lyrics_offset_route(track_id):
    """Shift a track's synced/enhanced lyrics timing offset and save to file + .lrc/.elrc."""
    from core import lyrics_editor
    from core.player.playable import Refused, resolve
    from core.profile_context import is_admin_request
    from core.settings import config_manager
    from database.music_database import get_database

    if not is_admin_request():
        return jsonify({"success": False, "error": "Admin access required"}), 403
    try:
        resolve("track", str(track_id))
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status

    body = request.get_json(silent=True) or {}
    try:
        offset_ms = int(body.get("offset_ms", 0))
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "offset_ms must be an integer"}), 400
    if abs(offset_ms) > 600_000:
        return jsonify({"success": False, "error": "offset_ms out of range"}), 400

    with get_database()._get_connection() as conn:
        res = lyrics_editor.shift_track_lyrics_offset(
            conn,
            int(track_id),
            offset_ms,
            config_manager=config_manager,
            fallback_synced=body.get("synced"),
            fallback_enhanced=body.get("enhanced"),
        )
    if res.get("not_found"):
        return jsonify(res), 404
    if res.get("locked"):
        return jsonify(res), 423
    return jsonify(res), (200 if res.get("success") else 400)


@bp.route("/api/player/lyrics/track/<int:track_id>", methods=["PUT"])
@requires_any("music.access")
def lyrics_edit_route(track_id):
    """Save edited synced / enhanced / plain lyrics (with optional offset_ms) to file + sidecars."""
    from core import lyrics_editor
    from core.player.playable import Refused, resolve
    from core.profile_context import is_admin_request
    from core.settings import config_manager
    from database.music_database import get_database

    if not is_admin_request():
        return jsonify({"success": False, "error": "Admin access required"}), 403
    try:
        resolve("track", str(track_id))
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status

    body = request.get_json(silent=True) or {}
    try:
        offset_ms = int(body.get("offset_ms", 0) or 0)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "offset_ms must be an integer"}), 400

    with get_database()._get_connection() as conn:
        res = lyrics_editor.save_track_lyrics(
            conn,
            int(track_id),
            synced=body.get("synced"),
            enhanced=body.get("enhanced"),
            plain=body.get("plain"),
            offset_ms=offset_ms,
            config_manager=config_manager,
        )
    if res.get("not_found"):
        return jsonify(res), 404
    if res.get("locked"):
        return jsonify(res), 423
    return jsonify(res), (200 if res.get("success") else 400)


@bp.route("/api/player/loudness", methods=["GET"])
@requires_any("music.access")
@device_playback
def loudness():
    """?ids=1,2,3 (library track ids, up to 500): each one's gains and peaks
    for the file the player would play, null when not known yet. for a
    client levelling a queue it fetched ahead (Android, a pre-cache)."""
    from core import loudness as L
    from database.music_database import get_database
    raw = (request.args.get("ids") or "").split(",")
    ids = []
    for part in raw:
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    if not ids:
        return jsonify({"success": False, "error": "bad_ids", "message": "Pass ids=1,2,3."}), 400
    if len(ids) > 500:
        return jsonify({"success": False, "error": "too_many", "message": "At most 500 ids at once."}), 400
    with get_database()._get_connection() as conn:
        found = L.for_tracks(conn, ids)
    return jsonify({"success": True, "reference_lufs": L.reference_lufs(),
                    "tracks": {str(k): v for k, v in found.items()}})
