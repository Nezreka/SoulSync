"""what a plugin may ask this server: ``ctx.ask("library.search", words="...")``.

a short list of plain questions, each answered with the rights of the person the
plugin works for: their part of the library, no explicit songs for somebody who
hides them, a wish that waits for an admin when theirs do. without a person (its
schedule, an event) that's the admin who allowed it.

an answer has names and our ids, never a path, an address or a key.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, NamedTuple, Optional

from utils.logging_config import get_logger

logger = get_logger("plugins.asks")

SONGS = 500                 # in one playlist or one wish
RANGES = ("7d", "30d", "12m", "all")


class No(Exception):  # noqa: N818
    """the answer is no. the plugin gets the words"""


class Who(NamedTuple):
    db: Any
    profile: int
    ctx: Dict[str, Any]     # for core.permissions.can
    clean: bool             # hides explicit songs


def _library(who: Who, conn: Any):
    from core.library_scope import library_scope_for_profile
    from core.subsonic.library import Library
    return Library(conn, db_key=str(getattr(who.db, "database_path", id(who.db))),
                   scope=library_scope_for_profile(who.profile), hide_explicit=who.clean)


def _count(raw: Any, most: int, usual: int) -> int:
    try:
        return max(1, min(most, int(raw)))
    except (TypeError, ValueError):
        return usual


def _number(raw: Any, what: str) -> int:
    if isinstance(raw, bool) or not str(raw).isdigit():
        raise No(f"{what} has to be a number")
    return int(raw)


def _song(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {"id": int(row["id"]), "title": row.get("title") or "",
            "artist": row.get("track_artist") or row.get("artist_name") or "", "album": row.get("album_title") or "",
            "album_id": row.get("album_id"), "artist_id": row.get("artist_id"),
            "duration_ms": int(row.get("duration") or 0), "track": row.get("track_number"),
            "disc": row.get("disc_number"), "year": row.get("year"), "isrc": row.get("isrc") or None,
            "musicbrainz_id": row.get("musicbrainz_id") or None, "explicit": bool(row.get("is_explicit"))}


def _album(row: Mapping[str, Any]) -> Dict[str, Any]:
    try:
        genres = json.loads(row.get("genres") or "[]")
    except (TypeError, ValueError):
        genres = []
    return {"id": int(row["id"]), "title": row.get("title") or "", "artist": row.get("artist_name") or "",
            "artist_id": row.get("artist_id"), "year": row.get("year"), "type": row.get("album_type") or "album",
            "label": row.get("label") or None, "genres": genres if isinstance(genres, list) else [],
            "songs": int(row.get("songs") or 0), "musicbrainz_id": row.get("musicbrainz_id") or None}


# ── the library ──────────────────────────────────────────────────────────

def _search(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    words = str(more.get("words") or "").strip()[:200]
    if not words:
        raise No("library.search needs words")
    n = _count(more.get("limit"), 50, 20)
    with who.db._get_connection() as conn:
        lib = _library(who, conn)
        artists, albums, songs = lib.search(words, artist_count=n, artist_offset=0, album_count=n, album_offset=0,
                                            song_count=n, song_offset=0)
        names = {a: (lib.artist_row(a) or {}).get("name") or "" for a in artists}
        return {"artists": [{"id": a, "name": names[a]} for a in artists],
                "albums": [_album(r) for r in lib.album_rows(albums)], "songs": [_song(r) for r in lib.song_rows(songs)]}


def _artist(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    ident = _number(more.get("id"), "id")
    with who.db._get_connection() as conn:
        lib = _library(who, conn)
        if not lib.is_artist(ident):
            raise No("That artist isn't in the library")
        return {"id": ident, "name": (lib.artist_row(ident) or {}).get("name") or "",
                "albums": [_album(r) for r in lib.album_rows(lib.artist_album_ids(ident))]}


def _one_album(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    ident = _number(more.get("id"), "id")
    with who.db._get_connection() as conn:
        lib = _library(who, conn)
        rows = lib.album_rows([ident])
        if not rows:
            raise No("That album isn't in the library")
        ids = [int(r[0]) for r in conn.execute(
            "SELECT id FROM lib2_tracks WHERE album_id = ? ORDER BY disc_number, track_number, id", (ident,))]
        return {**_album(rows[0]), "tracks": [_song(r) for r in lib.song_rows(ids)]}


def _wanted(more: Dict[str, Any]) -> List[Dict[str, Any]]:
    from core.playlists.user_playlists import clean_track
    raw = more.get("songs")
    if not isinstance(raw, list) or not raw:
        raise No("songs has to be a list of {title, artist, album}")
    if len(raw) > SONGS:
        raise No(f"no more than {SONGS} songs at once")
    out = []
    for one in raw:
        # only what names a song: an id in here would point at any file of the library
        song = clean_track({k: one.get(k) for k in ("title", "artist", "album", "duration_ms", "artists")}
                           if isinstance(one, Mapping) else None)
        if song is None:
            raise No("every song needs a title and an artist")
        out.append(song)
    return out


def _has(who: Who, more: Dict[str, Any]) -> List[Optional[int]]:
    songs = _wanted(more)
    with who.db._get_connection() as conn:
        return _library(who, conn).find_tracks([(s["track_name"], s["artist_name"], s["album_name"]) for s in songs])


# ── what was played ──────────────────────────────────────────────────────

def _top(who: Who, more: Dict[str, Any]) -> List[Dict[str, Any]]:
    of, since = more.get("of") or "artists", more.get("since") or "30d"
    reads = {"artists": who.db.get_top_artists, "albums": who.db.get_top_albums, "songs": who.db.get_top_tracks}
    if of not in reads:
        raise No("of has to be artists, albums or songs")
    if since not in RANGES:
        raise No(f"since has to be one of {', '.join(RANGES)}")
    rows = reads[of](since, _count(more.get("limit"), 100, 25), profile_id=who.profile) or []
    return [{k: r[k] for k in ("name", "artist", "album", "play_count") if r.get(k) is not None} for r in rows]


def _recent(who: Who, more: Dict[str, Any]) -> List[Dict[str, Any]]:
    from core.stats.queries import get_recent_tracks
    rows = get_recent_tracks(who.db, _count(more.get("limit"), 200, 50), profile_id=who.profile)
    return [{k: r.get(k) for k in ("title", "artist", "album", "played_at", "duration_ms")} for r in rows]


# ── playlists ────────────────────────────────────────────────────────────

def _playlists(who: Who, more: Dict[str, Any]) -> List[Dict[str, Any]]:
    from core.playlists.user_playlists import list_playlists
    return [{"id": p["id"], "name": p["name"], "songs": p["track_count"], "liked": p["liked"]}
            for p in list_playlists(who.db, who.profile)]


def _mine(who: Who, raw: Any) -> Dict[str, Any]:
    ident = _number(raw, "id")
    playlist = who.db.get_mirrored_playlist(ident, profile_id=who.profile)
    if not playlist or int(playlist.get("profile_id") or 0) != who.profile:
        raise No("There is no playlist with that id")
    return playlist


def _songs_of(who: Who, more: Dict[str, Any]) -> List[Dict[str, Any]]:
    playlist = _mine(who, more.get("id"))
    rows = who.db.get_mirrored_playlist_tracks(playlist["id"], profile_id=who.profile)
    return [{"title": r.get("track_name") or "", "artist": r.get("artist_name") or "", "album": r.get("album_name") or "",
             "duration_ms": int(r.get("duration_ms") or 0)} for r in rows]


def _make(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    from core.playlists import user_playlists as U
    songs = _wanted(more)
    ident = U.create_playlist(who.db, who.profile, more.get("name"))
    U.add_tracks(who.db, who.db.get_mirrored_playlist(ident, profile_id=who.profile), songs, actor=who.profile)
    _look_up(who, ident)
    return {"id": ident, "songs": len(songs)}


def _add(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    from core.playlists import user_playlists as U
    playlist, songs = _mine(who, more.get("id")), _wanted(more)
    if not U.is_user_playlist(playlist):
        raise No("That playlist is kept in step with its source")
    done = U.add_tracks(who.db, playlist, songs, actor=who.profile)
    _look_up(who, playlist["id"])
    return {"id": playlist["id"], "added": int(done.get("added") or 0)}


def _look_up(who: Who, ident: int) -> None:
    from core.playlists.auto_identify import request_if_unmatched
    request_if_unmatched(ident, who.db.get_mirrored_playlist_tracks(ident, profile_id=who.profile))


# ── the wishlist ─────────────────────────────────────────────────────────

def _wish(who: Who, more: Dict[str, Any]) -> Dict[str, Any]:
    from core.permissions import can
    if not can(who.ctx, "music.get", "ask"):
        raise No("This profile can't ask for music")
    out = {"added": 0, "here": 0, "waiting": 0}
    songs = _wanted(more)
    with who.db._get_connection() as conn:
        here = _library(who, conn).find_tracks([(s["track_name"], s["artist_name"], s["album_name"]) for s in songs])
    right_away = can(who.ctx, "music.get", "download")
    for song, ident in zip(songs, here, strict=True):
        if ident is not None:
            out["here"] += 1
            continue
        said = who.db.add_to_wishlist_detailed(
            spotify_track_data=_as_wish(song), failure_reason="Asked for by a plugin", source_type="plugin",
            source_info={"plugin": more["_plugin"]}, profile_id=who.profile, user_initiated=True,
            request_approved=False) or {}
        if said.get("reason") == "request_limit":
            raise No("The request limit is reached for now")
        if said.get("status") in ("created", "updated", "satisfied"):
            out["added" if right_away else "waiting"] += 1
    return out


def _as_wish(song: Mapping[str, Any]) -> Dict[str, Any]:
    import hashlib
    artist, album = {"name": song["artist_name"]}, song["album_name"] or song["track_name"]
    key = "|".join((song["artist_name"], album, song["track_name"])).lower()
    return {"id": "plugin:" + hashlib.sha1(key.encode("utf-8"), usedforsecurity=False).hexdigest()[:16],
            "name": song["track_name"], "artists": [artist], "duration_ms": song["duration_ms"] or None,
            "album": {"id": album, "name": album, "artists": [artist], "images": []}}


# name -> (what the admin has to have allowed, the right the person needs, how it's answered)
ALL: Dict[str, Any] = {
    "library.search": ("library", "music.library", _search),
    "library.artist": ("library", "music.library", _artist),
    "library.album": ("library", "music.library", _one_album),
    "library.has": ("library", "music.library", _has),
    "plays.top": ("plays", "music.stats", _top),
    "plays.recent": ("plays", "music.stats", _recent),
    "playlists.all": ("playlists", "music.access", _playlists),
    "playlists.songs": ("playlists", "music.access", _songs_of),
    "playlists.make": ("playlists", "music.access", _make),
    "playlists.add": ("playlists", "music.access", _add),
    "wishlist.add": ("wishlist", "music.access", _wish),
}


def _who(db: Any, profile: int) -> Who:
    from core.permission_store import context_for, music_rights
    pid = int(profile) or 1
    return Who(db, pid, context_for(db, pid), bool(music_rights(db, db.get_profile(pid)).get("hide_explicit")))


def answer(db: Any, plugin: Mapping[str, Any], profile: int, what: str, more: Dict[str, Any]) -> Dict[str, Any]:
    from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
    from core.permissions import can
    known = ALL.get(what)
    if known is None:
        return {"ok": False, "error": f"SoulSync doesn't know {str(what)[:40]!r}. Known: {', '.join(ALL)}"}
    group, right, run = known
    if f"asks:{group}" not in plugin["allowed"]:
        return {"ok": False, "error": f"The admin didn't allow this plugin to use '{group}'"
                if group in plugin["manifest"]["asks"] else f"plugin.json doesn't ask for '{group}'"}
    try:
        who = _who(db, profile)
        if not (can(who.ctx, "music.access") and can(who.ctx, right)):
            raise No("This profile can't do that")
        token = set_library_scope(library_scope_for_profile(who.profile))
        try:
            return {"ok": True, "result": run(who, {**more, "_plugin": plugin["id"]})}
        finally:
            reset_library_scope(token)
    except No as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a question that fails here is no reason to end the plugin
        logger.warning("plugin %s asked %s: %s", plugin["id"], what, exc, exc_info=True)
        return {"ok": False, "error": "SoulSync couldn't answer that right now"}
