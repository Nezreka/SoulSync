"""music playlists in the player: the profile's own ("your playlists",
Liked Songs first) and the ones it mirrored from spotify, deezer and the
rest. one table holds both (mirrored_playlists; ``source='soulsync'`` is
one of yours).

a playlist row is a song by name. to play it the player needs the library
track: the id identify stamped on the row (``library_track_id``), else the
library's own match by title, artist and album (the same lookup subsonic
apps use, so every way of playing agrees). each song then says whether
this profile can play it (core.connect.may_play rules, in one query per
batch): a song you don't have, or one hidden from this profile, shows
greyed out instead of failing when it comes up.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from core.single_flight import SingleFlight, StillBuilding
from utils.logging_config import get_logger

logger = get_logger("player.playlists")

BATCH = 500


def _extra(row: Dict[str, Any]) -> Dict[str, Any]:
    raw = row.get("extra_data")
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def _tiles(raw: Any) -> List[str]:
    from core.playlists.user_playlists import _cover_tiles
    return _cover_tiles(raw)


def summary(p: Dict[str, Any]) -> Dict[str, Any]:
    """a playlist on a shelf"""
    from core.playlists import source_state
    from core.playlists.naming import effective_mirrored_name
    from core.playlists.smart import is_smart
    from core.playlists.user_playlists import is_liked_playlist, is_user_playlist
    yours = is_user_playlist(p)
    return {
        "id": int(p["id"]),
        "name": effective_mirrored_name(p),
        "description": p.get("description") or None,
        "kind": "yours" if yours else "mirrored",
        "liked": is_liked_playlist(p),
        "source": p.get("source"),
        # filled by its own rules: yours, but the rules pick the songs
        "smart": is_smart(p),
        "owner": None if yours else (p.get("owner") or None),
        "track_count": int(p.get("track_count") or 0),
        "image_url": p.get("image_url") or None,
        "cover_tiles": _tiles(p.get("cover_tiles")),
        "updated_at": p.get("updated_at") or p.get("mirrored_at"),
        # shared with you by someone else: your role on it and whose it is
        "role": p.get("shared_role") or "owner",
        "shared_by": p.get("shared_by") or None,
        # why its service won't hand it over any more, None when it reads fine
        "source_problem": source_state.shown(p),
        # its songs stay out of the library until one is saved (core/playlists/apart.py)
        "kept_apart": bool(p.get("kept_apart")),
    }


def list_for(db: Any, profile_id: int) -> Dict[str, List[Dict[str, Any]]]:
    """the profile's playlists: yours (Liked Songs first, newest edit next),
    then mirrored (newest first). request lists are a download tool, not
    something to listen to, so they stay out. ``pinned``, ``position`` and
    ``folder_id`` say how this profile arranged them; the order here doesn't
    change for it."""
    from core.playlists.folders import listed
    from core.playlists.shelf_order import stamp
    from core.playlists.smart import refresh_soon
    refresh_soon(db, int(profile_id))
    rows = db.get_mirrored_playlists(profile_id=int(profile_id), is_request_list=False,
                                     backfill_covers=False) or []
    rows = list(rows) + _shared(db, profile_id)
    shelf = [summary(p) for p in rows]
    yours = sorted((p for p in shelf if p["kind"] == "yours"),
                   key=lambda p: str(p["updated_at"] or ""), reverse=True)
    yours.sort(key=lambda p: not p["liked"])
    mirrored = sorted((p for p in shelf if p["kind"] == "mirrored"),
                      key=lambda p: str(p["updated_at"] or ""), reverse=True)
    stamp(db, profile_id, shelf)
    return {"yours": yours, "mirrored": mirrored, "folders": listed(db, profile_id)}


def _shared(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """the playlists other profiles shared with this one, among "yours"."""
    from core.playlists import collab
    try:
        pairs = collab.shared_with(db, profile_id)
        with db._get_connection() as conn:
            faces = collab._profiles(conn, [p.get("profile_id") for p, _role in pairs])
    except Exception:  # noqa: BLE001 - the shelf still has the profile's own
        logger.warning("shared playlists unavailable for profile %s", profile_id, exc_info=True)
        return []
    out = []
    for p, role in pairs:
        face = faces.get(int(p.get("profile_id") or 1)) or {}
        out.append({**p, "shared_role": role, "shared_by": face.get("name")})
    return out


def playable_ids(conn, ids: Iterable[int], *, scope: Any, hide_explicit: bool) -> Set[int]:
    """which of ``ids`` this profile may play: the may_play_track rule, one
    query per batch instead of one per song"""
    from core.profile_visibility import rules_for, visible_ids
    rules = rules_for(hide_explicit=hide_explicit, music_scope=scope)
    return visible_ids("track", ids, rules=rules, music_conn=conn, require_owned=True)


def shown_rows(conn, rows: List[Dict[str, Any]], kind: str, *, hide_explicit: bool) -> List[Dict[str, Any]]:
    """the library lists without what this profile hides: a song that's
    explicit (or on an explicit release), an album that's explicit, after the
    user's overrides. the lists showed them to a kids profile and the stream
    then refused them (403), so a tap did nothing and a queue stopped dead.
    ``kind`` is "song", "album", or "artist"; rows carry ``id``"""
    if not hide_explicit or not rows:
        return rows
    from core.profile_visibility import filter_rows, rules_for
    rules = rules_for(hide_explicit=hide_explicit)
    return filter_rows(kind, rows, id_key="id", rules=rules, music_conn=conn)


def playable_shuffle(conn, count: int, *, scope: Any, hide_explicit: bool, rng: Any = None,
                     seed: str = "") -> List[int]:
    """"shuffle my library" for this profile: songs from all over the
    library, only ones it may play (a kids profile hides explicit songs, a
    profile with its own library plays only that). the stream refuses the
    rest, and the app's queue stopped dead on the first one. draws extra so
    a filtered draw still fills"""
    from core.library2.queries import shuffle_song_ids
    count = max(1, min(int(count), 500))
    drawn = shuffle_song_ids(conn, count=min(500, count * 2), rng=rng, seed=seed)
    ok = playable_ids(conn, drawn, scope=scope, hide_explicit=hide_explicit)
    return [i for i in drawn if i in ok][:count]


def _facts(conn, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """title, artist, album and length of library tracks, by id"""
    wanted = sorted({int(i) for i in ids if i is not None})
    out: Dict[int, Dict[str, Any]] = {}
    for i in range(0, len(wanted), BATCH):
        chunk = wanted[i:i + BATCH]
        marks = ",".join("?" * len(chunk))
        for r in conn.execute(
                f"SELECT t.id, t.title, t.track_artist, t.duration, al.id, al.title, ar.id, ar.name "
                f"FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
                f"LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                f"WHERE t.id IN ({marks})", chunk).fetchall():
            out[int(r[0])] = {"title": r[1], "artist": r[2] or r[7], "duration_ms": int(r[3] or 0),
                              "album_id": r[4], "album": r[5], "artist_id": r[6]}
    return out


# a playlist's matching, kept a while: the same songs (by content, so an edit
# is new) for the same profile settings skip the lookups. on a big library a
# 1,500-song playlist is seconds of disk reads, every open and every play
_MATCH_TTL = 600.0
_MATCH_MAX = 32
_matches: Dict[Any, Any] = {}
_match_reads = SingleFlight("playlist-match")
_match_lock = threading.Lock()


def cache_counts() -> Dict[str, int]:
    with _match_lock:
        return {"playlists": len(_matches),
                "rows": sum(len(value[0]) for _, value in _matches.values())}


def _forget_matches() -> None:
    with _match_lock:
        _matches.clear()


def _matched(db: Any, rows: List[Dict[str, Any]], *, scope: Any, hide_explicit: bool, playlist_id: int,
             strict: bool = False):
    """``strict``: a lookup that fails raises, for a caller that acts on
    what's missing"""
    # The key used to retain every extra_data blob for up to 32 playlists.
    # Bounded chunks preserve order, duplicate songs and stamps without
    # starting a JSON encoder and hashing separately for every song.
    content = hashlib.sha256()
    for offset in range(0, len(rows), 128):
        batch = [(r.get("track_name"), r.get("artist_name"), r.get("album_name"), r.get("extra_data"))
                 for r in rows[offset:offset + 128]]
        content.update(json.dumps(batch, sort_keys=True, default=str).encode())
    with db._get_connection() as conn:
        newest = conn.execute("SELECT MAX(id) FROM lib2_track_files").fetchone()[0]
    key = (str(getattr(db, "database_path", id(db))), str(scope), bool(hide_explicit),
           newest, content.digest())

    def read():
        with _match_lock:
            hit = _matches.get(key)
            if hit and time.monotonic() - hit[0] < _MATCH_TTL:
                return hit[1]
        return _read_matches(db, rows, scope, hide_explicit, playlist_id, strict, key)

    # A strict caller must never join a best-effort lookup that can return
    # a partial answer. No follower holds a connection while waiting.
    try:
        return _match_reads.lead_or_join((key, strict), read, timeout=30)
    except StillBuilding:
        return read()


def _read_matches(db, rows, scope, hide_explicit, playlist_id, strict, key):
    from core.subsonic.library import Library, stamped_tracks
    with db._get_connection() as conn:
        lib = Library(conn, db_key=str(getattr(db, "database_path", id(db))), scope=scope,
                      hide_explicit=hide_explicit)
        ids: List[Optional[int]] = stamped_tracks(conn, rows)
        whole = True
        # the rest by name, in a few batched lookups
        todo = [n for n, tid in enumerate(ids) if tid is None]
        try:
            found = lib.find_tracks([(rows[n].get("track_name") or "", rows[n].get("artist_name") or "",
                                      rows[n].get("album_name") or "") for n in todo])
        except Exception:  # noqa: BLE001 - unmatched songs never sink the list
            if strict:
                raise
            whole = False
            logger.warning("playlist %s: matching songs by name failed", playlist_id, exc_info=True)
            found = [None] * len(todo)
        for n, tid in zip(todo, found, strict=True):
            ids[n] = tid
        ok = playable_ids(conn, ids, scope=scope, hide_explicit=hide_explicit)
        # why a song can't play: hidden as explicit for this profile, or not
        # in the library. only asked when explicit songs are hidden
        explicit: Set[int] = set()
        if hide_explicit:
            open_lib = Library(conn, db_key=str(getattr(db, "database_path", id(db))), scope=scope,
                               hide_explicit=False)
            off = [n for n, tid in enumerate(ids) if tid is None or tid not in ok]
            try:
                again = open_lib.find_tracks([(rows[n].get("track_name") or "", rows[n].get("artist_name") or "",
                                               rows[n].get("album_name") or "") for n in off])
            except Exception:  # noqa: BLE001
                whole = False
                again = [None] * len(off)
            maybe = {n: ids[n] or tid for n, tid in zip(off, again, strict=True)}
            open_ok = playable_ids(conn, [t for t in maybe.values() if t], scope=scope, hide_explicit=False)
            explicit = {n for n, t in maybe.items() if t and t in open_ok}
        facts = _facts(conn, [i for i in ids if i in ok])
    out = (ids, ok, explicit, facts)
    if not whole:
        # half an answer isn't kept: the next open asks again
        return out
    with _match_lock:
        now = time.monotonic()
        for old in [k for k, (at, _) in _matches.items() if now - at >= _MATCH_TTL]:
            del _matches[old]
        if len(_matches) >= _MATCH_MAX and key not in _matches:
            _matches.pop(next(iter(_matches)))
        _matches[key] = (now, out)
    return out


def in_library(db: Any, rows: List[Dict[str, Any]], *, playlist_id: int) -> List[bool]:
    """for each of a playlist's rows: does the server have the song, in
    anybody's library. raises when that can't be read"""
    from core.library_scope import library_scope
    with library_scope(None):
        ids, ok, _, _ = _matched(db, rows, scope=None, hide_explicit=False, playlist_id=playlist_id, strict=True)
    return [tid is not None and tid in ok for tid in ids]


def _guide_rows(conn, playlist_id: int, owner: int):
    """Fetch all rows in one SQLite step without quoting the JSON stamps again.

    The ordered subquery feeds both aggregates. Byte lengths preserve empty,
    null and multi-byte stamps, even for old, malformed JSON. On databases
    with blobs or a low SQLite value limit, read the same rows individually.
    """
    sql = """
        SELECT track_name, artist_name, album_name, duration_ms, extra_data
        FROM mirrored_playlist_tracks WHERE playlist_id = ? AND playlist_id IN
            (SELECT id FROM mirrored_playlists WHERE profile_id = ?)
        ORDER BY position"""
    args = (playlist_id, owner)
    try:
        names, stamps = conn.execute("""
            SELECT json_group_array(json_array(track_name, artist_name, album_name, duration_ms,
                       CASE WHEN extra_data IS NOT NULL THEN length(CAST(extra_data AS BLOB)) END,
                       typeof(extra_data) = 'blob')),
                   CAST(group_concat(extra_data, '') AS BLOB)
            FROM (""" + sql + ")", args).fetchone()
        rows = []
        offset = 0
        for title, artist, album, duration, size, blob in json.loads(names):
            extra = None
            if size is not None:
                raw = stamps[offset:offset + size]
                extra = raw if blob else raw.decode()
                offset += size
            rows.append({"track_name": title, "artist_name": artist, "album_name": album,
                         "duration_ms": duration, "extra_data": extra})
        return rows
    except (sqlite3.DatabaseError, UnicodeDecodeError):
        return [dict(row) for row in conn.execute(sql, args)]


def detail(db: Any, profile_id: int, playlist_id: int, *, scope: Any,
           hide_explicit: bool, guide: bool = False) -> Optional[Dict[str, Any]]:
    """one of the profile's playlists with its songs, each with the library
    track it plays (or none) and whether this profile can play it. None:
    not this profile's playlist."""
    from core.playlists import collab
    p = db.get_mirrored_playlist(int(playlist_id), profile_id=int(profile_id))
    role = None
    if not p:
        # one shared with this profile plays here too
        p = db.get_mirrored_playlist(int(playlist_id))
        role = collab.role_of(db, p, profile_id) if p else None
        if role not in collab.MEMBER_ROLES:
            return None
    if p.get("is_request_list"):
        return None
    owner = int(p.get("profile_id") or 1)
    if guide:
        # Keep the same owner check, stamps and explicit masking as detail,
        # without loading artwork, edit keys or cover fallback metadata.
        with db._get_connection() as conn:
            rows = _guide_rows(conn, int(playlist_id), owner)
    else:
        rows = db.get_mirrored_playlist_tracks(int(playlist_id), profile_id=owner) or []
    if role and hide_explicit:
        # the owner's explicit songs don't even show by name to a kids member
        collab.mask_explicit(db, rows)
    ids, ok, explicit, facts = _matched(db, rows, scope=scope, hide_explicit=hide_explicit,
                                        playlist_id=playlist_id)
    songs = []
    total_ms = 0
    for n, (r, tid) in enumerate(zip(rows, ids, strict=True), start=1):
        playable = tid is not None and tid in ok
        f = facts.get(tid) if tid in ok else None
        length = (f or {}).get("duration_ms") or int(r.get("duration_ms") or 0)
        if guide:
            songs.append({"track_id": tid if playable else None,
                          "title": (f or {}).get("title") or r.get("track_name") or "",
                          "artist": (f or {}).get("artist") or r.get("artist_name") or "",
                          "duration_ms": length, "album_id": (f or {}).get("album_id")})
            continue
        total_ms += length
        songs.append({
            # 1-based, in order: what the edit routes (remove, reorder) take
            "position": n,
            "title": (f or {}).get("title") or r.get("track_name") or "",
            "artist": (f or {}).get("artist") or r.get("artist_name") or "",
            "album": (f or {}).get("album") or r.get("album_name") or "",
            "album_id": (f or {}).get("album_id"),
            "artist_id": (f or {}).get("artist_id"),
            "duration_ms": length,
            "image_url": r.get("image_url") or None,
            "added_at": r.get("added_at"),
            # which row it is, for the batch edits (remove, move, copy)
            "key": r.get("source_track_id") or None,
            # playable: in this profile's library and not hidden from it
            "track_id": tid if playable else None,
            # why it can't play: "explicit" (hidden for this profile) or "missing"
            "unplayable": None if playable else ("explicit" if (n - 1) in explicit else "missing"),
        })
    if guide:
        return {"songs": songs}
    if role:
        with db._get_connection() as conn:
            face = collab._profiles(conn, [owner]).get(owner) or {}
        p = {**p, "shared_role": role, "shared_by": face.get("name")}
    from core.playlists.shelf_order import stamp
    out = stamp(db, profile_id, [summary(p)])[0]
    out.update({"songs": songs, "duration_ms": total_ms, "hides_explicit": bool(hide_explicit),
                "playable_count": sum(1 for s in songs if s["track_id"] is not None),
                "may": may_change(p, role or collab.OWNER)})
    return out


def may_change(p: Dict[str, Any], role: str) -> Dict[str, bool]:
    """what this profile may do to a playlist: put songs in, out and in
    another order, and name or delete it. the routes under
    /api/user-playlists check the same."""
    from core.playlists import collab
    from core.playlists import user_playlists as up
    return {"songs": up.is_editable(p) and collab.allows(role, "edit"),
            "playlist": up.is_user_playlist(p) and not up.is_liked_playlist(p) and collab.allows(role, "own")}


def top_tracks(conn, artist_id: int, *, scope: Any, hide_explicit: bool,
               limit: int = 10) -> List[Dict[str, Any]]:
    """an artist's most played songs this profile can play: by play count,
    then newest, so an artist nobody has played yet still shows their
    latest. songs on their own albums and the ones they're credited on"""
    from core.library2.sql_util import owned_sql
    from core.library_scope import library_scope
    from core.subsonic.library import _has_overrides, track_explicit_sql
    with library_scope(scope):
        hidden = f" AND NOT {track_explicit_sql('t', 'al', _has_overrides(conn))}" if hide_explicit else ""
        rows = conn.execute(
            f"SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), t.duration, "
            f"al.id, al.title, t.play_count, t.explicit FROM lib2_tracks t "
            f"JOIN lib2_albums al ON al.id = t.album_id "
            f"LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
            # Two indexed searches. An OR across credits and album artist
            # made SQLite scan the album catalogue before applying the limit.
            f"WHERE t.id IN (SELECT own.id FROM lib2_albums albums "
            f"JOIN lib2_tracks own ON own.album_id = albums.id WHERE albums.primary_artist_id = ? "
            f"UNION SELECT track_id FROM lib2_track_artists WHERE artist_id = ?) "
            f"AND {owned_sql('track', 't')}{hidden} "
            f"ORDER BY t.play_count DESC, COALESCE(al.year, 0) DESC, t.id DESC LIMIT ?",
            (int(artist_id), int(artist_id), max(1, min(int(limit), 50)) * 3)).fetchall()
    seen, out = set(), []
    for r in rows:
        # the same song on two releases (an album and its deluxe) shows once, its most played copy
        key = " ".join(str(r[1]).casefold().split())
        if key in seen:
            continue
        seen.add(key)
        out.append({"track_id": int(r[0]), "title": r[1], "artist": r[2], "duration_ms": int(r[3] or 0),
                    "album_id": r[4], "album": r[5], "plays": int(r[6] or 0), "explicit": bool(r[7])})
    return out[:max(1, min(int(limit), 50))]


