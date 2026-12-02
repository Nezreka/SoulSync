"""Genres you never want recommended.

A profile's blocked genres keep discovery (recommendations, mixes, recipes,
stations, the artist map) from showing music of that genre. Blocking a genre
blocks its sub-genres too: "metal" takes "black metal" and "heavy metal",
never "metalcore" (whole words only).

An item's genres are its own (a track or album that carries them) and its
artists' (looked up in the library and the similar-artist cache, the indexed
ones). Music you own is never hidden: a genre block shapes what's suggested,
not your library. It isn't an acquisition rule either: the blocklist that
gates downloads is core/blocklist.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("discovery.genre_blocks")

_SPLIT = re.compile(r"[^\w]+", re.UNICODE)
_GENRE_KEYS = ("genres", "genre", "artist_genres", "_artist_genres_raw", "album_genres",
               "track_genres", "tags")
_OWNED_KEYS = ("in_library", "owned", "is_owned", "in_library_album")


def normalize(text: Any) -> str:
    """'Hip-Hop & R&B' -> 'hip hop and r and b'"""
    raw = str(text or "").casefold().replace("&", " and ")
    return " ".join(t for t in _SPLIT.split(raw.replace("_", " ")) if t)


def matches(term: str, genre: str) -> bool:
    """``term`` (normalized) blocks ``genre`` (normalized): the same, or a
    sub-genre that holds it as whole words ("metal" in "black metal")."""
    if not term or not genre:
        return False
    if term == genre:
        return True
    return f" {term} " in f" {genre} "


def genre_list(value: Any) -> List[str]:
    """Genres from a list, a json string, a comma string or {name} dicts."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith("["):
            try:
                return genre_list(json.loads(raw))
            except ValueError:
                pass
        return [p for p in (s.strip() for s in raw.split(",")) if p]
    if isinstance(value, (list, tuple, set)):
        out: List[str] = []
        for v in value:
            out.extend(genre_list(v.get("name") if isinstance(v, dict) else v))
        return out
    return []


def item_genres(item: Any) -> Set[str]:
    """The genres an item carries itself (normalized)."""
    if not isinstance(item, dict):
        return set()
    found: Set[str] = set()
    for key in _GENRE_KEYS:
        found.update(normalize(g) for g in genre_list(item.get(key)))
    album = item.get("album")
    if isinstance(album, dict):
        found.update(normalize(g) for g in genre_list(album.get("genres")))
    found.discard("")
    return found


def is_owned(item: Any) -> bool:
    return isinstance(item, dict) and any(item.get(k) is True or item.get(k) == 1 for k in _OWNED_KEYS)


# ── storage ──────────────────────────────────────────────────────────────────

def ensure_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS discovery_genre_blocks (
            profile_id INTEGER NOT NULL,
            genre TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (profile_id, genre)
        )""")


def _conn(database):
    conn = database._get_connection()
    ensure_table(conn)
    return conn


def list_blocks(database, profile_id: int) -> List[str]:
    """This profile's blocked genres, as typed, newest first."""
    conn = _conn(database)
    try:
        return [r[0] for r in conn.execute(
            "SELECT genre FROM discovery_genre_blocks WHERE profile_id=? ORDER BY created_at DESC, genre",
            (int(profile_id or 1),))]
    finally:
        conn.close()


def add_block(database, profile_id: int, genre: str) -> bool:
    name = " ".join(str(genre or "").split())[:80]
    if not normalize(name):
        return False
    conn = _conn(database)
    try:
        if any(normalize(g) == normalize(name) for g in [r[0] for r in conn.execute(
                "SELECT genre FROM discovery_genre_blocks WHERE profile_id=?", (int(profile_id or 1),))]):
            return True
        conn.execute("INSERT INTO discovery_genre_blocks(profile_id, genre) VALUES (?, ?)",
                     (int(profile_id or 1), name))
        conn.commit()
        return True
    finally:
        conn.close()


def remove_block(database, profile_id: int, genre: str) -> bool:
    conn = _conn(database)
    try:
        target = normalize(genre)
        rows = [r[0] for r in conn.execute(
            "SELECT genre FROM discovery_genre_blocks WHERE profile_id=?", (int(profile_id or 1),))]
        gone = [g for g in rows if normalize(g) == target]
        for g in gone:
            conn.execute("DELETE FROM discovery_genre_blocks WHERE profile_id=? AND genre=?",
                         (int(profile_id or 1), g))
        conn.commit()
        return bool(gone)
    finally:
        conn.close()


def blocked_terms(database, profile_id: int) -> frozenset:
    try:
        return frozenset(t for t in (normalize(g) for g in list_blocks(database, profile_id)) if t)
    except Exception as exc:  # noqa: BLE001 - never take a page down
        logger.warning("genre blocks unreadable, none applied: %s", exc)
        return frozenset()


# ── an artist's genres ───────────────────────────────────────────────────────

_GENRES_OF: Dict[Tuple[str, str], Tuple[float, Set[str]]] = {}
_GENRES_OF_TTL = 600


def artist_genres(database, names: Iterable[str]) -> Dict[str, Set[str]]:
    """the lookup below, with each artist's answer kept ten minutes: a
    filtered page asks about the same few hundred artists on every view"""
    import time
    now = time.monotonic()
    db_key = str(getattr(database, 'database_path', '') or id(database))
    wanted = {str(n) for n in names if isinstance(n, str) and n.strip()}
    out: Dict[str, Set[str]] = {}
    todo = []
    for n in wanted:
        hit = _GENRES_OF.get((db_key, n.casefold()))
        if hit and now - hit[0] < _GENRES_OF_TTL:
            out[n.casefold()] = set(hit[1])
        else:
            todo.append(n)
    if todo:
        fresh = _artist_genres(database, todo)
        if len(_GENRES_OF) > 50_000:
            _GENRES_OF.clear()
        for key, genres in fresh.items():
            _GENRES_OF[(db_key, key)] = (now, set(genres))
        out.update(fresh)
    return out


def _artist_genres(database, names: Iterable[str]) -> Dict[str, Set[str]]:
    """casefolded artist name -> its genres (normalized). The library's
    genres when it knows the artist (by its indexed name key); else the
    discovery pool's and the similar-artist cache's (each by an indexed
    name), keeping only genres most of their rows agree on: one row can carry another artist's genres
    (Metallica once tagged Hip-Hop/Rap among three Metal rows). Every asked
    name gets an entry, empty when nothing knows it."""
    from collections import Counter
    wanted = sorted({str(n) for n in names if isinstance(n, str) and n.strip()})
    out: Dict[str, Set[str]] = {n.casefold(): set() for n in wanted}
    if not wanted:
        return out
    from core.library2.importer import normalize_name
    by_key: Dict[str, List[str]] = {}
    for n in wanted:
        by_key.setdefault(normalize_name(n), []).append(n.casefold())
    keys = [k for k in by_key if k]
    library: Set[str] = set()
    votes: Dict[str, Counter] = {}
    rows_with: Counter = Counter()
    conn = database._get_connection()
    try:
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            try:
                for key, genres in conn.execute(
                        f"SELECT name_key, genres FROM lib2_artists WHERE name_key IN ({marks})", chunk):
                    found = {normalize(g) for g in genre_list(genres)} - {""}
                    for name in by_key.get(key, ()):
                        if found:
                            out[name] |= found
                            library.add(name)
            except Exception as exc:  # noqa: BLE001 - one source missing: the other
                logger.debug("library genre lookup skipped: %s", exc)
        rest = [n for n in wanted if n.casefold() not in library]
        for start in range(0, len(rest), 400):
            chunk = rest[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            try:
                # one row per distinct spelling, with how many rows carry it
                for name, genres, n in conn.execute(
                        "SELECT similar_artist_name, genres, COUNT(*) FROM similar_artists "
                        f"WHERE similar_artist_name IN ({marks}) AND genres IS NOT NULL GROUP BY 1, 2", chunk):
                    found = {normalize(g) for g in genre_list(genres)} - {""}
                    if found:
                        key = str(name).casefold()
                        rows_with[key] += n
                        votes.setdefault(key, Counter()).update({g: n for g in found})
            except Exception as exc:  # noqa: BLE001
                logger.debug("similar-artist genre lookup skipped: %s", exc)
            lowered = sorted({n.lower() for n in chunk})
            marks = ",".join("?" for _ in lowered)
            try:
                for name, genres, n in conn.execute(
                        "SELECT lower(artist_name), artist_genres, COUNT(*) FROM discovery_pool "
                        f"WHERE lower(artist_name) IN ({marks}) AND artist_genres IS NOT NULL GROUP BY 1, 2",
                        lowered):
                    found = {normalize(g) for g in genre_list(genres)} - {""}
                    if found:
                        key = str(name).casefold()
                        rows_with[key] += n
                        votes.setdefault(key, Counter()).update({g: n for g in found})
            except Exception as exc:  # noqa: BLE001
                logger.debug("discovery-pool genre lookup skipped: %s", exc)
    finally:
        conn.close()
    for key, counter in votes.items():
        if key in library:
            continue
        need = rows_with[key] / 2
        out.setdefault(key, set()).update(g for g, n in counter.items() if n > need or rows_with[key] == 1)
    return out


_COMMON: Dict[str, Any] = {}
_COMMON_TTL = 6 * 3600


def common_genres(database, limit: int = 60) -> List[str]:
    """The genres the library's artists carry most, as spelled most often:
    what a blocked-genre picker offers. Kept a few hours (a full read)."""
    import time
    hit = _COMMON.get("v")
    if hit and time.monotonic() - hit[0] < _COMMON_TTL:
        return hit[1][:limit]
    from collections import Counter
    counts: Counter = Counter()
    spelled: Dict[str, Counter] = {}
    conn = database._get_connection()
    try:
        for (genres,) in conn.execute(
                "SELECT genres FROM lib2_artists WHERE genres IS NOT NULL AND genres NOT IN ('', '[]')"):
            for g in genre_list(genres):
                key = normalize(g)
                if key:
                    counts[key] += 1
                    spelled.setdefault(key, Counter())[g.strip()] += 1
    except Exception as exc:  # noqa: BLE001 - no library yet: nothing to offer
        logger.debug("common genres unreadable: %s", exc)
    finally:
        conn.close()
    found = [spelled[k].most_common(1)[0][0] for k, _ in counts.most_common(200)]
    if found:
        _COMMON["v"] = (time.monotonic(), found)
    return found[:limit]
