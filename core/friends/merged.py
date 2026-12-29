"""a friend's music in this library's own lists (#3121).

the admin switches it on per friend. from then on what that friend shares is
kept here as a plain list, songs, albums and artists, and the player shows it
among this library's own: in the lists, in search and shuffle, in music apps,
and for a playlist's song that isn't here.

nothing of it is a row of this library. it isn't owned, wanted, scanned,
tagged or counted, and a friend that visits here never gets another friend's
music. what is here already isn't listed twice: ours is the one that plays.

who may see it is who may visit that friend (core/friends/place.py). what they
may hear there is decided again by the friend's own server, with every song.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.friends import shelf as SHELF
from core.friends import store as S
from core.friends.shelf import title_key
from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("friends.merged")

PATH = "/api/player/shared/songs"       # core/friends/sharing.ROUTES
PAGE = 500
CHECK_EVERY = 6 * 3600.0
WHOLE_EVERY = 2 * 86400.0               # what they took away is only seen then
RETRY = 1800.0
MAX_SONGS = 1_000_000

OLD, NO_MUSIC, AWAY = "old", "no_music", "away"      # why there's nothing, for the admin


def ensure_tables(cursor) -> None:
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_merges ("
                   "friend_id INTEGER PRIMARY KEY, checked_at REAL NOT NULL DEFAULT 0, whole_at REAL NOT NULL DEFAULT 0, "
                   "last_id INTEGER NOT NULL DEFAULT 0, ours_at TEXT, note TEXT)")
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_songs ("
                   "friend_id INTEGER NOT NULL, song_id INTEGER NOT NULL, album_id INTEGER NOT NULL, artist_id INTEGER, "
                   "title TEXT NOT NULL, artist TEXT NOT NULL, album_artist TEXT NOT NULL, album TEXT NOT NULL, "
                   "year INTEGER, disc INTEGER, number INTEGER, duration_ms INTEGER, format TEXT, "
                   "explicit INTEGER NOT NULL DEFAULT 0, "
                   "title_key TEXT NOT NULL, artist_key TEXT NOT NULL, sort TEXT NOT NULL DEFAULT '', "
                   "here INTEGER NOT NULL DEFAULT 0, seen REAL NOT NULL, PRIMARY KEY (friend_id, song_id))")
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_albums ("
                   "friend_id INTEGER NOT NULL, album_id INTEGER NOT NULL, artist_id INTEGER, title TEXT NOT NULL, "
                   "artist TEXT NOT NULL, year INTEGER, songs INTEGER NOT NULL, new INTEGER NOT NULL, "
                   "clean INTEGER NOT NULL, artist_key TEXT NOT NULL, title_key TEXT NOT NULL, "
                   "sort TEXT NOT NULL DEFAULT '', PRIMARY KEY (friend_id, album_id))")
    cursor.execute("CREATE TABLE IF NOT EXISTS friend_artists ("
                   "friend_id INTEGER NOT NULL, artist_id INTEGER NOT NULL, name TEXT NOT NULL, albums INTEGER NOT NULL, "
                   "clean INTEGER NOT NULL, name_key TEXT NOT NULL, here INTEGER NOT NULL DEFAULT 0, "
                   "sort TEXT NOT NULL DEFAULT '', PRIMARY KEY (friend_id, artist_id))")
    for name, on in (("songs_title", "friend_songs (title_key, artist_key)"),
                     ("songs_album", "friend_songs (friend_id, album_id)"),
                     ("songs_sort", "friend_songs (here, sort COLLATE NOCASE, song_id)"),
                     ("albums_key", "friend_albums (artist_key, title_key)"),
                     ("albums_sort", "friend_albums (sort COLLATE NOCASE, album_id)"),
                     ("artists_key", "friend_artists (name_key)"),
                     ("artists_sort", "friend_artists (here, sort COLLATE NOCASE, artist_id)")):
        cursor.execute(f"CREATE INDEX IF NOT EXISTS idx_friend_{name} ON {on}")


# ── what a friend gets of ours ───────────────────────────────────────────

_THEIRS = ("SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), ar.name, ar.id, al.title, al.id, al.year, "
           "t.disc_number, t.track_number, t.duration, COALESCE(t.explicit, 0), (SELECT LOWER(f.format) FROM lib2_track_files f "
           "WHERE f.track_id = t.id ORDER BY f.is_primary DESC, f.id LIMIT 1) FROM lib2_tracks t "
           "JOIN lib2_albums al ON al.id = t.album_id LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
           "WHERE t.id IN (SELECT value FROM json_each(?)) ORDER BY t.id")
_KEYS = ("id", "title", "artist", "album_artist", "artist_id", "album", "album_id", "year", "disc", "number",
         "duration_ms", "explicit", "format")


def page(conn, after: int, limit: int = PAGE) -> Dict[str, Any]:
    """the shared library's songs by id, for the friend asking: {rows, next}.
    read inside the friend's own request, which decides what it may hear"""
    from core.profile_visibility import visible_ids
    ids = [int(r[0]) for r in conn.execute("SELECT DISTINCT track_id FROM lib2_track_files WHERE track_id > ? "
                                           "ORDER BY track_id LIMIT ?", (int(after), int(limit))).fetchall()]
    ok = visible_ids("track", ids, music_conn=conn, require_owned=True) if ids else set()
    rows = [dict(zip(_KEYS, r, strict=True)) for r in conn.execute(_THEIRS, (json.dumps([i for i in ids if i in ok]),))]
    return {"rows": [{k: v for k, v in r.items() if v not in (None, "")} for r in rows],
            "next": ids[-1] if len(ids) == limit else None}


# ── which friends ────────────────────────────────────────────────────────

def _merges(db) -> Dict[int, Dict[str, Any]]:
    with db._get_connection() as conn:
        rows = conn.execute("SELECT friend_id, checked_at, whole_at, last_id, ours_at, note FROM friend_merges").fetchall()
    return {int(r[0]): {"checked_at": r[1], "whole_at": r[2], "last_id": r[3], "ours_at": r[4], "note": r[5]} for r in rows}


def settings(db, friend_id: int) -> Dict[str, Any]:
    row = _merges(db).get(int(friend_id))
    if row is None:
        return {"on": False, "songs": 0, "checked_at": None, "note": None}
    with db._get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM friend_songs WHERE friend_id = ?", (int(friend_id),)).fetchone()[0]
    return {"on": True, "songs": n, "checked_at": row["checked_at"] or None, "note": row["note"]}


def set_on(db, friend_id: int, on: bool) -> None:
    if on:
        with db._get_connection() as conn:
            conn.execute("INSERT OR IGNORE INTO friend_merges (friend_id) VALUES (?)", (int(friend_id),))
            conn.commit()
        start_keeper()
        _wake.set()
    else:
        forget(db, friend_id)


def forget(db, friend_id: int) -> None:
    with db._get_connection() as conn:
        for table in ("friend_merges", "friend_songs", "friend_albums", "friend_artists"):
            conn.execute(f"DELETE FROM {table} WHERE friend_id = ?", (int(friend_id),))  # noqa: S608 - our names
        conn.commit()


def friends_for(db, profile_id: Any) -> List[Dict[str, Any]]:
    """the friends whose music is in this profile's lists. nobody's for a
    guest, a share link's visitor or another friend's server"""
    from core.friends.links import view
    from core.friends.place import visible_to
    on = _merges(db)
    if not on:
        return []
    now = time.time()
    return [{"id": r["id"], "name": r["name"], "online": view(r, now=now)["online"]}
            for r in visible_to(db, profile_id) if r["id"] in on]


# ── keeping the list ─────────────────────────────────────────────────────

def _int(value: Any, most: int = 2 ** 53) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= most else None


def _text(value: Any, most: int = 300) -> str:
    return " ".join(value.split())[:most] if isinstance(value, str) else ""


def _keep(db, friend_id: int, rows: Iterable[Any], now: float) -> int:
    """a page of theirs. what came is only ever text and numbers here"""
    values = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        ident, album_id, title = _int(r.get("id")), _int(r.get("album_id")), _text(r.get("title"))
        if ident is None or album_id is None or not title:
            continue
        by = _text(r.get("album_artist")) or _text(r.get("artist")) or "Unknown Artist"
        artist = _text(r.get("artist")) or by
        values.append((friend_id, ident, album_id, _int(r.get("artist_id")), title, artist, by, _text(r.get("album")),
                       _int(r.get("year"), 9999), _int(r.get("disc"), 999), _int(r.get("number"), 9999),
                       _int(r.get("duration_ms"), 10 ** 9), _text(r.get("format"), 8).lower() or None, 1 if r.get("explicit") else 0, title_key(title),
                       artist_name_key(artist), now))
    if values:
        with db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO friend_songs (friend_id, song_id, album_id, artist_id, title, artist, album_artist, album, "
                "year, disc, number, duration_ms, format, explicit, title_key, artist_key, seen) "
                f"VALUES ({','.join('?' * 17)}) ON CONFLICT(friend_id, song_id) DO UPDATE SET album_id = excluded.album_id, "
                "artist_id = excluded.artist_id, title = excluded.title, artist = excluded.artist, "
                "album_artist = excluded.album_artist, album = excluded.album, year = excluded.year, disc = excluded.disc, "
                "number = excluded.number, duration_ms = excluded.duration_ms, format = excluded.format, "
                "explicit = excluded.explicit, "
                "title_key = excluded.title_key, artist_key = excluded.artist_key, seen = excluded.seen, "
                # a new title has a new place in the list
                "sort = CASE WHEN title = excluded.title THEN sort ELSE '' END", values)
            conn.commit()
    return len(values)


def _ours_now(conn) -> str:
    """changes when a song's file arrives or goes"""
    return ":".join(str(x or 0) for x in conn.execute(
        "SELECT MAX(id), COUNT(*) FROM lib2_track_files WHERE file_state = 'active'").fetchone())


def _ours_marked(db, friend_id: int, *, pause=time.sleep) -> None:
    """which of theirs are here too, a few artists at a time"""
    from core.library2.same_songs import owned_among
    with db._get_connection() as conn:
        artists = [r[0] for r in conn.execute("SELECT DISTINCT artist_key FROM friend_songs WHERE friend_id = ?",
                                              (friend_id,))]
    for i in range(0, len(artists), 50):
        with db._get_connection() as conn:
            rows = conn.execute(
                "SELECT song_id, title, artist, album_artist, album, duration_ms, here FROM friend_songs "
                "WHERE friend_id = ? AND artist_key IN (SELECT value FROM json_each(?))",
                (friend_id, json.dumps(artists[i:i + 50]))).fetchall()
            here = owned_among(conn, [{"title": r[1], "artist": r[2], "album_artist": r[3], "album": r[4],
                                       "duration_ms": r[5]} for r in rows])
            moved = [(int(n in here), friend_id, r[0]) for n, r in enumerate(rows) if bool(r[6]) != (n in here)]
            if moved:
                conn.executemany("UPDATE friend_songs SET here = ? WHERE friend_id = ? AND song_id = ?", moved)
                conn.commit()
        pause(0.02)


def _shelve(db, friend_id: int) -> None:
    """their albums and artists, out of their songs, and where each goes in a list"""
    from database.music_database import _library_stripped_sql
    with db._get_connection() as conn:
        conn.execute(f"UPDATE friend_songs SET sort = {_library_stripped_sql('title')} "  # noqa: S608 - our sql
                     "WHERE friend_id = ? AND sort = ''", (friend_id,))
        conn.commit()
        conn.execute("DELETE FROM friend_albums WHERE friend_id = ?", (friend_id,))
        conn.execute(
            "INSERT INTO friend_albums (friend_id, album_id, artist_id, title, artist, year, songs, new, clean, artist_key, "
            "title_key) SELECT friend_id, album_id, MAX(artist_id), MAX(album), MAX(album_artist), MAX(year), COUNT(*), "
            "SUM(1 - here), SUM((1 - here) * (1 - explicit)), '', '' FROM friend_songs WHERE friend_id = ? "
            "GROUP BY album_id", (friend_id,))
        rows = conn.execute("SELECT album_id, title, artist FROM friend_albums WHERE friend_id = ?", (friend_id,)).fetchall()
        conn.executemany("UPDATE friend_albums SET title_key = ?, artist_key = ? WHERE friend_id = ? AND album_id = ?",
                         [(title_key(r[1]), artist_name_key(r[2]), friend_id, r[0]) for r in rows])
        conn.execute(f"UPDATE friend_albums SET sort = {_library_stripped_sql('title')} WHERE friend_id = ?",  # noqa: S608
                     (friend_id,))
        conn.execute("DELETE FROM friend_artists WHERE friend_id = ?", (friend_id,))
        conn.execute(
            "INSERT INTO friend_artists (friend_id, artist_id, name, albums, clean, name_key) "
            "SELECT friend_id, artist_id, MAX(artist), COUNT(*), SUM(clean > 0), MAX(artist_key) FROM friend_albums "
            "WHERE friend_id = ? AND artist_id IS NOT NULL AND new > 0 GROUP BY artist_id", (friend_id,))
        conn.execute(f"UPDATE friend_artists SET sort = {_library_stripped_sql('name')}, here = EXISTS ("  # noqa: S608
                     "SELECT 1 FROM lib2_artists ar JOIN lib2_albums al ON al.primary_artist_id = ar.id "
                     "JOIN lib2_tracks t ON t.album_id = al.id JOIN lib2_track_files f ON f.track_id = t.id "
                     "AND f.file_state = 'active' WHERE ar.name_key = friend_artists.name_key) WHERE friend_id = ?",
                     (friend_id,))
        conn.commit()


def sync(db, friend: Mapping[str, Any], *, now: Optional[float] = None, whole: bool = False, pause=time.sleep) -> int:
    """bring a friend's songs up to date: the new ones, or all of them when
    that is due. raises shelf.Refused, wire.Unreachable"""
    now = time.time() if now is None else now
    fid = int(friend["id"])
    row = _merges(db).get(fid)
    if row is None:
        return 0
    all_of_it = whole or now - float(row["whole_at"]) >= WHOLE_EVERY
    after, count = 0 if all_of_it else int(row["last_id"]), 0
    while count < MAX_SONGS:
        got = SHELF.ask(friend, f"{PATH}?after={after}")
        rows = got.get("rows") if isinstance(got.get("rows"), list) else []
        if fid not in _merges(db):
            return 0            # switched off meanwhile
        count += _keep(db, fid, rows[:PAGE * 2], now)
        following, before = _int(got.get("next")), after
        after = max([after, following or 0] + [i for i in (_int(r.get("id")) for r in rows if isinstance(r, dict)) if i])
        if following is None or following <= before:
            break
        pause(0.2)              # a library page after page is work for them
    with db._get_connection() as conn:
        if all_of_it:
            conn.execute("DELETE FROM friend_songs WHERE friend_id = ? AND seen < ?", (fid, now))
        conn.execute("UPDATE friend_merges SET checked_at = ?, last_id = ?, note = NULL, "
                     "whole_at = CASE WHEN ? THEN ? ELSE whole_at END WHERE friend_id = ?", (now, after, all_of_it, now, fid))
        conn.commit()
        ours = _ours_now(conn)
    if count or all_of_it or ours != row["ours_at"]:
        _line_up(db, fid, ours, pause=pause)
    return count


def _line_up(db, friend_id: int, ours: str, *, pause=time.sleep) -> None:
    _ours_marked(db, friend_id, pause=pause)
    _shelve(db, friend_id)
    with db._get_connection() as conn:
        conn.execute("UPDATE friend_merges SET ours_at = ? WHERE friend_id = ?", (ours, friend_id))
        conn.commit()


def step(db, *, now: Optional[float] = None) -> None:
    """the keeper's round"""
    from core.friends import wire as W
    now = time.time() if now is None else now
    merges = _merges(db)
    due = {fid for fid, r in merges.items() if now - float(r["checked_at"]) >= CHECK_EVERY}
    for friend in S.every(db) if due else []:
        if friend["id"] not in due or friend["state"] != S.LINKED:
            continue
        try:
            logger.info("friend %s: %s songs new or changed", friend["name"], sync(db, friend, now=now))
            continue
        except W.Unreachable:
            note = AWAY
        except SHELF.Refused as exc:
            note = OLD if exc.code in ("not_found", "not_supported", "404") else NO_MUSIC
            if note == NO_MUSIC:        # it was shared, and isn't any more
                with db._get_connection() as conn:
                    for table in ("friend_songs", "friend_albums", "friend_artists"):
                        conn.execute(f"DELETE FROM {table} WHERE friend_id = ?", (friend["id"],))  # noqa: S608
                    conn.execute("UPDATE friend_merges SET whole_at = 0, last_id = 0 WHERE friend_id = ?", (friend["id"],))
                    conn.commit()
        logger.info("friend %s: songs not read (%s)", friend["name"], note)
        with db._get_connection() as conn:
            conn.execute("UPDATE friend_merges SET checked_at = ?, note = ? WHERE friend_id = ?",
                         (now - CHECK_EVERY + RETRY, note, friend["id"]))
            conn.commit()


_keeper: Optional[threading.Thread] = None
_keeper_lock = threading.Lock()
_wake = threading.Event()


def start_keeper() -> None:
    """a thread of its own, on a server that has a friend's music to keep"""
    global _keeper
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("SOULSYNC_CONNECT_DISABLE") == "1":
        return
    from database.music_database import get_database
    with _keeper_lock:
        if _keeper is not None or not _merges(get_database()):
            return

        def keep():
            while True:
                try:
                    step(get_database())
                except Exception:  # noqa: BLE001 - the next round tries again
                    logger.exception("a friend's songs: round failed")
                _wake.wait(300)
                _wake.clear()
        _keeper = threading.Thread(target=keep, daemon=True, name="FriendMusic")
        _keeper.start()


# ── reading it ───────────────────────────────────────────────────────────

def _art(friend_id: int, kind: str, ident: Any) -> Optional[str]:
    return f"/api/friends/{friend_id}/api/library/v2/artwork/{kind}/{ident}" if ident else None


def _marks(friends: List[Mapping[str, Any]]) -> Tuple[str, List[int]]:
    ids = [int(f["id"]) for f in friends]
    return ",".join("?" * len(ids)), ids


#: kind: (table, its columns, what says it's one we don't have, the key another friend's copy has too)
_KINDS = {
    "artists": ("friend_artists", "friend_id, artist_id, name, albums, sort", "a.here = 0", "o.name_key = a.name_key AND o.here = 0"),
    "albums": ("friend_albums", "friend_id, album_id, title, artist, artist_id, year, songs, sort", "a.new > 0",
               "o.artist_key = a.artist_key AND o.title_key = a.title_key AND o.new > 0"),
    "songs": ("friend_songs", "friend_id, song_id, title, artist, artist_id, album, album_id, year, disc, number, "
                              "duration_ms, format, sort", "a.here = 0",
              "o.title_key = a.title_key AND o.artist_key = a.artist_key AND o.here = 0"),
}
_ORDERS = {
    "title": "a.sort COLLATE NOCASE, a.friend_id, a.{id}",
    "year": "COALESCE(a.year, 0) = 0, a.year DESC, a.sort COLLATE NOCASE, a.friend_id, a.{id}",
}


def _where(kind: str, friends: List[Mapping[str, Any]], clean: bool, search: str) -> Tuple[str, List[Any]]:
    _table, _cols, new, twin = _KINDS[kind]
    marks, args = _marks(friends)
    where = [f"a.friend_id IN ({marks})", new]
    if clean:
        where.append("a.explicit = 0" if kind == "songs" else "a.clean > 0")
    if len(friends) > 1:
        # two friends have it: the one linked first shows it
        where.append(f"NOT EXISTS (SELECT 1 FROM {_table} o WHERE {twin} AND o.friend_id IN ({marks}) "
                     "AND o.friend_id < a.friend_id)")
        args = [*args, *args]
    for word in title_key(search).split()[:8]:
        like = f"%{word}%"
        if kind == "artists":
            where.append("a.name_key LIKE ?")
            args.append(like)
        else:
            where.append("(a.title_key LIKE ? OR a.artist_key LIKE ?)")
            args += [like, like]
    return " AND ".join(where), args


def listed(conn, kind: str, friends: List[Mapping[str, Any]], *, sort: str = "title", offset: int = 0, limit: int = 100,
           clean: bool = False, search: str = "", more: str = "", more_args: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """their rows this library doesn't have, in the shape of its own lists"""
    if not friends:
        return []
    table, columns, _new, _twin = _KINDS[kind]
    where, args = _where(kind, friends, clean, search)
    ident = {"artists": "artist_id", "albums": "album_id", "songs": "song_id"}[kind]
    order = _ORDERS["year" if sort.startswith("year") and kind != "artists" else "title"].format(id=ident)
    cols = ", ".join(f"a.{c.strip()}" for c in columns.split(","))
    rows = conn.execute(f"SELECT a.rowid, {cols} FROM {table} a WHERE {where}{f' AND {more}' if more else ''} "  # noqa: S608 - our names
                        f"ORDER BY {order} LIMIT ? OFFSET ?", [*args, *more_args, int(limit), int(offset)]).fetchall()
    names = {int(f["id"]): f for f in friends}
    return [{**_row(kind, dict(zip([c.strip() for c in columns.split(",")], r[1:], strict=True)), names), "_rowid": r[0]}
            for r in rows]


def _row(kind: str, r: Dict[str, Any], names: Mapping[int, Mapping[str, Any]]) -> Dict[str, Any]:
    fid = int(r["friend_id"])
    out: Dict[str, Any] = {"friend": dict(names[fid]), "_sort": r["sort"], "_year": r.get("year") or 0}
    if kind == "artists":
        return {**out, "id": r["artist_id"], "name": r["name"], "album_count": r["albums"],
                "image_url": _art(fid, "artist", r["artist_id"])}
    if kind == "albums":
        return {**out, "id": r["album_id"], "title": r["title"], "artist_name": r["artist"], "artist_id": r["artist_id"],
                "year": r["year"], "track_count": r["songs"], "tracks_present": r["songs"],
                "image_url": _art(fid, "album", r["album_id"])}
    return {**out, "id": r["song_id"], "title": r["title"], "artist_name": r["artist"], "artist_id": r["artist_id"],
            "album_title": r["album"], "album_id": r["album_id"], "year": r["year"], "disc_number": r["disc"],
            "track_number": r["number"], "duration": r["duration_ms"], "format": r["format"],
            "album_thumb_url": _art(fid, "album", r["album_id"])}


def count(conn, kind: str, friends: List[Mapping[str, Any]], *, clean: bool = False, search: str = "") -> int:
    if not friends:
        return 0
    where, args = _where(kind, friends, clean, search)
    return conn.execute(f"SELECT COUNT(*) FROM {_KINDS[kind][0]} a WHERE {where}", args).fetchone()[0]  # noqa: S608


def by_artist(conn, friends: List[Mapping[str, Any]], name: str, *, clean: bool = False) -> List[Dict[str, Any]]:
    """the albums friends have by an artist who is here, that aren't"""
    key = artist_name_key(name)
    return listed(conn, "albums", friends, sort="year", limit=200, clean=clean,
                  more="a.artist_key = ?", more_args=(key,)) if key else []


def artist(conn, friend: Mapping[str, Any], artist_id: int, *, clean: bool = False) -> Optional[Dict[str, Any]]:
    """an artist at one friend's, with every album they have"""
    fid = int(friend["id"])
    rows = conn.execute(
        "SELECT album_id, title, artist, year, songs, new FROM friend_albums WHERE friend_id = ? AND artist_id = ? "
        f"{'AND clean > 0 ' if clean else ''}ORDER BY COALESCE(year, 0) DESC, sort COLLATE NOCASE, album_id",  # noqa: S608
        (fid, int(artist_id))).fetchall()
    if not rows:
        return None
    return {"friend": dict(friend), "id": int(artist_id), "name": rows[0][2], "image_url": _art(fid, "artist", artist_id),
            "albums": [{"id": r[0], "title": r[1], "year": r[3], "track_count": r[4], "here": not r[5],
                        "friend": dict(friend), "image_url": _art(fid, "album", r[0])} for r in rows]}


def album(conn, friend: Mapping[str, Any], album_id: int, *, clean: bool = False) -> Optional[Dict[str, Any]]:
    """an album at one friend's. a song that is here too says which it is:
    that's the one that plays"""
    from core.library2.same_songs import owned_among
    from core.profile_visibility import visible_ids
    fid = int(friend["id"])
    rows = [dict(zip(("id", "title", "artist", "album_artist", "artist_id", "album", "year", "disc_number", "track_number",
                      "duration_ms", "explicit", "format"), r, strict=True)) for r in conn.execute(
        "SELECT song_id, title, artist, album_artist, artist_id, album, year, disc, number, duration_ms, explicit, format "
        f"FROM friend_songs WHERE friend_id = ? AND album_id = ? {'AND explicit = 0 ' if clean else ''}"  # noqa: S608
        "ORDER BY COALESCE(disc, 1), COALESCE(number, 9999), sort COLLATE NOCASE", (fid, int(album_id)))]
    if not rows:
        return None
    here = owned_among(conn, rows)
    mine = visible_ids("track", list(here.values()), music_conn=conn, require_owned=True) if here else set()
    top = rows[0]
    return {"friend": dict(friend), "id": int(album_id), "title": top["album"], "artist_name": top["album_artist"],
            "artist_id": top["artist_id"], "year": max((r["year"] or 0) for r in rows) or None,
            "image_url": _art(fid, "album", album_id),
            "songs": [{**{k: r[k] for k in ("id", "title", "disc_number", "track_number", "format")}, "artist_name": r["artist"],
                       "duration": r["duration_ms"], "explicit": bool(r["explicit"]),
                       "track_id": here[n] if here.get(n) in mine else None} for n, r in enumerate(rows)]}


def shuffled(conn, friends: List[Mapping[str, Any]], *, seed: str, place: int, count: int, clean: bool = False,
             search: str = "") -> Tuple[List[Dict[str, Any]], Optional[int], int]:
    """the next of their songs in the round ``seed``: (rows, the place after
    them or None at the end, how many there are)"""
    import numpy as np

    from core.library2.song_shuffle import _Order
    where, args = _where("songs", friends, clean, search)
    ids = np.array([r[0] for r in conn.execute(f"SELECT a.rowid FROM friend_songs a WHERE {where}", args)],  # noqa: S608
                   dtype=np.int64) if friends else np.array([], dtype=np.int64)
    if not len(ids):
        return [], None, 0
    order = _Order(f"friends {seed}", max(1, (int(ids.max()).bit_length() + 1) // 2))
    places = order.places(ids)
    at = np.argsort(places)
    at = at[places[at] >= place][:count]
    if not len(at):
        return [], None, len(ids)
    picked = ids[at].tolist()
    rows = {r["_rowid"]: r for r in listed(conn, "songs", friends, limit=len(picked), clean=clean, search=search,
                                           more="a.rowid IN (SELECT value FROM json_each(?))",
                                           more_args=(json.dumps(picked),))}
    last = int(places[at[-1]]) + 1
    return ([rows[i] for i in picked if i in rows], last if bool((places >= last).any()) else None, len(ids))


_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def woven(conn, ours: List[Dict[str, Any]], theirs: List[Dict[str, Any]], *, sort: str, limit: int) -> List[Tuple[str, Any]]:
    """the next ``limit`` of two sorted lists as one: ("ours"|"theirs", row).
    a sort they have no answer to, like when it was added, has ours first"""
    from database.music_database import _library_stripped_sql
    if sort in ("title", "name", ""):
        names = [r.get("title") or r.get("name") or "" for r in ours]
        keys = [r[0] for r in conn.execute(f"SELECT {_library_stripped_sql('value')} FROM json_each(?) ORDER BY key",  # noqa: S608
                                           (json.dumps(names),))]
        mine = [(str(k or "").translate(_LOWER),) for k in keys]
        its = [(str(r["_sort"] or "").translate(_LOWER),) for r in theirs]
    elif sort in ("year", "year_desc"):
        mine = [(not r.get("year"), -int(r.get("year") or 0)) for r in ours]
        its = [(not r["_year"], -int(r["_year"])) for r in theirs]
    else:
        mine, its = [(0,)] * len(ours), [(1,)] * len(theirs)
    out: List[Tuple[str, Any]] = []
    a = b = 0
    while len(out) < limit and (a < len(ours) or b < len(theirs)):
        if b >= len(theirs) or a < len(ours) and mine[a] <= its[b]:
            out.append(("ours", ours[a]))
            a += 1
        else:
            out.append(("theirs", theirs[b]))
            b += 1
    return out


def plain(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


_CURSOR = re.compile(r"(\d{1,9})\.(\d{1,9})")


def cursor(after: str) -> Tuple[int, int]:
    """how far each of the two is"""
    m = _CURSOR.fullmatch(str(after or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def candidates(conn, friends: List[Mapping[str, Any]], song: Mapping[str, Any], *, clean: bool = False) -> List[Dict[str, Any]]:
    """the merged friends' files of a song known by name: a friend that is there
    before one that is away, then the same album, then the closest length"""
    return _candidates(conn, friends, [song], clean)[0]


def mark(conn, friends: List[Mapping[str, Any]], songs: Iterable[Dict[str, Any]], *, clean: bool = False) -> None:
    """says on the songs of a list that aren't here whose they play from:
    ``friend`` {id, name, song, album_id}"""
    songs = [s for s in songs if s.get("title") and s.get("artist")]
    if not songs or not friends:
        return
    for song, found in zip(songs, _candidates(conn, friends, songs, clean), strict=True):
        if found:
            song["friend"] = {"id": found[0]["friend"]["id"], "name": found[0]["friend"]["name"], "song": found[0]["id"],
                              "album_id": found[0]["album_id"]}


def find_each(conn, friends: List[Mapping[str, Any]], songs: List[Mapping[str, Any]], *,
              clean: bool = False) -> List[Optional[Dict[str, Any]]]:
    """``find`` for many songs at once"""
    return [next(iter(found), None) for found in _candidates(conn, friends, songs, clean)]


def _candidates(conn, friends: List[Mapping[str, Any]], songs: List[Mapping[str, Any]], clean: bool) -> List[List[Dict[str, Any]]]:
    keys = sorted({title_key(s.get("title")) for s in songs} - {""})
    marks, args = _marks(friends)
    by_title: Dict[str, List[Any]] = {}
    for i in range(0, len(keys) if friends else 0, 500):
        for r in conn.execute(
                "SELECT friend_id, song_id, title, artist, album_artist, album, album_id, artist_id, duration_ms, year, disc, "
                f"number, title_key FROM friend_songs WHERE title_key IN (SELECT value FROM json_each(?)) "  # noqa: S608
                f"AND friend_id IN ({marks}){' AND explicit = 0' if clean else ''}", (json.dumps(keys[i:i + 500]), *args)):
            by_title.setdefault(r[12], []).append(r)
    return [_fitting(by_title.get(title_key(s.get("title")), ()), friends, s) for s in songs]


def _fitting(rows: Iterable[Any], friends: List[Mapping[str, Any]], song: Mapping[str, Any]) -> List[Dict[str, Any]]:
    from core.library2.same_songs import NEAR_MS
    from core.text.title_match import another_version
    title = str(song.get("title") or "")
    artist = _names(str(song.get("artist") or ""))
    wanted, album = int(song.get("duration_ms") or 0), title_key(song.get("album"))
    names = {int(f["id"]): f for f in friends}
    fits = []
    for r in rows:
        if another_version(title, r[2]) or not artist & _names(r[3], r[4]):
            continue
        same_album = bool(album) and album == title_key(r[5])
        off = abs(wanted - int(r[8] or 0)) if wanted and r[8] else None
        if off is not None and off > (15_000 if same_album else NEAR_MS * 2):
            continue
        fits.append(((not names[int(r[0])]["online"], not same_album, NEAR_MS if off is None else off, r[0], r[1]), r))
    return [{"friend": dict(names[int(r[0])]), "id": r[1], "title": r[2], "artist_name": r[3], "album_title": r[5],
             "album_id": r[6], "artist_id": r[7], "duration": r[8], "year": r[9], "disc_number": r[10],
             "track_number": r[11], "album_thumb_url": _art(int(r[0]), "album", r[6])}
            for _rank, r in sorted(fits, key=lambda x: x[0])]


def find(conn, friends: List[Mapping[str, Any]], song: Mapping[str, Any], *, clean: bool = False) -> Optional[Dict[str, Any]]:
    return next(iter(candidates(conn, friends, song, clean=clean)), None)


def _names(*credits: str) -> set:
    """who is named, the whole credit and each of its artists"""
    from core.matching.artist_credit import sure_parts
    from core.text.normalize import credit_name_key
    return {credit_name_key(n) for c in credits if c for n in (c, *sure_parts(c))} - {""}


def drop(db, friend_id: int, song_id: int) -> None:
    """the friend says it's gone"""
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_songs WHERE friend_id = ? AND song_id = ?", (int(friend_id), int(song_id)))
        conn.commit()


def _reset_for_tests() -> None:
    _wake.clear()


__all__ = ["PATH", "PAGE", "ensure_tables", "page", "settings", "set_on", "forget", "friends_for", "sync", "step",
           "start_keeper", "listed", "count", "by_artist", "artist", "album", "shuffled", "woven", "plain", "cursor", "candidates",
           "mark", "find", "find_each", "drop"]
