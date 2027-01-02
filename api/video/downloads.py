"""Video-side download SETTINGS (isolated).

Persists the video download configuration in video.db's ``video_settings`` KV
table — fully separate from the music ``soulseek.*`` paths so the two libraries
never share a folder or collide — plus the queue/history/blocklist endpoints the
Downloads page reads. The fulfillment engine itself lives in the wishlist drain
(``core/automation/handlers/video_process_wishlist``) + ``download_monitor``.

Folders:
  - INPUT (download) folder is SHARED with the music side — it's the same
    ``config_manager`` key the music Download Settings use (``soulseek.download_path``),
    so changing it on either side changes both (one physical download dir, simpler
    Docker mounts). We only READ/WRITE that shared key; no music code is touched.
  - OUTPUT (library) folders are video-specific and live in video.db, one per type:
      ``movies_path`` / ``tv_path`` / ``youtube_path``, plus an optional
      ``anime_path``: episodes of anime-type shows import there instead of
      ``tv_path`` when it is set.
  The engine routes a finished download to the library path matching its type. (Legacy
  single video ``transfer_path`` is migrated into ``movies_path`` on first read.)

Connection settings that are genuinely SHARED with music (the slskd instance, the
torrent/usenet clients, Prowlarr indexers) are NOT stored here — those live in the
music config_manager and are surfaced on the shared Indexers tab + shared slskd
block (a deliberate shared boundary, since they're one physical resource).
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

# How long a manual search will wait for a Prowlarr budget slot before giving
# up. Long enough to ride out a couple of background searches, short enough that
# nobody thinks the page hung.
MANUAL_SEARCH_MAX_WAIT_SECONDS = 12.0
# What one EXT.to page is allowed to cost, end to end. It is a FlareSolverr budget, not
# a network timeout: the Cloudflare challenge on ext.to's search page is the wait, and
# it was measured at 4.5s / 12.6s / 15.3s / 17.6s on consecutive runs. The old 20s
# ceiling sat inside that spread, so the same search failed or succeeded at random with
# a bare "500 Server Error" (FlareSolverr's way of saying "challenge timed out"). The
# homepage that Fresh Releases loads is challenged less and had 25s, which is why only
# Basic Search looked broken.
EXTTO_PAGE_TIMEOUT_SECONDS = 40

logger = get_logger("video_api.downloads")

# Video-specific OUTPUT library folders (video.db). The INPUT folder is the shared
# music key below — not in this list.
_PATH_KEYS = ("movies_path", "tv_path", "anime_path", "youtube_path")


def _series_type_for(db, kind, body) -> str | None:
    """The series type that decides which library FOLDER a TV download is filed
    in (``routing_series_type``: set by hand, an anime-marked library, or the
    stored hint for a show not in any library -- never the genre tag). Read from
    the body's ``media_id``: a TMDB id when ``media_source`` is 'tmdb', else a
    library show id (the same reading grab-pack's owned check uses). For a TMDB
    id the show's hint is made sure of first (one TMDB call, only for a show not
    in any library that has none yet). None for movies or when the show can't
    be identified, which routes to the TV folder as before."""
    if str(kind or "").lower() == "movie":
        return None
    mid = (body or {}).get("media_id")
    if mid in (None, ""):
        return None
    try:
        if str((body or {}).get("media_source") or "").lower() == "tmdb":
            tmdb = int(mid)
            if db.get_setting("anime_path"):
                from core.video.anime_hint import ensure_show_type_hint
                ensure_show_type_hint(db, tmdb)
            return db.routing_series_type(tmdb_id=tmdb)
        return db.routing_series_type(library_id=int(mid))
    except (ValueError, TypeError):
        return None


def _profile_library_for(db, kind, body) -> str:
    """The library the title's quality profile files it in ('main' / '4k'):
    the request's own profile id, else the title's assignment (by TMDB id or
    library id, the way _series_type_for reads media_id), else Default's."""
    from core.video.quality_profile import profile_by_id
    body = body or {}
    pid = body.get("quality_profile_id")
    if pid in (None, "", 0, "0"):
        kind_key = "movie" if str(kind or "").lower() == "movie" else "show"
        mid = body.get("tmdb_id") or body.get("media_id")
        try:
            if mid not in (None, ""):
                if str(body.get("media_source") or "tmdb").lower() == "tmdb" or body.get("tmdb_id"):
                    pid = db.quality_profile_id_for(kind_key, tmdb_id=int(mid))
                else:
                    pid = db.quality_profile_id_for(kind_key, library_id=int(mid))
        except (TypeError, ValueError):
            pid = None
    return str(profile_by_id(db, pid, kind=kind).get("library") or "main")


def _title_tmdb_for(db, kind, body):
    """The tmdb id of the title a request names (by tmdb id, or by its library
    row), or None."""
    library_id, tmdb = _title_keys(body or {})
    if not tmdb and library_id:
        try:
            tmdb = (db.search_ids_for(kind, library_id=int(library_id)) or {}).get("tmdb_id")
        except (TypeError, ValueError):
            tmdb = None
    try:
        return int(tmdb) if tmdb not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _library_for(db, kind, body, series_type=None):
    """The video library (#2029) a download of this title files into, or None
    for youtube / an unknown kind. ``series_type``: the show's routing type
    when the caller has worked it out; else it is worked out here the way the
    folder is (_series_type_for), only while the anime library is in use, so
    the search's indexers and the grab's folder agree for a show new to
    SoulSync too. See core.video.libraries.choose."""
    from core.video.libraries import choose, kind_of
    k = kind_of(kind)
    if not k:
        return None
    body = body or {}
    if series_type is None and k == "show":
        series_type = lambda: _series_type_for(db, kind, body)  # noqa: E731 - asked lazily by choose
    return choose(db, k, tmdb_id=_title_tmdb_for(db, k, body),
                  explicit_id=body.get("video_library_id"),
                  profile_library=lambda: _profile_library_for(db, kind, body),
                  title=body.get("title"), series_type=series_type)


def _title_library_info(db, kind, src) -> dict:
    """The title's library for the Get / Manual search modal's picker: every
    usable library of its kind, the one it files into and why, and its own
    pick (0 = none). {} when libraries can't be read."""
    from core.video.libraries import list_libraries, title_assignment
    try:
        tmdb = _title_tmdb_for(db, kind, src)
        lib = _library_for(db, kind, src)
        usable = [x for x in list_libraries(db, kind) if x["usable"]]
        out = {
            "libraries": [{"id": x["id"], "name": x["name"], "builtin": x["builtin"]} for x in usable],
            "library": ({"id": lib["id"], "name": lib["name"], "why": lib["why"]} if lib else None),
            "library_assigned": int((title_assignment(db, kind, tmdb) if tmdb else None) or 0),
        }
        if kind == "movie":
            # second copies wanted in other libraries (#2029, movies only)
            out["copies"] = _title_copies_info(
                db, kind, tmdb, {x["id"]: x["name"] for x in list_libraries(db, kind)})
        return out
    except Exception:   # noqa: BLE001 - the picker is an extra, never a failed search
        logger.debug("title library info failed", exc_info=True)
        return {}


def _title_copies_info(db, kind, tmdb, names) -> list:
    """[{library_id, name, wished, owned}] for a movie's copies in other
    libraries (#2029): wished while its wishlist row is open, owned once a
    file in that library is scanned."""
    from core.video.libraries import title_copies
    if kind != "movie" or not tmdb:
        return []
    out = []
    conn = db.connect()
    try:
        for lid in title_copies(db, "movie", tmdb):
            wished = conn.execute("SELECT 1 FROM video_wishlist WHERE kind='movie' AND tmdb_id=? "
                                  "AND video_library_id=? LIMIT 1", (int(tmdb), lid)).fetchone()
            owned = conn.execute("SELECT 1 FROM movies WHERE tmdb_id=? AND has_file=1 "
                                 "AND video_library_id=? LIMIT 1", (int(tmdb), lid)).fetchone()
            out.append({"library_id": lid, "name": names.get(lid, "?"),
                        "wished": bool(wished), "owned": bool(owned)})
    finally:
        conn.close()
    return out


def _annotate_libraries(db, rows) -> None:
    """Name the video library (#2029) each download files into, by its target
    folder, for the activity list's library filter. Best-effort."""
    try:
        from core.video.libraries import library_for_path, list_libraries
        libs = list_libraries(db)
        for r in rows or []:
            lib = library_for_path(db, r.get("target_dir"), libs=libs) if r.get("target_dir") else None
            r["video_library_id"] = r.get("video_library_id") or (lib["id"] if lib else None)
            r["video_library_name"] = lib["name"] if lib else None
    except Exception:   # noqa: BLE001 - the filter is an extra, never a failed list
        logger.debug("download library names failed", exc_info=True)


def _hardlink_download_dirs() -> list:
    """the folders torrents land in, as SoulSync sees them: the local side
    of each download path mapping (#2763). Best effort"""
    out = []
    try:
        from core.acquisition.path_health import MAPPINGS_KEY, NEUTRAL_MAPPINGS_KEY
        from core.settings import config_manager
        for key in (NEUTRAL_MAPPINGS_KEY, MAPPINGS_KEY):
            raw = config_manager.get(key, None) or []
            for m in (raw if isinstance(raw, (list, tuple)) else [raw]):
                if isinstance(m, dict) and m.get("to"):
                    out.append(str(m["to"]))
    except Exception:   # noqa: BLE001 - the check still runs on what it has
        logger.debug("reading the path mappings for the hardlink check failed", exc_info=True)
    return out


def _hardlink_library_dirs(db) -> list:
    """every video library folder a torrent can land in: the main ones, the
    4K ones, the additional ones and each custom library (#2763)"""
    out = [db.get_setting(k) for k in ("movies_path", "tv_path", "anime_path")]
    try:
        from core.video.library_roots import (ADDITIONAL_KEYS, additional_paths,
                                              custom_library_paths, four_k_path)
        out += [four_k_path(db, kind) for kind in ("movie", "episode")]
        for key in ADDITIONAL_KEYS:
            out += list(additional_paths(db, key))
        out += list(custom_library_paths(db))
    except Exception:   # noqa: BLE001 - the main folders still get checked
        logger.debug("listing the video libraries for the hardlink check failed", exc_info=True)
    return out


def _target_for(db, kind, body) -> str:
    """The library folder a download of this title is filed in: a library
    picked for the title by hand, else the anime library by the show's
    routing type, else its library by the 4K profile, the rules or the
    default (#2029; the main, 4K and anime folders are libraries too).
    The type is worked out first, so a show new to SoulSync has its hint
    before the library is chosen."""
    from core.video.download_pipeline import target_dir_for
    from core.video.libraries import ANIME_BUILTINS
    from core.video.library_roots import output_paths
    series_type = _series_type_for(db, kind, body)
    lib = _library_for(db, kind, body, series_type=series_type)
    if lib and lib.get("why") in ("picked", "assigned") and lib.get("path"):
        return lib["path"]
    paths = output_paths(db)
    if lib and not lib.get("builtin") and lib.get("path"):
        anime = str(paths.get("anime_path") or "").strip()
        if lib["kind"] == "show" and anime and str(series_type or "").strip().lower() == "anime":
            return anime
        return lib["path"]
    if lib and lib.get("builtin") in ANIME_BUILTINS:
        series_type = "anime"   # the anime library chose it: file by the anime folders
    return target_dir_for(kind, paths, series_type,
                          "4k" if lib and lib.get("builtin") in ("4k", "anime4k") else
                          ("main" if lib else _profile_library_for(db, kind, body)))


# The shared input/download dir — the SAME config key the music side reads/writes.
_SHARED_DOWNLOAD_KEY = "soulseek.download_path"

# slskd CONNECTION settings genuinely SHARED with music — one slskd instance serves
# both sides, so these live in the app-wide config_manager (soulseek.*), NOT video.db.
# Deliberately excludes the music download/transfer PATHS and source mode/quality —
# those are video-specific (stored in video.db). Maps the video field name -> the
# shared config key + default. (config_manager is shared app config, not music code.)
_SLSKD_KEYS = {
    "slskd_url": ("soulseek.slskd_url", "http://localhost:5030"),
    "api_key": ("soulseek.api_key", ""),
    "search_timeout": ("soulseek.search_timeout", 60),
    "search_timeout_buffer": ("soulseek.search_timeout_buffer", 15),
    "search_min_delay_seconds": ("soulseek.search_min_delay_seconds", 0),
    "min_peer_upload_speed": ("soulseek.min_peer_upload_speed", 0),
    "max_peer_queue": ("soulseek.max_peer_queue", 0),
    "download_timeout": ("soulseek.download_timeout", 600),   # seconds (UI shows minutes)
    "auto_clear_searches": ("soulseek.auto_clear_searches", True),
}


def annotate_release_languages(rows) -> None:
    """``release_langs`` on each download row: the audio, multi and subtitle tags
    its release name carries, so the downloads page can show them (#2120).
    a youtube grab has no scene tags, so it gets none."""
    from core.video.release_parse import release_languages
    for r in rows or []:
        try:
            if str(r.get("source") or "").lower() == "youtube" or not r.get("release_title"):
                continue
            r["release_langs"] = release_languages(r.get("release_title"))
        except Exception:   # noqa: BLE001 - one odd row must not blank the page
            logger.debug("release language annotation failed", exc_info=True)


def _parse_text(hit) -> str:
    """What the release parser should read for a hit. Soulseek hits are grouped by
    FOLDER — the folder title carries the show/release name, but on library-style
    shares the episode number, date and quality live in the FILENAME. Join both so
    one parse sees everything ('90 Day Fiancé/Season 12' + '90.Day.Fiance.S12E09.
    1080p.mkv'). Prowlarr/torrent hits have no meaningful filename beyond the title,
    and the join is a no-op when the basename is already the title."""
    title = str((hit or {}).get("title") or "")
    fn = str((hit or {}).get("filename") or "").replace("\\", "/").rstrip("/")
    base = fn.rsplit("/", 1)[-1]
    if base and base.lower() not in title.lower():
        return (title + "/" + base) if title else base
    return title


def _reimport_from_client(db, dl) -> bool:
    """Put an unplaced torrent/usenet download back in the monitor's hands when
    its stored path went stale (the client moved the file after we read it, out
    of its incomplete folder: #2176) and the client still has the job. The next
    tick asks the client where the file is and imports it from there. False
    (nothing changed) when the file is still where we left it, or the client
    no longer knows the job: then Retry means another release, as before."""
    import os
    import time
    if str(dl.get("status") or "") != "import_failed":
        return False
    path = dl.get("dest_path")
    if path and os.path.exists(str(path)):
        return False
    from core.video.client_download import current_job_file
    if not current_job_file(dl):
        return False
    db.update_video_download(dl["id"], status="downloading", progress=100.0, error=None,
                             dest_path=None, completed_at=None,
                             progress_at=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()))
    return True


def _title_keys(src) -> tuple:
    """(library id, tmdb id) a search body names its title by. media_id is a
    library id when media_source says library, else a tmdb id (the old
    default)."""
    media_source = str(src.get("media_source") or "tmdb").lower()
    media_id = src.get("media_id")
    library_id = media_id if media_source == "library" else None
    tmdb = src.get("tmdb_id") or (media_id if media_source == "tmdb" else None)
    return library_id, tmdb


def _held_kind(db, kind, src):
    """the rows a member's get of this title is held to: 'anime' for a show
    on the anime side while the anime rows count (access.place_show), else
    the kind. admins: the kind (they aren't held)."""
    from . import access
    if kind != "show" or access.is_admin():
        return kind
    tmdb = _title_tmdb_for(db, "show", src or {})
    return access.place_show(db, tmdb) if tmdb else "show"


def _profile_for_request(db, src):
    """The quality profile a get-modal search/grab should be judged under:
    the title's own assignment (resolved from its library id or tmdb_id,
    whichever the client sends) → else the Default profile (P2, per-title
    profiles). A show page's episode search names its show by library id;
    reading only tmdb ids judged every episode by the Default. A member's
    anime show with no assignment of its own takes what an anime ask would
    (their anime default, else the Anime library's, else the show default).
    An anime show is judged by anime's sizes where the profile has its own."""
    from core.video.quality_profile import kind_default_id, profile_by_id, with_anime_sizes
    scope = str(src.get("scope") or src.get("kind") or "movie").lower()
    kind = "movie" if scope == "movie" else "show"
    held = _held_kind(db, kind, src)
    pid = src.get("quality_profile_id")
    if pid in (None, "", 0, "0"):
        pid = None
        library_id, tmdb = _title_keys(src)
        if library_id or tmdb:
            try:
                pid = db.quality_profile_id_for(
                    kind, tmdb_id=int(tmdb) if tmdb else None,
                    library_id=int(library_id) if library_id else None)
            except (TypeError, ValueError):
                pid = None
    # nothing assigned: its video library's default (#2029), else the kind's
    # default (Default for movies / for TV), so a grab records the profile it
    # was really judged under. a member's anime show: the anime rows' answer
    if not pid and held == "anime":
        pid = _anime_default(db, src)
    if not pid:
        from core.video.libraries import default_profile_for
        pid = default_profile_for(db, kind, tmdb_id=_title_tmdb_for(db, kind, src),
                                  explicit_id=src.get("video_library_id"), title=src.get("title"))
    if not pid:
        pid = kind_default_id(db, kind)
    pid = _member_held(db, held, pid, _title_tmdb_for(db, kind, src) if held == "anime" else None)
    profile = profile_by_id(db, pid, kind=kind)
    if kind == "show":
        profile = with_anime_sizes(db, profile, lambda: _sizes_type_for(db, src))
    return profile, pid


def _sizes_type_for(db, src):
    """the routing type (_series_type_for) of the show a search names, however
    it names it: some searches send the tmdb id on its own."""
    tmdb = _title_tmdb_for(db, "show", src)
    return _series_type_for(db, "show", {"media_id": tmdb, "media_source": "tmdb"} if tmdb else src)


def _anime_default(db, src):
    """a member's quality for an anime show with none of its own: their
    anime default, else the household's for anime (the library it files
    into), as an anime ask resolves it. None: the normal default chain."""
    from . import access
    tmdb = _title_tmdb_for(db, "show", src)
    try:
        d = access.resolve(db, "anime", None, tmdb_id=tmdb)
        if not d.refused and d.profile_id is not None:
            return d.profile_id
        return access._kind_default(db, "anime", tmdb) or None   # noqa: SLF001 - the one household default
    except Exception:  # noqa: BLE001 - judging never fails a search; the grab checks again
        logger.debug("member anime quality failed", exc_info=True)
        return None


def _member_held(db, kind, pid, tmdb_id=None):
    """a member is judged only by a profile they may pick for this kind
    (#2168; 'anime' for an anime show, the anime rows): the title's own (or
    the household default) when it's in their set, else their default.
    admins: unchanged."""
    from . import access
    if access.is_admin():
        return pid
    try:
        d = access.resolve(db, kind, pid or 0, tmdb_id=tmdb_id)
        if not d.refused:
            return pid
        mine = access.resolve(db, kind, None, tmdb_id=tmdb_id)
    except Exception:  # noqa: BLE001 - judging never fails a search; the grab checks again
        logger.debug("member quality hold failed", exc_info=True)
        return pid
    if mine.refused or mine.profile_id is None:
        return pid
    return mine.profile_id


NEEDS_OK_MESSAGE = ("That quality needs an OK first. Ask for it from the title's Request button "
                    "and you'll hear when it's decided.")


def _quality_refusal(db, body, kind=None, *, fetch=False):
    """a member's quality pick on a manual search or grab (#2168): only what
    they may pick for this kind (an anime show: the anime rows), else the
    calm refusal. the pick is put back on the body resolved. ``fetch`` (a
    grab, a pack, a clients-tab match): a quality that always needs an OK
    is refused here, it has to be asked for. None when fine (admins
    always)."""
    from . import access
    if access.is_admin() or body is None:
        return None
    raw = str(kind or body.get("kind") or body.get("scope") or "movie").lower()
    if raw == "youtube" or str(body.get("source") or "").lower() == "youtube":
        return None
    k = "movie" if raw == "movie" else _held_kind(db, "show", body)
    tmdb = _title_tmdb_for(db, "show", body) if k == "anime" else None
    wanted = body.get("quality_profile_id")
    if wanted in (None, "", 0, "0"):
        if not fetch:
            return None
        _prof, pid = _profile_for_request(db, body)
        d = access.resolve(db, k, pid or 0, tmdb_id=tmdb)
    else:
        d = access.resolve(db, k, wanted, tmdb_id=tmdb)
        if d.refused:
            return access.quality_refusal(d)
        body["quality_profile_id"] = d.profile_id
    if fetch and not d.refused and d.needs_approval:
        return jsonify({"ok": False, "success": False, "error": "needs_approval",
                        "needs_approval": True, "message": NEEDS_OK_MESSAGE}), 403
    return None


def _with_title_identity(db, src) -> dict:
    """The search body with its title's own tmdb/imdb/tvdb ids filled in from
    the library, so a manual search asks the indexers the way the wishlist
    search does (structured, by id) instead of by title text alone, which
    missed releases the indexers had. Ids the client sent win."""
    body = dict(src or {})
    scope = str(body.get("scope") or body.get("kind") or "movie").lower()
    library_id, tmdb = _title_keys(body)
    try:
        ident = db.search_ids_for("movie" if scope == "movie" else "show",
                                  library_id=int(library_id) if library_id else None,
                                  tmdb_id=int(tmdb) if tmdb else None)
    except (TypeError, ValueError):
        ident = {}
    for key in ("tmdb_id", "imdb_id", "tvdb_id"):
        if not body.get(key) and ident.get(key):
            body[key] = ident[key]
    # a title you don't own: the get modal names it media_id=<tmdb id>,
    # media_source=tmdb, manual search sends tmdb_id. reading only the library
    # row left the get modal's search with no tmdb id, so Choose release never
    # searched the original title or by id, and Manual search did (#2224).
    # only an explicit tmdb source: a library id is never a tmdb id
    if (not body.get("tmdb_id") and tmdb
            and str(body.get("media_source") or "").lower() == "tmdb"):
        body["tmdb_id"] = tmdb
    body = _with_release_identity(body, scope, ident)
    body = _with_episode_numbering(db, body, scope)
    body = _with_release_season(db, body, scope)
    return _with_census(db, body, scope)


# the numbering facts of one episode, kept a few minutes: a soulseek search is
# polled every second and a half and each poll judges again (#2233)
_NUMBERING_MEMO: dict = {}
_NUMBERING_TTL_SECONDS = 600.0


def _episode_numbering_facts(db, tmdb, season, episode, tvdb_id=None) -> dict:
    """series type, air date, absolute number and the scene numbering of one
    episode, the same facts the wishlist search carries
    (video_process_wishlist.search_context). best-effort, never raises."""
    import time as _time
    from core.video.season_order import current
    order = current(db, tmdb)
    key = (str(tmdb), int(season), int(episode), str(tvdb_id or ""), order.id if order else "")
    now = _time.monotonic()
    hit = _NUMBERING_MEMO.get(key)
    if hit and now - hit[0] < _NUMBERING_TTL_SECONDS:
        return dict(hit[1])
    facts: dict = {}
    try:
        stype = str(db.effective_series_type(tmdb_id=int(tmdb)) or "").lower()
    except Exception:   # noqa: BLE001 - a numbering assist must never break a search
        stype = ""
    if stype in ("daily", "anime"):
        facts["series_type"] = stype
    try:
        air = db.episode_air_date(tmdb, season, episode)
    except Exception:   # noqa: BLE001
        air = None
    if air:
        facts["air_date"] = air
    if stype == "anime":
        try:
            absolute = db.episode_absolute_number(tmdb, season, episode)
        except Exception:   # noqa: BLE001
            absolute = None
        if absolute:
            facts["absolute"] = absolute
    try:
        from core.video.numbering import annotate
        item = {"show_tmdb_id": int(tmdb), "season_number": int(season),
                "episode_number": int(episode), "tvdb_id": tvdb_id,
                "air_date": air, "series_type": stype or None}
        annotate([item], db=db)
        if item.get("alt_season") is not None and item.get("alt_episode") is not None:
            facts["alt_season"] = int(item["alt_season"])
            facts["alt_episode"] = int(item["alt_episode"])
            if item.get("alt_exclusive"):
                facts["alt_exclusive"] = True
    except Exception:   # noqa: BLE001
        logger.debug("scene numbering lookup failed for %s S%sE%s", tmdb, season, episode,
                     exc_info=True)
    if len(_NUMBERING_MEMO) > 512:
        _NUMBERING_MEMO.clear()
    _NUMBERING_MEMO[key] = (now, dict(facts))
    return facts


def _with_episode_numbering(db, body: dict, scope: str) -> dict:
    """an episode search with the numbering its show is released under: a
    daily show by air date, anime by absolute number, and the scene's own
    SxxExx where it differs from TMDB's. the wishlist search always carried
    these; manual search sent the TMDB number alone, so it missed what the
    wishlist found (#2233). what the client sent wins."""
    if scope != "episode" or not body.get("tmdb_id"):
        return body
    try:
        season, episode = int(body.get("season")), int(body.get("episode"))
    except (TypeError, ValueError):
        return body
    facts = _episode_numbering_facts(db, body["tmdb_id"], season, episode, body.get("tvdb_id"))
    for k, v in facts.items():
        if body.get(k) in (None, ""):
            body[k] = v
    return body


def _with_release_season(db, body: dict, scope: str) -> dict:
    """a season of a show kept in another order, asked for by the number it's
    released under (#3224). what the grab keeps is still the library's season:
    only those episodes are taken out of the pack"""
    if scope != "season" or not body.get("tmdb_id"):
        return body
    from core.video.season_order import release_season
    seasons = release_season(db, body["tmdb_id"], body.get("season")) if body.get("season") not in (None, "") else None
    if not seasons:
        return body
    if len(seasons) == 1:
        body["season"] = seasons[0]
    else:
        body["_spread"] = ("This season's episodes are released in seasons %s. Search the whole show, or one "
                           "episode at a time." % " and ".join(", ".join(map(str, seasons)).rsplit(", ", 1)))
    return body


def _flag(v) -> bool:
    """a body or query-string switch: true, 1, yes, on."""
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def _judge_kwargs(body: dict, scope: str) -> dict:
    """what a manual search judges its hits by, for _evaluate_hits. the same
    set on every endpoint (search, start, poll), so a soulseek poll can never
    judge by less than the start did (#2233)."""
    from core.video.numbering import ctx_alt
    out = {"want_year": body.get("year"), "want_title": _want_titles(body)}
    if scope == "episode":
        out["want_date"] = body.get("air_date") or None
        out["want_absolute"] = body.get("absolute") or None
        out["want_alt"] = ctx_alt(body)
    if scope == "season" and _flag(body.get("with_episodes")):
        out["season_episodes"] = True
    if scope == "series":
        try:
            out["show_episodes"] = int(body.get("episodes") or 0) or None
        except (TypeError, ValueError):
            pass    # a search without it still finds what calls itself complete
    out["census"] = body.get("_census")
    return out


def _with_census(db, body: dict, scope: str) -> dict:
    """the show's episodes and which you have, for a tv manual search, so each
    result can say what it covers (#2233). read once per request."""
    body.pop("_census", None)   # never the client's: only what the library says
    if scope == "movie":
        return body
    library_id, tmdb = _title_keys(body)
    try:
        census = db.show_episode_census(show_id=library_id, tmdb_id=body.get("tmdb_id") or tmdb)
    except Exception:   # noqa: BLE001 - coverage is an assist, never a 500
        census = {}
    body["_census"] = census or {}
    return body


def _coverage(row: dict, census: dict):
    """what one result covers of the show and how much of it you have:
    {have, total} (counted against the library's episode list), plus a
    ``have`` flag on each file of a soulseek pack. None when it can't say."""
    if not census:
        return None
    from core.video.release_parse import parse_release
    files = row.get("files") or []
    keys: list = []
    if len(files) > 1:
        import os as _os
        for f in files:
            p = parse_release(_os.path.basename(str(f.get("filename") or "").replace("\\", "/")))
            if p.get("season") is None or p.get("episode") is None:
                continue
            k = (int(p["season"]), int(p["episode"]))
            f["have"] = bool(census.get(k))
            keys.append(k)
    elif row.get("is_series_pack"):
        keys = [k for k in census if k[0] >= 1]
    elif row.get("is_season_pack") and row.get("season") is not None:
        keys = [k for k in census if k[0] == int(row["season"])]
    elif row.get("season") is not None and row.get("episode") is not None:
        s, e = int(row["season"]), int(row["episode"])
        end = row.get("episode_end")
        end = int(end) if end is not None and int(end) >= e else e
        keys = [(s, n) for n in range(e, min(end, e + 200) + 1)]
    if not keys:
        return None
    keys = list(dict.fromkeys(keys))
    return {"have": sum(1 for k in keys if census.get(k)), "total": len(keys)}


def _with_release_identity(body: dict, scope: str, ident: dict) -> dict:
    """The year and names a search judges releases by, for a title it can name.

    every search the show page and the get modal run (Grab season, an
    episode's Auto, interactive) sent the title and nothing else, so the year
    gate never ran: 'The.Office.2024.S01E01' passed for The Office (2005), was
    the best accepted release, and went to SABnzbd (#2027). the year is the
    library row's, else TMDB's. ``titles`` is every name the release may carry
    (the library's, TMDB's english and original names, aliases), and
    ``search_titles`` the few the indexers are asked under (#2021). A title
    with no tmdb id (Basic Search) is left as it came."""
    tmdb = body.get("tmdb_id")
    if not tmdb:
        return body
    from core.automation.handlers.video_process_wishlist import (
        _acceptable_titles, search_titles, tmdb_identity)
    kind = "movie" if scope == "movie" else "show"
    if not body.get("year"):
        year = ident.get("year") or tmdb_identity(kind, tmdb).get("year")
        if year:
            body["year"] = year
    # the ids the indexers can search by, from TMDB when the library has no
    # row: a title you don't own was searched by tmdb id alone (#2224)
    if not body.get("imdb_id") or (kind == "show" and not body.get("tvdb_id")):
        tident = tmdb_identity(kind, tmdb)
        for key in ("imdb_id", "tvdb_id") if kind == "show" else ("imdb_id",):
            if not body.get(key) and tident.get(key):
                body[key] = tident[key]
    title = str(body.get("title") or "").strip()
    if title:
        if not body.get("titles"):
            try:
                season = int(body["season"]) if kind == "show" and body.get("season") not in (None, "") else None
            except (TypeError, ValueError):
                season = None
            body["titles"] = _acceptable_titles(title, kind, tmdb, season)
        if not body.get("search_titles"):
            body["search_titles"] = search_titles(title, kind, tmdb)
    return body


def _want_titles(body):
    """the names a hit may carry: the identity set when there is one, else
    the title the search was made with.

    the words typed into manual search count too (#2234): you searched for
    "Rocco et ses frères", so a release named that is the film you meant. the
    year gate still runs on it, and a one-word query only counts with the
    title's year beside it"""
    want = body.get("titles") or body.get("title")
    typed = custom_query(body)
    if not typed:
        return want
    from core.video.release_parse import year_guarded_title
    extra = year_guarded_title(typed, body.get("year"))
    if not extra:
        return want
    names = [want] if isinstance(want, str) else list(want or [])
    return [*names, extra] if names else extra


def _alt_search_titles(body) -> list:
    """the title's other names to search under, primary excluded"""
    names = body.get("search_titles") or []
    return list(names[1:]) if isinstance(names, (list, tuple)) else []


def _external_ids(body) -> dict:
    """The tvdb/imdb/tmdb ids a manual search may carry, as prowlarr_search kwargs.

    Prowlarr routes each id to the indexers that can resolve it, which is how the
    *arr apps stop depending on a title matching scene spelling. Absent keys are
    dropped rather than passed as None so the strategy builder sees exactly what
    the caller actually knew."""
    body = body if isinstance(body, dict) else {}
    ids = {"imdb_id": body.get("imdb_id"), "tmdb_id": body.get("tmdb_id"),
           "tvdb_id": body.get("tvdb_id")}
    return {k: v for k, v in ids.items() if v}


def _basic_indexer_names(body) -> list:
    """Optional Basic Search provider filter for Prowlarr-backed torrent sources."""
    body = body if isinstance(body, dict) else {}
    key = str(body.get("indexer") or body.get("provider") or "").strip().lower()
    aliases = {
        "thepiratebay": ["the pirate bay", "pirate bay", "tpb"],
        "tpb": ["the pirate bay", "pirate bay", "tpb"],
        "1337x": ["1337x"],
    }
    return aliases.get(key, [])


def _format_strategy_query(search_type: str, query: str, extra: list) -> str:
    params = " ".join("%s=%s" % (k, v) for k, v in (extra or []) if v is not None)
    return ("%s: %s %s" % (search_type, query, params)).strip()


def _search_words(text):
    from core.video.slskd_search import search_words
    return search_words(text)


def custom_query(body):
    """The words the user typed into manual search, or None to search the
    usual way (#2121). Like Prowlarr's own search box: run as typed, one text
    query, no ids or structured search added. Capped so it stays a query."""
    from core.video.slskd_search import search_words
    body = body if isinstance(body, dict) else {}
    # the words as typed, minus punctuation no release name carries: a typed
    # "Avengers: Endgame" finds what "Avengers Endgame" does (#2504)
    q = search_words(body.get("query"))[:200]
    return q or None


def _slskd_query(body, scope: str, title: str, season, episode) -> str:
    """the one text query a soulseek search sends: the scene's own numbering
    when it differs, else the air date (daily) or absolute number (anime) the
    show is released under, else SxxExx. the wishlist search's query (#2233)."""
    from core.video.slskd_search import build_query
    body = body if isinstance(body, dict) else {}
    alt = body.get("alt_season") is not None and body.get("alt_episode") is not None
    return build_query(scope, title, year=body.get("year"),
                       season=body.get("alt_season") if alt else season,
                       episode=body.get("alt_episode") if alt else episode,
                       air_date=body.get("air_date"), absolute=body.get("absolute"),
                       series_type=body.get("series_type"))


def _search_queries(body, source: str, scope: str, title: str, season, episode) -> list:
    """Human-readable queries this manual search request will run/start."""
    from core.video.numbering import ctx_alt
    body = body if isinstance(body, dict) else {}
    source = str(source or "").lower()
    typed = custom_query(body)
    if typed:
        return [("search: " + typed) if source in ("torrent", "usenet") else typed]
    if source in ("torrent", "usenet"):
        try:
            from core.video.prowlarr_search import build_strategies
            return [_format_strategy_query(t, q, extra) for t, q, extra in build_strategies(
                scope, title, year=body.get("year"), season=season, episode=episode,
                air_date=body.get("air_date"), absolute=body.get("absolute"),
                series_type=body.get("series_type"), alt=ctx_alt(body),
                alt_titles=_alt_search_titles(body), **_external_ids(body))]
        except Exception:   # noqa: BLE001 - query visibility must never break search
            logger.debug("manual search query summary failed", exc_info=True)
    if source == "extto":
        return [str(title or "").strip()] if str(title or "").strip() else []
    try:
        q = _slskd_query(body, scope, title, season, episode)
        return [q] if q else []
    except Exception:   # noqa: BLE001
        logger.debug("manual search text query summary failed", exc_info=True)
        return []


def _library_indexers(body, scope):
    """The Prowlarr indexers the title's video library searches (#2029), or
    None for every one. Best-effort: a search never fails on it."""
    try:
        from core.video.libraries import indexer_ids_for

        from . import get_video_db
        return indexer_ids_for(_library_for(get_video_db(), body.get("kind") or scope, body))
    except Exception:   # noqa: BLE001
        return None


def _torrent_lane_hits(body, scope, title, want_season, want_episode, source):
    """The torrent/usenet lane, in ONE place.

    Returns ``(hits, note, hard_error)``. ``hard_error`` is set only when NOTHING
    could run; ``note`` reports a half that failed while the other answered.

    This exists because there are two manual-search endpoints - /downloads/search
    and /downloads/search/start - and only the second is reachable from any UI.
    They each had their own copy of "search the torrent lane", so adding EXT.to
    to one of them shipped a feature nobody could see. One function now, called
    by both, and they cannot drift again.

    EXT.to is the OTHER HALF of the torrent lane, the same way the wishlist drain
    treats it (video_process_wishlist._hits_for_context). Usenet stays
    Prowlarr-only: EXT.to is torrents.
    """
    from core.video.numbering import ctx_alt
    from core.video.prowlarr_search import prowlarr_search
    # A person is waiting on this response, so bound the time it will sit in the
    # shared Prowlarr budget (core.prowlarr_throttle). The background wishlist
    # drain queues happily; a manual search should say "busy, try again" rather
    # than hold a request worker while the drain empties the window.
    typed = custom_query(body)
    if typed:
        # typed by hand: the words as written, nothing added (#2121)
        pres = prowlarr_search(scope, title, source=source, query=typed,
                               max_wait_seconds=MANUAL_SEARCH_MAX_WAIT_SECONDS,
                               indexer_names=_basic_indexer_names(body),
                               indexer_ids=_library_indexers(body, scope),
                               any_category=bool(body.get("basic")))
    else:
        pres = prowlarr_search(scope, title, year=body.get("year"),
                               season=want_season, episode=want_episode, source=source,
                               air_date=body.get("air_date"), absolute=body.get("absolute"),
                               series_type=body.get("series_type"), alt=ctx_alt(body),
                               max_wait_seconds=MANUAL_SEARCH_MAX_WAIT_SECONDS,
                               indexer_names=_basic_indexer_names(body),
                               alt_titles=_alt_search_titles(body),
                               indexer_ids=_library_indexers(body, scope),
                               # the Releases tab searches every category, a tv
                               # release must not be filtered out of it (#2127)
                               any_category=bool(body.get("basic")),
                               **_external_ids(body))
    prowlarr_error = None
    if not pres.get("configured"):
        prowlarr_error = ("Prowlarr isn't configured — set its URL + key on "
                          "Settings → Downloads.")
    elif pres.get("error"):
        prowlarr_error = "Prowlarr: " + str(pres["error"])
    hits = list(pres.get("hits") or [])

    extto_note = None
    if source == "torrent":
        from core.video.extto_search import extto_search
        try:
            eres = extto_search(typed or _search_words(title), limit=25, timeout=EXTTO_PAGE_TIMEOUT_SECONDS,
                                resolve_magnets=False, max_candidates=1)
        except Exception as exc:   # noqa: BLE001 - one half must not sink the lane
            eres = {"configured": True, "error": str(exc), "hits": []}
        if not eres.get("configured"):
            extto_note = "EXT.to needs FlareSolverr — set flaresolverr.url."
        elif eres.get("error"):
            extto_note = "EXT.to: " + str(eres["error"])
        else:
            hits = hits + list(eres.get("hits") or [])

    # The lane has only genuinely FAILED when neither half could run. Returning
    # Prowlarr's error while EXT.to had results would hide them behind a message
    # about a service the user may not even run.
    if prowlarr_error and not hits:
        return [], None, (prowlarr_error + (" · " + extto_note if extto_note else ""))
    note = " · ".join(n for n in (prowlarr_error, extto_note) if n) or None
    return hits, note, None


def _evaluate_hits(raw, profile, scope, want_season, want_episode, blocked=None, want_year=None,
                   want_title=None, blocked_users=None, want_date=None, want_absolute=None,
                   want_alt=None, season_episodes=False, census=None, pack_episode_count=None,
                   show_episodes=None) -> list:
    """Parse → evaluate → rank a list of raw indexer hits against the quality profile.
    Shared by the mock search and the live slskd start/poll endpoints.

    ``blocked`` = the per-release blocklist as {(username, filename)}; ``blocked_users``
    = uploaders blocked source-wide (every release from them skipped). Both None = look
    them up. Blocked hits stay VISIBLE in manual search (greyed, with the reason) but
    are never `accepted`, so every auto-picker skips them; a manual grab of one is a
    deliberate user override.

    ``season_episodes`` (manual search's Season scope, #2233): a single episode of
    the wanted season is judged as that episode instead of rejected as "not a
    full-season pack", so the season's packs and its episodes list together.
    ``census`` = the show's {(season, episode): have}; each row then says what it
    covers and how much of it you have (``cover``). ``show_episodes`` = how many
    episodes the show has: an anime batch that runs from 1 to there is the whole
    show, though it names no season and doesn't say complete (#3225)."""
    from core.video.custom_formats import load_formats
    from core.video.release_parse import episode_run_end, parse_release, search_title
    from core.video.release_rank import apply_formats, indexer_line, rank_values, scope_fit, sort_by_scope
    from core.video.quality_eval import evaluate_release
    # Custom formats (P3): loaded once per evaluation batch; scored per hit
    # under THIS profile's overrides. Failure = no formats, never a 500.
    try:
        from . import get_video_db as _gdb
        _formats = load_formats(_gdb())
    except Exception:   # noqa: BLE001
        _formats = []
    if blocked is None or blocked_users is None:
        try:
            from . import get_video_db
            db = get_video_db()
            if blocked is None:
                blocked = db.video_blocklist_pairs()
            if blocked_users is None:
                blocked_users = db.blocked_usernames()
        except Exception:   # noqa: BLE001 - filtering is an assist, never a 500
            blocked = blocked or frozenset()
            blocked_users = blocked_users or frozenset()
    # a show with one season: a series search takes that season's pack as
    # the whole show (Chernobyl.S01.COMPLETE)
    only_season = None
    if scope == "series" and isinstance(census, dict):
        seasons = {k[0] for k in census if isinstance(k, tuple) and k and k[0] >= 1}
        only_season = next(iter(seasons)) if len(seasons) == 1 else None
    results = []
    for hit in raw:
        parsed = parse_release(_parse_text(hit))
        if scope == "series" and show_episodes and (episode_run_end(parsed) or 0) >= show_episodes:
            parsed.update(is_series_pack=True, episode=None, episode_end=None)
        size_gb = round((hit.get("size_bytes") or 0) / (1024 ** 3), 1)
        # Swarm health is a TORRENT concept. Usenet and Soulseek hits have no
        # seeders (Prowlarr leaves the field None for usenet), and a defensive 0
        # from an indexer must not be read as a dead swarm for them — so the
        # count only reaches the judge when the hit is actually a torrent.
        proto = str(hit.get("protocol") or "").lower()
        seeders = hit.get("seeders") if proto == "torrent" else None
        hit_scope, hit_episode = scope, want_episode
        if (season_episodes and scope == "season" and not parsed.get("is_season_pack")
                and not parsed.get("is_series_pack") and parsed.get("episode") is not None
                and want_season is not None and parsed.get("season") == want_season):
            hit_scope, hit_episode = "episode", parsed.get("episode")
        verdict = evaluate_release(parsed, profile, scope=hit_scope, want_season=want_season,
                                   want_episode=hit_episode, size_gb=size_gb, want_year=want_year,
                                   want_title=want_title, want_date=want_date,
                                   want_absolute=want_absolute, seeders=seeders,
                                   want_alt=want_alt, pack_episode_count=pack_episode_count,
                                   only_season=only_season)
        # Custom formats: matched formats ADD their (per-profile) score, ranked
        # right after quality; a summed score under the profile's floor
        # hard-rejects (Radarr's min custom format score). release_rank is the
        # one place this happens, so every picker ranks the same (#2033).
        verdict = apply_formats(verdict, _parse_text(hit), _formats, profile)
        fscore, fnames = verdict["format_score"], verdict["formats"]
        user = hit.get("username")
        is_blocked = bool(user and user in blocked_users) or (user, hit.get("filename")) in blocked
        # ``rejected`` is a STRING contract everywhere ('rejected says why') —
        # this branch used to append a LIST onto it, which crashed the whole
        # wishlist drain with "can only concatenate str (not 'list') to str"
        # whenever a blocklisted uploader's hit ALSO failed a quality check
        # (Boulder's Auto-Process Episode Wishlist error), and silently broke
        # the contract with a bare list when it didn't.
        if user and user in blocked_users:
            prior = verdict.get("rejected")
            verdict = {**verdict, "accepted": False,
                       "rejected": ("Uploader blocklisted · %s" % prior) if prior
                       else "Uploader blocklisted"}
        elif (user, hit.get("filename")) in blocked:
            prior = verdict.get("rejected")
            verdict = {**verdict, "accepted": False,
                       "rejected": ("Blocklisted release · %s" % prior) if prior
                       else "Blocklisted release"}
        # Availability = how downloadable the source is (slskd: free slot/queue/speed score
        # from group_video_files; torrents/mock: seeders/peers). Ranks within a quality tier
        # so we grab a free-slot/empty-queue release over one stuck behind a huge queue.
        avail = hit.get("availability")
        if avail is None:
            avail = hit.get("seeders") if hit.get("seeders") is not None else (hit.get("peers") or 0)
        rank = rank_values(verdict, avail, hit.get("size_bytes") or 0, hit.get("indexer_priority"))
        # a pack search ranks the pack you asked for over single episodes (#2748)
        fit = scope_fit(parsed, scope, want_season)
        breakdown = list(verdict.get("breakdown") or [])
        prio_line = indexer_line(hit.get("indexer_priority"))
        if prio_line:
            breakdown.append(prio_line)
        if fit is not None:
            breakdown.insert(0, {"group": "scope", "points": 0, "label": _fit_label(parsed, scope, fit)})
        results.append({
            "title": hit.get("title"), "size_gb": size_gb, "size_bytes": hit.get("size_bytes") or 0,
            "seeders": hit.get("seeders"), "peers": hit.get("peers"),
            "username": hit.get("username"), "slots": hit.get("slots"),
            "queue": hit.get("queue"), "speed": hit.get("speed"),
            "filename": hit.get("filename"), "_avail": avail,
            # Folder contents for a pack: the chosen peer's video files (episodes),
            # so the UI can expand a season card and a pack grab can pull them all.
            "files": hit.get("files") or [], "file_count": hit.get("file_count") or 0,
            "folder_size_bytes": hit.get("folder_size_bytes") or 0,
            "quality_label": verdict["quality_label"], "accepted": verdict["accepted"],
            "rejected": verdict["rejected"], "score": verdict["score"], "blocked": is_blocked,
            "format_score": fscore, "formats": fnames,
            # why it ranks where it does: every factor and its points, and the
            # compared values in order (release_rank.rank_values)
            "breakdown": breakdown, "rank": rank, "scope_fit": fit,
            "resolution": parsed.get("resolution"), "source": parsed.get("source"),
            "codec": parsed.get("codec"), "hdr": parsed.get("hdr"),
            "audio": parsed.get("audio"), "group": parsed.get("group"),
            # audio languages the name tags, for the Language filter. none
            # tagged usually means the original language only
            "languages": list(parsed.get("languages") or []), "multi": bool(parsed.get("multi")),
            "repack": parsed.get("repack") or parsed.get("proper"),
            # torrent/usenet grab carriers (present only for Prowlarr hits) — the magnet/NZB
            # URL + protocol the grab hands to the shared torrent/usenet client.
            "download_url": hit.get("download_url"), "magnet_uri": hit.get("magnet_uri"),
            "protocol": hit.get("protocol"),
            "indexer_id": hit.get("indexer_id"), "guid": hit.get("guid"),
            "indexer_priority": hit.get("indexer_priority"),
            # Where the release LIVES, for sources whose magnet costs an extra fetch
            # (EXT.to). Without it every EXT.to hit rendered as "Result only" and had
            # nothing a grab could resolve from.
            "info_url": hit.get("info_url"), "magnet_id": hit.get("magnet_id"),
            # Per-source extras. No source has all of them - an indexer knows the
            # age and the grab count, Soulseek knows how many peers hold the file
            # and how contended they are, EXT.to knows what the film IS. The card
            # shows whichever of them the hit actually carries rather than pretending
            # every source answers the same questions.
            # (slots/queue/speed are already projected above for Soulseek)
            "published_at": hit.get("published_at"), "grabs": hit.get("grabs"),
            "peer_count": len(hit.get("users") or ()) or None,
            # Parsed IDENTITY, carried so a manual grab can prefill the identify
            # modal (Basic Search) instead of making you retype what the release
            # name already says. `source` above is the release source (WEB/BluRay),
            # so the release year lives under `year` and the show name under
            # `search_title` — same field names the Fresh Releases rows use, so one
            # modal reads both.
            "search_title": search_title(_parse_text(hit)),
            "year": parsed.get("year"), "air_date": parsed.get("air_date"),
            "season": parsed.get("season"), "season_end": parsed.get("season_end"),
            "episode": parsed.get("episode"),
            "episode_end": parsed.get("episode_end"),
            "is_season_pack": bool(parsed.get("is_season_pack")),
            "is_series_pack": bool(parsed.get("is_series_pack")),
        })
    # accepted first, then (in a pack search) the pack over single episodes,
    # then quality, custom formats, tie-breaks, availability, bigger file
    # (core/video/release_rank).
    results = sort_by_scope(results)
    for r in results:
        r.pop("_avail", None)
    # Keep every accepted release, but cap the greyed-out rejects — the structured
    # tv/movie search casts a wide net (whole-season noise) that our scope filter rejects,
    # so without a cap the list would be flooded with wrong-episode releases. A handful of
    # rejects stay visible (with their reason) for a deliberate manual override.
    accepted = [r for r in results if r["accepted"]]
    rejected = [r for r in results if not r["accepted"]]
    out = accepted[:40] + rejected[:15]
    if isinstance(census, dict) and census:
        for r in out:
            r["cover"] = _coverage(r, census)
    return out


def _fit_label(parsed, scope, fit) -> str:
    """the "why this rank" line for a pack search's shape (#2748)"""
    if scope == "series":
        return ("Complete series: what you searched for" if fit == 2 else
                "A season pack: below complete-series packs" if fit == 1 else
                "A single episode: below every pack")
    return ("Season pack: what you searched for" if fit == 2 else
            "Holds this season among others: below season packs" if fit == 1 else
            "A single episode: below season packs" if parsed.get("episode") is not None else
            "Not this season's pack")


def _manual_results(raw, profile, scope, want_season, want_episode, body) -> dict:
    """a manual search's results, without the releases that are named for
    another title (#2399).

    an indexer answering a season search casts a wide net: a tvsearch it can't
    match by id comes back with any show's season 1. those were listed as
    rejects, with this show's "you have 9 of 12" on them, and read like the
    shows you searched before. a release for another title is never this one,
    so it's left out and counted. typing the name a release uses in the box
    makes it a name for this title (#2234), so it shows again."""
    raw = list(raw or [])
    other = 0
    if body.get("tmdb_id") and not body.get("basic"):
        from core.video.quality_eval import names_other_title
        from core.video.release_parse import parse_release
        want, year = _want_titles(body), body.get("year")
        kept = []
        for hit in raw:
            if names_other_title(parse_release(_parse_text(hit)), want, year):
                other += 1
            else:
                kept.append(hit)
        raw = kept
    return {"results": _evaluate_hits(raw, profile, scope, want_season, want_episode,
                                      **_judge_kwargs(body, scope)),
            "other_titles": other}


def _same_show(download, title, media_id=None, media_source=None, year=None) -> bool:
    """is this download for the show being grabbed? a title is not a show: the
    office (2005) in flight made every episode of the office (2001) read as
    already downloading, and its grab was dropped (#2075). the ids decide when
    both sides name one in the same catalogue; else the title, and the year
    when both have it."""
    if str(download.get("title") or "") != str(title or ""):
        return False
    theirs = (str(download.get("media_source") or "").lower(), str(download.get("media_id") or ""))
    mine = (str(media_source or "").lower(), str(media_id if media_id is not None else ""))
    if all(theirs) and all(mine) and theirs[0] == mine[0]:
        return theirs[1] == mine[1]
    their_year, my_year = str(download.get("year") or "")[:4], str(year or "")[:4]
    if their_year.isdigit() and my_year.isdigit():
        return their_year == my_year
    return True


def _active_episode_keys(db, title, media_id=None, media_source=None, year=None) -> set:
    """(season, episode) pairs already downloading/queued for THIS show — for
    in-flight dedup so a grab/pack doesn't create a duplicate row for the same episode."""
    import json as _j
    keys = set()
    try:
        for d in (db.get_active_video_downloads() or []):
            if (str(d.get("kind") or "").lower() != "show"
                    or not _same_show(d, title, media_id, media_source, year)):
                continue
            ctx = d.get("search_ctx")
            if isinstance(ctx, str):
                try:
                    ctx = _j.loads(ctx)
                except (ValueError, TypeError):
                    ctx = {}
            ctx = ctx or {}
            if ctx.get("season") is not None and ctx.get("episode") is not None:
                keys.add((ctx["season"], ctx["episode"]))
    except Exception:
        return set()
    return keys


def _viewer() -> tuple:
    """(profile id or None, is admin) of the session making this call. the
    blueprint gate's flask.g first; outside a request, the admin."""
    from flask import g, has_request_context
    if not has_request_context():
        return 1, True
    pid = getattr(g, "profile_id", None)
    if pid is None:
        try:
            from core.profile_context import get_current_profile_id
            pid = get_current_profile_id()
        except Exception:  # noqa: BLE001 - no profile is nobody's, not the admin's
            pid = None
    try:
        pid = int(pid) if pid is not None else None
    except (TypeError, ValueError):
        pid = None
    return pid, bool(getattr(g, "is_admin", pid == 1))


def _grabber():
    """the profile a by-hand grab is recorded under."""
    return _viewer()[0]


def _member_scope():
    """None for an admin (every row), else the member's own profile id. a
    member with no profile sees nothing (-1 matches no row)."""
    pid, admin = _viewer()
    if admin:
        return None
    return pid if pid is not None else -1


def _visible_to_me(row) -> bool:
    scope = _member_scope()
    if scope is None:
        return True
    try:
        return row.get("profile_id") is not None and int(row["profile_id"]) == scope
    except (TypeError, ValueError):
        return False


def _may_cancel(row) -> bool:
    """an admin cancels anything, a member only a grab they started. an
    automatic grab has no owner, so it is the admin's (the music rule)."""
    from core.permissions import may_cancel_download
    pid, admin = _viewer()
    return may_cancel_download((row or {}).get("profile_id"), pid, admin)


def _cap_refusal(db, body, kind=None):
    """a kids profile's manual search, grab or title lookup, refused when
    the title is over its rating cap. a search that names no title can't be
    vouched for, so it is refused too. None when allowed (or no cap)."""
    from .kids import kind_visible, rating_capped, restricted_response, tmdb_title_allowed, video_cap
    cap = video_cap()
    if cap is None:
        return None
    body = body or {}
    raw = str(kind or body.get("kind") or body.get("scope") or "").lower()
    if raw == "youtube" or str(body.get("source") or "").lower() == "youtube":
        return None
    k = "movie" if raw == "movie" else "show"
    if not kind_visible(cap, k):
        return restricted_response(k)       # a kind this profile can't see at all
    if not rating_capped(cap, k):
        return None                         # this kind has no rating cap
    tmdb = _title_tmdb_for(db, k, body)
    if tmdb is None or not tmdb_title_allowed(db, k, tmdb, cap):
        return restricted_response()
    return None


def _search_ints(body):
    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None
    return _int(body.get("season")), _int(body.get("episode")), _int(body.get("season_end"))


def register_routes(bp):
    @bp.route("/downloads/config", methods=["GET"])
    def video_downloads_config():
        from . import get_video_db
        from core.video.download_config import load as load_source
        from core.settings import config_manager
        db = get_video_db()
        out = {k: db.get_setting(k) or "" for k in _PATH_KEYS}
        if not out["movies_path"]:        # migrate the legacy single transfer folder → Movies
            out["movies_path"] = db.get_setting("transfer_path") or ""
        out["download_path"] = config_manager.get(_SHARED_DOWNLOAD_KEY, "") or ""   # shared w/ music
        from core.video.library_roots import ADDITIONAL_KEYS, additional_paths
        out.update({key: additional_paths(db, key) for key in ADDITIONAL_KEYS})
        from core.video.library_roots import HOME_KEY
        out[HOME_KEY] = additional_paths(db, HOME_KEY)
        # the optional 4K libraries: a switch and a folder each, off by default
        from core.video.library_roots import FOUR_K_KEYS, _on
        for enabled, folder in FOUR_K_KEYS.values():
            out[enabled] = _on(db.get_setting(enabled))
            out[folder] = db.get_setting(folder) or ""
        out.update(load_source(db))   # download_mode + hybrid_order
        return jsonify(out)

    @bp.route("/downloads/config", methods=["POST"])
    def video_downloads_config_save():
        from . import get_video_db
        from core.video.download_config import save as save_source
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        from core.video.library_roots import ADDITIONAL_KEYS, FOUR_K_KEYS, HOME_KEY, home_paths, normalize_paths
        import json
        folders_before = {k: db.get_setting(k) for k in
                          (*_PATH_KEYS, *ADDITIONAL_KEYS, *(x for pair in FOUR_K_KEYS.values() for x in pair))}
        try:
            extras = {key: normalize_paths(body[key]) for key in (*ADDITIONAL_KEYS, HOME_KEY) if key in body}
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        home_before = home_paths(db)
        for key, paths in extras.items():
            db.set_setting(key, json.dumps(paths))
        if HOME_KEY in extras and extras[HOME_KEY] != home_before:
            # a home video folder added is read now, not at the next scan
            from core.video import home_videos
            home_videos.scan_async(db)
        for key in _PATH_KEYS:
            if key in body:
                db.set_setting(key, (str(body.get(key) or "")).strip())
        from core.video.library_roots import FOUR_K_KEYS
        for enabled, folder in FOUR_K_KEYS.values():
            if enabled in body:
                db.set_setting(enabled, "1" if body.get(enabled) in (True, 1, "1", "true") else "0")
            if folder in body:
                db.set_setting(folder, (str(body.get(folder) or "")).strip())
        if "download_path" in body:   # SHARED with music — write the same config key
            from core.settings import config_manager
            config_manager.set(_SHARED_DOWNLOAD_KEY, (str(body.get("download_path") or "")).strip())
        save_source(db, body)         # download_mode + hybrid_order (validated)
        # a library folder really changed: which library each file sits in
        # follows (#2501). the page posts every key each save, so compare
        if any(db.get_setting(k) != was for k, was in folders_before.items()):
            from core.video.libraries import attribute_files
            attribute_files(db)
        # an anime library that just got its folder starts with the settings
        # anime was using (once)
        from core.video.libraries import copy_anime_settings
        copy_anime_settings(db)
        return jsonify({"status": "saved"})

    # ── import lists (arr-parity P6). Nested under /downloads/config so the
    #    blueprint's write-admin gate covers mutations automatically. ─────────
    @bp.route("/downloads/config/import-lists", methods=["GET"])
    def video_import_lists_get():
        from core.video.import_lists import load_lists

        from . import get_video_db
        return jsonify({"lists": load_lists(get_video_db())})

    @bp.route("/downloads/config/import-lists", methods=["POST"])
    def video_import_lists_save():
        from core.video.import_lists import save_list

        from . import get_video_db
        entry = save_list(get_video_db(), request.get_json(silent=True) or {})
        if not entry:
            return jsonify({"success": False,
                            "error": "A list needs a valid source (and a list id/ref)."}), 400
        return jsonify({"success": True, **entry})

    @bp.route("/downloads/config/import-lists/<int:list_id>", methods=["DELETE"])
    def video_import_lists_delete(list_id):
        from core.video.import_lists import delete_list

        from . import get_video_db
        if not delete_list(get_video_db(), list_id):
            return jsonify({"success": False, "error": "Unknown list."}), 404
        return jsonify({"success": True})

    # ── mass rename (arr-parity P7). Under /organization so the blueprint's
    #    admin gate covers it (renaming the library is management). ───────────
    @bp.route("/organization/rename/preview", methods=["GET"])
    def video_rename_preview():
        """Kick off (or report) the background rename preview. Scanning a big
        library resolves every stored path against the filesystem, which is too
        slow to block the request — so it runs on a worker and the UI polls this.
        Returns {success, ready, done, total, entries?, unresolved?, held?, error?}."""
        from core.video.mass_rename import start_preview
        st = start_preview()
        # If a fresh result is already sitting there, hand it straight back.
        ready = (not st["running"]) and (st["result"] is not None or st["error"])
        out = {"success": True, "ready": bool(ready),
               "done": st["done"], "total": st["total"]}
        if st["error"]:
            out.update(success=False, error=st["error"])
        elif ready and st["result"]:
            out.update(st["result"])
        return jsonify(out)

    @bp.route("/organization/rename/preview/status", methods=["GET"])
    def video_rename_preview_status():
        """Poll the in-flight preview without starting a new one."""
        from core.video.mass_rename import preview_state
        st = preview_state()
        ready = (not st["running"]) and (st["result"] is not None or st["error"])
        out = {"success": True, "ready": bool(ready),
               "running": st["running"], "done": st["done"], "total": st["total"]}
        if st["error"]:
            out.update(success=False, error=st["error"])
        elif ready and st["result"]:
            out.update(st["result"])
        return jsonify(out)

    @bp.route("/organization/rename/apply", methods=["POST"])
    def video_rename_apply():
        """Apply renames from a fresh preview. Body: {keys?: [...]} — omitted
        keys means everything the preview found."""
        from core.video.mass_rename import apply as apply_renames
        body = request.get_json(silent=True) or {}
        res = apply_renames(body.get("keys"))
        if res.get("status") == "skipped":
            return jsonify({"success": False, "error": "A rename run is already in progress."}), 409
        return jsonify({"success": True, **res})

    # ── the recycle bin, browsable (Aug 27 — parity with the music side's
    #    deleted-files manager: list / restore / purge / bulk) ──
    @bp.route("/downloads/recycle", methods=["GET"])
    def video_downloads_recycle():
        from core.video import recycle as _recycle
        from core.video.organization import load as _org_load

        from . import get_video_db
        db = get_video_db()
        settings = _org_load(db)
        items = _recycle.list_entries(settings, db)
        return jsonify({
            "success": True,
            "items": items,
            "total_size": sum(i.get("size") or 0 for i in items),
            "keep_days": int(settings.get("recycle_keep_days") or 7),
            "recycle_enabled": bool(settings.get("recycle_deletes", True)),
        })

    @bp.route("/downloads/recycle/restore", methods=["POST"])
    def video_downloads_recycle_restore():
        """Body: {trash_dir, name} for one entry, or {all: true}."""
        from core.video import recycle as _recycle
        from core.video.organization import load as _org_load

        from . import get_video_db
        db = get_video_db()
        settings = _org_load(db)
        body = request.get_json(silent=True) or {}
        if body.get("all"):
            restored = 0
            failed = 0
            for entry in _recycle.list_entries(settings, db):
                res = _recycle.restore_entry(entry["trash_dir"], entry["name"], settings, db)
                if res.get("success"):
                    restored += 1
                else:
                    failed += 1
            return jsonify({"success": failed == 0, "restored": restored, "failed": failed})
        res = _recycle.restore_entry(body.get("trash_dir"), body.get("name"), settings, db)
        return jsonify(res), (200 if res.get("success") else 400)

    @bp.route("/downloads/recycle/purge", methods=["POST"])
    def video_downloads_recycle_purge():
        """Body: {trash_dir, name} for one entry, or {all: true} to empty."""
        from core.video import recycle as _recycle
        from core.video.organization import load as _org_load

        from . import get_video_db
        db = get_video_db()
        settings = _org_load(db)
        body = request.get_json(silent=True) or {}
        if body.get("all"):
            purged = 0
            for entry in _recycle.list_entries(settings, db):
                if _recycle.purge_entry(entry["trash_dir"], entry["name"], settings, db).get("success"):
                    purged += 1
            return jsonify({"success": True, "purged": purged})
        res = _recycle.purge_entry(body.get("trash_dir"), body.get("name"), settings, db)
        return jsonify(res), (200 if res.get("success") else 400)

    @bp.route("/downloads/blocklist", methods=["GET"])
    def video_downloads_blocklist():
        """The release blocklist — exact remote files that will never be re-picked."""
        from . import get_video_db
        return jsonify({"success": True, "items": get_video_db().list_video_blocklist()})

    @bp.route("/downloads/blocklist", methods=["POST"])
    def video_downloads_blocklist_add():
        """Manually block a release. Body: {download_id} (a failed queue row),
        {history_id} (a history row), or raw {username, filename, ...}."""
        from . import get_video_db
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        row = None
        if body.get("download_id"):
            dl = db.get_video_download(body["download_id"])
            if dl:
                import json as _j
                try:
                    ctx = _j.loads(dl.get("search_ctx") or "{}") or {}
                except (ValueError, TypeError):
                    ctx = {}
                row = {"kind": dl.get("kind"), "title": dl.get("title"),
                       "media_id": dl.get("media_id"), "media_source": dl.get("media_source"),
                       "season_number": ctx.get("season"), "episode_number": ctx.get("episode"),
                       "username": dl.get("username"), "filename": dl.get("filename"),
                       "release_title": dl.get("release_title"),
                       "reason": body.get("reason") or dl.get("error") or "Blocked by user"}
        elif body.get("history_id"):
            h = db.download_history_detail(body["history_id"])
            if h:
                row = {"kind": h.get("kind"), "title": h.get("title"),
                       "media_id": h.get("media_id"), "media_source": h.get("media_source"),
                       "season_number": h.get("season_number"), "episode_number": h.get("episode_number"),
                       "username": h.get("username"), "filename": h.get("filename"),
                       "release_title": h.get("release_title"),
                       "reason": body.get("reason") or h.get("error") or "Blocked by user"}
        elif body.get("username") and body.get("filename"):
            row = {k: body.get(k) for k in ("kind", "title", "media_id", "media_source",
                                            "season_number", "episode_number", "username",
                                            "filename", "release_title", "reason")}
            row.setdefault("reason", "Blocked by user")
        # scope='source' → block the whole UPLOADER (peer), so every future search skips
        # them, not just this one file (Boulder: 'blacklist a source on a completed download').
        if str(body.get("scope") or "").lower() == "source":
            username = (row or {}).get("username") or body.get("username")
            if not username:
                return jsonify({"success": False, "error": "That row has no uploader to block."}), 400
            rid = db.block_video_source(username, reason=body.get("reason") or "Uploader blocked")
            return jsonify({"success": bool(rid), "id": rid, "scope": "source", "username": username})
        if not row or not row.get("username") or not row.get("filename"):
            return jsonify({"success": False,
                            "error": "That row has no release to block."}), 400
        rid = db.add_video_blocklist(row)
        return jsonify({"success": bool(rid), "id": rid})

    @bp.route("/downloads/blocklist/retry-failed", methods=["POST"])
    def video_downloads_block_retry_failed():
        """Block every failed row's release and grab the next one for each,
        searched one title at a time in the background (admin, like a block)."""
        from . import get_video_db
        from core.video.download_monitor import block_and_retry_failed, ensure_started
        res = block_and_retry_failed(get_video_db())
        ensure_started(get_video_db)
        return jsonify({"ok": True, **res})

    @bp.route("/downloads/blocklist/<int:row_id>", methods=["DELETE"])
    def video_downloads_blocklist_remove(row_id):
        from . import get_video_db
        return jsonify({"success": get_video_db().remove_video_blocklist(row_id)})

    @bp.route("/downloads/blocklist/clear", methods=["POST"])
    def video_downloads_blocklist_clear():
        from . import get_video_db
        return jsonify({"success": True, "removed": get_video_db().clear_video_blocklist()})

    # ── the grab guards (#2838, core/video/acq_guard.py) ─────────────────────
    @bp.route("/downloads/guard", methods=["GET"])
    def video_downloads_guard():
        """the breaker's pause, each wished item's attempts (stopped ones say
        why), and the finished downloads parked for an import retry"""
        from . import get_video_db
        from core.video import acq_guard
        return jsonify({"success": True, **acq_guard.overview(get_video_db())})

    @bp.route("/downloads/guard/resume", methods=["POST"])
    def video_downloads_guard_resume():
        """automatic video grabs start again after the breaker paused them"""
        from . import get_video_db
        from core.video import acq_guard
        acq_guard.resume(get_video_db())
        return jsonify({"success": True})

    @bp.route("/downloads/guard/blocklist", methods=["GET"])
    def video_downloads_guard_blocklist():
        """the releases already grabbed for one wished item (?wish_key=)"""
        from . import get_video_db
        from core.video import acq_guard
        key = str(request.args.get("wish_key") or "").strip()
        if not key:
            return jsonify({"success": False, "error": "wish_key is required"}), 400
        return jsonify({"success": True, "items": acq_guard.wish_blocklist(get_video_db(), key)})

    @bp.route("/downloads/guard/reset", methods=["POST"])
    def video_downloads_guard_reset():
        """a fresh attempt budget for one wished item. Body: {wish_key,
        clear_blocklist?} (clear_blocklist also lets it grab the releases
        it already tried)"""
        from . import get_video_db
        from core.video import acq_guard
        body = request.get_json(silent=True) or {}
        key = str(body.get("wish_key") or "").strip()
        if not key:
            return jsonify({"success": False, "error": "wish_key is required"}), 400
        acq_guard.reset(get_video_db(), [key], clear_blocklist=bool(body.get("clear_blocklist")))
        return jsonify({"success": True})

    @bp.route("/downloads/history", methods=["GET"])
    def video_downloads_history():
        """Paged permanent history of grabs (movies + episodes + YouTube). ?kind=
        movie|show|youtube, ?search=, ?outcome=, ?page=, ?limit=. Always returns counts."""
        from . import get_video_db
        try:
            db = get_video_db()
            kind = request.args.get("kind")
            # a member sees the grabs they started, the admin everyone's
            mine = _member_scope()
            res = db.query_download_history(
                kind=kind if kind in ("movie", "show", "youtube") else None,
                search=request.args.get("search", ""),
                outcome=request.args.get("outcome") or None,
                page=request.args.get("page", 1), limit=request.args.get("limit", 40),
                profile_id=mine)
            return jsonify({"success": True, "counts": db.download_history_counts(profile_id=mine),
                            **res})
        except Exception:
            logger.exception("Failed to list video download history")
            return jsonify({"success": False, "error": "Failed to load history"}), 500

    @bp.route("/downloads/history/<int:history_id>", methods=["GET"])
    def video_downloads_history_detail(history_id):
        from . import get_video_db
        d = get_video_db().download_history_detail(history_id)
        if not d or not _visible_to_me(d):
            return jsonify({"success": False, "error": "not found"}), 404
        return jsonify({"success": True, "item": d})

    @bp.route("/downloads/history/<int:history_id>", methods=["DELETE"])
    def video_downloads_history_delete(history_id):
        """Forget one grab — the 'Re-download' action. Removing its history row lets the
        scans re-add + re-grab it (useful after you've deleted the file)."""
        from . import get_video_db
        return jsonify({"success": get_video_db().delete_download_history(history_id)})

    @bp.route("/downloads/history/clear", methods=["POST"])
    def video_downloads_history_clear():
        """Clear the permanent history (all, or one kind via {kind})."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        n = get_video_db().clear_download_history(kind=body.get("kind"))
        return jsonify({"success": True, "removed": n})

    @bp.route("/downloads/meta/<kind>/<int:tmdb_id>", methods=["GET"])
    def video_download_meta(kind, tmdb_id):
        """Lazy TMDB detail for a download's expand drawer (logo, cast w/ photos, trailer,
        where-to-watch, rating/runtime/genres…), keyed by the grabbed title's TMDB id.
        Best-effort — the drawer still shows the download facts without it."""
        if kind not in ("movie", "show"):
            return jsonify({}), 400
        from . import get_video_db
        refused = _cap_refusal(get_video_db(), {"tmdb_id": tmdb_id}, kind=kind)
        if refused:
            return refused
        try:
            from core.video.enrichment.engine import get_video_enrichment_engine
            d = get_video_enrichment_engine().tmdb_full_detail(kind, tmdb_id) or {}
            if not d:
                return jsonify({})
            extras = d.get("_extras") or {}
            tr = extras.get("trailer") or {}
            director = next((c.get("name") for c in (d.get("crew") or [])
                             if (c.get("job") or "").lower() in ("director", "creator")), None)
            # episode-specific detail (still + that episode's own title/overview/air date) when a
            # specific episode is downloading — more relevant than the show synopsis.
            episode = None
            sn, en = request.args.get("season"), request.args.get("episode")
            if kind == "show" and sn and en:
                try:
                    season = get_video_enrichment_engine().tmdb_season(tmdb_id, int(sn)) or {}
                    ep = next((e for e in (season.get("episodes") or [])
                               if str(e.get("episode_number")) == str(int(en))), None)
                    if ep:
                        episode = {"season": int(sn), "episode": int(en), "title": ep.get("title"),
                                   "overview": ep.get("overview"), "air_date": ep.get("air_date"),
                                   "still_url": ep.get("still_url")}
                except (ValueError, TypeError):
                    pass
            return jsonify({
                "title": d.get("title"), "overview": d.get("overview"), "tagline": d.get("tagline"),
                "backdrop_url": d.get("backdrop_url"), "logo": d.get("logo"),
                "genres": d.get("genres") or [], "rating": d.get("rating"),
                "runtime_minutes": d.get("runtime_minutes"), "year": d.get("year"),
                "network": d.get("network"), "studio": d.get("studio"),
                "status": d.get("status"), "director": director, "episode": episode,
                "cast": [{"name": c.get("name"), "character": c.get("character"), "photo": c.get("photo")}
                         for c in (d.get("cast") or [])[:10]],
                "trailer_url": ("https://www.youtube.com/watch?v=" + tr["key"]) if tr.get("key") else None,
                "providers": (extras.get("providers") or [])[:6],
                "providers_link": extras.get("providers_link"),
            })
        except Exception:
            logger.exception("download meta failed for %s %s", kind, tmdb_id)
            return jsonify({})

    @bp.route("/downloads/yt-meta/<video_id>", methods=["GET"])
    def video_download_yt_meta(video_id):
        """Cached extra detail for a YouTube download's drawer (duration / views / thumbnail)."""
        from . import get_video_db
        try:
            return jsonify(get_video_db().youtube_video_detail(video_id) or {})
        except Exception:
            logger.exception("yt meta failed for %s", video_id)
            return jsonify({})

    @bp.route("/downloads/quality", methods=["GET"])
    def video_quality_profile():
        from . import get_video_db
        from core.video.quality_profile import load
        return jsonify(load(get_video_db()))

    @bp.route("/downloads/quality", methods=["POST"])
    def video_quality_profile_save():
        from . import get_video_db
        from core.video.quality_profile import save
        body = request.get_json(silent=True) or {}
        return jsonify(save(get_video_db(), body))

    # ── named quality profiles (per-title assignment; arr-parity P2) ─────────
    @bp.route("/downloads/quality/for", methods=["GET"])
    def video_quality_for_title():
        """The profile a title is searched and grabbed under, for the Get /
        Manual search modals: its own assignment (library row, the modal's
        earlier pick, its wishlist rows), else its kind's default, else the
        Default. A member picks from their rows for it: an anime show's are
        anime's. Query: kind/scope, media_id, media_source, tmdb_id."""
        from . import get_video_db
        from core.video.quality_profile import kind_default_id, list_profiles
        db = get_video_db()
        src = request.args.to_dict()
        scope = str(src.get("scope") or src.get("kind") or "movie").lower()
        kind = "movie" if scope == "movie" else "show"
        own = None
        library_id, tmdb = _title_keys(src)
        if library_id or tmdb:
            try:
                own = db.quality_profile_id_for(
                    kind, tmdb_id=int(tmdb) if tmdb else None,
                    library_id=int(library_id) if library_id else None)
            except (TypeError, ValueError):
                own = None
        profile, pid = _profile_for_request(db, src)
        from . import access
        if access.is_admin():
            profiles = [{"id": p["id"], "name": p["name"]} for p in list_profiles(db)]
        else:
            # a member picks only from what they may have for this kind (an
            # anime show: anime's), and the title's own pick is the
            # household's, not theirs to change
            held = _held_kind(db, kind, src)
            tmdb = _title_tmdb_for(db, kind, src) if held == "anime" else None
            profiles = [{"id": q["id"], "name": q["name"], "asks": q["asks"], "tags": q["tags"]}
                        for q in access.allowed_qualities(db, held, tmdb)]
        return jsonify({
            "kind": kind, "profile_id": int(pid or 0), "profile": profile,
            "assigned": bool(own), "kind_default_id": int(kind_default_id(db, kind) or 0),
            "profiles": profiles, "member": not access.is_admin(),
            **_title_library_info(db, kind, src),
        })

    @bp.route("/downloads/quality/copies", methods=["POST"])
    def video_library_copy_add():
        """Want a second copy of a movie in another library (#2029): the same
        film in Movies and Movies 4K, neither replacing the other. Its own
        wishlist row there, judged by that library's default profile (or
        quality_profile_id). Body: media_id, media_source, tmdb_id,
        library_id, title, year?, poster_url?, quality_profile_id?."""
        from . import get_video_db
        from core.profile_context import get_current_profile_id
        from core.video.libraries import add_copy
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        tmdb = _title_tmdb_for(db, "movie", body)
        if not tmdb:
            return jsonify({"success": False, "error": "The title has no TMDB id"}), 400
        own = _library_for(db, "movie", {**body, "video_library_id": None}) or {}
        try:
            if own.get("id") and int(body.get("library_id") or 0) == own["id"]:
                return jsonify({"success": False,
                                "error": "That's the library this title already files into"}), 400
            lib = add_copy(db, "movie", tmdb, body.get("library_id"), title=body.get("title"),
                           year=body.get("year"), poster_url=body.get("poster_url"),
                           profile_id=int(get_current_profile_id() or 1),
                           quality_profile_id=body.get("quality_profile_id"))
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        except (TypeError, ValueError) as e:
            return jsonify({"success": False, "error": str(e)}), 400
        logger.info("movie %s: a copy wanted in %s", tmdb, lib["name"])
        return jsonify({"success": True, **_title_library_info(db, "movie", body)})

    @bp.route("/downloads/quality/copies", methods=["DELETE"])
    def video_library_copy_remove():
        """Stop wanting a movie's copy in a library (#2029). Its wishlist row
        goes; a file already there stays. Body: media_id, media_source,
        tmdb_id, library_id."""
        from . import get_video_db
        from core.video.libraries import remove_copy
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        tmdb = _title_tmdb_for(db, "movie", body)
        if not tmdb or not remove_copy(db, "movie", tmdb, body.get("library_id")):
            return jsonify({"success": False, "error": "No such copy"}), 404
        return jsonify({"success": True, **_title_library_info(db, "movie", body)})

    @bp.route("/downloads/quality/library", methods=["POST"])
    def video_library_choose_for_title():
        """Pick the video library (#2029) a title files into, from the Get /
        Manual search modal or its page; library_id 0 = back to the rules and
        the default. Body: kind/scope, media_id, media_source, tmdb_id,
        library_id."""
        from . import get_video_db
        from core.video.libraries import assign_title
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or body.get("kind") or "movie").lower()
        kind = "movie" if scope == "movie" else "show"
        tmdb = _title_tmdb_for(db, kind, body)
        if not tmdb:
            return jsonify({"success": False, "error": "The title has no TMDB id to keep the pick on"}), 400
        try:
            assign_title(db, kind, tmdb, body.get("library_id"))
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        return jsonify({"success": True, **_title_library_info(db, kind, body)})

    @bp.route("/downloads/quality/choose", methods=["POST"])
    def video_quality_choose_for_title():
        """Make a profile the title's own from the Get / Manual search modal
        (Seadog's request): judged by it now, kept on its wishlist rows, set
        on its library row, or remembered until it lands. profile_id 0 = back
        to the default. Body: kind/scope, media_id, media_source, tmdb_id,
        profile_id."""
        from . import get_video_db
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or body.get("kind") or "movie").lower()
        kind = "movie" if scope == "movie" else "show"
        try:
            pid = int(body.get("profile_id") or 0)
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "profile_id must be a number"}), 400
        if pid and not db.get_named_quality_profile(pid):
            return jsonify({"success": False, "error": "No such quality profile"}), 404
        library_id, tmdb = _title_keys(body)
        if not tmdb and library_id:
            ident = db.search_ids_for(kind, library_id=int(library_id)) or {}
            tmdb = ident.get("tmdb_id")
        try:
            if tmdb:
                ok = db.set_title_profile_choice(kind, int(tmdb), pid or None)
            elif library_id:
                ok = db.set_title_quality_profile(kind, int(library_id), pid or None)
            else:
                return jsonify({"success": False, "error": "The title has no id to keep the choice on"}), 400
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "Bad title id"}), 400
        if not ok:
            return jsonify({"success": False, "error": "Could not save the choice"}), 500
        profile, resolved = _profile_for_request(db, body | {"quality_profile_id": None})
        return jsonify({"success": True, "profile_id": int(resolved or 0), "profile": profile})

    @bp.route("/downloads/quality/defaults", methods=["GET"])
    def video_quality_kind_defaults():
        """{'movie': id, 'show': id}: the profile each kind of new title gets
        when nothing assigns one (0 = the Default)."""
        from . import get_video_db
        from core.video.quality_profile import kind_defaults
        return jsonify(kind_defaults(get_video_db()))

    @bp.route("/downloads/quality/defaults", methods=["POST"])
    def video_quality_kind_defaults_save():
        """Body: {kind: 'movie'|'show', profile_id}."""
        from . import get_video_db
        from core.video.quality_profile import set_kind_default
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(set_kind_default(get_video_db(), body.get("kind"), body.get("profile_id")))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @bp.route("/downloads/quality/profiles", methods=["GET"])
    def video_quality_profiles_list():
        """Every selectable profile, Default (id 0) first, with what each is
        for (media_type: movie, tv, anime, null = both) and its tags (4k, extended).
        Admins get the full profiles; a member gets only the ones they may
        pick (?kind=movie|show|anime for one kind; every kind they have,
        anime while the anime rows count), names and tags, never the blobs
        (#2168, S23)."""
        from . import access, get_video_db
        from core.video.quality_profile import list_profiles, quality_options
        db = get_video_db()
        if access.is_admin():
            meta = {o["id"]: o for o in quality_options(db)}
            return jsonify({"profiles": [
                {**p, "media_type": (meta.get(p["id"]) or {}).get("media_type"),
                 "tags": (meta.get(p["id"]) or {}).get("tags", [])} for p in list_profiles(db)]})
        anime = access.anime_live()
        asked = request.args.get("kind")
        one = access.title_kind(asked) or ("anime" if access.row_for(asked) == "anime" else None)
        if one == "anime" and not anime:
            one = "show"
        kinds = [one] if one else ["movie", "show"] + (["anime"] if anime else [])
        out, seen = [], set()
        for k in kinds:
            for q in access.allowed_qualities(db, k):
                if q["id"] in seen:
                    continue
                seen.add(q["id"])
                out.append({"id": q["id"], "name": q["name"], "tags": q["tags"]})
        return jsonify({"profiles": out})

    @bp.route("/downloads/quality/profiles/<int:profile_id>/media-type", methods=["PUT"])
    def video_quality_profile_media_type(profile_id):
        """What a named profile is for (#2168): {"media_type": "movie" | "tv" |
        "anime" | null (both)}. Default (id 0) is always both. anime only
        while there is an anime library (the anime folder is set): nothing
        else could use it."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        if profile_id <= 0:
            return jsonify({"success": False, "error": "The Default profile is for both."}), 400
        db = get_video_db()
        if not db.get_named_quality_profile(profile_id):
            return jsonify({"success": False, "error": "No such quality profile"}), 404
        if body.get("media_type") == "anime" and not db.anime_side_on():
            return jsonify({"success": False,
                            "error": "Anime needs an anime library. Set the anime folder first."}), 400
        try:
            ok = db.set_named_quality_profile_media_type(profile_id, body.get("media_type"))
        except ValueError:
            return jsonify({"success": False, "error": "media_type is movie, tv, anime or both"}), 400
        if not ok:
            return jsonify({"success": False, "error": "Could not save it"}), 500
        return jsonify({"success": True, "id": profile_id,
                        "media_type": db.get_named_quality_profile(profile_id).get("media_type")})

    @bp.route("/downloads/quality/profiles", methods=["POST"])
    def video_quality_profiles_save():
        """Create (no id) or update (id) a named profile; id 0 = the Default."""
        from . import get_video_db
        from core.video.quality_profile import save_named
        body = request.get_json(silent=True) or {}
        entry = save_named(get_video_db(), body.get("id"), body.get("name"), body.get("profile"))
        return jsonify({"success": True, **entry})

    @bp.route("/downloads/quality/profiles/<int:profile_id>", methods=["DELETE"])
    def video_quality_profiles_delete(profile_id):
        """Remove a named profile. Titles pointing at it fall back to Default."""
        from . import get_video_db
        from core.video.quality_profile import delete_named
        if not delete_named(get_video_db(), profile_id):
            return jsonify({"success": False, "error": "Unknown profile (Default can't be deleted)."}), 404
        return jsonify({"success": True})

    # ── custom formats (scored release matchers; arr-parity P3) ──────────────
    @bp.route("/downloads/quality/formats", methods=["GET"])
    def video_custom_formats_list():
        from core.video.custom_formats import load_formats

        from . import get_video_db
        return jsonify({"formats": load_formats(get_video_db())})

    @bp.route("/downloads/quality/formats", methods=["POST"])
    def video_custom_formats_save():
        """Create (no id) or update a format:
        {id?, name, include: [term|/regex/], exclude: [...], score}."""
        from core.video.custom_formats import save_format

        from . import get_video_db
        f = save_format(get_video_db(), request.get_json(silent=True) or {})
        if not f:
            return jsonify({"success": False,
                            "error": "A format needs a name and at least one term."}), 400
        return jsonify({"success": True, **f})

    @bp.route("/downloads/quality/formats/<int:format_id>", methods=["DELETE"])
    def video_custom_formats_delete(format_id):
        from core.video.custom_formats import delete_format

        from . import get_video_db
        if not delete_format(get_video_db(), format_id):
            return jsonify({"success": False, "error": "Unknown format."}), 404
        return jsonify({"success": True})

    @bp.route("/detail/<kind>/<int:library_id>/quality-profile", methods=["PUT"])
    def video_title_quality_profile(kind, library_id):
        """Assign a quality profile to an owned movie/show (0/null = Default).
        The title's wishlist rows follow so in-flight wishes are judged the
        same way."""
        from . import get_video_db
        if kind not in ("movie", "show"):
            return jsonify({"success": False, "error": "kind must be movie|show"}), 400
        body = request.get_json(silent=True) or {}
        ok = get_video_db().set_title_quality_profile(kind, library_id, body.get("profile_id"))
        if not ok:
            return jsonify({"success": False, "error": "Title not found."}), 404
        return jsonify({"success": True})

    @bp.route("/detail/show/<int:library_id>/series-type", methods=["PUT"])
    def video_show_series_type(library_id):
        """Set a show's series type (P8): standard | daily | anime. Drives how the
        drain queries for its episodes (SxxExx vs air date vs absolute number)."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        st = str(body.get("series_type") or "").strip().lower()
        if st not in ("standard", "daily", "anime"):
            return jsonify({"success": False, "error": "series_type must be standard|daily|anime"}), 400
        if not get_video_db().set_show_series_type(library_id, st):
            return jsonify({"success": False, "error": "Show not found."}), 404
        return jsonify({"success": True})

    @bp.route("/organization", methods=["GET"])
    def video_organization():
        """The library-organisation settings: naming templates + post-process toggles."""
        from . import get_video_db
        from core.video.organization import load
        # the libraries' own templates ride along for the renderers (#2466);
        # the Naming page edits only its own, so they don't come back on save
        return jsonify({k: v for k, v in load(get_video_db()).items() if not k.startswith("_")})

    @bp.route("/organization", methods=["POST"])
    def video_organization_save():
        from . import get_video_db
        from core.video.organization import save
        body = request.get_json(silent=True) or {}
        return jsonify(save(get_video_db(), body))

    @bp.route("/organization/hardlinks", methods=["GET"])
    def video_organization_hardlinks():
        """what the last torrent import did: hardlinked, or copied and why (#2763)"""
        from . import get_video_db
        from core.video.hardlinks import last_result
        return jsonify({"success": True, "last": last_result(get_video_db())})

    @bp.route("/organization/hardlinks/check", methods=["POST"])
    def video_organization_hardlinks_check():
        """make a real hardlink from each download folder into each library
        folder and report it (#2763). Body: {download_dir?} adds a folder to
        test, as SoulSync sees it"""
        from . import get_video_db
        from core.video import hardlinks
        db = get_video_db()
        body = request.get_json(silent=True) or {}
        downloads = [body.get("download_dir")] if body.get("download_dir") else []
        last = hardlinks.last_result(db) or {}
        downloads.append(last.get("download_dir"))
        downloads.extend(_hardlink_download_dirs())
        pairs = hardlinks.pairs_to_check(downloads, _hardlink_library_dirs(db))
        if not pairs:
            return jsonify({"success": False, "results": [],
                            "error": "No download folder to test yet. Type the folder your torrent "
                                     "client saves to (as SoulSync sees it), or import a torrent first."})
        results = [hardlinks.check(d, lib) for d, lib in pairs]
        ok = all(r["ok"] for r in results)
        if ok:
            # every folder links: the copied-not-linked warning clears
            hardlinks.remember_check(db, results[0])
        return jsonify({"success": True, "ok": ok, "results": results})

    @bp.route("/downloads/evaluate", methods=["POST"])
    def video_quality_evaluate():
        """Judge a video file the user already owns against their quality profile —
        powers the Download modal's 'In your library · … (below your target)' line.
        Body: {"file": {resolution, video_codec, …}}."""
        from . import get_video_db
        from core.video.quality_eval import evaluate_owned
        from core.video.quality_profile import load
        body = request.get_json(silent=True) or {}
        profile = load(get_video_db())
        return jsonify(evaluate_owned(body.get("file"), profile))

    @bp.route("/downloads/fresh-releases", methods=["GET"])
    def video_downloads_fresh_releases():
        """The stored Fresh Releases board for Search -> Fresh Releases.

        Reads the LAST SNAPSHOT rather than the network, so opening the tab is
        instant. The board (and each release's matched detail facts) is produced
        by the ``video_extto_fresh_refresh`` automation or the tab's Refresh
        button — both call core.video.extto_board.refresh_board.

        This used to pull the homepage inline on every open, which meant sitting
        through a Cloudflare challenge to look at a list, and made per-release
        matching impossible: each release's detail page is its own challenge, and
        a bad minute on ext.to costs 40 seconds a page.

        Still browse-only. Grabbing goes through the identify modal, which is
        where the user says what a release actually is.
        """
        from . import get_video_db
        from core.video.extto_board import load_board

        board = load_board(get_video_db())
        if not board.get("fetched_at"):
            from core.video.extto_search import is_configured
            return jsonify({
                "success": False, "source": "EXT.to", "sections": {}, "fetched_at": None,
                "error": ("Fresh Releases requires FlareSolverr — set flaresolverr.url."
                          if not is_configured() else
                          "No board yet — hit Refresh, or schedule the "
                          "'Refresh Fresh Releases' automation."),
            })
        return jsonify({"success": True, "source": board.get("source") or "EXT.to",
                        "sections": board.get("sections") or {},
                        "total": board.get("total") or 0,
                        "fetched_at": board.get("fetched_at")})

    @bp.route("/downloads/detail", methods=["GET"])
    def video_downloads_release_detail():
        """The facts behind ONE Basic Search hit, for its expanded card.

        Cache-first by default: the hourly Fresh Releases refresh has already
        matched everything recent, so most EXT.to hits are answered instantly with
        no network at all. ``fetch=1`` allows a live lookup for a miss - that is one
        Cloudflare-challenged page, so it happens when a card is actually opened,
        never while drawing a list of 25.

        Only EXT.to can answer this. A Prowlarr indexer states an age and a grab
        count and nothing else; Soulseek states peers and queues. Their cards are
        built from what the search already returned, so they never come here.
        """
        from . import get_video_db
        from core.video.extto_detail import fetch_detail, is_extto_url
        from .kids import restricted_response, video_cap

        # a release page names no title the rating cap can check
        if video_cap() is not None:
            return restricted_response()
        url = request.args.get("url") or ""
        if not is_extto_url(url):
            return jsonify({"success": False, "error": "Not an EXT.to release page."}), 400

        from core.video.extto_board import _cached_detail
        cached = _cached_detail(get_video_db(), url)
        if cached is not None:
            return jsonify({"success": True, "detail": cached, "cached": True})
        if request.args.get("fetch") not in ("1", "true", "yes"):
            return jsonify({"success": False, "pending": True,
                            "error": "Not matched yet."}), 200

        res = fetch_detail(url)
        if not res.get("ok"):
            return jsonify({"success": False, "error": res.get("error")}), 200
        try:    # remember it, so the board and every later card get it free
            get_video_db().extto_detail_store(url, res["detail"])
        except Exception:   # noqa: BLE001 - failing to cache costs a refetch, nothing more
            logger.exception("could not cache EXT.to detail for %s", url)
        return jsonify({"success": True, "detail": res["detail"], "cached": False})

    @bp.route("/downloads/fresh-releases/refresh", methods=["POST"])
    def video_downloads_fresh_releases_refresh():
        """Refresh the board NOW — the tab's Refresh button.

        Identical work to the hourly automation (same function), so a manual and
        a scheduled refresh leave identical state. Matched releases are cached by
        release, so this is only slow when there is genuinely new material.
        """
        from . import get_video_db
        from core.video.extto_board import load_board, refresh_board

        res = refresh_board(get_video_db())
        if res.get("status") == "skipped" and res.get("reason") == "already_running":
            return jsonify({"success": False, "running": True,
                            "error": "A refresh is already running."}), 409
        if not res.get("ok"):
            return jsonify({"success": False,
                            "error": res.get("error") or "The board could not be refreshed."}), 502
        board = load_board(get_video_db())
        return jsonify({"success": True, "source": board.get("source") or "EXT.to",
                        "sections": board.get("sections") or {},
                        "total": board.get("total") or 0,
                        "fetched_at": board.get("fetched_at"),
                        "stats": {k: res.get(k, 0) for k in
                                  ("rows", "cached", "fetched", "failed", "skipped")}})
    @bp.route("/downloads/search", methods=["POST"])
    def video_downloads_search():
        """Search a scope (movie / episode / season / series) and return candidates
        ranked + filtered against the stored quality profile. The indexer is mocked
        for now (core.video.mock_search) — the parse→evaluate→rank pipeline is real,
        so swapping in slskd/Prowlarr later needs no change here.
        Body: {scope, title, year?, season?, episode?, season_end?}."""
        from . import get_video_db
        from core.video.mock_search import mock_search

        body = _with_title_identity(get_video_db(), request.get_json(silent=True) or {})
        refused = _cap_refusal(get_video_db(), body) or _quality_refusal(get_video_db(), body)
        if refused:
            return refused
        scope = str(body.get("scope") or "movie").lower()
        title = body.get("title") or ""
        source = str(body.get("source") or "").lower()
        want_season, want_episode, season_end = _search_ints(body)
        if body.get("_spread") and not custom_query(body):
            return jsonify({"scope": scope, "results": [], "queries": [], "error": body["_spread"]})
        profile, _pid = _profile_for_request(get_video_db(), body)
        live = False
        partial_note = None
        queries = _search_queries(body, source, scope, title, want_season, want_episode)
        if source == "soulseek":
            from core.video.slskd_search import slskd_search
            sres = slskd_search(custom_query(body) or _slskd_query(
                body, scope, title, want_season, want_episode))
            if not sres.get("configured"):
                return jsonify({"scope": scope, "results": [], "queries": queries, "error": "slskd isn't configured — set its URL on Settings → Downloads."})
            if sres.get("error"):
                return jsonify({"scope": scope, "results": [], "queries": queries, "error": "slskd: " + str(sres["error"])})
            raw, live = sres["hits"], True
        elif source == "extto":
            from core.video.extto_search import extto_search
            eres = extto_search(custom_query(body) or _search_words(title), limit=25, timeout=EXTTO_PAGE_TIMEOUT_SECONDS,
                                 resolve_magnets=False, max_candidates=1)
            if not eres.get("configured"):
                return jsonify({"scope": scope, "results": [], "queries": queries, "error": "EXT.to requires FlareSolverr — set flaresolverr.url."})
            if eres.get("error"):
                return jsonify({"scope": scope, "results": [], "queries": queries, "error": "EXT.to: " + str(eres["error"])})
            raw, live = eres["hits"], True
        elif source in ("torrent", "usenet"):
            raw, partial_note, hard_error = _torrent_lane_hits(
                body, scope, title, want_season, want_episode, source)
            if hard_error:
                return jsonify({"scope": scope, "results": [], "queries": queries,
                                "error": hard_error})
            live = True
        else:
            raw = mock_search(scope, title, year=body.get("year"), season=want_season,
                              episode=want_episode, season_end=season_end, source=source)
        payload = {"scope": scope, "live": live, "queries": queries,
                   **_manual_results(raw, profile, scope, want_season, want_episode, body)}
        # One half of the lane was down but the other answered: show the results
        # AND say what is missing, rather than silently returning a short list.
        if partial_note:
            payload["note"] = partial_note
        return jsonify(payload)

    @bp.route("/downloads/season-plan", methods=["GET"])
    def video_downloads_season_plan():
        """What "Grab season" asks for first, a pack or the episodes, by the
        show's season pack preference, else its quality profile's (#3005)."""
        from . import get_video_db
        from core.automation.handlers.video_process_wishlist import (
            _effective_pack_min_missing, _effective_pack_mode, season_still_airing)
        from core.video.season_plan import season_plan
        db = get_video_db()
        src = {**request.args.to_dict(), "scope": "season"}
        library_id = _title_keys(src)[0]
        library_id = int(library_id) if str(library_id or "").isdigit() else None
        tmdb = _title_tmdb_for(db, "show", src)
        profile, _pid = _profile_for_request(db, src)
        show = {"show_tmdb_id": tmdb, "library_id": library_id}
        try:
            series_type = db.effective_series_type(tmdb_id=tmdb, library_id=library_id)
        except Exception:   # noqa: BLE001 - unknown counts as an ordinary show
            series_type = ""
        return jsonify({"plan": season_plan(
            _effective_pack_mode(show, {}, profile),
            request.args.get("missing", 0, type=int),
            _effective_pack_min_missing({}, profile),
            airing=season_still_airing([{"air_date": src.get("last_air")}]),
            series_type=series_type)})

    @bp.route("/downloads/search/start", methods=["POST"])
    def video_downloads_search_start():
        """Begin a search. For mock sources the results come back immediately; for
        Soulseek it returns a slskd search id to poll (results trickle in over ~30s,
        like the music side) — fixes 'no results' from waiting too briefly."""
        from . import get_video_db
        from core.video.mock_search import mock_search
        body = _with_title_identity(get_video_db(), request.get_json(silent=True) or {})
        refused = _cap_refusal(get_video_db(), body) or _quality_refusal(get_video_db(), body)
        if refused:
            return refused
        scope = str(body.get("scope") or "movie").lower()
        title = body.get("title") or ""
        source = str(body.get("source") or "").lower()
        want_season, want_episode, season_end = _search_ints(body)
        typed = custom_query(body)
        if body.get("_spread") and not typed:
            return jsonify({"queries": [], "error": body["_spread"]})
        queries = _search_queries(body, source, scope, title, want_season, want_episode)

        if source == "soulseek":
            from core.video.slskd_search import (
                _INTERACTIVE_MAX_WAIT_SECONDS, search_timeout_ms, start_search)
            res = start_search(typed or _slskd_query(body, scope, title, want_season, want_episode),
                               max_throttle_wait=_INTERACTIVE_MAX_WAIT_SECONDS)
            if not res.get("configured"):
                return jsonify({"queries": queries, "error": "slskd isn't configured — set its URL on Settings → Downloads."})
            if res.get("error"):
                return jsonify({"queries": queries, "error": "slskd: " + str(res["error"])})
            # how long the client should keep polling (slskd keeps searching this long).
            return jsonify({"id": res["id"], "live": True, "complete": False, "queries": queries,
                            "poll_ms": search_timeout_ms() + 8000})
        profile, _pid = _profile_for_request(get_video_db(), body)
        if source == "extto":
            from core.video.extto_search import extto_search
            eres = extto_search(typed or _search_words(title), limit=25, timeout=EXTTO_PAGE_TIMEOUT_SECONDS,
                                 resolve_magnets=False, max_candidates=1)
            if not eres.get("configured"):
                return jsonify({"queries": queries, "error": "EXT.to requires FlareSolverr — set flaresolverr.url."})
            if eres.get("error"):
                return jsonify({"queries": queries, "error": "EXT.to: " + str(eres["error"])})
            return jsonify({"id": None, "live": True, "complete": True, "queries": queries,
                            **_manual_results(eres["hits"], profile, scope, want_season, want_episode, body)})
        if source in ("torrent", "usenet"):
            # Prowlarr is synchronous — like the old mock, results come back in one shot
            # (no polling id), so the client renders immediately. Shares the lane
            # with /downloads/search so EXT.to cannot be wired into one and not
            # the other; this is the endpoint every UI actually calls.
            hits, note, hard_error = _torrent_lane_hits(
                body, scope, title, want_season, want_episode, source)
            if hard_error:
                return jsonify({"queries": queries, "error": hard_error})
            out = {"id": None, "live": True, "complete": True, "queries": queries,
                   **_manual_results(hits, profile, scope, want_season, want_episode, body)}
            if note:
                out["note"] = note
            return jsonify(out)
        # no source is not a demo. the season-pack and whole-show searches sent
        # none and the user got placeholder releases marked DEMO DATA instead of
        # their indexers (SeadogsBooty). say what's missing instead.
        if not source:
            return jsonify({"queries": queries,
                            "error": "Pick a download source to search on Settings → Downloads."})
        # remaining mock sources (e.g. youtube placeholder) resolve in one shot
        raw = mock_search(scope, title, year=body.get("year"), season=want_season,
                          episode=want_episode, season_end=season_end, source=source)
        return jsonify({"id": None, "live": False, "complete": True, "queries": queries,
                        **_manual_results(raw, profile, scope, want_season, want_episode, body)})

    @bp.route("/downloads/search/poll", methods=["GET"])
    def video_downloads_search_poll():
        """Current ranked results for an in-flight slskd search. Query: id, scope,
        title, season?, episode?. The client polls until it stops growing or times out."""
        from . import get_video_db
        from core.video.slskd_search import poll_search
        sid = request.args.get("id")
        scope = str(request.args.get("scope") or "movie").lower()
        want_season, want_episode, _ = _search_ints(request.args)
        if not sid:
            return jsonify({"results": [], "live": True, "total_files": 0})
        # the same identity the start judged by: the year and names come from
        # the title's ids, not just from what the poll url carries (#2027)
        args = _with_title_identity(get_video_db(), request.args.to_dict())
        profile, _pid = _profile_for_request(get_video_db(), args)
        polled = poll_search(sid)
        return jsonify({"live": True, "total_files": polled["total_files"],
                        **_manual_results(polled["hits"], profile, scope, want_season, want_episode, args)})

    @bp.route("/downloads/grab", methods=["POST"])
    def video_downloads_grab():
        """Start a real download of a chosen release and track it. v1: Soulseek only.
        Body: {kind, title, release_title, source, username, filename, size_bytes,
        quality_label}."""
        from . import get_video_db
        from core.settings import config_manager
        from core.video.download_monitor import ensure_started
        from core.video.slskd_download import start_download

        body = request.get_json(silent=True) or {}
        source = str(body.get("source") or "soulseek").lower()
        if source not in ("soulseek", "torrent", "usenet", "extto"):
            return jsonify({"ok": False, "error": "Unsupported download source."}), 400
        # EXT.to is a place we FIND releases, not a way we download them - its hits are
        # magnets that go to the torrent client like any prowlarr hit. The row has to say
        # 'torrent' or everything downstream keys off source and misses it: the monitor
        # polls slskd instead of the client (0% forever, then "Trying another release"),
        # the importer deletes the file out from under the seeding torrent, and the
        # seeding sweep's source='torrent' query never sees the row. EXT.to keeps its
        # identity in username/indexer_id, same as thepiratebay and 1337x already do.
        # Room FIRST, before anything expensive. Resolving an EXT.to magnet is a
        # Cloudflare challenge that can run half a minute, and a grab that the
        # disk guard was always going to refuse should not pay for it: Boulder's
        # 507 took 39.9 seconds to arrive, all of it spent earning a magnet that
        # was then thrown away.
        db = get_video_db()
        refused = _cap_refusal(db, body) or _quality_refusal(db, body, fetch=True)
        if refused:
            return refused
        target = _target_for(db, body.get("kind"), body)
        from core.video import disk_guard, organization
        room = disk_guard.check_room(
            target, organization.load(db),
            # the scratch volume only has to fit THIS release, not the library's
            # headroom preference
            needed_gb=(int(body.get("size_bytes") or 0) / (1024 ** 3)) or None)
        if not room["ok"]:
            return jsonify({"ok": False,
                            "error": disk_guard.shortfall_message(room, target)}), 507
        if not target:
            return jsonify({"ok": False, "error": "Set the library folder for this type on Settings → Downloads."}), 400

        if source == "extto":
            source = "torrent"
            body["username"] = body.get("username") or "EXT.to"
            body["indexer_id"] = body.get("indexer_id") or "extto"
            # Basic Search lists EXT.to releases WITHOUT magnets on purpose: the search
            # page carries a per-row torrent id but not the tokens the magnet endpoint
            # is signed with, so every magnet costs its own Cloudflare-challenged detail
            # fetch. Resolving 25 to draw a result list would take minutes; the one
            # release you actually picked is resolved here, once, at grab time.
            if not body.get("download_url") and body.get("info_url"):
                from core.video.extto_search import resolve_magnet
                _res = resolve_magnet(body.get("info_url"), magnet_id=body.get("magnet_id"))
                if not _res.get("ok"):
                    return jsonify({"ok": False, "error": _res.get("error")
                                    or "EXT.to would not hand over a magnet for this release."}), 502
                body["download_url"] = body["magnet_uri"] = _res["magnet"]
        username, filename = body.get("username"), body.get("filename")
        if source == "soulseek" and (not username or not filename):
            return jsonify({"ok": False, "error": "Missing the release's source info."}), 400
        if source in ("torrent", "usenet") and not body.get("download_url"):
            return jsonify({"ok": False, "error": "Missing the release's download URL."}), 400


        # In-flight dedup — if this exact episode is already downloading/queued, don't
        # start a duplicate (e.g. grabbing an episode that a pack grab already queued).
        _ctx = body.get("search_ctx") if isinstance(body.get("search_ctx"), dict) else {}
        if (str(body.get("kind") or "").lower() == "show"
                and _ctx.get("season") is not None and _ctx.get("episode") is not None
                and (_ctx["season"], _ctx["episode"]) in _active_episode_keys(
                    db, body.get("title") or "", body.get("media_id"),
                    body.get("media_source"), body.get("year"))):
            return jsonify({"ok": True, "already": True})

        import json as _json
        from core.video.slskd_search import build_query
        common, ctx = _grab_common(db, body, target)
        if source == "soulseek":
            started = start_download(username, filename, body.get("size_bytes") or 0)
            if not started.get("ok"):
                return jsonify({"ok": False, "error": started.get("error") or "slskd refused the download."}), 502
            # The OTHER accepted results become the retry pool; the search context drives
            # the alternate-query requery when the pool runs dry.
            candidates = [c for c in (body.get("candidates") or []) if isinstance(c, dict) and c.get("filename") != filename]
            first_query = build_query(ctx.get("scope") or body.get("kind") or "movie", ctx.get("title") or body.get("title"),
                                      year=ctx.get("year"), season=ctx.get("season"), episode=ctx.get("episode"))
            dl_id = db.add_video_download({**common, "source": "soulseek", "username": username, "filename": filename,
                                           "candidates": _json.dumps(candidates),
                                           "tried_queries": _json.dumps([first_query] if first_query else []),
                                           "tried_files": _json.dumps([filename])})
        else:
            # torrent / usenet — hand the magnet/NZB to the SHARED download client; the monitor
            # tracks progress + completion by client_ref. No Soulseek-style alternate requery.
            from core.video.client_grab import grab
            from core.video.libraries import client_routing
            # the client instance, save path and category of the library it
            # files into (#2029, #2336)
            route = client_routing(db, target, body.get("kind"), source)
            from core.video import download_ignore
            on_ignore_list = download_ignore.matches(
                download_ignore.load(db),
                names=(body.get("release_title"), body.get("filename"), body.get("title")),
                trackers=(body.get("username"), body.get("indexer")), category=route.get("category"))
            res = grab(source, body.get("download_url"), fallback_magnet=body.get("magnet_uri"),
                       **({"refuse_unsafe": False} if on_ignore_list else {}),
                       **{k: route[k] for k in ("category", "save_path", "client_id") if route.get(k)})
            if not res.get("ok"):
                if res.get("unsafe"):
                    # a program or shortcut in the .torrent (#2502): never pick it again
                    try:
                        db.add_video_blocklist({
                            "kind": common.get("kind"), "title": common.get("title"),
                            "media_id": common.get("media_id"), "media_source": common.get("media_source"),
                            "season_number": ctx.get("season"), "episode_number": ctx.get("episode"),
                            "username": body.get("username"),
                            "filename": body.get("release_title") or body.get("filename") or body.get("title"),
                            "release_title": common.get("release_title"), "reason": res.get("error")})
                    except Exception:   # noqa: BLE001 - an assist, never the answer
                        logger.debug("unsafe release blocklist write failed", exc_info=True)
                return jsonify({"ok": False, "error": res.get("error") or "The download client refused it."}), 502
            dl_id = _add_client_row(db, common, body, source, res["ref"], route)
        _grab_started(common, ctx, source)
        ensure_started(get_video_db)
        return jsonify({"ok": True, "id": dl_id})

    def _grab_common(db, body, target):
        """The fields every video download row starts with, and its search
        context. Shared by a grab and a clients-tab match, so a matched download
        is the same row a grab would have written."""
        import json as _json
        ctx = body.get("search_ctx") if isinstance(body.get("search_ctx"), dict) else {}
        ctx = {**ctx, "user_initiated": True, "import_policy": "user_replace"}
        _prof, _pid = _profile_for_request(db, body)
        common = {
            "kind": str(body.get("kind") or "movie"), "title": body.get("title"),
            "release_title": body.get("release_title") or body.get("filename") or body.get("title"),
            "size_bytes": int(body.get("size_bytes") or 0), "quality_label": body.get("quality_label"),
            "target_dir": target, "status": "downloading",
            "media_id": (str(body.get("media_id")) if body.get("media_id") is not None else None),
            "media_source": body.get("media_source"), "year": body.get("year"),
            "poster_url": body.get("poster_url"), "search_ctx": _json.dumps(ctx), "attempts": 0,
            "quality_profile_id": _pid,   # the profile this grab is judged under (P2)
            # who started it: a member may cancel and see only their own
            "profile_id": _grabber(),
        }
        # a grab for a second copy in another library (#2029, movies): the
        # import files it there and judges only the copy already in it
        try:
            vlib = int(body.get("video_library_id") or 0)
        except (TypeError, ValueError):
            vlib = 0
        if vlib and str(common["kind"]).lower() == "movie":
            from core.video.libraries import title_copies
            tmdb = _title_tmdb_for(db, "movie", body)
            if tmdb and vlib in title_copies(db, "movie", tmdb):
                common["video_library_id"] = vlib
        return common, ctx

    def _add_client_row(db, common, body, source, client_ref, route=None):
        """A torrent / usenet row: the monitor tracks progress and completion by
        client_ref (on the client instance in ``route``, #2336). No
        Soulseek-style alternate requery."""
        import json as _json
        route = route or {}
        return db.add_video_download({**common, "source": source,
                                      "client_id": route.get("client_id"),
                                      "routing_key": route.get("routing_key"),
                                      "username": body.get("username"),   # indexer name (display only)
                                      # the id is the stable key, that's what the seeding
                                      # sweep looks this tracker's seed goal up by
                                      "indexer_id": body.get("indexer_id"),
                                      "filename": body.get("release_title") or body.get("title"),
                                      "client_ref": client_ref,
                                      "candidates": _json.dumps([]), "tried_queries": _json.dumps([]),
                                      "tried_files": _json.dumps([])})

    def _grab_started(common, ctx, source):
        try:      # 'Release Grabbed' automation trigger (Sonarr's On Grab)
            from core.video.download_events import publish
            publish("video_grab_started", {
                "kind": common["kind"], "title": common["title"] or "",
                "release_title": common["release_title"] or "",
                "quality": common["quality_label"] or "", "source": source,
                "season": ctx.get("season"), "episode": ctx.get("episode")})
        except Exception:   # noqa: BLE001 - events never disturb the grab
            logger.exception("grab event publish failed")

    @bp.route("/downloads/adopt", methods=["POST"])
    def video_downloads_adopt():
        """Match & import from the clients tab: follow a torrent or usenet job
        that is already in the client, as if it had been grabbed here.

        Body: {source: torrent|usenet, client_ref, kind: movie|show, title, year,
        media_id, media_source, poster_url, release_title, size_bytes,
        search_ctx: {scope: movie|episode|season|series, title, year, season, episode}}.
        a series (the whole show) is a pack with no season: the import maps
        every file to its episode by its name (#2755).
        Writes the same row a grab writes, so the monitor imports it when the
        client says it is done, and a failure is handled like any grab's.
        """
        from . import get_video_db
        from core.video.download_monitor import ensure_started

        body = request.get_json(silent=True) or {}
        source = str(body.get("source") or "").lower()
        client_ref = str(body.get("client_ref") or "").strip()
        if source == "soulseek":
            client_ref = str(body.get("username") or "").strip()
        if source not in ("torrent", "usenet", "soulseek") or not client_ref:
            return jsonify({"ok": False, "error": "Missing the download to match."}), 400
        kind = str(body.get("kind") or "").lower()
        if kind not in ("movie", "show") or not body.get("title"):
            return jsonify({"ok": False, "error": "Pick what this download is first."}), 400

        db = get_video_db()
        refused = _cap_refusal(db, body, kind=kind)
        if refused:
            return refused
        target = _target_for(db, kind, body)
        if not target:
            return jsonify({"ok": False, "error": "Set the library folder for this type on Settings → Downloads."}), 400

        if source == "soulseek":
            return _adopt_soulseek(db, body, kind, target)

        # already followed: a second match would make a second row importing the
        # same files
        for existing in db.list_video_downloads(limit=500, include_cleared=True):
            if (str(existing.get("client_ref") or "").lower() == client_ref.lower()
                    and str(existing.get("status") or "").lower()
                    not in ("failed", "import_failed", "cancelled")):
                return jsonify({"ok": False, "error": "SoulSync is already following this download."}), 409

        common, ctx = _grab_common(db, body, target)
        dl_id = _add_client_row(db, common, body, source, client_ref)
        _grab_started(common, ctx, source)
        ensure_started(get_video_db)
        return jsonify({"ok": True, "id": dl_id})

    _VIDEO_EXTS = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv", ".mov", ".webm")

    def _adopt_soulseek(db, body, kind, target):
        """A folder of slskd transfers. The rows are the ones a soulseek grab
        (one file) or a pack grab (one row per episode) writes, so the monitor
        follows each transfer by username + filename the way it always has.
        Nothing is sent to slskd: the transfers are already there."""
        import json as _json
        import os as _os
        from core.video.download_monitor import ensure_started
        from core.video.release_parse import parse_release
        from . import get_video_db

        username = str(body.get("username") or "").strip()
        files = [f for f in (body.get("files") or []) if isinstance(f, dict) and f.get("filename")
                 and _os.path.splitext(str(f["filename"]))[1].lower() in _VIDEO_EXTS]
        if not files:
            return jsonify({"ok": False, "error": "No video files in that folder."}), 400
        following = {(str(d.get("username")), str(d.get("filename")))
                     for d in db.list_video_downloads(limit=500)
                     if d.get("source") == "soulseek"
                     and str(d.get("status") or "").lower() not in ("failed", "import_failed", "cancelled")}
        if any((username, str(f["filename"])) in following for f in files):
            return jsonify({"ok": False, "error": "SoulSync is already following this download."}), 409

        ctx = body.get("search_ctx") if isinstance(body.get("search_ctx"), dict) else {}
        picks = []
        if kind == "show" and ctx.get("scope") in ("season", "series"):
            # one row per episode, like a pack grab; files that aren't an
            # episode (samples, extras) are left alone. a season keeps to its
            # season, a whole show takes every episode its names carry (#2755)
            want = ctx.get("season") if ctx.get("scope") == "season" else None
            unread = []
            for f in files:
                parsed = parse_release(_os.path.basename(str(f["filename"]).replace("\\", "/")))
                if (parsed.get("season") is None or parsed.get("episode") is None
                        or parsed.get("dash_episode")):
                    unread.append(f)
                    continue
                if want not in (None, "") and str(parsed["season"]) != str(want):
                    continue
                picks.append((f, {**ctx, "scope": "episode", "season": parsed["season"],
                                  "episode": parsed["episode"]}))
            if not picks and unread:
                # no file says SxxEyy: read their numbers the way a finished
                # pack is read ('Hellsing Ultimate 10', '07 - Title', #3010)
                from core.video.download_monitor import _as_int, read_names
                found = read_names(db, {"kind": "show", "media_id": body.get("media_id"),
                                        "media_source": body.get("media_source"),
                                        "title": body.get("title"), "search_ctx": ctx},
                                   unread, want=_as_int(want))
                picks = [(f, {**ctx, "scope": "episode", "season": s, "episode": e})
                         for (s, e), f in found.items()]
            if not picks:
                return jsonify({"ok": False, "error": "Nothing in that folder looked like an episode."}), 400
        else:
            biggest = max(files, key=lambda f: int(f.get("size") or 0))
            picks.append((biggest, ctx))

        ids = []
        for f, file_ctx in picks:
            filename = str(f["filename"])
            row_body = {**body, "search_ctx": file_ctx,
                        "release_title": _os.path.basename(filename.replace("\\", "/")),
                        "size_bytes": int(f.get("size") or 0)}
            common, row_ctx = _grab_common(db, row_body, target)
            ids.append(db.add_video_download({**common, "source": "soulseek", "username": username,
                                              "filename": filename,
                                              "candidates": _json.dumps([]),
                                              "tried_queries": _json.dumps([]),
                                              "tried_files": _json.dumps([filename])}))
            _grab_started(common, row_ctx, "soulseek")
        ensure_started(get_video_db)
        return jsonify({"ok": True, "id": ids[0], "ids": ids})

    @bp.route("/downloads/grab-pack", methods=["POST"])
    def video_downloads_grab_pack():
        """Grab a whole season pack: fan the folder's episode files out into individual
        episode downloads so each imports through the normal per-episode pipeline
        (parse → ffprobe-verify → template rename → file into TV/Show/Season).
        Body: {username, files:[{filename, size_bytes}], title, media_id,
        media_source, year, poster_url, quality_label}."""
        from . import get_video_db
        from core.video.download_monitor import ensure_started, read_names
        from core.video.slskd_download import start_download
        from core.video.release_parse import parse_release
        from core.video.slskd_search import build_query
        import json as _json
        import os as _os

        body = request.get_json(silent=True) or {}
        username = body.get("username")
        files = [f for f in (body.get("files") or []) if isinstance(f, dict) and f.get("filename")]
        if not username or not files:
            return jsonify({"ok": False, "error": "Missing the pack's source info."}), 400

        db = get_video_db()
        refused = _cap_refusal(db, body, kind="show") or _quality_refusal(db, body, kind="show", fetch=True)
        if refused:
            return refused
        target = _target_for(db, "show", body)
        from core.video import disk_guard, organization
        room = disk_guard.check_room(target, organization.load(get_video_db()))
        if not room["ok"]:
            return jsonify({"ok": False,
                            "error": disk_guard.shortfall_message(room, target)}), 507
        if not target:
            return jsonify({"ok": False, "error": "Set the TV library folder on Settings → Downloads."}), 400

        title = body.get("title") or ""
        # Skip episodes already in the library (owned) OR already downloading/queued
        # (in-flight) so a pack doesn't re-download what you have or duplicate a row.
        owned = set()
        if body.get("media_id") is not None and str(body.get("media_source") or "").lower() != "tmdb":
            try:
                owned = db.owned_episode_keys(int(body["media_id"]))
            except (ValueError, TypeError):
                owned = set()
        in_flight = _active_episode_keys(
            db, title, body.get("media_id"), body.get("media_source"), body.get("year"))

        names = {f["filename"]: parse_release(_os.path.basename(str(f["filename"]).replace("\\", "/")))
                 for f in files}
        # 'S2 - 30' can count from the show's first episode, so the show's own order says which one it is
        dashed = [{**f, "size": f.get("size_bytes")} for f in files if names[f["filename"]].get("dash_episode")]
        in_order = {f["filename"]: key for key, f in read_names(db, {
            "kind": "show", "media_id": body.get("media_id"), "media_source": body.get("media_source"),
            "title": title, "search_ctx": {"scope": "series", "title": title}}, dashed).items()} if dashed else {}

        started, ids, skipped = 0, [], 0
        for f in files:
            fn = f.get("filename")
            parsed = names[fn]
            sn, en = in_order.get(fn, (None, None)) if parsed.get("dash_episode") else (
                parsed.get("season"), parsed.get("episode"))
            if sn is None or en is None:
                skipped += 1
                continue   # not a parseable single episode (samples/extras) — skip
            if (sn, en) in owned or (sn, en) in in_flight:
                skipped += 1
                continue   # already in the library or already downloading — don't dup
            res = start_download(username, fn, f.get("size_bytes") or 0)
            if not res.get("ok"):
                skipped += 1
                continue
            ctx = {"scope": "episode", "title": title, "season": sn, "episode": en, "year": body.get("year"),
                   "user_initiated": True, "import_policy": "user_replace"}
            first_query = build_query("episode", title, season=sn, episode=en)
            dl_id = db.add_video_download({
                "kind": "show", "title": title, "release_title": _os.path.basename(str(fn)),
                "source": "soulseek", "username": username, "filename": fn,
                "size_bytes": int(f.get("size_bytes") or 0), "quality_label": body.get("quality_label"),
                "target_dir": target, "status": "queued",
                "media_id": (str(body.get("media_id")) if body.get("media_id") is not None else None),
                "media_source": body.get("media_source"), "year": body.get("year"),
                "poster_url": body.get("poster_url"),
                "candidates": _json.dumps([]), "search_ctx": _json.dumps(ctx),
                "tried_queries": _json.dumps([first_query] if first_query else []),
                "tried_files": _json.dumps([fn]), "attempts": 0,
                "profile_id": _grabber(),
            })
            started += 1
            ids.append(dl_id)
        if started:
            ensure_started(get_video_db)
        return jsonify({"ok": started > 0, "started": started, "skipped": skipped, "ids": ids})

    def _annotate_packs(rows) -> None:
        """Mark the season-pack BATCH rows for the Downloads page.

        The page groups a show's episodes into one card, keyed on show + season,
        and it did that by reading ``search_ctx`` itself — which meant a pack row
        (a season, no episode) matched nothing and rendered as a lonely card
        beside the very episodes it produced. Live: pack #3911 sat outside the
        group holding its own #3912–3919.

        The verdict comes from ``core.video.season_pack.is_pack_download`` — the
        same function the monitor uses to decide whether to map a finished folder.
        Re-deriving it in JavaScript would be a second answer to one question, and
        the two would drift the first time the shape changed."""
        try:
            from core.video.season_pack import is_pack_download
        except Exception:   # noqa: BLE001 - the page must render even if this import breaks
            logger.exception("pack annotation unavailable")
            return
        for r in rows or []:
            try:
                r["is_pack"] = bool(is_pack_download(r))
            except Exception:   # noqa: BLE001 - one odd row must not blank the page
                r["is_pack"] = False

    def _request_profile() -> int:
        """The requesting user's profile for per-profile wishlist reads."""
        try:
            from core.profile_context import get_current_profile_id
            return int(get_current_profile_id() or 1)
        except Exception:
            return 1

    def _annotate_owner(rows) -> None:
        """``can_cancel`` on each row, for this viewer: the cancel button shows
        only where the route would take it."""
        for r in rows or []:
            r["can_cancel"] = _may_cancel(r)

    def _annotate_upgrade_watches(db, rows, profile_id) -> None:
        """Mark COMPLETED movie/episode rows that still hold a wishlist row —
        the upgrade-until-cutoff watches. Without this, a below-cutoff grab
        looks identical to a final one on the Downloads page. Identity comes
        from the same resolver the monitor uses; two set queries total.
        Scoped to the viewer's profile (the wishlist is per-profile)."""
        try:
            from core.video.download_monitor import _as_int, _wishlist_ids
            completed = [r for r in rows if r.get("status") == "completed"
                         and str(r.get("kind") or "") in ("movie", "show")]
            if not completed:
                return
            conn = db._get_connection()
            try:
                movie_watches = {r[0] for r in conn.execute(
                    "SELECT tmdb_id FROM video_wishlist WHERE kind='movie' AND profile_id=?",
                    (int(profile_id),))}
                ep_watches = {(r[0], r[1], r[2]) for r in conn.execute(
                    "SELECT tmdb_id, season_number, episode_number "
                    "FROM video_wishlist WHERE kind='episode' AND profile_id=?",
                    (int(profile_id),))}
            finally:
                conn.close()
            for r in completed:
                kind, tmdb, sn, en, _ctx = _wishlist_ids(db, r)
                if not tmdb:
                    continue
                if kind == "movie":
                    r["upgrade_watch"] = int(tmdb) in movie_watches
                else:
                    r["upgrade_watch"] = (int(tmdb), _as_int(sn), _as_int(en)) in ep_watches
        except Exception:   # noqa: BLE001 — an annotation, never a 500
            logger.debug("upgrade-watch annotation failed", exc_info=True)

    @bp.route("/downloads/active", methods=["GET"])
    def video_downloads_active():
        from . import get_video_db
        from core.video.download_monitor import ensure_started
        db = get_video_db()
        ensure_started(get_video_db, wake=False)   # (re)start the monitor when the page is open, without interrupting its idle sleep (#1905)
        # a member's queue is the grabs they started; the admin sees everyone's
        rows = db.list_video_downloads(profile_id=_member_scope())
        _annotate_libraries(db, rows)
        _annotate_owner(rows)
        _annotate_upgrade_watches(db, rows, _request_profile())
        _annotate_packs(rows)
        annotate_release_languages(rows)
        return jsonify({"downloads": rows})

    @bp.route("/downloads/status", methods=["GET"])
    def video_downloads_status():
        """Lightweight live-tracking lookup — used by the Download modal's result
        card (by ``id``) and a movie/show detail page (by ``media_id`` +
        ``media_source``, returning that title's most relevant download so the page
        can show live progress). Returns ``{"download": {...}|null}``."""
        from . import get_video_db
        from core.video.download_monitor import ensure_started
        db = get_video_db()
        ensure_started(get_video_db, wake=False)   # read-only poll: (re)start only, never wake (#1905)
        dl_id = request.args.get("id")
        if dl_id:
            try:
                dl = db.get_video_download(int(dl_id))
            except (TypeError, ValueError):
                return jsonify({"download": None})
            if dl and not _visible_to_me(dl):
                dl = None
            if dl:
                _annotate_owner([dl])
            out = {"download": dl}
            # chain=1: what was grabbed after this one failed, so the card that
            # grabbed it can show the replacement (SeadogsBooty)
            if request.args.get("chain") and dl and dl.get("status") in ("failed", "cancelled"):
                from core.video.download_monitor import retry_chain
                out["chain"] = retry_chain(db, dl)
            return jsonify(out)
        media_id = request.args.get("media_id")
        if media_id:
            media_source = request.args.get("media_source")
            match = [r for r in db.list_video_downloads()
                     if str(r.get("media_id")) == str(media_id)
                     and (not media_source or r.get("media_source") == media_source)]
            # list_video_downloads orders active-first then newest — so an active
            # download (or else the most recent) for this title is simply match[0].
            return jsonify({"download": match[0] if match else None})
        return jsonify({"download": None})

    @bp.route("/search-filters", methods=["GET"])
    def video_search_filters():
        """This profile's saved manual-search filters (SeadogsBooty)."""
        from . import get_video_db
        from core.profile_context import get_current_profile_id
        from core.video import search_filters
        return jsonify({"filters": search_filters.load(get_video_db(), int(get_current_profile_id() or 1))})

    @bp.route("/search-filters", methods=["PUT"])
    def video_search_filters_save():
        """Replace this profile's saved filters with the posted list (cleaned:
        unknown fields and operators are dropped, a filter needs a name)."""
        from . import get_video_db
        from core.profile_context import get_current_profile_id
        from core.video import search_filters
        body = request.get_json(silent=True) or {}
        saved = search_filters.save(get_video_db(), int(get_current_profile_id() or 1),
                                    body.get("filters"))
        return jsonify({"ok": True, "filters": saved})

    @bp.route("/downloads/cancel", methods=["POST"])
    def video_downloads_cancel():
        from . import get_video_db
        from core.video.slskd_download import cancel_download
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        dl = db.get_video_download(body.get("id"))
        if not dl:
            return jsonify({"ok": False, "error": "Download not found."}), 404
        # an admin cancels anything; a member only a grab they started (its
        # files are deleted with it, so somebody else's is not theirs to stop)
        if not _may_cancel(dl):
            return jsonify({"ok": False,
                            "error": "Only an admin can cancel a download someone else started."}), 403
        if dl["status"] in ("completed", "failed", "cancelled"):
            return jsonify({"ok": True, "already": True})
        if dl.get("source") in ("torrent", "usenet", "friend"):
            # the client kept downloading a cancelled grab to the end, and
            # nothing would ever import it. unfinished, so its files go too
            from core.video.client_grab import remove as remove_client_job
            remove_client_job(dl.get("source"), dl.get("client_ref"), delete_files=True,
                              client_id=dl.get("client_id"))
        else:
            cancel_download(dl.get("username"), dl.get("filename"))   # best-effort; mark regardless
        import time
        db.update_video_download(dl["id"], status="cancelled", error="Cancelled",
                                 completed_at=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()))
        return jsonify({"ok": True})

    @bp.route("/downloads/retry", methods=["POST"])
    def video_downloads_retry():
        """Retry a download. Default: re-grab the SAME release (soulseek only —
        that's the only source where the same-release re-grab is wired).
        ``next: true`` — or any non-soulseek source — retries with a DIFFERENT
        release via the monitor's candidate/requery/wishlist-search machinery
        (blocklist-filtered). The block-and-retry button uses next; the old
        behavior re-grabbed the exact release just blocked and 502'd on
        torrents (Boulder's report)."""
        from . import get_video_db
        from core.video.download_monitor import ensure_started, retry_another_release
        from core.video.slskd_download import start_download
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        dl = db.get_video_download(body.get("id"))
        if not dl:
            return jsonify({"ok": False, "error": "Download not found."}), 404
        if not body.get("next") and _reimport_from_client(db, dl):
            # the file downloaded fine and only the import failed: try the
            # import again from wherever the client has the file now, instead
            # of grabbing a different release (#2176)
            ensure_started(get_video_db)
            return jsonify({"ok": True, "mode": "reimport", "status": "downloading"})
        want_next = bool(body.get("next")) or \
            str(dl.get("source") or "soulseek").lower() != "soulseek"
        if want_next:
            res = retry_another_release(db, dl)
            ensure_started(get_video_db)
            if res.get("status") in ("downloading", "searching"):
                return jsonify({"ok": True, "mode": "next", "status": res["status"]})
            if res.get("wishlist_search"):
                return jsonify({"ok": True, "mode": "next", "status": "failed",
                                "wishlist_search": True})
            return jsonify({"ok": False,
                            "error": "No other release available — the item is back "
                                     "on the wishlist for the next sweep."}), 502
        if not dl.get("username") or not dl.get("filename"):
            return jsonify({"ok": False, "error": "Nothing to retry from."}), 400
        started = start_download(dl["username"], dl["filename"], dl.get("size_bytes") or 0)
        if not started.get("ok"):
            return jsonify({"ok": False, "error": started.get("error") or "slskd refused the download."}), 502
        db.update_video_download(dl["id"], status="downloading", progress=0, error=None,
                                 dest_path=None, completed_at=None)
        ensure_started(get_video_db)
        return jsonify({"ok": True})

    def _apply_dismiss_options(db, rows, *, delete_files: bool = False, block_release: bool = False):
        """Optional side effects when removing failed downloads (#2337): delete
        their downloaded files and/or add their releases to the blocklist.
        Requests, wishlist entries, monitoring and history stay untouched."""
        import json as _j
        import os as _os
        import shutil as _shutil

        files_deleted = 0
        blocked = 0
        for dl in rows:
            if block_release and dl.get("username") and dl.get("filename"):
                try:
                    ctx = _j.loads(dl.get("search_ctx") or "{}") or {}
                except (ValueError, TypeError):
                    ctx = {}
                row = {
                    "kind": dl.get("kind"),
                    "title": dl.get("title"),
                    "media_id": dl.get("media_id"),
                    "media_source": dl.get("media_source"),
                    "season_number": ctx.get("season"),
                    "episode_number": ctx.get("episode"),
                    "username": dl.get("username"),
                    "filename": dl.get("filename"),
                    "release_title": dl.get("release_title"),
                    "reason": dl.get("error") or "Removed from failed queue",
                }
                if db.add_video_blocklist(row):
                    blocked += 1

            if delete_files:
                if dl.get("source") in ("torrent", "usenet", "friend") and dl.get("client_ref"):
                    try:
                        from core.video.client_grab import remove as remove_client_job
                        remove_client_job(dl.get("source"), dl.get("client_ref"), delete_files=True,
                                          client_id=dl.get("client_id"))
                    except Exception:
                        pass
                dest = str(dl.get("dest_path") or "").strip()
                if dest and _os.path.exists(dest):
                    try:
                        if _os.path.isfile(dest) or _os.path.islink(dest):
                            _os.remove(dest)
                            files_deleted += 1
                        elif _os.path.isdir(dest):
                            _shutil.rmtree(dest)
                            files_deleted += 1
                    except OSError:
                        pass
        return files_deleted, blocked

    @bp.route("/downloads/remove", methods=["POST"])
    def video_downloads_remove():
        """Take one or many failed, cancelled (and optionally import_failed) rows
        off the list without retrying them (#2337). Live and finished rows are
        refused. Requests, wishlist, monitoring and history stay untouched."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        delete_files = bool(body.get("delete_files"))
        block_release = bool(body.get("block_release"))

        # bulk path: {"ids": [1, 2, ...], "include_import_failed": true, ...}
        if isinstance(body.get("ids"), list):
            try:
                dl_ids = [int(x) for x in body["ids"]]
            except (TypeError, ValueError):
                return jsonify({"ok": False, "error": "Download ids must be numbers."}), 400
            if not dl_ids:
                return jsonify({"ok": False, "error": "No downloads selected."}), 400
            inc_imp = bool(body.get("include_import_failed", True))
            targets = db.list_removable_video_downloads(dl_ids, include_import_failed=inc_imp)
            files_deleted, blocked = _apply_dismiss_options(
                db, targets, delete_files=delete_files, block_release=block_release)
            removed = db.remove_video_downloads_bulk(dl_ids, include_import_failed=inc_imp)
            return jsonify({"ok": True, "removed": removed,
                            "files_deleted": files_deleted, "blocked": blocked})

        # single path: {"id": 123, ...}
        try:
            dl_id = int(body.get("id"))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Missing download id."}), 400
        dl = db.get_video_download(dl_id)
        if not dl:
            return jsonify({"ok": False, "error": "Download not found."}), 404
        inc_imp = bool(body.get("include_import_failed", False))
        allowed = (db.VIDEO_DOWNLOAD_ALL_FAILED_STATUSES if inc_imp
                   else db.VIDEO_DOWNLOAD_REMOVABLE_STATUSES)
        if dl.get("status") not in allowed:
            return jsonify({"ok": False,
                            "error": "Only failed or cancelled downloads can be removed."}), 409
        files_deleted, blocked = _apply_dismiss_options(
            db, [dl], delete_files=delete_files, block_release=block_release)
        if not db.remove_video_download(dl_id, include_import_failed=inc_imp):
            return jsonify({"ok": False,
                            "error": "Only failed or cancelled downloads can be removed."}), 409
        if delete_files or block_release or inc_imp:
            return jsonify({"ok": True, "removed": 1,
                            "files_deleted": files_deleted, "blocked": blocked})
        return jsonify({"ok": True})

    @bp.route("/downloads/clear", methods=["POST"])
    def video_downloads_clear():
        """Clear finished (completed) rows. ``scope: "failed"`` clears failed and
        cancelled rows (and import_failed when ``include_import_failed: true``);
        ``scope: "everything"`` clears both."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        scope = body.get("scope")
        if scope == "failed":
            inc_imp = bool(body.get("include_import_failed", False))
            delete_files = bool(body.get("delete_files", False))
            block_release = bool(body.get("block_release", False))
            if delete_files or block_release:
                targets = db.list_removable_video_downloads(include_import_failed=inc_imp)
                files_deleted, blocked = _apply_dismiss_options(
                    db, targets, delete_files=delete_files, block_release=block_release)
                cleared = db.clear_failed_video_downloads(include_import_failed=inc_imp)
                return jsonify({"cleared": cleared, "files_deleted": files_deleted, "blocked": blocked})
            return jsonify({"cleared": db.clear_failed_video_downloads(include_import_failed=inc_imp)})
        # a torrent still seeding toward a goal is hidden, not forgotten:
        # the sweep still removes it from the client once the goal is met (#2825)
        from core.downloads import seed_rules
        from core.video import download_config
        keep = seed_rules.any_goal_set(download_config.load(db))
        if scope == "everything":
            return jsonify({"cleared": db.clear_everything_video_downloads(keep_seeding=keep)})
        return jsonify({"cleared": db.clear_finished_video_downloads(keep_seeding=keep)})

    @bp.route("/downloads/youtube-quality", methods=["GET"])
    def video_youtube_quality():
        # Separate, smaller profile — YouTube is yt-dlp, not scene/p2p releases.
        from . import get_video_db
        from core.video.youtube_quality import load
        return jsonify(load(get_video_db()))

    @bp.route("/downloads/youtube-quality", methods=["POST"])
    def video_youtube_quality_save():
        from . import get_video_db
        from core.video.youtube_quality import save
        body = request.get_json(silent=True) or {}
        return jsonify(save(get_video_db(), body))

    @bp.route("/downloads/slskd", methods=["GET"])
    def video_slskd_config():
        # SHARED with music — same slskd instance. Reads the app-wide config_manager.
        from core.settings import config_manager
        return jsonify({k: config_manager.get(cfg, default)
                        for k, (cfg, default) in _SLSKD_KEYS.items()})

    @bp.route("/downloads/slskd", methods=["POST"])
    def video_slskd_config_save():
        from core.settings import config_manager
        body = request.get_json(silent=True) or {}
        for k, (cfg, _default) in _SLSKD_KEYS.items():
            if k in body:
                config_manager.set(cfg, body.get(k))
        return jsonify({"status": "saved", "shared": True})
