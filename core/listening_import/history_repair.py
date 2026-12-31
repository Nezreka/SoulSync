"""one-time repair of the listening history: one clock, no echoes.

the history's rule is that a stored time is utc ("YYYY-MM-DD HH:MM:SS").
two writers broke it: plex plays and web-player plays were stored in the
server's LOCAL time, iso with a T. so the scrobble soulsync sent to last.fm
or listenbrainz came back on the next import as a second play: a different
format and 7 hours off (pacific), never matched. boulder's history had
9,499 of 9,787 plex plays doubled this way, and his kids' plays came back
into his own pile through his last.fm.

this runs once, in the app (local time is the app's local time, the same
clock the rows were written with):

1. back up the two listening tables to a small side file
2. move plex / web-player local times to utc; reformat any other T row
3. merge each last.fm / listenbrainz copy into the play it echoes (same
   song, within the import matcher's tolerance): the copy's import links
   move to the real play so it can never be imported again, then it goes

nothing is merged across a song or outside the tolerance, and every step
is logged with its counts.

a second one-time step (one_play_once) looks inside each pile for plays that
two services, or one of them, told twice: see find_doubles.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from bisect import bisect_left
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from core.listening_import.dedup import (
    CANONICAL,
    CROSS_SOURCE_TOLERANCE_SECONDS,
    ONE_PLAY_SECONDS,
    SCROBBLE_SOURCES,
    _names,
    _text,
    canonical_played_at,
    ensure_import_events_table,
)
from utils.logging_config import get_logger

logger = get_logger("listening_import.history_repair")

DONE_KEY = "listening_history_one_clock_repair_v1"
# writers that stored the app's local time with no zone
LOCAL_TIME_SOURCES = ("plex", "soulsync_web")
ECHO_SOURCES = ("lastfm", "listenbrainz")

ONE_PLAY_KEY = "listening_history_one_play_repair_v1"
# a play sent with the wrong clock is off by whole hours, to the second
CLOCK_SLACK_SECONDS = 3
# more plays of one song than this in between: it was on repeat, and the next
# one some hours later proves nothing
ON_REPEAT = 10


def _epoch(canonical: str) -> int:
    return int(datetime.strptime(canonical, CANONICAL).replace(tzinfo=timezone.utc).timestamp())


def backup_listening_tables(db_path: str) -> Optional[str]:
    """copy listening_history + listening_import_events to a side file next to
    the database. small (the listening tables, not the whole library)"""
    folder = os.path.dirname(os.path.abspath(db_path))
    stamp = os.path.join(folder, f"listening_backup_{time.strftime('%Y%m%d_%H%M%S')}")
    # two repairs run right after each other, often within one second. the second
    # wrote into the first one's file, failed, and took that backup away with it
    target, n = f"{stamp}.db", 2
    while os.path.exists(target):
        target, n = f"{stamp}_{n}.db", n + 1
    src = sqlite3.connect(db_path, timeout=30)
    done = False
    try:
        src.execute("ATTACH DATABASE ? AS bak", (target,))
        for table in ("listening_history", "listening_import_events"):
            exists = src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if exists:
                src.execute(f"CREATE TABLE bak.{table} AS SELECT * FROM main.{table}")
        src.commit()
        src.execute("DETACH DATABASE bak")
        done = True
    finally:
        src.close()
        if not done:
            # ATTACH created the file before the copy failed ("database is
            # locked"); every retry left another empty backup behind
            _discard(target)
    return target


def _discard(path: Optional[str]) -> None:
    if path:
        with contextlib.suppress(OSError):
            os.remove(path)


def normalize_times(conn) -> Dict[str, int]:
    """every row onto the one clock. returns {converted, dropped}"""
    rows = conn.execute(
        "SELECT id, played_at, server_source FROM listening_history WHERE played_at LIKE '%T%'").fetchall()
    converted = dropped = 0
    for row_id, played_at, source in rows:
        new = canonical_played_at(played_at, naive_is_local=(source in LOCAL_TIME_SOURCES))
        if not new or new == played_at:
            continue
        cur = conn.execute("UPDATE OR IGNORE listening_history SET played_at = ? WHERE id = ?", (new, row_id))
        if cur.rowcount:
            converted += 1
            # a same-source link recorded this play under its old clock
            conn.execute(
                "UPDATE OR IGNORE listening_import_events SET listened_at = ? "
                "WHERE history_id = ? AND source = ?", (_epoch(new), row_id, source))
        else:
            # the same play already exists at the right time: this was a copy.
            # its import links go to that play, then the copy goes
            twin = conn.execute(
                "SELECT h.id FROM listening_history h JOIN listening_history o ON o.id = ? "
                "WHERE h.played_at = ? AND h.track_id IS o.track_id AND h.server_source = o.server_source "
                "AND h.profile_id = o.profile_id AND h.id != o.id", (row_id, new)).fetchone()
            if twin is None:
                continue
            conn.execute("UPDATE OR IGNORE listening_import_events SET history_id = ? WHERE history_id = ?",
                         (twin[0], row_id))
            conn.execute("DELETE FROM listening_import_events WHERE history_id = ?", (row_id,))
            conn.execute("DELETE FROM listening_history WHERE id = ?", (row_id,))
            dropped += 1
    return {"converted": converted, "dropped": dropped}


def merge_echoes(conn) -> int:
    """fold each last.fm / listenbrainz copy into the play it echoes. the
    copy can sit in another pile than the play (a kid's play echoed through
    the admin's last.fm), so piles aren't a boundary here; song + time are"""
    plays: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}
    for row_id, title, artist, played_at in conn.execute(
            "SELECT id, title, artist, played_at FROM listening_history "
            f"WHERE server_source NOT IN ({','.join('?' * len(ECHO_SOURCES))})", ECHO_SOURCES).fetchall():
        try:
            plays.setdefault((_text(title), _text(artist)), []).append((_epoch(played_at), row_id))
        except ValueError:
            continue
    if not plays:
        return 0
    merged = 0
    claimed = set()  # (play id, echo source): a play absorbs one copy per source
    for echo_id, title, artist, played_at, source in conn.execute(
            "SELECT id, title, artist, played_at, server_source FROM listening_history "
            f"WHERE server_source IN ({','.join('?' * len(ECHO_SOURCES))}) ORDER BY id", ECHO_SOURCES).fetchall():
        name = (_text(title), _text(artist))
        if not name[1] or name not in plays:
            continue  # no artist: not enough to call two plays one
        try:
            ts = _epoch(played_at)
        except ValueError:
            continue
        best = None
        for play_ts, play_id in plays[name]:
            delta = abs(play_ts - ts)
            if delta <= CROSS_SOURCE_TOLERANCE_SECONDS and (play_id, source) not in claimed:
                if best is None or delta < best[0]:
                    best = (delta, play_id)
        if best is None:
            continue
        play_id = best[1]
        claimed.add((play_id, source))
        # the copy's import links now point at the real play, so the next
        # import knows it and never brings the copy back
        conn.execute("UPDATE listening_import_events SET history_id = ? WHERE history_id = ?", (play_id, echo_id))
        conn.execute(f"UPDATE listening_history SET scrobbled_{source} = 1 WHERE id = ?", (play_id,))
        conn.execute("DELETE FROM listening_history WHERE id = ?", (echo_id,))
        merged += 1
    return merged


def _local_epoch(canonical: str) -> int:
    """the time soulsync sent for a stored play until october 2026: utc, read
    as if it were the server's local time"""
    return int(datetime.strptime(canonical, CANONICAL).timestamp())


def find_doubles(rows) -> Dict[int, int]:
    """{copy: the play it is a copy of} for one pile's (id, title, artist,
    played_at, source, account) rows. two kinds:

    - a last.fm / listenbrainz play exactly the server's utc offset later than
      the same song. soulsync passed imported plays on with the wrong clock,
      they came back 7 or 8 hours later (pacific) as plays of their own
    - the same song within ONE_PLAY_SECONDS, by the rule new plays go by
    """
    songs: Dict[str, list] = {}
    for row_id, title, artist, played_at, source, account in rows:
        try:
            at, sent = _epoch(played_at), _local_epoch(played_at)
        except (TypeError, ValueError, OSError, OverflowError):
            continue
        names = _names(artist)
        if names:  # no artist: not enough to call two plays one
            songs.setdefault(_text(title), []).append((at, row_id, sent, names, source, str(account or "")))
    into: Dict[int, int] = {}
    for plays in songs.values():
        plays.sort()
        times = [play[0] for play in plays]
        for n, (at, row_id, sent, names, source, _) in enumerate(plays):
            if sent == at:
                continue  # a server on utc never had the wrong clock
            for k in range(bisect_left(times, sent - CLOCK_SLACK_SECONDS), len(plays)):
                other = plays[k]
                if other[0] > sent + CLOCK_SLACK_SECONDS:
                    break
                if k == n or other[1] in into or other[4] not in SCROBBLE_SOURCES or not names & other[3]:
                    continue
                if other[4] == source and k - n > ON_REPEAT and sum(
                        between[1] not in into for between in plays[n + 1:k]) >= ON_REPEAT:
                    continue
                into[other[1]] = row_id
        kept: list = []
        for play in plays:
            if play[1] in into:
                continue
            twin = next((other for other in reversed(kept[-5:])
                         if play[0] - other[0] <= ONE_PLAY_SECONDS and _one_play(play, other)), None)
            if twin is None:
                kept.append(play)
            elif twin[4] in SCROBBLE_SOURCES and play[4] not in SCROBBLE_SOURCES:
                # the server's own word stays, it knows the file and the person
                into[twin[1]] = play[1]
                kept[kept.index(twin)] = play
            else:
                into[play[1]] = twin[1]
    # a copy of a copy, or of a play that went into another
    for copy in into:
        top = into[copy]
        while top in into:
            top = into[top]
        into[copy] = top
    return into


def _one_play(a, b) -> bool:
    if not a[3] & b[3]:
        return False
    if a[4] == b[4] and a[4] not in SCROBBLE_SOURCES:
        return False  # a server or an export says exactly what it played
    return not (a[5] and b[5] and a[5] != b[5])  # two people, the same song at once


# what a copy may know that the play it goes into doesn't
_FILL = ("album", "duration_ms", "db_track_id", "server_account_id", "lib2_track_id", "context")
_FLAGS = ("scrobbled_lastfm", "scrobbled_listenbrainz", "scrobble_eligible")


def merge_doubles(conn) -> int:
    """fold every double into its play. what the copy knew and its import links
    move along: a service still holds the copy, and the next import has to
    know it"""
    ensure_import_events_table(conn)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(listening_history)").fetchall()}
    account = "server_account_id" if "server_account_id" in columns else "NULL"
    into: Dict[int, int] = {}
    for (owner,) in conn.execute("SELECT DISTINCT profile_id FROM listening_history").fetchall():
        into.update(find_doubles(conn.execute(
            f"SELECT id, title, artist, played_at, server_source, {account} FROM listening_history "
            "WHERE profile_id = ?", (owner,)).fetchall()))
    if not into:
        return 0
    conn.execute("CREATE TEMP TABLE doubles (copy INTEGER PRIMARY KEY, play INTEGER NOT NULL)")
    try:
        conn.executemany("INSERT INTO doubles VALUES (?, ?)", into.items())
        conn.execute("CREATE INDEX temp.doubles_play ON doubles(play)")
        fill = [f"{c} = COALESCE(NULLIF({c}, {empty}), (SELECT c.{c} FROM doubles d JOIN listening_history c "
                f"ON c.id = d.copy WHERE d.play = listening_history.id AND NULLIF(c.{c}, {empty}) IS NOT NULL LIMIT 1), {c})"
                for c in _FILL if c in columns for empty in ["0" if c == "duration_ms" else "''"]]
        fill += [f"{c} = MAX(COALESCE({c}, 0), (SELECT MAX(COALESCE(c.{c}, 0)) FROM doubles d JOIN listening_history c "
                 f"ON c.id = d.copy WHERE d.play = listening_history.id))" for c in _FLAGS if c in columns]
        if fill:
            conn.execute(f"UPDATE listening_history SET {', '.join(fill)} WHERE id IN (SELECT play FROM doubles)")
        for source in SCROBBLE_SOURCES:
            if f"scrobbled_{source}" in columns:
                conn.execute(f"UPDATE listening_history SET scrobbled_{source} = 1 WHERE id IN (SELECT d.play "
                             "FROM doubles d JOIN listening_history c ON c.id = d.copy WHERE c.server_source = ?)",
                             (source,))
        # a copy from before the links existed gets one now
        conn.executemany(
            "INSERT OR IGNORE INTO listening_import_events (source, title, artist, listened_at, history_id, profile_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(source, _text(title), _text(artist), _epoch(played_at), into[row_id], owner)
             for row_id, title, artist, played_at, source, owner in conn.execute(
                "SELECT c.id, c.title, c.artist, c.played_at, c.server_source, c.profile_id "
                "FROM doubles d JOIN listening_history c ON c.id = d.copy "
                f"WHERE c.server_source IN ({','.join('?' * len(SCROBBLE_SOURCES))})", SCROBBLE_SOURCES).fetchall()])
        conn.execute("UPDATE listening_import_events SET history_id = (SELECT play FROM doubles WHERE copy = history_id) "
                     "WHERE history_id IN (SELECT copy FROM doubles)")
        conn.execute("DELETE FROM listening_history WHERE id IN (SELECT copy FROM doubles)")
    finally:
        conn.execute("DROP TABLE IF EXISTS temp.doubles")
    return len(into)


def repair_once(database, db_path: Optional[str] = None) -> Optional[Dict[str, int]]:
    """the clocks and the echoes, once per install. returns the counts, or
    None when it already ran. a failure rolls back and is retried next time"""

    def work(conn):
        ensure_import_events_table(conn)
        return {**normalize_times(conn), "merged": merge_echoes(conn)}

    return _once(database, DONE_KEY, work, db_path)


def one_play_once(database, db_path: Optional[str] = None) -> Optional[Dict[str, int]]:
    """the plays that were told twice, once per install, like repair_once"""
    return _once(database, ONE_PLAY_KEY, lambda conn: {"doubles": merge_doubles(conn)}, db_path)


def _once(database, key: str, work, db_path: Optional[str] = None) -> Optional[Dict[str, int]]:
    if database.get_metadata(key):
        return None
    path = db_path or getattr(database, "database_path", None)
    backup = None
    if path:
        backup = backup_listening_tables(str(path))
        logger.info("Listening history repair: backed up the listening tables to %s", backup)
    conn = database._get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        counts = work(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        # rolled back, so this attempt's copy restores nothing; kept, one more
        # would pile up with every retry
        _discard(backup)
        raise
    finally:
        conn.close()
    database.set_metadata(key, "1")
    logger.info("Listening history repair: %s (backup: %s)", counts, backup)
    return counts
