"""songs of a playlist that stay out of the library until one is saved (#3121).

for a mix that changes every week, or a playlist you only want to try: with
"keep out of the library" on, what it downloads goes into a folder of its own
beside the databases, not into the music folder. there's no library row for it,
so no list, no statistics and no media server knows it. in the player and in
music apps it plays like any song that isn't here (api/player_missing.py), and
this one is found first.

a song comes into the library when it's liked, added by hand, or wished for by
anything else: then its file goes through the normal import, with what the
download knew about it, instead of being downloaded again.

one that left all such playlists goes a day later. so does one the library has
by now. only files this module put there are ever deleted: each has its row.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.library2.same_songs import alike, title_key
from utils.logging_config import get_logger

logger = get_logger("playlists.apart")

#: the playlist's own switch (mirrored_playlists), and what says so on a wish
ON = "kept_apart"
#: on a download's track_info: file it here
KEY = "_kept_apart"
GRACE_SECONDS = 24 * 3600
#: the library has it now, and a queue somewhere still plays this copy
SAVED_SECONDS = 6 * 3600
ROUND_SECONDS = 3600
FOLDER_ENV = "SOULSYNC_FLOWS_DIR"

_deps: Dict[str, Any] = {}
_queue: List[Tuple[Any, int]] = []
_queue_lock = threading.Lock()
_saving: set = set()
#: the normal import wouldn't take these since the start: then the usual download is the way
_refused: set = set()
_worker: Optional[threading.Thread] = None
_keeper: Optional[threading.Thread] = None


def configure(*, importer) -> None:
    """``importer(context_key, context, path)``: the normal import"""
    _deps["importer"] = importer


def ensure_tables(cursor) -> None:
    columns = {r[1] for r in cursor.execute("PRAGMA table_info(mirrored_playlists)").fetchall()}
    if columns and ON not in columns:
        cursor.execute(f"ALTER TABLE mirrored_playlists ADD COLUMN {ON} INTEGER NOT NULL DEFAULT 0")
    # ``owner`` and not profile_id: a deleted profile's rows have to stay until
    # their files are gone (sweep)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS apart_songs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner INTEGER NOT NULL,
            source_id TEXT,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            album TEXT,
            title_key TEXT NOT NULL,
            duration_ms INTEGER,
            explicit INTEGER NOT NULL DEFAULT 0,
            image_url TEXT,
            path TEXT NOT NULL,
            size INTEGER,
            context TEXT NOT NULL,
            added_at REAL NOT NULL,
            left_at REAL,
            saved_at REAL
        )""")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_apart_songs_title ON apart_songs (owner, title_key)")


def folder(db: Any) -> Path:
    """where the files are. never inside the music folder: a media server would scan it"""
    named = os.environ.get(FOLDER_ENV, "").strip()
    return Path(named) if named else Path(str(db.database_path)).resolve().parent / "_flows"


# ── which playlists ──────────────────────────────────────────────────────

def refusal(playlist: Mapping[str, Any]) -> Optional[str]:
    """why this playlist can't be kept out of the library, or None"""
    from core.playlists import user_playlists as up
    if playlist.get("is_request_list"):
        return "A request list is for getting songs into the library"
    if up.is_liked_playlist(dict(playlist)):
        return "Liked Songs are always in the library"
    if playlist.get("organize_by_playlist"):
        return "Turn off the playlist's own folder first: its songs are linked from the library"
    return None


def _any_on(conn) -> bool:
    try:
        return conn.execute(f"SELECT 1 FROM mirrored_playlists WHERE {ON} = 1 LIMIT 1").fetchone() is not None
    except Exception:  # noqa: BLE001 - a database without the column has none
        return False


def any_kept(conn, owner: int) -> bool:
    """does this profile have such songs"""
    try:
        return conn.execute("SELECT 1 FROM apart_songs WHERE owner = ? LIMIT 1", (int(owner),)).fetchone() is not None
    except Exception:  # noqa: BLE001
        return False


def _info(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def playlist_for(db: Any, owner: int, ref: Any, *, name: Any = None, source: Any = None) -> Optional[int]:
    """the playlist behind ``ref`` when it's kept apart"""
    if ref in (None, "", "wishlist"):
        return None
    with db._get_connection() as conn:
        if not _any_on(conn):
            return None
    playlist = db.resolve_mirrored_playlist_assignment(ref, name, int(owner or 1), source=source or None)
    return int(playlist["id"]) if playlist and playlist.get(ON) and refusal(playlist) is None else None


# ── a wish ───────────────────────────────────────────────────────────────

def of_a_wish(db: Any, owner: int, source_info: Any) -> Optional[int]:
    """the playlist a new wish is for, when that one is kept apart"""
    info = _info(source_info)
    return playlist_for(db, owner, info.get("playlist_id"), name=info.get("playlist_name"), source=info.get("source"))


def is_apart(source_info: Any) -> bool:
    """a wish for such a playlist alone: nobody asked for it in the library"""
    return bool(_info(source_info).get(ON))


def kept(db: Any, owner: int, track: Any) -> bool:
    """the profile has this one already, out of the library"""
    return isinstance(track, dict) and find(db, owner, _of_track(track)) is not None


def without_mark(source_info: Any) -> Dict[str, Any]:
    return {k: v for k, v in _info(source_info).items() if k != ON}


def wished(db: Any, owner: int, track: Mapping[str, Any], source_info: Any) -> None:
    """a song was wished for. one that is kept apart comes into the library now"""
    if is_apart(source_info) or _info(source_info).get("upgrade_check"):
        return
    try:
        with db._get_connection() as conn:
            if not any_kept(conn, owner):
                return
        found = find(db, owner, _of_track(track))
        if found:
            save(db, [found["id"]])
    except Exception:  # noqa: BLE001 - the wish is there, and downloads it
        logger.exception("couldn't bring a song into the library")


def liked(db: Any, owner: int, tracks: Iterable[Any]) -> None:
    """hearts: the ones that are kept apart come into the library"""
    try:
        found = find_each(db, owner, [_of_track(t) for t in tracks if isinstance(t, dict)])
        save(db, [r["id"] for r in found if r])
    except Exception:  # noqa: BLE001 - the heart is what was asked for
        logger.exception("couldn't bring a liked song into the library")


def _settle(db: Any, owner: int, source_id: str) -> None:
    """the wishes for such playlists are done. one for the library stays"""
    if not source_id:
        return
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT id, source_info FROM wishlist_tracks WHERE profile_id = ? AND "
            "(spotify_track_id = ? OR (spotify_track_id >= ? AND spotify_track_id < ?))",
            (int(owner), source_id, f"{source_id}::", f"{source_id}:;")).fetchall()
        done = [r[0] for r in rows if is_apart(r[1])]
        conn.executemany("DELETE FROM wishlist_tracks WHERE id = ?", [(i,) for i in done])
        conn.commit()


def _wanted_here(db: Any, owner: int, source_id: str) -> bool:
    """is the same song wished for by anything else"""
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT source_info FROM wishlist_tracks WHERE profile_id = ? AND "
            "(spotify_track_id = ? OR (spotify_track_id >= ? AND spotify_track_id < ?))",
            (int(owner), source_id, f"{source_id}::", f"{source_id}:;")).fetchall() if source_id else ()
    return any(not is_apart(r[0]) for r in rows)


class Batch:
    """what one download run has to know: which of its songs go apart, and
    which are there already"""

    def __init__(self, db: Any, owner: int, playlist: Optional[int]):
        self.db, self.owner, self.playlist = db, int(owner or 1), playlist

    def _apart(self, track: Mapping[str, Any]) -> bool:
        return self.playlist is not None or is_apart(track.get("source_info"))

    def here(self, track: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        """the song that's kept already. one that was asked for in the library
        is on its way there then"""
        song = _of_track(track)
        found = find(self.db, self.owner, song)
        if found and self._apart(track):
            _settle(self.db, self.owner, song["id"])
        elif found:
            if found["id"] in _refused:
                return None
            save(self.db, [found["id"]])
        return found

    def mark(self, track: Dict[str, Any]) -> None:
        if self._apart(track):
            track[KEY] = True


def for_batch(db: Any, owner: Any, *, ref: Any = None, name: Any = None, source: Any = None) -> Optional[Batch]:
    """None: nothing is kept apart for this profile"""
    try:
        owner = int(owner or 1)
        with db._get_connection() as conn:
            on, kept = _any_on(conn), any_kept(conn, owner)
        if not on and not kept:
            return None
        return Batch(db, owner, playlist_for(db, owner, ref, name=name, source=source) if on else None)
    except Exception as exc:  # noqa: BLE001 - downloads go on as they always did
        # its words alone: whoever keeps the error itself keeps the run's search results
        logger.error(f"couldn't look for playlists kept out of the library: {exc!r}")
        return None


# ── a finished download ──────────────────────────────────────────────────

def _of_track(track: Mapping[str, Any]) -> Dict[str, Any]:
    """a provider's track, or a playlist's row, as this module looks for it"""
    from core.wishlist.library_match import artist_names
    album = track.get("album")
    names = artist_names(track.get("artists")) if track.get("artists") else []
    return {"id": str(track.get("id") or track.get("spotify_track_id") or "").split("::", 1)[0],
            "title": str(track.get("name") or track.get("title") or track.get("track_name") or ""),
            "artist": ", ".join(names) or str(track.get("artist") or track.get("artist_name") or ""),
            "album": str((album.get("name") if isinstance(album, dict) else album) or track.get("album_name") or ""),
            "duration_ms": int(track.get("duration_ms") or 0)}


def goes_apart(context: Mapping[str, Any]) -> bool:
    track = context.get("track_info")
    return isinstance(track, dict) and bool(track.get(KEY))


def _picture(track: Mapping[str, Any]) -> Optional[str]:
    album = track.get("album")
    for url in (track.get("image_url"), *((i.get("url") for i in album.get("images") or () if isinstance(i, dict))
                                          if isinstance(album, dict) else ())):
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            return url
    return None


def take_in(db: Any, context: Dict[str, Any], path: str) -> Optional[str]:
    """files a checked download here instead of in the library. None: it's
    wanted in the library too by now, and goes there"""
    from core.imports.context import get_import_clean_artist, get_import_clean_title
    from core.imports.file_ops import safe_move_file
    from core.imports.paths import import_profile_id, sanitize_filename
    from core.imports.quarantine import serialize_quarantine_context
    from core.wishlist.stored import slim_track
    track = context.get("track_info") or {}
    owner = int(import_profile_id(context) or context.get("profile_id") or 1)
    song = _of_track(track)
    if _wanted_here(db, owner, song["id"]):
        return None
    song["title"] = song["title"] or get_import_clean_title(context, default=Path(path).stem)
    song["artist"] = song["artist"] or get_import_clean_artist(context)
    into = folder(db) / str(owner)
    into.mkdir(parents=True, exist_ok=True)
    name = sanitize_filename(f"{song['artist']} - {song['title']}")[:150].strip(" .") or "song"
    ending = Path(path).suffix.lower()
    target, n = into / f"{name}{ending}", 2
    while target.exists():
        target, n = into / f"{name} ({n}){ending}", n + 1
    before = find(db, owner, song)
    facts = serialize_quarantine_context(context)
    slim_track(facts.get("track_info"))
    # the row first: a file without one would lie here for good
    with db._get_connection() as conn:
        ident = conn.execute(
            "INSERT INTO apart_songs (owner, source_id, title, artist, album, title_key, duration_ms, explicit, image_url, "
            "path, size, context, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (owner, song["id"], song["title"], song["artist"], song["album"], title_key(song["title"]),
             song["duration_ms"], int(bool(track.get("explicit"))), _picture(track), f"{owner}/{target.name}", os.path.getsize(path),
             json.dumps(facts), time.time())).lastrowid
        conn.commit()
    try:
        safe_move_file(path, target)
    except BaseException:
        with db._get_connection() as conn:
            conn.execute("DELETE FROM apart_songs WHERE id = ?", (ident,))
            conn.commit()
        raise
    if before:
        _remove(db, before)      # the same song again: the new file is the one
    _settle(db, owner, song["id"])
    logger.info("kept out of the library: %s", target.name)
    return str(target)


# ── finding one ──────────────────────────────────────────────────────────

_FIELDS = "id, owner, source_id, title, artist, album, duration_ms, explicit, image_url, path, size, left_at, saved_at"
_KEPT = "owner = ? AND saved_at IS NULL"


def _row(r: Any, base: Path) -> Dict[str, Any]:
    out = dict(zip([f.strip() for f in _FIELDS.split(",")], tuple(r), strict=True))
    # kept without the folder: a server that moves takes its songs along
    return {**out, "path": str(base / out["path"])}


def _rows(db: Any, conn, where: str, args: Iterable[Any]) -> List[Dict[str, Any]]:
    base = folder(db)
    return [_row(r, base) for r in conn.execute(f"SELECT {_FIELDS} FROM apart_songs WHERE {where} ORDER BY id DESC",  # noqa: S608
                                          tuple(args)).fetchall()]


def _fits(row: Mapping[str, Any], song: Mapping[str, Any]) -> bool:
    if song.get("id") and str(song["id"]) == str(row["source_id"] or ""):
        return True
    return alike(row, song)


def find_each(db: Any, owner: int, songs: List[Mapping[str, Any]], *, clean: bool = False,
              saved: bool = False) -> List[Optional[Dict[str, Any]]]:
    """the kept song for each of ``songs`` ({title, artist, album, duration_ms,
    id}), or None. a file that is gone isn't one. ``saved``: one that went into
    the library a moment ago too, for whoever is playing it"""
    with db._get_connection() as conn:
        if not songs or not any_kept(conn, owner):
            return [None] * len(songs)
        rows = _rows(db, conn, ("owner = ?" if saved else _KEPT) + (" AND explicit = 0" if clean else ""), (int(owner),))
    by_title: Dict[str, List[Dict[str, Any]]] = {}
    by_id = {str(r["source_id"]): r for r in rows if r["source_id"]}
    for r in rows:
        by_title.setdefault(title_key(r["title"]), []).append(r)
    out: List[Optional[Dict[str, Any]]] = []
    for song in songs:
        near = by_title.get(title_key(song.get("title")), [])
        first = by_id.get(str(song.get("id") or ""))
        out.append(next((r for r in ([first] if first else []) + near if _fits(r, song) and os.path.isfile(r["path"])), None))
    return out


def find(db: Any, owner: int, song: Mapping[str, Any], *, clean: bool = False, saved: bool = False) -> Optional[Dict[str, Any]]:
    return find_each(db, owner, [song], clean=clean, saved=saved)[0]


def one(db: Any, owner: int, ident: Any, *, clean: bool = False) -> Optional[Dict[str, Any]]:
    """by its number. somebody else's isn't there"""
    if not str(ident).isdigit():
        return None
    with db._get_connection() as conn:
        rows = _rows(db, conn, "id = ? AND owner = ?" + (" AND explicit = 0" if clean else ""), (int(ident), int(owner)))
    return rows[0] if rows and os.path.isfile(rows[0]["path"]) else None


def mark(db: Any, owner: int, songs: List[Dict[str, Any]], *, clean: bool = False) -> None:
    """says on the songs of a list that aren't here which are kept apart: ``apart``, its number"""
    for song, found in zip(songs, find_each(db, owner, songs, clean=clean), strict=True):
        if found:
            song["apart"] = found["id"]


def _songs_of(conn, where: str, args: Iterable[Any]) -> List[Dict[str, Any]]:
    """the songs of such playlists by every name and number they have"""
    out = []
    for title, artist, album, ms, source_id, extra in conn.execute(
            "SELECT t.track_name, t.artist_name, t.album_name, t.duration_ms, t.source_track_id, t.extra_data "
            f"FROM mirrored_playlist_tracks t JOIN mirrored_playlists p ON p.id = t.playlist_id WHERE {where}",  # noqa: S608
            tuple(args)).fetchall():
        out.append({"id": str(source_id or ""), "title": title or "", "artist": artist or "", "album": album or "",
                    "duration_ms": int(ms or 0)})
        matched = _info(extra).get("matched_data") if extra else None
        if isinstance(matched, dict):
            out.append(_of_track(matched))
    return out


def _among(rows: List[Dict[str, Any]], songs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """the kept songs that are one of ``songs``"""
    ids = {s["id"] for s in songs if s["id"]}
    by_title: Dict[str, List[Dict[str, Any]]] = {}
    for s in songs:
        by_title.setdefault(title_key(s["title"]), []).append(s)
    return [r for r in rows if str(r["source_id"] or "") in ids
            or any(alike(r, s) for s in by_title.get(title_key(r["title"]), ()))]


def among_rows(db: Any, owner: int, tracks: List[Mapping[str, Any]]) -> List[bool]:
    """for each row of a mirrored playlist: is it kept here. by the names of its
    source first, then by those it was matched to"""
    songs = [{"id": t.get("source_track_id"), "title": t.get("track_name"), "artist": t.get("artist_name"),
              "album": t.get("album_name"), "duration_ms": int(t.get("duration_ms") or 0)} for t in tracks]
    found = [bool(f) for f in find_each(db, owner, songs)]
    matched = [_info(t.get("extra_data")).get("matched_data") if not hit else None
               for t, hit in zip(tracks, found, strict=True)]
    asked = [i for i, m in enumerate(matched) if isinstance(m, dict)]
    for i, f in zip(asked, find_each(db, owner, [_of_track(matched[i]) for i in asked]), strict=True):
        found[i] = bool(f)
    return found


def of_playlist(db: Any, playlist: Mapping[str, Any]) -> List[Dict[str, Any]]:
    with db._get_connection() as conn:
        owner = int(playlist.get("profile_id") or 1)
        if not any_kept(conn, owner):
            return []
        rows = _rows(db, conn, _KEPT, (owner,))
        return _among(rows, _songs_of(conn, "p.id = ?", (int(playlist["id"]),)))


# ── playing one ──────────────────────────────────────────────────────────

def is_ours(key: Any) -> bool:
    return _key(key) is not None


def _key(key: Any) -> Optional[Tuple[int, bool, int]]:
    import re
    m = re.fullmatch(r"a(\d{1,15})(m?)(?:k(\d{2,3}))?", str(key or ""))
    return (int(m.group(1)), bool(m.group(2)), int(m.group(3) or 0)) if m else None


def _converted(path: str, mp4: bool, kbps: int):
    """what a browser gets instead of the file, or None for the file"""
    from core.player import song_convert as SC
    if not SC.available():
        return None
    small = SC.look_smaller(path, kbps) if kbps else None
    if small is not None and small.plan.needed:
        return small
    whole = SC.look(path, mp4)
    return whole if whole.plan.needed else None


def offer(db: Any, owner: int, song: Mapping[str, Any], *, asked: Any = None, clean: bool = False,
          mp4: bool = False, kbps: int = 0) -> Optional[Dict[str, Any]]:
    """how the kept file of ``song`` plays, or None. ``asked``: its number, picked in a list"""
    row = (one(db, owner, asked, clean=clean) if asked else None) or find(db, owner, song, clean=clean)
    if not row:
        return None
    from core.player import song_convert as SC
    from core.player.sources.music import audio_mime
    song_ = _converted(row["path"], mp4, kbps)
    if song_:
        SC.kick(song_)
    return {"key": f"a{row['id']}{'m' if mp4 else ''}{f'k{int(kbps)}' if kbps else ''}", "clip": False, "service": None,
            "apart": row["id"], "seconds": round(row["duration_ms"] / 1000) if row["duration_ms"] else None,
            "image_url": row["image_url"], "mime": song_.plan.mime if song_ else audio_mime(row["path"])}


def sound(db: Any, owner: int, key: str, *, clean: bool = False) -> Optional[Tuple[str, str]]:
    """the file to send and its type, or None"""
    parts = _key(key)
    row = one(db, owner, parts[0], clean=clean) if parts else None
    if not row:
        return None
    from core.player import song_convert as SC
    from core.player.sources.music import audio_mime
    song = _converted(row["path"], parts[1], parts[2])
    if song:
        try:
            return str(SC.ready_path(song)), song.plan.mime
        except SC.Failed:
            logger.warning("couldn't convert %s, it goes as it is", os.path.basename(row["path"]))
    return row["path"], audio_mime(row["path"])


# ── into the library ─────────────────────────────────────────────────────

def save(db: Any, idents: Iterable[int]) -> int:
    """these come into the library, one after the other in the background"""
    global _worker
    with _queue_lock:
        new = [int(i) for i in idents if int(i) not in _saving]
        _saving.update(new)
        _queue.extend((db, i) for i in new)
        if new and (_worker is None or not _worker.is_alive()):
            _worker = threading.Thread(target=_work, daemon=True, name="ApartSongs")
            _worker.start()
    return len(new)


def _work() -> None:
    while True:
        with _queue_lock:
            if not _queue:
                return
            db, ident = _queue.pop(0)
        try:
            import_one(db, ident)
        except Exception:  # noqa: BLE001 - the song stays where it is, and can be added again
            logger.exception("couldn't bring song %s into the library", ident)
        finally:
            with _queue_lock:
                _saving.discard(ident)


def _for_library(context: Dict[str, Any]) -> Dict[str, Any]:
    """the download's own facts, as a song somebody picked. not as the
    playlist's: a rotating one would delete it again"""
    track = dict(context.get("track_info") or {})
    for key in (KEY, "_dl_origin", "_dl_origin_context", "_playlist_name", "_playlist_folder_mode", "source_info"):
        track.pop(key, None)
    context = {**context, "track_info": track, "_skip_quarantine_check": "all"}
    for key in ("task_id", "batch_id", "_owning_batch_id", "_final_path", "_simple_download_completed",
                "_pipeline_import_succeeded"):
        context.pop(key, None)
    return context


def import_one(db: Any, ident: int) -> bool:
    """through the normal import, with a copy: whoever is listening goes on,
    and when it fails nothing is lost"""
    importer = _deps.get("importer")
    with db._get_connection() as conn:
        rows = _rows(db, conn, "id = ?", (int(ident),))
        raw = conn.execute("SELECT context FROM apart_songs WHERE id = ?", (int(ident),)).fetchone()
    if not rows or importer is None or rows[0]["saved_at"] is not None:
        return False
    row = rows[0]
    room = folder(db) / ".saving" / str(row["id"])
    room.mkdir(parents=True, exist_ok=True)
    copy = room / Path(row["path"]).name
    try:
        shutil.copy2(row["path"], copy)
        context = _for_library(json.loads(raw[0]))
        importer(f"apart_{row['id']}_{int(time.time())}", context, str(copy))
        if not context.get("_pipeline_import_succeeded"):
            _refused.add(row["id"])
            logger.warning("%s didn't get into the library, it stays apart", row["title"])
            return False
    finally:
        shutil.rmtree(room, ignore_errors=True)
    _saved(db, [row["id"]])
    logger.info("from a playlist into the library: %s - %s", row["artist"], row["title"])
    return True


# ── leaving ──────────────────────────────────────────────────────────────

def _saved(db: Any, idents: Iterable[int], now: Optional[float] = None) -> None:
    with db._get_connection() as conn:
        conn.executemany("UPDATE apart_songs SET saved_at = ? WHERE id = ? AND saved_at IS NULL",
                         [(time.time() if now is None else now, int(i)) for i in idents])
        conn.commit()


def _remove(db: Any, row: Mapping[str, Any]) -> bool:
    """the file, then its row. one that is playing on windows can't go yet:
    the next round tries again"""
    path = Path(row["path"])
    try:
        path.resolve().relative_to(folder(db).resolve())
    except ValueError:
        logger.warning("%s isn't in the folder for these songs any more, it stays", path.name)
    else:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.info("%s can't be deleted yet: %s", path.name, exc)
            return False
    with db._get_connection() as conn:
        conn.execute("DELETE FROM apart_songs WHERE id = ?", (int(row["id"]),))
        conn.commit()
    return True


def sweep(db: Any, now: Optional[float] = None) -> Dict[str, int]:
    """one round: a song that left every such playlist goes after a day, and
    one the library has now after a few hours"""
    from core.library2.same_songs import owned_among
    now = time.time() if now is None else now
    out = {"left": 0, "removed": 0, "owned": 0}
    if not folder(db).is_dir():
        return out      # not mounted right now is not "everything is gone"
    with db._get_connection() as conn:
        rows = _rows(db, conn, "1 = 1", ())
        by_owner: Dict[int, List[Dict[str, Any]]] = {}
        for r in rows:
            if r["saved_at"] is None:
                by_owner.setdefault(int(r["owner"]), []).append(r)
        stays, owned = {r["id"] for r in rows if r["saved_at"] is not None}, set()
        for owner, mine in by_owner.items():
            stays |= {r["id"] for r in _among(mine, _songs_of(conn, f"p.profile_id = ? AND p.{ON} = 1", (owner,)))}
            owned |= {mine[n]["id"] for n in owned_among(conn, mine)} if _shares_the_library(db, owner) else set()
        back = [(r["id"],) for r in rows if r["id"] in stays and r["left_at"] is not None]
        gone = [(now, r["id"]) for r in rows if r["id"] not in stays and r["left_at"] is None]
        conn.executemany("UPDATE apart_songs SET left_at = NULL WHERE id = ?", back)
        conn.executemany("UPDATE apart_songs SET left_at = ? WHERE id = ?", gone)
        conn.commit()
    _saved(db, owned, now)
    out["left"], out["owned"] = len(gone), len(owned)
    for r in rows:
        if r["id"] in _saving:
            continue
        late = r["id"] not in stays and r["left_at"] is not None and now - float(r["left_at"]) >= GRACE_SECONDS
        done = r["saved_at"] is not None and now - float(r["saved_at"]) >= SAVED_SECONDS
        if (late or done or not os.path.isfile(r["path"])) and _remove(db, r):
            out["removed"] += 1
    return out


def _shares_the_library(db: Any, owner: int) -> bool:
    """a profile with a library of its own doesn't have what's in the shared one"""
    from core.library_scope import library_scope_for_profile
    try:
        scope = library_scope_for_profile(owner)
        return type(scope) is str and scope == "shared"     # and not only a part of it (#2652)
    except Exception:  # noqa: BLE001 - can't tell: then nothing goes for that reason
        return False


def start_keeper() -> None:
    global _keeper
    if os.environ.get("PYTEST_CURRENT_TEST") or _keeper is not None:
        return
    from database.music_database import get_database

    def keep():
        while True:
            try:
                db = get_database()
                with db._get_connection() as conn:
                    busy = conn.execute("SELECT 1 FROM apart_songs LIMIT 1").fetchone() is not None
                if busy:
                    sweep(db)
            except Exception:  # noqa: BLE001 - the next round tries again
                logger.exception("songs kept out of the library: round failed")
            time.sleep(ROUND_SECONDS)
    _keeper = threading.Thread(target=keep, daemon=True, name="ApartKeeper")
    _keeper.start()


# ── the switch ───────────────────────────────────────────────────────────

def turned(db: Any, playlist: Mapping[str, Any], on: bool) -> int:
    """the switch was changed. off: its songs come into the library, and what
    it still waits for goes there too. returns how many come"""
    if on:
        return 0
    owner = int(playlist.get("profile_id") or 1)
    with db._get_connection() as conn:
        waiting = [(r[0], _info(r[1])) for r in conn.execute(
            "SELECT id, source_info FROM wishlist_tracks WHERE profile_id = ? AND source_info LIKE ?",
            (owner, f'%"{ON}"%')).fetchall()]
        conn.executemany("UPDATE wishlist_tracks SET source_info = ? WHERE id = ?",
                         [(json.dumps(without_mark(info)), i) for i, info in waiting if info.get(ON) == int(playlist["id"])])
        conn.commit()
    return save(db, [r["id"] for r in of_playlist(db, playlist)])


def about(db: Any, playlist: Mapping[str, Any]) -> Dict[str, Any]:
    rows = of_playlist(db, playlist)
    return {"on": bool(playlist.get(ON)), "refused": refusal(playlist), "songs": len(rows),
            "bytes": sum(int(r["size"] or 0) for r in rows)}


def _reset_for_tests() -> None:
    with _queue_lock:
        _queue.clear()
        _saving.clear()
        _refused.clear()


__all__ = ["ON", "KEY", "GRACE_SECONDS", "configure", "ensure_tables", "folder", "refusal", "playlist_for", "any_kept", "of_a_wish",
           "is_apart", "without_mark", "kept", "wished", "liked", "for_batch", "goes_apart", "take_in", "find", "find_each", "one", "mark",
           "of_playlist", "is_ours", "offer", "sound", "save", "import_one", "sweep", "start_keeper", "turned", "about"]
