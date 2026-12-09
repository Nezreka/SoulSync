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
from typing import Any, Dict, Iterable, List, Optional, Tuple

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


def all_rules(config: Any = None) -> List[Rules]:
    """every library in the order they are asked: the secondary one, then
    the rest as saved. a library whose folder is an earlier library's (or
    nests with it) can't work: its albums could never be told apart"""
    out = [rules(config), *extra_rules(config)]
    for index, current in enumerate(out):
        if not current.path:
            continue
        for earlier in out[:index]:
            if earlier.enabled and earlier.path and (
                    is_under(current.path, earlier.path) or is_under(earlier.path, current.path)):
                current.clash = f"the folder is {earlier.name}'s, or inside it"
                break
    return out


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
        if flagged is None and H.album_says_holiday(album_text, genres, artist=artist,
                                                    artist_genres=main):
            return True, "holiday"
    if current.genres:
        for g in [*genres, *main]:
            text = str(g or "").casefold()
            if any(term in text for term in current.genres):
                return True, "genre"
        if current.roll_up and _rolls_up_to(current.genres, [*genres, *main]):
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


def _rolls_up_to(terms: List[str], genres: Iterable[Any]) -> bool:
    """a genre whose parent (or grandparent) in the genre tree (#2373) is
    one of the terms: baroque and opera count for classical"""
    try:
        from core import genre_tree
        parents = genre_tree.parents_for(_config())
        allowed = {genre_tree._norm(term) for term in terms} - {""}
        return any(genre_tree.nearest_allowed(g, allowed, parents) for g in genres if g)
    except Exception as exc:  # noqa: BLE001 - no tree: the plain match stands
        logger.debug("genre tree unavailable: %s", exc)
        return False


def album_is_unmatched(artist: Any, *ids: Any) -> bool:
    """no metadata source matched this album: no provider id at all, or the
    made-up Unknown Artist an unidentified import is filed under (#1202)"""
    if str(artist or "").strip().casefold() == "unknown artist":
        return True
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


def forget_decisions() -> None:
    with _decided_lock:
        _decided.clear()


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
    id, only what the file or a search result said"""
    from core.imports.context import get_provider_source_ids, is_real_provider_album_id
    ids = get_provider_source_ids(context)
    album_id = ids.get("album_id") if is_real_provider_album_id(ids.get("album_id")) else ""
    return album_is_unmatched(artist, album_id, ids.get("track_id"))


def _library_album(database: Any, artist: str, album: str) -> Dict[str, Any]:
    """what the library already knows about this album: its genres, its
    artist's genres and where its files are"""
    out: Dict[str, Any] = {"album_genres": [], "artist_genres": [], "paths": []}
    if database is None or not artist:
        return out
    try:
        with database._get_connection() as conn:
            from core.library2.artist_lookup import artist_ids_named
            ids = artist_ids_named(conn, artist)
            row = conn.execute("SELECT genres FROM lib2_artists WHERE id=?",
                               (ids[0],)).fetchone() if ids else None
            if row and row[0]:
                out["artist_genres"] = _json_list(row[0])
            if not album:
                return out
            albums = conn.execute(
                "SELECT al.id, al.genres FROM lib2_albums al"
                " JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
                " WHERE LOWER(al.title) = LOWER(?) AND LOWER(ar.name) = LOWER(?) LIMIT 5",
                (album, artist)).fetchall()
            for album_id, genres in albums:
                out["album_genres"].extend(_json_list(genres))
                out["paths"].extend(r[0] for r in conn.execute(
                    "SELECT f.path FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
                    " WHERE t.album_id = ? AND COALESCE(f.file_state, 'active') = 'active'"
                    " AND f.path IS NOT NULL AND TRIM(f.path) <> '' LIMIT 50",
                    (album_id,)).fetchall())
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


def decide_album(artist: str, album: str, album_genres: Iterable[Any] = (),
                 artist_genres: Iterable[Any] = (), *, database: Any = None,
                 libraries: Optional[List[Rules]] = None,
                 unmatched: bool = False) -> Optional[str]:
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
    known = _library_album(database, artist, album)
    paths = known["paths"]
    chosen: Optional[Rules] = None
    if paths:
        # the album is here already: it stays together where it is
        chosen = next((lib for lib in libraries if any(is_under(p, lib.path) for p in paths)), None)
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


def secondary_root_for_context(context: Any, database: Any = None) -> Optional[str]:
    """the folder of the first library this download's album matches, else
    None. never raises: a broken rule files the download in the main library"""
    if not isinstance(context, dict):
        return None
    try:
        libraries = active_list()
        if not libraries:
            return None
        artist, album, album_genres, artist_genres = _album_of_context(context)
        unmatched = (any(lib.unmatched for lib in libraries)
                     and _context_unmatched(context, artist))
        return decide_album(artist, album, album_genres, artist_genres, database=database,
                            libraries=libraries, unmatched=unmatched)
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
    # the libraries asked before this one, then this one
    ordered = [lib for lib in active_list() if lib.id != current.id]
    ids = [lib.id for lib in all_rules()]
    if current.id in ids:
        ordered = [lib for lib in ordered if ids.index(lib.id) < ids.index(current.id)]
    else:
        ordered = []
    ordered.append(current)
    main = normalize_prefix(_main_root())
    any_holiday = any(lib.match_holiday for lib in ordered)
    overrides = H.load_overrides(database) if any_holiday else None
    mostly_holiday = set(H.holiday_album_ids(database)) if any_holiday else set()
    out: List[Dict[str, Any]] = []
    with database._get_connection() as conn:
        rows = conn.execute(
            "SELECT al.id, al.title, ar.name, al.genres, ar.genres, al.spotify_id,"
            " al.musicbrainz_id, al.musicbrainz_release_group_id, al.external_ids"
            " FROM lib2_albums al"
            " JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
            " WHERE EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id"
            " WHERE t.album_id = al.id AND COALESCE(f.file_state, 'active') = 'active'"
            " AND f.owner_profile_id IS NULL AND substr(f.path, 1, ?) = ?)",
            (len(main), main)).fetchall()
    for album_id, title, artist, album_genres, artist_genres, *album_ids in rows:
        unmatched = album_is_unmatched(artist, *album_ids)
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
            prefix = folder.rstrip(os.sep) + os.sep
            others = conn.execute(
                "SELECT COUNT(*) FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE COALESCE(f.file_state, 'active') = 'active' AND t.album_id <> ?"
                " AND substr(f.path, 1, ?) = ?", (album["album_id"], len(prefix), prefix)).fetchone()[0]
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


def move_owned(apply: bool = False, database: Any = None,
               album_ids: Optional[Iterable[int]] = None, library: Any = None) -> Dict[str, Any]:
    """preview (default) or move the owned albums ``library`` (an id, the
    secondary library by default) matches. a move is the
    folder on disk and every catalogue path under it in one go, the same as
    an audiobook route's move (core/audiobook_routing.py); a failed repoint
    puts the folder back. nothing is overwritten or deleted, except artist
    folders the move left empty. a media server scan is asked for after"""
    import shutil
    from core.audiobook_routing import _repoint_moved_album
    plan = plan_move(database, library)
    result: Dict[str, Any] = {**plan, "applied": bool(apply), "moved": 0, "skipped": 0,
                              "failed": 0}
    wanted = {int(a) for a in album_ids} if album_ids is not None else None
    for item in plan.get("items", []):
        if item["action"] != "move" or (wanted is not None and item["album_id"] not in wanted):
            result["skipped"] += 1
            continue
        if not apply:
            continue
        moved_on_disk = False
        try:
            os.makedirs(os.path.dirname(item["dst"]), exist_ok=True)
            shutil.move(item["src"], item["dst"])
            moved_on_disk = True
            _repoint_moved_album(item["src"], item["dst"])
            item["action"] = "moved"
            result["moved"] += 1
        except Exception as exc:  # noqa: BLE001 - one album never stops the rest
            if moved_on_disk:
                try:
                    if os.path.lexists(item["src"]):
                        raise OSError("source reappeared during move rollback")
                    shutil.move(item["dst"], item["src"])
                except OSError as rollback_error:
                    item["rollback_error"] = str(rollback_error)
            item["action"] = "failed"
            item["error"] = str(exc)
            result["failed"] += 1
            logger.warning("[Secondary library] could not move %s: %s", item["src"], exc)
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
    prefix = normalize_prefix(current.path)
    seen = 0
    try:
        with _db(database)._get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM (SELECT 1 FROM lib2_track_files f"
                " JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE COALESCE(f.file_state, 'active') = 'active' AND substr(f.path, 1, ?) = ?"
                " AND (t.server_source = ? OR EXISTS (SELECT 1 FROM lib2_media_server_mappings m"
                "  WHERE m.entity_type = 'track' AND m.entity_id = t.id AND m.server_source = ?))"
                " LIMIT 1)", (len(prefix), prefix, server, server)).fetchone()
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
