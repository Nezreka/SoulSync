"""what finished imports left in the import folder (#3159).

"clear finished folders" acts when an import ends, so whatever was finished
before it was switched on stays in the import folder for good. this goes over
those folders again. what the history says only picks the folders: every song
is judged by itself, against the library as it is now, and only one the
library has on the same release, in a file that opens, runs as long and is at
least as good, may go. whatever can't be proved stays, and says why.

nothing is deleted from a list made earlier. ``clear`` judges each picked song
once more right before it goes.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.library2.artist_lookup import artist_ids_named
from core.library2.sql_util import owner_clause
from core.text.normalize import normalize_for_comparison
from utils.logging_config import get_logger

logger = get_logger("imports.finished_cleanup")

# why a song stays. the page has the words for them
UNREADABLE = "unreadable"        # the staged file doesn't open
UNKNOWN = "unknown"              # nothing in the library is provably this song
OTHER_RELEASE = "other_release"  # the library has it on another release only
UNCLEAR = "unclear"              # more than one song in the library could be it
IN_USE = "in_use"                # the library plays this very file
GONE = "gone"                    # the library lists it, its file isn't there
BROKEN = "broken"                # the library's file doesn't open or is cut off
LENGTH = "length"                # not the same length as the library's file
BETTER = "better"                # better than the file the library has
FAILED = "failed"                # it should have gone and couldn't be deleted
NOT_PICKED = "not_picked"        # left out by whoever cleaned up

# two rips of one recording differ by the silence around it. a cut off file
# or a live take differs by more
LENGTH_SLACK_MS = 3000

_COPIES = (
    "SELECT t.id, t.title, t.track_number, al.title AS album_title, f.path"
    " FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id"
    " JOIN lib2_track_files f ON f.track_id = t.id"
    " AND COALESCE(f.file_state,'active') = 'active'"
)


def _same_release(one: Any, other: Any) -> bool:
    from core.imports.library_check import _same_release as same
    return same(str(one or ""), str(other or ""))


def _tags(path: str) -> Dict[str, Any]:
    from core.auto_import_worker import _read_file_tags
    return _read_file_tags(path)


def _probe(path: str) -> Any:
    from core.imports.file_ops import probe_audio_quality
    try:
        return probe_audio_quality(path)
    except Exception as exc:  # noqa: BLE001 - a file that can't be read is an answer too
        logger.debug("could not read the quality of %s: %s", path, exc)
        return None


def _inside(path: str, folder: str) -> bool:
    try:
        root = os.path.realpath(folder)
        return bool(folder) and os.path.commonpath([root, os.path.realpath(path)]) == root
    except (ValueError, OSError):  # another drive
        return False


def _on_disk(path: str, config: Any, staging: str) -> Optional[str]:
    """where a library path is on this machine, or None. never a guess: a
    file that only looks like it proves nothing. the resolver also looks
    through the downloads, and what lies there is no library copy."""
    if not path:
        return None
    if os.path.isfile(path):
        return path
    from core.imports.paths import docker_resolve_path
    from core.library.path_resolver import resolve_library_file_path
    found = resolve_library_file_path(path, config_manager=config, allow_fuzzy=False)
    if not found:
        return None
    downloads = docker_resolve_path(config.get("soulseek.download_path", "./downloads"))
    return None if _inside(found, staging) or _inside(found, downloads) else found


def _opens(path: str) -> bool:
    from core.imports.file_integrity import check_audio_integrity
    return bool(check_audio_integrity(path).ok)


def _quality(quality: Any) -> Optional[Dict[str, Any]]:
    if quality is None:
        return None
    return {"format": str(quality.format or "").upper(), "bitrate": quality.bitrate,
            "sample_rate": quality.sample_rate, "bit_depth": quality.bit_depth}


def sounds_better(mine: Any, theirs: Any, profile: Dict[str, Any]) -> bool:
    """whether the staged file is worth keeping over the library's. the quality
    profile decides what an import takes. here a file goes for good, so the
    plain facts count too: a lossless original stays when the library only has
    a lossy copy made from it, also for somebody whose profile wants mp3s."""
    from core.imports.quality_replace import _LOSSY, is_quality_gain, is_small_lossy_gain
    if is_quality_gain(theirs, mine, profile):
        return True
    new, old = str(mine.format or "").lower(), str(theirs.format or "").lower()
    if (new in _LOSSY) != (old in _LOSSY):
        return old in _LOSSY
    if new in _LOSSY:
        return (new == old and (mine.bitrate or 0) > (theirs.bitrate or 0)
                and not is_small_lossy_gain(theirs, mine))
    return ((mine.bit_depth or 0) > (theirs.bit_depth or 0)
            or (mine.sample_rate or 0) > (theirs.sample_rate or 0))


def _copies(conn: Any, scope: Any, where: str, params: Iterable[Any]) -> List[Dict[str, Any]]:
    owner = owner_clause(scope, column="f.owner_profile_id")
    rows = conn.execute(f"{_COPIES}{owner} WHERE {where} ORDER BY f.is_primary DESC, f.id",
                        tuple(params)).fetchall()
    return [dict(row) for row in rows]


def _by_id(conn: Any, scope: Any, tags: Dict[str, Any]) -> List[Dict[str, Any]]:
    """library files whose song carries an id this file carries."""
    from core.discovery.isrc_match import clean_isrc
    found: List[Dict[str, Any]] = []
    isrc = str(tags.get("isrc") or "").strip().upper()
    if isrc:
        spellings = sorted({isrc, clean_isrc(isrc) or isrc})
        found += _copies(conn, scope, f"t.isrc IN ({','.join('?' * len(spellings))})", spellings)
    mbid = str(tags.get("mbid") or "").strip().lower()
    if mbid:
        found += _copies(conn, scope, "t.musicbrainz_id = ?", (mbid,))
    return found


def _by_record(conn: Any, scope: Any, artist: str, album: str,
               match: Dict[str, Any]) -> List[Dict[str, Any]]:
    """library files at the place the import gave this file: that artist's
    album of that name, with that song at that number."""
    title = normalize_for_comparison(str(match.get("track_name") or ""))
    number = match.get("track_number")
    if not (artist and album and title and number):
        return []
    ids = artist_ids_named(conn, artist)
    if not ids:
        return []
    albums = [row[0] for row in conn.execute(
        f"SELECT id, title FROM lib2_albums WHERE primary_artist_id IN ({','.join('?' * len(ids))})",
        ids).fetchall() if _same_release(row[1], album)]
    if not albums:
        return []
    return [row for row in _copies(conn, scope, f"t.album_id IN ({','.join('?' * len(albums))})"
                                   " AND t.track_number = ?", (*albums, number))
            if normalize_for_comparison(str(row["title"] or "")) == title]


def _is_library_file(conn: Any, path: str) -> bool:
    return conn.execute("SELECT 1 FROM lib2_track_files WHERE path = ?"
                        " AND COALESCE(file_state,'active') = 'active' LIMIT 1", (path,)).fetchone() is not None


def judge(db: Any, path: str, record: Dict[str, Any], match: Optional[Dict[str, Any]],
          profile: Dict[str, Any], *, config: Any, staging: str) -> Dict[str, Any]:
    """whether one leftover may go. ``record`` is the folder's history row,
    ``match`` what the import wrote down for this file (None when it wrote
    nothing, or the same for two files)."""
    from core.auto_import_worker import _owner_breadcrumb
    from core.library_scope import owner_for_new_file, scope_for_owner

    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    said: Dict[str, Any] = {"file": path, "name": os.path.basename(path), "size": size,
                            "clear": False, "why": None, "quality": None, "library": None}

    def stays(why: str) -> Dict[str, Any]:
        said["why"] = why
        return said

    tags, mine = _tags(path), _probe(path)
    said["quality"] = _quality(mine)
    if mine is None or not tags.get("duration_ms"):
        return stays(UNREADABLE)

    # the library this file would land in. another person's copy is no reason
    # to take somebody's file away
    scope = scope_for_owner(owner_for_new_file(_owner_breadcrumb(path)))
    album = record.get("album_name") or tags.get("album")
    conn = db._get_connection()
    try:
        if _is_library_file(conn, path):
            return stays(IN_USE)
        known = _by_id(conn, scope, tags)
        copies = [row for row in known if _same_release(row["album_title"], album)]
        if not copies and match and match.get("import_status") in ("skipped_owned", "completed", "upgraded"):
            copies = _by_record(conn, scope, str(record.get("artist_name") or ""), str(album or ""), match)
    finally:
        conn.close()
    if not copies:
        return stays(OTHER_RELEASE if known else UNKNOWN)
    if len({row["id"] for row in copies}) > 1:
        return stays(UNCLEAR)

    row, where = next(((row, there) for row in copies if (there := _on_disk(row["path"], config, staging))),
                      (copies[0], None))
    said["library"] = {"title": row["title"], "album": row["album_title"], "path": row["path"], "quality": None}
    if where is None:
        return stays(GONE)
    if os.path.samefile(where, path):
        return stays(IN_USE)
    theirs, length = _probe(where), _tags(where).get("duration_ms")
    said["library"]["quality"] = _quality(theirs)
    if theirs is None or not length:
        return stays(BROKEN)
    if abs(length - tags["duration_ms"]) > LENGTH_SLACK_MS:
        return stays(LENGTH)
    if not _opens(where):
        return stays(BROKEN)
    if sounds_better(mine, theirs, profile):
        return stays(BETTER)
    said["clear"] = True
    return said


def _finished_record(conn: Any, candidate: Any) -> Optional[Dict[str, Any]]:
    """the history row of a folder whose last import finished, else None. its
    files name it, like the watcher does it, and its place when an import has
    taken files out since."""
    path = candidate.path
    row = conn.execute("SELECT * FROM auto_import_history WHERE folder_hash = ?"
                       " ORDER BY created_at DESC, id DESC LIMIT 1", (candidate.folder_hash,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM auto_import_history WHERE folder_path IN (?, ?)"
                           " ORDER BY created_at DESC, id DESC LIMIT 1",
                           (path, os.path.normpath(path))).fetchone()
    return dict(row) if row is not None and row["status"] == "completed" else None


def _noted(record: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = json.loads(record.get("match_data") or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _matches_by_name(record: Dict[str, Any], files: List[str]) -> Dict[str, Dict[str, Any]]:
    """what the import wrote per file name. two discs can both hold a "01.flac"
    and the record keeps names only, so a name that isn't unique says nothing."""
    notes = [m for m in _noted(record).get("matches") or [] if isinstance(m, dict) and m.get("file")]
    noted = Counter(m["file"] for m in notes)
    here = Counter(os.path.basename(f) for f in files)
    return {m["file"]: m for m in notes if noted[m["file"]] == 1 and here[m["file"]] == 1}


def _profile(config: Any) -> Dict[str, Any]:
    """the quality profile auto-import checks files against."""
    from core.quality.selection import load_profile_by_id
    try:
        profile = load_profile_by_id(config.get("auto_import.quality_profile_id"))
        return profile if isinstance(profile, dict) else {}
    except Exception:  # noqa: BLE001 - the plain comparison still holds
        return {}


def look(db: Any, worker: Any, staging: str, config: Any, *,
         only: Optional[Iterable[str]] = None,
         progress: Optional[Callable[[int, int], None]] = None) -> List[Dict[str, Any]]:
    """every finished folder that still holds music, with each song judged.
    ``only`` narrows it to picked files. changes nothing."""
    candidates, _problems = worker.enumerate_candidates(staging)
    busy = {entry.get("folder_hash") for entry in worker._snapshot_active()}
    picked = None if only is None else {os.path.normpath(f) for f in only}
    todo: List[Tuple[Any, Dict[str, Any], List[str]]] = []
    conn = db._get_connection()
    try:
        for candidate in candidates:
            if candidate.folder_hash in busy:
                continue
            files = sorted(f for f in candidate.audio_files or []
                           if picked is None or os.path.normpath(f) in picked)
            record = _finished_record(conn, candidate) if files else None
            if record:
                todo.append((candidate, record, files))
    finally:
        conn.close()

    total, done = sum(len(files) for _c, _r, files in todo), 0
    profile = _profile(config)
    folders = []
    for candidate, record, files in todo:
        matches = _matches_by_name(record, list(candidate.audio_files or []))
        judged = []
        for path in files:
            if progress:
                progress(done, total)
            judged.append(judge(db, path, record, matches.get(os.path.basename(path)), profile,
                                config=config, staging=staging))
            done += 1
        folders.append({
            "name": candidate.name, "path": candidate.path,
            "artist": record.get("artist_name") or "", "album": record.get("album_name") or "",
            "history_id": record["id"], "imported_at": record.get("processed_at") or record.get("created_at"),
            "files": judged,
            "others": sorted(os.path.basename(f) for f in candidate.audio_files or [] if f not in set(files)),
        })
    if progress:
        progress(done, total)
    return folders


def _write_down(db: Any, folder: Dict[str, Any], gone: List[Dict[str, Any]],
                stayed: List[Dict[str, Any]]) -> None:
    """keep the outcome on the folder's history row. what stayed is named, so
    the watcher knows the smaller folder and doesn't import it as a new one."""
    conn = db._get_connection()
    try:
        row = conn.execute("SELECT match_data FROM auto_import_history WHERE id = ?",
                           (folder["history_id"],)).fetchone()
        if row is None:
            return
        data = _noted(dict(row))
        before = data.get("cleanup") if isinstance(data.get("cleanup"), dict) else {}
        data["cleanup"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "cleared": (before.get("cleared") or []) + [f["name"] for f in gone],
            "bytes": int(before.get("bytes") or 0) + sum(f["size"] for f in gone),
            "kept": [{"file": f["name"], "why": f["why"]} for f in stayed],
        }
        conn.execute("UPDATE auto_import_history SET match_data = ? WHERE id = ?",
                     (json.dumps(data), folder["history_id"]))
        conn.commit()
    finally:
        conn.close()


def clear(db: Any, worker: Any, staging: str, config: Any, picked: Iterable[str], *,
          progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """delete the picked leftovers that still pass, and the folders they leave
    empty. a folder that holds anything else keeps its place."""
    from core.imports.file_ops import clear_finished_staging

    cleared, freed, folders_gone = 0, 0, 0
    kept: List[Dict[str, Any]] = []
    for folder in look(db, worker, staging, config, only=picked, progress=progress):
        going = [f for f in folder["files"] if f["clear"]]
        if going:
            clear_finished_staging(staging, [f["file"] for f in going])
        gone = [f for f in going if not os.path.exists(f["file"])]
        for f in going:
            if f not in gone:
                f.update(clear=False, why=FAILED)
        stayed = [f for f in folder["files"] if not f["clear"]]
        kept += [{"folder": folder["name"], "name": f["name"], "why": f["why"]} for f in stayed]
        for f in gone:
            logger.info("[Import cleanup] cleared %s (the library has it: %s)",
                        f["file"], (f["library"] or {}).get("path"))
        if gone:
            _write_down(db, folder, gone,
                        stayed + [{"name": name, "why": NOT_PICKED} for name in folder["others"]])
        cleared += len(gone)
        freed += sum(f["size"] for f in gone)
        folders_gone += not os.path.exists(folder["path"])
    if cleared:
        logger.info("[Import cleanup] cleared %d finished file(s), %d byte(s), %d folder(s) gone, %d kept",
                    cleared, freed, folders_gone, len(kept))
    return {"cleared": cleared, "bytes": freed, "folders": folders_gone, "kept": kept}
