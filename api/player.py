"""the /player app's own endpoints: where each profile is in what it plays.

every route reads and writes the caller's own rows only. the profile comes
from the session (get_current_profile_id), never from the request, so there
is no way to name someone else's.
"""

from __future__ import annotations

import re
import threading
import time

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import requires, requires_any, self_only
from core.player import catalog, progress, watched
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("player")

bp = Blueprint("player", __name__)


def create_blueprint():
    return bp


def get_database():
    """the music library (the guide's music channels read it)"""
    from database.music_database import get_database as _get
    return _get()


def player_db():
    """player.db: progress, favorite channels, home layouts"""
    from database.player_database import get_player_database
    return get_player_database()


def _profile():
    pid = get_current_profile_id()
    return int(pid) if pid is not None else None


def _is_guest(pid):
    """the guest profile (core/guest.py): it records nothing, so it's shown
    no watch state. unreadable reads as not the guest, as before it existed"""
    if pid is None:
        return False
    try:
        from core.guest import is_guest
        return bool(is_guest(pid))
    except Exception:  # noqa: BLE001
        return False


def _signed_out():
    return jsonify({"success": False, "error": "Not signed in"}), 401


def _bad(message):
    return jsonify({"success": False, "error": str(message)}), 400


def _failed(what, message="Something went wrong saving your place"):
    logger.exception("player %s failed", what)
    return jsonify({"success": False, "error": message}), 500


@bp.route("/api/player/progress", methods=["GET"])
@device_playback
@self_only
def get_progress():
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        row = progress.get(player_db(), pid, request.args.get("item_type"),
                           request.args.get("item_id"))
        if row:
            row = _link_youtube([row])[0]
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("read")
    return jsonify({"success": True, "progress": row})


@bp.route("/api/player/progress", methods=["PUT"])
@device_playback
@self_only
def put_progress():
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    finished = body.get("finished")
    if finished is not None and not isinstance(finished, bool):
        return _bad("finished must be true or false")
    try:
        before = progress.get(player_db(), pid, body.get("item_type"), body.get("item_id"))
        row = progress.save(player_db(), pid, body.get("item_type"), body.get("item_id"),
                            body.get("position_seconds"), body.get("duration_seconds"),
                            finished=finished, meta=body.get("meta"))
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("save")
    # Sync resume offset or completion back to Plex/Jellyfin in the background
    itype = body.get("item_type")
    iid = body.get("item_id")
    if itype in ("movie", "episode") and _may_see_title(str(itype), str(iid or "")):
        if row.get("finished"):
            # once: the credits are saved every few seconds, and each one told plex it was played again
            if not (before or {}).get("finished"):
                watched.mark(itype, iid)
        else:
            watched.sync_progress(itype, iid, row.get("position_seconds") or 0, row.get("duration_seconds"))
    if row.get("finished") and not (before or {}).get("finished"):
        _tell_plugins(pid, row)
    _social_progress(pid, row, body)
    return jsonify({"success": True, "progress": row})


def _tell_plugins(pid, row):
    """it was watched, or a book is through. songs are told when they're logged"""
    if row.get("item_type") == "track":
        return
    from core.plugins import players as plugin_players
    plugin_players.played(get_database(), pid, row["item_type"], row["item_id"], row.get("meta") or {})


def _social_progress(pid, row, body):
    """what someone sent this profile for the title is opened, or watched"""
    from api.player_social import after_progress
    meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
    parent = meta.get("parent_id") or ((row.get("meta") or {}).get("parent_id") if isinstance(row, dict) else None)
    after_progress(pid, body.get("item_type"), body.get("item_id"), bool(row.get("finished")), parent)


@bp.route("/api/player/progress/lookup", methods=["POST"])
@device_playback
@self_only
def lookup_progress():
    """many items of one type in one call: {item_type, item_ids: [...]}."""
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        rows = progress.lookup(player_db(), pid, body.get("item_type"), body.get("item_ids"))
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("lookup")
    return jsonify({"success": True, "progress": rows})


@bp.route("/api/player/progress/finish", methods=["POST"])
@device_playback
@self_only
def finish_progress():
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        before = progress.get(player_db(), pid, body.get("item_type"), body.get("item_id"))
        row = progress.finish(player_db(), pid, body.get("item_type"), body.get("item_id"),
                              body.get("duration_seconds"), meta=body.get("meta"))
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("finish")
    if row and not (before or {}).get("finished"):
        _tell_plugins(pid, row)
    _social_progress(pid, dict(row or {}, finished=True), body)
    return jsonify({"success": True, "progress": row,
                    "watched": _mark_if_allowed(body.get("item_type"), body.get("item_id"))})


@bp.route("/api/player/watched", methods=["GET"])
@device_playback
@self_only
def get_watched_ids():
    """Return finished item_ids for a given item_type (youtube, podcast_episode, audiobook, etc.)."""
    pid = _profile()
    if pid is None:
        return _signed_out()
    item_type = request.args.get("item_type")
    try:
        ids = progress.finished_ids(player_db(), pid, item_type)
    except progress.ProgressError as e:
        return _bad(e)
    return jsonify({"success": True, "item_type": str(item_type or "").strip().lower(), "ids": ids})


@bp.route("/api/player/watched", methods=["POST"])
@device_playback
@self_only
def mark_watched():
    """Mark/unmark any supported player item as watched/played:
    - movie, episode, season, show: updates video_library.db + pushes to Plex/Jellyfin
      and keeps watch_progress in sync.
    - youtube, podcast, podcast_episode, audiobook, etc.: marks finished=1 (or removes
      finished row when watched=false) in watch_progress. Supports single item_id or
      batch item_ids.
    - youtube_channel: item_id is a channel id, marks every video of it as youtube."""
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    item_type = str(body.get("item_type") or "").strip().lower()
    is_watched = True if "watched" not in body else bool(body.get("watched"))
    raw_ids = body.get("item_ids")
    if isinstance(raw_ids, list) and raw_ids:
        ids = [str(x).strip() for x in raw_ids if str(x or "").strip()]
    else:
        iid = str(body.get("item_id") or "").strip()
        ids = [iid] if iid else []
    if not item_type or not ids:
        return jsonify({"success": False, "error": "item_type and item_id are required"}), 400

    if item_type in ("movie", "episode", "season", "show"):
        ok = False
        for iid in ids:
            marked = _mark_if_allowed(item_type, iid, watched_flag=is_watched)
            ok = ok or marked
            # the player's own rows too (core/player/watched.reset_places, the
            # video detail toggle does the same): either way the next play
            # starts at 0 and continue watching drops it
            try:
                watched.reset_places(player_db(), pid, item_type, iid, is_watched, video_db=get_video_db())
            except Exception:  # noqa: BLE001
                logger.debug("watched progress sync skipped for %s %s", item_type, iid, exc_info=True)
        return jsonify({"success": True, "watched": ok if is_watched else False, "state": is_watched})

    # a whole youtube channel, like a show: every video its page can list,
    # past the page's cap too. the server knows them, so a card can do it
    if item_type == "youtube_channel":
        refused = _youtube_gate()
        if refused:
            return refused
        from core.player import youtube
        try:
            conn = get_video_db()._get_connection()
            try:
                found = youtube.video_ids_by_channel(conn, ids)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            return _failed("youtube channel watched", "Couldn't read this channel")
        ids = sorted(set().union(*found.values())) if found else []
        item_type = "youtube"
        if not ids:
            return jsonify({"success": True, "watched": is_watched, "state": is_watched, "count": 0})

    # Non-video media (youtube, podcast, podcast_episode, audiobook, track, ...),
    # one transaction for the lot (a channel is hundreds of videos)
    try:
        count = progress.mark_many(player_db(), pid, item_type, ids, is_watched)
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("mark watched", "Couldn't save that")
    return jsonify({"success": True, "watched": is_watched, "state": is_watched, "count": count})


def _mark_if_allowed(item_type, item_id, *, watched_flag: bool = True):
    """watched goes to the media server account too: only for a title this
    profile may see (a kids profile marking any movie id watched pushed it)"""
    if item_type in ("movie", "episode", "show") and not _may_see_title(str(item_type), str(item_id or "")):
        return False
    if item_type == "season":
        try:
            from api.video import get_video_db
            with get_video_db()._get_connection() as conn:
                r = conn.execute("SELECT show_id FROM seasons WHERE id = ?", (int(item_id),)).fetchone()
            if r and not _may_see_title("show", str(r[0])):
                return False
        except Exception:  # noqa: BLE001
            logger.debug("season show lookup failed for season %s", item_id, exc_info=True)
    if watched_flag:
        return watched.mark(item_type, item_id)
    return watched.mark(item_type, item_id, watched=False)


@bp.route("/api/player/progress", methods=["DELETE"])
@device_playback
@self_only
def delete_progress():
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        kind, iid = request.args.get("item_type"), request.args.get("item_id")
        if request.args.get("dismiss") == "1":
            progress.dismiss(player_db(), pid, kind, iid,
                             show_id=progress.show_of(get_video_db(), iid) if kind == "episode" else None)
            return jsonify({"success": True, "removed": True, "dismissed": True})
        removed = progress.remove(player_db(), pid, kind, iid)
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("remove")
    return jsonify({"success": True, "removed": removed})


@bp.route("/api/player/continue", methods=["GET"])
@device_playback
@self_only
def continue_rail():
    pid = _profile()
    if pid is None:
        return _signed_out()
    raw = request.args.get("item_type") or ""
    types = [t for t in raw.split(",") if t.strip()]
    try:
        # all of them first: thirteen episodes of one show are one card, and kept the rest out
        items = progress.continue_list(player_db(), pid, types, progress.CONTINUE_MAX)
        from core.video.watch_scope import current_watcher
        items = progress.merge_media_server_continue(
            items, get_video_db(), current_watcher().rows, types, request.args.get("limit"),
            finished_here=progress.finished_at(player_db(), pid),
            dismissed=progress.dismissed_at(player_db(), pid),
        )
        # landscape_url / poster_url / still_url: the card picks by its shape (#2819)
        from core.player import card_art
        items = card_art.attach(items, get_video_db())
        items = _link_youtube(items)
        # asked for by a player that can open them there: to any other they are
        # cards of a kind it doesn't know
        if request.args.get("friends") == "1" and (not types or any(t in ("movie", "episode") for t in types)):
            # what you're part way through at a friend's (core/friends/place.py)
            try:
                from core.friends.place import home_rows
                from database.music_database import get_database as _music_db
                items = sorted(items + home_rows(_music_db(), player_db(), pid, request.args.get("limit")),
                               key=lambda r: str(r.get("updated_at") or ""), reverse=True)
            except Exception:  # noqa: BLE001 - this server's own rail stands without them
                logger.debug("friend continue rows unreadable", exc_info=True)
    except progress.ProgressError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("continue")
    return jsonify({"success": True, "items": items})


def get_video_db():
    from api.video import get_video_db as _get
    return _get()


def _link_youtube(items):
    """youtube rows link to their channel, on that video. the app saves a bare
    /player/youtube, so the server fills it from what it knows. a miss leaves
    the rows as they were, never fails the list."""
    if not any(isinstance(i, dict) and i.get("item_type") == "youtube" for i in items):
        return items
    from core.player import youtube
    try:
        conn = get_video_db()._get_connection()
        try:
            return youtube.link_items(conn, items)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        logger.debug("youtube links skipped", exc_info=True)
        return items


def _video_view():
    """(sees movies, sees shows, sees youtube, rating cap) for this request,
    off the same checks the video blueprint's gate and kids filters use. a
    profile with tv or anime sees shows; the cap then holds each show to its
    own kind (an anime show to the anime rows)."""
    from api.video import access
    from api.video.kids import video_cap
    from core.friends import sharing
    side = access.any_side()
    shows = access.has_kind("show") or access.has_kind("anime")
    # youtube downloads are in no share: a friend's server never hears of them
    youtube = side and sharing.current() is None
    return (side and access.has_kind("movie"), side and shows, youtube, video_cap())


def _anime_show_ids(raw, cap):
    """the catalog's shows on the anime side, for a cap that holds anime
    apart (one query); empty otherwise"""
    from api.video.kids import anime_refs
    shows = (raw or {}).get("shows") or []
    if not shows:
        return frozenset()
    return frozenset(anime_refs(get_video_db(), cap, show_ids=[s[0] for s in shows])["ids"])


def _library_of(video_db):
    """(kind, file path) -> the player library that file is in, or None when
    the libraries can't be read (every title then counts as in none)"""
    try:
        from core.player import libraries as player_libraries
        return player_libraries.resolver(player_db(), video_db).library_of
    except Exception:  # noqa: BLE001
        logger.exception("player libraries: no resolver")
        return None


def _visible_libraries(sees_movies=True, sees_shows=True):
    """the video libraries this profile can see, as the player lists them.
    never fails a page: no libraries is the player as it always was. a home
    video library shows while there are home videos to put in it."""
    try:
        from core.player import libraries as player_libraries
        kinds = [k for k, on in (("movie", sees_movies), ("show", sees_shows)) if on]
        if (sees_movies or sees_shows) and _has_home_roots():
            kinds.append("home")
        return player_libraries.visible(player_db(), _profile(), is_admin=_is_player_admin(), kinds=kinds)
    except Exception:  # noqa: BLE001
        logger.exception("player libraries failed")
        return []


def _has_home_roots():
    try:
        from core.video import home_videos
        return bool(home_videos.roots(get_video_db()))
    except Exception:  # noqa: BLE001 - no home videos is the player as it was
        logger.debug("home video roots unreadable", exc_info=True)
        return False


def guide_pool(catalog, off):
    """the guide's pool without the titles of libraries kept out of the guide
    (in_guide off, core/player/libraries.py). pure."""
    if not off:
        return catalog
    out = dict(catalog)
    out["movies"] = [m for m in catalog.get("movies", []) if m[-1] not in off]
    out["shows"] = [s for s in catalog.get("shows", []) if s[-1] not in off]
    kept = {s[0] for s in out["shows"]}
    out["recent_episodes"] = [e for e in catalog.get("recent_episodes", []) if e.get("show_id") in kept]
    return out


RATING = 4  # content_rating's place in a movie or show row (catalog.MOVIE_FIELDS)
_CACHE_SECONDS = 30
_cache: dict = {}
_cache_lock = threading.Lock()


def _youtube_id(row):
    """a catalog youtube entry's video id: a dict row or a field list (catalog.py)"""
    if isinstance(row, dict):
        return row.get("id") or row.get("video_id")
    return row[0] if row else None


def shape_video_catalog(raw, sees_movies, sees_shows, sees_youtube, cap, anime_ids=frozenset()):
    """drop the kinds and ratings this profile can't have. pure, so the
    filtering is tested apart from the db. ``anime_ids``: the shows on the
    anime side (_anime_show_ids), held to the anime rows."""
    from api.video.kids import kind_allows

    from api.video.kids import hidden_libraries
    hidden = hidden_libraries(cap)

    def ok(kind, rating):
        return cap is None or kind_allows(cap, kind, rating)

    def here(row):
        # the library a title is in is the last field of its row (catalog.*_FIELDS)
        return not hidden or row[-1] not in hidden

    def show_kind(show_id):
        return "anime" if show_id in anime_ids else "show"

    shows = [s for s in raw.get("shows", []) if sees_shows and ok(show_kind(s[0]), s[RATING]) and here(s)]
    show_ids = {s[0] for s in shows} if hidden else None
    return {
        "fields": {"movie": list(catalog.MOVIE_FIELDS), "show": list(catalog.SHOW_FIELDS)},
        "genres": {str(k): v for k, v in (raw.get("genres") or {}).items()},
        "movies": [m for m in raw.get("movies", [])
                   if sees_movies and ok("movie", m[RATING]) and here(m)],
        "shows": shows,
        "recent_episodes": [e for e in raw.get("recent_episodes", [])
                            if sees_shows and ok(show_kind(e.get("show_id")), e.get("content_rating"))
                            and (show_ids is None or e.get("show_id") in show_ids)],
        "youtube": list(raw.get("youtube", [])) if sees_youtube else [],
        "kinds": {"movies": bool(sees_movies), "shows": bool(sees_shows), "youtube": bool(sees_youtube)},
    }


# a stale catalog is served (and refreshed behind it) for this long. it was
# 10 minutes: after that idle, the next page open (search, home) paid a cold
# 3-7s read. the 30s fresh window still bounds how old a busy server's is
_CACHE_STALE_SECONDS = 6 * 3600
# how long a request waits for a build with no copy to serve (a cold start,
# ?refresh=1) before it gives its thread back with a 503 busy (#2816)
_COLD_WAIT_SECONDS = 20.0

from core.single_flight import SingleFlight, StillBuilding  # noqa: E402

# one catalog build per view at a time, on its own thread (#2816): every
# request used to build its own on a request thread, and under load 28 of 32
# threads sat in the same builds for minutes
_catalog_builds = SingleFlight("player-catalog")


def _disk_fingerprint(vdb, conn):
    """what a kept catalog must match (core/player/catalog_disk.py), or None"""
    try:
        from core.player import catalog_disk
        from core.player import libraries as player_libraries
        return catalog_disk.fingerprint(conn, vdb.database_path, player_libraries.libraries(player_db()))
    except Exception:  # noqa: BLE001 - nothing kept, nothing served from disk
        logger.debug("video catalog fingerprint failed", exc_info=True)
        return None


def _build_catalog(key):
    sees_movies, sees_shows, sees_youtube = key
    started = time.monotonic()
    vdb = get_video_db()
    library_of = _library_of(vdb)
    conn = vdb._get_connection()
    try:
        fp = _disk_fingerprint(vdb, conn)
        raw = catalog.read_all(conn, sees_movies, sees_shows, sees_youtube, library_of)
    finally:
        conn.close()
    with _cache_lock:
        _cache[key] = (started, raw)
    if fp:
        # kept for the next restart, so its first page is instant (#2816)
        from core.player import catalog_disk
        catalog_disk.save(key, raw, fp)
    return raw


def _kept_catalog(key):
    """the copy kept on disk before a restart, if it still matches the
    library; None otherwise"""
    try:
        from core.player import catalog_disk
        vdb = get_video_db()
        conn = vdb._get_connection()
        try:
            fp = _disk_fingerprint(vdb, conn)
        finally:
            conn.close()
        return catalog_disk.load(key, fp) if fp else None
    except Exception:  # noqa: BLE001 - read the library instead
        logger.debug("kept video catalog unreadable", exc_info=True)
        return None


def _read_catalog(sees_movies, sees_shows, sees_youtube, *, force: bool = False):
    """Stale-while-revalidate video catalog read, one build per view at a time:
    - < 30s old: the cached copy
    - up to _CACHE_STALE_SECONDS old: the cached copy now, a build behind it
    - none (cold start) or force=True (?refresh=1): the running build, or a
      new one, waited for at most _COLD_WAIT_SECONDS; StillBuilding after
      that (the route answers 503 busy and the build carries on)
    """
    key = (sees_movies, sees_shows, sees_youtube)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
    if not force and hit:
        age = now - hit[0]
        if age < _CACHE_SECONDS:
            return hit[1]
        if age < _CACHE_STALE_SECONDS:
            _catalog_builds.start(key, lambda: _build_catalog(key))
            return hit[1]
    if not force and not hit and not _catalog_builds.running(key):
        # after a restart: the copy kept on disk now, a fresh build behind it
        kept = _kept_catalog(key)
        if kept is not None:
            with _cache_lock:
                _cache.setdefault(key, (now - _CACHE_SECONDS, kept))
            _catalog_builds.start(key, lambda: _build_catalog(key))
            return kept
    return _catalog_builds.run(key, lambda: _build_catalog(key), _COLD_WAIT_SECONDS)


def _busy_building():
    """the catalog is still being built: ask again in a few seconds"""
    resp = jsonify({"success": False, "error": "busy",
                    "message": "SoulSync is still reading the library, try again in a few seconds."})
    resp.status_code = 503
    resp.headers["Retry-After"] = "5"
    return resp


@bp.route("/api/player/youtube-poster/<video_id>", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def youtube_poster(video_id):
    """Serve the composed per-year season poster (or channel poster.jpg) that
    SoulSync saves alongside downloaded YouTube videos, falling back to the
    channel avatar URL when no local file is reachable."""
    import os
    from flask import Response, abort, send_file
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs

    vid = str(video_id or "").strip()
    if not vid or len(vid) > 32:
        abort(404)
    kind = str(request.args.get("kind") or "season").strip().lower()
    vdb = get_video_db()
    conn = vdb._get_connection()
    try:
        row = conn.execute(
            "SELECT dest_path, published_at, channel_id FROM video_download_history "
            "WHERE source = 'youtube' AND outcome = 'completed' AND pruned_at IS NULL "
            "AND media_id = ? AND dest_path IS NOT NULL ORDER BY completed_at DESC LIMIT 1",
            (vid,),
        ).fetchone()
        avatar_url = None
        if row and row[2]:
            arow = conn.execute(
                "SELECT avatar_url FROM youtube_channel_meta WHERE channel_id = ? LIMIT 1",
                (row[2],),
            ).fetchone()
            if arow and arow[0]:
                avatar_url = str(arow[0])
    finally:
        conn.close()

    if row and row[0]:
        local_video = resolve_video_file_path(row[0], video_base_dirs(vdb))
        if local_video:
            season_dir = os.path.dirname(os.path.abspath(local_video))
            channel_dir = os.path.dirname(season_dir)
            year = str(row[1] or "")[:4]
            if kind == "channel":
                candidates = [
                    os.path.join(channel_dir, "poster.jpg"),
                    os.path.join(season_dir, "poster.jpg"),
                ]
            else:
                candidates = [
                    os.path.join(season_dir, "poster.jpg"),
                ]
                if year.isdigit():
                    candidates.append(os.path.join(channel_dir, f"season{year}-poster.jpg"))
                candidates.append(os.path.join(channel_dir, "poster.jpg"))
            for path in candidates:
                if os.path.isfile(path):
                    resp = send_file(path, conditional=True)
                    resp.headers["Cache-Control"] = "public, max-age=3600"
                    return resp

    # stream the avatar from here, never redirect: the app loads server images
    # through a client pinned to this server's cert, so a hop to google's host
    # fails tls and the tile draws blank. youtube avatar hosts only.
    from urllib.parse import urlparse
    host = (urlparse(avatar_url or "").hostname or "").lower()
    if host in ("yt3.googleusercontent.com", "yt3.ggpht.com"):
        if avatar_url.endswith("=s0"):
            avatar_url = avatar_url[:-3] + "=s512"
        try:
            import requests
            r = requests.get(avatar_url, timeout=8)
            ctype = r.headers.get("Content-Type", "")
            if r.status_code == 200 and ctype.startswith("image/"):
                resp = Response(r.content, mimetype=ctype.split(";")[0])
                resp.headers["Cache-Control"] = "public, max-age=3600"
                return resp
        except Exception:  # noqa: BLE001 - a missing avatar is a 404, not a 500
            logger.debug("youtube poster avatar fetch failed for %s", vid, exc_info=True)
    abort(404)


def _shaped_catalog(view, force=False):
    """the catalog as this view may see it; view is _video_view()'s answer"""
    sees_movies, sees_shows, sees_youtube, cap = view
    raw = _read_catalog(sees_movies, sees_shows, sees_youtube, force=force)
    out = shape_video_catalog(raw, sees_movies, sees_shows, sees_youtube, cap,
                              _anime_show_ids(raw, cap))
    out["libraries"] = _visible_libraries(sees_movies, sees_shows)
    return out


def _guide_catalog(view, force=False):
    """(the view's key, the guide's pool): frozen for the day, so the shared
    timeline doesn't re-seed when the library changes (core/player/guide_day.py)"""
    from core.player import guide_day
    from api.video.kids import hidden_libraries
    sees_movies, sees_shows, sees_youtube, cap = view
    # a profile with a library hidden gets its own frozen pool: the day's
    # guide for everyone else must not be built from, or shown to, it
    gone = ",".join(str(i) for i in sorted(hidden_libraries(cap)))
    # libraries kept out of the guide (home videos by default)
    from core.player import libraries as player_libraries
    off = player_libraries.guide_off(player_db())
    key = (f"catalog:{int(bool(sees_movies))}{int(bool(sees_shows))}{int(bool(sees_youtube))}:{cap}"
           + (f":hide{gone}" if gone else "")
           + (f":off{','.join(str(i) for i in sorted(off))}" if off else ""))

    def pool():
        out = guide_pool(_shaped_catalog(view, force), off)
        # home video libraries switched into the guide (off by default)
        try:
            from api.player_home import guide_items
            out["home"] = guide_items(player_db(), get_video_db(), hidden_libraries(cap))
        except Exception:  # noqa: BLE001 - a guide without home videos, never a broken one
            logger.debug("guide: home videos unreadable", exc_info=True)
            out["home"] = []
        return out

    home_on = ",".join(str(lib["id"]) for lib in player_libraries.libraries(player_db())
                       if lib["kind"] == "home" and lib["in_guide"])
    if home_on:
        key += f":home{home_on}"
    return key, guide_day.frozen(
        player_db(), key, pool,
        keep=lambda c: bool(c.get("movies") or c.get("shows") or c.get("youtube")))


@bp.route("/api/player/video-catalog", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def video_catalog():
    """the owned movies, shows (with a sample of episodes) and youtube
    downloads, with runtimes, genres, networks and ratings: what the guide
    schedules and the home rails show. read only."""
    try:
        sees_movies, sees_shows, sees_youtube, cap = _video_view()
        if "video" in _off_sides():
            # off for the server (#2783): the rails and the guide see no titles
            sees_movies = sees_shows = sees_youtube = False
        force = str(request.args.get("refresh") or "").strip().lower() in ("1", "true", "yes")

        view = (sees_movies, sees_shows, sees_youtube, cap)
        if str(request.args.get("guide") or "") == "1":
            from core.player import guide_day
            _key, day = _guide_catalog(view, force)
            # and the clock the day is counted on, so every device seeds the
            # same schedule whatever timezone it is in
            return jsonify({"success": True, **day, "frozen": True, "clock": guide_day.clock()})
        out = _shaped_catalog(view, force)
        # this profile's watched titles and where it is in the ones it started,
        # a small layer over the shared catalog: the home rows' cards show a
        # check or a bar (core/player/watched_overlay.py). the rows are the
        # shared cache's, so the profile's fields go on copies
        try:
            from core.player.watched_overlay import home_overlay, with_place
            from core.video.watch_scope import current_watcher
            pid = _profile()
            if _is_guest(pid):
                # the guest records nothing, so it's shown nothing: not the
                # owner's shared watch state either
                watched = {"movie": [], "episode": [], "youtube": []}
                places = {"movie": {}, "episode": {}}
            else:
                watched, places = home_overlay(
                    get_video_db(), player_db(), current_watcher().rows, pid,
                    movie_ids=[m[0] for m in out.get("movies", [])],
                    episode_ids=[e.get("id") for e in out.get("recent_episodes", [])],
                    youtube_ids=[_youtube_id(y) for y in out.get("youtube", [])],
                )
            out["watched"] = watched
            out["progress"] = places
            out["recent_episodes"] = with_place(out.get("recent_episodes", []), watched, places)
        except Exception:  # noqa: BLE001 - cards without checks, never a broken catalog
            logger.debug("watched overlay unreadable", exc_info=True)
        # and where it is in each youtube video, for the bar on the card. the
        # rows are the shared cache's, so the profile's fields go on copies
        out["youtube"] = [dict(y) if isinstance(y, dict) else y for y in out.get("youtube", [])]
        _youtube_progress(None if _is_guest(_profile()) else _profile(),
                          [y for y in out["youtube"] if isinstance(y, dict)])
        if isinstance(out.get("progress"), dict):
            # one map for all three kinds, the same fields on each entry
            from core.player.watched_overlay import youtube_places
            out["progress"]["youtube"] = youtube_places(out["youtube"])
        return jsonify({"success": True, **out})
    except StillBuilding:
        return _busy_building()
    except Exception:  # noqa: BLE001
        logger.exception("player video catalog failed")
        return jsonify({"success": False, "error": "Could not read the video library"}), 500


@bp.route("/api/player/playable", methods=["POST"])
@requires_any("movies.access", "tv.access", "anime.access")
def playable_titles():
    """which of these owned movies and shows this profile can play in the
    player, and which it is part way into (#2525): the manager's cards and
    detail pages draw a Play or Resume button off this. body: {movies: [ids],
    shows: [ids]} (library ids, at most 200 of each)."""
    from api.video.kids import filter_library_items
    from core.player import play_buttons
    body = request.get_json(silent=True) or {}
    try:
        sees_movies, sees_shows, _yt, cap = _video_view()
        vdb = get_video_db()
        pdb = player_db()
        pid = _profile()
        # the libraries the player hides from this profile (its own list of
        # libraries, core/player/libraries.visible), with or without a kids cap
        hidden = frozenset()
        if not _is_player_admin():
            try:
                from core.player import libraries as player_libraries
                hidden = player_libraries.hidden_for(pdb, pid)
            except Exception:  # noqa: BLE001 - can't tell what's hidden: show nothing
                logger.exception("playable: hidden libraries unreadable")
                return jsonify({"success": True, "movies": [], "shows": [],
                                "resume": {"movies": [], "shows": []}})

        def allowed(kind, ids):
            if not (sees_movies if kind == "movie" else sees_shows):
                return set()
            kept = {int(x["id"]) for x in filter_library_items(vdb, [{"id": i} for i in ids], cap, kind)}
            if hidden and kept:
                from core.player.libraries import library_ids_for
                where = library_ids_for(vdb, pdb, kind, sorted(kept))
                kept = {i for i in kept if where.get(i) not in hidden}
            return kept

        watcher = None
        try:
            from core.video.watch_scope import current_watcher
            watcher = current_watcher().rows
        except Exception:  # noqa: BLE001 - the shared watch state, as Continue watching falls back
            logger.debug("playable: watch scope unreadable", exc_info=True)
        if _is_guest(pid):
            pid = None   # the guest keeps no places: nothing resumes
        out = play_buttons.playable(vdb, pdb, watcher, pid, body.get("movies"), body.get("shows"), allowed)
        return jsonify({"success": True, "movies": out["movie"], "shows": out["show"],
                        "resume": {"movies": out["resume"]["movie"], "shows": out["resume"]["show"]}})
    except Exception:  # noqa: BLE001
        logger.exception("player playable lookup failed")
        return jsonify({"success": False, "error": "Could not check what can play"}), 500


@bp.route("/api/player/guide/premieres", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def guide_premieres():
    """what's new and when it airs (core/player/premieres.py): the same slots
    and the same channels for every device and profile. a profile only gets
    the kinds and ratings it may see; that never moves anyone else's slot."""
    from api.video.kids import anime_refs, kind_allows
    from core.player import premieres
    try:
        sees_movies, sees_shows, _yt, cap = _video_view()
        conn = get_video_db()._get_connection()
        try:
            found = premieres.listing(player_db(), conn)
        finally:
            conn.close()
        # an anime show's premieres are held to the anime rows
        anime = anime_refs(get_video_db(), cap, show_ids=[p.get("show_id") for p in found
                                                          if p["kind"] != "movie"])["ids"]
        out = []
        for p in found:
            kind = "movie" if p["kind"] == "movie" else "show"
            if not (sees_movies if kind == "movie" else sees_shows):
                continue
            if kind == "show" and p.get("show_id") in anime:
                kind = "anime"
            if cap is not None and not kind_allows(cap, kind, p.get("rating")):
                continue
            out.append({k: v for k, v in p.items() if k != "rating"})
        import time as _time
        return jsonify({"success": True, "now": int(_time.time() * 1000), "premieres": out})
    except Exception:  # noqa: BLE001
        logger.exception("guide premieres failed")
        # no premieres is a guide without them, never a broken guide
        return jsonify({"success": True, "now": 0, "premieres": []})


def _season_mode():
    from core.player import settings
    return settings.get(player_db(), 0)["seasonal_channels"]


@bp.route("/api/player/guide/seasons", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def guide_seasons():
    """the holiday channels on the guide today (core/player/seasons.py), made
    from the same frozen pool as the rest of it: only what this profile sees.
    kept for the day like the pool, so a film added at noon moves nothing"""
    import datetime as _datetime
    from core.player import guide_day, seasons
    mode = _season_mode()
    try:
        sees_movies, sees_shows, sees_youtube, cap = _video_view()
        if "video" in _off_sides() or mode == "off":
            return jsonify({"success": True, "mode": mode, "channels": []})
        key, pool = _guide_catalog((sees_movies, sees_shows, sees_youtube, cap))

        def make():
            conn = get_video_db()._get_connection()
            try:
                return seasons.build(conn, pool, _datetime.date.fromisoformat(guide_day.today()), mode)
            finally:
                conn.close()

        # a catalog that isn't there yet (the server is starting) isn't kept
        channels = guide_day.frozen(player_db(), f"seasons:{seasons.VERSION}:{mode}:{key}", make,
                                    keep=lambda _c: bool(pool.get("movies") or pool.get("shows")))
        return jsonify({"success": True, "mode": mode, "channels": channels})
    except StillBuilding:
        return _busy_building()
    except Exception:  # noqa: BLE001
        logger.exception("guide seasons failed")
        # a guide without them, never a broken guide
        return jsonify({"success": True, "mode": mode, "channels": []})


# the web player's settings page only: a paired device never gets a setting
@bp.route("/api/player/guide/seasons/config", methods=["GET"])
@self_only
def get_guide_seasons_config():
    """when the holiday channels are on the guide, for everyone: {mode, on:
    [names on now], next: {name, from}, can_edit}"""
    if _profile() is None:
        return _signed_out()
    return jsonify({"success": True, **_season_config()})


def _season_config():
    import datetime as _datetime
    from core.player import guide_day, seasons
    mode = _season_mode()
    day = _datetime.date.fromisoformat(guide_day.today())
    return {"mode": mode, "on": [h.name for h in seasons.on_now(day, mode)],
            "next": seasons.upcoming(day) if mode == "season" else None, "can_edit": _is_player_admin()}


@bp.route("/api/player/guide/seasons/config", methods=["PUT"])
@self_only
def put_guide_seasons_config():
    """{mode: season | always | off}: an admin's, for everyone's guide"""
    from core.player import settings
    if _profile() is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "admin_required",
                        "message": "Only an admin can change the guide's seasonal channels."}), 403
    try:
        settings.put(player_db(), 0, {"seasonal_channels": (request.get_json(silent=True) or {}).get("mode")})
    except settings.SettingsError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("seasonal channels save", "Couldn't save that setting.")
    _guide_stale(None)
    return jsonify({"success": True, **_season_config()})


@bp.route("/api/player/collections/<int:collection_id>/poster", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def collection_poster(collection_id: int):
    """Serve a Collection Studio poster to any player profile or mobile device:
    the generated one, or with ?art=server the server's own poster cached for
    an adopted or server-following collection (#2792)."""
    from flask import Response
    from core.video.collections import poster_gen, server_art

    server = request.args.get("art") == "server"
    data = (server_art.read_server_art(collection_id) if server
            else poster_gen.read_poster(collection_id))
    if not data:
        return jsonify({"success": False, "error": "Poster not found"}), 404
    return Response(
        data,
        mimetype=(server_art.image_mimetype(data) if server else None) or "image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


def _collections_data():
    """every collection's saved members, one query. the members are resolved
    ahead (nightly sync + a background refresh), never on the request: home
    used to resolve 400 collections inside a 12s budget and only the first
    few, the director shelves edited last, ever fit."""
    from core.player import collections as coll
    db = get_video_db()
    data = coll.read(db)
    if data.get("pending"):
        coll.refresh_in_background(db)
    return data


@bp.route("/api/player/collections", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def collections():
    """the collection studio's collections, each with the members this
    profile can see (it's the catalog's own list, so kinds and the kids cap
    hold). a collection with nothing visible isn't listed. the order is home's:
    pinned, then a mix of franchises, charts, studios and the rest."""
    from core.player import collections as coll
    try:
        sees_movies, sees_shows, sees_youtube, cap = _video_view()
        data = _collections_data()
        # a home row's title is the same on every profile: two rows called
        # the same get "movies" / "shows" in their title
        titles = coll.home_titles([c for c in data["collections"] if c.get("home")])
        raw = _read_catalog(sees_movies, sees_shows, sees_youtube)
        shaped = shape_video_catalog(raw, sees_movies, sees_shows, sees_youtube, cap,
                                     _anime_show_ids(raw, cap))
        visible = {"movie": {r[0] for r in shaped.get("movies") or []},
                   "show": {r[0] for r in shaped.get("shows") or []}}
        out = []
        for c in data["collections"]:
            members = [m for m in c["members"] if m in visible.get(c["media_type"], set())]
            if members:
                out.append(dict(c, members=members, home_title=titles.get(c["id"])))
        # ordered on what this profile sees, so a kids shelf of one is at the back
        return jsonify({"success": True, "collections": coll.home_order(out),
                        "pending": int(data.get("pending") or 0),
                        "home_min": coll.HOME_ROW_MIN,
                        "can_edit": _is_player_admin()})
    except Exception:  # noqa: BLE001
        logger.exception("player collections failed")
        return jsonify({"success": False, "error": "Could not read collections"}), 500


def _youtube_progress(pid, videos):
    """this profile's place in each video (core/player/youtube.with_progress).
    cards without a bar, never a broken page"""
    from core.player import youtube
    try:
        youtube.with_progress(player_db(), pid, videos)
    except Exception:  # noqa: BLE001
        logger.debug("youtube progress unreadable", exc_info=True)


@bp.route("/api/player/collections/<int:collection_id>/placement", methods=["PUT"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def collection_placement(collection_id: int):
    """admin: a collection's own home row and guide channel. {home, guide},
    each true, false or null (null = back to the default for its kind).
    a key left out isn't touched."""
    from core.player import collections as coll
    if not _is_player_admin():
        return jsonify({"success": False, "error": "admin_required",
                        "message": "Only an admin can change where a collection shows."}), 403
    body = request.get_json(silent=True) or {}
    fields = {}
    for key, col in (("home", "show_on_home"), ("guide", "show_in_guide")):
        if key not in body:
            continue
        v = body[key]
        if v is not None and not isinstance(v, bool):
            return _bad(f"{key} is true, false or null")
        fields[col] = "default" if v is None else v
    if not fields:
        return _bad("send home or guide")
    db = get_video_db()
    try:
        if not db.update_collection_definition(collection_id, **fields):
            return jsonify({"success": False, "error": "not_found"}), 404
        row = db.get_collection_definition(collection_id) or {}
        return jsonify({"success": True, "id": collection_id, **coll.placement(row)})
    except Exception:  # noqa: BLE001
        return _failed("collection placement save", "Could not save that.")


def _home_collections():
    """the collections switched to show on home, titled, pinned first: the
    home layout's collection rows (core/player/home_layout.py)"""
    from core.player import collections as coll
    try:
        cols = [c for c in coll.read(get_video_db())["collections"] if c.get("home")]
    except Exception:  # noqa: BLE001 - no collection rows is home as it was
        logger.debug("home layout: collections unreadable", exc_info=True)
        return []
    titles = coll.home_titles(cols)
    return [{"id": c["id"], "title": titles.get(c["id"]) or c.get("name")} for c in cols]


def _youtube_gate():
    """the video side's own rule for youtube: any video access at all."""
    from api.video import access
    if not access.any_side():
        return jsonify({"success": False, "error": "Video isn't part of your profile"}), 403
    return None


@bp.route("/api/player/youtube", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def youtube_home():
    """followed channels, newest uploads from them, newest downloads. read only:
    nothing here calls youtube."""
    from core.player import youtube
    refused = _youtube_gate()
    if refused:
        return refused
    pid = _profile()
    if pid is None:
        return _signed_out()
    # what this profile finished, for each channel's unwatched count. the page
    # still reads without it, just with no counts
    try:
        finished = progress.finished_ids(player_db(), pid, "youtube")
    except Exception:  # noqa: BLE001
        logger.debug("youtube finished ids unreadable", exc_info=True)
        finished = None
    try:
        conn = get_video_db()._get_connection()
        try:
            data = youtube.home(conn, pid, finished)
        finally:
            conn.close()
        _youtube_progress(pid, data["latest"] + data["downloads"])
        return jsonify({"success": True, **data})
    except Exception:  # noqa: BLE001
        logger.exception("player youtube home failed")
        return jsonify({"success": False, "error": "Could not read YouTube"}), 500


@bp.route("/api/player/youtube/channel/<channel_id>", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def youtube_channel(channel_id):
    from core.player import youtube
    refused = _youtube_gate()
    if refused:
        return refused
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not channel_id or len(channel_id) > 64:
        return _bad("unknown channel")
    try:
        conn = get_video_db()._get_connection()
        try:
            data = youtube.channel(conn, channel_id, pid)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        logger.exception("player youtube channel failed")
        return jsonify({"success": False, "error": "Could not read this channel"}), 500
    if data is None:
        return jsonify({"success": False, "error": "Channel not found"}), 404
    _youtube_progress(pid, data["videos"])
    return jsonify({"success": True, **data})


_music_cache: dict = {}
# a library's genres move slowly; a cold read is a pass over every owned track
# (seconds on a 300k-track library), so a profile pays it a few times a day
_MUSIC_CACHE_SECONDS = 6 * 3600
_MUSIC_REFRESH_AHEAD = 15 * 60
_music_cache_lock = threading.Lock()
_music_disk_lock = threading.Lock()


def _music_disk_path():
    """the music channels kept across restarts: the dev server restarts all
    day, and a cold read was 13 s every time the guide opened after one"""
    from core.connect.server_key import state_dir
    return state_dir() / "player_cache" / "music_channels.json"


def _music_disk_get(key):
    try:
        import json as _json
        with _music_disk_lock:
            data = _json.loads(_music_disk_path().read_text(encoding="utf-8"))
        hit = data.get(_json.dumps(list(key)))
        if hit and 0 <= (age := time.time() - float(hit[0])) < _MUSIC_CACHE_SECONDS:
            return time.monotonic() - age, hit[1]
    except Exception:  # noqa: BLE001 - no file, or a bad one: read the library
        return None
    return None


def _music_disk_put(key, channels) -> None:
    try:
        import json as _json
        path = _music_disk_path()
        with _music_disk_lock:
            try:
                data = _json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                data = {}
            now = time.time()
            data = {k: v for k, v in data.items() if now - float(v[0]) < _MUSIC_CACHE_SECONDS}
            data[_json.dumps(list(key))] = [now, channels]
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_text(_json.dumps(data), encoding="utf-8")
            tmp.replace(path)
    except Exception as e:  # noqa: BLE001 - the in-memory copy still serves
        logger.debug("music channels not kept on disk: %s", e)


@bp.route("/api/player/music-channels", methods=["GET"])
@device_playback
@requires("music.library")
def music_channels():
    """the guide's genre and vibe channels from the caller's owned tracks, and
    first the music of the holidays that are on (kind ``season``). cached
    hours per profile and scope: each is one pass over the tracks."""
    from core import sides
    from core.player import music_channels as mc
    pid = _profile()
    if pid is None:
        return _signed_out()
    if sides.is_off("music"):       # none in the guide while music is off for the server (#3051)
        return jsonify({"success": True, "channels": []})
    from core.player.sources.music import hides_explicit
    clean = hides_explicit()
    from core import holiday_music
    from core.library_scope import current_library_scope
    key = (pid, str(_session_scope()), clean, str(current_library_scope()), holiday_music.policy().allows_holiday)
    # one build per profile and scope at a time, off the request thread: a
    # request waits for it a bounded time, never the whole pass (#2816)
    try:
        channels = _music_kept(key, lambda conn: mc.read(conn, hide_explicit=clean), _COLD_WAIT_SECONDS)
    except StillBuilding:
        return _busy_building()
    except Exception:  # noqa: BLE001
        logger.exception("player music channels failed")
        return jsonify({"success": False, "error": "Could not read the music library"}), 500
    return jsonify({"success": True, "channels": _season_music(key, clean) + channels})


_SEASON_MUSIC_WAIT_SECONDS = 8.0


def _season_music(key, clean):
    """the holiday music channels on today, kept apart from the others: a
    holiday that starts, or a read that is slow or fails, is a guide without
    them for a few minutes, never one without its music"""
    import datetime as _datetime
    try:
        from core import holiday_music
        from core.player import guide_day, season_music
        day = _datetime.date.fromisoformat(guide_day.today())
        on = season_music.on_now(day, _season_mode(), holiday_music.policy().mode)
        if not on:
            return []
        return _music_kept((*key, "season", ",".join(sorted(h.key for h in on))),
                           lambda conn: season_music.read(conn, on, hide_explicit=clean),
                           _SEASON_MUSIC_WAIT_SECONDS)
    except StillBuilding:
        return []
    except Exception:  # noqa: BLE001
        logger.exception("seasonal music channels failed")
        return []


def channel_cache_counts():
    with _music_cache_lock:
        return {"music_sets": len(_music_cache),
                "music_channels": sum(len(entry[1]) for entry in _music_cache.values())}


def _remember_channels(key, entry):
    with _music_cache_lock:
        now = time.monotonic()
        for old in [k for k, v in _music_cache.items() if now - v[0] >= _MUSIC_CACHE_SECONDS]:
            del _music_cache[old]
        if key not in _music_cache and len(_music_cache) >= 32:
            del _music_cache[min(_music_cache, key=lambda k: _music_cache[k][0])]
        _music_cache[key] = entry


def _music_kept(key, read, wait):
    """Refresh a popular channel set before it expires. Never extend the
    lifetime of an old disk copy or serve one after its original deadline."""
    from contextlib import closing
    from core.player import timings
    with _music_cache_lock:
        hit = _music_cache.get(key)
    if not hit or time.monotonic() - hit[0] >= _MUSIC_CACHE_SECONDS:
        hit = _music_disk_get(key)
        if hit:
            _remember_channels(key, hit)
    if hit and time.monotonic() - hit[0] < _MUSIC_CACHE_SECONDS - _MUSIC_REFRESH_AHEAD:
        return hit[1]
    # the build runs off the request: it reads through the caller's library
    # scope (#1199), caught here, as a streamed body does
    from core.library_scope import current_library_scope, reset_library_scope, set_library_scope
    scope = current_library_scope()

    def build():
        started = timings.perf_counter()
        token = set_library_scope(scope)
        try:
            with closing(get_database()._get_connection()) as conn:
                built = read(conn)
        finally:
            reset_library_scope(token)
            timings.record("channel_build", started)
        _remember_channels(key, (time.monotonic(), built))
        _music_disk_put(key, built)
        return built

    if hit and time.monotonic() - hit[0] < _MUSIC_CACHE_SECONDS:
        _music_builds.start(key, build)
        return hit[1]
    started = timings.perf_counter()
    try:
        return _music_builds.run(key, build, wait)
    except StillBuilding:
        timings.record("channel_timeout", started)
        raise


_music_builds = SingleFlight("player-music-channels")


_listening_cache: dict = {}
_LISTENING_CACHE_SECONDS = 120


@bp.route("/api/player/music/listening", methods=["GET"])
@device_playback
@requires("music.library")
def music_listening():
    """the music page's listening rows (recently played, heavy rotation,
    most played): this profile's plays as albums, artists and tracks of its
    library. cached two minutes per profile and scope."""
    from core.player import music_listening as ml
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player.sources.music import hides_explicit
    clean = hides_explicit()
    key = (pid, str(_session_scope()), clean)
    hit = _listening_cache.get(key)
    if hit and time.monotonic() - hit[0] < _LISTENING_CACHE_SECONDS:
        return jsonify({"success": True, **hit[1]})
    try:
        rows = ml.read(get_database(), pid, hide_explicit=clean)
    except Exception:  # noqa: BLE001
        logger.exception("player music listening failed")
        return jsonify({"success": False, "error": "Could not read your listening"}), 500
    _listening_cache[key] = (time.monotonic(), rows)
    return jsonify({"success": True, **rows})


@bp.route("/api/player/year", methods=["GET"])
@device_playback
@requires("music.stats")
def year_in_listening():
    """this profile's year in listening, and the songs to play under it.
    ?ready=1: only whether there is one"""
    from core.player import year
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        read = year.ready if request.args.get("ready") == "1" else year.read
        return jsonify({"success": True, **read(get_database(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("year in listening", "Couldn't read your year.")


@bp.route("/api/player/year/playlist", methods=["POST"])
@device_playback
@requires("music.stats")
def save_year_playlist():
    """{size: 50 | 100}: the year's most played songs as a playlist of yours"""
    from core.player import year
    from core.playlists.user_playlists import UserPlaylistError
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        size = (request.get_json(silent=True) or {}).get("size")
        return jsonify({"success": True, **year.save_playlist(get_database(), pid, size)})
    except UserPlaylistError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("year playlist save", "Couldn't save the playlist.")


def _session_scope():
    """the library scope the caller picked (#1199), part of the cache key"""
    try:
        from flask import session
        return session.get("library_scope")
    except Exception:  # noqa: BLE001
        return None


@bp.route("/api/player/guide/favorites", methods=["GET"])
@device_playback
@self_only
def get_favorites():
    from core.player import favorites
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        return jsonify({"success": True, "channels": favorites.get(player_db(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("favorites read")


@bp.route("/api/player/guide/favorites", methods=["PUT"])
@device_playback
@self_only
def put_favorites():
    from core.player import favorites
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        return jsonify({"success": True,
                        "channels": favorites.put(player_db(), pid, body.get("channels"))})
    except favorites.FavoritesError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("favorites save")


@bp.route("/api/player/watchlist", methods=["GET"])
@device_playback
@self_only
def get_watchlist():
    """this profile's watchlist, newest first: [{item_type, item_id, meta, added_at}]"""
    from core.player import watchlist
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        items = watchlist.list_items(player_db(), pid)
        items = watchlist.resolve_owned(items, _watchlist_library().library_for)
        return jsonify({"success": True, "items": _link_youtube(items)})
    except Exception:  # noqa: BLE001
        return _failed("watchlist read")


def _watchlist_library():
    from core.player.watchlist_sync import Library
    return Library(get_video_db)


def _watchlist_changed(pid):
    """a link that exports takes the edit over soon (#2845)"""
    try:
        from core.player import watchlist_sync
        watchlist_sync.nudge(pid)
    except Exception:  # noqa: BLE001
        logger.debug("watchlist sync nudge skipped", exc_info=True)


@bp.route("/api/player/watchlist", methods=["PUT"])
@device_playback
@self_only
def add_to_watchlist():
    """{item_type: movie|show|youtube, item_id, meta?}. a movie or show you
    don't own goes on by its tmdb id: item_id "tmdb:<id>" (#2845)"""
    from core.player import watchlist
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        item = watchlist.add(player_db(), pid, body.get("item_type"), body.get("item_id"), body.get("meta"))
        _watchlist_changed(pid)
        return jsonify({"success": True, "item": item})
    except watchlist.WatchlistError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("watchlist save")


@bp.route("/api/player/watchlist", methods=["DELETE"])
@device_playback
@self_only
def remove_from_watchlist():
    from core.player import watchlist
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        kind, ident = request.args.get("item_type"), request.args.get("item_id")
        removed = watchlist.remove(player_db(), pid, kind, ident)
        # a title saved by tmdb id goes out under its library id once owned:
        # taking it off by that id takes the tmdb row too
        if kind in ("movie", "show") and watchlist.tmdb_of(ident) is None and str(ident or "").isdigit():
            tmdb = _watchlist_library().tmdb_for(kind, [ident]).get(int(ident))
            if tmdb:
                removed = watchlist.remove_title(player_db(), pid, kind, tmdb) > 0 or removed
        if removed:
            _watchlist_changed(pid)
        return jsonify({"success": True, "removed": removed})
    except watchlist.WatchlistError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("watchlist remove")


# ── watchlist sync with plex, jellyfin and emby (#2845) ─────────────────

# a plex pin belongs to the profile that asked for it: plex hands its token to
# whoever checks the pin, so another profile must never be able to check it
_wl_pins: dict = {}
_wl_pins_lock = threading.Lock()
_WL_PIN_TTL = 15 * 60


def _wl_service(service):
    from core.player.watchlist_sync import SERVICES
    return service if service in SERVICES else None


def _wl_view(pid):
    """what the settings card shows, per service"""
    from core.player import watchlist_remotes, watchlist_sync
    db = player_db()
    links = {l["service"]: l for l in watchlist_sync.list_links(db, pid)}
    from core.video.sources import video_jellyfin_config, video_plex_config
    plex_ok = bool((video_plex_config() or {}).get("base_url"))
    jelly_ok = bool((video_jellyfin_config() or {}).get("base_url"))
    jelly_user = watchlist_remotes.jellyfin_user_for(pid) if jelly_ok else ""
    out = []
    for service, available in (("plex", plex_ok), ("jellyfin", jelly_ok)):
        link = links.get(service)
        row = {
            "service": service,
            "available": available,
            "connected": link is not None,
            "account": (link or {}).get("account_name") or "",
            "direction": (link or {}).get("direction") or watchlist_sync.DEFAULT_DIRECTION,
            "auto": bool((link or {}).get("auto", True)),
            "last_run": (link or {}).get("last_run"),
            "last_ok": (link or {}).get("last_ok"),
            "last_error": (link or {}).get("last_error"),
            "counts": (link or {}).get("last_counts"),
            "synced_once": bool((link or {}).get("synced_once")),
            # plex's watchlist holds anything; favorites only what the server has
            "holds": "any title" if service == "plex" else "titles on the server",
        }
        if service == "plex":
            row["can_use_server_account"] = available and _is_player_admin()
            row["uses_server_account"] = (link or {}).get("token_source") == "server"
        else:
            row["user_set"] = bool(jelly_user)
        out.append(row)
    return out


def _wl_gate():
    """(profile id, None) or (None, error response)"""
    from core.player import watchlist_remotes
    pid = _profile()
    if pid is None:
        return None, _signed_out()
    if _is_guest(pid):
        return None, (jsonify({"success": False, "error": "The guest profile doesn't keep a watchlist"}), 403)
    if not watchlist_remotes.sync_allowed():
        return None, (jsonify({"success": False, "error": "Watchlist sync is turned off on this server",
                               "code": "watchlist_sync_off"}), 403)
    return pid, None


@bp.route("/api/player/watchlist/sync", methods=["GET"])
@device_playback
@self_only
def watchlist_sync_status():
    """{enabled, is_admin, services: [{service, available, connected, account,
    direction, auto, last_run, last_ok, last_error, counts, ...}]}"""
    from core.player import watchlist_remotes
    pid = _profile()
    if pid is None:
        return _signed_out()
    enabled = watchlist_remotes.sync_allowed()
    try:
        services = _wl_view(pid) if enabled and not _is_guest(pid) else []
        return jsonify({"success": True, "enabled": enabled, "is_admin": _is_player_admin(), "services": services})
    except Exception:  # noqa: BLE001
        return _failed("watchlist sync status", "Couldn't read the watchlist sync settings")


@bp.route("/api/player/watchlist/sync/enabled", methods=["PUT"])
@device_playback
@self_only
def watchlist_sync_enabled():
    """admins: {enabled} turns the feature on or off for everyone"""
    if not _is_player_admin():
        return jsonify({"success": False, "error": "Only an admin can change this"}), 403
    from core.settings import config_manager
    enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
    config_manager.set("player.watchlist_sync_enabled", enabled)
    return jsonify({"success": True, "enabled": enabled})


@bp.route("/api/player/watchlist/sync/plex/pin", methods=["POST"])
@device_playback
@self_only
def watchlist_sync_plex_pin():
    """start connecting this profile's own plex account: {pin_id, url}. the
    url is plex's page that approves it; then poll the check route"""
    pid, err = _wl_gate()
    if err:
        return err
    from core.player import watchlist_remotes
    from core.security import plex_signin
    try:
        pin = plex_signin.start_pin(watchlist_remotes.plex_client_id())
    except Exception:  # noqa: BLE001
        logger.warning("watchlist sync: plex pin failed", exc_info=True)
        return jsonify({"success": False, "error": "Couldn't reach Plex. Try again in a moment."}), 502
    now = time.time()
    with _wl_pins_lock:
        for k in [k for k, v in _wl_pins.items() if now - v[1] > _WL_PIN_TTL]:
            _wl_pins.pop(k, None)
        _wl_pins[int(pin["id"])] = (pid, now)
    return jsonify({"success": True, "pin_id": int(pin["id"]), "url": pin["url"]})


@bp.route("/api/player/watchlist/sync/plex/pin/<int:pin_id>", methods=["POST"])
@device_playback
@self_only
def watchlist_sync_plex_check(pin_id):
    """{connected: false} until the pin is approved, then the link"""
    pid, err = _wl_gate()
    if err:
        return err
    with _wl_pins_lock:
        owner = _wl_pins.get(int(pin_id))
    if not owner or owner[0] != pid or time.time() - owner[1] > _WL_PIN_TTL:
        return jsonify({"success": False, "error": "That Plex sign-in expired. Start again."}), 404
    from core.player import watchlist_remotes, watchlist_sync
    from core.security import plex_signin
    from core.settings import config_manager
    cid = watchlist_remotes.plex_client_id()
    try:
        token = plex_signin.check_pin(cid, int(pin_id))
    except Exception:  # noqa: BLE001
        logger.warning("watchlist sync: plex pin check failed", exc_info=True)
        return jsonify({"success": False, "error": "Couldn't reach Plex. Try again in a moment."}), 502
    if not token:
        return jsonify({"success": True, "connected": False})
    with _wl_pins_lock:
        _wl_pins.pop(int(pin_id), None)
    name = _plex_account_name(cid, token)
    enc = config_manager._encrypt_value(token)
    if not enc:
        return _failed("watchlist sync token save", "Couldn't keep the Plex sign-in")
    watchlist_sync.connect(player_db(), pid, "plex", account_name=name, token_enc=enc, token_source="account")
    return jsonify({"success": True, "connected": True, "services": _wl_view(pid)})


def _plex_account_name(cid, token):
    import requests as _rq
    from core.security import plex_signin
    try:
        r = _rq.get("https://plex.tv/api/v2/user", headers=plex_signin._headers(cid, token),
                    timeout=plex_signin.TIMEOUT)
        if r.ok:
            data = r.json() or {}
            return str(data.get("username") or data.get("title") or data.get("email") or "Plex account")
    except Exception:  # noqa: BLE001
        logger.debug("plex account name read failed", exc_info=True)
    return "Plex account"


@bp.route("/api/player/watchlist/sync/<service>/connect", methods=["POST"])
@device_playback
@self_only
def watchlist_sync_connect(service):
    """jellyfin / emby: link the user this profile is set to. plex, admins:
    {server_account: true} uses the plex account the server is set up with"""
    pid, err = _wl_gate()
    if err:
        return err
    service = _wl_service(service)
    if service is None:
        return _bad("unknown service")
    from core.player import watchlist_remotes, watchlist_sync
    if service == "plex":
        if not _is_player_admin():
            return jsonify({"success": False, "error": "Connect your own Plex account with Connect Plex"}), 403
        if not watchlist_remotes.server_plex_token():
            return _bad("This server has no Plex account set up")
        watchlist_sync.connect(player_db(), pid, "plex", account_name="the server's Plex account",
                               token_source="server")
    else:
        uid = watchlist_remotes.jellyfin_user_for(pid)
        if not uid:
            return _bad("Your profile isn't set to a Jellyfin or Emby user yet. An admin sets it in "
                        "Settings > Profiles.")
        name = watchlist_remotes.jellyfin_user_name(uid) or "your user"
        watchlist_sync.connect(player_db(), pid, "jellyfin", account_name=name, token_source="user")
    return jsonify({"success": True, "services": _wl_view(pid)})


@bp.route("/api/player/watchlist/sync/<service>", methods=["PUT"])
@device_playback
@self_only
def watchlist_sync_update(service):
    """{direction?: import|export|both, auto?: bool}"""
    pid, err = _wl_gate()
    if err:
        return err
    service = _wl_service(service)
    if service is None:
        return _bad("unknown service")
    from core.player import watchlist_sync
    body = request.get_json(silent=True) or {}
    try:
        watchlist_sync.update(player_db(), pid, service, direction=body.get("direction"), auto=body.get("auto"))
    except watchlist_sync.SyncError as e:
        return _bad(e)
    return jsonify({"success": True, "services": _wl_view(pid)})


@bp.route("/api/player/watchlist/sync/<service>", methods=["DELETE"])
@device_playback
@self_only
def watchlist_sync_disconnect(service):
    """forget the link and its token. the watchlist itself stays as it is"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    service = _wl_service(service)
    if service is None:
        return _bad("unknown service")
    from core.player import watchlist_sync
    watchlist_sync.disconnect(player_db(), pid, service)
    return jsonify({"success": True, "services": _wl_view(pid)})


@bp.route("/api/player/watchlist/sync/<service>/run", methods=["POST"])
@device_playback
@self_only
def watchlist_sync_run(service):
    """{preview?: bool, force?: bool}. preview says what would move and moves
    nothing; force lets held removals through (Sync anyway)"""
    pid, err = _wl_gate()
    if err:
        return err
    service = _wl_service(service)
    if service is None:
        return _bad("unknown service")
    from core.player import watchlist_remotes, watchlist_sync
    body = request.get_json(silent=True) or {}
    try:
        result = watchlist_sync.run(player_db(), pid, service, remote_for=watchlist_remotes.remote_for,
                                    library=_watchlist_library(), dry_run=bool(body.get("preview")),
                                    force=bool(body.get("force")))
    except watchlist_sync.SyncError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("watchlist sync run", "The sync failed")
    if result.get("status") == "busy":
        return jsonify({"success": False, "error": "A sync is already running", "code": "busy"}), 409
    return jsonify({"success": result.get("status") != "error", **result, "services": _wl_view(pid)})


def _home_libraries():
    """the libraries home can have rows about, for this profile: the ones
    the player lists for it (never a hidden one), movie and TV only when
    it may see that kind (core/player/home_layout.py)"""
    try:
        sees_movies, sees_shows, _youtube, _cap = _video_view()
    except Exception:  # noqa: BLE001 - no libraries is home as it was
        logger.debug("home layout: video view unreadable", exc_info=True)
        return []
    return _visible_libraries(sees_movies, sees_shows)


def _off_sides() -> frozenset:
    """the sides off for the whole server (#2783): their home rows go"""
    from core import sides
    return frozenset(sides.off_sides())


def _home_rows_about(off):
    """(libraries, collections) home has rows about; none while video is off,
    without loading the video side to ask"""
    if "video" in off:
        return [], []
    return _home_libraries(), _home_collections()


def _games_last_played(pid: int):
    """when this profile last played a game (its newest save), None when
    games was never set up here or the lookup fails: the home page never
    waits on it, and never makes the games database to ask"""
    try:
        from pathlib import Path

        from database.games_database import default_path
        if not Path(default_path()).exists():
            return None
        from api.games import get_games_library
        return get_games_library().saves.last_played_at(int(pid))
    except Exception:  # noqa: BLE001
        return None


@bp.route("/api/player/home-layout", methods=["GET"])
@device_playback
@self_only
def get_home_layout():
    """this screen's home rows (?device=), else the profile's shared ones,
    else the default; scope says which (device, all, or null). always clean,
    and with the catalog of rows and styles (core/player/home_layout.py is
    the contract every player app follows)."""
    from core.player import home_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        device = home_layout.device(request.args.get("device"))
        off = _off_sides()
        libs, cols = _home_rows_about(off)
        got = home_layout.get(player_db(), pid, device, libs, cols)
        if got["scope"] is None and "games" not in off:  # the default: a saved layout keeps its order
            got["layout"] = home_layout.promote_recent_games(got["layout"], _games_last_played(pid))
        got["layout"] = home_layout.without_sides(got["layout"], off)
        return jsonify({"success": True, **got,
                        "catalog": home_layout.without_sides(home_layout.catalog(libs, cols), off)})
    except home_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("home layout read")


@bp.route("/api/player/home-layout", methods=["PUT"])
@device_playback
@self_only
def put_home_layout():
    """{layout, device}: device is this screen's id, or '*' for every
    screen of the profile (which drops this screen's own)"""
    from core.player import home_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        device = home_layout.device(body.get("device"))
        db = player_db()
        off = _off_sides()
        libs, cols = _home_rows_about(off)
        source = home_layout.device(body.get("from_device")) if body.get("from_device") else None
        saved = home_layout.put(db, pid, body.get("layout"), device, libs, cols, off=off,
                                from_device=source)
        if device == home_layout.ALL and source:
            home_layout.reset(db, pid, source)
        return jsonify({"success": True, "layout": home_layout.without_sides(saved, off),
                        "scope": "all" if device == home_layout.ALL else "device"})
    except home_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("home layout save")


@bp.route("/api/player/home-layout", methods=["DELETE"])
@device_playback
@self_only
def reset_home_layout():
    """?device=: this screen follows the shared layout again. no device:
    every screen of the profile goes back to the default."""
    from core.player import home_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        home_layout.reset(player_db(), pid, home_layout.device(request.args.get("device")))
        return jsonify({"success": True})
    except home_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("home layout reset")


KEYWORD_MAX = 80


@bp.route("/api/player/page-layout/<page_key>", methods=["GET"])
@device_playback
@self_only
def get_page_layout(page_key):
    """the rows of a browse page (movies, tv, music, youtube, or one
    library's page "movies:lib:<id>") for this screen, with the catalog of
    rows the page can show (core/player/page_layout.py is the contract)."""
    from core.player import page_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        key = page_layout.page(page_key)
        dev = page_layout.device(request.args.get("device"))
        return jsonify({"success": True, **page_layout.get(player_db(), pid, key, dev),
                        "catalog": page_layout.catalog(key)})
    except page_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("page layout read")


@bp.route("/api/player/page-layout/<page_key>", methods=["PUT"])
@device_playback
@self_only
def put_page_layout(page_key):
    """{layout, device}: device is this screen's id, or '*' for every
    screen of the profile (which drops this screen's own, from_device)"""
    from core.player import page_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        key = page_layout.page(page_key)
        dev = page_layout.device(body.get("device"))
        db = player_db()
        saved = page_layout.put(db, pid, key, body.get("layout"), dev)
        if dev == page_layout.ALL and body.get("from_device"):
            page_layout.reset(db, pid, key, page_layout.device(body.get("from_device")))
        return jsonify({"success": True, "layout": saved,
                        "scope": "all" if dev == page_layout.ALL else "device"})
    except page_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("page layout save")


@bp.route("/api/player/page-layout/<page_key>", methods=["DELETE"])
@device_playback
@self_only
def reset_page_layout(page_key):
    """?device=: this screen follows the shared layout again. no device:
    the page goes back to its default on every screen."""
    from core.player import page_layout
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        key = page_layout.page(page_key)
        page_layout.reset(player_db(), pid, key, page_layout.device(request.args.get("device")))
        return jsonify({"success": True})
    except page_layout.LayoutError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("page layout reset")


@bp.route("/api/player/maker", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def maker_titles():
    """everything a studio (?kind=studio) or a network (?kind=network) made,
    by name: its tmdb card and a page of titles (?sort=popular|newest|rated
    &page=), owned ones stamped with their library id. a profile without
    movies gets no studio, one without tv no network; rating caps apply."""
    from api.video.kids import filter_tmdb_items
    from core.player import makers
    from core.video.enrichment.engine import get_video_enrichment_engine

    which = request.args.get("kind")
    name = (request.args.get("name") or "").strip()
    if which not in ("studio", "network") or not name or len(name) > 200:
        return _bad("a kind (studio or network) and a name are required")
    try:
        page = max(1, min(20, int(request.args.get("page") or 1)))
    except ValueError:
        page = 1
    sort = request.args.get("sort") or "popular"
    try:
        sees_movies, sees_shows, _youtube, cap = _video_view()
        kind = "movie" if which == "studio" else "show"
        if not (sees_movies if kind == "movie" else sees_shows):
            return jsonify({"success": False, "error": "That isn't part of your profile"}), 403
        eng = get_video_enrichment_engine()
        if kind == "movie":
            maker = makers.studio_id(eng, name)
            card = eng.company_detail(maker) if maker else None
        else:
            conn = get_video_db()._get_connection()
            try:
                ids = [r[0] for r in conn.execute(
                    "SELECT s.tmdb_id FROM shows s JOIN show_networks sn ON sn.show_id = s.id "
                    "JOIN networks n ON n.id = sn.network_id "
                    "WHERE n.name = ? AND s.tmdb_id IS NOT NULL LIMIT 3", (name,))]
            finally:
                conn.close()
            maker = makers.network_id(eng, name, ids)
            card = makers.network_card(eng, maker) if maker else None
        if not maker:
            return jsonify({"success": True, "found": False, "titles": []})
        items = makers.titles(eng, kind, maker, sort, page)
        if cap is not None:
            items = filter_tmdb_items(get_video_db(), items, cap)
        return jsonify({"success": True, "found": True, "card": card, "titles": items,
                        "page": page, "has_more": len(items) >= 15})
    except Exception:  # noqa: BLE001
        logger.exception("player maker failed for %s %s", which, name)
        return jsonify({"success": False, "error": "Could not look that up"}), 500


LOGO_MAX = 12


@bp.route("/api/player/logos", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def title_logos():
    """tmdb title logos (the wordmark art) for a few titles at once, for the
    home billboard: ?items=movie:603,show:1399 (up to 12). the engine keeps
    each a day, a miss included; a cold set is fetched side by side."""
    import concurrent.futures

    from core.video.enrichment.engine import get_video_enrichment_engine
    wanted = []
    for part in (request.args.get("items") or "").split(",")[:LOGO_MAX]:
        kind, _, ident = part.partition(":")
        if kind in ("movie", "show") and ident.isdigit():
            wanted.append((kind, int(ident)))
    if not wanted:
        return jsonify({"success": True, "logos": {}})
    try:
        eng = get_video_enrichment_engine()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            found = list(ex.map(lambda w: eng.title_logo(w[0], w[1]), wanted))
        return jsonify({"success": True,
                        "logos": {f"{k}:{i}": (url or None) for (k, i), url in zip(wanted, found, strict=True)}})
    except Exception:  # noqa: BLE001 - the billboard falls back to the text title
        logger.exception("player logos failed")
        return jsonify({"success": True, "logos": {}})


@bp.route("/api/player/keyword", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def keyword_titles():
    """a tmdb keyword's titles ('heist', 'based on novel or book'): the
    video side's own discover, by the keyword's id, owned ones stamped with
    their library id. kinds and rating caps as everywhere else."""
    name = (request.args.get("name") or "").strip()
    if not name or len(name) > KEYWORD_MAX:
        return _bad("a keyword is required")
    try:
        from api.video.kids import filter_tmdb_items
        from core.video.enrichment.engine import get_video_enrichment_engine
        sees_movies, sees_shows, _youtube, cap = _video_view()
        eng = get_video_enrichment_engine()
        keyword_id = eng.keyword_id(name)
        if not keyword_id:
            return jsonify({"success": True, "keyword": name, "found": False, "movies": [], "shows": []})
        out = {}
        for kind, sees in (("movie", sees_movies), ("show", sees_shows)):
            items = []
            if sees:
                for page in (1, 2):
                    items += eng.discover_filter(kind, keywords=str(keyword_id), page=page) or []
            seen, unique = set(), []
            for item in items:
                if item.get("tmdb_id") not in seen:
                    seen.add(item.get("tmdb_id"))
                    unique.append({**item, "kind": kind})
            out[kind] = filter_tmdb_items(get_video_db(), unique, cap) if cap is not None else unique
        return jsonify({"success": True, "keyword": name, "found": True,
                        "movies": out["movie"], "shows": out["show"]})
    except Exception:  # noqa: BLE001
        logger.exception("player keyword failed for %s", name)
        return jsonify({"success": False, "error": "Could not look that keyword up"}), 500


# ── playlists (music) ────────────────────────────────────────────────────

@bp.route("/api/player/playlists", methods=["GET"])
@device_playback
@requires("music.access")
def player_playlists():
    """this profile's music playlists: yours (Liked Songs first) and mirrored.
    ``may_create``: an app can make one here, older servers don't say"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import playlists
    try:
        return jsonify({"success": True, "may_create": True, **playlists.list_for(get_database(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("playlists", "Couldn't load your playlists.")


@bp.route("/api/player/playlists/<int:playlist_id>/pin", methods=["POST"])
@device_playback
@requires("music.access")
def player_pin_playlist(playlist_id):
    """keep a playlist at the top of this profile's lists, or stop. body
    ``{"pinned": true}``"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    pinned = (request.get_json(silent=True) or {}).get("pinned")
    if not isinstance(pinned, bool):
        return _bad("Say pinned: true or false.")
    from core.playlists import shelf_order
    try:
        done = shelf_order.set_pinned(get_database(), pid, playlist_id, pinned)
    except Exception:  # noqa: BLE001
        return _failed("pin playlist", "Couldn't pin that playlist." if pinned else "Couldn't unpin that playlist.")
    if done is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, **done})


@bp.route("/api/player/playlists/order", methods=["PUT", "DELETE"])
@device_playback
@requires("music.access")
def player_order_playlists():
    """this profile's own order of its playlists. PUT ``{"ids": [...]}``, in the
    order they show (all of them or one kind; pinned ones are ordered among the
    pinned). DELETE goes back to the usual order, for the ``ids`` it's sent or
    for all of them, and keeps the pins"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.playlists import shelf_order
    try:
        clearing = request.method == "DELETE"
        ids = (request.get_json(silent=True) or {}).get("ids")
        if clearing and ids is None:
            shelf_order.clear_order(get_database(), pid)
            return jsonify({"success": True})
        if not isinstance(ids, list) or not ids or len(ids) > shelf_order.MAX_IDS \
                or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
            return _bad("Send the playlists' ids in their new order.")
        if clearing:
            shelf_order.clear_order(get_database(), pid, ids)
            return jsonify({"success": True})
        placed = shelf_order.save_order(get_database(), pid, ids)
    except Exception:  # noqa: BLE001
        return _failed("playlist order", "Couldn't save that order.")
    if not placed:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, "placed": placed})


@bp.route("/api/player/playlists/folders", methods=["GET", "POST"])
@bp.route("/api/player/playlists/folders/<int:folder_id>", methods=["PATCH", "DELETE"])
@device_playback
@requires("music.access")
def player_playlist_folders(folder_id=None):
    """the folders on this profile's shelf (GET). POST ``{"name", "parent_id"}``
    makes one, PATCH takes the same to rename or move it, DELETE takes it away
    and leaves what's in it where the folder was"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.playlists import folders
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    given = {k: body[k] for k in ("name", "parent_id") if k in body}
    try:
        if request.method == "GET":
            return jsonify({"success": True, "folders": folders.listed(get_database(), pid)})
        if folder_id is None:
            return jsonify({"success": True, "folder": folders.create(
                get_database(), pid, body.get("name"), body.get("parent_id"))})
        if request.method == "DELETE":
            done = folders.remove(get_database(), pid, folder_id)
            answer = {"success": True}
        else:
            done = folders.change(get_database(), pid, folder_id, **given)
            answer = {"success": True, "folder": done}
    except folders.FolderError as e:
        return _bad(str(e))
    except Exception:  # noqa: BLE001
        return _failed("playlist folder", "Couldn't save that folder.")
    if not done:
        return jsonify({"success": False, "error": "not_found", "message": "That folder is gone."}), 404
    return jsonify(answer)


@bp.route("/api/player/playlists/<int:playlist_id>/folder", methods=["PUT"])
@device_playback
@requires("music.access")
def player_playlist_into_folder(playlist_id):
    """put a playlist in a folder: ``{"folder_id": 3}``, or null to take it out"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "folder_id" not in body:
        return _bad("Say which folder.")
    from core.playlists import folders
    try:
        done = folders.put(get_database(), pid, playlist_id, body["folder_id"])
    except folders.FolderError as e:
        return _bad(str(e))
    except Exception:  # noqa: BLE001
        return _failed("playlist folder", "Couldn't move that playlist.")
    if done is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, **done})


@bp.route("/api/player/playlists/<int:playlist_id>", methods=["GET"])
@device_playback
@requires("music.access")
def player_playlist(playlist_id):
    """one of this profile's playlists with its songs, each with the library
    track it plays (track_id) or null when this profile can't play it"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import playlists
    from core.player.sources.music import _scope, hides_explicit
    try:
        out = playlists.detail(get_database(), pid, playlist_id, scope=_scope(),
                               hide_explicit=hides_explicit(), guide=request.args.get("view") == "guide")
    except Exception:  # noqa: BLE001
        return _failed("playlist", "Couldn't load that playlist.")
    if out is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, "playlist": _at_friends(pid, out)})


@bp.route("/api/player/music/apart/keep", methods=["POST"])
@device_playback
@requires("music.access")
def player_keep_apart():
    """songs a playlist keeps out of the library come into it: ``{"songs": [3, 8]}``,
    their numbers (``apart`` in a playlist), or ``{"playlist_id": 5}`` for all of one"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.permissions import map_refuses, refusal
    if map_refuses("music.get", "ask"):
        return refusal("music.get")
    from core.playlists import apart
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    db = get_database()
    if body.get("playlist_id") is not None:
        playlist = db.get_mirrored_playlist(body["playlist_id"], profile_id=pid) if str(body["playlist_id"]).isdigit() else None
        found = apart.of_playlist(db, playlist) if playlist else []
    elif isinstance(body.get("songs"), list):
        found = [r for r in (apart.one(db, pid, i) for i in body["songs"][:1000]) if r]
    else:
        return _bad("Say which songs.")
    return jsonify({"success": True, "coming": apart.save(db, [r["id"] for r in found])})


def _at_friends(pid, playlist):
    """where the songs that aren't in the library play from: a playlist kept
    out of it (``apart``, core/playlists/apart.py), or a friend whose music is
    in the lists here (core/friends/merged.py)"""
    from core.friends import merged
    from core.player.sources.music import hides_explicit
    from core.playlists import apart
    try:
        away = [s for s in playlist["songs"] if s.get("unplayable") == "missing"]
        apart.mark(get_database(), pid, away, clean=hides_explicit())
        away = [s for s in away if not s.get("apart")]
        friends = merged.friends_for(get_database(), pid) if away else []
        if friends:
            with get_database()._get_connection() as conn:
                merged.mark(conn, friends, away, clean=hides_explicit())
    except Exception:  # noqa: BLE001 - the playlist is what was asked for
        logger.exception("couldn't look for a playlist's songs at the friends")
    return playlist


# ── discovery playlists (what discover made for this profile) ────────────

@bp.route("/api/player/discover-playlists", methods=["GET"])
@device_playback
# the manager's own discover gate: a profile with discover off sees none
@requires("music.discover")
def player_discover_playlists():
    """this profile's discovery playlists in sections: stored rows only"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import discovery
    from core.player.sources.music import hides_explicit
    try:
        return jsonify({"success": True, "sections": discovery.list_for(
            get_database(), pid, hide_explicit=hides_explicit())})
    except Exception:  # noqa: BLE001
        return _failed("discover playlists", "Couldn't load your mixes.")


@bp.route("/api/player/discover-playlists/<key>", methods=["GET"])
@device_playback
# the manager's own discover gate: a profile with discover off sees none
@requires("music.discover")
def player_discover_playlist(key):
    """one discovery playlist with its songs, each with the library track it
    plays (track_id) or why it can't (unplayable)"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import discovery
    from core.player.sources.music import _scope, hides_explicit
    try:
        out = discovery.detail(get_database(), pid, key, scope=_scope(), hide_explicit=hides_explicit())
    except Exception:  # noqa: BLE001
        return _failed("discover playlist", "Couldn't load that mix.")
    if out is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, "playlist": _at_friends(pid, out)})


@bp.route("/api/player/discover-playlists/<key>/get", methods=["POST"])
# the manager's own discover gate: a profile with discover off sees none
@requires("music.discover")
def player_discover_playlist_get(key):
    """the songs you don't have onto your wishlist: {positions?: [int]}.
    the manager's own wishlist add (the same gate as its add-album route,
    plus music.get: a profile that can't request music is told so)"""
    from core.permissions import map_refuses, refusal
    pid = _profile()
    if pid is None:
        return _signed_out()
    if map_refuses("music.get", "ask"):
        return refusal("music.get")
    body = request.get_json(silent=True) or {}
    positions = body.get("positions")
    if positions is not None and (not isinstance(positions, list) or not all(
            isinstance(p, int) and not isinstance(p, bool) and p > 0 for p in positions)):
        return _bad("positions must be a list of song positions")
    from api.wishlist_routes import _build_wishlist_route_runtime
    from core.player import discovery
    from core.player.sources.music import _scope, hides_explicit
    try:
        out = discovery.get_missing(get_database(), pid, key, scope=_scope(), hide_explicit=hides_explicit(),
                                    runtime=_build_wishlist_route_runtime(), positions=positions)
    except Exception:  # noqa: BLE001
        return _failed("discover get", "Couldn't add those to your wishlist.")
    if out is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such playlist."}), 404
    return jsonify({"success": True, **out})


# ── explore (core/player/explore.py): each card opens as one of the playlists above ──

@bp.route("/api/player/explore", methods=["GET"])
@device_playback
@requires("music.discover")
def player_explore():
    """corners of music to walk into, the closest to what this profile plays first"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import explore
    from database.player_database import get_player_database
    try:
        return jsonify({"success": True, **explore.feed(get_database(), get_player_database(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("explore", "Couldn't load Explore.")


@bp.route("/api/player/explore/seen", methods=["POST"])
@device_playback
@requires("music.discover")
def player_explore_seen():
    """what somebody did with the cards: {shown?: [id], opened?: id, hidden?:
    id, back?: id}. one passed by steps back for a week, a hidden one is gone
    for a month"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    shown = body.get("shown") or []
    if not isinstance(shown, list) or not all(isinstance(c, str) for c in shown):
        return _bad("shown must be a list of cards")
    one = {k: body.get(k) for k in ("opened", "hidden", "back")}
    if not all(v is None or isinstance(v, str) for v in one.values()):
        return _bad("a card is named by its id")
    from core.player import explore
    from database.player_database import get_player_database
    try:
        explore.note(get_player_database(), pid, shown=shown[:200], opened=one["opened"], hidden=one["hidden"])
        if one["back"]:
            explore.bring_back(get_player_database(), pid, one["back"])
    except Exception:  # noqa: BLE001
        return _failed("explore seen", "Couldn't save that.")
    return jsonify({"success": True})


@bp.route("/api/player/music/artist/<int:artist_id>/top", methods=["GET"])
@device_playback
@requires("music.access")
def artist_top_tracks(artist_id):
    """an artist's most played songs this profile can play"""
    from core.player import playlists
    from core.player.sources.music import _scope, hides_explicit
    try:
        with get_database()._get_connection() as conn:
            rows = playlists.top_tracks(conn, artist_id, scope=_scope(), hide_explicit=hides_explicit(),
                                        limit=request.args.get("limit", 10, type=int) or 10)
    except Exception:  # noqa: BLE001
        return _failed("top tracks", "Couldn't load their songs.")
    return jsonify({"success": True, "tracks": rows})


@bp.route("/api/player/music/artist/<int:artist_id>/playlists", methods=["GET"])
@device_playback
@requires("music.access")
def artist_on_playlists(artist_id):
    """which of this profile's playlists have songs this artist is on"""
    from core.player.album_more import playlists_with_artist
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        rows = playlists_with_artist(get_database(), artist_id, pid)
    except Exception:  # noqa: BLE001
        return _failed("artist playlists", "Couldn't look through your playlists.")
    return jsonify({"success": True, "playlists": rows})


def _ids_arg(name, cap):
    """?name=1,2,3 as ids, the junk left out"""
    return [int(x) for x in str(request.args.get(name) or "").split(",") if x.strip().isdigit()][:cap]


@bp.route("/api/player/music/radio/<int:track_id>", methods=["GET"])
@device_playback
@requires("music.access")
def music_track_radio(track_id):
    """a radio from one song: what sounds like it and artists like its own,
    weighed by what this profile plays. ?count= up to 100. to keep one going,
    ?recent= is the songs just played (newest first), ?exclude= the ones in
    the queue"""
    from core.player import radio
    from core.player.sources.music import _scope, hides_explicit
    try:
        with get_database()._get_connection() as conn:
            out = radio.track_radio(conn, get_database(), track_id, scope=_scope(),
                                    hide_explicit=hides_explicit(),
                                    count=request.args.get("count", 50, type=int) or 50,
                                    recent=_ids_arg("recent", 5), exclude=_ids_arg("exclude", 500),
                                    profile_id=get_current_profile_id())
    except Exception:  # noqa: BLE001
        return _failed("radio", "Couldn't start a radio from this song.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/music/radio/<kind>/<int:ref>", methods=["GET"])
@device_playback
@requires("music.access")
def music_set_radio(kind, ref):
    """a radio from an album, an artist or a playlist (yours, mirrored or
    shared with you): opens with one of its songs (``seed``), then what fits
    it. ?count= up to 100. to keep it going, the radio from a song above"""
    pid = _profile()
    if pid is None:
        return _signed_out()
    from core.player import radio
    from core.player.sources.music import _scope, hides_explicit
    if kind not in radio.SETS:
        return _bad("a radio starts from an album, an artist or a playlist")
    try:
        with get_database()._get_connection() as conn:
            out = radio.set_radio(conn, get_database(), kind, ref, scope=_scope(), hide_explicit=hides_explicit(),
                                  count=request.args.get("count", 50, type=int) or 50, profile_id=pid)
    except Exception:  # noqa: BLE001
        return _failed("radio", "Couldn't start that radio.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/music/adventure", methods=["GET"])
@device_playback
@requires("music.access")
def music_sonic_adventure():
    """a sonic adventure: ?from=<track id>&to=<track id>&steps= (3 to 30), the
    path of songs between them, only ones this profile may play. ?avoid= is
    the songs of an earlier try, for another way there"""
    from core.player import radio
    from core.player.sources.music import _scope, hides_explicit
    start = request.args.get("from", type=int)
    end = request.args.get("to", type=int)
    if not start or not end:
        return jsonify({"success": False, "error": "from and to are required"}), 400
    try:
        with get_database()._get_connection() as conn:
            out = radio.adventure(conn, get_database(), start, end, scope=_scope(),
                                  hide_explicit=hides_explicit(),
                                  steps=request.args.get("steps", 12, type=int) or 12,
                                  avoid=_ids_arg("avoid", 200), profile_id=get_current_profile_id())
    except Exception:  # noqa: BLE001
        return _failed("adventure", "Couldn't plan that journey.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/music/dj", methods=["GET"])
@device_playback
@requires("music.access")
def music_dj_modes():
    """what the DJ button can do, with the words the players show"""
    from core.player import dj
    return jsonify({"success": True, "modes": dj.MODES, "queue_max": dj.QUEUE_MAX})


@bp.route("/api/player/music/dj/<mode>", methods=["GET"])
@device_playback
@requires("music.access")
def music_dj_picks(mode):
    """songs the DJ puts into a queue. ?queue= is the next songs to plan for, in
    order, ?last=1 when nothing comes after them, ?start= the song a mode that
    holds on was switched on with, ?recent= what just played (newest first),
    ?exclude= what else shouldn't come, ?count= how many a mode that holds on
    puts ahead"""
    from core.player import dj
    from core.player.sources.music import _scope, hides_explicit
    if mode not in dj.IDS:
        return _bad("the dj doesn't know that one")
    queue = _ids_arg("queue", dj.QUEUE_MAX)
    start = request.args.get("start", type=int)
    if not queue and not start:
        return _bad("queue or start is required")
    try:
        with get_database()._get_connection() as conn:
            out = dj.picks(conn, get_database(), mode, queue, scope=_scope(), hide_explicit=hides_explicit(),
                           start=start, last=request.args.get("last") == "1",
                           recent=_ids_arg("recent", 20), exclude=_ids_arg("exclude", 500),
                           count=request.args.get("count", dj.HOLD_COUNT, type=int) or dj.HOLD_COUNT,
                           profile_id=get_current_profile_id())
    except Exception:  # noqa: BLE001
        return _failed("dj", "The DJ couldn't pick a song.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/music/album/<int:album_id>/more", methods=["GET"])
@device_playback
@requires("music.access")
def music_album_more(album_id):
    """'More under an album': its other editions, playlists featuring this album,
    sonically similar library albums."""
    from api.player_missing import lists_unowned
    from core.player.album_more import album_more
    from core.profile_context import get_current_profile_id
    try:
        limit = request.args.get("limit", 12, type=int) or 12
        out = album_more(get_database(), album_id, get_current_profile_id(), limit=limit, missing=lists_unowned())
    except Exception:  # noqa: BLE001
        return _failed("album_more", "Couldn't load related albums and playlists.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/music/favorites", methods=["GET", "PUT"])
@device_playback
@requires("music.access")
def player_music_favorites():
    """the albums and artists this profile marked as favorites, in the library
    or not: the same stars its music apps set. PUT ``{"kind": "album"|"artist",
    "id", "on"}`` marks one or takes the mark away (``"catalogue": true`` for
    one the library has never heard of). it wishes for nothing"""
    from core.player import music_favorites
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        if request.method == "GET":
            return jsonify({"success": True, **music_favorites.listed(get_database(), pid)})
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        music_favorites.put(get_database(), pid, body.get("kind"), body.get("id"), bool(body.get("on", True)),
                            catalogue=bool(body.get("catalogue")))
        return jsonify({"success": True})
    except music_favorites.FavoriteError as e:
        return _bad(e)
    except LookupError:
        return jsonify({"success": False, "error": "That's not there any more."}), 404
    except Exception:  # noqa: BLE001
        return _failed("music favorites", "Couldn't load your favorites." if request.method == "GET"
                       else "Couldn't save that.")


@bp.route("/api/player/music/favorites/ids", methods=["GET"])
@device_playback
@requires("music.access")
def player_music_favorite_ids():
    """{album: [ids], artist: [ids]}: what a page's star buttons read"""
    from core.player import music_favorites
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        return jsonify({"success": True, **music_favorites.ids(get_database(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("music favorites", "Couldn't load your favorites.")


@bp.route("/api/player/music/favorites/catalogue/<int:catalogue_id>", methods=["GET"])
@device_playback
@requires("music.access")
def player_music_favorite_songs(catalogue_id):
    """a favorite album the library has never heard of, with its songs, so the
    page can ask for them"""
    from core.player import music_favorites
    try:
        album = music_favorites.catalogue_songs(get_database(), catalogue_id)
    except Exception:  # noqa: BLE001
        return _failed("favorite songs", "Couldn't load that album's songs.")
    if album is None:
        return jsonify({"success": False, "error": "That's not there any more."}), 404
    return jsonify({"success": True, "album": album})


@bp.route("/api/player/music/request-track", methods=["POST"])
@device_playback
@requires("music.access")
def request_music_track():
    """Put a missing album track onto this profile's wishlist (or pending music
    request queue when music.get == 'ask'). Uses the manager's own wishlist add."""
    from core.permissions import can, enforcing, map_refuses, refusal
    pid = _profile()
    if pid is None:
        return _signed_out()
    if map_refuses("music.get", "ask"):
        return refusal("music.get")
    body = request.get_json(silent=True) or {}
    title = str(body.get("title") or "").strip()
    artist_name = str(body.get("artist") or "").strip()
    album_name = str(body.get("album") or "").strip()
    if not title or not artist_name:
        return _bad("title and artist are required")
    album_id = body.get("album_id")
    artist_id = body.get("artist_id")
    track_number = body.get("track_number")
    disc_number = body.get("disc_number")
    duration_ms = body.get("duration_ms")
    year = body.get("year")
    image_url = body.get("image_url")
    raw_tid = body.get("track_id")
    # Stable synthetic ID when a missing album track has no external provider ID yet
    if raw_tid is not None and str(raw_tid).strip():
        track_key = str(raw_tid).strip()
    else:
        import hashlib
        slug = f"{artist_name.lower()}|{album_name.lower()}|{disc_number or 1}|{track_number or 0}|{title.lower()}"
        track_key = f"player:{hashlib.sha1(slug.encode('utf-8')).hexdigest()[:16]}"

    artist_obj = {"id": str(artist_id) if artist_id is not None else artist_name, "name": artist_name}
    album_obj = {
        "id": str(album_id) if album_id is not None else album_name,
        "name": album_name or title,
        "artists": [artist_obj],
        "release_date": str(year) if year else "",
        "images": [{"url": image_url}] if image_url else [],
    }
    track_obj = {
        "id": track_key,
        "name": title,
        "artists": [artist_obj],
        "track_number": track_number if isinstance(track_number, int) else None,
        "disc_number": disc_number if isinstance(disc_number, int) else None,
        "duration_ms": duration_ms if isinstance(duration_ms, int) else None,
    }
    from api.wishlist_routes import _build_wishlist_route_runtime
    from core.wishlist import routes as wishlist_routes
    try:
        payload, status = wishlist_routes.add_album_track_to_wishlist(
            _build_wishlist_route_runtime(),
            track=track_obj,
            artist=artist_obj,
            album=album_obj,
            source_type="album",
            source_context={"source_page": "player"},
        )
    except Exception:  # noqa: BLE001
        return _failed("request track", "Couldn't request that track right now.")
    can_download = (not enforcing()) or can(None, "music.get", "download")
    mode = "download" if can_download else "ask"
    if isinstance(payload, dict):
        payload = {**payload, "mode": mode}
    return jsonify(payload), status


# ── player settings (per profile) ────────────────────────────────────────

@bp.route("/api/player/settings", methods=["GET"])
@device_playback
@self_only
def get_player_settings():
    """this profile's player settings, each with what it does"""
    from core.player import settings, track_choice
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        from core.player import setup as player_setup
        from core.player import song_convert
        from core.settings import config_manager
        from core.social import access as social_access
        server = player_setup.get(player_db())
        return jsonify({"success": True, "settings": track_choice.settled(settings.get(player_db(), pid)),
                        # what the language settings offer, by name
                        "languages": track_choice.offered(),
                        # the smaller copies of a song a player can ask for (?kbps=)
                        "song_kbps": list(song_convert.SMALLER) if song_convert.available() else [],
                        "about": {k: v[2] for k, v in settings.SETTINGS.items()},
                        # friends and the catalog: the apps have the page only with metasync connected
                        "social": social_access.shown(get_database(), config_manager, pid),
                        # what the admin set for everyone: the name, the sidebar order a
                        # profile starts from, and the places nobody here gets
                        "server": {"name": server["server_name"],
                                   "sidebar_order": server["sidebar_order"],
                                   "sidebar_hidden": server["sidebar_hidden"]}})
    except Exception:  # noqa: BLE001
        return _failed("settings read", "Couldn't load your settings.")


@bp.route("/api/player/settings", methods=["PUT"])
@device_playback
@self_only
def put_player_settings():
    """{key: value, ...}: all saved or none. turning sharing off takes you
    off everyone's watching-now at once"""
    from core.player import presence, settings, track_choice
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        out = settings.put(player_db(), pid, request.get_json(silent=True))
    except settings.SettingsError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("settings save", "Couldn't save that setting.")
    # its screens are still kept (the admin's Server Activity sees every
    # stream); members stop seeing them at once
    presence.set_shared(pid, bool(out["share_activity"]))
    if out.get("commercials_enabled"):
        try:
            from core.player import commercials
            commercials.warm_async(out.get("commercials_era") or "mix")
        except Exception as e:  # noqa: BLE001
            logger.debug("commercials warm after a settings save failed: %s", e)
    return jsonify({"success": True, "settings": track_choice.settled(out)})


@bp.route("/api/player/eq-curves", methods=["GET"])
@device_playback
@self_only
def list_eq_curves():
    """this profile's own equalizer curves (#3059)"""
    from core.player import eq_curves
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        return jsonify({"success": True, "curves": eq_curves.curves(player_db(), pid)})
    except Exception:  # noqa: BLE001
        return _failed("equalizer curves read", "Couldn't load your equalizer curves.")


@bp.route("/api/player/eq-curves/<curve_id>", methods=["PUT", "DELETE"])
@device_playback
@self_only
def change_eq_curve(curve_id):
    """save one ({name, preampDb, filters}), or delete it"""
    from core.player import eq_curves
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        if request.method == "DELETE":
            return jsonify({"success": True, "deleted": eq_curves.delete(player_db(), pid, curve_id)})
        return jsonify({"success": True,
                        "curve": eq_curves.save(player_db(), pid, curve_id, request.get_json(silent=True))})
    except eq_curves.CurveError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("equalizer curve save", "Couldn't save that curve.")


@bp.route("/api/player/skins", methods=["GET"])
@device_playback
@self_only
def list_shared_skins():
    """looks for Now Playing that people here share, and who they're from"""
    from api.player_social import _who
    from core.player import skins
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        return jsonify({"success": True, "skins": [
            {"skin": s["skin"], "yours": s["profile_id"] == pid, "profile": _who(s["profile_id"])}
            for s in skins.shared(player_db())]})
    except Exception:  # noqa: BLE001
        return _failed("shared skins read", "Couldn't load the skins people share.")


@bp.route("/api/player/skins/<skin_id>", methods=["PUT", "DELETE"])
@device_playback
@self_only
def change_shared_skin(skin_id):
    """share one of yours (the skin itself), or stop sharing it"""
    from core.player import skins
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        if request.method == "DELETE":
            return jsonify({"success": True, "deleted": skins.unshare(player_db(), pid, skin_id)})
        return jsonify({"success": True,
                        "skin": skins.share(player_db(), pid, skin_id, request.get_json(silent=True))})
    except skins.SkinError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("skin share", "Couldn't share that skin.")


@bp.route("/api/player/headphones", methods=["GET"])
@device_playback
@self_only
def find_headphones():
    """?q=: headphones with an equalizer curve of their own, from autoeq.
    ?id=: that one's file, as text"""
    from core.player import headphones
    if _profile() is None:
        return _signed_out()
    try:
        if "id" not in request.args:
            return jsonify({"success": True, "headphones": headphones.search(request.args.get("q"))})
        got = headphones.curve(request.args["id"])
        if got is None:
            return jsonify({"success": False, "error": "Those headphones aren't in the list"}), 404
        return jsonify({"success": True, **got})
    except headphones.HeadphonesError as e:
        return jsonify({"success": False, "error": str(e)}), 502
    except Exception:  # noqa: BLE001
        return _failed("headphones search", "Couldn't search for headphones.")


@bp.route("/api/player/commercials/config", methods=["GET"])
@device_playback
@self_only
def get_commercials_config():
    """Return server-wide Live Guide commercial broadcast config + deterministic clip catalog."""
    from core.player import commercials
    pid = _profile()
    if pid is None:
        return _signed_out()
    cfg = commercials.get_server_config(player_db())
    clips = commercials.list_clips_sorted() if cfg["enabled"] else []
    if cfg["enabled"] and str(request.args.get("guide") or "") == "1":
        # the guide asks once a day: the weekly fresh set rides on it. the
        # day's breaks are frozen below, so a rotation shows from tomorrow
        try:
            commercials.maybe_rotate(cfg["era"])
        except Exception:  # noqa: BLE001 - a rotation never fails the guide
            logger.debug("commercials rotation check failed", exc_info=True)
        # the clips the day's breaks are scheduled from: frozen like the pool,
        # or each clip the cache fetched re-seeded everyone's day
        from core.player import guide_day
        clips = guide_day.frozen(player_db(), f"clips:{cfg['era']}:{cfg['mode']}", lambda: clips)
    return jsonify({
        "success": True,
        **cfg,
        "can_edit": _is_player_admin(),
        "clips": clips,
        "status": commercials.status(),
    })


@bp.route("/api/player/commercials/config", methods=["PUT"])
@device_playback
@self_only
def put_commercials_config():
    """Admin-only: update server-wide Live Guide commercial broadcast settings."""
    from core.player import commercials, settings
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({
            "success": False,
            "error": "admin_required",
            "message": "Only an admin can change server-wide commercial settings.",
        }), 403
    try:
        cfg = commercials.put_server_config(player_db(), request.get_json(silent=True))
    except settings.SettingsError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("commercials config save", "Couldn't save commercial settings.")
    clips = commercials.list_clips_sorted() if cfg["enabled"] else []
    return jsonify({
        "success": True,
        **cfg,
        "can_edit": True,
        "clips": clips,
        "status": commercials.status(),
    })


@bp.route("/api/player/commercials/status", methods=["GET"])
@device_playback
@self_only
def get_commercials_status():
    """Return retro commercial cache readiness and counts."""
    from core.player import commercials
    pid = _profile()
    if pid is None:
        return _signed_out()
    return jsonify({"success": True, **commercials.status()})


@bp.route("/api/player/commercials/warm", methods=["POST"])
@device_playback
@self_only
def warm_commercials():
    """Trigger non-blocking background fetch of retro commercials from Archive.org."""
    from core.player import commercials
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    era = str(body.get("era") or "mix").strip().lower()
    started = commercials.warm_async(era)
    return jsonify({"success": True, "started": started, **commercials.status()})


@bp.route("/api/player/commercials/break", methods=["GET"])
@device_playback
@self_only
def get_commercial_break():
    """Pick 1-3 retro commercials for a break between Live Guide programs."""
    from core.player import commercials, settings
    pid = _profile()
    if pid is None:
        return _signed_out()
    prefs = settings.get(player_db(), pid)
    era = str(request.args.get("era") or prefs.get("commercials_era") or "auto").strip().lower()
    mode = str(request.args.get("mode") or prefs.get("commercials_mode") or "short").strip().lower()
    channel_id = str(request.args.get("channel_id") or "")
    channel_name = str(request.args.get("channel_name") or "")
    try:
        max_sec = int(request.args.get("max_seconds") or 0) or None
    except ValueError:
        max_sec = None
    try:
        item_year = int(request.args.get("year") or 0) or None
    except ValueError:
        item_year = None
    clips = commercials.pick_break(
        era=era,
        channel_id=channel_id,
        channel_name=channel_name,
        mode=mode,
        max_seconds=max_sec,
        item_year=item_year,
    )
    return jsonify({"success": True, "clips": clips})


@bp.route("/api/player/commercials/schedule", methods=["POST"])
@device_playback
@self_only
def schedule_commercial_breaks():
    """Plan continuous commercial breaks between every show in a Live Guide queue (5-min cooldown)."""
    from core.player import commercials, settings
    pid = _profile()
    if pid is None:
        return _signed_out()
    prefs = settings.get(player_db(), pid)
    body = request.get_json(silent=True) or {}
    items = body.get("items") if isinstance(body.get("items"), list) else []
    era = str(body.get("era") or prefs.get("commercials_era") or "auto").strip().lower()
    mode = str(body.get("mode") or prefs.get("commercials_mode") or "cable").strip().lower()
    channel_id = str(body.get("channel_id") or "")
    channel_name = str(body.get("channel_name") or "")
    try:
        min_gap = max(60, int(body.get("min_gap_seconds") or 300))
    except (TypeError, ValueError):
        min_gap = 300
    breaks = commercials.pick_breaks_for_queue(
        items=items[:20],
        era=era,
        channel_id=channel_id,
        channel_name=channel_name,
        mode=mode,
        min_gap_seconds=min_gap,
    )
    return jsonify({"success": True, "breaks": breaks})


@bp.route("/api/player/commercials/cache", methods=["DELETE"])
@device_playback
@self_only
def clear_commercials_cache():
    """Admin-only: clear the auto-cached Archive.org retro commercials from disk."""
    from core.player import commercials
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "admin_required", "message": "Only an admin can clear the commercial cache."}), 403
    return jsonify({"success": True, **commercials.clear_cache()})


# ── watching now (who plays what, live) ─────────────────────────────────

def _shares(profile_id: int) -> bool:
    from core.player import settings
    try:
        return bool(settings.get(player_db(), profile_id)["share_activity"])
    except Exception:  # noqa: BLE001 - can't tell: don't show it
        return False


def _viewer_may_see(s) -> bool:
    """the viewer may see this kind of media, and this film or show under
    its rating cap"""
    from core.permissions import map_refuses
    from core.player.presence import KIND_PERMISSIONS
    perms = KIND_PERMISSIONS.get(s.item_type, ())
    if not perms or all(map_refuses(p) for p in perms):
        return False
    if s.item_type not in ("movie", "episode"):
        return True
    try:
        from api.video import get_video_db
        from api.video.kids import library_title_allowed, video_cap
        cap = video_cap()
        if cap is None:
            return True
        if s.item_type == "movie":
            return library_title_allowed(get_video_db(), "movie", int(s.item_id), cap)
        # the episode's real show, never the parent_id the client sent
        return _may_see_title("episode", str(s.item_id))
    except Exception:  # noqa: BLE001 - can't tell: don't show it
        return False


_who: dict = {"at": 0.0, "map": {}}


def _profiles_by_id() -> dict:
    """names and colours, kept a minute"""
    if time.time() - _who["at"] > 60:
        try:
            rows = get_database().get_all_profiles() or []
        except Exception:  # noqa: BLE001
            rows = []
        _who["map"] = {int(r["id"]): {"name": r.get("name") or "Someone",
                                      "avatar_color": r.get("avatar_color"),
                                      "avatar_url": r.get("avatar_url")} for r in rows if r.get("id")}
        _who["at"] = time.time()
    return _who["map"]


_PLATFORM_APPS = {"roku": "SoulSync for Roku", "ios": "SoulSync for iOS", "tvos": "SoulSync for Apple TV"}


def app_product(app, platform, name=None) -> str:
    """a paired device's player as Server Activity names it: the app a
    token was minted for ("player") said nothing, and cut the line short"""
    app = str(app or "").strip()
    plat = str(platform or "").strip().lower()
    if app and app.lower() not in ("player", "app", "soulsync"):
        return app
    if plat == "android":
        return "SoulSync for Android TV" if " tv" in f" {str(name or '').lower()}" else "SoulSync for Android"
    return _PLATFORM_APPS.get(plat, "SoulSync")


def _beat_client() -> dict:
    """what the screen is, from the request: a paired device's own name and
    platform, else the browser and system its user agent names"""
    from flask import g
    dev = getattr(g, "device", None) if getattr(g, "device_auth", False) else None
    if isinstance(dev, dict) and dev:
        return {k: v for k, v in (("product", app_product(dev.get("app"), dev.get("platform"), dev.get("name"))),
                                  ("name", dev.get("name")), ("platform", dev.get("platform"))) if v}
    from core.security.devices import device_label
    label = device_label(request.headers.get("User-Agent", ""))
    browser, _, system = label.partition(" on ")
    return {k: v for k, v in (("product", "SoulSync player"), ("device", browser),
                              ("platform", system)) if v}


def _tell_scrobble_accounts(pid: int, screen) -> None:
    """last.fm and listenbrainz show what the player, the apps and the tvs
    play too, not only the sidebar player. songs of the library: one that
    was found online may be a clip"""
    if not str(screen.item_id).isdigit():
        return
    try:
        from core.settings import config_manager
        from core.playback.record_play import now_playing
        now_playing(get_database(), config_manager, pid, {
            "title": screen.meta.get("title") or "", "artist": screen.meta.get("subtitle") or "",
            "album": screen.meta.get("parent_title") or "", "duration_seconds": screen.duration or 0},
            context=screen.context, beats=True)
    except Exception:  # noqa: BLE001 - a scrobble account being down isn't the player's problem
        logger.debug("now playing send failed", exc_info=True)


@bp.route("/api/player/presence", methods=["POST"])
@device_playback
@self_only
def presence_beat():
    """a screen plays something: {session, item_type, item_id, position,
    duration, playing, live, channel?, meta?, stream?, client?}, every few
    seconds. every beat is kept, marked with whether the profile shares
    (members only ever see profiles that share; the admin's Server Activity
    sees all). the answer carries the admin's orders for this screen:
    {stop: {message}} or {message: {header, text}}. a browser that can be
    driven from another adds remote: {key, volume, muted}, and is answered
    remote: {orders, watched, known} (core/player/browsers.py)"""
    from core.player import browsers, presence
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True)
    shared = _shares(pid)
    try:
        dev = getattr(g, "device", None) or {}
        screen = presence.beat(pid, body, shared=shared, ip=request.remote_addr, client=_beat_client(),
                               device_id=dev.get("id"))
    except presence.PresenceError as e:
        return _bad(e)
    if presence.newly_heard(screen):
        _tell_scrobble_accounts(pid, screen)
    from core.plugins import players as plugin_players
    plugin_players.beat(get_database(), screen)
    if screen is not None:
        # metasync social now playing: strictly gated in core/social, and
        # it sends nothing at all for a profile that hasn't opted in
        from core.social import presence as social_presence
        social_presence.on_beat(pid, screen)
    driven = browsers.beat(pid, body) if screen is not None and screen.device_id is None else None
    return jsonify({"success": True, "shared": shared, **({"remote": driven} if driven else {}),
                    **presence.orders(pid, str((body or {}).get("session") or ""))})


@bp.route("/api/player/presence", methods=["DELETE"])
@device_playback
@self_only
def presence_stop():
    from core.player import browsers, presence
    pid = _profile()
    if pid is None:
        return _signed_out()
    presence.stop(pid, request.args.get("session") or "")
    browsers.gone(pid, request.args.get("session") or "")
    from core.plugins import players as plugin_players
    plugin_players.stopped(get_database(), pid, request.args.get("session") or "")
    from core.social import presence as social_presence
    social_presence.on_stop(pid)
    return jsonify({"success": True})


@bp.route("/api/player/presence", methods=["GET"])
@device_playback
@self_only
def presence_list():
    """what's playing on this server right now: this profile's own screens
    (marked you) and others' (profiles that share, things this one may see)"""
    from core.player import presence
    pid = _profile()
    if pid is None:
        return _signed_out()
    rows = presence.visible_to(pid, presence.everyone(), shares=_shares, may_see=_viewer_may_see)
    rows = _link_youtube(rows)
    who = _profiles_by_id()
    for r in rows:
        r["profile"] = who.get(r["profile_id"], {"name": "Someone"})
    return jsonify({"success": True, "sessions": rows, "sharing": _shares(pid)})


@bp.route("/api/player/presence/together", methods=["GET"])
@device_playback
@self_only
def presence_together():
    """titles you and others (that share) have both started lately: your
    place and theirs. a show is one title, whichever episode you're each on"""
    from core.player import presence
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        rows = presence.together(player_db(), pid, shares=_shares, may_see=_viewer_may_see)
    except Exception:  # noqa: BLE001
        return _failed("together", "Couldn't work that out.")
    who = _profiles_by_id()
    for r in rows:
        for o in r["others"]:
            o["profile"] = who.get(o["profile_id"], {"name": "Someone"})
    return jsonify({"success": True, "titles": rows})


# ── notes: comments on a title, marks on a moment ───────────────────────

# a show or season of either side; the title's own check (library_title_allowed)
# holds an anime show to anime.access and the rest to tv.access
NOTE_PERMISSIONS = {"show": ("tv.access", "anime.access"), "season": ("tv.access", "anime.access"),
                    "album": ("music.access",)}


def _explicit_hidden(item_type: str, item_id: str) -> bool:
    """an explicit album or song, for a profile that hides explicit music"""
    if item_type not in ("album", "track"):
        return False
    try:
        from api.content_guard import _hide_explicit
        if not _hide_explicit():
            return False
        table = "lib2_albums" if item_type == "album" else "lib2_tracks"
        with get_database()._get_connection() as conn:
            row = conn.execute(f"SELECT explicit FROM {table} WHERE id = ?", (int(item_id),)).fetchone()  # noqa: S608
        return bool(row and row[0])
    except Exception:  # noqa: BLE001 - can't tell: hide it
        return True


def _may_see_title(item_type: str, item_id: str) -> bool:
    """the viewer may see this title: its media access, its rating cap for
    films and shows (an episode or a season answers for its show), and
    explicit music for a profile that hides it"""
    from core.permissions import map_refuses
    from core.player.presence import KIND_PERMISSIONS
    perms = NOTE_PERMISSIONS.get(item_type) or KIND_PERMISSIONS.get(item_type, ())
    if not perms or all(map_refuses(p) for p in perms):
        return False
    if item_type not in ("movie", "show", "episode", "season"):
        return not _explicit_hidden(item_type, item_id)
    try:
        from api.video import get_video_db
        from api.video.kids import library_title_allowed, video_cap
        cap = video_cap()
        if cap is None:
            return True
        db = get_video_db()
        if item_type in ("episode", "season"):
            table = "episodes" if item_type == "episode" else "seasons"
            with db._get_connection() as conn:
                row = conn.execute(f"SELECT show_id FROM {table} WHERE id = ?", (int(item_id),)).fetchone()  # noqa: S608
            if not row:
                return False
            return library_title_allowed(db, "show", int(row[0]), cap)
        return library_title_allowed(db, item_type, int(item_id), cap)
    except Exception:  # noqa: BLE001 - can't tell: no
        return False


def _with_people(notes):
    who = _profiles_by_id()
    for n in notes:
        n["profile"] = who.get(n["profile_id"], {"name": "Someone"})
    return notes


@bp.route("/api/player/notes/<item_type>/<path:item_id>", methods=["GET"])
@device_playback
@self_only
def list_notes(item_type, item_id):
    """a title's comments (newest first) and marks (in time order): yours,
    and what others shared"""
    from core.player import notes
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _may_see_title(item_type, item_id):
        return jsonify({"success": False, "error": "not_found", "message": "Nothing here."}), 404
    try:
        from core.player import social
        got = notes.list_for(player_db(), pid, item_type, item_id)
        return jsonify({"success": True, "notes": _with_people(social.with_reactions(player_db(), pid, got))})
    except notes.NoteError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("notes read", "Couldn't load the notes.")


@bp.route("/api/player/notes/<item_type>/<path:item_id>", methods=["POST"])
@device_playback
@self_only
def add_note(item_type, item_id):
    """{body} a comment; {at, body?, shared?} a mark"""
    from core.player import notes
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _may_see_title(item_type, item_id):
        return jsonify({"success": False, "error": "not_found", "message": "Nothing here."}), 404
    body = request.get_json(silent=True) or {}
    try:
        note = notes.add(player_db(), pid, item_type, item_id, body.get("body"), body.get("at"),
                         body.get("shared"), parent_id=body.get("parent_id"))
    except notes.NoteError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("note save", "Couldn't save that.")
    if note.get("parent_id") is not None:
        try:
            from api.player_social import notify_reply
            with player_db()._get_connection() as conn:
                parent = notes._get(conn, note["parent_id"])
            if parent:
                notify_reply(parent, note, pid)
        except Exception:  # noqa: BLE001 - the reply stands without its notification
            logger.exception("notes: couldn't tell the comment's author about a reply")
    note.update({"reactions": {}, "my_reactions": []})
    return jsonify({"success": True, "note": _with_people([note])[0]})


@bp.route("/api/player/note/<int:note_id>", methods=["PATCH"])
@device_playback
@self_only
def edit_note(note_id):
    from core.player import notes
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        note = notes.edit(player_db(), pid, note_id, body.get("body"), body.get("shared"))
    except notes.NoteError as e:
        return _bad(e)
    if note is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such note of yours."}), 404
    return jsonify({"success": True, "note": _with_people([note])[0]})


@bp.route("/api/player/note/<int:note_id>", methods=["DELETE"])
@device_playback
@self_only
def delete_note(note_id):
    """your own note; an admin can take down anyone's shared one"""
    from flask import g

    from core.player import notes
    pid = _profile()
    if pid is None:
        return _signed_out()
    ok = notes.remove(player_db(), pid, note_id, moderator=bool(getattr(g, "is_admin", False)))
    if not ok:
        return jsonify({"success": False, "error": "not_found", "message": "No such note of yours."}), 404
    return jsonify({"success": True})


# ── notifications: what's new for this profile ─────────────────────────

def _int_arg(name, default, lo, hi):
    raw = request.args.get(name)
    if raw in (None, ""):
        return default
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number") from None
    return max(lo, min(hi, n))


@bp.route("/api/player/notifications", methods=["GET"])
@device_playback
@self_only
def list_notifications():
    """?since=<id>&limit=: this profile's notifications, newest first, with
    the unread count and the newest id (a device keeps it for next time)"""
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        since = _int_arg("since", 0, 0, 2**62)
        limit = _int_arg("limit", 50, 1, notifications.MAX_LIMIT)
    except ValueError as e:
        return _bad(e)
    try:
        out = notifications.list_for(player_db(), pid, since=since, limit=limit)
    except Exception:  # noqa: BLE001
        return _failed("notifications read", "Couldn't load your notifications.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/notifications/read", methods=["POST"])
@device_playback
@self_only
def read_notifications():
    """{ids: [...]} or {all: true}"""
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    ids = body.get("ids")
    if body.get("all") is not True and not isinstance(ids, list):
        return _bad("send ids or all")
    try:
        n = notifications.mark_read(player_db(), pid, ids, all_=body.get("all") is True)
    except Exception:  # noqa: BLE001
        return _failed("notifications read mark", "Couldn't mark those read.")
    return jsonify({"success": True, "marked": n})


@bp.route("/api/player/notifications/<int:notification_id>", methods=["DELETE"])
@device_playback
@self_only
def delete_notification(notification_id):
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not notifications.remove(player_db(), pid, notification_id):
        return jsonify({"success": False, "error": "not_found", "message": "No such notification of yours."}), 404
    return jsonify({"success": True})


@bp.route("/api/player/notifications/prefs", methods=["GET"])
@device_playback
@self_only
def get_notification_prefs():
    """{prefs, kinds: [{id, label, help, default, locked?, device?}]}"""
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        prefs = notifications.get_prefs(player_db(), pid)
    except Exception:  # noqa: BLE001
        return _failed("notification prefs read", "Couldn't load your notification settings.")
    return jsonify({"success": True, "prefs": prefs, "kinds": notifications.kinds_catalogue()})


@bp.route("/api/player/notifications/prefs", methods=["PUT"])
@device_playback
@self_only
def put_notification_prefs():
    """any of the prefs keys; kinds merges ({new_episode: false} leaves the rest)"""
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        prefs = notifications.put_prefs(player_db(), pid, request.get_json(silent=True))
    except notifications.PrefsError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("notification prefs save", "Couldn't save that setting.")
    return jsonify({"success": True, "prefs": prefs, "kinds": notifications.kinds_catalogue()})


_test_sent: dict = {}


@bp.route("/api/player/notifications/test", methods=["POST"])
@device_playback
@self_only
def test_notification():
    """a test notification to the caller, now (quiet hours and the digest
    don't hold it). once every few seconds per profile"""
    from core.player import notifications
    pid = _profile()
    if pid is None:
        return _signed_out()
    now = time.time()
    if now - _test_sent.get(pid, 0.0) < 5:
        return jsonify({"success": False, "error": "too_soon", "message": "One test at a time."}), 429
    _test_sent[pid] = now
    try:
        notifications.deliver(player_db(), pid, "test", "Notifications are working",
                              "This is what a SoulSync notification looks like.", link="/player/settings?section=notifications")
    except Exception:  # noqa: BLE001
        return _failed("notification test", "Couldn't send a test.")
    return jsonify({"success": True, **notifications.list_for(player_db(), pid, limit=1)})


# ── the guide: channels people make, and each profile's lineup ──────────

def _is_admin() -> bool:
    from flask import g
    return bool(getattr(g, "is_admin", False))


def _is_player_admin() -> bool:
    """True for browser admins AND paired mobile devices signed into an admin profile.

    every admin check in the player uses this one: a phone on an admin
    profile runs the same player as that admin's browser (Users & Downloads,
    server guide channels, party overrides), as the mobile app's README says."""
    from flask import g
    return bool(getattr(g, "is_admin", False) or getattr(g, "perms_source", None) == "admin")


@bp.route("/api/player/guide/channels", methods=["GET"])
@device_playback
@self_only
def guide_channels():
    """the server's channels and this profile's own; can_edit_server: an admin"""
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        out = lineup.list_channels(player_db(), pid)
    except Exception:  # noqa: BLE001
        return _failed("channels read", "Couldn't load the channels.")
    return jsonify({"success": True, **out, "can_edit_server": _is_player_admin()})


def _guide_stale(pid) -> None:
    """a channel or the lineup changed: the server-built guide re-reads it on
    the next ask (pid None: every profile's, for a channel on everyone's)"""
    try:
        from core.player.guide import service
        service.stale(None if pid is None else str(pid))
    except Exception:  # noqa: BLE001 - the five-minute re-read still catches it
        logger.debug("guide: marking stale failed", exc_info=True)


@bp.route("/api/player/guide/channels", methods=["POST"])
@device_playback
@self_only
def add_guide_channel():
    """{scope: mine|server, spec}: a server channel is an admin's to make"""
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    server = body.get("scope") == "server"
    if server and not _is_player_admin():
        return jsonify({"success": False, "error": "not_allowed",
                        "message": "Only an admin makes channels for everyone."}), 403
    try:
        ch = lineup.add_channel(player_db(), None if server else pid, body.get("spec"))
    except lineup.LineupError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("channel save", "Couldn't make that channel.")
    _guide_stale(None if server else pid)
    return jsonify({"success": True, "channel": ch})


@bp.route("/api/player/guide/channels/preview", methods=["POST"])
@device_playback
@self_only
def preview_guide_channel():
    """{spec, channel_id?}: what a channel being made or changed would air,
    counted and its next hours scheduled as the guide will (rows as
    /guide/schedule's). nothing is saved"""
    from core.player import lineup
    from core.player.guide import service
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        spec = lineup.clean_spec(body.get("spec"))
    except lineup.LineupError as e:
        return _bad(e)
    channel_id = body.get("channel_id")
    if channel_id is not None and (not isinstance(channel_id, str) or len(channel_id) > 80):
        channel_id = None
    try:
        out = service.preview(str(pid), _guide_fetch(), spec, channel_id=channel_id)
    except Exception:  # noqa: BLE001
        return _failed("channel preview", "Couldn't work out what that channel would air.")
    return jsonify(out)


@bp.route("/api/player/guide/channels/<channel_id>", methods=["PUT"])
@device_playback
@self_only
def edit_guide_channel(channel_id):
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        ch = lineup.edit_channel(player_db(), pid, channel_id, (request.get_json(silent=True) or {}).get("spec"),
                                 admin=_is_player_admin())
    except lineup.LineupError as e:
        return _bad(e)
    if ch is None:
        return jsonify({"success": False, "error": "not_found", "message": "No such channel of yours."}), 404
    _guide_stale(None)
    return jsonify({"success": True, "channel": ch})


@bp.route("/api/player/guide/channels/<channel_id>", methods=["DELETE"])
@device_playback
@self_only
def remove_guide_channel(channel_id):
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not lineup.remove_channel(player_db(), pid, channel_id, admin=_is_player_admin()):
        return jsonify({"success": False, "error": "not_found", "message": "No such channel of yours."}), 404
    _guide_stale(None)
    return jsonify({"success": True})


@bp.route("/api/player/guide/lineup", methods=["GET"])
@device_playback
@self_only
def get_guide_lineup():
    """this profile's order, hidden channels and names"""
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    return jsonify({"success": True, "entries": lineup.get_lineup(player_db(), pid)})


def _guide_fetch():
    """the guide's inputs, read through their own routes in-process with this
    caller's own credentials (its session or device token, its address), so
    permissions, kids caps and the day's frozen pool apply exactly as they do
    when the app asks itself"""
    from flask import current_app
    skip = {"host", "content-length", "content-type", "accept-encoding", "if-none-match",
            "if-modified-since", "connection"}
    headers = {k: v for k, v in request.headers.items() if k.lower() not in skip}
    environ = {"REMOTE_ADDR": request.remote_addr or "127.0.0.1"}
    app = current_app._get_current_object()

    def fetch(path):
        from core.request_watchdog import in_process_client
        try:
            # use_cookies=False: a client with its own (empty) cookie jar
            # drops the caller's Cookie header, and every read went out
            # signed out (a browser session's guide came back empty).
            # buffered: the answer is read whole and its response closed
            if path.startswith(("/api/player/playlists/", "/api/video/detail/show/")):
                path += "?view=guide"
            resp = in_process_client(app, use_cookies=False).get(
                path, headers=headers, environ_base=environ, buffered=True)
        except Exception:  # noqa: BLE001 - a missing input is left out, as the page does
            logger.debug("guide input %s unreadable", path, exc_info=True)
            return None
        try:
            if path == "/api/player/music-channels" and resp.status_code == 503:
                return {"busy": True}
            if resp.status_code != 200:
                return None
            from core.player.guide.service import WireInput
            data = resp.get_json(silent=True)
            return WireInput(data, resp.get_data()) if isinstance(data, dict) else data
        except Exception:  # noqa: BLE001
            return None
        finally:
            resp.close()
    return fetch


@bp.route("/api/player/guide/schedule", methods=["GET"])
@device_playback
@self_only
def guide_schedule():
    """the guide scheduled on the server for the TV and phone apps
    (core/player/guide): this profile's numbered channels and every program
    in [from, to) (epoch ms; the half hour before now and four hours on by
    default, at most a day). ?offset= & limit= page the channels, ?ids= picks
    some. while the first schedule of the day is still being made the answer
    is 202 {building: true}: ask again shortly"""
    from core.player.guide import service
    pid = _profile()
    if pid is None:
        return _signed_out()
    now = time.time() * 1000
    try:
        frm = int(request.args.get("from") or ((now - 1_800_000) // 1_800_000) * 1_800_000)
        to = int(request.args.get("to") or frm + 4 * 3_600_000)
        offset = max(0, int(request.args.get("offset") or 0))
        limit = int(request.args.get("limit") or 0) or None
    except ValueError:
        return jsonify({"success": False, "error": "bad_request", "message": "from, to, offset and limit are numbers"}), 400
    to = min(max(to, frm + 60_000), frm + 24 * 3_600_000)
    only = {x for x in (request.args.get("ids") or "").split(",") if x} or None
    # under the apps' own 10 s request deadline: a longer first build answers
    # 202 and they ask again
    built = service.guide_for(str(pid), _guide_fetch(), refresh=request.args.get("refresh") == "1", wait=8.0)
    if built is None:
        why = service.failed(str(pid))
        if why:
            # the apps schedule the guide themselves on anything but 200 / 202.
            # 500, not 503: a 503 is the request watchdog's "busy, ask again"
            return jsonify({"success": False, "error": why}), 500
        return jsonify({"success": True, "building": True, "retry_after": 2}), 202
    return jsonify(service.window(built, frm, to, offset=offset, limit=limit, only=only))


@bp.route("/api/player/guide/favorites/now", methods=["GET"])
@device_playback
@self_only
def guide_favorites_now():
    """home's Favorite channels row, for every player: this profile's
    favorite channels in its order, each as /guide/schedule draws a channel
    (programs from now to ?hours= on, 3 by default, at most 12) plus ``now``,
    the index of the program airing now (-1 when none). one read of the
    favorites and one window of the cached guide, over the favorites only.
    no favorites, or the video side off for the server: no channels, and
    the guide isn't built to say so. 202 {building: true} while the day's
    first guide is still being made, as /guide/schedule answers"""
    from core.player import favorites
    from core.player.guide import service
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        hours = min(12.0, max(0.5, float(request.args.get("hours") or 3)))
    except ValueError:
        return jsonify({"success": False, "error": "bad_request", "message": "hours is a number"}), 400
    try:
        favs = [] if "video" in _off_sides() else favorites.get(player_db(), pid)
    except Exception:  # noqa: BLE001
        return _failed("favorites read")
    now = time.time() * 1000
    if not favs:
        return jsonify({"success": True, "version": 1, "now": int(now), "total": 0, "channels": []})
    built = service.guide_for(str(pid), _guide_fetch(), wait=8.0)
    if built is None:
        why = service.failed(str(pid))
        if why:
            return jsonify({"success": False, "error": why}), 500
        return jsonify({"success": True, "building": True, "retry_after": 2, "channels": []}), 202
    return jsonify(service.favorites_now(built, favs, now, hours * 3_600_000))


@bp.route("/api/player/guide/lineup", methods=["PUT"])
@device_playback
@self_only
def put_guide_lineup():
    """{entries: [{channel_id, hidden?, name?}]} in order: the whole lineup"""
    from core.player import lineup
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        entries = lineup.put_lineup(player_db(), pid, (request.get_json(silent=True) or {}).get("entries"))
    except lineup.LineupError as e:
        return _bad(e)
    _guide_stale(pid)
    return jsonify({"success": True, "entries": entries})


# ── the guide's extras: watched, people, reminders ───────────────────────

@bp.route("/api/player/guide/watched", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def guide_watched():
    """what this profile has seen, so channels air the unseen first"""
    from api.video import get_video_db
    from core.player import guide_data
    from core.video.watch_scope import current_watcher
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        out = guide_data.watched_ids(get_video_db(), current_watcher().rows, player_db(), pid)
    except Exception:  # noqa: BLE001
        return _failed("watched read", "Couldn't read what you've watched.")
    return jsonify({"success": True, **out})


@bp.route("/api/player/guide/people", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def guide_people():
    """?q=: people in the library by name, for a channel of their work"""
    from api.video import get_video_db
    from core.player import guide_data
    try:
        return jsonify({"success": True, "people": guide_data.find_people(get_video_db(), request.args.get("q", ""))})
    except Exception:  # noqa: BLE001
        return _failed("people search", "Couldn't search people.")


@bp.route("/api/player/guide/people/<int:person_id>", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def guide_person(person_id):
    """a person's owned films and their shows"""
    from api.video import get_video_db
    from core.player import guide_data
    try:
        return jsonify({"success": True, **guide_data.person_titles(get_video_db(), person_id)})
    except guide_data.GuideDataError:
        return jsonify({"success": False, "error": "not_found", "message": "No such person."}), 404


@bp.route("/api/player/guide/reminders", methods=["GET"])
@device_playback
@self_only
def guide_reminders():
    from core.player import guide_data
    pid = _profile()
    if pid is None:
        return _signed_out()
    return jsonify({"success": True, "reminders": guide_data.list_reminders(player_db(), pid)})


@bp.route("/api/player/guide/reminders", methods=["POST"])
@device_playback
@self_only
def add_guide_reminder():
    """{channel_id, starts_at (seconds), program_key, title, subtitle?, channel_name?}"""
    from core.player import guide_data
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        r = guide_data.add_reminder(player_db(), pid, request.get_json(silent=True))
    except guide_data.GuideDataError as e:
        return _bad(e)
    return jsonify({"success": True, "reminder": r})


@bp.route("/api/player/guide/reminders", methods=["DELETE"])
@device_playback
@self_only
def remove_guide_reminder():
    from core.player import guide_data
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        starts = float(request.args.get("starts_at", ""))
    except ValueError:
        return _bad("starts_at must be a number")
    guide_data.remove_reminder(player_db(), pid, request.args.get("channel_id", ""), starts)
    return jsonify({"success": True})


# ── watch parties (watch together + theater waiting rooms) ──────────────

def _hydrate_party_profiles(party: dict, who: dict) -> dict:
    if party.get("music"):
        from core.player import party_links
        party["members"] = party_links.still_here(party)
        who = party_links.with_guests(get_database(), who, party)
        if party["is_host"] and party["status"] != "ended":
            from core.permissions import can, context_from_g
            # someone without an account can be let in by link: no (not allowed
            # to share), off, or on (there is a link)
            party["guest_link"] = "no" if not can(context_from_g(), "share.links") else \
                "on" if party_links.link_for(get_database(), party["host_profile_id"], party["id"]) else "off"
    party["host_profile"] = who.get(party["host_profile_id"], {"name": "Host"})
    for m in party.get("members", []):
        m["profile"] = who.get(m["profile_id"], {"name": "Someone"})
    for msg in party.get("messages", []):
        msg["profile"] = who.get(msg["profile_id"], {"name": "Someone"})
    pee = party.get("pee_break")
    if isinstance(pee, dict) and pee.get("profile_id") is not None:
        pee["profile"] = who.get(int(pee["profile_id"]), {"name": "Someone"})
    if party.get("music"):
        from api.player_listening import for_viewer
        return for_viewer(party, who)
    return party


def _pick_default_lobby_track() -> dict | None:
    """Pick a random owned track from the music library for the theater waiting room."""
    try:
        from core.library2.sql_util import owned_sql
        from database.music_database import get_database
        db = get_database()
        with db._get_connection() as conn:
            # a random point in the id range, then the first owned track from
            # there (wrapping): ORDER BY RANDOM() read every owned track
            import random
            top = conn.execute("SELECT MAX(id) FROM lib2_tracks").fetchone()
            if not top or not top[0]:
                return None
            pivot = random.randint(1, int(top[0]))  # noqa: S311 - not security
            pick = (
                "SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name, '') AS artist, "
                "t.album_id, t.duration FROM lib2_tracks t "
                "JOIN lib2_albums al ON al.id = t.album_id "
                "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                f"WHERE {owned_sql('track', 't')} AND t.id {{}} ? ORDER BY t.id {{}} LIMIT 1"
            )
            row = (conn.execute(pick.format(">=", "ASC"), (pivot,)).fetchone()
                   or conn.execute(pick.format("<", "DESC"), (pivot,)).fetchone())
            if not row:
                return None
            tid, title, artist, album_id, duration = row
            dur_ms = int(duration) if duration else 210000
            return {
                "track_id": str(tid),
                "title": title or "Lobby Music",
                "artist": artist or "",
                "album_id": int(album_id) if album_id is not None else None,
                "artwork": f"/api/library/v2/artwork/album/{album_id}?size=thumb" if album_id is not None else None,
                "duration_ms": dur_ms,
            }
    except Exception:  # noqa: BLE001
        return None


def _party_may_see(item_type: str, item_id: str) -> bool:
    from types import SimpleNamespace
    return _viewer_may_see(SimpleNamespace(item_type=item_type, item_id=item_id))


@bp.route("/api/player/parties", methods=["GET"])
@device_playback
@self_only
def list_watch_parties():
    """Active and scheduled watch parties visible to this profile. ``music=1``:
    with the listening parties (an app that doesn't know them doesn't get them)."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        rows = parties.list_parties(player_db(), pid, may_see=_party_may_see,
                                    music=request.args.get("music") == "1")
    except Exception:  # noqa: BLE001
        return _failed("parties list", "Couldn't load watch parties.")
    who = _profiles_by_id()
    return jsonify({"success": True, "parties": [_hydrate_party_profiles(r, who) for r in rows]})


@bp.route("/api/player/parties", methods=["POST"])
@device_playback
@self_only
def create_watch_party():
    """Create a watch party (instant theater lobby or scheduled premiere), or
    with ``item_type`` "track" a listening party (api/player_listening.py)."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    if body.get("item_type") == "track":
        from api.player_listening import start_listening
        return start_listening(pid, body)
    default_lobby = None if body.get("lobby_music") is False else _pick_default_lobby_track()
    try:
        party = parties.create_party(player_db(), pid, body, default_lobby_track=default_lobby)
    except parties.PartyError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("party create", "Couldn't create watch party.")
    who = _profiles_by_id()
    _tell_party_guests(party, pid, body.get("invite"), who)
    return jsonify({"success": True, "party": _hydrate_party_profiles(party, who)}), 201


def _tell_party_guests(party, host_id, invite, who):
    """a party's invitations, off the request: the profiles named in
    ``invite``, or for a scheduled party with no list, everyone who may
    see what it plays"""
    named = []
    if isinstance(invite, list):
        for x in invite[:50]:
            if not isinstance(x, bool) and isinstance(x, (int, str)) and str(x).isdigit():
                named.append(int(x))
    if not named and party.get("status") != "scheduled":
        return
    host_name = (who.get(int(host_id)) or {}).get("name") or "Someone"

    def _send():
        from core.player import notifications, notify_gen
        try:
            profiles = [p for p in notify_gen._real_profiles() if p["id"] != int(host_id)]
            if named:
                profiles = [p for p in profiles if p["id"] in named]
            kind, item = str(party.get("item_type") or ""), party.get("item_id")
            if kind == "episode":
                from api.video import get_video_db
                conn = get_video_db()._get_connection()
                try:
                    row = conn.execute("SELECT show_id FROM episodes WHERE id = ?", (int(item),)).fetchone()
                finally:
                    conn.close()
                kind, item = "show", (row[0] if row else None)
            if kind in ("movie", "show"):
                profiles = [p for p in profiles if item is not None
                            and int(item) in notify_gen._real_allow(p, kind, [int(item)])]
            elif kind == "track":
                profiles = [p for p in profiles if notify_gen._perm(p, "music.access")]
            elif not named:
                return
            notifications.party_invites(player_db(), party, host_name, [p["id"] for p in profiles])
        except Exception:  # noqa: BLE001 - an invite is never worth the party
            logger.debug("party invites failed", exc_info=True)

    threading.Thread(target=_send, daemon=True, name="party-invites").start()


@bp.route("/api/player/parties/<party_id>", methods=["GET"])
@device_playback
@self_only
def get_watch_party(party_id):
    """Live room state: members, ready flags, synced position, lobby music, chat.
    a listening party's queue comes along unless ``rev`` names the one they have."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    party = parties.get_party(player_db(), party_id, pid, may_see=_party_may_see,
                              music_rev=request.args.get("rev", type=int))
    if not party:
        return jsonify({"success": False, "error": "not_found", "message": "Watch party not found."}), 404
    who = _profiles_by_id()
    return jsonify({"success": True, "party": _hydrate_party_profiles(party, who)})


@bp.route("/api/player/parties/<party_id>/events", methods=["GET"])
@device_playback
@self_only
def watch_party_events(party_id):
    """one open request that says when the room changed (core/player/party_bell.py).
    what changed is the room itself, asked for as ever"""
    from core.player import parties, party_bell
    pid = _profile()
    if pid is None:
        return _signed_out()
    party = parties.get_party(player_db(), party_id, pid, may_see=_party_may_see)
    if not party or party.get("status") == "ended" or not (party.get("is_host") or party.get("is_member")):
        return jsonify({"success": False, "error": "not_found", "message": "Watch party not found."}), 404
    return party_bell.answer(party_id)


@bp.route("/api/player/parties/<party_id>/join", methods=["POST"])
@device_playback
@self_only
def join_watch_party(party_id):
    """Join a watch party, RSVP to a scheduled one, or toggle Ready."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    ready = body.get("ready") if isinstance(body.get("ready"), bool) else None
    rsvp = bool(body.get("rsvp", False))
    try:
        party = parties.join_party(player_db(), party_id, pid, ready=ready, rsvp=rsvp,
                                   may_see=_party_may_see)
    except parties.PartyError as e:
        return _bad(e)
    who = _profiles_by_id()
    return jsonify({"success": True, "party": _hydrate_party_profiles(party, who)})


@bp.route("/api/player/parties/<party_id>/invite", methods=["POST"])
@device_playback
@self_only
def invite_to_watch_party(party_id):
    """tell more people about a party that's going: ``invite`` is their profile
    ids. anyone in it may ask someone along; who's there already isn't told again."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    party = parties.get_party(player_db(), party_id, pid, may_see=_party_may_see)
    if not party or party.get("status") == "ended":
        return jsonify({"success": False, "error": "not_found", "message": "Watch party not found."}), 404
    if not (party.get("is_host") or party.get("is_member")):
        return _bad("Join the party first")
    raw = (request.get_json(silent=True) or {}).get("invite")
    here = {int(m["profile_id"]) for m in party["members"]
            if party["server_now"] - (m.get("seen_at") or 0) < 60}
    asked = [int(x) for x in (raw if isinstance(raw, list) else [])
             if not isinstance(x, bool) and str(x).isdigit() and int(x) not in here]
    if asked:
        _tell_party_guests(party, pid, asked, _profiles_by_id())
    return jsonify({"success": True, "invited": asked})


@bp.route("/api/player/parties/<party_id>/leave", methods=["POST"])
@device_playback
@self_only
def leave_watch_party(party_id):
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    from api.player_listening import room_player
    from core.player import listening
    # the host's phone goes, and their tv plays on
    if not listening.elsewhere(player_db(), party_id, pid, room_player()):
        parties.leave_party(player_db(), party_id, pid)
    return jsonify({"success": True})


@bp.route("/api/player/parties/<party_id>/state", methods=["POST"])
@device_playback
@self_only
def update_watch_party_state(party_id):
    """Start movie from lobby, play/pause/seek, change lobby track, or switch title."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    if body.get("shuffle_lobby_music"):
        body = {**body, "lobby_track": _pick_default_lobby_track()}
    if body.get("item_type") and body.get("item_id") and not _party_may_see(
        str(body["item_type"]), str(body["item_id"])
    ):
        return jsonify({"success": False, "error": "not_allowed",
                        "message": "That title isn't available to this profile."}), 403
    try:
        party = parties.update_state(player_db(), party_id, pid, body, is_admin=_is_player_admin())
    except parties.PartyError as e:
        return _bad(e)
    who = _profiles_by_id()
    return jsonify({"success": True, "party": _hydrate_party_profiles(party, who)})


@bp.route("/api/player/parties/<party_id>/chat", methods=["POST"])
@device_playback
@self_only
def post_watch_party_chat(party_id):
    """Send a chat message or quick emoji reaction in a watch party."""
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        msg = parties.post_message(player_db(), party_id, pid, request.get_json(silent=True))
    except parties.PartyError as e:
        return _bad(e)
    who = _profiles_by_id()
    msg["profile"] = who.get(pid, {"name": "You"})
    return jsonify({"success": True, "message": msg})


@bp.route("/api/player/parties/<party_id>", methods=["DELETE"])
@device_playback
@self_only
def delete_watch_party(party_id):
    from core.player import parties
    pid = _profile()
    if pid is None:
        return _signed_out()
    try:
        deleted = parties.delete_party(player_db(), party_id, pid, is_admin=_is_player_admin())
    except parties.PartyError as e:
        return _bad(e)
    return jsonify({"success": True, "deleted": deleted})


# ── Offline Downloads Tracking & Admin User Management ───────────────────────


@bp.route("/api/player/downloads", methods=["GET"])
@device_playback
@self_only
def player_downloads_list():
    """List this profile's downloaded items and whether downloads are enabled."""
    from core.player import downloads
    pid = _profile()
    if pid is None:
        return _signed_out()
    include_removed = request.args.get("include_removed", "").lower() in ("1", "true", "yes")
    perm = downloads.get_permission(player_db(), pid)
    items = downloads.list_for_profile(player_db(), pid, include_removed=include_removed)
    return jsonify({
        "success": True,
        "allow_downloads": perm["allow_downloads"],
        "max_items": perm["max_items"],
        "is_admin": _is_player_admin(),
        "downloads": items,
    })


@bp.route("/api/player/downloads", methods=["POST"])
@device_playback
@self_only
def player_downloads_log():
    """Log an offline download (movie, episode, youtube, podcast, audiobook, track, album)."""
    from core.player import downloads
    pid = _profile()
    if pid is None:
        return _signed_out()
    perm = downloads.get_permission(player_db(), pid)
    if not perm["allow_downloads"] and not _is_player_admin():
        return jsonify({
            "success": False,
            "error": "downloads_disabled",
            "message": "Downloads have been disabled for your profile by an admin.",
        }), 403
    body = request.get_json(silent=True) or {}
    try:
        row = downloads.log_download(
            player_db(),
            pid,
            item_type=body.get("item_type") or "",
            item_id=str(body.get("item_id") or ""),
            title=body.get("title") or "",
            subtitle=body.get("subtitle"),
            artwork=body.get("artwork"),
            device_id=body.get("device_id") or "web",
            device_name=body.get("device_name") or "Web Browser",
            quality=body.get("quality") or "original",
            size_bytes=body.get("size_bytes") or 0,
            # the admin's cap; an admin keeps what they like
            max_items=0 if _is_player_admin() else int(perm.get("max_items") or 0),
        )
    except downloads.DownloadLimitReached as e:
        return jsonify({"success": False, "error": "download_limit", "message": str(e)}), 403
    except ValueError as e:
        return _bad(e)
    return jsonify({"success": True, "download": row})


@bp.route("/api/player/downloads/removed", methods=["POST"])
@device_playback
@self_only
def player_downloads_removed():
    """Sync deletion of a downloaded item from a user's device back to the server."""
    from core.player import downloads
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    dl_id = body.get("id")
    updated = downloads.mark_removed(
        player_db(),
        pid,
        download_id=int(dl_id) if isinstance(dl_id, int) or str(dl_id or "").isdigit() else None,
        item_type=body.get("item_type"),
        item_id=str(body.get("item_id")) if body.get("item_id") is not None else None,
        device_id=body.get("device_id"),
    )
    return jsonify({"success": True, "updated": updated})


@bp.route("/api/player/admin/users", methods=["GET"])
@device_playback
@self_only
def player_admin_users():
    """Admin-only overview of all profiles, download permissions, and device downloads."""
    from core.player import downloads
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "forbidden", "message": "Admin access required."}), 403
    profiles = get_database().get_all_profiles() or []
    filter_pid = request.args.get("profile_id")
    overview = downloads.admin_overview(
        player_db(),
        profiles,
        filter_profile_id=int(filter_pid) if filter_pid and filter_pid.isdigit() else None,
        filter_type=request.args.get("item_type") or None,
        filter_status=request.args.get("status") or None,
    )
    return jsonify({"success": True, **overview})


@bp.route("/api/player/admin/users/<int:target_profile_id>/downloads", methods=["PUT"])
@device_playback
@self_only
def player_admin_user_downloads(target_profile_id: int):
    """Admin-only toggle for a user's offline download permission and optional item cap."""
    from core.player import downloads
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "forbidden", "message": "Admin access required."}), 403
    body = request.get_json(silent=True) or {}
    allow = bool(body.get("allow_downloads", True))
    try:
        max_items = max(0, int(body.get("max_items") or 0))
    except (TypeError, ValueError):
        return _bad("max_items must be a number")
    perm = downloads.set_permission(player_db(), target_profile_id, allow, max_items)
    return jsonify({"success": True, "profile_id": target_profile_id, **perm})


# ── libraries: their own pages in the player, and who can't see them ────────

@bp.route("/api/player/libraries", methods=["GET"])
@device_playback
@requires_any("movies.access", "tv.access", "anime.access")
def player_libraries_list():
    """the video libraries this profile can see: {id, kind, name, own_page,
    main}. a library with own_page gets its own entry and page in the player;
    the rest are part of Movies / TV Shows. (core/player/libraries.py)"""
    sees_movies, sees_shows, _yt, _cap = _video_view()
    return jsonify({"success": True, "libraries": _visible_libraries(sees_movies, sees_shows)})


@bp.route("/api/player/setup", methods=["GET"])
@device_playback
@self_only
def player_setup_get():
    """player setup. everyone gets {done, server_name, is_admin}; an admin
    also gets what there is to set up: every folder of each kind with the
    library it is in and a few titles to know it by, the libraries, the
    profiles, who each library is hidden from and the server's sidebar."""
    from core.player import libraries as player_libraries
    from core.player import setup as player_setup
    if _profile() is None:
        return _signed_out()
    try:
        db = player_db()
        state = player_setup.get(db)
        out = {"success": True, "done": state["done"], "server_name": state["server_name"],
               "is_admin": _is_player_admin()}
        if not out["is_admin"]:
            return jsonify(out)
        vdb = get_video_db()
        # home videos found since the last look get their library now
        try:
            player_libraries.ensure_home(db, vdb)
        except Exception:  # noqa: BLE001 - setup still opens without it
            logger.debug("player setup: home library not made", exc_info=True)
        out.update({
            "sidebar_order": state["sidebar_order"],
            "sidebar_hidden": state["sidebar_hidden"],
            "home_editors": state["home_editors"],
            "libraries": player_libraries.libraries(db),
            "folders": player_libraries.folder_overview(vdb, db),
            "hidden": {str(k): v for k, v in player_libraries.hidden_map(db).items()},
            "profiles": [{"id": p.get("id"), "name": p.get("name"), "is_admin": bool(p.get("is_admin"))}
                         for p in (get_database().get_all_profiles() or [])],
        })
        return jsonify(out)
    except Exception:  # noqa: BLE001
        return _failed("player setup read")


@bp.route("/api/player/setup", methods=["PUT"])
@device_playback
@self_only
def player_setup_put():
    """admin: save setup. any of {server_name, sidebar_order, sidebar_hidden,
    done, libraries: [{id?, kind, name, folders}], hidden: {library: [profile
    id]}}. libraries is the whole set (core/player/libraries.save); a library
    hidden from an admin profile is dropped from the list, admins see all."""
    from core.player import libraries as player_libraries
    from core.player import setup as player_setup
    if _profile() is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "forbidden", "message": "Admin access required."}), 403
    body = request.get_json(silent=True) or {}
    try:
        db = player_db()
        plain = {k: body[k] for k in ("server_name", "sidebar_order", "sidebar_hidden", "done", "home_editors")
                 if k in body}
        # a library made in this same save has no id yet: the sidebar names it
        # by its place in the list ("lib:new:2") until the save gives it one
        wanted = body.get("libraries") if isinstance(body.get("libraries"), list) else []

        def _places(value, ids):
            if not isinstance(value, list):
                return value
            out = []
            for v in value:
                m = re.match(r"^lib:new:(\d{1,3})$", v) if isinstance(v, str) else None
                if not m:
                    out.append(v)
                elif int(m.group(1)) in ids:
                    out.append(f"lib:{ids[int(m.group(1))]}")
            return out

        # checked before anything is written, so a bad name doesn't leave the libraries half saved
        maybe = {n: 0 for n, item in enumerate(wanted) if isinstance(item, dict) and item.get("id") is None}
        for k, v in plain.items():
            player_setup._clean(k, _places(v, maybe) if k.startswith("sidebar_") else v)
        if "libraries" in body:
            hidden = body.get("hidden")
            if isinstance(hidden, dict):
                admins = {p.get("id") for p in (get_database().get_all_profiles() or []) if p.get("is_admin")}
                hidden = {k: [p for p in (v or []) if p not in admins] for k, v in hidden.items()}
            saved = player_libraries.save(db, get_video_db(), body.get("libraries"), hidden)
            _forget_catalog_views()
            by_name = {(lib["kind"], lib["name"].casefold()): lib["id"] for lib in saved}
            new_ids = {}
            for n in maybe:
                key = (str(wanted[n].get("kind") or ""), " ".join(str(wanted[n].get("name") or "").split()).casefold())
                if key in by_name:
                    new_ids[n] = by_name[key]
            for k in ("sidebar_order", "sidebar_hidden"):
                if k in plain:
                    plain[k] = _places(plain[k], new_ids)
        if plain:
            player_setup.put(db, plain)
        return player_setup_get()
    except (player_libraries.LibraryError, player_setup.SetupError) as e:
        # said in the log too: the page shows it, but a person may only see the 400
        logger.warning("player setup save refused: %s", e)
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("player setup save")


def _forget_catalog_views():
    """who sees what just changed: the next catalog read is a fresh one"""
    with _cache_lock:
        _cache.clear()
    from core.player import catalog_disk
    catalog_disk.forget()


# ── player media issue reports (all media types: movie/episode/youtube/track/podcast/audiobook) ──


@bp.route("/api/player/issues", methods=["GET"])
@device_playback
@self_only
def player_issues_list():
    """List reported media issues. Admins see all; members see their own reports."""
    from core.player import issues as player_issues
    pid = _profile()
    if pid is None:
        return _signed_out()
    can_manage = _is_player_admin()
    status = request.args.get("status") or None
    try:
        limit = int(request.args.get("limit") or 100)
    except (TypeError, ValueError):
        limit = 100
    data = player_issues.list_issues(
        player_db(),
        profile_id=pid,
        is_admin=can_manage,
        status=status,
        limit=limit,
    )
    if not can_manage:
        # where a file lives is the admin's business, not the reporter's
        for issue in data.get("issues") or []:
            issue.pop("file_path", None)
    return jsonify({"success": True, "can_manage": can_manage, **data})


@bp.route("/api/player/issues", methods=["POST"])
@device_playback
@self_only
def player_issues_create():
    """Report a playback, audio, subtitle, quality, or metadata issue on any media item."""
    from flask import g
    from core.player import issues as player_issues
    pid = _profile()
    if pid is None:
        return _signed_out()
    body = request.get_json(silent=True) or {}
    try:
        pos = int(body.get("position_sec") or 0)
    except (TypeError, ValueError):
        pos = 0
    try:
        issue = player_issues.create_issue(
            player_db(),
            profile_id=pid,
            profile_name=str(getattr(g, "profile_name", "") or f"Profile {pid}"),
            item_type=body.get("item_type") or "",
            item_id=body.get("item_id") or "",
            title=body.get("title") or "",
            subtitle=body.get("subtitle") or "",
            category=body.get("category") or "playback",
            note=body.get("note") or "",
            position_sec=pos,
            part=body.get("part"),
        )
    except ValueError as e:
        return _bad(e)
    except Exception:  # noqa: BLE001
        return _failed("player issue create", "Couldn't submit issue report.")
    if not _is_player_admin():
        issue.pop("file_path", None)
    return jsonify({"success": True, "issue": issue}), 201


@bp.route("/api/player/issues/<int:issue_id>", methods=["PUT"])
@device_playback
@self_only
def player_issues_update(issue_id: int):
    """Admin-only: resolve, dismiss, or reopen a reported media issue."""
    from core.player import issues as player_issues
    pid = _profile()
    if pid is None:
        return _signed_out()
    if not _is_player_admin():
        return jsonify({"success": False, "error": "admin_required", "message": "Admin access required."}), 403
    body = request.get_json(silent=True) or {}
    try:
        updated = player_issues.update_issue(
            player_db(),
            issue_id,
            status=body.get("status"),
            admin_note=body.get("admin_note"),
        )
    except ValueError as e:
        return _bad(e)
    if updated is None:
        return jsonify({"success": False, "error": "not_found", "message": "Issue not found."}), 404
    return jsonify({"success": True, "issue": updated})


@bp.route("/api/player/issues/<int:issue_id>", methods=["DELETE"])
@device_playback
@self_only
def player_issues_delete(issue_id: int):
    """Delete a reported media issue (admin or original reporter)."""
    from core.player import issues as player_issues
    pid = _profile()
    if pid is None:
        return _signed_out()
    ok = player_issues.delete_issue(player_db(), issue_id, profile_id=pid, is_admin=_is_player_admin())
    if not ok:
        return jsonify({"success": False, "error": "not_found", "message": "Issue not found."}), 404
    return jsonify({"success": True})
