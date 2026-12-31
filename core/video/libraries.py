"""Video libraries (#2029): named movie and TV libraries, each with its own
folder, the way Radarr / Sonarr users run a Movies, a Movies 4K and a
Stand-Up library side by side.

The main and 4K folders that existed before are libraries in this model
(``builtin`` 'main' / '4k', seeded by VideoDatabase on every start). Their
folders still live in the settings keys they always used (movies_path, tv_path,
movies_4k_path + movies_4k_enabled, ...), so every reader of those keys and
Settings > Folders keep working unchanged. A custom library keeps its own
folder in its row.

Which library a title files into (``choose``), first match wins:

  1. a library picked for this grab / wishlist row
  2. a library picked for the title by hand (video_title_libraries)
  3. the 4K library when the title's quality profile says save to 4K (the
     pre-#2029 routing, kept exactly)
  4. the first library whose rules match the title (genres, keywords)
  5. the kind's default library
  6. the main library

A library that is switched off, or has no folder, is skipped at every step,
so turning one off is a clean undo.

The anime folder is a TV library too (``builtin`` 'anime', its folder in
anime_path), and so is an optional Anime 4K one ('anime4k', anime_4k_path +
anime_4k_enabled). An anime show files there right after a hand pick (step
2), so it takes the anime library's own settings, not TV's: the Anime 4K one
when the title's profile says 4K and Anime 4K is on, else Anime. Anime is by
the show's type, never its genre, so an anime library has no rules, and it
is never the default. With no anime folder set there is no anime library and
an anime show files like any other show, as before.

Imports nothing from the music side.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.libraries")

KINDS = ("movie", "show")
# the download sources a library can order (core.video.download_config.SOURCES)
SOURCES = ("soulseek", "torrent", "usenet", "extto", "friend")
_CATEGORY_BAD = re.compile(r"[^A-Za-z0-9 ._-]")
MAX_NAME = 80
MAX_RULE_TERMS = 30

# the settings keys a builtin library's folder lives in
_MAIN_KEYS = {"movie": "movies_path", "show": "tv_path"}
_FOUR_K_KEYS = {"movie": ("movies_4k_enabled", "movies_4k_path"),
                "show": ("tv_4k_enabled", "tv_4k_path")}
# the anime libraries (TV only): the folder anime shows file into, and its 4K
# sibling (switch, folder) like TV 4K's
ANIME_BUILTINS = ("anime", "anime4k")
_ANIME_KEY = "anime_path"
_ANIME_4K_KEYS = ("anime_4k_enabled", "anime_4k_path")


def kind_of(value: Any) -> Optional[str]:
    """'movie' or 'show' for anything naming one (episode/season/tv are a
    show's), else None."""
    k = str(value or "").strip().lower()
    if k == "movie":
        return "movie"
    if k in ("show", "tv", "episode", "season", "series"):
        return "show"
    return None


def _on(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _terms(value: Any) -> List[str]:
    """a clean, de-duplicated list of rule terms (a list, or one comma string)"""
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        return []
    out, seen = [], set()
    for v in value:
        t = " ".join(str(v or "").split())[:60]
        if t and t.casefold() not in seen:
            seen.add(t.casefold())
            out.append(t)
    return out[:MAX_RULE_TERMS]


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_options(raw: Any) -> Dict[str, Any]:
    """A library's config, cleaned. Unknown keys dropped. Never raises.

    - rules: {genres, keywords} that send a new title here
    - quality_profile_id: the profile titles in this library are grabbed
      and upgraded by when they have none of their own (0 = the kind's
      default, as before)
    - sources: the download sources its automatic searches try, in order
      ([] = the global order in Settings > Downloads)
    - torrent_category / usenet_category: the category (qBittorrent,
      SABnzbd, NZBGet) or label (Deluge, Transmission) its downloads get in
      the client ('' = the client's own setting)
    - indexer_ids: the Prowlarr indexers its searches use ([] = every one,
      within the global allowlist, as before)
    - auto_search: the wishlist drain and RSS sync hunt its titles (on by
      default; off = only a search you start, Radarr's monitored-but-no-
      automatic-search)
    - upgrades: its titles you already have keep being upgraded toward
      their profile's cutoff (on by default)
    - chapter_thumbs: its files with chapters get a picture per chapter
      (core/player/chapter_thumbs.py; on by default)
    - markers: the marker job finds its intros and credits (on by default)
    - markers_recaps: it finds recaps too, which reads the previous
      episode's whole soundtrack once (off by default)
    - preview_thumbs: off | new | played | all, which videos get preview
      thumbnails in the background (new by default)
    - markers_write: the markers are also written next to each video as a
      Kodi .edl file (on for a new library; a library from before v79 was
      switched off by the migration)
    - naming: the library's own naming templates (movie_template for a
      movie library, episode_template / anime_episode_template for a TV
      one); a template left out uses the one in Settings > Naming (#2466)"""
    raw = raw if isinstance(raw, dict) else {}
    rules = raw.get("rules") if isinstance(raw.get("rules"), dict) else {}
    sources = []
    for src in raw.get("sources") if isinstance(raw.get("sources"), list) else []:
        src = str(src or "").strip().lower()
        if src in SOURCES and src not in sources:
            sources.append(src)
    return {"rules": {"genres": _terms(rules.get("genres")),
                      "keywords": _terms(rules.get("keywords"))},
            "quality_profile_id": max(0, _int(raw.get("quality_profile_id"))),
            "sources": sources,
            "torrent_category": _category(raw.get("torrent_category")),
            "usenet_category": _category(raw.get("usenet_category")),
            "indexer_ids": _indexer_ids(raw.get("indexer_ids")),
            "auto_search": _flag(raw.get("auto_search")),
            "upgrades": _flag(raw.get("upgrades")),
            "chapter_thumbs": _flag(raw.get("chapter_thumbs")),
            "markers": _flag(raw.get("markers")),
            "markers_recaps": _on(raw.get("markers_recaps")),
            "markers_write": _flag(raw.get("markers_write")),
            "preview_thumbs": _thumbs_mode(raw.get("preview_thumbs")),
            "naming": _naming(raw.get("naming"))}


NAMING_KEYS = ("movie_template", "episode_template", "anime_episode_template")


def _naming(value: Any) -> Dict[str, str]:
    """a library's own templates, only the ones it set (#2466)"""
    value = value if isinstance(value, dict) else {}
    out: Dict[str, str] = {}
    for key in NAMING_KEYS:
        text = str(value.get(key) or "").strip()
        if text:
            out[key] = text[:500]
    return out


THUMB_MODES = ("off", "new", "played", "all")


def _thumbs_mode(value: Any) -> str:
    """preview thumbnails for this library (core/video/preview_thumbs):
    off, new (videos added from now on: the default, so a full drive isn't
    filled by surprise), played (new ones plus anything someone watches),
    all (the whole library, newest first)"""
    v = str(value or "").strip().lower()
    return v if v in THUMB_MODES else "new"


def _flag(value: Any) -> bool:
    """on unless clearly switched off (a missing key is the default: on)"""
    if value is None:
        return True
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _indexer_ids(value: Any) -> List[int]:
    out = set()
    for v in value if isinstance(value, list) else []:
        n = _int(v)
        if n > 0:
            out.add(n)
    return sorted(out)[:200]


def _category(value: Any) -> str:
    """a client category / label: letters, digits, space, dot, dash and
    underscore, at most 64 (what every supported client takes)"""
    return _CATEGORY_BAD.sub("", " ".join(str(value or "").split()))[:64].strip()


def _load_options(text: Any) -> Dict[str, Any]:
    try:
        return normalize_options(json.loads(text or "{}"))
    except (TypeError, ValueError):
        return normalize_options({})


def _same(a: Any, b: Any) -> bool:
    na = os.path.normcase(os.path.normpath(str(a or "").strip())) if str(a or "").strip() else ""
    nb = os.path.normcase(os.path.normpath(str(b or "").strip())) if str(b or "").strip() else ""
    return bool(na) and na == nb


def _builtin_state(db, kind: str, builtin: str) -> tuple:
    """(folder as set, switched on) for a builtin library. The main movie
    library falls back to the legacy single transfer folder, as routing
    always did."""
    if builtin == "main":
        path = str(db.get_setting(_MAIN_KEYS[kind]) or "").strip()
        if not path and kind == "movie":
            path = str(db.get_setting("transfer_path") or "").strip()
        return path, True
    if builtin == "anime":
        return str(db.get_setting(_ANIME_KEY) or "").strip(), True
    if builtin == "anime4k":
        # the anime folder's 4K sibling: no anime folder, no Anime 4K
        switch, folder = _ANIME_4K_KEYS
        anime = str(db.get_setting(_ANIME_KEY) or "").strip()
        return str(db.get_setting(folder) or "").strip(), bool(anime) and _on(db.get_setting(switch))
    switch, folder = _FOUR_K_KEYS[kind]
    return str(db.get_setting(folder) or "").strip(), _on(db.get_setting(switch))


def _row_to_lib(db, row) -> Dict[str, Any]:
    kind = row["kind"]
    builtin = row["builtin"]
    if builtin:
        path, enabled = _builtin_state(db, kind, builtin)
    else:
        path, enabled = str(row["path"] or "").strip(), bool(row["enabled"])
    options = _load_options(row["options"])
    return {"id": int(row["id"]), "kind": kind, "name": row["name"], "path": path,
            "builtin": builtin, "enabled": enabled, "usable": bool(enabled and path),
            "is_default": bool(row["is_default"]), "position": int(row["position"] or 0),
            "options": options, "rules": options["rules"],
            "quality_profile_id": options["quality_profile_id"]}


def _rows(db, where: str = "", args: tuple = ()) -> list:
    conn = db.connect()
    try:
        return conn.execute(
            "SELECT id, kind, name, path, builtin, enabled, is_default, position, options "
            "FROM video_libraries " + where +
            " ORDER BY kind, CASE builtin WHEN 'main' THEN 0 WHEN '4k' THEN 1 WHEN 'anime' THEN 2 "
            "WHEN 'anime4k' THEN 3 ELSE 4 END, "
            "position, id", args).fetchall()
    finally:
        conn.close()


def list_libraries(db, kind: Any = None) -> List[Dict[str, Any]]:
    """Every library (of one kind), main first, then 4K, then custom ones in
    their order."""
    k = kind_of(kind) if kind is not None else None
    if kind is not None and not k:
        return []
    rows = _rows(db, "WHERE kind=?", (k,)) if k else _rows(db)
    return [_row_to_lib(db, r) for r in rows]


def get_library(db, library_id: Any) -> Optional[Dict[str, Any]]:
    try:
        lid = int(library_id)
    except (TypeError, ValueError):
        return None
    rows = _rows(db, "WHERE id=?", (lid,))
    return _row_to_lib(db, rows[0]) if rows else None


def _check_name(name: Any) -> str:
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("Give the library a name")
    if len(name) > MAX_NAME:
        raise ValueError("Keep the name under %d characters" % MAX_NAME)
    return name


def _check_path(db, path: Any, *, skip_id: Optional[int] = None) -> str:
    path = str(path or "").strip()
    if not path:
        raise ValueError("Pick the library's folder")
    if "\x00" in path:
        raise ValueError("Library folders cannot contain null characters")
    for lib in list_libraries(db):
        if lib["id"] == skip_id or lib["builtin"] == "anime":
            continue   # the anime folder is named below
        if _same(lib["path"], path):
            raise ValueError("%s already uses that folder" % lib["name"])
    for key, label in (("anime_path", "The anime folder"), ("youtube_path", "The YouTube folder")):
        if _same(db.get_setting(key), path):
            raise ValueError("%s already uses that folder" % label)
    return path


# a library's options, settable at the top of a create / update body too
_OPTION_KEYS = ("rules", "quality_profile_id", "sources", "torrent_category", "usenet_category",
                "indexer_ids", "auto_search", "upgrades", "chapter_thumbs", "markers",
                "markers_recaps", "markers_write", "naming")


def _check_profile(db, profile_id: int) -> None:
    if profile_id and not db.get_named_quality_profile(int(profile_id)):
        raise ValueError("No such quality profile")


def create_library(db, body: Any) -> Dict[str, Any]:
    """A new custom library. Raises ValueError with a message for the user."""
    body = body if isinstance(body, dict) else {}
    kind = kind_of(body.get("kind"))
    if not kind:
        raise ValueError("A library holds movies or TV")
    name = _check_name(body.get("name"))
    path = _check_path(db, body.get("path"))
    options = normalize_options(body.get("options") or {k: body.get(k) for k in _OPTION_KEYS})
    _check_profile(db, options["quality_profile_id"])
    conn = db.connect()
    try:
        pos = conn.execute("SELECT COALESCE(MAX(position), 1) + 1 FROM video_libraries WHERE kind=?",
                           (kind,)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO video_libraries (kind, name, path, enabled, position, options) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (kind, name, path, 0 if body.get("enabled") is False else 1, int(pos),
             json.dumps(options)))
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    if body.get("is_default"):
        set_default(db, new_id)
    attribute_files(db)
    return get_library(db, new_id)


def update_library(db, library_id: Any, body: Any) -> Dict[str, Any]:
    """Rename, move, switch, re-rule a library. A builtin's folder and switch
    stay in Settings > Folders (they are the same settings as always), so a
    builtin only takes a name and options here."""
    lib = get_library(db, library_id)
    if not lib:
        raise LookupError("No such library")
    body = body if isinstance(body, dict) else {}
    sets, args = [], []
    if "name" in body:
        sets.append("name=?")
        args.append(_check_name(body.get("name")))
    if not lib["builtin"]:
        if "path" in body:
            sets.append("path=?")
            args.append(_check_path(db, body.get("path"), skip_id=lib["id"]))
        if "enabled" in body:
            sets.append("enabled=?")
            args.append(1 if body.get("enabled") else 0)
    elif "path" in body and not _same(body.get("path"), lib["path"]):
        raise ValueError("Change this library's folder above, in its own setting")
    if any(k in body for k in ("options",) + _OPTION_KEYS):
        merged = dict(lib["options"])
        merged.update(body.get("options") if isinstance(body.get("options"), dict) else {})
        for key in _OPTION_KEYS:
            if key in body:
                merged[key] = body.get(key)
        opts = normalize_options(merged)
        if lib["builtin"] in ANIME_BUILTINS:
            # anime is by the show's type, never a genre or keyword
            opts["rules"] = {"genres": [], "keywords": []}
        _check_profile(db, opts["quality_profile_id"])
        sets.append("options=?")
        args.append(json.dumps(opts))
    if sets:
        conn = db.connect()
        try:
            conn.execute("UPDATE video_libraries SET " + ", ".join(sets) + " WHERE id=?",
                         (*args, lib["id"]))
            conn.commit()
        finally:
            conn.close()
    if body.get("is_default"):
        set_default(db, lib["id"])
    if "path" in body or "enabled" in body:
        attribute_files(db)
    out = get_library(db, lib["id"])
    if out and out["is_default"] and not out["usable"]:
        # a default switched off hands the kind back to the main library
        _reset_default(db, out["kind"])
        out = get_library(db, lib["id"])
    return out


def _reset_default(db, kind: str) -> None:
    conn = db.connect()
    try:
        conn.execute("UPDATE video_libraries SET is_default = (builtin IS 'main') WHERE kind=?",
                     (kind,))
        conn.commit()
    finally:
        conn.close()


def delete_library(db, library_id: Any) -> bool:
    """Remove a custom library (the builtin ones can't go: switch the 4K one
    off instead). Its files stay on disk; titles picked for it go back to the
    rules and the default; a default removed hands the kind to the main one."""
    lib = get_library(db, library_id)
    if not lib:
        return False
    if lib["builtin"]:
        raise ValueError("The %s library can't be removed" % lib["name"])
    conn = db.connect()
    try:
        conn.execute("DELETE FROM video_title_libraries WHERE library_id=?", (lib["id"],))
        # a copy wanted there is no longer wanted (its title copies cascade)
        conn.execute("DELETE FROM video_wishlist WHERE video_library_id=?", (lib["id"],))
        conn.execute("UPDATE movies SET video_library_id=NULL WHERE video_library_id=?", (lib["id"],))
        conn.execute("UPDATE shows SET video_library_id=NULL WHERE video_library_id=?", (lib["id"],))
        conn.execute("DELETE FROM video_libraries WHERE id=?", (lib["id"],))
        conn.commit()
    finally:
        conn.close()
    if lib["is_default"]:
        _reset_default(db, lib["kind"])
    attribute_files(db)
    return True


def set_default(db, library_id: Any) -> Dict[str, Any]:
    """Make a library the default for its kind (new titles that no rule or
    pick sends elsewhere)."""
    lib = get_library(db, library_id)
    if not lib:
        raise LookupError("No such library")
    if lib["builtin"] in ANIME_BUILTINS:
        raise ValueError("%s takes anime shows only, so it can't be where every new show goes" % lib["name"])
    if not lib["usable"]:
        raise ValueError("%s needs a folder and to be switched on first" % lib["name"])
    conn = db.connect()
    try:
        conn.execute("UPDATE video_libraries SET is_default = (id = ?) WHERE kind=?",
                     (lib["id"], lib["kind"]))
        conn.commit()
    finally:
        conn.close()
    return get_library(db, lib["id"])


# ── a title's own pick ────────────────────────────────────────────────────────

def title_assignment(db, kind: Any, tmdb_id: Any) -> Optional[int]:
    k = kind_of(kind)
    try:
        tmdb = int(tmdb_id)
    except (TypeError, ValueError):
        return None
    if not k:
        return None
    conn = db.connect()
    try:
        row = conn.execute("SELECT library_id FROM video_title_libraries WHERE kind=? AND tmdb_id=?",
                           (k, tmdb)).fetchone()
        return int(row[0]) if row else None
    finally:
        conn.close()


def assign_title(db, kind: Any, tmdb_id: Any, library_id: Any) -> Optional[int]:
    """Pick a library for a title by hand; None / 0 clears the pick (back to
    the rules and the default). Returns the picked id."""
    k = kind_of(kind)
    if not k:
        raise ValueError("kind must be movie or show")
    try:
        tmdb = int(tmdb_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("The title has no TMDB id to keep the pick on") from exc
    lid = None
    if library_id not in (None, "", 0, "0"):
        lib = get_library(db, library_id)
        if not lib or lib["kind"] != k:
            raise LookupError("No such %s library" % ("movie" if k == "movie" else "TV"))
        lid = lib["id"]
    conn = db.connect()
    try:
        # the wanted list's library filter follows the pick at once
        conn.execute("UPDATE video_wishlist SET filed_library_id=? WHERE kind=? AND tmdb_id=? "
                     "AND video_library_id IS NULL", (lid, "movie" if k == "movie" else "episode", tmdb))
        if lid is None:
            conn.execute("DELETE FROM video_title_libraries WHERE kind=? AND tmdb_id=?", (k, tmdb))
        else:
            conn.execute(
                "INSERT INTO video_title_libraries (kind, tmdb_id, library_id) VALUES (?, ?, ?) "
                "ON CONFLICT(kind, tmdb_id) DO UPDATE SET library_id=excluded.library_id, "
                "updated_at=CURRENT_TIMESTAMP", (k, tmdb, lid))
        conn.commit()
    finally:
        conn.close()
    return lid


# ── rules ─────────────────────────────────────────────────────────────────────

def has_rules(lib: Dict[str, Any]) -> bool:
    r = (lib or {}).get("rules") or {}
    return bool(r.get("genres") or r.get("keywords"))


def rule_match(rules: Dict[str, Any], tags: Optional[Dict[str, Any]], title: Any = None) -> Optional[str]:
    """What made a title match a library's rules ('genre Documentary',
    'keyword stand-up'), or None. A genre matches a genre exactly (any case);
    a keyword matches inside one of the title's TMDB keywords, or its name."""
    rules = rules or {}
    tags = tags or {}
    genres = {str(g).casefold() for g in tags.get("genres") or []}
    for g in rules.get("genres") or []:
        if g.casefold() in genres:
            return "genre " + g
    words = [str(k).casefold() for k in tags.get("keywords") or []]
    name = str(title or "").casefold()
    for kw in rules.get("keywords") or []:
        needle = kw.casefold()
        if any(needle in w for w in words) or (name and needle in name):
            return "keyword " + kw
    return None


def title_tags(db, kind: Any, tmdb_id: Any) -> Dict[str, List[str]]:
    """A title's genres and TMDB keywords for the rules: the library's own
    genres when it's owned, plus TMDB's (cached a day by the enrichment
    engine, the same call that names the title for searches). Best-effort,
    never raises."""
    k = kind_of(kind)
    out: Dict[str, List[str]] = {"genres": [], "keywords": []}
    try:
        tmdb = int(tmdb_id)
    except (TypeError, ValueError):
        return out
    try:
        conn = db.connect()
        try:
            if k == "movie":
                sql = ("SELECT DISTINCT g.name FROM movies m JOIN movie_genres mg ON mg.movie_id=m.id "
                       "JOIN genres g ON g.id=mg.genre_id WHERE m.tmdb_id=?")
            else:
                sql = ("SELECT DISTINCT g.name FROM shows s JOIN show_genres sg ON sg.show_id=s.id "
                       "JOIN genres g ON g.id=sg.genre_id WHERE s.tmdb_id=?")
            out["genres"] = [r[0] for r in conn.execute(sql, (tmdb,)).fetchall() if r[0]]
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 - rules read what they can
        pass
    try:
        from core.video.enrichment.engine import get_video_enrichment_engine
        ident = get_video_enrichment_engine().title_identity(k, tmdb) or {}
        for g in ident.get("genres") or []:
            if g not in out["genres"]:
                out["genres"].append(g)
        out["keywords"] = list(ident.get("keywords") or [])
    except Exception:   # noqa: BLE001 - no TMDB: the library's own genres only
        pass
    return out


# ── the decision ──────────────────────────────────────────────────────────────

def _resolve(value: Any) -> Any:
    return value() if callable(value) else value


def _is_anime(db, tmdb_id: Any, series_type: Any) -> bool:
    """the show's routing type is anime: the type the caller worked out (a
    value or a callable), else the stored one (set by hand, an anime-marked
    library or the show's hint; never the genre)"""
    st = _resolve(series_type) if series_type is not None else None
    if st in (None, "") and tmdb_id not in (None, ""):
        try:
            st = db.routing_series_type(tmdb_id=int(tmdb_id))
        except Exception:   # noqa: BLE001 - an unknown type files as a show
            st = None
    return str(st or "").strip().lower() == "anime"


def choose(db, kind: Any, *, tmdb_id: Any = None, explicit_id: Any = None,
           profile_library: Any = None, title: Any = None,
           tags: Any = None, series_type: Any = None) -> Optional[Dict[str, Any]]:
    """The library a title of this kind files into, with ``why`` set to
    'picked' | 'assigned' | 'anime' | 'profile' | 'rule: ...' | 'default'.
    See the module doc for the order. ``profile_library`` ('main' / '4k', or
    a callable giving it) is only asked while a 4K library is usable;
    ``series_type`` (the show's routing type, or a callable giving it; the
    stored one when not given) only while the anime library is usable;
    ``tags`` (a dict or a callable; defaults to :func:`title_tags`) only while
    a usable library has rules. None when the kind is unknown."""
    k = kind_of(kind)
    if not k:
        return None
    libs = list_libraries(db, k)
    usable = [lib for lib in libs if lib["usable"]]
    by_id = {lib["id"]: lib for lib in usable}

    def pick(lib, why):
        return dict(lib, why=why)

    try:
        if explicit_id not in (None, "", 0, "0") and int(explicit_id) in by_id:
            return pick(by_id[int(explicit_id)], "picked")
    except (TypeError, ValueError):
        pass
    if tmdb_id not in (None, ""):
        assigned = title_assignment(db, k, tmdb_id)
        if assigned in by_id:
            return pick(by_id[assigned], "assigned")
    anime = next((lib for lib in usable if lib["builtin"] == "anime"), None)
    if anime and _is_anime(db, tmdb_id, series_type):
        anime_4k = next((lib for lib in usable if lib["builtin"] == "anime4k"), None)
        if anime_4k and str(_resolve(profile_library) or "").strip().lower() == "4k":
            return pick(anime_4k, "anime")
        return pick(anime, "anime")
    four_k = next((lib for lib in usable if lib["builtin"] == "4k"), None)
    if four_k and str(_resolve(profile_library) or "").strip().lower() == "4k":
        return pick(four_k, "profile")
    ruled = [lib for lib in usable if has_rules(lib) and lib["builtin"] not in ANIME_BUILTINS]
    if ruled:
        t = tags if tags is not None else (lambda: title_tags(db, k, tmdb_id))
        got = _resolve(t) or {}
        for lib in ruled:
            hit = rule_match(lib["rules"], got, title)
            if hit:
                return pick(lib, "rule: " + hit)
    default = next((lib for lib in usable if lib["is_default"] and lib["builtin"] not in ANIME_BUILTINS), None)
    if default:
        return pick(default, "default")
    main = next((lib for lib in libs if lib["builtin"] == "main"), None)
    return pick(main, "default") if main else None


def custom_folders(db, kind: Any = None) -> List[str]:
    """The folders of the switched-on custom libraries (of one kind), for the
    places that list every library folder (scans, health, the monitor's
    protected roots). Best-effort: [] on any error."""
    try:
        return [lib["path"] for lib in list_libraries(db, kind)
                if not lib["builtin"] and lib["usable"]]
    except Exception:   # noqa: BLE001 - a bad row never hides the configured folders
        return []


def library_for_path(db, path: Any, kind: Any = None,
                     libs: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """The library whose folder holds ``path`` (the deepest one), or None."""
    p = str(path or "").strip()
    if not p:
        return None
    libs = libs if libs is not None else list_libraries(db, kind)
    best, best_len = None, -1
    absolute = os.path.normcase(os.path.abspath(p))
    for lib in libs:
        if not lib.get("path") or not lib.get("enabled"):
            continue
        root = os.path.normcase(os.path.abspath(lib["path"]))
        try:
            if os.path.commonpath([absolute, root]) == root and len(root) > best_len:
                best, best_len = lib, len(root)
        except ValueError:
            continue
    return best


def library_folders(db, lib: Optional[Dict[str, Any]]) -> List[str]:
    """every folder a library keeps its titles in, the one new titles are
    filed into first.

    a library can sit on many drives. the main library is its own folder,
    plus the additional folders and the server's folders SoulSync was told
    how to reach (Settings > Folders > Video > Your library's folders):
    those are the same library on other drives. a folder that is another
    library's, or sits inside one, is that library's and is left out. the
    4K and custom libraries keep one folder each."""
    if not lib or not lib.get("usable"):
        return []
    own = str(lib.get("path") or "").strip()
    if lib.get("builtin") != "main":
        return [own] if own else []
    from core.video.library_roots import _mapped_folders, additional_paths, normalize_paths
    scope = "movie" if lib["kind"] == "movie" else "episode"
    extra = additional_paths(db, _MAIN_KEYS[lib["kind"]].replace("_path", "_additional_paths"))
    extra += _mapped_folders(db, scope)
    others = [x for x in list_libraries(db, lib["kind"]) if x["id"] != lib["id"] and x.get("path")]
    out = [own] if own else []
    for folder in normalize_paths(extra):
        if any(_same(folder, have) for have in out):
            continue
        if library_for_path(db, folder, lib["kind"], libs=others):
            continue
        out.append(folder)
    return out


def folder_for(lib: Optional[Dict[str, Any]], fallback: str = "") -> str:
    """The folder a chosen library files into ('' falls back)."""
    return str((lib or {}).get("path") or "") or fallback


# ── what the anime libraries start with ──────────────────────────────────────

# one-time markers: each anime library takes its starting settings once, the
# first time it has a folder; switched off and on again it keeps its own
ANIME_COPY_MARKERS = {"anime": "anime_library_settings_copied",
                      "anime4k": "anime4k_library_settings_copied"}
# what anime used before it had a library of its own, the markers and chapter
# pictures included (an anime file in no library took those from tv's).
# Never the rules (an anime library has none) nor the client categories (an
# anime download had none: the anime folder was in no library)
_COPIED_OPTIONS = ("quality_profile_id", "sources", "indexer_ids", "auto_search", "upgrades",
                   "chapter_thumbs", "markers", "markers_recaps", "markers_write", "preview_thumbs")


def copy_anime_settings(db) -> List[str]:
    """Give each anime library the settings anime was using, once, the first
    time it has a folder: Anime takes the TV default library's (TV, or the
    custom library made the default), Anime 4K takes TV 4K's. After that they
    are its own; changing TV never changes them. Returns the builtins copied.
    Best-effort, never raises."""
    done = []
    try:
        libs = list_libraries(db, "show")
        by_builtin = {x["builtin"]: x for x in libs if x["builtin"]}
        default = next((x for x in libs if x["usable"] and x["is_default"]
                        and x["builtin"] not in ANIME_BUILTINS), None) or by_builtin.get("main")
        sources = {"anime": default, "anime4k": by_builtin.get("4k")}
        for builtin, marker in ANIME_COPY_MARKERS.items():
            target = by_builtin.get(builtin)
            if not target or not target["usable"] or str(db.get_setting(marker) or "") == "1":
                continue
            src = sources[builtin] or {}
            opts = dict(target["options"])
            for key in _COPIED_OPTIONS:
                opts[key] = (src.get("options") or {}).get(key, opts.get(key))
            opts = normalize_options(opts)
            opts["rules"] = {"genres": [], "keywords": []}
            conn = db.connect()
            try:
                conn.execute("UPDATE video_libraries SET options=? WHERE id=?", (json.dumps(opts), target["id"]))
                conn.commit()
            finally:
                conn.close()
            db.set_setting(marker, "1")
            logger.info("%s library starts with %s's settings", target["name"], src.get("name") or "the defaults")
            done.append(builtin)
    except Exception:   # noqa: BLE001 - starts on the defaults, as a new library does
        logger.exception("anime library settings could not be copied")
    return done


# ── per-library quality profile (#2029 step 2) ───────────────────────────────

def default_profile_for(db, kind: Any, *, tmdb_id: Any = None, explicit_id: Any = None,
                        title: Any = None, series_type: Any = None) -> Optional[int]:
    """The default quality profile of the library a title files into (its
    pick, the 4K one by the title's profile, the rules, the default), or None
    when that library has none, which leaves the kind's default and the
    Default exactly as before. The 4K step reads the profile the title would
    have without a library, so this never asks itself. ``series_type`` is
    the show's routing type when the caller already knows it (an anime ask),
    as :func:`choose` takes it. Best-effort."""
    k = kind_of(kind)
    if not k:
        return None
    try:
        # no library has a default profile (every install until one is set):
        # nothing to choose, so routing is never asked
        if not any(x["quality_profile_id"] for x in list_libraries(db, k)):
            return None
        from core.video.quality_profile import profile_by_id

        def profile_library():
            return str(profile_by_id(db, None, kind=k).get("library") or "main")
        lib = choose(db, k, tmdb_id=tmdb_id, explicit_id=explicit_id,
                     profile_library=profile_library, title=title, series_type=series_type)
    except Exception:   # noqa: BLE001 - no libraries: the defaults as before
        return None
    pid = (lib or {}).get("quality_profile_id") or 0
    try:
        return int(pid) if pid and db.get_named_quality_profile(int(pid)) else None
    except Exception:   # noqa: BLE001 - a profile that can't be read is no default
        return None


# ── where a library's downloads go (#2029 step 3) ────────────────────────────

def library_of_folder(db, folder: Any) -> Optional[Dict[str, Any]]:
    """The library a download's target folder belongs to (the folder or the
    deepest library folder holding it), or None for one in no library (the
    anime / YouTube folders, a forced manual placement)."""
    try:
        return library_for_path(db, folder)
    except Exception:   # noqa: BLE001 - no libraries: none
        return None


def client_category(db, target_dir: Any, source: Any) -> Optional[str]:
    """The download client category / label for a grab filed in
    ``target_dir`` over ``source`` (torrent / usenet; EXT.to is a torrent),
    or None for the client's own setting."""
    src = str(source or "").lower()
    key = {"torrent": "torrent_category", "extto": "torrent_category",
           "usenet": "usenet_category"}.get(src)
    if not key:
        return None
    lib = library_of_folder(db, target_dir)
    return ((lib or {}).get("options") or {}).get(key) or None


_TRANSPORT = {"torrent": "torrent", "extto": "torrent", "usenet": "usenet"}


def client_routing(db, target_dir: Any, kind: Any, source: Any) -> Dict[str, Any]:
    """Where a torrent / usenet grab filed in ``target_dir`` goes (#2336):
    ``{client_id, save_path, category, routing_key}``, each None for the
    client's own setting.

    Each field is read from the routing set for the library the folder is in
    (Settings > Downloads, per library), else the routing for the kind's
    built-in library (Movies / TV Shows), else the client's own. The category
    a video library sets on its own card still wins. ``routing_key`` is the
    one whose completed path the import maps the client's path through."""
    from core.downloads.routing import get_library_overrides
    side = _TRANSPORT.get(str(source or "").lower())
    out: Dict[str, Any] = {"client_id": None, "save_path": None, "category": None, "routing_key": None}
    if not side:
        return out
    lib = library_of_folder(db, target_dir)
    keys = []
    if lib and lib.get("id") is not None:
        keys.append(f"video_library:{lib['id']}")
    keys.append("movies" if kind_of(kind) == "movie" else "tv")
    try:
        overrides = [(k, get_library_overrides(k) or {}) for k in keys]
    except Exception:   # noqa: BLE001 - unreadable routing: the client's own settings
        overrides = []

    def pick(field):
        for _key, ov in overrides:
            value = ov.get(field)
            if value not in (None, "", []):
                return value
        return None

    client = pick(f"{side}_client_id")
    if not client:
        # the older per-library assignment map (Settings > the client card)
        try:
            from core.settings import config_manager
            assigned = config_manager.get(f"{side}_client.library_assignments", {}) or {}
            client = next((assigned.get(k) for k in keys if isinstance(assigned, dict) and assigned.get(k)), None)
        except Exception:   # noqa: BLE001
            client = None
    out["client_id"] = str(client).strip() if client and str(client).strip() != "default" else None
    out["category"] = client_category(db, target_dir, source) or pick(f"{side}_category")
    if side == "torrent":
        out["save_path"] = pick("torrent_save_path")
    with_paths = [k for k, ov in overrides if ov.get("completed_path") or ov.get("torrent_save_path")]
    out["routing_key"] = with_paths[0] if with_paths else (keys[0] if out["client_id"] else None)
    return out


def source_chain(lib: Optional[Dict[str, Any]], chain: List[str]) -> List[str]:
    """The download sources a library's automatic searches try, in order:
    its own order, else ``chain`` (the global one)."""
    own = ((lib or {}).get("options") or {}).get("sources") or []
    return list(own) if own else list(chain)


def indexer_ids_for(lib: Optional[Dict[str, Any]]) -> Optional[List[int]]:
    """The Prowlarr indexers a library's searches use (#2029 step 4), or None
    for every indexer (the global allowlist)."""
    ids = ((lib or {}).get("options") or {}).get("indexer_ids") or []
    return list(ids) or None


def allows_automatic(lib: Optional[Dict[str, Any]], owned: bool) -> bool:
    """May the wishlist drain / RSS sync hunt a title filed in ``lib``
    (#2029 step 5)? Not when the library's automatic search is off, nor for
    one already owned when its upgrades are off. No library: yes."""
    o = (lib or {}).get("options") or {}
    if o.get("auto_search") is False:
        return False
    if owned and o.get("upgrades") is False:
        return False
    return True


# ── a second copy in another library (#2029 step 2, movies) ──────────────────

def title_copies(db, kind: Any, tmdb_id: Any) -> List[int]:
    """The libraries a title has a second copy wanted in."""
    k = kind_of(kind)
    try:
        tmdb = int(tmdb_id)
    except (TypeError, ValueError):
        return []
    conn = db.connect()
    try:
        return [int(r[0]) for r in conn.execute(
            "SELECT library_id FROM video_title_copies WHERE kind=? AND tmdb_id=? ORDER BY library_id",
            (k, tmdb)).fetchall()]
    finally:
        conn.close()


def add_copy(db, kind: Any, tmdb_id: Any, library_id: Any, *, title: Any, year: Any = None,
             poster_url: Any = None, profile_id: int = 1,
             quality_profile_id: Any = None) -> Dict[str, Any]:
    """Want a second copy of a movie in another library: the same film in
    Movies and Movies 4K, neither replacing the other. Adds its own wishlist
    row there, judged by ``quality_profile_id`` or that library's default
    profile. Returns the library. Raises ValueError / LookupError."""
    k = kind_of(kind)
    if k != "movie":
        raise ValueError("A second copy is for movies for now")
    try:
        tmdb = int(tmdb_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("The title has no TMDB id") from exc
    lib = get_library(db, library_id)
    if not lib or lib["kind"] != k:
        raise LookupError("No such movie library")
    if not lib["usable"]:
        raise ValueError("%s needs a folder and to be switched on first" % lib["name"])
    if not str(title or "").strip():
        raise ValueError("The title has no name")
    qpid = _int(quality_profile_id) or lib["quality_profile_id"] or None
    if qpid:
        _check_profile(db, qpid)
    conn = db.connect()
    try:
        conn.execute("INSERT OR IGNORE INTO video_title_copies (kind, tmdb_id, library_id) VALUES (?, ?, ?)",
                     (k, tmdb, lib["id"]))
        conn.commit()
    finally:
        conn.close()
    db.add_movie_to_wishlist(tmdb, str(title).strip(), year=year, poster_url=poster_url,
                             profile_id=profile_id, video_library_id=lib["id"],
                             quality_profile_id=qpid)
    return lib


def remove_copy(db, kind: Any, tmdb_id: Any, library_id: Any) -> bool:
    """Stop wanting a copy in that library: its wishlist rows go too. A file
    already there stays on disk (and counts for the title again)."""
    k = kind_of(kind)
    try:
        tmdb, lid = int(tmdb_id), int(library_id)
    except (TypeError, ValueError):
        return False
    conn = db.connect()
    try:
        cur = conn.execute("DELETE FROM video_title_copies WHERE kind=? AND tmdb_id=? AND library_id=?",
                           (k, tmdb, lid))
        conn.commit()
        gone = cur.rowcount
    finally:
        conn.close()
    db.remove_from_wishlist("movie", tmdb_id=tmdb, profile_id=None, video_library_id=lid)
    return bool(gone)


# ── which library a scanned title's files sit in ──────────────────────────────

def _local_path(server_path: str, entries) -> str:
    """the server's path of a file as seen from here: the drive map's
    translation, else as the server wrote it"""
    try:
        from core.video import drive_map
        mapped = drive_map.map_path(entries, server_path) if entries else None
    except Exception:   # noqa: BLE001 - the map is a shortcut, never a failure
        mapped = None
    return mapped or server_path


def attribute_files(db) -> int:
    """Stamp every file and title with the video library it sits in, by
    folder: the server's path through the drive map, else as the server
    wrote it.

    - each file's library (video_file_libraries, #2501): a movie Plex keeps
      as one title with a 1080p file in Movies and a 4K file in Movies 4K
      has one file in each, and each follows its own library's rules
    - every library a title has files in (video_title_memberships): the
      library filters and counts, so that movie shows under both
    - the title's main library (movies.video_library_id /
      shows.video_library_id): its largest file's for a movie, as before,
      for everything that needs one answer. NULL when no library folder
      holds it.

    Run after a scan and whenever the libraries or the folder map change.
    Returns the titles whose main library changed. Best-effort, never
    raises."""
    try:
        from core.video import drive_map
        entries = drive_map.load(db)
    except Exception:   # noqa: BLE001
        entries = []
    changed = 0
    moved = False
    try:
        libs = list_libraries(db)
        by_kind = {k: [x for x in libs if x["kind"] == k] for k in KINDS}
        conn = db.connect()
        try:
            # Cache by the folder seen by library_for_path, not the server's
            # folder: the drive map can translate even two sibling files apart.
            folder_lib: Dict[tuple, Optional[int]] = {}
            roots = {os.path.normcase(os.path.abspath(lib["path"])) for lib in libs
                     if lib.get("path") and lib.get("enabled")}

            def lib_of(kind: str, path: Any) -> Optional[int]:
                if not path:
                    return None
                local = _local_path(str(path), entries).strip()
                if not local:
                    return None
                effective = os.path.normcase(os.path.abspath(local))
                # An exact library root can match itself without its siblings
                # matching it. On POSIX commonpath also collapses a leading
                # double slash that abspath preserves, so look those up directly.
                if effective in roots or (os.name == "posix" and effective.startswith("//")):
                    lib = library_for_path(db, local, libs=by_kind[kind])
                    return lib["id"] if lib else None
                key = (kind, os.path.dirname(effective))
                if key not in folder_lib:
                    lib = library_for_path(db, local, libs=by_kind[kind])
                    folder_lib[key] = lib["id"] if lib else None
                return folder_lib[key]

            files_out: List[tuple] = []
            members: Dict[tuple, int] = {}
            for table, kind, sql in (
                ("movies", "movie",
                 "SELECT f.id, f.relative_path, f.movie_id, NULL, f.movie_id, f.size_bytes "
                 "FROM media_files f WHERE f.movie_id IS NOT NULL"),
                ("shows", "show",
                 "SELECT f.id, f.relative_path, NULL, f.episode_id, e.show_id, f.size_bytes "
                 "FROM media_files f JOIN episodes e ON e.id = f.episode_id"),
            ):
                main: Dict[int, tuple] = {}            # title -> (rank, library)
                for fid, path, movie_id, episode_id, title_id, size in conn.execute(sql).fetchall():
                    lid = lib_of(kind, path)
                    files_out.append((fid, path or "", movie_id, episode_id, lid))
                    if lid is not None:
                        k = (kind, int(title_id), lid)
                        members[k] = members.get(k, 0) + 1
                    # a movie's main library is its largest file's (as before);
                    # a show's the one most of its episode files sit in
                    rank = (int(size or 0),) if kind == "movie" else (0,)
                    have = main.get(int(title_id))
                    if kind == "show":
                        main[int(title_id)] = (0, None)  # filled from the counts below
                    elif have is None or rank > have[0]:
                        main[int(title_id)] = (rank, lid)
                if kind == "show":
                    for (k, tid, lid), n in members.items():
                        if k != "show":
                            continue
                        have = main.get(tid)
                        if have is None or have[1] is None or n > have[0]:
                            main[tid] = (n, lid)
                updates = []
                for row_id, current in conn.execute(
                        "SELECT id, video_library_id FROM %s" % table).fetchall():
                    want = main.get(int(row_id), (None, None))[1]
                    if want != current:
                        updates.append((want, row_id))
                if updates:
                    conn.executemany("UPDATE %s SET video_library_id=? WHERE id=?" % table, updates)
                    changed += len(updates)
            # rewritten only when something changed: a quick scan that moved
            # nothing leaves both tables (and the manager's summed rows) alone
            had_files = {tuple(r) for r in conn.execute(
                "SELECT media_file_id, relative_path, movie_id, episode_id, library_id "
                "FROM video_file_libraries").fetchall()}
            had_members = {tuple(r) for r in conn.execute(
                "SELECT kind, title_id, library_id, files FROM video_title_memberships").fetchall()}
            want_files = {tuple(x) for x in files_out}
            want_members = {(k, tid, lid, n) for (k, tid, lid), n in members.items()}
            moved = had_files != want_files or had_members != want_members
            if moved:
                conn.execute("DELETE FROM video_file_libraries")
                conn.executemany(
                    "INSERT OR REPLACE INTO video_file_libraries "
                    "(media_file_id, relative_path, movie_id, episode_id, library_id) VALUES (?, ?, ?, ?, ?)",
                    files_out)
                conn.execute("DELETE FROM video_title_memberships")
                conn.executemany(
                    "INSERT INTO video_title_memberships (kind, title_id, library_id, files) "
                    "VALUES (?, ?, ?, ?)", sorted(want_members))
            conn.commit()
        finally:
            conn.close()
        # the library manager's summed-up rows carry the memberships
        if moved or changed:
            try:
                from core.video import library_manager
                library_manager.expire(db)
            except Exception:   # noqa: BLE001
                pass
    except Exception:   # noqa: BLE001 - attribution is an assist, never a failed scan
        logger.debug("attribute_files failed", exc_info=True)
    return changed


def attribute_title(db, kind: Any, title_id: Any) -> None:
    """attribute_files for one movie or show (#2501): its files' libraries,
    the libraries it is in and its main library, right after a file of it
    landed, moved, was renamed or deleted, so a 1080p upgrade into Movies is
    a Movies file now, not after the next scan. best-effort, never raises."""
    k = kind_of(kind)
    try:
        tid = int(title_id)
    except (TypeError, ValueError):
        return
    if k is None:
        return
    try:
        from core.video import drive_map
        entries = drive_map.load(db)
    except Exception:   # noqa: BLE001
        entries = []
    try:
        libs = [x for x in list_libraries(db) if x["kind"] == k]
        conn = db.connect()
        try:
            if k == "movie":
                files = conn.execute("SELECT f.id, f.relative_path, f.movie_id, NULL, f.size_bytes "
                                     "FROM media_files f WHERE f.movie_id = ?", (tid,)).fetchall()
                conn.execute("DELETE FROM video_file_libraries WHERE movie_id = ?", (tid,))
            else:
                files = conn.execute("SELECT f.id, f.relative_path, NULL, f.episode_id, f.size_bytes "
                                     "FROM media_files f JOIN episodes e ON e.id = f.episode_id "
                                     "WHERE e.show_id = ?", (tid,)).fetchall()
                conn.execute("DELETE FROM video_file_libraries WHERE episode_id IN "
                             "(SELECT id FROM episodes WHERE show_id = ?)", (tid,))
            counts: Dict[int, int] = {}
            best = (-1, None)
            for fid, path, movie_id, episode_id, size in files:
                lib = library_for_path(db, _local_path(str(path), entries), libs=libs) if path else None
                lid = lib["id"] if lib else None
                conn.execute("INSERT OR REPLACE INTO video_file_libraries (media_file_id, relative_path, "
                             "movie_id, episode_id, library_id) VALUES (?, ?, ?, ?, ?)",
                             (fid, path or "", movie_id, episode_id, lid))
                if lid is not None:
                    counts[lid] = counts.get(lid, 0) + 1
                if k == "movie" and int(size or 0) > best[0]:
                    best = (int(size or 0), lid)
            conn.execute("DELETE FROM video_title_memberships WHERE kind = ? AND title_id = ?", (k, tid))
            conn.executemany("INSERT INTO video_title_memberships (kind, title_id, library_id, files) "
                             "VALUES (?, ?, ?, ?)", [(k, tid, lid, n) for lid, n in counts.items()])
            main = best[1] if k == "movie" else (max(counts, key=lambda x: counts[x]) if counts else None)
            # the last file gone: no main library either
            conn.execute("UPDATE %s SET video_library_id = ? WHERE id = ?"
                         % ("movies" if k == "movie" else "shows"), (main, tid))
            conn.commit()
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 - the next scan attributes it anyway
        logger.debug("attribute_title failed for %s %s", k, tid, exc_info=True)
        return
    try:
        from core.video import library_manager
        library_manager.refresh(db, "movies" if k == "movie" else "shows", [tid])
    except Exception:   # noqa: BLE001
        pass


def file_libraries(db, files: List[Dict[str, Any]], *, id_key: str = "file_id",
                   path_key: str = "relative_path") -> Dict[int, Optional[int]]:
    """file id -> the library it sits in (#2501), as the last attribution
    found it (None: in no library folder, or not attributed yet). ``files``
    carry their id and path: a row whose path changed since is not read."""
    ids = {}
    for f in files or ():
        try:
            ids[int(f[id_key])] = str(f.get(path_key) or "")
        except (KeyError, TypeError, ValueError):
            continue
    out: Dict[int, Optional[int]] = {i: None for i in ids}
    if not ids:
        return out
    conn = db.connect()
    try:
        keys = list(ids)
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            for fid, path, lid in conn.execute(
                    "SELECT media_file_id, relative_path, library_id FROM video_file_libraries "
                    "WHERE media_file_id IN (%s)" % ",".join("?" * len(chunk)), chunk).fetchall():
                if ids.get(int(fid)) == str(path or ""):
                    out[int(fid)] = int(lid) if lid is not None else None
    except Exception:   # noqa: BLE001 - a database from before #2501: one library
        pass
    finally:
        conn.close()
    return out


def other_library_files(db, rows: List[Dict[str, Any]], library_id: Any) -> Dict[int, str]:
    """file id -> the other library's name, for the files of a title that sit
    in a library other than ``library_id`` when the title is in more than
    one (#2501). a move or a tidy-up into one library leaves those alone:
    the 4K version in Movies 4K never rides along when the movie moves to
    Movies. {} for a title in one library (everything moves, as before)."""
    lib_of = file_libraries(db, rows)
    found = {lid for lid in lib_of.values() if lid is not None}
    if len(found) < 2:
        return {}
    try:
        target = int(library_id) if library_id is not None else None
    except (TypeError, ValueError):
        target = None
    names = {x["id"]: x["name"] for x in list_libraries(db)}
    return {fid: names.get(lid, "another library") for fid, lid in lib_of.items()
            if lid is not None and lid != target}


def memberships(db, kind: Any, title_id: Any) -> List[Dict[str, Any]]:
    """the libraries a title has files in (#2501), the main one first:
    [{id, name, files}]. empty when it is in none (or before the first
    attribution)."""
    k = kind_of(kind)
    try:
        tid = int(title_id)
    except (TypeError, ValueError):
        return []
    if k is None:
        return []
    names = {x["id"]: x["name"] for x in list_libraries(db, k)}
    conn = db.connect()
    try:
        main = conn.execute("SELECT video_library_id FROM %s WHERE id=?" % ("movies" if k == "movie" else "shows"),
                            (tid,)).fetchone()
        rows = conn.execute("SELECT library_id, files FROM video_title_memberships "
                            "WHERE kind=? AND title_id=? ORDER BY files DESC, library_id",
                            (k, tid)).fetchall()
    except Exception:   # noqa: BLE001 - a database from before #2501
        return []
    finally:
        conn.close()
    main_id = main[0] if main else None
    out = [{"id": int(r[0]), "name": names.get(int(r[0]), "Library"), "files": int(r[1] or 0),
            "main": int(r[0]) == main_id} for r in rows]
    out.sort(key=lambda x: not x["main"])
    return out


__all__ = ["KINDS", "kind_of", "normalize_options", "list_libraries", "get_library",
           "create_library", "update_library", "delete_library", "set_default",
           "title_assignment", "assign_title", "has_rules", "rule_match", "title_tags",
           "choose", "custom_folders", "library_for_path", "folder_for",
           "default_profile_for", "title_copies", "add_copy", "remove_copy", "attribute_files",
           "memberships", "file_libraries", "other_library_files", "attribute_title",
           "SOURCES", "library_of_folder", "client_category", "source_chain", "indexer_ids_for",
           "allows_automatic", "ANIME_BUILTINS", "ANIME_COPY_MARKERS", "copy_anime_settings"]

