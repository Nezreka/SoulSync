"""SoulSync — video media-server adapters (Plex / Jellyfin).

Turn the live, already-connected media clients (owned by the shared
MediaServerEngine) into normalized dicts the scanner understands. We REUSE the
shared connection/auth (don't reinvent it) but keep all video-section logic here
so music code is untouched.

NOTE: these talk to real Plex/Jellyfin servers and can only be fully validated
against a live server. The scanner itself is server-agnostic and unit-tested
with a fake source; bugs found here against a real library are localized to
these adapters.
"""

from __future__ import annotations

import os
import re
import time
import threading
import hashlib
from datetime import datetime
from typing import Any, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("video_sources")

# Library scans are bulk operations — a far longer per-request timeout than the
# shared client's interactive one, so big libraries don't read-timeout mid-scan.
# However, connection attempts (TCP SYN) must fail quickly (8s) to avoid stalling
# Gunicorn workers on unreachable or offline servers.
PLEX_CONNECT_TIMEOUT = 8
# what a listing of ids leaves out, and how many it asks for at once
_PLEX_BULKY = ("Media,Genre,Country,Guid,Rating,Collection,Director,Writer,Role,Producer,"
               "Similar,Image,UltraBlurColors")
_PLEX_ID_PAGE = 2000
PLEX_SCAN_TIMEOUT = 120

_plex_srv_cache: Dict[str, Any] = {"srv": None, "at": 0.0, "key": ""}
_plex_status_cache: Dict[str, Any] = {"srv": None, "at": 0.0, "key": ""}
_plex_cache_lock = threading.RLock()
# the agents of a plex library that is never matched ("other videos", personal media)
PLEX_HOME_AGENTS = ("com.plexapp.agents.none", "tv.plex.agents.none")


def invalidate_video_source_cache() -> None:
    """Force the next _build_source call to re-establish connections."""
    with _plex_cache_lock:
        _plex_srv_cache.update(srv=None, at=0.0, key="")
        _plex_status_cache.update(srv=None, at=0.0, key="")


def _to_int(val):
    if val is None:
        return None
    m = re.match(r"\d+", str(val))
    return int(m.group()) if m else None


def _parse_plex_guids(obj) -> dict:
    """tmdb/imdb/tvdb ids from a Plex item's guids — Plex already matched them."""
    out = {"tmdb_id": None, "imdb_id": None, "tvdb_id": None}
    try:
        for g in (getattr(obj, "guids", None) or []):
            gid = getattr(g, "id", "") or ""
            if "://" not in gid:
                continue
            scheme, value = gid.split("://", 1)
            scheme = scheme.lower()
            if scheme == "imdb":
                out["imdb_id"] = (value.split("?")[0] or None)
            elif scheme == "tmdb":
                out["tmdb_id"] = _to_int(value)
            elif scheme == "tvdb":
                out["tvdb_id"] = _to_int(value)
    except Exception:
        pass
    return out


def _iso_dt(v):
    """ISO 'YYYY-MM-DD HH:MM:SS' from a plexapi datetime, an ISO string
    (Jellyfin LastPlayedDate), or None. Never raises."""
    try:
        if not v:
            return None
        if isinstance(v, str):
            return v[:19].replace("T", " ") or None
        return v.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:   # noqa: BLE001
        return None


def _parse_jf_providers(item) -> dict:
    """tmdb/imdb/tvdb ids from a Jellyfin item's ProviderIds."""
    providers = item.get("ProviderIds") or {}
    low = {(k or "").lower(): v for k, v in providers.items()}
    return {
        "imdb_id": low.get("imdb") or None,
        "tmdb_id": _to_int(low.get("tmdb")),
        "tvdb_id": _to_int(low.get("tvdb")),
    }


def _vdb(db=None):
    """The video DB (the given one, or a fresh handle). None if unavailable."""
    if db is not None:
        return db
    try:
        from database.video_database import VideoDatabase
        return VideoDatabase()
    except Exception:
        return None


def video_plex_config(db=None):
    """VIDEO's effective Plex connection: the video side's OWN stored creds
    (video.db) when set, otherwise INHERITED read-only from the music config.
    The video side never writes the music config, so this is one-way."""
    db = _vdb(db)
    try:
        url = (db.get_setting("video_plex_url") or "").strip() if db else ""
        token = (db.get_setting("video_plex_token") or "").strip() if db else ""
    except Exception:
        url, token = "", ""
    if url and token:
        return {"base_url": url, "token": token, "source": "video"}
    try:
        from core.settings import config_manager
        cfg = config_manager.get_plex_config() or {}
        return {"base_url": cfg.get("base_url") or "", "token": cfg.get("token") or "",
                "source": "music"}
    except Exception:
        return {"base_url": "", "token": "", "source": "music"}


def video_jellyfin_config(db=None):
    """VIDEO's effective Jellyfin connection: the video side's OWN stored creds
    when set, otherwise INHERITED read-only from the music config."""
    db = _vdb(db)
    try:
        url = (db.get_setting("video_jellyfin_url") or "").strip() if db else ""
        key = (db.get_setting("video_jellyfin_key") or "").strip() if db else ""
    except Exception:
        url, key = "", ""
    if url and key:
        return {"base_url": url, "api_key": key, "source": "video"}
    try:
        from core.settings import config_manager
        cfg = config_manager.get_jellyfin_config() or {}
        return {"base_url": cfg.get("base_url") or "", "api_key": cfg.get("api_key") or "",
                "source": "music"}
    except Exception:
        return {"base_url": "", "api_key": "", "source": "music"}


def resolve_video_server(db=None):
    """The server the VIDEO side uses — a configured Plex/Jellyfin, resolved
    INDEPENDENTLY of the music 'active server' pointer (so e.g. Navidrome-for-music
    + Plex-for-video works, and music-only servers never apply here). Returns
    'plex' | 'jellyfin' | None. Order: explicit video pick → the single configured
    one → with both, the one the library was read from → Plex → None. 'Configured'
    means video's EFFECTIVE config
    (its own creds, or inherited from music) has a base_url."""
    db = _vdb(db)
    plex_ok = bool(video_plex_config(db).get("base_url"))
    jelly_ok = bool(video_jellyfin_config(db).get("base_url"))

    pref = None
    if db is not None:
        try:
            pref = db.get_setting("video_server")
        except Exception:
            pref = None
    if pref == "plex" and plex_ok:
        return "plex"
    if pref == "jellyfin" and jelly_ok:
        return "jellyfin"
    if pref == "soulsync":
        # soulsync scans its own folders (core/video/disk_source.py)
        return "soulsync"
    # Fully INDEPENDENT of the music 'active server' — only an explicit video pick
    # or the configured server(s) decide, so changing the music server NEVER
    # changes video (and vice-versa). Auto-pick the single configured one; default
    # to Plex when both are set (the user picks Jellyfin via the Video Source panel).
    if plex_ok and not jelly_ok:
        return "plex"
    if jelly_ok and not plex_ok:
        return "jellyfin"
    if plex_ok and jelly_ok:
        return "jellyfin" if _library_is_jellyfins(db) else "plex"
    # no media server at all: soulsync's own folder scan is the library, when
    # there are folders to scan and no server's library is already here (an
    # install whose server is only unconfigured for now keeps its rows as is)
    return "soulsync" if _standalone_ready(db) else None


def _library_is_jellyfins(db) -> bool:
    """nobody picked a server, jellyfin was the only one and its library was read.
    connecting plex as well (here or on the music side) doesn't make plex the
    video server: the library would look empty (#3176)"""
    try:
        def has(server):
            return any(db.titles_on_server(server).values())
        return db is not None and has("jellyfin") and not has("plex")
    except Exception:   # noqa: BLE001 - plex stays the guess
        logger.debug("video sources: could not tell whose the library is", exc_info=True)
        return False


def _standalone_ready(db) -> bool:
    if db is None:
        return False
    try:
        if not (db.get_setting("movies_path") or db.get_setting("tv_path")):
            return False
        conn = db._get_connection()
        try:
            for table in ("movies", "shows"):
                if conn.execute(f"SELECT 1 FROM {table} WHERE server_source IN ('plex', 'jellyfin') "
                                "LIMIT 1").fetchone():
                    return False
        finally:
            conn.close()
        return True
    except Exception:   # noqa: BLE001 - unreadable: as before, no server
        return False


def _video_jellyfin_source(cfg, movies_lib=None, tv_lib=None):
    """A JellyfinVideoSource connected with VIDEO's OWN config — independent of
    music's shared singleton client. The video source only needs base_url/api_key
    (for _make_request) and any valid user_id (for /Users/{id}/Items browsing)."""
    base = (cfg.get("base_url") or "").rstrip("/")
    key = cfg.get("api_key") or ""
    if not base or not key:
        return None
    try:
        from core.jellyfin_client import JellyfinClient
        client = JellyfinClient()
        client.base_url = base
        client.api_key = key
        users = client._make_request("/Users") or []
        if not users:
            return None
        # Jellyfin scopes /Users/{id}/Views to that user's library access, so honor
        # the user the operator explicitly picked (stored video_jellyfin_user). Until
        # they pick, default to an ADMIN (full visibility) so nothing's hidden.
        pref = ""
        try:
            _db = _vdb()
            pref = (_db.get_setting("video_jellyfin_user") or "") if _db else ""
        except Exception:
            pref = ""
        chosen = next((u for u in users if u.get("Id") == pref), None)
        if chosen is None:
            admins = [u for u in users if (u.get("Policy") or {}).get("IsAdministrator")]
            chosen = (admins or users)[0]
        uid = chosen.get("Id")
        if not uid:
            return None
        client.user_id = uid
        return JellyfinVideoSource(client, movies_lib=movies_lib, tv_lib=tv_lib)
    except Exception:
        logger.exception("video sources: Jellyfin connect failed")
        return None


def video_jellyfin_test(cfg):
    """Diagnose the video Jellyfin connection precisely (for the Test button).
    Returns (ok: bool, message: str). Distinguishes 'can't reach the server',
    'API key rejected', and 'no users' instead of one vague failure. sends the
    same header pair the music client does; a bare x-emby-token alone is a 401
    on jellyfin 12 (#1250)."""
    base = (cfg.get("base_url") or "").rstrip("/")
    key = cfg.get("api_key") or ""
    if not base or not key:
        return False, "Jellyfin URL/API key not set"
    import requests
    from core.jellyfin_client import jellyfin_auth_headers
    headers = jellyfin_auth_headers(key)
    try:
        info = requests.get(base + "/System/Info", headers=headers, timeout=8)
    except requests.exceptions.ConnectionError:
        return False, "Can't reach Jellyfin at %s — is it running and reachable on that host/port?" % base
    except requests.exceptions.RequestException as e:
        return False, "Couldn't connect to Jellyfin: %s" % (e,)
    if info.status_code in (401, 403):
        return False, "Jellyfin rejected the API key (HTTP %d). Check the key." % info.status_code
    if info.status_code != 200:
        return False, "Jellyfin returned HTTP %d for /System/Info." % info.status_code
    try:
        users = requests.get(base + "/Users", headers=headers, timeout=8).json()
    except Exception:
        users = None
    if not users:
        return False, "Connected, but Jellyfin returned no users for this API key."
    name = (info.json() or {}).get("ServerName") or "Jellyfin"
    return True, "Connected to %s" % name


def _build_source(movies_lib=None, tv_lib=None, *, interactive=False, server=None):
    """Build a media source for the VIDEO server (see resolve_video_server),
    restricted to the named Movies/TV libraries when given. Uses VIDEO's OWN
    effective connection config (its creds, or inherited from music) — never the
    music side's live connection, so the two stay independent. ``server``
    names one outright ('plex' | 'jellyfin'): the other server, for
    core/video/server_links.py."""
    db = _vdb()
    server = server or resolve_video_server(db)

    if server == "plex":
        cfg = video_plex_config(db)
        base_url, token = cfg.get("base_url"), cfg.get("token")
        if not base_url or not token:
            return None
        key = hashlib.sha256(f"{base_url}|{token}".encode()).hexdigest()
        cache = _plex_status_cache if interactive else _plex_srv_cache
        with _plex_cache_lock:
            now = time.time()
            if cache["key"] == key and 0 <= now - cache["at"] < 60:
                srv = cache["srv"]
                return PlexVideoSource(srv, movies_lib=movies_lib, tv_lib=tv_lib) if srv is not None else None
            try:
                from plexapi.server import PlexServer
                # The constructor itself makes an HTTP request. A short connect
                # timeout alone cannot bound a server that accepts TCP then stalls.
                srv = PlexServer(base_url, token, timeout=(PLEX_CONNECT_TIMEOUT, PLEX_CONNECT_TIMEOUT))
                if not interactive:
                    srv._timeout = (PLEX_CONNECT_TIMEOUT, PLEX_SCAN_TIMEOUT)
                cache.update(srv=srv, at=time.time(), key=key)
                return PlexVideoSource(srv, movies_lib=movies_lib, tv_lib=tv_lib)
            except Exception as e:
                logger.warning("video sources: Plex connect failed: %s", e)
                cache.update(srv=None, at=time.time(), key=key)
                return None

    if server == "jellyfin":
        return _video_jellyfin_source(video_jellyfin_config(db), movies_lib, tv_lib)

    if server == "soulsync" and db is not None:
        from core.video.disk_source import DiskVideoSource
        from core.video.file_identity import hash_lookup
        return DiskVideoSource(db, hash_lookup=hash_lookup(db))

    return None


def _load_selection():
    """The user's Movies/TV library choice for the VIDEO server (or {})."""
    try:
        from database.video_database import VideoDatabase
        server = resolve_video_server()
        if not server:
            return {}
        return VideoDatabase().get_library_selection(server)
    except Exception:
        logger.exception("video sources: could not load library selection")
        return {}


def get_active_video_source(*, interactive=False):
    """Source for SCANNING — restricted to the user-mapped Movies/TV libraries.
    An unmapped kind scans nothing (see scan_problem), never every library."""
    sel = _load_selection() or {}
    return _build_source(_movie_pick(sel), _tv_pick(sel), interactive=interactive)


def _auto_pick_single_libraries(server, libs, sel, db=None):
    """a kind nobody ever picked (None; '' means picked none on purpose) takes
    the server's only library of that kind, saved, so a fresh install's first
    scan reads something. two or more stays unpicked: that's the user's call."""
    if not server:
        return sel
    sel = dict(sel or {})
    for key in ("movies", "tv"):
        found = (libs or {}).get(key) or []
        if sel.get(key) is None and len(found) == 1 and found[0].get("title"):
            try:
                _vdb(db).set_setting(server + "." + key + "_library", found[0]["title"])
                sel[key] = found[0]["title"]
                logger.info("video: picked the only %s library on %s: %s", key, server, found[0]["title"])
            except Exception:
                logger.exception("video: could not save the auto-picked %s library", key)
    return sel


def scan_video_source():
    """get_active_video_source for a SCAN: a never-picked kind gets the server's
    only library of that kind first. kept off the general getter, which runs on
    every video lookup and shouldn't list libraries each time."""
    sel = _load_selection() or {}
    if sel.get("movies") is None or sel.get("tv") is None:
        src = _build_source()
        if src is not None:
            try:
                sel = _auto_pick_single_libraries(src.server_name, src.available_libraries(), sel)
            except Exception:
                logger.debug("video: library auto-pick failed", exc_info=True)
    return _build_source(_movie_pick(sel), _tv_pick(sel))


def source_for_server(server: str):
    """a source for a NAMED server, whichever one is the video server: its
    picked libraries, and for a kind never picked there, every library of
    that kind it has. None when it isn't connected. the second server is only
    ever read to find the same titles (core/video/server_links.py), so
    reading all of a kind's libraries is what matching wants."""
    db = _vdb()
    if server not in ("plex", "jellyfin") or db is None:
        return None
    sel = db.get_library_selection(server) or {}
    movies, tv = _movie_pick(sel), _tv_pick(sel)
    if sel.get("movies") is None or sel.get("tv") is None:
        probe = _build_source(server=server)
        if probe is None:
            return None
        try:
            libs = probe.available_libraries() or {}
        except Exception:   # noqa: BLE001 - unreachable: not connected for now
            logger.debug("video: couldn't list %s libraries", server, exc_info=True)
            return None
        if sel.get("movies") is None:
            movies = [x["title"] for x in libs.get("movies") or [] if x.get("title")] or None
        if sel.get("tv") is None:
            tv = [x["title"] for x in libs.get("tv") or [] if x.get("title")] or None
    return _build_source(movies, tv, server=server)


def configured_video_servers(db=None) -> list:
    """the media servers the video side has a connection for"""
    db = _vdb(db)
    out = []
    if video_plex_config(db).get("base_url"):
        out.append("plex")
    if video_jellyfin_config(db).get("base_url"):
        out.append("jellyfin")
    return out


def normalize_media_type(media_type) -> str:
    """'movie'|'show'|'all' — accepts the friendly aliases (movies/tv/series/…) the
    UI and automation configs use. Movies and TV are independent libraries, so the
    scan family is scoped by this everywhere."""
    m = str(media_type or "all").lower()
    if m in ("movie", "movies", "film", "films"):
        return "movie"
    if m in ("show", "shows", "tv", "series", "episode", "episodes"):
        return "show"
    return "all"


def refresh_video_server_sections(media_type="all"):
    """Tell the active media server to rescan its selected VIDEO sections (so newly
    downloaded files get indexed) — the video twin of music's 'Scan Library'.
    ``media_type`` scopes it to one library ('movie' / 'show'); 'all' (default) nudges
    both. Returns {ok, sections} or {ok: False, error}. with plex and jellyfin linked
    the other one is told as well (``linked`` names it), whatever this one answers."""
    media_type = normalize_media_type(media_type)
    linked = refresh_linked_server(media_type)
    said = _refresh_active(media_type)
    return {**said, "linked": linked} if linked else said


def _refresh_active(media_type) -> dict:
    src = get_active_video_source()
    if src is None:
        return {"ok": False, "error": "No video server configured"}
    if not hasattr(src, "refresh_sections"):
        return {"ok": False, "error": "This server doesn't support a scan trigger"}
    try:
        return src.refresh_sections(media_type) or {"ok": False, "sections": 0}
    except Exception as e:   # noqa: BLE001 - surface any server error to the automation
        logger.exception("video sources: refresh failed")
        invalidate_video_source_cache()
        return {"ok": False, "error": str(e)}


def refresh_linked_server(media_type="all", item=None):
    """tell the second of two linked servers (core/video/server_links.py) that files
    came or went: it found out on its own schedule only, so an episode was on plex
    and missing from jellyfin until then (#3177). on a thread of its own, nobody
    waits for it and its trouble is only logged. ``item``: what was just
    downloaded, a server that has it already isn't made to look. returns the
    server's name, None when nothing is linked."""
    media_type = normalize_media_type(media_type)
    try:
        from core.video import server_links
        db = _vdb()
        other = server_links.other_server(db) if db is not None and server_links.enabled(db) else None
    except Exception:   # noqa: BLE001 - never in the way of the video server's own refresh
        logger.debug("video sources: could not tell the linked server", exc_info=True)
        return None
    if not other:
        return None
    _aside(lambda: _refresh_linked(other, media_type, item))
    return other


def _aside(job) -> None:
    threading.Thread(target=job, name="video-linked-refresh", daemon=True).start()


def _refresh_linked(server: str, media_type: str, item=None) -> None:
    try:
        src = source_for_server(server)
        if src is None or not hasattr(src, "refresh_sections"):
            logger.info("video: %s is linked but can't be reached, it isn't told to look for new files", server)
            return
        if item and hasattr(src, "has_item") and src.has_item(media_type, item):
            return
        said = src.refresh_sections(media_type) or {}
        logger.info("video: %s told to look for changes too (%s section(s))", server, said.get("sections", 0))
    except Exception:   # noqa: BLE001 - the video server's own refresh is what counts
        logger.warning("video: %s could not be told to look for changes", server, exc_info=True)


def set_video_poster(server_id, *, image_url=None, image_bytes=None, kind="movie",
                     delete_key=None) -> dict:
    """Push a poster to the active media server (Plex/Jellyfin) for the given item.
    ``delete_key`` lets an overlay re-apply drop its previous Plex upload first (ignored by
    Jellyfin, which replaces in place)."""
    src = get_active_video_source()
    if src is None:
        return {"ok": False, "error": "No video server configured"}
    if not hasattr(src, "set_poster"):
        return {"ok": False, "error": "This server doesn't support setting a poster"}
    try:
        return src.set_poster(server_id, image_url=image_url, image_bytes=image_bytes, kind=kind,
                              delete_key=delete_key)
    except Exception as e:   # noqa: BLE001 - surface any server error to the caller
        logger.exception("video sources: set_poster failed")
        invalidate_video_source_cache()
        return {"ok": False, "error": str(e)}


def video_server_scan_in_progress(media_type="all"):
    """True if the active video server is mid-scan for the given library (or either,
    for 'all'); False if idle; None if it can't be determined — no server, or an
    adapter that can't report scan state. Callers fall back to a fixed wait on None."""
    media_type = normalize_media_type(media_type)
    src = get_active_video_source(interactive=True)
    if src is None or not hasattr(src, "is_scanning"):
        return None
    try:
        return bool(src.is_scanning(media_type))
    except Exception:
        logger.debug("video sources: scan-status check failed", exc_info=True)
        with _plex_cache_lock:
            if _plex_status_cache['srv'] is getattr(src, '_server', None):
                _plex_status_cache.update(srv=None, at=time.time())
        return None


def video_server_has_item(media_type, item) -> bool:
    """True if the active server already has this specific grab indexed — the signal
    for the post-download scan to skip a library's expensive crawl. Conservative: any
    uncertainty (no server, unsupported, error, no match) → False, so we scan."""
    media_type = normalize_media_type(media_type)
    if media_type not in ("movie", "show") or not item:
        return False
    src = get_active_video_source()
    if src is None or not hasattr(src, "has_item"):
        return False
    try:
        return bool(src.has_item(media_type, item))
    except Exception:
        logger.debug("video sources: has_item probe failed", exc_info=True)
        invalidate_video_source_cache()
        return False


def server_library_folders():
    """the folders the picked server libraries read, as the server sees them,
    or None when the server can't be asked right now"""
    src = scan_video_source()        # the picked libraries, as a scan reads them
    if src is None or not hasattr(src, "library_folders"):
        return None
    try:
        return src.library_folders()
    except Exception:   # noqa: BLE001 - an unreachable server: the caller falls back
        logger.debug("could not list the server's library folders", exc_info=True)
        return None


def list_video_libraries():
    """Discover the active server's video libraries for the mapping UI:
    {'server', 'movies': [{'title'}], 'tv': [{'title'}]} or None."""
    src = _build_source()
    if src is None:
        return None
    out = src.available_libraries()
    out["server"] = src.server_name
    return out


def _title_list(name) -> list:
    """A library pick as a list of titles. The picks were one title each; the TV
    and movie picks can now be several (the main one plus ``*_more``). ''/None -> [],
    'X' -> ['X'], a list -> its non-empty titles in order."""
    if not name:
        return []
    if isinstance(name, (list, tuple)):
        out = []
        for t in name:
            t = str(t or "").strip()
            if t and t not in out:
                out.append(t)
        return out
    return [str(name)]


def _movie_pick(sel: dict):
    """the movie libraries a scan reads: the main pick, then the extra ones.
    None when nothing is picked (the scan then reads no movies at all)."""
    sel = sel or {}
    picks = _title_list([sel.get("movies")] + list(sel.get("movies_more") or []))
    return picks or None


def _tv_pick(sel: dict):
    """The TV libraries a scan reads: the main pick, then the extra ones.
    None when nothing is picked (the scan then reads no TV at all)."""
    sel = sel or {}
    picks = _title_list([sel.get("tv")] + list(sel.get("tv_more") or []))
    return picks or None


def _wanted_libraries(media_type, movies_lib, tv_lib):
    """(label, kind, picked name) for each library a scan of media_type reads."""
    wants = []
    if media_type in ("all", "movie"):
        wants.append(("Movies", "movie", movies_lib))
    if media_type in ("all", "show"):
        wants.append(("TV", "show", tv_lib))
    return wants


def _no_library_message(wants):
    labels = " or ".join(label for label, _, _ in wants)
    return ("No %s library is picked to scan. Choose one in Settings → Server Connection." % labels)


def _missing_library_message(label, name, server):
    return ("%s library '%s' isn't on %s anymore, or the selected user can't see it. "
            "Re-pick it in Settings → Server Connection." % (label, name, server))


# ── Plex ──────────────────────────────────────────────────────────────────────
def _format_from_name(path: str) -> dict:
    """Release-name format tokens (Radarr-style): HDR flavor + Atmos from the
    FILENAME. This is the only cheap signal Plex gives us — stream-level HDR
    data needs a per-item reload (an N+1 the scan must never do). Jellyfin
    overrides with real stream facts where it has them."""
    s = (path or "").lower().replace(".", " ").replace("_", " ")
    out = {}
    dv = bool(re.search(r"\b(dv|dovi|dolby.?vision)\b", s))
    hdr10p = bool(re.search(r"\bhdr10(\+|plus)\b", s))
    hdr = hdr10p or bool(re.search(r"\bhdr(10)?\b", s))
    hlg = bool(re.search(r"\bhlg\b", s))
    parts = []
    if dv:
        parts.append("DV")
    if hdr:
        parts.append("HDR10+" if hdr10p else "HDR10")
    elif hlg:
        parts.append("HLG")
    if parts:
        out["dynamic_range"] = " ".join(parts)
    if re.search(r"\batmos\b", s):
        out["atmos"] = True
    return out


def _file_edition(path: Any, title: Any = "", server_edition: Any = None) -> Optional[str]:
    """Extract edition from filename ({edition-...} / release tokens),
    falling back to server-reported editionTitle when present."""
    from core.video.disk_source import edition_of
    name = os.path.basename(str(path or "").replace("\\", "/"))
    edition = edition_of(name, title if isinstance(title, str) else "")
    if edition:
        return edition
    if isinstance(server_edition, str) and server_edition.strip():
        return server_edition.strip()
    return None


def _union_episode_delta_shows(section, since, shows):
    """Union into ``shows`` the parent shows of any EPISODE ADDED since ``since``.

    A new episode doesn't change its show's addedAt, so the show-level addedAt delta misses
    freshly-added episodes. Searching at the EPISODE level by ``addedAt`` and pulling the parent
    shows catches them. (addedAt, not updatedAt — Plex's nightly refresh bumps updatedAt on
    ~every episode, which would drag in the whole library.) De-duplicated by ratingKey. Best-
    effort: any hiccup returns ``shows`` unchanged so the show-level delta still stands."""
    try:
        shows = list(shows)
        seen = {str(getattr(s, "ratingKey", "") or "") for s in shows}
        extra_keys = []
        try:
            eps = section.search(libtype="episode", filters={"addedAt>>": since},
                                 sort="addedAt:desc", maxresults=2000)
        except Exception:   # noqa: BLE001 - the episode delta is an assist over the show delta
            logger.debug("Plex: episode addedAt delta search failed", exc_info=True)
            eps = []
        try:
            # WATCH delta: watching (even partially) bumps an episode's lastViewedAt but not
            # the show's addedAt, so without this an incremental never refreshes per-episode
            # play_count/viewOffset (Continue Watching would go stale until a deep scan).
            eps = list(eps) + list(section.search(libtype="episode",
                                                  filters={"lastViewedAt>>": since},
                                                  sort="lastViewedAt:desc", maxresults=500))
        except Exception:   # noqa: BLE001 - the watch delta is an assist too
            logger.debug("Plex: episode lastViewedAt delta search failed", exc_info=True)
        for ep in eps:
            gk = str(getattr(ep, "grandparentRatingKey", "") or "")
            if gk and gk not in seen:
                seen.add(gk)
                extra_keys.append(gk)
        for gk in extra_keys:
            try:
                shows.append(section.fetchItem(int(gk)))
            except Exception:   # noqa: BLE001 - a show we can't re-fetch is skipped, not fatal
                logger.debug("Plex: could not fetch show %s for episode delta", gk, exc_info=True)
        return shows
    except Exception:   # noqa: BLE001 - the episode-level delta is an assist over the show delta
        logger.debug("Plex: episode-level delta failed", exc_info=True)
        return shows


class PlexVideoSource:
    server_name = "plex"

    def __init__(self, server, movies_lib=None, tv_lib=None):
        self._server = server
        self._movies_lib = movies_lib
        self._tv_lib = tv_lib

    def _sections(self, kind: str, name=None):
        secs = [s for s in self._server.library.sections() if s.type == kind]
        if name:
            names = _title_list(name)
            secs = [s for s in secs if s.title in names]
        return secs

    def _scan_sections(self, kind: str, name):
        """Sections to SCAN for a kind. UNLIKE _sections, an empty name means
        'this kind isn't mapped' → scan NOTHING (never fall back to all sections).
        Prevents a missing selection from silently pulling every library."""
        return self._sections(kind, name) if _title_list(name) else []

    def scan_problem(self, media_type="all"):
        """why a scan of media_type would read nothing, or None (see Jellyfin's)."""
        wants = _wanted_libraries(media_type, self._movies_lib, self._tv_lib)
        if not any(_title_list(name) for _, _, name in wants):
            return _no_library_message(wants)
        for label, kind, name in wants:
            for title in _title_list(name):
                if not self._sections(kind, title):
                    return _missing_library_message(label, title, "Plex")
        return None

    @staticmethod
    def _size(section):
        """a section's item count (one small request), None when it can't say"""
        try:
            return int(getattr(section, "totalSize", None))
        except (TypeError, ValueError):
            return None
        except Exception:   # noqa: BLE001 - a count is a nicety
            logger.debug("Plex: no size for %s", getattr(section, "title", "?"), exc_info=True)
            return None

    def available_libraries(self) -> dict:
        return {
            "movies": [{"title": s.title, "count": self._size(s)} for s in self._sections("movie")],
            "tv": [{"title": s.title, "count": self._size(s)} for s in self._sections("show")],
            "home": [{"title": s.title, "count": int(getattr(s, "totalSize", 0) or 0)}
                     for s in self.home_sections()],
        }

    def home_sections(self, name=None):
        """the "other videos" / personal media libraries: a movie library
        with no agent, which plex never matches"""
        secs = [s for s in self._server.library.sections()
                if s.type == "movie" and str(getattr(s, "agent", "") or "") in PLEX_HOME_AGENTS]
        if name is not None:
            names = _title_list(name)
            secs = [s for s in secs if s.title in names]
        return secs

    def iter_home(self, title):
        """every clip in one home video library: (its folders, [item]) as
        core/video/home_videos.py reads them. raises when it can't be read,
        so nothing is marked missing for a library that didn't answer."""
        secs = self.home_sections(title)
        if not secs:
            raise LookupError("Plex has no home video library called %s" % title)
        section = secs[0]
        roots = [str(loc) for loc in (getattr(section, "locations", None) or [])]
        items = []
        for v in section.all():
            media = (getattr(v, "media", None) or [None])[0]
            part = ((getattr(media, "parts", None) or [None])[0]) if media is not None else None
            if part is None or not getattr(part, "file", None):
                continue
            dur = getattr(v, "duration", None)
            items.append({
                "source_key": str(v.ratingKey),
                "path": str(part.file),
                "stream_key": getattr(part, "key", None),
                "size_bytes": int(getattr(part, "size", 0) or 0) or None,
                "server_title": getattr(v, "title", None),
                "server_date": _iso_dt(getattr(v, "originallyAvailableAt", None)),
                "duration_s": (dur / 1000.0) if dur else None,
                "width": _to_int(getattr(media, "width", None)),
                "height": _to_int(getattr(media, "height", None)),
                "video_codec": getattr(media, "videoCodec", None),
                "audio_codec": getattr(media, "audioCodec", None),
            })
        return roots, items

    def library_folders(self) -> list:
        """every folder the picked libraries read, the way plex sees it:
        [{server, kind ('movie' | 'episode'), library}]"""
        out = []
        for kind, plex_kind, name in (("movie", "movie", self._movies_lib),
                                      ("episode", "show", self._tv_lib)):
            for s in self._scan_sections(plex_kind, name):
                for loc in getattr(s, "locations", None) or []:
                    out.append({"server": str(loc), "kind": kind, "library": s.title})
        return out

    def counts(self, incremental=False) -> dict:
        """Cheap item totals (no full fetch) for the progress bar."""
        m = sum(int(getattr(s, "totalSize", 0) or 0) for s in self._scan_sections("movie", self._movies_lib))
        sh = sum(int(getattr(s, "totalSize", 0) or 0) for s in self._scan_sections("show", self._tv_lib))
        if incremental:
            m, sh = min(m, 100), min(sh, 50)
        return {"movies": m, "shows": sh}

    def movie_item(self, server_id, title=None, tmdb_id=None):
        """The normalized payload for ONE movie. Returns None only when the
        source can positively treat the item as gone; other server failures
        raise so a hiccup never deletes local state. Plex ids can be re-keyed,
        so fall back to title/TMDB search before giving up."""
        from plexapi.exceptions import NotFound
        from core.video.owned_ids import is_owned
        try:
            # a row soulsync made has no plex key yet: straight to the search
            item = None if is_owned(server_id) else self._server.fetchItem(int(server_id))
        except NotFound:
            item = None
        if item is not None and getattr(item, "type", "") == "movie":
            return self._movie(item)
        want_tmdb = str(tmdb_id) if tmdb_id else None
        for section in self._scan_sections("movie", self._movies_lib):
            try:
                hits = section.search(title=title, maxresults=10) if title else []
            except Exception:
                logger.exception("Plex: movie rekey-check search failed for %r", title)
                raise
            for h in hits:
                if getattr(h, "type", "") != "movie":
                    continue
                ids = _parse_plex_guids(h)
                if want_tmdb and ids.get("tmdb_id"):
                    if str(ids.get("tmdb_id")) == want_tmdb:
                        return self._movie(h)
                    continue
                if title and (getattr(h, "title", "") or "").strip().lower() == title.strip().lower():
                    return self._movie(h)
        return None

    def iter_movies(self, incremental=False, since=None):
        for section in self._scan_sections("movie", self._movies_lib):
            if not incremental:
                items = section.all()
            elif since is not None:
                # Delta = everything ADDED to Plex since our last scan. NOTE: use addedAt, NOT
                # updatedAt — Plex bumps updatedAt on nearly every item during its nightly
                # metadata refresh (a 3389-show library returns ~3373 for updatedAt>>, but only
                # the 3 genuinely-new ones for addedAt>>), so an updatedAt delta is pure noise
                # AND a new item's bumped updatedAt gets consumed by the advancing baseline
                # before it's caught. addedAt is the immutable "when added" — the real signal.
                try:
                    items = section.search(filters={"addedAt>>": since}, sort="addedAt:desc")
                    # Watch-state changes bump lastViewedAt — a separate delta so an incremental
                    # still refreshes play_count/last_viewed_at on old items (watched-cleanup
                    # relies on it). Deduped by ratingKey; best-effort.
                    try:
                        seen_keys = {str(getattr(x, "ratingKey", "")) for x in items}
                        items = list(items) + [
                            w for w in section.search(filters={"lastViewedAt>>": since},
                                                      sort="lastViewedAt:desc")
                            if str(getattr(w, "ratingKey", "")) not in seen_keys]
                    except Exception:   # noqa: BLE001 - the watch delta is an assist
                        logger.debug("Plex: lastViewedAt delta failed", exc_info=True)
                except Exception:
                    logger.warning("Plex: addedAt delta filter failed; using recent window", exc_info=True)
                    items = section.search(sort="addedAt:desc", maxresults=200)
            else:
                items = section.search(sort="addedAt:desc", maxresults=100)   # first run: recent window
            for m in items:
                try:
                    d = self._movie(m)
                    # the library it lives in, as shows have: a collection is one
                    # library's, and takes no title of another (#2966)
                    d["library"] = getattr(section, "title", None) or d.get("library")
                    yield d
                except Exception:
                    logger.exception("Plex: skipping movie %s", getattr(m, "title", "?"))

    def show_tree(self, server_id, title=None, tmdb_id=None):
        """The full tree for ONE show (same shape iter_shows yields) — the
        per-show Synchronize. Returns None ONLY when Plex positively says the
        item is gone AND a title/tmdb search of the TV sections can't find it
        either — Plex re-keys items on metadata refresh/optimize, so a stale
        ratingKey alone must never read as 'show removed' (the tree returned
        from the search carries the NEW server_id; the caller heals the row).
        Any other failure raises, so a server hiccup can't delete anything."""
        from plexapi.exceptions import NotFound
        from core.video.owned_ids import is_owned
        try:
            item = None if is_owned(server_id) else self._server.fetchItem(int(server_id))
        except NotFound:
            item = None
        if item is not None and getattr(item, "type", "") == "show":
            return self._show(item)
        # Stale/re-keyed id — look the show up the durable way before giving up.
        want_tmdb = str(tmdb_id) if tmdb_id else None
        for section in self._scan_sections("show", self._tv_lib):
            try:
                hits = section.search(title=title) if title else []
            except Exception:
                logger.exception("Plex: rekey-check search failed for %r", title)
                raise
            for h in hits:
                if getattr(h, "type", "") != "show":
                    continue
                if want_tmdb and _parse_plex_guids(h).get("tmdb_id"):
                    if str(_parse_plex_guids(h).get("tmdb_id")) == want_tmdb:
                        return self._show(h)
                    continue
                if title and (getattr(h, "title", "") or "").strip().lower() == title.strip().lower():
                    return self._show(h)
        return None

    def iter_shows(self, incremental=False, since=None):
        for section in self._scan_sections("show", self._tv_lib):
            # Delta = shows ADDED since our last scan (addedAt, not updatedAt — Plex's nightly
            # refresh bumps updatedAt on ~everything, so it's noise; see iter_movies).
            if not incremental:
                items = section.all()
            elif since is not None:
                try:
                    items = section.search(filters={"addedAt>>": since}, sort="addedAt:desc")
                    # CRUCIAL: a NEW EPISODE of an existing show doesn't change the SHOW's
                    # addedAt, so the show-level delta misses freshly-added episodes. Union in
                    # the parent shows of any episode ADDED since the baseline.
                    items = _union_episode_delta_shows(section, since, items)
                except Exception:
                    logger.warning("Plex: addedAt delta filter failed (shows); using recent window", exc_info=True)
                    items = section.search(sort="addedAt:desc", maxresults=300)
            else:
                items = section.search(sort="addedAt:desc", maxresults=200)
            for sh in items:
                try:
                    d = self._show(sh)
                    d["library"] = getattr(section, "title", None) or d.get("library")
                    yield d
                except Exception:
                    logger.exception("Plex: skipping show %s", getattr(sh, "title", "?"))

    def refresh_sections(self, media_type="all") -> dict:
        """Tell Plex to rescan the selected video sections so freshly-downloaded files
        get indexed. (plexapi ``section.update()`` triggers the library scan.)
        ``media_type`` scopes it to the Movie or TV section; 'all' does both."""
        n = 0
        for kind, name in (("movie", self._movies_lib), ("show", self._tv_lib)):
            if media_type != "all" and media_type != kind:
                continue
            for s in self._scan_sections(kind, name):
                try:
                    s.update()
                    n += 1
                except Exception:
                    logger.exception("Plex: refresh failed for section %s", getattr(s, "title", "?"))
        return {"ok": n > 0, "sections": n}

    def set_poster(self, server_id, *, image_url=None, image_bytes=None, kind="movie",
                   delete_key=None) -> dict:
        """Set the poster on a Plex item (by ratingKey). Plex fetches a URL itself;
        raw bytes upload via a temp file. Returns {ok, poster_key[, error]}.

        ``delete_key`` (an overlay re-apply): if the CURRENTLY-selected poster is the one we
        uploaded last time (its ratingKey matches), delete it BEFORE uploading the new render —
        Plex keeps every uploaded poster otherwise, so overlays would pile up. We only ever
        delete a poster we know is ours; a poster the user picked by hand is left untouched.
        ``poster_key`` in the result is the newly-uploaded poster's ratingKey, to store for the
        next re-apply."""
        try:
            item = self._server.fetchItem(int(server_id))
            if delete_key:
                try:
                    cur = next((p for p in item.posters() if getattr(p, "selected", False)), None)
                    if cur is not None and str(getattr(cur, "ratingKey", "")) == str(delete_key):
                        item.deletePoster()   # deletes the current /thumb = our previous overlay
                except Exception:   # noqa: BLE001 - cleanup is best-effort; never block the upload
                    logger.debug("Plex: pre-upload poster delete skipped for %s", server_id, exc_info=True)
            if image_url:
                item.uploadPoster(url=image_url)
            elif image_bytes:
                import os as _os
                import tempfile as _tf
                fd, tmp = _tf.mkstemp(suffix=".jpg")
                try:
                    with _os.fdopen(fd, "wb") as f:
                        f.write(image_bytes)
                    item.uploadPoster(filepath=tmp)
                finally:
                    try:
                        _os.unlink(tmp)
                    except OSError:
                        pass
            else:
                return {"ok": False, "error": "No image provided"}
            # The key of the poster now selected (the one we just uploaded) — for next time.
            poster_key = None
            try:
                sel = next((p for p in item.posters() if getattr(p, "selected", False)), None)
                poster_key = str(getattr(sel, "ratingKey", "")) or None
            except Exception:   # noqa: BLE001 - key read is best-effort
                logger.debug("Plex: could not read new poster key for %s", server_id, exc_info=True)
            # the item's thumb path after the upload: plex serves the new art under
            # a new one, which soulsync's own pages have to follow (#2491)
            thumb = None
            try:
                # the item's own metadata only, not a full reload with its children
                data = self._server.query("/library/metadata/%d" % int(server_id))
                node = data[0] if data is not None and len(data) else None
                thumb = (node.attrib.get("thumb") if node is not None else None) or None
            except Exception:   # noqa: BLE001 - best-effort, the cache is forgotten either way
                logger.debug("Plex: could not read new thumb for %s", server_id, exc_info=True)
            return {"ok": True, "poster_key": poster_key, "thumb": thumb}
        except Exception as e:   # noqa: BLE001 - surface any Plex/network error
            logger.exception("Plex: set_poster failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    # ── User metadata edits (Manage sidebar) ──────────────────────────────────
    # SoulSync editable field -> Plex edit field. Every pushed field is also
    # LOCKED on Plex ('field.locked': 1) so Plex's own agents don't undo the
    # user's edit on their next refresh — the lock travels with the value.
    _EDIT_FIELDS = {
        "title": "title", "sort_title": "titleSort", "year": "year",
        "content_rating": "contentRating", "overview": "summary",
        "tagline": "tagline", "studio": "studio",
    }

    def season_order_prefs(self, server_id) -> dict:
        """how Plex orders a show's episodes and the other ways it can (#3224):
        {"now": value, "values": {value: its name}}. the values are Plex's own
        list for this show, {} when the agent it uses has none"""
        item = self._server.fetchItem(int(server_id))
        pref = next((p for p in item.preferences() if p.id == "showOrdering"), None)
        values = getattr(pref, "enumValues", None)
        return {"now": str(getattr(pref, "value", "") or ""),
                "values": {str(k or ""): str(v) for k, v in values.items()} if isinstance(values, dict) else {}}

    def set_season_order(self, server_id, value) -> None:
        """raises when Plex doesn't take it"""
        from urllib.parse import urlencode
        item = self._server.fetchItem(int(server_id))
        self._server.query("%s/prefs?%s" % (item.key, urlencode({"showOrdering": value or ""})),
                           method=self._server._session.put)
        now = self.season_order_prefs(server_id)["now"]
        if now != str(value or ""):
            raise RuntimeError("Plex kept its own episode order for this show")

    def refresh_show(self, server_id) -> None:
        """have Plex read a show's metadata again"""
        self._server.fetchItem(int(server_id)).refresh()

    def edit_item_metadata(self, server_id, changes: dict, kind: str = "movie",
                           unlock_fields=None) -> dict:
        """Push user metadata edits to a Plex item (by ratingKey), locking each
        pushed field server-side. ``unlock_fields`` releases Plex's field lock
        (used when the user releases a SoulSync lock). Fields Plex can't edit
        (e.g. a show's network) are reported back in ``skipped``."""
        try:
            item = self._server.fetchItem(int(server_id))
            edits, skipped = {}, []
            for field, value in (changes or {}).items():
                if field == "genres":
                    continue   # tags handled below
                plex_field = self._EDIT_FIELDS.get(field)
                if not plex_field:
                    skipped.append(field)
                    continue
                edits[f"{plex_field}.value"] = "" if value is None else value
                edits[f"{plex_field}.locked"] = 1
            for field in (unlock_fields or []):
                if field == "genres":
                    edits["genre.locked"] = 0
                elif field in self._EDIT_FIELDS:
                    edits[f"{self._EDIT_FIELDS[field]}.locked"] = 0
            if edits:
                item.edit(**edits)
            if "genres" in (changes or {}):
                want = [str(g) for g in (changes.get("genres") or [])]
                current = [t.tag for t in (getattr(item, "genres", None) or [])]
                stale = [g for g in current if g not in want]
                fresh = [g for g in want if g not in current]
                if stale:
                    item.removeGenre(stale, locked=True)
                if fresh:
                    item.addGenre(fresh, locked=True)
                if not stale and not fresh:
                    item.edit(**{"genre.locked": 1})   # value unchanged — still lock it
            return {"ok": True, "skipped": skipped}
        except Exception as e:   # noqa: BLE001 - surface any Plex/network error
            logger.exception("Plex: edit_item_metadata failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    def set_watched(self, server_id, watched: bool, kind: str = "movie") -> dict:
        """Mark a Plex item played/unplayed (a show marks all its episodes)."""
        try:
            item = self._server.fetchItem(int(server_id))
            if watched:
                (getattr(item, "markPlayed", None) or item.markWatched)()
            else:
                (getattr(item, "markUnplayed", None) or item.markUnwatched)()
                self._forget_resume(item)
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: set_watched failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    @staticmethod
    def _forget_resume(item) -> None:
        """unplayed starts over: a played-through title loses its resume point
        on plex, an unplayed one can keep it, and the next scan brought the
        old place back. a show or season does each episode part way in"""
        try:
            if hasattr(item, "episodes") and not hasattr(item, "removeFromContinueWatching"):
                parts = [e for e in item.episodes() if int(getattr(e, "viewOffset", 0) or 0) > 0]
            else:
                parts = [item] if int(getattr(item, "viewOffset", 0) or 0) > 0 else []
            for part in parts:
                if hasattr(part, "removeFromContinueWatching"):
                    part.removeFromContinueWatching()
        except Exception:   # noqa: BLE001 - the unplayed mark itself went through
            logger.debug("Plex: resume point not cleared for %s", getattr(item, "ratingKey", "?"), exc_info=True)

    def set_progress(self, server_id, position_ms: int, duration_ms: int | None = None, kind: str = "movie") -> dict:
        """Push a resume position (viewOffset) to Plex so Continue Watching stays in sync."""
        try:
            item = self._server.fetchItem(int(server_id))
            pos = max(0, int(position_ms))
            item.updateProgress(pos)
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.debug("Plex: set_progress failed for %s: %s", server_id, e)
            return {"ok": False, "error": str(e)}

    # Floor for a full watch-state read: lastViewedAt is set by playing (even
    # partly) and by marking played, so "viewed since 2000" is every title the
    # token's user has touched.
    _WATCH_FLOOR = datetime(2000, 1, 1)

    def iter_watch_state(self, since=None, media_type="all"):
        """The watch state of the movies and episodes THIS connection's user has
        touched, in the mapped libraries: {kind, server_id, play_count,
        last_viewed_at, view_offset_ms}. ``since`` limits it to titles viewed
        after then (an incremental read); None reads all of them. Used with a
        member's own token (core.video.member_watch, #1941). Errors raise, so
        a partial read is never taken for the whole set."""
        floor = since or self._WATCH_FLOOR
        media_type = normalize_media_type(media_type)
        if media_type in ("all", "movie"):
            for section in self._scan_sections("movie", self._movies_lib):
                for m in section.search(filters={"lastViewedAt>>": floor},
                                        sort="lastViewedAt:desc"):
                    yield self._watch_row("movie", m)
        if media_type in ("all", "show"):
            for section in self._scan_sections("show", self._tv_lib):
                for ep in section.search(libtype="episode",
                                         filters={"lastViewedAt>>": floor},
                                         sort="lastViewedAt:desc"):
                    yield self._watch_row("episode", ep)

    @staticmethod
    def _watch_row(kind, item) -> dict:
        """the same three fields _movie / _episode read, for one item."""
        offset = int(getattr(item, "viewOffset", 0) or 0)
        return {"kind": kind, "server_id": str(item.ratingKey),
                "play_count": int(getattr(item, "viewCount", 0) or 0),
                "last_viewed_at": _iso_dt(getattr(item, "lastViewedAt", None)),
                "view_offset_ms": offset}

    # ── Collections (SoulSync-managed) ────────────────────────────────────────
    def _collection_section(self, kind: str, library=None):
        """The library section collections of a kind live in — the mapped one,
        else the first section of that kind. ``library``: that one or none."""
        if library:
            return next(iter(self._sections(kind, library)), None)
        names = _title_list(self._movies_lib if kind == "movie" else self._tv_lib)
        # several TV libraries picked: collections live in the MAIN one (first)
        secs = self._sections(kind, names[0]) if names else self._sections(kind)
        return secs[0] if secs else None

    def _fetch_items(self, ids):
        items = []
        for i in ids:
            try:
                items.append(self._server.fetchItem(int(i)))
            except Exception:   # noqa: BLE001 - a stale ratingKey shouldn't fail the batch
                logger.debug("Plex: fetchItem %s failed for collection op", i)
        return items

    @staticmethod
    def _in_section(items, section_id):
        """Plex takes a title into a collection of its own library only. one film from the
        4K library in the batch and it refused all of it, the new ones too, every night."""
        mine = [i for i in items if str(getattr(i, "librarySectionID", None) or section_id) == str(section_id)]
        if len(mine) < len(items):
            logger.debug("Plex: %d titles are in another library than the collection", len(items) - len(mine))
        return mine

    def find_collection(self, kind: str, name: str, library=None):
        sec = self._collection_section(kind, library)
        if not sec:
            return None
        try:
            for c in sec.collections():
                if (getattr(c, "title", "") or "") == name:
                    return str(c.ratingKey)
        except Exception:   # noqa: BLE001
            logger.exception("Plex: find_collection failed")
        return None

    def create_collection(self, kind: str, name: str, member_ids, library=None) -> dict:
        sec = self._collection_section(kind, library)
        if not sec:
            return {"ok": False, "error": f"no {kind} library configured on Plex"}
        items = self._fetch_items(member_ids)
        if not items:
            return {"ok": False, "error": "no resolvable items for the collection"}
        items = self._in_section(items, sec.key)
        if not items:
            return {"ok": False, "error": f"none of its titles are in the {sec.title} library on Plex"}
        try:
            col = sec.createCollection(title=name, items=items)
            return {"ok": True, "server_id": str(col.ratingKey)}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: createCollection failed")
            return {"ok": False, "error": str(e)}

    def collection_member_ids(self, collection_id):
        """Member ratingKeys, or None if the collection no longer exists."""
        try:
            col = self._server.fetchItem(int(collection_id))
        except Exception:   # noqa: BLE001 - gone
            return None
        try:
            return [str(i.ratingKey) for i in col.items()]
        except Exception:   # noqa: BLE001
            logger.exception("Plex: collection items() failed for %s", collection_id)
            return None

    def collection_add(self, collection_id, ids) -> dict:
        try:
            col = self._server.fetchItem(int(collection_id))
            items = self._in_section(self._fetch_items(ids), getattr(col, "librarySectionID", None))
            if items:
                col.addItems(items)
            return {"ok": True, "added": len(items)}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: collection_add failed")
            return {"ok": False, "error": str(e)}

    def collection_remove(self, collection_id, ids) -> dict:
        try:
            col = self._server.fetchItem(int(collection_id))
            items = self._fetch_items(ids)
            if items:
                col.removeItems(items)
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: collection_remove failed")
            return {"ok": False, "error": str(e)}

    def set_collection_meta(self, collection_id, *, poster_url=None, poster_bytes=None,
                            summary=None, sort=None, pinned=None, mode=None) -> dict:
        try:
            col = self._server.fetchItem(int(collection_id))
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "error": str(e)}
        try:
            if summary:
                col.editSummary(summary)
            if sort:
                plex_sort = {"alpha": "alpha", "release": "release", "custom": "custom"}.get(sort)
                if plex_sort:
                    try:
                        col.sortUpdate(sort=plex_sort)
                    except Exception:   # noqa: BLE001 - older plexapi may lack it
                        logger.debug("Plex: sortUpdate unsupported", exc_info=True)
            if mode in ("default", "hide", "hideItems", "showItems"):
                # Library behavior — 'hideItems' is the Kometa classic: the
                # library shows one collection tile instead of every member.
                try:
                    col.modeUpdate(mode=mode)
                except Exception:   # noqa: BLE001 - older plexapi may lack it
                    logger.debug("Plex: modeUpdate unsupported", exc_info=True)
            if poster_url:
                col.uploadPoster(url=poster_url)
            elif poster_bytes:
                import os as _os
                import tempfile as _tf
                fd, tmp = _tf.mkstemp(suffix=".jpg")
                try:
                    with _os.fdopen(fd, "wb") as f:
                        f.write(poster_bytes)
                    col.uploadPoster(filepath=tmp)
                finally:
                    try:
                        _os.unlink(tmp)
                    except OSError:
                        pass
            if pinned is not None:
                try:
                    hub = col.visibility()
                    hub.promoteHome() if pinned else hub.demoteHome()
                except Exception:   # noqa: BLE001 - hub promotion varies by Plex version
                    logger.debug("Plex: hub promote/demote unsupported", exc_info=True)
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: set_collection_meta failed")
            return {"ok": False, "error": str(e)}

    def delete_collection(self, collection_id) -> dict:
        try:
            self._server.fetchItem(int(collection_id)).delete()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def collection_reorder(self, collection_id, ordered_server_ids) -> dict:
        """Arrange the collection's members in the given order (custom sort).
        plexapi moveItem: no ``after`` moves to the front, then each next item
        is placed after the previous one. Each move is a request, so one that's
        in place already isn't moved."""
        try:
            col = self._server.fetchItem(int(collection_id))
            by_key = {str(i.ratingKey): i for i in col.items()}
            # the listing is the hand-made order only while the collection shows it
            shown = self._PLEX_SORT.get(str(getattr(col, "collectionSort", None))) == "custom"
            line = list(by_key) if shown else None
            place, prev = 0, None
            for sid in dict.fromkeys(map(str, ordered_server_ids or [])):
                item = by_key.get(sid)
                if item is None:
                    continue
                if line is None or line[place] != sid:
                    col.moveItem(item, after=prev)
                    if line is not None:
                        line.remove(sid)
                        line.insert(place, sid)
                place, prev = place + 1, item
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Plex: collection_reorder failed")
            return {"ok": False, "error": str(e)}

    def list_collections(self) -> list:
        """EVERY collection across all movie/show sections (not just the mapped
        one — foreign collections, e.g. Kometa's, can live anywhere). For the
        server-cleanup view. [{server_id, name, count, media_type, section}]."""
        out = []
        for kind in ("movie", "show"):
            for sec in self._sections(kind):
                try:
                    cols = sec.collections()
                except Exception:   # noqa: BLE001 - one section failing shouldn't hide the rest
                    logger.exception("Plex: collections() failed for section %s",
                                     getattr(sec, "title", "?"))
                    continue
                for c in cols:
                    try:
                        labels = [str(l.tag) for l in (getattr(c, "labels", None) or []) if getattr(l, "tag", None)]
                    except Exception:   # noqa: BLE001 - labels are a detection nicety
                        labels = []
                    out.append({
                        "server_id": str(c.ratingKey),
                        "name": getattr(c, "title", "") or "",
                        "count": int(getattr(c, "childCount", 0) or 0),
                        "media_type": kind,
                        "section": getattr(sec, "title", None),
                        # what the server puts them in order by (#2942)
                        "sort_title": getattr(c, "titleSort", None) or None,
                        # Provenance fingerprints: Kometa labels everything it
                        # manages ('Kometa'/'PMM'); smart = filter-based, which
                        # SoulSync never creates.
                        "labels": labels,
                        "smart": bool(getattr(c, "smart", False)),
                    })
        return out

    def collection_info(self, collection_id) -> dict | None:
        """One collection as it is now, or None when it's gone. holds: what's
        in it (movie, show, season or episode)."""
        try:
            c = self._server.fetchItem(int(collection_id))
        except Exception:   # noqa: BLE001 - gone, or not an id of ours
            logger.debug("Plex: no collection %s", collection_id, exc_info=True)
            return None
        section = getattr(c, "librarySectionTitle", None)
        if not section:                  # some servers only say its number
            key = str(getattr(c, "librarySectionID", None) or "")
            section = next((s.title for s in self._server.library.sections() if str(s.key) == key), None)
        return {"server_id": str(c.ratingKey), "name": getattr(c, "title", "") or "",
                "count": int(getattr(c, "childCount", 0) or 0),
                "smart": bool(getattr(c, "smart", False)),
                "holds": getattr(c, "subtype", None) or None, "section": section}

    def library_item_ids(self, kind: str) -> dict:
        """{library name: [ids]} for every library of a kind. For the titles
        scanned before their library was kept (#2966): just the ids, in pages."""
        out: dict = {}
        for sec in self._sections(kind):
            ids: list = []
            while True:
                root = self._server.query(
                    f"/library/sections/{sec.key}/all?type={1 if kind == 'movie' else 2}"
                    f"&includeGuids=0&excludeElements={_PLEX_BULKY}&excludeFields=summary,tagline",
                    headers={"X-Plex-Container-Start": str(len(ids)),
                             "X-Plex-Container-Size": str(_PLEX_ID_PAGE)})
                page = [el.attrib["ratingKey"] for el in root if el.attrib.get("ratingKey")]
                ids += page
                if len(page) < _PLEX_ID_PAGE:
                    break
            out[sec.title] = ids
        return out

    def collection_art_index(self) -> dict:
        """{server_id: {key, composite}} for every collection, from one listing
        per section (#2791). key is the collection's thumb path, which carries
        the poster's timestamp, so a changed poster is a changed key with no
        image download. A collection with no chosen poster shows Plex's member
        composite (/composite/ in the path). Raises when Plex can't be read at
        all, so the caller keeps every cached poster."""
        out, sections, failed = {}, 0, 0
        for kind in ("movie", "show"):
            for sec in self._sections(kind):
                sections += 1
                try:
                    cols = sec.collections()
                except Exception:   # noqa: BLE001 - one section failing shouldn't hide the rest
                    failed += 1
                    logger.debug("Plex: collections() failed for %s", getattr(sec, "title", "?"),
                                 exc_info=True)
                    continue
                for c in cols:
                    thumb = getattr(c, "thumb", None) or None
                    out[str(c.ratingKey)] = {"key": str(thumb) if thumb else None,
                                             "composite": bool(thumb and "/composite/" in str(thumb))}
        if sections and failed == sections:
            raise RuntimeError("Plex didn't list its collections")
        return out

    def fetch_collection_art(self, collection_id, key):
        """The image at a collection's thumb key (read only, never a write)."""
        if not key:
            return None
        # the token rides in a header, never the url: a failed request's
        # message carries the url, and that message is stored and shown
        r = self._server._session.get(self._server.url(str(key)),
                                      headers=self._server._headers(),
                                      timeout=(PLEX_CONNECT_TIMEOUT, 30))
        return r.content if r.status_code == 200 and r.content else None

    _PLEX_SORT = {"0": "release", "1": "alpha", "2": "custom"}

    def collection_meta(self, collection_id) -> dict:
        """The collection's sort and summary as Plex has them now (read only),
        so an adopted collection starts from the server's values."""
        col = self._server.fetchItem(int(collection_id))
        sort = getattr(col, "collectionSort", None)
        return {"sort_order": self._PLEX_SORT.get(str(sort)) if sort is not None else None,
                "summary": getattr(col, "summary", None) or None}

    def is_scanning(self, media_type="all") -> bool:
        """True if any SELECTED video section (scoped by media_type) is currently
        being scanned by Plex. Checks the per-section refreshing flag, then the
        server activity feed (real-time) — mirrors the music PlexClient check."""
        # PlexAPI caches library sections on the connected server object.
        # Reusing the connection must not reuse yesterday's refreshing flag.
        reload_library = getattr(self._server.library, 'reload', None)
        if callable(reload_library):
            reload_library()
        sections = []
        for kind, name in (("movie", self._movies_lib), ("show", self._tv_lib)):
            if media_type != "all" and media_type != kind:
                continue
            sections.extend(self._scan_sections(kind, name))
        for s in sections:
            if getattr(s, "refreshing", False):
                return True
        titles = {(getattr(s, "title", "") or "").lower() for s in sections}
        for act in self._server.activities():
            if getattr(act, "type", "") in ("library.scan", "library.refresh"):
                at = (getattr(act, "title", "") or "").lower()
                if any(t and t in at for t in titles):
                    return True
        return False

    def has_item(self, media_type, item) -> bool:
        """True if Plex ALREADY has this specific grab indexed (so the post-download
        scan can skip the crawl). Conservative — only True when we can positively match
        the exact movie (title + year) or episode (show + SxE)."""
        title = (item or {}).get("title")
        if not title:
            return False
        if media_type == "movie":
            year = (item or {}).get("year")
            for sec in self._scan_sections("movie", self._movies_lib):
                try:
                    hits = sec.search(title=title, maxresults=5)
                except Exception:
                    hits = []
                for h in hits:
                    hy = getattr(h, "year", None)
                    if year and hy and abs(int(hy) - int(year)) > 1:
                        continue
                    return True
            return False
        if media_type == "show":
            sn, en = (item or {}).get("season_number"), (item or {}).get("episode_number")
            for sec in self._scan_sections("show", self._tv_lib):
                try:
                    hits = sec.search(title=title, maxresults=5)
                except Exception:
                    hits = []
                for show in hits:
                    if sn is None or en is None:
                        return True            # show present, no episode to pin
                    try:
                        if show.episode(season=int(sn), episode=int(en)):
                            return True
                    except Exception:
                        continue
            return False
        return False

    @staticmethod
    def _part_files(obj):
        """EVERY version of an item (Plex ``media`` = one entry per copy/edition;
        ``parts`` = the pieces of one copy). Best-first isn't guaranteed here —
        the DB read orders by size. [] when the item has no playable media."""
        out = []
        runtime = int(obj.duration / 1000) if getattr(obj, "duration", None) else None
        for media in (getattr(obj, "media", None) or []):
            try:
                parts = media.parts or []
                if not parts:
                    continue
                entry = {
                    "relative_path": parts[0].file,
                    "size_bytes": sum(int(getattr(p, "size", 0) or 0) for p in parts) or None,
                    "resolution": getattr(media, "videoResolution", None),
                    "aspect": getattr(media, "aspectRatio", None),
                    "video_codec": getattr(media, "videoCodec", None),
                    "audio_codec": getattr(media, "audioCodec", None),
                    # format badges: channel count is real container data; HDR/
                    # Atmos come from the release name (stream data would be N+1)
                    "audio_channels": int(getattr(media, "audioChannels", 0) or 0) or None,
                    "runtime_seconds": runtime,
                }
                entry.update(_format_from_name(parts[0].file))
                # read the loaded attrs, not getattr: plexapi reloads a partial item
                # for any None attr, so every movie with no edition cost a request
                edition = _file_edition(parts[0].file, getattr(obj, "title", ""),
                                        (getattr(obj, "__dict__", None) or {}).get("editionTitle"))
                if edition:
                    entry["edition"] = edition
                out.append(entry)
            except Exception:   # noqa: BLE001 - one unreadable version never hides the rest
                continue
        return out

    @classmethod
    def _part_file(cls, obj):
        files = cls._part_files(obj)
        return files[0] if files else None

    @staticmethod
    def _tags(seq) -> list:
        """Tag names from a Plex tag list (genres/etc.)."""
        out = []
        for t in (seq or []):
            tag = getattr(t, "tag", None)
            if tag:
                out.append(tag)
        return out

    @staticmethod
    def _date(val):
        try:
            return val.date().isoformat() if val else None
        except Exception:
            return None

    def _movie(self, m) -> dict:
        dur = getattr(m, "duration", None)
        d = {
            "server_id": str(m.ratingKey),
            "title": m.title,
            "year": getattr(m, "year", None),
            "overview": getattr(m, "summary", None),
            "poster_url": getattr(m, "thumb", None),
            "content_rating": getattr(m, "contentRating", None),
            "studio": getattr(m, "studio", None),
            "tagline": getattr(m, "tagline", None),
            "rating": getattr(m, "audienceRating", None),
            "rating_critic": getattr(m, "rating", None),
            "play_count": int(getattr(m, "viewCount", 0) or 0),
            "last_viewed_at": _iso_dt(getattr(m, "lastViewedAt", None)),
            "view_offset_ms": int(getattr(m, "viewOffset", 0) or 0),   # resume position
            # when it went into Plex (immutable), not when SoulSync first saw it
            "server_added_at": _iso_dt(getattr(m, "addedAt", None)),
            "genres": self._tags(getattr(m, "genres", None)),
            "runtime_minutes": int(dur / 60000) if dur else None,
            "files": self._part_files(m),
            # only as loaded: getattr would reload a partial item for it
            "library": (getattr(m, "__dict__", None) or {}).get("librarySectionTitle") or None,
        }
        d["file"] = (d["files"] or [None])[0]
        d.update(_parse_plex_guids(m))
        return d

    def _episode(self, ep, snum, enum) -> dict:
        dur = getattr(ep, "duration", None)
        aired = getattr(ep, "originallyAvailableAt", None)
        return {
            "server_id": str(ep.ratingKey),
            "season_number": snum,
            "episode_number": enum,
            "title": ep.title,
            "overview": getattr(ep, "summary", None),
            "air_date": aired.date().isoformat() if aired else None,
            "runtime_minutes": int(dur / 60000) if dur else None,
            "still_url": getattr(ep, "thumb", None),
            "rating": getattr(ep, "audienceRating", None),
            "tvdb_id": _parse_plex_guids(ep).get("tvdb_id"),
            "added_at": _iso_dt(getattr(ep, "addedAt", None)),   # ranks the show in Recently Added
            # Continue Watching: per-episode watch state + resume position
            "play_count": int(getattr(ep, "viewCount", 0) or 0),
            "last_viewed_at": _iso_dt(getattr(ep, "lastViewedAt", None)),
            "view_offset_ms": int(getattr(ep, "viewOffset", 0) or 0),
            "files": self._part_files(ep),
            "file": self._part_file(ep),
        }

    def _show(self, sh) -> dict:
        # One episodes() call for the whole show (grouped by season) instead of a
        # request per season — far fewer round-trips, much less timeout-prone.
        seasons_map = {}
        try:
            for ep in sh.episodes():
                enum = getattr(ep, "index", None)
                if enum is None:
                    # No episode number (unmatched/special) — can't key it; skip.
                    continue
                snum = ep.parentIndex if getattr(ep, "parentIndex", None) is not None else 0
                seasons_map.setdefault(snum, []).append(self._episode(ep, snum, enum))
        except Exception:
            logger.exception("Plex: failed reading episodes for %s", getattr(sh, "title", "?"))
        # Season metadata (poster/title/overview) — one extra call per show gives
        # real per-season art for the detail page.
        season_meta = {}
        try:
            for se in sh.seasons():
                sidx = getattr(se, "index", None)
                if sidx is None:
                    continue
                season_meta[sidx] = {
                    "server_id": str(getattr(se, "ratingKey", "")) or None,
                    "title": getattr(se, "title", None),
                    "overview": getattr(se, "summary", None),
                    "poster_url": getattr(se, "thumb", None),
                }
        except Exception:
            logger.exception("Plex: failed reading seasons for %s", getattr(sh, "title", "?"))
        seasons = []
        for n, eps in sorted(seasons_map.items()):
            meta = season_meta.get(n, {})
            seasons.append({"server_id": meta.get("server_id"), "season_number": n,
                            "title": meta.get("title"), "overview": meta.get("overview"),
                            "poster_url": meta.get("poster_url"), "episodes": eps})
        d = {
            "server_id": str(sh.ratingKey),
            "title": sh.title,
            "year": getattr(sh, "year", None),
            "overview": getattr(sh, "summary", None),
            "poster_url": getattr(sh, "thumb", None),
            "status": None,
            "network": getattr(sh, "network", None),
            "content_rating": getattr(sh, "contentRating", None),
            "tagline": getattr(sh, "tagline", None),
            "rating": getattr(sh, "audienceRating", None),
            "first_air_date": self._date(getattr(sh, "originallyAvailableAt", None)),
            "last_air_date": None,
            "watched_episodes": int(getattr(sh, "viewedLeafCount", 0) or 0),
            "genres": self._tags(getattr(sh, "genres", None)),
            "seasons": seasons,
            # the library (section) it lives in -- anime-marked libraries make
            # their shows anime
            "library": getattr(sh, "librarySectionTitle", None) or None,
        }
        d.update(_parse_plex_guids(sh))
        return d


# ── Jellyfin ────────────────────────────────────────────────────────────────
_JF_MOVIE_FIELDS = ("Overview,Path,MediaSources,ProductionYear,OfficialRating,RunTimeTicks,Studios,"
                    "ProviderIds,Genres,Taglines,CommunityRating,CriticRating,DateCreated,UserData")
_JF_EP_FIELDS = ("Overview,Path,MediaSources,PremiereDate,RunTimeTicks,IndexNumber,ParentIndexNumber,"
                 "ProviderIds,CommunityRating,DateCreated,UserData")
_JF_SHOW_FIELDS = ("Overview,ProductionYear,OfficialRating,ProviderIds,Genres,Taglines,CommunityRating,"
                   "PremiereDate,EndDate,UserData,RecursiveItemCount")


def _jf_saved_since(view_id, since) -> dict:
    """the filter for what was saved after ``since``. jellyfin up to 10.10
    compares MinDateLastSaved with a value it never fills in: 10.8 answers
    nothing, 10.9 and 10.10 answer HTTP 500, so a show edited on the server was
    only seen by a deep scan. MinDateLastSavedForUser is the same date there.
    emby, which counts its items, knows the first one."""
    name = "MinDateLastSaved" if str(view_id).isdigit() else "MinDateLastSavedForUser"
    return {name: since.isoformat()}


def _union_jf_episode_delta_series(req, uid, view_id, since, series_items, show_fields):
    """Jellyfin twin of ``_union_episode_delta_shows``: union into ``series_items`` the parent
    series of any EPISODE saved since ``since``. Jellyfin doesn't bump a Series' DateLastSaved
    when it gains an episode, so the series-level MinDateLastSaved delta misses freshly-added
    episodes; an episode-level query catches both new adds and re-matches (both bump the
    episode's DateLastSaved). ``req(path, params)->dict|None``. Best-effort — any hiccup returns
    ``series_items`` unchanged so the series-level delta still stands."""
    try:
        series_items = list(series_items)
        seen = {str(s.get("Id")) for s in series_items if s.get("Id")}
        ep_resp = req(f"/Users/{uid}/Items", {
            "ParentId": view_id, "IncludeItemTypes": "Episode", "Recursive": "true",
            **_jf_saved_since(view_id, since), "Fields": "SeriesId", "Limit": "1000"}) or {}
        ep_items = list(ep_resp.get("Items", []))
        try:
            # WATCH delta: playback updates an episode's USER DATA, not its DateLastSaved,
            # so the metadata delta alone never refreshes play state (Continue Watching
            # would go stale until a deep scan). MinDateLastSavedForUser is the user-data
            # twin of MinDateLastSaved.
            watch_resp = req(f"/Users/{uid}/Items", {
                "ParentId": view_id, "IncludeItemTypes": "Episode", "Recursive": "true",
                "MinDateLastSavedForUser": since.isoformat(),
                "Fields": "SeriesId", "Limit": "500"}) or {}
            ep_items += watch_resp.get("Items", [])
        except Exception:   # noqa: BLE001 - the watch delta is an assist too
            logger.debug("Jellyfin: episode user-data delta failed", exc_info=True)
        new_ids = []
        for ep in ep_items:
            sid = str(ep.get("SeriesId") or "")
            if sid and sid not in seen:
                seen.add(sid)
                new_ids.append(sid)
        if new_ids:
            got = req(f"/Users/{uid}/Items", {
                "Ids": ",".join(new_ids), "IncludeItemTypes": "Series",
                "Recursive": "true", "Fields": show_fields}) or {}
            series_items += got.get("Items", [])
        return series_items
    except Exception:   # noqa: BLE001 - the episode-level delta is an assist over the series delta
        logger.debug("Jellyfin: episode-level delta failed", exc_info=True)
        return series_items


def _stream_langs(streams, kind: str, *, embedded_only: bool = False) -> list:
    """a jellyfin item's languages for one stream type, in track order, each
    once. its external .srt files come through as streams too: left out of
    the embedded subtitle list."""
    from core.video.subtitles.languages import to_code
    out: list = []
    for s in streams or []:
        if not isinstance(s, dict) or s.get("Type") != kind:
            continue
        if embedded_only and s.get("IsExternal"):
            continue
        code = to_code(s.get("Language"))
        if code and code not in out:
            out.append(code)
    return out


def _jf_resolution(vid) -> Any:
    """a jellyfin video stream's resolution, bucketed by its width AND height.
    the height alone misreads every cropped film: a 1920x1038 bluray came out
    '1038p', which no resolution rank knows, so the file read as Unknown and
    got flagged for an upgrade (#2025). height only when there is no width."""
    from core.video.mediainfo import resolution_from_dimensions
    w, h = vid.get("Width"), vid.get("Height")
    if w and h:
        return resolution_from_dimensions(w, h)
    return (str(h) + "p") if h else None


class JellyfinVideoSource:
    server_name = "jellyfin"

    def __init__(self, client, movies_lib=None, tv_lib=None):
        self._c = client
        self.uid = client.user_id
        self._movies_lib = movies_lib
        self._tv_lib = tv_lib

    def _req(self, path, params=None):
        return self._c._make_request(path, params=params)

    def _views(self, collection_type: str, name=None):
        resp = self._req(f"/Users/{self.uid}/Views") or {}
        # a library made as "mixed movies and shows" has no collection type
        # (or 'mixed'), so it never showed up to pick and an anime library set
        # up that way was never scanned. it can hold either, so it counts as
        # both; the scans ask for Series / Movie items inside it anyway
        views = [v for v in resp.get("Items", [])
                 if (v.get("CollectionType") or "mixed").lower() in (collection_type, "mixed")]
        if name:
            names = _title_list(name)
            views = [v for v in views if v.get("Name") in names]
        return views

    def _scan_views(self, collection_type: str, name):
        """Views to SCAN. An empty name means this kind isn't mapped → scan NOTHING
        (never fall back to all views), so a missing selection can't pull every
        library. (available_libraries still lists all via _views.)"""
        return self._views(collection_type, name) if _title_list(name) else []

    def scan_problem(self, media_type="all"):
        """why a scan of media_type would read nothing, or None. an unpicked or
        vanished library used to finish green with 0 items."""
        wants = _wanted_libraries(media_type, self._movies_lib, self._tv_lib)
        if not any(_title_list(name) for _, _, name in wants):
            return _no_library_message(wants)
        if self._req(f"/Users/{self.uid}/Views") is None:
            return "Couldn't list Jellyfin libraries (%s)" % (
                getattr(self._c, "last_error", None) or "no response")
        for label, kind, name in wants:
            for title in _title_list(name):
                if not self._views("movies" if kind == "movie" else "tvshows", title):
                    return _missing_library_message(label, title, "Jellyfin")
        return None

    def available_libraries(self) -> dict:
        return {
            "movies": [{"title": v.get("Name"), "count": v.get("ChildCount")} for v in self._views("movies")],
            "tv": [{"title": v.get("Name"), "count": v.get("ChildCount")} for v in self._views("tvshows")],
            "home": [{"title": v.get("Name"), "count": v.get("ChildCount")} for v in self.home_views()],
        }

    def home_views(self, name=None):
        """the libraries made as "home videos and photos" """
        resp = self._req(f"/Users/{self.uid}/Views") or {}
        views = [v for v in resp.get("Items", [])
                 if (v.get("CollectionType") or "").lower() == "homevideos"]
        if name is not None:
            names = _title_list(name)
            views = [v for v in views if v.get("Name") in names]
        return views

    def iter_home(self, title):
        """every clip in one home video library: (its folders, [item]).
        raises when it can't be read (see PlexVideoSource.iter_home)."""
        views = self.home_views(title)
        if not views:
            raise LookupError("Jellyfin has no home video library called %s" % title)
        view = views[0]
        roots = []
        for v in self._req("/Library/VirtualFolders") or []:
            if isinstance(v, dict) and v.get("Name") == view.get("Name"):
                roots = [str(x) for x in v.get("Locations") or []]
        items = []
        params = {"ParentId": view.get("Id"), "Recursive": "true", "IncludeItemTypes": "Video,Movie",
                  "Fields": "Path,MediaSources,PremiereDate,DateCreated"}
        for it in self._paged(f"/Users/{self.uid}/Items", params):
            f = self._file(it)
            if not f or not f.get("relative_path"):
                continue
            src = (it.get("MediaSources") or [{}])[0]
            vid = next((x for x in src.get("MediaStreams") or [] if x.get("Type") == "Video"), {})
            ticks = it.get("RunTimeTicks")
            items.append({
                "source_key": str(it.get("Id")),
                "path": f["relative_path"],
                "stream_key": None,
                "size_bytes": f.get("size_bytes"),
                "server_title": it.get("Name"),
                "server_date": _iso_dt(it.get("PremiereDate")),
                "duration_s": (ticks / 10_000_000) if ticks else None,
                "width": _to_int(vid.get("Width")),
                "height": _to_int(vid.get("Height")),
                "video_codec": f.get("video_codec"),
                "audio_codec": f.get("audio_codec"),
            })
        return roots, items

    def library_folders(self) -> list:
        """every folder the picked libraries read, the way jellyfin sees it
        (/Library/VirtualFolders): [{server, kind, library}]"""
        movies, tv = set(_title_list(self._movies_lib)), set(_title_list(self._tv_lib))
        out = []
        for v in self._req("/Library/VirtualFolders") or []:
            if not isinstance(v, dict):
                continue
            name = v.get("Name")
            kind = "movie" if name in movies else "episode" if name in tv else None
            if not kind:
                continue
            for loc in v.get("Locations") or []:
                out.append({"server": str(loc), "kind": kind, "library": name})
        return out

    def refresh_sections(self, media_type="all") -> dict:
        """Ask Jellyfin to rescan the selected video libraries (POST /Items/{id}/Refresh)
        so freshly-downloaded files get indexed. _make_request is GET-only, so POST direct.
        ``media_type`` scopes it to the Movie or TV view; 'all' does both."""
        import requests
        base = (self._c.base_url or "").rstrip("/")
        if not base:
            return {"ok": False, "sections": 0}
        headers = self._jf()[1]
        views = []
        if media_type in ("all", "movie"):
            views += list(self._scan_views("movies", self._movies_lib))
        if media_type in ("all", "show"):
            views += list(self._scan_views("tvshows", self._tv_lib))
        n = 0
        for v in views:
            vid = v.get("Id")
            if not vid:
                continue
            try:
                requests.post(base + "/Items/" + str(vid) + "/Refresh", headers=headers,
                              params={"Recursive": "true", "MetadataRefreshMode": "Default",
                                      "ImageRefreshMode": "Default"}, timeout=15)
                n += 1
            except Exception:
                logger.exception("Jellyfin: refresh failed for view %s", vid)
        return {"ok": n > 0, "sections": n}

    def set_poster(self, server_id, *, image_url=None, image_bytes=None, kind="movie",
                   delete_key=None) -> dict:
        """Upload a Primary image to a Jellyfin item — the raw image, base64-encoded in
        the body with the image content-type (Jellyfin's image-upload contract). Fetches
        the URL's bytes when only a URL is given. Returns {ok[, error]}.

        ``delete_key`` is accepted for a uniform signature but ignored: Jellyfin's Primary
        image is a single slot that this upload REPLACES, so it never accumulates like Plex."""
        import base64 as _b64
        import requests as _rq
        try:
            if image_bytes is None and image_url:
                image_bytes = _rq.get(image_url, timeout=20).content
            if not image_bytes:
                return {"ok": False, "error": "No image provided"}
            base = (self._c.base_url or "").rstrip("/")
            if not base:
                return {"ok": False, "error": "Jellyfin not configured"}
            headers = {**self._jf()[1], "Content-Type": "image/jpeg"}
            r = _rq.post(base + "/Items/" + str(server_id) + "/Images/Primary",
                         data=_b64.b64encode(image_bytes), headers=headers, timeout=30)
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001 - surface any Jellyfin/network error
            logger.exception("Jellyfin: set_poster failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    # ── User metadata edits (Manage sidebar) ──────────────────────────────────
    # Jellyfin's edit contract is the full item-DTO round-trip (GET → mutate →
    # POST whole, same as set_collection_meta). Jellyfin natively supports
    # LockedFields — each pushed field that has a lock name is added there so
    # Jellyfin's own metadata refreshes don't undo the user's edit.
    _JF_LOCK_NAMES = {"title": "Name", "overview": "Overview", "genres": "Genres",
                      "content_rating": "OfficialRating", "studio": "Studios",
                      "network": "Studios"}

    def season_order_prefs(self, server_id) -> dict:
        """how Jellyfin orders a show's episodes, and who it asks for them
        (#3224): {"now": DisplayOrder, "asks": "tmdb" | "tvdb" | ""}. "" when
        neither is switched on for the show's library"""
        item = self._req(f"/Users/{self.uid}/Items/{server_id}", {"Fields": "Path"})
        if not item or not item.get("Id"):
            raise RuntimeError("Jellyfin doesn't answer for this show")
        path = str(item.get("Path") or "").replace("\\", "/").rstrip("/") + "/"
        folders = self._req("/Library/VirtualFolders") or []
        mine = [f for f in folders if any(
            path.startswith(str(p).replace("\\", "/").rstrip("/") + "/") for p in f.get("Locations") or [])]
        asks = ""
        for lib in mine[:1]:
            for kind in (lib.get("LibraryOptions") or {}).get("TypeOptions") or []:
                if kind.get("Type") != "Episode":
                    continue
                on = set(kind.get("MetadataFetchers") or [])
                order = [n for n in kind.get("MetadataFetcherOrder") or [] if n in on]
                names = order + [n for n in kind.get("MetadataFetchers") or [] if n not in order]
                asks = next((w for n in names for w, has in (("tmdb", "TheMovieDb"), ("tvdb", "TheTVDB"))
                             if n == has), "")
        return {"now": str(item.get("DisplayOrder") or ""), "asks": asks}

    def set_season_order(self, server_id, value) -> None:
        """raises when Jellyfin doesn't take it"""
        import requests
        base, headers = self._jf()
        item = self._req(f"/Users/{self.uid}/Items/{server_id}")
        if not item or not item.get("Id"):
            raise RuntimeError("Jellyfin doesn't answer for this show")
        item["DisplayOrder"] = str(value or "")
        requests.post(base + f"/Items/{server_id}", json=item, timeout=20,
                      headers=dict(headers, **{"Content-Type": "application/json"})).raise_for_status()
        now = (self._req(f"/Users/{self.uid}/Items/{server_id}") or {}).get("DisplayOrder")
        if str(now or "") != str(value or ""):
            raise RuntimeError("Jellyfin kept its own episode order for this show")

    def refresh_show(self, server_id) -> None:
        """have Jellyfin read a show's files and metadata again. what it has
        already stays, the episodes under new numbers are looked up"""
        import requests
        base, headers = self._jf()
        requests.post(base + f"/Items/{server_id}/Refresh", headers=headers, timeout=20,
                      params={"Recursive": "true", "MetadataRefreshMode": "FullRefresh",
                              "ImageRefreshMode": "Default"}).raise_for_status()

    def _episode_marks(self, server_id, user) -> dict:
        got = self._req(f"/Shows/{server_id}/Episodes", {"UserId": user, "IsMissing": "false"})
        if got is None:
            raise RuntimeError("Jellyfin doesn't answer for this show")
        out = {}
        for ep in got.get("Items") or []:
            if ep.get("IndexNumber") is None:
                continue
            data = ep.get("UserData") or {}
            out[(ep.get("ParentIndexNumber") or 0, ep["IndexNumber"])] = {
                "id": str(ep["Id"]), "played": bool(data.get("Played")),
                "at": int(data.get("PlaybackPositionTicks") or 0), "last": data.get("LastPlayedDate")}
        return out

    def watch_marks(self, server_id) -> dict:
        """every person's watched marks and places in a show: {user id:
        {(season, episode): {played, at, last}}}. Jellyfin keeps them by the
        episode's number, so another numbering would hand them to other
        episodes (#3224)"""
        users = [str(u["Id"]) for u in self._req("/Users") or [] if u.get("Id")]
        return {u: {k: {f: m[f] for f in ("played", "at", "last")}
                    for k, m in self._episode_marks(server_id, u).items() if m["played"] or m["at"]}
                for u in users or [str(self.uid)]}

    def put_watch_marks(self, server_id, marks: dict) -> int:
        """make a show's marks these ones, for everybody in them. returns how
        many had to change"""
        import requests
        base, headers = self._jf()
        changed = 0
        for user, want in (marks or {}).items():
            for key, now in self._episode_marks(server_id, user).items():
                to = want.get(key) or {"played": False, "at": 0, "last": None}
                if bool(to["played"]) == now["played"] and int(to["at"]) == now["at"]:
                    continue
                url = base + f"/Users/{user}/PlayedItems/{now['id']}"
                if to["played"] != now["played"]:
                    if to["played"]:
                        when = re.sub(r"[^0-9]", "", str(to.get("last") or ""))[:14]
                        requests.post(url, headers=headers, timeout=20,
                                      params={"datePlayed": when} if len(when) == 14 else None).raise_for_status()
                    else:
                        requests.delete(url, headers=headers, timeout=20).raise_for_status()
                if int(to["at"]) or now["at"]:
                    requests.post(base + f"/UserItems/{now['id']}/UserData", headers=headers, timeout=20,
                                  params={"userId": user},
                                  json={"PlaybackPositionTicks": int(to["at"])}).raise_for_status()
                changed += 1
        return changed

    def edit_item_metadata(self, server_id, changes: dict, kind: str = "movie",
                           unlock_fields=None) -> dict:
        import requests
        base, headers = self._jf()
        if not base:
            return {"ok": False, "error": "Jellyfin not configured"}
        try:
            item = self._req(f"/Users/{self.uid}/Items/{server_id}")
            if not item or not item.get("Id"):
                return {"ok": False, "error": "Item not found"}
            skipped = []
            for field, value in (changes or {}).items():
                if field == "title":
                    item["Name"] = value
                elif field == "sort_title":
                    item["SortName"] = value
                    item["ForcedSortName"] = value
                elif field == "year":
                    item["ProductionYear"] = value
                elif field == "content_rating":
                    item["OfficialRating"] = value
                elif field == "overview":
                    item["Overview"] = value
                elif field == "tagline":
                    item["Taglines"] = [value] if value else []
                elif field in ("studio", "network"):
                    item["Studios"] = [{"Name": value}] if value else []
                elif field == "genres":
                    item["Genres"] = [str(g) for g in (value or [])]
                else:
                    skipped.append(field)
            locks = set(item.get("LockedFields") or [])
            locks |= {self._JF_LOCK_NAMES[f] for f in (changes or {}) if f in self._JF_LOCK_NAMES}
            locks -= {self._JF_LOCK_NAMES[f] for f in (unlock_fields or []) if f in self._JF_LOCK_NAMES}
            item["LockedFields"] = sorted(locks)
            headers = dict(headers, **{"Content-Type": "application/json"})
            requests.post(base + f"/Items/{server_id}", json=item,
                          headers=headers, timeout=20).raise_for_status()
            return {"ok": True, "skipped": skipped}
        except Exception as e:   # noqa: BLE001 - surface any Jellyfin/network error
            logger.exception("Jellyfin: edit_item_metadata failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    def set_watched(self, server_id, watched: bool, kind: str = "movie") -> dict:
        """Mark a Jellyfin item played/unplayed via the PlayedItems endpoint
        (a series marks all its episodes)."""
        import requests
        base, headers = self._jf()
        if not base:
            return {"ok": False, "error": "Jellyfin not configured"}
        try:
            url = base + f"/Users/{self.uid}/PlayedItems/{server_id}"
            r = (requests.post if watched else requests.delete)(url, headers=headers, timeout=20)
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Jellyfin: set_watched failed for %s", server_id)
            return {"ok": False, "error": str(e)}

    def set_progress(self, server_id, position_ms: int, duration_ms: int | None = None, kind: str = "movie") -> dict:
        """Push a resume position to Jellyfin so Continue Watching stays in sync."""
        import requests
        base, headers = self._jf()
        if not base:
            return {"ok": False, "error": "Jellyfin not configured"}
        try:
            ticks = max(0, int(position_ms)) * 10_000
            # not /Sessions/Playing/Stopped: an api key's session is nobody's,
            # so nobody's place moved. from 10.9 on
            r = requests.post(
                base + f"/UserItems/{server_id}/UserData",
                headers=headers, params={"userId": self.uid},
                json={"PlaybackPositionTicks": ticks},
                timeout=15,
            )
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.debug("Jellyfin: set_progress failed for %s: %s", server_id, e)
            return {"ok": False, "error": str(e)}

    # ── Collections (BoxSets; SoulSync-managed) ───────────────────────────────
    def _jf(self):
        """base url + the auth header pair for direct requests calls. every
        hand-rolled header dict in here goes through this so none of them can
        fall back to x-emby-token alone (401 on jellyfin 12, #1250)."""
        from core.jellyfin_client import jellyfin_auth_headers
        base = (self._c.base_url or "").rstrip("/")
        return base, jellyfin_auth_headers(self._c.api_key)

    def find_collection(self, kind: str, name: str, library=None):
        # a box set isn't one library's here, so ``library`` says nothing
        resp = self._req(f"/Users/{self.uid}/Items", params={
            "IncludeItemTypes": "BoxSet", "Recursive": "true", "SearchTerm": name}) or {}
        for it in resp.get("Items", []):
            if it.get("Name") == name and it.get("Id"):
                return str(it.get("Id"))
        return None

    def create_collection(self, kind: str, name: str, member_ids, library=None) -> dict:
        import requests
        base, headers = self._jf()
        if not base:
            return {"ok": False, "error": "Jellyfin not configured"}
        try:
            r = requests.post(base + "/Collections", headers=headers,
                              params={"Name": name, "Ids": ",".join(str(i) for i in member_ids)},
                              timeout=30)
            r.raise_for_status()
            data = r.json() if r.content else {}
            cid = data.get("Id")
            if not cid:
                return {"ok": False, "error": "Jellyfin returned no collection id"}
            return {"ok": True, "server_id": str(cid)}
        except Exception as e:   # noqa: BLE001
            logger.exception("Jellyfin: create_collection failed")
            return {"ok": False, "error": str(e)}

    def collection_member_ids(self, collection_id):
        """Member ids, or None if the BoxSet no longer exists."""
        item = self._req(f"/Users/{self.uid}/Items/{collection_id}")
        if not item or not item.get("Id"):
            return None   # gone (GET-only _make_request returns None on 404)
        resp = self._req(f"/Users/{self.uid}/Items",
                         params={"ParentId": str(collection_id), "Recursive": "false"}) or {}
        return [str(it.get("Id")) for it in resp.get("Items", []) if it.get("Id")]

    def collection_add(self, collection_id, ids) -> dict:
        import requests
        base, headers = self._jf()
        try:
            r = requests.post(base + f"/Collections/{collection_id}/Items", headers=headers,
                              params={"Ids": ",".join(str(i) for i in ids)}, timeout=30)
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Jellyfin: collection_add failed")
            return {"ok": False, "error": str(e)}

    def collection_remove(self, collection_id, ids) -> dict:
        import requests
        base, headers = self._jf()
        try:
            r = requests.delete(base + f"/Collections/{collection_id}/Items", headers=headers,
                                params={"Ids": ",".join(str(i) for i in ids)}, timeout=30)
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            logger.exception("Jellyfin: collection_remove failed")
            return {"ok": False, "error": str(e)}

    def set_collection_meta(self, collection_id, *, poster_url=None, poster_bytes=None,
                            summary=None, sort=None, pinned=None, mode=None) -> dict:
        # Poster via the Primary-image endpoint; summary + display order via a
        # full item-DTO update (Jellyfin's edit contract: GET the DTO, mutate,
        # POST it back whole). Pin + 'mode' are Plex concepts — no equivalent.
        if poster_url or poster_bytes:
            r = self.set_poster(collection_id, image_url=poster_url,
                                image_bytes=poster_bytes, kind="collection")
            if not r.get("ok"):
                return r
        if summary or sort:
            import requests
            base, headers = self._jf()
            try:
                item = self._req(f"/Users/{self.uid}/Items/{collection_id}")
                if item and item.get("Id"):
                    if summary:
                        item["Overview"] = summary
                    disp = {"release": "PremiereDate", "alpha": "SortName"}.get(sort)
                    if disp:
                        item["DisplayOrder"] = disp
                    headers = dict(headers, **{"Content-Type": "application/json"})
                    requests.post(base + f"/Items/{collection_id}", json=item,
                                  headers=headers, timeout=20).raise_for_status()
            except Exception:   # noqa: BLE001 - meta is best-effort, never fail the sync
                logger.debug("Jellyfin: collection meta update failed (%s)",
                             collection_id, exc_info=True)
        return {"ok": True}

    def delete_collection(self, collection_id) -> dict:
        import requests
        base, headers = self._jf()
        try:
            r = requests.delete(base + f"/Items/{collection_id}", headers=headers, timeout=20)
            r.raise_for_status()
            return {"ok": True}
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def list_collections(self) -> list:
        """Every BoxSet on the server, for the server-cleanup view. Jellyfin
        BoxSets aren't per-library, so media_type is unknown (None).
        [{server_id, name, count, media_type, section}]."""
        resp = self._req(f"/Users/{self.uid}/Items", params={
            "IncludeItemTypes": "BoxSet", "Recursive": "true",
            "Fields": "ChildCount,SortName"}) or {}
        out = []
        for it in resp.get("Items", []):
            if not it.get("Id"):
                continue
            out.append({
                "server_id": str(it.get("Id")),
                "name": it.get("Name") or "",
                "count": int(it.get("ChildCount") or 0),
                "media_type": None,
                "section": None,
                "sort_title": it.get("SortName") or None,
            })
        return out

    def collection_art_index(self) -> dict:
        """{server_id: {key, composite}} for every BoxSet from one listing
        (#2791). key is the Primary image tag (Jellyfin's ETag for the image),
        None when the BoxSet has no poster. Raises when Jellyfin can't be read."""
        resp = self._req(f"/Users/{self.uid}/Items", params={
            "IncludeItemTypes": "BoxSet", "Recursive": "true", "Fields": "ChildCount"})
        if resp is None:
            raise RuntimeError("Jellyfin didn't list its collections")
        out = {}
        for it in resp.get("Items", []):
            if not it.get("Id"):
                continue
            tag = (it.get("ImageTags") or {}).get("Primary")
            out[str(it["Id"])] = {"key": f"primary:{tag}" if tag else None, "composite": False}
        return out

    def fetch_collection_art(self, collection_id, key):
        """The BoxSet's Primary image at that tag (read only, never a write)."""
        import requests
        base, headers = self._jf()
        if not base or not key:
            return None
        tag = str(key).split(":", 1)[1] if ":" in str(key) else None
        # auth rides in the headers (_jf), never an api_key query param
        r = requests.get(base + f"/Items/{collection_id}/Images/Primary", headers=headers,
                         params={"tag": tag} if tag else None, timeout=30)
        return r.content if r.status_code == 200 and r.content else None

    def collection_meta(self, collection_id) -> dict:
        """The BoxSet's display order and overview now (read only)."""
        item = self._req(f"/Users/{self.uid}/Items/{collection_id}") or {}
        order = {"PremiereDate": "release", "SortName": "alpha"}.get(item.get("DisplayOrder") or "")
        return {"sort_order": order, "summary": item.get("Overview") or None}

    def is_scanning(self, media_type="all") -> bool:
        """True if Jellyfin's library-scan scheduled task is running. Jellyfin's
        scan isn't per-library, so media_type is ignored (any scan counts)."""
        import requests
        base = (self._c.base_url or "").rstrip("/")
        if not base:
            return False
        try:
            r = requests.get(base + "/ScheduledTasks", headers=self._jf()[1], timeout=10)
            tasks = r.json() if r.ok else []
        except Exception:
            return False
        for task in tasks or []:
            name = (task.get("Name") or "").lower()
            if (("scan" in name or "refresh" in name or "library" in name)
                    and task.get("State") in ("Running", "Cancelling")):
                return True
        return False

    def has_item(self, media_type, item) -> bool:
        """True if Jellyfin already has this grab indexed. Conservative — matches the
        exact movie (name + year) or episode (series + SxE); any uncertainty → False."""
        import requests
        title = (item or {}).get("title")
        base = (self._c.base_url or "").rstrip("/")
        if not title or not base:
            return False
        headers = self._jf()[1]

        def _find(item_type):
            try:
                r = requests.get(base + "/Items", headers=headers, timeout=10, params={
                    "searchTerm": title, "IncludeItemTypes": item_type, "Recursive": "true",
                    "Fields": "ProductionYear", "Limit": 5})
                return (r.json() or {}).get("Items", []) if r.ok else []
            except Exception:
                return []

        if media_type == "movie":
            year = (item or {}).get("year")
            for it in _find("Movie"):
                py = it.get("ProductionYear")
                if year and py and abs(int(py) - int(year)) > 1:
                    continue
                return True
            return False
        if media_type == "show":
            sn, en = (item or {}).get("season_number"), (item or {}).get("episode_number")
            for series in _find("Series"):
                sid = series.get("Id")
                if not sid:
                    continue
                if sn is None or en is None:
                    return True
                try:
                    r = requests.get(base + "/Shows/" + str(sid) + "/Episodes", headers=headers,
                                     timeout=10, params={"season": int(sn), "IsMissing": "false"})
                    eps = (r.json() or {}).get("Items", []) if r.ok else []
                    if any(int(e.get("IndexNumber") or -1) == int(en) for e in eps):
                        return True
                except Exception:
                    continue
            return False
        return False

    def counts(self, incremental=False) -> dict:
        def total(view, itype):
            resp = self._req(f"/Users/{self.uid}/Items", {
                "ParentId": view["Id"], "IncludeItemTypes": itype,
                "Recursive": "true", "CollapseBoxSetItems": "false", "Limit": "0"}) or {}
            return int(resp.get("TotalRecordCount", 0) or 0)
        m = sum(total(v, "Movie") for v in self._scan_views("movies", self._movies_lib))
        sh = sum(total(v, "Series") for v in self._scan_views("tvshows", self._tv_lib))
        if incremental:
            m, sh = min(m, 100), min(sh, 50)
        return {"movies": m, "shows": sh}

    def _paged(self, path, params, page_size=500):
        """Yield items across pages so large libraries aren't capped/truncated."""
        start = 0
        while True:
            p = dict(params)
            p.update({"StartIndex": str(start), "Limit": str(page_size)})
            resp = self._req(path, p)
            if resp is None:
                # a failed page is not the end of the library. reading it as
                # one finished the scan with nothing, or let a deep scan prune
                # everything past the page that timed out
                raise RuntimeError("Jellyfin stopped answering at item %d (%s)" % (
                    start, getattr(self._c, "last_error", None) or "no response"))
            batch = resp.get("Items", [])
            for it in batch:
                yield it
            start += len(batch)
            total = resp.get("TotalRecordCount")
            if not batch or len(batch) < page_size or (total is not None and start >= total):
                break

    @staticmethod
    def _ticks_to_seconds(ticks):
        return int(ticks / 10_000_000) if ticks else None

    @staticmethod
    def _files(item):
        """EVERY version (Jellyfin MediaSources = one entry per copy). [] when
        the item carries no source; a bare Path yields a minimal single entry."""
        sources = item.get("MediaSources") or []
        if not sources:
            path = item.get("Path")
            if not path:
                return []
            edition = _file_edition(path, item.get("Name"))
            return [{"relative_path": path, **({"edition": edition} if edition else {})}]
        out = []
        for src in sources:
            streams = src.get("MediaStreams") or []
            vid = next((s for s in streams if s.get("Type") == "Video"), {})
            aud = next((s for s in streams if s.get("Type") == "Audio"), {})
            fpath = src.get("Path") or item.get("Path") or ""
            entry = {
                "relative_path": fpath,
                "size_bytes": src.get("Size"),
                "resolution": _jf_resolution(vid),
                "aspect": vid.get("AspectRatio") or (
                    (vid.get("Width") / vid.get("Height")) if vid.get("Width") and vid.get("Height") else None),
                "video_codec": vid.get("Codec"),
                "audio_codec": aud.get("Codec"),
                "audio_channels": aud.get("Channels"),
                "runtime_seconds": JellyfinVideoSource._ticks_to_seconds(item.get("RunTimeTicks")),
                # every track's language, which jellyfin sends with the listing
                "audio_languages": _stream_langs(streams, "Audio"),
                "subtitle_languages": _stream_langs(streams, "Subtitle", embedded_only=True),
            }
            # release-name tokens first, then REAL stream facts override them
            entry.update(_format_from_name(fpath))
            vrange = (vid.get("VideoRangeType") or "").upper()   # HDR10 | HDR10Plus | DOVI | HLG
            if vrange and vrange != "SDR":
                entry["dynamic_range"] = {"DOVI": "DV", "HDR10PLUS": "HDR10+",
                                          "DOVIWITHHDR10": "DV HDR10"}.get(vrange, vrange)
            elif (vid.get("VideoRange") or "").upper() == "HDR" and not entry.get("dynamic_range"):
                entry["dynamic_range"] = "HDR"
            if "atmos" in ((aud.get("DisplayTitle") or "") + " " + (aud.get("Profile") or "")).lower():
                entry["atmos"] = True
            edition = _file_edition(fpath, item.get("Name"))
            if edition:
                entry["edition"] = edition
            out.append(entry)
        return out

    @classmethod
    def _file(cls, item):
        files = cls._files(item)
        return files[0] if files else None

    def iter_movies(self, incremental=False, since=None):
        path = f"/Users/{self.uid}/Items"
        for view in self._scan_views("movies", self._movies_lib):
            # with "group movies into collections" on, jellyfin answers a query
            # that doesn't say otherwise with one BoxSet in place of the films in it
            params = {"ParentId": view["Id"], "IncludeItemTypes": "Movie",
                      "Recursive": "true", "CollapseBoxSetItems": "false",
                      "Fields": _JF_MOVIE_FIELDS}
            if incremental and since is not None:
                # Delta: DateLastSaved bumps when metadata is (re-)saved — a re-match or
                # edit on an EXISTING movie — so MinDateLastSaved catches changes, not
                # just new adds (the Jellyfin twin of Plex's updatedAt delta).
                params.update(_jf_saved_since(view["Id"], since))
                items = (self._req(path, params) or {}).get("Items", [])
                try:
                    # WATCH delta: playback updates USER DATA, not DateLastSaved — union in
                    # movies whose play state changed so Continue Watching stays fresh
                    # between deep scans (the Jellyfin twin of Plex's lastViewedAt delta).
                    wparams = dict(params)
                    wparams.pop("MinDateLastSaved", None)
                    wparams.update({"MinDateLastSavedForUser": since.isoformat(), "Limit": "500"})
                    seen_ids = {str(x.get("Id")) for x in items}
                    items = list(items) + [
                        w for w in (self._req(path, wparams) or {}).get("Items", [])
                        if str(w.get("Id")) not in seen_ids]
                except Exception:   # noqa: BLE001 - the watch delta is an assist
                    logger.debug("Jellyfin: movie user-data delta failed", exc_info=True)
            elif incremental:
                params.update({"SortBy": "DateCreated", "SortOrder": "Descending", "Limit": "100"})
                items = (self._req(path, params) or {}).get("Items", [])
            else:
                items = self._paged(path, params)
            for it in items:
                try:
                    d = self._movie(it)
                    d["library"] = view.get("Name")
                    yield d
                except Exception:
                    logger.exception("Jellyfin: skipping movie %s", it.get("Name", "?"))

    def movie_item(self, server_id, title=None, tmdb_id=None):
        """The normalized payload for ONE movie. Jellyfin ids are durable, and
        failures collapse to None in _req, so verify the server is still alive
        before treating a missing item as removed."""
        it = self._req(f"/Users/{self.uid}/Items/{server_id}",
                       {"Fields": _JF_MOVIE_FIELDS})
        if it and it.get("Id"):
            if (it.get("Type") or "") != "Movie":
                return None
            return self._movie(it)
        if self._req(f"/Users/{self.uid}/Views") is None:
            raise RuntimeError("Jellyfin unreachable - cannot verify the movie's state")
        return None

    @staticmethod
    def _first(seq):
        seq = seq or []
        return seq[0] if seq else None

    def _movie(self, it) -> dict:
        studios = it.get("Studios") or []
        ticks = it.get("RunTimeTicks")
        d = {
            "server_id": str(it["Id"]),
            "title": it.get("Name"),
            "year": it.get("ProductionYear"),
            "overview": it.get("Overview"),
            "poster_url": (it.get("ImageTags") or {}).get("Primary"),
            "content_rating": it.get("OfficialRating"),
            "studio": studios[0].get("Name") if studios else None,
            "tagline": self._first(it.get("Taglines")),
            "rating": it.get("CommunityRating"),
            "rating_critic": it.get("CriticRating"),
            "play_count": int((it.get("UserData") or {}).get("PlayCount")
                              or (1 if (it.get("UserData") or {}).get("Played") else 0)),
            "last_viewed_at": _iso_dt((it.get("UserData") or {}).get("LastPlayedDate")),
            # JF ticks are 100ns units → ms
            "view_offset_ms": int(((it.get("UserData") or {}).get("PlaybackPositionTicks") or 0) // 10_000),
            # when it went into Jellyfin, not when SoulSync first saw it
            "server_added_at": _iso_dt(it.get("DateCreated")),
            "genres": it.get("Genres") or [],
            "runtime_minutes": int(ticks / 600_000_000) if ticks else None,
            "files": self._files(it),
            "file": self._file(it),
        }
        d.update(_parse_jf_providers(it))
        return d

    def show_tree(self, server_id, title=None, tmdb_id=None):
        """The full tree for ONE show — the per-show Synchronize. Jellyfin's
        item ids are durable GUIDs (no Plex-style re-keying), so the extra
        title/tmdb args are accepted for interface parity but unused. Its
        request helper collapses every failure into None, so 'gone' is only
        believed when the item is missing while the server still answers a
        health probe; an unreachable server raises instead (a hiccup must
        never read as 'show removed')."""
        it = self._req(f"/Users/{self.uid}/Items/{server_id}",
                       {"Fields": _JF_SHOW_FIELDS})
        if it and it.get("Id"):
            if (it.get("Type") or "") != "Series":
                return None   # re-keyed to something else entirely — treat as gone
            return self._show(it)
        if self._req(f"/Users/{self.uid}/Views") is None:
            raise RuntimeError("Jellyfin unreachable — cannot verify the show's state")
        return None

    def iter_shows(self, incremental=False, since=None):
        path = f"/Users/{self.uid}/Items"
        for view in self._scan_views("tvshows", self._tv_lib):
            # same for "group shows into collections" (see iter_movies)
            params = {"ParentId": view["Id"], "IncludeItemTypes": "Series",
                      "Recursive": "true", "CollapseBoxSetItems": "false",
                      "Fields": _JF_SHOW_FIELDS}
            if incremental and since is not None:
                # Delta: metadata (re-)saved since the last scan — catches re-matches + edits.
                params.update(_jf_saved_since(view["Id"], since))
                items = (self._req(path, params) or {}).get("Items", [])
                # A Series' DateLastSaved does NOT bump when it gains an episode, so union in
                # the parent series of episodes saved since the baseline (the reliable new-
                # episode signal) — otherwise freshly-imported episodes are invisible.
                items = _union_jf_episode_delta_series(
                    self._req, self.uid, view["Id"], since, items, _JF_SHOW_FIELDS)
            elif incremental:
                # DateLastContentAdded bumps when a series gains episodes (DateCreated
                # is the series' original add-date and never moves). Fall back to DateCreated.
                params.update({"SortBy": "DateLastContentAdded,DateCreated",
                               "SortOrder": "Descending", "Limit": "200"})
                items = (self._req(path, params) or {}).get("Items", [])
            else:
                items = self._paged(path, params)
            for it in items:
                try:
                    d = self._show(it)
                    # the library (view) it lives in -- anime-marked libraries
                    # make their shows anime
                    d["library"] = view.get("Name") or d.get("library")
                    yield d
                except Exception:
                    logger.exception("Jellyfin: skipping show %s", it.get("Name", "?"))

    def _show(self, it) -> dict:
        series_id = str(it["Id"])
        seasons = []
        try:
            # an api-key request gets jellyfin's virtual (missing) episodes too,
            # each with a media source but no file. they are not owned
            eps_resp = self._req(f"/Shows/{series_id}/Episodes", {
                "UserId": self.uid, "IsMissing": "false", "Fields": _JF_EP_FIELDS}) or {}
            by_season: dict[int, list] = {}
            for ep in eps_resp.get("Items", []):
                enum = ep.get("IndexNumber")
                if enum is None:
                    continue  # unnumbered/special — can't key it
                snum = ep.get("ParentIndexNumber") or 0
                aired = ep.get("PremiereDate")
                ticks = ep.get("RunTimeTicks")
                by_season.setdefault(snum, []).append({
                    "server_id": str(ep["Id"]),
                    "season_number": snum,
                    "episode_number": enum,
                    "title": ep.get("Name"),
                    "overview": ep.get("Overview"),
                    "air_date": aired[:10] if aired else None,
                    "runtime_minutes": int(ticks / 600_000_000) if ticks else None,
                    "still_url": (ep.get("ImageTags") or {}).get("Primary"),
                    "rating": ep.get("CommunityRating"),
                    "tvdb_id": _parse_jf_providers(ep).get("tvdb_id"),
                    "added_at": ((ep.get("DateCreated") or "").replace("T", " ")[:19] or None),
                    # Continue Watching: UserData rides the user-scoped episodes call
                    "play_count": int((ep.get("UserData") or {}).get("PlayCount")
                                      or (1 if (ep.get("UserData") or {}).get("Played") else 0)),
                    "last_viewed_at": _iso_dt((ep.get("UserData") or {}).get("LastPlayedDate")),
                    "view_offset_ms": int(((ep.get("UserData") or {}).get("PlaybackPositionTicks") or 0) // 10_000),
                    "files": self._files(ep),
                    "file": self._file(ep),
                })
            # Season metadata (poster/title/overview) — one extra call per show.
            season_meta = {}
            try:
                seas = self._req(f"/Shows/{series_id}/Seasons",
                                 {"UserId": self.uid, "Fields": "Overview"}) or {}
                for se in seas.get("Items", []):
                    sidx = se.get("IndexNumber")
                    if sidx is None:
                        continue
                    season_meta[sidx] = {
                        "server_id": str(se["Id"]) if se.get("Id") else None,
                        "title": se.get("Name"),
                        "overview": se.get("Overview"),
                        "poster_url": (se.get("ImageTags") or {}).get("Primary"),
                    }
            except Exception:
                logger.exception("Jellyfin: failed reading seasons for %s", it.get("Name", "?"))
            for snum, eps in sorted(by_season.items()):
                meta = season_meta.get(snum, {})
                seasons.append({"server_id": meta.get("server_id"), "season_number": snum,
                                "title": meta.get("title"), "overview": meta.get("overview"),
                                "poster_url": meta.get("poster_url"), "episodes": eps})
        except Exception:
            logger.exception("Jellyfin: failed reading episodes for %s", it.get("Name", "?"))
        premiere = it.get("PremiereDate")
        end = it.get("EndDate")
        d = {
            "server_id": series_id,
            "title": it.get("Name"),
            "year": it.get("ProductionYear"),
            "overview": it.get("Overview"),
            "poster_url": (it.get("ImageTags") or {}).get("Primary"),
            "status": None,
            "network": None,
            "content_rating": it.get("OfficialRating"),
            "tagline": self._first(it.get("Taglines")),
            "rating": it.get("CommunityRating"),
            "first_air_date": premiere[:10] if premiere else None,
            "last_air_date": end[:10] if end else None,
            "genres": it.get("Genres") or [],
            "seasons": seasons,
        }
        d.update(_parse_jf_providers(it))
        return d
