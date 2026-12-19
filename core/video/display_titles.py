"""Which title the library shows (#2367).

a title can be known by another name in your country: How to Train Your
Dragon is "Dragons" in france. the library showed the media server's title,
always. Settings, Library, "titles shown as" now picks one of:

- "" (the default): the server's title, as before
- "original": the original-language one ("Shingeki no Kyojin")
- a country code ("FR"): that country's title, its own translation first

only what you see changes. movies.title / shows.title stay the server's,
since searches, grabs and matching all read them. the other names come from
tmdb (the same lookup searches use, cached by the enrichment engine) and are
kept in video_title_names, filled in the background: a title with none yet
shows the server's until they land.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

SETTING = "library_title"
# a backfill pass asks tmdb about at most this many titles; the next read
# that finds more missing starts another
BACKFILL_BATCH = 400

_backfill_running = threading.Event()
# a read that finds the setting on starts a pass at most this often; saving
# the setting starts one at once
BACKFILL_EVERY_SECONDS = 600
_last_backfill = [0.0]
# the names kept are read from tmdb this way. a change to how they're read
# bumps it, and the next pass asks again for every title (#2401: a french
# film kept its working title as its french name)
NAMES_VERSION = 2
NAMES_VERSION_SETTING = "library_title_names_version"


def normalize_mode(value: Any) -> str:
    """"", "original" or a two-letter country code"""
    v = str(value or "").strip()
    if v.lower() == "original":
        return "original"
    if len(v) == 2 and v.isalpha():
        return v.upper()
    return ""


def read_mode(conn) -> str:
    try:
        row = conn.execute("SELECT value FROM video_settings WHERE key = ?", (SETTING,)).fetchone()
    except Exception:   # noqa: BLE001 - an old db without settings shows the server's title
        return ""
    return normalize_mode(row[0] if row else "")


def pick(mode: str, original: Optional[str], regional: Any) -> Optional[str]:
    """the name ``mode`` asks for, None when there isn't one (the server's
    title stands)"""
    if mode == "original":
        return (original or "").strip() or None
    if not mode:
        return None
    if isinstance(regional, str):
        try:
            regional = json.loads(regional)
        except (TypeError, ValueError):
            regional = None
    names = (regional or {}).get(mode) if isinstance(regional, dict) else None
    if isinstance(names, list) and names:
        return str(names[0]).strip() or None
    return None


def name_map(conn, kind: str, mode: Optional[str] = None) -> Dict[int, str]:
    """{tmdb_id: the title to show} for every title of ``kind`` that has one.
    {} when the setting is the server's title (no read at all)"""
    mode = read_mode(conn) if mode is None else mode
    if not mode:
        return {}
    out: Dict[int, str] = {}
    try:
        # one json row: the catalog reads this for every title (#2816)
        from database.packed_rows import packed_rows
        rows = packed_rows(conn, "SELECT tmdb_id, original, regional FROM video_title_names WHERE kind = ?",
                           (kind,))
    except Exception:   # noqa: BLE001 - before the table exists
        return {}
    for r in rows:
        name = pick(mode, r[1], r[2])
        if name:
            out[int(r[0])] = name
    return out


def lookup(conn, kind: str, mode: Optional[str] = None) -> Dict[int, tuple]:
    """{tmdb_id: (the name shown or None, [every name searched])} for the
    library pages' search and sort (#2401). searched: the original title,
    and the picked country's names. {} when nothing is kept"""
    mode = read_mode(conn) if mode is None else mode
    try:
        rows = conn.execute("SELECT tmdb_id, original, regional FROM video_title_names WHERE kind = ?",
                            (kind,)).fetchall()
    except Exception:   # noqa: BLE001 - before the table exists
        return {}
    out: Dict[int, tuple] = {}
    for r in rows:
        regional = r[2]
        if isinstance(regional, str):
            try:
                regional = json.loads(regional)
            except (TypeError, ValueError):
                regional = None
        names = [str(r[1]).strip()] if r[1] and str(r[1]).strip() else []
        if mode and mode != "original" and isinstance(regional, dict):
            names += [str(n).strip() for n in (regional.get(mode) or []) if str(n or "").strip()]
        shown = pick(mode, r[1], regional) if mode else None
        if names or shown:
            out[int(r[0])] = (shown, names)
    return out


def sql_shown(mode: str, alias: str = "n") -> Optional[str]:
    """the SQL for the name ``mode`` shows, off a video_title_names row
    joined as ``alias``. None for the server's title. the mode is
    normalize_mode's, letters only, so it is safe inside the path"""
    if mode == "original":
        return f"NULLIF(TRIM({alias}.original), '')"
    if len(mode) == 2 and mode.isalpha():
        return (f"NULLIF(TRIM(CASE WHEN json_valid({alias}.regional) "
                f"THEN json_extract({alias}.regional, '$.{mode.upper()}[0]') END), '')")
    return None


def sql_names_match(mode: str, alias: str = "n") -> str:
    """SQL true when a kept name matches the one ? (a LIKE pattern): the
    original title, or one of the picked country's names. takes the pattern
    once, or twice for a country"""
    sql = f"{alias}.original LIKE ? COLLATE NOCASE"
    if len(mode) == 2 and mode.isalpha():
        sql += (f" OR EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid({alias}.regional) "
                f"THEN {alias}.regional ELSE '{{}}' END, '$.{mode.upper()}') j "
                f"WHERE j.value LIKE ? COLLATE NOCASE)")
    return sql


def _tmdb_int(v: Any) -> Optional[int]:
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def annotate(conn, kind: str, items: Iterable[Dict[str, Any]], *, id_key: str = "tmdb_id",
             title_key: str = "title", out_key: str = "display_title") -> None:
    """set ``out_key`` on each item to the title to show (its own title when
    there's no other). a payload that grabs or searches keeps ``title``"""
    mode = read_mode(conn)
    names = name_map(conn, kind, mode)
    for it in items:
        if isinstance(it, dict):
            it[out_key] = names.get(_tmdb_int(it.get(id_key)) or -1) or it.get(title_key)
    if mode:
        maybe_backfill()


def store(conn, kind: str, tmdb_id: int, ident: Dict[str, Any]) -> None:
    regional = ident.get("regional") if isinstance(ident.get("regional"), dict) else {}
    conn.execute(
        "INSERT INTO video_title_names (kind, tmdb_id, original, regional, fetched_at) "
        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(kind, tmdb_id) DO UPDATE SET original = excluded.original, "
        "regional = excluded.regional, fetched_at = excluded.fetched_at",
        (kind, int(tmdb_id), ident.get("original_name"), json.dumps(regional, ensure_ascii=False)))
    # names this code kept are current: they're never cleared as stale
    conn.execute("INSERT OR IGNORE INTO video_settings (key, value) VALUES (?, ?)",
                 (NAMES_VERSION_SETTING, str(NAMES_VERSION)))


def missing(conn, limit: int = BACKFILL_BATCH) -> List[tuple]:
    """[(kind, tmdb_id)] of library titles with no names kept yet"""
    rows = conn.execute(
        """SELECT 'movie', m.tmdb_id FROM movies m
            WHERE m.tmdb_id IS NOT NULL AND m.tmdb_id != ''
              AND NOT EXISTS (SELECT 1 FROM video_title_names n
                               WHERE n.kind = 'movie' AND n.tmdb_id = m.tmdb_id)
           UNION
           SELECT 'show', s.tmdb_id FROM shows s
            WHERE s.tmdb_id IS NOT NULL AND s.tmdb_id != ''
              AND NOT EXISTS (SELECT 1 FROM video_title_names n
                               WHERE n.kind = 'show' AND n.tmdb_id = s.tmdb_id)
           LIMIT ?""", (int(limit),)).fetchall()
    return [(r[0], int(r[1])) for r in rows if _tmdb_int(r[1])]


def backfill(db, identity=None, limit: int = BACKFILL_BATCH) -> int:
    """ask tmdb for the names of titles that have none kept. returns how many
    were stored. a title tmdb can't answer for is left to ask again later"""
    if identity is None:
        from core.automation.handlers.video_process_wishlist import tmdb_identity as identity
    conn = db._get_connection()
    try:
        _forget_stale_names(conn)
        todo = missing(conn, limit)
    finally:
        conn.close()
    done = 0
    for kind, tmdb_id in todo:
        ident = identity(kind, tmdb_id) or {}
        if not ident:
            continue
        conn = db._get_connection()
        try:
            store(conn, kind, tmdb_id, ident)
            conn.commit()
            done += 1
        except Exception:   # noqa: BLE001 - one title never stops the rest
            logger.debug("title names not stored for %s %s", kind, tmdb_id, exc_info=True)
        finally:
            conn.close()
    return done


def _forget_stale_names(conn) -> None:
    """names kept before the way they're read changed are asked for again"""
    try:
        row = conn.execute("SELECT value FROM video_settings WHERE key = ?",
                           (NAMES_VERSION_SETTING,)).fetchone()
        have = int(row[0]) if row and str(row[0] or "").isdigit() else 1
        if have >= NAMES_VERSION:
            return
        conn.execute("DELETE FROM video_title_names")
        conn.execute("INSERT OR REPLACE INTO video_settings (key, value) VALUES (?, ?)",
                     (NAMES_VERSION_SETTING, str(NAMES_VERSION)))
        conn.commit()
        logger.info("display titles: names kept the old way go, they're asked for again")
    except Exception:   # noqa: BLE001 - old names are better than none
        logger.debug("stale display title names not cleared", exc_info=True)


def backfill_for_naming(rows: Iterable[Dict[str, Any]]) -> bool:
    """start a backfill when a film the naming checks read has no names kept:
    they accept a file named by its tmdb title (#2826), whatever title the
    library shows. True when one started"""
    for r in rows or ():
        if (r.get("scope") in (None, "movie") and r.get("tmdb_id")
                and r.get("title_original") is None and r.get("title_regional") is None):
            return maybe_backfill()
    return False


def maybe_backfill(force: bool = False) -> bool:
    """start a background backfill unless one is running (or ran lately and
    this isn't ``force``). True when started"""
    import time
    if _backfill_running.is_set():
        return False
    if not force and time.time() - _last_backfill[0] < BACKFILL_EVERY_SECONDS:
        return False
    _last_backfill[0] = time.time()
    _backfill_running.set()

    def run():
        try:
            from api.video import get_video_db
            n = backfill(get_video_db())
            if n:
                logger.info("display titles: names kept for %d titles", n)
                forget_views()
        except Exception:   # noqa: BLE001 - a display nicety, never a crash
            logger.debug("display title backfill failed", exc_info=True)
        finally:
            _backfill_running.clear()

    threading.Thread(target=run, name="display-title-backfill", daemon=True).start()
    return True


def forget_views() -> None:
    """the player catalog caches its rows; names that landed show on its next read"""
    try:
        from api.player import _forget_catalog_views
        _forget_catalog_views()
    except Exception:   # noqa: BLE001
        pass
