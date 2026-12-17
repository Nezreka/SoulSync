"""Mass rename with preview (arr-parity P7).

Radarr/Sonarr can re-render the WHOLE library's filenames when you change the
naming template; SoulSync's templates only ever applied at import time, so a
template change forked your library into two naming eras. This closes it:

  preview()  — for every owned movie/episode file, resolve the DB's stored
               (server-view) path to the real local file via the video path
               resolver, render what the CURRENT template says it should be
               called (under the base dir it already lives in — a rename never
               moves a file across roots), and diff. Pure read.
  apply()    — perform the moves for the picked entries: collision-safe (an
               occupied destination skips with a reason, never overwrites),
               each move mirrored back into media_files' stored path by
               inverse re-rooting, empty source dirs swept. The media server
               re-adopts the new names on its next scan.

Only VIDEO files are renamed. Sidecars (.srt etc.) travel with their file the
same way the importer carries them: same-stem matches in the same folder.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.mass_rename")

_running = False
_lock = threading.Lock()

# Background preview job. Resolving every stored path to a real file walks the
# filesystem once per file, which is minutes on a big library — far too long to
# block an HTTP request (it reads as a dead button). So preview runs on a worker
# thread and the UI polls this state for a live count.
_preview_lock = threading.Lock()
_preview_state: Dict[str, Any] = {
    "running": False, "done": 0, "total": 0,
    "result": None, "error": None, "finished_at": 0.0,
}

_SIDECAR_EXTS = (".srt", ".ass", ".sub", ".idx", ".vtt", ".nfo", ".jpg", ".png",
                 ".trickplay")  # preview thumbnails: a folder that moves with its video


def is_running() -> bool:
    return _running


def _movie_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"title": row.get("title"), "year": row.get("year"),
            "quality": row.get("quality"), "resolution": row.get("resolution"),
            "source": row.get("release_source"), "codec": row.get("video_codec"),
            "audio_languages": row.get("audio_languages"),
            "subtitle_languages": row.get("subtitle_languages"),
            "tmdbid": row.get("tmdb_id"), "imdbid": row.get("imdb_id"),
            "edition": row.get("edition")}


def _episode_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"series": row.get("show_title"), "season": row.get("season_number"),
            "episode": row.get("episode_number"), "episode_title": row.get("episode_title"),
            "year": row.get("show_year"), "quality": row.get("quality"),
            "resolution": row.get("resolution"), "source": row.get("release_source"),
            "codec": row.get("video_codec"),
            "audio_languages": row.get("audio_languages"),
            "subtitle_languages": row.get("subtitle_languages"),
            # an episode's ids are its show's, the same as at import
            "tmdbid": row.get("show_tmdb_id"), "imdbid": row.get("show_imdb_id"),
            "tvdbid": row.get("show_tvdb_id"), "absolute": row.get("absolute_number")}


def _base_dir_of(path: str, base_dirs: List[str]) -> Optional[str]:
    """The configured base dir this local path lives under (deepest match)."""
    norm = os.path.normpath(path)
    best = None
    for b in base_dirs:
        nb = os.path.normpath(b)
        if norm.startswith(nb + os.sep) and (best is None or len(nb) > len(best)):
            best = nb
    return best


def _inverse_reroot(new_local: str, old_local: str, stored: str) -> str:
    """Map a renamed LOCAL path back into the DB's stored (server-view) form by
    swapping the shared local prefix for the stored prefix. If the two views
    don't share structure, fall back to the new local path — the next server
    scan re-adopts the truth either way."""
    # walk up until old_local's tail matches stored's tail; the point where
    # they diverge is the root swap (local base <-> stored base)
    ol = old_local.replace("\\", "/")
    st = stored.replace("\\", "/")
    nl = new_local.replace("\\", "/")
    ol_parts, st_parts = ol.split("/"), st.split("/")
    common = 0
    while common < min(len(ol_parts), len(st_parts)) \
            and ol_parts[-1 - common] == st_parts[-1 - common]:
        common += 1
    if common == 0:
        return new_local
    local_base = "/".join(ol_parts[:-common])
    if not local_base:
        # the two views are the same root (native install): stored == local
        return new_local
    if not nl.startswith(local_base + "/"):
        return new_local
    stored_base = "/".join(st_parts[:-common])
    return stored_base + nl[len(local_base):]


def preview(progress: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
    """Every file whose on-disk name differs from the current template.
    {status, entries: [{key, kind, title, current, proposed, reason?}],
    unresolved: int, held: int} (held: would be renamed, but an id or an
    anime episode's absolute number their name uses isn't stored, so they're
    left alone; the naming check lists the titles missing an id).

    ``progress(done, total)`` is called as files are scanned so a background
    caller can report a live count. Pure read — never mutates."""
    from api.video import get_video_db
    from core.video import organization
    from core.video.file_ops import other_name_path, other_titles, same_path
    from core.video.library_paths import file_quality
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs
    db = get_video_db()
    settings = organization.load(db)
    base_dirs = video_base_dirs(db)
    # a mapped Movies / TV folder is a library folder (library_roots) and
    # names its files like any other. a mapping with no kind (a whole drive,
    # the server unreachable when it was saved) only REACHES files: one found
    # through it, under no library folder, is left alone, since renaming from
    # the drive root (or its own folder) would pull it out of its MOVIES folder
    from core.video import drive_map
    mapped = [e["local"] for e in drive_map.load(db) if not e.get("kind")]
    name_bases = [d for d in base_dirs if d not in mapped]
    entries: List[Dict[str, Any]] = []
    unresolved = 0
    held = 0   # files left alone because an id or absolute number their name uses isn't stored

    # Per-directory resolution cache. Files in one server folder (a show's
    # episodes, movies sharing a root) re-root to the same local folder, so once
    # we've resolved one we can map the rest with a single stat instead of the
    # full base-dir probe. Keyed by the stored path's parent; falls back to the
    # real resolver on any miss, so it can never resolve to the wrong file.
    dir_map: Dict[str, str] = {}

    def _resolve(stored: str, size) -> Optional[str]:
        if not isinstance(stored, str) or not stored:
            return None
        norm = stored.replace("\\", "/")
        sdir = norm.rsplit("/", 1)[0] if "/" in norm else ""
        hint = dir_map.get(sdir)
        if hint is not None:
            cand = os.path.join(hint, norm.rsplit("/", 1)[-1])
            if os.path.exists(cand) and (not size or _same_size(cand, size)):
                return cand
        local = resolve_video_file_path(stored, base_dirs, size_bytes=size)
        if local:
            dir_map[sdir] = os.path.dirname(local)
        return local

    movies = db.repair_owned_movie_files()
    from core.video import display_titles
    display_titles.backfill_for_naming(movies)
    episodes = db.rename_owned_episode_files()
    total = len(movies) + len(episodes)
    done = 0

    def _consider(kind: str, key: str, title: str, stored: str, size, fields: Dict[str, Any],
                  series_type: Any = None, other_names=()):
        nonlocal unresolved, held
        named = organization.for_series_type(settings, series_type)
        if organization.languages_unknown(kind, fields, named):
            return   # not probed yet: renaming now could strip a right '[JA]'
        local = _resolve(stored, size)
        if not local or not os.path.exists(local):
            unresolved += 1
            return
        base = _base_dir_of(local, name_bases)
        if base is None:
            if mapped and _base_dir_of(local, mapped):
                return              # on a mapped drive, in no library folder
            base = os.path.dirname(local)
        ext = os.path.splitext(local)[1]
        fields = dict(fields, quality=file_quality(fields.get("quality"), local))
        stored_edition = fields.get("edition")
        if kind == "movie" and not fields.get("edition"):
            from core.video.disk_source import edition_of
            fields = dict(fields, edition=edition_of(os.path.basename(local), fields.get("title") or ""))
        proposed = organization.render_path(kind, base, fields, named, ext)["path"]
        if not same_path(proposed, local):
            # named by the film's full tmdb title: it already conforms (#2826)
            proposed = other_name_path(kind, base, fields, named, ext, local, list(other_names),
                                       stored_edition=stored_edition) or proposed
        if not same_path(proposed, local):
            if organization.missing_ids(kind, fields, named):
                held += 1
                return   # no stored id: renaming now would strip the '{imdb-...}' it may carry
            if organization.absolute_unknown(kind, fields, named):
                held += 1
                return   # no absolute number yet: renaming now would leave it out
            entries.append({"key": key, "kind": kind, "title": title,
                            "current": local, "proposed": proposed})

    for r in movies:
        _consider("movie", "m:%s" % r["file_id"], "%s (%s)" % (r.get("title"), r.get("year") or "?"),
                  r["relative_path"], r.get("size_bytes"), _movie_fields(r),
                  other_names=other_titles(dict(r, scope="movie")))
        done += 1
        if progress and done % 25 == 0:
            progress(done, total)
    for r in episodes:
        label = "%s S%02dE%02d" % (r.get("show_title") or "?",
                                   r.get("season_number") or 0, r.get("episode_number") or 0)
        _consider("episode", "e:%s" % r["file_id"], label,
                  r["relative_path"], r.get("size_bytes"), _episode_fields(r), r.get("series_type"))
        done += 1
        if progress and done % 25 == 0:
            progress(done, total)
    if progress:
        progress(total, total)
    return {"status": "completed", "entries": entries, "unresolved": unresolved, "held": held}


def _same_size(cand: str, size) -> bool:
    try:
        return int(os.path.getsize(cand)) == int(size)
    except Exception:   # noqa: BLE001 - unreadable size → treat as mismatch, fall back
        return False


def start_preview() -> Dict[str, Any]:
    """Kick off preview() on a worker thread if one isn't already running.
    Returns the current state snapshot (see preview_state)."""
    with _preview_lock:
        if _preview_state["running"]:
            return dict(_preview_state)   # already scanning — return it (lock held, no re-entry)
        _preview_state.update(running=True, done=0, total=0, result=None,
                              error=None, finished_at=0.0)

    def _run():
        def _prog(done, total):
            with _preview_lock:
                _preview_state["done"] = done
                _preview_state["total"] = total
        try:
            res = preview(progress=_prog)
            with _preview_lock:
                _preview_state.update(result=res, running=False, finished_at=time.time())
        except Exception as ex:   # noqa: BLE001 - report to the UI, don't crash the thread
            logger.exception("mass rename preview failed")
            with _preview_lock:
                _preview_state.update(error=str(ex), running=False, finished_at=time.time())

    threading.Thread(target=_run, name="video-rename-preview", daemon=True).start()
    return _snapshot()


def _snapshot() -> Dict[str, Any]:
    with _preview_lock:
        s = dict(_preview_state)
    return s


def preview_state() -> Dict[str, Any]:
    """Snapshot of the background preview: {running, done, total, result, error}.
    ``result`` is the finished preview() payload once done, else None."""
    return _snapshot()


def apply(keys: Optional[List[str]] = None) -> Dict[str, Any]:
    """Perform the renames from a fresh preview (optionally only the picked
    ``keys``). Collision-safe; DB stored paths follow each move."""
    global _running
    with _lock:
        if _running:
            return {"status": "skipped", "reason": "already_running"}
        _running = True
    try:
        return _apply_inner(set(keys) if keys else None)
    finally:
        with _lock:
            _running = False


def _apply_inner(keys) -> Dict[str, Any]:
    from api.video import get_video_db
    db = get_video_db()
    plan = preview()
    renamed = skipped = 0
    failures: List[Dict[str, str]] = []
    for e in plan["entries"]:
        if keys is not None and e["key"] not in keys:
            continue
        src, dst = e["current"], e["proposed"]
        case_only = False
        if os.path.exists(dst):
            # on case-insensitive filesystems a case-only rename sees ITSELF at
            # the destination — that's a legal rename, not a collision
            try:
                case_only = os.path.samefile(src, dst)
            except OSError:
                case_only = False
            if not case_only:
                failures.append({"key": e["key"], "reason": "destination already exists"})
                skipped += 1
                continue
        try:
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            if case_only:
                # two-step move so the OS registers the case change
                tmp = src + ".soulsync-rename"
                shutil.move(src, tmp)
                if os.path.exists(dst):
                    # dst still resolves with src gone: src and dst were hard
                    # links to one file (e.g. a torrent-client seeding link),
                    # not a case alias — the right name already exists, so
                    # renaming tmp onto it would be a POSIX no-op. Drop the
                    # extra link instead.
                    os.remove(tmp)
                else:
                    shutil.move(tmp, dst)
            else:
                shutil.move(src, dst)
            _move_sidecars(src, dst)
            _update_stored_path(db, e["key"], src, dst)
            _sweep_empty_dir(os.path.dirname(src))
            renamed += 1
        except OSError as ex:
            failures.append({"key": e["key"], "reason": str(ex)})
            skipped += 1
    return {"status": "completed", "renamed": renamed, "skipped": skipped,
            "failures": failures}


def _move_sidecars(src_video: str, dst_video: str) -> None:
    src_stem = os.path.splitext(src_video)[0]
    dst_stem = os.path.splitext(dst_video)[0]
    src_dir = os.path.dirname(src_video)
    try:
        names = os.listdir(src_dir or ".")
    except OSError:
        return
    base = os.path.basename(src_stem)
    for n in names:
        stem, ext = os.path.splitext(n)
        # 'Movie.srt' and 'Movie.en.srt' both travel
        if ext.lower() in _SIDECAR_EXTS and (stem == base or stem.startswith(base + ".")):
            suffix = n[len(base):]
            try:
                shutil.move(os.path.join(src_dir, n), dst_stem + suffix)
            except OSError:
                logger.debug("sidecar move failed for %s", n, exc_info=True)


def _sweep_empty_dir(d: str) -> None:
    try:
        if d and not os.listdir(d):
            os.rmdir(d)
    except OSError:
        pass


def _update_stored_path(db, key: str, old_local: str, new_local: str) -> None:
    try:
        file_id = int(key.split(":", 1)[1])
        stored = db.media_file_stored_path(file_id)
        if stored is None:
            return
        db.set_media_file_stored_path(file_id, _inverse_reroot(new_local, old_local, stored))
    except Exception:   # noqa: BLE001 - the next server scan re-adopts the truth anyway
        logger.debug("stored-path update failed for %s", key, exc_info=True)
