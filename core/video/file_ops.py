"""File-level operations on owned video: where a file should be named, renaming
it there, and deleting it to the recycle bin.

One home for this so the Naming Conformance job and the library tab on a
title's page can't drift: both render the same expected path and move files
the same way.

The stored path is the media SERVER's view of the file. Nothing here acts on
a file SoulSync can't see locally: a path that doesn't resolve is reported as
unreachable and left alone, never guessed at.
"""

from __future__ import annotations

import os
import shutil
import unicodedata
from typing import Any, Callable, Dict, List, Optional

from core.video.library_paths import file_quality
from utils.logging_config import get_logger

logger = get_logger("video.file_ops")

_SIDECAR_SUFFIXES = (".nfo", "-thumb.jpg", "-thumb.jpeg", "-thumb.png", "-thumb.webp",
                     ".srt", ".ass", ".sub", ".idx", ".jpg",
                     # preview thumbnails (a folder, Jellyfin's layout)
                     ".trickplay")


def naming_fields(row: dict) -> dict:
    """the naming template's fields for a library file row (the shape of
    repair_library_files / library_title_files)."""
    return {"title": row.get("title"), "series": row.get("series"),
            "year": row.get("year"), "season": row.get("season"),
            "episode": row.get("episode"), "episode_title": row.get("episode_title"),
            "quality": row.get("quality"), "resolution": row.get("resolution"),
            "codec": row.get("video_codec"), "tmdbid": row.get("tmdb_id"),
            "imdbid": row.get("imdb_id"), "tvdbid": row.get("tvdb_id"),
            "audio_languages": row.get("audio_languages"),
            "subtitle_languages": row.get("subtitle_languages"),
            "absolute": row.get("absolute_number"),
            "edition": row.get("edition")}


def _norm(p: str) -> str:
    return unicodedata.normalize("NFC", os.path.normcase(os.path.normpath(str(p or ""))))


def other_titles(row: dict) -> List[str]:
    """the other names tmdb knows a film by: its original title and each
    country's (display_titles keeps them). the server can show a short title
    ('13 Hours') where tmdb, and radarr with it, name the file by the full
    one ('13 Hours: The Secret Soldiers of Benghazi', #2826). [] for an
    episode or a film with none kept yet"""
    if row.get("scope") not in (None, "movie"):
        return []
    import json
    out: List[str] = []
    seen = {str(row.get("title") or "").strip().lower()}

    def add(name):
        t = str(name or "").strip()
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)

    add(row.get("title_original"))
    regional = row.get("title_regional")
    if isinstance(regional, str):
        try:
            regional = json.loads(regional)
        except (TypeError, ValueError):
            regional = None
    if isinstance(regional, dict):
        for names in regional.values():
            for n in (names if isinstance(names, list) else []):
                add(n)
    return out[:24]


def other_name_path(scope: Any, root: str, fields: dict, settings: dict, ext: str, real: str,
                    names: List[str], stored_edition: Any = None) -> Optional[str]:
    """``real`` when the template, rendered with one of the film's other
    names as $title, names this file exactly (it conforms), else None"""
    if scope != "movie" or not names:
        return None
    from core.video import organization
    for name in names:
        alt = dict(fields, title=name)
        if not stored_edition:
            from core.video.disk_source import edition_of
            alt["edition"] = edition_of(os.path.basename(real), name)
        try:
            path = organization.render_path("movie", root, alt, settings, ext)["path"]
        except Exception:   # noqa: BLE001 - a name that won't render just isn't this one
            continue
        if same_path(real, path):
            return path
    return None


def same_path(a: str, b: str) -> bool:
    """one path, however it is spelled: a name in decomposed unicode (a mac
    or a share wrote it) is the name the template renders, not a rename."""
    return _norm(a) == _norm(b)


def naming_change(real: str, want: str, roots: List[str]) -> Dict[str, Any]:
    """what a rename to the template would change, under the library folder
    both sit in (#2658): {current_rel, expected_rel, change}. change is
    'none', 'folder' (the file name stays), 'name', 'both', or 'case' (only
    the letter case or the spelling of a character differs)."""
    from core.video.library_roots import containing_root
    root = containing_root(real, roots or []) or os.path.dirname(os.path.dirname(real))
    cur = os.path.relpath(real, root)
    exp = os.path.relpath(want, root)
    if same_path(real, want):
        change = "none"
    else:
        folder_same = same_path(os.path.dirname(cur) or ".", os.path.dirname(exp) or ".")
        name_same = same_path(os.path.basename(cur), os.path.basename(exp))
        if folder_same and name_same:
            change = "case"
        elif name_same:
            change = "folder"
        elif folder_same:
            change = "name"
        else:
            change = "both"
        if change != "case" and _norm(cur).casefold() == _norm(exp).casefold():
            change = "case"
    return {"current_rel": cur.replace(os.sep, "/"), "expected_rel": exp.replace(os.sep, "/"),
            "change": change}


def name_check(row: dict, real: str, roots: List[str], settings: dict) -> Dict[str, Any]:
    """{path, why, missing}: where the current naming templates put this file,
    on the library root it already sits under. path is None when that isn't
    known, and why says which: 'outside' (under no configured root),
    'languages' (not probed yet), 'ids' (an id the name uses isn't stored,
    and the name without it differs from the file's own, which may carry the
    id) or 'absolute' (the same for an anime episode's $absolute number). a
    file already named the way the template renders without the id or the
    number conforms, so nothing is held back for it."""
    from core.video import organization
    from core.video.library_roots import containing_root
    root = containing_root(real, roots or [])
    if not root:
        return {"path": None, "why": "outside", "missing": []}
    settings = organization.for_series_type(settings, row.get("series_type"))
    fields = naming_fields(row)
    if organization.languages_unknown(row.get("scope"), fields, settings):
        return {"path": None, "why": "languages", "missing": []}
    fields["quality"] = file_quality(fields.get("quality"), real)
    if row.get("scope") == "movie" and not fields.get("edition"):
        from core.video.disk_source import edition_of
        fields["edition"] = edition_of(os.path.basename(real), fields.get("title") or "")
    ext = os.path.splitext(real)[1]
    want = organization.render_path(row.get("scope"), root, fields, settings, ext)["path"]
    if not same_path(real, want):
        want = other_name_path(row.get("scope"), root, fields, settings, ext, real,
                               other_titles(row), stored_edition=row.get("edition")) or want
    missing = organization.missing_ids(row.get("scope"), fields, settings)
    if missing and not same_path(real, want):
        # renaming now would strip the '{imdb-tt...}' its name may carry
        return {"path": None, "why": "ids", "missing": missing}
    if organization.absolute_unknown(row.get("scope"), fields, settings) and not same_path(real, want):
        # renaming now would leave out a number it will have once its show's episode list fills in
        return {"path": None, "why": "absolute", "missing": []}
    return {"path": want, "why": None, "missing": []}


def expected_path(row: dict, real: str, roots: List[str], settings: dict) -> Optional[str]:
    """where the current naming templates put this file, or None when that
    isn't known yet (see name_check)."""
    return name_check(row, real, roots, settings)["path"]


# why a file has no template path, in the words the library tab shows
NAME_UNKNOWN = {
    "outside": "This file sits outside your library folders, so it has no template path.",
    "languages": "This file's languages haven't been read yet, so its template name isn't known.",
    "absolute": "This episode's absolute number isn't known yet (its show's episode list doesn't hold it), "
                "so its template name isn't known.",
    "ids": "Your naming template uses an id this title has none stored for, so the file keeps "
           "its name rather than lose the id it may carry. Set it in Manage, under Matches.",
}


def move_sidecars(old_path: str, new_path: str) -> int:
    """bring same-stem sidecars (nfo/thumb/subs incl. language-tagged .srt)
    along with the video. best-effort; returns how many moved."""
    old_stem = os.path.splitext(old_path)[0]
    new_stem = os.path.splitext(new_path)[0]
    moved = 0
    try:
        names = os.listdir(os.path.dirname(old_path) or ".")
    except OSError:
        return 0
    base = os.path.basename(old_stem)
    for n in names:
        full = os.path.join(os.path.dirname(old_path), n)
        if full == old_path or not n.startswith(base):
            continue
        rest = n[len(base):]
        # sidecars share the stem plus "." or "-thumb" and a known suffix --
        # language subs like ".en.srt" pass via the .srt suffix; anything else
        # sharing the stem (an unrelated file) is left alone
        if not (rest.startswith(".") or rest.startswith("-thumb")):
            continue
        if not any(rest.endswith(sfx) for sfx in _SIDECAR_SUFFIXES):
            continue
        try:
            shutil.move(full, new_stem + rest)
            moved += 1
        except OSError:   # noqa: PERF203 - per-sidecar resilience
            continue
    return moved


def update_stored_path(db, file_id, old_local: str, new_local: str) -> None:
    """mirror a rename into the stored (server-view) path, so lookups by that
    path find the file before the server rescans."""
    try:
        from core.video.mass_rename import _inverse_reroot
        stored = db.media_file_stored_path(int(file_id))
        if stored is None:
            return
        db.set_media_file_stored_path(int(file_id), _inverse_reroot(new_local, old_local, stored))
    except Exception:   # noqa: BLE001 - the next server scan re-adopts the truth anyway
        logger.debug("stored-path update failed for file %s", file_id, exc_info=True)


_PART_SUFFIX = ".soulsync-part"


def safe_move(cur: str, want: str, *, progress: Optional[Callable[[int], None]] = None,
              rename: Optional[Callable] = None) -> None:
    """move one file, to another drive if need be, so that the destination
    only ever exists whole.

    on one drive it's a rename. across drives ``shutil.move`` copies straight
    onto the final name, so a copy that dies halfway leaves a broken file
    where the good one is expected, and the source is still there to confuse
    the next scan. here the copy lands beside the destination under a part
    name, is checked against the source's size, and takes the real name only
    then; the source is removed last. raises OSError and leaves the source in
    place on any failure. ``progress`` is called with bytes copied so far."""
    rename = rename or os.rename
    try:
        rename(cur, want)
        return
    except OSError:
        pass   # another drive (or a share that won't rename across folders): copy
    part = want + _PART_SUFFIX
    size = os.path.getsize(cur)
    try:
        done = 0
        with open(cur, "rb") as src, open(part, "wb") as dst:
            while True:
                chunk = src.read(4 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done)
        if os.path.getsize(part) != size:
            raise OSError("the copy came out a different size than the original")
        try:
            st = os.stat(cur)
            os.utime(part, (st.st_atime, st.st_mtime))
        except OSError:
            pass   # times are a nicety; the bytes are what matter
        from core.video.importer import ensure_accessible_mode
        ensure_accessible_mode(part)
        os.replace(part, want)
    except BaseException:
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
        raise
    os.remove(cur)


def move_into_place(db, file_id, cur: str, want: str, *, stored: Optional[str] = None,
                    progress: Optional[Callable[[int], None]] = None) -> Dict[str, Any]:
    """rename ``cur`` to ``want`` with its sidecars, mirror the stored path and
    tidy the emptied folder. never overwrites. ``stored``: the server's view of
    ``want`` when the caller knows it (a move to another folder, where the old
    path says nothing about the new one)."""
    if not os.path.isfile(cur):
        return {"success": False, "error": "the file moved since the scan — re-run it"}
    if os.path.exists(want):
        return {"success": False, "error": "destination already exists — nothing overwritten"}
    was_stored = None
    try:
        was_stored = db.media_file_stored_path(int(file_id))
    except Exception:   # noqa: BLE001 - only the history's undo wants it
        was_stored = None
    try:
        os.makedirs(os.path.dirname(want) or ".", exist_ok=True)
        safe_move(cur, want, progress=progress)
    except OSError as e:
        return {"success": False, "error": f"rename failed: {e}"}
    moved = move_sidecars(cur, want)

    # the library's stored path must follow, or every lookup by that path
    # (upgrades, a new episode finding its show's folder) misses the file
    # until the media server rescans -- the same mirror Mass Rename keeps
    if stored:
        db.set_media_file_stored_path(int(file_id), stored)
    else:
        update_stored_path(db, file_id, cur, want)
    # the history row an undo reads: where it was and where it is now, on disk
    # and as the server sees it
    from core.video import file_history
    now_stored = None
    try:
        now_stored = db.media_file_stored_path(int(file_id))
    except Exception:   # noqa: BLE001 - only the history's undo wants it
        now_stored = None
    same_dir = same_path(os.path.dirname(cur), os.path.dirname(want))
    file_history.record(db, "rename" if same_dir else "move", file_id=file_id,
                        from_path=cur, to_path=want, from_stored=was_stored,
                        to_stored=now_stored)
    # tidy an emptied folder (only ever the file's own former dir)
    try:
        old_dir = os.path.dirname(cur)
        if old_dir and not os.listdir(old_dir):
            os.rmdir(old_dir)
    except OSError:
        pass
    extra = f" (+{moved} sidecar{'s' if moved != 1 else ''})" if moved else ""
    return {"success": True, "action": "renamed", "sidecars": moved,
            "message": f"Renamed to {os.path.basename(want)}{extra}"}


def _locate(db, row: dict, resolve: Optional[Callable] = None) -> Optional[str]:
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs
    resolve = resolve or resolve_video_file_path
    return resolve(row.get("relative_path"), video_base_dirs(db),
                   size_bytes=row.get("size_bytes"))


class Locator:
    """finds many stored files on disk for one preview, reading each folder
    once.

    a file is looked for at its stored path, at the drive map's translation
    and under every library folder at four depths: a dozen "does this exist"
    calls, and every one of them slow on a drive that is far away or not
    mounted. a season's files sit in one folder, so the answer for all of
    them is in that folder's listing. a folder that isn't there is asked
    about once, however many files were looked for in it.

    for a preview only: nothing here sees a file that appears or is renamed
    after its folder was read."""

    def __init__(self, db):
        self.db = db
        self._folders: Dict[str, Any] = {}
        self._bases: Optional[list] = None
        self._roots: Dict[Any, list] = {}
        self._settings: Optional[dict] = None

    def roots(self, scope) -> list:
        """the library folders for a kind of title, read once"""
        from core.video.library_roots import library_roots
        if scope not in self._roots:
            self._roots[scope] = library_roots(self.db, scope)
        return self._roots[scope]

    def settings(self) -> dict:
        """the naming settings, read once"""
        from core.video import organization
        if self._settings is None:
            self._settings = organization.load(self.db)
        return self._settings

    def _listing(self, folder: str):
        """(names, names casefolded) of a folder, None when it isn't there,
        False when it is there and can't be listed"""
        if folder not in self._folders:
            try:
                with os.scandir(folder) as entries:
                    names = {e.name for e in entries}
                self._folders[folder] = (names, {n.casefold() for n in names})
            except (FileNotFoundError, NotADirectoryError):
                self._folders[folder] = None
            except OSError:
                self._folders[folder] = False
        return self._folders[folder]

    def exists(self, path: str) -> bool:
        folder, name = os.path.split(str(path or ""))
        if not folder or not name:
            return os.path.exists(path)
        listing = self._listing(folder)
        if listing is None:
            return False
        if listing is False:
            return os.path.exists(path)
        if name in listing[0]:
            return True
        # the name in another case: the disk says whether that is the file
        return name.casefold() in listing[1] and os.path.exists(path)

    def resolve(self, stored_path, base_dirs=None, **kwargs):
        """the shape of resolve_video_file_path, answered from the listings"""
        from core.video.path_resolver import resolve_video_file_path, video_base_dirs
        if self._bases is None:
            self._bases = video_base_dirs(self.db)
        kwargs.setdefault("exists", self.exists)
        return resolve_video_file_path(stored_path, self._bases, **kwargs)

    def locate(self, row: dict) -> Optional[str]:
        return self.resolve(row.get("relative_path"), size_bytes=row.get("size_bytes"))


def rename_plan(db, file_id, *, resolve: Optional[Callable] = None,
                row: Optional[dict] = None,
                finder: Optional[Locator] = None) -> Dict[str, Any]:
    """{current, expected, conforms} for one stored file, or {error}. the
    preview the library tab shows before anything moves. ``row``: the file's
    row when the caller already read it, and ``finder``: one Locator shared
    by a preview of many files, so the folders and the settings are read
    once for all of them."""
    from core.video import organization
    from core.video.library_roots import library_roots
    row = row or db.library_file_row(file_id)
    if not row:
        return {"error": "That file isn't in the library any more."}
    real = finder.locate(row) if finder else _locate(db, row, resolve)
    if not real:
        return {"error": "SoulSync can't reach this file from here — only your media server can see it."}
    roots = finder.roots(row.get("scope")) if finder else library_roots(db, row.get("scope"))
    if not roots:
        return {"error": "No library folder is configured for this type."}
    check = name_check(row, real, roots, finder.settings() if finder else organization.load(db))
    want = check["path"]
    if not want:
        return {"error": NAME_UNKNOWN.get(check["why"], NAME_UNKNOWN["outside"])}
    return {"current": real, "expected": want, "conforms": same_path(real, want),
            **naming_change(real, want, roots)}


def _collides(current: str, expected: str) -> bool:
    """another file already sits where a rename would put this one"""
    if not os.path.exists(expected):
        return False
    try:
        return not os.path.samefile(current, expected)   # a case-only rename finds itself
    except OSError:
        return True


def library_naming(db, library_id) -> Optional[Dict[str, Any]]:
    """{id, name, inherited, template}: the library a rename is scoped to and
    the template its files get (its own, else the one in Settings > Naming)"""
    from core.video import organization
    from core.video.libraries import get_library
    lib = get_library(db, library_id)
    if not lib:
        return None
    key = "movie_template" if lib.get("kind") == "movie" else "episode_template"
    own = str(((lib.get("options") or {}).get("naming") or {}).get(key) or "").strip()
    return {"id": lib["id"], "name": lib.get("name") or "Library", "inherited": not own,
            "template": own or str(organization.load(db).get(key) or "")}


def rename_preview(db, file_ids, *, library_id=None, limit: int = 200) -> Dict[str, Any]:
    """what Rename would do to these files, before anything moves: each file
    not named by its template, both paths under its library folder, which
    part changes, and whether another file is already in the way. with
    ``library_id`` only the files in that library are read and the others
    are counted as left alone (#2660)."""
    from core.video.bulk_ops import in_library
    ids = [int(i) for i in file_ids or []]
    rows = db.library_file_rows(ids)          # each title read once
    picked = in_library(db, [{"file_id": i, "relative_path": (rows.get(i) or {}).get("relative_path")}
                             for i in ids if i in rows], library_id)
    keep = {r["file_id"] for r in picked}
    other = len([i for i in ids if i in rows]) - len(keep) if library_id else 0
    finder = Locator(db)                      # and each folder
    changes, total, conforming, unreachable = [], 0, 0, 0
    for file_id in ids:
        if library_id and file_id not in keep:
            continue
        total += 1
        try:
            plan = (rename_plan(db, file_id, row=rows[file_id], finder=finder)
                    if file_id in rows else {"error": "gone"}) or {}
        except Exception:   # noqa: BLE001 - one unreadable file never ends the preview
            plan = {"error": "could not be read"}
        if plan.get("error"):
            unreachable += 1
        elif plan.get("conforms"):
            conforming += 1
        elif len(changes) < limit:
            changes.append({"file_id": file_id, "current": plan.get("current"),
                            "expected": plan.get("expected"),
                            "current_rel": plan.get("current_rel"),
                            "expected_rel": plan.get("expected_rel"),
                            "change": plan.get("change"),
                            "collision": _collides(plan["current"], plan["expected"])})
    to_rename = total - conforming - unreachable
    return {"files": total, "to_rename": to_rename, "already_named": conforming,
            "unreachable": unreachable, "changes": changes,
            "more": max(0, to_rename - len(changes)), "other_library": other,
            "library": library_naming(db, library_id) if library_id else None}


def rename_to_template(db, file_id, *, resolve: Optional[Callable] = None) -> Dict[str, Any]:
    """rename one stored file to where the current templates put it."""
    plan = rename_plan(db, file_id, resolve=resolve)
    if plan.get("error"):
        return {"success": False, "error": plan["error"]}
    if plan["conforms"]:
        return {"success": True, "action": "unchanged", "message": "Already named by your template"}
    res = move_into_place(db, file_id, plan["current"], plan["expected"])
    if res.get("success"):
        res["path"] = plan["expected"]
    return res


def delete_to_recycle(db, file_id, *, resolve: Optional[Callable] = None,
                      discard: Optional[Callable] = None) -> Dict[str, Any]:
    """delete one stored file through the recycle bin, then forget it.

    a user's delete button never falls back to a permanent delete: a file that
    sits under no library folder has nowhere to be recycled to, so it's
    refused and left in place. same for a file SoulSync can't reach."""
    from core.video import organization, recycle
    row = db.library_file_row(file_id)
    if not row:
        return {"success": False, "error": "That file isn't in the library any more."}
    real = _locate(db, row, resolve)
    if not real:
        return {"success": False,
                "error": "SoulSync can't reach this file from here — delete it on your media server."}
    settings = organization.load(db)
    if settings.get("recycle_deletes", True) and not recycle.trash_dir_for(real, settings, db):
        return {"success": False,
                "error": "This file sits outside your library folders, so there's no recycle bin "
                         "for it. Nothing was deleted."}
    discard = discard or (lambda p: recycle.discard(p, settings, db, reason="deleted from the library tab"))
    from core.video import file_history
    owner, snap = file_history.owner_of(db, file_id), file_history.snapshot_file(db, file_id)
    res = discard(real)
    if not res.get("ok"):
        return {"success": False, "error": "Couldn't move the file — it's still where it was."}
    dropped = db.library_drop_file(file_id) or {}
    file_history.record(db, "delete", file_id=file_id, owner=owner, from_path=real,
                        trash_path=res.get("trash_path") if res.get("recycled") else None,
                        snapshot=snap)
    return {"success": True, "action": "deleted", "recycled": bool(res.get("recycled")),
            "trash_path": res.get("trash_path"), "remaining": dropped.get("remaining"),
            "kind": dropped.get("kind"), "item_id": dropped.get("item_id")}


__all__ = ["Locator", "naming_fields", "same_path", "expected_path", "move_sidecars", "safe_move",
           "update_stored_path", "move_into_place", "rename_plan",
           "rename_to_template", "delete_to_recycle"]
