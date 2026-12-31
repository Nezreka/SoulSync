"""who may do what on the video side (#2166, #2167, #2168).

the video blueprint reads the same effective permissions as everything else
(``g.perms``, put there once per request by web_server), through ``can()``:

  movies.access / tv.access   two switches: a tv-only profile never reaches
                              a movie, anywhere (lists drop them through the
                              kids layer, a direct hit gets the calm refusal);
                              anime.access opens the side on its own too
  movies.get / tv.get / anime.get
                              download right away / ask first / can't request
  movies.max_rating, tv.max_rating, anime.max_rating (tv and anime follow
                              the movie one by default)
  movies.request_limit, tv.request_limit, anime.request_limit (youtube asks
                              count toward tv), requests.see_all, requests.moderate
  movies.quality*, tv.quality*, anime.quality* through resolve_request_quality

a show is anime's (its access, get, rating, limit and quality) when it is on
the anime side and the anime rows are live (place_show); a show nobody can
place is held to tv's rows.

a request with no ``g.perms`` at all (a caller that skipped web_server's
before_request: tests, edge callers) is read from the old g stamps
(allowed_sides, can_download, request_limit) the way the gate always did, so
nothing reads as more than it was.

``route_access`` is the one table of what each video path needs. the gate
enforces it and the route inventory reads it, so the two can't drift.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from core import permissions as P
from utils.logging_config import get_logger

logger = get_logger("video_api.access")

# ── kinds ────────────────────────────────────────────────────────────────

_ROW = {"movie": "movies", "movies": "movies", "m": "movies",
        "show": "tv", "shows": "tv", "tv": "tv", "episode": "tv", "season": "tv", "series": "tv",
        "t": "tv", "anime": "anime"}
VIDEO_SIDE = ("movies.access", "tv.access", "anime.access")


def row_for(kind) -> Optional[str]:
    """'movies' | 'tv' | 'anime' for anything naming a kind, else None."""
    return _ROW.get(str(kind or "").strip().lower())


def title_kind(kind) -> Optional[str]:
    """'movie' | 'show' (the video side's own words), else None."""
    r = row_for(kind)
    return "movie" if r == "movies" else "show" if r == "tv" else None


# ── the context ──────────────────────────────────────────────────────────

def _g():
    from flask import g, has_request_context
    return g if has_request_context() else None


def is_admin() -> bool:
    """the gate's admin test: the profile's real is_admin flag, else profile 1."""
    g = _g()
    if g is None:
        return False
    return bool(getattr(g, "is_admin", getattr(g, "profile_id", 1) == 1))


def _legacy_perms(g) -> Dict[str, Any]:
    """a map from the old g stamps, for requests web_server didn't stamp."""
    row = {"allowed_sides": getattr(g, "allowed_sides", "both") or "both",
           "can_download": bool(getattr(g, "can_download", True)),
           "max_rating": None, "allowed_pages": None,
           "request_limit": getattr(g, "request_limit", 0) or 0,
           "request_limit_days": getattr(g, "request_limit_days", 7) or 7}
    perms, _reasons = P.perms_from_legacy(row)
    perms["movies.max_rating"] = "any"     # ratings: content_filter reads the row (kids.video_cap)
    return perms


def ctx() -> Dict[str, Any]:
    """this request's can() context, built once."""
    g = _g()
    if g is None:
        return P.make_context(None, perms=None, source="none")
    cached = getattr(g, "_video_perm_ctx", None)
    if cached is not None:
        return cached
    pid = getattr(g, "profile_id", None)
    if is_admin():
        out = P.make_context(pid, is_admin=True, perms=P.admin_map(), source="admin")
    elif hasattr(g, "perms"):
        out = P.make_context(pid, perms=getattr(g, "perms", None),
                             source=getattr(g, "perms_source", "template"))
    else:
        out = P.make_context(pid, perms=_legacy_perms(g), source="legacy-g")
    g._video_perm_ctx = out
    return out


def stamped() -> bool:
    """did web_server put a real map on this request (vs the legacy g read)?"""
    g = _g()
    return g is not None and (is_admin() or hasattr(g, "perms"))


def can(perm: str, value: Any = None) -> bool:
    return P.can(ctx(), perm, value)


def any_side() -> bool:
    c = ctx()
    return any(P.can(c, p) for p in VIDEO_SIDE)


def has_kind(kind) -> bool:
    """may this profile see this kind of title at all? unknown kinds (people,
    studios, youtube) ride on the side itself."""
    r = row_for(kind)
    if r is None:
        return any_side()
    return P.can(ctx(), "%s.access" % r)


def allowed_kinds() -> Tuple[str, ...]:
    return tuple(k for k in ("movie", "show") if has_kind(k))


def mode(kind) -> str:
    """'download' | 'ask' | 'none' for a kind. youtube and kind-less actions
    take the best mode of the kinds this profile can see."""
    c = ctx()
    if c.get("is_admin"):
        return "download"
    perms = c.get("perms")
    if not isinstance(perms, dict):
        return "none"
    r = row_for(kind)
    rows = (r,) if r else ("movies", "tv")
    best = "none"
    for x in rows:
        if not perms.get("%s.access" % x):
            continue
        m = perms.get("%s.get" % x, "none")
        if m in P.MODES and P.MODES.index(m) > P.MODES.index(best):
            best = m
    return best


def may_get(kind, want: str = "download") -> bool:
    m = mode(kind)
    return m != "none" and P.MODES.index(m) >= P.MODES.index(want)


# ── which rows a show is held to ─────────────────────────────────────────

def anime_live() -> bool:
    """do the anime rows count (an anime library, and tv copied into them
    once)? before that a member's anime rows say what tv's do anyway."""
    try:
        from core.permission_store import anime_rows_live
        return bool(anime_rows_live())
    except Exception:  # noqa: BLE001 - can't say: tv's rows
        return False


def place_show(db, tmdb_id) -> str:
    """'anime' for a show (by tmdb id) on the anime side while the anime rows
    are live, else 'show'. a show in no library and with no stored type gets
    TMDB's suggestion first (show_is_anime); one nothing can place is tv's."""
    try:
        tid = int(tmdb_id)
    except (TypeError, ValueError):
        return "show"
    if tid <= 0 or not anime_live():
        return "show"
    return "anime" if show_is_anime(db, ("tmdb", tid)) else "show"


def anime_tmdb_ids(db, tmdb_ids) -> set:
    """the tmdb ids among these that are anime, in one lookup and with no
    TMDB call (a list of past asks, the requests page). empty while the
    anime rows aren't live."""
    ids = [t for t in tmdb_ids if str(t or "").isdigit()]
    if not ids or not anime_live():
        return set()
    try:
        return set(db.anime_side_refs(tmdb_ids=ids)["tmdb_ids"])
    except Exception:  # noqa: BLE001 - can't say: tv's rows
        logger.warning("couldn't place %d shows, holding them to tv's rows", len(ids), exc_info=True)
        return set()


def ask_kind(db, kind, tmdb_id) -> str:
    """the kind whose rows hold an ask: 'anime' for a show, season or
    episode ask of an anime show (place_show), else the kind as given."""
    if row_for(kind) == "tv" and str(kind or "").lower() != "tv":
        return "anime" if place_show(db, tmdb_id) == "anime" else kind
    return kind


def splits_gets() -> bool:
    """may this profile get a tv show and an anime show differently (access
    or get mode)? only then does a get action's show decide which it needs."""
    c = ctx()
    if c.get("is_admin"):
        return False
    return splits_shows() or mode("show") != mode("anime")


def may_see_all_requests() -> bool:
    c = ctx()
    return bool(c.get("is_admin")) or P.can(c, "requests.see_all") or P.can(c, "requests.moderate")


def is_moderator() -> bool:
    c = ctx()
    return bool(c.get("is_admin")) or P.can(c, "requests.moderate")


def may_moderate(owner_profile_id) -> bool:
    return P.may_moderate(ctx(), owner_profile_id)


def limit_kind(kind) -> str:
    """the request limit an ask of ``kind`` counts toward: 'movies', 'tv' or
    'anime' (ask_kind; a youtube video rides with TV, or movies for a
    profile with no TV)."""
    perms = ctx().get("perms")
    return P.ask_limit_kind(kind, perms if isinstance(perms, dict) else None) or "movies"


def quota_row(pid, kind="movie") -> Optional[Dict[str, int]]:
    """{limit, days} for this profile's limit on ``kind`` (movies, or tv for
    a show, episode or youtube), None when that kind isn't limited (or for
    admins). a member with no map raises: an ask is never let through
    uncounted."""
    c = ctx()
    if c.get("is_admin"):
        return None
    g = _g()
    if not stamped() and (g is None or not hasattr(g, "request_limit")):
        # a member's request with no stamp came through a path that skipped
        # web_server: that is not "no limit"
        raise LookupError("no request limit on record for profile %s" % pid)
    perms = c.get("perms")
    row = P.LIMIT_ROWS[limit_kind(kind)]
    if not isinstance(perms, dict) or not isinstance(perms.get(row, perms.get(P.OLD_LIMIT)), dict):
        raise LookupError("no request limit on record for profile %s" % pid)
    from core.requests.asks import quota_for
    return quota_for(perms, limit_kind(kind))


# ── refusals ─────────────────────────────────────────────────────────────

def refusal(perm: str):
    from flask import jsonify
    return jsonify(P.refusal_body(perm)), P.REFUSAL_STATUS


def kind_refusal(kind):
    """the calm refusal for a kind this profile can't see or can't get."""
    r = row_for(kind) or "movies"
    return refusal("%s.access" % r)


def get_refusal(kind):
    r = row_for(kind)
    return refusal("%s.get" % r if r else "movies.get")


QUALITY_MESSAGE = "That quality isn't one you can pick for this. The usual one is still yours."


def quality_refusal(decision):
    from flask import jsonify
    if decision.error == P.QUALITY_NOT_ALLOWED:
        return jsonify({"success": False, "error": P.QUALITY_NOT_ALLOWED,
                        "message": QUALITY_MESSAGE}), 403
    return refusal("movies.get")


# ── quality ──────────────────────────────────────────────────────────────

def quality_options(db) -> list:
    """every profile a request can name (no blobs), once per request."""
    g = _g()
    cached = getattr(g, "_video_quality_options", None) if g is not None else None
    if cached is not None:
        return cached
    from core.video.quality_profile import quality_options as _opts
    try:
        out = _opts(db)
    except Exception:  # noqa: BLE001 - only Default is known for sure
        logger.warning("quality options unreadable", exc_info=True)
        out = [{"id": 0, "name": "Default", "media_type": None, "tags": []}]
    if g is not None:
        g._video_quality_options = out
    return out


def _media(kind) -> str:
    """the media resolve_request_quality reads for a kind: anime's own rows,
    else movie or tv."""
    r = row_for(kind)
    return "anime" if r == "anime" else "movie" if r == "movies" else "tv"


def _kind_default(db, kind, tmdb_id=None) -> Optional[int]:
    """the household's default quality for a kind. anime shows use the show
    profiles, and an anime ask takes the default of the library it files
    into (Anime, or Anime 4K; the show's own pick of a library first), else
    the show default when that library has none."""
    from core.video.quality_profile import kind_default_id
    try:
        if row_for(kind) == "anime":
            from core.video.libraries import default_profile_for
            lib_default = default_profile_for(db, "show", tmdb_id=tmdb_id, series_type="anime")
            if lib_default:
                return lib_default
        return kind_default_id(db, "movie" if row_for(kind) == "movies" else "show") or 0
    except Exception:  # noqa: BLE001
        return 0


def resolve(db, kind, wanted, *, context: Optional[Dict[str, Any]] = None, tmdb_id=None):
    """resolve_request_quality for this request (or ``context``, another
    profile's), with the profiles that exist and the kind's default (for
    anime, the default of the library the title ``tmdb_id`` files into)."""
    c = context if context is not None else ctx()
    return P.resolve_request_quality(c, _media(kind), wanted, options=quality_options(db),
                                     kind_default=_kind_default(db, kind, tmdb_id))


def allowed_qualities(db, kind, tmdb_id=None) -> list:
    """what this profile may pick for a kind: [{id, name, tags, default,
    asks}]. empty when it can't request this kind at all. admins get every
    profile for the kind. 'anime' is held to the anime rows, over the anime
    and show profiles, its default the anime library's (the one ``tmdb_id``
    files into, when given)."""
    from core.video.quality_profile import options_for_kind
    k = "movie" if title_kind(kind) == "movie" else "anime" if row_for(kind) == "anime" else "show"
    opts = options_for_kind(quality_options(db), k)
    c = ctx()
    base = resolve(db, k, None, context=c, tmdb_id=tmdb_id)
    if base.refused and not c.get("is_admin"):
        return []
    perms = c.get("perms") if isinstance(c.get("perms"), dict) else {}
    r = row_for(k)
    raw = perms.get("%s.quality" % r, P.ALL) if not c.get("is_admin") else P.ALL
    default = base.profile_id
    if default is None:
        default = _kind_default(db, k, tmdb_id)
    out = []
    for o in opts:
        if raw != P.ALL and not P._same_quality(o["id"], raw):   # noqa: SLF001 - the one id compare
            continue
        d = resolve(db, k, o["id"], context=c, tmdb_id=tmdb_id)
        if d.refused:
            continue
        out.append({"id": o["id"], "name": o["name"], "tags": list(o.get("tags") or []),
                    "default": o["id"] == default, "asks": bool(d.needs_approval)})
    if out and not any(x["default"] for x in out):
        out[0]["default"] = True
    return out


# ── the route table ──────────────────────────────────────────────────────
# one answer per (path, method): ("public"|"admin"|"perm", detail). the gate
# enforces it; the route inventory reads it off every video view.

ADMIN_ANY = ("/api/video/overlays", "/api/video/import", "/api/video/collections",
             "/api/video/repair",
             # stream folders (#2565): paths on the server, read and scanned
             "/api/video/stream-folders",
             "/api/video/server-config", "/api/video/jellyfin", "/api/video/libraries",
             "/api/video/organization", "/api/video/downloads/slskd",
             # the enrichment workers, reads and writes: their status, what
             # they matched, the controls and the keys are server
             # maintenance (#2196)
             "/api/video/enrichment",
             "/api/video/notifications",   # P11: GETs return webhook URLs/bot tokens
             "/api/video/backups",         # P10: restore/download the whole database
             # delete a whole title; its preview GET lists file paths
             "/api/video/title-delete",
             # the library manager: its rows carry file paths
             "/api/video/manager",
             # a youtube channel's library: file paths, deletes, undo, clean
             "/api/video/youtube/library",
             # server operations the notification panel shows an admin
             # (#2170): disk, roots and monitor health, and the library
             # manager's bulk job. members never see either
             "/api/video/health", "/api/video/bulk",
             # skip markers: setting, removing and finding them is the
             # admin's; the player reads its markers from /api/player/tracks
             "/api/video/markers")

# config the Settings page writes but content views read: the writes are admin's
ADMIN_WRITES = ("/api/video/server", "/api/video/downloads/config",
                "/api/video/downloads/quality",
                "/api/video/downloads/youtube-quality",
                # the household's recycle bin, download history and queue:
                # restoring or purging files, forgetting grabs and clearing rows
                # is the admin's, like the music downloads page. the GETs stay
                # open (a member's list is scoped to their own grabs). cancel is
                # per row: the route lets a member stop a grab they started
                "/api/video/downloads/recycle",
                "/api/video/downloads/history",
                "/api/video/downloads/remove",
                "/api/video/downloads/clear",
                # start/stop a library scan or a server rescan
                "/api/video/scan",
                # the discover page's languages and streaming services are one
                # setting for the household
                "/api/video/discover/languages",
                "/api/video/discover/providers-pref",
                # library / metadata management, parity with music's
                # @admin_only library edits + the download blocklist config
                "/api/video/bulk", "/api/video/monitor",
                "/api/video/episode/monitor",
                "/api/video/poster/set", "/api/video/downloads/blocklist",
                "/api/video/manual-match",
                "/api/video/files",
                "/api/video/subtitles/overrides",
                # whisper models: install, cancel, delete, and the quick test
                "/api/video/subtitles/whisper",
                "/api/video/subtitles/ai/bench")
ADMIN_WRITE_SUFFIXES = ("/metadata", "/lock", "/refresh-art", "/monitor",
                        "/quality-profile", "/series-type", "/overrides", "/sync",
                        "/identify", "/identify/release", "/padlock",
                        # filing a show's extra as a special moves the file (#2857)
                        "/special",
                        # which order a show's packs are numbered by (#2861)
                        "/pack-numbering")

# actions that fetch something: "download right away" for the kind they name
GET_PREFIXES = ("/api/video/downloads/grab", "/api/video/downloads/retry",
                # clients-tab match & import: following a download is a grab
                "/api/video/downloads/adopt",
                "/api/video/youtube/download",
                # manual subtitle download: an explicit download, same as a grab
                "/api/video/subtitles/manual-download",
                # making ai subtitles spends the server's cpu, like a grab
                # spends its disk (cancel rides along: the route lets a
                # profile stop only its own ask unless it's the admin)
                "/api/video/subtitles/ai/jobs",
                # the tab's bulk action spends the same disk and bandwidth
                "/api/video/wishlist/youtube/download-all",
                "/api/video/wishlist/add",
                # the calendar's "wishlist the missing ones" is a bulk add
                "/api/video/calendar/wishlist-missing",
                "/api/video/watchlist/add", "/api/video/youtube/wishlist/add",
                "/api/video/watch/grab",
                # the wishlist and watchlist are shared by the household: a
                # profile that can't add to them can't empty them either, and
                # searching/retrying spends the same indexer budget as a grab
                "/api/video/wishlist/remove", "/api/video/wishlist/clear",
                "/api/video/wishlist/search", "/api/video/wishlist/retry",
                "/api/video/watchlist/remove", "/api/video/watchlist/person",
                "/api/video/watchlist/studio", "/api/video/youtube/wishlist/remove",
                # following a channel or a playlist wishes its uploads
                "/api/video/youtube/follow", "/api/video/youtube/subscriptions/import",
                "/api/video/youtube/playlist/follow")

# youtube follows are their own row (S9)
YOUTUBE_PREFIXES = ("/api/video/youtube/follow", "/api/video/youtube/subscriptions/import",
                    "/api/video/youtube/playlist/follow", "/api/video/youtube/channel/",
                    "/api/video/youtube/download", "/api/video/youtube/wishlist",
                    "/api/video/wishlist/youtube")

WRITES = ("POST", "PUT", "PATCH", "DELETE")


def _p(path, prefixes) -> bool:
    return any(path.startswith(x) for x in prefixes)


def is_get_action(path: str, method: str) -> bool:
    if method not in WRITES:
        return False
    if _p(path, GET_PREFIXES):
        return True
    # following a person from their page is the watchlist's person follow:
    # it wishes their new work, so it needs the same right
    if path.startswith("/api/video/person/") and path.endswith("/follow"):
        return True
    return path.startswith("/api/video/youtube/channel/") and path.endswith("/settings")


def route_access(path: str, method: str) -> Tuple[str, Any]:
    """what a video path needs: ("public", None) | ("admin", None) |
    ("perm", (ids, any one of them)). works on a live path or a rule string."""
    from core.video.calendar_feed import is_feed_path
    method = (method or "GET").upper()
    if is_feed_path(path, method) or (method == "GET" and path == "/api/video/calendar/feed/<token>.ics"):
        return ("public", None)        # the feed's token is the credential
    writing = method in WRITES
    if _p(path, ADMIN_ANY):
        return ("admin", None)
    if writing and (_p(path, ADMIN_WRITES) or path.endswith(ADMIN_WRITE_SUFFIXES)):
        return ("admin", None)
    if is_get_action(path, method):
        if _p(path, YOUTUBE_PREFIXES):
            return ("perm", ("video.youtube",))
        return ("perm", ("movies.get", "tv.get", "anime.get"))
    if path.startswith("/api/video/requests") and writing and (
            "/approve" in path or path.endswith("/deny") or path.endswith("/auto")):
        return ("perm", ("requests.moderate",))
    return ("perm", VIDEO_SIDE)


# a path that names its kind: /detail/movie/12, /detail/tmdb/show/9, ...
_KIND_IN_PATH = re.compile(r"/(movie|show|tv|episode|season)(?:/|$)")


def kind_in_path(path: str) -> Optional[str]:
    m = _KIND_IN_PATH.search(path or "")
    return title_kind(m.group(1)) if m else None


# the show a show path names, and by what: a tmdb id, a library show, or an
# episode or season row (asked by its show). first match wins, so the tmdb
# shapes come before the bare /show/<id> of a library show.
_SHOW_REFS = (
    (re.compile(r"/tmdb/show/(\d+)"), "tmdb"),                  # /tmdb/show/9, /detail/tmdb/show/9/...
    (re.compile(r"^/api/video/episode/(\d+)/"), "tmdb"),        # /episode/<show tmdb>/<s>/<e>
    (re.compile(r"/(?:title-status|downloads/meta|poster/options)/show/(\d+)"), "tmdb"),
    (re.compile(r"/(?:detail|poster|backdrop|subtitles/search)/episode/(\d+)"), "episode"),
    (re.compile(r"/(?:detail|poster|backdrop)/season/(\d+)"), "season"),
    (re.compile(r"/show/(\d+)"), "show"),                       # a library show: /detail/show/12/...
)


def show_ref(path: str, args=None) -> Optional[Tuple[str, int]]:
    """(how, id) for the show a show path names, else None. a path with no
    id of its own may name the show's tmdb id in ``?tmdb_id=``
    (/library/episode)."""
    for rx, how in _SHOW_REFS:
        m = rx.search(path or "")
        if m:
            return how, int(m.group(1))
    tmdb = (args or {}).get("tmdb_id")
    if str(tmdb or "").isdigit():
        return "tmdb", int(tmdb)
    return None


def show_is_anime(db, ref) -> bool:
    """is the show ``ref`` names on the anime side (db.anime_side_refs)? an
    episode or season is asked by its show; a show in no library and with no
    stored type gets TMDB's suggestion first. False when nothing can say:
    the show is held to tv's rows."""
    if not ref:
        return False
    how, rid = ref
    try:
        if how in ("episode", "season"):
            conn = db._get_connection()
            try:
                row = conn.execute("SELECT show_id FROM %s WHERE id = ?"
                                   % ("episodes" if how == "episode" else "seasons"), (rid,)).fetchone()
            finally:
                conn.close()
            if not row or row[0] is None:
                return False
            how, rid = "show", int(row[0])
        if how == "tmdb":
            # a show in no library with no stored type yet: TMDB's
            # suggestion, asked once and stored (what a follow does anyway)
            from core.video.anime_hint import ensure_show_type_hint
            ensure_show_type_hint(db, rid)
            return rid in db.anime_side_refs(tmdb_ids=[rid])["tmdb_ids"]
        return rid in db.anime_side_refs(show_ids=[rid])["ids"]
    except Exception:  # noqa: BLE001 - can't say: tv's rows
        logger.exception("video gate: couldn't place show %s %s", how, rid)
        return False


def splits_shows() -> bool:
    """do this profile's tv and anime switches differ? only then does a show
    path's title decide which of the two it needs."""
    c = ctx()
    return not c.get("is_admin") and P.can(c, "tv.access") != P.can(c, "anime.access")


def path_show_kind(db_provider, path: str, args=None) -> str:
    """'anime' for a show path naming a show on the anime side, while this
    profile's tv and anime switches differ; 'show' otherwise, the path that
    names no show it can place included (tv's rows, the closed answer).
    ``db_provider`` is only called when the title has to be placed."""
    if splits_shows() and show_is_anime(db_provider(), show_ref(path, args)):
        return "anime"
    return "show"


def body_kind(body, default: Optional[str] = None) -> Optional[str]:
    """the kind a request body names (kind, scope, media_type; a {"movie": ..},
    {"show": ..} or {"anime": ..} wishlist body), else ``default``."""
    if not isinstance(body, dict):
        return default
    for key in ("kind", "scope", "media_type", "type"):
        k = title_kind(body.get(key))
        if k:
            return k
        if str(body.get(key) or "").lower() == "youtube":
            return None
    if isinstance(body.get("movie"), dict):
        return "movie"
    if isinstance(body.get("show"), dict):
        return "show"
    if isinstance(body.get("anime"), dict):
        return "anime"
    kd = str(body.get("kd") or "").lower()          # movie night's bus shape
    if kd in ("m", "t"):
        return "movie" if kd == "m" else "show"
    return default


# actions that only ever touch one kind, whatever the body says
PATH_KINDS = {"/api/video/calendar/wishlist-missing": "show",
              "/api/video/downloads/grab-pack": "show",
              "/api/video/watchlist/add": None}


def path_kind(path: str, body) -> Optional[str]:
    """the kind a get action is about: its path's own, else its body's."""
    fixed = PATH_KINDS.get(path)
    if fixed:
        return fixed
    return body_kind(body)


def body_tmdb(body) -> Optional[int]:
    """the show's tmdb id a get body names: tmdb_id at the top, else in its
    {"show": ..} or {"anime": ..} part. None when it names none."""
    if not isinstance(body, dict):
        return None
    for src in (body, body.get("show"), body.get("anime")):
        if isinstance(src, dict) and str(src.get("tmdb_id") or "").isdigit():
            return int(src["tmdb_id"])
    return None


def body_show_kind(db_provider, path: str, body) -> str:
    """'anime' for a show get action whose body names an anime show, while
    this profile may get tv and anime differently (splits_gets); 'show'
    otherwise, a body that names no show included (tv's rows, the closed
    answer). ``db_provider`` is only called when the show has to be placed."""
    if path in PATH_KINDS or not splits_gets():
        return "show"
    tid = body_tmdb(body)
    return place_show(db_provider(), tid) if tid else "show"


def member_quality(db, kind, tmdb_id=None):
    """(quality id or None, refusal response or None) for an add with no
    pick of its own by this profile: its default for the kind ('anime' for
    an anime show, whose household default is the one of the library
    ``tmdb_id`` files into). a quality that needs an OK refuses (a bulk add
    can't be one request). admins: (None, None), the normal default chain."""
    from flask import jsonify
    if is_admin():
        return None, None
    d = resolve(db, kind, None, tmdb_id=tmdb_id)
    if d.refused:
        return None, quality_refusal(d)
    if d.needs_approval:
        return None, (jsonify({"success": False, "error": "needs_approval", "needs_approval": True,
                               "message": "Your usual quality needs an OK first. Ask for these "
                                          "from their Request button."}), 403)
    return d.profile_id, None


__all__ = ["row_for", "title_kind", "ctx", "can", "is_admin", "any_side", "has_kind", "allowed_kinds",
           "mode", "may_get", "may_see_all_requests", "is_moderator", "may_moderate", "quota_row", "limit_kind",
           "refusal", "kind_refusal", "get_refusal", "quality_refusal", "quality_options", "resolve",
           "allowed_qualities", "route_access", "kind_in_path", "body_kind", "is_get_action",
           "stamped", "VIDEO_SIDE", "path_kind", "member_quality", "show_ref", "show_is_anime",
           "splits_shows", "path_show_kind", "anime_live", "place_show", "anime_tmdb_ids", "ask_kind",
           "splits_gets", "body_tmdb", "body_show_kind"]
