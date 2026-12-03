"""Further out: artists two steps from your taste.

the first step is the recommendations you already get (artists like the
ones in your library or on your watchlist). this takes the strongest of
those and asks who is like *them*, so each pick comes "via" an artist you
were recommended, one step further out than Discover usually goes.

- per profile: built from that profile's own recommendations
- fetched in the background with the same MusicMap lookup the similar
  artists worker uses, and paused by the same switch
- an artist you own, are watching, or are already recommended never shows
- the adventurousness dial decides the reach: on the safe end only artists
  two or more of your recommendations point to, on the adventurous end the
  long tail too, least popular first
- blocked artists and genres are taken out by the route's filter
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from utils.logging_config import get_logger

logger = get_logger("discovery.further_out")

FRESH_FOR_S = 7 * 86400        # a profile's second step is fetched again weekly
VIA_ARTISTS = 15               # how many first-step artists it fans out from
PER_VIA = 12                   # who each of them is like
SHELF_MIN, SHELF_MAX = 8, 24   # how many the shelf shows, safe end to adventurous end


def ensure_tables(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS discover_further_out (
        profile_id INTEGER NOT NULL,
        via_name TEXT NOT NULL,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL,
        rank INTEGER NOT NULL,
        spotify_id TEXT, itunes_id TEXT, deezer_id TEXT, musicbrainz_id TEXT,
        image_url TEXT, genres TEXT, popularity INTEGER,
        PRIMARY KEY (profile_id, via_name, name_key))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS discover_further_out_fetches (
        profile_id INTEGER PRIMARY KEY,
        fetched_at REAL NOT NULL,
        error TEXT)""")


def _key(name: Any) -> str:
    return " ".join(str(name or "").lower().split())


def _first_step(database, profile_id: int, limit: int) -> List[Any]:
    """the profile's strongest recommendations, consensus first (the dial
    is applied when reading, not here: the fan-out wants the surest seeds)"""
    try:
        return list(database.get_top_similar_artists(limit=limit, profile_id=profile_id) or [])
    except Exception as exc:  # noqa: BLE001
        logger.debug("first step read failed: %s", exc)
        return []


def _known_keys(database, profile_id: int) -> set:
    """artists the profile already has an answer for: every first-step
    recommendation and every watchlist artist"""
    keys: set = set()
    try:
        with database._get_connection() as conn:
            for (name,) in conn.execute(
                    "SELECT DISTINCT similar_artist_name FROM similar_artists WHERE profile_id = ?",
                    (profile_id,)):
                keys.add(_key(name))
    except Exception as exc:  # noqa: BLE001
        logger.debug("first step names failed: %s", exc)
    try:
        for w in database.get_watchlist_artists(profile_id=profile_id) or []:
            keys.add(_key(getattr(w, "artist_name", None)))
    except Exception as exc:  # noqa: BLE001
        logger.debug("watchlist names failed: %s", exc)
    keys.discard("")
    return keys


def refresh(database, profile_id: int, fetch_similar: Callable[[str, int], List[Dict[str, Any]]]) -> int:
    """fan out from the profile's first step, in the caller's thread. the
    fresh set replaces the old one whole. returns how many rows it stored"""
    seeds = _first_step(database, profile_id, VIA_ARTISTS)
    rows: List[tuple] = []
    asked = 0
    for s in seeds:
        via = getattr(s, "similar_artist_name", None)
        if not via:
            continue
        try:
            found = fetch_similar(via, PER_VIA) or []
            asked += 1
        except Exception as exc:  # noqa: BLE001 - one artist never stops the rest
            logger.debug("further out: %s failed: %s", via, exc)
            continue
        for rank, a in enumerate(found, 1):
            name = (a or {}).get("name")
            if not name or _key(name) == _key(via):
                continue
            genres = a.get("genres")
            rows.append((profile_id, via, name, _key(name), rank, a.get("spotify_id"), a.get("itunes_id"),
                         a.get("deezer_id"), a.get("musicbrainz_id"), a.get("image_url"),
                         json.dumps(genres) if isinstance(genres, list) else genres,
                         int(a.get("popularity") or 0)))
    with database._get_connection() as conn:
        ensure_tables(conn)
        if seeds and not asked:
            # every lookup failed (offline, MusicMap down): keep the last good set
            conn.execute("""INSERT INTO discover_further_out_fetches (profile_id, fetched_at, error) VALUES (?, ?, ?)
                            ON CONFLICT(profile_id) DO UPDATE SET fetched_at=excluded.fetched_at, error=excluded.error""",
                         (profile_id, time.time(), "no lookups answered"))
            conn.commit()
            return 0
        conn.execute("DELETE FROM discover_further_out WHERE profile_id = ?", (profile_id,))
        conn.executemany("""INSERT OR IGNORE INTO discover_further_out
            (profile_id, via_name, name, name_key, rank, spotify_id, itunes_id, deezer_id, musicbrainz_id,
             image_url, genres, popularity) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
        conn.execute("""INSERT INTO discover_further_out_fetches (profile_id, fetched_at, error) VALUES (?, ?, NULL)
                        ON CONFLICT(profile_id) DO UPDATE SET fetched_at=excluded.fetched_at, error=NULL""",
                     (profile_id, time.time()))
        conn.commit()
    return len(rows)


_running: set = set()
_lock = threading.Lock()


def musicmap_fetcher(spotify_client: Any) -> Optional[Callable[[str, int], List[Dict[str, Any]]]]:
    """the similar artists worker's own lookup, or None while that worker is paused"""
    from core.settings import config_manager
    if config_manager.get("similar_artists_enrichment_paused", False):
        return None
    from core.watchlist_scanner import get_watchlist_scanner
    scanner = get_watchlist_scanner(spotify_client)
    return getattr(scanner, "_fetch_similar_artists_from_musicmap", None) if scanner else None


def refresh_if_stale(database, profile_id: int, fetcher: Callable[[], Any], *, force: bool = False) -> bool:
    """start a background fan-out when the profile's is older than a week
    (or missing). True when one started"""
    with database._get_connection() as conn:
        ensure_tables(conn)
        row = conn.execute("SELECT fetched_at FROM discover_further_out_fetches WHERE profile_id = ?",
                           (profile_id,)).fetchone()
    if not force and row and time.time() - float(row[0] or 0) < FRESH_FOR_S:
        return False
    fetch = fetcher()
    if fetch is None:
        return False
    with _lock:
        if profile_id in _running:
            return False
        _running.add(profile_id)

    def run():
        try:
            refresh(database, profile_id, fetch)
        except Exception as exc:  # noqa: BLE001
            logger.warning("further out for profile %s failed: %s", profile_id, exc)
        finally:
            with _lock:
                _running.discard(profile_id)
    threading.Thread(target=run, name=f"further-out-{profile_id}", daemon=True).start()
    return True


def is_running(profile_id: int) -> bool:
    with _lock:
        return profile_id in _running


def shelf_size(level: float) -> int:
    return int(round(SHELF_MIN + (SHELF_MAX - SHELF_MIN) * max(0.0, min(1.0, level))))


def read(database, profile_id: int, level: float, *,
         owned: Callable[[Sequence[str]], set]) -> List[Dict[str, Any]]:
    """the shelf: each artist once, with the recommendations it comes via.

    safe end: only artists two or more of your recommendations point to,
    most-pointed-to first. adventurous end: everyone, least popular first.
    in between, the more adventurous, the more single-via and obscure picks
    make it in."""
    with database._get_connection() as conn:
        ensure_tables(conn)
        rows = conn.execute("""SELECT via_name, name, name_key, rank, spotify_id, itunes_id, deezer_id,
                                      musicbrainz_id, image_url, genres, popularity
                               FROM discover_further_out WHERE profile_id = ?
                               ORDER BY rowid""", (profile_id,)).fetchall()   # stored strongest via first
    if not rows:
        return []
    known = _known_keys(database, profile_id)
    by: Dict[str, Dict[str, Any]] = {}
    for via, name, key, rank, sp, it, dz, mb, img, genres, pop in rows:
        if key in known:
            continue
        a = by.get(key)
        if a is None:
            try:
                g = json.loads(genres) if isinstance(genres, str) and genres.startswith("[") else genres
            except ValueError:
                g = None
            a = by[key] = {"artist_name": name, "spotify_artist_id": sp, "itunes_artist_id": it,
                           "deezer_artist_id": dz, "musicbrainz_artist_id": mb, "image_url": img,
                           "genres": (g or [])[:3] if isinstance(g, list) else [], "popularity": pop or 0,
                           "via": [], "_best_rank": rank}
        for col, val in (("spotify_artist_id", sp), ("itunes_artist_id", it), ("deezer_artist_id", dz),
                         ("musicbrainz_artist_id", mb), ("image_url", img)):
            if not a.get(col) and val:
                a[col] = val
        if via not in a["via"]:
            a["via"].append(via)
        a["_best_rank"] = min(a["_best_rank"], rank)
    if not by:
        return []
    have = owned([a["artist_name"] for a in by.values()])
    cands = [a for a in by.values() if _key(a["artist_name"]) not in have]
    lvl = max(0.0, min(1.0, float(level or 0)))
    # the safe end wants agreement: one via only counts once the dial is up
    if lvl < 0.35:
        agreed = [a for a in cands if len(a["via"]) >= 2]
        cands = agreed or cands
    pop_max = max((a["popularity"] for a in cands), default=0) or 1

    def score(a):
        agreement = len(a["via"]) + (PER_VIA - min(a["_best_rank"], PER_VIA)) / (PER_VIA * 2)
        # no popularity known reads as middling, never as the most obscure
        obscurity = 1.0 - a["popularity"] / pop_max if a["popularity"] else 0.5
        return (1 - lvl) * agreement + lvl * (obscurity * 3)
    cands.sort(key=lambda a: (-score(a), a["artist_name"].lower()))
    out = []
    for a in cands[:shelf_size(lvl)]:
        a.pop("_best_rank", None)
        a["occurrence_count"] = len(a["via"])
        out.append(a)
    return out
