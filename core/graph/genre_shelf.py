"""every artist this server has ever heard of, by genre.

the services' answers are kept in tables made to look one artist up, not to
ask for everybody who plays jazz: that reads all of them. so it's read once in
the background, sorted into a small file for each genre, and done again after
some days. what's in there is only what the services say about artists.
whose library somebody is in, or who watches them, is asked when it's shown.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
import threading
import time
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from core.graph.genres import OTHER, genre_of, parent_of
from core.graph.who import SOURCES, shown, tags_of
from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("graph.genre_shelf")

VERSION = 1
FRESH_S = 3 * 86400
TRY_AGAIN_S = 30
LEAST = 5               # a genre with fewer artists isn't on the list
UNKNOWN = 20            # one we have no name for needs more: "Self Development" isn't music
_INDEX = "genre-shelf.json"


class _Clock:
    now = staticmethod(time.time)
    tick = staticmethod(time.monotonic)


clock = _Clock()


class _Work:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.busy = False
        self.part = 0.0
        self.failed = -1e9
        self.error = ""


_works: Dict[str, _Work] = {}


def _work() -> _Work:
    return _works.setdefault(str(folder()), _Work())


def folder() -> Path:
    from core.graph.kept_map import folder as discovery
    return discovery()


def _index() -> Optional[Dict[str, Any]]:
    try:
        found = json.loads((folder() / _INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and found.get("v") == VERSION else None


# ── putting it together ─────────────────────────────────────────────────────

def _rows(conn: Any) -> Iterator[Tuple[Any, ...]]:
    """(name, genres, picture, ids) of everybody with a genre. in pieces, so
    a slow disk isn't held by one long read"""
    kinds = {s: i for i, s in enumerate(SOURCES)}
    for table, sql in (
            ("metadata_cache_entities",
             "SELECT id, name, genres, image_url, source, entity_id, NULL, NULL FROM metadata_cache_entities "
             "WHERE id > ? AND entity_type = 'artist' AND genres IS NOT NULL AND genres NOT IN ('', '[]') "
             "ORDER BY id LIMIT 4000"),
            ("similar_artists",
             "SELECT id, similar_artist_name, genres, image_url, similar_artist_spotify_id, similar_artist_deezer_id, "
             "similar_artist_itunes_id, similar_artist_musicbrainz_id FROM similar_artists "
             "WHERE id > ? AND profile_id = 1 AND genres IS NOT NULL AND genres NOT IN ('', '[]') "
             "ORDER BY id LIMIT 4000")):
        last: Any = -1
        while True:
            try:
                rows = conn.execute(sql, (last,)).fetchall()
            except Exception as exc:  # noqa: BLE001 - an old database without that table
                logger.debug("%s unreadable: %s", table, exc)
                break
            for row in rows:
                if table == "similar_artists":
                    ids: List[Any] = [*row[4:8], None]
                else:
                    ids = [None] * len(SOURCES)
                    if row[4] in kinds:
                        ids[kinds[row[4]]] = row[5]
                yield row[1], row[2], row[3], ids
            if len(rows) < 4000:
                break
            last = rows[-1][0]
            time.sleep(.01)


_MARKS = re.compile(r"[\u0300-\u036f]")


def _loose(key: str) -> str:
    plain = _MARKS.sub("", unicodedata.normalize("NFKD", key))
    return re.sub(r"[\W_]+", "", plain) or key


def build(conn: Any, chart: Any = None, tell: Any = lambda part: None) -> Dict[str, Any]:
    """read everybody, write a file for each genre, then the list of them"""
    started = time.monotonic()
    people: Dict[str, List[Any]] = {}
    for turn, (name, genres, picture, ids) in enumerate(_rows(conn)):
        key = artist_name_key(str(name or ""))
        if not key:
            continue
        # "JAY-Z", "Jay Z" and "Jaÿ-Z" are one here
        loose = _loose(key)
        one = people.get(loose)
        if one is None:
            people[loose] = [str(name), genres, picture, ids, 1, Counter((str(name),))]
        else:
            one[4] += 1
            one[5][str(name)] += 1
            one[2] = shown(one[2]) or picture
            one[3] = [a or b for a, b in zip(one[3], ids, strict=True)]
        if turn % 4000 == 0:
            tell(min(.8, turn / 250_000))
    shelf: Dict[str, List[Tuple[Tuple[int, int, str], Dict[str, Any]]]] = {}
    for _first, genres, picture, ids, times, spelled in people.values():
        name = spelled.most_common(1)[0][0]
        key = artist_name_key(name)
        tags = tags_of(genres)
        at = chart.find(name, ids[SOURCES.index("musicbrainz")]) if chart is not None else None
        known = -1 if at is None else int(at)
        row = {"name": name, "key": key, "tags": tags[:6], "pic": shown(picture), "known": known,
               "ids": {s: str(i) for s, i in zip(SOURCES, ids, strict=True) if i}}
        order = (known if known >= 0 else 10 ** 9, -times, key)
        for genre in {g for g in map(genre_of, tags) if g}:
            shelf.setdefault(genre, []).append((order, row))
    tell(.85)
    stamp = f"genres-{int(clock.now())}"
    home = folder() / stamp
    home.mkdir(parents=True, exist_ok=True)
    listed = []
    for genre, rows in sorted(shelf.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(rows) < (LEAST if parent_of(genre) != OTHER else UNKNOWN):
            continue
        rows.sort(key=lambda r: r[0])
        file = f"{len(listed)}-{re.sub(r'[^a-z0-9]+', '-', genre.casefold()).strip('-') or 'x'}.json.gz"
        (home / file).write_bytes(gzip.compress(
            json.dumps([r[1] for r in rows], separators=(",", ":")).encode(), 5, mtime=0))
        listed.append({"name": genre, "count": len(rows), "file": file})
    index = {"v": VERSION, "built": int(clock.now()), "folder": stamp, "genres": listed}
    half = folder() / (_INDEX + ".part")
    half.write_text(json.dumps(index), encoding="utf-8")
    half.replace(folder() / _INDEX)
    for old in folder().glob("genres-*"):
        if old.is_dir() and old.name != stamp:
            shutil.rmtree(old, ignore_errors=True)
    logger.info("genre shelf: %s artists in %s genres in %.1f s", len(people), len(listed), time.monotonic() - started)
    return index


def _start(database: Any) -> None:
    work = _work()
    with work.lock:
        if work.busy:
            return
        work.busy, work.part = True, 0.0

    def tell(part: float) -> None:
        work.part = round(part, 2)

    def run() -> None:
        from core.discovery import taste_map
        try:
            with closing(database._get_connection()) as conn:
                build(conn, taste_map.current(), tell)
            work.error = ""
        except Exception as exc:  # noqa: BLE001 - said to whoever is waiting
            logger.error("the genre shelf couldn't be made: %s", exc, exc_info=True)
            work.failed, work.error = clock.tick(), str(exc) or exc.__class__.__name__
        finally:
            work.busy = False

    threading.Thread(target=run, name="genre-shelf", daemon=True).start()


# ── asking ──────────────────────────────────────────────────────────────────

def ask(database: Any) -> Tuple[str, Any]:
    """('ready', the list), ('building', how far) or ('failed', why)"""
    index, work = _index(), _work()
    if index is not None:
        if clock.now() - index["built"] > FRESH_S and clock.tick() - work.failed > TRY_AGAIN_S:
            _start(database)
        return "ready", index
    if not work.busy and clock.tick() - work.failed < TRY_AGAIN_S:
        return "failed", work.error
    _start(database)
    return "building", work.part


def people_of(index: Dict[str, Any], genre: str) -> Optional[List[Dict[str, Any]]]:
    """everybody of one genre, best known first. None: no such genre"""
    entry = next((g for g in index["genres"] if g["name"] == genre), None)
    if entry is None:
        return None
    return json.loads(gzip.decompress((folder() / index["folder"] / entry["file"]).read_bytes()))


__all__ = ["ask", "build", "people_of"]
