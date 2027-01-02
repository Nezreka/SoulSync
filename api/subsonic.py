"""music apps: the Subsonic / OpenSubsonic api at /rest (PAIRING_SPEC.md 5).

every request is a paired device acting as its profile (web_server's
device gate runs ``authenticate`` for /rest before anything else), with
playback scope only. what a profile sees is its own library: own-library
rules, hidden explicit music, its own playlists, stars, ratings, queue
and plays.

one Flask route takes every method (``/rest/<method>`` and
``/rest/<method>.view``, GET or POST); METHODS is the whole list and
tests/subsonic pins it. answers are json, jsonp or xml (``f``), errors in
the same envelope with the spec's codes, always http 200 the way apps
expect.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from flask import Blueprint, Response, g, request, send_file

from core.connect.device_access import device_playback
from core.permissions import device_only
from core.security.rate_limit import AttemptLimiter
from core.subsonic import library as L
from core.subsonic import response as R
from utils.download_name import attachment
from utils.logging_config import get_logger

logger = get_logger("api.subsonic")

bp = Blueprint("subsonic", __name__)

PREFIX = "/rest/"
PUBLIC_METHODS = frozenset({"getOpenSubsonicExtensions"})
MUSIC_FOLDER_ID = 1
NOW_PLAYING_MINUTES = 15
MAX_LIST = 500

get_database: Callable[[], Any] = None  # type: ignore[assignment]
config_manager: Any = None
_hooks: Dict[str, Any] = {}

# wrong passwords and api keys per address: 10 a minute
_auth_limiter = AttemptLimiter(max_attempts=10, window_seconds=60)


def configure(*, get_database, config_manager, serve_file=None, resolve_path=None, proxy_url=None,
              media_engine=None, flush_scrobbles=None, otf_downloader=None, otf_search=None,
              otf_twin=None, version: str = ""):
    """``serve_file(path)`` answers with Range support, ``resolve_path(path)``
    finds a stored path on this machine (folder overrides and all),
    ``proxy_url(url)`` streams a url through with Range, ``media_engine()``
    is the media servers, ``flush_scrobbles()`` sends marked plays now.
    ``otf_twin(row)`` finds a catalogue song on the primary source (#2868)."""
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    _hooks.update(serve_file=serve_file, resolve_path=resolve_path, proxy_url=proxy_url,
                  media_engine=media_engine, flush_scrobbles=flush_scrobbles,
                  otf_downloader=otf_downloader, otf_search=otf_search, otf_twin=otf_twin)
    R.set_server_version(version)


def create_blueprint():
    return bp


def _cfg(key, default=None):
    try:
        return config_manager.get(key, default) if config_manager is not None else default
    except Exception:  # noqa: BLE001
        return default


# ── the request ──────────────────────────────────────────────────────────

def is_rest_path(path: str) -> bool:
    return bool(path) and path.startswith(PREFIX)


def method_name(path: str) -> str:
    name = path[len(PREFIX):] if is_rest_path(path) else ""
    return name[:-5] if name.endswith(".view") else name


def _params():
    """query and form together (formPost): many methods repeat a param."""
    return g.get("subsonic_params") or request.values


def _file_friends_songs(ctx) -> None:
    """a song of a merged friend's in what an app sends is an on-the-fly song
    from here on (core/subsonic/friends.py)"""
    from core.subsonic import friends as F
    from core.subsonic import on_the_fly as OTF
    from werkzeug.datastructures import MultiDict
    sent = [(k, v) for k in request.values for v in request.values.getlist(k)]
    if not any(v.startswith(F.SONG + "-") for _k, v in sent):
        return
    filed: Dict[str, str] = {}
    for _k, v in sent:
        if v.startswith(F.SONG + "-") and v not in filed:
            song = ctx.friends.named(L.parse_id(v, F.SONG)[1])
            filed[v] = L.sid(L.OTF, OTF.register_track(ctx.db, **song)["id"]) if song else v
    g.subsonic_params = MultiDict([(k, filed.get(v, v)) for k, v in sent])


def _one(name: str, default: Any = None) -> Any:
    v = _params().get(name)
    return default if v is None or v == "" else v


def _required(name: str) -> str:
    v = _one(name)
    if v is None:
        raise R.missing(name)
    return v


def _int(name: str, default: int, lo: int = 0, hi: int = 10 ** 9) -> int:
    v = _one(name)
    if v is None:
        return default
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        raise R.SubsonicError(R.GENERIC, "%s must be a number" % name) from None


def _bool(name: str, default: bool) -> bool:
    v = _one(name)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes")


def _render(body: Dict[str, Any]) -> Response:
    params = _params()
    text, mime = R.render(body, params.get("f") or "xml", params.get("callback") or "")
    return Response(text, status=200, mimetype=mime)


def error_response(code: int, message: str) -> Response:
    return _render(R.failed(code, message))


def ok(payload: Optional[Dict[str, Any]] = None) -> Response:
    return _render(R.ok(payload))


# ── who it is (called by web_server's device gate) ───────────────────────

def authenticate(database) -> tuple:
    """(device row, None), (None, None) for a public method asked without
    credentials, or (None, refusal response)."""
    from core.subsonic import auth as A
    params = _params()
    name = method_name(request.path)
    if not A.credentials_present(params):
        if name in PUBLIC_METHODS:
            return None, None
    ip = request.remote_addr or "unknown"
    now = time.time()
    locked, _retry = _auth_limiter.is_locked(ip, now)
    if locked:
        return None, error_response(R.WRONG_CREDENTIALS, "Too many wrong sign-ins. Wait a minute and try again.")
    from core.connect import device_tokens as T
    from core.subsonic import store as S

    def profiles_named(user):
        with closing(database._get_connection()) as conn:
            return [int(r[0]) for r in conn.execute(
                "SELECT id FROM profiles WHERE LOWER(name) = LOWER(?)", (user,)).fetchall()]

    row, refusal = A.resolve(params, find_token=lambda tok: T.find(database, tok),
                             profiles_named=profiles_named,
                             devices_for=lambda pids: S.devices_with_passwords(database, pids),
                             decrypt=_decrypt)
    if refusal is not None:
        if refusal[0] in (R.WRONG_CREDENTIALS, R.INVALID_API_KEY):
            _auth_limiter.record_failure(ip, now)
        return None, error_response(*refusal)
    return row, None


def _decrypt(value: str) -> Optional[str]:
    if not value:
        return None
    out = config_manager._decrypt_value(value)
    # a value that won't decrypt comes back as itself: that is no password
    if not isinstance(out, str) or out == value or out.startswith("gAAAAA"):
        return None
    return out


def _encrypt(value: str) -> str:
    return config_manager._encrypt_value(value)


# ── one method's context ─────────────────────────────────────────────────

class Ctx:
    def __init__(self, conn):
        from core.library_scope import library_scope_for_profile
        self.db = get_database()
        self.conn = conn
        self.device = g.get("device") or {}
        self.profile_id = int(g.get("profile_id") or 0)
        self.profile_name = g.get("profile_name") or ""
        self.scope = library_scope_for_profile(self.profile_id)
        self.hide_explicit = _hide_explicit()
        self._lib: Optional[L.Library] = None
        self._friends = None
        self._apart: Optional[bool] = None

    @property
    def apart(self) -> bool:
        """does this profile have songs a playlist keeps out of the library"""
        if self._apart is None:
            from core.playlists import apart
            self._apart = apart.any_kept(self.conn, self.profile_id)
        return self._apart

    @property
    def friends(self):
        """the friends whose music is in the lists here (#3121)"""
        if self._friends is None:
            from core.subsonic.friends import Friends
            self._friends = Friends(self.db, self.conn, self.profile_id, clean=self.hide_explicit,
                                    folder=_one("musicFolderId"), starred=lambda: self.lib.starred)
        return self._friends

    @property
    def lib(self) -> L.Library:
        if self._lib is None:
            from core.subsonic import bridge as B
            readable = _readable()
            self._lib = L.Library(
                self.conn, db_key=str(getattr(self.db, "database_path", id(self.db))), scope=self.scope,
                hide_explicit=self.hide_explicit, starred=_starred_map(self), ratings=_ratings_map(self),
                bridge=(lambda src, path: B.marker(_cfg, readable, src, path)) if readable else None,
                own_plays=_own_plays(self))
        return self._lib


def _own_plays(ctx) -> Optional[int]:
    """the pile a profile's play counts come from, None for the server's own
    counts (the admin, and every profile without listening of its own)"""
    from core.listening_scope import SHARED_OWNER, listening_owner
    owner = listening_owner(ctx.db, ctx.profile_id)
    return None if owner == SHARED_OWNER else owner


def _hide_explicit() -> bool:
    from api.content_guard import _hide_explicit as guard
    return guard()


_readable_obj = None
_readable_lock = threading.Lock()


def _readable():
    global _readable_obj
    from core.subsonic import bridge as B
    if not any(B.settings(_cfg).values()):
        return None
    with _readable_lock:
        if _readable_obj is None and _hooks.get("resolve_path"):
            _readable_obj = B.Readable(_hooks["resolve_path"])
        return _readable_obj


# ── the route ────────────────────────────────────────────────────────────

METHODS: Dict[str, Callable[[Ctx], Any]] = {}


def method(*names):
    def deco(fn):
        for n in names:
            METHODS[n] = fn
        return fn
    return deco


@bp.route("/rest/<path:name>", methods=["GET", "POST"])
@device_only
@device_playback
def rest(name):
    """every subsonic method. the device gate has already said who this is."""
    from core.library_scope import library_scope
    name = name[:-5] if name.endswith(".view") else name
    handler = METHODS.get(name)
    if handler is None:
        return error_response(R.NOT_FOUND, "SoulSync doesn't have %s." % name)
    if name not in PUBLIC_METHODS and not (g.get("device_auth") and g.get("device")
                                           and g.get("profile_id") is not None):
        return error_response(R.NOT_AUTHORIZED, "Sign in first.")
    try:
        with closing(get_database()._get_connection()) as conn:
            ctx = Ctx(conn)
            with library_scope(ctx.scope):
                _file_friends_songs(ctx)
                out = handler(ctx)
                if name in SONG_METHODS and not isinstance(out, Response):
                    try:
                        _link_friends_songs(ctx, out)
                    except Exception:  # noqa: BLE001 - the song plays without its picture
                        logger.debug("friends' songs not linked", exc_info=True)
                    try:
                        _mark_otf_stars(ctx, out)
                    except Exception:  # noqa: BLE001 - a heart is a nicety on an answer
                        logger.debug("on-the-fly stars unreadable", exc_info=True)
                    try:
                        _credit_otf_artists(ctx, out)
                    except Exception:  # noqa: BLE001 - the song plays without the links
                        logger.debug("on-the-fly artist links unreadable", exc_info=True)
    except R.SubsonicError as exc:
        resp = error_response(exc.code, exc.message)
        if name in PICTURE_METHODS and exc.code == R.NOT_FOUND:
            # an app loads a picture as an image, not an answer: at 200 the
            # envelope became a broken image in Feishin. a 404 lets it show
            # its own "no picture" (#2887); the envelope stays as the body
            resp.status_code = 404
        return resp
    except Exception:  # noqa: BLE001 - an app gets the envelope, the log gets the trace
        logger.exception("music app method %s failed", name)
        return error_response(R.GENERIC, "Something went wrong on the server.")
    if isinstance(out, Response):
        return out
    return ok(out)


# the methods an app loads as a picture: a missing one answers 404
PICTURE_METHODS = frozenset({"getCoverArt"})

# the methods whose answer can list a song you don't own: only these are
# looked through for hearts (getStarred lists starred songs as such)
SONG_METHODS = frozenset({
    "getAlbum", "getSong", "getMusicDirectory", "getRandomSongs", "getSongsByGenre", "search2", "search3",
    "getNowPlaying", "getPlayQueue", "getPlayQueueByIndex", "getPlaylist", "createPlaylist",
    "getSimilarSongs", "getSimilarSongs2", "getTopSongs", "getBookmarks",
})


def _otf_songs(out: Any) -> List[Dict[str, Any]]:
    """every song you don't own anywhere in an answer"""
    songs: List[Dict[str, Any]] = []
    todo = [out]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            sid = x.get("id")
            if isinstance(sid, str) and sid.startswith(L.OTF + "-"):
                songs.append(x)
            todo.extend(v for v in x.values() if isinstance(v, (dict, list)))
        elif isinstance(x, list):
            todo.extend(v for v in x if isinstance(v, (dict, list)))
    return songs


def _credit_otf_artists(ctx, out: Any) -> None:
    """a song you don't own links every artist it credits, as a library song
    does (#2883): a collab was one link, "BABYMETAL, Electric Callboy", and
    Electric Callboy couldn't be reached from it. the OpenSubsonic artists
    list, each with an id an app can open: the library's artist, else the
    catalogue artist only one deezer artist of that name is. given only when
    every credit has one. a song with no artist link at all (its album isn't
    in the catalogue) gets its first artist's the same way (#2889).

    one short budget for the whole answer; a name not settled in time is
    asked again next listing, from the cache by then"""
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    songs = [s for s in _otf_songs(out) if not s.get("artists") or not s.get("artistId")]
    if not songs:
        return
    by_id: Dict[int, Dict[str, Any]] = {}
    for song in songs:
        try:
            by_id[int(str(song["id"]).split("-", 1)[1])] = song
        except (ValueError, IndexError):
            continue
    names_of: Dict[int, List[str]] = {}
    ids: Dict[str, str] = {}
    for r in OTF.get_tracks(ctx.db, list(by_id)):
        names_of[int(r["id"])] = OTF.row_artists(r)
        ids.update(OTF.row_artist_ids(r))
    budget = C.Budget(1.0) if _catalogue_on(ctx) else None
    found: Dict[str, Optional[str]] = {}

    def link(name: str) -> Optional[str]:
        key = C._norm(name)
        if key not in found:
            lib = _library_ids_for(ctx, name).get("artist_id")
            row = None
            if not lib and budget is not None and name in ids:
                row = (C.find(ctx.db, "artist", ids[name])      # known by id: no name to look up (#3162)
                       or C.artist_for_provider_id(ctx.db, ids[name], name))
            elif not lib and budget is not None and budget.left() > 0:
                row = C.find_artist_unique(ctx.db, name, budget)
            found[key] = (L.sid(L.ARTIST, lib) if lib
                          else "%s-%s" % (C.XARTIST, row["id"]) if row else None)
        return found[key]

    for n, song in by_id.items():
        names = names_of.get(n) or []
        if not names:
            continue
        if not song.get("artistId"):
            first = link(names[0])
            if first:
                song["artistId"] = first
        if len(names) > 1 and not song.get("artists"):
            links = [link(name) for name in names]
            if all(links):
                song["artists"] = [{"id": i, "name": name} for i, name in zip(links, names, strict=True)]
                line = str(song.get("artist") or "")
                song.setdefault("displayArtist", line if all(n in line for n in names) else ", ".join(names))


def _link_friends_songs(ctx, out: Any) -> None:
    """an on-the-fly song with no picture or album gets a friend's, when one
    has it (#3121): one of theirs that was queued has nothing else"""
    songs = [s for s in _otf_songs(out) if not s.get("coverArt") or not s.get("albumId")] if ctx.friends.every else []
    named = [{**s, "duration_ms": int(s.get("duration") or 0) * 1000} for s in songs]
    for song, there in zip(songs, ctx.friends.links(named), strict=True):
        for k, v in there.items():
            if not song.get(k):
                song[k] = v


def _mark_otf_stars(ctx, out: Any) -> None:
    """a song you don't own shows its heart wherever it's listed, as a
    library song does (#2753): it showed none, so an app could only star it
    again, never unstar it"""
    songs = [s for s in _otf_songs(out) if not s.get("starred")]
    if not songs:
        return
    starred = ctx.lib.starred
    for song in songs:
        try:
            n = int(song["id"].split("-", 1)[1])
        except (ValueError, IndexError):
            continue
        when = starred.get((L.OTF, n))
        if when:
            song["starred"] = when


# ── system ───────────────────────────────────────────────────────────────

EXTENSIONS = [
    {"name": "apiKeyAuthentication", "versions": [1]},
    {"name": "formPost", "versions": [1]},
    {"name": "songLyrics", "versions": [1]},
    {"name": "transcodeOffset", "versions": [1]},
    # getTopSongs takes an artist id as well as a name
    {"name": "topSongsByArtistId", "versions": [1]},
    {"name": "indexBasedQueue", "versions": [1]},
]


@method("ping")
def ping(ctx):
    return None


@method("getOpenSubsonicExtensions")
def get_extensions(ctx):
    return {"openSubsonicExtensions": EXTENSIONS}


@method("getLicense")
def get_license(ctx):
    return {"license": {"valid": True}}


@method("getScanStatus")
def get_scan_status(ctx):
    from api import database_admin
    running = (database_admin.db_update_state or {}).get("status") == "running"
    return {"scanStatus": {"scanning": running, "count": sum(a.songs for a in ctx.lib.snap().albums)}}


@method("startScan")
def start_scan(ctx):
    raise R.SubsonicError(R.NOT_AUTHORIZED, "Library scans run from SoulSync.")


@method("tokenInfo")
def token_info(ctx):
    return {"tokenInfo": {"username": ctx.profile_name}}


@method("jukeboxControl")
def jukebox_control(ctx):
    """no jukebox here (getUser says jukeboxRole false). the generic code, the
    way navidrome answers with its jukebox off: apps like feishin read code 0 as
    "not offered" and stay quiet, where 70 showed an error on every start (#2412)"""
    raise R.SubsonicError(R.GENERIC, "Jukebox isn't supported.")


@method("getUser")
def get_user(ctx):
    user = _one("username") or ctx.profile_name
    if user.lower() != ctx.profile_name.lower():
        raise R.SubsonicError(R.NOT_AUTHORIZED, "A music app only sees its own profile.")
    from core.permissions import can, context_from_g
    may_get = can(context_from_g(), "music.get", "ask")
    return {"user": {"username": ctx.profile_name, "scrobblingEnabled": True, "adminRole": False,
                     "settingsRole": False, "downloadRole": True, "uploadRole": False,
                     "playlistRole": True, "coverArtRole": True, "commentRole": False,
                     "podcastRole": False, "streamRole": True, "jukeboxRole": False,
                     "shareRole": False, "videoConversionRole": False,
                     "folder": [f["id"] for f in _music_folders(ctx)],
                     "soulsyncCanRequest": bool(may_get)}}


def _music_folders(ctx) -> List[Dict[str, Any]]:
    from core.subsonic.friends import folder_of
    return [{"id": MUSIC_FOLDER_ID, "name": "Music"},
            *({"id": folder_of(f["id"]), "name": f["name"]} for f in ctx.friends.every)]


@method("getMusicFolders")
def get_music_folders(ctx):
    return {"musicFolders": {"musicFolder": _music_folders(ctx)}}


@method("getBookmarks")
def get_bookmarks(ctx):
    return {"bookmarks": {}}


@method("getPodcasts")
def get_podcasts(ctx):
    return {"podcasts": {}}


@method("getNewestPodcasts")
def get_newest_podcasts(ctx):
    return {"newestPodcasts": {}}


@method("getInternetRadioStations")
def get_radio_stations(ctx):
    return {"internetRadioStations": {}}


@method("getShares")
def get_shares(ctx):
    return {"shares": {}}


# ── browsing ─────────────────────────────────────────────────────────────

def _last_modified(ctx) -> int:
    """changes when a file does: the snapshot's files counter."""
    return int(ctx.lib.snap().version or 0) + ctx.friends.count("songs")


def _artist_index(ctx) -> List[Dict[str, Any]]:
    return ctx.friends.index(ctx.lib.artist_index() if ctx.friends.ours else [])


@method("getArtists")
def get_artists(ctx):
    return {"artists": {"ignoredArticles": " ".join(L.IGNORED_ARTICLES), "index": _artist_index(ctx)}}


@method("getIndexes")
def get_indexes(ctx):
    index = []
    for group in _artist_index(ctx):
        index.append({"name": group["name"], "artist": [
            {"id": a["id"], "name": a["name"], "starred": a.get("starred"), "userRating": a.get("userRating"),
             "coverArt": a["coverArt"], "albumCount": a["albumCount"]} for a in group["artist"]]})
    return {"indexes": {"lastModified": _last_modified(ctx), "ignoredArticles": " ".join(L.IGNORED_ARTICLES),
                        "index": index}}


def _catalogue_on(ctx) -> bool:
    """#2564: artists and albums you don't own, for a profile that may get
    unowned songs at all"""
    from core.subsonic import catalogue as C
    return C.enabled(_cfg) and _otf_on(ctx)


# one deadline for finding a library artist on deezer: the chain below can
# ask up to ten things, each with its own timeout on a three-worker pool
LIBRARY_ARTIST_BUDGET_S = 8.0


def _library_artist_catalogue(ctx, aid: int, name: str) -> Optional[Dict[str, Any]]:
    """the catalogue's row for a library artist: by the deezer id it has,
    else what was found before while that's fresh, else by its name, the
    other names it goes by, its albums' deezer ids, its albums' titles. by
    name only, an artist deezer spells another way (彩糸乃七 / Saishinonana)
    got none of their releases you don't own (#2754).

    what's found is remembered, and so is "not on deezer", each with when it
    was checked: an artist deezer doesn't have isn't asked about on every
    page view. a search that failed or ran out of time remembers nothing"""
    from core.subsonic import catalogue as C
    row = ctx.conn.execute("SELECT name, external_ids, aliases FROM lib2_artists WHERE id = ?",
                           (int(aid),)).fetchone()
    name = name or (row["name"] if row else "")
    deezer = _json(row["external_ids"]).get("deezer") if row else None
    if deezer:
        return C.artist_for_provider_id(ctx.db, deezer, name)
    link = C.library_link(ctx.db, aid)
    if link and link["fresh"]:
        return link["row"]
    budget = C.Budget(LIBRARY_ARTIST_BUDGET_S)
    found, via = C.find_artist(ctx.db, name, budget), "name"
    aliases = _alias_names(row["aliases"])[:3] if row else []
    for alias in aliases:
        if found:
            break
        found, via = C.find_artist(ctx.db, alias, budget), "alias"
    if not found and row:
        albums = ctx.conn.execute(
            "SELECT title, COALESCE(NULLIF(expected_track_count, 0), NULLIF(track_count, 0), "
            " (SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id = lib2_albums.id)) AS n, "
            "json_extract(external_ids, '$.deezer') AS deezer FROM lib2_albums "
            "WHERE primary_artist_id = ? ORDER BY (album_type = 'album') DESC, year DESC LIMIT 3",
            (int(aid),)).fetchall()
        for al in albums:
            if al["deezer"]:
                found, via = C.artist_by_album_id(ctx.db, al["deezer"], budget), "album_id"
                if found:
                    break
        if not found and albums:
            found, via = C.artist_by_albums(ctx.db, [(al["title"], int(al["n"] or 0)) for al in albums],
                                            [name, *aliases], budget), "titles"
    if found:
        C.save_link(ctx.db, aid, found, via)
        return found
    if not budget.failed:
        C.save_link(ctx.db, aid, None, "none")      # looked everywhere: not there
        return None
    # deezer didn't answer: nothing new is known, the old link stands
    return (link or {}).get("row")


def _lib2_artists_by_deezer_sql(n: int) -> str:
    """library artists by deezer id, on the external_ids expression index
    (idx_lib2_artists_ext_deezer): the same expression text or sqlite reads
    every artist, on every search. a number in the JSON compares as text"""
    from core.library2.provider_ids import external_id_sql
    expr = external_id_sql("external_ids", "deezer")
    return f"SELECT id, {expr} FROM lib2_artists WHERE {expr} IN ({','.join('?' for _ in range(n))})"


def _alias_names(raw: Any) -> List[str]:
    """lib2_artists.aliases: a JSON list of names or {name} dicts"""
    out: List[str] = []
    for a in _json_list(raw):
        name = str((a.get("name") if isinstance(a, dict) else a) or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def _json_list(raw: Any) -> List[Any]:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _catalogue_artist_page(ctx, row: Dict[str, Any], *, artist_id: Optional[str] = None,
                           skip: Optional[set] = None) -> List[Dict[str, Any]]:
    from core.subsonic import catalogue as C
    albums = C.releases(ctx.db, row, skip=skip or set(), artist_id=artist_id)
    for a in albums:
        n = int(a["id"].split("-", 1)[1])
        if ctx.lib.starred.get((C.XALBUM, n)):
            a["starred"] = ctx.lib.starred[(C.XALBUM, n)]
    return albums


@method("getArtist")
def get_artist(ctx):
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, aid = L.parse_id(_required("id"), L.ARTIST, C.XARTIST, F.ARTIST)
    if kind == F.ARTIST:
        there = ctx.friends.artist(aid)
        if there is None:
            raise R.not_found("Artist")
        return {"artist": there}
    if kind == C.XARTIST:
        # #2564: an artist you don't own: their releases from the catalogue
        row = C.get(ctx.db, "artist", aid) if _catalogue_on(ctx) else None
        if not row:
            raise R.not_found("Artist")
        albums = _catalogue_artist_page(ctx, row)
        artist = C.artist_id3(row, len(albums))
        artist["album"] = albums
        if ctx.lib.starred.get((C.XARTIST, aid)):
            artist["starred"] = ctx.lib.starred[(C.XARTIST, aid)]
        return {"artist": artist}
    try:
        info = ctx.lib.artist_row(aid)
        # their own albums, then the ones they're credited on (apps show those
        # under "appears on"), so a collab stays on their page (#2512)
        album_ids = ctx.lib.artist_page_album_ids(aid)
    except R.SubsonicError:
        # a watchlist artist, a discography release's artist: nothing you can
        # play yet, so the catalogue's page under the library's id (#2564).
        # a wished-for artist has its row, so it's having nothing this
        # profile can see that sends them here, not a missing row (#2883)
        if not _catalogue_on(ctx):
            raise
        named = ctx.conn.execute("SELECT name FROM lib2_artists WHERE id = ?", (int(aid),)).fetchone()
        row = _library_artist_catalogue(ctx, aid, named["name"] if named else "") if named else None
        if not row:
            raise
        albums = _catalogue_artist_page(ctx, row, artist_id=L.sid(L.ARTIST, aid))
        artist = {**C.artist_id3(row, len(albums)), "id": L.sid(L.ARTIST, aid), "album": albums}
        return {"artist": artist}
    artist = ctx.lib.artist_id3(aid, info)
    artist["album"] = ctx.lib.albums(album_ids) + ctx.friends.by_artist(artist.get("name") or "")
    if _catalogue_on(ctx):
        # #2564: then the releases you don't own, never one you have
        row = _library_artist_catalogue(ctx, aid, artist.get("name") or "")
        if row:
            have = {C._norm(a.get("name")) for a in artist["album"]}
            artist["album"] += _catalogue_artist_page(ctx, row, artist_id=artist["id"], skip=have)
    artist["albumCount"] = len(artist["album"])
    return {"artist": artist}


# how a title goes on when a guest is written into it, as ranges the index can walk
_GUEST_AFTER = ((" (f", " (g"), (" [f", " [g"), (" f", " g"))


def _owned_song_by_name(ctx, title: str, artist: str, duration_ms: int = 0) -> Optional[int]:
    """a song you have with this title by this artist (any release), else None.
    on the title's index, then the artist checked here"""
    from core.library2.song_search import fold
    from core.matching.artist_credit import tokens
    from core.matching.recording_length import durations_compatible
    from core.musicbrainz_service import strip_featuring_credit
    from core.subsonic.on_the_fly import lead_artist
    want, lead = fold(artist), fold(lead_artist(artist))
    if not title or not want:
        return None
    # the guest is written into the title by one of the two and only credited by
    # the other: "side by side (feat. FUWAMOCO)" is "side by side" (#3132). the
    # version stays ("... (Instrumental)" is "side by side (Instrumental)")
    bare = strip_featuring_credit(title) or title
    titles = list(dict.fromkeys((title, bare)))
    song = re.split(r"\s*[(\[]", bare)[0] or bare       # the guest stands before the version
    guest = " OR ".join("(LOWER(t.title) >= LOWER(?) || ? AND LOWER(t.title) < LOWER(?) || ?)" for _ in _GUEST_AFTER)
    said = [x for a, b in _GUEST_AFTER for x in (song, a, song, b)]
    rows = ctx.conn.execute(
        "SELECT t.id, COALESCE(NULLIF(t.track_artist, ''), ar.name), t.duration, t.title FROM lib2_tracks t "
        "JOIN lib2_albums al ON al.id = t.album_id LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
        f"WHERE (LOWER(t.title) IN ({', '.join('LOWER(?)' for _ in titles)}) OR {guest}) "
        f"AND {L.owned_track_sql('t')}{ctx.lib._hidden('t', 'al')} LIMIT 500",      # a big library has hundreds of an "Intro"
        [*titles, *said]).fetchall()
    same = {fold(t) for t in titles}
    for tid, name, length, mine in rows:
        if fold(mine) not in same and fold(strip_featuring_credit(mine or "")) not in same:
            continue
        # same title, a different song (an Intro on another album, #2574): the
        # length has to agree too
        if not durations_compatible(length, duration_ms):
            continue
        if want in fold(name or "") or lead and lead in map(fold, tokens(name)[0]):
            return int(tid)
    return None


def _catalogue_album_songs(ctx, row: Dict[str, Any], album: Dict[str, Any]) -> List[Dict[str, Any]]:
    """an unowned album's tracklist: a song you have plays from your copy,
    the rest on the fly, all linked to this album (#2564)"""
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    tracks = C.tracklist(ctx.db, row)
    # a single's own page came with them: its date, its genres (#3162)
    row = C.get(ctx.db, "album", int(row["id"])) or row
    album.update(C.album_id3(row, album.get("artistId")))
    year = album.get("year")
    songs = []
    for t in tracks:
        owned = _owned_song_by_name(ctx, t["title"], t["artist"], t.get("duration_ms") or 0)
        if owned is not None:
            mine = ctx.lib.songs([owned])
            if mine:
                songs.append(mine[0])
                continue
        otf = OTF.register_track(
            ctx.db, title=t["title"], artist=", ".join(OTF.artist_names(t.get("artists"))) or t["artist"],
            artists=t.get("artists"), album=row["name"],
            duration_ms=int(t.get("duration_ms") or 0), provider=C.PROVIDER,
            provider_id=t.get("provider_id") or None, track_number=t.get("track"),
            disc_number=t.get("disc") or 1, release_year=year, cover_url=row.get("image_url"),
            ext_album_id=int(row["id"]))
        songs.append(_in_album(OTF.to_subsonic_song(otf), album))
    return songs


def _catalogue_album(ctx, n: int, *, opened: bool = False) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(row, album dict without songs) for xal-<n>, or not found. ``opened``:
    it's this album's own page, worth one question for a missing date. a
    list of songs isn't, that would be one per song (#3122)"""
    from core.subsonic import catalogue as C
    row = C.get(ctx.db, "album", n) if _catalogue_on(ctx) else None
    if not row:
        raise R.not_found("Album")
    if opened:
        row = C.with_date(ctx.db, row)
    artist_id = None
    if row.get("artist_provider_id"):
        # read, filed only the first time: an answer listing songs
        # shouldn't write a row per song (#2753)
        arow = (C.find(ctx.db, "artist", row["artist_provider_id"])
                or C.artist_for_provider_id(ctx.db, row["artist_provider_id"], row.get("artist_name") or ""))
        lib_ids = _library_ids_for(ctx, row.get("artist_name") or "")
        artist_id = (L.sid(L.ARTIST, lib_ids["artist_id"]) if lib_ids.get("artist_id")
                     else "%s-%s" % (C.XARTIST, arow["id"]))
    album = C.album_id3(row, artist_id)
    if ctx.lib.starred.get((C.XALBUM, n)):
        album["starred"] = ctx.lib.starred[(C.XALBUM, n)]
    return row, album


def _library_ids_for(ctx, artist_name: str) -> Dict[str, int]:
    from core.subsonic import on_the_fly as OTF
    try:
        return OTF.lookup_library_ids(ctx.conn, artist_name)
    except Exception:  # noqa: BLE001
        return {}


def _missing_album_songs(ctx, album_id: int, album: Dict[str, Any]) -> List[Dict[str, Any]]:
    """#2563: the album's tracks SoulSync knows but has no file for (the
    rows a tracklist resolve stores), as on-the-fly songs of this album. the
    Missing list's rule picks them (core/library2/wanted_views)"""
    from core.library2.wanted_views import missing_album_tracks
    from core.subsonic import on_the_fly as OTF
    cover = ctx.conn.execute("SELECT image_url FROM lib2_albums WHERE id = ?", (int(album_id),)).fetchone()
    out = []
    for r in missing_album_tracks(ctx.conn, album_id):
        credits = [n for (n,) in ctx.conn.execute(
            "SELECT ar.name FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id = ta.artist_id "
            " WHERE ta.track_id = ? AND ta.role IN ('primary', 'featured') "
            " ORDER BY ta.role = 'featured', ta.position", (r["id"],)) if n]   # guests too (#3118)
        artist = ", ".join(credits) or (r.get("track_artist") or "").strip() or album.get("artist") or ""
        otf = OTF.register_track(
            ctx.db, title=r["title"], artist=artist, album=album.get("name") or "",
            duration_ms=int(r.get("duration") or 0), spotify_id=r.get("spotify_id") or None,
            track_number=r.get("track_number"), disc_number=r.get("disc_number") or 1,
            release_year=album.get("year"), cover_url=(cover["image_url"] if cover else None) or None,
            artists=credits or None, lib2_track_id=int(r["id"]))
        out.append(_in_album(OTF.to_subsonic_song(otf), album))
    return out


def _in_album(song: Dict[str, Any], album: Dict[str, Any]) -> Dict[str, Any]:
    """an on-the-fly song linked to its library album and artist"""
    song.update({"albumId": album["id"], "parent": album["id"]})
    if album.get("coverArt"):
        song["coverArt"] = album["coverArt"]
    if album.get("artistId"):
        song["artistId"] = album["artistId"]
    if album.get("genre") and not song.get("genre"):
        song["genre"], song["genres"] = album["genre"], album.get("genres") or [{"name": album["genre"]}]
    return song


@method("getAlbum")
def get_album(ctx):
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, aid = L.parse_id(_required("id"), L.ALBUM, C.XALBUM, F.ALBUM)
    if kind == F.ALBUM:
        there = ctx.friends.album(aid, ctx.lib.songs)
        if there is None:
            raise R.not_found("Album")
        return {"album": there}
    if kind == C.XALBUM:
        # #2564: an album you don't own, its full tracklist on the fly
        row, album = _catalogue_album(ctx, aid, opened=True)
        songs = _catalogue_album_songs(ctx, row, album)
        album["songCount"], album["duration"] = len(songs), sum(int(s.get("duration") or 0) for s in songs)
        album["song"] = songs
        return {"album": album}
    row, songs = ctx.lib.album(aid)
    album = ctx.lib.album_id3(row)
    # #2563: the album's missing tracks, playable on the fly, when the profile
    # streams on the fly at all. album lists keep counting owned tracks
    if _cfg("music_apps.show_missing_album_tracks", False) and _otf_on(ctx):
        missing = _missing_album_songs(ctx, aid, album)
        if missing:
            songs = sorted(songs + missing,
                           key=lambda s: (s.get("discNumber") or 1, s.get("track") or 0))
            album["songCount"] = len(songs)
            album["duration"] = sum(int(s.get("duration") or 0) for s in songs)
    album["song"] = songs
    return {"album": album}


def _otf_album(ctx, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """the library album an on-the-fly row is a missing slot of, or None"""
    tid = row.get("lib2_track_id")
    if not tid:
        return None
    try:
        found = ctx.conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (int(tid),)).fetchone()
        if not found:
            return None
        album_row, _songs = ctx.lib.album(int(found["album_id"]))
        return ctx.lib.album_id3(album_row)
    except Exception:  # noqa: BLE001 - the song plays without its album link
        return None


@method("getSong")
def get_song(ctx):
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    kind, tid = L.parse_id(_required("id"), L.TRACK, L.OTF)
    if kind == L.OTF:
        row = OTF.get_track(ctx.db, tid)
        if not row:
            raise R.not_found("Song")
        if _catalogue_on(ctx):          # somebody looks at this one song: worth asking who's on it (#3162)
            row = OTF.learn_artists(ctx.db, row, C.Budget(1.0))
        return {"song": _otf_song(ctx, row)}
    return {"song": ctx.lib.song(tid)}


def _otf_song(ctx, row: Dict[str, Any]) -> Dict[str, Any]:
    """an on-the-fly song with its album link, as getSong answers it. an
    album read once per request, however many of its songs are listed"""
    from core.subsonic import on_the_fly as OTF
    song = OTF.to_subsonic_song(row)
    there = ctx.friends.links([row])[0]
    if there:
        return {**song, **there}
    seen = ctx.__dict__.setdefault("_otf_albums", {})
    key = (row.get("lib2_track_id"), row.get("ext_album_id"))
    if key not in seen:
        album = _otf_album(ctx, row)
        if album is None and row.get("ext_album_id"):
            # a song of an album you don't own keeps its link (#2564)
            try:
                album = _catalogue_album(ctx, int(row["ext_album_id"]))[1]
            except R.SubsonicError:
                album = None
        seen[key] = album
    album = seen[key]
    return _in_album(song, dict(album)) if album else song


@method("getMusicDirectory")
def get_music_directory(ctx):
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, n = L.parse_id(_required("id"), L.ARTIST, L.ALBUM, C.XARTIST, C.XALBUM, F.ARTIST, F.ALBUM)
    if kind in (C.XARTIST, F.ARTIST):
        page = get_artist(ctx)["artist"]
        return {"directory": {"id": page["id"], "parent": str(MUSIC_FOLDER_ID), "name": page["name"],
                              "starred": page.get("starred"), "child": page.get("album") or []}}
    if kind in (C.XALBUM, F.ALBUM):
        album = get_album(ctx)["album"]
        return {"directory": {"id": album["id"], "parent": album.get("artistId"), "name": album["name"],
                              "starred": album.get("starred"), "child": album.get("song") or []}}
    if kind == L.ARTIST:
        info = ctx.lib.artist_row(n)
        children = (ctx.lib.albums(ctx.lib.artist_album_ids(n), as_dir=True)
                    + [{**a, "isDir": True} for a in ctx.friends.by_artist(info.get("name") or "")])
        return {"directory": {"id": L.sid(L.ARTIST, n), "parent": str(MUSIC_FOLDER_ID), "name": info.get("name") or "",
                              "starred": ctx.lib.starred.get((L.ARTIST, n)), "child": children}}
    row, songs = ctx.lib.album(n)
    album = ctx.lib.album_id3(row)
    return {"directory": {"id": album["id"], "parent": album.get("artistId"), "name": album["name"],
                          "starred": album.get("starred"), "userRating": album.get("userRating"),
                          "playCount": album.get("playCount"), "child": songs}}


@method("getGenres")
def get_genres(ctx):
    return {"genres": {"genre": ctx.lib.genres()}}


# ── lists ────────────────────────────────────────────────────────────────

def _ranked_albums(ctx, kind: str) -> Optional[List[int]]:
    if kind == "starred":
        from core.subsonic import store as S
        return [int(r["item_id"]) for r in S.stars(ctx.db, ctx.profile_id) if r["kind"] == L.ALBUM]
    if kind == "highest":
        from core.subsonic import store as S
        return [int(r["item_id"]) for r in S.ratings(ctx.db, ctx.profile_id) if r["kind"] == L.ALBUM]
    if kind in ("frequent", "recent"):
        from core.listening_scope import listening_owner, stats_owner_clause
        owner = listening_owner(ctx.db, ctx.profile_id)
        order = "COUNT(*) DESC" if kind == "frequent" else "MAX(lh.played_at) DESC"
        rows = ctx.conn.execute(
            "SELECT t.album_id FROM listening_history lh JOIN lib2_tracks t ON t.id = lh.lib2_track_id "
            f"WHERE lh.lib2_track_id IS NOT NULL AND {stats_owner_clause(owner, 'lh')} "
            f"GROUP BY t.album_id ORDER BY {order} LIMIT 2000").fetchall()
        return [int(r[0]) for r in rows]
    return None


def _album_list(ctx, *, as_dir: bool = False):
    kind = _required("type")
    size = _int("size", 10, 0, MAX_LIST)
    offset = _int("offset", 0)
    if kind == "byYear" and (_one("fromYear") is None or _one("toYear") is None):
        raise R.missing("fromYear" if _one("fromYear") is None else "toYear")
    if kind == "byGenre" and _one("genre") is None:
        raise R.missing("genre")

    def ours(size, offset):
        return ctx.lib.album_list(kind, size=size, offset=offset, from_year=_one("fromYear"), to_year=_one("toYear"),
                                  genre=_one("genre") or "", ranked=ranked)
    ranked = _ranked_albums(ctx, kind)
    ids = ours(size, offset) if ctx.friends.ours else []
    albums = ctx.lib.albums(ids, as_dir=as_dir)
    # the friends' after ours, in the lists that go through everything
    if len(ids) < size and ctx.friends.friends and kind in ("alphabeticalByName", "alphabeticalByArtist", "newest"):
        before = len(ours(10 ** 9, 0)) if offset and not ids and ctx.friends.ours else offset if ids else 0
        albums += ctx.friends.after("albums", skip=max(0, offset - before) if not ids else 0, limit=size - len(ids),
                                    as_dir=as_dir)
    return albums


@method("getAlbumList")
def get_album_list(ctx):
    return {"albumList": {"album": _album_list(ctx, as_dir=True)}}


@method("getAlbumList2")
def get_album_list2(ctx):
    return {"albumList2": {"album": _album_list(ctx)}}


@method("getRandomSongs")
def get_random_songs(ctx):
    genre = _one("genre") or ""
    size, theirs = _int("size", 10, 0, MAX_LIST), []
    if ctx.friends.friends and not genre and not _one("fromYear") and not _one("toYear"):
        # as many of theirs as there are among all of it
        there, here = ctx.friends.count("songs"), sum(a.songs for a in ctx.lib.snap().albums) if ctx.friends.ours else 0
        theirs = ctx.friends.random(round(size * there / (there + here)) if there else 0)
    ids = ctx.lib.random_songs(size - len(theirs), genre=genre,
                               from_year=_one("fromYear"), to_year=_one("toYear")) if ctx.friends.ours else []
    songs = ctx.lib.songs(ids)
    # #2332: a client's shuffle leaves holiday songs out of season, unless it
    # asked for a holiday genre
    from core.holiday_music import filter_tracks, genres_say_holiday
    if not genres_say_holiday([genre]):
        songs = filter_tracks(songs, database=ctx.db)
    if theirs:
        import random
        songs = random.sample(songs + theirs, len(songs) + len(theirs))
    return {"randomSongs": {"song": songs}}


@method("getSongsByGenre")
def get_songs_by_genre(ctx):
    ids = ctx.lib.genre_songs(_required("genre"), _int("offset", 0), _int("count", 10, 0, MAX_LIST))
    return {"songsByGenre": {"song": ctx.lib.songs(ids)}}


# ── search ───────────────────────────────────────────────────────────────

def _search(ctx):
    if not ctx.friends.ours:
        return [], [], []
    q = _one("query", "") or ""
    return ctx.lib.search(q, artist_count=_int("artistCount", 20, 0, MAX_LIST), artist_offset=_int("artistOffset", 0),
                          album_count=_int("albumCount", 20, 0, MAX_LIST), album_offset=_int("albumOffset", 0),
                          song_count=_int("songCount", 20, 0, MAX_LIST), song_offset=_int("songOffset", 0))


# apps that scrobble (device + client name). for them an on-the-fly song's
# play counts at the scrobble, never at the stream start: an app that loads
# the next song early (feishin keeps it in a second player) started the
# stream long before the song played, and a song skipped twice was counted
# twice and sent to the wishlist (#2439). kept across restarts
_SCROBBLER_KEY = "subsonic_scrobbling_clients"
_scrobblers: Optional[set] = None
_scrobblers_lock = threading.Lock()


def _client_key(ctx) -> str:
    # query or form: feishin sends every call, the scrobble too, as a form
    # POST, so the client name was never in request.args (#2440)
    return "%s:%s" % (int((ctx.device or {}).get("id") or 0), (_one("c") or "").strip().lower())


def _known_scrobblers(ctx) -> set:
    global _scrobblers
    with _scrobblers_lock:
        if _scrobblers is None:
            try:
                _scrobblers = set(json.loads(ctx.db.get_metadata(_SCROBBLER_KEY) or "[]"))
            except Exception:  # noqa: BLE001 - none known: count at the stream start
                _scrobblers = set()
        return _scrobblers


def _mark_scrobbler(ctx) -> None:
    key = _client_key(ctx)
    known = _known_scrobblers(ctx)
    if key in known:
        return
    with _scrobblers_lock:
        known.add(key)
        try:
            ctx.db.set_metadata(_SCROBBLER_KEY, json.dumps(sorted(known)))
        except Exception:  # noqa: BLE001 - kept for this run at least
            logger.debug("couldn't keep the scrobbling client", exc_info=True)


def _counts_at_stream_start(ctx) -> bool:
    """an on-the-fly play counts when the stream starts only for an app that
    never scrobbles; a scrobbling app's play counts at its scrobble (#2439)"""
    return _client_key(ctx) not in _known_scrobblers(ctx)


def _otf_on(ctx) -> bool:
    """unowned songs for this request: the on-the-fly switch is on, and this
    profile may have music at all (#2436). a profile that hides explicit songs
    (a kid's) gets none either: an on-the-fly song's explicit flag isn't known"""
    from core.subsonic import on_the_fly as OTF
    if not OTF.enabled(_cfg) or getattr(ctx, "hide_explicit", False):
        return False
    try:
        from core.permission_store import music_rights
        profile = ctx.db.get_profile(ctx.profile_id) or {}
        return ((music_rights(ctx.db, profile) or {}).get("mode") or "none") != "none"
    except Exception:  # noqa: BLE001 - can't tell: off, the safe side
        return False


def _unowned_skip(ctx, kind: str, offset: int, on_page: int) -> int:
    """how many unowned hits earlier pages showed: the library's come first,
    so a page past them starts where its total ends. an app pages in small
    steps (feishin's quick search asks 4 at a time) and stopped at the first
    page that had no library hits left (#2867)"""
    if offset <= 0 or on_page > 0:
        return 0
    counts = {"artist": 0, "album": 0, "song": 0}
    counts[kind] = min(offset, MAX_LIST)
    found = ctx.lib.search(_one("query", "") or "", artist_count=counts["artist"], artist_offset=0,
                           album_count=counts["album"], album_offset=0,
                           song_count=counts["song"], song_offset=0)
    return max(0, offset - len(found[("artist", "album", "song").index(kind)]))


_LINKED_A_PAGE = 100


def _friends_hits(ctx, kind: str, on_page: int, *, as_dir: bool = False) -> Tuple[List[Dict[str, Any]], int]:
    """what the friends have of a search, after ours and before what nobody
    here has, and how many of that earlier pages showed already"""
    want = _int(f"{kind}Count", 20, 0, MAX_LIST) - on_page
    offset = _int(f"{kind}Offset", 0)
    past = 0
    if want > 0 and offset and not on_page:
        past = _unowned_skip(ctx, kind, offset, on_page) if ctx.friends.ours else offset
    if want <= 0 or not ctx.friends.friends:
        return [], past
    q = (_one("query", "") or "").strip().strip('"')
    hits = ctx.friends.after(f"{kind}s", skip=past, limit=want, search=q, as_dir=as_dir)
    return hits, max(0, past - ctx.friends.count(f"{kind}s", q)) if past else 0


def _search_songs(ctx, songs: List[int]) -> List[Dict[str, Any]]:
    from core.subsonic import on_the_fly as OTF
    owned = ctx.lib.songs(songs)
    theirs, skip = _friends_hits(ctx, "song", len(owned))
    owned += theirs
    if not _otf_on(ctx) or not ctx.friends.ours:
        return owned
    q = (_one("query", "") or "").strip()
    song_count = _int("songCount", 20, 0, MAX_LIST)
    if not q or len(owned) >= song_count:
        return owned
    owned_pairs = {(str(s.get("artist") or "").lower(), str(s.get("title") or "").lower()) for s in owned}
    extra = OTF.search_unowned(
        ctx.conn, ctx.db, q, limit=skip + song_count - len(owned),
        owned_pairs=owned_pairs, external_search=_hooks.get("otf_search"),
        profile_id=ctx.profile_id, skip=skip,
    )
    if _catalogue_on(ctx):
        # a page. an app that asks for 500 only counts them (#3124): the rest
        # get their album when their page is asked for
        extra = _link_catalogue_albums(ctx, extra[:_LINKED_A_PAGE]) + extra[_LINKED_A_PAGE:]
    return owned + extra


# how long a search waits for the albums of its songs, all of them together
_LINK_ALBUMS_S = 2.0


def _link_catalogue_albums(ctx, songs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the songs of one answer, each linked to its catalogue album. asked for
    together and waited for together (#3136): one after another, six seconds
    each, a slow deezer held a search of four songs for sixteen. what comes
    late is there for the next search"""
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    rows = {}
    for song in songs:
        if not song.get("albumId") and song.get("album") and song.get("artist"):
            try:
                rows[song["id"]] = OTF.get_track(ctx.db, L.parse_id(str(song.get("id") or ""), L.OTF)[1])
            except Exception:  # noqa: BLE001 - the song still plays without the link
                logger.debug("no row for a searched song", exc_info=True)
    if not rows:
        return songs
    people = {sid: OTF.row_artists(row) if row else None for sid, row in rows.items()}
    C.look_ahead_for_albums((s["artist"], s["album"], people[s["id"]]) for s in songs if s.get("id") in rows)
    budget = C.Budget(_LINK_ALBUMS_S)
    return [_link_catalogue_album(ctx, s, people[s["id"]], budget) if s.get("id") in rows else s for s in songs]


def _link_catalogue_album(ctx, song: Dict[str, Any], artists: Optional[List[str]], budget) -> Dict[str, Any]:
    """a searched song with no library album to link to: its catalogue album
    (and that album's artist), like a tracklist song (#2574). ``artists``:
    every credited one, a collab's album is its main artist's (#2754). no match
    leaves the song as it was"""
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    try:
        _kind, otf_id = L.parse_id(str(song.get("id") or ""), L.OTF)
        row = C.find_album(ctx.db, song["artist"], song["album"], artists=artists, budget=budget)
        if not row:
            return song
        OTF.link_ext_album(ctx.db, otf_id, int(row["id"]))
        album = _catalogue_album(ctx, int(row["id"]))[1]
    except Exception:  # noqa: BLE001 - the song still plays without the link
        logger.debug("no catalogue album for a searched song", exc_info=True)
        return song
    keep = song.get("artistId")
    _in_album(song, album)
    if keep:
        song["artistId"] = keep     # the library's artist when it has one
    return song


def _search_catalogue(ctx, artist_list: List[Dict[str, Any]], album_list: List[Dict[str, Any]], *, as_dir: bool = False):
    """the friends' artists and albums after the library's (#3121), and the
    catalogue's after those"""
    artists, skip_artists = _friends_hits(ctx, "artist", len(artist_list))
    albums, skip_albums = _friends_hits(ctx, "album", len(album_list), as_dir=as_dir)
    more = _catalogue_hits(ctx, artist_list + artists, album_list + albums, skip_artists, skip_albums)
    return artists + more[0], albums + more[1]


def _catalogue_hits(ctx, artist_list: List[Dict[str, Any]], album_list: List[Dict[str, Any]],
                    skip_artists: int, skip_albums: int):
    """#2564: the catalogue's artists and albums, never one the library has"""
    from core.subsonic import catalogue as C
    if not _catalogue_on(ctx) or not ctx.friends.ours:
        return [], []
    want_artists = _int("artistCount", 20, 0, MAX_LIST) - len(artist_list)
    want_albums = _int("albumCount", 20, 0, MAX_LIST) - len(album_list)
    if want_artists <= 0 and want_albums <= 0:
        return [], []
    # a later page carries on where the earlier ones stopped (#2867)
    skip_artists, skip_albums = skip_artists if want_artists > 0 else 0, skip_albums if want_albums > 0 else 0
    snap = ctx.lib.snap()
    # and never one a friend has, which plays
    owned_artists = {C._norm(m.get("name")) for m in snap.artists.values()} | {C._norm(a.get("name")) for a in artist_list}
    owned_albums = {(C._norm(a.artist), C._norm(a.title)) for a in snap.albums} | {
        (C._norm(a.get("artist")), C._norm(a.get("name"))) for a in album_list}
    listed = {a.get("id") for a in artist_list}

    def library_artists(pids: List[str]) -> Dict[str, Dict[str, Any]]:
        # a deezer artist that is a library artist under another name
        # (#2754): by the deezer id the library has, or the link found before
        by_pid = C.library_links(ctx.db, pids)
        for r in ctx.conn.execute(_lib2_artists_by_deezer_sql(len(pids)), pids).fetchall():
            by_pid[str(r[1])] = int(r[0])
        out: Dict[str, Dict[str, Any]] = {}
        for pid, aid in by_pid.items():
            if aid not in snap.artists:
                continue            # not one this profile sees: deezer's stays
            entry = ctx.lib.artist_id3(aid, snap=snap)
            name = C._norm(entry.get("name"))
            out[pid] = {"entry": None if entry["id"] in listed else entry, "artist_id": entry["id"],
                        "titles": {t for a, t in owned_albums if a == name}}
        return out

    artist_by_name = {C._norm(m.get("name")): aid for aid, m in snap.artists.items()}
    album_by_key = {(C._norm(a.artist), C._norm(a.title)): a.id for a in snap.albums}
    listed_albums = {a.get("id") for a in album_list}

    def owned_entry(kind: str, key: Any) -> Optional[Dict[str, Any]]:
        # what the library has of a hit, unless its own search listed it: a
        # query in another script found deezer's spelling (#2868)
        if kind == "artist" and key in artist_by_name:
            entry = ctx.lib.artist_id3(artist_by_name[key], snap=snap)
            return None if entry["id"] in listed else entry
        if kind == "album" and key in album_by_key:
            entry = (ctx.lib.albums([album_by_key[key]]) or [None])[0]
            return None if not entry or entry["id"] in listed_albums else entry
        return None

    artists, albums = C.search(ctx.db, _one("query", "") or "",
                               artist_count=max(0, want_artists) and skip_artists + want_artists,
                               album_count=max(0, want_albums) and skip_albums + want_albums,
                               owned_artists=owned_artists, owned_albums=owned_albums,
                               library_artists=library_artists, owned_entry=owned_entry)
    return artists[skip_artists:], albums[skip_albums:]


@method("search3")
def search3(ctx):
    artists, albums, songs = _search(ctx)
    snap = ctx.lib.snap()           # one snapshot for the whole answer (#2512)
    artist_list = [ctx.lib.artist_id3(a, snap=snap) for a in artists]
    album_list = ctx.lib.albums(albums)
    more_artists, more_albums = _search_catalogue(ctx, artist_list, album_list)
    return {"searchResult3": {"artist": artist_list + more_artists,
                              "album": album_list + more_albums, "song": _search_songs(ctx, songs)}}


@method("search2")
def search2(ctx):
    artists, albums, songs = _search(ctx)
    snap = ctx.lib.snap()
    artist_list = [{"id": L.sid(L.ARTIST, a), "name": ctx.lib.artist_id3(a, snap=snap)["name"],
                    "starred": ctx.lib.starred.get((L.ARTIST, a))} for a in artists]
    album_list = ctx.lib.albums(albums, as_dir=True)
    more_artists, more_albums = _search_catalogue(ctx, artist_list, album_list, as_dir=True)
    return {"searchResult2": {
        "artist": artist_list + [{"id": a["id"], "name": a["name"]} for a in more_artists],
        "album": album_list + more_albums, "song": _search_songs(ctx, songs)}}


# ── stars and ratings ────────────────────────────────────────────────────

_liked_cache: Dict[tuple, Any] = {}
_liked_lock = threading.Lock()


def _liked_rows(ctx):
    from core.playlists.user_playlists import liked_playlist
    p = liked_playlist(ctx.db, ctx.profile_id)
    return p, (ctx.db.get_mirrored_playlist_tracks(p["id"], profile_id=ctx.profile_id) if p else [])


def _playlist_track_ids(ctx, playlist: Dict[str, Any], rows: Optional[list] = None,
                        lib: Optional[L.Library] = None) -> List[tuple]:
    """[(lib2 id or None, row)] for a playlist's rows, by the library match
    identify stamped, else by name. cached per playlist version."""
    key = _playlist_version(ctx, playlist)
    with _liked_lock:
        hit = _liked_cache.get(key)
    if rows is None:
        rows = ctx.db.get_mirrored_playlist_tracks(playlist["id"], profile_id=ctx.profile_id) or []
    # the rows it was worked out for, not how many matched: a playlist with a
    # song you don't own never hit, and every request matched every row again
    if hit is not None and hit[0] == len(rows):
        return [(hit[1].get(i), r) for i, r in enumerate(rows)]
    out, ids = [], {}
    for i, r in enumerate(rows):
        tid = _row_track_id(lib or ctx.lib, r)
        if tid is not None:
            ids[i] = tid
        out.append((tid, r))
    with _liked_lock:
        if len(_liked_cache) > 500:
            _liked_cache.clear()
        _liked_cache[key] = (len(rows), ids)
    return out


def _playlist_version(ctx, playlist: Dict[str, Any]) -> tuple:
    return (ctx.profile_id, int(playlist["id"]), str(playlist.get("updated_at") or ""),
            int(playlist.get("track_count") or 0), str(ctx.scope), ctx.hide_explicit)


def _liked_otf_stars(ctx, p: Dict[str, Any], pairs: List[tuple]) -> Dict[tuple, str]:
    """{(otf, id): when liked} for the Liked Songs you don't own (#2753).
    which song each row is gets worked out once per playlist version; only a
    row whose song isn't filed yet (Liked Songs not opened since) is looked
    up again, one query for all of them"""
    from core.subsonic import on_the_fly as OTF
    key = ("otf",) + _playlist_version(ctx, p)
    with _liked_lock:
        hit = _liked_cache.get(key)
    if hit is None or hit[0] != len(pairs):
        unowned = [r for tid, r in pairs if tid is None]
        kws = _playlist_rows_otf(ctx, p, unowned)
        keyed = [(OTF.key_for(**kw), L._iso(r.get("added_at")) or "")
                 for kw, r in zip(kws, unowned, strict=True) if kw]
        hit = (len(pairs), keyed, {})
    keyed, found = hit[1], hit[2]
    missing = [k for k, _ in keyed if k not in found]
    if missing:
        found = {**found, **OTF.ids_for_keys(ctx.db, missing)}
        hit = (hit[0], keyed, found)
    with _liked_lock:
        if len(_liked_cache) > 500:
            _liked_cache.clear()
        _liked_cache[key] = hit
    now = L._iso(time.time())
    out: Dict[tuple, str] = {}
    for k, when in keyed:
        if k in found:
            out.setdefault((L.OTF, found[k]), when or now)
    return out


def _row_track_id(lib: L.Library, r) -> Optional[int]:
    extra = r.get("extra_data")
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except (TypeError, ValueError):
            extra = {}
    extra = extra if isinstance(extra, dict) else {}
    # a stamp only when it can be trusted (see stamped_tracks), else by name
    stamped = L.stamped_tracks(lib.conn, [{**r, "extra_data": extra}])[0]
    if stamped:
        return stamped
    return lib.find_track(r.get("track_name") or "", r.get("artist_name") or "", r.get("album_name") or "")


def _starred_map(ctx) -> Dict[tuple, str]:
    from core.subsonic import store as S
    out: Dict[tuple, str] = {}
    for r in S.stars(ctx.db, ctx.profile_id):
        out[(r["kind"], int(r["item_id"]))] = L._iso(r["starred_at"]) or ""
    try:
        p, rows = _liked_rows(ctx)
        if p:
            # the name lookups run on a Library without stars (it is being made)
            plain = L.Library(ctx.conn, db_key=str(getattr(ctx.db, "database_path", id(ctx.db))),
                              scope=ctx.scope, hide_explicit=ctx.hide_explicit)
            pairs = _playlist_track_ids(ctx, p, rows, lib=plain)
            for tid, r in pairs:
                if tid is not None:
                    out.setdefault((L.TRACK, tid), L._iso(r.get("added_at")) or L._iso(time.time()))
            # and the ones you don't own, as the on-the-fly songs they are
            # in a music app (#2753)
            if any(tid is None for tid, _r in pairs) and (_otf_on(ctx) or ctx.friends.every or ctx.apart):
                for k, when in _liked_otf_stars(ctx, p, pairs).items():
                    out.setdefault(k, when)
    except Exception:  # noqa: BLE001 - stars are a nicety on a list
        logger.debug("liked songs unreadable", exc_info=True)
    return out


def _ratings_map(ctx) -> Dict[tuple, int]:
    from core.subsonic import store as S
    return {(r["kind"], int(r["item_id"])): int(r["rating"]) for r in S.ratings(ctx.db, ctx.profile_id)}


def _ids(name: str) -> List[str]:
    return [v for v in _params().getlist(name) if v]


def _raw_track(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"title": row.get("title") or "", "artist": row.get("track_artist") or row.get("artist_name") or "",
            "album": row.get("album_title") or "", "duration_ms": int(row.get("duration") or 0),
            "lib2_track_id": int(row["id"])}


def _track_any(ctx, tid: int) -> Optional[Dict[str, Any]]:
    """a catalogue track whether or not this profile has its file."""
    r = ctx.conn.execute(
        "SELECT t.id, t.title, t.track_artist, t.duration, t.spotify_id, t.track_number, t.disc_number, "
        "al.title AS album_title, al.id AS album_id, al.spotify_id AS album_spotify_id, al.release_date, "
        "ar.name AS artist_name FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
        "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id = ?", (int(tid),)).fetchone()
    return dict(r) if r else None


def _want(ctx, row: Dict[str, Any]) -> str:
    """a starred song this profile doesn't have: the wishlist when it may
    get music right away, a request when it may only ask, else nothing."""
    from core.permission_store import music_rights
    profile = ctx.db.get_profile(ctx.profile_id) or {}
    mode = (music_rights(ctx.db, profile) or {}).get("mode") or "none"
    if mode == "none":
        return "none"
    artist = row.get("track_artist") or row.get("artist_name") or ""
    track_data = {
        "id": row.get("spotify_id") or "lib2:%s" % row["id"], "name": row.get("title") or "",
        "artists": [{"name": artist}], "duration_ms": int(row.get("duration") or 0),
        "track_number": row.get("track_number"), "disc_number": row.get("disc_number"),
        "album": {"id": row.get("album_spotify_id") or "lib2:%s" % row.get("album_id"),
                  "name": row.get("album_title") or "", "artists": [{"name": row.get("artist_name") or artist}],
                  "images": [], "release_date": row.get("release_date") or ""},
    }
    res = ctx.db.add_to_wishlist_detailed(spotify_track_data=track_data, failure_reason="Starred in a music app",
                                          source_type="music_app", source_info={"device": ctx.device.get("name")},
                                          profile_id=ctx.profile_id, user_initiated=True,
                                          request_approved=False)
    status = (res or {}).get("status")
    if status in ("created", "updated", "satisfied"):
        return "wishlist" if mode == "download" else "request"
    if (res or {}).get("reason") == "request_limit":
        raise R.SubsonicError(R.NOT_AUTHORIZED, "You've reached your request limit for now.")
    return "none"


def _promote_otf(ctx, row: Dict[str, Any], reason: str, *, heart: bool = False) -> str:
    """promote an appreciated on-the-fly track to the wishlist so the main
    source grabs a permanent high-quality copy. ``heart``: a star, which an
    unstar takes back when nothing else wished for the song first (#2753)"""
    from core.subsonic import on_the_fly as OTF
    OTF.mark_promoted(ctx.db, int(row["id"]))
    if not OTF.promote_wishlist(_cfg):
        return "none"
    from core.permission_store import music_rights
    profile = ctx.db.get_profile(ctx.profile_id) or {}
    mode = (music_rights(ctx.db, profile) or {}).get("mode") or "none"
    if mode == "none":
        return "none"
    # #2563: a missing slot of a library album is that track row: an admin
    # who may download wants it, the way the album page's heart does, so it
    # lands in the right album and edition. anyone else wishes, as before
    if row.get("lib2_track_id") and mode == "download" and profile.get("is_admin"):
        if _want_track_row(ctx, int(row["lib2_track_id"])):
            return "wishlist"
    # every artist of the song, not the joined display string (#2497): a
    # collab was wished for as one artist 'BABYMETAL, Electric Callboy'
    names = OTF.row_artists(row) or ["Unknown Artist"]
    album_name = row.get("album") or ""
    # a catalogue song is deezer's, names and all: the primary source's own
    # spelling keeps it under the artist the library already has (#2868).
    # the wish keeps its id, so taking the heart back still finds it
    twin_hook = _hooks.get("otf_twin")
    try:
        twin = twin_hook(row) if twin_hook else None
    except Exception:  # noqa: BLE001 - a lookup is a nicety, the heart wishes either way
        twin = None
    if twin and twin.get("artists"):
        names = twin["artists"]
        album_name = twin.get("album") or album_name
    cover = str(row.get("cover_url") or "").strip()
    provider, real_id = _otf_real_id(row)
    track_data = {
        "id": _otf_wish_id(row),
        **({"provider": provider, "source": provider} if provider and real_id else {}),
        "name": row.get("title") or "",
        "artists": [{"name": n} for n in names],
        "duration_ms": int(row.get("duration_ms") or 0),
        "track_number": row.get("track_number"),
        "disc_number": row.get("disc_number"),
        # no album id: there is none for an on-the-fly row, and the
        # placeholder 'otf-album:<n>' was saved as the album's spotify id
        # (#2497). the album groups by its name, as for any id-less album
        "album": {
            "name": album_name,
            "artists": [{"name": names[0]}],
            # the row's cover, so the new album has its picture (#2497)
            "images": [{"url": cover}] if cover else [],
            "release_date": str(row.get("release_year") or ""),
        },
    }
    source_info: Dict[str, Any] = {"device": ctx.device.get("name"), "on_the_fly": True}
    if heart:
        # a heart is what wished for it: none was there, or only a heart's.
        # anything else asking for it again (a playlist add) drops the mark
        had = ctx.db.get_wishlist_tracks(profile_id=ctx.profile_id, track_key=track_data["id"]) or []
        if all((r.get("source_info") or {}).get("heart") for r in had):
            source_info["heart"] = True
    res = ctx.db.add_to_wishlist_detailed(
        spotify_track_data=track_data, failure_reason=reason,
        source_type="music_app", source_info=source_info,
        profile_id=ctx.profile_id, user_initiated=True, request_approved=False,
    )
    status = (res or {}).get("status")
    if status in ("created", "updated", "satisfied"):
        return "wishlist" if mode == "download" else "request"
    return "none"


def _otf_real_id(row: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """(provider, id) an on-the-fly song really has, so a deezer / itunes song
    isn't wished for as a spotify id or as otf:<n> (#2435)"""
    provider = "spotify" if row.get("spotify_id") else (row.get("provider") or None)
    real_id = row.get("spotify_id") or (row.get("provider_id") if provider else None)
    return (provider, str(real_id)) if provider and real_id else (None, None)


def _otf_wish_id(row: Dict[str, Any]) -> str:
    """the id an on-the-fly song is wished for under"""
    return _otf_real_id(row)[1] or f"otf:{row['id']}"


def _withdraw_otf_wish(ctx, row: Dict[str, Any]) -> bool:
    """a heart taken back takes back the wish it made (#2753), when a heart
    is what made it: a wish that was there first, or that anything else has
    refreshed since (its source_info is theirs then), stays. a download
    already running carries on; the song lands as it would have"""
    if row.get("lib2_track_id"):
        return False            # wanted as the library's own row, not wished for
    wish_id = _otf_wish_id(row)
    try:
        rows = ctx.db.get_wishlist_tracks(profile_id=ctx.profile_id, track_key=wish_id) or []
    except Exception:  # noqa: BLE001
        return False
    if not rows or not all(r.get("source_type") == "music_app"
                           and (r.get("source_info") or {}).get("heart") for r in rows):
        return False
    if _library_wants(ctx, rows):
        return False
    if not ctx.db.remove_from_wishlist(wish_id, profile_id=ctx.profile_id):
        return False
    try:
        # the library's wanted rules go with it, or the hourly reconcile
        # wishes for it again (the web page's remove does the same)
        from core.library2.monitor_sync import sync_wishlist_removal
        sync_wishlist_removal(ctx.db, _cfg, rows, profile_id=ctx.profile_id)
    except Exception:  # noqa: BLE001 - the wish is gone either way
        logger.debug("wishlist release after an unstar failed", exc_info=True)
    return True


def _library_wants(ctx, rows: List[Dict[str, Any]]) -> bool:
    """the library wants the wished song on its own: its album or artist is
    monitored by hand or for new releases. the wish then stays, and nothing
    is released: the release writes a "not wanted" rule on the track, which
    beats the album's (core/library2/monitor_sync.release_removed_wishes)"""
    from contextlib import closing as _closing
    from core.library2 import ADMIN_PROFILE_ID
    from core.library2.monitor_rules import PROVENANCE_NEW_RELEASE, PROVENANCE_USER
    from core.library2.monitor_sync import _descriptor_lib2_track_ids
    try:
        with _closing(ctx.db._get_connection()) as conn:
            ids = _descriptor_lib2_track_ids(conn, rows)
            if not ids:
                return False
            marks = ",".join("?" for _ in ids)
            hit = conn.execute(
                f"SELECT 1 FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                f"JOIN lib2_monitor_rules r ON r.monitored = 1 AND r.profile_id IN (?, ?) "
                f" AND r.provenance IN (?, ?) AND ((r.entity_type = 'album' AND r.entity_id = al.id) "
                f"  OR (r.entity_type = 'artist' AND r.entity_id = al.primary_artist_id)) "
                f"WHERE t.id IN ({marks}) LIMIT 1",
                (ctx.profile_id, ADMIN_PROFILE_ID, PROVENANCE_USER, PROVENANCE_NEW_RELEASE, *ids)).fetchone()
            return hit is not None
    except Exception:  # noqa: BLE001 - can't tell: keep the wish, the safe side
        logger.debug("library wants check failed", exc_info=True)
        return True


def _otf_entry(row: Dict[str, Any]) -> Dict[str, Any]:
    """an on-the-fly song as a Liked Songs or playlist entry. with only its
    names, opening Liked Songs filed it as a new song with no id and its
    artists as one ("A, B, C"), and a heart on that copy wished for it a
    second time (#2753). its real id and every artist ride along now"""
    from core.subsonic import on_the_fly as OTF
    entry: Dict[str, Any] = {
        "name": row.get("title") or "", "artist": row.get("artist") or "",
        "album": row.get("album") or "", "duration_ms": int(row.get("duration_ms") or 0),
    }
    provider, real_id = _otf_real_id(row)
    if provider:
        entry.update(source=provider, source_id=real_id)
    if row.get("artists"):
        entry["artists"] = OTF.row_artists(row)
    cover = str(row.get("cover_url") or "").strip()
    if cover:
        entry["image_url"] = cover
    return entry


def _want_track_row(ctx, track_id: int) -> bool:
    """want one shared-library track row, as the album page's heart does
    (api/library_v2.py _apply_monitor): the global flag, the admin's rule,
    the wanted projection and the wishlist mirror. False when the row is gone"""
    from core.library2 import ADMIN_PROFILE_ID
    from core.library2.mirror_outbox import drain, enqueue_projected_tracks
    from core.library2.monitor_rules import PROVENANCE_USER, record_rule
    from core.library2.wanted import recompute_wanted_for_entity
    try:
        with ctx.db._get_connection() as conn:
            if not conn.execute("SELECT 1 FROM lib2_tracks WHERE id = ?", (track_id,)).fetchone():
                return False
            conn.execute("UPDATE lib2_tracks SET monitored = 1 WHERE id = ?", (track_id,))
            record_rule(conn, "track", track_id, True, PROVENANCE_USER, profile_id=ADMIN_PROFILE_ID)
            recompute_wanted_for_entity(conn, "tracks", track_id, profile_id=ADMIN_PROFILE_ID)
            ids = enqueue_projected_tracks(conn, [track_id], profile_id=ADMIN_PROFILE_ID,
                                           user_initiated=True)
            conn.commit()
        if ids:
            drain(ctx.db, ids=ids)
        return True
    except Exception as e:  # noqa: BLE001 - fall back to a plain wish
        logger.warning("wanting track row %s from a music app failed: %s", track_id, e)
        return False


def _star(ctx, on: bool):
    from core.connect.may_play import may_play_track
    from core.playlists import user_playlists as up
    from core.subsonic import on_the_fly as OTF
    from core.subsonic import store as S
    did = False
    from core.subsonic import catalogue as C
    for raw in _ids("id"):
        kind, n = L.parse_id(raw, L.TRACK, L.ALBUM, L.ARTIST, L.OTF, C.XALBUM, C.XARTIST)
        if kind in (C.XALBUM, C.XARTIST):
            # #2564: starred as a favourite; it never wishes or follows
            (S.star if on else S.unstar)(ctx.db, ctx.profile_id, kind, n)
            did = True
            continue
        if kind == L.OTF:
            otf_row = OTF.get_track(ctx.db, n)
            if not otf_row:
                raise R.not_found("Song")
            if on:
                _promote_otf(ctx, otf_row, "Starred on-the-fly track in music app", heart=True)
                up.like(ctx.db, ctx.profile_id, [_otf_entry(otf_row)], exact=True)
            else:
                # unstar took nothing back (#2753): the Liked Songs entry and
                # the wish the heart made both go
                up.unlike(ctx.db, ctx.profile_id, [_otf_entry(otf_row)], exact=True)
                _withdraw_otf_wish(ctx, otf_row)
        elif kind == L.TRACK:
            row = _track_any(ctx, n)
            if not row:
                raise R.not_found("Song")
            raw_track = _raw_track(row)
            if on:
                if may_play_track(ctx.conn, n, scope=ctx.scope, hide_explicit=ctx.hide_explicit):
                    up.like(ctx.db, ctx.profile_id, [raw_track])
                elif _want(ctx, row) == "none":
                    raise R.SubsonicError(R.NOT_AUTHORIZED, "You can't add music you don't have.")
            else:
                up.unlike(ctx.db, ctx.profile_id, [raw_track])
        else:
            (S.star if on else S.unstar)(ctx.db, ctx.profile_id, kind, n)
        did = True
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    for name, kind, ext in (("albumId", L.ALBUM, C.XALBUM), ("artistId", L.ARTIST, C.XARTIST)):
        for raw in _ids(name):
            # #2564: an album or artist you don't own is a favourite, nothing more
            if raw.startswith((F.ARTIST + "-", F.ALBUM + "-")):
                raise R.SubsonicError(R.GENERIC, "This is a friend's. You can star its songs.")
            got, n = L.parse_id(raw if "-" in raw else "%s-%s" % (kind, raw), kind, ext)
            (S.star if on else S.unstar)(ctx.db, ctx.profile_id, got, n)
            did = True
    if not did:
        raise R.missing("id")
    with _liked_lock:
        _liked_cache.clear()


@method("star")
def star(ctx):
    _star(ctx, True)


@method("unstar")
def unstar(ctx):
    _star(ctx, False)


@method("setRating")
def set_rating(ctx):
    from core.subsonic import store as S
    kind, n = L.parse_id(_required("id"), L.TRACK, L.ALBUM, L.ARTIST, L.OTF)
    rating = _int("rating", -1, -1, 5)
    if rating < 0:
        raise R.missing("rating")
    if kind == L.OTF:
        _rate_otf(ctx, n, rating)
        return
    S.set_rating(ctx.db, ctx.profile_id, kind, n, rating)


def _rate_otf(ctx, otf_id: int, rating: int) -> None:
    """#2566: an app's stars are its only way to say "not this". a song
    recommendations added on the fly has no library row to rate, so its
    stars go to discovery as feedback on its artist: 1 or 2 is less like
    this, 4 or 5 is more. 0 and 3 say nothing"""
    from core.subsonic import on_the_fly as OTF
    row = OTF.get_track(ctx.db, otf_id)
    if not row:
        raise R.not_found("Song")
    kind = "less" if 1 <= rating <= 2 else "more" if rating >= 4 else None
    artist = (OTF.row_artists(row) or [row.get("artist") or ""])[0].strip()
    if not kind or not artist:
        return
    from core.discovery.feedback import record
    record(ctx.db, ctx.profile_id, kind, {"type": "artist", "name": artist})


def _starred(ctx):
    lib = ctx.lib
    songs = sorted(((k[1], v) for k, v in lib.starred.items() if k[0] == L.TRACK), key=lambda x: x[1], reverse=True)
    albums = [k[1] for k, _ in sorted(((k, v) for k, v in lib.starred.items() if k[0] == L.ALBUM),
                                      key=lambda x: x[1], reverse=True)]
    snap = lib.snap()
    artists = [k[1] for k, _ in sorted(((k, v) for k, v in lib.starred.items() if k[0] == L.ARTIST),
                                       key=lambda x: x[1], reverse=True) if k[1] in snap.artists]
    owned = lib.songs([s for s, _ in songs])
    unowned = _starred_otf(ctx)
    if not unowned:
        return artists, albums, owned
    # liked songs you don't own are starred songs too (#2753), newest first
    when = {L.sid(L.TRACK, s): v for s, v in songs}
    both = [(when.get(s["id"]) or "", s) for s in owned] + unowned
    return artists, albums, [s for _, s in sorted(both, key=lambda x: x[0], reverse=True)]


def _starred_otf(ctx) -> List[Tuple[str, Dict[str, Any]]]:
    """the starred songs you don't own, read in one query"""
    from core.subsonic import on_the_fly as OTF
    when = {n: w for (kind, n), w in ctx.lib.starred.items() if kind == L.OTF}
    if not when:
        return []
    return [(when[int(row["id"])] or "", {**_otf_song(ctx, row), "starred": when[int(row["id"])]})
            for row in OTF.get_tracks(ctx.db, list(when))]


def _starred_catalogue(ctx) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """#2564: starred artists and albums you don't own"""
    from core.subsonic import catalogue as C
    if not _catalogue_on(ctx):
        return [], []
    artists, albums = [], []
    for (kind, n), when in sorted(ctx.lib.starred.items(), key=lambda kv: kv[1], reverse=True):
        if kind == C.XARTIST:
            row = C.get(ctx.db, "artist", n)
            if row:
                artists.append({**C.artist_id3(row), "starred": when})
        elif kind == C.XALBUM:
            row = C.get(ctx.db, "album", n)
            if row:
                albums.append({**C.album_id3(row), "starred": when})
    return artists, albums


@method("getStarred")
def get_starred(ctx):
    artists, albums, songs = _starred(ctx)
    snap = ctx.lib.snap()
    more_artists, more_albums = _starred_catalogue(ctx)
    return {"starred": {"artist": [{"id": L.sid(L.ARTIST, a), "name": ctx.lib.artist_id3(a, snap=snap)["name"],
                                    "starred": ctx.lib.starred.get((L.ARTIST, a))} for a in artists]
                        + [{"id": a["id"], "name": a["name"], "starred": a["starred"]} for a in more_artists],
                        "album": ctx.lib.albums(albums, as_dir=True) + more_albums, "song": songs}}


@method("getStarred2")
def get_starred2(ctx):
    artists, albums, songs = _starred(ctx)
    snap = ctx.lib.snap()
    more_artists, more_albums = _starred_catalogue(ctx)
    return {"starred2": {"artist": [ctx.lib.artist_id3(a, snap=snap) for a in artists] + more_artists,
                         "album": ctx.lib.albums(albums) + more_albums, "song": songs}}


# ── plays ────────────────────────────────────────────────────────────────

_now_playing: Dict[int, Dict[str, Any]] = {}
_now_lock = threading.Lock()


def _played_at(ms: Optional[str]) -> str:
    try:
        when = datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc) if ms else datetime.now(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        when = datetime.now(timezone.utc)
    return when.strftime("%Y-%m-%d %H:%M:%S")


@method("scrobble")
def scrobble(ctx):
    from core.connect.may_play import may_play_track
    from core.playback.record_play import now_playing, record_play
    ids = _ids("id")
    if not ids:
        raise R.missing("id")
    times = _ids("time")
    submission = _bool("submission", True)
    from core.subsonic import on_the_fly as OTF
    for i, raw in enumerate(ids):
        kind, tid = L.parse_id(raw, L.TRACK, L.OTF)
        if kind == L.OTF:
            otf_row = OTF.get_track(ctx.db, tid)
            if not otf_row:
                raise R.not_found("Song")
            if submission:
                # this app scrobbles: its plays count here from now on (#2439).
                # if this song's last count came from a stream start (this listen
                # or an earlier preload before the app proved it scrobbles),
                # settle it as the same listen instead of double-counting (#2433, #2460)
                _mark_scrobbler(ctx)
                updated = OTF.record_play(ctx.db, tid, source="scrobble") or otf_row
                if int(updated.get("play_count") or 0) >= 2 and not _has_a_place(ctx, updated):
                    _promote_otf(ctx, updated, "Replayed on-the-fly track in music app")
                # the listen itself, like an owned song's: listening history,
                # stats and scrobbling (#2514). no library row yet, so no
                # lib2_track_id; a finished listen only, never a stream start
                record_play(ctx.db, ctx.profile_id, _otf_play_track(otf_row),
                            played_at=_played_at(times[i] if i < len(times) else None),
                            duration_ms=int(otf_row.get("duration_ms") or 0), eligible=True,
                            flush=_hooks.get("flush_scrobbles"))
            else:
                # now playing for the scrobble accounts too. not getNowPlaying:
                # that lists library songs by id
                try:
                    track = _otf_play_track(otf_row)
                    now_playing(ctx.db, config_manager, ctx.profile_id, {
                        "title": track["title"], "artist": track["artist"], "album": track["album"],
                        "duration_seconds": int(otf_row.get("duration_ms") or 0) / 1000.0})
                except Exception:  # noqa: BLE001 - a scrobble account being down isn't the app's problem
                    logger.debug("now playing send failed", exc_info=True)
            continue
        if not may_play_track(ctx.conn, tid, scope=ctx.scope, hide_explicit=ctx.hide_explicit):
            raise R.not_found("Song")
        row = _track_any(ctx, tid) or {}
        track = {"title": row.get("title") or "", "artist": row.get("track_artist") or row.get("artist_name") or "",
                 "album": row.get("album_title") or "", "lib2_track_id": tid}
        if submission:
            # a finished song you own proves the app scrobbles just as well (#3115)
            _mark_scrobbler(ctx)
            record_play(ctx.db, ctx.profile_id, track, played_at=_played_at(times[i] if i < len(times) else None),
                        duration_ms=int(row.get("duration") or 0), eligible=True,
                        flush=_hooks.get("flush_scrobbles"))
        else:
            with _now_lock:
                _now_playing[int(ctx.device.get("id") or 0)] = {
                    "profile_id": ctx.profile_id, "track_id": tid, "at": time.time(),
                    "player": ctx.device.get("name") or "", "device_id": ctx.device.get("id")}
            try:
                now_playing(ctx.db, config_manager, ctx.profile_id, {
                    "title": track["title"], "artist": track["artist"], "album": track["album"],
                    "duration_seconds": int(row.get("duration") or 0) / 1000.0})
            except Exception:  # noqa: BLE001 - a scrobble account being down isn't the app's problem
                logger.debug("now playing send failed", exc_info=True)


def _otf_play_track(otf_row: dict) -> dict:
    """an unowned song as a listen: what history, stats and the scrobble
    accounts read (#2514)"""
    return {"title": otf_row.get("title") or "", "artist": otf_row.get("artist") or "",
            "album": otf_row.get("album") or ""}


@method("getNowPlaying")
def get_now_playing(ctx):
    cutoff = time.time() - NOW_PLAYING_MINUTES * 60
    with _now_lock:
        mine = [dict(v) for v in _now_playing.values() if v["profile_id"] == ctx.profile_id and v["at"] >= cutoff]
    entries = []
    for e in mine:
        for song in ctx.lib.songs([e["track_id"]]):
            song.update({"username": ctx.profile_name, "minutesAgo": int((time.time() - e["at"]) // 60),
                         "playerId": e.get("device_id") or 0, "playerName": e.get("player") or ""})
            entries.append(song)
    return {"nowPlaying": {"entry": entries}}


# ── play queue ───────────────────────────────────────────────────────────

@method("getPlayQueue")
def get_play_queue(ctx):
    out = _load_play_queue(ctx)
    if out:
        out["playQueue"].pop("_index", None)
    return out


def _load_play_queue(ctx):
    from core.subsonic import store as S
    q = S.load_queue(ctx.db, ctx.profile_id, int(ctx.device.get("id") or 0))
    if not q:
        return None
    from core.subsonic import on_the_fly as OTF
    parsed = []
    for raw in q["track_ids"]:
        try:
            parsed.append(L.parse_id(raw, L.TRACK, L.OTF))
        except R.SubsonicError:
            continue
    # in order, a song that's in it twice included twice. an on-the-fly song
    # comes back the way getSong gives it (#2421); one whose row is gone drops
    tracks = [n for kind, n in parsed if kind == L.TRACK]
    by_id = {str(e.get("id")): e for e in ctx.lib.songs(list(dict.fromkeys(tracks)))}
    for n in dict.fromkeys(n for kind, n in parsed if kind == L.OTF):
        row = OTF.get_track(ctx.db, n)
        if row:
            by_id[L.sid(L.OTF, n)] = OTF.to_subsonic_song(row)
    entries = [by_id[L.sid(kind, n)] for kind, n in parsed if L.sid(kind, n) in by_id]
    out = {"playQueue": {"current": q.get("current_id") or None, "position": int(q.get("position_ms") or 0),
                         "username": ctx.profile_name, "changed": L._iso(q.get("changed_at")),
                         "changedBy": q.get("changed_by") or "", "entry": entries}}
    if q.get("current_index") is not None:
        out["playQueue"]["_index"] = int(q["current_index"])
    return out


def _queue_id(raw) -> str:
    """a queue entry's id as it's kept: a library song or an on-the-fly one
    (otf-, #2421: one unowned song used to fail the whole save)"""
    kind, n = L.parse_id(raw, L.TRACK, L.OTF)
    return L.sid(kind, n)


@method("savePlayQueue")
def save_play_queue(ctx):
    from core.subsonic import store as S
    ids = [_queue_id(raw) for raw in _ids("id")]
    current = _one("current")
    if current:
        current = _queue_id(current)
    S.save_queue(ctx.db, ctx.profile_id, int(ctx.device.get("id") or 0), ids, current,
                 _int("position", 0), changed_by=_one("c") or ctx.device.get("name") or "")


# the same queue by position in it (indexBasedQueue): a queue that holds one
# song twice knows which of the two is playing

@method("getPlayQueueByIndex")
def get_play_queue_by_index(ctx):
    out = _load_play_queue(ctx)
    if not out:
        return None
    q = out["playQueue"]
    entries = q.get("entry") or []
    current = q.pop("current", None)
    index = q.pop("_index", None)
    if index is None or not 0 <= index < len(entries):
        index = next((i for i, e in enumerate(entries) if str(e.get("id")) == str(current)), None)
    if index is not None:
        q["currentIndex"] = index
    return {"playQueueByIndex": q}


@method("savePlayQueueByIndex")
def save_play_queue_by_index(ctx):
    from core.subsonic import store as S
    ids = [_queue_id(raw) for raw in _ids("id")]
    index = _one("currentIndex")
    current = None
    if index not in (None, "") and ids:
        try:
            i = int(index)
        except (TypeError, ValueError):
            raise R.SubsonicError(R.MISSING_PARAM, "currentIndex must be a number") from None
        if not 0 <= i < len(ids):
            raise R.SubsonicError(R.MISSING_PARAM, "currentIndex is outside the queue")
        current = ids[i]
    S.save_queue(ctx.db, ctx.profile_id, int(ctx.device.get("id") or 0), ids, current,
                 _int("position", 0), changed_by=_one("c") or ctx.device.get("name") or "",
                 current_index=int(index) if current else None)


# ── playlists ────────────────────────────────────────────────────────────

def _mixes(ctx) -> List[Dict[str, Any]]:
    # #2376: the daily mixes show as playlists in music apps unless the admin
    # turned that off. they're on no playlists page, so they read as coming
    # from nowhere, and a synced copy on the server showed them twice
    if not _cfg("music_apps.show_daily_mixes", True):
        return []
    try:
        from core.personalized.daily_mixes import CURATED_KEY
        stored = ctx.db.get_curated_playlist(CURATED_KEY, ctx.profile_id)
    except Exception:  # noqa: BLE001 - no mixes yet
        return []
    return [m for m in (stored.get("mixes") or []) if isinstance(m, dict)] if isinstance(stored, dict) else []


def _mix_songs(ctx, mix) -> List[Dict[str, Any]]:
    """Return songs for a Daily Mix in mix order.

    When on-the-fly streaming is enabled (#2424), unowned discovery tracks are
    registered as virtual ``otf-`` songs instead of being dropped.
    """
    from core.subsonic import on_the_fly as OTF

    otf_on = _otf_on(ctx)
    raw_tracks = mix.get("tracks") or []
    unowned: List[Tuple[int, Dict[str, Any]]] = []
    owned_ids: List[int] = []
    resolved_owned: List[Optional[int]] = []
    for t in raw_tracks:
        if t.get("owned"):
            tid = t.get("lib2_track_id")
            if tid is None:
                artists = t.get("artists") or [{}]
                tid = ctx.lib.find_track(
                    t.get("name") or "",
                    (artists[0] or {}).get("name") or "",
                    (t.get("album") or {}).get("name") or "",
                )
            if tid is not None:
                owned_ids.append(int(tid))
                resolved_owned.append(int(tid))
            else:
                resolved_owned.append(None)
        else:
            resolved_owned.append(None)

    owned_by_id = {s["id"]: s for s in ctx.lib.songs(owned_ids)} if owned_ids else {}
    out: List[Dict[str, Any]] = []
    for t, tid in zip(raw_tracks, resolved_owned, strict=True):
        if tid is not None:
            song = owned_by_id.get(L.sid(L.TRACK, tid))
            if song:
                out.append(song)
            continue
        if t.get("owned") or not (otf_on or ctx.friends.every):
            continue
        title = str(t.get("name") or t.get("title") or "").strip()
        if not title:
            continue
        artists = t.get("artists") or []
        first_artist = artists[0] if isinstance(artists, list) and artists else {}
        artist = (
            str(first_artist.get("name") if isinstance(first_artist, dict) else first_artist).strip()
            if first_artist
            else str(t.get("artist") or "").strip()
        )
        album_obj = t.get("album") or {}
        album_name = (
            str(album_obj.get("name") or "")
            if isinstance(album_obj, dict)
            else str(album_obj or "")
        )
        cover_url = t.get("image_url") or t.get("album_cover_url")
        if not cover_url and isinstance(album_obj, dict):
            imgs = album_obj.get("images") or []
            if isinstance(imgs, list) and imgs and isinstance(imgs[0], dict):
                cover_url = imgs[0].get("url")
        prov = str(t.get("source") or t.get("provider") or "").strip().lower() or None
        if not prov:
            # a deezer / itunes discovery track says where it's from in its uri
            # ("deezer:track:3135556"); the mix's clean-up drops _source (#2435)
            head = str(t.get("uri") or "").split(":", 1)[0].strip().lower()
            prov = head if head in ("spotify", "deezer", "itunes", "tidal", "qobuz") else None
        raw_id = str(t.get("id") or "").strip() or None
        # with no source at all, only a spotify-shaped id is taken for spotify
        looks_spotify = bool(raw_id and re.fullmatch(r"[A-Za-z0-9]{22}", raw_id))
        sp_id = raw_id if (prov == "spotify" or (not prov and looks_spotify)) else None
        unowned.append((len(out), {
            "title": title, "artist": artist, "album": album_name,
            "duration_ms": int(t.get("duration_ms") or 0),
            "spotify_id": sp_id,
            "provider": prov,
            "provider_id": raw_id if prov else None,
            "release_year": t.get("release_date") or (album_obj.get("release_date") if isinstance(album_obj, dict) else None),
            "cover_url": cover_url,
            "artists": artists,   # every artist, for a promote to the wishlist (#2497)
        }))
        out.append({})
    # with the on-the-fly songs off, the ones a friend has still play (#3121)
    for (at, kw), there in zip(unowned, ctx.friends.links([kw for _at, kw in unowned]), strict=True):
        if otf_on or there:
            otf = OTF.register_track(ctx.db, **kw)
            out[at] = {**OTF.to_subsonic_song(otf, library_ids=OTF.lookup_library_ids(ctx.conn, kw["artist"], kw["album"])),
                       **there}
    return [s for s in out if s]


def _visible_playlists(ctx) -> List[Dict[str, Any]]:
    return [p for p in (ctx.db.get_mirrored_playlists(profile_id=ctx.profile_id, is_request_list=False,
                                                      backfill_covers=False) or [])]


def _playlist_entry(ctx, p, songs: List[Dict[str, Any]]) -> Dict[str, Any]:
    from core.playlists.naming import effective_mirrored_name
    from core.playlists.user_playlists import is_liked_playlist, is_user_playlist
    return {"id": L.sid(L.PLAYLIST, p["id"]), "name": effective_mirrored_name(p) or p.get("name") or "",
            "comment": p.get("description") or None, "owner": ctx.profile_name, "public": False,
            "songCount": len(songs), "duration": sum(s.get("duration") or 0 for s in songs),
            "created": L._iso(p.get("mirrored_at")) or L._iso(time.time()),
            "changed": L._iso(p.get("updated_at") or p.get("mirrored_at")) or L._iso(time.time()),
            "coverArt": songs[0].get("coverArt") if songs else None,
            "readonly": not is_user_playlist(p) or is_liked_playlist(p)}


def _mix_entry(ctx, n, mix, songs) -> Dict[str, Any]:
    return {"id": L.sid(L.MIX, n), "name": mix.get("name") or "Daily Mix %d" % n,
            "comment": mix.get("subtitle") or None, "owner": ctx.profile_name, "public": False,
            "songCount": len(songs), "duration": sum(s.get("duration") or 0 for s in songs),
            "created": L._iso(time.time()), "changed": L._iso(time.time()),
            "coverArt": songs[0].get("coverArt") if songs else None, "readonly": True}


def _playlist_songs(ctx, p) -> List[Dict[str, Any]]:
    from core.subsonic import on_the_fly as OTF
    pairs = _playlist_track_ids(ctx, p)
    owned_ids = [tid for tid, _ in pairs if tid is not None]
    owned_by_id = {s["id"]: s for s in ctx.lib.songs(owned_ids)}
    out: List[Optional[Dict[str, Any]]] = []
    unowned: List[Dict[str, Any]] = []
    for tid, r in pairs:
        if tid is not None:
            song = owned_by_id.get(L.sid(L.TRACK, tid))
            if song:
                out.append(song)
            continue
        unowned.append(r)
        out.append(None)
    # the rows you don't own, as on-the-fly songs: all of them at once
    shown = iter(_playable_unowned(ctx, p, unowned))
    for i, song in enumerate(out):
        if song is not None:
            continue
        kw, there = next(shown)
        if not kw:
            continue
        otf = OTF.register_track(ctx.db, **kw)
        lib_ids = OTF.lookup_library_ids(ctx.conn, kw["artist"], kw["album"])
        out[i] = {**OTF.to_subsonic_song(otf, library_ids=lib_ids), **there} if there else \
            _known_catalogue_album(ctx, otf, OTF.to_subsonic_song(otf, library_ids=lib_ids))
    return [s for s in out if s is not None]


def _playable_unowned(ctx, p, rows: List[Dict[str, Any]]) -> List[Tuple[Optional[Dict[str, Any]], Dict[str, Any]]]:
    """(``register_track`` arguments, its links at a friend's) for the rows you
    don't own, None for one an app isn't shown: with the on-the-fly songs off,
    only what a friend has plays"""
    from core.playlists import apart
    on = _otf_on(ctx)
    if not rows or not (on or ctx.friends.every or ctx.apart):
        return [(None, {}) for _ in rows]
    kws = _playlist_rows_otf(ctx, p, rows)
    links = ctx.friends.links([kw or {} for kw in kws])
    here = apart.find_each(ctx.db, ctx.profile_id, [kw or {} for kw in kws], clean=ctx.hide_explicit) \
        if ctx.apart and not on else [None] * len(kws)
    return [(kw if on or there or own else None, there) for kw, there, own in zip(kws, links, here, strict=True)]


def _known_catalogue_album(ctx, otf: Dict[str, Any], song: Dict[str, Any]) -> Dict[str, Any]:
    """the catalogue album a search or an album page already linked this
    song to (#2574): a playlist lists the same song, so it links the same
    way (#2866). read only, no lookup per entry"""
    if song.get("albumId") or not otf.get("ext_album_id") or not _catalogue_on(ctx):
        return song
    try:
        album = _catalogue_album(ctx, int(otf["ext_album_id"]))[1]
    except R.SubsonicError:
        return song
    keep = song.get("artistId")
    _in_album(song, album)
    if keep:
        song["artistId"] = keep     # the library's artist when it has one
    return song


def _playlist_rows_otf(ctx, p, rows: List[Dict[str, Any]]) -> List[Optional[Dict[str, Any]]]:
    """``register_track`` arguments for playlist rows you don't own (None for
    a row with no title). a row that knows where it's from (a song liked or
    added from a music app keeps its id, #2753) is that song; one of your own
    playlists' rows saved by its names only is the on-the-fly song it was
    added from when there is one, else a song of the playlist's source"""
    from core.playlists.track_origin import clean_origin
    from core.playlists.user_playlists import USER_PLAYLIST_SOURCE, is_user_playlist
    from core.subsonic import on_the_fly as OTF
    source = str(p.get("source") or "").strip().lower() or None
    own = is_user_playlist(p)
    parsed = []
    for r in rows:
        title = (r.get("track_name") or "").strip()
        if not title:
            parsed.append(None)
            continue
        extra = _json(r.get("extra_data")) if not isinstance(r.get("extra_data"), dict) else r["extra_data"]
        origin = extra.get("origin") if isinstance(extra.get("origin"), dict) else {}
        origin = clean_origin(origin.get("source"), origin.get("id")) if origin else None
        parsed.append((r, title, origin))
    named = {}
    if own:
        named = OTF.find_by_names(
            ctx.db, [(t, r.get("artist_name") or "", r.get("album_name") or "")
                     for r, t, origin in (x for x in parsed if x) if not origin],
            not_provider=USER_PLAYLIST_SOURCE)
    out: List[Optional[Dict[str, Any]]] = []
    for item in parsed:
        if item is None:
            out.append(None)
            continue
        r, title, origin = item
        artist_name = (r.get("artist_name") or "").strip()
        album_name = (r.get("album_name") or "").strip()
        artists = OTF.stored_source_artists(r)
        prov, src_id = source, r.get("source_track_id") or r.get("spotify_track_id")
        if origin:
            prov, src_id = origin["source"], origin["id"]
        else:
            known = named.get((title, artist_name, album_name))
            if known:
                prov, src_id = known["provider"], known["provider_id"]
                artists = artists or OTF.row_artists(known)
        out.append({
            "title": title, "artist": artist_name, "album": album_name,
            "duration_ms": int(r.get("duration_ms") or 0),
            "spotify_id": src_id if (not prov or prov == "spotify") else None,
            "provider": prov, "provider_id": src_id if prov else None,
            "cover_url": r.get("image_url"),
            "artists": artists,     # every artist, for a promote (#2497)
        })
    return out


@method("getPlaylists")
def get_playlists(ctx):
    user = _one("username")
    if user and user.lower() != ctx.profile_name.lower():
        raise R.SubsonicError(R.NOT_AUTHORIZED, "A music app only sees its own profile's playlists.")
    out = []
    for p in _visible_playlists(ctx):
        out.append(_playlist_entry(ctx, p, _playlist_songs(ctx, p)))
    # a mix the profile already keeps as a playlist of its own name shows once
    names = {str(p.get("name") or "").strip().casefold() for p in out}
    for n, mix in enumerate(_mixes(ctx), start=1):
        entry = _mix_entry(ctx, n, mix, _mix_songs(ctx, mix))
        if entry["name"].strip().casefold() not in names:
            out.append(entry)
    return {"playlists": {"playlist": out}}


def _own_playlist(ctx, pid: int) -> Dict[str, Any]:
    p = ctx.db.get_mirrored_playlist(pid, profile_id=ctx.profile_id)
    if not p or int(p.get("profile_id") or 0) != ctx.profile_id or p.get("is_request_list"):
        raise R.not_found("Playlist")
    return p


def _writable(ctx, pid: int, *, liked: bool = False) -> Dict[str, Any]:
    """one of the profile's own playlists it may change. ``liked``: Liked
    Songs too, for songs taken out or put in (a heart taken back or given
    from the list, #2753), never renamed, replaced or deleted"""
    from core.playlists.user_playlists import is_liked_playlist, is_user_playlist
    p = _own_playlist(ctx, pid)
    if not is_user_playlist(p) or (is_liked_playlist(p) and not liked):
        raise R.SubsonicError(R.NOT_AUTHORIZED, "This playlist is kept in step with its source. Change it there.")
    return p


@method("getPlaylist")
def get_playlist(ctx):
    kind, n = L.parse_id(_required("id"), L.PLAYLIST, L.MIX)
    if kind == L.MIX:
        mixes = _mixes(ctx)
        if not 1 <= n <= len(mixes):
            raise R.not_found("Playlist")
        songs = _mix_songs(ctx, mixes[n - 1])
        entry = _mix_entry(ctx, n, mixes[n - 1], songs)
    else:
        p = _own_playlist(ctx, n)
        songs = _playlist_songs(ctx, p)
        entry = _playlist_entry(ctx, p, songs)
    entry["entry"] = songs
    return {"playlist": entry}


def _raw_tracks(ctx, raw_ids: List[str], *, heart: bool = False) -> List[Dict[str, Any]]:
    from core.subsonic import on_the_fly as OTF
    parsed = [L.parse_id(r, L.TRACK, L.OTF) for r in raw_ids]
    track_ids = [n for kind, n in parsed if kind == L.TRACK]
    rows = ctx.lib.song_rows(track_ids) if track_ids else []
    by = {int(r["id"]): r for r in rows}
    out = []
    for kind, n in parsed:
        if kind == L.OTF:
            otf_row = OTF.get_track(ctx.db, n)
            if not otf_row:
                raise R.not_found("Song")
            _promote_otf(ctx, otf_row, "Added on-the-fly track to playlist in music app", heart=heart)
            out.append(_otf_entry(otf_row))
            continue
        if n not in by:
            raise R.not_found("Song")
        out.append(_raw_track(by[n]))
    return out


def _forget_playlist_cache():
    with _liked_lock:
        _liked_cache.clear()


@method("createPlaylist")
def create_playlist(ctx):
    from core.playlists import user_playlists as up
    songs = _raw_tracks(ctx, _ids("songId"))
    existing = _one("playlistId")
    if existing:
        p = _writable(ctx, L.parse_id(existing, L.PLAYLIST)[1])
        up.replace_tracks(ctx.db, p, songs)
        pid = int(p["id"])
    else:
        try:
            pid = up.create_playlist(ctx.db, ctx.profile_id, _required("name"))
        except up.UserPlaylistError as exc:
            raise R.SubsonicError(R.GENERIC, str(exc)) from None
        if songs:
            up.add_tracks(ctx.db, ctx.db.get_mirrored_playlist(pid, profile_id=ctx.profile_id), songs,
                          allow_duplicates=True)
    _forget_playlist_cache()
    p = _own_playlist(ctx, pid)
    entry_songs = _playlist_songs(ctx, p)
    entry = _playlist_entry(ctx, p, entry_songs)
    entry["entry"] = entry_songs
    return {"playlist": entry}


@method("updatePlaylist")
def update_playlist(ctx):
    from core.playlists import user_playlists as up
    p = _writable(ctx, L.parse_id(_required("playlistId"), L.PLAYLIST)[1], liked=True)
    liked = up.is_liked_playlist(p)
    name = _one("name")
    comment = _params().get("comment")
    if liked:
        # an app may send the name back with every edit: the same one is fine
        from core.playlists.naming import effective_mirrored_name
        if name is not None and name.strip() != (effective_mirrored_name(p) or p.get("name") or ""):
            raise R.SubsonicError(R.NOT_AUTHORIZED, "Liked Songs keeps its name.")
        if comment is not None and comment.strip() != (p.get("description") or "").strip():
            raise R.SubsonicError(R.NOT_AUTHORIZED, "Liked Songs keeps its description.")
        name = comment = None
    if name is not None:
        try:
            ctx.db.set_mirrored_playlist_custom_name(p["id"], up.clean_name(name), profile_id=ctx.profile_id)
        except up.UserPlaylistError as exc:
            raise R.SubsonicError(R.GENERIC, str(exc)) from None
    if comment is not None:
        up.set_description(ctx.db, p, comment)
    removes = sorted({int(x) for x in _ids("songIndexToRemove") if str(x).isdigit()}, reverse=True)
    if removes:
        from core.subsonic import on_the_fly as OTF
        # positions in what the app was shown: only the rows this profile sees
        shown = {s["id"] for s in _playlist_songs(ctx, p)}
        pairs = _playlist_track_ids(ctx, p)
        rows = [r for _tid, r in pairs]
        plays = iter(_playable_unowned(ctx, p, [r for tid, r in pairs if tid is None]))
        visible = [i for i, (tid, _r) in enumerate(pairs)
                   if (next(plays)[0] is not None if tid is None else L.sid(L.TRACK, tid) in shown)]
        gone = []
        for idx in removes:
            if idx < len(visible):
                gone.append(rows[visible[idx]])
                up.remove_track(ctx.db, ctx.db.get_mirrored_playlist(p["id"], profile_id=ctx.profile_id),
                                visible[idx] + 1)
        if liked and (_otf_on(ctx) or ctx.friends.every or ctx.apart):
            # a song you don't own taken out of Liked Songs is a heart taken
            # back: the wish it made goes too, as on unstar (#2753)
            kws = [kw for kw in _playlist_rows_otf(ctx, p, gone) if kw]
            ids = OTF.ids_for_keys(ctx.db, [OTF.key_for(**kw) for kw in kws])
            for otf_id in ids.values():
                row = OTF.get_track(ctx.db, otf_id)
                if row:
                    _withdraw_otf_wish(ctx, row)
    adds = _ids("songIdToAdd")
    if adds:
        if liked:
            # a song put in Liked Songs is a heart: a removal takes it back
            up.like(ctx.db, ctx.profile_id, _raw_tracks(ctx, adds, heart=True), exact=True)
        else:
            up.add_tracks(ctx.db, ctx.db.get_mirrored_playlist(p["id"], profile_id=ctx.profile_id),
                          _raw_tracks(ctx, adds), allow_duplicates=True)
    _forget_playlist_cache()


@method("deletePlaylist")
def delete_playlist(ctx):
    p = _writable(ctx, L.parse_id(_required("id"), L.PLAYLIST)[1])
    if not ctx.db.delete_mirrored_playlist(p["id"], profile_id=ctx.profile_id):
        raise R.not_found("Playlist")
    from core.playlists.user_playlists import tell_removed
    tell_removed(p)
    _forget_playlist_cache()


# ── artwork and lyrics ───────────────────────────────────────────────────

_ALLOWED_COVER_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})


def _validate_public_http_url(url: str) -> None:
    import ipaddress
    import socket
    from urllib.parse import urlparse

    if not url or not url.startswith(("https://", "http://")):
        raise R.not_found("Cover art")
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip()
    if not host:
        raise R.not_found("Cover art")
    try:
        for info in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80)):
            ip = ipaddress.ip_address(info[4][0])
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if not ip.is_global:
                raise R.not_found("Cover art")
    except R.SubsonicError:
        raise
    except OSError:
        raise R.not_found("Cover art") from None


def _serve_otf_cover(ctx, otf_id: int) -> Response:
    """Safely fetch and serve a remote raster cover image for an on-the-fly song."""
    from urllib.parse import urljoin
    import requests
    from core.subsonic import on_the_fly as OTF

    row = OTF.get_track(ctx.db, otf_id)
    return _serve_remote_cover(ctx, str((row or {}).get("cover_url") or "").strip())


def _serve_remote_cover(ctx, url: str) -> Response:
    """fetch a remote picture safely (every hop checked) and serve it"""
    from urllib.parse import urljoin
    import requests
    from core.metadata.artwork import is_placeholder_image_url
    _validate_public_http_url(url)
    if is_placeholder_image_url(url):
        raise R.not_found("Cover art")

    # Manually follow up to 3 redirects, re-validating every hop against SSRF.
    r = None
    try:
        current_url = url
        for _ in range(4):
            r = requests.get(current_url, timeout=(5, 8), stream=True, allow_redirects=False)
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location") or ""
                r.close()
                r = None
                if not loc:
                    raise R.not_found("Cover art")
                current_url = urljoin(current_url, loc)
                _validate_public_http_url(current_url)
                # deezer answers a picture it doesn't have with a redirect to
                # its grey stand-in: that's no picture, not this one (#2888)
                if is_placeholder_image_url(current_url):
                    raise R.not_found("Cover art")
                continue
            break
        else:
            raise R.not_found("Cover art")

        if r is None or r.status_code != 200:
            raise R.not_found("Cover art")
        ctype = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip().lower()
        if ctype not in _ALLOWED_COVER_MIMES:
            raise R.not_found("Cover art")
        chunks = []
        total = 0
        max_bytes = 5 * 1024 * 1024
        for chunk in r.iter_content(chunk_size=32768):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise R.not_found("Cover art")
            chunks.append(chunk)
    except R.SubsonicError:
        raise
    except Exception:  # noqa: BLE001
        raise R.not_found("Cover art") from None
    finally:
        if r is not None:
            r.close()

    resp = Response(b"".join(chunks), mimetype=ctype)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _friends_cover(ctx, kind: str, n: int) -> Response:
    from core.friends import merged_play
    where = ctx.friends.picture(kind, n)
    size = "?size=thumb" if 0 < _int("size", 0) <= 300 else ""
    resp = merged_play.passed_on(ctx.db, config_manager, ctx.profile_id, where[0], where[1] + size) if where else None
    if resp is None:
        raise R.not_found("Cover art")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@method("getCoverArt")
def get_cover_art(ctx):
    from core.subsonic import media as M
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, n = L.parse_id(_required("id"), L.ALBUM, L.ARTIST, L.TRACK, L.PLAYLIST, L.MIX, L.OTF,
                         C.XARTIST, C.XALBUM, F.ARTIST, F.ALBUM)
    if kind == L.OTF:
        return _serve_otf_cover(ctx, n)
    if kind in (F.ARTIST, F.ALBUM):
        return _friends_cover(ctx, kind, n)
    if kind in (C.XARTIST, C.XALBUM):
        # #2564: an artist or album you don't own, its picture from the catalogue
        row = C.get(ctx.db, "artist" if kind == C.XARTIST else "album", n)
        if not row or not row.get("image_url"):
            raise R.not_found("Cover art")
        return _serve_remote_cover(ctx, str(row["image_url"]))
    if kind == L.TRACK:
        rows = ctx.lib.song_rows([n])
        if not rows:
            raise R.not_found("Cover art")
        kind, n = L.ALBUM, int(rows[0]["album_id"])
    elif kind in (L.PLAYLIST, L.MIX):
        songs = []
        if kind == L.PLAYLIST:
            songs = _playlist_songs(ctx, _own_playlist(ctx, n))
        else:
            mixes = _mixes(ctx)
            songs = _mix_songs(ctx, mixes[n - 1]) if 1 <= n <= len(mixes) else []
        cover_id = next((s.get("coverArt") for s in songs if s.get("coverArt")), None)
        if not cover_id:
            raise R.not_found("Cover art")
        ckind, cn = L.parse_id(cover_id, L.ALBUM, L.OTF, F.ALBUM)
        if ckind == L.OTF:
            return _serve_otf_cover(ctx, cn)
        if ckind == F.ALBUM:
            return _friends_cover(ctx, ckind, cn)
        kind, n = ckind, cn
    elif kind == L.ALBUM:
        if n not in ctx.lib.snap().by_id:
            raise R.not_found("Cover art")
    elif not ctx.lib.is_artist(n):
        # an artist credited only on songs has a picture too (#2512)
        raise R.not_found("Cover art")
    path = M.artwork_path(ctx.db, ctx.conn, config_manager, "album" if kind == L.ALBUM else "artist", n)
    if not path or not os.path.exists(path):
        raise R.not_found("Cover art")
    path = M.sized_image(path, M.size_step(_one("size")), M.sized_cache_dir(ctx.db))
    resp = send_file(path, mimetype="image/jpeg", conditional=True)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def _local_file(ctx, row) -> Optional[str]:
    resolve = _hooks.get("resolve_path")
    path = row.get("path") or ""
    if not path:
        return None
    try:
        return resolve(path) if resolve else (path if os.path.exists(path) else None)
    except Exception:  # noqa: BLE001
        return None


@method("getLyricsBySongId")
def get_lyrics_by_song_id(ctx):
    from core.subsonic import media as M
    from core.subsonic import on_the_fly as OTF

    kind, tid = L.parse_id(_required("id"), L.TRACK, L.OTF)
    if kind == L.OTF:
        otf = OTF.get_track(ctx.db, tid)
        if not otf:
            raise R.not_found("Song")
        artist = otf.get("artist") or ""
        title = otf.get("title") or ""
        local_fp = otf.get("file_path") if otf.get("file_path") and os.path.isfile(str(otf.get("file_path"))) else None
        synced, plain = M.lyrics_for(
            local_fp,
            title=title,
            artist=artist,
            album=otf.get("album") or "",
            duration_s=max(0, int(round(int(otf.get("duration_ms") or 0) / 1000.0))),
        )
        return {"lyricsList": {"structuredLyrics": M.structured(synced, plain, artist=artist, title=title)}}

    rows = ctx.lib.song_rows([tid])
    if not rows:
        raise R.not_found("Song")
    r = rows[0]
    artist = r.get("track_artist") or r.get("artist_name") or ""
    synced, plain = M.lyrics_for(_local_file(ctx, r), title=r.get("title") or "", artist=artist,
                                 album=r.get("album_title") or "", duration_s=L._secs(r.get("duration")))
    return {"lyricsList": {"structuredLyrics": M.structured(synced, plain, artist=artist,
                                                             title=r.get("title") or "")}}


@method("getLyrics")
def get_lyrics(ctx):
    from core.subsonic import media as M
    artist, title = _one("artist", "") or "", _one("title", "") or ""
    if not title:
        return {"lyrics": {}}
    tid = ctx.lib.find_track(title, artist)
    rows = ctx.lib.song_rows([tid]) if tid else []
    r = rows[0] if rows else {}
    synced, plain = M.lyrics_for(_local_file(ctx, r) if r else None, title=title, artist=artist,
                                 album=r.get("album_title") or "", duration_s=L._secs(r.get("duration")))
    text = plain or (M.strip_lrc(synced) if synced else "")
    return {"lyrics": {"artist": artist or None, "title": title, "value": text or None}}


# ── artist and album info, similar and top songs ─────────────────────────

def _json(raw) -> Dict[str, Any]:
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _image(url) -> Optional[str]:
    return url if isinstance(url, str) and url.startswith(("http://", "https://")) else None


def _similar_artist_ids(ctx, info, count: int) -> List[int]:
    from core.library2.song_search import fold
    ids = [info.get("spotify_id"), info.get("musicbrainz_id")]
    ext = _json(info.get("external_ids"))
    ids += [ext.get("itunes"), ext.get("deezer")]
    ids = [str(i) for i in ids if i]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = ctx.conn.execute(
        f"SELECT similar_artist_name FROM similar_artists WHERE source_artist_id IN ({marks}) "
        "ORDER BY similarity_rank LIMIT 200", ids).fetchall()
    snap = ctx.lib.snap()
    by_name = {}
    for aid, meta in snap.artists.items():
        by_name.setdefault(fold(meta.get("name") or ""), aid)
    out = []
    for r in rows:
        aid = by_name.get(fold(r[0] or ""))
        if aid is not None and aid not in out and aid != int(info["id"]):
            out.append(aid)
        if len(out) >= count:
            break
    return out


def _artist_info(ctx, id3: bool):
    from core.library2.artist_about import resolve_artist_about
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, aid = L.parse_id(_required("id"), L.ARTIST, C.XARTIST, F.ARTIST)
    if kind == F.ARTIST:
        return {"similarArtist": []}
    if kind == C.XARTIST:
        # #2564: an artist you don't own: their picture (no bio to give)
        row = C.get(ctx.db, "artist", aid) if _catalogue_on(ctx) else None
        if not row:
            raise R.not_found("Artist")
        image = row.get("image_url")
        return {"smallImageUrl": R.Text(image) if image else None,
                "mediumImageUrl": R.Text(image) if image else None,
                "largeImageUrl": R.Text(image) if image else None, "similarArtist": []}
    if not ctx.lib.is_artist(aid):          # a guest opens like getArtist does (#2512)
        raise R.not_found("Artist")
    info = ctx.lib.artist_row(aid)
    about = resolve_artist_about(_json(info.get("enrichment")))
    image = _image(info.get("image_url"))
    try:
        similar = _similar_artist_ids(ctx, info, _int("count", 20, 0, 100))
    except Exception:  # noqa: BLE001 - no similar-artist data yet
        similar = []
    out = {"biography": R.Text(about.get("bio") or "") if about.get("bio") else None,
           "musicBrainzId": R.Text(info["musicbrainz_id"]) if info.get("musicbrainz_id") else None,
           "lastFmUrl": R.Text(about["bio_url"]) if "last.fm" in str(about.get("bio_url") or "") else None,
           "smallImageUrl": R.Text(image) if image else None, "mediumImageUrl": R.Text(image) if image else None,
           "largeImageUrl": R.Text(image) if image else None}
    snap = ctx.lib.snap()
    if id3:
        out["similarArtist"] = [ctx.lib.artist_id3(a, snap=snap) for a in similar]
    else:
        out["similarArtist"] = [{"id": L.sid(L.ARTIST, a), "name": ctx.lib.artist_id3(a, snap=snap)["name"]}
                                for a in similar]
    want = _int("count", 20, 0, 100) - len(similar)
    if _catalogue_on(ctx) and want > 0:
        # #2564: someone new, after the ones you have
        for row in _new_similar(ctx, info, min(want, 6)):
            entry = C.artist_id3(row)
            out["similarArtist"].append(entry if id3 else {"id": entry["id"], "name": entry["name"]})
    return out


def _new_similar(ctx, info, count: int) -> List[Dict[str, Any]]:
    """similar artists you have nothing of, as catalogue artists (#2564)"""
    from core.library2.song_search import fold
    from core.subsonic import catalogue as C
    ids = [info.get("spotify_id"), info.get("musicbrainz_id")]
    ext = _json(info.get("external_ids"))
    ids += [ext.get("itunes"), ext.get("deezer")]
    ids = [str(i) for i in ids if i]
    if not ids or count <= 0:
        return []
    rows = ctx.conn.execute(
        f"SELECT similar_artist_name FROM similar_artists WHERE source_artist_id IN ({','.join('?' * len(ids))}) "
        "ORDER BY similarity_rank LIMIT 60", ids).fetchall()
    mine = {fold(m.get("name") or "") for m in ctx.lib.snap().artists.values()}
    out, seen = [], set()
    for (name,) in rows:
        key = fold(name or "")
        if not key or key in mine or key in seen:
            continue
        seen.add(key)
        row = C.find_artist(ctx.db, name)
        if row:
            out.append(row)
        if len(out) >= count:
            break
    return out


@method("getArtistInfo")
def get_artist_info(ctx):
    return {"artistInfo": _artist_info(ctx, False)}


@method("getArtistInfo2")
def get_artist_info2(ctx):
    return {"artistInfo2": _artist_info(ctx, True)}


def _catalogue_album_info(ctx, n: int) -> Dict[str, Any]:
    """an unowned album's info (#2574): its cover from the catalogue, and its
    notes from Last.fm when a key is set, cached on the catalogue's own pool
    like the rest of it. no key or no answer: the cover alone"""
    from core.lastfm_fallback import configured_client
    from core.subsonic import catalogue as C
    row = _catalogue_album(ctx, n)[0]
    info = None
    lastfm = configured_client()
    if lastfm is not None and row.get("artist_name") and row.get("name"):
        key = C._norm(row["artist_name"]) + "\x00" + C._norm(row["name"])
        info = C._cached(("album-info", key, 0),
                         lambda: lastfm.get_album_info(row["artist_name"], row["name"]), None)
    wiki = (info or {}).get("wiki") if isinstance(info, dict) else None
    notes = (wiki.get("summary") or wiki.get("content")) if isinstance(wiki, dict) else wiki
    url = (info or {}).get("url") if isinstance(info, dict) else None
    mbid = (info or {}).get("mbid") if isinstance(info, dict) else None
    image = row.get("image_url")
    return {"notes": R.Text(str(notes)) if notes else None,
            "musicBrainzId": R.Text(mbid) if mbid else None,
            "lastFmUrl": R.Text(url) if url else None,
            "smallImageUrl": R.Text(image) if image else None, "mediumImageUrl": R.Text(image) if image else None,
            "largeImageUrl": R.Text(image) if image else None}


def _album_info(ctx):
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    kind, aid = L.parse_id(_required("id"), L.ALBUM, L.TRACK, C.XALBUM, F.ALBUM)
    if kind == F.ALBUM:
        return {}
    if kind == C.XALBUM:
        return _catalogue_album_info(ctx, aid)
    if kind == L.TRACK:
        rows = ctx.lib.song_rows([aid])
        if not rows:
            raise R.not_found("Album")
        aid = int(rows[0]["album_id"])
    if aid not in ctx.lib.snap().by_id:
        raise R.not_found("Album")
    row = ctx.conn.execute("SELECT musicbrainz_id, image_url, enrichment FROM lib2_albums WHERE id = ?",
                           (aid,)).fetchone()
    enrich = _json(row["enrichment"]) if row else {}
    wiki = (enrich.get("lastfm") or {}).get("wiki") if isinstance(enrich.get("lastfm"), dict) else None
    notes = wiki.get("summary") or wiki.get("content") if isinstance(wiki, dict) else wiki
    url = (enrich.get("lastfm") or {}).get("url") if isinstance(enrich.get("lastfm"), dict) else None
    image = _image(row["image_url"]) if row else None
    return {"notes": R.Text(str(notes)) if notes else None,
            "musicBrainzId": R.Text(row["musicbrainz_id"]) if row and row["musicbrainz_id"] else None,
            "lastFmUrl": R.Text(url) if url else None,
            "smallImageUrl": R.Text(image) if image else None, "mediumImageUrl": R.Text(image) if image else None,
            "largeImageUrl": R.Text(image) if image else None}


@method("getAlbumInfo")
def get_album_info(ctx):
    return {"albumInfo": _album_info(ctx)}


@method("getAlbumInfo2")
def get_album_info2(ctx):
    return {"albumInfo": _album_info(ctx)}


def _interleave_radio(owned: List[Dict[str, Any]], unowned: List[Dict[str, Any]], count: int) -> List[Dict[str, Any]]:
    """Blend owned radio tracks with unowned discovery tracks smoothly (2 owned : 1 discovery)."""
    if not unowned:
        return owned[:count]
    if not owned:
        return unowned[:count]
    out: List[Dict[str, Any]] = []
    oi = 0
    ui = 0
    while len(out) < count and (oi < len(owned) or ui < len(unowned)):
        for _ in range(2):
            if oi < len(owned) and len(out) < count:
                out.append(owned[oi])
                oi += 1
        if ui < len(unowned) and len(out) < count:
            out.append(unowned[ui])
            ui += 1
    return out[:count]


def _similar_songs(ctx) -> List[Dict[str, Any]]:
    from core.subsonic import catalogue as C
    from core.subsonic import friends as F
    from core.subsonic import on_the_fly as OTF

    kind, n = L.parse_id(_required("id"), L.TRACK, L.ALBUM, L.ARTIST, L.OTF, C.XARTIST, C.XALBUM, F.ARTIST, F.ALBUM)
    count = _int("count", 50, 1, MAX_LIST)
    seed: Optional[int] = None
    seed_artist = ""
    seed_genres: List[str] = []
    catalogue_artist = ""           # an artist you don't own: their hits fill in
    friends_songs: List[Dict[str, Any]] = []

    if kind in (F.ARTIST, F.ALBUM):
        # a friend's (#3121): what they have by that artist is the start of it
        seed_artist = ctx.friends.called(kind, n)
        if not seed_artist:
            raise R.not_found()
        friends_songs = ctx.friends.songs_of(seed_artist, count)
    elif kind in (C.XARTIST, C.XALBUM):
        # an artist or album you don't own (#2564, #2866): nothing of yours
        # to seed from, so the radio is the unowned blend for that artist
        if not _catalogue_on(ctx):
            raise R.not_found()
        row = C.get(ctx.db, "artist" if kind == C.XARTIST else "album", n)
        if not row:
            raise R.not_found()
        if kind == C.XARTIST:
            seed_artist, catalogue_artist = str(row["name"] or ""), "%s-%s" % (C.XARTIST, n)
        else:
            seed_artist = str(row.get("artist_name") or "")
            if row.get("artist_provider_id") and seed_artist:
                arow = C.artist_for_provider_id(ctx.db, row["artist_provider_id"], seed_artist)
                catalogue_artist = "%s-%s" % (C.XARTIST, arow["id"])
    elif kind == L.OTF:
        otf = OTF.get_track(ctx.db, n)
        if not otf:
            raise R.not_found()
        seed_artist = str(otf.get("artist") or "")
        lib_ids = OTF.lookup_library_ids(ctx.conn, seed_artist, otf.get("album") or "")
        if lib_ids.get("artist_id"):
            try:
                album_ids = ctx.lib.artist_album_ids(lib_ids["artist_id"])
            except R.SubsonicError:
                album_ids = []
            ids = ctx.lib.songs_in_albums(album_ids[:10], limit=50) if album_ids else []
            if ids:
                seed = ids[0]
    elif kind == L.TRACK:
        seed = n
        rows = ctx.lib.song_rows([n])
        if rows:
            seed_artist = str(rows[0].get("track_artist") or rows[0].get("artist_name") or "")
            seed_genres = L._genres(rows[0].get("genres") or rows[0].get("genre"))
    else:
        album_ids = [n] if kind == L.ALBUM else ctx.lib.artist_album_ids(n)
        ids = ctx.lib.songs_in_albums(album_ids[:20], limit=200)
        seed = ids[0] if ids else None
        if ids:
            import random
            seed = random.choice(ids)
        if kind == L.ARTIST:
            art = ctx.lib.snap().artists.get(n)
            if art:
                seed_artist = str(art.get("name") or "")
        elif kind == L.ALBUM:
            alb = ctx.lib.snap().by_id.get(n)
            if alb:
                seed_artist = str(alb.artist or "")
                seed_genres = list(alb.genres or [])

    owned: List[Dict[str, Any]] = friends_songs
    if seed is not None:
        try:
            from core.radio.smart import radio_tracks

            def allow(track_ids):
                return {int(r["id"]) for r in ctx.lib.song_rows(track_ids)}
            got = radio_tracks(ctx.db, [str(seed)], limit=count, profile_id=ctx.profile_id, allow=allow,
                               analyse=True) or {}
        except Exception:  # noqa: BLE001
            logger.debug("radio for %s failed", seed, exc_info=True)
            got = {}
        ids = []
        for t in got.get("tracks") or []:
            tid = t.get("lib2_track_id") or t.get("id")
            try:
                ids.append(int(tid))
            except (TypeError, ValueError):
                continue
        owned = ctx.lib.songs([i for i in ids if i != seed])[:count]
        if not seed_artist and owned:
            seed_artist = str(owned[0].get("artist") or "")
        if not seed_genres:
            for s in owned[:5]:
                if s.get("genre"):
                    seed_genres.append(str(s["genre"]))
    elif kind not in (L.OTF, C.XARTIST, C.XALBUM, F.ARTIST, F.ALBUM):
        raise R.not_found()

    if not _otf_on(ctx):
        return owned[:count]

    # Blend in unowned discovery_pool tracks when on-the-fly is enabled (#2425)
    owned_pairs = {(str(s.get("artist") or "").lower(), str(s.get("title") or "").lower()) for s in owned}
    # Cap unowned share at ~40% when plenty of owned songs exist, or fill up to count if library is small
    share_cap = max(1, int(round(count * 0.4)))
    unowned_limit = max(share_cap, count - len(owned))
    unowned = OTF.similar_unowned(
        ctx.conn,
        ctx.db,
        seed_artist_name=seed_artist,
        seed_genres=seed_genres,
        profile_id=ctx.profile_id,
        limit=unowned_limit,
        owned_pairs=owned_pairs,
    )
    if not unowned and catalogue_artist:
        # nothing similar stored for them yet: deezer's radio for them, then
        # their own popular songs. it was those alone (#3125)
        from core.library2.song_search import fold
        unowned = _catalogue_top_songs(ctx, catalogue_artist, "", count, set(), radio=True)
        unowned += _catalogue_top_songs(ctx, catalogue_artist, "", count - len(unowned),
                                        {fold(s.get("title") or "") for s in unowned})
    return _interleave_radio(owned, unowned, count)


@method("getSimilarSongs")
def get_similar_songs(ctx):
    return {"similarSongs": {"song": _similar_songs(ctx)}}


@method("getSimilarSongs2")
def get_similar_songs2(ctx):
    return {"similarSongs2": {"song": _similar_songs(ctx)}}


@method("getTopSongs")
def get_top_songs(ctx):
    """an artist's top songs, by name (``artist``) or by id (``id``, the
    topSongsByArtistId extension): the songs this profile plays most first,
    then the artist's most popular (last.fm / listenbrainz), then the rest"""
    from core.library2.song_search import fold
    from core.listening_scope import listening_owner, stats_owner_clause
    count = _int("count", 50, 1, MAX_LIST)
    snap = ctx.lib.snap()
    by_id = _one("id", "")
    if by_id:
        from core.subsonic import catalogue as C
        from core.subsonic import friends as F
        kind, aid = L.parse_id(by_id, L.ARTIST, C.XARTIST, F.ARTIST)
        if kind == F.ARTIST:
            return {"topSongs": {"song": ctx.friends.songs_of(ctx.friends.called(kind, aid), count)}}
        if kind == C.XARTIST:
            return {"topSongs": {"song": _catalogue_top_songs(ctx, by_id, "", count, set())}}
        if aid in snap.artists:
            name = snap.artists[aid].get("name") or ""
        else:
            # only a guest needs the guest list built (#2512)
            guest = ctx.lib.guest_artists().get(aid)
            if not guest:
                if _catalogue_on(ctx):
                    # nothing of theirs you can play: their hits on the fly (#2564)
                    return {"topSongs": {"song": _catalogue_top_songs(ctx, by_id, "", count, set())}}
                raise R.not_found("Artist")
            name = guest.get("name") or ""
    else:
        name = _required("artist")
        # an album artist first, then one credited only on songs (#2512)
        aid = next((a for a, meta in snap.artists.items() if fold(meta.get("name") or "") == fold(name)), None)
        if aid is None:
            aid = next((a for a, meta in ctx.lib.guest_artists().items()
                        if fold(meta.get("name") or "") == fold(name)), None)
    if aid is None:
        # #2564: an artist you don't own, or one only the catalogue knows
        return {"topSongs": {"song": _catalogue_top_songs(ctx, by_id, name, count, set())}}
    # the artist's own albums, plus the songs credited to them on anyone
    # else's (a guest has only those): never a whole collab album (#2512)
    own_albums = ctx.lib.artist_album_ids(aid) if aid in snap.artists else []
    visible = [a.id for a in snap.albums]
    owner = listening_owner(ctx.db, ctx.profile_id)
    rows = ctx.conn.execute(
        "SELECT t.id, t.title, (SELECT COUNT(*) FROM listening_history lh WHERE lh.lib2_track_id = t.id "
        f"AND {stats_owner_clause(owner, 'lh')}) AS mine "
        "FROM lib2_tracks t WHERE t.id IN ("
        " SELECT o.id FROM lib2_tracks o WHERE o.album_id IN (SELECT value FROM json_each(?))"
        " UNION SELECT ta.track_id FROM lib2_track_artists ta JOIN lib2_tracks c ON c.id = ta.track_id"
        "  JOIN lib2_albums al ON al.id = c.album_id"
        "  WHERE ta.artist_id IN (SELECT value FROM json_each(?))"
        "    AND c.album_id IN (SELECT value FROM json_each(?))"
        # only songs this profile may play: a file in its library, explicit rule
        f"    AND {L.owned_track_sql('c')}{ctx.lib._hidden('c', 'al')}) "
        "ORDER BY COALESCE(t.play_count, 0) DESC, t.id",
        (json.dumps(own_albums), json.dumps(ctx.lib.artist_alias_ids(aid)),
         json.dumps(visible))).fetchall()
    by_title: Dict[str, int] = {}
    local = []
    played = []
    for tid, title, mine in rows:
        by_title.setdefault(fold(title or ""), int(tid))
        local.append(int(tid))
        if mine:
            played.append((int(mine), int(tid)))
    # yours first, most played first
    ordered: List[int] = [tid for _n, tid in sorted(played, key=lambda x: -x[0])]
    try:
        from core.lastfm_fallback import artist_top_tracks
        top, _src = artist_top_tracks(name, limit=count)
        for t in top or []:
            tid = by_title.get(fold(str(t.get("name") or "")))
            if tid is not None and tid not in ordered:
                ordered.append(tid)
    except Exception:  # noqa: BLE001 - our own plays still rank them
        logger.debug("top tracks for %s unavailable", name, exc_info=True)
    seen = set(ordered)
    ordered += [t for t in local if t not in seen]
    songs = ctx.lib.songs(ordered)[:count]
    if _catalogue_on(ctx) and len(songs) < count:
        # #2564: the hits you don't have, after yours
        from core.musicbrainz_service import strip_featuring_credit
        songs += _catalogue_top_songs(ctx, L.sid(L.ARTIST, aid), name, count - len(songs),
                                      set(by_title) | {fold(strip_featuring_credit(t or "")) for _i, t, _m in rows})
    return {"topSongs": {"song": songs}}


def _catalogue_top_songs(ctx, artist_id: str, name: str, count: int, skip: set, *,
                         radio: bool = False) -> List[Dict[str, Any]]:
    """an artist's popular songs from the catalogue, on the fly, linked to
    their album (#2564). ``skip``: folded titles already listed. ``radio``:
    their radio instead, songs by artists like them too (#3125)"""
    from core.library2.song_search import fold
    from core.musicbrainz_service import strip_featuring_credit
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    if not _catalogue_on(ctx) or count <= 0:
        return []
    kind, n = L.parse_id(artist_id, L.ARTIST, C.XARTIST) if artist_id else (None, None)
    if kind == C.XARTIST:
        row = C.get(ctx.db, "artist", n)
    elif kind == L.ARTIST:
        row = _library_artist_catalogue(ctx, n, name)
    else:
        row = C.find_artist(ctx.db, name)
    if not row:
        return []
    page_artist_id = artist_id if kind else "%s-%s" % (C.XARTIST, row["id"])
    out = []
    for t in C.radio_tracks(row) if radio else C.top_tracks(row, count + len(skip)):
        # the guest written into the title or not, it's the same song
        titles = {fold(t["title"]), fold(strip_featuring_credit(t["title"]))}
        if titles & skip:
            continue
        main = (t.get("artists") or [t["artist"]])[0]
        owned = _owned_song_by_name(ctx, t["title"], main, t.get("duration_ms") or 0)
        if owned is not None:
            mine = ctx.lib.songs([owned])
            if mine:
                out.append(mine[0])
        else:
            # a song they're featured on is someone else's, on that artist's
            # album: it was credited to the page's artist and its album filed
            # under them (#2754)
            album_artist = t.get("album_artist") or main
            theirs = (str(t.get("album_artist_provider_id") or "") == str(row["provider_id"])
                      or C._norm(album_artist) == C._norm(row["name"]))
            ext = None
            if t.get("album_provider_id"):
                ext = C.album_row_for(ctx.db, t["album_provider_id"], name=t.get("album") or "",
                                      artist_name=row["name"] if theirs else album_artist,
                                      artist_provider_id=row["provider_id"] if theirs
                                      else t.get("album_artist_provider_id"),
                                      image_url=t.get("image_url"))
            otf = OTF.register_track(
                ctx.db, title=t["title"], artist=t["artist"], album=t.get("album") or "",
                duration_ms=t.get("duration_ms") or 0, provider=C.PROVIDER,
                provider_id=t.get("provider_id") or None, cover_url=t.get("image_url"),
                # the album's year when the catalogue knows it: deezer's top
                # songs carry none, and a year was only ever filled in later
                release_year=(ext or {}).get("release_date"),
                artists=t.get("artists"),     # every artist, for a promote (#2497)
                ext_album_id=int(ext["id"]) if ext else None)
            song = OTF.to_subsonic_song(otf)
            if ext:
                song.update({"albumId": "%s-%s" % (C.XALBUM, ext["id"]), "parent": "%s-%s" % (C.XALBUM, ext["id"])})
            if theirs or C._norm(main) == C._norm(row["name"]):
                song["artistId"] = page_artist_id
            else:
                other = _library_ids_for(ctx, main).get("artist_id")
                if other:
                    song["artistId"] = L.sid(L.ARTIST, other)
                elif t.get("album_artist_provider_id") and C._norm(album_artist) == C._norm(main):
                    arow = C.artist_for_provider_id(ctx.db, t["album_artist_provider_id"], main)
                    song["artistId"] = "%s-%s" % (C.XARTIST, arow["id"])
            out.append(song)
        skip |= titles
        if len(out) >= count:
            break
    return out


# ── stream and download ──────────────────────────────────────────────────

def _stream_row(ctx) -> Dict[str, Any]:
    from core.connect.may_play import may_play_track
    _, tid = L.parse_id(_required("id"), L.TRACK)
    if not may_play_track(ctx.conn, tid, scope=ctx.scope, hide_explicit=ctx.hide_explicit):
        raise R.not_found("Song")
    rows = ctx.lib.song_rows([tid])
    if not rows:
        raise R.not_found("Song")
    return _better_copy_row(ctx, tid) or rows[0]


def _better_copy_row(ctx, tid: int) -> Optional[Dict[str, Any]]:
    """the same recording on another release in better quality (#2679): its
    file, under the song asked for (plays and scrobbles stay that song's)"""
    try:
        from core.connect.may_play import may_play_track
        from core.library2.best_copy import better_twin
        from database.music_database import get_database
        twin = better_twin(ctx.conn, get_database(), tid,
                           lambda other: may_play_track(ctx.conn, other, scope=ctx.scope,
                                                        hide_explicit=ctx.hide_explicit))
        if twin is None:
            return None
        found = ctx.lib.song_rows([twin])
        return {**found[0], "id": tid} if found else None
    except Exception:  # noqa: BLE001 - the song asked for still plays
        logger.exception("subsonic: couldn't look for a better copy of %s", tid)
        return None


def _bridged(ctx, row) -> Optional[Response]:
    """the media server's stream of a file SoulSync can't read, when its
    switch is on."""
    from core.subsonic import bridge as B
    engine = (_hooks.get("media_engine") or (lambda: None))()
    for source in B.sources_for(ctx.conn, int(row["id"]), row.get("file_source")):
        if not B.enabled(_cfg, source):
            continue
        item = B.server_item_id(ctx.conn, int(row["id"]), source)
        url = B.stream_url(engine, source, item, want_size=row.get("size"), want_path=row.get("path")) if item else None
        if url and _hooks.get("proxy_url"):
            resp = _hooks["proxy_url"](url)
            if isinstance(resp, Response):
                resp.headers[B.MARKER_FIELD] = source
            return resp
    return None


def _cant_read(ctx, row) -> Response:
    from core.subsonic import bridge as B
    resp = _bridged(ctx, row)
    if resp is not None:
        return resp
    servers = [B.SOURCE_NAMES[s] for s in B.sources_for(ctx.conn, int(row["id"]), row.get("file_source"))]
    tip = (" Turn on \"Stream files SoulSync can't read through %s\" in Settings > Devices, or add a folder "
           "override in Settings > Library." % servers[0]) if servers else " Check the music folders in Settings."
    raise R.SubsonicError(R.NOT_FOUND, "SoulSync can't read this file." + tip)


def _is_initial_play_request() -> bool:
    """Return False for HEAD, mid-track Range seeks, or 1-2 byte Range probes
    so a single playback never increments play_count multiple times."""
    if request.method == "HEAD":
        return False
    rng = (request.headers.get("Range") or "").strip().lower()
    if not rng:
        return True
    if not rng.startswith("bytes=0-"):
        return False
    tail = rng[len("bytes=0-"):].split(",", 1)[0].strip()
    if tail.isdigit() and int(tail) <= 1024:
        return False
    return True


def _proxy_with_headers(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    *,
    on_error: Optional[Callable[[], None]] = None,
) -> Optional[Response]:
    proxy = _hooks.get("proxy_url")
    if not proxy:
        return None
    if on_error is not None:
        try:
            return proxy(url, headers, on_error=on_error)
        except TypeError:
            # an older hook without on_error: say so, or a broken link stays cached unseen
            logger.debug("stream proxy hook takes no on_error; a broken link stays cached")
    try:
        return proxy(url, headers)
    except TypeError:
        return proxy(url)


def _stream_otf(ctx, otf_id: int) -> tuple[Dict[str, Any], str]:
    from core.subsonic import on_the_fly as OTF
    if not _otf_on(ctx):
        raise R.not_found("Song")
    OTF.maybe_prune(ctx.db, _cfg)
    otf_row = OTF.get_track(ctx.db, otf_id)
    if not otf_row:
        raise R.not_found("Song")
    local = OTF.fetch_audio(ctx.db, otf_row, downloader=_hooks.get("otf_downloader"))
    if not local:
        raise R.SubsonicError(R.NOT_FOUND, "Could not fetch this song on the fly right now.")
    updated = otf_row
    if _is_initial_play_request() and _counts_at_stream_start(ctx):
        updated = OTF.record_play(ctx.db, otf_id, source="stream") or otf_row
        if int(updated.get("play_count") or 0) >= 2:
            _promote_otf(ctx, updated, "Replayed on-the-fly track in music app")
    fake_row = {
        "duration": int(updated.get("duration_ms") or 0),
        "bitrate": int(updated.get("bitrate") or OTF.LIKELY_KBPS),
    }
    return fake_row, local


# the link a listen of an unowned song began on, per app. the copy saved
# meanwhile holds the same song in other bytes, and a player that gets the rest
# from it after a pause stops (#3116). youtube's links live six hours
_LISTEN_LINK_S = 5 * 3600.0
_listen_links: Dict[Tuple[str, int], Tuple[float, Any]] = {}
_listen_lock = threading.Lock()


def _listen_link(ctx, otf_id: int):
    """the link this app's running listen came from, None for a new listen"""
    m = re.match(r"\s*bytes=(\d+)-", request.headers.get("Range") or "")
    if not m or int(m.group(1)) == 0:
        return None
    with _listen_lock:
        at, link = _listen_links.get((_client_key(ctx), otf_id), (0.0, None))
    return link if link is not None and time.monotonic() - at < _LISTEN_LINK_S else None


def _keep_listen_link(ctx, otf_id: int, link) -> None:
    """remember it, or forget it (None)"""
    key, now = (_client_key(ctx), otf_id), time.monotonic()
    with _listen_lock:
        _listen_links.pop(key, None)
        for old in [k for k, (at, _l) in _listen_links.items() if now - at >= _LISTEN_LINK_S]:
            del _listen_links[old]
        if link is not None:
            _listen_links[key] = (now, link)


# which of a friend's files a listen of an on-the-fly song goes on in, per app
_friend_listens: Dict[Tuple[str, int, int], Tuple[float, str]] = {}


def _has_a_place(ctx, row: Dict[str, Any]) -> bool:
    """a song that plays from a playlist kept out of the library, or from a
    friend: hearing it twice is no reason to download it"""
    from core.playlists import apart
    return bool((ctx.apart and apart.find(ctx.db, ctx.profile_id, row)) or ctx.friends.links([row])[0])


def _kept_apart(ctx, otf_id: int) -> Optional[Tuple[Dict[str, Any], str]]:
    """the song a playlist keeps out of the library, as a file here (#3121)"""
    from core.playlists import apart
    from core.subsonic import on_the_fly as OTF
    row = OTF.get_track(ctx.db, otf_id) if ctx.apart else None
    found = apart.find(ctx.db, ctx.profile_id, row, clean=ctx.hide_explicit, saved=True) if row else None
    if not found:
        return None
    if _is_initial_play_request() and _counts_at_stream_start(ctx):
        OTF.record_play(ctx.db, otf_id, source="stream")
    ms = int(found["duration_ms"] or 0)
    return {"bitrate": round(int(found["size"] or 0) * 8 / ms) if ms else None, "duration": ms}, found["path"]


def _stream_from_friend(ctx, otf_id: int) -> Optional[Response]:
    """the song at a merged friend's, when one has it and is there (#3121)"""
    from core.friends import merged_play
    from core.player.song_convert import SMALLER
    from core.subsonic import on_the_fly as OTF
    if not ctx.friends.every:
        return None
    row = OTF.get_track(ctx.db, otf_id)
    if not row:
        return None
    asked = _int("maxBitRate", 0)
    kbps = next((k for k in SMALLER if k <= asked), SMALLER[-1]) if asked else 0
    listen, now = (_client_key(ctx), otf_id, kbps), time.monotonic()
    resp = None
    began, key = _friend_listens.get(listen, (0.0, ""))
    if key and now - began < _LISTEN_LINK_S:
        resp = merged_play.sound(ctx.db, config_manager, ctx.profile_id, key, request.headers.get("Range"))
    if resp is None:
        _friend_listens.pop(listen, None)
        found = merged_play.offer(ctx.db, config_manager, ctx.profile_id, row, clean=ctx.hide_explicit, kbps=kbps)
        resp = found and merged_play.sound(ctx.db, config_manager, ctx.profile_id, found["key"],
                                           request.headers.get("Range"))
        if not resp:
            return None
        if len(_friend_listens) > 500:
            _friend_listens.clear()
        _friend_listens[listen] = (now, found["key"])
    if _is_initial_play_request() and _counts_at_stream_start(ctx):
        OTF.record_play(ctx.db, otf_id, source="stream")
    return resp


def _try_direct_otf_stream(ctx, otf_id: int) -> Optional[Response]:
    """Start streaming an uncached on-the-fly song immediately via direct HTTPS
    proxy while filling the local cache in the background (#2423)."""
    from core.subsonic import on_the_fly as OTF
    from core.subsonic import transcode as X

    if not _otf_on(ctx):
        raise R.not_found("Song")
    # If a custom downloader hook was injected (e.g. tests), use the local-file path.
    if _hooks.get("otf_downloader") is not None or not _hooks.get("proxy_url"):
        return None
    # Respect explicit timeOffset requests via the local transcode/seek pipeline.
    if _int("timeOffset", 0) > 0:
        return None
    OTF.maybe_prune(ctx.db, _cfg)
    otf_row = OTF.get_track(ctx.db, otf_id)
    if not otf_row:
        raise R.not_found("Song")
    # Already cached on disk? Instant local playback/transcoding wins, for a new
    # listen: one that began on the link stays on it (#3116)
    began_on = _listen_link(ctx, otf_id)
    if began_on is None and otf_row.get("file_path") and os.path.isfile(str(otf_row["file_path"])):
        if _is_initial_play_request():
            _keep_listen_link(ctx, otf_id, None)
        return None
    resolved = began_on or OTF.resolve_stream(ctx.db, otf_row)
    if resolved is None:
        return None
    # If the client explicitly asked for a lower bitrate or different format,
    # fall back to the local transcode path so we never ignore mobile data caps.
    plan = X.decide(
        suffix=resolved.suffix,
        source_kbps=resolved.bitrate,
        fmt=_one("format", "") or "",
        max_kbps=_int("maxBitRate", 0),
        default_fmt=str(_cfg("music_apps.transcode_format", "mp3")),
        have_ffmpeg=bool(X.ffmpeg()),
    )
    if not plan.raw:
        return None
    def broken():
        OTF.clear_stream_cache(otf_id)
        _keep_listen_link(ctx, otf_id, None)

    resp = _proxy_with_headers(resolved.url, resolved.headers, on_error=broken)
    if not isinstance(resp, Response) or resp.status_code >= 400:
        broken()
        return None
    if _is_initial_play_request():
        _keep_listen_link(ctx, otf_id, resolved)
    # Fill the local cache in parallel for replays & wishlist promotion.
    OTF.start_background_cache(ctx.db, otf_row)
    if _is_initial_play_request() and _counts_at_stream_start(ctx):
        updated = OTF.record_play(ctx.db, otf_id, source="stream") or otf_row
        if int(updated.get("play_count") or 0) >= 2:
            _promote_otf(ctx, updated, "Replayed on-the-fly track in music app")
    return resp


def _learn_artists_later(db, otf_id: int) -> None:
    """a song that starts is worth asking who's on it, without holding it up:
    its links, and its tags when it's kept, have the guests then (#3162)"""
    from core.subsonic import catalogue as C
    from core.subsonic import on_the_fly as OTF
    C.in_background(lambda: OTF.learn_artists(db, OTF.get_track(db, otf_id) or {}))


@method("stream")
def stream(ctx):
    from core.subsonic import transcode as X
    kind, tid = L.parse_id(_required("id"), L.TRACK, L.OTF)
    own = _kept_apart(ctx, tid) if kind == L.OTF else None
    if kind == L.OTF and _catalogue_on(ctx) and _is_initial_play_request():
        _learn_artists_later(ctx.db, tid)
    if own:
        row, local = own
    elif kind == L.OTF:
        direct = _stream_from_friend(ctx, tid) or _try_direct_otf_stream(ctx, tid)
        if direct is not None:
            return direct
        row, local = _stream_otf(ctx, tid)
    else:
        row = _stream_row(ctx)
        local = _local_file(ctx, row)
        if not local:
            return _cant_read(ctx, row)
    suffix = os.path.splitext(local)[1].lstrip(".").lower()
    plan = X.decide(suffix=suffix, source_kbps=L._kbps(row.get("bitrate")), fmt=_one("format", "") or "",
                    max_kbps=_int("maxBitRate", 0), default_fmt=str(_cfg("music_apps.transcode_format", "mp3")),
                    have_ffmpeg=bool(X.ffmpeg()))
    offset = _int("timeOffset", 0)
    if not plan.raw:
        try:
            chunks = X.open_stream(local, plan, offset,
                                   max_jobs=X.clamp_jobs(_cfg("music_apps.transcode_slots", X.MAX_JOBS)))
        except X.Busy:
            # never the bigger file instead: the app asked for less, often on mobile data
            logger.info("music apps: every transcoder stayed busy for %ss, asking the app to retry",
                        int(X.WAIT_SECONDS))
            raise R.SubsonicError(R.GENERIC, "The server is busy converting other songs. Try again in a moment.") from None
        except OSError as exc:
            logger.warning("music apps: transcode failed to start: %s", exc)
            chunks = None
        if chunks is not None:
            headers = {"X-Content-Duration": str(max(0, L._secs(row.get("duration")) - offset)),
                       "Cache-Control": "no-cache"}
            # flac's size can't be known ahead (no fixed bitrate): no estimate
            if _bool("estimateContentLength", False) and plan.kbps:
                headers["Content-Length"] = str(X.estimate_length(L._secs(row.get("duration")), plan.kbps, offset))
            return Response(chunks, mimetype=plan.mime, headers=headers, direct_passthrough=True)
    return _hooks["serve_file"](local)


@method("download")
def download(ctx):
    kind, tid = L.parse_id(_required("id"), L.TRACK, L.OTF)
    own = _kept_apart(ctx, tid) if kind == L.OTF else None
    if own:
        local = own[1]
    elif kind == L.OTF:
        theirs = _stream_from_friend(ctx, tid)
        if theirs is not None:
            return theirs
        _, local = _stream_otf(ctx, tid)
    else:
        row = _stream_row(ctx)
        local = _local_file(ctx, row)
        if not local:
            return _cant_read(ctx, row)
    resp = _hooks["serve_file"](local)
    if isinstance(resp, Response):
        resp.headers["Content-Disposition"] = attachment(os.path.basename(local))
    return resp


__all__ = ["bp", "configure", "create_blueprint", "authenticate", "error_response", "is_rest_path",
           "method_name", "METHODS", "PUBLIC_METHODS", "EXTENSIONS"]
