"""Use a file I already have: fill a wanted or missing track from a file you
have instead of downloading it.

Three sources, one flow:

- a file already in the library (the copy on the wrong album, a stray single).
  it is relinked, never duplicated: the slot move (``track_slot_move``) folds
  its row into the missing track, retags it and files it by the template.
- a file anywhere under the configured folders (the library, the extra music
  folders, the import folder, the downloads folder). a file the catalogue
  already knows is that library case again. any other goes through the normal
  import (``missing_track_import.import_file_into_album_slot``): tags, the
  naming template, the move into the library, the catalogue row.
- a file from the computer the person sits at, sent by the browser
  (``own_file_upload``). it goes through that same import.

a folder's or the computer's file may also take the place of the copy a track
has (``replace``): the old one goes the way an upgrade's does, restorable.

a file in a read-only folder (``core/library/read_only.py``) is linked where it
is: no tags, no move, no copy.

before anything changes the file is fingerprinted (the one AcoustID check,
``AcoustIDVerification.verify_audio_file``) against the wanted track: match,
unsure, or another recording (and which one). a clear mismatch is refused
unless the person says "use it anyway"; the server enforces that, not the
page.

nothing reads outside the configured folders: every path is resolved
(symlinks too) and must sit inside one of them.
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.library2.track_slot_move import SlotMoveError
from utils.logging_config import get_logger

logger = get_logger("library2.use_my_file")

AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac", ".wav",
    ".wma", ".aiff", ".aif", ".ape", ".wv", ".alac", ".dsf",
})

_LIVE = "COALESCE(file_state,'active') NOT IN ('deleted','missing_confirmed')"

# folder listing and search bounds: a 300k-file library must not hang a request
LIST_LIMIT = 400
SEARCH_LIMIT = 60
SEARCH_VISIT_LIMIT = 250_000
SEARCH_SECONDS = 6.0

# a check is remembered so linking doesn't fingerprint the same file twice
_CHECK_TTL = 30 * 60
_check_cache: Dict[Tuple, Tuple[float, Dict[str, Any]]] = {}
_check_lock = threading.Lock()


class UseFileError(SlotMoveError):
    """a link that can't happen, with a message a person reads"""

    def __init__(self, message: str, status: int = 400, code: Optional[str] = None):
        super().__init__(message, status)
        self.code = code


# -- the folders ----------------------------------------------------------------

def folder_roots(config_manager: Any) -> List[Dict[str, Any]]:
    """the folders a file may come from, labelled, each once. only folders
    that exist; resolved so a symlinked folder counts as where it points."""
    from core.imports.paths import config_root_path, docker_resolve_path

    def get(key, default=None):
        try:
            return config_manager.get(key, default)
        except Exception:  # noqa: BLE001
            return default

    wanted: List[Tuple[str, str, Any]] = [
        ("library", "Library", docker_resolve_path(str(get("soulseek.transfer_path", "./Transfer")))),
    ]
    music = get("library.music_paths", []) or []
    if isinstance(music, str):
        music = [music]
    for index, raw in enumerate(p for p in music if isinstance(p, str) and p.strip()):
        wanted.append((f"music{index + 1}", "Music folder", config_root_path(raw)))
    wanted.append(("import", "Import", config_root_path(get("import.staging_path", "./Staging"),
                                                        "./Staging")))
    wanted.append(("downloads", "Downloads",
                   docker_resolve_path(str(get("soulseek.download_path", "./downloads")))))

    from core.library import read_only
    roots: List[Dict[str, Any]] = []
    seen = set()
    for key, label, raw in wanted:
        if not raw:
            continue
        try:
            real = Path(str(raw)).resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not real.is_dir() or os.path.normcase(str(real)) in seen:
            continue
        seen.add(os.path.normcase(str(real)))
        shown = os.path.abspath(str(raw))
        roots.append({"key": key, "label": label, "path": shown, "real": str(real),
                      "name": os.path.basename(shown.rstrip("\\/")) or shown,
                      "read_only": read_only.is_read_only(str(real))
                      or read_only.is_read_only(shown)})
    return roots


def _public_root(root: Dict[str, Any]) -> Dict[str, Any]:
    return {k: root[k] for k in ("key", "label", "path", "name", "read_only")}


def _shown(real: Path, root: Dict[str, Any]) -> str:
    """the path spelled under the configured folder, not its symlink target,
    so it reads (and is stored) the way the library spells its own paths"""
    rel = os.path.relpath(str(real), root["real"])
    return root["path"] if rel == "." else os.path.join(root["path"], rel)


def contained(raw: Any, roots: List[Dict[str, Any]], *, want_dir: bool = False
              ) -> Tuple[Path, Dict[str, Any]]:
    """``raw`` resolved, and the configured folder holding it. refuses
    anything outside every folder (``..``, an absolute path elsewhere, a
    symlink that points out), and anything that isn't there."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise UseFileError("Pick a file", 400)
    try:
        real = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError):
        raise UseFileError("That file isn't there any more", 404) from None
    for root in roots:
        try:
            inside = real.is_relative_to(Path(root["real"]))
        except (TypeError, ValueError):
            inside = False
        if inside:
            if want_dir and not real.is_dir():
                raise UseFileError("That isn't a folder", 400)
            if not want_dir:
                if not real.is_file():
                    raise UseFileError("That isn't a file", 400)
                if real.suffix.lower() not in AUDIO_EXTENSIONS:
                    raise UseFileError("That isn't an audio file", 400)
            return real, root
    logger.warning("use-my-file refused a path outside the music folders: %r", raw)
    raise UseFileError("That's outside your music folders", 403, code="outside_roots")


def browse(config_manager: Any, path: Optional[str] = None) -> Dict[str, Any]:
    """the folders, or one folder's subfolders and audio files"""
    roots = folder_roots(config_manager)
    if not path:
        return {"success": True, "roots": [_public_root(r) for r in roots],
                "path": None, "parent": None, "dirs": [], "files": []}
    real, root = contained(path, roots, want_dir=True)
    dirs: List[Dict[str, Any]] = []
    files: List[Dict[str, Any]] = []
    truncated = False
    try:
        entries = sorted(os.scandir(real), key=lambda e: e.name.casefold())
    except OSError as exc:
        raise UseFileError(f"Couldn't read that folder: {exc.strerror or exc}", 403) from exc
    for entry in entries:
        if entry.name.startswith("."):
            continue
        if len(dirs) + len(files) >= LIST_LIMIT:
            truncated = True
            break
        try:
            if entry.is_dir():
                # a link out of the folders is not offered at all
                target = Path(entry.path).resolve()
                if not target.is_relative_to(Path(root["real"])):
                    continue
                dirs.append({"name": entry.name, "path": _shown(target, root)})
            elif entry.is_file() and os.path.splitext(entry.name)[1].lower() in AUDIO_EXTENSIONS:
                target = Path(entry.path).resolve()
                if not target.is_relative_to(Path(root["real"])):
                    continue
                files.append({"name": entry.name, "path": _shown(target, root),
                              "size": entry.stat().st_size})
        except OSError:
            continue
    parent = None if str(real) == root["real"] else _shown(real.parent, root)
    from core.library import read_only
    shown = _shown(real, root)
    return {"success": True, "roots": [_public_root(r) for r in roots],
            "root": _public_root(root), "path": shown, "parent": parent,
            "read_only": read_only.is_read_only(str(real)) or read_only.is_read_only(shown),
            "dirs": dirs, "files": files, "truncated": truncated}


def search_files(config_manager: Any, query: str, *, limit: int = SEARCH_LIMIT,
                 visit_limit: int = SEARCH_VISIT_LIMIT,
                 seconds: float = SEARCH_SECONDS) -> Dict[str, Any]:
    """audio files whose name (or folder) holds every word of ``query``"""
    words = [w for w in str(query or "").casefold().split() if w]
    if not words:
        return {"success": True, "files": [], "truncated": False}
    roots = folder_roots(config_manager)
    found: List[Dict[str, Any]] = []
    visited, started, truncated = 0, time.monotonic(), False
    seen = set()
    for root in roots:
        for current, dirnames, filenames in os.walk(root["real"]):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            rel_dir = os.path.relpath(current, root["real"])
            folder = "" if rel_dir == "." else rel_dir.casefold()
            for name in filenames:
                visited += 1
                if os.path.splitext(name)[1].lower() not in AUDIO_EXTENSIONS:
                    continue
                haystack = f"{folder} {name.casefold()}"
                if not all(w in haystack for w in words):
                    continue
                real = os.path.join(current, name)
                key = os.path.normcase(real)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    size = os.path.getsize(real)
                except OSError:
                    continue
                found.append({"name": name, "path": _shown(Path(real), root),
                              "folder": root["label"], "size": size})
                if len(found) >= limit:
                    return {"success": True, "files": found, "truncated": True}
            if visited >= visit_limit or time.monotonic() - started > seconds:
                truncated = True
                break
        if truncated:
            break
    return {"success": True, "files": found, "truncated": truncated}


# -- what the file and the slot are -----------------------------------------------

def describe_file(path: str) -> Dict[str, Any]:
    """format, quality, length and the file's own tags"""
    info: Dict[str, Any] = {"path": path, "name": os.path.basename(path),
                            "format": os.path.splitext(path)[1].lstrip(".").upper()}
    try:
        info["size"] = os.path.getsize(path)
    except OSError:
        info["size"] = None
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
        if audio is not None and getattr(audio, "info", None) is not None:
            meta = audio.info
            length = getattr(meta, "length", None)
            info["duration_ms"] = int(length * 1000) if length else None
            bitrate = getattr(meta, "bitrate", None)
            info["bitrate"] = int(bitrate / 1000) if bitrate else None
            info["sample_rate"] = getattr(meta, "sample_rate", None) or None
            info["bit_depth"] = getattr(meta, "bits_per_sample", None) or None
        easy = MutagenFile(path, easy=True)
        if easy is not None and easy.tags:
            for key in ("title", "artist", "album"):
                value = easy.tags.get(key)
                if value:
                    info.setdefault("tags", {})[key] = str(value[0])
    except Exception as exc:  # noqa: BLE001 - an unreadable file still gets checked
        logger.debug("use-my-file could not read %s: %s", path, exc)
    return info


def _target(conn: Any, track_id: int) -> Dict[str, Any]:
    row = conn.execute(
        """SELECT t.id, t.title, t.track_number, COALESCE(t.disc_number, 1) AS disc_number,
                  t.duration, t.album_id, t.spotify_id, t.musicbrainz_id, t.isrc,
                  t.external_ids, t.track_artist, al.title AS album_title,
                  al.primary_artist_id AS artist_id, ar.name AS artist_name
             FROM lib2_tracks t
             JOIN lib2_albums al ON al.id = t.album_id
             LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE t.id=?""", (int(track_id),)).fetchone()
    if row is None:
        raise UseFileError("That track is gone, reload the page", 404)
    target = dict(row)
    names = [r[0] for r in conn.execute(
        "SELECT ar.name FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id=ta.artist_id"
        " WHERE ta.track_id=? ORDER BY ta.position", (int(track_id),)) if r[0]]
    target["artists"] = names or [target.get("track_artist") or target.get("artist_name") or ""]
    return target


def _target_has_file(conn: Any, track_id: int) -> bool:
    return conn.execute(f"SELECT 1 FROM lib2_track_files WHERE track_id=? AND path IS NOT NULL"
                        f" AND path<>'' AND {_LIVE} LIMIT 1", (int(track_id),)).fetchone() is not None


def _public_target(target: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": target["id"], "title": target["title"],
            "artist": (target.get("artists") or [target.get("artist_name")])[0],
            "album_id": target["album_id"], "album_title": target.get("album_title"),
            "track_number": target.get("track_number"), "disc_number": target.get("disc_number"),
            "duration_ms": target.get("duration")}


def catalogued_track(conn: Any, *paths: str) -> Optional[int]:
    """the catalogue track a live file row at any of ``paths`` belongs to"""
    for path in dict.fromkeys(p for p in paths if p):
        row = conn.execute(f"SELECT track_id FROM lib2_track_files WHERE path=? AND {_LIVE}"
                           f" AND track_id IS NOT NULL LIMIT 1", (path,)).fetchone()
        if row:
            return int(row[0])
    return None


# -- is it really that song ----------------------------------------------------------

def fingerprint(path: str, target: Dict[str, Any], *, verifier: Any = None) -> Dict[str, Any]:
    """match, unsure, mismatch, or unchecked (AcoustID isn't set up), and
    what the fingerprint heard"""
    title = target.get("title") or ""
    artist = (target.get("artists") or [target.get("artist_name") or ""])[0]
    try:
        from core.acoustid_verification import AcoustIDVerification, VerificationResult
        verifier = verifier or AcoustIDVerification()
        client = getattr(verifier, "acoustid_client", None)
        probe = getattr(client, "can_fingerprint", None) or getattr(client, "is_available", None)
        if callable(probe):
            available, reason = probe()
            if not available:
                return {"verdict": "unchecked", "heard": None,
                        "message": reason or "AcoustID isn't set up"}
        context: Dict[str, Any] = {}
        expected_s = (int(target.get("duration") or 0) / 1000.0) or None
        result, message = verifier.verify_audio_file(
            path, title, artist, context, expected_duration_s=expected_s, require_enabled=False)
    except Exception as exc:  # noqa: BLE001 - an unchecked file is still usable
        logger.warning("use-my-file fingerprint failed for %s: %s", path, exc)
        return {"verdict": "unsure", "heard": None, "message": f"Couldn't check the file: {exc}"}

    heard = None
    decision = context.get("_acoustid_decision")
    if decision is not None and getattr(decision, "matched_title", None):
        heard = {"title": decision.matched_title, "artist": getattr(decision, "matched_artist", None)}
    else:
        best = (context.get("_acoustid_recordings") or [None])[0]
        if isinstance(best, dict) and best.get("title"):
            heard = {"title": best.get("title"), "artist": best.get("artist")}
    if heard is not None and context.get("_acoustid_best_score") is not None:
        heard["score"] = round(float(context["_acoustid_best_score"]), 3)
    verdict = {VerificationResult.PASS: "match", VerificationResult.FAIL: "mismatch"}.get(
        result, "unsure")
    return {"verdict": verdict, "heard": heard, "message": message,
            "acoustid": getattr(result, "value", str(result))}


def _cache_key(target_id: int, real: str) -> Tuple:
    try:
        st = os.stat(real)
        return (int(target_id), os.path.normcase(real), st.st_size, st.st_mtime_ns)
    except OSError:
        return (int(target_id), os.path.normcase(real), None, None)


def _remember(key: Tuple, check: Dict[str, Any]) -> None:
    now = time.monotonic()
    with _check_lock:
        for stale in [k for k, (at, _) in _check_cache.items() if now - at > _CHECK_TTL]:
            _check_cache.pop(stale, None)
        _check_cache[key] = (now, check)


def _recall(key: Tuple) -> Optional[Dict[str, Any]]:
    with _check_lock:
        hit = _check_cache.get(key)
    if hit and time.monotonic() - hit[0] <= _CHECK_TTL:
        return hit[1]
    return None


def reset_for_tests() -> None:
    with _check_lock:
        _check_cache.clear()


# -- working out what a pick means -----------------------------------------------

def _resolve_source(database: Any, config_manager: Any, target_id: int, *,
                    path: Optional[str], source_track_id: Optional[int],
                    upload: Optional[str] = None, replace: bool = False) -> Dict[str, Any]:
    """the target, the file on disk, and the plan: relink a library track,
    link a read-only file in place, or import. ``replace``: the track has a
    file and the import takes its place"""
    from core.library import read_only
    from core.library2.locks import scopes_for
    from core.library2.track_slot_move import _files, files_read_only

    with closing(database._get_connection()) as conn:
        target = _target(conn, target_id)
        replaces = _target_has_file(conn, target_id)
        if replaces and not replace:
            raise UseFileError("This track already has a file", 409, code="has_file")
        if replaces:
            # another profile's own library may hold the only copy: nothing of ours goes
            from core.library2.track_files import primary_file_row
            replaces = primary_file_row(conn, int(target_id), scoped=True) is not None
        if scopes_for("album", target["album_id"], conn):
            raise UseFileError("This album is locked. Unlock it to link a file", 423)
        if upload:
            from core.library2.own_file_upload import path_of
            real = path_of(upload)
            return {"target": target, "plan": "import", "real": real,
                    "shown": os.path.basename(real)[len("song "):], "source_track_id": None,
                    "read_only": False, "folder": "This computer", "root_key": "upload",
                    "replaces": replaces}
        if source_track_id and replaces:
            raise UseFileError("This track already has a file", 409, code="has_file")
        if source_track_id:
            if int(source_track_id) == int(target_id):
                raise UseFileError("Pick a different track: that's the missing one")
            files = _files(conn, int(source_track_id))
            if not files:
                raise UseFileError("That track has no file in this library to use", 409)
            from core.library.path_resolver import resolve_library_file_path
            real = resolve_library_file_path(files[0]["path"], config_manager=config_manager)
            if not real or not os.path.isfile(real):
                raise UseFileError(f"File not found: {files[0]['path']}", 404)
            return {"target": target, "plan": "relink", "real": real,
                    "shown": files[0]["path"], "source_track_id": int(source_track_id),
                    "read_only": files_read_only(files, config_manager), "folder": "Library"}
        roots = folder_roots(config_manager)
        real_path, root = contained(path, roots)
        shown = _shown(real_path, root)
        known = catalogued_track(conn, shown, str(real_path), str(path))
    in_place = read_only.is_read_only(str(real_path)) or read_only.is_read_only(shown)
    if known is not None:
        if known == int(target_id):
            raise UseFileError("That file is already this track's", 409)
        if replaces:
            raise UseFileError("That file is another track's in your library, so it can't take"
                               " this one's place", 409)
        return {"target": target, "plan": "relink", "real": str(real_path), "shown": shown,
                "source_track_id": known, "read_only": in_place, "folder": root["label"]}
    if in_place and replaces:
        raise UseFileError("That file is in a read-only folder, so it can't take the place of the"
                           " one you have", 409)
    return {"target": target, "plan": "link_in_place" if in_place else "import",
            "real": str(real_path), "shown": shown, "source_track_id": None,
            "read_only": in_place, "folder": root["label"], "root_key": root["key"],
            "replaces": replaces}


def _copy_it_has(database: Any, config_manager: Any, track_id: int,
                 incoming: str) -> Optional[Dict[str, Any]]:
    """the file that would be replaced, in the same words as the new one, and
    ``better``: whether the quality profile ranks the new one higher"""
    from core.library.path_resolver import resolve_library_file_path
    from core.library2.track_files import primary_file_row
    with closing(database._get_connection()) as conn:
        row = primary_file_row(conn, int(track_id), scoped=True)
        profile = _profile_of(conn, int(track_id)) if row else None
    if not row:
        return None
    real = resolve_library_file_path(row["path"], config_manager=config_manager)
    if real and os.path.isfile(real):
        info = describe_file(real)
        info["better"] = _is_better(real, incoming, profile)
    else:
        info = {"better": None, "name": os.path.basename(str(row["path"]).replace("\\", "/")),
                "format": str(row.get("format") or "").upper(), "bitrate": row.get("bitrate"),
                "sample_rate": row.get("sample_rate"), "bit_depth": row.get("bit_depth"),
                "size": row.get("size")}
    info["path"] = row["path"]
    return info


def _profile_of(conn: Any, track_id: int) -> Optional[Dict[str, Any]]:
    from core.library2.quality_eval import effective_track_profile
    try:
        profile = effective_track_profile(conn, track_id)
        if isinstance(profile.get("ranked_targets"), str):
            # it's the row as stored. unread, no file ever ranks above another
            profile["ranked_targets"] = json.loads(profile["ranked_targets"] or "[]")
        return profile
    except Exception as exc:  # noqa: BLE001 - then nobody says which is better
        logger.debug("no quality profile for track %s: %s", track_id, exc)
        return None


def _is_better(has: str, incoming: str, profile: Optional[Dict[str, Any]]) -> Optional[bool]:
    from core.imports.file_ops import probe_audio_quality
    from core.imports.quality_replace import is_quality_gain
    old, new = probe_audio_quality(has), probe_audio_quality(incoming)
    if not profile or old is None or new is None:
        return None
    return is_quality_gain(old, new, profile)


def _duration_note(file_ms: Optional[int], wanted_ms: Optional[int]) -> Optional[Dict[str, Any]]:
    if not file_ms or not wanted_ms:
        return None
    delta = round((int(file_ms) - int(wanted_ms)) / 1000)
    return {"delta_s": delta, "close": abs(delta) <= max(7, int(wanted_ms) / 1000 * 0.05)}


def check(database: Any, target_id: int, *, path: Optional[str] = None,
          source_track_id: Optional[int] = None, upload: Optional[str] = None,
          replace: bool = False, config_manager: Any = None,
          verifier: Any = None, preview_fn: Optional[Callable[..., Dict[str, Any]]] = None
          ) -> Dict[str, Any]:
    """everything the person needs before linking, nothing changed"""
    picked = _resolve_source(database, config_manager, target_id, path=path,
                             source_track_id=source_track_id, upload=upload, replace=replace)
    target = picked["target"]
    file_info = describe_file(picked["real"])
    file_info["path"] = picked["shown"]
    found = fingerprint(picked["real"], target, verifier=verifier)
    _remember(_cache_key(target_id, picked["real"]), found)
    result: Dict[str, Any] = {
        "success": True,
        "plan": picked["plan"],
        "read_only": picked["read_only"],
        "folder": picked["folder"],
        "target": _public_target(target),
        "file": file_info,
        "duration": _duration_note(file_info.get("duration_ms"), target.get("duration")),
        "needs_override": found["verdict"] == "mismatch",
        **found,
    }
    if picked.get("replaces"):
        result["replaces"] = _copy_it_has(database, config_manager, int(target_id), picked["real"])
    if picked["plan"] == "relink":
        result["source_track_id"] = picked["source_track_id"]
        try:
            if preview_fn is None:
                from core.library2.track_slot_move import preview_slot_move as preview_fn
            result["move"] = preview_fn(database, picked["source_track_id"], int(target_id),
                                        config_manager=config_manager)
        except SlotMoveError as exc:
            # the library refuses this relink (a locked album, another library's copy)
            raise UseFileError(str(exc), exc.status) from exc
        except Exception as exc:  # noqa: BLE001 - the check still stands
            logger.warning("use-my-file move preview failed: %s", exc)
    return result


# -- linking ----------------------------------------------------------------------

def _expected(target: Dict[str, Any]) -> Dict[str, Any]:
    """the slot as the import reads it, from the catalogue row itself"""
    from core.library2.provider_ids import parse_external_ids
    ids = parse_external_ids(target.get("external_ids"))
    source, source_id = "", ""
    if target.get("spotify_id"):
        source, source_id = "spotify", target["spotify_id"]
    else:
        for name, value in ids.items():
            if value:
                source, source_id = name, value
                break
        if not source and target.get("musicbrainz_id"):
            source, source_id = "musicbrainz", target["musicbrainz_id"]
    return {
        "title": target.get("title") or "", "name": target.get("title") or "",
        "track_number": target.get("track_number") or 1,
        "disc_number": target.get("disc_number") or 1,
        "duration": target.get("duration") or 0, "duration_ms": target.get("duration") or 0,
        "source": source or "library", "track_id": str(source_id or ""), "id": str(source_id or ""),
        "spotify_track_id": target.get("spotify_id") or "",
        "deezer_id": ids.get("deezer") or "", "itunes_track_id": ids.get("itunes") or "",
        "musicbrainz_recording_id": target.get("musicbrainz_id") or "",
        "artists": target.get("artists") or [target.get("artist_name") or ""],
    }


def _settle_wanted(database: Any, track_id: int, album_id: int, profile_id: int) -> None:
    """the slot is filled: wanted recomputed, off every wishlist that asked"""
    from core.library2.mirror_outbox import drain_since, enqueue_tracks, intent_profile_ids, queue_mark
    from core.library2.track_slot_move import _touch_albums
    from core.library2.wanted import recompute_wanted

    with closing(database._get_connection()) as conn:
        mark = queue_mark(conn)
        profiles = intent_profile_ids(conn, track_ids=[track_id]) | {int(profile_id or 1), 1}
        for profile in sorted(profiles):
            recompute_wanted(conn, profile_id=profile, track_ids=[int(track_id)])
            enqueue_tracks(conn, [int(track_id)], False, profile_id=profile)
        _touch_albums(conn, [album_id])
        conn.commit()
    try:
        drain_since(database, mark)
    except Exception as exc:  # noqa: BLE001 - the mirror catches up later
        logger.debug("outbox drain after use-my-file skipped: %s", exc)


def _stamp_check(database: Any, track_id: int, found: Dict[str, Any], overridden: bool,
                 path: Optional[str] = None) -> None:
    """the file row remembers what the check said, and that the person chose
    it. ``path``: only that one, the track may keep others beside it"""
    status = {"match": "pass", "mismatch": "fail"}.get(found.get("verdict"), "skip")
    with closing(database._get_connection()) as conn:
        conn.execute(
            f"UPDATE lib2_track_files SET acoustid_status=?, verification_status=?,"
            f" updated_at=CURRENT_TIMESTAMP WHERE track_id=? AND {_LIVE}"
            " AND (? IS NULL OR path=?)",
            (status, "force_imported" if overridden else
             ("verified" if status == "pass" else "unverified"), int(track_id), path, path))
        conn.commit()


def _link_in_place(database: Any, target: Dict[str, Any], shown: str, real: str) -> int:
    """a read-only folder's file joins the track where it is. nothing on disk changes."""
    from core.library2.media_server_sync import _upsert_file
    from core.library2.recording_links import settle_file_home

    info = describe_file(real)
    with closing(database._get_connection()) as conn:
        cursor = conn.cursor()
        _upsert_file(cursor, int(target["id"]), shown, info.get("size"), info.get("bitrate"),
                     source="use_my_file")
        row = conn.execute("SELECT id FROM lib2_track_files WHERE track_id=? AND path=?",
                           (int(target["id"]), shown)).fetchone()
        file_id = int(row[0])
        conn.execute("UPDATE lib2_track_files SET sample_rate=COALESCE(?, sample_rate),"
                     " bit_depth=COALESCE(?, bit_depth) WHERE id=?",
                     (info.get("sample_rate"), info.get("bit_depth"), file_id))
        settle_file_home(conn, file_id)
        conn.commit()
    return file_id


def link(database: Any, target_id: int, *, path: Optional[str] = None,
         source_track_id: Optional[int] = None, upload: Optional[str] = None,
         replace: bool = False, use_anyway: bool = False,
         keep_original: bool = False, config_manager: Any = None, profile_id: int = 1,
         import_fn: Optional[Callable[..., Dict[str, Any]]] = None,
         apply_fn: Optional[Callable[..., Dict[str, Any]]] = None,
         scan_fn: Optional[Callable[[str], Any]] = None, verifier: Any = None,
         remove_fn: Callable[[str], None] = os.remove) -> Dict[str, Any]:
    """link the file to the track, the way the check said it would"""
    picked = _resolve_source(database, config_manager, target_id, path=path,
                             source_track_id=source_track_id, upload=upload, replace=replace)
    target = picked["target"]
    found = _recall(_cache_key(target_id, picked["real"])) or fingerprint(
        picked["real"], target, verifier=verifier)
    if found["verdict"] == "mismatch" and not use_anyway:
        heard = found.get("heard") or {}
        named = (f'"{heard.get("title")}"' + (f' by {heard["artist"]}' if heard.get("artist") else "")
                 if heard.get("title") else "another recording")
        raise UseFileError(f"This file sounds like {named}, not \"{target['title']}\". "
                           "Choose use it anyway to link it.", 409, code="needs_override")
    overridden = found["verdict"] == "mismatch" and bool(use_anyway)

    result: Dict[str, Any] = {"success": True, "plan": picked["plan"], "track_id": int(target_id),
                              "read_only": picked["read_only"], "verdict": found["verdict"]}
    if picked["plan"] == "relink":
        if apply_fn is None:
            from core.library2.track_slot_move import apply_slot_move as apply_fn
        moved = apply_fn(database, picked["source_track_id"], int(target_id),
                         config_manager=config_manager, profile_id=profile_id)
        result.update({k: moved.get(k) for k in ("removed_track_id", "moved_file_ids",
                                                  "source_album", "tags", "organize")})
        result["final_path"] = picked["shown"]
    elif picked["plan"] == "link_in_place":
        result["file_id"] = _link_in_place(database, target, picked["shown"], picked["real"])
        result["final_path"] = picked["shown"]
        _settle_wanted(database, int(target_id), int(target["album_id"]), profile_id)
    else:
        if import_fn is None:
            raise UseFileError("Importing isn't available right now", 503)
        context_extra = {
            # the exact catalogue row this file fills: autolink links to it
            "lib2_entity": {"track_id": int(target_id), "album_id": int(target["album_id"])},
            "is_local_import": True,
            # checked just now, by the person: the pipeline doesn't fingerprint
            # it again or quarantine it for being the version they picked.
            # integrity and silence still run
            "_skip_quarantine_check": ["acoustid", "quality", "bit_depth"],
            "source_service": "use_my_file",
            "profile_id": int(profile_id or 1),
        }
        if picked.get("replaces"):
            # an upgrade somebody decided by hand: the old file goes to the
            # deleted folder like an upgrade's, whichever of the two is better
            from core.imports.approve_over_copy import REPLACES
            from core.imports.upgrade_intent import attach_upgrade_intent, issue_upgrade_intent
            attach_upgrade_intent(context_extra, issue_upgrade_intent(int(target_id),
                                                                      origin="use_my_file"))
            context_extra[REPLACES] = True
        try:
            imported = import_fn(int(target["album_id"]), picked["real"], _expected(target),
                                 target_track_id=int(target_id), context_extra=context_extra)
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None) or 500
            raise UseFileError(str(exc), int(status)) from exc
        result["final_path"] = imported.get("final_path")
        result["track_id"] = int(imported.get("track_id") or target_id)
        result["replaced"] = bool(picked.get("replaces"))
        result["kept_original"] = bool(keep_original) or bool(upload)
        if upload:
            from core.library2.own_file_upload import forget
            forget(upload)
        elif not keep_original:
            # the import worked on a copy; the person asked for a move
            try:
                if os.path.isfile(picked["real"]) and os.path.normcase(
                        os.path.abspath(picked["real"])) != os.path.normcase(
                        os.path.abspath(str(result["final_path"] or ""))):
                    remove_fn(picked["real"])
            except OSError as exc:
                logger.warning("use-my-file kept %s, couldn't remove it: %s", picked["real"], exc)
                result["kept_original"] = True
                result["remove_error"] = str(exc)
        if picked.get("root_key") == "import":
            try:
                from core.imports.routes import invalidate_staging_scan_cache
                invalidate_staging_scan_cache()
            except Exception:  # noqa: BLE001, S110 - the page rescans on its own
                pass
        _settle_wanted(database, result["track_id"], int(target["album_id"]), profile_id)

    try:
        _stamp_check(database, result["track_id"], found, overridden,
                     result["final_path"] if picked.get("replaces") else None)
    except Exception as exc:  # noqa: BLE001 - the link stands
        logger.debug("use-my-file could not stamp the check: %s", exc)
    if scan_fn is not None and picked["plan"] != "relink":
        try:
            scan_fn("Linked a file you already had")
        except Exception as exc:  # noqa: BLE001
            logger.debug("use-my-file media scan request failed: %s", exc)
    result["overridden"] = overridden
    logger.info("use-my-file: track %s ('%s') <- %s (%s, verdict %s%s)", target_id,
                target["title"], picked["shown"], picked["plan"], found["verdict"],
                ", used anyway" if overridden else "")
    return result


def wishlist_target(database: Any, wishlist_track_id: str, profile_id: int) -> int:
    """the catalogue track behind a wishlist row, made when the row has none"""
    from core.library2.materialize import materialize_wishlist_row
    with closing(database._get_connection()) as conn:
        row = conn.execute("SELECT id FROM wishlist_tracks WHERE profile_id=?"
                           " AND spotify_track_id=? LIMIT 1",
                           (int(profile_id), str(wishlist_track_id))).fetchone()
        if row is None and str(wishlist_track_id).isdigit():
            # a row with no source id is named by its own id
            row = conn.execute("SELECT id FROM wishlist_tracks WHERE profile_id=? AND id=?",
                               (int(profile_id), int(wishlist_track_id))).fetchone()
        if row is None:
            raise UseFileError("That wishlist entry is gone, reload the page", 404)
        try:
            track_id = materialize_wishlist_row(conn, int(row[0]), profile_id=int(profile_id))
        except ValueError as exc:
            raise UseFileError(str(exc), 409) from exc
        if not track_id:
            raise UseFileError("This wishlist entry isn't a library track, so a file can't be"
                               " linked to it", 409)
        conn.commit()
    return int(track_id)


__all__ = ["AUDIO_EXTENSIONS", "UseFileError", "browse", "catalogued_track", "check",
           "contained", "describe_file", "fingerprint", "folder_roots", "link",
           "search_files", "wishlist_target"]
