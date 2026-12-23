"""One small row per song you have, with what a rule can ask about it.

A smart playlist asks things like "90s rock, lossless, 120 to 128 bpm". On the
catalogue that is a walk over the songs, their albums and the file rows, and
the file rows are wide (tags, pipeline results): 80 seconds cold on a 310k
library. ``lib2_song_facts`` keeps the few columns rules use, about 50 bytes a
song, so any rule is a scan of some 15 MB.

- It is made the first time something needs it, never before: an install
  without smart playlists pays nothing, not even the triggers.
- The first fill runs in the background, a batch per transaction, and waits
  for the governor like any heavy job. A small library fills on the spot.
- SQL-only triggers mark a song dirty when its file, album, genre or analysis
  changes. ``ready`` catches the dirty ones up before a rule is asked, so an
  answer is current.

Songs of every library are in it. Whose they are, and what a profile may see,
stays the caller's question (``owned_sql``, core.profile_visibility).
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("library2.song_facts")

TABLE = "lib2_song_facts"
GENRES = "lib2_song_fact_genres"
_DIRTY = "lib2_song_facts_dirty"
_STATE = "lib2_song_facts_state"
JOB = "song_facts"
SHAPE = 1                     # another layout: dropped and filled again
_BATCH = 1500
SMALL = 15000                 # songs that fill while you wait (a second or two)
CATCH_UP = 3000               # dirty songs caught up while you wait

#: the test suite may turn this off: a thread outliving its test's database
#: would write into the next one
BACKGROUND = True

_LOSSLESS = {"flac", "alac", "wav", "wave", "aiff", "aif", "ape", "wv", "wavpack", "dsf", "dff", "dsd", "tta"}
_NO_GENRES = "({a}.genres IS NULL OR {a}.genres IN ('', '[]'))"


def _triggers() -> Tuple[str, ...]:
    mark = f"INSERT OR IGNORE INTO {_DIRTY}(track_id)"

    def changed(*cols: str) -> str:
        return " OR ".join(f"NEW.{c} IS NOT OLD.{c}" for c in cols)

    file_cols = ("track_id", "file_state", "format", "bitrate", "is_primary")
    song_cols = ("album_id", "duration", "explicit", "bpm")
    album_cols = ("primary_artist_id", "year", "genres")
    return (
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_file_insert AFTER INSERT ON lib2_track_files
            WHEN NEW.track_id IS NOT NULL
            BEGIN {mark} VALUES (NEW.track_id); END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_file_update
            AFTER UPDATE OF {', '.join(file_cols)} ON lib2_track_files WHEN {changed(*file_cols)}
            BEGIN {mark} SELECT x FROM (SELECT NEW.track_id AS x UNION SELECT OLD.track_id)
                   WHERE x IS NOT NULL; END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_file_delete AFTER DELETE ON lib2_track_files
            WHEN OLD.track_id IS NOT NULL
            BEGIN {mark} VALUES (OLD.track_id); END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_song_update
            AFTER UPDATE OF {', '.join(song_cols)} ON lib2_tracks WHEN {changed(*song_cols)}
            BEGIN {mark} VALUES (NEW.id); END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_song_delete AFTER DELETE ON lib2_tracks
            BEGIN {mark} VALUES (OLD.id); END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_album_update
            AFTER UPDATE OF {', '.join(album_cols)} ON lib2_albums WHEN {changed(*album_cols)}
            BEGIN {mark} SELECT id FROM lib2_tracks WHERE album_id = NEW.id; END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_artist_genres
            AFTER UPDATE OF genres ON lib2_artists WHEN {changed('genres')}
            BEGIN {mark} SELECT t.id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id
                   WHERE al.primary_artist_id = NEW.id AND {_NO_GENRES.format(a='al')}; END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_analysis_insert AFTER INSERT ON lib2_music_analysis
            BEGIN {mark} VALUES (NEW.track_id); END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{TABLE}_analysis_update
            AFTER UPDATE OF bpm, camelot ON lib2_music_analysis WHEN {changed('bpm', 'camelot')}
            BEGIN {mark} VALUES (NEW.track_id); END""",
    )


_making = threading.Lock()


def _made(conn) -> bool:
    try:
        row = conn.execute(f"SELECT shape FROM {_STATE} WHERE id = 1").fetchone()
    except Exception:  # noqa: BLE001 - first time
        return False
    return bool(row) and int(row[0]) == SHAPE


def _ensure(db: Any) -> None:
    """tables and triggers. only called when something wants the facts"""
    from core.analysis.sonic import ensure_tables
    ensure_tables(db)                      # the analysis trigger's table
    with db._get_connection() as conn:
        if _made(conn):
            return
    # the page asks for several things at once, and each of them wants the facts
    with _making, db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if _made(conn):
                conn.rollback()
                return
            _make(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def _make(conn) -> None:
    cur = conn.cursor()
    for name in (TABLE, GENRES, _DIRTY, _STATE):
        cur.execute(f"DROP TABLE IF EXISTS {name}")
    cur.execute(f"""CREATE TABLE {TABLE} (
        track_id INTEGER PRIMARY KEY, album_id INTEGER, artist_id INTEGER, year INTEGER,
        added INTEGER, ms INTEGER, genre_id INTEGER, format TEXT, lossless INTEGER,
        bitrate INTEGER, explicit INTEGER, bpm REAL, camelot TEXT)""")
    cur.execute(f"CREATE TABLE {GENRES} (id INTEGER PRIMARY KEY, genres TEXT NOT NULL UNIQUE)")
    cur.execute(f"CREATE TABLE {_DIRTY} (track_id INTEGER PRIMARY KEY)")
    cur.execute(f"""CREATE TABLE {_STATE} (id INTEGER PRIMARY KEY CHECK (id = 1), shape INTEGER NOT NULL,
        built INTEGER NOT NULL DEFAULT 0, last_id INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 0)""")
    cur.execute(f"INSERT INTO {_STATE}(id, shape) VALUES (1, ?)", (SHAPE,))
    for sql in _triggers():
        cur.execute(sql)


def _epoch(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return int((when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp())


@lru_cache(maxsize=4096)
def _genre_text(raw: Any) -> str:
    """an album's genres, each in its one spelling, as the text the genre table holds"""
    from core.analysis.sound_groups import _tags
    return json.dumps(sorted(set(_tags(raw))), ensure_ascii=False)


_ROW_SQL = f"""
    SELECT t.id, t.album_id, al.primary_artist_id, al.year, t.added_at, t.legacy_track_id, t.duration,
           t.explicit, t.bpm, CASE WHEN {_NO_GENRES.format(a='al')} THEN ar.genres ELSE al.genres END AS genres,
           a.bpm AS heard_bpm, a.camelot
      FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id
      LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
      LEFT JOIN lib2_music_analysis a ON a.track_id = t.id"""


def _facts(conn, songs: Sequence[Any]) -> List[list]:
    """the rows of these songs that have a live file, genres still as text.
    reads only"""
    ids = json.dumps([int(s["id"]) for s in songs])
    files: Dict[int, List[Any]] = {}
    for f in conn.execute(
            "SELECT track_id, format, bitrate, is_primary, added_at, "
            "       (path IS NOT NULL AND TRIM(path) <> '' AND COALESCE(file_state, 'active') = 'active') AS live "
            "  FROM lib2_track_files WHERE track_id IN (SELECT value FROM json_each(?))", (ids,)):
        files.setdefault(int(f["track_id"]), []).append(f)
    out = []
    for s in songs:
        mine = files.get(int(s["id"])) or []
        live = [f for f in mine if f["live"]]
        if not live:
            continue
        best = max(live, key=lambda f: (int(f["is_primary"] or 0), int(f["bitrate"] or 0)))
        fmt = str(best["format"] or "").strip().lower().lstrip(".")
        # a song brought over from the old library knows when it was added; one
        # the catalogue listed as missing was added when its file came
        added = _epoch(s["added_at"]) if s["legacy_track_id"] else None
        if added is None:
            added = min((e for e in (_epoch(f["added_at"]) for f in mine) if e), default=_epoch(s["added_at"]))
        genres = _genre_text(s["genres"])
        bpm = s["heard_bpm"] or s["bpm"]
        year = int(s["year"]) if str(s["year"] or "").isdigit() and int(s["year"]) > 0 else None
        out.append([int(s["id"]), s["album_id"], s["primary_artist_id"], year, added, s["duration"], genres,
                    fmt or None, int(fmt in _LOSSLESS), best["bitrate"], int(bool(s["explicit"])),
                    float(bpm) if bpm and 30 <= float(bpm) <= 300 else None, s["camelot"]])
    return out


def _put(conn, rows: Sequence[list], genre_ids: Dict[str, int]) -> None:
    for text in {row[6] for row in rows} - set(genre_ids):
        conn.execute(f"INSERT OR IGNORE INTO {GENRES}(genres) VALUES (?)", (text,))
        genre_ids[text] = int(conn.execute(f"SELECT id FROM {GENRES} WHERE genres = ?", (text,)).fetchone()[0])
    for row in rows:
        row[6] = genre_ids[row[6]]
    conn.executemany(f"INSERT OR REPLACE INTO {TABLE} VALUES ({','.join('?' * 13)})", rows)


def _fill(db: Any, *, gate: bool) -> bool:
    """the first fill, from where it stopped. a batch is read before it takes
    the write lock (cold, that's a second of disk): a song that changes in
    between is dirty, and read again after"""
    genre_ids: Dict[str, int] = {}
    while True:
        if gate:
            from core.background_work import MEDIUM, get_governor
            governor = get_governor()
            governor.wait_for_room(JOB, MEDIUM)
            if governor.stopped():
                return False
        with db._get_connection() as conn:
            last = int(conn.execute(f"SELECT last_id FROM {_STATE} WHERE id = 1").fetchone()[0])
            songs = conn.execute(f"{_ROW_SQL} WHERE t.id > ? ORDER BY t.id LIMIT ?", (last, _BATCH)).fetchall()
            rows = _facts(conn, songs)
            conn.execute("BEGIN IMMEDIATE")
            try:
                if songs:
                    _put(conn, rows, genre_ids)
                    conn.execute(f"UPDATE {_STATE} SET last_id = ? WHERE id = 1", (int(songs[-1]["id"]),))
                else:
                    conn.execute(f"UPDATE {_STATE} SET built = 1, version = version + 1 WHERE id = 1")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if not songs:
            return True


def _catch_up(db: Any, *, limit: Optional[int] = None) -> int:
    """read the dirty songs again, a batch per transaction. each batch is read
    and cleared under one write lock, so a change is never cleared unseen"""
    done = 0
    while limit is None or done < limit:
        with db._get_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ids = [int(r[0]) for r in conn.execute(f"SELECT track_id FROM {_DIRTY} LIMIT {_BATCH}")]
                if not ids:
                    conn.rollback()
                    return done
                marks = json.dumps(ids)
                songs = conn.execute(f"{_ROW_SQL} WHERE t.id IN (SELECT value FROM json_each(?))", (marks,)).fetchall()
                conn.execute(f"DELETE FROM {TABLE} WHERE track_id IN (SELECT value FROM json_each(?))", (marks,))
                _put(conn, _facts(conn, songs), {})
                conn.execute(f"DELETE FROM {_DIRTY} WHERE track_id IN (SELECT value FROM json_each(?))", (marks,))
                conn.execute(f"UPDATE {_STATE} SET version = version + 1 WHERE id = 1")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        done += len(ids)
    return done


_lock = threading.Lock()
_running: set = set()


def _in_background(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    with _lock:
        if not BACKGROUND or key in _running:
            return
        _running.add(key)

    def run():
        try:
            started = time.time()
            if _state(db)["built"] or _fill(db, gate=True):
                _catch_up(db)
                logger.info("song facts are ready (%.0fs)", time.time() - started)
        except Exception as exc:  # noqa: BLE001 - picked up again the next time it's asked
            logger.warning("song facts stopped, they go on next time: %s", exc)
        finally:
            with _lock:
                _running.discard(key)

    threading.Thread(target=run, name="lib2-song-facts", daemon=True).start()


def _state(db: Any) -> Dict[str, Any]:
    with db._get_connection() as conn:
        row = conn.execute(f"SELECT built, last_id, version FROM {_STATE} WHERE id = 1").fetchone()
        top = int(conn.execute("SELECT MAX(id) FROM lib2_tracks").fetchone()[0] or 0)
        dirty = int(conn.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {_DIRTY} LIMIT {CATCH_UP + 1})").fetchone()[0])
    built = bool(row[0])
    share = 1.0 if built or not top else min(0.99, int(row[1]) / top)
    return {"built": built, "progress": round(share, 3), "top": top, "dirty": dirty, "version": int(row[2])}


def version(conn) -> int:
    """goes up with every change to the facts"""
    return int(conn.execute(f"SELECT version FROM {_STATE} WHERE id = 1").fetchone()[0])


def ready(db: Any) -> Dict[str, Any]:
    """{"ready", "progress"}: current facts, or how far the first fill is"""
    _ensure(db)
    state = _state(db)
    if not state["built"]:
        if state["top"] > SMALL:
            _in_background(db)
            return {"ready": False, "progress": state["progress"]}
        with _lock:
            busy = str(getattr(db, "database_path", id(db))) in _running
        if busy:
            return {"ready": False, "progress": state["progress"]}
        _fill(db, gate=False)
        state = _state(db)
    if state["dirty"]:
        if state["dirty"] <= CATCH_UP:
            _catch_up(db, limit=CATCH_UP)
        else:
            _in_background(db)             # a scan just ran: right in a moment, close to it now
    return {"ready": True, "progress": 1.0}


__all__ = ["ready", "version", "TABLE", "GENRES"]
