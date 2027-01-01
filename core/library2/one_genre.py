"""One genre per album, the same in the library and in its files (#3217).

``core/metadata/one_genre.py`` decides what it is. Here it is kept:

* ``settle``: an import's answer goes into the album of its first song, and
  every song after that one gets the album's. what was there before the import
  is not touched, neither the library's genres nor another file's
* ``follow``: a source picked in the settings may know the album later than the
  import. the library takes it (genre_source.gives_way), and the files that
  still hold what SoulSync wrote take it too
* ``put`` and ``take_back``: what the Tools page's One Genre per Album writes
  when somebody applies it, and its undo

``lib2_albums.genres_decided`` is the decision as the files got it. NULL means
nobody decided: every album from before this.
"""

from __future__ import annotations

import json
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.one_genre")

#: another file of the album this much older than the import: an album that
#: was there before, not the songs of one download coming in side by side
SAME_DOWNLOAD = "-1 day"

#: how many albums one pass of the queue brings along
FOLLOW_BATCH = 50
_follow_resume: Dict[Any, int] = {}


def genre_names(value: Any) -> List[str]:
    """a stored list, or a file's joined tag"""
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if isinstance(value, str):
        from core.tag_writer import _genre_tokens
        value = _genre_tokens(value)
    return [str(g).strip() for g in value or () if str(g or "").strip()]


def same_genres(one: Any, other: Any) -> bool:
    """the same genres, in any order or spelling. "Holiday" is added to a file
    by its own setting and is nobody's decision"""
    from core.genre_filter import _normalize_for_match

    def keys(value):
        return {_normalize_for_match(g) for g in genre_names(value)} - {"holiday"}
    return keys(one) == keys(other)


def _config(config: Any = None) -> Any:
    if config is not None:
        return config
    from core.metadata.common import get_config_manager
    return get_config_manager()


def album_row(conn: Any, album_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT al.id, al.title, al.genres, al.genres_source, COALESCE(al.genres_locked,0), al.genres_decided,"
        " ar.name, ar.genres FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
        " WHERE al.id=?", (int(album_id),)).fetchone()
    if row is None:
        return None
    return dict(zip(("id", "title", "genres", "source", "locked", "decided", "artist", "artist_genres"),
                    row, strict=True))


def chosen_by_hand(conn: Any, album_id: int) -> bool:
    """somebody typed this album's genre, or said "Use file tags": theirs"""
    return conn.execute(
        "SELECT 1 FROM lib2_metadata_overrides WHERE entity_type='release_group' AND entity_id=?"
        " AND field_name='genres' LIMIT 1", (int(album_id),)).fetchone() is not None


def _various(name: Any) -> bool:
    from core.imports.compilation import is_various_artists_name
    return is_various_artists_name(name)


def _settle_album(conn: Any, album_id: int, file_ids: Iterable[int], decision: Dict[str, Any], config: Any) -> bool:
    """the album's genres after this import. True: its new files take them"""
    from core.library2 import locks
    from core.library2.genre_source import named_order
    from core.metadata.one_genre import FROM_ARTIST
    album = album_row(conn, album_id)
    if album is None or _various(album["artist"]) or locks.blocks("album", album_id, "metadata", "Import", conn=conn):
        return False
    has = genre_names(album["genres"])
    if album["decided"] or album["locked"] or chosen_by_hand(conn, album_id):
        return True
    marks = ",".join("?" for _ in file_ids)
    before = conn.execute(
        "SELECT 1 FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id WHERE t.album_id=?"
        f" AND COALESCE(f.file_state,'active')='active' AND f.id NOT IN ({marks})"
        " AND f.added_at < datetime('now', ?) LIMIT 1", (int(album_id), *file_ids, SAME_DOWNLOAD)).fetchone()
    genres, by = list(decision["genres"]), decision.get("by")
    source = str(album["source"] or "").strip().lower()
    if before:
        # an album that was there: a new song joins it, and is no reason to
        # change what the library or the other files say
        if has:
            return bool(source)
        conn.execute("UPDATE lib2_albums SET genres=?, genres_source=? WHERE id=?",
                     (json.dumps(genres), by, int(album_id)))
        return True
    if has and source and source != FROM_ARTIST:
        # a provider matched the album before its first song came in. its word
        # counts over the artist's genres, and when the settings name it
        named = named_order(config)
        if by == FROM_ARTIST or source in named and (by not in named or named.index(source) < named.index(by)):
            genres, by = has, source
    conn.execute("UPDATE lib2_albums SET genres=?, genres_source=?, genres_decided=?,"
                 " updated_at=CURRENT_TIMESTAMP WHERE id=?",
                 (json.dumps(genres), by, json.dumps(genres), int(album_id)))
    return True


def settle(database: Any, file_ids: Iterable[Any], context: Any, config: Any = None) -> int:
    """What an import decided, in the library and in the files it brought.
    Returns how many files were written again. Never raises: the import is
    done, and its file has a genre."""
    try:
        from core.library2 import locks
        decision = context.get("_genre_decided") if isinstance(context, dict) else None
        file_ids = sorted({int(f) for f in file_ids or () if f})
        if not decision or not decision.get("genres") or decision.get("by_song") or not file_ids:
            return 0
        config = _config(config)
        marks = ",".join("?" for _ in file_ids)
        tracks: List[int] = []
        with closing(database._get_connection()) as conn:
            albums: Dict[int, List[int]] = {}
            for track_id, album_id in conn.execute(
                    "SELECT DISTINCT t.id, t.album_id FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
                    f" WHERE f.id IN ({marks}) AND t.album_id IS NOT NULL", file_ids).fetchall():
                albums.setdefault(int(album_id), []).append(int(track_id))
            if not albums:
                return 0
            # songs of one album come in side by side: the first one decides
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            with locks.doing("Import"):
                for album_id, ids in albums.items():
                    if _settle_album(conn, album_id, file_ids, decision, config):
                        tracks += ids
            conn.commit()
        from core.library2.tag_fill import fill_mode
        if not tracks or fill_mode(config) == "off":
            return 0
        return int(_write(database, tracks, file_ids, new_files=True).get("written") or 0)
    except Exception:  # noqa: BLE001
        logger.debug("one genre for an import failed", exc_info=True)
        return 0


def _write(database: Any, track_ids: List[int], file_ids: Optional[Iterable[int]] = None, *,
           new_files: bool = False) -> Dict[str, Any]:
    """the album's genres into these files, exactly: a file with more of them
    is not left alone, as a re-tag would"""
    from core.library2.retag import write_tags
    return write_tags(database, sorted(set(track_ids)), embed_cover=False, protect_hand_tagged=True,
                      file_ids=list(file_ids) if file_ids is not None else None, new_files=new_files,
                      record_changes=True,
                      options={"mode": "overwrite", "cover_art": "skip", "lyrics": "skip",
                               "fields": ["genre"], "exact_genres": True})


# ── a source the settings name answers later ─────────────────────────────────

_MOVED = ("genres_decided IS NOT NULL AND genres_decided<>genres")


def follow(database: Any, config: Any = None, *, limit: int = FOLLOW_BATCH,
           should_stop: Optional[Callable[[], bool]] = None) -> Dict[str, int]:
    """Bring the files of albums whose decided genres changed in the library.

    Only files that still hold what SoulSync wrote. One somebody tagged since,
    a hand-tagged one, one of a locked album or of an album whose genre
    somebody picked keeps its own; one that cannot be written right now is
    asked again on a later pass."""
    from core.library2 import tag_fill
    from core.library2.status import _coerce_tags
    config = _config(config)
    stats = {"albums": 0, "files": 0, "errors": 0}
    if tag_fill.fill_mode(config) == "off":
        return stats
    key = getattr(database, "database_path", None) or id(database)
    last = _follow_resume.pop(key, 0)
    with closing(database._get_connection()) as conn:
        # nearly always empty: no pass reads the albums to find that out
        conn.execute(f"CREATE INDEX IF NOT EXISTS idx_lib2_albums_genres_moved ON lib2_albums(id) WHERE {_MOVED}")
        tag_fill.ensure_schema(conn)
        conn.commit()
        albums = conn.execute(f"SELECT id, genres, genres_decided FROM lib2_albums WHERE {_MOVED} AND id>?"
                              " ORDER BY id LIMIT ?", (last, int(limit))).fetchall()
    batch = tag_fill.now_batch("genre")
    for album_id, genres, decided in albums:
        if should_stop and should_stop():
            break
        last = int(album_id)
        if not genre_names(genres):
            continue        # taken back from a provider: the next one decides
        with closing(database._get_connection()) as conn:
            files = conn.execute(
                "SELECT f.id, f.path, f.track_id, f.tags_json, t.album_id, a.primary_artist_id"
                " FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
                " JOIN lib2_albums a ON a.id=t.album_id WHERE t.album_id=?"
                " AND COALESCE(f.file_state,'active')<>'deleted'", (last,)).fetchall()
            files = [dict(zip(("id", "path", "track_id", "tags", "album_id", "primary_artist_id"), f, strict=True))
                     for f in files]
            files = [f for f in files if same_genres(_coerce_tags(f["tags"]).get("genre"), decided)]
            # a genre somebody picked goes into the files when they write it
            kept = bool(files) and (tag_fill.kept_by_hand(conn, files[0]) or chosen_by_hand(conn, last))
        later = False
        for file in [] if kept else files:
            plan = tag_fill.path_to_write(database, file["path"], config)
            if plan.get("skip"):
                later = later or plan["skip"] in ("missing", "in_progress")
                continue
            out = _write(database, [int(file["track_id"])], [int(file["id"])])
            if out.get("failed"):
                later, stats["errors"] = True, stats["errors"] + 1
                continue
            change = next(iter(out.get("changes") or []), None)
            if change and change.get("fields"):
                stats["files"] += 1
                tag_fill.record_written(database, change, batch_id=batch, source="genre", track_id=file["track_id"],
                                        album_id=last)
        if later:
            continue
        with closing(database._get_connection()) as conn:
            conn.execute("UPDATE lib2_albums SET genres_decided=? WHERE id=? AND genres=?", (genres, last, genres))
            conn.commit()
        stats["albums"] += 1
    if len(albums) >= limit:
        _follow_resume[key] = last
    if stats["files"]:
        logger.info("One genre per album: %s file(s) of %s album(s) follow their genre source",
                    stats["files"], stats["albums"])
    return stats


# ── the Tools page's One Genre per Album ─────────────────────────────────────

def put(database: Any, album_id: int, track_ids: List[int], genres: List[str], by: Optional[str]) -> Dict[str, Any]:
    """The album's one genre, in the library and in its files. Returns the
    writer's stats plus ``library``: what the album said before, for the undo"""
    with closing(database._get_connection()) as conn:
        album = album_row(conn, album_id)
        if album is None:
            return {"error": "Album no longer exists"}
        conn.execute("UPDATE lib2_albums SET genres=?, genres_source=?, genres_decided=?,"
                     " updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (json.dumps(genres), by, json.dumps(genres), int(album_id)))
        conn.commit()
    before = {"album_id": int(album_id), "genres": album["genres"], "genres_source": album["source"],
              "genres_decided": album["decided"]}
    stats = _write(database, track_ids) if track_ids else {}
    if stats.get("failed") and not stats.get("written"):
        # not one file could be written: the library doesn't go ahead alone
        take_back(database, before)
        return {**stats, "error": ((stats.get("errors") or [{}])[0]).get("error") or "The files could not be written"}
    return {**stats, "library": before}


def take_back(database: Any, before: Dict[str, Any]) -> None:
    """the album's genres as they were"""
    with closing(database._get_connection()) as conn:
        conn.execute("UPDATE lib2_albums SET genres=COALESCE(?,'[]'), genres_source=?, genres_decided=?,"
                     " updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (before.get("genres"), before.get("genres_source"), before.get("genres_decided"),
                      int(before["album_id"])))
        conn.commit()


__all__ = ["album_row", "chosen_by_hand", "follow", "genre_names", "put", "same_genres", "settle", "take_back"]
