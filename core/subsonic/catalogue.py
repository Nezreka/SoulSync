"""artists and albums you don't own, for music apps (#2564).

a music app (feishin, tempus) could find and play songs you don't own on the
fly (#2422), but never an artist or an album you don't own: search gave a few
songs and nothing to open, an artist page listed only what you have.

this is a read-only catalogue from deezer (no key, no account) behind its own
switch (``music_apps.show_unowned_catalogue``, off by default), for profiles
that may get unowned songs at all:

- search lists deezer's artists and albums after the library's, never one the
  library already has
- an unowned artist has a page: picture, releases, top songs, similar artists
- an unowned album has its tracklist, each song played on the fly; a song you
  own (as a single, on another edition) plays from your copy instead
- a library artist's page lists the releases you don't own too

opening anything here never downloads and never touches the library or the
watchlist: no lib2 rows, no discography sync. only this module's own table
(``subsonic_catalogue``), so ids stay valid while an app holds them.

provider calls go through their own small pool with a timeout, apart from the
on-the-fly song search's, and answers are cached: apps search while you type
and an artist page fans out into an album call per release.
"""

from __future__ import annotations

import json
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("subsonic.catalogue")

SWITCH = "music_apps.show_unowned_catalogue"
XARTIST, XALBUM = "xar", "xal"
PROVIDER = "deezer"
TIMEOUT_S = 6.0
ENTITY_TTL_S = 24 * 3600
SEARCH_TTL_S = 30 * 60
# a real answer with nothing in it: deezer may just not have it yet, or have
# answered thin, so it's asked again soon (#2754)
EMPTY_TTL_S = 2 * 60
_SEARCH_CACHE_MAX = 256

# what core.deezer_client.Album says when deezer sent no artist (an artist's
# own album list never does), and what an empty name is stored as: never an
# artist's name (#2754)
_NO_NAMES = ("Unknown Artist", "Unknown")

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="subsonic-catalogue")
# an app's artist page asks for every album of the artist at once. in a pool of
# their own, a hundred tracklists don't hold up a search (#3129)
_tracks_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="subsonic-tracklists")
# and which album a searched song is on (#3136): a page of them all at once
_links_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="subsonic-album-links")
_MOST_WAITING = 60
_track_jobs: Dict[Tuple[str, int], Future] = {}
_search_cache: Dict[Tuple[str, str, int], Tuple[float, Any]] = {}
_inflight: Dict[Tuple[str, str, int], Future] = {}
_cache_lock = threading.Lock()
_ensured: set = set()
_ensure_lock = threading.Lock()

# tests swap this for a fake: (method name, *args) -> answer
_client_factory: Optional[Callable[[], Any]] = None


def enabled(cfg_get: Callable[..., Any]) -> bool:
    try:
        return bool(cfg_get(SWITCH, False))
    except Exception:  # noqa: BLE001
        return False


def _client():
    if _client_factory is not None:
        return _client_factory()
    from core.metadata.registry import get_deezer_client
    return get_deezer_client()


class ProviderFailed(Exception):
    """deezer didn't answer (a status, a quota, no connection, a timeout)"""


class Budget:
    """one overall deadline for a chain of provider calls, and whether any
    of them failed or ran out of time (then "not found" isn't known)"""

    def __init__(self, seconds: float):
        self.end = time.monotonic() + seconds
        self.failed = False

    def left(self) -> float:
        return self.end - time.monotonic()


def _checked(fn: Callable[[], Any]) -> Callable[[], Any]:
    """the call, raising when one of its requests failed. the client answers
    a failed request with [] or None, the same as "nothing found", and that
    was remembered for half an hour (#2754)"""
    def run():
        from core.deezer_client import failures_noted
        with failures_noted() as failed:
            value = fn()
        if failed:
            raise ProviderFailed(failed[0])
        return value
    return run


def _timeout(budget: Optional[Budget]) -> float:
    return TIMEOUT_S if budget is None else min(TIMEOUT_S, budget.left())


# answers that went out without deezer's part, by what was asked: nothing at the
# usual log level said so, and finding #3136 took a profiler on the running
# server (#3161). one line a minute, however many there were
_TELL_AFTER_S = 60.0
_WHAT = {"artists": "artist search", "artist-by-name": "artist search", "albums": "album search",
         "album-by-name": "album search", "album-title": "album search", "releases": "artist albums",
         "album-raw": "album details", "song": "song details", "top": "top songs", "radio": "artist radio"}
_without: Counter = Counter()
_last_error = ""
_without_lock = threading.Lock()


def _went_without(what: str, error: Any = None) -> None:
    """an app got its answer without this lookup: too slow, or it failed"""
    global _last_error
    with _without_lock:
        first = not _without
        _without[("failed" if error is not None else "timed out", _WHAT.get(what, what))] += 1
        if error is not None:
            _last_error = " ".join(str(error).split())[:160]
    if first:
        later = threading.Timer(_TELL_AFTER_S, _tell_without)
        later.daemon = True
        later.start()


def _tell_without() -> None:
    global _last_error
    with _without_lock:
        counted, error = Counter(_without), _last_error
        _without.clear()
        _last_error = ""
    said = []
    for how in ("timed out", "failed"):
        by = Counter({what: n for (h, what), n in counted.items() if h == how})
        if by:
            said.append("%d Deezer lookup%s %s (%s)" % (
                by.total(), "" if by.total() == 1 else "s", how,
                ", ".join(f"{what} {n}" for what, n in by.most_common())))
    if said:
        logger.info("music apps: %s in the last minute%s", " and ".join(said),
                    f". the last one that failed: {error}" if error else "")


def _settle(key: Tuple[str, str, int], fut: Future) -> None:
    """a finished provider call: its answer is remembered, even one that came
    after the app stopped waiting. a failure never is (#2754): it answered
    "nothing found" for half an hour after one slow moment"""
    with _cache_lock:
        if _inflight.get(key) is fut:
            _inflight.pop(key, None)
        if fut.cancelled() or fut.exception() is not None:
            return
        if len(_search_cache) >= _SEARCH_CACHE_MAX:
            _search_cache.pop(next(iter(_search_cache)))
        _search_cache[key] = (time.time(), fut.result())


def _ask_ahead(key: Tuple[str, str, int], fn: Callable[[], Any]) -> None:
    """start a call that's about to be needed, without waiting for it. somebody
    typing a search leaves the last word's behind: with enough of them waiting,
    no new ones"""
    with _cache_lock:
        hit = _search_cache.get(key)
        if (hit and time.time() - hit[0] < (SEARCH_TTL_S if hit[1] else EMPTY_TTL_S)
                or key in _inflight or len(_inflight) >= _MOST_WAITING):
            return
        fut = _inflight[key] = _links_pool.submit(_checked(fn))
    fut.add_done_callback(lambda f: _settle(key, f))


def _cached(key: Tuple[str, str, int], fn: Callable[[], Any], default: Any,
            budget: Optional[Budget] = None) -> Any:
    """one provider call per key, bounded and cached. an app searching while
    you type asks the same thing again and again: one call runs for all of
    them instead of each queueing its own on the small pool (#2754). a slow
    or failing call answers ``default`` and is not remembered; an empty
    answer is remembered briefly"""
    with _cache_lock:
        hit = _search_cache.get(key)
        if hit and time.time() - hit[0] < (SEARCH_TTL_S if hit[1] else EMPTY_TTL_S):
            return hit[1]
        timeout = _timeout(budget)
        if timeout <= 0:
            budget.failed = True            # out of time: not asked, not known
            return default
        fut = _inflight.get(key)
        fresh = fut is None
        if fresh:
            fut = _pool.submit(_checked(fn))
            _inflight[key] = fut
    if fresh:
        fut.add_done_callback(lambda f: _settle(key, f))
    try:
        return fut.result(timeout=timeout)
    except FutureTimeout:
        _went_without(key[0])
    except Exception as e:  # noqa: BLE001 - an app answer never fails on the provider
        _went_without(key[0], e)
    if budget is not None:
        budget.failed = True
    return default


# ── the table ───────────────────────────────────────────────────────────

def ensure_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subsonic_catalogue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,                 -- artist | album
            provider TEXT NOT NULL,
            provider_id TEXT NOT NULL,
            name TEXT NOT NULL,
            artist_name TEXT,
            artist_provider_id TEXT,
            image_url TEXT,
            release_date TEXT,
            release_type TEXT,
            track_count INTEGER,
            data_json TEXT,                     -- the tracklist, once asked for
            fetched_at REAL,
            created_at REAL NOT NULL,
            album_count INTEGER,                -- an artist's releases, when known (#2754)
            genre_id INTEGER,                   -- an album's main genre, deezer's number (#3162)
            genres TEXT,                        -- all of them by name, from its own page
            UNIQUE(kind, provider, provider_id)
        )""")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(subsonic_catalogue)").fetchall()}
    if "album_count" not in cols:
        conn.execute("ALTER TABLE subsonic_catalogue ADD COLUMN album_count INTEGER")
    if "genres" not in cols:
        conn.execute("ALTER TABLE subsonic_catalogue ADD COLUMN genre_id INTEGER")
        conn.execute("ALTER TABLE subsonic_catalogue ADD COLUMN genres TEXT")
    # which catalogue artist a library artist is, found by something other
    # than a deezer id it has (#2754). catalogue_id NULL: looked for, not
    # there. checked_at: when, so a weaker link or a miss is looked at again
    conn.execute("""
        CREATE TABLE IF NOT EXISTS subsonic_catalogue_links (
            library_artist_id INTEGER PRIMARY KEY,
            catalogue_id INTEGER,
            via TEXT NOT NULL,                  -- name | alias | album_id | titles | none
            checked_at REAL NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_subsonic_catalogue_links_catalogue "
                 "ON subsonic_catalogue_links (catalogue_id)")


def _conn(db):
    conn = db._get_connection()
    key = str(getattr(db, "database_path", "") or id(db))
    if key not in _ensured:
        with _ensure_lock:              # two first requests at once: one ALTER
            if key not in _ensured:
                ensure_table(conn)
                conn.commit()
                _ensured.add(key)
    return conn


_NO_NAMES_SQL = ", ".join("'%s'" % n for n in _NO_NAMES)


def _remember(db, kind: str, _provider_id: Any, **facts) -> Dict[str, Any]:
    """the row for one provider artist or album, made or refreshed"""
    pid = str(_provider_id)
    facts.pop("provider_id", None)
    conn = _conn(db)
    try:
        conn.execute(
            "INSERT INTO subsonic_catalogue (kind, provider, provider_id, name, artist_name, "
            " artist_provider_id, image_url, release_date, release_type, track_count, album_count, "
            " genre_id, genres, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(kind, provider, provider_id) DO UPDATE SET "
            # a stand-in name never replaces a real one: opening an album
            # whose artist deezer didn't name renamed the artist (#2754)
            f" name=CASE WHEN excluded.name IN ({_NO_NAMES_SQL}) THEN subsonic_catalogue.name "
            "  ELSE excluded.name END, "
            f" artist_name=COALESCE(CASE WHEN excluded.artist_name IN ({_NO_NAMES_SQL}) THEN NULL "
            "  ELSE excluded.artist_name END, subsonic_catalogue.artist_name), "
            " artist_provider_id=COALESCE(excluded.artist_provider_id, subsonic_catalogue.artist_provider_id), "
            # a search says "" where it doesn't know: that never wipes what
            # the artist's page stored (#3122)
            " image_url=COALESCE(NULLIF(excluded.image_url, ''), subsonic_catalogue.image_url), "
            " release_date=COALESCE(NULLIF(excluded.release_date, ''), subsonic_catalogue.release_date), "
            " release_type=COALESCE(NULLIF(excluded.release_type, ''), subsonic_catalogue.release_type), "
            " track_count=COALESCE(excluded.track_count, subsonic_catalogue.track_count), "
            # a search's count stands in until the artist's page counts them
            " album_count=COALESCE(subsonic_catalogue.album_count, excluded.album_count), "
            " genre_id=COALESCE(excluded.genre_id, subsonic_catalogue.genre_id), "
            " genres=COALESCE(excluded.genres, subsonic_catalogue.genres)",
            (kind, PROVIDER, pid, facts.get("name") or "Unknown", facts.get("artist_name"),
             str(facts["artist_provider_id"]) if facts.get("artist_provider_id") else None,
             facts.get("image_url"), facts.get("release_date"), facts.get("release_type"),
             facts.get("track_count"), facts.get("album_count"), facts.get("genre_id"),
             json.dumps(facts["genres"]) if facts.get("genres") else None, time.time()))
        conn.commit()
        row = conn.execute("SELECT * FROM subsonic_catalogue WHERE kind=? AND provider=? AND provider_id=?",
                           (kind, PROVIDER, pid)).fetchone()
        return dict(row)
    finally:
        conn.close()


def find(db, kind: str, provider_id: Any) -> Optional[Dict[str, Any]]:
    """the row for a provider id, if there is one. reads only"""
    conn = _conn(db)
    try:
        row = conn.execute("SELECT * FROM subsonic_catalogue WHERE kind=? AND provider=? AND provider_id=?",
                           (kind, PROVIDER, str(provider_id))).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _real_name(name: Any) -> Optional[str]:
    text = str(name or "").strip()
    return text if text and text not in _NO_NAMES else None


def get(db, kind: str, n: int) -> Optional[Dict[str, Any]]:
    conn = _conn(db)
    try:
        row = conn.execute("SELECT * FROM subsonic_catalogue WHERE id=? AND kind=?", (int(n), kind)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _norm(text: Any) -> str:
    """a name as the library compares it (``fold``), so an owned Дом or
    Sigur Rós is the catalogue's too (#2574). a name that folds to nothing
    keeps its casefold, so it never matches every other such name"""
    from core.library2.song_search import fold
    raw = str(text or "")
    return " ".join((fold(raw) or raw.casefold()).split())


# ── from deezer's shapes ────────────────────────────────────────────────

def _artist_facts(a: Any) -> Optional[Dict[str, Any]]:
    """an Artist dataclass or a raw dict -> facts"""
    get_ = (lambda k: a.get(k)) if isinstance(a, dict) else (lambda k: getattr(a, k, None))
    pid = get_("id")
    name = get_("name")
    if not pid or not name:
        return None
    image = get_("image_url") or get_("picture_xl") or get_("picture_big") or get_("picture_medium")
    count = get_("album_count") if get_("album_count") is not None else get_("nb_album")
    return {"provider_id": pid, "name": name, "image_url": image,
            "album_count": int(count) if isinstance(count, int) and count >= 0 else None}


def _album_facts(al: Any, artist: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    get_ = (lambda k: al.get(k)) if isinstance(al, dict) else (lambda k: getattr(al, k, None))
    pid = get_("id")
    name = get_("name") or get_("title")
    if not pid or not name:
        return None
    artists = get_("artists") or []
    first = artists[0] if artists else None
    # Album.from_deezer_album says 'Unknown Artist' when deezer sent none (an
    # artist's own album list never does): that's no artist, so the page's
    # artist fills it in. every release on an artist page said "Unknown
    # Artist", and opening one renamed the artist (#2754)
    a_name = _real_name(first if isinstance(first, str) else (first or {}).get("name")) if first else None
    raw_artist = get_("artist")
    if isinstance(raw_artist, dict):
        a_name = a_name or _real_name(raw_artist.get("name"))
    # the album artist's id: a raw dict's artist, the client's Album.artist_id
    a_id = (raw_artist or {}).get("id") if isinstance(raw_artist, dict) else get_("artist_id")
    if not a_name:
        a_id = None
    image = get_("image_url") or get_("cover_xl") or get_("cover_big") or get_("cover_medium")
    return {"provider_id": pid, "name": name,
            "artist_name": a_name or (artist or {}).get("name"),
            "artist_provider_id": a_id or (artist or {}).get("provider_id"),
            "image_url": image, "release_date": get_("release_date"),
            "release_type": get_("album_type") or get_("record_type"),
            "track_count": get_("total_tracks") or get_("nb_tracks"),
            "genre_id": get_("genre_id") if (get_("genre_id") or 0) > 0 else None,     # -1: it has none
            "genres": _genre_names(get_("genres"))}


def _genre_names(raw: Any) -> List[str]:
    """the names in an album page's genres ({"data": [{"name"}]})"""
    listed = raw.get("data") if isinstance(raw, dict) else raw
    return list(dict.fromkeys(str(g.get("name") or "").strip() for g in listed or []
                              if isinstance(g, dict) and str(g.get("name") or "").strip()))


def _people(raw: Any) -> List[Dict[str, str]]:
    """a deezer answer's contributors as [{name, deezer_id}], each once: one
    artist can be there as Main and again as Featured"""
    out: Dict[str, Dict[str, str]] = {}
    for c in (raw or {}).get("contributors") or [] if isinstance(raw, dict) else []:
        if isinstance(c, dict) and c.get("id") and _real_name(c.get("name")):
            out.setdefault(str(c["id"]), {"name": str(c["name"]).strip(), "deezer_id": str(c["id"])})
    return list(out.values())


# ── what apps see ───────────────────────────────────────────────────────

_RELEASE_TYPES = {"album": "Album", "single": "Single", "ep": "EP", "compile": "Compilation",
                  "compilation": "Compilation"}


def _genres_of(row: Dict[str, Any]) -> List[str]:
    """an album's genres by name: its page's list, else the one its artist's
    page and a search give the number of (#3162)"""
    if row.get("genres"):
        return json.loads(row["genres"])
    from core.metadata.cache import MetadataCache
    name = MetadataCache._DEEZER_GENRE_MAP.get(row.get("genre_id"))
    return [name] if name else []


def artist_id3(row: Dict[str, Any], album_count: Optional[int] = None) -> Dict[str, Any]:
    out = {"id": "%s-%s" % (XARTIST, row["id"]), "name": row["name"],
           "coverArt": "%s-%s" % (XARTIST, row["id"])}
    # the count the artist's page shows, else the source's: search said
    # "0 albums" for every unowned artist (#2754). 0 only when neither is
    # known: albumCount is required, a strict app refuses the answer without
    count = album_count if album_count is not None else row.get("album_count")
    out["albumCount"] = int(count or 0)
    if row.get("image_url"):
        out["artistImageUrl"] = row["image_url"]
    return out


def album_id3(row: Dict[str, Any], artist_id: Optional[str] = None,
              songs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    date = str(row.get("release_date") or "")
    out: Dict[str, Any] = {
        "id": "%s-%s" % (XALBUM, row["id"]), "name": row["name"], "title": row["name"],
        "album": row["name"], "isDir": True, "coverArt": "%s-%s" % (XALBUM, row["id"]),
        "artist": row.get("artist_name") or "", "songCount": int(row.get("track_count") or 0),
        "duration": 0, "created": (date + "T00:00:00.000Z") if len(date) == 10 else None,
    }
    if artist_id:
        out["artistId"] = artist_id
        out["parent"] = artist_id
        out["albumArtists"] = [{"id": artist_id, "name": out["artist"]}]
    if date[:4].isdigit():
        out["year"] = int(date[:4])
    parts = date.split("-")
    if len(parts) == 3 and all(p.isdigit() for p in parts):
        out["releaseDate"] = {"year": int(parts[0]), "month": int(parts[1]), "day": int(parts[2])}
    kind = _RELEASE_TYPES.get(_norm(row.get("release_type")))
    if kind:
        out["releaseTypes"] = [kind]
    genres = _genres_of(row)
    if genres:
        out["genre"], out["genres"] = genres[0], [{"name": g} for g in genres]
    if songs is not None:
        out["songCount"] = len(songs)
        out["duration"] = sum(int(s.get("duration") or 0) for s in songs)
    return {k: v for k, v in out.items() if v is not None}


def search(db, query: str, *, artist_count: int, album_count: int,
           owned_artists: set, owned_albums: set,
           library_artists: Optional[Callable[[List[str]], Dict[str, Dict[str, Any]]]] = None,
           owned_entry: Optional[Callable[[str, Any], Optional[Dict[str, Any]]]] = None,
           ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """deezer artists and albums for a search, none the library has.
    ``owned_artists`` normalised names, ``owned_albums`` (artist, album).
    ``library_artists(provider ids)`` answers {provider id: {"entry": the
    library artist's entry or None when it's listed already, "titles": its
    album titles, normalised}} for the ones that are a library artist under
    another name (#2754): the library's entry stands in for deezer's.
    ``owned_entry("artist", name)`` / ``owned_entry("album", (artist, title))``
    answers the library's own entry for a hit it has (None when it's listed
    already): a search in another spelling found deezer's, and it stands in
    (#2868)"""
    q = (query or "").strip().strip('"')
    if len(q) < 2 or (artist_count <= 0 and album_count <= 0):
        return [], []
    artists_raw = _cached(("artists", _norm(q), artist_count),
                          lambda: _client().search_artists(q, limit=min(100, artist_count + 5)), []) \
        if artist_count > 0 else []
    albums_raw = _cached(("albums", _norm(q), album_count),
                         lambda: _client().search_albums(q, limit=min(100, album_count + 5)), []) \
        if album_count > 0 else []
    artist_facts = [f for f in (_artist_facts(a) for a in artists_raw or []) if f]
    album_facts = [f for f in (_album_facts(al) for al in albums_raw or []) if f]
    mine: Dict[str, Dict[str, Any]] = {}
    if library_artists is not None:
        pids = {str(f["provider_id"]) for f in artist_facts}
        pids |= {str(f["artist_provider_id"]) for f in album_facts if f.get("artist_provider_id")}
        try:
            mine = library_artists(sorted(pids)) if pids else {}
        except Exception:  # noqa: BLE001 - names alone still keep the library's out
            logger.debug("library artists by deezer id unreadable", exc_info=True)
    artists, albums = [], []
    for facts in artist_facts:
        if _norm(facts["name"]) in owned_artists:
            # the library has them: theirs, when the query only found them
            # through deezer (彩糸乃七 finds deezer's "Saishinonana")
            entry = owned_entry("artist", _norm(facts["name"])) if owned_entry else None
            if entry is not None and all(x["id"] != entry["id"] for x in artists):
                artists.append(entry)
                if len(artists) >= artist_count:
                    break
            continue
        lib = mine.get(str(facts["provider_id"]))
        if lib is not None:
            # the library's artist spelt another way: theirs, listed once
            if lib.get("entry") is not None and all(x["id"] != lib["entry"]["id"] for x in artists):
                artists.append(lib["entry"])
        else:
            artists.append(artist_id3(_remember(db, "artist", facts["provider_id"], **facts)))
        if len(artists) >= artist_count:
            break
    for facts in album_facts:
        key = (_norm(facts.get("artist_name")), _norm(facts["name"]))
        if key in owned_albums:
            entry = owned_entry("album", key) if owned_entry else None
            if entry is not None and all(x["id"] != entry["id"] for x in albums):
                albums.append(entry)
                if len(albums) >= album_count:
                    break
            continue
        lib = mine.get(str(facts.get("artist_provider_id") or ""))
        if lib is not None and _norm(facts["name"]) in (lib.get("titles") or ()):
            continue            # the library has it, under its own spelling of the artist
        row = _remember(db, "album", facts["provider_id"], **facts)
        artist_id = None
        if lib is not None and lib.get("artist_id"):
            artist_id = lib["artist_id"]
        elif facts.get("artist_provider_id"):
            arow = _remember(db, "artist", facts["artist_provider_id"], name=facts.get("artist_name"))
            artist_id = "%s-%s" % (XARTIST, arow["id"])
        albums.append(album_id3(row, artist_id))
        if len(albums) >= album_count:
            break
    return artists, albums


def releases(db, artist_row: Dict[str, Any], *, skip: set,
             artist_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """an artist's releases on deezer as album entries, minus ``skip``
    (normalised titles the library already has for them)"""
    pid = artist_row["provider_id"]
    raw = _cached(("releases", str(pid), 0),
                  lambda: _client().get_artist_albums_list(str(pid), album_type="album,single"), [])
    out, seen = [], set()
    me = {"name": artist_row["name"], "provider_id": pid}
    for al in raw or []:
        facts = _album_facts(al, me)
        if not facts:
            continue
        key = _norm(facts["name"])
        if key in seen:
            continue
        seen.add(key)
        if key in skip:
            continue
        facts["artist_name"] = facts.get("artist_name") or artist_row["name"]
        row = _remember(db, "album", facts["provider_id"], **facts)
        out.append(album_id3(row, artist_id or "%s-%s" % (XARTIST, artist_row["id"])))
    out.sort(key=lambda a: (str(a.get("releaseDate", {}).get("year", "")) if isinstance(
        a.get("releaseDate"), dict) else ""), reverse=True)
    if raw and artist_row.get("id") and artist_row.get("album_count") != len(seen):
        # how many releases they have, for search's album count (#2754).
        # written when it changes, not on every view of the page
        _set(db, int(artist_row["id"]), album_count=len(seen))
    return out


def _set(db, row_id: int, **values) -> None:
    conn = _conn(db)
    try:
        conn.execute("UPDATE subsonic_catalogue SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in values),
                     (*values.values(), int(row_id)))
        conn.commit()
    finally:
        conn.close()


def tracklist(db, album_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """the album's tracks: [{title, artist, track, disc, duration_ms, provider_id}],
    and ``artists`` [{name, deezer_id}] when every one is known. stored on the row
    once read"""
    if album_row.get("data_json") and time.time() - float(album_row.get("fetched_at") or 0) < ENTITY_TTL_S:
        try:
            return json.loads(album_row["data_json"])
        except (TypeError, ValueError):
            pass
    try:
        return _tracks_job(db, album_row).result(timeout=TIMEOUT_S)
    except FutureTimeout:
        _went_without("album tracks")           # still on its way, for the next one who asks
    except Exception as e:  # noqa: BLE001 - an app answer never fails on the provider
        _went_without("album tracks", e)
    try:
        return json.loads(album_row.get("data_json") or "[]")
    except (TypeError, ValueError):
        return []


def _tracks_job(db, album_row: Dict[str, Any]) -> Future:
    """deezer asked for one album's songs, once for everybody who wants them.
    the job keeps the answer itself: one that came after the app stopped
    waiting was thrown away, and asked for again on the next visit (#3129)"""
    key = (str(getattr(db, "database_path", id(db))), int(album_row["id"]))
    def songs() -> Any:
        try:
            found = _single(db, album_row)
        except Exception as e:  # noqa: BLE001 - its page is a bonus, the tracklist is what's wanted
            logger.debug("a single's own page wasn't usable: %s", e)
            found = None
        return found or _client().get_album_tracks_raw(album_row["provider_id"])
    ask = _checked(songs)

    def done(f: Future) -> None:
        with _cache_lock:
            if _track_jobs.get(key) is f:
                _track_jobs.pop(key, None)

    with _cache_lock:
        fut = _track_jobs.get(key)
        fresh = fut is None
        if fresh:
            fut = _track_jobs[key] = _tracks_pool.submit(lambda: _keep_tracks(db, album_row, ask()))
    if fresh:
        fut.add_done_callback(done)
    return fut


def _single(db, album_row: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """a single's songs from its own page, one call like its tracklist, and it
    names the genres and the guests too (#3162). None: ask for the tracklist.
    only for a single: the page doesn't say which disc a song is on"""
    if _norm(album_row.get("release_type")) != "single":
        return None
    from core.deezer_client import failures_noted
    with failures_noted():                  # not answered: its tracklist may be
        raw = _client().get_album_raw(album_row["provider_id"])
    songs = ((raw or {}).get("tracks") or {}).get("data") if isinstance(raw, dict) else None
    if not songs or len(songs) != raw.get("nb_tracks"):
        return None
    facts = _album_facts(raw)
    if facts and str(facts["provider_id"]) == str(album_row["provider_id"]):
        _remember(db, "album", facts["provider_id"], **facts)
    songs = [{**t, "track_position": n} for n, t in enumerate(songs, 1) if isinstance(t, dict)]
    if len(songs) == 1:
        # the album's artists are its one song's, when it names more than one.
        # with one, a guest may only be in the title: five of nine were. then
        # the song's own page knows
        from core.musicbrainz_service import strip_featuring_credit
        title = str(songs[0].get("title") or "")
        page: Any = raw
        if len(_people(raw)) < 2:
            page = None
            if strip_featuring_credit(title) != title:
                with failures_noted():
                    page = _client().get_track_raw(songs[0].get("id"))
        songs[0]["contributors"] = (page or {}).get("contributors")
    return songs


def _keep_tracks(db, album_row: Dict[str, Any], raw: Any) -> List[Dict[str, Any]]:
    if raw is None:
        raise ProviderFailed("no answer")
    tracks = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        artist = t.get("artist") if isinstance(t.get("artist"), dict) else {}
        tracks.append({"title": t.get("title") or t.get("name") or "",
                       "artist": artist.get("name") or album_row.get("artist_name") or "",
                       "track": t.get("track_position") or t.get("track_number"),
                       "disc": t.get("disk_number") or t.get("disc_number") or 1,
                       "duration_ms": int(t.get("duration") or 0) * 1000
                       if int(t.get("duration") or 0) < 10000 else int(t.get("duration") or 0),
                       "provider_id": str(t.get("id") or ""),
                       **({"artists": _people(t)} if _people(t) else {})})
    tracks = [t for t in tracks if t["title"]]
    conn = _conn(db)
    try:
        conn.execute("UPDATE subsonic_catalogue SET data_json=?, fetched_at=?, track_count=? WHERE id=?",
                     (json.dumps(tracks), time.time(), len(tracks), album_row["id"]))
        conn.commit()
    finally:
        conn.close()
    return tracks


def _names_and_ids(value: Any) -> List[Tuple[str, str]]:
    """[(name, id)] from a list of names or {id, name} dicts, each name once"""
    out: List[Tuple[str, str]] = []
    for x in value if isinstance(value, list) else []:
        name = str((x.get("name") if isinstance(x, dict) else x) or "").strip()
        pid = str((x.get("id") if isinstance(x, dict) else "") or "").strip()
        if name and all(name != n for n, _ in out):
            out.append((name, pid))
    return out


def top_tracks(artist_row: Dict[str, Any], limit: int) -> List[Dict[str, Any]]:
    """the artist's popular songs: [{title, artist (the display string),
    artists, album, album_provider_id, album_artist, album_artist_provider_id,
    image_url, duration_ms, provider_id}].

    the client answers spotify-shaped dicts (artists[], album.images[],
    duration_ms); this read deezer's raw keys and got none of them: every
    song 0:00 and credited to the page's artist, its album filed under them
    too (#2754). a raw deezer dict (artist{}, cover_*, duration) still reads"""
    raw = _cached(("top", str(artist_row["provider_id"]), limit),
                  lambda: _client().get_artist_top_tracks(str(artist_row["provider_id"]), limit=limit), [])
    return _songs(artist_row, raw)


def radio_tracks(artist_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """deezer's radio for an artist, theirs and songs by artists like them, in
    top_tracks' shape (#3125)"""
    pid = str(artist_row["provider_id"])
    raw = _cached(("radio", pid, 0), lambda: _client().get_artist_radio(pid), [])
    return _songs(artist_row, raw)


def _songs(artist_row: Dict[str, Any], raw: Any) -> List[Dict[str, Any]]:
    out = []
    for t in raw or []:
        if not isinstance(t, dict):
            continue
        album = t.get("album") if isinstance(t.get("album"), dict) else {}
        raw_artist = t.get("artist") if isinstance(t.get("artist"), dict) else {}
        credited = _names_and_ids(t.get("artists")) or _names_and_ids([raw_artist])
        main, main_id = credited[0] if credited else (artist_row["name"], str(artist_row["provider_id"]))
        # whose album it is: a song they're featured on is on someone else's
        # record. the album's own artist when the answer names one, else the
        # song's main artist
        album_artists = _names_and_ids(album.get("artists"))
        album_artist = album_artists[0][0] if album_artists else main
        album_artist_id = (album_artists[0][1] if album_artists else "") or (
            main_id if _norm(album_artist) == _norm(main) else "")
        images = album.get("images") if isinstance(album.get("images"), list) else []
        image = next((i.get("url") for i in images if isinstance(i, dict) and i.get("url")), None)
        duration_ms = int(t.get("duration_ms") or 0) or int(t.get("duration") or 0) * 1000
        out.append({"title": t.get("title") or t.get("name") or "",
                    "artist": ", ".join(n for n, _ in credited) or main,
                    "artists": [n for n, _ in credited] or [main],
                    "album": album.get("title") or album.get("name") or "",
                    "album_provider_id": album.get("id") or None,
                    "album_artist": album_artist,
                    "album_artist_provider_id": album_artist_id or None,
                    "image_url": image or album.get("cover_xl") or album.get("cover_big")
                    or album.get("cover_medium"),
                    "duration_ms": duration_ms,
                    "provider_id": str(t.get("id") or "")})
    return [t for t in out if t["title"]]


def song_artists(provider_id: Any, budget: Optional[Budget] = None) -> List[Dict[str, str]]:
    """everybody on one song, [{name, deezer_id}]: only the song's own page names its
    guests, an album's lists the album's (#3162)"""
    pid = str(provider_id)
    return _people(_cached(("song", pid, 0), lambda: _client().get_track_raw(pid), None, budget))


_background = threading.BoundedSemaphore(_MOST_WAITING)


def in_background(job: Callable[[], Any]) -> None:
    """something worth knowing next time, that nobody waits for now"""
    def run():
        try:
            job()
        except Exception:  # noqa: BLE001
            logger.debug("catalogue: a background lookup failed", exc_info=True)
        finally:
            _background.release()
    if _background.acquire(blocking=False):
        _links_pool.submit(run)


def find_artist(db, name: str, budget: Optional[Budget] = None) -> Optional[Dict[str, Any]]:
    """the deezer artist for a name (a library artist with no deezer id yet)"""
    n = _norm(name)
    if not n:
        return None
    hits = _cached(("artist-by-name", n, 1), lambda: _client().search_artists(name, limit=5), [], budget)
    for a in hits or []:
        facts = _artist_facts(a)
        if facts and _norm(facts["name"]) == n:
            return _remember(db, "artist", facts["provider_id"], **facts)
    return None


def find_artist_unique(db, name: str, budget: Optional[Budget] = None) -> Optional[Dict[str, Any]]:
    """the catalogue artist for a name only one deezer artist answers to.
    with no album of theirs to check against, the name is the only evidence,
    and two artists of one name can't be told apart: then nothing (#2889)"""
    n = _norm(name)
    if not n:
        return None
    hits = _cached(("artist-by-name", n, 1), lambda: _client().search_artists(name, limit=5), [], budget)
    exact = [f for f in (_artist_facts(a) for a in hits or []) if f and _norm(f["name"]) == n]
    if len({str(f["provider_id"]) for f in exact}) != 1:
        return None
    return _remember(db, "artist", exact[0]["provider_id"], **exact[0])


def only_artist_for(name: str) -> Optional[str]:
    """the id of the one artist deezer's search has for a name, however deezer
    spells it: '' for none or several, None when deezer didn't answer. a loose
    match, only good for asking a person (Artist Merge Review, #2923)"""
    n = _norm(name)
    if not n:
        return ""
    budget = Budget(TIMEOUT_S)
    hits = _cached(("artist-by-name", n, 1), lambda: _client().search_artists(name, limit=5), [], budget)
    if budget.failed:
        return None
    ids = {str(f["provider_id"]) for f in (_artist_facts(a) for a in hits or []) if f}
    return ids.pop() if len(ids) == 1 else ""


def _album_ask(artist: str, album: str, artists: Optional[List[str]] = None):
    """(key, call) of the search for one release by its name, None without one"""
    from core.musicbrainz_service import strip_featuring_credit
    first = next((x for x in (str(a or "").strip() for a in artists or []) if x), artist)
    a, t = _norm(first), _norm(album)
    if not a or not t:
        return None
    bare = strip_featuring_credit(album) or album
    return ("album-by-name", a + "\x00" + t, 1), lambda: _client().search_albums(f"{first} {bare}", limit=5)


def look_ahead_for_albums(wanted: Iterable[Tuple[str, str, Optional[List[str]]]]) -> None:
    """a page of (artist, album, artists) for ``find_album``, started together"""
    for artist, album, artists in wanted:
        ask = _album_ask(artist, album, artists)
        if ask:
            _ask_ahead(*ask)


def find_album(db, artist: str, album: str, artists: Optional[List[str]] = None,
               budget: Optional[Budget] = None) -> Optional[Dict[str, Any]]:
    """the deezer album an artist's release name is, or None: a searched song
    by an artist the library doesn't have links to it (#2574). the title and
    the artist both have to match, so a near miss links nothing.

    ``artists``: every artist the song credits. a collab's album is one of
    theirs, and "BABYMETAL, Electric Callboy" never equals the album's
    artist "BABYMETAL" (#2754): search by the first, accept any of them"""
    from core.musicbrainz_service import strip_featuring_credit
    credited = [str(x).strip() for x in (artists or []) if str(x or "").strip()] or [artist]
    ask = _album_ask(artist, album, artists)
    if not ask:
        return None
    # either title can carry the song's credit where the other has none
    # ("from me to u (feat. Poppy)" / "from me to u", "DEMON'S SHOT" /
    # "DEMON'S SHOT (feat. DEMONDICE)"): compared without it too (#2883).
    # the artist still has to match, so another artist's same title doesn't
    bare = strip_featuring_credit(album) or album
    titles = {_norm(album), _norm(bare)} - {""}
    names = {_norm(x) for x in credited} | {_norm(artist)}
    hits = _cached(*ask, [], budget)
    for al in hits or []:
        facts = _album_facts(al)
        if not facts or _norm(facts.get("artist_name")) not in names:
            continue
        if _norm(facts["name"]) in titles or _norm(strip_featuring_credit(facts["name"])) in titles:
            return _remember(db, "album", facts["provider_id"], **facts)
    return None


def album_row_for(db, provider_id: Any, **facts) -> Dict[str, Any]:
    return _remember(db, "album", provider_id, **facts)


def artist_for_provider_id(db, provider_id: Any, name: str) -> Dict[str, Any]:
    return _remember(db, "artist", provider_id, name=name)


# ── a library artist's deezer artist (#2754) ───────────────────────────────
#
# a library artist without a deezer id was found by its name only, so one
# deezer spells another way (彩糸乃七 / Saishinonana) got no releases you
# don't own on its page, and search listed both. what's found, and what
# isn't, is kept in subsonic_catalogue_links with when it was checked, so
# it's looked for again only once that's stale. never written to the library

DAY = 24 * 3600
# how long a link holds before it's checked again, by what found it. a miss
# is retried sooner: the artist may turn up on deezer
LINK_TTL_S = {"name": 30 * DAY, "alias": 30 * DAY, "album_id": 30 * DAY, "titles": 7 * DAY,
              "none": 3 * DAY}


def library_link(db, lib_artist_id: int) -> Optional[Dict[str, Any]]:
    """{catalogue_id (None: not on deezer), via, checked_at, fresh, row} for
    a library artist looked for before, else None"""
    conn = _conn(db)
    try:
        link = conn.execute("SELECT * FROM subsonic_catalogue_links WHERE library_artist_id = ?",
                            (int(lib_artist_id),)).fetchone()
        if not link:
            return None
        out = dict(link)
        row = None
        if out["catalogue_id"] is not None:
            row = conn.execute("SELECT * FROM subsonic_catalogue WHERE id = ?", (out["catalogue_id"],)).fetchone()
        out["row"] = dict(row) if row else None
        out["fresh"] = (time.time() - float(out["checked_at"] or 0) < LINK_TTL_S.get(out["via"], DAY)
                        and (out["row"] is not None or out["catalogue_id"] is None))
        return out
    finally:
        conn.close()


def save_link(db, lib_artist_id: int, row: Optional[Dict[str, Any]], via: str) -> None:
    """remember what a library artist was found to be (None: not on deezer)"""
    conn = _conn(db)
    try:
        conn.execute("INSERT INTO subsonic_catalogue_links (library_artist_id, catalogue_id, via, checked_at) "
                     "VALUES (?,?,?,?) ON CONFLICT(library_artist_id) DO UPDATE SET "
                     "catalogue_id=excluded.catalogue_id, via=excluded.via, checked_at=excluded.checked_at",
                     (int(lib_artist_id), int(row["id"]) if row else None, via, time.time()))
        conn.commit()
    finally:
        conn.close()


def library_links(db, provider_ids: List[str]) -> Dict[str, int]:
    """{deezer artist id: library artist id} for the ones found to be one"""
    ids = [str(p) for p in provider_ids if p]
    if not ids:
        return {}
    conn = _conn(db)
    try:
        rows = conn.execute(
            "SELECT c.provider_id, l.library_artist_id FROM subsonic_catalogue c "
            "JOIN subsonic_catalogue_links l ON l.catalogue_id = c.id "
            "WHERE c.kind = 'artist' AND c.provider = ? AND c.provider_id IN (%s)"
            % ",".join("?" for _ in ids), (PROVIDER, *ids)).fetchall()
        return {str(r[0]): int(r[1]) for r in rows}
    finally:
        conn.close()


def artist_by_album_id(db, album_provider_id: Any, budget: Optional[Budget] = None) -> Optional[Dict[str, Any]]:
    """the artist of a deezer album the library knows the id of: the surest
    way there is to the artist, whatever their name"""
    raw = _cached(("album-raw", str(album_provider_id), 0),
                  lambda: _client().get_album_raw(album_provider_id), None, budget)
    artist = (raw or {}).get("artist") if isinstance(raw, dict) else None
    facts = _artist_facts(artist) if isinstance(artist, dict) else None
    return _remember(db, "artist", facts["provider_id"], **facts) if facts else None


def with_date(db, row: Dict[str, Any], budget: Optional[Budget] = None) -> Dict[str, Any]:
    """an album row with its release date: one a search found has none, the
    album's own page does (#3122). asked once, then the row has it"""
    if row.get("release_date"):
        return row
    pid = str(row["provider_id"])
    raw = _cached(("album-raw", pid, 0), lambda: _client().get_album_raw(pid), None, budget)
    facts = _album_facts(raw) if isinstance(raw, dict) else None
    if not facts or not facts.get("release_date") or str(facts["provider_id"]) != pid:
        return row
    return _remember(db, "album", pid, **facts)


def _names_close(a: str, b: str) -> bool:
    """two artist names that are near enough the same ("The Beatles" /
    "Beatles", "Sigur Ros" / "Sigur Rós"): folded, one inside the other as
    whole words, or nine tenths alike"""
    from core.acceleration import ratio as sequence_ratio
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    if x == y or f" {x} " in f" {y} " or f" {y} " in f" {x} ":
        return True
    return sequence_ratio(x, y) >= 0.9


def artist_by_albums(db, albums: List[Tuple[str, int]], names: List[str],
                     budget: Optional[Budget] = None) -> Optional[Dict[str, Any]]:
    """the deezer artist whose releases these are, by their titles: ``albums``
    [(title, track count or 0)], the first three asked; ``names`` the library
    artist's name and the others it goes by. a title is weak (every other
    artist has a "Home" single), so it takes two titles pointing at one
    artist more than at any other, or one title with its track count agreeing
    whose artist's name is near the library's. anything less links nothing"""
    votes: Dict[str, set] = {}
    facts_by: Dict[str, Dict[str, Any]] = {}
    counted: Dict[str, bool] = {}
    for title, count in albums[:3]:
        t = _norm(title)
        if not t:
            continue
        hits = _cached(("album-title", t, 10), lambda title=title: _client().search_albums(title, limit=10), [],
                       budget)
        for al in hits or []:
            facts = _album_facts(al)
            if not facts or _norm(facts["name"]) != t or not facts.get("artist_provider_id"):
                continue
            pid = str(facts["artist_provider_id"])
            votes.setdefault(pid, set()).add(t)
            facts_by.setdefault(pid, {"provider_id": pid, "name": facts.get("artist_name")})
            if count and facts.get("track_count") and int(facts["track_count"]) == int(count):
                counted[pid] = True
    if not votes:
        return None
    ranked = sorted(votes.items(), key=lambda kv: len(kv[1]), reverse=True)
    best, titles = ranked[0]
    runner_up = len(ranked[1][1]) if len(ranked) > 1 else 0
    if len(titles) >= 2 and runner_up < len(titles):
        return _remember(db, "artist", best, name=facts_by[best].get("name"))
    agree = [pid for pid in votes if counted.get(pid)
             and any(_names_close(facts_by[pid].get("name") or "", n) for n in names)]
    if len(agree) == 1:
        return _remember(db, "artist", agree[0], name=facts_by[agree[0]].get("name"))
    return None


__all__ = ["SWITCH", "XARTIST", "XALBUM", "enabled", "get", "search", "releases", "tracklist",
           "top_tracks", "find_artist", "find_album", "artist_for_provider_id", "album_row_for", "artist_id3",
           "album_id3", "library_link", "save_link", "library_links", "artist_by_album_id",
           "artist_by_albums", "Budget"]
