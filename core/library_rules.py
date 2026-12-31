"""secondary library rules (#2332) and more libraries of the same kind.

some music belongs in its own folder: holiday music that listener accounts
only see in december, kids' music, classical, karaoke, the obscure stuff no
metadata source knows. the media server gets that folder as a library of its
own, and SoulSync files matching albums there instead of the main library.

- the secondary library is the first one. its folder and match rules live in
  settings, library section (off by default): ``secondary_enabled``,
  ``secondary_path``, ``secondary_name``, ``secondary_match_holiday``
  (core/holiday_music.py's album guess and the album and artist holiday
  flags), ``secondary_genres`` (genre contains any of these) and
  ``secondary_album_titles`` (album title matches any of these, whole words).
  terms are split on | or commas. any rule matching is enough.
- more libraries (``library.extra_libraries``, a list) come after it, in
  order: each one a name, a folder and its own rules. on top of the ones
  above, their ``genres`` also match through the genre tree (#2373, so
  baroque counts for classical), ``keywords`` are whole words in the album
  title, the album artist or a genre (karaoke, instrumental), and
  ``unmatched`` takes albums no metadata source matched. the first library
  whose rules match takes the album.
- the decision is made for the ALBUM, never the track: only what is true of
  every track on it counts (the album title, the album's genres, the album
  artist's main genre, an album or artist flag). an album that is already
  in the library stays where its files are, so a late track never splits it.
- downloads: ``secondary_root_for_context`` is asked by
  core.imports.paths.transfer_root_for_context, the one place a download's
  library folder is decided. the naming template is unchanged; only the root
  differs. own-library profiles, lidarr and audiobook routes keep their own
  folders.
- albums already owned: ``plan_move`` / ``move_owned`` preview and move the
  albums a library's rules match from the main folder to that library's
  folder, at the same relative path, the same way an audiobook route moves
  an artist's albums. nothing moves until someone asks.
- visibility: ``visibility_check`` compares the files in a folder with what
  the media server returned on its last scan.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("library_rules")

PREFIX = "library.secondary_"
DEFAULTS: Dict[str, Any] = {
    "enabled": False,
    "path": "",
    "name": "Holiday",
    "match_holiday": True,
    "genres": "",
    "album_titles": "",
}
# the secondary library's id; the libraries after it carry their own
SECONDARY_ID = "secondary"
EXTRA_KEY = "library.extra_libraries"
MAX_EXTRA = 20


def _terms(value: Any) -> List[str]:
    if isinstance(value, (list, tuple)):
        raw = [str(v) for v in value]
    else:
        raw = re.split(r"[|,;\n]", str(value or ""))
    out: List[str] = []
    for term in raw:
        term = re.sub(r"\s+", " ", term).strip().casefold()
        if term and term not in out:
            out.append(term)
    return out


@dataclass
class Rules:
    enabled: bool = False
    path: str = ""
    name: str = "Holiday"
    match_holiday: bool = True
    genres: List[str] = field(default_factory=list)
    album_titles: List[str] = field(default_factory=list)
    id: str = SECONDARY_ID
    keywords: List[str] = field(default_factory=list)
    unmatched: bool = False
    # genres also match through the genre tree (#2373). the secondary library
    # keeps the plain "genre contains" it always had
    roll_up: bool = False
    # the folder as saved (before docker resolution), for library.music_paths
    raw_path: str = ""
    # set by all_rules: the folder is an earlier library's, or nests with it
    clash: str = ""

    @property
    def has_rule(self) -> bool:
        return (self.match_holiday or bool(self.genres) or bool(self.album_titles)
                or bool(self.keywords) or self.unmatched)

    @property
    def problem(self) -> str:
        """why the rules can't work as saved, or ''"""
        if not self.path:
            return "no folder set"
        if not self.has_rule:
            return "no rule set"
        try:
            from core.imports.paths import shared_transfer_root
            main = os.path.normpath(shared_transfer_root())
        except Exception:  # noqa: BLE001
            main = ""
        # a folder inside the main library (or around it) would show up in the
        # main media server library too, and its albums could never be told apart
        if main and (is_under(self.path, main) or is_under(main, self.path)):
            return "the folder is inside the main library folder (or holds it)"
        return self.clash

    @property
    def active(self) -> bool:
        """on, with a folder of its own outside the main library, and a rule"""
        return bool(self.enabled and not self.problem)

    def to_json(self) -> Dict[str, Any]:
        out = {"enabled": self.enabled, "path": self.path, "name": self.name,
               "match_holiday": self.match_holiday, "genres": list(self.genres),
               "album_titles": list(self.album_titles), "active": self.active,
               "problem": self.problem if self.enabled else ""}
        if self.id != SECONDARY_ID:
            out.update(id=self.id, keywords=list(self.keywords), unmatched=self.unmatched)
        return out


def _config() -> Any:
    try:
        from core.settings import config_manager
        return config_manager
    except Exception:  # noqa: BLE001
        return None


def _resolve(raw_path: str) -> str:
    if not raw_path:
        return ""
    try:
        from core.imports.paths import config_root_path
        return config_root_path(raw_path)
    except Exception:  # noqa: BLE001
        return raw_path


def rules(config: Any = None) -> Rules:
    """the secondary library's saved rules, every key with its default"""
    if config is None:
        config = _config()
    get = getattr(config, "get", None)

    def read(key: str) -> Any:
        default = DEFAULTS[key]
        if get is None:
            return default
        try:
            value = get(PREFIX + key, default)
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value

    raw_path = str(read("path") or "").strip()
    return Rules(
        enabled=read("enabled") is True,
        path=_resolve(raw_path),
        name=str(read("name") or DEFAULTS["name"]).strip() or DEFAULTS["name"],
        match_holiday=read("match_holiday") is not False,
        genres=_terms(read("genres")),
        album_titles=_terms(read("album_titles")),
        raw_path=raw_path,
    )


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", str(value or "").casefold()).strip("-")[:40]


def extra_rules(config: Any = None) -> List[Rules]:
    """the libraries after the secondary one, in their saved order. an entry
    is {id, enabled, name, path, genres, keywords, unmatched, match_holiday}"""
    if config is None:
        config = _config()
    try:
        raw = config.get(EXTRA_KEY, []) if config is not None else []
    except Exception:  # noqa: BLE001
        raw = []
    if not isinstance(raw, list):
        return []
    if len(raw) > MAX_EXTRA:
        # a save refuses more (validate_extra_libraries); a hand-edited
        # config is said, not cut quietly
        logger.warning("[Secondary library] %d more libraries saved, only the first %d are used",
                       len(raw), MAX_EXTRA)
    out: List[Rules] = []
    seen = {SECONDARY_ID}
    for index, item in enumerate(raw[:MAX_EXTRA]):
        if not isinstance(item, dict):
            continue
        rid = _slug(item.get("id")) or f"library-{index + 2}"
        while rid in seen:
            rid += "-x"
        seen.add(rid)
        raw_path = str(item.get("path") or "").strip()
        out.append(Rules(
            id=rid,
            enabled=item.get("enabled") is True,
            path=_resolve(raw_path),
            raw_path=raw_path,
            name=str(item.get("name") or "").strip() or f"Library {index + 2}",
            match_holiday=item.get("match_holiday") is True,
            genres=_terms(item.get("genres")),
            album_titles=[],
            keywords=_terms(item.get("keywords")),
            unmatched=item.get("unmatched") is True,
            roll_up=True,
        ))
    return out


def _own_library_roots() -> List[str]:
    """every profile's own library folder (#1199)"""
    try:
        from core.imports.paths import library_root_for_profile
        from core.library_scope import own_library_supported
        if not own_library_supported():
            return []
        from database.music_database import get_database
        return [root for root in (library_root_for_profile(p["id"], announce=False)
                                  for p in get_database().get_own_library_profiles() or [])
                if root]
    except Exception as exc:  # noqa: BLE001 - no profiles readable: none to keep clear of
        logger.debug("own library folders unavailable: %s", exc)
        return []


# what reserved_folders found, for a minute: all_rules runs on hot paths
_reserved_cache: Dict[str, Any] = {}
_RESERVED_SECONDS = 60.0


def reserved_folders(config: Any = None) -> List[Tuple[str, str]]:
    """(what, folder) for every folder a library may not be, sit in or hold:
    the own libraries, the audiobook folder, the lidarr imports folder, and
    the download and staging folders"""
    if config is None:
        now = time.monotonic()
        hit = _reserved_cache.get("value")
        if hit is not None and now - _reserved_cache.get("at", 0.0) < _RESERVED_SECONDS:
            return hit
    cfg = config if config is not None else _config()
    out: List[Tuple[str, str]] = [("a profile's own library", root) for root in _own_library_roots()]
    for what, key in (("the audiobook folder", "library.audiobooks_path"),
                      ("the Lidarr imports folder", "lidarr_download.transfer_path"),
                      ("the download folder", "soulseek.download_path"),
                      ("the import staging folder", "import.staging_path")):
        try:
            raw = str(cfg.get(key, "") or "").strip() if cfg is not None else ""
        except Exception:  # noqa: BLE001
            raw = ""
        if raw:
            out.append((what, _resolve(raw)))
    if config is None:
        _reserved_cache.update(value=out, at=time.monotonic())
    return out


def all_rules(config: Any = None) -> List[Rules]:
    """every library in the order they are asked: the secondary one, then
    the rest as saved. a library whose folder is an earlier working
    library's (or nests with it) can't work: its albums could never be told
    apart. the libraries after the secondary one also keep clear of the own
    libraries, the audiobook, lidarr, download and staging folders"""
    out = [rules(config), *extra_rules(config)]
    reserved: Optional[List[Tuple[str, str]]] = None
    working: List[Rules] = []
    for current in out:
        if current.path and current.id != SECONDARY_ID and not current.problem:
            if reserved is None:
                reserved = reserved_folders(config)
            for what, folder in reserved:
                if folder and (is_under(current.path, folder) or is_under(folder, current.path)):
                    current.clash = f"the folder is {what}, inside it or around it"
                    break
        if current.path and not current.clash:
            for earlier in working:
                if is_under(current.path, earlier.path) or is_under(earlier.path, current.path):
                    current.clash = f"the folder is {earlier.name}'s, or inside it"
                    break
        if current.active:
            working.append(current)
    return out


def validate_extra_libraries(value: Any) -> str:
    """why a saved library.extra_libraries can't be taken, or ''. the shape
    and the count; a folder that clashes is saved and shown as the library's
    problem instead, so a half-typed folder never blocks the save"""
    if not isinstance(value, list):
        return "More libraries must be a list."
    if len(value) > MAX_EXTRA:
        return f"At most {MAX_EXTRA} more libraries."
    seen = set()
    for index, item in enumerate(value, 1):
        if not isinstance(item, dict):
            return f"Library {index} must be an object."
        for key in ("enabled", "unmatched", "match_holiday"):
            if key in item and not isinstance(item[key], bool):
                return f"Library {index}: {key} must be true or false."
        for key in ("id", "name", "path", "genres", "keywords"):
            if key in item and item[key] is not None and not isinstance(item[key], str):
                return f"Library {index}: {key} must be text."
        rid = _slug(item.get("id"))
        if rid and (rid in seen or rid == SECONDARY_ID):
            return f"Library {index}: the id {rid} is used twice."
        seen.add(rid)
    return ""


def active_list(config: Any = None) -> List[Rules]:
    """the libraries that are on and can work, first match first"""
    return [current for current in all_rules(config) if current.active]


def library_by_id(library_id: Any, config: Any = None) -> Optional[Rules]:
    wanted = str(library_id or SECONDARY_ID)
    return next((r for r in all_rules(config) if r.id == wanted), None)


def active_rules() -> Optional[Rules]:
    """the secondary library when it is on, else None"""
    current = rules()
    return current if current.active else None


def secondary_root() -> Optional[str]:
    """the secondary folder when the rules are on, else None"""
    current = active_rules()
    return current.path if current else None


def secondary_roots() -> List[str]:
    """every library folder that is on, the secondary one first"""
    return [current.path for current in active_list()]


def is_under(path: Any, root: Any) -> bool:
    if not path or not root:
        return False
    p, r = os.path.normpath(str(path)), os.path.normpath(str(root))
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


# ── the album decision (pure) ───────────────────────────────────────────────

def _word_match(term: str, text: str) -> bool:
    return bool(re.search(r"(?<![\w])" + re.escape(term) + r"(?![\w])", text, re.I))


def album_matches(current: Rules, *, artist: Any = "", album: Any = "",
                  album_genres: Iterable[Any] = (), artist_genres: Iterable[Any] = (),
                  overrides: Optional[Dict[Tuple[str, str], bool]] = None,
                  unmatched: bool = False) -> Tuple[bool, str]:
    """(goes to this library's folder, why) for one album. why is 'holiday',
    'genre', 'album title', 'keyword', 'unmatched' or ''. ``unmatched``: no
    metadata source matched the album"""
    from core import holiday_music as H
    album_text = str(album or "")
    genres = H._genre_list(list(album_genres or []))
    # the artist's main genre only: what the artist usually makes is not what
    # this album is
    main = H._genre_list(list(artist_genres or []))[:1]
    if current.match_holiday:
        flagged = None
        if overrides:
            for scope in ("album", "artist"):
                key = H.match_key(scope, artist, album_text)
                if key.strip("|") and (scope, key) in overrides:
                    flagged = overrides[(scope, key)]
                    break
        if flagged is True:
            return True, "holiday"
        # the album's own genres, not the artist's (core/holiday_music.py)
        if flagged is None and H.album_says_holiday(album_text, genres, artist=artist):
            return True, "holiday"
    if current.genres:
        if current.roll_up:
            # the genre itself or one it rolls up to (#2373), never a piece of
            # a name: neoclassical metal is not classical, trap is not rap
            if _rolls_up_to(current.genres, [*genres, *main]):
                return True, "genre"
        else:
            # the secondary library's "genre contains", as it always was
            for g in [*genres, *main]:
                text = str(g or "").casefold()
                if any(term in text for term in current.genres):
                    return True, "genre"
    if current.album_titles and album_text:
        if any(_word_match(term, album_text) for term in current.album_titles):
            return True, "album title"
    if current.keywords:
        texts = [t for t in (album_text, str(artist or ""), *[str(g) for g in [*genres, *main]]) if t]
        if any(_word_match(term, t) for term in current.keywords for t in texts):
            return True, "keyword"
    if current.unmatched and unmatched:
        return True, "unmatched"
    return False, ""


# the genre tree with the user's own parent lines, built once a minute at most
_tree_cache: Dict[str, Any] = {}


def _genre_parents() -> Dict[str, str]:
    from core import genre_tree
    now = time.monotonic()
    if _tree_cache.get("value") is None or now - _tree_cache.get("at", 0.0) > 60.0:
        _tree_cache.update(value=genre_tree.parents_for(_config()), at=now)
    return _tree_cache["value"]


def _rolls_up_to(terms: List[str], genres: Iterable[Any]) -> bool:
    """a genre that is one of the terms, or whose parent (or grandparent) in
    the genre tree (#2373) is: baroque and opera count for classical"""
    try:
        from core import genre_tree
        parents = _genre_parents()
        allowed = {genre_tree._norm(term) for term in terms} - {""}
        return any(genre_tree.nearest_allowed(g, allowed, parents) for g in genres if g)
    except Exception as exc:  # noqa: BLE001 - no tree: the plain match stands
        logger.debug("genre tree unavailable: %s", exc)
        return False


def album_is_unmatched(artist: Any, *ids: Any, looked: bool = True) -> bool:
    """no metadata source matched this album: the made-up Unknown Artist an
    unidentified import is filed under (#1202), or no provider id at all
    after something looked for one (``looked``). an album nothing looked for
    yet (a media server scan before enrichment) is not unmatched"""
    if str(artist or "").strip().casefold() == "unknown artist":
        return True
    if not looked:
        return False
    for value in ids:
        if isinstance(value, dict):
            if any(str(v or "").strip() for v in value.values()):
                return False
        elif isinstance(value, str) and value.strip().startswith("{"):
            try:
                parsed = json.loads(value)
            except ValueError:
                parsed = {}
            if isinstance(parsed, dict) and any(str(v or "").strip() for v in parsed.values()):
                return False
        elif str(value or "").strip():
            return False
    return True


# ── downloads ───────────────────────────────────────────────────────────────

# a batch's tracks are decided once per album: the first track's answer is the
# album's, even if a later track's context carries other genres
_decided: Dict[Tuple[str, str, str], Tuple[float, bool]] = {}
_decided_lock = threading.Lock()
_DECIDED_SECONDS = 6 * 3600.0


def _forget_decided() -> None:
    """drop the cached album decisions only (an album just moved)"""
    with _decided_lock:
        _decided.clear()


def forget_decisions() -> None:
    with _decided_lock:
        _decided.clear()
    _reserved_cache.clear()
    _tree_cache.clear()


def _album_of_context(context: Dict[str, Any]) -> Tuple[str, str, List[Any], List[Any]]:
    """(album artist, album title, album genres, artist genres) of an import"""
    from core.imports.context import (
        extract_artist_name,
        get_import_clean_album,
        get_import_context_album,
        get_import_context_artist,
        get_import_track_info,
        has_real_album_name,
    )
    album_ctx = get_import_context_album(context)
    artist_ctx = get_import_context_artist(context)
    track_info = get_import_track_info(context)
    album = str(album_ctx.get("name") or album_ctx.get("title") or "")
    if not has_real_album_name(album):
        album = get_import_clean_album(context, default="") or ""
    artist = ""
    album_artists = album_ctx.get("artists")
    if isinstance(album_artists, (list, tuple)) and album_artists:
        artist = extract_artist_name(album_artists[0])
    elif album_artists:
        artist = extract_artist_name(album_artists)
    artist = artist or extract_artist_name(artist_ctx)
    if not artist:
        artists = track_info.get("artists") or []
        if isinstance(artists, (list, tuple)) and artists:
            artist = extract_artist_name(artists[0])
    album_genres = list(album_ctx.get("genres") or [])
    track_album = track_info.get("album")
    if isinstance(track_album, dict):
        album_genres.extend(track_album.get("genres") or [])
    artist_genres = list(artist_ctx.get("genres") or [])
    return artist, album, album_genres, artist_genres


def _context_unmatched(context: Dict[str, Any], artist: str) -> bool:
    """no metadata source matched this download: no provider album or track
    id after the import's own identification looked for one and fell back to
    the file's tags (auto-import's ``source: tags``), or the Unknown Artist
    an unidentified file is filed under. a plain download with no metadata
    context is not unmatched: nothing looked yet"""
    from core.imports.context import (
        get_import_source,
        get_provider_source_ids,
        is_real_provider_album_id,
    )
    ids = get_provider_source_ids(context)
    album_id = ids.get("album_id") if is_real_provider_album_id(ids.get("album_id")) else ""
    looked = get_import_source(context).strip().casefold() == "tags"
    return album_is_unmatched(artist, album_id, ids.get("track_id"), looked=looked)


_FILE_PATHS_SQL = (
    "SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
    " WHERE t.album_id = ? AND COALESCE(f.file_state, 'active') = 'active'"
    " AND f.path IS NOT NULL AND TRIM(f.path) <> '' LIMIT 50")


def _album_paths(conn: Any, album_ids: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for album_id in album_ids:
        out.extend(r[0] for r in conn.execute(_FILE_PATHS_SQL, (int(album_id),)).fetchall())
    return out


def _albums_by_provider_id(conn: Any, source: str, provider_album_id: str) -> List[int]:
    """the library albums carrying this provider album id, on an index only"""
    from core.library2.provider_ids import (
        ALBUM_EXTERNAL_ID_INDEXED,
        indexed_provider_id_sql,
        normalize_provider_name,
    )
    provider = normalize_provider_name(source)
    if not provider or not provider_album_id:
        return []
    if provider not in ("spotify", "musicbrainz") and provider not in ALBUM_EXTERNAL_ID_INDEXED:
        return []
    expression = indexed_provider_id_sql(provider)
    if not expression:
        return []
    return [int(r[0]) for r in conn.execute(
        f"SELECT id FROM lib2_albums WHERE {expression} = ? LIMIT 5",
        (str(provider_album_id),)).fetchall()]


def _library_album(database: Any, artist: str, album: str,
                   context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """what the library already knows about this album: its genres, its
    artist's genres and where its files are. found by its library album id
    (``_library_album_id``, set by reorganize and the other callers that
    file a track the library already has), then by the provider album id,
    then by the album title on the artist's library ids. an album the
    provider names differently from the library (a remaster suffix, an
    artist in another script) is still found by the first two"""
    out: Dict[str, Any] = {"album_genres": [], "artist_genres": [], "paths": [], "album_ids": []}
    if database is None:
        return out
    try:
        with database._get_connection() as conn:
            album_ids: List[int] = []
            context = context or {}
            lib_id = context.get("_library_album_id")
            if lib_id not in (None, ""):
                try:
                    album_ids = [int(r[0]) for r in conn.execute(
                        "SELECT id FROM lib2_albums WHERE id = ?", (int(lib_id),)).fetchall()]
                except (TypeError, ValueError):
                    album_ids = []
            if not album_ids and context:
                from core.imports.context import get_import_source, get_provider_source_ids
                provider_album = get_provider_source_ids(context).get("album_id") or ""
                album_ids = _albums_by_provider_id(conn, get_import_source(context), provider_album)
            artist_ids: List[int] = []
            if artist:
                from core.library2.artist_lookup import artist_ids_named
                artist_ids = artist_ids_named(conn, artist)
            if not album_ids and album and artist_ids:
                marks = ",".join("?" for _ in artist_ids)
                album_ids = [int(r[0]) for r in conn.execute(
                    f"SELECT id FROM lib2_albums WHERE LOWER(title) = LOWER(?)"
                    f" AND primary_artist_id IN ({marks}) LIMIT 5",
                    (album, *artist_ids)).fetchall()]
            if album_ids:
                marks = ",".join("?" for _ in album_ids)
                for genres, artist_genres in conn.execute(
                        f"SELECT al.genres, ar.genres FROM lib2_albums al"
                        f" JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
                        f" WHERE al.id IN ({marks})", album_ids).fetchall():
                    out["album_genres"].extend(_json_list(genres))
                    if not out["artist_genres"]:
                        out["artist_genres"] = _json_list(artist_genres)
                out["paths"] = _album_paths(conn, album_ids)
                out["album_ids"] = list(album_ids)
            if not out["artist_genres"] and artist_ids:
                row = conn.execute("SELECT genres FROM lib2_artists WHERE id=?",
                                   (artist_ids[0],)).fetchone()
                if row and row[0]:
                    out["artist_genres"] = _json_list(row[0])
    except Exception as exc:  # noqa: BLE001 - no library tables, nothing known
        logger.debug("library lookup for %s / %s failed: %s", artist, album, exc)
    return out


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    text = str(value or "").strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, list) else []
        except ValueError:
            return []
    return [text] if text else []


def _root_of(paths: Iterable[Any], libraries: List[Rules]) -> Optional[Rules]:
    """the library whose folder holds these files, or None (the main one)"""
    return next((lib for lib in libraries if any(is_under(p, lib.path) for p in paths)), None)


def decide_album(artist: str, album: str, album_genres: Iterable[Any] = (),
                 artist_genres: Iterable[Any] = (), *, database: Any = None,
                 libraries: Optional[List[Rules]] = None,
                 unmatched: bool = False,
                 context: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """the folder of the first library this album goes to, or None for the
    main library. an album the library already has stays where its files are"""
    libraries = active_list() if libraries is None else libraries
    if not libraries or not (artist or album):
        return None
    from core import holiday_music as H
    key = (H.norm(artist), H.norm(album), "|".join(lib.path for lib in libraries))
    now = time.monotonic()
    with _decided_lock:
        hit = _decided.get(key)
        if hit and now - hit[0] < _DECIDED_SECONDS:
            return hit[1]
    if database is None:
        try:
            from database.music_database import get_database
            database = get_database()
        except Exception:  # noqa: BLE001
            database = None
    known = _library_album(database, artist, album, context)
    paths = known["paths"]
    chosen: Optional[Rules] = None
    if paths:
        # the album is here already: it stays together where it is
        chosen = _root_of(paths, libraries)
        why = "already there" if chosen else "already in the main library"
    else:
        why = ""
        overrides = None
        for lib in libraries:
            if lib.match_holiday and overrides is None:
                overrides = H.load_overrides(database)
            hit, why = album_matches(
                lib, artist=artist, album=album,
                album_genres=[*album_genres, *known["album_genres"]],
                artist_genres=list(artist_genres) or known["artist_genres"],
                overrides=overrides if lib.match_holiday else None, unmatched=unmatched)
            if hit:
                chosen = lib
                break
    answer = chosen.path if chosen else None
    with _decided_lock:
        _decided[key] = (now, answer)
    if chosen:
        logger.info("[Secondary library] %s / %s goes to %s (%s)", artist, album,
                    chosen.name, why)
    return answer


def _current_root(context: Dict[str, Any], libraries: List[Rules]) -> Tuple[bool, Optional[str]]:
    """(known, folder) for a file the library already has: reorganize and
    the other callers that file a track the library holds pass the file's
    current path (``_library_current_path``), and the file keeps the library
    it is in. known is False when no current path was passed"""
    current = str(context.get("_library_current_path") or "").strip()
    if not current:
        return False, None
    held = _root_of([current], libraries)
    if held:
        return True, held.path
    # a library turned off, or one whose folder clashes now, still holds
    # its files: they stay where they are until the user moves them. never
    # one around or inside the main folder, which would take main's files
    try:
        main = _main_root()
    except Exception:  # noqa: BLE001
        main = ""
    configured = [lib for lib in all_rules() if lib.path and not (
        main and (is_under(main, lib.path) or is_under(lib.path, main)))]
    held = _root_of([current], configured)
    return True, held.path if held else None


def secondary_root_for_context(context: Any, database: Any = None) -> Optional[str]:
    """the folder of the first library this download's album matches, else
    None. never raises: a broken rule files the download in the main library"""
    if not isinstance(context, dict):
        return None
    try:
        # an album moving to a library now: its new tracks go there too, never
        # into the folder it is leaving
        moving = moving_root(context, database)
        if moving:
            return moving
        libraries = active_list()
        # a file the library has keeps its folder, even with every library off
        known, root = _current_root(context, libraries)
        if known:
            return root
        if not libraries:
            return None
        artist, album, album_genres, artist_genres = _album_of_context(context)
        unmatched = (any(lib.unmatched for lib in libraries)
                     and _context_unmatched(context, artist))
        return decide_album(artist, album, album_genres, artist_genres, database=database,
                            libraries=libraries, unmatched=unmatched, context=context)
    except Exception as exc:  # noqa: BLE001
        logger.debug("secondary library rule skipped: %s", exc)
    return None


# ── albums already owned ────────────────────────────────────────────────────

def _main_root() -> str:
    from core.imports.paths import shared_transfer_root
    return os.path.normpath(shared_transfer_root())


def _db(database: Any = None) -> Any:
    if database is not None:
        return database
    from database.music_database import get_database
    return get_database()


def prefix_range(folder: Any) -> Tuple[str, str]:
    """(low, high) so that ``path >= low AND path < high`` is every path
    inside ``folder``: the path index serves it, where ``substr(path, ...)``
    read every file row"""
    low = str(folder).rstrip("/\\") + os.sep
    return low, low[:-1] + chr(ord(low[-1]) + 1)


_TRACK_IDS_SQL = (
    "SELECT 1 FROM lib2_tracks WHERE album_id = ? AND ("
    " NULLIF(TRIM(COALESCE(spotify_id, '')), '') IS NOT NULL"
    " OR NULLIF(TRIM(COALESCE(musicbrainz_id, '')), '') IS NOT NULL"
    " OR NULLIF(TRIM(COALESCE(isrc, '')), '') IS NOT NULL"
    " OR (external_ids IS NOT NULL AND external_ids NOT IN ('', '{}'))) LIMIT 1")


def _sources_that_must_say_no() -> Set[str]:
    """the metadata sources whose not_found settles "no metadata match": the
    configured primary source and MusicBrainz. one small source (audiodb,
    jiosaavn) not knowing an album says nothing about the others"""
    must = {"musicbrainz"}
    try:
        from core.metadata.registry import get_configured_primary_source
        primary = str(get_configured_primary_source() or "").strip().lower()
    except Exception:  # noqa: BLE001
        primary = ""
    from core.library2.match_status import SERVICES
    if primary in {name for name, _label, _types in SERVICES}:
        must.add(primary)
    return must


def ledger_says_unmatched(states: Dict[str, str], must: Iterable[str]) -> bool:
    """the attempt ledger (service -> status) settles that no source knows
    the album: every source in ``must`` answered not_found, none matched or
    was set by hand, and none failed (an error is a source that could not
    answer, not one that said no). a source in ``must`` not asked yet is
    still pending, so not settled"""
    if set(states.values()) & {"matched", "manual", "error"}:
        return False
    return all(states.get(service) == "not_found" for service in must)


def _owned_album_unmatched(conn: Any, album_id: int, artist: Any, album_ids: List[Any],
                           must: Optional[Set[str]] = None) -> bool:
    """no metadata source matched this album you own: no id on the album or
    on any of its tracks, and the primary source and MusicBrainz have both
    looked and said no (ledger_says_unmatched). an album nothing has looked
    for yet, a media server scan before enrichment, is not unmatched"""
    if str(artist or "").strip().casefold() == "unknown artist":
        return True
    if not album_is_unmatched(artist, *album_ids):
        return False
    if conn.execute(_TRACK_IDS_SQL, (int(album_id),)).fetchone():
        return False
    try:
        states = {str(r[0]): str(r[1]) for r in conn.execute(
            "SELECT service, status FROM lib2_provider_attempts WHERE entity_type = 'album'"
            " AND entity_id = ?", (int(album_id),)).fetchall()}
    except Exception:  # noqa: BLE001 - no ledger: nothing has looked
        return False
    return ledger_says_unmatched(states, _sources_that_must_say_no() if must is None else must)


def _ordered_up_to(current: Rules) -> List[Rules]:
    """the working libraries asked before ``current``, then ``current``"""
    ids = [lib.id for lib in all_rules()]
    if current.id not in ids:
        return [current]
    before = [lib for lib in active_list()
              if lib.id != current.id and ids.index(lib.id) < ids.index(current.id)]
    return [*before, current]


def matching_owned_albums(database: Any = None, current: Optional[Rules] = None) -> List[Dict[str, Any]]:
    """the albums in the main library folder whose first matching library is
    ``current`` (the secondary one by default), with why. an album an earlier
    library takes is that library's. an owned album has had its genres filled
    in by now, and a holiday album is also one where half or more of its songs
    are holiday music"""
    current = current or active_rules()
    if current is None:
        return []
    database = _db(database)
    from core import holiday_music as H
    from core.library2.library_roots import normalize_prefix
    ordered = _ordered_up_to(current)
    main = normalize_prefix(_main_root())
    any_holiday = any(lib.match_holiday for lib in ordered)
    any_unmatched = any(lib.unmatched for lib in ordered)
    overrides = H.load_overrides(database) if any_holiday else None
    mostly_holiday = set(H.holiday_album_ids(database)) if any_holiday else set()
    must = _sources_that_must_say_no() if any_unmatched else set()
    low, high = prefix_range(main)
    out: List[Dict[str, Any]] = []
    with database._get_connection() as conn:
        rows = conn.execute(
            "SELECT al.id, al.title, ar.name, al.genres, ar.genres, al.spotify_id,"
            " al.musicbrainz_id, al.musicbrainz_release_group_id, al.external_ids"
            " FROM lib2_albums al"
            " JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
            " WHERE al.id IN (SELECT DISTINCT t.album_id FROM lib2_track_files f"
            " JOIN lib2_tracks t ON t.id = f.track_id"
            " WHERE f.path >= ? AND f.path < ? AND COALESCE(f.file_state, 'active') = 'active'"
            " AND f.owner_profile_id IS NULL)",
            (low, high)).fetchall()
        for album_id, title, artist, album_genres, artist_genres, *album_ids in rows:
            unmatched = any_unmatched and _owned_album_unmatched(conn, album_id, artist,
                                                                album_ids, must)
            taker, why = None, ""
            for lib in ordered:
                hit, why = album_matches(lib, artist=artist, album=title,
                                         album_genres=_json_list(album_genres),
                                         artist_genres=_json_list(artist_genres),
                                         overrides=overrides if lib.match_holiday else None,
                                         unmatched=unmatched)
                if not hit and lib.match_holiday and int(album_id) in mostly_holiday:
                    flagged = (overrides or {}).get(("album", H.match_key("album", artist, title)))
                    if flagged is not False:
                        hit, why = True, "holiday"
                if hit:
                    taker = lib
                    break
            if taker is not None and taker.id == current.id:
                out.append({"album_id": int(album_id), "title": title, "artist": artist, "why": why})
    return out


def plan_move(database: Any = None, library: Any = None) -> Dict[str, Any]:
    """what moving the matching owned albums to ``library`` (an id, the
    secondary library by default) would do, nothing touched.
    each album's folder is the folder holding all its files; it lands at the
    same place under the library's folder, so the naming template still
    holds. items say 'move', 'exists' (something is already there, never
    overwritten) or 'shared folder' (the folder holds other albums too, as
    with files loose in an artist folder: moving it would take them along)"""
    current = library_by_id(library)
    if current is None or not current.active:
        return {"active": False, "items": [],
                "problem": current.problem if current else "no such library"}
    database = _db(database)
    main = _main_root()
    items: List[Dict[str, Any]] = []
    with database._get_connection() as conn:
        for album in matching_owned_albums(database, current):
            paths = [r[0] for r in conn.execute(
                "SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE t.album_id = ? AND COALESCE(f.file_state, 'active') = 'active'"
                " AND f.path IS NOT NULL AND TRIM(f.path) <> ''", (album["album_id"],)).fetchall()]
            inside = [os.path.normpath(p) for p in paths if is_under(p, main)]
            if not inside:
                continue
            folder = os.path.commonpath([os.path.dirname(p) for p in inside])
            item = {**album, "src": folder, "tracks": len(inside)}
            if not is_under(folder, main) or os.path.normpath(folder) == main:
                items.append({**item, "dst": "", "action": "shared folder"})
                continue
            low, high = prefix_range(folder)
            others = conn.execute(
                "SELECT 1 FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE f.path >= ? AND f.path < ? AND COALESCE(f.file_state, 'active') = 'active'"
                " AND t.album_id <> ? LIMIT 1", (low, high, album["album_id"])).fetchone()
            dst = os.path.join(current.path, os.path.relpath(folder, main))
            if others:
                action = "shared folder"
            elif os.path.lexists(dst):
                action = "exists"
            else:
                action = "move"
            items.append({**item, "dst": dst, "action": action})
    items.sort(key=lambda i: (str(i["artist"]).casefold(), str(i["title"]).casefold()))
    return {"active": True, "id": current.id, "name": current.name, "folder": current.path,
            "items": items, "to_move": sum(1 for i in items if i["action"] == "move")}


class NotPreviewed(ValueError):
    """a move asked for albums the current plan would not move"""


def _same_drive(src: str, dst_parent: str) -> bool:
    try:
        return os.stat(src).st_dev == os.stat(dst_parent).st_dev
    except OSError:
        return False


def _stamp(path: str) -> List[int]:
    """[size, mtime_ns] of one file, as the journal keeps it"""
    st = os.stat(path)
    return [int(st.st_size), int(st.st_mtime_ns)]


def _tree_files(root: str) -> Dict[str, List[int]]:
    """every file under root: relative path -> [size, mtime_ns]"""
    out: Dict[str, List[int]] = {}
    for base, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(base, name)
            out[os.path.relpath(full, root)] = _stamp(full)
    return out


# ── moving one album folder, safe through a restart ─────────────────────────
#
# a cross-drive copy fills a hidden folder beside the destination,
# ``.<album>.soulsync-moving``, renamed into place once every file is there
# and checked. the source goes the same way: renamed to ``.<album>.soulsync-old``
# and only the files that were copied and checked are deleted from it. the
# scanner, the folder watcher and adoption skip both (dot folders, and the
# suffixes in core/library/folder_watch_paths.py). each step is written to
# lib2_library_moves first, and recover_moves() finishes or undoes a move a
# restart cut short: before the catalogue points at the copy, the copy goes;
# after, the source files go.

MOVING_SUFFIX = ".soulsync-moving"
OLD_SUFFIX = ".soulsync-old"

_MOVES_DDL = (
    "CREATE TABLE IF NOT EXISTS lib2_library_moves ("
    " album_id INTEGER PRIMARY KEY, src TEXT NOT NULL, dst TEXT NOT NULL,"
    " tmp TEXT NOT NULL, mode TEXT NOT NULL, stage TEXT NOT NULL,"
    " files TEXT, started_at REAL)")

# albums moving now: lib2 album id -> the library folder. a download of one
# of their tracks goes to the library it is moving to (routing asks
# moving_root), so it never lands in a folder that is about to go
_moving: Dict[int, str] = {}
_moving_lock = threading.Lock()
# held while one album moves, and for the whole of a recovery pass: a
# recovery never acts on the journal row of a move that is running. a plain
# lock, taken without waiting by recovery: it tries again later
_moves_lock = threading.Lock()


def _beside(path: str, suffix: str) -> str:
    parent, name = os.path.split(os.path.normpath(path))
    return os.path.join(parent, f".{name}{suffix}")


def _journal(database: Any, album_id: int, **fields: Any) -> None:
    """write a move's step (or, with no fields, drop it: the move is over)"""
    with database._get_connection() as conn:
        conn.execute(_MOVES_DDL)
        if not fields:
            conn.execute("DELETE FROM lib2_library_moves WHERE album_id = ?", (int(album_id),))
        elif "src" in fields:
            conn.execute(
                "INSERT OR REPLACE INTO lib2_library_moves"
                " (album_id, src, dst, tmp, mode, stage, files, started_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (int(album_id), fields["src"], fields["dst"], fields["tmp"], fields["mode"],
                 fields["stage"], json.dumps(fields.get("files")), time.time()))
        else:
            sets = ", ".join(f"{k} = ?" for k in fields)
            values = [json.dumps(v) if k == "files" else v for k, v in fields.items()]
            conn.execute(f"UPDATE lib2_library_moves SET {sets} WHERE album_id = ?",
                         (*values, int(album_id)))
        conn.commit()


def _repoint(database: Any, src: str, dst: str, only: Optional[Iterable[str]] = None) -> int:
    """point the catalogue's paths under src at dst, in one transaction. only
    a file that is really at its new place: with ``only`` (relative paths),
    those files; without, every file that is at dst and gone from src. run
    twice, the second does nothing"""
    from core.library2.track_files import repoint_file_path
    wanted = None if only is None else {os.path.normpath(r) for r in only}
    low, high = prefix_range(src)
    moved = 0
    with database._get_connection() as conn:
        rows = conn.execute(
            "SELECT path FROM lib2_track_files WHERE COALESCE(file_state,'active')<>'deleted'"
            " AND path >= ? AND path < ? UNION"
            " SELECT file_path FROM track_downloads WHERE file_path >= ? AND file_path < ?",
            (low, high, low, high)).fetchall()
        for (old,) in rows:
            rel = os.path.normpath(os.path.relpath(old, src))
            new = os.path.join(dst, rel)
            if wanted is not None:
                if rel not in wanted or not os.path.isfile(new):
                    continue
            elif not os.path.isfile(new) or os.path.lexists(old):
                continue
            repoint_file_path(conn, old, new)
            conn.execute("UPDATE track_downloads SET file_path=? WHERE file_path=?", (new, old))
            conn.execute("UPDATE manual_metadata_files SET file_path=? WHERE file_path=?",
                         (new, old))
            moved += 1
        conn.commit()
    return moved


def _copy_file(src: str, dst: str) -> None:
    """the bytes, then the times and modes when the share allows: SMB and NAS
    shares often refuse those, and they are not what makes the copy good"""
    import shutil
    shutil.copyfile(src, dst)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def _prune_empty(folder: str, stop: str) -> None:
    """remove folder and its parents while they are empty, never stop itself"""
    folder = os.path.normpath(folder)
    while is_under(folder, stop) and folder != os.path.normpath(stop):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def _merge_into(src: str, dst: str) -> Tuple[List[str], List[str]]:
    """move each file under src into dst, never over a file there.
    (moved, kept) relative paths: a kept file is still under src"""
    moved, kept = [], []
    for rel in sorted(_tree_files(src)):
        target = os.path.join(dst, rel)
        if os.path.lexists(target):
            kept.append(rel)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        os.rename(os.path.join(src, rel), target)
        moved.append(rel)
    return moved, kept


def _left_in(folder: str) -> List[str]:
    return [os.path.join(folder, rel) for rel in sorted(_tree_files(folder))] \
        if os.path.isdir(folder) else []


def _copy_is_there(dst: str, rel: str, stamp: List[int], tracked: Set[str]) -> bool:
    """the one rule every delete of a source file goes through: its copy is
    in the new folder right now, the size the source had. a copy the
    catalogue names (a track, retagged since: its size changed) only has to
    be there and not empty"""
    copy = os.path.join(dst, rel)
    try:
        if not os.path.isfile(copy):
            return False
        size = os.path.getsize(copy)
    except OSError:
        return False
    return size == int(stamp[0]) or (os.path.normpath(copy) in tracked and size > 0)


def _delete_compared(src: str, placed: Dict[str, List[int]], dst: str,
                     tracked: Iterable[str] = ()) -> Tuple[List[str], List[str]]:
    """remove the source files that were copied and checked. the folder is
    renamed out of the way first, so a download writing into it now makes a
    new one; a file that changed since it was copied (a retag) or arrived
    since stays, and goes back where it was. a source file is deleted only
    while its copy is in ``dst`` (_copy_is_there): every path that ends here
    inherits that, whatever its journal says. ``tracked`` are the copies the
    catalogue names.
    returns (left, pending): left are files that stay for good (arrived or
    changed during the move); pending are copied files that could not be
    removed yet (open in another program, a share that said no), tried
    again on the next start. while anything is pending the old folder keeps
    its hidden name"""
    import shutil
    tracked = {os.path.normpath(p) for p in tracked}
    placed = {rel: stamp for rel, stamp in placed.items()
              if _copy_is_there(dst, rel, stamp, tracked)}
    tomb = _beside(src, OLD_SUFFIX)
    if os.path.isdir(src) and not os.path.lexists(tomb):
        try:
            os.rename(src, tomb)
        except OSError as exc:
            # windows will not rename a folder with a file open in it
            logger.warning("[Secondary library] could not clear %s yet, will retry: %s", src, exc)
            return [], [os.path.join(src, rel) for rel in placed
                        if os.path.isfile(os.path.join(src, rel))]
    if not os.path.isdir(tomb):
        return _left_in(src), []
    now = _tree_files(tomb)
    pending: List[str] = []
    for rel, stamp in placed.items():
        if now.get(rel) != list(stamp) or not _copy_is_there(dst, rel, stamp, tracked):
            continue
        try:
            os.remove(os.path.join(tomb, rel))
        except OSError as exc:
            logger.warning("[Secondary library] could not remove %s yet, will retry: %s",
                           os.path.join(tomb, rel), exc)
            pending.append(os.path.join(tomb, rel))
    for base, dirs, _files in os.walk(tomb, topdown=False):
        for name in dirs:
            try:
                os.rmdir(os.path.join(base, name))
            except OSError:
                pass
    if pending:
        # the old folder stays hidden with only the files still to remove.
        # everything else in it (a file the library took back, one that
        # arrived or changed) goes back to its place now: a row names it there
        waiting = {os.path.normpath(p) for p in pending}
        back: List[str] = []
        for rel in sorted(_tree_files(tomb)):
            here = os.path.join(tomb, rel)
            if os.path.normpath(here) in waiting:
                continue
            target = os.path.join(src, rel)
            if os.path.lexists(target):
                back.append(here)  # never over a file there: left in the old folder
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.rename(here, target)
            back.append(target)
        return back, pending
    if not _tree_files(tomb):
        shutil.rmtree(tomb, ignore_errors=True)
        return _left_in(src), []
    # something arrived or changed while it moved: it goes back
    if not os.path.lexists(src):
        os.rename(tomb, src)
        return _left_in(src), []
    _moved, kept = _merge_into(tomb, src)
    if not kept:
        shutil.rmtree(tomb, ignore_errors=True)
    return [*_left_in(src), *(os.path.join(tomb, rel) for rel in kept)], []


def _active_paths(database: Any, paths: Iterable[str]) -> Set[str]:
    """the paths an active catalogue file row names"""
    wanted = list(paths)
    found: Set[str] = set()
    with database._get_connection() as conn:
        for start in range(0, len(wanted), 400):
            chunk = wanted[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            found.update(str(r[0]) for r in conn.execute(
                f"SELECT path FROM lib2_track_files WHERE path IN ({marks})"
                f" AND COALESCE(file_state, 'active') = 'active'", chunk).fetchall())
    return found


def _finish_copy(database: Any, album_id: int, src: str, dst: str,
                 files: Dict[str, List[int]], library_root: str, *,
                 placed: Optional[Dict[str, List[int]]] = None,
                 repointed: bool = False) -> Tuple[List[str], List[str]]:
    """the copy is in place: point the catalogue at it, then delete the
    source files it replaces. a failed repoint removes the copy instead.
    the files the catalogue was pointed at (``placed``) are saved in the
    journal, so a retry deletes exactly those, whatever happened to the copy
    since (a retag changes its size). a retry after the repoint
    (``repointed``) never repoints again: a file the scanner took back in
    the meantime keeps its row. a source file an active catalogue row names
    is never deleted, it is left.
    returns (left, pending) as _delete_compared; with anything pending the
    journal stays at "deleting" and the next start tries again"""
    if placed is None:
        placed = {rel: stamp for rel, stamp in files.items()
                  if os.path.isfile(os.path.join(dst, rel))
                  and os.path.getsize(os.path.join(dst, rel)) == stamp[0]}
    else:
        # a retry: a copy gone since (removed by a failed repoint, or by
        # hand) is not placed any more, and its source is never deleted
        placed = {rel: stamp for rel, stamp in placed.items()
                  if os.path.isfile(os.path.join(dst, rel))}
    tomb = _beside(src, OLD_SUFFIX)
    if not repointed:
        # never back from "deleting": a crash after this write would make the
        # next start repoint again, and a failed repoint undo the copies of
        # sources already gone
        _journal(database, album_id, stage="repointing", files=placed)
    try:
        if not repointed:
            _repoint(database, src, dst, only=placed)
    except Exception:
        # the copy goes wherever its source is still there (as it was, or
        # changed since: the source is the one to keep). a copy whose source
        # is gone is the only one left, and stays
        stranded = []
        for rel in placed:
            sources = [os.path.join(base, rel) for base in (src, tomb)]
            if not any(os.path.isfile(p) for p in sources):
                stranded.append(rel)
                continue
            try:
                os.remove(os.path.join(dst, rel))
            except OSError:
                pass
        for base, _dirs, _files in os.walk(dst, topdown=False):
            _prune_empty(base, library_root)
        if stranded:
            # the catalogue must still be pointed at those: the next start
            # tries the repoint again
            logger.warning("[Secondary library] %d file(s) of %s exist only in %s now;"
                           " the catalogue will be pointed there at the next start",
                           len(stranded), src, dst)
            # the journal keeps only those: nothing else is placed any more
            _journal(database, album_id, files={rel: placed[rel] for rel in stranded})
        else:
            _journal(database, album_id)
        raise
    _journal(database, album_id, stage="deleting")
    # a file the catalogue names again (a scan took the old copy back while
    # it could not be removed) stays: deleting it would break that row
    in_use = _active_paths(database, [os.path.join(base, rel) for rel in placed
                                      for base in (src, tomb)])
    kept = [rel for rel in placed
            if os.path.join(src, rel) in in_use or os.path.join(tomb, rel) in in_use]
    deletable = {rel: stamp for rel, stamp in placed.items() if rel not in kept}
    tracked = _active_paths(database, [os.path.join(dst, rel) for rel in deletable])
    try:
        left, pending = _delete_compared(src, deletable, dst, tracked)
    except OSError as exc:
        # the library points at the copy now; the source is only a leftover
        logger.warning("[Secondary library] moved %s, but could not remove the old files yet,"
                       " will retry: %s", src, exc)
        left, pending = [], [*_left_in(src), *_left_in(_beside(src, OLD_SUFFIX))]
    if kept:
        logger.warning("[Secondary library] %d old file(s) of %s are in the library again,"
                       " left where they are", len(kept), src)
    if not pending:
        _journal(database, album_id)
    return left, pending


def _move_folder(src: str, dst: str, *, database: Any = None, album_id: int = 0,
                 library_root: str = "") -> Tuple[List[str], List[str]]:
    """move one album folder and its catalogue paths. on one drive: a rename
    (or, when a download already made the destination, a merge that never
    overwrites), then the repoint; a failed repoint puts the files back.
    across drives: copy into a hidden folder beside the destination, check
    every file arrived whole, rename it into place, repoint, then delete the
    source files that were copied. a failure before the repoint removes only
    what this run wrote. returns (left, pending): files left behind in the
    source for good, and source files not removable yet (retried later)"""
    import shutil
    database = _db(database)
    library_root = library_root or os.path.dirname(dst)
    parent = os.path.dirname(dst)
    os.makedirs(parent, exist_ok=True)
    if _same_drive(src, parent):
        _journal(database, album_id, src=src, dst=dst, tmp="", mode="rename", stage="renaming")
        whole = not os.path.lexists(dst)
        moved: List[str] = []
        try:
            if whole:
                os.rename(src, dst)
            else:
                moved, _kept = _merge_into(src, dst)
            _repoint(database, src, dst)
        except Exception:
            if whole and os.path.isdir(dst) and not os.path.lexists(src):
                os.rename(dst, src)
            for rel in moved:
                back = os.path.join(src, rel)
                os.makedirs(os.path.dirname(back), exist_ok=True)
                os.rename(os.path.join(dst, rel), back)
            _journal(database, album_id)
            raise
        _journal(database, album_id)
        if whole:
            return [], []
        for base, _dirs, _files in os.walk(src, topdown=False):
            _prune_empty(base, os.path.dirname(src))
        return _left_in(src), []
    tmp = _beside(dst, MOVING_SUFFIX)
    if os.path.lexists(tmp):
        raise FileExistsError(f"{tmp} exists: an earlier move is not finished")
    files = _tree_files(src)
    _journal(database, album_id, src=src, dst=dst, tmp=tmp, mode="copy", stage="copying",
             files=files)
    try:
        for rel in files:
            target = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            _copy_file(os.path.join(src, rel), target)
        copied = {rel: stamp[0] for rel, stamp in _tree_files(tmp).items()}
        if copied != {rel: stamp[0] for rel, stamp in files.items()}:
            raise OSError("the copy does not match the source")
        _journal(database, album_id, stage="placing")
        if not os.path.lexists(dst):
            os.rename(tmp, dst)
        else:
            # a download of this album made the folder while it copied
            _moved, kept = _merge_into(tmp, dst)
            for rel in kept:
                files.pop(rel, None)
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)  # only ever this run's copy
        _journal(database, album_id)
        raise
    return _finish_copy(database, album_id, src, dst, files, library_root)


def recover_moves(database: Any = None) -> List[Dict[str, Any]]:
    """run at startup: finish or undo each move a restart cut short. a copy
    not yet in place is removed (the source was never touched); one in
    place is pointed at and its source files deleted; a rename on one drive
    is pointed at wherever its files are now. old files that could not be
    removed (open in another program) are tried again. runs at startup,
    after each media server scan and before each move, never during one.
    never raises"""
    done: List[Dict[str, Any]] = []
    if move_job().get("state") == "running":
        return done  # its own steps are in the journal right now
    # an album moving now (here, or a job that started a moment ago) holds
    # this: its journal row is live. the next start or scan tries again
    if not _moves_lock.acquire(blocking=False):
        return done
    try:
        return _recover_moves(database, done)
    finally:
        _moves_lock.release()


def _recover_moves(database: Any, done: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    import shutil
    try:
        database = _db(database)
        with database._get_connection() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table'"
                                " AND name='lib2_library_moves'").fetchone():
                return done
            rows = conn.execute("SELECT album_id, src, dst, tmp, mode, stage, files"
                                " FROM lib2_library_moves").fetchall()
    except Exception as exc:  # noqa: BLE001
        logger.debug("library move journal unreadable: %s", exc)
        return done
    for album_id, src, dst, tmp, mode, stage, files in rows:
        try:
            if mode == "rename":
                _repoint(database, src, dst)
                outcome = "pointed at its new folder"
            elif stage == "copying":
                shutil.rmtree(tmp, ignore_errors=True)
                outcome = "unfinished copy removed"
            else:
                if tmp and os.path.isdir(tmp):
                    shutil.rmtree(tmp, ignore_errors=True)
                stamps = {k: list(v) for k, v in (json.loads(files or "{}") or {}).items()}
                # from "repointing" on, the journal holds the files the
                # catalogue was pointed at: exactly those, never recounted
                # from the copy. keeps its journal while old files still
                # can't be removed
                saved = stamps if stage in ("repointing", "deleting") else None
                _left, pending = _finish_copy(database, int(album_id), src, dst, stamps,
                                              os.path.dirname(dst), placed=saved,
                                              repointed=stage == "deleting")
                outcome = (f"{len(pending)} old file(s) still in use, will retry" if pending
                           else "finished")
            if mode == "rename" or stage == "copying":
                _journal(database, int(album_id))
            done.append({"album_id": int(album_id), "src": src, "dst": dst, "outcome": outcome})
            logger.info("[Secondary library] a move cut short by a restart: %s -> %s, %s",
                        src, dst, outcome)
        except Exception as exc:  # noqa: BLE001 - the next start tries again
            logger.warning("[Secondary library] could not recover the move of %s: %s", src, exc)
    return done


def moving_root(context: Dict[str, Any], database: Any = None) -> Optional[str]:
    """the library folder this download's album is moving to right now, or None"""
    with _moving_lock:
        moving = dict(_moving)
    if not moving:
        return None
    artist, album, _ag, _arg = _album_of_context(context)
    if database is None:
        try:
            from database.music_database import get_database
            database = get_database()
        except Exception:  # noqa: BLE001
            return None
    known = _library_album(database, artist, album, context)
    return next((moving[a] for a in known.get("album_ids", []) if a in moving), None)


def move_owned(apply: bool = False, database: Any = None,
               album_ids: Optional[Iterable[int]] = None, library: Any = None,
               progress: Any = None, say: Any = None) -> Dict[str, Any]:
    """preview (default) or move the owned albums ``library`` (an id, the
    secondary library by default) matches. a move needs the ``album_ids``
    a preview showed, and refuses (NotPreviewed) when any of them is not
    one the plan moves now: the rules changed since. a move is the folder
    on disk and every catalogue path under it in one go, the same as an
    audiobook route's move (core/audiobook_routing.py). nothing is
    overwritten or deleted, except artist folders the move left empty. a
    media server scan is asked for after. ``progress(done, total)`` is
    called after each album, ``say(words)`` when it waits before the first"""
    plan = plan_move(database, library)
    result: Dict[str, Any] = {**plan, "applied": bool(apply), "moved": 0, "skipped": 0,
                              "failed": 0}
    wanted = {int(a) for a in album_ids} if album_ids is not None else None
    if apply and plan.get("active"):
        if not wanted:
            raise NotPreviewed("no albums named: preview first, then move what it showed")
        movable = {i["album_id"] for i in plan.get("items", []) if i["action"] == "move"}
        if wanted - movable:
            raise NotPreviewed("the rules or the library changed since the preview: preview again")
    todo = [i for i in plan.get("items", [])
            if i["action"] == "move" and (wanted is None or i["album_id"] in wanted)]
    result["skipped"] = len(plan.get("items", [])) - len(todo)
    result["left"] = 0
    result["pending"] = 0
    if apply:
        # #2978: Navidrome sees tags that just changed before the albums move
        from core.library import server_look
        server_look.before_move([f for item in todo for f in server_look.files_under(item["src"])],
                                say=say)
    for done, item in enumerate(todo, 1):
        if not apply:
            continue
        album_id = int(item["album_id"])
        with _moving_lock:
            _moving[album_id] = plan["folder"]
        _moves_lock.acquire()
        try:
            left, pending = _move_folder(item["src"], item["dst"], database=_db(database),
                                         album_id=album_id, library_root=plan["folder"])
            item["action"] = "moved"
            result["moved"] += 1
            for path in server_look.files_under(item["dst"]):
                server_look.moved(path)
            # the album is in its new folder now: a decision cached for it
            # (None, "already in the main library") must not send a missing
            # track or an upgrade back to the old one for the rest of the job
            _forget_decided()
            if pending:
                # copied and pointed at, but the old copy is still open
                # somewhere: removed at the next start
                item["pending"] = pending
                result["pending"] += len(pending)
            if left:
                # arrived or changed while it moved: never deleted, said
                item["left"] = left
                result["left"] += len(left)
                logger.warning("[Secondary library] %d file(s) arrived in %s while it moved,"
                               " left where they are", len(left), item["src"])
        except Exception as exc:  # noqa: BLE001 - one album never stops the rest
            item["action"] = "failed"
            item["error"] = str(exc)
            result["failed"] += 1
            logger.warning("[Secondary library] could not move %s: %s", item["src"], exc)
        finally:
            _moves_lock.release()
            with _moving_lock:
                _moving.pop(album_id, None)
        if progress is not None:
            progress(done, len(todo))
    if apply and result["moved"]:
        main = _main_root()
        for item in plan.get("items", []):
            if item["action"] != "moved":
                continue
            parent = os.path.dirname(item["src"])
            while is_under(parent, main) and os.path.normpath(parent) != main:
                try:
                    os.rmdir(parent)  # only succeeds when empty
                except OSError:
                    break
                parent = os.path.dirname(parent)
        forget_decisions()
        result["scan"] = request_media_scan(f"{result['moved']} album(s) moved to {plan.get('name')}")
    return result


# one move at a time, run in the background: a few hundred albums across
# drives is minutes of copying
_job: Dict[str, Any] = {}
_job_lock = threading.Lock()


def move_job() -> Dict[str, Any]:
    """the last (or running) move: {id, library, state: running|done|failed,
    done, total, result}"""
    with _job_lock:
        return dict(_job)


def start_move_job(album_ids: Iterable[int], library: Any = None, database: Any = None,
                   run_inline: bool = False) -> Dict[str, Any]:
    """check the move against the plan now (NotPreviewed when it doesn't
    match), then run it in the background. RuntimeError when one is running"""
    ids = [int(a) for a in album_ids]
    if move_job().get("state") == "running":
        raise RuntimeError("a move is already running")
    recover_moves(database)  # an earlier move's old copy, if it can go now
    plan = plan_move(database, library)
    if not plan.get("active"):
        return {"active": False, "problem": plan.get("problem", "")}
    movable = {i["album_id"] for i in plan.get("items", []) if i["action"] == "move"}
    if not ids:
        raise NotPreviewed("no albums named: preview first, then move what it showed")
    if set(ids) - movable:
        raise NotPreviewed("the rules or the library changed since the preview: preview again")
    with _job_lock:
        if _job.get("state") == "running":
            raise RuntimeError("a move is already running")
        _job.clear()
        _job.update(id=f"{int(time.time() * 1000)}", library=plan.get("id"),
                    name=plan.get("name"), state="running", done=0, total=len(ids), waiting=None,
                    result=None)
        job_id = _job["id"]

    def step(done: int, total: int) -> None:
        with _job_lock:
            if _job.get("id") == job_id:
                _job.update(done=done, total=total, waiting=None)

    def say(words: str) -> None:
        with _job_lock:
            if _job.get("id") == job_id:
                _job.update(waiting=words)

    def run() -> None:
        try:
            result = move_owned(apply=True, database=database, album_ids=ids,
                                library=library, progress=step, say=say)
            state = "done"
        except Exception as exc:  # noqa: BLE001 - said on the job, never lost
            result, state = {"error": str(exc)}, "failed"
            logger.warning("[Secondary library] move failed: %s", exc)
        with _job_lock:
            if _job.get("id") == job_id:
                _job.update(state=state, result=result)

    if run_inline:
        run()
    else:
        threading.Thread(target=run, name="library-rules-move", daemon=True).start()
    return {"active": True, **move_job()}


def request_media_scan(reason: str) -> bool:
    """ask the media server to rescan, as finished downloads do. False when
    no server or scan manager is around"""
    import sys
    for name in ("web_server", "__main__"):
        manager = getattr(sys.modules.get(name), "web_scan_manager", None)
        if manager is not None and hasattr(manager, "request_scan"):
            try:
                manager.request_scan(reason)
                return True
            except Exception as exc:  # noqa: BLE001
                logger.debug("scan request failed: %s", exc)
                return False
    return False


# ── can the media server see it ─────────────────────────────────────────────

_AUDIO = (".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aiff", ".aif",
          ".wma", ".alac", ".ape", ".wv", ".dsf", ".dff")
_last_check: Dict[str, Any] = {}


def _audio_files_on_disk(folder: str, limit: int = 200) -> int:
    count = 0
    for _root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        count += sum(1 for f in files if f.lower().endswith(_AUDIO))
        if count >= limit:
            break
    return count


def visibility_check(database: Any = None, server: Optional[str] = None,
                     current: Optional[Rules] = None) -> Dict[str, Any]:
    """does the media server return anything from a library's folder (the
    secondary one by default). hidden is True when the folder has music but
    the server's last scan returned none of it: SoulSync's server account has
    lost access, and those albums are known only from SoulSync's own files"""
    out: Dict[str, Any] = {"checked": False, "hidden": False}
    current = current or active_rules()
    if current is None or not current.active:
        return out
    if server is None:
        try:
            from core.settings import config_manager
            server = config_manager.get_active_media_server()
        except Exception:  # noqa: BLE001
            server = None
    out.update(id=current.id, name=current.name, folder=current.path, server=server or "")
    if not server or server == "soulsync" or not os.path.isdir(current.path):
        return out
    on_disk = _audio_files_on_disk(current.path)
    out.update(checked=True, files_on_disk=on_disk)
    if not on_disk:
        return out
    from core.library2.library_roots import normalize_prefix
    # a range on the path: the path index serves it, where substr read
    # every file row after each scan
    low, high = prefix_range(normalize_prefix(current.path))
    seen = 0
    try:
        with _db(database)._get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM (SELECT 1 FROM lib2_track_files f"
                " JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE f.path >= ? AND f.path < ? AND COALESCE(f.file_state, 'active') = 'active'"
                " AND (t.server_source = ? OR EXISTS (SELECT 1 FROM lib2_media_server_mappings m"
                "  WHERE m.entity_type = 'track' AND m.entity_id = t.id AND m.server_source = ?))"
                " LIMIT 1)", (low, high, server, server)).fetchone()
            seen = int(row[0] or 0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("secondary library visibility check failed: %s", exc)
        return out
    out.update(server_sees=bool(seen), hidden=not seen)
    return out


# every library's last check, by id. _last_check is the secondary library's
_last_checks: Dict[str, Dict[str, Any]] = {}


def after_scan(database: Any = None) -> Dict[str, Any]:
    """run after a media server scan: check every library that is on again,
    and tell the admin once when the server stopped returning a folder.
    answers the secondary library's check"""
    # an old copy a move could not remove yet (a file was open) is tried
    # again now
    recover_moves(database)
    secondary: Dict[str, Any] = {"checked": False, "hidden": False}
    libraries = active_list()
    for current in libraries:
        result = visibility_check(database, current=current)
        was_hidden = bool(_last_checks.get(current.id, {}).get("hidden"))
        _last_checks[current.id] = {**result, "at": time.time()}
        if current.id == SECONDARY_ID:
            secondary = result
        if result.get("hidden") and not was_hidden:
            try:
                from core.profile_notify import notify_profile
                notify_profile(1, hidden_message(result), "warning", "/settings/library")
            except Exception as exc:  # noqa: BLE001
                logger.debug("secondary library note not sent: %s", exc)
    # a library turned off is not checked any more
    for gone in set(_last_checks) - {lib.id for lib in libraries}:
        _last_checks.pop(gone, None)
    _last_check.clear()
    _last_check.update(secondary, at=time.time())
    return secondary


def last_check() -> Dict[str, Any]:
    return dict(_last_check)


def last_checks() -> Dict[str, Dict[str, Any]]:
    """every library's last check, by id"""
    return {key: dict(value) for key, value in _last_checks.items()}


def hidden_message(result: Dict[str, Any]) -> str:
    server = str(result.get("server") or "your media server").title()
    return (f"{server} returned none of the music in your {result.get('name') or 'secondary'} "
            f"library ({result.get('folder')}). Give SoulSync's {server} account access to that "
            "library again. Until then SoulSync still counts those albums as owned from its own "
            "files, so nothing is downloaded twice.")


def ensure_library_folder(config: Any = None) -> bool:
    """every library folder that is on is one of SoulSync's library folders
    (library.music_paths), so every reader that resolves, watches, repoints or
    deletes library files knows it. added when the rules are on, never taken
    away. True when one was added"""
    if config is None:
        from core.settings import config_manager as config
    listed = list(config.get("library.music_paths", []) or [])
    try:
        from core.imports.paths import config_root_path
        resolve = config_root_path
    except Exception:  # noqa: BLE001
        def resolve(value: Any) -> str:
            return str(value)
    have = {os.path.normpath(resolve(str(p))) for p in listed if str(p).strip()}
    added = []
    for current in active_list(config):
        want = os.path.normpath(current.path)
        if want in have or not current.raw_path:
            continue
        have.add(want)
        added.append(current.raw_path)
    if not added:
        return False
    config.set("library.music_paths", [*listed, *added])
    return True
